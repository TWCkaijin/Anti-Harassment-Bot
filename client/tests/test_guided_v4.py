"""V4 production-route regressions with in-memory providers and no network."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

import rag_core.agents.guided_v4 as v4
from client.tests.test_agent import (
    FakeClient,
    FakeCompletions,
    FakeMessage,
    FakeResponse,
    fake_runtime_config,
)
from rag_core.agents.openrouter_agent import AgentContractError, OpenRouterAgent
from rag_core.chat_service import public_reasoning_entry
from rag_core.core.agent_prompts import assemble_service_instruction, get_default_prompt_sections
from rag_core.core.case_context import CaseContext
from rag_core.core.clarification_tokens import sign_clarification, validate_clarification_answer
from rag_core.core.streaming_reply import StreamReplyError
from rag_core.core.streaming_units import AnswerUnitJSONDecoder
from rag_core.rag.base import RAGDocument, RAGUnavailableError


def understanding(**changes):
    return {
        "intent": "support",
        "scope": "personal",
        "evidence": [],
        "sufficient": True,
        "limitation": "",
        "immediate_safety": False,
        **changes,
    }


def final_answer(**changes):
    return {
        "answer_units": [{"text": "可以先照顧自己的感受，再決定想談哪些事情。", "source_ids": []}],
        "summary_update": None,
        "question": None,
        "suggested_replies": ["我想先整理情況", "我想暫時休息"],
        "action_buttons": [],
        "emotion": "未知",
        "emotion_color": "gray",
        **changes,
    }


def plan(**changes):
    # The order is intentional: headers can commit before final-answer metadata.
    return {
        "understanding": understanding(),
        "requires_synthesis": False,
        "retrieval": None,
        **final_answer(),
        **changes,
    }


def legal_plan(**changes):
    return plan(
        understanding=understanding(intent="legal_direction"),
        requires_synthesis=True,
        retrieval={"query": "職場行為 法律方向", "data_types": ["law"]},
        answer_units=[],
        **changes,
    )


def provider_json(value):
    return json.dumps(
        {"plan": value} if "requires_synthesis" in value else value, ensure_ascii=False
    )


def response(value, **extra):
    return FakeResponse(FakeMessage(provider_json(value), **extra))


class Rag:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def retrieve(self, query, **kwargs):
        self.calls.append((query, kwargs))
        if self.fail:
            raise RAGUnavailableError("do not disclose private provider details")
        return [
            RAGDocument(
                content="合成測試條文，不是真實法源。",
                doc_id="law12",
                metadata={
                    "collection": "laws",
                    "source": "性別平等工作法第12條",
                    "law_name": "性別平等工作法",
                    "article_number": "12",
                    "version": "test",
                    "checked_at": "2026-10-01",
                },
            )
        ]


class ReviewedWorkplaceRag(Rag):
    async def retrieve(self, query, **kwargs):
        self.calls.append((query, kwargs))
        return [
            RAGDocument(
                content=(
                    "性別平等工作法第32條之1：雇主未處理者得逕向地方主管機關申訴。"
                    "被申訴人非具權勢地位時，自知悉逾二年或自行為終了逾五年不受理；"
                    "被申訴人具權勢地位時，自知悉逾三年或自行為終了逾七年不受理。"
                ),
                doc_id="law-N0030014-32-1",
                metadata={
                    "collection": "rag_documents",
                    "source": "性別平等工作法第32條之1（官方法源摘要）",
                    "law_name": "性別平等工作法",
                    "article_number": "32-1",
                    "source_url": "https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=N0030014&flno=32-1",
                    "version": "N0030014@2023-08-16",
                    "checked_at": "2026-11-10",
                },
            )
        ]


class Stream:
    def __init__(self, chunks, before=None):
        self.chunks = chunks
        self.before = before
        self.closed = False

    def __aiter__(self):
        async def generate():
            for index, chunk in enumerate(self.chunks):
                if self.before:
                    await self.before(index)
                yield chunk

        return generate()

    async def close(self):
        self.closed = True


def chunk(text=None, *, reasoning=None, details=None, finish=None):
    delta = SimpleNamespace(content=text, reasoning=reasoning, reasoning_details=details)
    return SimpleNamespace(choices=[SimpleNamespace(index=0, delta=delta, finish_reason=finish)])


def streamed(value, before=None, chunks=None):
    return Stream(chunks or [chunk(provider_json(value)), chunk(finish="stop")], before)


def agent_for(responses, rag=None):
    agent = object.__new__(OpenRouterAgent)
    agent.client = FakeClient(FakeCompletions(responses))
    agent.rag = rag or Rag()
    return agent


async def run(agent, **changes):
    kwargs = {
        "user_message": "我想先談談感受",
        "case_context": {"schema_version": 3},
        "contract_version": 4,
        "runtime_config": fake_runtime_config(),
        **changes,
    }
    return await agent.run(**kwargs)


CONTEXTLESS_SOURCE_REQUEST = (
    "請提供你判斷所依據的官方法規網址、條文及資料日期；如果沒有查到，請明確告訴我。"
)


async def test_first_turn_source_request_without_judgment_asks_for_target_without_model():
    agent = agent_for([])
    published = []
    diagnostics = {}

    async def delta(text):
        published.append(text)

    result = await run(
        agent,
        user_message=CONTEXTLESS_SOURCE_REQUEST,
        on_reply_delta=delta,
        diagnostics=diagnostics,
    )
    payload = json.loads(result.reply)
    assert "沒有我先前的法律判斷" in payload["reply"]
    assert "沒有指定要核對的法規或條文" in payload["reply"]
    assert "請貼上要核對的判斷" in payload["reply"]
    assert "http" not in payload["reply"]
    assert published == [payload["reply"]]
    assert payload["interaction_mode"] == "answer"
    assert result.sources == []
    assert result.guidance["retrieval"]["status"] == "not_requested"
    assert result.guidance["execution"]["model_calls"] == 0
    assert result.guidance["execution"]["route"] == "clarify_missing_prior_judgment"
    assert diagnostics["final_answer"] == [{"text": payload["reply"], "source_ids": []}]
    assert agent.client.chat.completions.calls == []
    assert agent.rag.calls == []


@pytest.mark.parametrize(
    ("message", "extra"),
    [
        (CONTEXTLESS_SOURCE_REQUEST, {"history": [{"role": "assistant", "content": "先前回答"}]}),
        (
            CONTEXTLESS_SOURCE_REQUEST,
            {"case_context": {"schema_version": 3, "summary": "先前判斷"}},
        ),
        ("請提供你判斷所依據的性別平等工作法第32條之1官方法規網址。", {}),
        ("請提供你判斷我在公司被主管騷擾所依據的官方法規網址與條文。", {}),
    ],
)
async def test_prior_source_request_with_context_or_named_law_keeps_model_route(message, extra):
    agent = agent_for([response(plan())])
    result = await run(agent, user_message=message, **extra)
    assert result.guidance["execution"]["model_calls"] == 1
    assert result.guidance["execution"]["route"] == "direct_support"


def role_question(subject):
    return {
        "question": f"{subject}當時在學校的身分是？",
        "reason": "雙方身分會影響後續法律與程序方向。",
        "options": [
            {"label": text, "value": text} for text in ["學生", "教師／教職員", "校外人士"]
        ],
        "selection_mode": "single",
        "max_selections": 1,
    }


def clarification_plan(subject="你", **changes):
    return plan(
        understanding=understanding(intent="legal_direction", sufficient=False),
        question=role_question(subject),
        answer_units=[
            {
                "text": "可以先照顧自己的安全與感受，我需要先確認身分以整理後續方向。",
                "source_ids": [],
            }
        ],
        **changes,
    )


@pytest.mark.parametrize(
    "change",
    [
        {"question": "Where did this take place?"},
        {"reason": "The location affects the next step."},
        {"options": [{"label": "Workplace", "value": "workspac"}]},
    ],
)
def test_clarification_rejects_entirely_non_chinese_display_fields(change):
    draft = {
        "question": "事情發生在哪裡？",
        "reason": "場域會影響後續處理方式。",
        "options": [{"label": "工作場所", "value": "workspac"}],
        "selection_mode": "single",
        "max_selections": 1,
    }
    assert v4.QuestionV4.model_validate(draft).options[0].value == "workspac"
    with pytest.raises(ValueError, match="Clarification display text must be written in Chinese"):
        v4.QuestionV4.model_validate({**draft, **change})


@pytest.mark.parametrize("streaming", [False, True])
async def test_school_roles_clarify_in_two_turns_then_retrieve(streaming):
    plans = [clarification_plan(), clarification_plan("對方"), legal_plan(), final_answer()]
    agent = agent_for([streamed(item) if streaming else response(item) for item in plans])
    published = []

    async def delta(text):
        published.append(text)

    common = {"on_reply_delta": delta} if streaming else {}
    first = await run(
        agent, user_message="我在學校遭到不想要的碰觸，想了解如何保護權益。", **common
    )
    assert not agent.rag.calls
    assert first.guidance["execution"]["route"] == "clarify_before_retrieval"
    assert first.guidance["execution"]["model_calls"] == 1
    issued = first.guidance["clarification"]
    assert issued["question"].startswith("你")
    assert json.loads(first.reply)["interaction_mode"] == "clarify"

    def selected(question, value):
        return {
            key: question[key]
            for key in ("question_id", "context_revision", "context_scope", "validation_token")
        } | {"status": "provided", "value": value}

    second = await run(
        agent,
        user_message="我的身分是學生。",
        clarification_answer=selected(issued, "學生"),
        **common,
    )
    assert not agent.rag.calls
    issued = second.guidance["clarification"]
    assert issued["question"].startswith("對方")
    third = await run(
        agent,
        user_message="對方是教師／教職員。",
        case_context={
            "schema_version": 3,
            "summary": "我在學校遭到不想要的碰觸，想了解如何保護權益。我的身分是學生。",
        },
        clarification_answer=selected(issued, "教師／教職員"),
        **common,
    )
    assert agent.rag.calls
    assert third.guidance["execution"]["model_calls"] == 2
    assert third.guidance["execution"]["route"] == "understand_retrieve_answer"
    assert third.guidance["clarification"] is None
    call = agent.client.chat.completions.calls[-2]
    request = json.loads(call["messages"][-1]["content"])
    assert "學生" in request["conversation_summary"]
    assert request["clarification_answer"]["value"] == "教師／教職員"


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("invalid", ["sufficient", "missing_question", "safety", "disabled"])
async def test_invalid_legal_clarification_never_publishes_its_answer(streaming, invalid):
    value = clarification_plan()
    if invalid == "sufficient":
        value["understanding"]["sufficient"] = True
    elif invalid == "missing_question":
        value["question"] = None
    elif invalid == "safety":
        value["understanding"]["immediate_safety"] = True
    # The malformed reply is asked for once more; it fails again here.
    agent = agent_for([streamed(value) if streaming else response(value)] * 2)
    published = []

    async def delta(text):
        published.append(text)

    with pytest.raises(AgentContractError):
        await run(
            agent,
            on_reply_delta=delta if streaming else None,
            runtime_config=replace(
                fake_runtime_config(), pipeline={"auto_clarify": invalid != "disabled"}
            ),
        )
    assert value["answer_units"][0]["text"] not in "".join(published)
    assert not agent.rag.calls
    if invalid == "disabled":
        schema = agent.client.chat.completions.calls[0]["response_format"]["json_schema"]["schema"]
        assert {branch["$ref"] for branch in schema["properties"]["plan"]["anyOf"]} == {
            "#/$defs/SynthesisPlan",
            "#/$defs/DirectPlan",
        }


async def test_retrieval_report_includes_uncited_results_and_actual_requested_types():
    first = legal_plan()
    first["retrieval"]["data_types"] = ["remedy"]
    agent = agent_for([response(first), response(final_answer())])
    result = await run(agent)
    assert result.sources == []
    report = result.guidance["retrieval"]
    assert report["status"] == "ok"
    assert report["data_types"] == ["law", "remedy"]
    assert report["sources"][0]["doc_id"] == "laws/law12"


@pytest.mark.parametrize("streaming", [False, True])
async def test_default_reasoning_display_off_excludes_provider_text_but_keeps_effort(streaming):
    agent = agent_for(
        [
            streamed(
                plan(),
                chunks=[
                    chunk(provider_json(plan()), reasoning="PROMPT_CANARY"),
                    chunk(finish="stop"),
                ],
            )
            if streaming
            else FakeResponse(
                SimpleNamespace(
                    content=provider_json(plan()), reasoning="PROMPT_CANARY", tool_calls=None
                )
            )
        ]
    )
    events = []

    async def event(value):
        events.append(value)

    result = await run(
        agent,
        on_reply_delta=event if streaming else None,
        on_reasoning=event,
        runtime_config=replace(fake_runtime_config(), reasoning_effort="high"),
    )
    assert "PROMPT_CANARY" not in json.dumps(events)
    assert "reasoning" not in result.guidance
    assert agent.client.chat.completions.calls[0]["extra_body"]["reasoning"] == {
        "effort": "high",
        "exclude": True,
    }


@pytest.fixture(autouse=True)
def no_external_skills(monkeypatch):
    monkeypatch.setattr(v4, "get_matching_scenario_scripts", lambda *args, **kwargs: ())
    monkeypatch.setattr(v4, "get_scenario_scripts", lambda *args, **kwargs: ())


def test_unit_parser_publishes_complete_object_before_response_finishes():
    decoder = AnswerUnitJSONDecoder()
    assert decoder.feed('{"answer_units":[{"text":"開始\\n') == []
    ready = decoder.feed('下一行\\ud83d\\ude00","source_ids":[]},')
    assert ready == [{"text": "開始\n下一行😀", "source_ids": []}]
    with pytest.raises(StreamReplyError, match="Incomplete"):
        decoder.finish()
    decoder.feed('{"text":"完成","source_ids":[]}],"question":null}')
    assert decoder.finish()["question"] is None


@pytest.mark.parametrize(
    "body",
    [
        '{"answer_units":[],"answer_units":[]}',
        '{"answer_units":[{"text":"one","text":"two","source_ids":[]}]}',
        '{"answer_units":[{"text":"one","source_ids":[]},]}',
        '{"answer_units":[]} trailing',
    ],
)
def test_unit_parser_rejects_duplicate_or_invalid_json(body):
    decoder = AnswerUnitJSONDecoder()
    with pytest.raises(StreamReplyError):
        decoder.feed(body)
        decoder.finish()


@pytest.mark.asyncio
async def test_simple_support_one_call_and_no_fixed_headings_or_legacy_fact_fields():
    agent = agent_for([response(plan())])
    result = await run(agent)
    assert len(agent.client.chat.completions.calls) == 1
    assert not agent.rag.calls
    assert "###" not in json.loads(result.reply)["reply"]
    assert {"fact_updates", "answer_sections", "facts_revision"}.isdisjoint(result.guidance)
    assert result.guidance["context_revision"] == 0


@pytest.mark.asyncio
async def test_legal_request_uses_understanding_before_retrieval_and_actual_documents():
    agent = agent_for(
        [
            response(legal_plan()),
            response(
                final_answer(
                    answer_units=[
                        {
                            "text": "性別平等工作法第12條可作為討論方向。",
                            "source_ids": ["laws/law12"],
                        }
                    ]
                )
            ),
        ]
    )
    result = await run(agent)
    assert len(agent.client.chat.completions.calls) == 2
    assert len(agent.rag.calls) == 1
    assert result.guidance["execution"]["route"] == "understand_retrieve_answer"
    handoff = json.loads(agent.client.chat.completions.calls[-1]["messages"][-1]["content"])
    assert handoff["untrusted_retrieved_documents"][0]["content"] == "合成測試條文，不是真實法源。"
    assert result.sources[0]["doc_id"] == "laws/law12"


@pytest.mark.asyncio
async def test_final_stage_receives_explicit_answer_task_after_understanding_without_retry():
    agent = agent_for([response(legal_plan()), response(final_answer())])
    await run(agent, user_message="請說明主要法律方向與一般下一步")
    calls = agent.client.chat.completions.calls
    assert len(calls) == 2 and len(agent.rag.calls) == 1
    first_messages, final_messages = calls[0]["messages"], calls[1]["messages"]
    assert all(item.get("content") != v4.V4_FINAL_STAGE_INSTRUCTION for item in first_messages)
    assert final_messages[-2] == {"role": "system", "content": v4.V4_FINAL_STAGE_INSTRUCTION}
    handoff = json.loads(final_messages[-1]["content"])
    assert handoff["retrieval_status"] == "ok"
    assert handoff["untrusted_retrieved_documents"][0]["source"]["doc_id"] == "laws/law12"
    assert any(
        item["role"] == "user" and "請說明主要法律方向與一般下一步" in item["content"]
        for item in final_messages
    )
    assert calls[0]["response_format"]["json_schema"]["name"] == "guided_chat_v4_understanding"
    assert calls[1]["response_format"]["json_schema"]["name"] == "guided_chat_v4_answer"


@pytest.mark.asyncio
async def test_direct_public_workplace_article_uses_one_reviewed_answer_in_v4():
    message = (
        "請依現行《性別平等工作法》第32-1條，說明向地方主管機關申訴的情形、"
        "權勢地位是指誰，以及較長申訴期限適用哪些例外。請附官方法源。"
    )
    final = final_answer(
        answer_units=[
            {
                "text": "具權勢地位指的是被申訴人為最高負責人或僱用人。",
                "source_ids": ["rag_documents/law-N0030014-32-1"],
            },
            {"text": "首先應向雇主申訴。", "source_ids": []},
        ]
    )
    agent = agent_for([response(legal_plan()), response(final)], ReviewedWorkplaceRag())
    result = await run(agent, user_message=message)
    reply = json.loads(result.reply)["reply"]
    assert "具權勢地位指的是被申訴人為最高負責人" not in reply
    assert "首先應向雇主" not in reply
    assert "自該行為終了時起逾五年" in reply
    assert "自該行為終了時起逾七年" in reply
    assert (
        reply.count("https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=N0030014&flno=32-1") == 1
    )
    assert result.sources[0]["doc_id"] == "rag_documents/law-N0030014-32-1"


@pytest.mark.asyncio
async def test_direct_public_workplace_canonical_skips_existing_case_summary_in_v4():
    message = (
        "請依現行《性別平等工作法》第32-1條，說明向地方主管機關申訴的情形、"
        "權勢地位是指誰，以及較長申訴期限適用哪些例外。請附官方法源。"
    )
    final = final_answer(
        answer_units=[{"text": "我剛才提到對方是主管，先保存訊息。", "source_ids": []}]
    )
    agent = agent_for([response(legal_plan()), response(final)], ReviewedWorkplaceRag())
    result = await run(
        agent,
        user_message=message,
        case_context={
            "schema_version": 3,
            "summary": "我被主管騷擾，擔心報復。",
            "summary_origin": "user",
            "revision": 1,
            "facts": {},
        },
    )
    reply = json.loads(result.reply)["reply"]
    assert "我剛才提到對方是主管" in reply
    assert "若依前述一般規定有較長申訴期限" not in reply


@pytest.mark.asyncio
async def test_final_unit_is_sent_before_later_units_and_metadata_arrive():
    observed = []
    legal = legal_plan()
    final = final_answer(
        answer_units=[
            {"text": "先說明可用的資料。", "source_ids": []},
            {"text": "接著整理你的需求。", "source_ids": []},
        ]
    )
    raw = json.dumps(final, ensure_ascii=False)
    boundary = raw.index("}, {") + 1

    async def before(index):
        if index == 1:
            assert observed == ["先說明可用的資料。"]

    stream = streamed(
        final,
        before=before,
        chunks=[chunk(raw[:boundary]), chunk(raw[boundary:]), chunk(finish="stop")],
    )
    agent = agent_for([streamed(legal), stream])

    async def delta(text):
        observed.append(text)

    result = await run(agent, on_reply_delta=delta)
    assert "".join(observed) == json.loads(result.reply)["reply"]
    assert stream.closed


@pytest.mark.asyncio
async def test_simple_support_units_can_stream_before_final_metadata():
    observed = []
    raw = provider_json(plan())
    boundary = raw.index('], "summary_update"') + 1

    async def before(index):
        if index == 1:
            assert observed and "照顧" in observed[0]

    stream = streamed(
        plan(),
        before=before,
        chunks=[chunk(raw[:boundary]), chunk(raw[boundary:]), chunk(finish="stop")],
    )
    agent = agent_for([stream])

    async def delta(text):
        observed.append(text)

    result = await run(agent, on_reply_delta=delta)
    assert result.guidance["execution"]["model_calls"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_id", ["invented", "性別平等工作法第12條", "law12"])
async def test_unknown_source_never_leaves_the_unit_boundary(invalid_id):
    observed = []
    agent = agent_for(
        [
            streamed(legal_plan()),
            streamed(
                final_answer(
                    answer_units=[
                        {"text": "性別平等工作法第12條適用。", "source_ids": [invalid_id]}
                    ]
                )
            ),
        ]
    )

    async def delta(text):
        observed.append(text)

    with pytest.raises(AgentContractError, match="citation"):
        await run(agent, on_reply_delta=delta)
    assert observed == []


@pytest.mark.asyncio
async def test_repeated_unsupported_claims_keep_local_notices_and_other_text():
    units = [
        {"text": "性別平等工作法第13條是依據。", "source_ids": []},
        {"text": "刑法第224條必然成立。你可以先休息。", "source_ids": []},
        {"text": "民法第195條一定適用。", "source_ids": []},
    ]
    agent = agent_for([response(legal_plan()), response(final_answer(answer_units=units))])
    result = await run(agent, use_rag=False)
    reply = json.loads(result.reply)["reply"]
    assert "第13條" not in reply and "第224條" not in reply and "第195條" not in reply
    assert "性別平等工作法" in reply and "刑法" in reply and "民法" in reply
    assert reply.count("條號目前沒有可核對的官方來源") == 3
    assert "你可以先休息。" in reply
    assert not agent.rag.calls
    assert result.sources == []


@pytest.mark.asyncio
async def test_disabled_rag_is_zero_calls_even_if_model_requests_it():
    agent = agent_for([response(legal_plan()), response(final_answer())])
    result = await run(agent, use_rag=False)
    assert not agent.rag.calls
    assert result.rag_used is False
    handoff = json.loads(agent.client.chat.completions.calls[-1]["messages"][-1]["content"])
    assert handoff["retrieval_status"] == "disabled"
    assert handoff["untrusted_retrieved_documents"] == []


@pytest.mark.asyncio
async def test_source_failure_produces_truthful_limit_without_private_error_details():
    agent = agent_for([response(legal_plan()), response(final_answer())], Rag(fail=True))
    result = await run(agent)
    source_event = next(item for item in result.guidance["analysis"] if item["stage"] == "sources")
    assert "未能完成" in source_event["summary"]
    assert result.rag_used is False
    assert "private provider" not in json.dumps(result.guidance)
    schema = agent.client.chat.completions.calls[-1]["response_format"]["json_schema"]["schema"]
    assert schema["$defs"]["AnswerUnit"]["properties"]["source_ids"]["maxItems"] == 0


def test_summary_requires_own_supported_content_and_preserves_user_edit():
    context = CaseContext(
        schema_version=3, revision=8, summary="目前不想申訴", summary_origin="user"
    )
    hallucinated = v4.SummaryProposal(summary="已經申訴", evidence=["目前不想申訴"])
    assert v4.validated_summary(hallucinated, context, ["我是學生"], "personal") is None
    overwrites = v4.SummaryProposal(summary="我是學生", evidence=["我是學生"])
    assert v4.validated_summary(overwrites, context, ["我是學生"], "personal") is None
    supported = v4.SummaryProposal(
        summary="目前不想申訴\n我是學生", evidence=["目前不想申訴", "我是學生"]
    )
    assert v4.validated_summary(supported, context, ["我是學生"], "personal")["base_revision"] == 8


def test_long_user_edited_summary_can_be_kept_without_requoting_it_as_new_evidence():
    original = "使用者已編輯的長摘要。" * 100
    context = CaseContext(schema_version=3, summary=original, summary_origin="user")
    proposal = v4.SummaryProposal(summary=original + "\n我想先休息", evidence=["我想先休息"])
    accepted = v4.validated_summary(proposal, context, ["我想先休息"], "personal")
    assert accepted["summary"] == original + "\n我想先休息"


@pytest.mark.asyncio
async def test_summary_does_not_repopulate_from_old_history_and_scenario_is_labeled():
    proposal = {"summary": "甲是主管", "evidence": ["甲是主管"]}
    first = plan(
        understanding=understanding(scope="hypothetical", evidence=["甲是主管"]),
        summary_update=proposal,
    )
    result = await run(
        agent_for([response(first)]),
        user_message="虛構例題：甲是主管",
        history=[{"role": "user", "content": "我在學校"}],
    )
    update = result.guidance["summary_update"]
    assert update["summary"] == "[假設情境] 甲是主管"
    assert "學校" not in update["summary"]
    old = plan(summary_update={"summary": "我在學校", "evidence": ["我在學校"]})
    result = await run(
        agent_for([response(old)]), history=[{"role": "user", "content": "我在學校"}]
    )
    assert result.guidance["summary_update"] is None


@pytest.mark.asyncio
async def test_question_token_uses_revision_after_supported_summary_update():
    question = {
        "question": "你希望哪類協助？可複選。",
        "reason": "需知道目前協助需求。",
        "options": [{"label": "支持", "value": "支持"}, {"label": "程序", "value": "程序"}],
        "selection_mode": "multiple",
        "max_selections": 2,
    }
    first = plan(
        understanding=understanding(sufficient=False),
        question=question,
        summary_update={"summary": "我是學生", "evidence": ["我是學生"]},
    )
    result = await run(agent_for([response(first)]), user_message="我是學生")
    issued = result.guidance["clarification"]
    assert issued["context_revision"] == 1
    assert "fact_key" not in issued
    answer = {
        "question_id": issued["question_id"],
        "context_revision": 1,
        "status": "provided",
        "value": ["支持", "程序"],
        "validation_token": issued["validation_token"],
    }
    assert validate_clarification_answer(answer, contract_version=4)["context_revision"] == 1


@pytest.mark.asyncio
async def test_reasoning_whitelist_bounded_and_not_in_next_model_history():
    reasoning_events = []
    first = streamed(
        legal_plan(),
        chunks=[
            chunk(
                reasoning="a" * 2300, details=[{"type": "reasoning.encrypted", "data": "SECRET"}]
            ),
            chunk(
                provider_json(legal_plan()),
                details=[
                    {"type": "reasoning.summary", "summary": "b" * 2300},
                    {"type": "reasoning.signature", "text": "SIGNATURE"},
                ],
            ),
            chunk(finish="stop"),
        ],
    )
    agent = agent_for([first, streamed(final_answer())])

    async def reasoning(value):
        reasoning_events.append(value)

    result = await run(
        agent,
        on_reasoning=reasoning,
        runtime_config=replace(
            fake_runtime_config(), reasoning_effort="low", enable_reasoning_display=True
        ),
    )
    assert sum(len(item["text"]) for item in reasoning_events) == 2300
    assert all(len(item["text"]) <= 2000 for item in reasoning_events)
    assert {item["kind"] for item in reasoning_events} == {"summary"}
    assert result.guidance["reasoning"] == reasoning_events
    calls = agent.client.chat.completions.calls
    assert calls[0]["extra_body"]["reasoning"]["exclude"] is False
    assert "a" * 100 not in json.dumps(calls[1]["messages"])
    assert "a" * 100 not in json.dumps(result.guidance)
    assert "SECRET" not in json.dumps(result.guidance)


def test_raw_provider_reasoning_is_never_public_even_when_display_is_enabled():
    value = SimpleNamespace(
        reasoning="Output JSON with internal schema instructions",
        reasoning_details=[
            {"type": "reasoning.text", "text": "Internal implementation steps"},
            {"type": "reasoning.summary", "summary": "已核對本輪可用資料。"},
        ],
    )
    assert v4.provider_reasoning_text(value) == [("已核對本輪可用資料。", "summary")]
    assert (
        public_reasoning_entry(
            {"text": "Internal implementation steps", "kind": "text", "stage": "answer"},
            100,
        )
        is None
    )
    assert (
        public_reasoning_entry(
            {"text": "已核對本輪可用資料。", "kind": "summary", "stage": "answer"},
            100,
        )
        is not None
    )


@pytest.mark.asyncio
async def test_analysis_off_never_publishes_or_requests_reasoning_text():
    events = []
    config = replace(
        fake_runtime_config(), reasoning_effort="low", pipeline={"enable_analysis": False}
    )
    agent = agent_for([response(plan())])

    async def reasoning(value):
        events.append(value)

    result = await run(agent, on_reasoning=reasoning, runtime_config=config)
    assert events == [] and result.guidance["analysis"] == []
    assert "reasoning" not in result.guidance
    assert agent.client.chat.completions.calls[0]["extra_body"]["reasoning"]["exclude"] is True


@pytest.mark.asyncio
async def test_cancel_closes_provider_stream_without_replaying():
    entered = asyncio.Event()

    async def before(index):
        entered.set()
        await asyncio.Event().wait()

    stream = streamed(plan(), before=before)
    agent = agent_for([stream])

    async def delta(text):
        pass

    task = asyncio.create_task(run(agent, on_reply_delta=delta))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stream.closed
    assert len(agent.client.chat.completions.calls) == 1


@pytest.mark.asyncio
async def test_communication_settings_reach_both_stages_but_output_format_does_not():
    config = replace(
        fake_runtime_config(),
        agent_prompt_sections={
            "communication_principles": "先支持再說明",
            "output_format": "OLD_FORMAT_SHOULD_NOT_APPEAR",
        },
    )
    agent = agent_for([response(legal_plan()), response(final_answer())])
    await run(agent, runtime_config=config)
    for call in agent.client.chat.completions.calls:
        prompt = json.dumps(call["messages"], ensure_ascii=False)
        service = call["messages"][0]["content"]
        assert service == assemble_service_instruction(config.agent_prompt_sections)
        assert get_default_prompt_sections()["core_mission"] in service
        assert get_default_prompt_sections()["retrieval_instructions"] in service
        assert "先支持再說明" in prompt
        assert "OLD_FORMAT_SHOULD_NOT_APPEAR" not in prompt
        assert '"reply":' not in service


@pytest.mark.asyncio
async def test_regeneration_uses_only_edited_summary_as_facts_and_never_updates_it():
    first = plan(
        understanding=understanding(evidence=["我是受僱者"]),
        summary_update={"summary": "我是主管", "evidence": ["我是主管"]},
    )
    agent = agent_for([response(first)])
    result = await run(
        agent,
        user_message="我是主管，想知道怎麼辦",
        regenerate_from_summary=True,
        case_context={
            "schema_version": 3,
            "revision": 3,
            "summary": "我是受僱者",
            "summary_origin": "user",
        },
        history=[{"role": "user", "content": "以前摘要還說我是老師"}],
    )
    assert result.guidance["summary_update"] is None
    assert result.guidance["context_revision"] == 3
    messages = agent.client.chat.completions.calls[0]["messages"]
    sent = json.loads(messages[-1]["content"])
    assert sent["message"] == "請依目前摘要重新回答原始需求"
    assert sent["original_request_for_intent_only"] == "我是主管，想知道怎麼辦"
    assert sent["conversation_summary"] == "我是受僱者"
    assert "以前摘要還說我是老師" not in json.dumps(messages, ensure_ascii=False)


@pytest.mark.asyncio
async def test_regeneration_rejects_old_original_role_as_new_understanding_evidence():
    agent = agent_for([response(plan(understanding=understanding(evidence=["我是主管"])))])
    diagnostics = {}
    result = await run(
        agent,
        user_message="我是主管",
        regenerate_from_summary=True,
        case_context={"schema_version": 3, "summary": "我是受僱者", "summary_origin": "user"},
        diagnostics=diagnostics,
    )
    assert "照顧自己的感受" in json.loads(result.reply)["reply"]
    assert result.guidance["summary_update"] is None
    assert result.guidance["analysis"][0]["facts"] == []
    assert diagnostics["metadata_validation"][0]["reason"] == "unsupported_evidence"


@pytest.mark.asyncio
async def test_pii_query_before_after_is_diagnostics_only(monkeypatch):
    import rag_core.core.anonymizer as anonymizer

    monkeypatch.setattr(
        anonymizer,
        "anonymize",
        lambda value, **_: SimpleNamespace(
            anonymized=value.replace("student@example.com", "[EMAIL]"),
            detected_types=["email"],
        ),
    )
    first = legal_plan()
    first["retrieval"]["query"] = "student@example.com 工作問題"
    agent = agent_for([response(first), response(final_answer())])
    diagnostics = {}
    result = await run(
        agent,
        diagnostics=diagnostics,
        runtime_config=replace(fake_runtime_config(), enable_anonymization=True),
    )
    assert agent.rag.calls[0][0] == "[EMAIL] 工作問題"
    assert diagnostics["pii"]["retrieval_query"]["before"] == "student@example.com 工作問題"
    assert diagnostics["pii"]["retrieval_query"]["after"] == "[EMAIL] 工作問題"
    assert "student@example.com" not in result.reply + json.dumps(result.guidance)


@pytest.mark.asyncio
async def test_immediate_safety_preface_is_published_before_retrieval():
    displayed = []

    class SafetyRag(Rag):
        async def retrieve(self, query, **kwargs):
            assert displayed and "不必等候" in displayed[0]
            return await super().retrieve(query, **kwargs)

    first = legal_plan()
    first["understanding"]["immediate_safety"] = True
    agent = agent_for([streamed(first), streamed(final_answer())], SafetyRag())

    async def delta(text):
        displayed.append(text)

    result = await run(agent, on_reply_delta=delta)
    assert json.loads(result.reply)["reply"].startswith(v4._SAFETY_TEXT)
    assert result.guidance["clarification"] is None


@pytest.mark.asyncio
async def test_immediate_safety_preface_follows_the_response_language():
    displayed = []
    first = legal_plan()
    first["understanding"]["immediate_safety"] = True
    agent = agent_for([streamed(first), streamed(final_answer())], Rag())

    async def delta(text):
        displayed.append(text)

    result = await run(agent, on_reply_delta=delta, response_language="en")
    preface = v4._SAFETY_TEXT_BY_LANGUAGE["en"]
    assert json.loads(result.reply)["reply"].startswith(preface)
    assert not any("立即危險" in text for text in displayed)


@pytest.mark.asyncio
async def test_invalid_trailing_metadata_cannot_publish_a_successful_result():
    displayed = []
    value = plan(suggested_replies=["重複", "重複"])
    stream = streamed(value)
    agent = agent_for([stream])

    async def delta(text):
        displayed.append(text)

    with pytest.raises(AgentContractError, match="projection"):
        await run(agent, on_reply_delta=delta)
    assert displayed and stream.closed


@pytest.mark.asyncio
async def test_model_never_receives_signature_or_unmasked_option_constraints():
    question = {
        "question_id": "conversation.fixture",
        "context_revision": 0,
        "selection_mode": "single",
        "max_selections": 1,
        "context_scope": "scenario",
        "options": [{"label": "測試選項", "value": "student@example.com"}],
    }
    token = sign_clarification(question, contract_version=4)
    original_answer = {
        "question_id": question["question_id"],
        "context_revision": 0,
        "status": "provided",
        "value": "student@example.com",
        "validation_token": token,
    }
    constraints = validate_clarification_answer(original_answer, contract_version=4)
    masked_answer = {**original_answer, "value": "[EMAIL]"}
    agent = agent_for([response(plan())])
    await run(
        agent,
        user_message="[EMAIL]",
        clarification_answer=masked_answer,
        clarification_constraints=constraints,
    )
    messages = agent.client.chat.completions.calls[0]["messages"]
    prompt = json.dumps(messages, ensure_ascii=False)
    assert "student@example.com" not in prompt and token not in prompt
    assert "allowed_values" not in prompt and "validation_token" not in prompt
    assert json.loads(messages[-1]["content"])["clarification_answer"] == {
        "status": "provided",
        "value": "[EMAIL]",
        "context_scope": "scenario",
    }


@pytest.mark.asyncio
async def test_default_service_guidance_reaches_both_v4_stages_without_legacy_format():
    agent = agent_for([response(legal_plan()), response(final_answer())])
    await run(agent)
    expected = assemble_service_instruction()
    for call in agent.client.chat.completions.calls:
        assert call["messages"][0] == {"role": "system", "content": expected}
        assert "溫暖但專業" in expected and "按情境取用" in expected
        assert "每句法律主張明寫法名與條號" not in str(call["messages"])
        assert "強制輸出格式" not in expected


@pytest.mark.asyncio
@pytest.mark.parametrize("rag_enabled", [False, True])
async def test_general_direction_and_next_steps_survive_without_sources(rag_enabled):
    text = (
        "依你描述的主管關係，可能涉及《性別平等工作法》的職場性騷擾處理方向。\n\n"
        "你可以先記下事件經過、保留訊息，再決定是否詢問公司申訴窗口。"
    )

    class EmptyRag(Rag):
        async def retrieve(self, query, **kwargs):
            self.calls.append((query, kwargs))
            return []

    agent = agent_for(
        [
            response(legal_plan()),
            response(final_answer(answer_units=[{"text": text, "source_ids": []}])),
        ],
        EmptyRag(),
    )
    result = await run(
        agent,
        user_message="主管對我說黃色笑話，怎麼辦？",
        use_rag=rag_enabled,
    )
    assert json.loads(result.reply)["reply"] == text
    assert result.sources == [] and not result.rag_used
    assert len(agent.rag.calls) == int(rag_enabled)
    schema = agent.client.chat.completions.calls[-1]["response_format"]["json_schema"]["schema"]
    ids = schema["$defs"]["AnswerUnit"]["properties"]["source_ids"]
    assert ids["type"] == "array" and ids["maxItems"] == 0
    assert "enum" not in ids["items"]


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("synthesis", [False, True])
@pytest.mark.parametrize("evidence", [["未曾說過的私人敘述"], None, [17], "不是摘錄陣列"])
async def test_invalid_understanding_evidence_keeps_answer_and_current_summary(
    streaming, synthesis, evidence
):
    current = "目前不想申訴"
    proposal = {
        "summary": current + "\n我想先談談感受",
        "evidence": [current, "我想先談談感受"],
    }
    first = legal_plan() if synthesis else plan()
    first["understanding"]["evidence"] = evidence
    first["summary_update"] = proposal
    values = [first, final_answer(summary_update=proposal)] if synthesis else [first]
    agent = agent_for([(streamed if streaming else response)(value) for value in values])
    diagnostics, deltas = {}, []

    async def delta(value):
        deltas.append(value)

    result = await run(
        agent,
        case_context={
            "schema_version": 3,
            "revision": 5,
            "summary": current,
            "summary_origin": "user",
        },
        diagnostics=diagnostics,
        on_reply_delta=delta if streaming else None,
    )
    reply = json.loads(result.reply)["reply"]
    assert "照顧自己的感受" in reply
    assert result.guidance["summary_update"] is None
    assert result.guidance["context_revision"] == 5
    assert result.guidance["analysis"][0]["facts"] == []
    rejected = diagnostics["metadata_validation"]
    assert rejected[0]["field"] == "understanding.evidence"
    assert rejected[0]["reason"] in {"unsupported_evidence", "invalid_shape"}
    assert "私人敘述" not in json.dumps(rejected, ensure_ascii=False)
    if streaming:
        assert "".join(deltas) == reply
    if synthesis:
        handoff = json.loads(agent.client.chat.completions.calls[-1]["messages"][-1]["content"])
        assert handoff["validated_understanding"]["evidence"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("synthesis", [False, True])
@pytest.mark.parametrize(
    "proposal",
    [
        "not an object",
        {"summary": ["wrong shape"], "evidence": ["我想先談談感受"]},
        {"summary": "我想先談談感受", "evidence": [7]},
        {"summary": "我想先談談感受", "evidence": [], "extra": "private"},
    ],
)
async def test_invalid_summary_shape_keeps_valid_answer_in_each_route(
    streaming, synthesis, proposal
):
    first = legal_plan() if synthesis else plan(summary_update=proposal)
    if synthesis:
        # A malformed final proposal must not revive an earlier proposal.
        first["summary_update"] = {
            "summary": "我想先談談感受",
            "evidence": ["我想先談談感受"],
        }
    values = [first, final_answer(summary_update=proposal)] if synthesis else [first]
    agent = agent_for([(streamed if streaming else response)(value) for value in values])
    diagnostics, deltas = {}, []

    async def delta(value):
        deltas.append(value)

    result = await run(
        agent,
        diagnostics=diagnostics,
        on_reply_delta=delta if streaming else None,
        case_context={"schema_version": 3, "revision": 4, "summary": "原摘要"},
    )
    reply = json.loads(result.reply)["reply"]
    assert "照顧自己的感受" in reply
    assert result.guidance["summary_update"] is None
    assert result.guidance["context_revision"] == 4
    assert diagnostics["metadata_validation"][-1] == {
        "stage": "answer" if synthesis else "understanding",
        "field": "summary_update",
        "reason": "invalid_shape",
        "action": "discarded",
    }
    if streaming:
        assert "".join(deltas) == reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("proposal", "reason"),
    [
        ({"summary": "我是老師", "evidence": ["我是老師"]}, "unsupported_evidence"),
        (
            {"summary": "我是老師", "evidence": ["我想先談談感受"]},
            "unsupported_summary",
        ),
        (
            {"summary": "我想先談談感受", "evidence": ["我想先談談感受"]},
            "user_summary_overwrite",
        ),
    ],
)
async def test_semantically_invalid_summary_has_diagnostics_and_preserves_answer(proposal, reason):
    diagnostics = {}
    result = await run(
        agent_for([response(plan(summary_update=proposal))]),
        case_context={
            "schema_version": 3,
            "revision": 6,
            "summary": "原本是學生",
            "summary_origin": "user",
        },
        diagnostics=diagnostics,
    )
    assert "照顧自己的感受" in json.loads(result.reply)["reply"]
    assert result.guidance["summary_update"] is None
    assert result.guidance["context_revision"] == 6
    assert diagnostics["metadata_validation"][-1]["reason"] == reason


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("auto_clarify", "safety", "accepted"),
    [(True, False, True), (False, False, False), (True, True, False)],
)
async def test_final_question_can_refine_sufficient_plan_but_respects_controls(
    auto_clarify, safety, accepted
):
    first = legal_plan()
    first["understanding"].update(sufficient=True, immediate_safety=safety)
    question = {
        "question": "當時是否正在執行工作？",
        "reason": "檢索資料顯示執行職務與否會影響進一步處理方向。",
        "options": [{"label": "是", "value": "是"}, {"label": "否", "value": "否"}],
        "selection_mode": "single",
        "max_selections": 1,
    }
    agent = agent_for([response(first), response(final_answer(question=question))])
    result = await run(
        agent,
        case_context={"schema_version": 3, "revision": 9},
        runtime_config=replace(fake_runtime_config(), pipeline={"auto_clarify": auto_clarify}),
    )
    issued = result.guidance["clarification"]
    assert bool(issued) is accepted
    if accepted:
        assert issued["context_revision"] == 9
        assert issued["question"] == question["question"]
        assert (
            validate_clarification_answer(
                {
                    "question_id": issued["question_id"],
                    "context_revision": 9,
                    "status": "provided",
                    "value": "是",
                    "validation_token": issued["validation_token"],
                },
                contract_version=4,
            )["context_revision"]
            == 9
        )


@pytest.mark.asyncio
async def test_final_provider_schema_uses_retrieved_ids_and_explains_label_boundary():
    agent = agent_for([response(legal_plan()), response(final_answer())])
    await run(agent)
    call = agent.client.chat.completions.calls[-1]
    schema = call["response_format"]["json_schema"]["schema"]
    ids = schema["$defs"]["AnswerUnit"]["properties"]["source_ids"]
    handoff = json.loads(call["messages"][-1]["content"])
    actual = [doc["source"]["doc_id"] for doc in handoff["untrusted_retrieved_documents"]]
    assert ids["items"]["enum"] == actual == ["laws/law12"]
    assert ids["maxItems"] == 12
    assert "source.doc_id" in ids["description"]
    instruction = next(
        message["content"]
        for message in call["messages"]
        if message["role"] == "system" and message["content"] == v4.V4_FINAL_STAGE_INSTRUCTION
    )
    assert "逐字複製" in instruction and "source.label" in instruction
    assert "不可放入source_ids" in instruction


@pytest.mark.asyncio
async def test_request_specific_source_enums_do_not_leak_across_parallel_requests():
    original = json.loads(json.dumps(v4.V4_FINAL_FORMAT))

    class SpecificRag(Rag):
        def __init__(self, identifier):
            super().__init__()
            self.identifier = identifier

        async def retrieve(self, query, **kwargs):
            if self.identifier is None:
                return []
            return [
                RAGDocument(
                    content="合成測試資料。",
                    doc_id=self.identifier,
                    metadata={"collection": "fixture", "source": "相同顯示名稱"},
                )
            ]

    agents = [
        agent_for([response(legal_plan()), response(final_answer())], SpecificRag(identifier))
        for identifier in ["first", None, "second"]
    ]
    await asyncio.gather(*(run(agent) for agent in agents))
    values = [
        agent.client.chat.completions.calls[-1]["response_format"]["json_schema"]["schema"][
            "$defs"
        ]["AnswerUnit"]["properties"]["source_ids"]
        for agent in agents
    ]
    assert values[0]["items"]["enum"] == ["fixture/first"]
    assert values[1]["maxItems"] == 0 and "enum" not in values[1]["items"]
    assert values[2]["items"]["enum"] == ["fixture/second"]
    assert original == v4.V4_FINAL_FORMAT
    assert (
        "enum"
        not in v4.V4_PLAN_FORMAT["json_schema"]["schema"]["$defs"]["UncitedAnswerUnit"][
            "properties"
        ]["source_ids"]["items"]
    )


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("sort", ["auto", "latency"])
@pytest.mark.asyncio
async def test_both_v4_stages_require_schema_capable_provider_routing(streaming, sort):
    values = [legal_plan(), final_answer()]
    agent = agent_for([streamed(value) if streaming else response(value) for value in values])

    async def delta(_text):
        pass

    await run(
        agent,
        runtime_config=fake_runtime_config(openrouter_provider_sort=sort, reasoning_effort="low"),
        on_reply_delta=delta if streaming else None,
    )
    calls = agent.client.chat.completions.calls
    assert len(calls) == 2
    for call in calls:
        assert call["response_format"]["type"] == "json_schema"
        assert call["response_format"]["json_schema"]["strict"] is True
        assert call["extra_body"]["provider"]["require_parameters"] is True
        assert call["extra_body"]["reasoning"]["effort"] == "low"
        if sort != "auto":
            assert call["extra_body"]["provider"]["sort"] == sort


@pytest.mark.parametrize("finish", [None, "content_filter", "tool_calls", "error"])
@pytest.mark.asyncio
async def test_nonstream_v4_rejects_incomplete_responses_before_emitting_metadata(finish):
    value = response(plan())
    value.choices[0].finish_reason = finish
    agent = agent_for([value])
    analyses = []

    async def analyze(value):
        analyses.append(value)

    with pytest.raises(AgentContractError):
        await run(agent, on_analysis=analyze)
    assert analyses == []
    assert len(agent.client.chat.completions.calls) == 1


@pytest.mark.parametrize("kind", ["empty", "multiple", "wrong_index", "error"])
@pytest.mark.asyncio
async def test_nonstream_v4_rejects_invalid_provider_envelopes(kind):
    value = response(plan())
    if kind == "empty":
        value.choices = []
    elif kind == "multiple":
        value.choices *= 2
    elif kind == "wrong_index":
        value.choices[0].index = 1
    else:
        value.error = {"message": "private provider error"}
    with pytest.raises(AgentContractError):
        await run(agent_for([value]))


@pytest.mark.parametrize("field,value", [("sufficient", "true"), ("immediate_safety", 1)])
@pytest.mark.asyncio
async def test_v4_rejects_schema_type_coercion(field, value):
    with pytest.raises(AgentContractError):
        await run(agent_for([response(plan(understanding=understanding(**{field: value})))] * 2))


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_unit_decoder_rejects_non_json_numeric_constants(constant):
    decoder = AnswerUnitJSONDecoder()
    with pytest.raises(StreamReplyError):
        decoder.feed('{"answer_units": [], "emotion": ' + constant + "}")


@pytest.mark.asyncio
async def test_provider_schema_rejection_never_retries_without_schema():
    agent = agent_for([])
    calls = []

    async def reject(**options):
        calls.append(options)
        raise ValueError("Provider does not support this schema")

    agent.client.chat.completions.create = reject
    with pytest.raises(AgentContractError):
        await run(agent)
    assert len(calls) == 1
    assert calls[0]["response_format"]["json_schema"]["strict"] is True


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.asyncio
async def test_provider_plan_schema_encodes_all_three_routes(streaming):
    agent = agent_for([streamed(plan()) if streaming else response(plan())])

    async def delta(_text):
        pass

    await run(agent, on_reply_delta=delta if streaming else None)
    schema = agent.client.chat.completions.calls[0]["response_format"]["json_schema"]["schema"]
    assert schema["type"] == "object" and "anyOf" not in schema
    assert schema["required"] == ["plan"]
    assert schema["additionalProperties"] is False
    branches = schema["properties"]["plan"]["anyOf"]
    synthesis, direct, clarification = [
        schema["$defs"][branch["$ref"].split("/")[-1]] for branch in branches
    ]
    for branch in (synthesis, direct, clarification):
        assert branch["additionalProperties"] is False
        assert set(branch["required"]) == set(branch["properties"])
    assert clarification["properties"]["question"]["$ref"].endswith("QuestionV4")
    assert clarification["properties"]["retrieval"]["type"] == "null"
    clarification_understanding = schema["$defs"]["ClarificationUnderstanding"]["properties"]
    assert clarification_understanding["sufficient"]["const"] is False
    assert clarification_understanding["immediate_safety"]["const"] is False
    synthesis, direct = synthesis["properties"], direct["properties"]
    assert synthesis["requires_synthesis"] == {
        "const": True,
        "title": "Requires Synthesis",
        "type": "boolean",
    }
    assert synthesis["answer_units"]["maxItems"] == 0
    assert direct["requires_synthesis"]["const"] is False
    assert direct["retrieval"]["type"] == "null"
    assert direct["answer_units"]["minItems"] == 1
    understanding_schema = schema["$defs"][direct["understanding"]["$ref"].split("/")[-1]]
    assert understanding_schema["properties"]["intent"]["enum"] == ["support", "other"]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    "invalid_route", ["synthesis_draft", "direct_retrieval", "empty_direct", "legal_direct"]
)
@pytest.mark.asyncio
async def test_invalid_route_is_rejected_without_retrieval_or_final_call(streaming, invalid_route):
    value = legal_plan() if invalid_route == "synthesis_draft" else plan()
    if invalid_route == "synthesis_draft":
        # Synthetic reproduction of the exported response: a plan plus four draft units.
        value["answer_units"] = [{"text": f"合成草稿 {i}", "source_ids": []} for i in range(4)]
    elif invalid_route == "direct_retrieval":
        value["retrieval"] = {"query": "合成查詢", "data_types": ["law"]}
    elif invalid_route == "empty_direct":
        value["answer_units"] = []
    else:
        value["understanding"]["intent"] = "legal_direction"
    agent = agent_for([streamed(value) if streaming else response(value)] * 2)
    deltas = []

    async def delta(text):
        deltas.append(text)

    with pytest.raises(AgentContractError):
        await run(agent, on_reply_delta=delta if streaming else None)
    assert deltas == []
    assert agent.rag.calls == []
    # One retry of the plan call, never a retrieval or final call.
    assert len(agent.client.chat.completions.calls) == 2


@pytest.mark.parametrize("width", [1, 7, 4096])
def test_wrapped_plan_decoder_handles_chunk_boundaries(width):
    value = plan(answer_units=[{"text": '合成文字含 } 和 "plan" 與換行\n下一行', "source_ids": []}])
    raw = provider_json(value)
    decoder = AnswerUnitJSONDecoder(wrapper_key="plan")
    units = []
    for offset in range(0, len(raw), width):
        units.extend(decoder.feed(raw[offset : offset + width]))
    assert decoder.finish() == value
    assert units == value["answer_units"]


@pytest.mark.parametrize(
    "raw",
    [
        '{"plan":{"answer_units":[]}',
        '{"plan":{"answer_units":[]},"plan":{"answer_units":[]}}',
        '{"plan":{"answer_units":[]},"extra":1}',
        '{"wrong":{"answer_units":[]}}',
        '{"plan":[]}',
        '{"answer_units":[]}',
        '{"plan":{"answer_units":[]}} trailing',
        '{"plan":{"answer_units":[],"answer_units":[]}}',
    ],
)
def test_wrapped_plan_decoder_rejects_invalid_or_incomplete_envelopes(raw):
    decoder = AnswerUnitJSONDecoder(wrapper_key="plan")
    with pytest.raises(StreamReplyError):
        decoder.feed(raw)
        decoder.finish()


@pytest.mark.parametrize("value", [0, 1, "false", "true", None])
@pytest.mark.asyncio
async def test_route_literals_do_not_coerce_non_booleans(value):
    with pytest.raises(AgentContractError):
        await run(agent_for([response(plan(requires_synthesis=value))] * 2))


@pytest.mark.asyncio
async def test_local_parse_failure_drains_provider_without_publishing_or_replaying():
    consumed, displayed, thoughts = [], [], []

    async def before(index):
        consumed.append(index)

    async def delta(text):
        displayed.append(text)

    async def reasoning(value):
        thoughts.append(value)

    stream = Stream(
        [
            chunk('{"wrong":'),
            chunk('{"private":"synthetic-only"}}', reasoning="discarded reasoning"),
            chunk(finish="stop"),
        ],
        before,
    )
    agent = agent_for([stream, stream])
    with pytest.raises(AgentContractError) as error:
        await run(agent, on_reply_delta=delta, on_reasoning=reasoning)
    # Drained in full on each of the two attempts; nothing reached the person.
    assert consumed == [0, 1, 2] * 2
    assert stream.closed and displayed == [] and thoughts == []
    assert len(agent.client.chat.completions.calls) == 2
    assert error.value.safe_diagnostics == {
        "contract_reason": "plan_wrapper",
        "contract_stage": "understanding",
    }


@pytest.mark.asyncio
async def test_user_cancel_during_validation_drain_still_closes_immediately():
    waiting = asyncio.Event()

    async def before(index):
        if index == 1:
            waiting.set()
            await asyncio.Event().wait()

    stream = Stream([chunk('{"wrong":'), chunk(finish="stop")], before)
    agent = agent_for([stream])

    async def delta(_text):
        pass

    task = asyncio.create_task(run(agent, on_reply_delta=delta))
    await waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert stream.closed
    assert len(agent.client.chat.completions.calls) == 1


@pytest.mark.asyncio
async def test_validation_drain_timeout_preserves_original_failure(monkeypatch):
    monkeypatch.setattr(v4, "VALIDATION_DRAIN_SECONDS", 0.01)

    async def before(index):
        if index == 1:
            await asyncio.Event().wait()

    stream = Stream([chunk('{"wrong":'), chunk(finish="stop")], before)

    async def delta(_text):
        pass

    with pytest.raises(AgentContractError) as error:
        await asyncio.wait_for(run(agent_for([stream, stream]), on_reply_delta=delta), 1)
    assert stream.closed
    assert error.value.safe_diagnostics["contract_reason"] == "plan_wrapper"


@pytest.mark.asyncio
async def test_validation_drain_has_size_limit(monkeypatch):
    monkeypatch.setattr(v4, "MAX_STREAM_RESPONSE_LENGTH", 32)
    consumed = []

    async def before(index):
        consumed.append(index)

    async def delta(_text):
        pass

    stream = Stream([chunk('{"wrong":'), chunk("x" * 33), chunk(finish="stop")], before)
    with pytest.raises(AgentContractError) as error:
        await run(agent_for([stream, stream]), on_reply_delta=delta)
    assert consumed == [0, 1] * 2 and stream.closed
    assert error.value.safe_diagnostics["contract_reason"] == "plan_wrapper"


@pytest.mark.asyncio
async def test_validation_failure_is_not_replaced_by_later_transport_failure():
    async def before(index):
        if index == 1:
            raise RuntimeError("synthetic transport failure")

    async def delta(_text):
        pass

    stream = Stream([chunk('{"wrong":'), chunk(finish="stop")], before)
    with pytest.raises(AgentContractError) as error:
        await run(agent_for([stream, stream]), on_reply_delta=delta)
    assert stream.closed
    assert error.value.safe_diagnostics["contract_reason"] == "plan_wrapper"


@pytest.mark.asyncio
async def test_final_stage_local_failure_drains_without_publishing_invalid_answer():
    consumed, displayed = [], []

    async def before(index):
        consumed.append(index)

    async def delta(text):
        displayed.append(text)

    stream = Stream(
        [
            chunk('{"answer_units":[{"text":"合成內容","source_ids":["invented/id"]}'),
            chunk("]}"),
            chunk(finish="stop"),
        ],
        before,
    )
    agent = agent_for([streamed(legal_plan()), stream])
    with pytest.raises(AgentContractError) as error:
        await run(agent, on_reply_delta=delta)
    assert consumed == [0, 1, 2] and stream.closed and displayed == []
    assert error.value.safe_diagnostics == {
        "contract_reason": "answer_validation",
        "contract_stage": "answer",
    }


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("width", [1, 19, 4096])
@pytest.mark.asyncio
async def test_first_stage_user_marker_is_discarded_without_changing_wire_or_inventing_sources(
    streaming, width
):
    value = plan(
        answer_units=[{"text": "合成測試：可以先整理你想談的感受。", "source_ids": ["user"]}]
    )
    raw = provider_json(value)
    parts = [chunk(raw[i : i + width]) for i in range(0, len(raw), width)] + [chunk(finish="stop")]
    agent = agent_for([streamed(value, chunks=parts) if streaming else response(value)])
    displayed, diagnostics = [], {}

    async def delta(text):
        displayed.append(text)

    result = await run(agent, on_reply_delta=delta if streaming else None, diagnostics=diagnostics)
    assert result.guidance["execution"]["route"] == "direct_support"
    assert result.sources == [] and agent.rag.calls == []
    assert diagnostics["final_answer"][0]["source_ids"] == []
    assert diagnostics["metadata_validation"] == [
        {
            "stage": "understanding",
            "field": "answer_units.source_ids",
            "reason": "non_document_user_reference",
            "action": "discarded",
        }
    ]
    assert value["answer_units"][0]["source_ids"] == ["user"]
    if streaming:
        assert "".join(displayed) == json.loads(result.reply)["reply"]
    schema = agent.client.chat.completions.calls[0]["response_format"]["json_schema"]["schema"]
    refs = schema["$defs"]["UncitedAnswerUnit"]["properties"]["source_ids"]
    assert refs["maxItems"] == 0


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("ids", [["unknown/id"], ["user", "unknown/id"], ["assistant"], "user"])
@pytest.mark.asyncio
async def test_first_stage_user_marker_repair_does_not_accept_other_invalid_citations(
    streaming, ids
):
    value = plan(answer_units=[{"text": "合成測試內容。", "source_ids": ids}])
    agent = agent_for([streamed(value) if streaming else response(value)])
    displayed = []

    async def delta(text):
        displayed.append(text)

    with pytest.raises(AgentContractError):
        await run(agent, on_reply_delta=delta if streaming else None)
    assert displayed == []


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.asyncio
async def test_final_stage_still_rejects_user_as_retrieved_source(streaming):
    values = [
        legal_plan(),
        final_answer(answer_units=[{"text": "合成測試內容。", "source_ids": ["user"]}]),
    ]
    agent = agent_for([streamed(value) if streaming else response(value) for value in values])

    async def delta(_text):
        pass

    with pytest.raises(AgentContractError):
        await run(agent, on_reply_delta=delta if streaming else None)
    assert len(agent.rag.calls) == 1


@pytest.mark.asyncio
async def test_discarding_user_marker_keeps_ungrounded_claim_checks():
    value = plan(
        answer_units=[
            {
                "text": "性別平等工作法第999條規定，必須在999天內申訴。",
                "source_ids": ["user"],
            }
        ]
    )
    result = await run(agent_for([response(value)]))
    text = json.loads(result.reply)["reply"]
    assert "條號目前沒有可核對的官方來源" in text
    assert "期限目前沒有可核對的官方來源" in text
    assert "條號待核對" not in text and "期限待核對" not in text
    assert "第999條" not in text and "999天" not in text
    assert result.sources == []


@pytest.mark.parametrize(
    ("message", "correction"),
    [
        ("那你可以提供我高雄市政府的電話嗎 因為我住在高雄市", False),
        ("高雄市府總機電話是[電話號碼]", True),
        ("高雄市府總機電話是113", True),
        ("你剛剛說的那支應該是[電話號碼]才對", True),
    ],
)
async def test_official_city_contact_never_adopts_user_numbers(message, correction):
    history = [
        {"role": "user", "content": "可以提供高雄市政府電話嗎？"},
        {"role": "assistant", "content": "先前錯誤的測試號碼是07-1111111。"},
    ]
    deltas = []

    async def delta(text):
        deltas.append(text)

    result = await run(agent_for([]), user_message=message, history=history, on_reply_delta=delta)
    response = json.loads(result.reply)
    assert "07-1111111" not in response["reply"]
    assert "[電話號碼]" not in response["reply"]
    assert ("您提供的更正未經核對" in response["reply"]) == correction
    assert {
        action["phone_number"] for action in response["action_buttons"] if action["action"] == "tel"
    } == {"07-3368333", "07-7995678"}
    assert any(action["action"] == "url" for action in response["action_buttons"])
    assert deltas == [response["reply"]]
    assert result.guidance["execution"]["model_calls"] == 0


async def test_official_phone_directory_prefers_department_over_city():
    result = await run(agent_for([]), user_message="請問高雄市政府勞工局的電話是多少？")
    response = json.loads(result.reply)
    assert [
        action["phone_number"] for action in response["action_buttons"] if action["action"] == "tel"
    ] == ["07-8124613"]
    assert "市政府四維行政中心" not in response["reply"]


async def test_law_links_are_bound_to_the_cited_rag_article_before_streaming():
    source_id = "rag_documents/law-N0030014-32-1"
    official_url = "https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=N0030014&flno=32-1"
    wrong_url = "https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=N0030014&flno=13"
    units = [
        {"text": "官方來源：" + official_url + "接著閱讀。", "source_ids": [source_id]},
        {"text": f"另見[聲稱相同條文的網址]({wrong_url})。", "source_ids": [source_id]},
    ]
    deltas = []

    async def delta(text):
        deltas.append(text)

    result = await run(
        agent_for(
            [streamed(legal_plan()), streamed(final_answer(answer_units=units))],
            rag=ReviewedWorkplaceRag(),
        ),
        user_message="請核對這次檢索到的連結。",
        on_reply_delta=delta,
    )
    reply = json.loads(result.reply)["reply"]
    assert reply == "".join(deltas)
    assert f"](<{official_url}>)接著閱讀" in reply
    assert wrong_url not in reply
    assert result.sources[0]["source_url"] == official_url


def test_law_metadata_with_wrong_article_number_has_no_clickable_source():
    source = {
        "doc_id": "rag_documents/law-N0030014-32-1",
        "law_name": "性別平等工作法",
        "article_number": "32-1",
        "version": "N0030014@2023-08-16",
        "checked_at": "2026-11-20",
        "source_url": "https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=N0030014&flno=13",
    }
    assert v4.verified_law_url(source) is None


async def test_english_interface_adds_reply_language_instruction_only_when_asked():
    agent = agent_for([response(plan()), response(plan())])
    await run(agent)
    await run(agent, response_language="en")
    chinese, english = (call["messages"] for call in agent.client.chat.completions.calls)
    instruction = v4.RESPONSE_LANGUAGE_INSTRUCTIONS["en"]
    assert all(message["content"] != instruction for message in chinese)
    assert {"role": "system", "content": instruction} in english
    assert "verbatim" in instruction


async def test_english_interface_gets_english_fixed_reply():
    agent = agent_for([])
    result = await run(agent, user_message=CONTEXTLESS_SOURCE_REQUEST, response_language="en")
    payload = json.loads(result.reply)
    assert payload["reply"] == v4.FIXED_REPLY_TEXT["en"]["missing_prior_judgment"]
    assert payload["suggested_replies"] == v4.FIXED_REPLY_TEXT["en"]["missing_prior_suggestions"]
    assert agent.client.chat.completions.calls == []


async def test_unknown_response_language_is_rejected():
    with pytest.raises(AgentContractError):
        await run(agent_for([]), response_language="ja")


def test_english_clarification_is_valid_only_for_the_english_interface():
    draft = {
        "question": "Where did this take place?",
        "reason": "The location affects the next step.",
        "options": [{"label": "Workplace", "value": "Workplace"}],
        "selection_mode": "single",
        "max_selections": 1,
    }
    english = {"response_language": "en"}
    assert v4.QuestionV4.model_validate(draft, context=english).question == draft["question"]
    with pytest.raises(ValueError, match="written in Chinese"):
        v4.QuestionV4.model_validate(draft)
    with pytest.raises(ValueError, match="must contain words"):
        v4.QuestionV4.model_validate({**draft, "reason": "123"}, context=english)


@pytest.mark.parametrize("intent", ["support", "legal_direction"])
async def test_model_written_other_option_is_dropped_instead_of_failing_the_reply(intent):
    question = role_question("你")
    question["options"] = [
        {"label": "職場性騷擾", "value": "職場性騷擾"},
        {"label": "其他（請說明）", "value": "其他"},
    ]
    value = {
        **clarification_plan(),
        "understanding": understanding(intent=intent, sufficient=False),
        "question": question,
    }
    diagnostics = {}
    result = await run(agent_for([response(value)]), diagnostics=diagnostics)
    options = result.guidance["clarification"]["options"]
    assert [option["value"] for option in options] == ["職場性騷擾"]
    assert {
        "stage": "understanding",
        "field": "question.options",
        "reason": "reserved_option",
        "action": "discarded",
    } in diagnostics["metadata_validation"]


@pytest.mark.asyncio
async def test_legal_synthesis_without_a_query_still_retrieves_the_user_message():
    agent = agent_for(
        [
            response({**legal_plan(), "retrieval": None}),
            response(final_answer(answer_units=[{"text": "可參考條文。", "source_ids": []}])),
        ]
    )
    result = await run(agent, user_message="性騷擾的罰則是什麼")
    assert agent.rag.calls[0][0] == "性騷擾的罰則是什麼"
    assert result.guidance["execution"]["route"] == "understand_retrieve_answer"


def test_inline_markdown_lists_get_their_own_lines():
    from rag_core.agents.v4_contract import AnswerUnit

    unit = AnswerUnit(text="### 1. 內部申訴（職場） 1. **向雇主申訴**。 2. 期限 - 2 年。 - 3 年。")
    assert unit.text == "### 1. 內部申訴（職場）\n1. **向雇主申訴**。\n2. 期限\n- 2 年。\n- 3 年。"
    assert (
        AnswerUnit(text="section 2. applies; well - known").text
        == "section 2. applies; well - known"
    )


def test_skills_used_lists_chosen_skills_and_offered_buttons():
    def action(**value):
        return SimpleNamespace(public_dict=lambda: value)

    scripts = [
        SimpleNamespace(
            script_id="call_support",
            name="電話求助",
            actions=[action(action="tel", phone_number="113")],
        ),
        SimpleNamespace(
            script_id="official_website",
            name="官方網站入口",
            actions=[action(action="url", url="https://www.pthg.gov.tw/")],
        ),
        SimpleNamespace(script_id="evidence_tips", name="保存證據", actions=[]),
        SimpleNamespace(script_id="emotional_support", name="情緒支持", actions=[]),
    ]
    used = v4._skills_used(
        scripts, [{"action": "tel", "phone_number": "113"}], ["evidence_tips", "unknown"]
    )
    assert used == [
        {"id": "call_support", "name": "電話求助"},
        {"id": "evidence_tips", "name": "保存證據"},
    ]
    shared = [
        *scripts[:1],
        SimpleNamespace(
            script_id="immediate_safety",
            name="立即安全",
            actions=[action(action="tel", phone_number="113")],
        ),
    ]
    button = [{"action": "tel", "phone_number": "113"}]
    assert [s["id"] for s in v4._skills_used(shared, button)] == ["call_support"]
    assert [s["id"] for s in v4._skills_used(shared, button, ["immediate_safety"])] == [
        "immediate_safety"
    ]


@pytest.mark.asyncio
async def test_model_sees_every_enabled_skill_and_reports_its_choice(monkeypatch):
    from rag_core.core.scenario_scripts import ScenarioScript

    def skill(script_id, name, keyword):
        return ScenarioScript(script_id, name, True, 50, (keyword,), f"{name}的情境指引。", ())

    catalog = (
        skill("evidence_tips", "保存證據", "截圖"),
        skill("emotional_support", "情緒支持", "崩潰"),
    )
    monkeypatch.setattr(v4, "get_scenario_scripts", lambda *a, **k: catalog)
    agent = agent_for([response(plan(skill_ids=["evidence_tips", "not_a_skill"]))])
    result = await run(
        agent, runtime_config=fake_runtime_config(), user_message="他一直傳奇怪的訊息給我"
    )
    system = "\n".join(
        m["content"]
        for m in agent.client.chat.completions.calls[0]["messages"]
        if m["role"] == "system"
    )
    # Neither keyword is in the message, yet both skills are offered in full.
    assert "保存證據的情境指引" in system and "情緒支持的情境指引" in system
    assert result.guidance["skills"] == [{"id": "evidence_tips", "name": "保存證據"}]


def test_large_skill_catalogs_fall_back_to_keywords_plus_a_name_list():
    from rag_core.core import scenario_scripts as module

    big = "很長的指引。" * 400
    catalog = tuple(
        module.ScenarioScript(f"skill_{i}", f"技能{i}", True, 50, (f"詞{i}",), big, ())
        for i in range(5)
    )
    full, listed = module.select_skills_for_prompt(catalog, "我想問詞2")
    assert [s.script_id for s in full] == ["skill_2"]
    assert len(listed) == 4
    prompt = module.format_skill_prompt(full, listed)
    assert "skill_0：技能0" in prompt and prompt.count("很長的指引") > 1


def test_suggested_replies_drop_assistant_sentences_and_fall_back():
    from rag_core.agents.guided_v4 import clean_suggested_replies

    bad = ["我需要更多資訊才能協助您。", "如果您現在有危險，請立即撥打110或113。"]
    assert clean_suggested_replies(bad) == ["我想了解申訴管道", "我想先整理情況"]
    mixed = ["我想了解申訴管道。", "請您提供更多資訊", "發生在學校"]
    assert clean_suggested_replies(mixed) == ["我想了解申訴管道", "發生在學校"]


@pytest.mark.parametrize("streaming", [False, True])
async def test_malformed_plan_is_asked_for_again_before_anything_is_shown(streaming):
    # Seen with a real provider: the route flag nested inside understanding and
    # scope left out. The person used to get a server error for it.
    misnested = plan(understanding={**understanding(), "requires_synthesis": False})
    del misnested["understanding"]["scope"]
    valid = plan()
    agent = agent_for(
        [streamed(misnested), streamed(valid)]
        if streaming
        else [response(misnested), response(valid)]
    )
    displayed = []

    async def delta(text):
        displayed.append(text)

    result = await run(agent, on_reply_delta=delta if streaming else None)
    assert json.loads(result.reply)["reply"] == valid["answer_units"][0]["text"]
    assert len(agent.client.chat.completions.calls) == 2
    assert result.guidance["execution"]["model_calls"] == 2
    if streaming:
        assert "".join(displayed) == valid["answer_units"][0]["text"]


async def test_reply_cut_at_the_output_limit_is_asked_for_again():
    cut = response(plan())
    cut.choices[0].finish_reason = "length"
    agent = agent_for([cut, response(plan())])
    result = await run(agent)
    assert json.loads(result.reply)["reply"] == plan()["answer_units"][0]["text"]
    assert len(agent.client.chat.completions.calls) == 2


async def test_a_second_malformed_reply_is_not_asked_for_a_third_time():
    cut = response(plan())
    cut.choices[0].finish_reason = "length"
    agent = agent_for([cut, cut, response(plan())])
    with pytest.raises(v4.ModelOutputLimitError):
        await run(agent)
    assert len(agent.client.chat.completions.calls) == 2


async def test_output_is_capped_when_no_limit_is_configured():
    agent = agent_for([response(plan())])
    await run(agent, runtime_config=fake_runtime_config(max_tokens=0))
    assert agent.client.chat.completions.calls[0]["max_tokens"] == v4.DEFAULT_MAX_TOKENS


def test_a_repeated_retrieval_type_is_dropped_not_rejected():
    request = v4.RetrievalRequest.model_validate(
        {"query": "合成查詢", "data_types": ["law", "law", "remedy"]}, strict=True
    )
    assert request.data_types == ["law", "remedy"]


@pytest.mark.parametrize(
    "message", ["不確定", "我沒有任何線索。", "我不知道他是哪裡人，當時也沒有人看見。"]
)
async def test_no_follow_up_question_after_the_person_says_they_do_not_know(message):
    agent = agent_for([response(plan())])
    await run(
        agent,
        user_message=message,
        history=[
            {"role": "user", "content": "我在活動中被騷擾了。"},
            {"role": "assistant", "content": "請問對方的身分是？"},
        ],
    )
    call = agent.client.chat.completions.calls[0]
    branches = call["response_format"]["json_schema"]["schema"]["properties"]["plan"]["anyOf"]
    assert "#/$defs/ClarificationPlan" not in {branch["$ref"] for branch in branches}
    policy = next(
        json.loads(item["content"])["request_policy"]
        for item in call["messages"]
        if item["role"] == "system" and item["content"].startswith('{"request_policy"')
    )
    assert policy["auto_clarify"] is False


async def test_first_message_saying_i_do_not_know_can_still_be_clarified():
    agent = agent_for([response(plan())])
    await run(agent, user_message="不確定")
    branches = agent.client.chat.completions.calls[0]["response_format"]["json_schema"]["schema"][
        "properties"
    ]["plan"]["anyOf"]
    assert "#/$defs/ClarificationPlan" in {branch["$ref"] for branch in branches}


async def test_model_is_given_the_checked_contact_numbers():
    agent = agent_for([response(plan())])
    await run(agent)
    system = "\n".join(
        item["content"]
        for item in agent.client.chat.completions.calls[0]["messages"]
        if item["role"] == "system"
    )
    assert "屏東縣政府社會處婦幼科：08-7320415 轉 5329" in system
    assert "屏東縣政府勞動暨青年發展處：08-7558048" in system


async def test_a_reply_that_streams_only_whitespace_is_abandoned_and_asked_for_again(monkeypatch):
    monkeypatch.setattr(v4, "MAX_BLANK_RUN", 50)
    runaway = Stream(
        [chunk('{"plan":{"understanding":'), *[chunk(" \u200b" * 10) for _ in range(10)]]
    )
    agent = agent_for([runaway, streamed(plan())])

    async def delta(_text):
        pass

    result = await run(agent, on_reply_delta=delta)
    assert json.loads(result.reply)["reply"] == plan()["answer_units"][0]["text"]
    assert runaway.closed
    assert len(agent.client.chat.completions.calls) == 2
