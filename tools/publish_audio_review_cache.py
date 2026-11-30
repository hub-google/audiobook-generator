"""Publish compact, browser-readable review indexes to GitHub, never Supabase.

Original TXT and cover images remain ONLY in the GitHub Actions Artifacts.
This file makes a tiny gzip review index and cover thumbnail for GitHub Pages.
"""
from __future__ import annotations
import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re
from pathlib import Path

import requests

BRANCH = "automation-state"
TASK_PATTERN = re.compile(r"book-[0-9]{8}-[0-9a-f]{8}$")


def _put_file(path: str, contents: bytes, *, token: str, repo: str) -> bool:
    base = f"https://api.github.com/repos/{repo}/contents/{path}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    encoded = base64.b64encode(contents).decode("ascii")
    for attempt in range(4):
        current = requests.get(base, params={"ref": BRANCH}, headers=headers, timeout=25)
        if current.status_code not in (200, 404):
            current.raise_for_status()
        previous = current.json() if current.ok else {}
        if previous.get("sha"):
            old = base64.b64decode(previous["content"])
            if old == contents:
                return False
        body = {"message": "AUDIO refresh compact review index " + path,
                "branch": BRANCH, "content": encoded}
        if previous.get("sha"):
            body["sha"] = previous["sha"]
        answer = requests.put(base, headers=headers, json=body, timeout=45)
        if answer.status_code in (200, 201):
            return True
        if answer.status_code not in (409, 422) or attempt == 3:
            answer.raise_for_status()
    return False


def _gzip_json(data):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=9, mtime=0) as z:
        z.write(raw)
    return out.getvalue()


def make_scrape_index(report: dict, *, task_id: str, run_id: int) -> dict:
    if (report.get("artifact_role") != "ad_review_candidates" or
        report.get("task_id") != task_id or not re.fullmatch(r"[0-9a-f]{64}", str(report.get("raw_fingerprint", "")))):
        raise ValueError("GitHub TXT report is incomplete or belongs to a different book")
    chapters = report.get("chapters") or []
    texts = report.get("chapter_texts") or {}
    if not chapters or not isinstance(texts, dict):
        raise ValueError("No reviewed TXT chapters available")
    # Keep ALL candidate metadata; only 3 bounded Raw/Clean samples are copied.
    # The complete copyrighted chapter TXT stays only in the original GitHub Artifact.
    indices = sorted(set([0, len(chapters) // 2, len(chapters) - 1]))
    preview = {}
    for i in indices:
        k = str(chapters[i])
        raw = str(texts.get(k, texts.get(int(k), "")))
        if raw:
            preview[k] = raw[:3500] + ("\n[後續全文保留於 GitHub Artifact]" if len(raw) > 3500 else "")
    return {
        "schema_version": 1, "artifact_role": "ad_review_candidates",
        "task_id": task_id, "run_id": run_id, "preview_kind": "github_artifact_index",
        "raw_fingerprint": report["raw_fingerprint"],
        "raw_normalizer_version": report.get("raw_normalizer_version", ""),
        "chapters": chapters, "candidates": report.get("candidates") or [],
        "chapter_texts": preview, "preview_sampled": True,
        "original_artifact": "scrape-review-" + task_id,
    }


def make_cover_index(folder: Path, *, task_id: str, run_id: int):
    from PIL import Image
    manifest_path = folder / "cover-preflight-manifest.json"
    image_path = folder / "master_cover.jpg"
    prompt_path = folder / "master_cover_prompt.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    image_bytes, prompt_bytes = image_path.read_bytes(), prompt_path.read_bytes()
    if (manifest.get("artifact_role") != "cover_preflight" or
        manifest.get("schema_version") != 1 or
        manifest.get("task_id") != task_id or
        manifest.get("cover_sha256") != hashlib.sha256(image_bytes).hexdigest() or
        manifest.get("prompt_sha256") != hashlib.sha256(prompt_bytes).hexdigest()):
        raise ValueError("Original cover manifest or SHA-256 does not match the Action artifact")
    info = json.loads(prompt_bytes)
    with Image.open(io.BytesIO(image_bytes)) as img:
        thumb = img.convert("RGB")
        thumb.thumbnail((480, 270))
        out = io.BytesIO()
        thumb.save(out, "JPEG", quality=53, optimize=True)
        thumbnail = out.getvalue()
    index = {
        "schema_version": 1, "artifact_role": "cover_preflight",
        "task_id": task_id, "run_id": run_id,
        "preview_kind": "github_artifact_index",
        "cover_sha256": manifest["cover_sha256"],
        "prompt_sha256": manifest["prompt_sha256"],
        "thumbnail_sha256": hashlib.sha256(thumbnail).hexdigest(),
        "prompt": info.get("prompt") or info.get("brief", {}).get("prompt") or "",
        "brief": info.get("brief") or {},
        "original_artifact": "cover-review-" + task_id,
    }
    if not index["prompt"]:
        raise ValueError("Cover information Prompt is absent")
    return index, thumbnail


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--kind", choices=("scrape", "cover"), required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--run-id", type=int, required=True)
    p.add_argument("--report", default="")
    p.add_argument("--cover-dir", default="")
    args = p.parse_args()
    if not TASK_PATTERN.fullmatch(args.task_id) or args.run_id < 1:
        p.error("AUDIO task or Run identity is invalid")
    token, repo = os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"]
    if args.kind == "scrape":
        if not args.report:
            p.error("--report required for scrape index")
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        index = make_scrape_index(report, task_id=args.task_id, run_id=args.run_id)
        _put_file(f"web-reviews/{args.task_id}-scrape.json.gz", _gzip_json(index),
                  token=token, repo=repo)
    else:
        if not args.cover_dir:
            p.error("--cover-dir required for cover index")
        index, thumbnail = make_cover_index(Path(args.cover_dir), task_id=args.task_id, run_id=args.run_id)
        _put_file(f"web-review-images/{args.task_id}.jpg", thumbnail,
                  token=token, repo=repo)
        _put_file(f"web-reviews/{args.task_id}-cover.json.gz", _gzip_json(index),
                  token=token, repo=repo)
    print(f"[AUDIO REVIEW] GitHub index ready: {args.kind}, {args.task_id}, Run {args.run_id}; no Supabase Storage")


if __name__ == "__main__":
    main()
