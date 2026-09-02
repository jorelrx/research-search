"""The local model, reached through LM Studio's OpenAI-compatible endpoint.

`openai` is a client library here, not a provider choice — the model is
`qwen3.8-9b-distill` running on this machine, and no request leaves it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from openai import APIConnectionError, APITimeoutError, OpenAI


class LLMUnreachable(Exception):
    """LM Studio is down, or the model took longer than the timeout.

    Translated here rather than caught as a bare `Exception` in the daemon:
    the loop backs off on this and on nothing else, so a bug in the episode
    code must not look like a network blip.
    """


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict
    broken: bool = False


def parse_tool_calls(message: dict) -> list[ToolCall]:
    """Read the assistant message's tool calls.

    Malformed JSON arrives flagged rather than raised: a 9B model producing
    half a JSON object is an ordinary event, and the loop answers it with a
    tool error the model can correct — not with a traceback.
    """
    calls: list[ToolCall] = []
    for raw in message.get("tool_calls") or []:
        function = raw.get("function", {})
        arguments = function.get("arguments", "") or ""
        if not arguments.strip():
            calls.append(ToolCall(raw.get("id", ""), function.get("name", ""), {}))
            continue
        try:
            parsed = json.loads(arguments)
        except json.JSONDecodeError:
            calls.append(ToolCall(raw.get("id", ""), function.get("name", ""),
                                  {}, broken=True))
            continue
        if not isinstance(parsed, dict):
            calls.append(ToolCall(raw.get("id", ""), function.get("name", ""),
                                  {}, broken=True))
            continue
        calls.append(ToolCall(raw.get("id", ""), function.get("name", ""), parsed))
    return calls


class LMStudio:
    def __init__(self, base_url: str = "http://localhost:1234/v1",
                 model: str = "qwen3.8-9b-distill",
                 timeout: int = 600) -> None:
        self.model = model
        # LM Studio ignores the key but the SDK requires one to be present.
        self.client = OpenAI(base_url=base_url, api_key="lm-studio",
                             timeout=timeout, max_retries=0)

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        try:
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=tools)
        except (APIConnectionError, APITimeoutError) as error:
            raise LLMUnreachable(str(error) or "LM Studio did not answer") from error
        return response.choices[0].message.model_dump()
