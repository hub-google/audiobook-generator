"""Audit visible and selectable AUDIO buttons in real Chromium, without GitHub navigation.

The browser runs against checked-out Pages assets and mocked network responses.
GitHub writes are never performed by this test. All navigation/popups are
recorded and treated as a hard regression, including reference links.
"""
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "docs" / "site"
OUTPUT = ROOT / "ui-test-screenshots"
REPORT = OUTPUT / "audio-button-audit.json"

STATE = {
    "schema_version": 3, "revision": 5, "queue": [
        {"task_id": "book-audit-paused", "book_title": "測試小說 A", "catalog_url": "https://czbooks.net/n/demo",
         "start_chapter": 1, "end_chapter": 3, "excluded_chapters": [], "status": "paused",
         "stages": {}, "chapter_title_overrides": {}, "chapter_order": []},
        {"task_id": "book-audit-review", "book_title": "測試小說 B", "catalog_url": "https://czbooks.net/n/review",
         "start_chapter": 1, "end_chapter": 3, "status": "waiting_review", "scrape_run_id": 12345,
         "cover_run_id": 12346, "stages": {"scrape": {"status": "completed"}, "cover": {"status": "completed"}}},
        {"task_id": "book-audit-running", "book_title": "測試小說 C", "catalog_url": "https://czbooks.net/n/run",
         "start_chapter": 1, "end_chapter": 3, "status": "running", "run_id": 67890,
         "stages": {"processing": {"status": "running"}}}
    ],
    "completed": [
        {"task_id": "book-audit-completed", "book_title": "測試小說 D", "catalog_url": "https://czbooks.net/n/completed",
         "start_chapter": 1, "end_chapter": 3, "status": "completed", "stages": {}},
        {"task_id": "book-audit-completed-long", "book_title": "這是一個特別長的測試小說名稱用於檢查已完成清單欄位不會位移", "catalog_url": "https://czbooks.net/n/long",
         "start_chapter": 1, "end_chapter": 300, "status": "completed", "stages": {}}
    ]
}

