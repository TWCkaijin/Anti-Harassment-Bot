import { BASIC_CHECKS } from "../masking-lab/selfCheck";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  deleteScenarioSkill,
  getRuntimeConfig,
  getScenarioSkills,
  updateRuntimeConfig,
  updateScenarioSkill,
  runAdminChatTest,
  type RuntimeConfig,
  type ScenarioSkill,
} from "../services/api";
import AdminPanel from "./AdminPanel";
const session = { authenticated: true as const, csrf_token: "admin-token", expires_at: "2099-01-01T00:00:00Z", environment: "preview" };
import { DEFAULT_PIPELINE } from "@rag/shared/pipeline";
import { evaluateSplit, type CaseResult } from "../masking-lab/benchmark";

const masking = vi.hoisted(() => ({ load: vi.fn(), detect: vi.fn(), dispose: vi.fn() }));
vi.mock("../masking-lab/runtime", () => ({ BrowserMaskingRuntime: vi.fn(class { load = masking.load; detect = masking.detect; dispose = masking.dispose; }) }));
vi.mock("../masking-lab/benchmark", async () => ({ ...await vi.importActual("../masking-lab/benchmark"), evaluateSplit: vi.fn() }));

vi.mock("../services/api", async () => {
  const actual = await vi.importActual<typeof import("../services/api")>("../services/api");
  return {
    ...actual,
    getRuntimeConfig: vi.fn(),
    getScenarioSkills: vi.fn(),
    deleteScenarioSkill: vi.fn(),
    updateRuntimeConfig: vi.fn(),
    updateScenarioSkill: vi.fn(),
    runAdminChatTest: vi.fn(),
  };
});

const runtimeConfig: RuntimeConfig = {
  openrouter_model: "test/model",
  rag_retrieval_top_k: 3,
  rag_distance_threshold: null,
  enable_anonymization: true,
  temperature: 0.2,
  top_p: 1,
  max_tokens: 1200,
  reasoning_effort: "none",
  agent_prompt_sections: {},
  rag_collections: { law: "laws", judgment: "judgments", remedy: "remedies" },
  maintenance_message: "",
  enable_image_upload: true,
  development_mode: false,
  source: "firestore",
};

beforeEach(() => {
  masking.load.mockReset().mockResolvedValue({ elapsedMs: 5, fetchedBytes: 0 });
  masking.detect.mockReset().mockImplementation(async (source: string) => {
    const entities = BASIC_CHECKS.find(item => item.source === source)?.expected ?? [];
    return { entities, spans: entities.map(({ text, type }) => ({ start: source.indexOf(text), end: source.indexOf(text) + text.length, type })) };
  });
  masking.dispose.mockReset();
  vi.mocked(evaluateSplit).mockReset();
  window.localStorage.clear();
  vi.mocked(getRuntimeConfig).mockReset().mockResolvedValue(runtimeConfig);
  vi.mocked(getScenarioSkills).mockReset().mockResolvedValue({ skills: [] });
  vi.mocked(updateRuntimeConfig).mockReset();
  vi.mocked(updateScenarioSkill).mockReset().mockImplementation(async (_token, id, skill) => { const saved = { ...skill, id }; vi.mocked(getScenarioSkills).mockResolvedValue({ skills: [saved] }); return saved; });
  vi.mocked(deleteScenarioSkill).mockReset().mockResolvedValue();
  vi.mocked(runAdminChatTest).mockReset();
});

afterEach(() => vi.restoreAllMocks());

