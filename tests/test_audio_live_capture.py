"""AUDIO execution status comes from GitHub Actions; never mirror logs to SB."""
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def test_workers_log_directly_to_github():
    audiobook=(ROOT/".github/workflows/audiobook.yml").read_text(encoding="utf-8")
    cover=(ROOT/".github/workflows/cover-preflight.yml").read_text(encoding="utf-8")
    for source in (audiobook,cover):
        assert "tools.audio_live_capture" not in source
    assert "python -u src/worker_pipeline.py --stage crawl" in audiobook
    assert "python -u src/worker_pipeline.py --stage pipeline" in audiobook
    assert "python -u src/youtube_api_uploader.py" in audiobook
    assert cover.count("python -u src/cover_preflight.py") == 4
    assert not (ROOT/"tools/audio_live_capture.py").exists()

def test_progress_has_no_supabase_log_requests():
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    cloud=(ROOT/"docs/site/cloud-log.js").read_text(encoding="utf-8")
    edge=(ROOT/"supabase/functions/audio-web-commands/index.ts").read_text(encoding="utf-8")
    for source in (app,cloud,edge):
        assert "live_append" not in source
        assert "live_events" not in source
        assert "Audio_Live_Events" not in source
    assert "supabase.co" not in app
    assert "supabase.co" not in cloud
    assert "/jobs?per_page=100" in app and "/jobs?per_page=100" in cloud
    assert "/actions/runs/" in app
