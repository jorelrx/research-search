"""What every chat provider returns, and how each one is allowed to fail.

The acervo calls a generative model only inside jobs, never on the read path
(CLAUDE.md, "nenhuma LLM durante a busca"). These are the shapes the
annotation stage (Phase 2) consumes; the provider behind them is
configuration (`RESEARCH_LLM_PROVIDER`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from shared.exceptions import AnnotatorUnavailable, QuotaExhausted

ROLES = ("system", "developer", "user", "assistant")


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    provider: str
    usage: dict = field(default_factory=dict)
    request_id: str | None = None


class LLMError(RuntimeError):
    """Explicit failure: no retry that spends quota, no fallback to another
    model, account or paid API."""


class LLMAuthError(LLMError):
    """Missing, expired or refused session — a new login is needed."""


class LLMUsageLimitError(LLMError):
    """The subscription quota is spent; calling again does not help.

    `resets_at` is when the provider says it comes back (ISO-8601), when the
    reply carried it; empty otherwise."""

    def __init__(self, *args: object, resets_at: str = "") -> None:
        super().__init__(*args)
        self.resets_at = resets_at


def unavailable(exc: LLMError, role: str) -> AnnotatorUnavailable:
    """What a job sees when the provider cannot be used: `QuotaExhausted` for
    a spent quota, a plain `AnnotatorUnavailable` for anything else (an
    expired login, a refused session)."""
    if isinstance(exc, LLMUsageLimitError):
        message = f"quota exhausted during {role}: {exc}"
        return QuotaExhausted(message, role=role, resets_at=exc.resets_at)
    return AnnotatorUnavailable(str(exc))


class ChatModel(Protocol):
    provider: str
    model: str

    def complete(self, messages: list[Message], *, schema: dict | None = None,
                 timeout: float | None = None) -> Completion:
        """One turn. With `schema`, the text is JSON that matches it."""
        ...


def validate_messages(messages: list[Message]) -> None:
    if not messages or any(m.role not in ROLES or not isinstance(m.content, str)
                           for m in messages):
        raise LLMError("messages must be text with a role in " + ", ".join(ROLES))


def strict_schema(schema: dict) -> dict:
    """Structured-output endpoints want closed objects with every property
    required, and reject `default`."""
    def walk(value):
        if isinstance(value, list):
            return [walk(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {key: walk(item) for key, item in value.items() if key != "default"}
        if result.get("type") == "object" and "properties" in result:
            result["additionalProperties"] = False
            result["required"] = list(result["properties"])
        return result
    return walk(schema)
