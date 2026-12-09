import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ConversationMessage } from "./types";
import { I18nProvider } from "./i18n";
import MessageItem from "./MessageItem";

const base: ConversationMessage = { id: "reply-1", role: "user", content: "事情發生在哪裡？\n在學校", timestamp: 1 };
const renderMessage = (message: ConversationMessage, showReasoning = false) => render(<I18nProvider><MessageItem message={message} showReasoning={showReasoning} /></I18nProvider>);

it("hides stored-in-memory thinking unless display is explicitly enabled", () => {
  const message: ConversationMessage = { ...base, role: "assistant", content: "正式回答", reasoning: [{ text: "INTERNAL_PROMPT_CANARY", kind: "text", stage: "answer" }] };
  const { rerender } = renderMessage(message);
  expect(screen.queryByText("INTERNAL_PROMPT_CANARY")).not.toBeInTheDocument();
  rerender(<I18nProvider><MessageItem message={message} showReasoning /></I18nProvider>);
  expect(screen.getByText("INTERNAL_PROMPT_CANARY")).toBeInTheDocument();
  rerender(<I18nProvider><MessageItem message={message} showReasoning={false} /></I18nProvider>);
  expect(screen.queryByText("INTERNAL_PROMPT_CANARY")).not.toBeInTheDocument();
});

it("shows actual searched collections and uncited results without inventing citations", () => {
  renderMessage({ ...base, role: "assistant", contractVersion: 4, content: "一般方向", ragUsed: { status: true, sources: [], retrieval: { status: "ok", data_types: ["law", "remedy"], sources: [{ type: "law", label: "合成法源", article: "合成條文" }, { type: "remedy", label: "合成管道" }] } } });
  expect(screen.getByText("已檢索法律知識庫")).toBeVisible();
  expect(screen.getByText("已檢索救濟管道")).toBeVisible();
  expect(screen.queryByText("本次引用來源")).not.toBeInTheDocument();
  fireEvent.click(screen.getByText("已檢索法律知識庫"));
  expect(screen.getByText("合成條文")).toBeVisible();
});

