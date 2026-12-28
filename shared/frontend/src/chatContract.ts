/**
 * The only chat contract the backend accepts. Kept dependency-free so modules that
 * must stay self-contained (clientPrivacy.ts, loaded by the reliability CLI's Node
 * bridge) can import it.
 */
export const CHAT_CONTRACT_VERSION = 4;

/** Languages the assistant can reply in; the client sends its interface language. */
export const RESPONSE_LANGUAGES = ["zh-TW", "en"] as const;
export type ResponseLanguage = (typeof RESPONSE_LANGUAGES)[number];
