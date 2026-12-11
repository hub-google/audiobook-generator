"""Secure AUDIO site-command runner: only GitHub Actions obtains repository credentials.

Commands are submitted to the existing Edge Function and claimed
with a GitHub OIDC assertion scoped to this repo and workflow, not a shared
password. Queue/profile writes reuse the existing validated command handler.
"""
import os
import tempfile
import io
import re
import json
import base64
import zipfile
from pathlib import Path

import requests
from src.book_profiles import GitHubBookProfileStore, book_profile_id, update_book_profile
from src.cloud_queue import GitHubQueueStore
from src.cover_assets import normalize_manual_cover, upload_github_cover
from tools.audio_issue_command import api, apply_command, valid_id, valid_url
from tools.stage_audio_export import chunk_names, CHUNK_SIZE

# All commands remain in the site; GitHub OIDC verifies the processing workflow.
# Live integration smoke: download one existing tiny Artifact and its Run logs with protected staging.
# Regression: verify site-owned small bundle export dispatches and stages through GitHub OIDC.
# Live export regression after dependency fix: do not mutate real audiobook queue.
REPO = "lab-google/audiobook-generator"
EDGE = "https://unapiwajmgqqtdkixaab.supabase.co/functions/v1/audio-web-commands"


def runner_jwt():
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    glue = "&" if "?" in url else "?"
    response = requests.get(
        url + glue + "audience=audio-web-commands",
        headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]},
        timeout=20,
    )
    response.raise_for_status()
    return response.json()["value"]


def edge(method, path, *, payload=None, binary=False):
    # Fetch a fresh, short-lived OIDC token for every privileged exchange.
    response = requests.request(
        method, EDGE + path,
        headers={"Authorization": "Bearer " + runner_jwt(), "Accept": "application/json"},
        json=payload,
        timeout=75,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"AUDIO command service rejected {path} HTTP {response.status_code}")
    return response.content if binary else response.json()


def manual_cover(data, issue_number, token):
    task_id = valid_id(data.get("task_id"))
    key = str(data.get("cover_key") or "")
    if len(key) > 180 or not key.endswith(".jpg") or ".." in key:
        raise ValueError("Invalid cover storage key")
    state, _ = GitHubQueueStore(REPO, token).load()
    task = next((t for t in state.get("queue", []) if t.get("task_id") == task_id), None)
    if task is None or task.get("workflow_phase") not in ("queued", "preflight", None):
        raise ValueError("Task missing or no longer allows cover replacement")
    if task.get("status") in ("processing", "running", "completed"):
        raise ValueError("Cover already locked for video production")
    from urllib.parse import quote
    jpeg = edge("GET", "/cover?key=" + quote(key, safe=""), binary=True)
    if not jpeg.startswith(b"\xff\xd8") or len(jpeg) > 10_000_000:
        raise ValueError("Invalid cover image")
    with tempfile.TemporaryDirectory(prefix="audio-web-cover-") as folder:
        raw = Path(folder) / "upload.jpg"
        processed = Path(folder) / "master_cover.jpg"
        raw.write_bytes(jpeg)
        details = normalize_manual_cover(raw, processed)
        cloud = upload_github_cover(processed, book_profile_id(task["catalog_url"]), REPO, token)
    record = {"source": "manual_upload", **cloud, **details}
    profile_store = GitHubBookProfileStore(REPO, token)
    profile_store.mutate(
        lambda profiles: update_book_profile(
            profiles, task["catalog_url"], task["book_title"], manual_cover=record
        ),
        f"AUDIO manual cover web command #{issue_number}",
    )
    saved, _ = profile_store.load()
    persisted = saved.get("books", {}).get(book_profile_id(task["catalog_url"]), {}).get("manual_cover", {})
    if persisted != record:
        raise RuntimeError("Manual cover profile readback does not match the stored cover")
    print(f"[MANUAL_COVER_SAVED] {record['remote_path']} | {record['blob_sha']}", flush=True)
    try:
        edge("DELETE", "/cover?key=" + quote(key, safe=""))
        print("[AUDIO STORAGE] Temporary manual cover removed after GitHub commit")
    except Exception as error:
        print("[AUDIO STORAGE] Cover cleanup could not complete: " + type(error).__name__)
    # The dispatcher reconciles the latest verified profile and replaces only
    # the obsolete cover Run, retaining the completed TXT artifact.
    api("POST", "actions/workflows/queue-dispatcher.yml/dispatches", token, REPO,
        json={"ref": "main", "inputs": {"force_retry": "false"}})
    return "手動封面已寫入小說設定，已提交任務調度"