it("groups duplicate citations under retrieval and retains their official links", () => {
  const citedUrl = "https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=N0030014&flno=32-1";
  const uncitedUrl = "https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=N0030014&flno=13";
  renderMessage({
    ...base, role: "assistant", contractVersion: 4, content: "回答內容",
    ragUsed: {
      status: true,
      sources: [{ type: "law", label: "性別平等工作法第32條之1", doc_id: "law/32-1", source_url: citedUrl }],
      retrieval: {
        status: "ok",
        data_types: ["law", "remedy"],
        sources: [
          { type: "law", label: "性別平等工作法第32條之1", doc_id: "law/32-1" },
          { type: "law", label: "性別平等工作法第13條", doc_id: "law/13", source_url: uncitedUrl },
          { type: "remedy", label: "通報管道指引" },
        ],
      },
    },
  });
  expect(screen.queryByRole("region", { name: "本次引用來源" })).not.toBeInTheDocument();
  expect(screen.getByText("已檢索法律知識庫")).toBeVisible();
  expect(screen.getByText("已檢索救濟管道")).toBeVisible();
  expect(screen.queryByRole("button", { name: "本次引用來源：法律條文" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByText("已檢索法律知識庫"));
  expect(screen.getAllByText("性別平等工作法第32條之1")).toHaveLength(1);
  expect(screen.getByText("性別平等工作法第32條之1")).toBeVisible();
  expect(screen.getAllByRole("link", { name: "參考依據" }).some(link => link.getAttribute("href") === citedUrl)).toBe(true);
  expect(screen.getByText("性別平等工作法第13條")).toBeVisible();
  expect(screen.getAllByRole("link", { name: "參考依據" }).some(link => link.getAttribute("href") === uncitedUrl)).toBe(true);
});

it("does not link a cited source to a non-official or malformed destination", () => {
  renderMessage({ ...base, role: "assistant", contractVersion: 4, content: "回答內容", ragUsed: {
    status: true,
    sources: [
      { type: "law", label: "非官方來源", source_url: "https://gov.tw.example.org/article" },
      { type: "law", label: "無效來源", source_url: "javascript:alert(1)" },
    ],
    retrieval: { status: "ok", data_types: ["law"], sources: [] },
  } });
  const citation = screen.getByRole("region", { name: "本次引用來源" });
  expect(within(citation).getByText("非官方來源")).toBeVisible();
  expect(within(citation).getByText("無效來源")).toBeVisible();
  expect(within(citation).queryByRole("link")).not.toBeInTheDocument();
});

it.each(["failed", "empty", "not_requested", "disabled"] as const)("reports retrieval %s accurately", status => {
  renderMessage({ ...base, role: "assistant", contractVersion: 4, content: "一般方向", ragUsed: { status: false, sources: [], retrieval: { status, data_types: status === "disabled" || status === "not_requested" ? [] : ["law"], sources: [] } } });
  if (status === "empty") {
    fireEvent.click(screen.getByText("已檢索法律知識庫"));
    expect(screen.getByText("未找到可用資料")).toBeVisible();
  } else {
    expect(screen.queryByText("已檢索法律知識庫")).not.toBeInTheDocument();
    if (status === "failed") expect(screen.getByText("檢索未完成：法律知識庫")).toBeVisible();
  }
});

describe("MessageItem natural reply rendering", () => {
  const sections: NonNullable<ConversationMessage["answerSections"]> = [
    { kind: "direction", text: "舊方向段落", source_ids: [] },
    { kind: "basis", text: "舊依據段落", source_ids: [] },
    { kind: "next_steps", text: "舊步驟段落", source_ids: [] },
  ];
  it.each([undefined, 2, 3, 4] as const)("prefers reply content over saved sections for contract %s", contractVersion => {
    const message = { ...base, role: "assistant" as const, contractVersion, content: "可以先保留相關紀錄，再依您的需要討論處理方式。", answerSections: sections };
    const snapshot = structuredClone(message);
    renderMessage(message);
    expect(screen.getByText(message.content)).toBeVisible();
    expect(screen.queryByText("舊方向段落")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
    expect(message).toEqual(snapshot);
  });
  it.each([undefined, 2, 3, 4] as const)("uses section text without inserted headings only when reply is empty for contract %s", contractVersion => {
    renderMessage({ ...base, role: "assistant", contractVersion, content: "  \n ", answerSections: sections });
    for (const section of sections) expect(screen.getByText(section.text)).toBeVisible();
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  });
  it("preserves headings explicitly present in the model reply", () => {
    renderMessage({ ...base, role: "assistant", content: "## 您詢問的程序\n\n可以向受理窗口確認。", answerSections: sections });
    expect(screen.getByRole("heading", { name: "您詢問的程序" })).toBeVisible();
    expect(screen.queryByText("舊方向段落")).not.toBeInTheDocument();
  });
});

describe("MessageItem quoted replies", () => {
  it("renders a muted question above its answer without duplicating the raw message", () => {
    renderMessage({ ...base, replyContext: { answers: [{ question: "事情發生在哪裡？", answer: "在學校" }] } });
    const question = screen.getByRole("blockquote", { name: "回覆的問題" });
    const answer = screen.getByText("在學校");
    expect(within(question).getByText("事情發生在哪裡？")).toBeInTheDocument();
    expect(question).not.toContainElement(answer);
    expect(question.compareDocumentPosition(answer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByText("在學校")).toHaveLength(1);
  });

  it("keeps multiple questions paired with their own answers", () => {
    renderMessage({ ...base, replyContext: { answers: [
      { question: "在哪裡？", answer: "在學校" }, { question: "希望怎麼接續？", answer: "先整理資料" },
    ] } });
    const quotes = screen.getAllByRole("blockquote", { name: "回覆的問題" });
    expect(quotes).toHaveLength(2);
    expect(quotes[0].parentElement).toHaveTextContent("在哪裡？在學校");
    expect(quotes[1].parentElement).toHaveTextContent("希望怎麼接續？先整理資料");
  });

  it("keeps legacy text intact and ignores invalid saved reply metadata", () => {
    renderMessage({ ...base, replyContext: { answers: [null] } as unknown as ConversationMessage["replyContext"] });
    expect(screen.queryByRole("blockquote")).not.toBeInTheDocument();
    expect(screen.getByText(/事情發生在哪裡？/)).toHaveTextContent("事情發生在哪裡？ 在學校");
  });
});

describe("MessageItem streaming state", () => {
  it("shows partial text with a progress label while streaming", () => {
    renderMessage({ ...base, role: "assistant", content: "我會陪您", isStreaming: true });
    expect(screen.getByText("我會陪您")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("正在回覆");
  });

  it("preserves stopped text and clearly marks it incomplete", () => {
    renderMessage({ ...base, role: "assistant", content: "未完成的說明", isCancelled: true });
    expect(screen.getByText("未完成的說明")).toBeInTheDocument();
    expect(screen.getByText("使用者已終止回覆，以上內容尚未完成")).toBeInTheDocument();
  });

  it("shows the error below partial text without replacing or duplicating it", () => {
    renderMessage({ ...base, role: "assistant", content: "部分回覆", isError: true, interruptionReason: "回覆中斷，以上內容尚未完成" });
    expect(screen.getAllByText("部分回覆")).toHaveLength(1);
    expect(screen.getByRole("alert")).toHaveTextContent("回覆中斷，以上內容尚未完成");
  });

  it("places the observed processing trace below the answer without duplicating the old streaming label", () => {
    render(<I18nProvider><MessageItem streamingStatus="舊進度文字" message={{
      ...base, role: "assistant", content: "部分答案", isStreaming: true,
      processingTrace: { outcome: "running", duration_ms: 300, steps: [{ phase: "generating", elapsed_ms: 300, attempt: 1 }] },
    }} /></I18nProvider>);
    const toggle = screen.getByRole("button", { name: "處理過程" });
    expect(screen.getByText("部分答案").compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("正在接收回覆內容")).toBeVisible();
    expect(screen.queryByText("舊進度文字")).not.toBeInTheDocument();
    expect(screen.getAllByRole("status")).toHaveLength(1);
  });

  it("keeps the no-trace streaming fallback and does not fabricate history for older messages", () => {
    const { rerender } = render(<I18nProvider><MessageItem streamingStatus="舊進度文字" message={{ ...base, role: "assistant", isStreaming: true }} /></I18nProvider>);
    expect(screen.getByRole("status")).toHaveTextContent("舊進度文字");
    expect(screen.queryByRole("button", { name: "處理過程" })).not.toBeInTheDocument();
    rerender(<I18nProvider><MessageItem message={{ ...base, role: "assistant" }} /></I18nProvider>);
    expect(screen.queryByRole("button", { name: "處理過程" })).not.toBeInTheDocument();
  });

  it("does not render a processing trace on user messages", () => {
    renderMessage({ ...base, processingTrace: { outcome: "complete", duration_ms: 500, steps: [] } });
    expect(screen.queryByRole("button", { name: "處理過程" })).not.toBeInTheDocument();
  });

  it("keeps the same processing panel through empty and growing replies, respecting a manual collapse", () => {
    const message: ConversationMessage = {
      ...base, role: "assistant", content: "", isStreaming: true,
      processingTrace: { outcome: "running", duration_ms: 0, steps: [{ phase: "waiting_model", elapsed_ms: 0, attempt: 0 }] },
    };
    const { rerender } = renderMessage(message);
    const toggle = screen.getByRole("button", { name: "處理過程" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("正在等待模型回應")).toBeVisible();
    const panelId = toggle.getAttribute("aria-controls");
    fireEvent.click(toggle);
    rerender(<I18nProvider><MessageItem message={{ ...message, content: "逐步出現的回答" }} /></I18nProvider>);
    expect(screen.getAllByRole("button", { name: "處理過程" })).toEqual([toggle]);
    expect(toggle).toHaveAttribute("aria-controls", panelId);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("逐步出現的回答").compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("status")).toHaveTextContent("處理中");
  });

  it.each(["cancelled", "error"] as const)("keeps partial content and the %s warning above analysis", outcome => {
    const partial = "先保留這段尚未完成的說明。";
    const message: ConversationMessage = {
      ...base, role: "assistant", content: partial, isStreaming: true,
      processingTrace: { outcome: "running", duration_ms: 100, steps: [{ phase: "generating", elapsed_ms: 100, attempt: 0 }] },
      analysis: [{ stage: "understanding", summary: "合成分析資訊", facts: [], source_labels: [], limitations: [] }],
    };
    const { rerender } = renderMessage(message);
    const toggle = screen.getByRole("button", { name: "分析摘要與依據" });
    rerender(<I18nProvider><MessageItem message={{
      ...message, isStreaming: false, isCancelled: outcome === "cancelled", isError: outcome === "error",
      interruptionReason: outcome === "error" ? "連線中斷，以上內容尚未完成。" : undefined,
      processingTrace: { ...message.processingTrace!, outcome },
    }} /></I18nProvider>);
    const answer = screen.getByText(partial);
    const warning = outcome === "error" ? screen.getByRole("alert") : screen.getByText("使用者已終止回覆，以上內容尚未完成");
    expect(answer).toBeVisible();
    expect(screen.getAllByText(partial)).toHaveLength(1);
    expect(answer.compareDocumentPosition(warning) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(warning.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "分析摘要與依據" })).toEqual([toggle]);
    expect(screen.getByRole("status")).toHaveTextContent(outcome === "error" ? "處理中斷" : "已停止");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("合成分析資訊")).toBeVisible();
  });
});

describe("MessageItem Markdown and analysis ordering", () => {
  it.each(["ordered", "unordered"] as const)("preserves %s list structure and bold labels from streaming through completion", listType => {
    const labels = ["條件甲", "條件乙", "條件丙"];
    const units = labels.map((label, index) => `${listType === "ordered" ? `${index + 1}.` : "-"} **${label}**：合成條件說明。`);
    const message: ConversationMessage = {
      ...base, role: "assistant", contractVersion: 4, isStreaming: true,
      content: ["可以先依情境確認方向。", ...units.slice(0, 2)].join("\n\n"),
      processingTrace: { outcome: "running", duration_ms: 100, steps: [{ phase: "generating", elapsed_ms: 100, attempt: 0 }] },
    };
    const { container, rerender } = renderMessage(message);
    const markdown = () => container.querySelector<HTMLElement>(".markdown-message")!;
    expect(within(markdown()).getAllByRole("listitem")).toHaveLength(2);
    const content = ["可以先依情境確認方向。", ...units, "下一步可以先整理已知資訊。"].join("\n\n");
    rerender(<I18nProvider><MessageItem message={{ ...message, content }} /></I18nProvider>);
    const list = within(markdown()).getByRole("list");
    expect(list.tagName).toBe(listType === "ordered" ? "OL" : "UL");
    expect(within(list).getAllByRole("listitem")).toHaveLength(3);
    if (listType === "ordered") expect((list as HTMLOListElement).start).toBe(1);
    for (const label of labels) expect(within(list).getByText(label).tagName).toBe("STRONG");
    const streamedMarkup = markdown().innerHTML;
    const toggle = screen.getByRole("button", { name: "處理過程" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    rerender(<I18nProvider><MessageItem message={{ ...message, content, isStreaming: false, processingTrace: { ...message.processingTrace!, outcome: "complete" } }} /></I18nProvider>);
    expect(markdown().innerHTML).toBe(streamedMarkup);
    expect(screen.getByRole("button", { name: "處理過程" })).toBe(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(within(markdown()).queryByRole("heading")).not.toBeInTheDocument();
  });

  it("places one collapsed analysis and reasoning panel after the answer and before sources", () => {
    renderMessage({
      ...base, role: "assistant", contractVersion: 4, content: "可以先依實際情境確認處理方向。",
      analysis: [{ stage: "sources", summary: "合成來源分析", facts: [], source_labels: ["合成資料"], limitations: [] }],
      reasoning: [{ text: "合成公開推理摘要", kind: "summary", stage: "answer" }],
      ragUsed: { status: true, sources: [{ type: "law", label: "合成資料" }] },
    }, true);
    const answer = screen.getByText("可以先依實際情境確認處理方向。");
    const toggle = screen.getByRole("button", { name: "分析摘要與依據" });
    const source = screen.getByRole("button", { name: "本次引用來源：法律條文" });
    expect(screen.getAllByRole("button", { name: "分析摘要與依據" })).toHaveLength(1);
    expect(answer.compareDocumentPosition(toggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(toggle.compareDocumentPosition(source) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("合成來源分析")).not.toBeVisible();
    expect(screen.getByText("合成公開推理摘要")).not.toBeVisible();
    fireEvent.click(toggle);
    expect(screen.getByText("合成來源分析")).toBeVisible();
    expect(screen.getByText("合成公開推理摘要")).toBeVisible();
    expect(answer).toBeVisible();
  });
});


const resourceActions: ConversationMessage["actionButtons"] = [
  { action: "tel", label: "撥打 113 保護專線", phone_number: "113" },
  { action: "url", label: "前往官方網站", url: "https://example.org/" },
];

describe("MessageItem resource action placement", () => {
  it("labels v3 sources as actual citations and dates as law-version metadata", () => {
    renderMessage({ ...base, role: "assistant", content: "依所引條文說明。", contractVersion: 3, ragUsed: { status: true, sources: [{ label: "測試法第1條", type: "law", article: "合成條文", effective_date: "2024-03-08", promulgated_date: "2023-08-16", checked_at: "2026-09-30", effective_date_scope: "law_version_not_article_specific", promulgated_date_scope: "law_latest_amendment_not_article_specific", effective_note: "此日期並非逐條施行資訊" }] } });
    fireEvent.click(screen.getByRole("button", { name: "本次引用來源：法律條文" }));
    expect(screen.getByText("法規版本施行日期：2024-03-08")).toBeVisible();
    expect(screen.getByText("法規版本公布日期：2023-08-16")).toBeVisible();
    expect(screen.getByText("此日期並非逐條施行資訊")).toBeVisible();
    expect(screen.queryByText(/law_version_not_article_specific/)).not.toBeInTheDocument();
  });
  it("keeps clickable resource actions directly below source badges and above expanded citations", () => {
    renderMessage({ ...base, role: "assistant", content: "可以使用以下求助資源。", actionButtons: resourceActions,
      ragUsed: { status: true, sources: [{ type: "remedy", label: "求助資源來源" }] },
    });
    const remedy = screen.getByRole("button", { name: /救濟管道/ });
    const actions = screen.getByRole("group", { name: "相關資源" });
    const phone = within(actions).getByRole("link", { name: "撥打 113 保護專線" });
    expect(phone).toBeVisible();
    expect(phone).toHaveAttribute("href", "tel:113");
    expect(remedy.compareDocumentPosition(actions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(remedy);
    const citation = screen.getByText("求助資源來源");
    expect(actions.compareDocumentPosition(citation) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(actions).not.toContainElement(citation);
    expect(phone).toBeVisible();
    fireEvent.click(remedy);
    expect(phone).toBeVisible();
  });

  it("also shows generic resource buttons without retrieval metadata, and hides unfinished actions", () => {
    const message: ConversationMessage = { ...base, role: "assistant", content: "這裡有協助管道。", actionButtons: resourceActions };
    const { rerender } = renderMessage(message);
    expect(screen.getByRole("link", { name: "前往官方網站（另開新分頁）" })).toHaveAttribute("href", "https://example.org/");
    rerender(<I18nProvider><MessageItem message={{ ...message, isStreaming: true }} /></I18nProvider>);
    expect(screen.queryByRole("group", { name: "相關資源" })).not.toBeInTheDocument();
    rerender(<I18nProvider><MessageItem message={{ ...message, isCancelled: true }} /></I18nProvider>);
    expect(screen.queryByRole("group", { name: "相關資源" })).not.toBeInTheDocument();
  });
});

it("repairs a historical bare URL using the exact cited destination and leaves the Chinese text outside the link", () => {
  const url = "https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=N0030014";
  const suffix = "請接著閱讀";
  renderMessage({
    ...base, role: "assistant", content: `可查看 ${url}${suffix}。`,
    ragUsed: { status: true, sources: [{ label: "已核對法源", type: "law", source_url: url }] },
  });
  expect(screen.getByRole("link", { name: url })).toHaveAttribute("href", url);
  expect(screen.getByText(suffix, { exact: false })).toBeVisible();
});

it("keeps an unverified historical law link as text even when it uses an official domain", () => {
  const url = "https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=N0030014";
  renderMessage({ ...base, role: "assistant", content: `可參考[法規資料](${url})。` });
  expect(screen.getByText("法規資料", { exact: false })).toBeVisible();
  expect(screen.queryByRole("link", { name: "法規資料" })).not.toBeInTheDocument();
});

it("shows developer-mode Gate confidence and threshold, including on a refusal", () => {
  renderMessage({
    ...base, role: "assistant", content: "抱歉，本服務無法協助規避或對抗法律。",
    debugGateReviews: [
      { stage: "pre", decision: "deny", reason_code: "legal_evasion", probability: 0.69, threshold: 0.5, duration_ms: 340 },
      { stage: "post", failure_type: "GateBelowThreshold", leaning: "out_of_scope", probability: 0.52, threshold: 0.7 },
    ],
  });
  expect(screen.getByText(/事前審查 · 拒絕（規避法律） · 信心 69% \/ 門檻 50% · 340 ms/)).toBeVisible();
  expect(screen.getByText(/事後審查 · 信心不足，視為拒絕（範圍外） · 信心 52% \/ 門檻 70%/)).toBeVisible();
});

it("shows no Gate block outside developer mode", () => {
  renderMessage({ ...base, role: "assistant", content: "回答" });
  expect(screen.queryByText(/內容審查（Gate）/)).not.toBeInTheDocument();
});

it("lists the skills applied to a finished reply in a collapsible chip", () => {
  renderMessage({ ...base, role: "assistant", content: "可以撥打 113。", skillsUsed: [{ id: "call_support", name: "電話求助" }] });
  const summary = screen.getByText("已套用技能");
  expect(summary).toBeVisible();
  fireEvent.click(summary);
  expect(screen.getByText("電話求助")).toBeVisible();
});

it("shows what the user typed in their own bubble, and the masked text when no display text is kept", () => {
  const masked: ConversationMessage = { ...base, content: "我是[姓名]，我剛剛被騷擾" };
  const { rerender } = renderMessage(masked);
  expect(screen.getByText("我是[姓名]，我剛剛被騷擾")).toBeVisible();
  rerender(<I18nProvider><MessageItem message={{ ...masked, displayContent: "我是王小明，我剛剛被騷擾" }} showReasoning={false} /></I18nProvider>);
  expect(screen.getByText("我是王小明，我剛剛被騷擾")).toBeVisible();
  expect(screen.queryByText("我是[姓名]，我剛剛被騷擾")).not.toBeInTheDocument();
});

it("shows a typed clarification answer as a quoted question with the answer below", () => {
  renderMessage({ ...base, content: "你與對方的關係？\n同事", replyContext: { answers: [{ question: "你與對方的關係？", answer: "同事" }], factsRevision: 1 } });
  expect(screen.getByLabelText("回覆內容")).toBeVisible();
  expect(screen.getByText("你與對方的關係？")).toBeVisible();
  expect(screen.getByText("同事")).toBeVisible();
});