describe("AdminPanel Skills actions", () => {
  const skill: ScenarioSkill = {
    id: "resource_help",
    name: "資源與選擇",
    enabled: true,
    priority: 50,
    trigger_keywords: ["資源"],
    instruction: "依使用者需求提供合適的按鈕。",
    actions: [{ action: "tel", label: "撥打專線", phone_number: "113" }],
  };

  async function openSkills(initialSkill = skill) {
    vi.mocked(getScenarioSkills).mockResolvedValue({ skills: [initialSkill] });
    render(<AdminPanel session={session} onLogout={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /Skills 設定/ }));
    await screen.findByLabelText("情境指令", {}, { timeout: 5000 });
  }

  it("preserves phone actions and saves configured URL and option actions with Skill instructions", async () => {
    await openSkills();
    expect(screen.getByLabelText("電話號碼")).toHaveValue("113");
    fireEvent.change(screen.getByLabelText("情境指令"), { target: { value: "需要網站時提供連結；需要確認意願時顯示選項。" } });
    fireEvent.change(screen.getByLabelText("觸發詞（以逗號分隔）"), { target: { value: "資源, 選擇" } });
    fireEvent.change(screen.getByLabelText("新增按鈕類型"), { target: { value: "url" } });
    fireEvent.click(screen.getByRole("button", { name: "新增按鈕" }));
    const url = within(screen.getByRole("group", { name: "按鈕 2 · 開啟網頁" }));
    fireEvent.change(url.getByLabelText("按鈕文字"), { target: { value: "前往網站" } });
    fireEvent.change(url.getByLabelText("網頁網址"), { target: { value: "https://www.pthg.gov.tw/" } });

    fireEvent.change(screen.getByLabelText("新增按鈕類型"), { target: { value: "options" } });
    fireEvent.click(screen.getByRole("button", { name: "新增按鈕" }));
    const options = within(screen.getByRole("group", { name: "按鈕 3 · 選項按鈕" }));
    fireEvent.change(options.getByLabelText("按鈕文字"), { target: { value: "選擇需求" } });
    fireEvent.change(options.getByLabelText(/^選項 ID/), { target: { value: "support_choice" } });
    fireEvent.change(options.getByLabelText("問題標題"), { target: { value: "你希望得到哪種協助？" } });
    [
      { label: "了解流程", value: "我希望先了解處理流程。" },
      { label: "尋找資源", value: "請協助我尋找合適的支援資源。" },
    ].forEach((option, index) => {
      const fields = within(options.getByRole("group", { name: `選項 ${index + 1}` }));
      fireEvent.change(fields.getByLabelText("選項文字"), { target: { value: option.label } });
      fireEvent.change(fields.getByLabelText("送出的回覆內容"), { target: { value: option.value } });
    });
    fireEvent.click(screen.getByRole("button", { name: "儲存 Skill" }));

    await waitFor(() => expect(updateScenarioSkill).toHaveBeenCalledWith("admin-token", skill.id, {
      name: skill.name,
      enabled: true,
      priority: 50,
      trigger_keywords: ["資源", "選擇"],
      instruction: "需要網站時提供連結；需要確認意願時顯示選項。",
      actions: [
        skill.actions[0],
        { action: "url", label: "前往網站", url: "https://www.pthg.gov.tw/" },
        {
          action: "options",
          id: "support_choice",
          label: "選擇需求",
          title: "你希望得到哪種協助？",
          options: [
            { label: "了解流程", value: "我希望先了解處理流程。" },
            { label: "尋找資源", value: "請協助我尋找合適的支援資源。" },
          ],
        },
      ],
    }));
  }, 10000);

  it("loads existing URL and option actions for editing and supports removing actions", async () => {
    await openSkills({ ...skill, actions: [
      { action: "url", label: "網站", url: "https://example.org/old" },
      { action: "options", id: "choice_1", label: "選擇", title: "請選擇", options: [{ label: "甲", value: "選甲" }, { label: "乙", value: "選乙" }] },
    ] });
    fireEvent.change(screen.getByLabelText("網頁網址"), { target: { value: "https://example.org/new" } });
    const firstChoice = within(screen.getByRole("group", { name: "選項 1" }));
    fireEvent.change(firstChoice.getByLabelText("送出的回覆內容"), { target: { value: "新的回覆內容" } });
    fireEvent.click(screen.getByRole("button", { name: "儲存 Skill" }));
    await waitFor(() => expect(updateScenarioSkill).toHaveBeenCalledWith("admin-token", skill.id, expect.objectContaining({
      actions: [
        { action: "url", label: "網站", url: "https://example.org/new" },
        { action: "options", id: "choice_1", label: "選擇", title: "請選擇", options: [{ label: "甲", value: "新的回覆內容" }, { label: "乙", value: "選乙" }] },
      ],
    })));
    await screen.findByText("已儲存目前環境的 Skills");
    fireEvent.click(screen.getByRole("button", { name: "移除按鈕 1" }));
    expect(screen.queryByLabelText("網頁網址")).not.toBeInTheDocument();
    expect(screen.getByLabelText("問題標題")).toHaveValue("請選擇");
  });

  it("keeps a deleted built-in Skill visible as disabled when the server retains it", async () => {
    await openSkills();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.mocked(getScenarioSkills).mockResolvedValueOnce({ skills: [{ ...skill, enabled: false }] });
    fireEvent.click(screen.getByRole("button", { name: "刪除" }));
    expect(await screen.findByText("已停用內建 Skill，可重新啟用")).toBeInTheDocument();
    expect(deleteScenarioSkill).toHaveBeenCalledWith("admin-token", skill.id, undefined);
    expect(screen.getByLabelText("啟用此 Skill")).not.toBeChecked();
    expect(screen.getByLabelText("Skill ID")).toHaveValue(skill.id);
  });
});

