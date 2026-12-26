"""LLM client interface. Input is an allowlisted, sanitised list of chat turns; output is a validated Intent.

The model only interprets text. A provider failure never changes what the backend allows: with
LLM_FALLBACK_TO_RULES (default) the deterministic rule extractor takes over and the usage event says so;
without it the agent asks the user to rephrase.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Literal, Protocol

from app.genie.intent import Intent

log = logging.getLogger("twiggy.llm")


@dataclass(frozen=True)
class ChatTurn:
    role: Literal["user", "assistant"]
    text: str


@dataclass(frozen=True)
class LLMResult:
    intent: Intent
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    fallback_reason: str | None = None
    fallback_from: str | None = None  # "<provider>:<model>" that failed, when the fallback answered


class LLMError(Exception):
    """The provider failed or returned output that does not validate."""

    def __init__(self, message: str, kind: str = "provider_error") -> None:
        super().__init__(message)
        # timeout | network | rate_limited | auth | invalid_model | invalid_output | bad_request |
        # provider_error | circuit_open | not_configured
        self.kind = kind


class LLMClient(Protocol):
    provider: str
    model: str

    async def extract_intent(self, turns: list[ChatTurn]) -> LLMResult: ...


class FallbackLLM:
    """Primary model with a deterministic fallback. Both produce the same validated Intent type."""

    def __init__(self, primary: LLMClient, fallback: LLMClient) -> None:
        self.primary, self.fallback = primary, fallback
        self.provider, self.model = primary.provider, primary.model

    async def extract_intent(self, turns: list[ChatTurn]) -> LLMResult:
        try:
            return await self.primary.extract_intent(turns)
        except LLMError as exc:
            if exc.kind != "circuit_open":
                log.warning("LLM %s failed (%s); using the rule-based extractor", self.primary.provider, exc.kind)
            result = await self.fallback.extract_intent(turns)
            # The result keeps the fallback's own provider/model, so usage never claims the primary answered.
            return replace(result, fallback_reason=exc.kind,
                           fallback_from=f"{self.primary.provider}:{self.primary.model}")


_CLIENTS: dict[tuple, LLMClient] = {}


def get_llm_client() -> LLMClient:
    """One client per configuration, reused across turns (connection pooling, strict-mode downgrade memory)."""
    from app.config import get_settings
    from app.llm.fake import FakeLLM

    s = get_settings()
    if s.llm_provider == "fake":
        return FakeLLM(delay_ms=s.fake_llm_delay_ms)
    key = (s.llm_provider, s.gemini_model, s.groq_model, s.llm_timeout_seconds, s.llm_max_retries,
           s.llm_fallback_to_rules)
    if key in _CLIENTS:
        return _CLIENTS[key]
    try:
        primary: LLMClient
        if s.llm_provider == "groq":
            from app.llm.groq import GroqClient

            primary = GroqClient(api_key=s.groq_api_key, model=s.groq_model,
                                 timeout_s=s.llm_timeout_seconds, max_retries=s.llm_max_retries)
        else:
            from app.llm.gemini import GeminiClient

            primary = GeminiClient(api_key=s.gemini_api_key, model=s.gemini_model,
                                   timeout_s=s.llm_timeout_seconds, max_retries=s.llm_max_retries)
    except LLMError:
        if not s.llm_fallback_to_rules:
            raise
        log.error("%s is not configured (API key / model); using the rule-based extractor", s.llm_provider)
        return FakeLLM(delay_ms=s.fake_llm_delay_ms)
    client: LLMClient = FallbackLLM(primary, FakeLLM()) if s.llm_fallback_to_rules else primary
    _CLIENTS[key] = client
    return client
