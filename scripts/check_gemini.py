"""Verify a Gemini model id with live requests before configuring it.

Usage (key from GEMINI_API_KEY in the repo-root .env or the environment, never on the command line):
  python scripts/check_gemini.py --list
  python scripts/check_gemini.py --model <model-id>

--list prints the models this key can call with generateContent. --model sends one minimal structured-output
request through the same adapter Genie uses (app/llm/gemini.py) and prints the parsed intent, latency and token
counts. Exit code 0 only if the request succeeded and the output validated.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


async def check(model: str) -> int:
    from app.llm.base import ChatTurn, LLMError
    from app.llm.gemini import GeminiClient

    client = GeminiClient(os.environ.get("GEMINI_API_KEY", ""), model, timeout_s=30, max_retries=0)
    text = "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"
    try:
        r = await client.extract_intent([ChatTurn("user", text)])
    except LLMError as exc:
        print(f"FAILED ({exc.kind}): {exc}", file=sys.stderr)
        return 1
    print(f"model={r.model} latency_ms={r.latency_ms:.0f} input_tokens={r.input_tokens} output_tokens={r.output_tokens}")
    print(r.intent.model_dump_json(exclude_defaults=True))
    return 0


def list_models() -> int:
    from google import genai

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    for m in client.models.list():
        actions = getattr(m, "supported_actions", None) or []
        if "generateContent" in actions:
            print(m.name)
    return 0


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)  # shell values win
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY is not set", file=sys.stderr)
        return 2
    if a.list:
        return list_models()
    if not a.model:
        ap.error("--model or --list is required")
    return asyncio.run(check(a.model))


if __name__ == "__main__":
    sys.exit(main())
