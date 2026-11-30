"""AUDIO cannot claim TXT/cover is running when GitHub ended a day ago."""
from datetime import datetime, timedelta, timezone

from src.queue_dispatcher import finished_preflight_is_stale, preflight_failure_reason

NOW = datetime(2026, 11, 27, 8, 0, tzinfo=timezone.utc)


def run(status, result, age_hours):
    return {
        "status": status,
        "conclusion": result,
        "updated_at": (NOW - timedelta(hours=age_hours)).isoformat(),
    }


def test_two_terminal_failures_after_one_day_need_attention():
    assert finished_preflight_is_stale(run("completed", "failure", 41),
                                      run("completed", "failure", 44), now=NOW)


def test_terminal_failure_during_retry_window_is_not_stale():
    assert not finished_preflight_is_stale(run("completed", "failure", 1),
                                          run("completed", "failure", 1), now=NOW)


def test_never_interrupt_active_retry():
    assert not finished_preflight_is_stale(run("completed", "failure", 40),
                                          run("in_progress", None, 0), now=NOW)


def test_successful_preflight_remains_successful():
    assert not finished_preflight_is_stale(run("completed", "success", 50),
                                          run("completed", "success", 50), now=NOW)


def test_refuse_staleness_without_known_run():
    assert not finished_preflight_is_stale(run("completed", "failure", 50), None, now=NOW)

def test_stale_preflight_displays_real_run_diagnostics():
    task = {"stages": {
        "scrape": {"run_id": 100, "failure_detail": "來源網站 HTTP 403"},
        "cover": {"run_id": 101, "failure_detail": "Gemini HTTP 503 / 來源不足"},
    }}
    scrape = {"id": 100, "status": "completed", "conclusion": "failure"}
    cover = {"id": 101, "status": "completed", "conclusion": "failure"}
    message = preflight_failure_reason(task, scrape, cover)
    assert "HTTP 403" in message
    assert "HTTP 503" in message
    assert "Run 100" in message and "Run 101" in message
    assert "preflight_stale_24h" not in message


def test_failure_diagnostics_not_reused_for_next_run():
    task = {"stages": {"scrape": {"run_id": 100, "failure_detail": "old error"}}}
    scrape = {"id": 200, "status": "completed", "conclusion": "failure"}
    cover = {"id": 201, "status": "completed", "conclusion": "success"}
    message = preflight_failure_reason(task, scrape, cover)
    assert "old error" not in message
    assert "Run 200" in message
    assert "Run 201" not in message


def test_successful_preflight_has_no_error_diagnosis():
    scrape = {"id": 100, "status": "completed", "conclusion": "success"}
    cover = {"id": 101, "status": "completed", "conclusion": "success"}
    assert preflight_failure_reason({}, scrape, cover) is None


def test_explicitly_approved_manual_cover_advances_to_processing_only_on_both_successes():
    from unittest.mock import Mock
    from src.queue_dispatcher import Dispatcher
    task_id = "book-20261125-fa954c09"
    task = {
        "task_id": task_id,
        "workflow_phase": "preflight",
        "status": "preparing_assets",
        "scrape_run_id": 100,
        "cover_run_id": 200,
        "auto_start_after_verified_preflight": True,
        "profile_snapshot": {"manual_cover": {
            "source": "manual_upload", "sha256": "a" * 64,
        }},
        "ad_review": {"status": "approved", "raw_fingerprint": "b" * 64,
                      "scrape_run_id": 100, "remove_patterns": []},
        "stages": {
            "scrape": {"status": "running", "run_id": 100},
            "cover": {"status": "running", "run_id": 200},
        },
    }
    scrape = {"id": 100, "status": "completed", "conclusion": "success",
              "display_title": "【TXT抓取】Test｜" + task_id}
    cover = {"id": 200, "status": "completed", "conclusion": "success",
             "display_title": "【封面與Gemini】Test｜" + task_id}
    d = Dispatcher("owner/repo", "token")
    d.runs = Mock(return_value=[scrape])
    d.cover_runs = Mock(return_value=[cover])
    result, changed = d.reconcile({"queue": [task], "completed": []})
    assert changed
    assert result["queue"][0]["status"] == "queued"
    assert result["queue"][0]["workflow_phase"] == "processing"
    assert result["queue"][0]["processing_run_id"] is None

    # A cover failure must never auto-publish even if the opt-in flag exists.
    task["workflow_phase"] = "preflight"
    task["status"] = "preparing_assets"
    cover["conclusion"] = "failure"
    again, changed = d.reconcile({"queue": [task], "completed": []})
    assert changed
    assert again["queue"][0]["workflow_phase"] == "preflight"
    assert again["queue"][0]["status"] == "preparing_assets"


def test_no_explicit_opt_in_preserves_manual_review_before_youtube():
    from unittest.mock import Mock
    from src.queue_dispatcher import Dispatcher
    task = {
        "task_id": "book-20261125-fa954c09",
        "workflow_phase": "preflight", "status": "preparing_assets",
        "scrape_run_id": 100, "cover_run_id": 200,
        "stages": {
            "scrape": {"status": "running", "run_id": 100},
            "cover": {"status": "running", "run_id": 200},
        },
    }
    d = Dispatcher("owner/repo", "token")
    d.runs = Mock(return_value=[{
        "id": 100, "status": "completed", "conclusion": "success",
        "display_title": "【TXT抓取】Book｜book-20261125-fa954c09",
    }])
    d.cover_runs = Mock(return_value=[{
        "id": 200, "status": "completed", "conclusion": "success",
        "display_title": "【封面與Gemini】Book｜book-20261125-fa954c09",
    }])
    result, changed = d.reconcile({"queue": [task], "completed": []})
    assert changed
    assert result["queue"][0]["status"] == "waiting_review"
