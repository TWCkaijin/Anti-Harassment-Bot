import { useId, useState } from "react";

const CUSTOM = "__custom__";

/**
 * Gate models known to work. Non-Jev models are called with a strict JSON schema and a
 * 128-token limit, so they need structured-output support; reasoning models may run out.
 */
const GATE_MODELS = [
  { id: "typesafe/jev-1.14-20261014", label: "Jev 1.14（專用審查）", note: "以 Decisions API 判定，可設定「Jev 判定門檻」。" },
  { id: "openai/gpt-oss-120b", label: "GPT-OSS 120B", note: "目前的主模型；未指定 Gate 模型時會沿用主模型。屬推理模型，128 token 上限下可能無法完成判定。" },
  { id: "openai/gpt-4.1-mini", label: "GPT-4.1 mini", note: "非推理模型，支援結構化輸出。" },
  { id: "openai/gpt-4o-mini", label: "GPT-4o mini", note: "非推理模型，成本較低。" },
  { id: "qwen/qwen3-235b-a22b-2507", label: "Qwen3 235B Instruct", note: "非推理模型，中文理解佳。" },
  { id: "mistralai/mistral-small-3.2-24b-instruct", label: "Mistral Small 3.2", note: "非推理模型，成本最低。" },
] as const;

export default function GateModelField({ value, onChange }: { value: string; onChange: (model: string) => void }) {
  const selectId = useId();
  const noteId = useId();
  const preset = GATE_MODELS.find((model) => model.id === value);
  const [custom, setCustom] = useState(!preset);
  const selected = custom ? CUSTOM : (preset?.id ?? CUSTOM);
  const note = custom ? "輸入 OpenRouter 模型 ID；需支援結構化輸出（structured outputs）。" : preset?.note;
  return (
    <div className="space-y-2">
      <label htmlFor={selectId} className="text-xs font-semibold text-on-surface/60">Gate 模型</label>
      <select
        id={selectId}
        aria-describedby={noteId}
        value={selected}
        onChange={(event) => {
          const next = event.target.value;
          setCustom(next === CUSTOM);
          if (next !== CUSTOM) onChange(next);
        }}
        className="input"
      >
        {GATE_MODELS.map((model) => (
          <option key={model.id} value={model.id}>{model.label}</option>
        ))}
        <option value={CUSTOM}>自訂模型…</option>
      </select>
      {custom && (
        <label className="block">
          <span className="text-xs font-semibold text-on-surface/60">自訂 Gate 模型 ID</span>
          <input value={value} onChange={(event) => onChange(event.target.value)} className="input" placeholder="例如：openai/gpt-4.1-mini" />
        </label>
      )}
      <p id={noteId} className="text-xs leading-relaxed text-on-surface/60">
        {note}
        {!custom && <span className="ml-1 font-mono text-[0.6875rem] text-on-surface/45">{value}</span>}
      </p>
    </div>
  );
}
