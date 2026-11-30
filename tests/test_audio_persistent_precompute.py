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


def test_generated_draft_prompt_is_saved_and_read_back_before_next_stage(tmp_path, monkeypatch):
    import src.cover_preflight as preflight
    record = {"prompt": "real Gemini-generated draft prompt", "analysis": {"世界觀": "test"}}
    config = {"catalog_url": URL, "book_title": TITLE}
    puts = []
    monkeypatch.setattr(preflight, "save_stage_result",
        lambda *args, **kwargs: puts.append((args, kwargs)) or True)
    monkeypatch.setattr(preflight, "load_stage_result",
        lambda *args, **kwargs: record)
    preflight._persist_generated_prompt(config, tmp_path, record, reviewed=False)
    assert (tmp_path / "cover_prompt_draft.txt").read_text(encoding="utf-8") == record["prompt"]
    assert puts[0][0][:4] == (URL, TITLE, "draft", record)


def test_reviewed_prompt_is_saved_separately_and_does_not_overwrite_draft(tmp_path, monkeypatch):
    import src.cover_preflight as preflight
    config = {"catalog_url": URL, "book_title": TITLE}
    (tmp_path / "cover_prompt_draft.txt").write_text("original Gemini draft", encoding="utf-8")
    reviewed = {"prompt": "reviewed Gemini final prompt", "analysis": {"世界觀": "reviewed"}}
    saves = []
    monkeypatch.setattr(preflight, "save_cover_information",
        lambda *args, **kwargs: saves.append(args) or True)
    monkeypatch.setattr(preflight, "load_cover_information",
        lambda *args, **kwargs: reviewed)
    preflight._persist_generated_prompt(config, tmp_path, reviewed, reviewed=True)
    assert (tmp_path / "cover_prompt_draft.txt").read_text(encoding="utf-8") == "original Gemini draft"
    assert (tmp_path / "cover_prompt_reviewed.txt").read_text(encoding="utf-8") == reviewed["prompt"]
    assert saves[0][:3] == (URL, TITLE, reviewed)


def test_unverified_prompt_storage_fails_without_starting_next_stage(tmp_path, monkeypatch):
    import pytest
    import src.cover_preflight as preflight
    config = {"catalog_url": URL, "book_title": TITLE}
    result = {"prompt": "real generated prompt", "analysis": {"世界觀": "test"}}
    monkeypatch.setattr(preflight, "save_stage_result", lambda *a, **kw: False)
    with pytest.raises(RuntimeError, match="尚未寫入 GitHub"):
        preflight._persist_generated_prompt(config, tmp_path, result, reviewed=False)
    assert (tmp_path / "cover_prompt_draft.txt").is_file()


def test_prompt_must_match_github_readback(tmp_path, monkeypatch):
    import pytest
    import src.cover_preflight as preflight
    result = {"prompt": "actual generated prompt", "analysis": {"世界觀": "actual"}}
    config = {"catalog_url": URL, "book_title": TITLE}
    monkeypatch.setattr(preflight, "save_stage_result", lambda *a, **kw: True)
    monkeypatch.setattr(preflight, "load_stage_result",
        lambda *a, **kw: {"prompt": "stale prompt", "analysis": {"世界觀": "stale"}})
    monkeypatch.setattr(preflight.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="核對失敗"):
        preflight._persist_generated_prompt(config, tmp_path, result, reviewed=False)


def test_quota_exhaustion_cannot_create_a_fake_prompt_file(tmp_path, monkeypatch):
    import pytest
    import src.cover_preflight as preflight
    config = {"catalog_url": URL, "book_title": TITLE}
    with pytest.raises(ValueError, match="尚未產出"):
        preflight._persist_generated_prompt(config, tmp_path, {"prompt": "", "analysis": {}}, reviewed=False)
    assert not list(tmp_path.glob("cover_prompt*.txt"))


def test_cache_network_failure_never_looks_like_a_miss(monkeypatch):
    import pytest
    import requests
    from src.audio_precompute_cache import load_stage_result
    def unavailable(*args, **kwargs):
        raise requests.Timeout("GitHub cache temporarily unavailable")
    monkeypatch.setattr("src.audio_precompute_cache.requests.get", unavailable)
    with pytest.raises(RuntimeError, match="已停止 Gemini"):
        load_cover_information(URL, TITLE, token="test", repo="test/repo")
    with pytest.raises(RuntimeError, match="已停止 Gemini"):
        load_stage_result(URL, TITLE, "draft", token="test", repo="test/repo")


def test_batch_generator_is_blocked_when_cache_unavailable(monkeypatch):
    import tools.audio_batch_cover_info as batch
    import requests
    def unavailable(*args, **kwargs):
        raise requests.Timeout("cache unavailable")
    monkeypatch.setenv("GITHUB_TOKEN", "test")
    monkeypatch.setenv("GITHUB_REPOSITORY", "test/repo")
    monkeypatch.setattr("src.audio_precompute_cache.requests.get", unavailable)
    monkeypatch.setattr(batch, "load_cover_information", load_cover_information)
    tasks = [{"task_id": "book-20261130-11111111", "catalog_url": URL, "book_title": TITLE}]
    result = run_batch(tasks, generator=lambda *args: (_ for _ in ()).throw(AssertionError("Gemini must never run")))
    assert result[0]["status"] == "failed"
    assert result[0]["error"] == "RuntimeError"


def test_cover_information_reuses_persisted_draft_with_zero_gemini_calls(tmp_path, monkeypatch):
    import src.cover_preflight as preflight
    config = {"catalog_url": URL, "book_title": TITLE}
    cover_dir = tmp_path / "Cover"
    cover_dir.mkdir()
    (cover_dir / "book_introduction.json").write_text(
        json.dumps({"manual_cover": False, "introduction": "original introduction"}), encoding="utf-8")
    saved = {"prompt": "previously generated original prompt",
             "analysis": {"world": "fictional"}, "visual_brief": {"genre": "fantasy"}}
    monkeypatch.setattr(preflight, "_stage_paths", lambda c: (tmp_path, cover_dir))
    monkeypatch.setattr(preflight, "load_stage_result", lambda *a, **k: saved)
    monkeypatch.setattr(preflight, "generate_gemini_cover_information",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("Gemini must not rerun")))
    preflight._run_cover_information_stage(config)
    assert (cover_dir / "cover_prompt_draft.txt").read_text(encoding="utf-8") == saved["prompt"]


def test_github_actions_missing_credentials_do_not_regenerate(monkeypatch):
    import pytest
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-key")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    with pytest.raises(RuntimeError, match="快取憑證不足"):
        load_cover_information(URL, TITLE)
