import type { RuntimeConfig } from "../services/api";
import { MaterialIcon } from "@rag/shared/chat-ui";
import { DEFAULT_PIPELINE } from "@rag/shared/pipeline";
import RerankSettings, { ProviderSortField } from "./RerankSettings";
import { MaskScopeFields, PipelineSwitchFields } from "./PipelineSettingsEditor";
import { Field, SettingsSection, Toggle } from "./SettingsFields";
import GateModelField from "./GateModelField";

const SECTIONS = [
  { id: "settings-model", label: "模型" },
  { id: "settings-retrieval", label: "檢索與重排" },
  { id: "settings-gate", label: "內容審查" },
  { id: "settings-privacy", label: "隱私遮罩" },
  { id: "settings-workflow", label: "處理流程" },
  { id: "settings-developer", label: "開發者" },
  { id: "settings-maintenance", label: "維護模式" },
] as const;

export default function SystemSettings({
  config,
  savedMaintenanceMessage,
  onOpenGatePrompts,
  onChange,
  csrfToken,
}: {
  csrfToken: string;
  config: RuntimeConfig;
  savedMaintenanceMessage?: string;
  onOpenGatePrompts: () => void;
  onChange: (config: RuntimeConfig) => void;
}) {
  const set = (updates: Partial<RuntimeConfig>) => onChange({ ...config, ...updates });
  const pipeline = { ...DEFAULT_PIPELINE, ...config.pipeline };
  const maintenanceOn = !!savedMaintenanceMessage?.trim();
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h3 className="text-xl font-bold">系統設定</h3>
        <p className="mt-1 text-sm text-on-surface/60">設定只作用於目前環境，按下方「儲存變更」後生效。</p>
      </div>

      <nav aria-label="設定分類" className="scroll-strip sticky -top-6 z-10 -mx-2 bg-surface px-2 py-3">
        <ul className="flex gap-2 sm:flex-wrap">
          {SECTIONS.map((section) => (
            <li key={section.id} className="shrink-0">
              <a
                href={`#${section.id}`}
                onClick={(event) => {
                  event.preventDefault();
                  const target = document.getElementById(section.id);
                  target?.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
                  target?.querySelector<HTMLElement>("h4")?.focus({ preventScroll: true });
                }}
                className="inline-flex min-h-9 items-center rounded-full border border-outline/20 bg-white px-3 text-xs font-medium text-on-surface/75 hover:border-primary/40 hover:text-primary focus-visible:outline-2 focus-visible:outline-primary"
              >
                {section.label}
              </a>
            </li>
          ))}
        </ul>
      </nav>

      <SettingsSection id="settings-model" icon="smart_toy" title="模型設定" description="主模型、供應商路由與生成參數。">
        <Field label="OpenRouter Model">
          <input value={config.openrouter_model} onChange={(event) => set({ openrouter_model: event.target.value })} className="input" />
        </Field>
        <ProviderSortField config={config} onChange={set} />
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Temperature">
            <input type="number" min="0" max="2" step="0.05" value={config.temperature} onChange={(event) => set({ temperature: Number(event.target.value) })} className="input" />
          </Field>
          <Field label="Top P">
            <input type="number" min="0.01" max="1" step="0.05" value={config.top_p} onChange={(event) => set({ top_p: Number(event.target.value) })} className="input" />
          </Field>
          <Field label="Max tokens">
            <input type="number" min="0" max="8192" value={config.max_tokens} onChange={(event) => set({ max_tokens: Number(event.target.value) })} className="input" />
            <span className="mt-1 block text-[0.6875rem] text-on-surface/50">0 表示不設定上限</span>
          </Field>
          <Field label="思考等級">
            <select value={config.reasoning_effort} onChange={(event) => set({ reasoning_effort: event.target.value as RuntimeConfig["reasoning_effort"] })} className="input">
              <option value="none">關閉</option>
              <option value="minimal">最少</option>
              <option value="low">低</option>
              <option value="medium">中</option>
              <option value="high">高</option>
              <option value="xhigh">很高</option>
              <option value="max">最大</option>
            </select>
            <span className="mt-1 block text-[0.6875rem] text-on-surface/50">需使用支援 reasoning 的模型</span>
          </Field>
        </div>
      </SettingsSection>

      <SettingsSection id="settings-retrieval" icon="manage_search" title="檢索與重排" description="資料檢索的數量、門檻、集合，以及檢索後的重排。">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="RAG Retrieval Top K">
            <input type="number" min="1" max="20" value={config.rag_retrieval_top_k} onChange={(event) => set({ rag_retrieval_top_k: Number(event.target.value) })} className="input" />
          </Field>
          <Field label="RAG Distance Threshold">
            <input
              type="number" min="0" max="2" step="0.01"
              value={config.rag_distance_threshold ?? ""}
              onChange={(event) => set({ rag_distance_threshold: event.target.value === "" ? null : Number(event.target.value) })}
              className="input" placeholder="停用"
            />
            <span className="mt-1 block text-[0.6875rem] text-on-surface/50">0–2；留空表示停用，數值越小代表越相似</span>
          </Field>
        </div>
        <fieldset className="space-y-3">
          <legend className="mb-2 text-xs font-semibold text-on-surface/60">檢索集合</legend>
          <div className="grid gap-3 sm:grid-cols-3">
            {(["law", "judgment", "remedy"] as const).map((key) => (
              <Field key={key} label={key}>
                <input value={config.rag_collections[key]} onChange={(event) => set({ rag_collections: { ...config.rag_collections, [key]: event.target.value } })} className="input" />
              </Field>
            ))}
          </div>
        </fieldset>
        <div className="space-y-4 rounded-xl bg-surface-container-low p-4">
          <Toggle label="啟用 Reranking" checked={config.rag_rerank_enabled ?? false} onChange={(checked) => set({ rag_rerank_enabled: checked })} />
          <p className="text-xs text-on-surface/60">資料檢索開啟時，才會對檢索結果重排。</p>
          <RerankSettings config={config} onChange={set} csrfToken={csrfToken} framed={false} />
        </div>
      </SettingsSection>

      <SettingsSection id="settings-gate" icon="verified_user" title="內容審查（Gate）" description="啟用後，Gate 會先審查使用者輸入，再審查主模型回覆。審查失敗或逾時時會隱藏回覆並提供重試。">
        <Toggle label="啟用聊天內容審查" checked={config.gate_enabled ?? false} onChange={(gate_enabled) => set({ gate_enabled })} />
        <GateModelField value={config.gate_model ?? ""} onChange={(gate_model) => set({ gate_model })} />
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Gate 逾時（秒）">
            <input type="number" min="1" max="60" step="1" value={config.gate_timeout_seconds ?? 10} onChange={(event) => set({ gate_timeout_seconds: Number(event.target.value) })} className="input" />
          </Field>
          <div>
            <Field label="Jev 判定門檻">
              <input
                type="number" min={0.5} max={1} step={0.01}
                value={Number.isNaN(config.gate_jev_threshold) ? "" : config.gate_jev_threshold ?? 0.7}
                onChange={(event) => set({ gate_jev_threshold: event.target.valueAsNumber })}
                aria-describedby="gate-jev-threshold-help"
                className="input"
              />
            </Field>
            <p id="gate-jev-threshold-help" className="mt-1 text-[0.6875rem] leading-relaxed text-on-surface/55">
              0.50–1.00，輸入與回覆審查共用。Jev 對判定的信心低於門檻時，這輪不會採用、改請使用者重試。調高較嚴格但較常卡住；調低較少卡住，但會接受較不確定的判定。
              {!(config.gate_model ?? "").replace(/^~/, "").startsWith("typesafe/jev") && " 目前的 Gate 模型不是 Jev，此門檻不會生效。"}
            </p>
          </div>
        </div>
        <button type="button" onClick={onOpenGatePrompts} className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-primary/20 px-3 text-sm font-medium text-primary hover:bg-primary/5 focus-visible:outline-2">
          <MaterialIcon icon="edit_note" size={18} />
          編輯內容審查提示詞
        </button>
      </SettingsSection>

      <SettingsSection id="settings-privacy" icon="shield_with_heart" title="隱私遮罩" description="瀏覽器會先遮罩文字再送出；這裡控制後端的第二層遮罩。">
        <Toggle label="後端 PII 遮罩（第二層）" checked={config.enable_anonymization} onChange={(checked) => set({ enable_anonymization: checked })} />
        <Toggle label="姓名辨識模型（本機 NER，補強第二層）" checked={config.enable_name_ner ?? false} onChange={(checked) => set({ enable_name_ner: checked })} />
        <p className="text-xs text-on-surface/60">啟用後，後端會用本機模型找出沒有語境提示的姓名，伺服器啟動時才從作者來源下載權重。模型載入失敗時只用規則；若部署設定 NAME_NER_REQUIRED=1，這個開關不影響，一律啟用且失敗即停止服務。</p>
        <MaskScopeFields value={pipeline} onChange={(next) => set({ pipeline: next })} maskingEnabled={config.enable_anonymization} />
      </SettingsSection>

      <SettingsSection id="settings-workflow" icon="account_tree" title="處理流程" description="每輪對話會執行的步驟、歷史預算與內容處理方式。">
        <fieldset aria-label="處理流程開關" className="space-y-3">
          <PipelineSwitchFields value={pipeline} onChange={(next) => set({ pipeline: next })} />
        </fieldset>
        <Toggle label="預留圖片設定（目前停用）" checked={config.enable_image_upload} onChange={(checked) => set({ enable_image_upload: checked })} />
        <p className="text-xs leading-relaxed text-on-surface/65">目前 Client 與 Admin 診斷端點均拒絕圖片。此欄位只保留既有設定值，不能啟用上傳。</p>
      </SettingsSection>

      <SettingsSection id="settings-developer" icon="code" title="開發者選項" description="只在除錯時開啟。">
        <Toggle label="Development mode" checked={config.development_mode} onChange={(checked) => set({ development_mode: checked })} />
        <Toggle label="顯示模型 Thinking 過程" checked={config.enable_reasoning_display ?? false} onChange={(checked) => set({ enable_reasoning_display: checked })} />
        <p className="text-xs leading-relaxed text-on-surface/65">
          預設關閉。開啟後，聊天介面可顯示模型傳回的推理文字，可能包含內部提示；需同時啟用分析摘要並使用支援 reasoning 的模型。此開關不影響模型的思考等級。
        </p>
      </SettingsSection>

      <SettingsSection id="settings-maintenance" icon="construction" title="維護模式" description="填寫訊息並儲存後會暫停聊天，使用者將看到這段訊息。">
        <p className={`rounded-lg px-3 py-3 text-sm font-semibold ${maintenanceOn ? "bg-error/10 text-error" : "bg-surface-container-low text-on-surface/65"}`}>
          {maintenanceOn ? "目前服務已暫停（維護模式）" : "目前維護模式已關閉"}
        </p>
        <Field label="維護訊息">
          <textarea value={config.maintenance_message ?? ""} onChange={(event) => set({ maintenance_message: event.target.value })} rows={3} className="input resize-y leading-6" placeholder="留空表示關閉維護模式" />
        </Field>
        <p className="text-xs leading-5 text-on-surface/60">清空後按「儲存變更」即可恢復服務。</p>
        <button type="button" onClick={() => set({ maintenance_message: "" })} disabled={!config.maintenance_message} className="min-h-11 rounded-lg border border-outline/25 px-3 text-sm font-semibold text-on-surface hover:bg-surface-container disabled:opacity-50">
          清空維護訊息
        </button>
      </SettingsSection>
    </div>
  );
}
