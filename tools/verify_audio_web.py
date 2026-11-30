"""Browser smoke test and screenshots for the actual GitHub Pages web console."""
import contextlib
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "docs/site"
OUTPUT = ROOT / "ui-test-screenshots"


def main():
    browser_bin = next((path for name in ("google-chrome", "chromium", "chromium-browser")
                        if (path := shutil.which(name))), None)
    if not browser_bin:
        raise RuntimeError("Chrome/Chromium not available for UI smoke test")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(SITE)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        time.sleep(0.5)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=browser_bin,
                                                 args=["--no-sandbox"])
            errors = []
            desktop = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
            desktop.on("pageerror", lambda error: errors.append(str(error)))
            # Mock GitHub only inside the local browser so task editing and
            # review can be exercised without a real PAT or modifying production.
            state = {
                "schema_version": 3, "revision": 1,
                "updated_at": "2026-11-27T00:00:00Z", "completed": [],
                "queue": [
                    {"task_id": "book-smoke-queued", "book_title": "原創測試小說",
                     "catalog_url": "https://czbooks.net/n/demo", "start_chapter": 1,
                     "end_chapter": 3, "excluded_chapters": [],
                     "chapter_title_overrides": {}, "chapter_order": [],
                     "status": "paused", "stages": {}},
                    {"task_id": "book-smoke-review", "book_title": "封面審核測試",
                     "catalog_url": "https://czbooks.net/n/demo-review",
                     "start_chapter": 1, "end_chapter": 2,
                     "status": "waiting_review", "scrape_run_id": 123456,
                     "cover_run_id": 123457,
                     "stages": {"scrape": {"status": "completed"},
                                "cover": {"status": "completed"}},
                     "ad_review": {"status": "pending"}},
                    {"task_id": "book-smoke-running", "book_title": "執行中測試",
                     "catalog_url": "https://czbooks.net/n/demo-running", "start_chapter": 1,
                     "end_chapter": 2, "run_id": 24680,
                     "status": "running", "stages": {"processing": {"status": "running"}}},
                ]
            }
            mock_writes = []
            def github_mock(route):
                request = route.request
                if request.url.endswith("/user"):
                    result = {"login": "audio-ui-smoke"}
                    status = 200
                elif "/contents/audiobook-queue.json" in request.url:
                    if request.method == "PUT":
                        payload = request.post_data_json
                        updated = json.loads(base64.b64decode(payload["content"]))
                        state.clear()
                        state.update(updated)
                        mock_writes.append(updated)
                        result = {"content": {"sha": "mock-sha"}}
                    else:
                        result = {"content": base64.b64encode(
                            json.dumps(state, ensure_ascii=False).encode()).decode(),
                            "sha": "mock-sha"}
                    status = 200
                elif "/contents/audiobook-book-profiles.json" in request.url:
                    sample_profiles={"schema_version":4,"revision":1,"books":{"mockbook":{
                        "catalog_url":"https://czbooks.net/n/demo",
                        "book_title":"原創測試小說",
                        "cleaner_remove_patterns":["歷史廣告"],"duplicate_detection":{},
                        "chapter_title_overrides":{},"chapter_normalized_number_overrides":{}
                    },"mock-review":{"catalog_url":"https://czbooks.net/n/demo-review",
                       "book_title":"封面審核測試","cleaner_remove_patterns":["已儲存廣告詞"]}}}
                    result={"content":base64.b64encode(
                        json.dumps(sample_profiles,ensure_ascii=False).encode()).decode(),
                        "sha":"mock-profile-sha"}
                    status=200
                elif request.url.endswith("/actions/runs?per_page=35"):
                    result = {"workflow_runs": []}
                    status = 200
                elif request.url.endswith("/actions/runs/24680"):
                    result = {"id": 24680, "status": "in_progress"}
                    status = 200
                elif request.url.endswith("/actions/runs/24680/cancel"):
                    route.fulfill(status=202, body="")
                    return
                elif "/actions/workflows/" in request.url and request.method == "POST":
                    route.fulfill(status=204, body="")
                    return
                else:
                    result = {"message": "Not available in smoke environment"}
                    status = 404
                route.fulfill(status=status, content_type="application/json",
                              body=json.dumps(result, ensure_ascii=False))
            desktop.route("https://api.github.com/**", github_mock)
            # Initial queue load must use the public raw JSON without a REST API quota.
            desktop.route("https://raw.githubusercontent.com/**/audiobook-queue.json**",
                lambda route: route.fulfill(
                    status=200, content_type="application/json",
                    headers={"Access-Control-Allow-Origin": "*"},
                    body=json.dumps(state, ensure_ascii=False)))
            desktop.route("**/full-novels.json", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"novels":[
                    {"rank":1,"title":"完本示例甲","author":"測試甲","category":"玄幻","latest_chapter":"第100章",
                     "catalog_url":"https://69shuba.com/book/111/"},
                    {"rank":2,"title":"完本示例乙","author":"測試乙","category":"都市","latest_chapter":"第200章",
                     "catalog_url":"https://69shuba.com/book/222/"}
                ]}, ensure_ascii=False)))

            desktop.on("dialog", lambda dialog: dialog.accept())
            desktop.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded", timeout=20000)
            assert desktop.title() == "AUDIO · 有聲小說製作平台"
            assert desktop.locator("#overview").is_visible()
            assert desktop.locator(".access-panel").count()==0
            assert desktop.locator("#audio-auth-dialog").count()==0
            assert desktop.evaluate("typeof window.audioAuth")=="undefined"
            assert desktop.locator("#connection-pill").count() == 1
            assert desktop.evaluate("formatPublish('2026-12-01T10:00:00Z')") == "2026-12-01T18:00"
            assert desktop.evaluate("publishValue('2026-12-01T18:00')") == "2026-12-01T18:00:00+08:00"
            assert desktop.evaluate("() => {try{publishValue('2026-02-30T18:00');return false;}catch{return true;}}") is True
            desktop.screenshot(path=str(OUTPUT / "audio-dashboard-desktop.png"), full_page=True)
            desktop.locator("#queue-body tr").first.get_by_role("button", name="進度").wait_for()
            assert desktop.locator("#queue-body tr").first.get_by_role("button", name="進度").is_enabled()
            desktop.locator('#queue-body tr').first.locator('input[type="checkbox"]').check()
            desktop.locator("#batch-cover-btn").click()
            assert desktop.locator("#batch-cover-dialog").is_visible()
            assert desktop.locator("#batch-cover-book-list button").count() == 1
            desktop.locator("#batch-cover-close").click()
            desktop.route("https://raw.githubusercontent.com/**/audiobook-queue.json**",
                lambda route:route.fulfill(
                    status=200,content_type="application/json",
                    headers={"Access-Control-Allow-Origin":"*"},
                    body=json.dumps(state,ensure_ascii=False)))
            desktop.locator("#queue-body tr").first.get_by_role("button", name="進度").click()
            assert desktop.locator("#progress-dialog").is_visible()
            desktop.locator("#progress-refresh-now").click()
            desktop.get_by_text("最近同步：",exact=False).wait_for(timeout=8000)
            assert "原創測試小說" in desktop.locator("#progress-detail").inner_text()
            desktop.locator("#progress-close").click()

            desktop.evaluate("queue.revision=0")
            assert desktop.evaluate("syncOverviewQueue()") is True
            assert desktop.locator("#count-queued").inner_text() == "1"
            desktop.locator('[data-tab="create"]').click()
            assert desktop.locator("#create").is_visible()
            assert desktop.locator("#source option").count() == 9
            desktop.locator("#rank-body tr").first.get_by_text("完本示例甲").wait_for()
            desktop.locator("#rank-search").fill("完本示例乙")
            assert desktop.locator("#rank-body tr").count() == 1
            desktop.locator("#rank-body tr").first.locator("input[type=checkbox]").check()
            assert desktop.locator("#rank-copy").is_enabled()
            desktop.locator("#rank-search").fill("")
            desktop.locator("#source").select_option("czbooks")
            desktop.locator("#catalog-url").fill("https://czbooks.net/n/demo")
            desktop.locator("#book-title").fill("驗收示範")
            desktop.locator("#start-chapter").fill("1")
            desktop.locator("#end-chapter").fill("10")
            desktop.screenshot(path=str(OUTPUT / "audio-create-desktop.png"), full_page=True)
            # Real Chromium proof: opening saved final/draft prompts uses zero Gemini calls.
            # The GitHub cache HTTP responses below are fixtures, never paid AI output.
            cache_state = {"final": "missing", "draft": "saved"}
            cache_requests = []
            desktop.on("request", lambda req: cache_requests.append(req.url)
                       if "audio-web-commands/submit" in req.url else None)
            saved_prompt = {
                "prompt": "Original persisted cover prompt for Chromium cache regression",
                "analysis": {"世界觀": "示範虛構故事"},
                "story_facts": [], "visual_brief": {"genre": "fantasy"},
            }
            source_url = "https://czbooks.net/n/demo"
            def mock_final_cover(route):
                if cache_state["final"] == "error":
                    route.fulfill(status=503, body="GitHub unavailable")
                elif cache_state["final"] == "saved":
                    value = {**saved_prompt, "_audio_cache": {
                        "catalog_url": source_url, "book_title": "驗收示範"}}
                    route.fulfill(status=200, content_type="application/json",
                                  headers={"Access-Control-Allow-Origin": "*"},
                                  body=json.dumps(value, ensure_ascii=False))
                else:
                    route.fulfill(status=404, body="Not found")
            def mock_draft_cover(route):
                if cache_state["draft"] == "error":
                    route.fulfill(status=503, body="GitHub unavailable")
                elif cache_state["draft"] == "saved":
                    value = {"_audio_stage": {
                        "schema_version": 1, "stage": "draft",
                        "catalog_url": source_url, "book_title": "驗收示範"},
                        "data": saved_prompt}
                    route.fulfill(status=200, content_type="application/json",
                                  headers={"Access-Control-Allow-Origin": "*"},
                                  body=json.dumps(value, ensure_ascii=False))
                else:
                    route.fulfill(status=404, body="Not found")
            desktop.route("https://raw.githubusercontent.com/**/cover-information/**", mock_final_cover)
            desktop.route("https://raw.githubusercontent.com/**/cover-stages/**/draft.json*", mock_draft_cover)
            for i in range(2):
                desktop.locator("#draft-cover-information").click()
                desktop.get_by_text("已載入先前保存的 Prompt 草稿", exact=False).wait_for(timeout=15000)
                assert "Original persisted cover prompt" in desktop.locator("#draft-cover-info-prompt").inner_text()
                if i == 1:
                    desktop.screenshot(path=str(OUTPUT / "audio-prompt-draft-reopen-zero-gemini.png"), full_page=True)
                desktop.locator("#draft-cover-info-close").click()
            cache_state["final"] = "saved"
            desktop.locator("#draft-cover-information").click()
            desktop.get_by_text("已讀取 GitHub 已審核的封面 Prompt", exact=False).wait_for(timeout=15000)
            desktop.screenshot(path=str(OUTPUT / "audio-prompt-final-cache-zero-gemini.png"), full_page=True)
            desktop.locator("#draft-cover-info-close").click()
            cache_state["final"] = "error"
            desktop.locator("#draft-cover-information").click()
            desktop.get_by_text("已禁止重新產生", exact=False).wait_for(timeout=15000)
            desktop.locator("#draft-cover-info-generate").click()
            assert not cache_requests, ("Cache view or failed cache read triggered Gemini", cache_requests)
            desktop.screenshot(path=str(OUTPUT / "audio-prompt-cache-error-blocked.png"), full_page=True)
            desktop.locator("#draft-cover-info-close").click()
            desktop.unroute("https://raw.githubusercontent.com/**/cover-information/**", mock_final_cover)
            desktop.unroute("https://raw.githubusercontent.com/**/cover-stages/**/draft.json*", mock_draft_cover)
            desktop.locator('[data-tab="overview"]').click()
            assert desktop.locator("#token").count() == 0
            assert desktop.locator("#connection-pill").count() == 1
            desktop.evaluate("""() => {
              window.__issueUrls=[];
              window.open=()=>({
                opener:null,
                location:{replace(url){window.__issueUrls.push({
                  url:String(url),stack:(new Error()).stack
                });}},
                close(){}
              });
            }""")
            # Same-page queue backend; no GitHub tabs or privileged browser credentials.
            requests_seen = []
            def command_mock(route):
                import uuid
                path = route.request.url.split("?",1)[0]
                if path.endswith("/submit"):
                    body = route.request.post_data_json
                    requests_seen.append(body)
                    result = {"ok":True,"request":{"request_id":str(uuid.uuid4()),"status":"pending"}}
                    code = 202
                elif path.endswith("/status"):
                    result = {"requests":[]}
                    code = 200
                elif path.endswith("/upload"):
                    result = {"ok":True,"cover_key":"00000000-0000-0000-0000-000000000001/00000000-0000-0000-0000-000000000002.jpg"}
                    code = 200
                else:
                    result = {"error":"Not mocked"}
                    code = 404
                route.fulfill(status=code,content_type="application/json",
                              headers={"Access-Control-Allow-Origin":"*"},
                              body=json.dumps(result,ensure_ascii=False))
            desktop.route("https://unapiwajmgqqtdkixaab.supabase.co/functions/v1/audio-web-commands/**", command_mock)
            desktop.evaluate("""() => {
              window.__webCommands=[];
              const original=window.fetch.bind(window);
              window.fetch=(url,options={})=>{
                if(String(url).includes("audio-web-commands/submit"))
                  window.__webCommands.push(JSON.parse(options.body).op);
                return original(url,options);
              };
            }""")
            desktop.locator('[data-tab="create"]').click()
            # Nine-site search and multi-selection are exercised in Chromium.
            def search_mock(route):
                result={"keyword":"詭秘之主",
                        "sources":[{"source_id":"shuba69","status":"ok",
                                    "results":[{"title":"詭秘之主"}]},
                                   {"source_id":"czbooks","status":"ok",
                                    "results":[{"title":"詭秘之主"}]}],
                        "results":[
                            {"source_id":"shuba69","title":"詭秘之主",
                             "author":"愛潛水的烏賊",
                             "catalog_url":"https://69shuba.com/book/123/"},
                            {"source_id":"czbooks","title":"詭秘之主",
                             "author":"愛潛水的烏賊",
                             "catalog_url":"https://czbooks.net/n/demo"},
                        ]}
                route.fulfill(status=200,content_type="application/json",
                              headers={"Access-Control-Allow-Origin":"*"},
                              body=json.dumps(result,ensure_ascii=False))
            desktop.route("https://unapiwajmgqqtdkixaab.supabase.co/functions/v1/audio-novel-search**", search_mock)
            assert desktop.locator("#novel-search-source option").count() == 10
            desktop.locator("#novel-search-keyword").fill("詭秘之主")
            desktop.locator("#novel-search-go").click()
            desktop.locator("#novel-search-body tr").first.get_by_text("詭秘之主").wait_for(timeout=20000)
            assert desktop.evaluate("window.__issueUrls") == [], "搜尋不可開啟 GitHub Issue"
            assert desktop.locator("#novel-search-status").inner_text().startswith("搜尋完成")
            assert desktop.locator("#novel-search-body tr").count() == 2
            desktop.locator("#novel-search-select-all").click()
            desktop.locator("#novel-search-stage").click()
            assert desktop.locator("#novel-search-staged-list .staged-item").count() == 2
            assert desktop.evaluate("window.__issueUrls") == [], "加入待新增清單不可開新分頁"
            desktop.screenshot(path=str(OUTPUT / "audio-search-multiselect-desktop.png"),full_page=True)
            # Configure one selected book while staging is still visible.
            desktop.locator("#novel-search-edit-one").click()
            assert desktop.locator("#book-title").input_value() == "詭秘之主"
            assert desktop.locator("#catalog-url").input_value() == "https://69shuba.com/book/123/"
            desktop.locator("#novel-search-add-queue").click()
            desktop.wait_for_function("window.__webCommands.includes('batch_add')",timeout=15000)
            assert desktop.evaluate("window.__issueUrls") == [], "批次新增不得開啟外部視窗"
            # A book must appear immediately as submitted, not disappear while Actions is queued.
            assert desktop.locator("#audio-submitted-books").is_visible()
            # One of the two URLs is already in the mocked official queue; don't duplicate it.
            assert desktop.evaluate("JSON.parse(sessionStorage.getItem('audio-submitted-books-v1')).length") == 2
            assert desktop.locator("#audio-submitted-list .audio-submitted-item").count() == 1
            assert "詭秘之主" in desktop.locator("#audio-submitted-list").inner_text()
            assert "等待後端處理" in desktop.locator("#audio-submitted-list").inner_text()
            desktop.screenshot(path=str(OUTPUT / "audio-submitted-queue-desktop.png"), full_page=True)
            desktop.locator('[data-tab="create"]').click()
            # Reset the single-book form for the independent catalog-editor check.
            desktop.locator("#source").select_option("czbooks")
            desktop.locator("#catalog-url").fill("https://czbooks.net/n/demo")
            desktop.locator("#book-title").fill("驗收示範")
            # Exercise the real catalog response path: desktop defaults to the full book.
            desktop.locator("#start-chapter").fill("2")
            desktop.locator("#end-chapter").fill("3")
            desktop.locator("#excluded").fill("2")
            desktop.locator("details.advanced summary").click()
            desktop.locator("#title-overrides").fill("2 | 舊小說")
            desktop.locator("#number-overrides").fill("2 | 8")
            desktop.locator("#chapter-order").fill("3")
            desktop.locator("#renumber").uncheck()
            catalog_preview = {
                "requested_url": "https://czbooks.net/n/demo",
                "catalog_url": "https://czbooks.net/n/demo",
                "book_title": "全書驗收", "total_chapters": 120,
                "chapter_titles": [f"第{i}章" for i in range(1, 121)],
                "chapter_parts": [{"n": str(i), "d": f"第{i}章", "name": "", "c": ""}
                                  for i in range(1, 121)],
            }
            desktop.route("https://raw.githubusercontent.com/**/web-previews/**", lambda route: route.fulfill(
                status=200, content_type="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
                body=json.dumps(catalog_preview, ensure_ascii=False)))
            desktop.locator("#parse-btn").click()
            desktop.get_by_text("完整目錄解析成功，共 120 章").wait_for(timeout=15000)
            assert desktop.locator("#start-chapter").input_value() == "1"
            assert desktop.locator("#end-chapter").input_value() == "120"
            assert desktop.locator("#renumber").is_checked()
            for field in ("excluded", "title-overrides", "number-overrides", "chapter-order"):
                assert desktop.locator("#"+field).input_value() == ""
            desktop.evaluate("window.__issueUrls=[]")
            desktop.locator("#start-chapter").fill("1")
            desktop.locator("#end-chapter").fill("3")
            desktop.evaluate("""() => {
                parsedCatalog = {
                    catalog_url: "https://czbooks.net/n/demo",
                    book_title: "驗收小說", total_chapters: 3,
                    chapter_titles: ["第一章 開始", "第二章 進行", "第三章 開始"],
                    chapter_parts: [
                        {n:"1",d:"第一章",c:"開始"},
                        {n:"2",d:"第二章",c:"進行"},
                        {n:"3",d:"第三章",c:"開始"}
                    ]
                };
                document.querySelector("#chapter-selection-tools").classList.remove("hidden");
            }""")
            desktop.locator("#open-chapter-picker").click()
            assert desktop.locator("#chapter-dialog").is_visible()
            assert desktop.locator("#chapter-list .chapter-item").count() == 3
            desktop.locator("#duplicate-only").check()
            assert desktop.locator("#chapter-list .chapter-item").count() == 2
            desktop.locator("#duplicate-only").uncheck()
            desktop.locator("#chapter-list .chapter-item").nth(1).locator('input[aria-label="製作 UUID 2"]').uncheck()
            desktop.locator("#chapter-list .chapter-item").first.get_by_role("button",name="編輯").click()
            assert desktop.locator("#chapter-edit-dialog").is_visible()
            desktop.locator("#chapter-edit-name").fill("新的章節名稱")
            desktop.locator("#chapter-edit-number").fill("1.5")
            desktop.locator("#chapter-edit-save").click()
            assert "1 | 1.5" in desktop.locator("#number-overrides").input_value()
            desktop.locator("#chapter-picker-save").click()
            assert desktop.locator("#excluded").input_value() == "2"
            assert desktop.locator("#book-form").evaluate("(el) => el.checkValidity()"), "Create form is incomplete"
            desktop.locator("#book-form button[type=submit]").click()
            desktop.wait_for_function("window.__webCommands.includes('enqueue')",timeout=15000)
            assert desktop.evaluate("window.__issueUrls") == [], "新增小說不得開 GitHub"
            desktop.locator('[data-tab="overview"]').click()
            desktop.locator("#queue-body tr").first.get_by_role("button", name="編輯").click()
            assert desktop.locator("#edit-dialog").is_visible()
            assert desktop.locator("#edit-order").input_value() == ""
            desktop.locator("#edit-load-catalog").click()
            desktop.get_by_text("已載入完整目錄，共 120 章").wait_for(timeout=16000)
            assert desktop.locator("#edit-cleaner").input_value() == "歷史廣告"
            assert desktop.locator("#chapter-dialog").is_visible()
            assert desktop.locator("#chapter-list .chapter-item").count() == 120
            desktop.screenshot(path=str(OUTPUT / "audio-edit-chapter-picker.png"), full_page=True)
            desktop.locator("#chapter-list .chapter-item").nth(1).locator('input[aria-label="製作 UUID 2"]').uncheck()
            desktop.locator("#chapter-picker-save").click()
            assert desktop.locator("#edit-excluded").input_value() == "2"
            assert desktop.locator("#excluded").input_value() == "2"
            desktop.locator("#edit-name").fill("原創測試新版")
            desktop.locator("#edit-cleaner").fill("廣告字串")
            desktop.locator("#edit-titles").fill("1 | 第一章 原創內容")
            desktop.screenshot(path=str(OUTPUT / "audio-task-editor.png"), full_page=True)
            desktop.locator("#edit-form button[type=submit]").click()
            desktop.locator("#edit-dialog").wait_for(state="hidden")
            desktop.wait_for_function("window.__webCommands.includes('edit')",timeout=15000)
            assert desktop.evaluate("window.__issueUrls") == []
            desktop.locator("#queue-body tr").nth(1).locator('input[type="checkbox"]').check()
            desktop.locator("#queue-body tr").first.locator('input[type="checkbox"]').uncheck()
            desktop.locator("#gui-cover-review").click()
            assert desktop.locator("#gui-cover-pane").is_visible()
            assert not desktop.locator("#gui-candidate-pane").is_visible()
            desktop.locator("#gui-cover-prompt-tab").click()
            assert desktop.locator("#gui-cover-prompt-panel").is_visible()
            desktop.screenshot(path=str(OUTPUT / "audio-gui-cover-window.png"),full_page=True)
            desktop.locator("#review-cancel").click()
            desktop.locator("#gui-text-review").click()
            assert desktop.locator("#gui-candidate-pane").is_visible()
            assert not desktop.locator("#gui-cover-pane").is_visible()
            assert desktop.locator("#review-auto-load").inner_text() == "重新載入"
            assert not desktop.locator("#review-drop-zone").is_visible(), "Original GUI never shows upload-first ZIP instructions"
            assert not desktop.locator("#review-report-file").is_visible(), "Manual Artifact import must not be a visible primary flow"
            desktop.wait_for_function("document.querySelector('#review-patterns').value.includes('已儲存廣告詞')",timeout=10000)
            desktop.screenshot(path=str(OUTPUT / "audio-original-gui-text-review.png"), full_page=True)
            desktop.locator("#gui-text-raw-tab").click()
            assert desktop.locator("#gui-raw-pane").is_visible()
            desktop.locator("#review-manage-patterns").click()
            assert desktop.locator("#gui-candidate-pane").is_visible(), "Keyword manager must return to candidate settings"
            assert not desktop.locator("#gui-raw-pane").is_visible()
            desktop.locator("#review-cancel").click()
            # A combined review must load available TXT without demanding an unfinished cover.
            # This is a browser-level simulation only; not a production Artifact E2E.
            desktop.evaluate("""() => {
              window.__reviewPartialRequests=[];
              window.__previousGitHubReview=window.audioGitHubReview;
              window.audioGitHubReview=async (id,run,kind) => {
                window.__reviewPartialRequests.push({id,run,kind});
                return null; // Simulate a missing GitHub preview; preserve direct-index read path.
              };
              queue.queue.find(t=>t.task_id==="book-smoke-review").cover_run_id=null;
              window.openReview("book-smoke-review");
            }""")
            desktop.wait_for_function("window.__reviewPartialRequests.length > 0")
            partial=desktop.evaluate("window.__reviewPartialRequests")
            assert [x["kind"] for x in partial] == ["scrape"], partial
            desktop.wait_for_function("!document.querySelector('#review-auto-load').disabled")
            assert desktop.locator("#review-cover-preview").is_hidden()
            desktop.locator("#review-cancel").click()
            desktop.evaluate("""() => {
              queue.queue.find(t=>t.task_id==="book-smoke-review").cover_run_id=123457;
              window.audioGitHubReview=window.__previousGitHubReview;
            }""")
            # Retain security regression coverage for the backwards-compatible combined dialog.
            desktop.evaluate("window.openReview('book-smoke-review')")
            assert desktop.locator("#review-dialog").is_visible()
            review_sample={
                "schema_version":1,"artifact_role":"ad_review_candidates",
                "task_id":"book-smoke-review","worker_id":-1,
                "raw_fingerprint":"a"*64,"chapters":[1],
                "chapter_texts":{"1":"第一章 開始\n本段為測試廣告。接下來是故事。"},
                "candidates":[{"text":"本段為測試廣告","kind":"廣告","count":1,
                               "score":1,"reason":"測試廣告候選","affected_chapters":[1],"samples":["本段為測試廣告。接下來是故事。"]},
                              {"text":"獨立候選文字","kind":"分類專屬標籤","count":2,
                               "score":0.4,"reason":"中性分析原因","affected_chapters":[1],"samples":[]}],
            }
            desktop.locator("#review-report-file").set_input_files({
                "name":"ad-candidates-full-book.json","mimeType":"application/json",
                "buffer":json.dumps(review_sample,ensure_ascii=False).encode("utf-8"),
            })
            desktop.get_by_text("已核對任務 book-smoke-review").wait_for()
            # Combined review shows Raw/Clean and candidate columns at once (no visible tab).
            text_stats=desktop.locator("#review-text-stats").inner_text()
            expected_raw=len(review_sample["chapter_texts"]["1"].strip())
            assert f"Raw {expected_raw} 字" in text_stats, text_stats
            assert "Clean " in text_stats and "約清除 " in text_stats
            # H04 parity: desktop search checks candidate text, kind AND reason.
            desktop.locator("#review-search").fill("分類專屬標籤")
            assert desktop.locator("#review-candidates tbody tr").count() == 1
            assert "獨立候選文字" in desktop.locator("#review-candidates").inner_text()
            desktop.locator("#review-search").fill("")
            # Desktop GUI appends previously saved removal patterns not found in the fresh report.
            desktop.wait_for_function(
                "document.querySelector('#review-patterns').value.includes('已儲存廣告詞') && "
                "document.querySelectorAll('#review-candidates tbody tr').length === 3",
                timeout=10000,
            )
            assert "已儲存廣告詞" in desktop.locator("#review-candidates").inner_text()
            # Verify real browser-side ZIP + cover Manifest SHA-256 inspection.
            import io
            import zipfile
            import hashlib
            from PIL import Image
            cover_png=io.BytesIO()
            Image.new("RGB",(128,72),(67,116,176)).save(cover_png,format="JPEG")
            cover_bytes=cover_png.getvalue()
            prompt_bytes=json.dumps({
                "book_title":"封面審核測試",
                "prompt":"A minimal original cover description",
                "brief":{"synopsis":"A short original story"},
            },ensure_ascii=False).encode("utf-8")
            cover_manifest={
                "schema_version":1,"artifact_role":"cover_preflight",
                "task_id":"book-smoke-review",
                "cover_sha256":hashlib.sha256(cover_bytes).hexdigest(),
                "prompt_sha256":hashlib.sha256(prompt_bytes).hexdigest(),
            }
            def make_cover_zip(image_bytes,manifest):
                buf=io.BytesIO()
                with zipfile.ZipFile(buf,"w",compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr("Workspace/demo/Cover/master_cover.jpg",image_bytes)
                    archive.writestr("Workspace/demo/Cover/master_cover_prompt.json",prompt_bytes)
                    archive.writestr("Workspace/demo/Cover/cover-preflight-manifest.json",
                                     json.dumps(manifest,ensure_ascii=False).encode("utf-8"))
                return buf.getvalue()
            valid_cover_zip=make_cover_zip(cover_bytes,cover_manifest)
            desktop.locator("#review-drop-files").set_input_files([{
                "name":"cover-review-book-smoke-review.zip",
                "mimeType":"application/zip","buffer":valid_cover_zip}])
            desktop.get_by_text("已核對封面任務 book-smoke-review").wait_for(timeout=8000)
            assert desktop.locator("#review-cover-preview").is_visible()
            assert "A minimal original cover" in desktop.locator("#review-cover-prompt").inner_text()
            tampered_zip=make_cover_zip(cover_bytes+b"tampered",cover_manifest)
            desktop.locator("#review-drop-files").set_input_files([{
                "name":"cover-review-tampered.zip",
                "mimeType":"application/zip","buffer":tampered_zip}])
            desktop.get_by_text("封面或 Prompt 的 SHA-256 驗證失敗",exact=False).wait_for(timeout=8000)
            assert desktop.locator("#review-cover-preview").is_visible()
            desktop.screenshot(path=str(OUTPUT / "audio-review-rejected-tampering.png"),full_page=True)
            # ZIP-bomb protection checks the uncompressed size from the central directory.
            fake_size=bytearray(valid_cover_zip)
            central=fake_size.find(b"PK\x01\x02")
            assert central >= 0
            import struct
            struct.pack_into("<I",fake_size,central+24,200_000_000)
            desktop.locator("#review-drop-files").set_input_files([{
                "name":"cover-review-oversized.zip",
                "mimeType":"application/zip","buffer":bytes(fake_size)}])
            desktop.get_by_text("ZIP 單一檔案過大",exact=False).wait_for(timeout=8000)
            # Leave the acceptance screenshot with a validated, correct cover.
            desktop.locator("#review-drop-files").set_input_files([{
                "name":"cover-review-book-smoke-review.zip",
                "mimeType":"application/zip","buffer":valid_cover_zip}])
            desktop.get_by_text("已載入 TXT 0 份、封面 1 份",exact=False).wait_for(timeout=8000)
            assert "本段為測試廣告" in desktop.locator("#review-raw").inner_text()
            desktop.locator("#review-patterns").fill("本段為測試廣告")
            assert "本段為測試廣告" not in desktop.locator("#review-clean").inner_text()
            desktop.locator("#review-candidates tbody tr").first.locator("td").nth(2).click()
            assert "影響章節：1" in desktop.locator("#gui-review-context").inner_text()
            assert "本段為測試廣告。接下來是故事。" in desktop.locator("#gui-review-context").inner_text()
            desktop.locator("#gui-edit-selected").click()
            assert desktop.locator("#review-edit-panel").is_visible()
            desktop.locator("#review-edit-value").fill("修訂廣告內容")
            desktop.locator("#review-edit-save").click()
            assert not desktop.locator("#review-edit-panel").is_visible()
            assert desktop.locator("#review-patterns").input_value() == "修訂廣告內容"
            assert desktop.locator("#review-candidates tbody tr").first.get_by_text("修訂廣告內容").count() == 1
            desktop.locator("#review-manual-pattern").fill("另外手動刪除")
            desktop.locator("#review-add-manual").click()
            assert "另外手動刪除" in desktop.locator("#review-patterns").input_value()
            desktop.screenshot(path=str(OUTPUT / "audio-review-editor.png"), full_page=True)
            desktop.locator("#review-form button[type=submit]").click()
            desktop.locator("#review-dialog").wait_for(state="hidden")
            desktop.wait_for_function("window.__webCommands.includes('review')",timeout=15000)
            desktop.locator("#queue-body tr").first.get_by_role("button", name="成品下載").click()
            desktop.wait_for_function("window.__webCommands.includes('export_artifacts')",timeout=15000)
            assert not desktop.locator("#progress-dialog").is_visible(), "成品下載不得誤開查看進度"
            desktop.locator("#queue-body tr").first.get_by_role("button", name="進度").click()
            assert desktop.locator("#progress-dialog").is_visible()
            assert "原創測試小說" in desktop.locator("#progress-detail").inner_text()
            desktop.locator("#progress-close").click()
            desktop.locator("#queue-body tr").nth(2).get_by_role(
                "button", name="取消本次 Run").click()
            desktop.wait_for_function("window.__webCommands.includes('cancel')",timeout=15000)
            desktop.locator("#queue-body tr").first.get_by_role(
                "button", name="標為已完成").click()
            desktop.wait_for_function("window.__webCommands.includes('complete')",timeout=15000)
            # Large chapter operations are posted directly to the protected backend.
            command_id=desktop.evaluate("""async () => {
              const sample=Array.from({length:8000},(_,i)=>i+1);
              const id=await window.audioIssueAction("ping",{chapters:sample},"大型章節測試");
              return {id,opened:window.__issueUrls.length};
            }""")
            assert command_id["id"] and command_id["opened"] == 0
            assert any(entry.get("op") == "ping" and
                len(entry.get("data",{}).get("chapters",[])) == 8000
                for entry in requests_seen), "Complete chapter payload never reached backend"
            assert not mock_writes, "Pages must not send a privileged GitHub API PUT"
            desktop.locator('[data-tab="runs"]').click()
            assert desktop.locator("#runs").is_visible()
            # No login or off-site action links in the default workflow.
            assert desktop.locator('#runs a[href*="github.com"]:visible').count() == 0 or \
                   desktop.locator('#runs a[href*="github.com"]:visible').count() == desktop.locator('#runs-body a[href*="github.com"]:visible').count()
            # The reference dialog must intercept a dynamic Run link as well.
            desktop.evaluate("""() => {
              const anchor=document.createElement('a');
              anchor.id='audio-run-link-smoke';
              anchor.href='https://github.com/hub-google/audiobook-generator/actions/runs/12345';
              anchor.textContent='測試站內 Run 資訊';
              document.querySelector('#runs').append(anchor);
            }""")
            desktop.locator("#audio-run-link-smoke").click()
            assert desktop.locator("#audio-external-details").is_visible(), "外部連結應在站內顯示"
            assert desktop.evaluate("window.__issueUrls") == []
            desktop.locator("#audio-reference-close").click()
            desktop.evaluate("document.getElementById('audio-run-link-smoke').remove()")
            mobile = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=1,
                                      is_mobile=True, has_touch=True)
            mobile.on("pageerror", lambda error: errors.append(str(error)))
            # Validate populated queue controls on mobile, not merely a disconnected shell.
            mobile.route("https://api.github.com/**", github_mock)
            mobile.route("https://raw.githubusercontent.com/**/audiobook-queue.json**",
                lambda route: route.fulfill(
                    status=200, content_type="application/json",
                    headers={"Access-Control-Allow-Origin": "*"},
                    body=json.dumps(state, ensure_ascii=False)))
            mobile.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded", timeout=20000)
            mobile.locator("#queue-body tr").first.get_by_text("原創測試小說").wait_for()
            assert mobile.locator("#queue-body tr").count() == 3
            assert mobile.locator("#count-queued").inner_text() == "1"
            # Every task status and action must fit the phone viewport without
            # sideways scrolling or clipping the rightmost table columns.
            bounds=mobile.locator("#queue-body tr").first.bounding_box()
            assert bounds is not None and bounds["x"]>=0
            assert bounds["x"]+bounds["width"]<=391
            assert mobile.locator("#queue-body tr").nth(2).get_by_role(
                "button",name="取消本次 Run").is_visible()
            mobile.screenshot(path=str(OUTPUT / "audio-dashboard-mobile.png"), full_page=True)
            assert mobile.locator('[data-tab="create"]').is_visible()
            mobile.locator('[data-tab="create"]').click()
            assert mobile.locator("#create").is_visible()
            if errors:
                raise AssertionError("Browser JavaScript errors: " + "; ".join(errors[:3]))
            browser.close()
        print("UI smoke test passed: tabs, nine sites, form fields, desktop and mobile screenshots")
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    main()
