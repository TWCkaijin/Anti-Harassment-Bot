/**
 * 性騷擾防治智能 AI — 對話記錄 Hook
 * 使用 localStorage 在本地保存對話記錄，保護使用者隱私。
 * 後端不保存任何對話，所有歷史由前端管理並在每次請求時傳送。
 */
import { createChatMetrics } from "../services/chatMetrics";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  ApiError,
  CHAT_CONTRACT_VERSION,
  assertResponseContract,
  sendChat,
  checkHealth,
  type ChatGuidance,
  type ChatProgress,
  type ChatResponse,
  type ChatRequest,
  type ResponseLanguage,
  type CaseContext,
  type FactUpdate,
  type AnalysisEntry,
  type ClientSettings,
  type ReasoningEntry,
} from "../services/api";
import {
  createChatRequest,
  getUserMessageValidationError,
} from "@rag/shared/conversationHistory";
import { applySummaryUpdate, emptySummaryContext, hasCaseContext, isCaseContext, normalizeCaseContext, parseFact, toSummaryContext, type ClarificationDraft, type LegacyCaseContext } from "@rag/shared/caseFacts";
import { appendReasoning } from "@rag/shared/reasoning";
import { preparePrivateRequest } from "@rag/shared/privateRequest";
import { approvePrivacyDraft, createPrivacyDraft, findMaskedValues, type PrivacyDraft } from "@rag/shared/clientPrivacy";
import { loadConversationStorage, recoverConversationMigration, saveConversationStorage, STORAGE_KEY, type StorageIssue } from "./conversationStorage";
import { appendProcessingStep, type ConversationMessage, type ProcessingPhase, type ReplyContext, type ProcessingTrace } from "@rag/shared/chat-ui";
import { errorMessage } from "@rag/shared/browser";

export type { ConversationMessage, ReplyContext } from "@rag/shared/chat-ui";

// ── 型別定義 ──────────────────────────────────────────────────────────────

export interface ConversationSession {
  id: string;
  createdAt: number;
  messages: ConversationMessage[];
  title?: string;
  schemaVersion?: 2 | 3 | 4;
  caseFacts?: CaseContext;
  legacyCaseFacts?: LegacyCaseContext;
  summaryEditedAfterMessageId?: string;
  summaryEditedAt?: number;
  pendingFacts?: FactUpdate[];
}

// ── 常數 ─────────────────────────────────────────────────────────────────

const MAX_SESSIONS = 10;
const MAX_MESSAGES_PER_SESSION = 100;
const MAX_RETRYABLE_CHAT_ATTEMPTS = 2;
const RETRY_MESSAGE = "伺服器回傳錯誤，正在重試中";
const WAITING_MESSAGE = "正在等待伺服器回應";
const CHAT_PROGRESS_LABELS: Record<ChatProgress["phase"], string> = {
  anonymizing: "正在遮蔽文字識別資訊",
  preparing: "正在準備回覆",
  waiting_model: "正在等待 AI 回應",
  retrieving: "正在檢索資料庫",
  generating: "正在生成回覆",
  guidance: "正在產生後續引導",
  validating: "正在整理回覆",
};

// ── 輔助函式 ─────────────────────────────────────────────────────────────

function generateId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

function storageSnapshot(): string | null | undefined {
  try { return localStorage.getItem(STORAGE_KEY); }
  catch { return undefined; }
}

function latestUserRequest(messages: ConversationMessage[]): ConversationMessage | undefined {
  return [...messages].reverse().find(message => message.role === "user" && message.content.trim()
    && message.requestKind !== "clarification" && message.requestKind !== "regeneration" && !message.replyContext?.clarificationAnswer);
}

function delay(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const abort = () => {
      window.clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, milliseconds);
    signal.addEventListener("abort", abort, { once: true });
  });
}

// ── Hook ─────────────────────────────────────────────────────────────────

/** The quoted question plus the answer text that follows it, so the bubble can show the reply style. */
function replyAnswersFrom(replyContext: ReplyContext | undefined, text: string) {
  const question = replyContext?.answers?.[0]?.question;
  if (!question || !text.startsWith(`${question}\n`)) return [];
  const answer = text.slice(question.length + 1).trim();
  return answer ? [{ question, answer }] : [];
}

/** Message spans stay as offsets into the stored user message; summary spans are read
 *  from the summary that was sent, since the summary may change before the dialog opens. */
function splitMaskedSpans(spans: unknown, sentSummary: unknown) {
  const message: { type: string; start: number; end: number }[] = [];
  const summary = new Map<string, { type: string; value: string }>();
  const chars = typeof sentSummary === "string" ? Array.from(sentSummary) : [];
  for (const item of Array.isArray(spans) ? spans : []) {
    if (!item || typeof item.type !== "string" || !Number.isSafeInteger(item.start) || !Number.isSafeInteger(item.end) || item.start < 0 || item.end <= item.start) continue;
    if (item.field === "summary") {
      const value = item.end <= chars.length ? chars.slice(item.start, item.end).join("") : "";
      if (value) summary.set(`${item.type}\u0000${value}`, { type: item.type, value });
    } else message.push({ type: item.type, start: item.start, end: item.end });
  }
  return { message, summary: [...summary.values()] };
}

