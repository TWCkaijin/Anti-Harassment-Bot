import { useEffect, useRef, useState } from "react";
import { MaterialIcon } from "@rag/shared/chat-ui";
import { errorMessage } from "@rag/shared/browser";
import {
  getOfficialContacts,
  resetOfficialContacts,
  saveOfficialContacts,
  type AgencyName,
  type OfficialContact,
  type OfficialContactCatalog,
} from "../services/api";
import { Field } from "./SettingsFields";

type Draft = OfficialContact & { key: string; aliasText: string };

const today = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Taipei" });
const toDraft = (contact: OfficialContact): Draft => ({
  ...contact,
  key: crypto.randomUUID(),
  aliasText: contact.aliases.join(", "),
});
const fromDraft = (draft: Draft): OfficialContact => ({
  label: draft.label.trim(),
  aliases: draft.aliasText.split(/[,，、]/).map((alias) => alias.trim()).filter(Boolean),
  phone: draft.phone.trim(),
  extension: draft.extension?.trim() || null,
  source_url: draft.source_url.trim(),
  checked_at: draft.checked_at,
});

type NameDraft = AgencyName & { key: string; wrongText: string };
const toNameDraft = (name: AgencyName): NameDraft => ({ ...name, key: crypto.randomUUID(), wrongText: name.wrong.join(", ") });
const fromNameDraft = (draft: NameDraft): AgencyName => ({
  region: draft.region.trim(),
  wrong: draft.wrongText.split(/[,，、]/).map((name) => name.trim()).filter(Boolean),
  correct: draft.correct.trim(),
});
const snapshot = (contacts: Draft[], names: NameDraft[]) =>
  JSON.stringify([contacts.map(fromDraft), names.map(fromNameDraft)]);

/** Admin editor for the checked public phone list that chat replies may quote.
 * Mounted on the tab's first visit, so it loads once then; later reloads are explicit. */
