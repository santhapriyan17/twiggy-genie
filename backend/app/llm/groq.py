"""Groq adapter (official `groq` SDK, async client). Returns a Pydantic-validated Intent or raises LLMError.

The model only extracts intent: no tools are declared, so it cannot execute anything, and it receives only the
sanitised user turns plus the shared system instruction. Output is requested as strict JSON Schema (constrained
decoding); if the account or model rejects strict mode, the adapter switches once to JSON-object mode. Either way
the reply is validated against the full Intent model, so invalid output is never accepted.

Free-tier protection: the SDK's own retries are off, 429 and auth failures are never retried, and a process-wide
circuit breaker stops calling Groq for a cool-down after quota, auth or model errors. While it is open the
FallbackLLM serves the deterministic extractor and labels the turn accordingly.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from typing import Any

from pydantic import ValidationError

from app.genie.intent import Intent
from app.llm.base import ChatTurn, LLMError, LLMResult
from app.llm.prompt import SYSTEM_INSTRUCTION
from app.llm.sanitize import sanitize_history

log = logging.getLogger("twiggy.llm.groq")

MAX_COMPLETION_TOKENS = 1024  # reasoning + JSON; an Intent is ~100 tokens
RETRYABLE = {"timeout", "network", "provider_error"}  # never rate_limited, auth or invalid_model
# Cool-down (seconds) per failure kind before Groq is tried again.
BREAKER_SECONDS = {"rate_limited": 60.0, "auth": 600.0, "invalid_model": 600.0}
_UNSUPPORTED = {"default", "title", "maxLength", "minLength", "maximum", "minimum", "maxItems", "minItems"}


def _nullable(prop: dict[str, Any]) -> dict[str, Any]:
    """Allow null for a property. The model sometimes writes null for an empty list or an unset flag; Groq rejects
    that server-side unless the schema allows it. Nulls are dropped before validation, so the field's default
    applies (measured: 7 of 40 live eval turns failed on `"allergens": null` before this)."""
    if prop.get("type") == "null" or any(o.get("type") == "null" for o in prop.get("anyOf", [])):
        return prop
    desc = prop.pop("description", None)
    out: dict[str, Any] = {"anyOf": prop["anyOf"] + [{"type": "null"}]} if "anyOf" in prop else \
        {"anyOf": [prop, {"type": "null"}]}
    if desc:
        out["description"] = desc
    return out


def strict_schema() -> dict[str, Any]:
    """Intent schema in the form strict mode accepts: every property required (and nullable), no extra
    properties, defaults and numeric/length bounds removed (Pydantic still enforces them afterwards)."""

    def clean(node: Any) -> Any:
        if isinstance(node, dict):
            out = {k: clean(v) for k, v in node.items() if k not in _UNSUPPORTED}
            if out.get("type") == "object" and "properties" in out:
                out["properties"] = {k: _nullable(v) for k, v in out["properties"].items()}
                out["required"] = list(out["properties"])
                out["additionalProperties"] = False
            return out
        if isinstance(node, list):
            return [clean(v) for v in node]
        return node

    return clean(copy.deepcopy(Intent.model_json_schema()))


# Near-miss action labels mapped to the schema's names before validation (measured 27 Dec: gpt-oss-20b answered
# "replace the paneer with something less spicy" with action "replace", which strict mode rejected, so a correct
# reading fell back to the rule-based extractor). Only the label changes; every handler still runs its own checks,
# and any other unknown label still fails validation and falls back as before.
ACTION_ALIASES = {"replace": "swap", "substitute": "swap", "exchange": "swap", "change_item": "swap",
                  "add": "order", "add_to_cart": "order", "search": "order", "delete": "remove",
                  "remove_item": "remove", "update_quantity": "set_quantity", "change_quantity": "set_quantity",
                  "view_cart": "show_cart", "cart": "show_cart", "track": "track_order", "status": "track_order"}


def parse_intent(content: str | None) -> Intent:
    """Validate the model's JSON against the full Intent model. Null values mean 'not set' and take the default."""
    if not content:
        raise LLMError("Groq returned no content", "invalid_output")
    try:
        data = json.loads(content)
        if isinstance(data, dict):
            data = {k: v for k, v in data.items() if v is not None}
            if isinstance(data.get("action"), str):
                data["action"] = ACTION_ALIASES.get(data["action"].strip().lower(), data["action"])
        return Intent.model_validate(data)
    except (ValueError, ValidationError) as exc:  # json.JSONDecodeError is a ValueError
        raise LLMError("Groq output did not match the intent schema", "invalid_output") from exc


def _failed_generation(exc: BaseException) -> str | None:
    """Groq returns the rejected JSON in the error body ('failed_generation'); it is re-validated locally."""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict) and isinstance(err.get("failed_generation"), str):
            return err["failed_generation"]
    return None


