"""`codex` provider: the Codex Responses endpoint over HTTP, on the ChatGPT
subscription.

Why not `codex exec`: measured 2026-11-20, the CLI on this machine answers
`model_not_found` for `gpt-6.2-sol` and `gpt-6.1-sol` even after a fresh
`codex login`, while this same endpoint, called with the same login, serves
both. forge-videos writes its scripts this way (`FORGE_CODEX_TRANSPORT=native`);
this is the same request, trimmed to text and JSON.

Pure inference: `store=false`, no tools, no `temperature` or
`max_output_tokens` (the endpoint rejects them). A response from a model other
than the one asked for, incomplete, refused or empty is an error — never a
silent substitute.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from infrastructure.llm.base import (
    Completion, LLMAuthError, LLMError, LLMUsageLimitError, Message, strict_schema,
    validate_messages,
)
from infrastructure.llm.codex_auth import CodexCredentials, request_headers

BASE_URL = "https://chatgpt.com/backend-api/codex"
_STREAM_LIMIT = 32 * 1024 * 1024


def _detail(payload: dict, token: str) -> str:
    error = payload.get("error") or (payload.get("response") or {}).get("error") or payload
    message = str(error.get("message", "")) if isinstance(error, dict) else ""
    return message.replace(token, "[redacted]")[:700] if token else message[:700]


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(timespec="seconds")


def _resets_at(payload: dict, headers, now: float) -> str:
    """When the quota comes back, if the 429 says so: the error body's
    `resets_at` (epoch) or `resets_in_seconds`, else the `x-codex-*-reset-after-
    seconds` header of a window at 100%. Empty when nothing says; never a guess."""
    error = payload.get("error") if isinstance(payload.get("error"), dict) else payload
    try:
        if error.get("resets_at"):
            return _iso(float(error["resets_at"]))
        if error.get("resets_in_seconds") is not None:
            return _iso(now + float(error["resets_in_seconds"]))
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    latest = None
    for window in ("primary", "secondary"):
        try:
            used = float(headers.get(f"x-codex-{window}-used-percent", ""))
            after = float(headers.get(f"x-codex-{window}-reset-after-seconds", ""))
        except (TypeError, ValueError):
            continue
        if used >= 100 and (latest is None or after > latest):
            latest = after
    return _iso(now + latest) if latest is not None else ""


def _check_http(response: requests.Response, token: str) -> None:
    if response.status_code < 400:
        return
    payload: dict = {}
    try:
        parsed = json.loads(response.content)
        payload = parsed if isinstance(parsed, dict) else {}
        detail = _detail(payload, token) if payload else ""
    except ValueError:
        detail = ""
    message = f"Codex HTTP {response.status_code}: {detail}"
    if response.status_code in (401, 403):
        raise LLMAuthError(message + "; check access or run `codex login`")
    if response.status_code == 429:
        resets_at = _resets_at(payload, getattr(response, "headers", None) or {},
                              time.time())
        if resets_at:
            message += f" (quota back at {resets_at})"
        raise LLMUsageLimitError("Codex quota unavailable; " + message, resets_at=resets_at)
    raise LLMError(message)


def _events(lines, deadline: float):
    """Server-sent events, one dict per `data:` block."""
    data: list[str] = []
    size = 0
    for line in lines:
        if time.monotonic() > deadline:
            raise LLMError("Codex exceeded the call's total deadline")
        size += len(line)
        if size > _STREAM_LIMIT:
            raise LLMError("Codex stream exceeded the safety limit")
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        elif line == "" and data:
            raw, data = "\n".join(data), []
            if raw != "[DONE]":
                yield _event(raw)
    if data:
        raw = "\n".join(data)
        if raw != "[DONE]":
            yield _event(raw)


def _event(raw: str) -> dict:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise LLMError("invalid Codex event")
    return value


class CodexChat:
    provider = "codex"

    def __init__(self, model: str, *, auth_file: Path, timeout: float = 180.0,
                 credentials: CodexCredentials | None = None,
                 session: requests.Session | None = None):
        if not model.strip():
            raise LLMError("the codex provider needs a model")
        self.model = model
        self.timeout = timeout
        self.credentials = credentials or CodexCredentials(auth_file)
        self.session = session

    def complete(self, messages: list[Message], *, schema: dict | None = None,
                 timeout: float | None = None) -> Completion:
        validate_messages(messages)
        timeout = timeout or self.timeout
        token = self.credentials.access_token()
        instructions = "\n\n".join(m.content for m in messages
                                   if m.role in ("system", "developer"))
        body = {
            "model": self.model,
            "instructions": instructions or "Answer the task directly.",
            "input": [{"role": m.role, "content": m.content} for m in messages
                      if m.role not in ("system", "developer")],
            "store": False,
            "stream": True,
            "tools": [],
        }
        if schema is not None:
            body["text"] = {"format": {"type": "json_schema", "name": "acervo_response",
                                       "strict": True, "schema": strict_schema(schema)}}
        deadline = time.monotonic() + timeout
        post = (self.session or requests).post
        try:
            with post(f"{BASE_URL}/responses", headers=request_headers(token),
                      json=body, stream=True, timeout=timeout) as response:
                _check_http(response, token)
                # `decode_unicode=True` still yields bytes when the stream
                # declares no charset — which this one does not. SSE is UTF-8.
                lines = (line.decode("utf-8") if isinstance(line, bytes) else line
                         for line in response.iter_lines())
                for event in _events(lines, deadline):
                    kind = event.get("type")
                    if kind in ("error", "response.failed", "response.incomplete"):
                        self._fail(event, token)
                    if kind == "response.completed":
                        return self._completion(event.get("response") or {}, schema)
        except (requests.RequestException, ValueError, KeyError, TypeError,
                AttributeError) as error:
            raise LLMError(f"Codex transport failed or answered garbage: "
                           f"{type(error).__name__}") from None
        raise LLMError("Codex stream ended without response.completed")

    @staticmethod
    def _fail(event: dict, token: str) -> None:
        detail = _detail(event, token)
        error = event.get("error") or (event.get("response") or {}).get("error") or event
        code = str(error.get("code", "")) if isinstance(error, dict) else ""
        if "usage_limit" in code or "usage limit" in detail.lower():
            raise LLMUsageLimitError("Codex quota unavailable; " + detail)
        raise LLMError("Codex response failed: " + detail)

    def _completion(self, result: dict, schema: dict | None) -> Completion:
        if result.get("status") != "completed" or result.get("model") != self.model:
            raise LLMError(f"Codex answered status={result.get('status')!r} "
                           f"model={result.get('model')!r}, asked {self.model!r}")
        parts = [part for item in result.get("output", [])
                 if item.get("type") == "message" for part in item.get("content", [])]
        if any(part.get("type") == "refusal" for part in parts):
            raise LLMError("Codex refused the request")
        text = "".join(part.get("text", "") for part in parts
                       if part.get("type") == "output_text")
        if not text.strip():
            raise LLMError("Codex completed without text")
        if schema is not None:
            json.loads(text)
        return Completion(text=text, model=result["model"], provider=self.provider,
                          usage=result.get("usage") or {}, request_id=result.get("id"))
