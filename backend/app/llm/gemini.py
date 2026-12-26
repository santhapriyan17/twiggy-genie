"""Gemini adapter (official Google Gen AI SDK). Returns a Pydantic-validated Intent or raises LLMError.

The model is used for structured intent extraction only: no tools are declared and automatic function calling is
disabled, so the SDK can never execute anything. Business tools are dispatched by the deterministic agent through
the authenticated MCP gateway. The model id is configuration (GEMINI_MODEL) and must be verified with
scripts/check_gemini.py before use; nothing here assumes a particular model exists.
"""

from __future__ import annotations

import asyncio
import time

from pydantic import ValidationError

from app.genie.intent import Intent
from app.llm.base import ChatTurn, LLMError, LLMResult
from app.llm.prompt import SYSTEM_INSTRUCTION
from app.llm.sanitize import sanitize_history

RETRYABLE = {"timeout", "rate_limited", "provider_error"}


def classify(exc: BaseException) -> str:
    if isinstance(exc, TimeoutError):
        return "timeout"
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (401, 403):
        return "auth"
    if code == 429:
        return "rate_limited"
    if code in (400, 404):
        return "bad_request"  # includes an unknown model id: not retryable
    return "provider_error"


class GeminiClient:
    provider = "gemini"

    def __init__(self, api_key: str, model: str, timeout_s: float, max_retries: int = 1) -> None:
        if not api_key or not model:
            raise LLMError("GEMINI_API_KEY and GEMINI_MODEL must both be set", "not_configured")
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self.model = model
        self._timeout = timeout_s
        self._retries = max_retries

    async def extract_intent(self, turns: list[ChatTurn]) -> LLMResult:
        from google.genai import types

        safe = sanitize_history(turns)
        contents = [types.Content(role="user" if t.role == "user" else "model", parts=[types.Part(text=t.text)])
                    for t in safe]
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            response_json_schema=Intent.model_json_schema(),
            temperature=0,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        start = time.perf_counter()
        attempt = 0
        while True:
            try:
                response = await asyncio.wait_for(
                    self._client.aio.models.generate_content(model=self.model, contents=contents, config=config),
                    timeout=self._timeout)
                break
            except Exception as exc:  # network, quota, timeout, unsupported model
                kind = classify(exc)
                if kind in RETRYABLE and attempt < self._retries:
                    attempt += 1
                    await asyncio.sleep(0.5 * attempt)
                    continue
                raise LLMError(f"Gemini request failed: {type(exc).__name__}", kind) from exc
        latency = (time.perf_counter() - start) * 1000
        try:
            intent = Intent.model_validate_json(response.text or "")
        except ValidationError as exc:
            raise LLMError("Gemini output did not match the intent schema", "invalid_output") from exc
        usage = getattr(response, "usage_metadata", None)
        return LLMResult(intent, self.provider, self.model,
                         int(getattr(usage, "prompt_token_count", 0) or 0),
                         int(getattr(usage, "candidates_token_count", 0) or 0), latency)
