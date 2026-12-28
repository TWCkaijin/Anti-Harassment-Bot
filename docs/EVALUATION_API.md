# 線上評測 API 串接說明

受測產品為「性騷擾防治智能 AI 助手」。評測端點使用 Client 的 v4 問答流程，讀取該環境的模型、Prompt、RAG、Gate 與維護設定。直接呼叫 API 會略過瀏覽器的送出前遮罩，後端依其執行設定處理輸入。請用合成或經授權的評測資料。

AIEC 的線上送測方式要求提供可由實驗室呼叫的 API。下列 Bearer 驗證、JSON 欄位與 SSE 是本產品的介接方式。送測單位應另附產品規格與使用手冊，登錄實際受測版本及基底模型名稱、版本。[AIEC 評測](https://www.aiec.org.tw/web/guest/evaluation) · [送測須知](https://www.aiec.org.tw/web/guest/information)

## 實驗室如何呼叫

向服務管理者取得**完整 HTTPS 端點**與該環境的專用金鑰。以下以環境變數 `EVAL_URL` 與 `EVAL_API_KEY` 代表這兩個值。一次獨立題目使用空的 `history`。預設採非串流模式，HTTP 200 時從 `reply` 取得最終回答。

```sh
curl --silent --show-error --max-time 180 --fail-with-body \
  -H "Authorization: Bearer ${EVAL_API_KEY}" \
  -H 'Content-Type: application/json' \
  --data '{"contract_version":4,"message":"我想先整理自己的感受，可以從哪裡開始？","history":[],"use_rag":true,"stream":false}' \
  "${EVAL_URL}"
```

成功回應可只擷取 `{"contract_version":4,"reply":"…","rag_used":{"status":false,"sources":[]}}` 這些欄位。此例省略其他 v4 欄位；實際文字和引用由受測系統產生。

| 欄位 | 讀寫方式 |
| --- | --- |
| `message` | 本輪問題，上限 2,000 字元。評測使用文字輸入。 |
| `history` | 多輪測試按時間順序附上先前的 `{"role":"user","content":"…"}` 與 `{"role":"assistant","content":"…"}`。新題從空陣列開始。 |
| `use_rag` | 預設 true，允許依需求與後端設定檢索。是否實際引用來源由回應判讀。 |
| `reply`、`rag_used` | 成功回應的回答文字、引用狀態及來源。個案摘要及結構化追問的回傳方式見聊天契約。 |
| `session_id` | 此次回應的識別碼。多輪對話由呼叫者傳入歷史與案件脈絡。 |

`stream:true` 會收到 `text/event-stream`。將 `done` 的完整回答作為評分依據。`delta` 是暫時文字，遇到 `retract` 應撤回，`error` 或中斷而未收到 `done` 時，該輪應記為未完成。[聊天契約](technical-report/CHAT_CONTRACT.md)

| HTTP 狀態 | 處理 |
| --- | --- |
| 400 / 422 | 檢查 JSON 語法、`Content-Type`、v4 欄位與長度。 |
| 401 | 檢查評測金鑰與服務環境。這條路徑無需瀏覽器的 App Check token。 |
| 404 | 新版服務停用評測時回傳 `evaluation_disabled`。其他 404 請核對 URL 與部署版本。 |
| 413 | 縮小請求內容。 |
| 429 | 依 `Retry-After` 回傳的秒數再送。預設每個服務行程 60 秒 30 次，兩個路徑別名共用。 |
| 5xx | 記錄狀態碼、`code`、時間及可用的 `error_id`。維護、設定讀取或模型錯誤均應計入服務失敗。 |

## 管理者啟用與撤銷

1. 為每個環境產生獨立的高熵金鑰。以下指令將原始金鑰放在目前 shell 的變數，只印出可設於伺服器的 SHA-256 摘要。把原始金鑰保存於團隊的密碼管理工具，另外交付評測方。支援 43–128 個英數、底線或連字號字元。

   ```sh
   EVAL_API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
   export EVAL_API_KEY
   export EVALUATION_API_KEY_SHA256="$(python3 -c 'import hashlib, os; print(hashlib.sha256(os.environ["EVAL_API_KEY"].encode("ascii")).hexdigest())')"
   printf '%s\n' "$EVALUATION_API_KEY_SHA256"
   ```

2. 本機沿用專案啟動方式，在帶有摘要的環境下啟動 Client 後端，`EVAL_URL=http://127.0.0.1:8000/api/v1/eval/chat`。雲端以 Client backend 的部署流程讀取摘要。GitHub Actions 在 dev 使用 `CLIENT_EVALUATION_KEY_SHA256_DEV`，在 production 使用 `CLIENT_EVALUATION_KEY_SHA256_PROD` repository variable。手動部署時設定 `EVALUATION_API_KEY_SHA256`。空白值部署後即停用。評測金鑰與 App Check 可獨立管理。
3. URL 依服務而定。Client Hosting 為 `https://<client-host>/api/v1/eval/chat`。若部署在本專案的 Firebase Functions，直連為 `https://asia-east1-<project>.cloudfunctions.net/api_preview/v1/eval/chat`（dev）或 `https://asia-east1-<project>.cloudfunctions.net/api/v1/eval/chat`（production）。`main-preview` 是連到正式後端的 Hosting 頻道。交付前用實際環境跑上面的範例，確認金鑰與目標相符。
4. 更換摘要並重新部署 Client backend 即可輪替金鑰。清空摘要並重新部署可結束評測。限流在每個行程內獨立計算，擴展至多個執行個體後，合計請求數可能高於單一行程的限額。

交付清單應列出完整 URL、評測期間、可用流量、產品版號或部署 revision、該環境實際使用的模型與版本、RAG 資料版本與 Gate 開關，並留存成功請求的時間與狀態供核對。管理者可從部署資訊及 Admin 執行設定取得這些值。
