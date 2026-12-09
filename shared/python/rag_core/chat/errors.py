"""Map agent, upstream and validation failures to safe HTTP error responses."""

import uuid

from flask import g, jsonify
from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    UnprocessableEntityError,
)
from pydantic import ValidationError

from rag_core.agents.openrouter_agent import AgentContractError
from rag_core.core.agent_errors import ModelOutputLimitError
from rag_core.core.config import get_settings
from rag_core.core.gated_chat import GateUnavailableError
from rag_core.core.logger import get_logger
from rag_core.core.name_ner import NameNerUnavailable
from rag_core.rag.base import RAGUnavailableError

logger = get_logger(__name__)


_TRANSIENT_UPSTREAM_ERRORS = (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
    ConnectionError,
    TimeoutError,
)


_PERMANENT_UPSTREAM_ERRORS = (
    AuthenticationError,
    BadRequestError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableEntityError,
)


_RETRYABLE_AGENT_ERRORS = (AgentContractError, *_TRANSIENT_UPSTREAM_ERRORS)


def image_upload_disabled_error():
    return (
        jsonify(
            {
                "code": "image_upload_disabled",
                "detail": "Image upload is disabled",
                "retryable": False,
            }
        ),
        422,
    )


def service_error(
    runtime_config,
    exc: Exception,
    *,
    code: str,
    detail: str,
    retryable: bool,
    status_code: int,
    error_id: str | None = None,
):
    """Log a category only: chat requests carry private case text, even in development."""
    error_message = type(exc).__name__
    safe = exc.safe_diagnostics if isinstance(exc, AgentContractError) else {}
    logger.error(
        "Chat request failed [%s]: %s: %s%s",
        code,
        type(exc).__name__,
        error_message,
        # Only the allow-listed stage/reason codes, never exception or model text.
        f" ({', '.join(f'{key}={value}' for key, value in safe.items())})" if safe else "",
        extra={
            "event": "chat_request_failed",
            "error_code": code,
            "error_type": type(exc).__name__,
            "error_message": error_message,
            "http_status": status_code,
            "retryable": retryable,
            **safe,
            **({"error_id": error_id} if error_id else {}),
        },
    )
    payload = {"code": code, "detail": detail, "retryable": retryable}
    if isinstance(exc, GateUnavailableError) and (
        getattr(runtime_config, "development_mode", False)
        # The safe fallback forces developer mode off, so explain it in local development.
        or (
            (exc.review or {}).get("failure_type") == "runtime_config_unavailable"
            and get_settings().environment == "development"
        )
    ):
        payload["debug_message"] = gate_review_message(exc)
    if error_id:
        payload["error_id"] = error_id
    return jsonify(payload), status_code


_GATE_STAGES = {"pre": "事前審查（使用者輸入）", "post": "事後審查（候選回覆）"}
_GATE_LEANINGS = {
    "allowed": "允許",
    "technical_implementation": "技術實作",
    "legal_evasion": "規避法律",
    "out_of_scope": "超出服務範圍",
}


def gate_review_message(exc: GateUnavailableError) -> str:
    """Development-only explanation built from category fields, never request text."""
    review = exc.review or {}
    failure = review.get("failure_type")
    if failure == "runtime_config_unavailable":
        return "讀不到執行設定（Firestore 逾時或無法連線），為安全起見暫停回覆。"
    if not review.get("stage"):
        return f"審查流程中止：{exc}"
    stage = _GATE_STAGES.get(review["stage"], review["stage"])
    model = review.get("model", "")
    probability = review.get("probability")
    if failure == "GateBelowThreshold" and isinstance(probability, int | float):
        leaning = _GATE_LEANINGS.get(review.get("leaning"), review.get("leaning") or "未知")
        return (
            f"{stage}：{model} 判斷信心 {probability:.0%}，低於門檻 "
            f"{review.get('threshold', 0):.0%}（傾向：{leaning}）。"
        )
    if failure == "TimeoutError":
        return f"{stage}：{model} 未在 {review.get('timeout_seconds', '?')} 秒內回應。"
    return f"{stage}：{model} 呼叫失敗（{failure or '未知錯誤'}）。"


def retryable_error(runtime_config, exc: Exception):
    return service_error(
        runtime_config,
        exc,
        code="upstream_invalid_response",
        detail="伺服器回傳錯誤，正在重試中",
        retryable=True,
        status_code=502,
    )


def request_validation_error(exc: ValidationError):
    errors = [
        {
            "field": ".".join(str(part) for part in error["loc"]),
            "message": error["msg"],
            "type": error["type"],
        }
        for error in exc.errors()
    ]
    return (
        jsonify(
            {
                "code": "invalid_request",
                "detail": "Invalid request payload",
                "errors": errors,
                "retryable": False,
            }
        ),
        422,
    )


def agent_error(runtime_config, exc: Exception):
    """Use the same diagnostic codes for JSON and streaming requests."""
    if isinstance(exc, ValidationError):
        return retryable_error(runtime_config, exc)
    if isinstance(exc, GateUnavailableError):
        return service_error(
            runtime_config,
            exc,
            code="review_unavailable",
            detail="內容審查暫時無法完成，請重試",
            retryable=True,
            status_code=503,
        )
    if isinstance(exc, NameNerUnavailable):
        # Fail closed: never send unmasked text to the model when NER is mandatory.
        return service_error(
            runtime_config,
            exc,
            code="privacy_unavailable",
            detail="隱私保護元件暫時無法使用，為保護您的資料暫停回覆",
            retryable=True,
            status_code=503,
        )
    if isinstance(exc, ModelOutputLimitError):
        return service_error(
            runtime_config,
            exc,
            code="model_output_limit",
            detail="模型輸出達到長度上限，請提高輸出預算後再測試"
            if getattr(g, "admin_diagnostic", False)
            else "模型回覆因輸出長度限制而未完成，請縮小問題範圍後再試",
            retryable=False,
            status_code=502,
        )
    if isinstance(exc, RAGUnavailableError):
        return service_error(
            runtime_config,
            exc,
            code="rag_unavailable",
            detail="檢索服務暫時無法使用，請稍後再試",
            retryable=True,
            status_code=503,
        )
    if isinstance(exc, _RETRYABLE_AGENT_ERRORS):
        return retryable_error(runtime_config, exc)
    if isinstance(exc, _PERMANENT_UPSTREAM_ERRORS):
        return service_error(
            runtime_config,
            exc,
            code="upstream_request_rejected",
            detail="AI 服務目前無法處理此請求",
            retryable=False,
            status_code=502,
        )
    return service_error(
        runtime_config,
        exc,
        code="internal_error",
        detail="伺服器無法完成請求",
        retryable=False,
        status_code=500,
        error_id=uuid.uuid4().hex,
    )