export function useConversation(sessionId?: string, confirmPrivacyBeforeSending = false, responseLanguage: ResponseLanguage = "zh-TW") {
  // Read at send time, so switching the interface language applies to the next message.
  const responseLanguageRef = useRef(responseLanguage);
  useLayoutEffect(() => { responseLanguageRef.current = responseLanguage; }, [responseLanguage]);
  const [initialState] = useState(() => {
    const storage = loadConversationStorage();
    const loaded = storage.sessions;
    const id = sessionId ?? generateId();
    if (!loaded.some(s => s.id === id)) {
      loaded.push({
        id,
        createdAt: Date.now(),
        messages: [],
      });
    }
    return { sessions: loaded, currentSessionId: id, storage };
  });

  const [sessions, setSessions] = useState<ConversationSession[]>(initialState.sessions);
  const [currentSessionId, setActiveSessionId] = useState<string>(initialState.currentSessionId);
  const currentSessionIdRef = useRef(initialState.currentSessionId);
  const [loadingSessionIds, setLoadingSessionIds] = useState<Set<string>>(() => new Set());
  // Token updates are intentionally transient: persist only completed or explicitly
  // interrupted messages, so a page reload cannot promote partial text to a reply.
  const [streamingBySession, setStreamingBySession] = useState<Record<string, ConversationMessage>>({});
  const [privacyReview, setPrivacyReview] = useState<PrivacyDraft | null>(null);
  const pendingPrivacyReviewRef = useRef<{ resolve: (draft: PrivacyDraft | null) => void; signal?: AbortSignal; onAbort: () => void } | null>(null);
  const [clarificationDrafts, setClarificationDrafts] = useState<Record<string, Record<string, ClarificationDraft>>>({});
  const [error, setError] = useState<string | null>(null);
  const [retryStatusBySession, setRetryStatusBySession] = useState<Record<string, string>>({});
  const [storageIssue, setStorageIssue] = useState<StorageIssue>(initialState.storage.issue);
  const storageWritableRef = useRef(initialState.storage.writable);
  const storageSnapshotRef = useRef(initialState.storage.snapshot);
  const storageChangedRef = useRef(false);
  const migrationSnapshotRef = useRef(initialState.storage.migrationSnapshot ?? null);
  const persistedMigrationSessionsRef = useRef<ConversationSession[] | null>(null);
  const [clientSettings, setClientSettings] = useState<ClientSettings>();
  const [isBackendConnected, setIsBackendConnected] = useState<boolean | null>(null);
  const connectionRef = useRef<{ connected: boolean | null; clientSettings?: ClientSettings }>({ connected: null });
  const healthControllerRef = useRef<AbortController | null>(null);
  const checkBackendConnection = useCallback(() => {
    connectionRef.current = { connected: null };
    healthControllerRef.current?.abort();
    const controller = new AbortController();
    healthControllerRef.current = controller;
    return checkHealth(controller.signal).then(health => {
      if (controller.signal.aborted || healthControllerRef.current !== controller) return;
      // A backend without the current chat contract is treated as unreachable.
      const versions = health.capabilities?.chat_contract_versions;
      if (!Array.isArray(versions) || !versions.includes(CHAT_CONTRACT_VERSION)) throw new Error("No supported chat contract");
      connectionRef.current = { connected: true, clientSettings: health.client_settings };
      setClientSettings(health.client_settings);
      setIsBackendConnected(true);
    }).catch(() => {
      if (!controller.signal.aborted && healthControllerRef.current === controller) {
        connectionRef.current = { connected: false };
        setIsBackendConnected(false);
      }
    });
  }, []);
  const reconnectBackend = useCallback(() => {
    setIsBackendConnected(null);
    return checkBackendConnection();
  }, [checkBackendConnection]);
  useEffect(() => {
    void checkBackendConnection();
    return () => { healthControllerRef.current?.abort(); };
  }, [checkBackendConnection]);

  // 同步到 localStorage
  const sessionsRef = useRef(sessions);
  const loadingSessionIdsRef = useRef<Set<string>>(new Set());
  const abortControllersRef = useRef(new Map<string, AbortController>());
  const ownersRef = useRef(new Map<string, symbol>());
  const reviewingSessionIdsRef = useRef(new Set<string>());
  const finishPrivacyReview = useCallback((draft: PrivacyDraft | null) => {
    const pending = pendingPrivacyReviewRef.current;
    if (!pending) return;
    pendingPrivacyReviewRef.current = null;
    pending.signal?.removeEventListener("abort", pending.onAbort);
    setPrivacyReview(null);
    pending.resolve(draft);
  }, []);
  const reviewPrivacyDraft = useCallback(async (draft: PrivacyDraft, signal?: AbortSignal) => {
    if (signal?.aborted) return null;
    if (!confirmPrivacyBeforeSending) return draft;
    return new Promise<PrivacyDraft | null>(resolve => {
      if (pendingPrivacyReviewRef.current) finishPrivacyReview(null);
      const onAbort = () => finishPrivacyReview(null);
      pendingPrivacyReviewRef.current = { resolve, signal, onAbort };
      signal?.addEventListener("abort", onAbort, { once: true });
      setPrivacyReview(draft);
    });
  }, [confirmPrivacyBeforeSending, finishPrivacyReview]);
  const markStorageChanged = useCallback(() => {
    if (storageChangedRef.current) return;
    storageChangedRef.current = true;
    storageWritableRef.current = false;
    abortControllersRef.current.forEach(controller => controller.abort());
    setStorageIssue("changed");
    setError("其他分頁已更新對話紀錄；請重新整理後再繼續。");
  }, []);
  const markStorageUnavailable = useCallback(() => {
    storageWritableRef.current = false;
    setStorageIssue("unavailable");
  }, []);
  const setCurrentSessionId = useCallback((id: string) => {
    for (const pendingId of reviewingSessionIdsRef.current) {
      if (pendingId !== id) abortControllersRef.current.get(pendingId)?.abort();
    }
    currentSessionIdRef.current = id;
    setActiveSessionId(id);
  }, []);
  useEffect(() => {
    sessionsRef.current = sessions;
  });

  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.storageArea !== localStorage || (event.key !== STORAGE_KEY && event.key !== null)) return;
      if (event.newValue !== storageSnapshotRef.current) markStorageChanged();
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [markStorageChanged]);

  useEffect(() => {
    if (persistedMigrationSessionsRef.current === sessions) {
      persistedMigrationSessionsRef.current = null;
      return;
    }
    if (storageWritableRef.current) {
      const before = storageSnapshot();
      if (before === undefined) {
        storageWritableRef.current = false;
        queueMicrotask(markStorageUnavailable);
        return;
      }
      if (before !== storageSnapshotRef.current) {
        storageWritableRef.current = false;
        queueMicrotask(markStorageChanged);
        return;
      }
      const saved = saveConversationStorage(sessions, snapshot => { storageSnapshotRef.current = snapshot; });
      setStorageIssue(saved ? null : "unavailable");
    }
  }, [sessions, markStorageChanged, markStorageUnavailable]);

  useEffect(() => {
    const controllers = abortControllersRef.current;
    return () => {
      controllers.forEach(controller => controller.abort());
    };
  }, []);

  const setSessionLoading = useCallback((id: string, isLoading: boolean) => {
    const next = new Set(loadingSessionIdsRef.current);
    if (isLoading) {
      next.add(id);
    } else {
      next.delete(id);
    }
    loadingSessionIdsRef.current = next;
    setLoadingSessionIds(next);
  }, []);

  const setSessionRetryStatus = useCallback((id: string, status: string | null) => {
    setRetryStatusBySession((previous) => {
      if ((previous[id] ?? null) === status) return previous;
      if (status === null) {
        const next = { ...previous };
        delete next[id];
        return next;
      }
      return { ...previous, [id]: status };
    });
  }, []);

  // ── 取得當前 Session ───────────────────────────────────────────────────

  const currentSession = sessions.find((s) => s.id === currentSessionId);
  const streamMessage = streamingBySession[currentSessionId];
  const messages = useMemo(
    () => {
      const drafts = clarificationDrafts[currentSessionId] ?? {};
      const saved = (currentSession?.messages ?? []).map(message => drafts[message.id] ? { ...message, clarificationDraft: drafts[message.id] } : message);
      return streamMessage ? [...saved, streamMessage] : saved;
    },
    [currentSession?.messages, streamMessage, clarificationDrafts, currentSessionId]
  );
  const isLoading = loadingSessionIds.has(currentSessionId);
  const retryStatus = retryStatusBySession[currentSessionId] ?? null;

  // ── 建立新 Session ─────────────────────────────────────────────────────

  const createNewSession = useCallback(() => {
    if (reviewingSessionIdsRef.current.has(currentSessionId)) abortControllersRef.current.get(currentSessionId)?.abort();
    // 若當前 Session 已經是空的，就不需再建立新對話
    const current = sessionsRef.current.find(s => s.id === currentSessionId);
    if (current && current.messages.length === 0 && !hasCaseContext(normalizeCaseContext(current.caseFacts))) {
      return currentSessionId;
    }

    const newId = generateId();
    const newSession: ConversationSession = {
      id: newId,
      createdAt: Date.now(),
      messages: [],
    };

    setSessions((prev) => {
      // 在建立新 Session 時，順便清除其他空的 Session，避免清單被「新的對話」洗版
      const filtered = prev.filter(s => s.messages.length > 0 || hasCaseContext(normalizeCaseContext(s.caseFacts)) || s.id === currentSessionId);
      const trimmed = migrationSnapshotRef.current === null && filtered.length >= MAX_SESSIONS ? filtered.slice(filtered.length - MAX_SESSIONS + 1) : filtered;
      if (trimmed.some(s => s.id === newId)) return trimmed;
      return [...trimmed, newSession];
    });

    setCurrentSessionId(newId);
    setError(null);
    return newId;
  }, [currentSessionId, setCurrentSessionId]);

  // ── 傳送訊息 ──────────────────────────────────────────────────────────

  const sendMessage = useCallback(
    async (userInput: string, imageBase64?: string, imageUrl?: string, replyContext?: ReplyContext, contextOverride?: CaseContext, regenerationOriginId?: string) => {
      // UI work can retain an older callback while a
      // reconnect is in flight; consult the current completed handshake.
      const { connected: isBackendConnected } = connectionRef.current;
      if (storageChangedRef.current) { setError("其他分頁已更新對話紀錄；請重新整理後再繼續。"); return false; }
      if (imageBase64) { setError("圖片上傳目前已停用，請改用文字描述。"); return false; }
      if (imageUrl && !imageBase64) { setError("圖片資料不完整，請重新選擇圖片。"); return false; }
      const targetSessionId = currentSessionId;
      if (loadingSessionIdsRef.current.has(targetSessionId)) return false;
      const targetSession = sessionsRef.current.find(session => session.id === targetSessionId);
      if (!targetSession) return false;
      let caseContext = normalizeCaseContext(contextOverride ?? targetSession.caseFacts ?? emptySummaryContext());
      const startingRevision = caseContext.revision;
      if (isBackendConnected !== true) {
        setError(isBackendConnected === null ? "正在確認服務連線，請稍候再傳送。" : "請先重新連線，再傳送訊息。");
        return false;
      }
      try {
        // Sessions saved before the summary contract still hold structured facts.
        caseContext = toSummaryContext(caseContext);
      } catch {
        setError("舊摘要超過可轉換長度，請先整理摘要內容；原始資料仍保留。");
        return false;
      }
      const typedAnswer = replyContext?.clarificationAnswer;
      if (typedAnswer && (replyContext.factsRevision !== caseContext.revision || !parseFact(typedAnswer)
        || typedAnswer.fact_key !== undefined || typedAnswer.context_revision !== caseContext.revision)) {
        setError("情境摘要已更新，請使用最新問題或直接輸入。");
        return false;
      }

      const normalizedUserInput = userInput.trim() || (imageBase64 ? "請協助說明這張圖片。" : "");
      if (!normalizedUserInput && !imageBase64) return false;

      const validationError = getUserMessageValidationError(userInput);
      if (validationError) {
        setError(validationError);
        return false;
      }

      setError(null);
      setSessionRetryStatus(targetSessionId, "準備送出內容");
      setSessionLoading(targetSessionId, true);
      const abortController = new AbortController();
      abortControllersRef.current.set(targetSessionId, abortController);
      const owner = Symbol(targetSessionId);
      ownersRef.current.set(targetSessionId, owner);
      const isOwner = () => ownersRef.current.get(targetSessionId) === owner;
      let finished = false;
      // Prepare every outbound field before adding a new local message. The
      // review returns the exact approved snapshot expected by the transport.
      const editBoundaryIndex = targetSession.summaryEditedAfterMessageId
        ? targetSession.messages.findIndex(message => message.id === targetSession.summaryEditedAfterMessageId) : -1;
      const historyAfterEdit = editBoundaryIndex >= 0 ? targetSession.messages.slice(editBoundaryIndex + 1)
        : targetSession.summaryEditedAt !== undefined ? targetSession.messages.filter(message => message.timestamp >= targetSession.summaryEditedAt!) : targetSession.messages;
      const candidate = createChatRequest(historyAfterEdit.filter(message => !message.superseded && message.requestKind !== "regeneration"), normalizedUserInput, imageBase64);
      candidate.case_context = structuredClone(caseContext);
      if (regenerationOriginId) candidate.regenerate_from_summary = true;
      candidate.response_language = responseLanguageRef.current;
      if (typedAnswer) candidate.clarification_answer = typedAnswer;

      let request: ChatRequest;
      let reviewAccepted = false;
      reviewingSessionIdsRef.current.add(targetSessionId);
      try {
        const approved = await preparePrivateRequest(candidate, reviewPrivacyDraft, abortController.signal);
        if (!approved || !isOwner() || abortController.signal.aborted || currentSessionIdRef.current !== targetSessionId) return false;
        const current = sessionsRef.current.find(session => session.id === targetSessionId);
        if (!current || normalizeCaseContext(current.caseFacts ?? emptySummaryContext()).revision !== startingRevision) return false;
        if (connectionRef.current.connected !== true || approved.image_base64) {
          setError("服務連線已變更，請重新檢查送出內容。");
          return false;
        }
        request = approved;
        if (request.case_context) caseContext = normalizeCaseContext(request.case_context);
        reviewAccepted = true;
      } catch (failure) {
        if (isOwner() && !abortController.signal.aborted) setError(errorMessage(failure, "無法準備送出內容，請重新檢查。"));
        return false;
      } finally {
        reviewingSessionIdsRef.current.delete(targetSessionId);
        if (!reviewAccepted && isOwner()) {
          setSessionRetryStatus(targetSessionId, null);
          setSessionLoading(targetSessionId, false);
          abortControllersRef.current.delete(targetSessionId);
          ownersRef.current.delete(targetSessionId);
        }
      }

      const userMsg: ConversationMessage = {
        id: generateId(), role: "user", content: request.message, timestamp: Date.now(),
        ...(request.image_base64 ? { imageUrl: request.image_base64 } : {}),
        ...(request.clarification_answer ? { replyContext: { answers: replyAnswersFrom(replyContext, request.message), factsRevision: startingRevision, clarificationAnswer: request.clarification_answer } } : {}),
        requestKind: regenerationOriginId ? "regeneration" : typedAnswer ? "clarification" : "request",
      };
      // The browser masks before sending, so the server never sees these values.
      // Keep only what was actually removed from the approved text, on this device.
      const locallyMasked = findMaskedValues(normalizedUserInput).filter(item => !request.message.includes(item.value));
      // Show the typed text only when the sent text is exactly its automatic masking; if the user
      // edited the message in the privacy review, the bubble must show what was actually sent.
      const autoMasked = approvePrivacyDraft(createPrivacyDraft(candidate)).message;
      const displayText = connectionRef.current.clientSettings?.development_mode !== true && normalizedUserInput !== request.message && request.message === autoMasked && !request.image_base64 ? normalizedUserInput : undefined;
      if (locallyMasked.length) userMsg.localMaskedPii = locallyMasked;
      // Outside dev mode the bubble keeps what the user typed; only the masked text is sent and stored.
      if (displayText) userMsg.displayContent = displayText;
      userMsg.originRequestId = regenerationOriginId ?? (typedAnswer ? latestUserRequest(targetSession.messages)?.id : userMsg.id);
      setSessions(previous => previous.map(session => session.id === targetSessionId && isOwner() ? {
        ...session,
        caseFacts: caseContext,
        ...(session.caseFacts && session.caseFacts.schema_version !== 3 ? { legacyCaseFacts: session.legacyCaseFacts ?? session.caseFacts } : {}),
        pendingFacts: [], messages: [...session.messages, userMsg].slice(-MAX_MESSAGES_PER_SESSION),
      } : session));
      setSessionRetryStatus(targetSessionId, WAITING_MESSAGE);

      const metrics = createChatMetrics(false, request.use_rag);
      const assistantId = generateId();
      const assistantTimestamp = Date.now();
      const processingStarted = performance.now();
      let processingTrace: ProcessingTrace = { steps: [], duration_ms: 0, outcome: "running" };
      let processingAttempt = 0;
      const processingElapsed = () => Math.max(0, Math.round(performance.now() - processingStarted));
      let partialText = "";
      let partialAnalysis: AnalysisEntry[] = [];
      let partialReasoning: ReasoningEntry[] = [];
      let partialGuidance: ChatGuidance | undefined;
      let hasVisibleGuidance = false;
      let wasRetracted = false;
      const publishStream = () => {
        if (!isOwner() || finished) return;
        setStreamingBySession(previous => !isOwner() || finished ? previous : ({
          ...previous,
          [targetSessionId]: {
            id: assistantId, role: "assistant", content: partialText,
            timestamp: assistantTimestamp, isStreaming: true,
            processingTrace,
            analysis: partialAnalysis,
            reasoning: partialReasoning,
            ...(partialGuidance ? { streamingGuidance: partialGuidance } : {}),
          },
        }));
      };
      const recordProcessingStep = (phase: ProcessingPhase) => {
        if (!isOwner() || finished || abortController.signal.aborted) return;
        processingTrace = appendProcessingStep(processingTrace, phase, processingElapsed(), processingAttempt);
        publishStream();
      };
      const commitAssistant = (assistant: ConversationMessage, response?: ChatResponse) => {
        if (!isOwner()) return;
        const finalTrace: ProcessingTrace = {
          ...processingTrace,
          duration_ms: Math.max(processingTrace.duration_ms, processingElapsed()),
          outcome: assistant.isCancelled ? "cancelled" : assistant.isError ? "error" : "complete",
        };
        setSessions(prev => prev.map(session => {
          // Clearing/deleting a conversation must not resurrect an in-flight turn.
          if (!isOwner() || session.id !== targetSessionId || !session.messages.some(message => message.id === userMsg.id)) return session;
          const updated = session.messages.map(message => message.id === userMsg.id && response?.emotion
            ? { ...message, emotion: response.emotion, emotionColor: response.emotion_color }
            : message);
          const currentContext = normalizeCaseContext(session.caseFacts ?? emptySummaryContext());
          const sameRevision = currentContext.revision === caseContext.revision;
          const accepted = response && sameRevision && response.context_revision === caseContext.revision && caseContext.schema_version === 3
            ? { context: regenerationOriginId ? currentContext : applySummaryUpdate(caseContext, response.summary_update ?? null), pending: [] }
            : { context: currentContext, pending: session.pendingFacts ?? [] };
          const interrupted = assistant.isCancelled || assistant.isError;
          return { ...session, caseFacts: accepted.context, pendingFacts: accepted.pending,
            messages: [...updated, { ...assistant, analysis: interrupted ? undefined : response?.analysis ?? assistant.analysis ?? partialAnalysis, reasoning: interrupted ? undefined : partialReasoning, processingTrace: finalTrace, ...(response ? { factsRevision: accepted.context.revision } : {}) }].slice(-MAX_MESSAGES_PER_SESSION) };
        }));
      };

      try {
        let response: ChatResponse | undefined;
        for (let attempt = 0; attempt <= MAX_RETRYABLE_CHAT_ATTEMPTS; attempt += 1) {
          try {
            abortController.signal.throwIfAborted();
            processingAttempt = attempt;
            recordProcessingStep("connecting");
            metrics.beginAttempt(attempt);
            response = await sendChat(request, abortController.signal, text => {
              if (!isOwner() || finished || abortController.signal.aborted || !text) return;
              metrics.firstToken();
              partialText += text;
              // A received delta proves generation even with an older backend
              // that does not yet send progress events.
              setSessionRetryStatus(targetSessionId, CHAT_PROGRESS_LABELS.generating);
              recordProcessingStep("generating");
            }, guidance => {
              if (!isOwner() || finished || abortController.signal.aborted) return;
              partialGuidance = guidance;
              setSessionRetryStatus(targetSessionId, CHAT_PROGRESS_LABELS.guidance);
              hasVisibleGuidance ||= guidance.interaction_mode === "clarify"
                ? Boolean(guidance.clarifying_questions?.some(question => question.trim()))
                : guidance.interaction_mode === "answer" && Boolean(guidance.suggested_replies?.some(reply => reply.trim()));
              if (hasVisibleGuidance) metrics.firstGuidance();
              recordProcessingStep("guidance");
            }, progress => {
              if (!isOwner() || finished || abortController.signal.aborted) return;
              metrics.progress(progress);
              setSessionRetryStatus(targetSessionId, CHAT_PROGRESS_LABELS[progress.phase]);
              recordProcessingStep(progress.phase);
            }, entry => {
              if (!isOwner() || finished || abortController.signal.aborted) return;
              const previousIndex = partialAnalysis.findIndex(previous => previous.stage === entry.stage);
              partialAnalysis = previousIndex < 0 ? [...partialAnalysis, entry] : partialAnalysis.map((previous, index) => index === previousIndex ? entry : previous);
              publishStream();
            }, entry => {
              if (!isOwner() || finished || abortController.signal.aborted) return;
              if (connectionRef.current.clientSettings?.enable_reasoning_display !== true) return;
              partialReasoning = appendReasoning(partialReasoning, entry);
              publishStream();
            }, () => {
              if (!isOwner() || finished || abortController.signal.aborted) return;
              wasRetracted = true;
              partialText = "";
              partialGuidance = undefined;
              partialAnalysis = [];
              partialReasoning = [];
              hasVisibleGuidance = false;
              publishStream();
            });
            break;
          } catch (err) {
            if (
              isOwner() && !abortController.signal.aborted && !wasRetracted && !partialText && !hasVisibleGuidance && partialAnalysis.length === 0 && partialReasoning.length === 0 &&
              err instanceof ApiError && err.retryable &&
              // Never automatically replay after reply, guidance or analysis was shown,
              // or a rate-limited request before its Retry-After window.
              err.status !== 429 && err.code !== "review_unavailable" && attempt < MAX_RETRYABLE_CHAT_ATTEMPTS
            ) {
              partialGuidance = undefined;
              partialAnalysis = [];
              partialReasoning = [];
              recordProcessingStep("retrying");
              setSessionRetryStatus(targetSessionId, RETRY_MESSAGE);
              await delay(500 * (attempt + 1), abortController.signal);
              setSessionRetryStatus(targetSessionId, WAITING_MESSAGE);
              continue;
            }
            throw err;
          }
        }

        abortController.signal.throwIfAborted();
        if (!isOwner()) return;
        if (!response) throw new Error("Chat response is missing after retry attempts");
        assertResponseContract(request, response);
        if (response.context_revision !== caseContext.revision) throw new ApiError(502, "情境摘要版本不符", "請重新送出訊息", false);
        if (wasRetracted) {
          // A denied turn may only leave the replacement refusal. Do not retain
          // earlier guidance, retrieval, analysis, or proposed case updates.
          commitAssistant({ id: assistantId, role: "assistant", content: response.reply, timestamp: assistantTimestamp, debugGateReviews: response.debug_gate_reviews });
          metrics.finish("success");
          return true;
        }
        const maskedSpans = splitMaskedSpans(response.masked_pii, (request.case_context as { summary?: unknown } | undefined)?.summary);
        commitAssistant({
          id: assistantId,
          role: "assistant",
          content: response.reply,
          timestamp: assistantTimestamp,
          anonymized: response.anonymized,
          maskedPii: maskedSpans.message.length ? maskedSpans.message : undefined,
          ...(maskedSpans.summary.length ? { localMaskedPii: maskedSpans.summary } : {}),
          maskedPiiTypes: Array.isArray(response.masked_pii_types) ? response.masked_pii_types.filter(kind => typeof kind === "string") : undefined,
          ragUsed: response.rag_used,
          suggestedReplies: response.suggested_replies,
          actionButtons: response.action_buttons,
          interactionMode: response.interaction_mode,
          clarifyingQuestions: response.clarifying_questions,
          debugToolCalls: response.debug_tool_calls,
          debugGateReviews: response.debug_gate_reviews,
          skillsUsed: Array.isArray(response.skills_used) ? response.skills_used.filter(skill => skill && typeof skill.id === "string" && typeof skill.name === "string").map(({ id, name }) => ({ id, name })) : undefined,
          contractVersion: response.contract_version,
          clarification: response.clarification,
          analysis: response.analysis,
        }, response);
        metrics.finish("success", response);
      } catch (err) {
        if (!isOwner()) return;
        if (abortController.signal.aborted) {
          metrics.finish("cancelled");
          commitAssistant({
            id: assistantId, role: "assistant", content: "已停止回覆。",
            timestamp: assistantTimestamp, isCancelled: true,
          });
          return;
        }
        metrics.finish("error", undefined, err instanceof ApiError ? err.status : undefined);
        const errorMsg = err instanceof ApiError
          ? err.code === "review_unavailable"
            // Developer mode adds the Gate's stage, confidence and threshold; never request text.
            ? `內容審查暫時無法完成，請重試。${err.debugMessage ? `\n\n開發者資訊：${err.debugMessage}` : ""}` : `服務暫時無法使用：${err.debugMessage ?? err.detail ?? err.message}`
          : "網路連線失敗，請稍後再試";
        setError(errorMsg);
        commitAssistant({
          id: assistantId, role: "assistant", content: errorMsg,
          timestamp: assistantTimestamp, isError: true,
        });
      } finally {
        finished = true;
        if (isOwner()) {
          setStreamingBySession(previous => {
          if (previous[targetSessionId]?.id !== assistantId) return previous;
          const next = { ...previous };
          delete next[targetSessionId];
          return next;
        });
        setSessionRetryStatus(targetSessionId, null);
        setSessionLoading(targetSessionId, false);
        abortControllersRef.current.delete(targetSessionId);
        }
      }
      return true;
    },
    [currentSessionId, reviewPrivacyDraft, setSessionLoading, setSessionRetryStatus]
  );

  const saveCaseFacts = useCallback(async (context: CaseContext, answerAgain = false) => {
    const session = sessionsRef.current.find(item => item.id === currentSessionId);
    if (!session || !isCaseContext(context)) return;
    ownersRef.current.delete(currentSessionId);
    abortControllersRef.current.get(currentSessionId)?.abort();
    abortControllersRef.current.delete(currentSessionId);
    setSessionLoading(currentSessionId, false);
    setSessionRetryStatus(currentSessionId, null);
    setStreamingBySession(previous => { const next = { ...previous }; delete next[currentSessionId]; return next; });
    const current = normalizeCaseContext(session.caseFacts);
    const nextFacts: CaseContext = context.schema_version === 3
      ? { ...context, facts: {}, revision: current.revision + 1, summary_origin: "user" }
      : { ...normalizeCaseContext(context), revision: current.revision + 1 };
    const editedSummary = nextFacts.schema_version === 3;
    const next = sessionsRef.current.map(item => item.id === currentSessionId ? {
      ...item, caseFacts: nextFacts, pendingFacts: [],
      ...(editedSummary ? { summaryEditedAfterMessageId: session.messages.at(-1)?.id, summaryEditedAt: Date.now() } : {}),
      ...(editedSummary && current.schema_version !== 3 ? { legacyCaseFacts: item.legacyCaseFacts ?? current } : {}),
      messages: item.messages.map(message => message.role === "assistant" ? { ...message, superseded: true } : message),
    } : item);
    if (editedSummary && migrationSnapshotRef.current !== null) {
      const recovered = recoverConversationMigration(next, migrationSnapshotRef.current, snapshot => { storageSnapshotRef.current = snapshot; });
      if (recovered === "saved") {
        storageWritableRef.current = true;
        migrationSnapshotRef.current = null;
        persistedMigrationSessionsRef.current = next;
        setStorageIssue(null);
      } else {
        setStorageIssue(recovered === "pending" ? "migration" : recovered);
        if (recovered !== "pending") migrationSnapshotRef.current = null;
      }
    }
    sessionsRef.current = next;
    setSessions(next);
    const originalRequest = latestUserRequest(session.messages);
    if (answerAgain && originalRequest) await sendMessage(originalRequest.content, undefined, undefined, undefined, nextFacts, originalRequest.id);
  }, [currentSessionId, sendMessage, setSessionLoading, setSessionRetryStatus]);

  const stopCurrentResponse = useCallback(() => {
    abortControllersRef.current.get(currentSessionId)?.abort();
  }, [currentSessionId]);

  const saveClarificationDraft = useCallback((messageId: string, draft: ClarificationDraft) => {
    // Unconfirmed free text stays in memory; it must not enter the persisted record.
    setClarificationDrafts(previous => ({ ...previous, [currentSessionId]: { ...previous[currentSessionId], [messageId]: draft } }));
  }, [currentSessionId]);

  // ── 清除當前 Session ──────────────────────────────────────────────────

  const clearCurrentSession = useCallback(() => {
    setClarificationDrafts(previous => { const next = { ...previous }; delete next[currentSessionId]; return next; });
    ownersRef.current.delete(currentSessionId);
    abortControllersRef.current.get(currentSessionId)?.abort();
    setSessions((prev) =>
      prev.map((s) =>
        s.id === currentSessionId ? { ...s, messages: [], caseFacts: emptySummaryContext(), legacyCaseFacts: undefined, summaryEditedAfterMessageId: undefined, summaryEditedAt: undefined, pendingFacts: [] } : s
      )
    );
    setSessionLoading(currentSessionId, false);
    setSessionRetryStatus(currentSessionId, null);
    setStreamingBySession(previous => { const next = { ...previous }; delete next[currentSessionId]; return next; });
  }, [currentSessionId, setSessionLoading, setSessionRetryStatus]);

  // ── 刪除 Session ──────────────────────────────────────────────────────

  const deleteSession = useCallback(
    (id: string) => {
      setClarificationDrafts(previous => { const next = { ...previous }; delete next[id]; return next; });
      ownersRef.current.delete(id);
      abortControllersRef.current.get(id)?.abort();
      sessionsRef.current = sessionsRef.current.filter(session => session.id !== id);
      setSessions((prev) => prev.filter((s) => s.id !== id));
      setSessionLoading(id, false);
      setSessionRetryStatus(id, null);
      if (id === currentSessionId) {
        createNewSession();
      }
    },
    [currentSessionId, createNewSession, setSessionLoading, setSessionRetryStatus]
  );

  // ── 重新命名 Session ───────────────────────────────────────────────────

  const renameSession = useCallback((id: string, newTitle: string) => {
    setSessions((prev) =>
      prev.map((s) =>
        s.id === id ? { ...s, title: newTitle } : s
      )
    );
  }, []);

  // ── 清除所有 Session ───────────────────────────────────────────────────

  const clearAllSessions = useCallback(() => {
    if (storageChangedRef.current) { setError("其他分頁已更新對話紀錄；請重新整理後再清除。"); return; }
    setClarificationDrafts({});
    ownersRef.current.clear();
    abortControllersRef.current.forEach(controller => controller.abort());
    setStreamingBySession({});
    setSessions([]);
    const newId = generateId();
    const newSession: ConversationSession = {
      id: newId,
      createdAt: Date.now(),
      messages: [],
    };
    setSessions([newSession]);
    setCurrentSessionId(newId);
    setError(null);
    loadingSessionIdsRef.current = new Set();
    setLoadingSessionIds(new Set());
    setRetryStatusBySession({});
    try {
      localStorage.removeItem(STORAGE_KEY);
      storageWritableRef.current = true;
      migrationSnapshotRef.current = null;
      persistedMigrationSessionsRef.current = null;
      setStorageIssue(null);
    } catch {
      storageWritableRef.current = false;
      migrationSnapshotRef.current = null;
      persistedMigrationSessionsRef.current = null;
      setStorageIssue("unavailable");
    }
  }, [setCurrentSessionId]);

  const caseFacts = normalizeCaseContext(currentSession?.caseFacts ?? emptySummaryContext());
  const hasCaseFacts = hasCaseContext(caseFacts);

  return {
    sessions,
    currentSession,
    currentSessionId,
    messages,
    isLoading,
    error,
    retryStatus,
    clientSettings,
    isBackendConnected,
    reconnectBackend,
    storageIssue,
    privacyReview,
    confirmPrivacyReview: (draft: PrivacyDraft) => finishPrivacyReview(draft),
    cancelPrivacyReview: () => finishPrivacyReview(null),
    caseFacts,
    summaryRequiresConnection: isBackendConnected !== true && hasCaseFacts,
    canRegenerate: Boolean(latestUserRequest(currentSession?.messages ?? [])),
    pendingFacts: currentSession?.pendingFacts ?? [],
    saveCaseFacts,
    saveClarificationDraft,
    stopCurrentResponse,
    sendMessage,
    createNewSession,
    setCurrentSessionId,
    clearCurrentSession,
    deleteSession,
    renameSession,
    clearAllSessions,
  };
}