def _valid_task_run(task_id, run_id, token):
    """Only fetch assets from Runs attached to an existing AUDIO queue task."""
    valid_id(task_id)
    if not isinstance(run_id, int) or not (0 < run_id < 10**15):
        raise ValueError("Invalid GitHub Run ID")
    state, _ = GitHubQueueStore(REPO, token).load()
    task = next((t for t in state.get("queue", []) + state.get("completed", [])
                 if t.get("task_id") == task_id), None)
    if not task:
        raise ValueError("The book is no longer in the AUDIO queue")
    allowed = {
        int(t[key]) for t in [task]
        for key in ("run_id", "scrape_run_id", "cover_run_id", "processing_run_id")
        if str(t.get(key) or "").isdigit() and int(t[key]) > 0
    }
    for row in task.get("run_history") or []:
        if str(row.get("run_id") or "").isdigit():
            allowed.add(int(row["run_id"]))
    for item in task.get("stages", {}).values():
        if isinstance(item, dict) and str(item.get("run_id") or "").isdigit():
            allowed.add(int(item["run_id"]))
    if run_id not in allowed:
        raise PermissionError("Run does not belong to the selected AUDIO book")
    return task


def fetch_artifact(row, token):
    """Validate an original GitHub Artifact without moving bytes to Supabase."""
    payload=row["payload"]
    task_id=valid_id(payload.get("task_id"))
    run_id=payload.get("run_id")
    if not isinstance(run_id,int):
        raise ValueError("Invalid Run ID")
    _valid_task_run(task_id,run_id,token)
    kind=payload.get("kind")
    if kind not in ("scrape","cover","export","any"):
        raise ValueError("Invalid Artifact category")
    prefix={
        "scrape":"scrape-review-"+task_id,
        "cover":"cover-review-"+task_id,
        "export":"audiobook-",
        "any":"",
    }[kind]
    info=api("GET",f"actions/runs/{run_id}/artifacts?per_page=100",token,REPO)
    matching=[x for x in info.get("artifacts") or [] if not x.get("expired")
              and (payload.get("artifact_id") is None or x.get("id")==payload["artifact_id"])
              and str(x.get("name") or "").startswith(prefix)]
    if not matching:
        raise ValueError("Original GitHub Artifact absent or expired")
    item=matching[0]
    return (f"原始 GitHub Artifact：{item.get('name')}（Run {run_id}，"
            f"Artifact ID {item['id']}）。不會複製到 Supabase Storage。"
            f"GitHub：https://github.com/{REPO}/actions/runs/{run_id}")


def fetch_logs(row, token):
    """Log archives stay with GitHub Actions; never stage them in Supabase."""
    payload=row["payload"]
    task_id=valid_id(payload.get("task_id"))
    run_id=payload.get("run_id")
    if not isinstance(run_id,int):
        raise ValueError("Invalid Run ID")
    _valid_task_run(task_id,run_id,token)
    return f"GitHub 原始 Run 日誌：https://github.com/{REPO}/actions/runs/{run_id}"



def _draft_cover_data(values):
    url=valid_url(values.get("catalog_url"))
    title=str(values.get("book_title") or "").strip()
    if not title or len(title)>160:
        raise ValueError("Draft cover requires a real book title")
    return url,title


def manual_cover_prequeue(row, token):
    values=row["payload"]
    url,title=_draft_cover_data(values)
    key=str(values.get("cover_key") or "")
    if len(key)>180 or not re.fullmatch(r"[0-9a-f-]{36}/[0-9a-f-]{36}\.jpg",key):
        raise ValueError("Invalid draft cover key")
    from urllib.parse import quote
    content=edge("GET","/cover?key="+quote(key,safe=""),binary=True)
    if not content.startswith(b"\xff\xd8") or len(content)>10_000_000:
        raise ValueError("Invalid JPEG")
    with tempfile.TemporaryDirectory(prefix="audio-draft-cover-") as folder:
        raw=Path(folder)/"input.jpg"
        final=Path(folder)/"master_cover.jpg"
        raw.write_bytes(content)
        details=normalize_manual_cover(raw,final)
        cloud=upload_github_cover(final,book_profile_id(url),REPO,token)
    record={"source":"manual_upload",**cloud,**details}
    GitHubBookProfileStore(REPO,token).mutate(
        lambda profiles: update_book_profile(profiles,url,title,manual_cover=record),
        "AUDIO prequeue manual cover for "+title[:70],
    )
    try:
        edge("DELETE", "/cover?key=" + quote(key, safe=""))
        print("[AUDIO STORAGE] Temporary prequeue cover removed after GitHub commit")
    except Exception as error:
        print("[AUDIO STORAGE] Cover cleanup could not complete: " + type(error).__name__)
    return "已為《"+title+"》儲存封面；新增小說後會自動沿用"


