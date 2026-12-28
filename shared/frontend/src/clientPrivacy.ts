/** Local-only review of the complete chat payload. No text leaves this module. */
import type { ChatRequest } from "./api";
import { CHAT_CONTRACT_VERSION, RESPONSE_LANGUAGES } from "./chatContract";
import { FACT_KEYS, isCaseContext, isFactKey, isRecord, type CaseContext, type ClarificationAnswer } from "./caseFacts";
import { validateImageDataUrl } from "./imageUpload";

export interface PrivacyField { path: string[]; label: string; text: string; readOnly?: boolean }
export interface MaskedValue { type: string; value: string }
export interface PrivacyFinding { path: string[]; type: string; count: number }
export interface PrivacyDraft { request: ChatRequest; fields: PrivacyField[]; findings: PrivacyFinding[]; warnings: string[] }
export class ClientPrivacyError extends Error {
  readonly code: string;
  constructor(code: string, message: string) { super(message); this.name = "ClientPrivacyError"; this.code = code; }
}
const drafts = new WeakMap<PrivacyDraft, { body: string }>();
const approved = new WeakMap<ChatRequest, string>();
const invalid = () => new ClientPrivacyError("invalid_request", "送出內容格式不正確，請重新整理後再試。");
const integer = (value: unknown, min = 0): value is number => Number.isSafeInteger(value) && Number(value) >= min;
const textValue = (value: unknown): string => { if (typeof value !== "string") throw invalid(); return value; };
const canonicalText = (value: string) => value.replace(/[Ａ-Ｚａ-ｚ０-９＠．＿％＋－]/g, char => String.fromCharCode(char.charCodeAt(0) - 0xFEE0)).replace(/[\u200B-\u200D\u2060\uFEFF]/g, "");

function datePair(value: string, prefix: string): boolean {
  if (/(?:信用卡|卡號|card(?:\s+number)?)\s*[:：]?\s*$/i.test(prefix)) return false;
  const match = /^((?:19|20)\d{6})[-\s]((?:19|20)\d{6})$/.exec(value);
  return !!match && match.slice(1).every(part => {
    const y = Number(part.slice(0, 4)), m = Number(part.slice(4, 6)), d = Number(part.slice(6));
    const parsed = new Date(Date.UTC(y, m - 1, d));
    return parsed.getUTCFullYear() === y && parsed.getUTCMonth() === m - 1 && parsed.getUTCDate() === d;
  });
}