export default function OfficialContactsSettings({ csrfToken }: { csrfToken: string }) {
  const [catalog, setCatalog] = useState<OfficialContactCatalog | null>(null);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [names, setNames] = useState<NameDraft[]>([]);
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState<{ error: boolean; text: string } | null>(null);
  const focusKey = useRef<string | null>(null);
  // Compared with the loaded list, so undoing an edit by hand clears it.
  const dirty = catalog !== null && snapshot(drafts, names)
    !== snapshot(catalog.contacts.map(toDraft), (catalog.agency_names ?? []).map(toNameDraft));

  // Bring a just-added entry into view and put the cursor in its name field.
  useEffect(() => {
    if (!focusKey.current) return;
    const field = document.getElementById(`contact-label-${focusKey.current}`)
      ?? document.getElementById(`agency-region-${focusKey.current}`);
    focusKey.current = null;
    field?.scrollIntoView?.({ block: "center" });
    field?.focus({ preventScroll: true });
  }, [drafts, names]);

  const show = (latest: OfficialContactCatalog) => {
    setCatalog(latest);
    setDrafts(latest.contacts.map(toDraft));
    setNames((latest.agency_names ?? []).map(toNameDraft));
  };
  const fail = (failure: unknown, fallback: string) =>
    setMessage({ error: true, text: errorMessage(failure, fallback) });

  useEffect(() => {
    let alive = true;
    getOfficialContacts(csrfToken).then(
      (latest) => alive && show(latest),
      (failure) => alive && fail(failure, "無法讀取政府官方資料。"),
    ).finally(() => alive && setBusy(false));
    return () => { alive = false; };
  }, [csrfToken]);

  const load = async () => {
    if (dirty && !window.confirm("重新載入會捨棄尚未儲存的變更，確定繼續？")) return;
    setBusy(true);
    try {
      show(await getOfficialContacts(csrfToken));
      setMessage(null);
    } catch (failure) {
      fail(failure, "無法讀取政府官方資料。");
    } finally {
      setBusy(false);
    }
  };

  const edit = (key: string, changes: Partial<Draft>) => {
    setDrafts((current) => current.map((draft) => (draft.key === key ? { ...draft, ...changes } : draft)));
  };
  const add = () => {
    const draft = toDraft({ label: "", aliases: [], phone: "", extension: null, source_url: "https://", checked_at: today() });
    focusKey.current = draft.key;
    setDrafts((current) => [...current, draft]);
  };
  const remove = (key: string) => {
    setDrafts((current) => current.filter((draft) => draft.key !== key));
  };
  const editName = (key: string, changes: Partial<NameDraft>) => {
    setNames((current) => current.map((name) => (name.key === key ? { ...name, ...changes } : name)));
  };
  const addName = () => {
    const draft = toNameDraft({ region: "", wrong: [], correct: "" });
    focusKey.current = draft.key;
    setNames((current) => [...current, draft]);
  };
  const removeName = (key: string) => {
    setNames((current) => current.filter((name) => name.key !== key));
  };

  const apply = async (action: () => Promise<OfficialContactCatalog>, done: string) => {
    setBusy(true);
    try {
      show(await action());
      setMessage({ error: false, text: done });
    } catch (failure) {
      fail(failure, "儲存失敗；你的草稿仍保留。");
    } finally {
      setBusy(false);
    }
  };
  const save = () =>
    catalog && apply(() => saveOfficialContacts(csrfToken, drafts.map(fromDraft), catalog.revision, names.map(fromNameDraft)), "已儲存政府官方資料，約一分鐘內套用到對話。");
  const reset = () => {
    if (!catalog || !window.confirm("還原為內建電話表？管理者新增或修改的電話與機關名稱都會被取代。")) return;
    void apply(() => resetOfficialContacts(csrfToken, catalog.revision), "已還原為內建電話表。");
  };

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <div>
        <h3 className="text-xl font-bold">政府官方資料</h3>
        <p className="mt-1 text-sm leading-6 text-on-surface/60">
          官方電話與機關名稱。對話只會引用這裡的號碼；其他號碼會被移除。每筆電話需附 .gov.tw 官方來源與核對日期。
        </p>
        {catalog && (
          <p className="mt-1 text-xs text-on-surface/55">
            {catalog.source === "firestore"
              ? `管理者版本 · ${catalog.version}${catalog.updated_by ? ` · ${catalog.updated_by}` : ""}`
              : `內建版本 · ${catalog.version}（尚未在此環境修改）`}
          </p>
        )}
      </div>

      {!catalog && <p role="status" className="text-sm text-on-surface/60">{busy ? "正在讀取政府官方資料…" : ""}</p>}

      {drafts.map((draft, index) => (
        <fieldset key={draft.key} aria-labelledby={`contact-${draft.key}`} className="space-y-3 rounded-xl border border-outline/15 p-4">
          <div className="flex items-center justify-between gap-3">
            <h4 id={`contact-${draft.key}`} className="text-sm font-bold">{draft.label.trim() || `第 ${index + 1} 筆`}</h4>
            <button
              type="button"
              onClick={() => remove(draft.key)}
              className="flex min-h-11 items-center gap-1 rounded-lg px-3 text-sm font-semibold text-error hover:bg-error/10 focus-visible:outline-2 focus-visible:outline-error"
              aria-label={`刪除${draft.label.trim() || `第 ${index + 1} 筆`}`}
            >
              <MaterialIcon icon="delete" size={18} />
              刪除
            </button>
          </div>
          <Field label="機關或專線名稱">
            <input id={`contact-label-${draft.key}`} value={draft.label} onChange={(event) => edit(draft.key, { label: event.target.value })} className="input" />
          </Field>
          <div className="grid gap-3 sm:grid-cols-[1fr_120px]">
            <Field label="電話（例如 113 或 08-7320415）">
              <input value={draft.phone} inputMode="tel" onChange={(event) => edit(draft.key, { phone: event.target.value })} className="input" />
            </Field>
            <Field label="分機（可留空）">
              <input value={draft.extension ?? ""} inputMode="numeric" onChange={(event) => edit(draft.key, { extension: event.target.value })} className="input" />
            </Field>
          </div>
          <Field label="其他稱呼（以逗號分隔，用來辨認回覆中提到的機關）">
            <input value={draft.aliasText} onChange={(event) => edit(draft.key, { aliasText: event.target.value })} className="input" />
          </Field>
          <div className="grid gap-3 sm:grid-cols-[1fr_160px]">
            <Field label="官方來源網址">
              <input value={draft.source_url} type="url" onChange={(event) => edit(draft.key, { source_url: event.target.value })} className="input" />
            </Field>
            <Field label="核對日期">
              <input value={draft.checked_at} type="date" onChange={(event) => edit(draft.key, { checked_at: event.target.value })} className="input" />
            </Field>
          </div>
        </fieldset>
      ))}

      {catalog && (
        <button
          type="button"
          onClick={add}
          className="flex min-h-11 items-center gap-1 rounded-lg border border-primary/25 px-3 text-sm font-semibold text-primary hover:bg-primary-container"
        >
          <MaterialIcon icon="add" size={18} />
          新增電話
        </button>
      )}

      {catalog && (
        <section aria-labelledby="agency-names-title" className="space-y-3 border-t border-outline/15 pt-5">
          <div>
            <h3 id="agency-names-title" className="text-lg font-bold">機關名稱對照</h3>
            <p className="mt-1 text-sm leading-6 text-on-surface/60">
              雙重保護：以強制規定寫進提示詞，要求模型只用正確名稱；回覆仍在縣市名稱後寫到可能的錯誤名稱時，服務會改成正確名稱。
            </p>
          </div>
          {names.map((name, index) => {
            const title = name.region.trim() && name.correct.trim() ? `${name.region.trim()}${name.correct.trim()}` : `第 ${index + 1} 組`;
            return (
              <fieldset key={name.key} aria-labelledby={`agency-${name.key}`} className="space-y-3 rounded-xl border border-outline/15 p-4">
                <div className="flex items-center justify-between gap-3">
                  <h4 id={`agency-${name.key}`} className="text-sm font-bold">{title}</h4>
                  <button
                    type="button"
                    onClick={() => removeName(name.key)}
                    className="flex min-h-11 items-center gap-1 rounded-lg px-3 text-sm font-semibold text-error hover:bg-error/10 focus-visible:outline-2 focus-visible:outline-error"
                    aria-label={`刪除${title}`}
                  >
                    <MaterialIcon icon="delete" size={18} />
                    刪除
                  </button>
                </div>
                <div className="grid gap-3 sm:grid-cols-[140px_1fr]">
                  <Field label="縣市（例如 屏東縣）">
                    <input id={`agency-region-${name.key}`} value={name.region} onChange={(event) => editName(name.key, { region: event.target.value })} className="input" />
                  </Field>
                  <Field label="正確名稱">
                    <input value={name.correct} onChange={(event) => editName(name.key, { correct: event.target.value })} className="input" />
                  </Field>
                </div>
                <Field label="可能的錯誤名稱（以逗號分隔）">
                  <input value={name.wrongText} onChange={(event) => editName(name.key, { wrongText: event.target.value })} className="input" />
                </Field>
              </fieldset>
            );
          })}
          <button
            type="button"
            onClick={addName}
            className="flex min-h-11 items-center gap-1 rounded-lg border border-primary/25 px-3 text-sm font-semibold text-primary hover:bg-primary-container"
          >
            <MaterialIcon icon="add" size={18} />
            新增機關名稱
          </button>
        </section>
      )}

      <div className="sticky bottom-0 flex flex-wrap items-center justify-between gap-3 border-t border-outline/15 bg-white py-3">
        <p role={message?.error ? "alert" : "status"} className={`text-xs ${message?.error ? "text-error" : "text-on-surface/55"}`}>
          {message?.text ?? (dirty ? "有尚未儲存的變更" : "只作用於目前環境")}
        </p>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => void load()}
            disabled={busy}
            className="min-h-11 rounded-lg px-3 text-sm font-semibold text-on-surface hover:bg-surface-container disabled:opacity-50"
          >
            重新載入
          </button>
          <button
            type="button"
            onClick={reset}
            disabled={busy || catalog?.source !== "firestore"}
            className="min-h-11 rounded-lg border border-error/25 px-3 text-sm font-semibold text-error disabled:opacity-50"
          >
            還原內建電話表
          </button>
          <button
            type="button"
            onClick={() => void save()}
            disabled={busy || !catalog || !dirty}
            className="min-h-11 rounded-lg bg-primary px-4 text-sm font-bold text-white disabled:opacity-50"
          >
            {busy ? "處理中" : dirty ? "儲存變更" : "已同步"}
          </button>
        </div>
      </div>
    </div>
  );
}
