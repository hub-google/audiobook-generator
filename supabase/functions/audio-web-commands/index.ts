import { createClient } from "npm:@supabase/supabase-js@2.95.0";
import { createRemoteJWKSet, jwtVerify } from "npm:jose@5.10.0";

const PROJECT = Deno.env.get("SUPABASE_URL") || "";
const SECRET = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "";
const ORIGIN = "https://hub-google.github.io";
const REPO = "hub-google/audiobook-generator";
const admin = createClient(PROJECT, SECRET, { auth: { persistSession: false, autoRefreshToken: false } });
const jwks = createRemoteJWKSet(new URL("https://token.actions.githubusercontent.com/.well-known/jwks"));
const ops = new Set(["enqueue","batch_add","edit","move","status","delete","complete","restore","requeue","cancel","review","dispatch","preview","ping","manual_cover","export_artifacts","batch_cover_info","fetch_artifact","fetch_logs","manual_cover_prequeue","cover_info_prequeue"]);
const buckets = "audio-web-manual-covers";

function reply(obj,code=200,origin=ORIGIN) {
 return new Response(JSON.stringify(obj),{status:code,headers:{
  "Content-Type":"application/json; charset=utf-8",
  "Access-Control-Allow-Origin":origin,"Access-Control-Allow-Methods":"GET, POST, OPTIONS",
  "Access-Control-Allow-Headers":"authorization, apikey, content-type, x-audio-command-id, x-audio-filename",
  "Vary":"Origin","Cache-Control":"no-store"
 }});
}
function access(req) {
 const origin=req.headers.get("origin");
 if(origin && origin!==ORIGIN) throw Object.assign(new Error("來源網域未授權"),{status:403});
}
// Only GitHub Actions worker endpoints require a signed identity.
function tokenOf(req) { return (req.headers.get("authorization")||"").replace(/^Bearer\s+/i,""); }
// Temporary shared development workspace. No end-user login, activation code, or browser secret.
const PUBLIC_WORKSPACE_ID = "00000000-0000-4000-8000-000000000001";
function userOf(_req) {
 return {id:PUBLIC_WORKSPACE_ID};
}
async function runnerOf(req,allowExporter=false,allowPipeline=false) {
 const token=tokenOf(req);
 if(!token)throw Object.assign(new Error("缺少 GitHub Actions 身份驗證"),{status:401});
 const {payload}=await jwtVerify(token,jwks,{issuer:"https://token.actions.githubusercontent.com",audience:"audio-web-commands"});
 const expected=REPO+"/.github/workflows/audio-web-command-runner.yml@refs/heads/main";
 const exporter=REPO+"/.github/workflows/audio-export-artifacts.yml@refs/heads/main";
 const fromRunner=payload.workflow_ref===expected&&["schedule","workflow_dispatch","push"].includes(String(payload.event_name||""));
 const fromExporter=allowExporter&&payload.workflow_ref===exporter&&payload.event_name==="workflow_dispatch";
 const pipelineRefs=new Set([
  REPO+"/.github/workflows/audiobook.yml@refs/heads/main",
  REPO+"/.github/workflows/cover-preflight.yml@refs/heads/main"
 ]);
 const fromPipeline=allowPipeline&&pipelineRefs.has(String(payload.workflow_ref||""))&&payload.event_name==="workflow_dispatch";
 if(payload.repository!==REPO || payload.ref!=="refs/heads/main" || !(fromRunner||fromExporter||fromPipeline))
  throw Object.assign(new Error("不是已授權的 AUDIO GitHub Actions 工作機"),{status:403});
 return payload;
}
function checkPayload(raw) {
 if(!raw || typeof raw!=="object" || Array.isArray(raw))throw Object.assign(new Error("操作內容格式不正確"),{status:400});
 const op=raw.op, data=raw.data;
 if(!ops.has(op) || typeof data!=="object" || !data || Array.isArray(data))
  throw Object.assign(new Error("不支援這個操作"),{status:400});
 if(JSON.stringify(data).length>350000)throw Object.assign(new Error("章節資料超出上限"),{status:413});
 return {op,data};
}
async function submit(req) {
 const user=await userOf(req);
 const body=await req.json();
 const {op,data}=checkPayload(body);
 if(op==="manual_cover"||op==="manual_cover_prequeue") {
  const key=String(data.cover_key||"");
 if(!/^[0-9a-f-]{36}[/][0-9a-f-]{36}[.]jpg$/.test(key))
   throw Object.assign(new Error("手動封面不存在或不屬於 AUDIO 工作區"),{status:400});
  const {data:items,error}=await admin.storage.from(buckets).list(user.id,{limit:100,search:key.split("/")[1]});
  if(error || !items?.some(x=>x.name===key.split("/")[1])) throw Object.assign(new Error("找不到已上傳的封面檔案"),{status:400});
 }
 const {count,error:pendingError}=await admin.from("Audio_Commands").select("id",{count:"exact",head:true})
   .eq("requested_by",user.id).in("status",["pending","processing"]);
 if(pendingError)throw new Error("無法查詢等待中的操作");
 if((count||0)>=30)throw Object.assign(new Error("目前已有 30 個操作待處理，請先查看結果"),{status:429});
 const {data:row,error}=await admin.from("Audio_Commands")
  .insert({requested_by:user.id,op,payload:data}).select("id,request_id,status,created_at").single();
 if(error||!row)throw new Error("操作未成功送入雲端");
 return reply({ok:true,request:row},202);
}
async function statuses(req) {
 const user=await userOf(req);
 const u=new URL(req.url),id=u.searchParams.get("id");
 let query=admin.from("Audio_Commands").select("id,request_id,op,status,created_at,finished_at,result,error")
  .eq("requested_by",user.id).order("id",{ascending:false}).limit(25);
 if(id && /^[0-9a-f-]{36}$/.test(id))query=query.eq("request_id",id);
 const {data,error}=await query;
 if(error)throw new Error("無法查詢任務進度");
 return reply({requests:data||[]});
}
async function coverUpload(req) {
 const user=await userOf(req);
 if(req.headers.get("content-type")?.split(";")[0]!=="image/jpeg")throw Object.assign(new Error("只接受 JPEG 封面"),{status:415});
 const bytes=new Uint8Array(await req.arrayBuffer());
 if(bytes.length<30||bytes.length>10_000_000 || bytes[0]!==0xff||bytes[1]!==0xd8)
  throw Object.assign(new Error("封面檔案格式或容量不正確"),{status:413});
 const key=user.id+"/"+crypto.randomUUID()+".jpg";
 const {error}=await admin.storage.from(buckets).upload(key,bytes,{contentType:"image/jpeg",upsert:false});
 if(error)throw new Error("無法上傳封面："+error.message);
 return reply({ok:true,cover_key:key});
}
async function claimCommands(req) {
 await runnerOf(req);
 const expiry=new Date(Date.now()-35*60*1000).toISOString();
 const {data:expired,error:expiredErr}=await admin.from("Audio_Commands").select("id,attempt")
  .eq("status","processing").lt("claimed_at",expiry).limit(20);
 if(expiredErr)throw new Error("無法讀取逾期請求");
 for(const row of expired||[]){
  if(row.attempt>=3)await admin.from("Audio_Commands").update({status:"failed",finished_at:new Date().toISOString(),error:"工作機重試三次後仍未完成"}).eq("id",row.id).eq("status","processing");
  else await admin.from("Audio_Commands").update({status:"pending"}).eq("id",row.id).eq("status","processing");
 }
 const {data:pending,error}=await admin.from("Audio_Commands").select("id,op,payload,attempt")
  .eq("status","pending").order("id",{ascending:true}).limit(8);
 if(error)throw new Error("無法領取操作");
 const claimed=[];
 for(const row of pending||[]){
  const {data:updated,error:e}=await admin.from("Audio_Commands")
   .update({status:"processing",claimed_at:new Date().toISOString(),attempt:row.attempt+1})
   .eq("id",row.id).eq("status","pending").eq("attempt",row.attempt)
   .select("id,op,payload,attempt").maybeSingle();
  if(!e&&updated)claimed.push(updated);
 }
 return reply({commands:claimed});
}
async function finish(req) {
 await runnerOf(req);
 const body=await req.json();
 const id=Number(body.id),ok=body.ok===true;
 if(!Number.isSafeInteger(id)||id<1||typeof body.result!=="string")
  throw Object.assign(new Error("操作完成報告格式錯誤"),{status:400});
 const {data,error}=await admin.from("Audio_Commands")
  .update({status:ok?"completed":"failed",result:ok?body.result.slice(0,1500):null,error:ok?null:String(body.error||"Error").slice(0,200),finished_at:new Date().toISOString()})
  .eq("id",id).eq("status","processing").select("id").maybeSingle();
 if(error||!data)throw Object.assign(new Error("請求不存在或已完成"),{status:409});
 return reply({ok:true});
}
const ASSET_BUCKET = "audio-web-private-assets";

