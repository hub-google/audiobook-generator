from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image

from src.metadata_gen import download_ai_image

ROOT=Path(__file__).resolve().parents[1]


def test_pages_assets_and_nine_source_registry():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'src="./app.js?' in html
    assert "sessionStorage" not in js and "localStorage" not in js
    from src.sources.registry import SOURCES
    names={"hjwzw","shuba69","czbooks","sixk","xszj","metanovel","twkan","moon17","book8"}
    assert set(SOURCES)==names
    for name in names:
        assert f'id:"{name}"' in js


@patch.dict("os.environ", {"COVER_IMAGE_PROVIDER":"auto"}, clear=False)
@patch("src.cloudflare_cover.generate_cloudflare_cover",
       side_effect=RuntimeError("Cloudflare 免費額度尚未確認"))
@patch("src.metadata_gen._gemini_generate_cover")
def test_default_cover_is_free_only_and_never_falls_back_to_paid_gemini(gemini, cloudflare):
    import pytest
    with pytest.raises(RuntimeError, match="免費額度尚未確認"):
        download_ai_image("cover",max_attempts=1)
    cloudflare.assert_called_once()
    gemini.assert_not_called()


@patch.dict("os.environ", {"COVER_IMAGE_PROVIDER":"gemini","GEMINI_API_KEY":"demo"}, clear=False)
@patch("src.metadata_gen._gemini_generate_cover", return_value=Image.new("RGB", (1280, 720)))
def test_explicit_gemini_provider_requires_opt_in(gemini):
    assert download_ai_image("cover", max_attempts=1).size==(1280,720)
    gemini.assert_called_once()


@patch.dict("os.environ",{"COVER_IMAGE_PROVIDER":"gemini","GEMINI_API_KEY":"demo","GEMINI_IMAGE_MODEL":"gemini-2.5-flash-image"},clear=False)
@patch("src.metadata_gen.requests.post")
def test_gemini_image_api_mock(post):
    import base64,io
    from src.metadata_gen import _gemini_generate_cover
    buf=io.BytesIO()
    Image.new("RGB",(1024,1024)).save(buf,format="PNG")
    resp=Mock(status_code=200)
    resp.json.return_value={"candidates":[{"content":{"parts":[{"inlineData":{"data":base64.b64encode(buf.getvalue()).decode("ascii")}}]}}]}
    post.return_value=resp
    image=_gemini_generate_cover("cover",1280,720,max_attempts=1)
    assert image.size==(1280,720)
    assert "gemini-2.5-flash-image" in post.call_args.args[0]
    assert post.call_args.kwargs["json"]["generationConfig"]["imageConfig"]["aspectRatio"]=="16:9"


def test_cover_preflight_stays_independent_and_receives_gemini_secret():
    workflow=(ROOT/".github/workflows/cover-preflight.yml").read_text(encoding="utf-8")
    assert "GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}" in workflow
    assert "catalog_parser.py" not in workflow
    assert "crawler.py" not in workflow


