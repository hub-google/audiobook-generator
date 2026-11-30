"""AUDIO only uses GitHub for original artifacts and long-lived review indexes."""
import gzip
import hashlib
import io
import json
from pathlib import Path

from PIL import Image
from tools.publish_audio_review_cache import _gzip_json, make_scrape_index, make_cover_index


TASK="book-20261130-abcdef12"
RUN=1234567890


def test_published_txt_preview_is_small_and_original_fingerprint_unchanged():
    original={
      "artifact_role":"ad_review_candidates","task_id":TASK,
      "raw_fingerprint":"a"*64,"raw_normalizer_version":"2",
      "chapters":[1,2,3,4,5],
      "candidates":[{"text":"广告词","count":8,"score":7}],
      "chapter_texts":{str(n):"第一行\\n"+"A"*12000 for n in range(1,6)},
    }
    preview=make_scrape_index(original,task_id=TASK,run_id=RUN)
    assert preview["run_id"]==RUN
    assert preview["raw_fingerprint"]=="a"*64
    assert preview["candidates"]==original["candidates"]
    assert set(preview["chapter_texts"])=={"1","3","5"}
    assert all(len(t)<3600 for t in preview["chapter_texts"].values())
    assert "2" not in preview["chapter_texts"] and "4" not in preview["chapter_texts"]
    compact=_gzip_json(preview)
    assert gzip.decompress(compact).startswith(b"{")
    assert len(compact)<len(json.dumps(original).encode("utf-8"))
    assert _gzip_json(preview)==compact


def test_cover_index_is_verified_and_keeps_only_thumbnail(tmp_path):
    folder=tmp_path/"Cover"
    folder.mkdir()
    buffer=io.BytesIO()
    Image.new("RGB",(1280,720)).save(buffer,"JPEG")
    original=buffer.getvalue()
    (folder/"master_cover.jpg").write_bytes(original)
    prompt=b'{"prompt":"Mountain cover","brief":{"analysis":"example"}}'
    (folder/"master_cover_prompt.json").write_bytes(prompt)
    (folder/"cover-preflight-manifest.json").write_text(json.dumps({
      "artifact_role":"cover_preflight","schema_version":1,"task_id":TASK,
      "cover_sha256":hashlib.sha256(original).hexdigest(),
      "prompt_sha256":hashlib.sha256(prompt).hexdigest(),
    }))
    data,thumbnail=make_cover_index(folder,task_id=TASK,run_id=RUN)
    assert data["run_id"]==RUN
    assert data["prompt"]=="Mountain cover"
    assert hashlib.sha256(thumbnail).hexdigest()==data["thumbnail_sha256"]
    with Image.open(io.BytesIO(thumbnail)) as img:
        assert img.width<=480
    assert data["cover_sha256"]==hashlib.sha256(original).hexdigest()


def test_artifact_pipeline_has_no_supabase_binary_copy():
    root=Path(__file__).resolve().parents[1]
    web=(root/"docs/site/review-inspector.js").read_text(encoding="utf-8")
    bridge=(root/"docs/site/bridge.js").read_text(encoding="utf-8")
    runner=(root/"tools/audio_web_command_runner.py").read_text(encoding="utf-8")
    export=(root/".github/workflows/audio-export-artifacts.yml").read_text(encoding="utf-8")
    edge=(root/"supabase/functions/audio-web-commands/index.ts").read_text(encoding="utf-8")
    assert "window.audioGitHubReview" in web
    assert "window.audioGitHubCoverThumbnail" in web
    assert "window.audioRequestArtifact(selected" not in web
    assert "web-reviews/" in bridge
    assert 'python -m tools.stage_audio_export' not in export
    assert "preload_finished_reviews" not in runner
    assert "_stage(" not in runner
    assert 'status:410' in edge


def test_github_actions_create_previews_only_after_original_upload():
    root=Path(__file__).resolve().parents[1]
    cover=(root/".github/workflows/cover-preflight.yml").read_text(encoding="utf-8")
    scrape=(root/".github/workflows/audiobook.yml").read_text(encoding="utf-8")
    assert cover.index("name: 儲存封面審核資料")<cover.index("python -m tools.publish_audio_review_cache --kind cover")
    assert scrape.index("name: Upload authoritative advertisement review report")<scrape.index("python -m tools.publish_audio_review_cache --kind scrape")