def cover_info_prequeue(row, token):
    url,title=_draft_cover_data(row["payload"])
    from src.metadata_gen import build_cover_information
    path="cover-information/"+book_profile_id(url)+".json"
    force=bool(row["payload"].get("force"))
    cached=None
    if not force:
        try:
            remote=api("GET","contents/"+path+"?ref=automation-state",token,REPO)
            cached=json.loads(base64.b64decode(remote["content"]).decode("utf-8"))
        except (RuntimeError,KeyError,ValueError):
            cached=None
    if isinstance(cached,dict) and cached.get("prompt"):
        result=cached
    else:
        result=build_cover_information(title,catalog_url=url)
        if not isinstance(result,dict) or not result.get("prompt"):
            raise RuntimeError("Gemini metadata did not return a usable Prompt")
        contents=json.dumps(result,ensure_ascii=False,indent=2).encode("utf-8")
        sha=None
        try:
            existing=api("GET","contents/"+path+"?ref=automation-state",token,REPO)
            sha=existing.get("sha")
        except RuntimeError:
            pass
        body={"message":"AUDIO store verified cover information for "+title[:60],
              "content":base64.b64encode(contents).decode("ascii"),"branch":"automation-state"}
        if sha:body["sha"]=sha
        api("PUT","contents/"+path,token,REPO,json=body)
    return "已取得《"+title+"》封面資訊，已在 GitHub automation-state 儲存："+path


def process(row, gh_token):
    request_number = 1_000_000_000 + int(row["id"])
    op = row["op"]
    values = row["payload"]
    if not isinstance(values, dict):
        raise ValueError("Invalid operation data")
    if op == "manual_cover":
        return manual_cover(values, request_number, gh_token)
    if op == "fetch_artifact":
        return fetch_artifact(row, gh_token)
    if op == "fetch_logs":
        return fetch_logs(row, gh_token)
    if op == "manual_cover_prequeue":
        return manual_cover_prequeue(row, gh_token)
    if op == "cover_info_prequeue":
        return cover_info_prequeue(row, gh_token)
    store = GitHubQueueStore(REPO, gh_token)
    profiles = GitHubBookProfileStore(REPO, gh_token)
    message, dispatch = apply_command(
        {"version": 1, "op": op, "data": values},
        store, profiles, request_number, gh_token, REPO,
    )
    if dispatch:
        api(
            "POST", "actions/workflows/queue-dispatcher.yml/dispatches", gh_token, REPO,
            json={"ref": "main", "inputs": {"force_retry": "false"}},
        )
    return message


def public_command_error(exc):
    """Give a useful, secret-free reason in AUDIO instead of a bare class name."""
    message = str(exc)
    code = re.search(r"\bHTTP\s+(401|403|429|500|502|503|504)\b", message)
    status = code.group(1) if code else ""
    if "Gemini" in message:
        if status in ("429", "500", "502", "503", "504"):
            return f"封面 Gemini 暫時無法服務（HTTP {status}），請稍後重新執行"
        if "來源不足" in message or "insufficient_source" in message:
            return "封面故事資料不足，Gemini 拒絕產生無根據的封面；請先補充故事介紹"
        return "封面 Gemini 資訊產生失敗，請確認小說介紹及模型狀態"
    if status in ("401", "403", "429") and (
        "Source" in type(exc).__name__ or "來源" in message or "Crawler" in message
    ):
        return f"來源網站拒絕存取（HTTP {status}）；該章節未抓取，請改用可存取來源或稍後重試"
    if "SourceAccessError" in type(exc).__name__:
        return "小說來源網站拒絕存取；未成功取得完整章節"
    if "SourceParseError" in type(exc).__name__:
        return "來源網站目錄或章節格式無法解析；請檢查來源網址"
    if isinstance(exc, requests.exceptions.Timeout):
        return "雲端讀取逾時，請在 AUDIO 重新操作"
    if isinstance(exc, ValueError):
        # Values are untrusted: never echo a submitted URL, token or payload.
        return f"操作資料驗證失敗（{type(exc).__name__}）；請檢查輸入設定"
    return f"後端操作失敗（{type(exc).__name__}）；請在 AUDIO 查看本次操作狀態"


def _step_summary(line):
    """Internal Actions diagnostics; never write command payloads or credentials."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def main():
    token = os.environ["GITHUB_TOKEN"]
    rows = edge("POST", "/claim", payload={}).get("commands") or []
    print(f"AUDIO web runner: {len(rows)} claim(s); processing queued site requests")
    _step_summary(f"## AUDIO 站內操作：領取 {len(rows)} 筆待辦")
    failed = 0
    for row in rows:
        job_id = row["id"]
        try:
            outcome = process(row, token)
            edge("POST", "/finish", payload={"id": job_id, "ok": True, "result": outcome})
            print(f"Command #{job_id}: completed {row['op']}")
            _step_summary(f"- 成功：指令 #{job_id}（{row['op']}）")
        except Exception as exc:
            failed += 1
            safe_error = public_command_error(exc)
            print(f"Command #{job_id}: failed {row['op']} ({safe_error})")
            _step_summary(f"- 失敗：指令 #{job_id}（{row['op']}）｜{safe_error}")
            try:
                edge("POST", "/finish", payload={
                    "id": job_id, "ok": False, "result": "",
                    "error": safe_error[:200],
                })
            except Exception:
                print("Could not acknowledge failed operation; it will be retried")
    if failed:
        raise SystemExit(f"{failed} AUDIO site command(s) failed")


if __name__ == "__main__":
    main()

# AUDIO smoke: a no-login `ping` request must be claimed via OIDC without changing the book queue.
