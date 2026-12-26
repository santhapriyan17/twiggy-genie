"""The Gemini adapter sends only sanitised user text plus a fixed system instruction (no network in this test)."""

import json
from types import SimpleNamespace

import pytest

from app.llm import gemini
from app.llm.base import ChatTurn, LLMError


class _Models:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls: list[dict] = []

    async def generate_content(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(text=self.reply, usage_metadata=SimpleNamespace(prompt_token_count=7, candidates_token_count=3))


def _client(reply: str) -> tuple[gemini.GeminiClient, _Models]:
    c = gemini.GeminiClient.__new__(gemini.GeminiClient)
    models = _Models(reply)
    c._client = SimpleNamespace(aio=SimpleNamespace(models=models))
    c.model = "gemini-helium"
    c._timeout = 5
    return c, models


async def test_payload_is_sanitised_user_text_only():
    c, models = _client(json.dumps({"action": "order", "dish_words": "dosa"}))
    secret = "tg_" + "A" * 43
    r = await c.extract_intent([ChatTurn("user", f"my token {secret} and cf_{'b' * 43}, dosa please")])
    assert r.intent.action == "order" and r.input_tokens == 7
    sent = json.dumps([[p.text for p in content.parts] for content in models.calls[0]["contents"]])
    assert secret not in sent and "cf_bbb" not in sent
    assert models.calls[0]["config"].temperature == 0


async def test_invalid_model_output_raises():
    c, _ = _client('{"action": "place_the_order_now"}')
    with pytest.raises(LLMError):
        await c.extract_intent([ChatTurn("user", "hi")])


def test_missing_key_is_an_error():
    with pytest.raises(LLMError):
        gemini.GeminiClient("", "gemini-helium", 5)