class CircuitBreaker:
    """Process-local breaker (one instance per Railway service, so no shared store is needed)."""

    def __init__(self) -> None:
        self.open_until = 0.0
        self.reason = ""

    def check(self) -> None:
        if time.monotonic() < self.open_until:
            raise LLMError(f"Groq paused after {self.reason}", "circuit_open")

    def trip(self, kind: str, retry_after: float | None = None) -> None:
        seconds = retry_after if retry_after and retry_after > 0 else BREAKER_SECONDS.get(kind)
        if seconds:
            self.open_until = time.monotonic() + min(seconds, 3600.0)
            self.reason = kind
            log.warning("Groq circuit open for %.0fs after %s", seconds, kind)

    def reset(self) -> None:
        self.open_until, self.reason = 0.0, ""


BREAKER = CircuitBreaker()


def classify(exc: BaseException) -> str:
    import groq

    if isinstance(exc, (TimeoutError, groq.APITimeoutError)):
        return "timeout"
    if isinstance(exc, groq.APIConnectionError):
        return "network"
    if isinstance(exc, (groq.AuthenticationError, groq.PermissionDeniedError)):
        return "auth"
    if isinstance(exc, groq.RateLimitError):
        return "rate_limited"
    if isinstance(exc, groq.NotFoundError):
        return "invalid_model"
    if isinstance(exc, groq.BadRequestError):
        text = str(exc).lower()
        if "model" in text and ("not found" in text or "does not exist" in text or "decommissioned" in text):
            return "invalid_model"
        if "json_validate_failed" in text or "failed to generate json" in text:
            return "invalid_output"
        if "response_format" in text or "json_schema" in text or "strict" in text:
            return "schema_unsupported"
        return "bad_request"
    return "provider_error"


def _retry_after(exc: BaseException) -> float | None:
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    try:
        return float(headers.get("retry-after")) if headers.get("retry-after") else None
    except (TypeError, ValueError):
        return None


class GroqClient:
    provider = "groq"

    def __init__(self, api_key: str, model: str, timeout_s: float, max_retries: int = 0,
                 breaker: CircuitBreaker = BREAKER) -> None:
        if not api_key or not model:
            raise LLMError("GROQ_API_KEY and GROQ_MODEL must both be set", "not_configured")
        from groq import AsyncGroq

        # SDK retries off: retries are decided here so 429s never burn extra quota.
        self._client = AsyncGroq(api_key=api_key, timeout=timeout_s, max_retries=0)
        self.model = model
        self._timeout = timeout_s
        self._retries = max_retries
        self._breaker = breaker
        self._strict = True

    def _request(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        if self._strict:
            fmt: dict[str, Any] = {"type": "json_schema",
                                   "json_schema": {"name": "intent", "strict": True, "schema": strict_schema()}}
        else:
            fmt = {"type": "json_object"}
            messages = [{"role": "system", "content": SYSTEM_INSTRUCTION + " JSON schema: "
                         + json.dumps(Intent.model_json_schema(), separators=(",", ":"))}] + messages[1:]
        return {"model": self.model, "messages": messages, "temperature": 0, "response_format": fmt,
                "max_completion_tokens": MAX_COMPLETION_TOKENS, "reasoning_effort": "low",
                "include_reasoning": False}

    async def extract_intent(self, turns: list[ChatTurn]) -> LLMResult:
        self._breaker.check()
        safe = sanitize_history(turns)
        messages = [{"role": "system", "content": SYSTEM_INSTRUCTION}] + [
            {"role": "user" if t.role == "user" else "assistant", "content": t.text} for t in safe]
        start = time.perf_counter()
        attempt = 0
        while True:
            try:
                response = await asyncio.wait_for(
                    self._client.chat.completions.create(**self._request(messages)), timeout=self._timeout)
                break
            except Exception as exc:  # classified below; message text is never logged (may echo the prompt)
                kind = classify(exc)
                if kind == "invalid_output" and (salvaged := _failed_generation(exc)) is not None:
                    # No second request: the rejected JSON is checked against the full Intent model here.
                    intent = parse_intent(salvaged)
                    return LLMResult(intent, self.provider, self.model, 0, 0, (time.perf_counter() - start) * 1000)
                if kind == "schema_unsupported" and self._strict:
                    log.warning("Groq rejected strict JSON Schema for %s; using JSON-object mode", self.model)
                    self._strict = False
                    continue
                if kind in RETRYABLE and attempt < self._retries:
                    attempt += 1
                    await asyncio.sleep(0.5 * attempt)
                    continue
                self._breaker.trip(kind, _retry_after(exc) if kind == "rate_limited" else None)
                raise LLMError(f"Groq request failed: {type(exc).__name__}", kind) from exc
        latency = (time.perf_counter() - start) * 1000
        choices = getattr(response, "choices", None) or []
        content = getattr(getattr(choices[0], "message", None), "content", None) if choices else None
        intent = parse_intent(content)
        usage = getattr(response, "usage", None)
        return LLMResult(intent, self.provider, getattr(response, "model", None) or self.model,
                         int(getattr(usage, "prompt_tokens", 0) or 0),
                         int(getattr(usage, "completion_tokens", 0) or 0), latency)
