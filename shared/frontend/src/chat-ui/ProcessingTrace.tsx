import { useId, useState } from "react";

import { useI18n } from "./i18n";
import type { ProcessingTrace as ProcessingTraceData } from "./processingSteps";
import type { AnalysisEntry } from "../analysis";

interface ProcessingTraceProps {
  trace: ProcessingTraceData;
  analysis?: AnalysisEntry[];
  reasoning?: { text: string; kind: "text" | "summary"; stage: "understanding" | "answer" }[];
}

/** Provider explanations are labelled separately from observed processing. */
export default function ProcessingTrace({ trace, analysis = [], reasoning = [] }: ProcessingTraceProps) {
  const { t } = useI18n();
  const panelId = useId();
  const [disclosure, setDisclosure] = useState({ outcome: trace.outcome, expanded: false });
  // Default is collapsed (expanded = false). Only user interaction expands it.
  // When outcome transitions, it starts collapsed.
  const expanded = disclosure.outcome === trace.outcome ? disclosure.expanded : false;
  const running = trace.outcome === "running";
  const interrupted = trace.outcome === "error" || trace.outcome === "cancelled";
  const title = analysis.length > 0 ? t.analysisTitle : t.processingTraceTitle;

  return (
    <div className="min-w-0 text-on-surface/60">
      <button
        type="button"
        className="group/trace inline-flex min-h-8 max-w-full items-center gap-1.5 rounded-full py-1 pr-2 text-left text-[0.8125rem] transition-colors hover:text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        aria-label={title}
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={event => {
          const button = event.currentTarget;
          setDisclosure({ outcome: trace.outcome, expanded: !expanded });
          // Expanding a tall answer can move the control above a mobile scroll
          // viewport. Keep the user's chosen panel reachable after layout.
          if (!expanded) requestAnimationFrame(() => {
            if (button.isConnected) button.scrollIntoView?.({ block: "nearest", behavior: "instant" });
          });
        }}
      >
        <span aria-hidden="true" className="flex shrink-0">
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" focusable="false" className={`transition-transform duration-200 ${expanded ? "rotate-90" : ""}`}>
            <path d="m6 4 4 4-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
        <span className={`font-medium ${running ? "trace-shimmer" : ""}`}>{title}</span>
        <span role="status" className={`inline-flex items-center gap-1.5 ${interrupted ? "text-on-surface/75" : "text-on-surface/50"}`}>
          <span aria-hidden="true">·</span>
          <span>{t.processingOutcomes[trace.outcome]}</span>
          {running && (
            <span aria-hidden="true" className="inline-flex items-center text-primary" title="運作中">
              <svg className="h-3.5 w-3.5 animate-spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
                <path className="opacity-75" strokeLinecap="round" d="M12 2a10 10 0 0 1 10 10" />
              </svg>
            </span>
          )}
        </span>
      </button>
      <div id={panelId} hidden={!expanded} className="ml-[0.4375rem] mt-1 border-l border-outline/20 pb-1 pl-4">
        {reasoning.length > 0 && <section aria-label={t.reasoningTitle} className="my-3 rounded-lg border border-outline/10 bg-surface/70 p-3">
          <p className="text-xs font-semibold text-on-surface/75">{t.reasoningTitle}</p>
          <p className="mt-1 text-[0.6875rem] leading-relaxed text-on-surface/65">{t.reasoningCaption}</p>
          <div className="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap break-words text-xs italic leading-relaxed text-on-surface/75">
            {reasoning.map((entry, index) => <span key={index}>{index > 0 && reasoning[index - 1].stage !== entry.stage ? "\n\n" : ""}{entry.text}</span>)}
          </div>
        </section>}
        <p className="mt-2 text-[0.6875rem] leading-relaxed text-on-surface/55">{analysis.length ? t.analysisCaption : t.processingTraceCaption}</p>
        {analysis.length > 0 ? <ol aria-label={t.analysisSteps} className="mt-3 max-h-72 space-y-3 overflow-y-auto pr-1 text-xs">
          {analysis.map((entry, index) => <li key={`${entry.stage}-${index}`} className="space-y-1.5 rounded-lg border border-outline/10 bg-surface/70 p-3">
            <p className="font-semibold text-on-surface">{t.analysisStages[entry.stage]}</p>
            <p className="leading-relaxed">{entry.summary}</p>
            {entry.facts.length > 0 && <p className="leading-relaxed"><span className="font-medium">{entry.stage === "answer" ? t.analysisAnswerHighlights : t.analysisFacts}：</span>{entry.facts.join("；")}</p>}
            {entry.source_labels.length > 0 && <p className="leading-relaxed"><span className="font-medium">{t.analysisSources}：</span>{entry.source_labels.join("；")}</p>}
            {entry.limitations.length > 0 && <p className="leading-relaxed text-on-surface/65"><span className="font-medium">{t.analysisLimitations}：</span>{entry.limitations.join("；")}</p>}
          </li>)}
        </ol> : trace.steps.length > 0 && (
          <ol aria-label={t.processingTraceSteps} className="mt-3 max-h-60 space-y-2 overflow-y-auto pr-1 text-xs">
            {trace.steps.map((step, index) => {
              const active = running && index === trace.steps.length - 1;
              return (
                <li key={index} className="flex min-w-0 items-start gap-2" aria-current={active ? "step" : undefined}>
                  <span aria-hidden="true" className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${active ? "bg-primary motion-safe:animate-pulse" : "bg-outline/40"}`} />
                  <span className="min-w-0 flex-1 break-words">
                    {t.processingPhases[step.phase]}
                    {step.attempt > 0 && <span className="ml-1.5 text-on-surface/50">{t.processingAttempt(step.attempt + 1)}</span>}
                  </span>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </div>
  );
}
