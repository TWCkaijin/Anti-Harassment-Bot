"""Evaluator transport and isolation from the browser and administrator entry points."""

import hashlib
import secrets
from types import SimpleNamespace

import pytest

from client.tests.test_agent import fake_runtime_config, v4_result
from client_app import main
from rag_core import chat_service

EVAL = "/api/v1/eval/chat"
DIRECT = "/v1/eval/chat"


@pytest.fixture
def evaluator(monkeypatch):
    token = secrets.token_urlsafe(32)
    monkeypatch.setattr(
        main.settings, "evaluation_api_key_sha256", hashlib.sha256(token.encode()).hexdigest()
    )
    monkeypatch.setattr(main.settings, "chat_app_check_enabled", True)
    monkeypatch.setattr(main.settings, "chat_rate_limit_requests", 2)
    return main.create_app().test_client(), {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("digest", ["", "not-a-digest"])
def test_unconfigured_evaluation_is_disabled(monkeypatch, digest):
    monkeypatch.setattr(main.settings, "evaluation_api_key_sha256", digest)
    response = main.create_app().test_client().post(EVAL, json={"message": "hello"})
    assert (response.status_code, response.json["code"]) == (404, "evaluation_disabled")


def test_evaluator_credentials_are_scoped_to_the_client_evaluation_route(evaluator):
    client, headers = evaluator
    assert client.post(EVAL).status_code == 401
    assert client.post(DIRECT, headers={"X-Firebase-AppCheck": "example"}).status_code == 401
    wrong = client.post(EVAL, headers={"Authorization": f"Bearer {secrets.token_urlsafe(32)}"})
    assert wrong.status_code == 401
    assert wrong.headers["WWW-Authenticate"].startswith("Bearer ")
    assert client.post("/api/v1/chat/", headers=headers).status_code == 401


def test_both_aliases_use_v4_validation_and_share_a_quota(evaluator):
    client, headers = evaluator
    for path in (EVAL, DIRECT):
        response = client.post(
            path, headers=headers, json={"message": "hello", "contract_version": 2}
        )
        assert (response.status_code, response.json["code"]) == (422, "invalid_request")
    limited = client.post(EVAL, headers=headers, json={"message": "hello"})
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0


def test_authorized_evaluation_runs_shared_json_and_sse_pipeline(evaluator, monkeypatch):
    client, headers = evaluator
    monkeypatch.setattr(chat_service, "get_runtime_config", fake_runtime_config)

    async def answer(**kwargs):
        assert kwargs["user_message"] == "合成驗收"
        return v4_result(
            reply='{"reply":"已收到合成驗收","emotion":"中性","emotion_color":"gray","suggested_replies":["繼續","結束"]}'
        )

    monkeypatch.setattr(chat_service, "get_agent", lambda: SimpleNamespace(run=answer))
    payload = {"message": "合成驗收", "contract_version": 4}
    response = client.post(EVAL, headers=headers, json=payload)
    assert response.status_code == 200
    assert response.json["reply"] == "已收到合成驗收"
    assert response.cache_control.no_store

    stream = client.post(DIRECT, headers=headers, json={**payload, "stream": True})
    assert stream.status_code == 200
    assert stream.mimetype == "text/event-stream"
    assert "event: done" in stream.get_data(as_text=True)
    assert stream.cache_control.no_store