/** Conservative format checks plus explicit local hidden terms; never a claim of complete anonymization. */
function redact(value: string, path: string[], hiddenTerms: string[], findings: PrivacyFinding[], capture?: MaskedValue[]): string {
  let result = canonicalText(value);
  if (result !== value) findings.push({ path, type: "正規化全形字元或隱藏字元", count: 1 });
  const replace = (pattern: RegExp, replacement: string, type: string, keep?: (match: string, start: number, source: string) => boolean) => {
    let count = 0;
    const source = result;
    result = source.replace(pattern, (match: string, ...args: unknown[]) => {
      const start = args[args.length - 2] as number;
      if (keep?.(match, start, source)) return match;
      count += 1;
      capture?.push({ type, value: match });
      return replacement;
    });
    if (count) findings.push({ path, type, count });
  };
  // Literal replacements happen before format checks so the same local alias is used everywhere.
  hiddenTerms.map((term, index) => ({ term: canonicalText(term), index })).sort((a, b) => b.term.length - a.term.length).forEach(({ term, index }) => {
    if (!term) return;
    const parts = result.split(term);
    if (parts.length > 1) {
      result = parts.join(`[已隱藏資訊${index + 1}]`);
      capture?.push({ type: "自訂隱藏內容", value: term });
      findings.push({ path, type: "自訂隱藏內容", count: parts.length - 1 });
    }
  });
  replace(/https?:\/\/[^\s<>「」『』，。；]+/gi, "[連結已隱藏]", "連結");
  replace(/(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9.-])/g, "[電子郵件]", "電子郵件");
  replace(/(?<![A-Za-z0-9])(?:09\d{2}[-\s]?\d{3}[-\s]?\d{3}|\+886[-\s]?9\d{2}[-\s]?\d{3}[-\s]?\d{3})(?![A-Za-z0-9])/g, "[手機號碼]", "手機號碼");
  replace(/(?<![A-Za-z0-9])(?:\(0[2-8]\d?\)\s*|0[2-8]\d?[-\s]?)[0-9]{3,4}[-\s]?[0-9]{4}(?![A-Za-z0-9])/g, "[電話號碼]", "電話號碼");
  replace(/(?<![A-Za-z0-9])(?:[A-Z][1289]\d{8}|[A-Z][A-D]\d{8})(?![A-Za-z0-9])/gi, "[身分證件號碼]", "身分證件號碼");
  replace(/(?<![A-Za-z0-9])\d(?:[-\s]?\d){12,18}(?![A-Za-z0-9])/g, "[卡號或長編號]", "卡號或長編號", (match, start, source) => datePair(match, source.slice(Math.max(0, start - 20), start)));
  replace(/(?<![A-Za-z0-9.])(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)(?![A-Za-z0-9.])/g, "[IP位址]", "IP位址", (match, start, source) => {
    const prefix = source.slice(Math.max(0, start - 24), start), suffix = source.slice(start + match.length, start + match.length + 16);
    if (/(?:IPv?4?|IP位址|IP地址|網路位址|主機位址|來源位址)\s*[:：]?\s*$/i.test(prefix)) return false;
    return /(?:小節|章節|條款|段落|編號|條目|版本|版號)\s*[:：]?\s*$/.test(prefix) || /^\s*(?:小節|章節|條款|段落|版本|版號|節|章|款|項)/.test(suffix);
  });
  replace(/(?<![A-Za-z0-9:])(?:[A-Fa-f0-9]{1,4}:){7}[A-Fa-f0-9]{1,4}(?![A-Za-z0-9:])/g, "[IP位址]", "IP位址");
  replace(/(?<![A-Za-z0-9:])(?:[A-Fa-f0-9]{1,4}:){0,6}[A-Fa-f0-9]{0,4}::(?:[A-Fa-f0-9]{1,4}:){0,6}[A-Fa-f0-9]{0,4}(?![A-Za-z0-9:])/g, "[IP位址]", "IP位址");
  replace(/(?:真實姓名|姓名|住家地址|聯絡地址|居住地址|地址)\s*[:：]\s*[^\n，。；;、[\]]+/g, "[姓名或地址已隱藏]", "標示的姓名或地址");
  // Names are masked only where the wording says they are names (see NAME_RULES).
  const knownNames = new Set<string>();
  for (const pattern of NAME_RULES) {
    let count = 0;
    result = result.replace(pattern, (match: string, lead: string, name: string) => {
      if (NOT_NAMES.test(name) || NOT_NAME_ENDINGS.test(name)) return match;
      count += 1;
      knownNames.add(name);
      capture?.push({ type: "姓名", value: name });
      return `${lead}[姓名]`;
    });
    if (count) findings.push({ path, type: "姓名", count });
  }
  // Once a name is known, mask its other mentions too (full name, and the given name of a
  // three-character name), because the wording that revealed it is now gone.
  const mentions = new Set(knownNames);
  knownNames.forEach(name => { if (name.length === 3 && SURNAMES.includes(name[0])) mentions.add(name.slice(1)); });
  let remembered = 0;
  [...mentions].sort((a, b) => b.length - a.length).forEach(mention => {
    const parts = result.split(mention);
    if (parts.length > 1) {
      result = parts.join("[姓名]");
      remembered += parts.length - 1;
      capture?.push({ type: "姓名", value: mention });
    }
  });
  if (remembered) {
    const existing = findings.find(item => item.type === "姓名" && item.path === path);
    if (existing) existing.count += remembered; else findings.push({ path, type: "姓名", count: remembered });
  }
  return result;
}

