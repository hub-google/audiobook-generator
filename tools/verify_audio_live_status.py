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
    assert (task.get("stages", {}).get("scrape") or {}).get("status") == "completed", "TXT not completed"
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
        # The real queue is mutable. Never hard-code yesterday's status or Run ID.
        expected = page.evaluate("""id => {
          const task=(queue.queue||[]).concat(queue.completed||[]).find(t=>t.task_id===id);
          if(!task)return null;
          return {status:statusName(task.status),
                  scrape:stageBadge(task,'scrape'),
                  cover:stageBadge(task,'cover'),
                  cover_run_id:task.cover_run_id||null};
        }""", TASK_ID)
        assert expected, "Book is not present in the browser's loaded queue"
        assert status == expected["status"], ("UI displayed stale task status", status, expected)
        assert "TXT " + expected["scrape"] in detail, (detail, expected)
        assert "封面 " + expected["cover"] in detail, (detail, expected)
        OUTPUT.mkdir(parents=True, exist_ok=True)
        row.scroll_into_view_if_needed()
        page.screenshot(path=str(OUTPUT / "audio-live-queue.png"), full_page=True)

        row.locator('input[type="checkbox"]').check()
        page.locator("#gui-text-review").click()
        page.locator("#review-dialog").wait_for(state="visible", timeout=12000)
        page.wait_for_function("""() => {
          const ok=document.querySelector('#review-load-status')?.textContent||'';
          const state=document.querySelector('#review-auto-status')?.textContent||'';
          return ok.includes('已讀取 GitHub') || state.includes('不可讀') ||
                 state.includes('載入失敗');
        }""", timeout=45000)
        loaded = page.locator("#review-load-status").inner_text()
        indicator = page.locator("#review-auto-status").inner_text()
        page.screenshot(path=str(OUTPUT / "audio-live-txt-review.png"), full_page=True)
        assert "已讀取 GitHub" in loaded, ("Real TXT review not loaded", loaded, indicator)
        assert not errors, ("Browser JavaScript errors", errors)
        page.locator("#review-cancel").click()
        page.locator("#review-dialog").wait_for(state="hidden", timeout=12000)

        page.locator("#gui-cover-review").click()
        page.locator("#review-dialog").wait_for(state="visible", timeout=12000)
        cover_status = page.locator("#review-auto-status").inner_text()
        # The cover may be running, failed, or ready during this live check.
        # Report what is actually shown without asserting a stale run number.
        if expected["cover"] != "✓":
            page.wait_for_function("""() => {
              const v=document.querySelector('#review-cover-analysis')?.textContent||'';
              return v.includes('已產出：Gemini 小說介紹') ||
                     v.includes('封面分析') || v.includes('尚未') || v.includes('失敗');
            }""", timeout=25000)
        # For this known novel, the final original-chapter-reviewed HF prompt
        # must now be available in the deployed website without a Gemini run.
        page.wait_for_function("""() => {
          const prompt=document.querySelector('#review-cover-prompt')?.textContent||'';
          const analysis=document.querySelector('#review-cover-analysis')?.textContent||'';
          return prompt.startsWith('Create a high-impact viral Chinese web-novel') &&
                 prompt.includes('GENRE AND STORY:') &&
                 prompt.includes('MAIN CHARACTER:') &&
                 prompt.includes('STORY ICON:') &&
                 prompt.includes('STRICT OUTPUT:') &&
                 analysis.includes('原文章節核對');
        }""", timeout=45000)
        analysis = page.locator("#review-cover-analysis").inner_text()
        prompt = page.locator("#review-cover-prompt").inner_text()
        assert "大筒木十六夜" in analysis, "Wrong novel identity in source-verified analysis"
        assert len(prompt) > 3000, "Incomplete official viral-v1 HF prompt"
        assert r"\\n" not in analysis, "Literal backslash-n in source-verified analysis"
        assert not errors, ("Browser JavaScript errors", errors)
        page.locator("#gui-cover-prompt-tab").click()
        page.screenshot(path=str(OUTPUT / "audio-live-hf-prompt-ready.png"), full_page=True)
        assert page.locator("#review-cover-prompt").is_visible(), "Prompt tab did not open"
        page.locator("#gui-cover-analysis-tab").click()
        assert page.locator("#review-cover-analysis").is_visible(), "Cover analysis tab did not open"
        page.screenshot(path=str(OUTPUT / "audio-live-cover-status.png"), full_page=True)
        assert not errors, ("Browser JavaScript errors", errors)
        print("LIVE_QUEUE_UI_PASS " + json.dumps({
            "page": page.url, "status": status, "detail": detail,
            "txt_review": loaded[:160], "cover_status": cover_status[:230],
            "analysis": analysis[:220], "prompt": prompt[:180],
            "javascript_errors": errors,
        }, ensure_ascii=False), flush=True)
        return {"queue": status, "txt": detail, "txt_review": "PASS",
                "cover": expected["cover"]}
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
    line = f"Live Pages browser E2E: PASS; queue revision {revision}; TXT completed; cover status accurately displayed."
    print(line, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("\n### 真實 AUDIO 網站使用驗收（未使用模擬佇列）\n\n")
            out.write(f"- **結果：PASS**; queue revision {revision}\n")
            out.write("- TXT 成功／真實文字審核資料可載入／封面與佇列狀態相符\n")
            out.write("- 已實際在 Chromium 開啟正式網站，選取該本小說，點擊 TXT 審核、封面審核\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