async function stageAsset(req) {
 await runnerOf(req,true);
 throw Object.assign(new Error("AUDIO 不再將 GitHub Artifacts 或日誌寫入 Supabase Storage"),{status:410});
}
async function listAssets(req){
 const user=await userOf(req),id=new URL(req.url).searchParams.get("request_id")||"";
 if(!/^[0-9a-f-]{36}$/.test(id)) throw Object.assign(new Error("操作識別碼無效"),{status:400});
 const {data:cmd,error:err}=await admin.from("Audio_Commands")
  .select("id").eq("request_id",id).eq("requested_by",user.id).maybeSingle();
 if(err||!cmd)throw Object.assign(new Error("找不到所要求的工作"),{status:404});
 const {data,error}=await admin.from("Audio_Assets")
  .select("id,filename,content_type,bytes,created_at")
  .eq("command_id",cmd.id).eq("requested_by",user.id).order("id",{ascending:true});
 if(error)throw new Error("讀取產出檔案失敗");
 return reply({assets:data||[]});
}
// Reuse the protected ZIP that an earlier review has already fetched.
// This is a read-only lookup: opening a review never creates a second Actions job
// when the exact task, Run and artifact kind were already staged successfully.
async function cachedReview(req){
 const user=await userOf(req),p=new URL(req.url).searchParams;
 const task_id=p.get("task_id")||"",run_id=Number(p.get("run_id")),kind=p.get("kind")||"";
 if(!/^book-[0-9]{8}-[0-9a-f]{8}$/.test(task_id)||
    !Number.isSafeInteger(run_id)||run_id<1||!["scrape","cover"].includes(kind))
  throw Object.assign(new Error("無效的小說審核快取查詢"),{status:400});
 const {data:requests,error}=await admin.from("Audio_Commands")
  .select("id,request_id,status").eq("requested_by",user.id)
  .eq("op","fetch_artifact").in("status",["pending","processing","completed"])
  .contains("payload",{task_id,run_id,kind})
  .order("id",{ascending:false}).limit(12);
 if(error)throw new Error("讀取既有審核快取失敗");
 let pendingRequest=null;
 for(const command of requests||[]){
  if(command.status!=="completed"){
   if(!pendingRequest)pendingRequest=command.request_id;
   continue;
  }
  const {data:assets,error:assetError}=await admin.from("Audio_Assets")
   .select("id,filename,content_type,bytes,created_at")
   .eq("requested_by",user.id).eq("command_id",command.id)
   .order("id",{ascending:true});
  if(assetError)throw new Error("讀取審核快取檔案失敗");
  if(assets?.length)return reply({cached:true,request_id:command.request_id,assets});
 }
 return reply({cached:false,pending:!!pendingRequest,request_id:pendingRequest,assets:[]});
}
async function getAsset(req){
 const user=await userOf(req),id=Number(new URL(req.url).searchParams.get("asset_id"));
 if(!Number.isSafeInteger(id)||id<1)throw Object.assign(new Error("檔案編號無效"),{status:400});
 const {data:meta,error:err}=await admin.from("Audio_Assets")
  .select("id,requested_by,storage_path,filename,content_type")
  .eq("id",id).eq("requested_by",user.id).maybeSingle();
 if(err||!meta)throw Object.assign(new Error("檔案不存在或無存取權限"),{status:404});
 const {data,error}=await admin.storage.from(ASSET_BUCKET).download(meta.storage_path);
 if(error||!data)throw Object.assign(new Error("無法取回檔案"),{status:404});
 return new Response(data,{headers:{
  "Content-Type":meta.content_type,
  "Content-Disposition":"attachment; filename=\""+meta.filename.replace(/[^A-Za-z0-9_.-]/g,"_")+"\"",
  "Access-Control-Allow-Origin":ORIGIN,"Vary":"Origin","Cache-Control":"private,no-store"
 }});
}
function redactLogLine(value){
 return String(value||"")
  .replace(/(bearer\s+)[a-z0-9_.-]+/gi,"$1[REDACTED]")
  .replace(/((?:api[_-]?key|authorization|access[_-]?token|refresh[_-]?token|password|secret)\s*[:=]\s*)[^\s&]+/gi,"$1[REDACTED]")
  .replace(/(?:gh[pousr]_|hf_)[a-z0-9]{12,}/gi,"[REDACTED]")
  .replace(/AIza[a-zA-Z0-9_-]{20,}/g,"[REDACTED]")
  .replace(/([?&](?:key|token|access_token|refresh_token|sig|signature|auth)=)[^\s&]+/gi,"$1[REDACTED]")
  .replace(/\u001b\[[0-9;]*m/g,"")
  .slice(0,800).trim();
}
async function postLive(req){
 const claim=await runnerOf(req,false,true);
 const body=await req.json();
 const task_id=String(body.task_id||"").trim();
 const run_id=Number(body.run_id);
 const job_name=String(body.job_name||"").replace(/[^a-zA-Z0-9_-]/g,"_").slice(0,90);
 if(!/^book-[A-Za-z0-9_-]{5,80}$/.test(task_id)||
  !Number.isSafeInteger(run_id)||run_id<1||String(run_id)!==String(claim.run_id)||
  !job_name || !Array.isArray(body.lines)||body.lines.length>35)
  throw Object.assign(new Error("無效的即時日誌來源"),{status:400});
 const rows=body.lines.map(line=>({
  task_id,run_id,job_name,
  level:["warning","error"].includes(line?.level)?line.level:"info",
  message:redactLogLine(line?.message)
 })).filter(x=>x.message.length>0);
 if(!rows.length)return reply({ok:true,stored:0});
 const {error}=await admin.from("Audio_Live_Events").insert(rows);
 if(error)throw new Error("即時日誌暫存失敗");
 return reply({ok:true,stored:rows.length},202);
}
async function readLive(req){
 await userOf(req);
 const params=new URL(req.url).searchParams;
 const task_id=params.get("task_id")||"";
 const after=Number(params.get("after")||0);
 if(!/^book-[A-Za-z0-9_-]{5,80}$/.test(task_id)||
  !Number.isSafeInteger(after)||after<0)
  throw Object.assign(new Error("即時日誌查詢參數無效"),{status:400});
 let query=admin.from("Audio_Live_Events")
  .select("id,run_id,job_name,level,message,created_at")
  .eq("task_id",task_id).limit(100);
 if(after>0)query=query.gt("id",after).order("id",{ascending:true});
 else query=query.order("id",{ascending:false});
 const {data,error}=await query;
 if(error)throw new Error("取得即時日誌失敗");
 return reply({events:after>0?(data||[]):(data||[]).reverse()});
}

async function deleteTemporaryCover(req) {
 await runnerOf(req);
 const key=new URL(req.url).searchParams.get("key")||"";
 if(!/^[0-9a-f-]{36}[/][0-9a-f-]{36}[.]jpg$/.test(key))
  throw Object.assign(new Error("暫存封面路徑無效"),{status:400});
 // The permanent cover has already been stored in the GitHub book profile.
 const {error}=await admin.storage.from(buckets).remove([key]);
 if(error)throw new Error("清理臨時封面失敗");
 return reply({ok:true});
}
async function cleanupDuplicateArtifacts(req) {
 await runnerOf(req);
 const {count,error:checkError}=await admin.from("Audio_Assets")
  .select("id",{count:"exact",head:true});
 if(checkError||count!==0)throw Object.assign(
   new Error("尚有在用的檔案索引；拒絕清理"),{status:409});
 // Dedicated AUDIO artifact-staging bucket only; never touch manual covers.
 const bucket=admin.storage.from(ASSET_BUCKET);
 const paths=[];
 async function scan(dir,depth){
  if(depth>5)throw new Error("暫存檔路徑巢狀過深");
  let offset=0;
  while(true){
   const {data,error}=await bucket.list(dir,{limit:100,offset});
   if(error)throw new Error("列舉舊 AUDIO 暫存檔失敗");
   for(const item of data||[]){
    const name=dir?dir+"/"+item.name:item.name;
    if(item.id===null||item.id===undefined){
     await scan(name,depth+1);
    }else if(/^audio-(?:export|run|any|scrape|cover)/.test(item.name)&&
             /\\.(?:txt|zip)$/.test(item.name)) paths.push(name);
   }
   if((data||[]).length<100)break;
   offset+=100;
  }
 }
 await scan("",0);
 // Legacy orphaned files created by the older SU duplicate-upload path.
 // These three objects have no Audio_Assets reference (checked above).
 // Storage listing may omit the deprecated UUID folder layout.
 if(!paths.length){
  const orphaned=[
   "00000000-0000-0000-0000-000000000001/5/496eeae3-28ee-4474-9a3c-44b3fd7bd6b6/audio-export-5.zip",
   "00000000-0000-0000-0000-000000000001/3/31af3883-4a1f-4b10-8a61-b502199e0920/audio-run-45647370457-logs.txt",
   "00000000-0000-0000-0000-000000000001/2/bfd254ee-d97f-464f-852a-c6dad4c23ef3/audio-any-run-45647370457-artifact-15037553119.zip"
  ];
  paths.push(...orphaned);
 }
 for(let i=0;i<paths.length;i+=100){
  const {error}=await bucket.remove(paths.slice(i,i+100));
  if(error)throw new Error("無法移除舊 AUDIO 複製檔案");
 }
 return reply({ok:true,removed:paths.length});
}
async function downloadCover(req) {
 await runnerOf(req);
 const key=new URL(req.url).searchParams.get("key")||"";
 if(!/^[0-9a-f-]{36}[/][0-9a-f-]{36}[.]jpg$/.test(key)) throw Object.assign(new Error("封面名稱錯誤"),{status:400});
 const {data,error}=await admin.storage.from(buckets).download(key);
 if(error||!data)throw Object.assign(new Error("找不到封面"),{status:404});
 return new Response(data,{headers:{"Content-Type":"image/jpeg","Cache-Control":"no-store"}});
}
Deno.serve(async req=>{
 try {
  access(req);
  if(req.method==="OPTIONS")return new Response(null,{status:204,headers:{
   "Access-Control-Allow-Origin":ORIGIN,"Access-Control-Allow-Methods":"GET, POST, OPTIONS",
   "Access-Control-Allow-Headers":"authorization, apikey, content-type","Vary":"Origin"}});
  const path=new URL(req.url).pathname.split("/").pop();
  if(req.method==="POST"&&path==="submit")return await submit(req);
  if(req.method==="POST"&&path==="live_append")return await postLive(req);
  if(req.method==="GET"&&path==="live_events")return await readLive(req);
  if(req.method==="POST"&&path==="stage")return await stageAsset(req);
  if(req.method==="DELETE"&&path==="cover")return await deleteTemporaryCover(req);
  if(req.method==="POST"&&path==="cleanup_duplicates")return await cleanupDuplicateArtifacts(req);
  if(req.method==="GET"&&path==="assets")return await listAssets(req);
  if(req.method==="GET"&&path==="asset")return await getAsset(req);
  if(req.method==="GET"&&path==="cached_review")return await cachedReview(req);
  if(req.method==="GET"&&path==="status")return await statuses(req);
  if(req.method==="POST"&&path==="upload")return await coverUpload(req);
  if(req.method==="POST"&&path==="claim")return await claimCommands(req);
  if(req.method==="POST"&&path==="finish")return await finish(req);
  if(req.method==="GET"&&path==="cover")return await downloadCover(req);
  return reply({error:"找不到操作"},404);
 }catch(err){
  const status=Number(err?.status)||500;
  if(status>=500)console.error("AUDIO backend failure",err?.name||"Error");
  return reply({error:status>=500?"雲端服務暫時失敗，請稍後再試":String(err?.message||"操作失敗")},status);
 }
});