const SURNAMES = "王李張劉陳楊黃趙吳周徐孫馬朱胡林郭何高羅鄭梁謝宋唐許韓鄧曹彭曾蕭田董潘袁葉程蘇魏呂丁任沈姚盧姜崔鐘鍾譚陸汪范金石廖賴侯戴江白余游顧孟秦尹薛段麥簡柳龔杜溫方柯洪蔡施詹龐鄒錢歐池邱丘涂卓湯傅顏藍俞康黎翁紀萬連巫殷于";
const NAME = `((?:歐陽|司馬|[${SURNAMES}])[\\u4e00-\\u9fff]{1,2})`;
const NAME_END = "[\\s，。！？、；：,.!?」]";
const ROLES = "主管|同事|老師|教授|經理|同學|對方|老闆|學長|學姐|學弟|學妹|室友|鄰居|客戶|組長|主任|上司|長官|助教|教官";
// Capture 1 is context kept as written, capture 2 the name. Keep in step with
// rag_core.core.anonymizer, which masks the same wording on the server.
const NAME_RULES = [
  new RegExp(`((?:我叫|我是|名叫|名字是|名字叫|姓名是|姓名為|本人是|本人叫|他叫|她叫|對方叫|那個人叫)\\s*)${NAME}(?=${NAME_END}|$)`, "g"),
  new RegExp(`((?:${ROLES})\\s*)${NAME}(?=說|在|的|傳|寄|一直|跟|和|對|把|要|又|曾|還|都|常|就|昨天|今天|每|有|會|問|叫|約|是|也|先生|小姐|${NAME_END}|$)`, "g"),
  new RegExp(`()${NAME}(?=先生|小姐|女士|經理|主任|教授|組長|董事長|老闆|主管|課長|科長|助理)`, "g"),
];
// Ordinary words that begin with a surname character, and endings of job or group words.
const NOT_NAMES = /^(?:高中|高職|高層|高興|高度|高級|高峰|金融|白天|白色|黃色|紅色|方面|方式|方法|周末|周圍|馬上|程式|任何|許多|石油|田徑|田野|江湖|林業|何時|何況|任職|任務|任意|魏晉|連續|連結|金額|金錢|方案|方向|白領|程度|程序|謝謝|唐突|余下|萬一|萬分|于是|高一|高二|高三|高年|高低)/;
const NOT_NAME_ENDINGS = /[生師員者人長工族職業界]$/;

function freeze<T>(value: T): T {
  if (value && typeof value === "object") { Object.values(value).forEach(freeze); Object.freeze(value); }
  return value;
}

function decodeToken(token: string): Record<string, unknown> | null {
  try {
    const parts = /^([A-Za-z0-9_-]{1,8100})\.([a-f0-9]{64})$/.exec(token);
    if (!parts) return null;
    const bytes = Uint8Array.from(atob(parts[1].replace(/-/g, "+").replace(/_/g, "/")), char => char.charCodeAt(0));
    const decoded = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    const data: unknown = JSON.parse(decoded);
    const common = ["question_id", "selection_mode", "max_selections", "context_scope", "allowed_values"];
    if (!isRecord(data) || Object.keys(data).some(key => ![...common, "contract_version", "context_revision"].includes(key))) return null;
    if (typeof data.question_id !== "string" || !/^[a-zA-Z0-9_.:-]{1,80}$/.test(data.question_id)
      || !["single", "multiple"].includes(String(data.selection_mode)) || !integer(data.max_selections, 1) || data.max_selections > 4
      || !["personal", "scenario"].includes(String(data.context_scope)) || !Array.isArray(data.allowed_values)
      || data.allowed_values.length > 8 || !data.allowed_values.every(value => typeof value === "string" && value.length <= 300)) return null;
    if (data.contract_version !== CHAT_CONTRACT_VERSION || !integer(data.context_revision)) return null;
    // The server emits compact JSON. Unknown whitespace/extra data is not sent back blindly.
    if (JSON.stringify(data) !== decoded) return null;
    return data;
  } catch { return null; }
}

