/**
 * ChatArea — 主要對話區域（Stitch 新版對話內頁 v0.1）
 * 包含頂部導航列、訊息列表（或 WelcomeHero）、打字動畫、底部輸入框。
 */
import { useRef, useEffect, useState, type ReactNode } from "react";
import { MaterialIcon } from "@rag/shared/chat-ui";
import BrandMark from "./BrandMark";
import { useI18n } from "@rag/shared/chat-ui";
import type { ConversationMessage, ReplyContext } from "../hooks/useConversation";
import { MessageItem } from "@rag/shared/chat-ui";
import WelcomeHero from "./WelcomeHero";
import { ChatInput } from "@rag/shared/chat-ui";
import { TypingIndicator } from "@rag/shared/chat-ui";
import { checkHealth } from "../services/api";
import { hasCaseContext, type CaseContext, type FactUpdate, type ClarificationDraft } from "@rag/shared/caseFacts";
import type { StorageIssue } from "../hooks/conversationStorage";
import { CaseSummary } from "@rag/shared/chat-ui";
import type { SendOutcome } from "@rag/shared/chat-ui";

interface ChatAreaProps {
  messages: ConversationMessage[];
  isLoading: boolean;
  retryStatus?: string | null;
  onSend: (message: string, imageBase64?: string, imageUrl?: string, replyContext?: ReplyContext) => SendOutcome;
  onOpenSidebar: () => void;
  sidebarExpanded?: boolean;
  desktopSidebarTrigger?: ReactNode;
  sidebarModalOpen?: boolean;
  onStop: () => void;
  caseFacts?: CaseContext;
  pendingFacts?: FactUpdate[];
  onSaveCaseFacts?: (context: CaseContext, answerAgain?: boolean) => void;
  backendConnected?: boolean | null;
  onReconnect?: () => void;
  storageIssue?: StorageIssue;
  showEmotions?: boolean;
  showReasoning?: boolean;
  summaryRequiresConnection?: boolean;
  canRegenerate?: boolean;
  allowImageUpload?: boolean;
  onClarificationDraftChange?: (messageId: string, draft: ClarificationDraft) => void;
}

/** Read masked text back out of the locally stored user message; the server sends positions only. */
function maskedValues(messages: ConversationMessage[]) {
  const found = new Map<string, { type: string; value: string }>();
  messages.forEach((message, index) => {
    if (message.superseded) return;
    message.localMaskedPii?.forEach(item => found.set(`${item.type}\u0000${item.value}`, item));
    if (message.role === "user" || !message.anonymized || !message.maskedPii?.length) return;
    const sent = messages.slice(0, index).reverse().find(item => item.role === "user");
    if (!sent) return;
    const chars = Array.from(sent.content);
    for (const { type, start, end } of message.maskedPii) {
      if (end > chars.length) continue;
      const value = chars.slice(start, end).join("");
      if (value) found.set(`${type}\u0000${value}`, { type, value });
    }
  });
  return [...found.values()];
}

