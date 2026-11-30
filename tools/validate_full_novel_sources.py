"""Read and validate one complete novel per source; emit metadata, never reproduce text.

Source checks are independent of Gemini, cover generation, TTS and YouTube.
Only validated full-book coverage counts as a success.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from src.artifact_validation import validate_text
from src.catalog_parser import parse_catalog
from src.crawler import fetch_chapter_text
from src.raw_text_normalizer import normalize_scraped_text
from src.sources import SourceAccessError

NOVELS = {
    "hjwzw": "https://tw.hjwzw.com/Book/1889",
    "shuba69": "https://69shuba.com/book/88746/",
    "czbooks": "https://czbooks.net/n/c37492",
    "twkan": "https://www.twkan.cc/book/5xqpGOcl46z9RzbASUJWgx.html",
    "sixk": "https://www.6ksu.app/novel/5050292.html",
    "xszj": "https://xszj.tw/book/491274",
    "metanovel": "https://m.metanovel.org/book/480384",
    "moon17": "https://www.17moon.com/book/8Kk/",
    "book8": "https://8book.com/novelbooks/168909/",
}


def classify(exc):
    message = str(exc)
    for status in ("400", "401", "403", "404", "429", "502", "503", "504"):
        if "HTTP " + status in message:
            return "HTTP_" + status
    if "too short" in message:
        return "INCOMPLETE_CHAPTER"
    if "anti-bot" in message.lower() or "captcha" in message.lower():
        return "ACCESS_CHALLENGE"
    return type(exc).__name__


def run(source_id, *, only=None):
    started = time.monotonic()
    result = {
        "source": source_id, "catalog_url": NOVELS[source_id],
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "FAIL", "expected": 0, "attempted": 0,
        "validated": 0, "failures": [], "chapters": [], "reason": "",
        "mode": "targeted" if only else "full_book",
    }
    try:
        parsed = parse_catalog(NOVELS[source_id])
        chapters = parsed["chapters"]
        result.update(book_title=parsed["book_title"], expected=len(chapters))
        if not chapters:
            raise ValueError("Source catalog has no chapters")
        indices = [i for i in only if 1 <= i <= len(chapters)] if only else list(range(1, len(chapters) + 1))
        if only and len(indices) != len(only):
            raise ValueError("Requested chapter outside the catalog")
        consecutive_blocks = 0
        with tempfile.TemporaryDirectory(prefix="audio-crawl-check-") as temp:
            path = Path(temp) / "test-chapter.txt"
            for idx in indices:
                url = chapters[idx - 1]
                info = {"index": idx, "url": url}
                result["attempted"] += 1
                last_error = None
                for attempt in range(2):
                    try:
                        title, body = fetch_chapter_text(url, source_id=source_id, timeout=25)
                        normalized = normalize_scraped_text(title + "\n\n" + body)
                        path.write_text(normalized, encoding="utf-8")
                        # The production crawler uses this same validator.
                        validate_text(str(path), clean=False)
                        if not body.strip():
                            raise ValueError("Empty chapter body")
                        info.update(status="PASS",
                                    chars=len(body.strip()),
                                    sha256=hashlib.sha256(normalized.encode("utf-8")).hexdigest())
                        result["validated"] += 1
                        consecutive_blocks = 0
                        break
                    except Exception as error:
                        last_error = error
                        category = classify(error)
                        if category in ("HTTP_400", "HTTP_401", "HTTP_403", "HTTP_429", "HTTP_404"):
                            break  # Site denial / absent chapter: do not hammer the origin.
                        if attempt == 0:
                            time.sleep(1.5)
                else:
                    pass
                if info.get("status") != "PASS":
                    info.update(status="FAIL", category=classify(last_error),
                                error=str(last_error)[:300])
                    result["failures"].append(info)
                    consecutive_blocks = consecutive_blocks + 1 if isinstance(last_error, SourceAccessError) else 0
                result["chapters"].append(info)
                if idx in (40, 71, 157) or result["attempted"] % 25 == 0:
                    print(f"[{source_id}] {result['attempted']}/{len(indices)}: {info['status']} chapter={idx} "
                          f"validated={result['validated']} failures={len(result['failures'])}", flush=True)
                if info.get("category") in ("HTTP_400", "HTTP_401", "HTTP_403", "HTTP_429"):
                    # The website explicitly rejected the request. Do not try
                    # another 4-5 chapters just to recreate the same denial.
                    result["reason"] = (f"Origin restricted requests at chapter {idx} "
                                        f"({info['category']}); stopped to respect the site")
                    break
                if consecutive_blocks >= 5:
                    result["reason"] = "Repeated origin access denials; stopped to respect website"
                    break
        if not result["failures"] and result["attempted"] == len(indices):
            result["status"] = "PASS"
        elif not result["reason"]:
            result["reason"] = "Some chapters failed strict body validation"
    except Exception as exc:
        result["reason"] = f"{type(exc).__name__}: {exc}"
    result["elapsed_seconds"] = round(time.monotonic() - started, 2)
    result["finished_at"] = datetime.now(timezone.utc).isoformat()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", choices=NOVELS)
    parser.add_argument("--chapters", help="Comma-separated 1-based indices to probe before full-run")
    args = parser.parse_args()
    only = [int(x) for x in args.chapters.split(",") if x.strip()] if args.chapters else None
    result = run(args.source, only=only)
    Path("source-full-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
    line = (f"| {args.source} | {result.get('book_title', '—')} | "
            f"{result['validated']}/{result['expected']} | {len(result['failures'])} | "
            f"{result['elapsed_seconds']} | {result['status']} |")
    print(json.dumps({k: v for k, v in result.items() if k != "chapters"},
                     ensure_ascii=False, indent=2), flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as file:
            file.write("## 全本抓文驗證\n\n| 來源 | 書籍 | 有效章數/目錄章數 | 失敗章數 | 秒數 | 結果 |\n"
                       "|---|---|---:|---:|---:|---|\n" + line + "\n\n")
            if result["failures"]:
                file.write("### 失敗明細（前 30 筆）\n\n")
                for item in result["failures"][:30]:
                    file.write(f"- 第 {item['index']} 章 — {item['category']}: {item['error']}\n")
            if result["reason"]:
                file.write("\n原因：" + result["reason"] + "\n")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