function buildDraft(input: ChatRequest, hiddenTerms: string[]): PrivacyDraft {
  if (!isRecord(input) || !Array.isArray(input.history) || typeof input.use_rag !== "boolean") throw invalid();
  const findings: PrivacyFinding[] = [], fields: PrivacyField[] = [], warnings: string[] = [];
  const field = (value: unknown, path: string[], label: string) => {
    const text = redact(textValue(value), path, hiddenTerms, findings);
    fields.push({ path, label, text }); return text;
  };
  const request: ChatRequest = {
    message: field(input.message, ["message"], "本次訊息"),
    history: input.history.map((item, index) => {
      if (!isRecord(item) || !["user", "assistant"].includes(String(item.role))) throw invalid();
      return { role: item.role as "user" | "assistant", content: field(item.content, ["history", String(index), "content"], `歷史 ${index + 1}・${item.role === "user" ? "使用者" : "AI"}`) };
    }),
    use_rag: input.use_rag,
  };
  if (input.image_base64 !== undefined && input.image_base64 !== null) {
    request.image_base64 = validateImageDataUrl(input.image_base64);
    warnings.push("圖片將以原圖傳送，不會自動遮蔽其中的姓名、臉孔或其他資訊。請確認預覽內容。");
  }
  if (input.contract_version !== undefined) {
    if (input.contract_version !== CHAT_CONTRACT_VERSION) throw invalid();
    request.contract_version = input.contract_version;
  }
  if (input.regenerate_from_summary !== undefined) {
    if (typeof input.regenerate_from_summary !== "boolean") throw invalid();
    request.regenerate_from_summary = input.regenerate_from_summary;
  }
  if (input.response_language !== undefined) {
    if (!(RESPONSE_LANGUAGES as readonly string[]).includes(input.response_language)) throw invalid();
    request.response_language = input.response_language;
  }
  if (input.case_context !== undefined) {
    const context = input.case_context;
    if (!isRecord(context) || !integer(context.revision) || !isRecord(context.facts)) throw invalid();
    if (context.schema_version === 3) {
      if (!["user", "model", "migration"].includes(context.summary_origin)) throw invalid();
      request.case_context = { schema_version: 3, revision: context.revision, facts: {}, summary_origin: context.summary_origin,
        summary: field(context.summary, ["case_context", "summary"], "本次共同摘要") };
    } else {
      if (context.schema_version !== 1 && context.schema_version !== 2) throw invalid();
      const facts: CaseContext["facts"] = {};
      for (const key of FACT_KEYS) {
        const fact = context.facts[key];
        if (fact === undefined) continue;
        if (!isRecord(fact) || !["provided", "unknown", "declined"].includes(String(fact.status))) throw invalid();
        const path = ["case_context", "facts", key, "value"];
        facts[key] = fact.status !== "provided" ? { status: fact.status as "unknown" | "declined" } : { status: "provided",
          value: Array.isArray(fact.value) ? fact.value.map((value, index) => field(value, [...path, String(index)], `舊摘要・${key} ${index + 1}`)) : field(fact.value, path, `舊摘要・${key}`) };
      }
      request.case_context = { schema_version: context.schema_version, revision: context.revision, facts };
    }
  }
  if (input.clarification_answer !== undefined) {
    const answer = input.clarification_answer;
    if (!isRecord(answer)) throw invalid();
    let safe = isRecord(answer) && typeof answer.question_id === "string" && /^[a-zA-Z0-9_.:-]{1,80}$/.test(answer.question_id)
      && ["provided", "unknown", "declined"].includes(String(answer.status));
    const value = answer.value;
    safe = safe && (answer.status === "provided" ? typeof value === "string" || Array.isArray(value) && value.every(item => typeof item === "string") : value == null);
    const candidate: ClarificationAnswer = { question_id: answer.question_id, status: answer.status, ...(answer.fact_key !== undefined ? { fact_key: answer.fact_key } : {}) };
    if (value != null) candidate.value = Array.isArray(value) ? [...value] : value;
    if (answer.fact_key !== undefined) safe = safe && isFactKey(answer.fact_key);
    if (answer.context_revision !== undefined) { safe = safe && integer(answer.context_revision); candidate.context_revision = answer.context_revision; }
    if (answer.selection_mode !== undefined) { safe = safe && ["single", "multiple"].includes(answer.selection_mode); candidate.selection_mode = answer.selection_mode; }
    if (answer.max_selections !== undefined) { safe = safe && integer(answer.max_selections, 1) && answer.max_selections <= 4; candidate.max_selections = answer.max_selections; }
    if (answer.context_scope !== undefined) { safe = safe && ["personal", "scenario"].includes(answer.context_scope); candidate.context_scope = answer.context_scope; }
    if (answer.allowed_values !== undefined) { safe = safe && Array.isArray(answer.allowed_values) && answer.allowed_values.every(item => typeof item === "string"); candidate.allowed_values = answer.allowed_values; }
    let decoded: Record<string, unknown> | null = null;
    if (answer.validation_token !== undefined) {
      decoded = typeof answer.validation_token === "string" ? decodeToken(answer.validation_token) : null;
      safe = safe && decoded !== null;
      if (decoded) {
        for (const key of ["question_id", "fact_key", "context_revision", "selection_mode", "max_selections", "context_scope", "allowed_values"] as const) {
          if (candidate[key] !== undefined && JSON.stringify(candidate[key]) !== JSON.stringify(decoded[key])) safe = false;
        }
      }
    } else safe = false;
    const readableData = { answer: candidate, ...(decoded ? { signed_options: decoded } : {}) };
    // Check original leaves, before JSON escaping can conceal newlines or quotes
    // from the same checks applied to message/history/summary text.
    const checkLeaves = (value: unknown, path: string[]) => {
      if (typeof value === "string") {
        if (redact(value, path, hiddenTerms, findings) !== value) safe = false;
      } else if (value && typeof value === "object") {
        Object.entries(value).forEach(([key, child]) => checkLeaves(child, [...path, key]));
      }
    };
    checkLeaves(readableData, ["clarification_answer"]);
    const readable = JSON.stringify(readableData, null, 2);
    if (safe) {
      if (answer.validation_token) candidate.validation_token = answer.validation_token;
      request.clarification_answer = candidate;
      fields.push({ path: ["clarification_answer"], label: "追問選項資料（含簽章中可讀的內容）", text: readable, readOnly: true });
    } else warnings.push("追問選項資料含待隱藏內容或無法完整檢查，已移除；本次會以畫面上的文字訊息送出。");
  }
  warnings.push("自動遮罩可能漏掉姓名、地址、單位及事件細節；自由文字仍有再識別風險。");
  const draft: PrivacyDraft = { request: freeze(request), fields: freeze(fields), findings: freeze(findings), warnings: freeze(warnings) };
  drafts.set(draft, { body: JSON.stringify(request) });
  return draft;
}