export default function ChatArea({
  messages,
  isLoading,
  retryStatus,
  onSend,
  onOpenSidebar,
  sidebarExpanded = false,
  desktopSidebarTrigger,
  sidebarModalOpen = false,
  onStop,
  showReasoning = false,
    caseFacts, onSaveCaseFacts, backendConnected, onReconnect, storageIssue, showEmotions = false, summaryRequiresConnection = false, canRegenerate = false, allowImageUpload = true, onClarificationDraftChange,
}: ChatAreaProps) {
  const { t } = useI18n();
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLElement>(null);
  const composerRef = useRef<HTMLDivElement>(null);
  const [composerHeight, setComposerHeight] = useState(0);

  const [isBackendConnected, setIsBackendConnected] = useState<boolean | null>(null);
  const [summaryOpen, setSummaryOpen] = useState(false);

  // 自動滾動到最下方
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isLoading]);

  // The composer floats over the list; reserve its height so the last message stays clear,
  // and keep the view pinned to the bottom when the composer grows (follow-up panel, typing).
  const hasMessages = messages.length > 0;
  useEffect(() => {
    const composer = composerRef.current;
    if (!composer || typeof ResizeObserver === "undefined") return;
    let measured = false;
    const observer = new ResizeObserver(([entry]) => {
      const list = scrollRef.current;
      // The first measurement lands after the opening scroll, so it always re-pins.
      const atBottom = !measured || !list || list.scrollHeight - list.scrollTop - list.clientHeight < 48;
      measured = true;
      setComposerHeight(Math.ceil(entry.borderBoxSize?.[0]?.blockSize ?? entry.target.getBoundingClientRect().height));
      if (atBottom) requestAnimationFrame(() => list?.scrollTo({ top: list.scrollHeight }));
    });
    observer.observe(composer);
    return () => observer.disconnect();
  }, [hasMessages]);

  // 測試後端連線
  useEffect(() => {
    if (backendConnected !== undefined) return;
    const controller = new AbortController();
    checkHealth(controller.signal)
      .then(() => {
        if (!controller.signal.aborted) setIsBackendConnected(true);
      })
      .catch(() => {
        if (!controller.signal.aborted) setIsBackendConnected(false);
      });
    return () => {
      controller.abort();
    };
  }, [backendConnected]);
  const connected = backendConnected === undefined ? isBackendConnected : backendConnected;
  const sendingDisabled = connected !== true || summaryRequiresConnection || storageIssue === "changed";

  const maskedItems = maskedValues(messages);
  const maskedCount = messages.filter(message => !message.superseded && ((message.role === "user" && message.localMaskedPii?.length) || (message.role === "assistant" && message.anonymized))).length;
  const maskedPii = maskedCount > 0
    // Kinds also come from the server's list, so a masked value that can no longer be read
    // back (a reload drops the originals) is still named by its kind.
    ? { count: maskedCount, items: maskedItems, kinds: [...new Set([
      ...maskedItems.map(item => item.type),
      ...messages.flatMap(message => message.role === "assistant" && message.anonymized && !message.superseded ? message.maskedPiiTypes ?? [] : []),
    ])] }
    : undefined;
  const summaryMessageId = [...messages].reverse().find(message => message.role === "assistant" && !message.superseded && !message.isError && !message.isCancelled)?.id;
  const latestMessage = messages.at(-1);
  const replyPrompt =
    latestMessage?.role === "assistant" && !latestMessage.isError && !latestMessage.isCancelled && !latestMessage.isStreaming && !latestMessage.superseded
      ? latestMessage
      : undefined;

  return (
    <main inert={sidebarModalOpen} className="flex-1 flex flex-col h-full min-h-0 relative bg-surface lg:bg-transparent min-w-0">
      {/* 頂部導航列 */}
      <header className="flex min-h-16 shrink-0 items-center justify-between gap-2 border-b border-outline/10 bg-surface px-3 sm:px-6">
        <div className="flex min-w-0 items-center gap-2 sm:gap-3">
          {desktopSidebarTrigger ?? <button
            data-sidebar-trigger
            type="button"
            onClick={onOpenSidebar}
            className="sidebar-trigger"
            aria-controls="conversation-sidebar"
            aria-expanded={sidebarExpanded}
            aria-label={sidebarExpanded ? t.closeSidebar : t.openSidebar}
            title={sidebarExpanded ? t.closeSidebar : t.openSidebar}
          >
            <MaterialIcon icon="side_navigation" size={23} />
          </button>}
          {!summaryMessageId && caseFacts && onSaveCaseFacts && hasCaseContext(caseFacts) && <button data-summary-trigger type="button" aria-label={t.caseSummaryOpen} title={t.caseSummaryOpen} onClick={() => setSummaryOpen(true)} className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-on-surface/60 hover:bg-primary/10"><MaterialIcon icon="description" size={17} /></button>}

          <div className="flex min-w-0 items-center gap-2.5">
            <BrandMark size={32} />
            <div className="space-y-1 min-w-0">
              <h2 className="text-base lg:text-lg font-bold text-on-surface truncate">
                {t.appTitle}
              </h2>
              <div className="flex items-center gap-1.5 lg:gap-2 text-[0.625rem] lg:text-xs text-on-surface/50 truncate">
                <span className="truncate">{t.appSubtitle}</span>
              </div>
            </div>
          </div>
        </div>

        {/* 連線狀態指示 */}
        <div className="flex items-center gap-3 shrink-0 pl-2">
          <div
            className={`flex items-center gap-1.5 text-xs font-medium px-3 py-1 rounded-full border transition-colors ${
              isLoading
                ? "text-orange-600 bg-orange-50 border-orange-100"
                : connected === false
                ? "text-red-600 bg-red-50 border-red-100"
                : "text-green-600 bg-green-50 border-green-100"
            }`}
          >
            <span
              className={`w-2 h-2 rounded-full ${
                isLoading
                  ? "bg-orange-500 animate-pulse"
                  : connected === false
                  ? "bg-red-500"
                  : connected === null
                  ? "bg-gray-400 animate-pulse"
                  : "bg-green-500"
              }`}
            ></span>
            <span className="sr-only sm:not-sr-only">
              {isLoading
                ? t.statusProcessing
                : connected === false
                ? t.statusConnectionFailed
                : connected === null
                ? t.statusConnecting
                : t.statusConnected}
            </span>
          </div>
          {connected === false && onReconnect && <button type="button" onClick={onReconnect} className="rounded-lg border border-outline/20 px-3 py-1 text-xs text-primary hover:bg-primary/5">{t.reconnect}</button>}
        </div>
      </header>
      <div className="conversation-workspace flex min-h-0 flex-1 flex-col">
        {storageIssue && <p role="alert" className="border-b border-error/20 bg-error-container/20 px-6 py-3 text-xs text-error">{storageIssue === "migration" ? t.storageMigration : storageIssue === "future" ? t.storageFuture : storageIssue === "invalid" ? t.storageInvalid : storageIssue === "changed" ? t.storageChanged : t.storageUnavailable}</p>}
        {summaryRequiresConnection && <p role="status" className="border-b border-outline/20 bg-surface-container-low px-6 py-3 text-xs">{connected === null ? t.summaryCheckingConnection : t.summaryConnectionFailed}</p>}
        {summaryOpen && caseFacts && onSaveCaseFacts && <CaseSummary context={caseFacts} maskedPii={maskedPii} onSave={onSaveCaseFacts} onStartEdit={onStop} onClose={() => setSummaryOpen(false)} canRegenerate={canRegenerate} />}

        <div className="relative flex min-h-0 flex-1 flex-col">
        {/* 訊息區域 */}
        <section ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto chat-scrollbar hero-mesh-gradient flex flex-col">
          {hasMessages ? (
            <div className="chat-column pt-6 space-y-6" style={{ paddingBottom: composerHeight + 8 }}>
              {messages.map((msg) => (
                <MessageItem key={msg.id} message={msg} showEmotions={showEmotions} showReasoning={showReasoning} streamingStatus={msg.isStreaming ? retryStatus : undefined} onOpenSummary={caseFacts && onSaveCaseFacts && msg.id === summaryMessageId ? () => setSummaryOpen(true) : undefined} />
              ))}
              {isLoading && !latestMessage?.isStreaming && <TypingIndicator message={retryStatus} />}
              <div ref={messagesEndRef} className="h-4" />
              <p className="text-center text-[0.625rem] leading-4 text-on-surface/40">
                {t.aiDisclaimer} <span className="font-bold text-primary">{t.hotline113}</span>
              </p>
            </div>
          ) : (
            <WelcomeHero onSuggest={onSend} disabled={sendingDisabled} allowImageUpload={allowImageUpload} />
          )}
        </section>

        {/* 懸浮輸入框（僅在有訊息時顯示，WelcomeHero 有自己的輸入框） */}
        {hasMessages && (
          <div ref={composerRef} className="pointer-events-none absolute inset-x-0 bottom-0 z-10">
          <ChatInput
            floating
            onSend={onSend}
            isLoading={isLoading}
            replyPrompt={replyPrompt}
            streamingPrompt={latestMessage?.role === "assistant" && latestMessage.isStreaming
              && !latestMessage.isError && !latestMessage.isCancelled ? latestMessage : undefined}
            onStop={onStop}
            caseRevision={caseFacts?.revision}
            activeContractVersion={connected === true ? 4 : undefined}
            disabled={sendingDisabled}
            allowImageUpload={allowImageUpload}
            onClarificationDraftChange={onClarificationDraftChange}
          />
          </div>
        )}
        </div>
      </div>
    </main>
  );
}
