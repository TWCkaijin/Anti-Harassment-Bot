import { useId, useRef, useState, type KeyboardEvent } from "react";
import type { RuntimeConfig } from "../services/api";
import { PROMPT_SECTION_FIELDS } from "../services/runtimeConfig";
import { Field } from "./SettingsFields";

export type PromptSection = "agent" | "gate";
const PROMPT_TABS: Array<{ id: PromptSection; label: string; hint: string }> = [
  { id: "agent", label: "主模型提示詞", hint: "回答使用者時使用" },
  { id: "gate", label: "內容審查（Gate）", hint: "審查輸入與回覆時使用" },
];

export default function PromptSettings({
  config,
  onChange,
  initialSection = "agent",
}: {
  config: RuntimeConfig;
  onChange: (config: RuntimeConfig) => void;
  initialSection?: PromptSection;
}) {
  const [section, setSection] = useState<PromptSection>(initialSection);
  const baseId = useId();
  const tabRefs = useRef<Record<PromptSection, HTMLButtonElement | null>>({ agent: null, gate: null });
  const onTabKey = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const index = PROMPT_TABS.findIndex((tab) => tab.id === section);
    const next = event.key === "Home" ? 0 : event.key === "End" ? PROMPT_TABS.length - 1
      : (index + (event.key === "ArrowRight" ? 1 : -1) + PROMPT_TABS.length) % PROMPT_TABS.length;
    setSection(PROMPT_TABS[next].id);
    tabRefs.current[PROMPT_TABS[next].id]?.focus();
  };
  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <div>
        <h3 className="text-xl font-bold">Prompt 設定</h3>
        <p className="mt-1 text-sm text-on-surface/60">
          各環境分別儲存。用上方切換主模型與內容審查兩類提示詞。
        </p>
      </div>
      <div role="tablist" aria-label="提示詞類別" className="grid grid-cols-2 gap-1 rounded-xl bg-surface-container p-1">
        {PROMPT_TABS.map((tab) => {
          const selected = tab.id === section;
          return (
            <button
              key={tab.id}
              ref={(node) => { tabRefs.current[tab.id] = node; }}
              type="button"
              role="tab"
              id={`${baseId}-${tab.id}-tab`}
              aria-selected={selected}
              aria-controls={`${baseId}-${tab.id}-panel`}
              tabIndex={selected ? 0 : -1}
              onClick={() => setSection(tab.id)}
              onKeyDown={onTabKey}
              className={`min-h-11 rounded-lg px-3 py-2 text-left transition-colors focus-visible:outline-2 focus-visible:outline-primary ${
                selected ? "bg-white text-primary shadow-sm" : "text-on-surface/65 hover:bg-white/60"
              }`}
            >
              <span className="block text-sm font-semibold">{tab.label}</span>
              <span className="block text-[0.6875rem] text-on-surface/55">{tab.hint}</span>
            </button>
          );
        })}
      </div>

      <section
        role="tabpanel"
        id={`${baseId}-gate-panel`}
        aria-labelledby={`${baseId}-gate-tab`}
        hidden={section !== "gate"}
        className="space-y-4 rounded-2xl border border-outline/15 bg-white p-5 shadow-sm"
      >
        <div>
          <h4 className="font-bold">聊天內容審查（Gate）</h4>
          <p className="mt-1 text-xs leading-relaxed text-on-surface/65">
            Gate 啟用時會依這兩段提示詞審查。修改後按「儲存變更」，再到「本次診斷測試」確認判定。
          </p>
        </div>
        <Field label="Gate 輸入審查提示詞（pre）">
          <textarea
            aria-describedby="gate-input-prompt-help"
            value={config.gate_prompt ?? ""}
            onChange={(event) => onChange({ ...config, gate_prompt: event.target.value })}
            rows={6}
            maxLength={20_000}
            className="input resize-y leading-6"
          />
        </Field>
        <p id="gate-input-prompt-help" className="text-xs text-on-surface/65">設定如何判斷使用者輸入，請填寫內容。</p>
        <Field label="Gate 回覆審查提示詞（post）">
          <textarea
            aria-describedby="gate-reply-prompt-help"
            value={config.gate_post_prompt ?? ""}
            onChange={(event) => onChange({ ...config, gate_post_prompt: event.target.value })}
            rows={8}
            maxLength={20_000}
            className="input resize-y leading-6"
          />
        </Field>
        <p id="gate-reply-prompt-help" className="text-xs text-on-surface/65">設定如何審查主模型產生的回覆，請填寫內容。</p>
      </section>

      <section
        role="tabpanel"
        id={`${baseId}-agent-panel`}
        aria-labelledby={`${baseId}-agent-tab`}
        hidden={section !== "agent"}
        className="space-y-4 rounded-2xl border border-outline/15 bg-white p-5 shadow-sm"
      >
      <div>
        <h4 className="font-bold">主模型提示詞</h4>
        <p className="mt-1 text-xs leading-relaxed text-on-surface/65">分段組成主模型的系統提示詞；欄位留空時使用程式內建內容。</p>
      </div>
      {PROMPT_SECTION_FIELDS.map(([key, label, rows]) => (
        <Field key={key} label={label}>
          <textarea
            value={config.agent_prompt_sections[key] ?? ""}
            rows={rows}
            onChange={(event) =>
              onChange({
                ...config,
                agent_prompt_sections: {
                  ...config.agent_prompt_sections,
                  [key]: event.target.value,
                },
              })
            }
            className="input resize-y leading-6"
            placeholder="留空使用程式內建內容"
          />
        </Field>
      ))}
      </section>
    </div>
  );
}