describe("AdminPanel runtime config", () => {
  async function openSystemSettings() {
    render(<AdminPanel session={session} onLogout={vi.fn()} />);
    return screen.findByLabelText("維護訊息");
  }

  it("saves the thinking display setting independently from reasoning effort", async () => {
    vi.mocked(getRuntimeConfig).mockResolvedValue({ ...runtimeConfig, reasoning_effort: "high" });
    vi.mocked(updateRuntimeConfig).mockImplementation(async (_token, updates) => ({ ...runtimeConfig, ...updates, reasoning_effort: "high", pipeline: runtimeConfig.pipeline }));
    await openSystemSettings();
    const toggle = screen.getByRole("checkbox", { name: "顯示模型 Thinking 過程" });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));
    await waitFor(() => expect(updateRuntimeConfig).toHaveBeenCalledWith("admin-token", expect.objectContaining({ enable_reasoning_display: true, reasoning_effort: "high" })));
    await waitFor(() => expect(screen.getByRole("button", { name: "已同步" })).toBeDisabled());
    expect(screen.getByRole("checkbox", { name: "顯示模型 Thinking 過程" })).toBeChecked();
    fireEvent.click(screen.getByRole("checkbox", { name: "顯示模型 Thinking 過程" }));
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));
    await waitFor(() => expect(updateRuntimeConfig).toHaveBeenLastCalledWith("admin-token", expect.objectContaining({ enable_reasoning_display: false, reasoning_effort: "high" })));
  });

  it("saves separate Gate input and reply policies with model and timeout", async () => {
    vi.mocked(getRuntimeConfig).mockResolvedValue({
      ...runtimeConfig,
      gate_enabled: false,
      gate_model: "synthetic/gate-a",
      gate_prompt: "只接受相關求助。",
      gate_post_prompt: "只接受相關回覆。",
      gate_timeout_seconds: 10,
    });
    vi.mocked(updateRuntimeConfig).mockImplementation(async (_token, updates) => ({
      ...runtimeConfig, ...updates,
      pipeline: { ...DEFAULT_PIPELINE, ...runtimeConfig.pipeline, ...updates.pipeline },
    }));
    await openSystemSettings();
    fireEvent.click(screen.getByRole("checkbox", { name: "啟用聊天內容審查" }));
    expect(screen.getByText(/0\.50–1\.00，輸入與回覆審查共用/)).toHaveTextContent("目前的 Gate 模型不是 Jev，此門檻不會生效。");
    fireEvent.change(screen.getByRole("combobox", { name: "Gate 模型" }), { target: { value: "typesafe/jev-1.14-20261014" } });
    fireEvent.change(screen.getByLabelText("Gate 逾時（秒）"), { target: { value: "12" } });
    expect(screen.getByText(/0\.50–1\.00，輸入與回覆審查共用/)).not.toHaveTextContent("不會生效");
    fireEvent.change(screen.getByLabelText("Jev 判定門檻"), { target: { value: "0.85" } });
    fireEvent.click(screen.getByRole("button", { name: "編輯內容審查提示詞" }));
    expect(screen.getByLabelText("Gate 輸入審查提示詞（pre）")).toHaveValue("只接受相關求助。");
    expect(screen.getByLabelText("Gate 回覆審查提示詞（post）")).toHaveValue("只接受相關回覆。");
    expect(screen.queryByLabelText("Jev 判定門檻")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Gate 輸入審查提示詞（pre）"), { target: { value: "審查合成測試輸入。" } });
    fireEvent.change(screen.getByLabelText("Gate 回覆審查提示詞（post）"), { target: { value: "審查合成測試回覆。" } });
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));
    await waitFor(() => expect(updateRuntimeConfig).toHaveBeenCalledWith("admin-token", expect.objectContaining({
      gate_enabled: true,
      gate_model: "typesafe/jev-1.14-20261014",
      gate_jev_threshold: 0.85,
      gate_prompt: "審查合成測試輸入。",
      gate_post_prompt: "審查合成測試回覆。",
      gate_timeout_seconds: 12,
    })));
  });

  it("saves image settings and no longer offers the retired review switch", async () => {
    vi.mocked(updateRuntimeConfig).mockImplementation(async (_token, update) => ({ ...runtimeConfig, ...update, pipeline: runtimeConfig.pipeline }));
    render(<AdminPanel session={session} onLogout={vi.fn()} />);
    const images = await screen.findByRole("checkbox", { name: "預留圖片設定（目前停用）" });
    expect(screen.queryByRole("checkbox", { name: "送出前遮罩確認" })).not.toBeInTheDocument();
    fireEvent.click(images);
    expect(updateRuntimeConfig).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));
    await waitFor(() => expect(updateRuntimeConfig).toHaveBeenCalledTimes(1));
    expect(updateRuntimeConfig).toHaveBeenLastCalledWith("admin-token", expect.objectContaining({ enable_image_upload: false, enable_anonymization: true }));
    expect(vi.mocked(updateRuntimeConfig).mock.calls[0][1]).not.toHaveProperty("enable_client_privacy_review");
  });

  it("runs the real automatic preparation path in admin diagnostics even when the legacy manual review setting is enabled", async () => {
    vi.mocked(getRuntimeConfig).mockResolvedValue({ ...runtimeConfig, enable_client_privacy_review: true });
    vi.mocked(runAdminChatTest).mockResolvedValue({ response: { contract_version: 4, context_revision: 0, reply: "合成診斷回覆", session_id: "test", anonymized: true, rag_used: { status: false, sources: [] }, interaction_mode: "answer", clarifying_questions: [], suggested_replies: [], action_buttons: [] }, diagnostics: {} });
    await openSystemSettings();
    fireEvent.click(screen.getByRole("button", { name: /本次診斷測試/ }));
    fireEvent.change(await screen.findByRole("textbox", { name: "測試訊息" }, { timeout: 5000 }), { target: { value: "synthetic@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: "傳送訊息" }));
    expect(await within(screen.getByLabelText("診斷對話訊息")).findByText("合成診斷回覆")).toBeVisible();
    expect(screen.queryByRole("dialog", { name: "確認即將送出的內容" })).not.toBeInTheDocument();
    expect(runAdminChatTest).toHaveBeenCalledWith("admin-token", expect.objectContaining({ message: "[電子郵件]" }), expect.objectContaining({ enable_anonymization: true }), expect.any(AbortSignal));
    expect(updateRuntimeConfig).not.toHaveBeenCalled();
  });

  it("loads and saves persistent pipeline settings only when the administrator saves", async () => {
    vi.mocked(updateRuntimeConfig).mockResolvedValueOnce(runtimeConfig);
    await openSystemSettings();
    expect(screen.getByRole("checkbox", { name: "精簡對話歷史" })).toBeChecked();
    fireEvent.click(screen.getByRole("checkbox", { name: "精簡對話歷史" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "遮罩檢索查詢" }));
    fireEvent.change(screen.getByLabelText("內容處理方式"), { target: { value: "annotate" } });
    expect(updateRuntimeConfig).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));
    await waitFor(() => expect(updateRuntimeConfig).toHaveBeenCalledWith("admin-token", expect.objectContaining({ pipeline: expect.objectContaining({ trim_history: false, mask_retrieval_query: false, content_policy: "annotate", enable_rag: true, history_max_messages: 40 }) })));
  });

  it("runs temporary overrides without saving config or storing test messages", async () => {
    vi.mocked(runAdminChatTest).mockResolvedValue({ response: { contract_version: 4, context_revision: 0, reply: "合成診斷回覆", session_id: "test", anonymized: true, rag_used: { status: false, sources: [] }, interaction_mode: "answer", clarifying_questions: [], suggested_replies: [], action_buttons: [] }, diagnostics: { history: { removed_messages: 2 }, pii: { message: { changed_values: 1 } } } });
    await openSystemSettings();

    fireEvent.click(screen.getByRole("button", { name: /本次診斷測試/ }));
    expect(screen.queryByRole("button", { name: "儲存變更" })).not.toBeInTheDocument();
    fireEvent.change(await screen.findByRole("textbox", { name: "測試訊息" }), { target: { value: "synthetic-private-message" } });
    fireEvent.click(screen.getByText("處理流程", { selector: "summary" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "精簡對話歷史" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "後端 PII 遮罩（第二層）" }));
    fireEvent.click(screen.getByRole("button", { name: "傳送訊息" }));
    expect(runAdminChatTest).not.toHaveBeenCalled();
    expect(await within(screen.getByLabelText("診斷對話訊息")).findByText("合成診斷回覆")).toBeVisible();
    expect(runAdminChatTest).toHaveBeenCalledWith("admin-token", expect.objectContaining({ message: "synthetic-private-message", history: [], use_rag: true, contract_version: 4, case_context: { schema_version: 3, revision: 0, facts: {}, summary: "", summary_origin: "model" } }), expect.objectContaining({ enable_anonymization: false, pipeline: expect.objectContaining({ trim_history: false }) }), expect.any(AbortSignal));
    expect(updateRuntimeConfig).not.toHaveBeenCalled();
    expect(JSON.stringify(localStorage)).not.toContain("synthetic-private-message");
    fireEvent.click(screen.getByRole("button", { name: /系統設定/ }));
    expect(screen.getByRole("checkbox", { name: "精簡對話歷史" })).toBeChecked();
  });

  it("rejects oversized diagnostic messages before any test request", async () => {
    await openSystemSettings();
    fireEvent.click(screen.getByRole("button", { name: /本次診斷測試/ }));
    fireEvent.change(await screen.findByRole("textbox", { name: "測試訊息" }), { target: { value: "字".repeat(2001) } });
    expect(screen.getByRole("button", { name: "傳送訊息" })).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent("訊息不可超過");
    expect(runAdminChatTest).not.toHaveBeenCalled();
    expect(updateRuntimeConfig).not.toHaveBeenCalled();
  });

  it("completes diagnostics in the background and retains the reply and temporary settings on return", async () => {
    let complete!: (result: Awaited<ReturnType<typeof runAdminChatTest>>) => void;
    vi.mocked(runAdminChatTest).mockReturnValue(new Promise(resolve => { complete = resolve; }));
    await openSystemSettings();

    fireEvent.click(screen.getByRole("button", { name: /本次診斷測試/ }));
    fireEvent.change(await screen.findByRole("textbox", { name: "測試訊息" }), { target: { value: "合成情境" } });
    fireEvent.change(screen.getByLabelText("本次模型"), { target: { value: "synthetic/temporary" } });
    fireEvent.click(screen.getByRole("button", { name: "傳送訊息" }));
    await waitFor(() => expect(runAdminChatTest).toHaveBeenCalled());
    const signal = vi.mocked(runAdminChatTest).mock.calls[0][3];
    expect(signal?.aborted).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: /系統設定/ }));
    expect(signal?.aborted).toBe(false);
    await act(async () => complete({ response: { contract_version: 4, context_revision: 0, reply: "背景完成回覆", session_id: "test", anonymized: true, rag_used: { status: false, sources: [] }, interaction_mode: "answer", clarifying_questions: [], suggested_replies: [], action_buttons: [] }, diagnostics: {} }));
    fireEvent.click(screen.getByRole("button", { name: /本次診斷測試/ }));
    expect(within(screen.getByLabelText("診斷對話訊息")).getByText("背景完成回覆")).toBeVisible();
    expect(screen.getByLabelText("本次模型")).toHaveValue("synthetic/temporary");
    expect(runAdminChatTest).toHaveBeenCalledOnce();
    expect(updateRuntimeConfig).not.toHaveBeenCalled();
  });

  it("keeps masking evaluation running across navigation and still stops when explicitly cancelled", async () => {
    let signal!: AbortSignal;
    let onCase!: (result: CaseResult) => void;
    let complete!: () => void;
    vi.mocked(evaluateSplit).mockImplementation(async (_runtime, _split, abort, callback) => {
      signal = abort; onCase = callback;
      await new Promise<void>(resolve => { complete = resolve; });
      return [];
    });
    await openSystemSettings();
    fireEvent.click(screen.getByRole("button", { name: /本機遮罩驗證/ }));
    fireEvent.click(await screen.findByRole("button", { name: "載入 Tiny NER" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "執行開發集 80 則" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "執行開發集 80 則" }));
    fireEvent.click(screen.getByRole("button", { name: /本次診斷測試/ }));
    expect(signal.aborted).toBe(false);
    expect(masking.dispose).not.toHaveBeenCalled();
    act(() => onCase({ id: "background-1", split: "development", category: "synthetic", characters: 4, source: "合成文字", expected: [], detected: [], masked: "合成文字", missing: [], unexpected: [], elapsedMs: 1, error: null }));
    expect(window.maskingValidationReport?.cases).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: /本機遮罩驗證/ }));
    fireEvent.click(screen.getByText("案例結果"));
    expect(screen.getByText(/background-1 ·/)).toBeVisible();
    expect(screen.getByRole("button", { name: "停止" })).toBeEnabled();
    expect(masking.load).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "停止" }));
    expect(signal.aborted).toBe(true);
    expect(masking.dispose).toHaveBeenCalledOnce();
    await act(async () => complete());
  });

  it("shows the active maintenance message and resumes only after saving the cleared field", async () => {
    vi.mocked(getRuntimeConfig).mockResolvedValueOnce({
      ...runtimeConfig,
      maintenance_message: "TESTING 1 from Kai",
    });
    vi.mocked(updateRuntimeConfig).mockResolvedValueOnce(runtimeConfig);
    const message = await openSystemSettings();

    expect(message).toHaveValue("TESTING 1 from Kai");
    expect(screen.getByText("目前服務已暫停（維護模式）")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "清空維護訊息" }));
    expect(message).toHaveValue("");
    expect(updateRuntimeConfig).not.toHaveBeenCalled();
    expect(screen.getByText("目前服務已暫停（維護模式）")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));

    await waitFor(() => expect(updateRuntimeConfig).toHaveBeenCalledWith("admin-token", expect.objectContaining({
      maintenance_message: "",
      openrouter_model: runtimeConfig.openrouter_model,
      temperature: runtimeConfig.temperature,
      top_p: runtimeConfig.top_p,
      max_tokens: runtimeConfig.max_tokens,
      reasoning_effort: runtimeConfig.reasoning_effort,
      rag_retrieval_top_k: runtimeConfig.rag_retrieval_top_k,
      rag_distance_threshold: runtimeConfig.rag_distance_threshold,
      rag_collections: runtimeConfig.rag_collections,
      enable_anonymization: runtimeConfig.enable_anonymization,
      enable_image_upload: runtimeConfig.enable_image_upload,
      development_mode: runtimeConfig.development_mode,
    })));
    expect(await screen.findByText("目前維護模式已關閉")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "已同步" })).toBeDisabled();
  });

  it("allows an administrator to intentionally save a maintenance message", async () => {
    const maintenanceMessage = "系統維護中，請稍後再試。";
    vi.mocked(updateRuntimeConfig).mockResolvedValueOnce({ ...runtimeConfig, maintenance_message: maintenanceMessage });
    const message = await openSystemSettings();
    expect(screen.getByRole("button", { name: "清空維護訊息" })).toBeDisabled();
    fireEvent.change(message, { target: { value: maintenanceMessage } });
    expect(screen.getByText("目前維護模式已關閉")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));

    await waitFor(() => expect(updateRuntimeConfig).toHaveBeenCalledWith("admin-token", expect.objectContaining({
      maintenance_message: maintenanceMessage,
    })));
    expect(await screen.findByText("目前服務已暫停（維護模式）")).toBeInTheDocument();
  });

  it("retains the pending cleared message and active status when saving fails", async () => {
    vi.mocked(getRuntimeConfig).mockResolvedValueOnce({ ...runtimeConfig, maintenance_message: "TESTING 1 from Kai" });
    vi.mocked(updateRuntimeConfig).mockRejectedValueOnce(new ApiError(500, "儲存失敗", "設定暫時無法儲存"));
    const message = await openSystemSettings();
    fireEvent.click(screen.getByRole("button", { name: "清空維護訊息" }));
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));

    expect(await screen.findByText("設定暫時無法儲存")).toBeInTheDocument();
    expect(message).toHaveValue("");
    expect(screen.getByText("目前服務已暫停（維護模式）")).toBeInTheDocument();
    expect(screen.queryByText("目前維護模式已關閉")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "儲存變更" })).toBeEnabled();
  });

  it("shows a normalized validation detail when saving fails", async () => {
    vi.mocked(updateRuntimeConfig).mockRejectedValueOnce(
      new ApiError(
        422,
        "API 請求失敗 (422)",
        "body.rag_distance_threshold: Must be between 0 and 2",
      ),
    );
    render(<AdminPanel session={session} onLogout={vi.fn()} />);

    await waitFor(() => expect(getRuntimeConfig).toHaveBeenCalledWith("admin-token"));
    fireEvent.change(await screen.findByLabelText("OpenRouter Model"), {
      target: { value: "test/next-model" },
    });
    fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));

    expect(await screen.findByText(
      "body.rag_distance_threshold: Must be between 0 and 2",
    )).toBeInTheDocument();
  });
});