def test_advanced_web_editor_and_review_inputs():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    for field in ("title-overrides", "number-overrides", "chapter-order", "edit-dialog", "edit-form", "review-dialog", "review-patterns"):
        assert f'id="{field}"' in html
    assert "function openEditor(id)" in js
    assert "window.saveEditor=async function(e)" in (ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    assert "window.saveReview=async function(e)" in (ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    assert 'ref:"master"' not in js


def test_workflow_allows_single_youtube_account_with_expandable_pool():
    workflow=(ROOT/".github/workflows/audiobook.yml").read_text(encoding="utf-8")
    assert 'YOUTUBE_EXPECTED_ACCOUNT_COUNT: "1"' in workflow
    assert "YOUTUBE_REFRESH_TOKEN_10:" in workflow


def test_web_progress_and_completion_controls():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'id="progress-dialog"' in html
    assert "async function showProgress(id)" in js
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    for label in ("cancelRunningTask","markCompleted","restoreCompleted"):
        assert "window."+label+"=async function" in bridge


def test_full_chapter_picker_keeps_complete_catalog():
    parser=(ROOT/"tools/web_catalog_preview.py").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'chapter_titles=result["chapter_titles"]' in parser
    assert 'chapter_titles"][:60]' not in parser
    for id in ("chapter-dialog","chapter-list","chapter-search","chapter-all","chapter-none","chapter-invert","chapter-picker-save"):
        assert f'id="{id}"' in html
    assert "function pickerMatchingIndices()" in js


def test_publish_mode_matches_desktop_preset_and_taipei_strategy_a():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'id="publish-immediate"' in html
    assert 'id="publish-scheduled"' in html
    assert 'data-publish-day="2"' in html
    assert 'timeZone:"Asia/Taipei"' in js
    assert 'function renderPublish()' in js
    assert 'function setPublishPreset(day,hours)' in js


def test_web_chapter_duplicate_logic_matches_python_catalog_parser():
    parser=(ROOT/"tools/web_catalog_preview.py").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    assert "split_chapter_title" in parser
    assert "normalize_chapter_name_for_comparison" in parser
    assert "function analyzePickerDuplicates()" in js
    assert "function sortPickerOrder(mode)" in js
    assert "function movePickerChapter(index,delta)" in js
    for id in ("duplicate-number","duplicate-name","duplicate-pair","duplicate-only","chapter-exclude-duplicates","chapter-sort-number","chapter-sort-original"):
        assert f'id="{id}"' in html


def test_public_read_only_progress_does_not_require_browser_token():
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    assert 'div.append(makeBtn("進度",showProgress,task.task_id,false,false));' in js
    assert 'function makeBtn(label,action,id,disabled=false)' in js
    assert 'async function renderRunJobDetails(task)' in js
    assert 'id="progress-jobs"' in html


def test_69shuba_ranking_has_real_data_export_and_read_only_browser_view():
    exporter=(ROOT/"tools/export_69shuba_ranking.py").read_text(encoding="utf-8")
    workflow=(ROOT/".github/workflows/audio-web-pages.yml").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert "fetch_69shuba_full_novels()" in exporter
    assert "python -m tools.export_69shuba_ranking" in workflow
    assert 'id="rank-search"' in html
    assert 'id="rank-body"' in html
    assert "async function loadRanking()" in js
    assert "async function copyRankingUrls()" in js
    assert "async function addRankingToQueue()" not in js


def test_github_pages_only_uses_issue_bridge_no_browser_pat():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    assert 'id="token"' not in html
    assert 'src="./bridge.js?' in html
    assert 'headers.Authorization="Bearer "' not in js
    assert 'window.audioIssueAction=send' in bridge
    assert 'fetch(EDGE+path' in bridge
    assert "lab-google/audiobook-generator/issues/new" not in bridge
    assert 'window.open("about:blank"' not in bridge
    assert 'window.addRankingToQueue=async function()' in bridge


def test_local_artifact_review_and_cover_inspection_no_server_exposure():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    script=(ROOT/"docs/site/review-inspector.js").read_text(encoding="utf-8")
    assert 'id="review-report-file"' in html
    assert 'id="review-cover-file"' in html
    assert 'src="./review-inspector.js?' in html
    assert "ad_review_candidates" in script
    assert "payload.task_id!==taskId" in script
    assert "master_cover_prompt.json" in script
    assert "review-save-only" in script
    assert "raw.githubusercontent.com" not in script


def test_pending_and_completed_multiselect_uses_privileged_github_issue():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    for id in ("queue-all","batch-up","batch-down","batch-pause","batch-resume","batch-complete","batch-delete","batch-restore"):
        assert f'id="{id}"' in html
    assert "function selectedPendingTasks()" in app
    assert 'function selectedPermitted(statuses)' in bridge
    assert 'task_ids:[...selectedCompleted]' in bridge


def test_manual_cover_gui_uses_native_github_attachment_and_local_crop():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/manual-cover.js").read_text(encoding="utf-8")
    assert 'id="manual-cover-file"' in html
    assert 'id="manual-cover-canvas"' in html
    assert 'src="./manual-cover.js?' in html
    assert "window.openManualCover=function(id)" in js
    assert "createImageBitmap" in js and "1280" in js and "720" in js
    assert '"manual_cover_prequeue"' in js and '"manual_cover"' in js
    assert "window.audioUploadCover(blob)" in js
    assert "GitHub Issue" not in js


def test_artifact_download_links_use_github_native_pages():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'id="progress-artifacts"' in html
    assert 'makeBtn("成品下載",window.exportArtifacts' in js
    assert 'const res=await request("/actions/runs/"' in js
    assert 'link.textContent="GitHub Artifact｜"' in js
    assert 'link.href="https://github.com/"+REPO+"/actions/runs/"+encodeURIComponent(runId)' in js
    assert "window.audioRequestArtifact(task.task_id,runId" not in js


def test_inline_candidate_editor_replaces_browser_prompt():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/review-inspector.js").read_text(encoding="utf-8")
    for field in ("review-edit-panel","review-edit-value","review-edit-save","review-edit-cancel"):
        assert f'id="{field}"' in html
    assert "function saveCandidateEditor()" in js
    assert 'prompt("要比對並刪除的文字' not in js


def test_publish_at_respects_stored_timezone():
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'timeZone:"Asia/Taipei"' in js
    assert "if(formatPublish(iso)!==v)" in js
    assert 'String(v).slice(0,16)' not in js


def test_download_is_not_miswired_to_progress():
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'makeBtn("成品下載",showProgress' not in js
    assert 'makeBtn("成品下載",window.exportArtifacts' in js


def test_click_handlers_explicitly_bind_new_tokenless_issue_bridge():
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    for name in ("triggerDispatcher","submitBook","batchAdd","parseCatalog","saveEditor","saveReview"):
        assert "window."+name in js
    for name in ("cancelRunningTask","markCompleted","restoreCompleted","deleteTask","setTaskState","requeueTask"):
        assert "window."+name in js


def test_no_legacy_pat_or_direct_github_writes_remain_in_pages():
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    # The direct-use development workspace sends no browser credential.
    # Pages must never ship a GitHub PAT or write directly to GitHub.
    assert "ghp_" not in js and "github_pat_" not in js and "GITHUB_TOKEN" not in js
    assert 'fetch(endpoint,{cache:"no-store"})' in js
    assert "api.github.com/repos/" not in js or 'const REPO=' in js
    assert 'id="token"' not in html
    assert "async function mutate(" not in js
    assert "async function connect(" not in js
    assert 'options.method.toUpperCase()!=="GET"' in js


def test_chapter_editor_gui_has_full_book_paging_inline_edit_and_duplicate_details():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    for elem in ("chapter-show-all","chapter-prev","chapter-next","chapter-page-label","chapter-move-up","chapter-move-down","chapter-edit-dialog","chapter-edit-name","chapter-edit-number","chapter-duplicates-dialog"):
        assert f'id="{elem}"' in html
    for function in ("chapterDirectMatches","showChapterDuplicates","openChapterEdit","saveChapterEdit","moveSelectedChapters","pickerDuplicateGroups"):
        assert f"function {function}(" in js
    assert "wholeBook=Array.from({length:parsedCatalog.total_chapters}" in js
    assert "chapterPickerOrder=selectedOrder.concat(" in js
    assert 'text($("chapter-page-label")' in js
    assert 'pickerField("renumber").checked=true' in js
    assert "function pickerField(name)" in js
    assert 'pickerField("edit-renumber")' not in js


def test_full_book_picker_saves_only_selected_chapter_range():
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert "chapterPickerOrder.filter(i=>i>=start&&i<=end&&!chapterPickerExcluded.has(i))" in js


def test_duplicate_conditions_are_persisted_for_new_and_edited_book_profiles():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    for field in ("edit-duplicate-number","edit-duplicate-name","edit-duplicate-pair"):
        assert f'id="{field}"' in html
    assert "task.duplicate_detection={" in bridge
    assert "duplicate_detection:t.duplicate_detection||null" in bridge


def test_one_click_bulk_download_requests_github_artifact_export():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    workflow=(ROOT/".github/workflows/audio-export-artifacts.yml").read_text(encoding="utf-8")
    for id in ("batch-export","batch-export-completed"):
        assert f'id="{id}"' in html
    assert 'makeBtn("成品下載",window.exportArtifacts' in app
    assert 'window.exportArtifacts=async function' in bridge
    assert 'multi("export_artifacts"' in bridge
    assert "secrets.GITHUB_TOKEN" in workflow
    assert "tools.export_run_artifacts" in workflow


def test_review_approval_is_gated_by_authoritative_artifact_fingerprint():
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    review=(ROOT/"docs/site/review-inspector.js").read_text(encoding="utf-8")
    backend=(ROOT/"tools/audio_issue_command.py").read_text(encoding="utf-8")
    assert "window.audioReviewEvidence=function()" in review
    assert "window.audioReviewEvidence?.()" in bridge
    assert "validate_review_evidence(values, review_task, token, repo, api)" in backend
    assert "evidence:window.audioReviewEvidence()" in review


def test_manual_cover_supports_browser_drop_and_clipboard_paste():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/manual-cover.js").read_text(encoding="utf-8")
    assert 'id="manual-cover-copy"' in html
    assert 'addEventListener("drop"' in js
    assert "ClipboardItem" in js
    assert "file.size>20_000_000" not in js


def test_batch_cover_gui_supports_copy_current_all_and_manual_upload():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/batch-cover.js").read_text(encoding="utf-8")
    for key in ("batch-cover-btn","batch-cover-completed","batch-cover-dialog","batch-cover-book-list","batch-cover-generate","batch-cover-result-file","batch-cover-copy-current","batch-cover-copy-all","batch-cover-manual"):
        assert f'id="{key}"' in html
    assert 'src="./batch-cover.js?' in html
    assert "window.openBatchCover=function" in js
    assert "function currentText()" in js and "function allText()" in js
    assert '"batch_cover_info"' in js


def test_gui_chapter_drag_and_keyboard_reorder_and_double_click_progress():
    js=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'label.draggable=true' in js
    assert 'addEventListener("drop"' in js
    assert 'event.dataTransfer.effectAllowed="move"' in js
    assert 'bind("chapter-list","keydown"' in js
    assert 'tr.addEventListener("dblclick"' in js
    assert 'showProgress(task.task_id);' in js
    assert 'makeBtn("編輯",openEditor,task.task_id' in js


def test_catalog_preview_restores_saved_desktop_profile():
    """Web chapter preview and desktop GUI share the same saved book settings."""
    from src.book_profiles import empty_profiles, update_book_profile
    from tools.web_catalog_preview import build_preview
    catalog_url = "https://69shuba.com/book/123/"
    data = update_book_profile(
        empty_profiles(), catalog_url, "Example",
        chapter_title_overrides={"2": "第二章 保留的編輯"},
        chapter_normalized_number_overrides={"2": "2.5"},
        duplicate_detection={
            "use_normalized_number": True,
            "use_chapter_name": False,
            "use_number_and_name": True,
        },
    )
    mock_catalog = {
        "success": True, "catalog_url": catalog_url, "book_title": "Example",
        "source_id": "shuba69", "total_chapters": 3, "catalog_identity": "abc",
        "chapter_titles": ["第一章 原文", "第二章 原文", "第三章 其他"],
        "chapters": ["url1", "url2", "url3"],
    }
    with patch("tools.web_catalog_preview.parse_catalog", return_value=mock_catalog):
        result = build_preview(catalog_url, data)
    assert result["chapter_titles"][1] == "第二章 保留的編輯"
    assert result["chapter_parts"][1]["name"] == "保留的編輯"
    assert result["profile_defaults"]["chapter_normalized_number_overrides"] == {"2": "2.5"}
    assert result["profile_defaults"]["duplicate_detection"]["use_chapter_name"] is False
    assert len(result["chapter_titles"]) == 3


def test_large_catalog_upload_uses_file_not_cli_base64_argument():
    workflow=(ROOT/".github/workflows/web-catalog-preview.yml").read_text(encoding="utf-8")
    assert "--input catalog-preview-request.json" in workflow
    assert '-f content="$encoded"' not in workflow


def test_browser_syncs_queue_after_direct_site_action_without_pat():
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    assert "function watchQueueUpdate()" in bridge
    assert "outstanding.set(id,{label,op,data,updateQueue:QUEUE_CHANGING.has(op)})" in bridge
    assert "watchQueueUpdate()" in bridge
    assert "const next=await readQueue()" in bridge
    assert "audioAuth" not in bridge
    assert '"Authorization":"Bearer "+token' not in bridge
    assert "GITHUB_TOKEN" not in bridge
    assert "lab-google/audiobook-generator/issues/new" not in bridge


def test_review_candidate_edit_remove_and_manual_add_match_desktop_gui():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    js=(ROOT/"docs/site/review-inspector.js").read_text(encoding="utf-8")
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    for element in ("review-manual-pattern","review-add-manual"):
        assert f'id="{element}"' in html
    assert 'id="gui-edit-selected"' in html
    assert 'id="gui-delete-selected"' in html
    assert 'editCandidate(rows[0])' in js
    assert 'modifySelected(action)' in js
    assert 'affected_chapters' in js and 'c.samples' in js
    assert "window.audioReviewCandidateEdits=function()" in js
    assert "candidate_overrides:" in bridge


def test_running_processing_task_can_edit_with_cancel_and_requeue():
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    assert "function canEditAfterCancel(task)" in app
    assert 'makeBtn("編輯並重新排程",openEditor' in app
    assert 'if(canEditAfterCancel(t)&&!confirm(' in bridge


def test_long_chapter_site_command_uses_protected_json_post_not_github_url():
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    api=(ROOT/"supabase/functions/audio-web-commands/index.ts").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    assert 'body=JSON.stringify(body)' in bridge
    assert 'fetch(EDGE+path' in bridge
    assert 'if(JSON.stringify(data).length>350000)' in api
    assert 'window.open("about:blank"' not in bridge
    assert 'function naturalChapterOrder(task)' in (ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert "未填結束章時，自動依最新目錄選取全書" in html


def test_needs_attention_and_waiting_retry_show_requeue_controls():
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert '["waiting_retry","needs_attention"].includes(task.status)' in app
    assert 'makeBtn("重新排程",window.requeueTask,task.task_id)' in app


def test_mobile_queue_shows_all_task_columns_as_cards():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    css=(ROOT/"docs/site/style.css").read_text(encoding="utf-8")
    assert 'id="queue-table-wrap"' in html
    assert "@media(max-width:680px)" in css
    assert "#queue-body tr{display:flex;flex-direction:column" in css


def test_visual_chapter_editor_reuses_full_picker_and_preserves_new_book_draft():
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    assert 'id="edit-load-catalog"' in html
    assert "function openEditorChapterPicker()" in app
    assert 'chapterPickerMode="edit"' in app
    assert "function pickerField(name)" in app
    assert 'pickerField("edit-start")' not in app
    assert 'pickerField("start-chapter")' in app
    assert "function closeChapterPicker()" in app
    assert 'window.loadEditCatalog=async function()' in bridge
    assert "setEditorCatalog(await response.json(),url)" in bridge
    assert 'for(let i=0;i<72;i++)' in bridge
    assert "pickerOriginalCatalog=parsedCatalog" in app


def test_editor_supports_existing_desktop_book_cleaner_settings():
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    assert 'id="edit-cleaner"' in html
    assert 'loadCurrentBookCleaner(task)' in app
    assert 'editCleanerInitial=' in app
    assert 'changes.cleaner_remove_patterns=patterns' in bridge


def test_progress_dialog_live_readonly_sync_and_manual_jobs_refresh():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert 'id="progress-refresh-now"' in html
    assert 'id="progress-auto-status"' in html
    assert "async function pollProgressNow(forceJobs=false)" in app
    assert "function scheduleProgressPoll(generation)" in app
    assert 'raw.githubusercontent.com/"+REPO+"/"+QUEUE_BRANCH+"/"+QUEUE_PATH' in app
    assert 'bind("progress-refresh-now","click",()=>pollProgressNow(true))' in app
    assert "progressGeneration++;progressTaskId=null" in app
    assert "GitHub unauthenticated REST quota" in app


def test_cover_review_requires_manifest_sha256_and_matching_task():
    js=(ROOT/"docs/site/review-inspector.js").read_text(encoding="utf-8")
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    assert 'id="review-drop-zone"' in html
    assert 'id="review-drop-files"' in html
    assert 'id="review-cover-status"' in html
    assert 'uniqueZipEntry(entries,"cover-preflight-manifest.json")' in js
    assert 'm.task_id!==selectedTask' in js
    assert 'await sha256Hex(imageBytes)!==m.cover_sha256' in js
    assert 'await sha256Hex(promptBytes)!==m.prompt_sha256' in js
    assert 'async function loadReviewFiles(files)' in js


def test_review_approval_has_both_txt_and_cover_evidence_and_no_browser_token():
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    script=(ROOT/"docs/site/review-inspector.js").read_text(encoding="utf-8")
    assert "window.audioReviewCoverEvidence=function()" in script
    assert "coverEvidence={task_id:selectedTask" in script
    assert "cover_evidence=window.audioReviewCoverEvidence?.()" in bridge
    assert "evidence,cover_evidence" in bridge


def test_site_command_does_not_claim_success_without_backend_acknowledgement():
    bridge=(ROOT/"docs/site/bridge.js").read_text(encoding="utf-8")
    assert 'const response=await api("/submit"' in bridge
    assert 'if(!id)throw Error("雲端沒有回傳操作識別碼")' in bridge
    assert 'notice("無法送出「"+label+"」："+error.message,"error");return null' in bridge
    assert "window.open(" not in bridge
    assert 'renderOperations([{request_id:id,op,status:"pending"' in bridge
    assert 'if(state.status==="completed"||state.status==="failed")' in bridge


def test_overview_auto_poll_reads_only_public_state_and_preserves_forms():
    app=(ROOT/"docs/site/app.js").read_text(encoding="utf-8")
    assert "async function syncOverviewQueue()" in app
    assert 'document.querySelector("dialog[open]")' in app
    assert 'setInterval(()=>{void syncOverviewQueue();},45000)' in app
    assert 'document.addEventListener("visibilitychange"' in app
    assert 'latest.revision>Number(queue.revision||0)' in app


def test_review_zip_reader_bounds_decompressed_size_before_decode():
    script=(ROOT/"docs/site/review-inspector.js").read_text(encoding="utf-8")
    assert 'uncompressed=dv.getUint32(off+24,true)' in script
    assert 'if(totalSize>80_000_000)' in script
    assert 'if(start+size>bytes.length)' in script


def test_gui_queue_uses_shared_columns_without_auth_explanation_card():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    css=(ROOT/"docs/site/style.css").read_text(encoding="utf-8")
    assert 'class="access-panel"' not in html
    assert 'id="audio-operations-show"' in html
    assert html.count('<col class="q-book">') == 2
    assert 'id="gui-queue-completed-tab"' in html
    assert 'table-layout:fixed' in css

def test_direct_use_removes_login_and_otp_but_keeps_worker_identity():
    html=(ROOT/"docs/site/index.html").read_text(encoding="utf-8")
    for name in ("app.js","bridge.js","cloud-log.js","review-inspector.js"):
        js=(ROOT/"docs/site"/name).read_text(encoding="utf-8")
        assert "audioAuth" not in js
    assert 'src="./auth.js' not in html
    assert not (ROOT/"docs/site/auth.js").exists()
    edge=(ROOT/"supabase/functions/audio-web-commands/index.ts").read_text(encoding="utf-8")
    assert "PUBLIC_WORKSPACE_ID" in edge
    assert "admin.auth.getUser" not in edge
    assert "jwtVerify(token,jwks" in edge
    assert "await runnerOf(req)" in edge
