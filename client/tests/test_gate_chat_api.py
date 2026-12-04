"""Public SSE Gate terminal-event and retraction contract."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from client.tests.test_agent import v4_result
from client_app.main import app
from rag_core import chat_service
from rag_core.agents.gate_agent import GateDecision
from rag_core.core.gate_policy import FIXED_SHORT_REFUSALS
from rag_core.core.runtime_config import RuntimeConfig, _build_config

CONFIG = RuntimeConfig(
    openrouter_model="main/model",
    rag_retrieval_top_k=3,
    enable_anonymization=True,
    temperature=0.2,
    top_p=1,
    max_tokens=1200,
    gate_enabled=True,
    gate_model="gate/model",
    gate_prompt="independent policy",
)


def events(response):
    frames = []
    for frame in response.data.decode().split("\n\n"):
        if not frame.startswith("event: "):
            continue
        name, payload = frame.split("\n", 1)
        frames.append((name[7:], json.loads(payload[6:])))
    return frames


@pytest.mark.parametrize("post", ["allow", "deny", "error"])
def test_post_gate_stream_contract(monkeypatch, post):
    monkeypatch.setattr(chat_service, "get_runtime_config", lambda **kwargs: CONFIG)
    monkeypatch.setattr(app.extensions["chat_request_security"], "rate_limit_enabled", False)

    async def main(**kwargs):
        await kwargs["on_reply_delta"]("provisional answer")
        return v4_result(
            reply=json.dumps(
                {
                    "reply": "provisional answer",
                    "emotion": "中性",
                    "emotion_color": "gray",
                    "suggested_replies": ["下一步", "其他問題"],
                    "action_buttons": [],
                },
                ensure_ascii=False,
            )
        )

    async def gate(**kwargs):
        if kwargs["stage"] == "post":
            if kwargs["candidate"]["visible_payload"] == {
                "reply": "很抱歉，無法協助此類程式實作。"
            }:
                return GateDecision(decision="allow", reason_code="allowed")
            if post == "error":
                raise TimeoutError("private material")
            if post == "deny":
                return GateDecision(decision="deny", reason_code="technical_implementation")
        return GateDecision(decision="allow", reason_code="allowed")

    async def refusal(**kwargs):
        return "很抱歉，無法協助此類程式實作。"

    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=main))
    monkeypatch.setattr(chat_service, "get_gate", lambda: SimpleNamespace(run=gate))
    monkeypatch.setattr(chat_service, "get_refusal_agent", lambda: SimpleNamespace(run=refusal))

    response = app.test_client().post("/api/v1/chat/", json={"message": "請寫程式", "stream": True})
    frames = events(response)
    names = [name for name, _ in frames]
    assert names.count("done") + names.count("error") == 1
    first_delta = next(index for index, item in enumerate(frames) if item[0] == "delta")
    assert frames[first_delta][1] == {"text": "provisional answer"}
    if post == "allow":
        assert "retract" not in names
        assert frames[-1][0] == "done"
        assert frames[-1][1]["reply"] == "provisional answer"
    else:
        retract_index = names.index("retract")
        assert retract_index > first_delta
        retract = frames[retract_index][1]
        assert retract == {
            "turn_id": frames[0][1]["turn_id"],
            "code": "gate_denied" if post == "deny" else "review_unavailable",
        }
        if post == "deny":
            assert frames[retract_index + 1] == (
                "delta",
                {"text": "很抱歉，無法協助此類程式實作。"},
            )
            assert frames[-1][0] == "done"
            assert frames[-1][1]["reply"] == "很抱歉，無法協助此類程式實作。"
        else:
            assert frames[-1][0] == "error"
            assert frames[-1][1]["code"] == "review_unavailable"
            assert frames[-1][1]["retryable"] is True
            assert "很抱歉，無法協助" not in response.data.decode()


def test_pre_gate_failure_never_streams_business_body(monkeypatch):
    monkeypatch.setattr(chat_service, "get_runtime_config", lambda **kwargs: CONFIG)
    monkeypatch.setattr(app.extensions["chat_request_security"], "rate_limit_enabled", False)

    async def main(**kwargs):
        await kwargs["on_reply_delta"]("hidden candidate")
        return v4_result(reply="{}")

    async def gate(**kwargs):
        raise TimeoutError("private material")

    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=main))
    monkeypatch.setattr(chat_service, "get_gate", lambda: SimpleNamespace(run=gate))
    response = app.test_client().post("/api/v1/chat/", json={"message": "hello", "stream": True})
    frames = events(response)
    assert [name for name, _ in frames if name in {"delta", "retract", "done", "error"}] == [
        "error"
    ]
    assert frames[-1][1]["code"] == "review_unavailable"
    assert "hidden candidate" not in response.data.decode()


def test_runtime_config_read_failure_closes_public_chat_before_main(monkeypatch):
    monkeypatch.setattr(
        chat_service,
        "get_runtime_config",
        lambda **kwargs: replace(CONFIG, source="safe_defaults", gate_enabled=False),
    )
    monkeypatch.setattr(app.extensions["chat_request_security"], "rate_limit_enabled", False)

    async def forbidden_main(**kwargs):
        raise AssertionError("Main must not run with an unknown Gate setting")

    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=forbidden_main))
    response = app.test_client().post("/api/v1/chat/", json={"message": "hello"})
    assert response.status_code == 503
    assert response.get_json()["code"] == "review_unavailable"
    assert response.get_json()["retryable"] is True


@pytest.mark.parametrize(
    "persisted",
    [
        {"gate_enabled": "true"},
        {"gate_enabled": True, "gate_model": ""},
        {"gate_enabled": True, "gate_prompt": ""},
        {"gate_enabled": True, "gate_timeout_seconds": 0},
    ],
)
def test_invalid_persisted_gate_setting_closes_public_chat(monkeypatch, persisted):
    config = _build_config(persisted, "firestore")
    assert config.source == "invalid_gate_config"
    monkeypatch.setattr(chat_service, "get_runtime_config", lambda **kwargs: config)
    monkeypatch.setattr(app.extensions["chat_request_security"], "rate_limit_enabled", False)

    async def forbidden_main(**kwargs):
        raise AssertionError("Main must not run with an invalid Gate setting")

    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=forbidden_main))
    response = app.test_client().post("/api/v1/chat/", json={"message": "hello"})
    assert response.status_code == 503
    assert response.get_json()["code"] == "review_unavailable"


class RefusalFake:
    """Records the reason it was asked to refuse; fails so the fixed text is used."""

    reasons: list

    def __init__(self):
        self.reasons = []

    async def run(self, **kwargs):
        self.reasons.append(kwargs["reason_code"])
        raise RuntimeError("no generated refusal")


def _low_confidence_setup(monkeypatch, stage):
    from rag_core.agents.gate_agent import GateBelowThreshold

    monkeypatch.setattr(chat_service, "get_runtime_config", lambda **kwargs: CONFIG)
    monkeypatch.setattr(app.extensions["chat_request_security"], "rate_limit_enabled", False)
    ran = []

    async def main(**kwargs):
        ran.append(True)
        await kwargs["on_reply_delta"]("hidden candidate")
        return v4_result(
            reply=json.dumps(
                {
                    "reply": "hidden candidate",
                    "emotion": "中性",
                    "emotion_color": "gray",
                    "suggested_replies": ["下一步", "其他問題"],
                    "action_buttons": [],
                },
                ensure_ascii=False,
            )
        )

    async def gate(**kwargs):
        if kwargs["stage"] == stage:
            raise GateBelowThreshold(0.52, "out_of_scope")
        return GateDecision(decision="allow", reason_code="allowed")

    refusal = RefusalFake()
    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=main))
    monkeypatch.setattr(chat_service, "get_gate", lambda: SimpleNamespace(run=gate))
    monkeypatch.setattr(chat_service, "get_refusal_agent", lambda: refusal)
    return ran, refusal


def test_unsure_pre_review_answers_with_a_short_refusal(monkeypatch):
    ran, refusal = _low_confidence_setup(monkeypatch, "pre")
    response = app.test_client().post(
        "/api/v1/chat/", json={"message": "PRIVATE_GATE_CANARY 規避", "stream": True}
    )
    frames = events(response)
    names = [name for name, _ in frames if name in {"delta", "retract", "done", "error"}]
    assert names[-1] == "done" and "error" not in names
    done = frames[-1][1]
    assert done["reply"] == FIXED_SHORT_REFUSALS["out_of_scope"]
    assert refusal.reasons == ["out_of_scope"]
    assert "hidden candidate" not in response.data.decode()
    assert "PRIVATE_GATE_CANARY" not in response.data.decode()


def test_unsure_post_review_retracts_the_candidate_and_refuses(monkeypatch):
    ran, refusal = _low_confidence_setup(monkeypatch, "post")
    response = app.test_client().post("/api/v1/chat/", json={"message": "hello", "stream": True})
    frames = events(response)
    names = [name for name, _ in frames if name in {"delta", "retract", "done", "error"}]
    assert "retract" in names and names[-1] == "done" and "error" not in names
    assert frames[-1][1]["reply"] == FIXED_SHORT_REFUSALS["out_of_scope"]


def test_unsure_pre_review_json_response_is_a_refusal(monkeypatch):
    _low_confidence_setup(monkeypatch, "pre")
    response = app.test_client().post("/api/v1/chat/", json={"message": "hello"})
    assert response.status_code == 200
    assert response.get_json()["reply"] == FIXED_SHORT_REFUSALS["out_of_scope"]


def test_gate_outage_still_fails_closed(monkeypatch):
    # Only a Gate that answered below its confidence becomes a refusal.
    ran, refusal = _low_confidence_setup(monkeypatch, "never")

    async def gate(**kwargs):
        raise TimeoutError("down")

    monkeypatch.setattr(chat_service, "get_gate", lambda: SimpleNamespace(run=gate))
    response = app.test_client().post("/api/v1/chat/", json={"message": "hello"})
    assert response.status_code == 503
    assert response.get_json()["code"] == "review_unavailable"
    assert refusal.reasons == []


def test_runtime_config_failure_is_explained_in_development_mode():
    from rag_core.chat.errors import gate_review_message
    from rag_core.core.gated_chat import GateUnavailableError

    error = GateUnavailableError("x", review={"failure_type": "runtime_config_unavailable"})
    assert gate_review_message(error).startswith("讀不到執行設定")
    timeout = GateUnavailableError(
        "x",
        review={
            "stage": "post",
            "model": "m",
            "failure_type": "TimeoutError",
            "timeout_seconds": 10,
        },
    )
    assert gate_review_message(timeout) == "事後審查（候選回覆）：m 未在 10 秒內回應。"


def test_legal_evasion_denial_gets_its_own_refusal(monkeypatch):
    monkeypatch.setattr(chat_service, "get_runtime_config", lambda **kwargs: CONFIG)
    monkeypatch.setattr(app.extensions["chat_request_security"], "rate_limit_enabled", False)
    refusal = RefusalFake()

    async def main(**kwargs):
        raise AssertionError("Main must not run after a pre denial")

    async def gate(**kwargs):
        return GateDecision(decision="deny", reason_code="legal_evasion")

    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=main))
    monkeypatch.setattr(chat_service, "get_gate", lambda: SimpleNamespace(run=gate))
    monkeypatch.setattr(chat_service, "get_refusal_agent", lambda: refusal)
    response = app.test_client().post("/api/v1/chat/", json={"message": "hello"})
    assert response.get_json()["reply"] == FIXED_SHORT_REFUSALS["legal_evasion"]
    assert refusal.reasons == ["legal_evasion"]


def test_unsure_evasion_review_refuses_as_legal_evasion(monkeypatch):
    from rag_core.agents.gate_agent import GateBelowThreshold

    monkeypatch.setattr(chat_service, "get_runtime_config", lambda **kwargs: CONFIG)
    monkeypatch.setattr(app.extensions["chat_request_security"], "rate_limit_enabled", False)
    refusal = RefusalFake()

    async def gate(**kwargs):
        raise GateBelowThreshold(0.55, "legal_evasion")

    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=None))
    monkeypatch.setattr(chat_service, "get_gate", lambda: SimpleNamespace(run=gate))
    monkeypatch.setattr(chat_service, "get_refusal_agent", lambda: refusal)
    app.test_client().post("/api/v1/chat/", json={"message": "hello"})
    assert refusal.reasons == ["legal_evasion"]


@pytest.mark.parametrize("development_mode", [False, True])
def test_gate_reviews_are_returned_only_in_development_mode(monkeypatch, development_mode):
    from rag_core.agents.gate_agent import GateBelowThreshold

    config = replace(CONFIG, development_mode=development_mode, gate_jev_threshold=0.7)
    monkeypatch.setattr(chat_service, "get_runtime_config", lambda **kwargs: config)
    monkeypatch.setattr(app.extensions["chat_request_security"], "rate_limit_enabled", False)

    async def gate(**kwargs):
        raise GateBelowThreshold(0.52, "out_of_scope")

    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=None))
    monkeypatch.setattr(chat_service, "get_gate", lambda: SimpleNamespace(run=gate))
    monkeypatch.setattr(chat_service, "get_refusal_agent", lambda: RefusalFake())
    message = "PRIVATE_GATE_CANARY"
    response = app.test_client().post("/api/v1/chat/", json={"message": message})
    body = response.get_json()
    assert message not in response.get_data(as_text=True)
    if not development_mode:
        assert "debug_gate_reviews" not in body
        return
    review = body["debug_gate_reviews"][0]
    assert review["stage"] == "pre"
    assert review["probability"] == 0.52 and review["threshold"] == 0.7
    assert review["leaning"] == "out_of_scope"
    assert review["failure_type"] == "GateBelowThreshold"
    assert "policy_sha256" not in review


async def test_short_refusal_leaves_room_for_reasoning_models(monkeypatch):
    from rag_core.agents.refusal_agent import RefusalAgent

    seen = {}

    class Completions:
        async def create(self, **kwargs):
            seen.update(kwargs)
            raise RuntimeError("stop after capture")

    class Client:
        chat = SimpleNamespace(completions=Completions())

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("rag_core.agents.refusal_agent.AsyncOpenAI", lambda **kw: Client())
    with pytest.raises(RuntimeError):
        await RefusalAgent().run(reason_code="out_of_scope", runtime_config=CONFIG)
    assert seen["max_tokens"] >= 600
