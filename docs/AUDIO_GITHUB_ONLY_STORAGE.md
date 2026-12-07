# AUDIO 儲存政策：GitHub 優先，禁止複製 Artifact 至 Supabase

最後更新：2026-11-30

## 唯一主資料與存放位置

| 資料 | 權威儲存 | 使用方式 |
| --- | --- | --- |
| 原始章節 TXT、全書審核報告、封面原圖、影音成品 | GitHub Actions Artifacts | 來源 Workflows 按次上傳；後製直接引用原 Run |
| 章節目錄、書籍設定、排除／清理關鍵字 | GitHub `automation-state` | 依 URL／書籍識別碼讀取，保留可更新版本 |
| Gemini 介紹、Prompt 草稿、完整審核資訊 | GitHub `automation-state` | 成功才儲存；內容版本不符才重做 |
| 網頁審核索引 | GitHub `automation-state/web-reviews/*.json.gz` | 從成功的原始 Artifact 產生，不放完整 TXT；保留完整候選詞與指紋 |
| 網頁封面縮圖 | GitHub `automation-state/web-review-images/*.jpg` | 小縮圖，原始封面仍在 Artifact |
| 操作命令、工作狀態 | Supabase `Audio_Commands` | 只存小型結構化資料，不存 ZIP、TXT、原圖或影片 |
| 手動封面在瀏覽器上傳時的過渡檔 | Supabase Storage `audio-web-manual-covers` | **僅暫存**；GitHub 儲存成功後由 OIDC 工作機自動刪除 |

## 絕對規則

1. **禁止**工作機將 GitHub Artifacts、原始日誌、TXT、ZIP 或封面原圖二次上傳到 Supabase Storage。Edge `POST /stage` 固定回應 HTTP 410。
2. 每次成功的 TXT/封面流程：先把**原始成果**上傳 GitHub Actions Artifacts，再存一份經限量的 UI 索引至 Git Repo。
3. UI 直接讀 GitHub 索引，檢查 `task_id`、`run_id`、SHA-256。完整文字和原封面保留在 Artifacts；文字預覽只有首、中、末三章的限長抽樣，**不可誤標為全書原文**。
4. 編輯文字清理規則後的 Raw/Clean 對照可於瀏覽器運算，無須重新呼叫 Gemini 或將文字存到 SU。
5. GitHub Artifacts 有到期日（公開儲存庫最長 90 天）；需要永久保存的設定與小型分析應維持於 Git Repo，**不要承諾已過期 Artifact 仍可取得**。
6. GitHub `audio-export-artifacts.yml` 只有使用者主動要求匯出時才建立一次性合併 Artifact，不會再發送 `stage_audio_export` 至 SU。
7. 舊的 `audio-web-private-assets` 複製檔已清空；不再當作資料來源。

## 驗收檢查

- `tests/test_audio_github_only_storage.py` 驗證索引壓縮、SHA-256、原始 Artifact 保存與 SU 重複寫入禁令。
- `tests/test_audio_persistent_precompute.py` 驗證 URL 版本、快取命中與無重算。
- CI 包含 Python 全量測試、JavaScript 語法與桌面／手機 UI 驗收。

## 2026-12-07：任務進度不使用 Supabase

- 工作機直接輸出 stdout/stderr，GitHub Actions 保留原始日誌，不再鏡像日誌。
- 網頁讀取 GitHub 公開佇列、Run/Job/Step；完整日誌由原始 Run 連結開啟。
- 不使用 `Audio_Live_Events` 或日誌 Edge 路由，不新增清理排程。既有非日誌命令功能不在本次修改範圍。