it("groups models and workflow controls and preserves custom mask scope when toggling its master", async () => {
  vi.mocked(getRuntimeConfig).mockResolvedValue({ ...runtimeConfig, pipeline: { ...DEFAULT_PIPELINE, mask_retrieval_query: false } });
  vi.mocked(updateRuntimeConfig).mockResolvedValue(runtimeConfig);
  render(<AdminPanel session={session} onLogout={vi.fn()} />);
  const models = await screen.findByRole("region", { name: "模型設定" });
  expect(within(models).getByLabelText("OpenRouter Model")).toBeVisible();
  expect(within(models).getByLabelText("Provider 排序")).toBeVisible();
  expect(within(models).queryByRole("checkbox")).not.toBeInTheDocument();
  // Each category is its own bounded section, reachable from the jump bar.
  expect(within(screen.getByRole("navigation", { name: "設定分類" })).getAllByRole("link").map(link => link.textContent)).toEqual(["模型", "檢索與重排", "內容審查", "隱私遮罩", "處理流程", "開發者", "維護模式"]);
  const retrieval = screen.getByRole("region", { name: "檢索與重排" });
  expect(within(retrieval).getByLabelText("Rerank 模型")).toBeVisible();
  expect(within(retrieval).getByRole("checkbox", { name: "啟用 Reranking" })).toBeVisible();
  expect(within(screen.getByRole("region", { name: "隱私遮罩" })).getByRole("checkbox", { name: "後端 PII 遮罩（第二層）" })).toBeVisible();
  expect(within(screen.getByRole("region", { name: "處理流程" })).getByRole("checkbox", { name: "精簡對話歷史" })).toBeVisible();
  expect(screen.getAllByRole("checkbox", { name: "啟用 Reranking" })).toHaveLength(1);
  expect(within(screen.getByRole("group", { name: "驗證及測試" })).getAllByRole("button").map(button => button.textContent)).toEqual([expect.stringContaining("本次診斷測試"), expect.stringContaining("批次預測"), expect.stringContaining("本機遮罩驗證"), expect.stringContaining("Rerank 測試")]);
  expect(within(screen.getByRole("navigation", { name: "管理功能" })).getAllByRole("button").map(button => button.textContent)).toEqual([expect.stringContaining("系統設定"), expect.stringContaining("Prompt 設定"), expect.stringContaining("Skills 設定"), expect.stringContaining("政府官方資料"), expect.stringContaining("本次診斷測試"), expect.stringContaining("批次預測"), expect.stringContaining("本機遮罩驗證"), expect.stringContaining("Rerank 測試"), expect.stringContaining("檢索資料庫")]);
  fireEvent.click(screen.getByText("進階遮罩範圍（自訂範圍）"));
  const queryMask = screen.getByLabelText("遮罩檢索查詢");
  expect(queryMask).not.toBeChecked();
  fireEvent.click(screen.getByRole("checkbox", { name: "後端 PII 遮罩（第二層）" }));
  expect(queryMask).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox", { name: "後端 PII 遮罩（第二層）" }));
  expect(queryMask).not.toBeDisabled(); expect(queryMask).not.toBeChecked();
  fireEvent.click(screen.getByRole("checkbox", { name: "啟用 Reranking" }));
  fireEvent.click(screen.getByRole("button", { name: "儲存變更" }));
  await waitFor(() => expect(updateRuntimeConfig).toHaveBeenCalledWith("admin-token", expect.objectContaining({ rag_rerank_enabled: true, enable_anonymization: true, pipeline: expect.objectContaining({ mask_retrieval_query: false }) })));
});

