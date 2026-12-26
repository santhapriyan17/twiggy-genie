"""Groq adapter with a mocked SDK client (no network, no API key)."""

import json
from types import SimpleNamespace

import groq
import httpx
import pytest

from app.config.settings import Settings, normalize_database_url
from app.llm import groq as groq_llm
from app.llm.base import ChatTurn, FallbackLLM, LLMError
from app.llm.fake import FakeLLM

MODEL = "openai/gpt-oss-20b"
REQ = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def _status(cls, code: int, msg: str = "error", headers: dict | None = None):
    return cls(msg, response=httpx.Response(code, request=REQ, headers=headers or {}), body=None)


def _reply(content, prompt_tokens=11, completion_tokens=5):
    choices = [] if content is None else [SimpleNamespace(message=SimpleNamespace(content=content))]
    return SimpleNamespace(choices=choices, model=MODEL,
                           usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens))


class _Completions:
    """Returns or raises the queued items in order and records every request."""

    def __init__(self, *items):
        self.items = list(items)
        self.calls: list[dict] = []

    async def create(self, **kw):
        self.calls.append(kw)
        item = self.items.pop(0) if len(self.items) > 1 else self.items[0]
        if isinstance(item, BaseException):
            raise item
        return item


def _client(*items, retries=0):
    c = groq_llm.GroqClient.__new__(groq_llm.GroqClient)
    comp = _Completions(*items)
    c._client = SimpleNamespace(chat=SimpleNamespace(completions=comp))
    c.model, c._timeout, c._retries, c._strict = MODEL, 5, retries, True
    c._breaker = groq_llm.CircuitBreaker()
    return c, comp


async def _run(c, text="dosa please"):
    return await c.extract_intent([ChatTurn("user", text)])


async def test_valid_structured_intent_and_usage():
    c, comp = _client(_reply(json.dumps({"action": "order", "dish_words": "masala dosa", "spice": "mild"})))
    secret = "tg_" + "A" * 43
    r = await _run(c, f"token {secret} and cf_{'b' * 43}, masala dosa")
    assert r.intent.action == "order" and r.intent.dish_words == "masala dosa"
    assert (r.provider, r.model, r.input_tokens, r.output_tokens) == ("groq", MODEL, 11, 5)
    assert r.latency_ms >= 0 and r.fallback_reason is None
    sent = comp.calls[0]
    payload = json.dumps(sent["messages"])
    assert secret not in payload and "cf_bbb" not in payload
    assert sent["temperature"] == 0 and sent["max_completion_tokens"] == groq_llm.MAX_COMPLETION_TOKENS
    assert sent["response_format"]["type"] == "json_schema" and sent["response_format"]["json_schema"]["strict"]
    assert "tools" not in sent  # the model cannot call anything


async def test_null_optional_fields_validate():
    full = {k: None for k in ("dish_words", "cuisine", "restaurant_name", "spice", "spice_relative", "quantity",
                              "order_max_total_inr", "max_eta_minutes", "diet", "referent")}
    full.update(action="help", group_without_number=False, allergens=[], loosen_request=False, meal_word=False,
                append=False, replace=False)
    c, _ = _client(_reply(json.dumps(full)))
    r = await _run(c)
    assert r.intent.action == "help" and r.intent.cuisine is None


async def test_null_lists_and_flags_take_defaults():
    # Seen live: gpt-oss-20b wrote "allergens": null for "a dessert under 150".
    c, _ = _client(_reply('{"action": "order", "cuisine": "Desserts", "order_max_total_inr": 150, '
                          '"allergens": null, "meal_word": null, "append": null}'))
    r = await _run(c)
    assert r.intent.allergens == [] and r.intent.meal_word is False and r.intent.order_max_total_inr == 150


def _json_validate_failed(generation: str):
    body = {"error": {"message": "Generated JSON does not match the expected schema", "code": "json_validate_failed",
                      "failed_generation": generation}}
    return groq.BadRequestError("Error code: 400 - json_validate_failed",
                                response=httpx.Response(400, request=REQ), body=body)


async def test_rejected_generation_is_revalidated_without_a_second_request():
    c, comp = _client(_json_validate_failed('{"action": "order", "dish_words": "egg fried rice", "allergens": null}'))
    r = await _run(c)
    assert r.intent.dish_words == "egg fried rice" and r.intent.allergens == [] and len(comp.calls) == 1
    assert r.provider == "groq"


async def test_rejected_generation_that_is_invalid_is_still_rejected():
    c, comp = _client(_json_validate_failed('{"action": "order", "quantity": 900}'))
    with pytest.raises(LLMError) as e:
        await _run(c)
    assert e.value.kind == "invalid_output" and len(comp.calls) == 1


