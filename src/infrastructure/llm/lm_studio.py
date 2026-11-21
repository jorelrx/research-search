"""`lm-studio` provider: a local OpenAI-compatible `/chat/completions`.

Plain `requests` rather than the `openai` package, which is only an optional
extra (`tools/agent`). Structured output goes as `response_format`
`json_schema`, which LM Studio enforces with a grammar.
"""
from __future__ import annotations

import json

import requests

from infrastructure.llm.base import Completion, LLMError, Message, validate_messages


class LMStudioChat:
    provider = "lm-studio"

    def __init__(self, model: str, *, base_url: str = "http://localhost:1234/v1",
                 timeout: float = 180.0, session: requests.Session | None = None):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session

    def complete(self, messages: list[Message], *, schema: dict | None = None,
                 timeout: float | None = None) -> Completion:
        validate_messages(messages)
        roles = {"developer": "system"}
        body: dict = {
            "model": self.model,
            "messages": [{"role": roles.get(m.role, m.role), "content": m.content}
                         for m in messages],
            "stream": False,
        }
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "acervo_response", "strict": True, "schema": schema}}
        post = (self.session or requests).post
        try:
            response = post(f"{self.base_url}/chat/completions", json=body,
                            timeout=timeout or self.timeout)
        except requests.RequestException as error:
            raise LLMError(f"LM Studio unreachable at {self.base_url}: "
                           f"{type(error).__name__}") from None
        if response.status_code >= 400:
            raise LLMError(f"LM Studio HTTP {response.status_code}: {response.text[:500]}")
        try:
            payload = response.json()
            choice = payload["choices"][0]
            text = choice["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("LM Studio answered an unexpected body") from None
        if not text.strip():
            raise LLMError("LM Studio completed without text")
        if schema is not None:
            try:
                json.loads(text)
            except ValueError:
                raise LLMError("LM Studio returned text that is not JSON") from None
        return Completion(text=text, model=payload.get("model") or self.model,
                          provider=self.provider, usage=payload.get("usage") or {},
                          request_id=payload.get("id"))
