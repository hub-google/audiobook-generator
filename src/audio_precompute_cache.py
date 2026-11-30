"""Persistent, per-book AUDIO cover research cache on the existing automation-state branch.

Only GitHub Actions reads/writes the cache with its GITHUB_TOKEN. Browser pages
may read the public JSON; no credential is ever sent to GitHub Pages.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import datetime, timezone

import requests

try:
    from .book_profiles import normalize_catalog_url
except ImportError:
    from book_profiles import normalize_catalog_url

CACHE_SCHEMA = 1
CACHE_BRANCH = "automation-state"


def cache_path(catalog_url: str) -> str:
    identity = hashlib.sha256(normalize_catalog_url(catalog_url).encode("utf-8")).hexdigest()[:16]
    return f"cover-information/{identity}.json"


def _client(token=None, repo=None):
    return (token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "",
            repo or os.environ.get("GITHUB_REPOSITORY") or "")


def _get(path, token, repo):
    response = requests.get(
        f"https://api.github.com/repos/{repo}/contents/{path}",
        params={"ref": CACHE_BRANCH},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        timeout=20,
    )
    if response.status_code == 404:
        return None, None
    response.raise_for_status()
    record = response.json()
    return json.loads(base64.b64decode(record["content"])), record["sha"]


def stage_cache_path(catalog_url, stage):
    if stage not in ("introduction", "draft"):
        raise ValueError("Unknown AUDIO preflight stage")
    identity = hashlib.sha256(normalize_catalog_url(catalog_url).encode("utf-8")).hexdigest()[:16]
    return f"cover-stages/{identity}/{stage}.json"


def load_stage_result(catalog_url, book_title, stage, *, token=None, repo=None, template_version=None):
    token, repo = _client(token, repo)
    if not token or not repo:
        if os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("GEMINI_API_KEY"):
            raise RuntimeError("GitHub 快取憑證不足；已停止以避免重複呼叫 Gemini")
        return None
    # 404 is a cache miss; network and permission failures must not be
    # interpreted as misses that cause another paid Gemini request.
    try:
        record, _ = _get(stage_cache_path(catalog_url, stage), token, repo)
    except (requests.RequestException, ValueError, KeyError) as error:
        raise RuntimeError("無法確認 GitHub 封面階段快取；已停止 Gemini") from error
    if not isinstance(record, dict):
        return None
    meta = record.get("_audio_stage") or {}
    if (meta.get("stage") != stage
        or meta.get("catalog_url") != normalize_catalog_url(catalog_url)
        or meta.get("book_title") != str(book_title).strip()
        or template_version is not None and str(meta.get("template_version")) != str(template_version)):
        return None
    result = record.get("data")
    return result if isinstance(result, dict) and result else None


def save_stage_result(catalog_url, book_title, stage, data, *, token=None, repo=None, template_version=None):
    token, repo = _client(token, repo)
    if not token or not repo:
        return False
    if not isinstance(data, dict) or not data:
        raise ValueError("Cannot cache an empty AUDIO preflight stage")
    path = stage_cache_path(catalog_url, stage)
    record = {"_audio_stage": {
        "schema_version": CACHE_SCHEMA,
        "stage": stage,
        "catalog_url": normalize_catalog_url(catalog_url),
        "book_title": str(book_title).strip(),
        "template_version": str(template_version or ""),
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }, "data": data}
    content = base64.b64encode((json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")).decode("ascii")
    for attempt in range(3):
        _, sha = _get(path, token, repo)
        body = {"message": f"AUDIO cache verified {stage} stage",
                "content": content, "branch": CACHE_BRANCH}
        if sha:
            body["sha"] = sha
        response = requests.put(
            f"https://api.github.com/repos/{repo}/contents/{path}",
            json=body,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            timeout=30,
        )
        if response.status_code in (200, 201):
            return True
        if response.status_code not in (409, 422) or attempt == 2:
            response.raise_for_status()
    return False


def load_cover_information(catalog_url, book_title="", *, token=None, repo=None, template_version=None):
    token, repo = _client(token, repo)
    if not token or not repo:
        if os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("GEMINI_API_KEY"):
            raise RuntimeError("GitHub 快取憑證不足；已停止以避免重複呼叫 Gemini")
        return None
    try:
        record, _ = _get(cache_path(catalog_url), token, repo)
    except (requests.RequestException, ValueError, KeyError) as error:
        raise RuntimeError("無法確認 GitHub 封面 Prompt 快取；已停止 Gemini") from error
    if not isinstance(record, dict) or not record.get("prompt") or not isinstance(record.get("analysis"), dict):
        return None
    meta = record.get("_audio_cache")
    if meta:
        if meta.get("catalog_url") != normalize_catalog_url(catalog_url):
            return None
        if book_title and meta.get("book_title") != str(book_title).strip():
            return None
        if template_version is not None and str(meta.get("template_version")) != str(template_version):
            return None
    elif template_version is not None and str(record.get("template_version")) != str(template_version):
        return None
    return record


def save_cover_information(catalog_url, book_title, data, *, token=None, repo=None, template_version=None):
    token, repo = _client(token, repo)
    if not token or not repo:
        return False
    if not isinstance(data, dict) or not data.get("prompt") or not isinstance(data.get("analysis"), dict):
        raise ValueError("Cannot cache incomplete cover analysis or Prompt")
    path = cache_path(catalog_url)
    version = template_version if template_version is not None else data.get("template_version")
    record = {**data, "_audio_cache": {
        "schema_version": CACHE_SCHEMA,
        "catalog_url": normalize_catalog_url(catalog_url),
        "book_title": str(book_title).strip(),
        "template_version": str(version or ""),
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }}
    content = base64.b64encode((json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")).decode("ascii")
    for attempt in range(3):
        _, sha = _get(path, token, repo)
        body = {"message": "AUDIO cache verified novel cover research",
                "content": content, "branch": CACHE_BRANCH}
        if sha:
            body["sha"] = sha
        response = requests.put(
            f"https://api.github.com/repos/{repo}/contents/{path}",
            json=body,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            timeout=30,
        )
        if response.status_code in (200, 201):
            return True
        if response.status_code not in (409, 422) or attempt == 2:
            response.raise_for_status()
    return False
