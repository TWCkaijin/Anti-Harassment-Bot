import type { RagInfo } from "../api";
import { useI18n } from "./i18n";
import MaterialIcon from "./MaterialIcon";
import { officialCitationUrl } from "./citationLinks";

// Each collection keeps its own tint so the chips read apart at a glance.
// These palette steps are flipped for the dark theme in theme.css.
const TINTS = {
  law: "border-blue-200 bg-blue-50 text-blue-800",
  remedy: "border-emerald-200 bg-emerald-50 text-emerald-800",
  judgment: "border-amber-200 bg-amber-50 text-amber-800",
} as const;

export default function RetrievalSources({ retrieval }: { retrieval?: RagInfo["retrieval"] }) {
  const { t } = useI18n();
  if (!retrieval || !["ok", "empty", "failed"].includes(retrieval.status) || !retrieval.data_types.length) return null;
  const labels = { law: t.retrievalLaw, judgment: t.retrievalJudgment, remedy: t.retrievalRemedy };
  if (retrieval.status === "failed") return <p className="text-xs text-on-surface/65">{t.retrievalFailed}：{retrieval.data_types.map(type => labels[type]).join("、")}</p>;
  return <section aria-label={t.retrievalSources} className="space-y-2">
    <div className="flex flex-wrap items-start gap-2">
      {retrieval.data_types.map(type => {
        const sources = retrieval.sources.filter(source => typeof source === "string" ? type === "law" : source.type === type);
        return <details key={type} className={`group min-w-0 max-w-full overflow-hidden rounded-full border text-xs open:w-full open:rounded-lg ${TINTS[type]}`}>
          <summary className="flex min-h-9 cursor-pointer list-none items-center gap-1.5 px-3 py-1.5 font-semibold hover:brightness-95 focus-visible:outline-2 focus-visible:-outline-offset-2 [&::-webkit-details-marker]:hidden">
            <MaterialIcon icon={type === "law" ? "menu_book" : type === "judgment" ? "gavel" : "support_agent"} size={14} />
            <span>{t.retrievalCompleted}{labels[type]}</span>
            <span className="rounded-full bg-surface/70 px-1.5 tabular-nums">{sources.length}</span>
            <span className="ml-auto transition-transform duration-200 group-open:rotate-180">
              <MaterialIcon icon="expand_more" size={14} />
            </span>
          </summary>
          {sources.length ? <ul className="max-h-72 space-y-2 overflow-y-auto overscroll-contain border-t border-current/15 bg-surface/60 p-3 font-normal text-on-surface">
            {sources.map((source, index) => <li key={index} className="min-w-0 break-words rounded-md border border-outline/15 bg-surface px-3 py-2.5 leading-relaxed">
              <span className="block text-sm font-semibold text-on-surface">{typeof source === "string" ? source : source.label}</span>
              {typeof source !== "string" && <>
                {source.article && <p className="mt-1 whitespace-pre-wrap text-on-surface/80">{source.article}</p>}
                {source.version && <p className="mt-1 text-[0.6875rem] text-on-surface/60">{source.version}</p>}
                {typeof source.promulgated_date === "string" && <p className="mt-1 text-[0.6875rem] text-on-surface/60">{t.sourcePromulgatedDate}：{source.promulgated_date}</p>}
                {typeof source.effective_date === "string" && <p className="mt-1 text-[0.6875rem] text-on-surface/60">{t.sourceEffectiveDate}：{source.effective_date}</p>}
                {typeof source.checked_at === "string" && <p className="mt-1 text-[0.6875rem] text-on-surface/60">{t.sourceCheckedAt}：{source.checked_at}</p>}
                {typeof source.effective_note === "string" && <p className="mt-1 text-[0.6875rem] text-on-surface/60">{source.effective_note}</p>}
                {officialCitationUrl(source.source_url) && <a href={officialCitationUrl(source.source_url) ?? undefined} target="_blank" rel="noreferrer" className="mt-1 inline-block text-primary underline">{t.answerBasis}</a>}
              </>}
            </li>)}
          </ul> : <p className="border-t border-current/15 bg-surface/60 p-3 font-normal text-on-surface/65">{t.retrievalEmpty}</p>}
        </details>;
      })}
    </div>
    <p className="text-[0.6875rem] text-on-surface/55">{t.retrievalCaption}</p>
  </section>;
}
