"""Live check of the Groq configuration. Kept out of the test suite: it needs a real key and spends free quota.

Usage (key from GROQ_API_KEY in the repo-root .env or the environment; never passed or printed):
  python scripts/check_groq.py                  # verify GROQ_MODEL (default openai/gpt-oss-20b), one request
  python scripts/check_groq.py --model <id>     # verify another model id
  python scripts/check_groq.py --list           # list the model ids this key can use

The request goes through the same adapter Genie uses (app/llm/groq.py): strict JSON Schema, Pydantic validation.
Exit code 0 only if the model exists and the output validated as an Intent.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

PROMPT = "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"


async def available_models(key: str) -> list[str]:
    from groq import AsyncGroq

    page = await AsyncGroq(api_key=key, max_retries=0, timeout=20).models.list()
    return sorted(m.id for m in page.data)


async def run(model: str, list_only: bool) -> int:
    from app.llm.base import ChatTurn, LLMError
    from app.llm.groq import CircuitBreaker, GroqClient

    key = os.environ.get("GROQ_API_KEY", "")
    try:
        models = await available_models(key)
    except Exception as exc:  # message text may contain request details; print the type only
        print(f"FAILED: could not list models ({type(exc).__name__})", file=sys.stderr)
        return 1
    if list_only:
        print("\n".join(models))
        return 0
    if model not in models:
        print(f"FAILED: model '{model}' is not available to this key", file=sys.stderr)
        return 1
    client = GroqClient(key, model, timeout_s=30, max_retries=0, breaker=CircuitBreaker())
    try:
        r = await client.extract_intent([ChatTurn("user", PROMPT)])
    except LLMError as exc:
        print(f"FAILED ({exc.kind}): {exc}", file=sys.stderr)
        return 1
    mode = "strict json_schema" if client._strict else "json_object (strict rejected)"
    print(f"provider=groq model={r.model} mode={mode} latency_ms={r.latency_ms:.0f} "
          f"input_tokens={r.input_tokens} output_tokens={r.output_tokens}")
    print(r.intent.model_dump_json(exclude_defaults=True))
    return 0


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv(REPO / ".env", override=False)  # shell values win
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.environ.get("GROQ_MODEL") or "openai/gpt-oss-20b")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if not os.environ.get("GROQ_API_KEY"):
        print("GROQ_API_KEY is not set (add it to .env or the environment)", file=sys.stderr)
        return 2
    return asyncio.run(run(a.model, a.list))


if __name__ == "__main__":
    sys.exit(main())
