"""Browser E2E against the LIVE deployed Pages site and unmocked queue.

Read-only. Never dispatch a job, write the queue, or store copyrighted chapter text.
"""
import json
import os
import shutil
import time
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

SITE = "https://hub-google.github.io/audiobook-generator/"
QUEUE = ("https://raw.githubusercontent.com/hub-google/audiobook-generator/"
         "automation-state/audiobook-queue.json")
TASK_ID = "book-20261125-fa954c09"
OUTPUT = Path("ui-test-screenshots")


def inspect_queue():
    response = requests.get(
        QUEUE, params={"check": str(time.time_ns())}, timeout=25,
        headers={"Cache-Control": "no-cache"})
    response.raise_for_status()
    queue = response.json()
    task = next((t for t in queue.get("queue", []) + queue.get("completed", [])
                 if t.get("task_id") == TASK_ID), None)
    assert task, "Real queue missing the expected book"
    assert task.get("status") == "needs_attention", ("Unexpected real task status", task.get("status"))
    stages = task.get("stages") or {}
    assert (stages.get("scrape") or {}).get("status") == "completed", "TXT not completed"
    assert (stages.get("cover") or {}).get("status") == "failed", "Cover failure not recorded"
    assert int(task.get("scrape_run_id") or 0) == 46339926340, "Wrong TXT run"
    assert int(task.get("cover_run_id") or 0) == 46339928887, "Wrong cover run"
    return queue.get("revision"), task


def inspect_site(browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="zh-TW")
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        response = page.goto(SITE + "?real_queue_e2e=" + str(time.time_ns()),
                             wait_until="domcontentloaded", timeout=60000)
        assert response and response.status == 200, "Live site did not return HTTP 200"
        selector = f'#queue-body tr[data-task-id="{TASK_ID}"]'
        page.locator(selector).wait_for(timeout=60000)
        row = page.locator(selector)
        status = row.locator(".status").first.inner_text()
        detail = row.locator("small").first.inner_text()
        assert status == "需要處理", f"Live site shows stale status {status!r}"
        assert "TXT ✓" in detail, f"Live site does not show TXT completed: {detail!r}"
        assert "封面 失敗" in detail, f"Live site does not show cover failure: {detail!r}"
        OUTPUT.mkdir(parents=True, exist_ok=True)
        row.scroll_into_view_if_needed()
        page.screenshot(path=str(OUTPUT / "audio-live-queue.png"), full_page=True)

        # Exercise the real read-only text review from the production queue.
        row.locator('input[type="checkbox"]').check()
        page.locator("#gui-text-review").click()
        page.locator("#review-dialog").wait_for(state="visible", timeout=12000)
        page.wait_for_function("""() => {
          const ok = document.querySelector('#review-load-status')?.textContent || '';
          const state = document.querySelector('#review-auto-status')?.textContent || '';
          return ok.includes('已讀取 GitHub') || state.includes('不可讀') || state.includes('載入失敗');
        }""", timeout=45000)
        loaded = page.locator("#review-load-status").inner_text()
        indicator = page.locator("#review-auto-status").inner_text()
        page.screenshot(path=str(OUTPUT / "audio-live-txt-review.png"), full_page=True)
        assert "已讀取 GitHub" in loaded, ("Real TXT review not loaded", loaded, indicator)
        assert not errors, ("Browser JavaScript errors", errors)
        page.locator("#review-cancel").click()
        page.locator("#review-dialog").wait_for(state="hidden", timeout=12000)

        # The cover has not been generated; show truthful failure rather than a fake success.
        page.locator("#gui-cover-review").click()
        page.locator("#review-dialog").wait_for(state="visible", timeout=12000)
        cover_status = page.locator("#review-auto-status").inner_text()
        assert "封面 Run #46339928887 失敗" in cover_status, cover_status
        assert "TXT 已完成" in cover_status, cover_status
        # The intro job SUCCEEDED and left a real GitHub stage cache; it must
        # be visible even when the later cover analysis FAILED.
        page.wait_for_function("""() => {
          const text=document.querySelector('#review-cover-analysis')?.textContent||'';
          return text.includes('已產出：Gemini 小說介紹（第一階段）');
        }""", timeout=20000)
        analysis = page.locator("#review-cover-analysis").inner_text()
        prompt = page.locator("#review-cover-prompt").inner_text()
        cover_img = page.locator("#review-cover-status").inner_text()
        assert "已產出：Gemini 小說介紹（第一階段）" in analysis, analysis
        assert "故事簡介" in analysis and "世界觀" in analysis, analysis
        assert "內容需人工核實" in analysis, "Missing provisional provenance warning"
        assert "HF Prompt 產生失敗" in prompt, prompt
        assert "小說介紹已載入" in cover_img, cover_img
        assert page.locator("#review-copy-prompt").is_disabled(), "Empty prompt must not be copyable"
        assert page.locator("#review-load-status").is_hidden(), "TXT loading notice must not appear inside cover-only review"
        assert "尚未載入" not in analysis and "尚未載入" not in prompt, "Misleading blank state"
        assert page.locator("#review-cover-analysis").evaluate(
            "(el) => el.getBoundingClientRect().height") > 200, "Real Gemini introduction did not render"
        page.locator("#gui-cover-prompt-tab").click()
        assert page.locator("#review-cover-prompt").is_visible(), "HF Prompt tab did not open"
        page.locator("#gui-cover-analysis-tab").click()
        assert page.locator("#review-cover-analysis").is_visible(), "Cover analysis tab did not open"
        page.screenshot(path=str(OUTPUT / "audio-live-cover-status.png"), full_page=True)
        print("LIVE_QUEUE_UI_PASS " + json.dumps({
            "page": page.url, "status": status, "detail": detail,
            "txt_review": loaded[:160], "cover_status": cover_status[:230],
            "analysis": analysis[:220], "prompt": prompt[:180],
            "javascript_errors": errors,
        }, ensure_ascii=False), flush=True)
        return {"queue": status, "txt": detail, "txt_review": "PASS", "cover": "FAILURE_SHOWN_CORRECTLY"}
    finally:
        try:
            OUTPUT.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(OUTPUT / "audio-live-final-state.png"), full_page=True)
        except Exception:
            pass
        page.close()


def main():
    revision, task = inspect_queue()
    binary = next((b for name in ("google-chrome", "chromium", "chromium-browser")
                   if (b := shutil.which(name))), None)
    assert binary, "No Chrome/Chromium executable found on GitHub runner"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True, executable_path=binary, args=["--no-sandbox"])
        try:
            result = inspect_site(browser)
        finally:
            browser.close()
    line = f"Live Pages browser E2E: PASS; queue revision {revision}; TXT completed; cover failure correctly displayed."
    print(line, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("\n### 真實 AUDIO 網站使用驗收（未使用模擬佇列）\n\n")
            out.write(f"- **結果：PASS**; queue revision {revision}\n")
            out.write("- TXT 成功／封面失敗／真實文字審核資料可載入／封面錯誤有正確提示\n")
            out.write("- 已實際在 Chromium 開啟正式網站，選取該本小說，點擊 TXT 審核、封面審核\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
