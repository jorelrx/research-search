"""Proves the configured chat model answers: one text call and one JSON call.

    python tools/check_llm.py                    # RESEARCH_LLM_PROVIDER / _MODEL
    python tools/check_llm.py --provider claude
    python tools/check_llm.py --model gpt-6.1-sol

Costs two calls of the subscription's quota. Prints provider, model and token
counts — never credentials.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from infrastructure.config.settings import Settings  # noqa: E402
from infrastructure.llm.base import LLMError, Message  # noqa: E402
from infrastructure.llm.factory import chat_model  # noqa: E402

_SCHEMA = {"type": "object", "properties": {
    "ok": {"type": "boolean"}, "language": {"type": "string"}}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider")
    parser.add_argument("--model")
    args = parser.parse_args()

    config = Settings()
    overrides = {k: v for k, v in (("llm_provider", args.provider),
                                   ("llm_model", args.model)) if v}
    if args.provider and not args.model:
        overrides["llm_model"] = ""
    config = dataclasses.replace(config, **overrides)
    chat = chat_model(config)
    print(f"provider={chat.provider} model={chat.model}")
    try:
        start = time.monotonic()
        text = chat.complete([Message("user", "Responda apenas: OK")])
        print(f"text  {time.monotonic() - start:5.1f}s  {text.text!r}  "
              f"model={text.model} tokens={text.usage.get('input_tokens')}/{text.usage.get('output_tokens')}")
        start = time.monotonic()
        structured = chat.complete(
            [Message("system", "Answer with the JSON the schema asks for."),
             Message("user", "Is this sentence in Portuguese? 'O livro está na mesa.' "
                             "Set ok=true and name the language.")],
            schema=_SCHEMA)
        print(f"json  {time.monotonic() - start:5.1f}s  {json.loads(structured.text)}")
    except LLMError as error:
        print(f"FAILED: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
