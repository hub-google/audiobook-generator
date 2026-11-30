"""Preview catalog via the same nine source adapters used in production."""
import argparse
import base64
import copy
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import requests
from src.catalog_parser import parse_catalog, split_chapter_title, normalize_chapter_name_for_comparison, apply_chapter_title_overrides
from src.book_profiles import GitHubBookProfileStore, get_book_profile, normalize_catalog_url

def build_preview(url, profiles=None, parsed=None):
    """Build the SAME catalog/profile view as the desktop GUI, including edits."""
    result = parsed if parsed is not None else parse_catalog(url)
    if not result.get("success") or not result.get("total_chapters"):
        raise RuntimeError("Catalog is incomplete")
    profile = {}
    if profiles is not None:
        _, profile = get_book_profile(profiles, result["catalog_url"], result["book_title"])
        apply_chapter_title_overrides(
            result,
            profile.get("chapter_title_overrides") or {},
            profile.get("chapter_normalized_number_overrides") or {},
        )
    preview = {key: result[key] for key in (
        "catalog_url", "book_title", "source_id", "total_chapters", "catalog_identity"
    )}
    preview.update(requested_url=url, request_id="", chapter_titles=result["chapter_titles"])
    parts = [split_chapter_title(title) for title in result["chapter_titles"]]
    preview["chapter_parts"] = [
        {"n": part["normalized_number"], "d": part["display_number"],
         "name": part["chapter_name"],
         "c": normalize_chapter_name_for_comparison(part["chapter_name"])}
        for part in parts
    ]
    preview["duplicate_chapter_count"] = result.get("duplicate_chapter_count", 0)
    preview["profile_defaults"] = {
        "chapter_title_overrides": result.get("chapter_title_overrides") or {},
        "chapter_normalized_number_overrides":
            result.get("chapter_normalized_number_overrides") or {},
        "duplicate_detection": profile.get("duplicate_detection") or {
            "use_normalized_number": True, "use_chapter_name": True,
            "use_number_and_name": False,
        },
    }
    return preview


def catalog_cache_path(url):
    key = hashlib.sha256(normalize_catalog_url(url).encode("utf-8")).hexdigest()[:16]
    return f"web-catalogs/{key}.json"


def load_catalog_cache(catalog_url, *, repository=None, token=None):
    repository = repository or os.getenv("GITHUB_REPOSITORY")
    token = token or os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
    if not repository or not token:
        return None
    response = requests.get(
        f"https://api.github.com/repos/{repository}/contents/{catalog_cache_path(catalog_url)}",
        params={"ref": "automation-state"},
        headers={"Authorization": "Bearer " + token,
                 "Accept": "application/vnd.github+json"},
        timeout=20,
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    try:
        data = json.loads(base64.b64decode(response.json()["content"]))
    except (ValueError, KeyError, TypeError):
        return None
    if (not isinstance(data, dict)
        or data.get("cache_schema") != 1
        or data.get("requested_url") != normalize_catalog_url(data.get("catalog_url"))
        or len(data.get("chapter_titles") or []) != data.get("total_chapters")
        or not data.get("catalog_identity")):
        return None
    data["success"] = True
    return data


def save_catalog_cache(preview, *, repository=None, token=None):
    """Store the complete catalog once per source URL, not per browser request."""
    repository = repository or os.getenv("GITHUB_REPOSITORY")
    token = token or os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
    if not repository or not token:
        return False
    data = dict(preview)
    data.pop("request_id", None)
    data["requested_url"] = normalize_catalog_url(data["catalog_url"])
    data["cache_schema"] = 1
    data["cache_saved_at"] = datetime.now(timezone.utc).isoformat()
    payload = base64.b64encode(
        (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    ).decode("ascii")
    path = catalog_cache_path(data["catalog_url"])
    base = f"https://api.github.com/repos/{repository}/contents/{path}"
    headers = {"Authorization": "Bearer " + token,
               "Accept": "application/vnd.github+json"}
    for attempt in range(3):
        existing = requests.get(base, params={"ref": "automation-state"},
                                headers=headers, timeout=20)
        if existing.status_code not in (200, 404):
            existing.raise_for_status()
        body = {"message": "AUDIO save complete novel chapter catalog",
                "branch": "automation-state", "content": payload}
        if existing.ok:
            old = existing.json()
            if not isinstance(old, dict) or "sha" not in old:
                raise RuntimeError("Invalid existing catalog record")
            body["sha"] = old["sha"]
        response = requests.put(base, headers=headers, json=body, timeout=35)
        if response.status_code in (200, 201):
            return True
        if response.status_code not in (409, 422) or attempt == 2:
            response.raise_for_status()
    return False


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--request-id", required=True)
    a = p.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{8,40}", a.request_id):
        p.error("Invalid preview request ID")
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    profiles = GitHubBookProfileStore(repo, token).load()[0] if repo and token else None
    raw = parse_catalog(a.url)
    if not raw.get("success") or not raw.get("total_chapters"):
        raise RuntimeError("Catalog is incomplete")
    result = build_preview(a.url, profiles, parsed=copy.deepcopy(raw))
    result["request_id"] = a.request_id
    Path("catalog-preview.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if repo and token:
        # The durable source cache must not freeze a user's mutable chapter edits.
        source_only = build_preview(a.url, parsed=raw)
        save_catalog_cache(source_only, repository=repo, token=token)
    print(f"Catalog parsed: {result['source_id']} {result['total_chapters']} chapters; durable cache ready")


if __name__ == "__main__":
    main()
