# 2026-11-30 最終驗收紀錄

**判定：評測 API 已可本機串接，整體產品暫緩最終簽收。** 法律知識庫有可核對的內容缺漏，聯絡資訊分流會誤接申訴問題，清除對話會鎖住傳送。下列問題依本次實際使用者影響排列。

受測版本為 `refactor/handover` 工作樹，基底 commit `6c6fee0`，含當時既有的聊天 UI 修改及本次評測端點。範圍涵蓋 516 個已追蹤檔案的清點與搜尋、Client、Admin、共用推論與遮罩、Firestore Rules、Functions 封裝、部署設定與交接文件。真實推論經本機 HTTP 服務讀取 dev 的 `app-dev` 並連 OpenRouter。當時的主模型設定為 `openai/gpt-oss-120b`，Gate 開關為關閉。正式站、正式 IAM、實驗室外網連通性及高併發流量仍待部署後驗證。驗收過程未變更雲端資料或設定。

## 已確認的產品問題

| 優先度 | 問題及證據 | 修復後應驗收的行為 |
| --- | --- | --- |
| 高 | **法條來源摘要漏掉立法目的。** 新端點以 JSON 及 SSE 回答同一道《性騷擾防治法》第一條立法目的問題，均檢索成功，卻將第二項的適用規則當作目的。JSON 還附上正確的官方第一條連結。唯讀檢查 dev 的 `rag_documents/law-D0050074-1`，其摘要只有適用規則與申訴期限提醒，缺少第一項的防治性騷擾及保護被害人權益。單一法條的兩次觀察不能推算整庫正確率。[官方條文](https://www.moj.gov.tw/2204/2645/2735/2740/31690/post) | 核對該筆匯入來源與全文，分開測「立法目的」與「何時適用其他法律」，逐題核對回答、引文及來源段落。 |
| 高 | **申訴問題被誤轉成電話查詢。** 在真實分流程式加本地模型替身下，「民國113年發生還可以申訴嗎」進入 `official_contact`，只回專線。「高雄市政府受理申訴的期限」只回總機。同時問勞工局電話和期限也漏掉期限。[聯絡資訊分流](../shared/python/rag_core/core/official_contacts.py) | 分別測純聯絡資訊、年份、法條號碼、機關加期限，以及電話與程序的混合問題。 |
| 高 | **直接打 API 的後端遮罩漏掉常見電話格式。** 用虛構電話測試後端匿名化，含括號的本地市話及電子郵件會被遮罩，無括號分隔市話與國際格式手機則原樣保留。直接用 API 的評測方缺少瀏覽器那一層遮罩。[後端遮罩規則](../shared/python/rag_core/core/anonymizer.py) | 以合成內容驗證兩類號碼進入模型前的文字，同時檢查日期與條次不會被遮錯。 |
| 高 | **清除所有對話後無法繼續傳送。** Chrome 單一分頁先聊天再執行「清除所有對話」，立即顯示其他分頁已更新，下一則訊息的傳送按鈕停用。刪除 storage key 後，本分頁仍持有舊快照。[對話儲存與清除](../client/frontend/src/hooks/useConversation.ts) | 單分頁清除後能直接開始新對話；真正的跨分頁同時修改仍可偵測。 |
| 中 | **背景工作的恢復可被過期紀錄擋住。** 交易資料替身中，排入兩筆已過期 queued 工作及一筆有效待派送工作，查詢上限設 2，連續兩次執行各檢查 2 筆、恢復 0 筆。程式先截取最舊紀錄再跳過過期項目；預設上限是 100。正式環境發生頻率未知。[管理端工作恢復](../admin/backend/admin_app/jobs.py) | 前頁全為過期紀錄時仍能找到有效待派送工作，重跑不重複派送。 |
| 中 | **回覆澄清選項後，引用區塊消失。** Chrome 確認選項值已送出，文字紀錄也有問題及答案，但儲存的 `replyContext.answers` 為空、畫面找不到引用。[澄清送出](../client/frontend/src/hooks/useConversation.ts) | 送出後及重新整理後都保留問題和選項的關聯。 |
| 中 | **Client 設定面板缺少鍵盤關閉與對話框語意。** Chrome 按 Escape 後仍開啟，無障礙樹無 dialog 角色。[設定面板](../client/frontend/src/components/SettingsPanel.tsx) | 鍵盤可關閉並回到原觸發按鈕，輔助工具可辨識面板與標題。 |

## 驗收工具、材料與品質門檻

- **舊版四層評測與 v4 不相容。** `--contract-version 4` 在命令列直接退出 2。預設值 2 會明確送出已退役的契約，v4 後端回 422。舊工具只讀 App Check header。其 8 筆離線案例與效能工具的 3 筆合成錄製資料只適合驗證工具。新端點的送測請求請使用本次文件中的 v4 範例。[四層評測程式](../admin/tests/reliability/four_layer_eval.py) · [評測 API 手冊](EVALUATION_API.md)
- **原始瀏覽器腳本 7/12 通過。** Client chat 與首頁、Client processing、Admin batch 與 diagnostics 這 5 支未跑到原定結尾。失敗點包括假設遮罩確認預設開啟、尋找已停用的圖片上傳、過時的導覽文字，以及同時比對兩個「處理中」元素。暫存腳本顯式開啟遮罩確認後，桌面與手機各完成 3 次聊天、重載與匯出。批次頁更新導覽文字後仍有後續內容斷言逾時，完整批次瀏覽器流程待重驗。
- **Admin 的 Tiny NER 遮罩實驗未達門檻。** Chrome 的本機 WASM 完成 120/120 個合成案例，precision 82.66%、recall 86.67%。其中 40 筆保留集為 79.66%、85.45%，`gatePassed=false`。另一組未經人工核定的 16 筆合成資料漏掉 3 個組織名稱。這些數據限於 Admin 驗證頁；Client 使用另一套遮罩流程。[遮罩實驗](browser-masking/README.md)
- **交接資料缺件。** 交接文件要求另行移交 `resource/legal/README.md` 及官方法源快照。本機缺少該 README，`resource/legal/official/` 為空。從這份 checkout 無法用快照重建、核對當時的法規匯入。[交接文件](HANDOVER.md)

## 實測紀錄

| 測試範圍 | 結果與涵蓋 |
| --- | --- |
| 真實 eval HTTP、dev Firestore 與 OpenRouter | 啟用 App Check 後，普通聊天無 App Check 回 401，評測無金鑰回 401。授權後，一題合成支持情境在 26.21 秒回 200，有完整 `reply` 與 `Cache-Control: no-store`。公開法規題 SSE 回 200，經 progress、analysis、delta 到 done，回傳 1 筆引用、檢索狀態 ok。同題 JSON 複驗也回 200；兩次內容缺漏見上表。 |
| 獨立 Gate 模型 | 另取 dev 設定的 Gate 模型，獨立評 4 個合成案例，前置及後置各有 1 筆允許、1 筆拒絕，4/4 與預期一致，單次 0.47–1.08 秒。dev 聊天的 Gate 開關維持關閉。另以 24 筆一般與 15 筆電話案例跑 dry-run，僅檢查案例結構。 |
| 評測端點回歸 | 檢查未設定及錯誤摘要 404、無效金鑰 401、一般聊天仍要求 App Check、v2 回 422、兩個 alias 共用 429 與 Retry-After、JSON/SSE 成功與快取行為。部署測試確認摘要僅送入 Client 後端，格式錯誤在部署前拒絕。手冊的金鑰產生與 curl 範例亦逐字通過本機 Firebase WSGI 轉接器，該次使用合成模型。[端點測試](../client/tests/test_evaluation_api.py) |
| Python 與 Functions | 完整 pytest **1,416 項通過**，73.78 秒。Ruff lint 與格式通過。獨立乾淨封裝的 Client 59 個檔案、Admin 70 個檔案，均可用各自相依套件載入；確認兩個評測路徑只出現在 Client。 |
| 前端 | Shared 273、Client 166、Admin 265，共 **704 項通過**，三套 lint 與兩端 production build 通過。另建置啟用 App Check 的 Client，Admin 正式及 preview 的遮罩驗證頁封裝邊界亦通過。首次高併行遇到時限，以 2 個 worker、單例 30 秒重跑。桌面及手機瀏覽器另測聊天遮罩、摘要修改與重新回答、下載 JSON、檢索設定、Admin 設定、語料匯入預覽與工作操作；使用 fixture，無外部模型呼叫。 |
| Firestore Rules | Firebase CLI 15.33.0、Node 24.12.0、Java 25.0.2 在 Emulator 執行。四個資料庫、15 個集合、640 次應拒絕操作；身分正向對照通過，**11/11 通過**。機器原有 15.26.0 執行同一腳本失敗。 |
| 原始碼與文件 | 40 份已追蹤 Markdown 的掃描中，122 個蒐集到的本地相對連結可解析。Gitleaks 掃描當時的已追蹤工作樹無發現。掃描範圍不含歷史提交及本機受忽略憑證。 |

## 重跑

在專案根目錄執行，依賴版本見 README。外部呼叫的 URL、金鑰管理與範例請見[線上評測 API](EVALUATION_API.md)。每次線上重測請記錄模型、Gate 開關、語料版本與測試時間，以便和本次 dev 結果比較。

```sh
uv run --frozen python -m pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
pnpm -r lint
pnpm --filter @rag/shared exec vitest run --maxWorkers=2 --testTimeout=30000
pnpm --filter @rag/client exec vitest run --maxWorkers=2 --testTimeout=30000
pnpm --filter @rag/admin exec vitest run --maxWorkers=2 --testTimeout=30000
pnpm -r build
pnpm test:rules
uv run --frozen python scripts/build_functions.py --discovery-venv
uv run --frozen python scripts/quality/check_source_package.py
```