export function createPrivacyDraft(request: ChatRequest, hiddenTerms: string[] = []): PrivacyDraft {
  return buildDraft(request, [...new Set(hiddenTerms.map(term => term.trim()).filter(Boolean))]);
}
/** Register a prepared immutable snapshot for the transport. */
export function approvePrivacyDraft(draft: PrivacyDraft): ChatRequest {
  const saved = drafts.get(draft);
  if (!saved || JSON.stringify(draft.request) !== saved.body) throw invalid();
  if (!draft.request.message.trim() || draft.request.message.length > 2000) throw new ClientPrivacyError("invalid_message", "請確認本次訊息不為空白，且不超過 2,000 字元。");
  if (draft.request.case_context && !isCaseContext(draft.request.case_context)) throw new ClientPrivacyError("invalid_context", "摘要最多 4,000 字元；舊摘要的每項內容須為 1–300 字元。請修正後重試，原本資料仍保留。");
  if (draft.request.history.length > 200 || draft.request.history.some(item => !item.content.trim() || item.content.length > (item.role === "user" ? 2000 : 6000))
    || draft.request.history.reduce((total, item) => total + item.content.length, 0) > 120000) {
    throw new ClientPrivacyError("invalid_history", "歷史文字超過長度限制或含空白欄位。要略去內容可填入「[內容已略去]」，再重新送出。");
  }
  const request = freeze(JSON.parse(saved.body) as ChatRequest);
  approved.set(request, saved.body);
  return request;
}
/** Both chat transports require the very object approved above, including retries and admin comparisons. */
export function reviewedRequestBody(request: ChatRequest): string {
  const body = approved.get(request);
  if (!body || JSON.stringify(request) !== body) throw new ClientPrivacyError("review_required", "請先完成瀏覽器中的隱私檢查，再重新送出。");
  return body;
}

/** What the local rules would mask in one text, kept on this device only so the person can review it. */
export function findMaskedValues(text: string, hiddenTerms: string[] = []): MaskedValue[] {
  const captured: MaskedValue[] = [];
  redact(text, ["message"], hiddenTerms, [], captured);
  const seen = new Set<string>();
  return captured.filter(item => { const key = `${item.type}\u0000${item.value}`; if (seen.has(key)) return false; seen.add(key); return true; });
}