@pytest.mark.parametrize("content", [
    '{"action": "place_the_order_now"}',          # invalid enum
    '{"action": "order", "quantity": 500}',        # out of the Pydantic bound
    '{"action": "order", "admin": true}',          # extra field
    "not json at all",
    "",
])
async def test_invalid_output_is_rejected(content):
    c, _ = _client(_reply(content))
    with pytest.raises(LLMError) as e:
        await _run(c)
    assert e.value.kind == "invalid_output"


async def test_missing_response_is_rejected():
    c, _ = _client(_reply(None))
    with pytest.raises(LLMError) as e:
        await _run(c)
    assert e.value.kind == "invalid_output"


async def test_auth_error_opens_breaker_and_is_not_retried():
    c, comp = _client(_status(groq.AuthenticationError, 401), retries=2)
    with pytest.raises(LLMError) as e:
        await _run(c)
    assert e.value.kind == "auth" and len(comp.calls) == 1
    with pytest.raises(LLMError) as e2:
        await _run(c)
    assert e2.value.kind == "circuit_open" and len(comp.calls) == 1  # no further quota spent


async def test_rate_limit_is_never_retried_and_honours_retry_after():
    c, comp = _client(_status(groq.RateLimitError, 429, headers={"retry-after": "7"}), retries=3)
    with pytest.raises(LLMError) as e:
        await _run(c)
    assert e.value.kind == "rate_limited" and len(comp.calls) == 1
    assert c._breaker.reason == "rate_limited"
    remaining = c._breaker.open_until - groq_llm.time.monotonic()
    assert 0 < remaining <= 7


async def test_timeout_is_retried_within_bound():
    c, comp = _client(groq.APITimeoutError(request=REQ), retries=1)
    with pytest.raises(LLMError) as e:
        await _run(c)
    assert e.value.kind == "timeout" and len(comp.calls) == 2
    c._breaker.check()  # timeouts do not open the breaker


async def test_network_error_then_success():
    c, comp = _client(groq.APIConnectionError(request=REQ), _reply('{"action": "show_cart"}'), retries=1)
    r = await _run(c)
    assert r.intent.action == "show_cart" and len(comp.calls) == 2


async def test_invalid_model_is_classified_and_opens_breaker():
    c, _ = _client(_status(groq.NotFoundError, 404, "The model `x` does not exist"))
    with pytest.raises(LLMError) as e:
        await _run(c)
    assert e.value.kind == "invalid_model" and c._breaker.reason == "invalid_model"


async def test_strict_schema_rejection_downgrades_to_json_object_once():
    c, comp = _client(_status(groq.BadRequestError, 400, "response_format json_schema strict not supported"),
                      _reply('{"action": "track_order"}'))
    r = await _run(c)
    assert r.intent.action == "track_order"
    assert comp.calls[0]["response_format"]["type"] == "json_schema"
    assert comp.calls[1]["response_format"] == {"type": "json_object"}
    assert c._strict is False


async def test_fallback_reports_the_provider_that_answered():
    c, _ = _client(_status(groq.RateLimitError, 429))
    r = await FallbackLLM(c, FakeLLM()).extract_intent([ChatTurn("user", "2 butter chicken")])
    assert r.provider == "fake" and r.fallback_reason == "rate_limited" and r.fallback_from == f"groq:{MODEL}"
    assert r.intent.action == "order"


def test_strict_schema_shape():
    s = groq_llm.strict_schema()
    assert s["additionalProperties"] is False and set(s["required"]) == set(s["properties"])
    text = json.dumps(s)
    assert '"default"' not in text and "maxLength" not in text
    assert {"type": "null"} in s["properties"]["quantity"]["anyOf"]
    # every property may be null (nulls are dropped before validation, so defaults apply)
    for name, prop in s["properties"].items():
        assert {"type": "null"} in prop.get("anyOf", []), name


def test_missing_key_is_an_error():
    with pytest.raises(LLMError) as e:
        groq_llm.GroqClient("", MODEL, 5)
    assert e.value.kind == "not_configured"


@pytest.mark.parametrize("raw, expected", [
    ("postgres://u:p%40ss@db.railway.internal:5432/railway?sslmode=require",
     "postgresql+psycopg://u:p%40ss@db.railway.internal:5432/railway?sslmode=require"),
    ("postgresql://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
    ("postgresql+psycopg://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
])
def test_database_url_normalisation(raw, expected):
    assert normalize_database_url(raw) == expected
    assert Settings(database_url=raw, _env_file=None).database_url == expected


def test_provider_validation_and_loopback_host():
    assert Settings(llm_provider="Groq", _env_file=None).llm_provider == "groq"
    with pytest.raises(ValueError):
        Settings(llm_provider="openai", _env_file=None)
    hosts = Settings(allowed_hosts="app.up.railway.app", _env_file=None).host_list
    assert hosts[0] == "app.up.railway.app" and "127.0.0.1:*" in hosts
