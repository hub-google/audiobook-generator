"""Regression tests: importing a book saves work and opening views does not repeat it."""
import base64
import json
from unittest.mock import Mock

from src.book_profiles import book_profile_id
from src.audio_precompute_cache import (
    cache_path, load_cover_information, save_cover_information,
)
from tools.audio_batch_cover_info import run_batch
from tools.web_catalog_preview import build_preview, catalog_cache_path, save_catalog_cache, load_catalog_cache


URL = "https://czbooks.net/n/example"
TITLE = "示範小說"


def response(status, value=None):
    item = Mock()
    item.status_code = status
    item.ok = 200 <= status < 300
    item.json.return_value = value or {}
    return item


def test_book_cache_identity_matches_existing_profiles():
    key = book_profile_id(URL)
    assert cache_path(URL) == f"cover-information/{key}.json"
    assert catalog_cache_path(URL) == f"web-catalogs/{key}.json"


def test_cover_reuses_completed_versioned_result(monkeypatch):
    data = {
        "analysis": {"world": "fictional"},
        "prompt": "high detail",
        "_audio_cache": {
            "catalog_url": URL,
            "book_title": TITLE,
            "template_version": "v1",
        },
    }
    payload = {"content": base64.b64encode(json.dumps(data).encode()).decode(), "sha": "one"}
    monkeypatch.setattr("src.audio_precompute_cache.requests.get", lambda *a, **k: response(200, payload))
    assert load_cover_information(URL, TITLE, token="test", repo="test/repo", template_version="v1")["prompt"] == "high detail"
    assert load_cover_information(URL, TITLE, token="test", repo="test/repo", template_version="v2") is None
    assert load_cover_information(URL, "another title", token="test", repo="test/repo", template_version="v1") is None


def test_cover_stores_complete_result_on_first_success(monkeypatch):
    calls = []
    monkeypatch.setattr("src.audio_precompute_cache.requests.get", lambda *a, **k: response(404))
    def put(*a, **kwargs):
        calls.append(kwargs["json"])
        return response(201)
    monkeypatch.setattr("src.audio_precompute_cache.requests.put", put)
    assert save_cover_information(URL, TITLE, {"analysis": {"world": "fictional"},
        "prompt": "original prompt"}, token="test", repo="test/repo", template_version="v1")
    assert len(calls) == 1
    record = json.loads(base64.b64decode(calls[0]["content"]))
    assert record["_audio_cache"]["catalog_url"] == URL
    assert record["_audio_cache"]["template_version"] == "v1"
    assert record["prompt"] == "original prompt"


def test_batch_cover_does_not_invoke_gemini_on_cache_hit(monkeypatch):
    import tools.audio_batch_cover_info as batch
    tasks = [{"task_id": "book-20261130-11111111", "catalog_url": URL, "book_title": TITLE}]
    monkeypatch.setattr(batch, "load_cover_information", lambda *a, **k: {"prompt": "saved prompt", "analysis": {"x": 1}})
    result = run_batch(tasks, generator=lambda *a: (_ for _ in ()).throw(AssertionError("Gemini was called")))
    assert result[0]["status"] == "completed"
    assert result[0]["origin"] == "cache_hit"
    assert result[0]["data"]["prompt"] == "saved prompt"


def test_catalog_cache_roundtrip_without_new_crawl(monkeypatch):
    parsed = {"success": True, "catalog_url": URL, "book_title": TITLE,
              "source_id": "czbooks", "catalog_identity": "identity-123",
              "total_chapters": 3, "chapter_titles": ["第1章 A", "第2章 B", "第3章 C"],
              "duplicate_chapter_count": 0}
    preview = build_preview(URL, parsed=parsed)
    calls = []
    monkeypatch.setattr("tools.web_catalog_preview.requests.get", lambda *a, **k: response(404))
    def put(*a, **k):
        calls.append(k["json"])
        return response(201)
    monkeypatch.setattr("tools.web_catalog_preview.requests.put", put)
    assert save_catalog_cache(preview, repository="test/repo", token="test")
    assert len(calls) == 1
    saved = json.loads(base64.b64decode(calls[0]["content"]))
    assert saved["cache_schema"] == 1
    assert saved["total_chapters"] == 3
    assert saved["requested_url"] == URL
    assert "request_id" not in saved
    payload = {"content": calls[0]["content"]}
    monkeypatch.setattr("tools.web_catalog_preview.requests.get", lambda *a, **k: response(200, payload))
    loaded = load_catalog_cache(URL, repository="test/repo", token="test")
    assert loaded["success"]
    assert loaded["chapter_titles"] == ["第1章 A", "第2章 B", "第3章 C"]


def test_frontend_uses_saved_data_before_triggering_cloud_processing():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    bridge = (root / "docs/site/bridge.js").read_text(encoding="utf-8")
    review = (root / "docs/site/review-inspector.js").read_text(encoding="utf-8")
    batch = (root / "docs/site/batch-cover.js").read_text(encoding="utf-8")
    service = (root / "supabase/functions/audio-web-commands/index.ts").read_text(encoding="utf-8")
    assert "loadSavedCatalog(url)" in bridge
    assert '"/web-catalogs/"+key+".json' in bridge
    assert "window.audioGitHubReview" in bridge
    assert "web-reviews/" in bridge
    assert "window.audioGitHubCoverThumbnail" in bridge
    assert "window.audioCachedReview" not in bridge
    assert "window.audioRequestArtifact(selected,runId,k)" not in review
    assert "loadSavedCoverInfo" in review
    assert "loadSavedResults" in batch
    assert '"/cover-information/"+key+".json' in batch
    assert '.contains("payload",{task_id,run_id,kind})' in service