def main():
    browser_path = next((shutil.which(x) for x in ["google-chrome", "chromium", "chromium-browser"] if shutil.which(x)), None)
    if not browser_path:
        raise RuntimeError("Chromium not installed")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(port),
        "--bind", "127.0.0.1", "--directory", str(SITE)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(.4)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=browser_path,args=["--no-sandbox"])
            passed, skipped, errors, popped, navigated, submitted = [], [], [], [], [], []
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("popup", lambda p: popped.append(p.url))
            page.on("framenavigated",lambda frame: navigated.append(frame.url) if frame == page.main_frame else None)
            page.on("dialog",lambda dlg: dlg.accept())

            page.add_init_script("""window.__externalAttempts=[];
              window.open=(url)=>{window.__externalAttempts.push(String(url));return null};""")

            def github_mock(route):
                path=route.request.url
                if "/contents/audiobook-queue.json" in path:
                    obj={"content":base64.b64encode(json.dumps(STATE,ensure_ascii=False).encode()).decode(),"sha":"mock"}
                    route.fulfill(status=200,content_type="application/json",body=json.dumps(obj))
                elif "/contents/audiobook-book-profiles.json" in path:
                    obj={"content":base64.b64encode(b'{"schema_version":4,"revision":0,"books":{}}').decode(),"sha":"profiles"}
                    route.fulfill(status=200,content_type="application/json",body=json.dumps(obj))
                elif "/actions/runs" in path:
                    obj={"workflow_runs":[]} if path.endswith("/actions/runs?per_page=35") else {
                       "id":67890,"name":"測試執行","status":"completed","conclusion":"success","created_at":"2026-11-27T00:00:00Z"
                    }
                    route.fulfill(status=200,content_type="application/json",body=json.dumps(obj))
                else:
                    route.fulfill(status=404,content_type="application/json",body='{"message":"Mock Not Found"}')
            page.route("https://api.github.com/**",github_mock)
            page.route("https://raw.githubusercontent.com/**/audiobook-queue.json**",
                lambda route:route.fulfill(status=200,content_type="application/json",
                    body=json.dumps(STATE,ensure_ascii=False),
                    headers={"Access-Control-Allow-Origin":"*"}))
            page.route("**/full-novels.json",lambda route:route.fulfill(status=200,content_type="application/json",
                body=json.dumps({"novels":[{"title":"測試小說 A","author":"測試作者","catalog_url":"https://69shuba.com/book/123/"}]},ensure_ascii=False)))
            page.route("https://unapiwajmgqqtdkixaab.supabase.co/functions/v1/audio-novel-search**",
                lambda route:route.fulfill(status=200,content_type="application/json",
                    headers={"Access-Control-Allow-Origin":"*"},
                    body=json.dumps({"keyword":"測試","sources":[{"source_id":"czbooks","source_name":"小說狂人","status":"ok","results":[{"title":"測試小說 A"}]}],
                      "results":[{"source_id":"czbooks","title":"測試小說 A","author":"測試作者","catalog_url":"https://czbooks.net/n/demo"}]},ensure_ascii=False)))

            def command_mock(route):
                path=route.request.url.split("?",1)[0]
                if path.endswith("/submit"):
                    submitted.append(route.request.post_data_json)
                    data={"ok":True,"request":{"request_id":str(uuid.uuid4()),"status":"pending"}}
                    status=202
                elif path.endswith("/status"):
                    data={"requests":[]};status=200
                elif path.endswith("/upload"):
                    data={"cover_key":"00000000-0000-0000-0000-000000000001/00000000-0000-0000-0000-000000000002.jpg"}
                    status=200
                elif path.endswith("/asset"):
                    from urllib.parse import parse_qs,urlsplit
                    idx=parse_qs(urlsplit(route.request.url).query)["asset_id"][0]
                    content=b"PK" if idx=="101" else b"DATA"
                    route.fulfill(status=200,body=content,content_type="application/zip",
                                  headers={"Access-Control-Allow-Origin":"*"})
                    return
                else:
                    data={"error":"Unsupported mock"};status=404
                route.fulfill(status=status,content_type="application/json",
                    headers={"Access-Control-Allow-Origin":"*"},body=json.dumps(data))
            page.route("https://unapiwajmgqqtdkixaab.supabase.co/functions/v1/audio-web-commands/**",command_mock)
            page.route("https://github.com/**",lambda route:route.abort() if route.request.resource_type=="document" else route.continue_())
            page.goto(f"http://127.0.0.1:{port}/",wait_until="domcontentloaded",timeout=20000)
            page.locator("#queue-body tr").first.get_by_text("測試小說 A").wait_for(timeout=15000)
            assert page.locator("#audio-auth-dialog").count()==0
            assert page.evaluate("typeof window.audioAuth")=="undefined"
            multipart=page.evaluate("""async () => {
              const good=window.audioAssetGroups([
                {id:102,filename:"book.zip.part00002-of-00002",bytes:4},
                {id:101,filename:"book.zip.part00001-of-00002",bytes:2}
              ]);
              if(good.length!==1||good[0].parts[0].id!==101)throw Error("multipart sorting failed");
              let incomplete=false;
              try {
                window.audioAssetGroups([{id:101,filename:"book.zip.part00001-of-00002",bytes:2}]);
              }catch(e){incomplete=String(e.message).includes("未完整");}
              if(!incomplete)throw Error("incomplete multipart accepted");
              window.__storedBytes=[];
              window.showSaveFilePicker=async()=>({createWritable:async()=>({
                write:async blob=>window.__storedBytes.push(await blob.text()),
                close:async()=>{},abort:async()=>{}
              })});
              await window.audioSaveAssetGroup(good[0]);
              return window.__storedBytes.join("");
            }""")
            assert multipart=="PKDATA", "Browser did not rebuild ZIP parts in order"
            passed.append("multipart-zip-private-download")
            def verify_stayed(control):
                urls=page.evaluate("window.__externalAttempts")
                if urls: raise AssertionError(f"{control}: window.open called with {urls}")
                if popped: raise AssertionError(f"{control}: popup created {popped}")
                foreign=[x for x in navigated if urlparse(x).hostname not in ("127.0.0.1",)]
                if foreign: raise AssertionError(f"{control}: navigated to {foreign}")
            def attempt_button(selector, *, keep_dialog=False):
                locator=page.locator(selector).first
                if locator.count()==0:
                    skipped.append({"control":selector,"reason":"not rendered"});return
                if not locator.is_visible():
                    skipped.append({"control":selector,"reason":"hidden"});return
                if not locator.is_enabled():
                    skipped.append({"control":selector,"reason":"disabled"});return
                try:
                    locator.click(timeout=3500)
                    page.wait_for_timeout(80)
                    verify_stayed(selector)
                    passed.append(selector)
                except Exception as exc:
                    if "window.open" in str(exc) or "navigated" in str(exc) or "popup created" in str(exc):raise
                    skipped.append({"control":selector,"reason":str(exc).splitlines()[0][:140]})
                finally:
                    if not keep_dialog:
                        page.evaluate("""() => {
                           document.querySelectorAll("dialog[open]").forEach(d=>d.close());
                        }""")
            # Overview controls: register a pending selection first.
            attempt_button('#refresh-btn')
            attempt_button('#audio-operations-show')
            attempt_button('#dispatch-btn')
            page.locator("#queue-body tr").first.locator('input[type="checkbox"]').check()
            assert "HF：" in page.locator("#selected-task-status").inner_text()
            attempt_button("#selected-task-progress")
            attempt_button("#selected-task-edit")
            attempt_button("#gui-cover-review",keep_dialog=True)
            assert page.locator("#gui-cover-pane").is_visible()
            assert page.locator("#gui-replace-cover").is_enabled()
            attempt_button("#review-cancel")
            attempt_button("#gui-text-review",keep_dialog=True)
            assert page.locator("#gui-candidate-pane").is_visible()
            attempt_button("#review-cancel")

            for name in ["batch-up","batch-down","batch-pause","batch-resume",
                         "batch-complete","batch-delete","batch-export","batch-cover-btn"]:
                attempt_button("#"+name)
            attempt_button("#queue-invert")
            attempt_button("#queue-clear")
            page.locator("#queue-body tr").first.locator('input[type="checkbox"]').check()
            page.locator('[data-tab="create"]').click()
            attempt_button("#novel-search-go")  # empty query should fail locally, never navigate
            page.locator("#novel-search-keyword").fill("測試")
            attempt_button("#novel-search-go")
            page.locator("#novel-search-body tr").first.get_by_text("測試小說 A").wait_for(timeout=10000)
            for name in ["novel-search-select-all","novel-search-select-none"]:
                attempt_button("#"+name)
            attempt_button("#novel-search-select-all")
            attempt_button("#novel-search-stage")
            for name in ["novel-search-edit-one","novel-search-add-queue"]:
                attempt_button("#"+name)
            # The queue-add operation returns to the overview; reopen the create tab.
            page.locator('[data-tab="create"]').click()
            page.locator("#catalog-url").fill("https://czbooks.net/n/demo")
            page.locator("#source").select_option("czbooks")
            page.locator("#book-title").fill("驗收小說")
            attempt_button("#parse-btn")
            attempt_button("#draft-cover-information",keep_dialog=True)
            attempt_button("#draft-cover-info-copy",keep_dialog=True)
            attempt_button("#draft-cover-info-generate",keep_dialog=True)
            attempt_button("#draft-cover-info-close")
            attempt_button("#draft-manual-cover",keep_dialog=True)
            attempt_button("#manual-cover-close")
            attempt_button("#book-form-reset")
            page.locator("#catalog-url").fill("https://czbooks.net/n/demo")
            page.locator("#source").select_option("czbooks")
            page.locator("#book-title").fill("驗收小說")
            page.locator("#batch-urls").fill("驗收小說 | https://czbooks.net/n/demo | 1 | 3")
            attempt_button("#batch-btn")
            for name in ["rank-select-all","rank-select-none","rank-select-all","rank-copy","rank-add"]:
                attempt_button("#"+name)
            page.locator("#rank-sort").select_option("author")
            attempt_button("#rank-select-invert")
            page.locator("#rank-sort").select_option("rank")
            page.evaluate("""() => {
              parsedCatalog={
                catalog_url:"https://czbooks.net/n/demo",book_title:"測試小說 A",
                total_chapters:3,chapter_titles:["第 1 章","第 2 章","第 3 章"],
                chapter_parts:[{n:"1",d:"第 1 章",c:""},{n:"2",d:"第 2 章",c:""},{n:"3",d:"第 3 章",c:""}]
              };
              document.querySelector("#chapter-selection-tools").classList.remove("hidden");
            }""")
            page.locator("#start-chapter").fill("1")
            page.locator("#end-chapter").fill("3")
            page.locator("#excluded").fill("")
            page.locator("#chapter-order").evaluate("(node)=>node.value=\'\'")
            page.evaluate('chapterPickerMode="create"')
            attempt_button("#open-chapter-picker",keep_dialog=True)
            if not page.locator("#chapter-dialog").is_visible():
                problem=page.evaluate("""() => {
                  try { openChapterPicker("create"); return "Manual invocation succeeded"; }
                  catch (e) { return e.name + ": " + e.message; }
                }""")
                raise AssertionError("Chapter dialog not visible after click: "+str(problem))
            for name in ["chapter-all","chapter-none","chapter-invert","chapter-all",
                         "chapter-exclude-duplicates","chapter-sort-number",
                         "chapter-sort-original","chapter-move-up","chapter-move-down",
                         "chapter-prev","chapter-next"]:
                attempt_button("#"+name,keep_dialog=True)
            editor=page.locator('#chapter-list .chapter-item button:has-text("編輯")').first
            if editor.count() and editor.is_visible():
                editor.click()
                attempt_button("#chapter-edit-save",keep_dialog=True)
                editor=page.locator('#chapter-list .chapter-item button:has-text("編輯")').first
                editor.click()
                attempt_button("#chapter-edit-cancel",keep_dialog=True)
            page.evaluate("showChapterDuplicates(1)")
            attempt_button("#chapter-duplicates-close",keep_dialog=True)
            attempt_button("#chapter-picker-save")
            attempt_button("#open-chapter-picker",keep_dialog=True)
            attempt_button("#chapter-picker-cancel")
            page.locator("#publish-scheduled").check()
            for item in page.locator('button[data-publish-day]').all():
                try:
                    if item.is_visible() and item.is_enabled():
                        item.click(timeout=2500);verify_stayed("schedule-time preset")
                        passed.append("schedule-time preset")
                except Exception as exc:
                    skipped.append({"control":"schedule-time preset","reason":str(exc).splitlines()[0][:140]})
            page.locator("#start-chapter").fill("1")
            page.locator("#end-chapter").fill("3")
            attempt_button("#enqueue-btn")
            page.locator('[data-tab="runs"]').click()
            page.locator("#cloud-log-console").get_by_text("AUDIO 雲端日誌就緒").wait_for(timeout=10000)
            for control in ["cloud-log-refresh","cloud-log-copy","cloud-log-clear",
                            "cloud-log-pause","cloud-log-pause"]:
                attempt_button("#"+control)
            attempt_button('#refresh-btn')
            # The links must open the internal reference dialog, never Github.
            external_links=page.locator('a[href^="https://github.com/"]:visible')
            if external_links.count():
                link=external_links.first
                link.click(timeout=4000)
                assert page.locator("#audio-external-details").is_visible()
                verify_stayed("external GitHub link")
                page.locator("#audio-reference-close").click()
                passed.append("in-page Github link")
            page.locator('[data-tab="overview"]').click()
            page.locator("#gui-queue-completed-tab").click()
            assert page.locator("#gui-completed-pane").is_visible()
            assert not page.locator("#gui-pending-pane").is_visible()
            assert page.locator(".access-panel").count()==0
            for column in (1,4,5,9):
                a=page.locator("#completed-list tr").nth(0).locator("td").nth(column).bounding_box()
                b=page.locator("#completed-list tr").nth(1).locator("td").nth(column).bounding_box()
                assert abs(a["x"]-b["x"])<1 and abs(a["width"]-b["width"])<1, "Completed column moved with book title"
            page.screenshot(path=str(OUTPUT/"audio-completed-aligned.png"),full_page=True)
            completed=page.locator("#completed-list .completed-item").first
            if completed.count():
                completed.locator('input[type="checkbox"]').check()
                for name in ["batch-export-completed","batch-cover-completed","batch-restore"]:
                    attempt_button("#"+name)
                for name in ["成品下載","整包下載","移回佇列"]:
                    btn=completed.get_by_role("button",name=name).first
                    if btn.count() and btn.is_visible() and btn.is_enabled():
                        btn.click();page.wait_for_timeout(100)
                        verify_stayed("completed "+name)
                        passed.append("completed "+name)
                        page.evaluate('document.querySelectorAll("dialog[open]").forEach(d=>d.close())')
            page.locator("#gui-queue-pending-tab").click()
            assert page.locator("#gui-pending-pane").is_visible()
            attempt_button('#queue-body tr:first-child button:has-text("進度")',keep_dialog=True)
            attempt_button("#progress-refresh-now",keep_dialog=True)
            page.locator("#progress-log-search").fill("ERROR")
            assert page.locator("#progress-raw-log").count()==1
            attempt_button("#progress-close")
            attempt_button('#queue-body tr:first-child button:has-text("編輯")',keep_dialog=True)
            attempt_button("#edit-load-catalog",keep_dialog=True)
            attempt_button("#edit-cancel")
            attempt_button('#queue-body tr:first-child button:has-text("編輯")',keep_dialog=True)
            page.locator("#edit-name").fill("測試修改書名")
            attempt_button('#edit-form button[type="submit"]')
            attempt_button('#queue-body tr:nth-child(2) button:has-text("封面圖／Gemini／HF Prompt")',keep_dialog=True)
            attempt_button("#gui-cover-prompt-tab",keep_dialog=True)
            attempt_button("#gui-cover-analysis-tab",keep_dialog=True)
            attempt_button("#review-cancel")
            attempt_button('#queue-body tr:nth-child(2) button:has-text("文字清理／關鍵字審核")',keep_dialog=True)
            attempt_button("#gui-text-raw-tab",keep_dialog=True)
            attempt_button("#gui-text-candidates-tab",keep_dialog=True)
            attempt_button("#review-cancel")
            page.evaluate("window.openReview('book-audit-review')")
            attempt_button("#review-auto-load",keep_dialog=True)
            for name in ["review-select-visible","review-keep-visible","review-invert-visible"]:
                attempt_button("#"+name,keep_dialog=True)
            page.locator("#review-manual-pattern").fill("測試文字")
            attempt_button("#review-add-manual",keep_dialog=True)
            for name in ["review-first","review-middle","review-last",
                         "review-copy-prompt","review-save-only"]:
                attempt_button("#"+name,keep_dialog=True)
            attempt_button("#review-cancel")
            # Open manual cover: backend upload and command submission are mocked.
            attempt_button('#queue-body tr:first-child button:has-text("手動封面")')
            from io import BytesIO
            from PIL import Image
            jpeg = BytesIO()
            Image.new("RGB",(1440,800),(190,205,225)).save(jpeg,format="JPEG")
            page.locator("#queue-body tr").first.get_by_role("button",name="手動封面").click()
            page.locator("#manual-cover-file").set_input_files({
                "name":"test-cover.jpg","mimeType":"image/jpeg","buffer":jpeg.getvalue()})
            page.locator("#manual-cover-submit").wait_for(state="visible")
            page.wait_for_function("!document.querySelector('#manual-cover-submit').disabled",timeout=10000)
            attempt_button("#manual-cover-copy",keep_dialog=True)
            attempt_button("#manual-cover-download",keep_dialog=True)
            attempt_button("#manual-cover-submit")
            page.wait_for_timeout(300)
            verify_stayed("manual cover upload")
            # All actual queue mutations use the same internal API.
            assert any(x.get("op")=="manual_cover" for x in submitted), "Manual cover was not sent to backend"
            assert page.evaluate("Boolean(window.audioManualCoverPreview && window.audioManualCoverPreview("+json.dumps(STATE["queue"][0]["task_id"])+")?.url)"), "Uploaded cover preview was lost"
            page.evaluate("(id)=>window.openReview(id, \"cover\")",STATE["queue"][0]["task_id"])
            page.locator("#review-cover-preview").wait_for(state="visible")
            assert "等待" in page.locator("#review-cover-status").inner_text()
            page.screenshot(path=str(OUTPUT/"audio-manual-cover-upload-preview.png"),full_page=True)
            page.locator("#review-dialog").evaluate("(d)=>d.close()")
            page.locator('#queue-body tr').first.locator('input[type="checkbox"]').check()
            page.locator("#batch-cover-btn").click()
            attempt_button("#batch-cover-copy-current",keep_dialog=True)
            attempt_button("#batch-cover-copy-all",keep_dialog=True)
            attempt_button("#batch-cover-generate",keep_dialog=True)
            attempt_button("#batch-cover-close")
            page.wait_for_timeout(200)
            verify_stayed("batch-cover-generate")
            assert any(x.get("op")=="batch_cover_info" for x in submitted), "Cover research not queued"
            assert page.locator("#audio-auth-dialog").count()==0
            assert page.evaluate("typeof window.audioAuth")=="undefined"
            assert len(submitted)>0
            # Programmatic scan of every available inline action with accessible ID.
            all_ids=page.evaluate("""() => [...document.querySelectorAll("button[id]")].map(b=>({
               id:b.id,label:b.textContent.trim(),disabled:b.disabled,hidden:!(b.offsetWidth||b.offsetHeight)
            }))""")
            report={"tested_button_clicks":passed,"skipped":skipped,"buttons_in_dom":all_ids,
                    "backend_operations":[x.get("op") for x in submitted],
                    "popup_attempts":popped,"external_navigation":navigated,
                    "runtime_errors":errors}
            REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2))
            print("BUTTON_AUDIT:",json.dumps({
              "passed":passed,"skipped":skipped,"submitted":submitted,"errors":errors,
              "external":page.evaluate("window.__externalAttempts")
            },ensure_ascii=False)[:12000],flush=True)
            if errors: raise AssertionError("JS runtime errors: "+"; ".join(errors[:6]))
            verify_stayed("all browser controls")
            assert any(x.get("op") in ("enqueue","batch_add") for x in submitted), "Add to queue was not sent to backend"
            assert all(not str(x).startswith("http") for x in page.evaluate("window.__externalAttempts"))
            page.locator('[data-tab="create"]').click()
            page.screenshot(path=str(OUTPUT/"audio-all-buttons-audit-desktop.png"),full_page=True)
            phone=browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
            phone.route("https://api.github.com/**",github_mock)
            phone.goto(f"http://127.0.0.1:{port}/",wait_until="domcontentloaded",timeout=20000)
            phone.locator('[data-tab="create"]').click()
            phone.screenshot(path=str(OUTPUT/"audio-all-buttons-audit-mobile.png"),full_page=True)
            browser.close()
            print("AUDIO inline buttons checked:",len(passed),"skipped:",len(skipped),
                  "commands:",len(submitted),"popups:",len(popped))
    finally:
        server.terminate()

if __name__=="__main__":
    main()