it("keeps dev prompts when Skills loading fails and blocks Skills mutations", async () => {
  vi.mocked(getRuntimeConfig).mockResolvedValue({ ...runtimeConfig, agent_prompt_sections: { core_mission: "DEV prompt fixture" } });
  vi.mocked(getScenarioSkills).mockRejectedValue(new ApiError(503, "Skills unavailable"));
  render(<AdminPanel session={session} onLogout={vi.fn()} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Skills 載入失敗");
  fireEvent.click(screen.getByRole("button", { name: /Prompt 設定/ }));
  expect(screen.getByDisplayValue("DEV prompt fixture")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /Skills 設定/ }));
  expect(screen.getByRole("button", { name: "建立範例" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "儲存 Skill" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: "新增 Skill" })).not.toBeInTheDocument();
});

it("keeps Skills when runtime loading fails and recovers dev settings on reload", async () => {
  vi.mocked(getRuntimeConfig).mockRejectedValueOnce(new ApiError(503, "Runtime unavailable"));
  vi.mocked(getScenarioSkills).mockResolvedValue({ skills: [{
    id: "dev_skill", name: "DEV skill fixture", enabled: true, priority: 1,
    trigger_keywords: [], instruction: "DEV instruction", actions: [],
  }] });
  render(<AdminPanel session={session} onLogout={vi.fn()} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Runtime／Prompt 載入失敗");
  expect(screen.queryByLabelText("OpenRouter Model")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "補齊設定" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "重置設定" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: /Skills 設定/ }));
  expect(screen.getByLabelText("情境指令")).toHaveValue("DEV instruction");
  fireEvent.click(screen.getByRole("button", { name: "重新載入設定" }));
  await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: /系統設定/ }));
  expect(await screen.findByLabelText("OpenRouter Model")).toHaveValue("test/model");
  expect(updateRuntimeConfig).not.toHaveBeenCalled();
});

it("retains a loaded runtime draft when reloading that section fails", async () => {
  render(<AdminPanel session={session} onLogout={vi.fn()} />);
  const model = await screen.findByLabelText("OpenRouter Model");
  fireEvent.change(model, { target: { value: "unsaved/draft" } });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  vi.mocked(getRuntimeConfig).mockRejectedValueOnce(new ApiError(503, "Runtime unavailable"));
  fireEvent.click(screen.getByRole("button", { name: "重新載入設定" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Runtime／Prompt 載入失敗");
  expect(screen.getByLabelText("OpenRouter Model")).toHaveValue("unsaved/draft");
  expect(updateRuntimeConfig).not.toHaveBeenCalled();
});
