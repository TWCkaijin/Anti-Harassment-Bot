"""Machine-to-machine access to the same v4 inference route the client uses."""

import hashlib
import hmac
import re

from flask import Blueprint, jsonify, request

from rag_core.chat_service import chat
from rag_core.core.security import ProcessLocalSlidingWindowRateLimiter


def evaluation_blueprint(key_digest: str, requests: int, window_seconds: int) -> Blueprint:
    bp = Blueprint("evaluation", __name__)
    # Both URL aliases share the evaluator's quota, independent of source IP.
    limiter = ProcessLocalSlidingWindowRateLimiter(requests, window_seconds)

    @bp.post("/chat", strict_slashes=False)
    def evaluate():
        if not re.fullmatch(r"[0-9a-f]{64}", key_digest):
            return jsonify(code="evaluation_disabled", detail="Evaluation is disabled"), 404
        authorization = request.headers.get("Authorization", "")
        scheme, _, token = authorization.partition(" ")
        if (
            scheme.lower() != "bearer"
            or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token)
            or not hmac.compare_digest(
                hashlib.sha256(token.encode("ascii")).hexdigest(), key_digest
            )
        ):
            return (
                jsonify(code="evaluation_unauthorized", detail="Invalid evaluation credential"),
                401,
                {"WWW-Authenticate": 'Bearer realm="evaluation"'},
            )
        decision = limiter.check("evaluator")
        if not decision.allowed:
            return (
                jsonify(code="rate_limited", detail="Too many evaluation requests", retryable=True),
                429,
                {"Retry-After": str(decision.retry_after_seconds)},
            )
        return chat()

    @bp.after_request
    def prevent_caching(response):
        response.cache_control.no_store = True
        return response

    return bp
