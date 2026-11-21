"""`claude` provider: the official Claude Code CLI (`claude -p`) on the user's
subscription.

The subscription login may only be used through Anthropic's own tools, so this
is the only path — never reading the OAuth token and calling the API. Same
flags forge-videos measured (`forge/services/claude_cli.py`): `--safe-mode`
keeps the user's CLAUDE.md, skills, hooks and MCP out of the prompt, `--tools=`
leaves the model without tools, and inherited API keys are dropped so the call
bills the subscription rather than the API.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from infrastructure.llm.base import (
    Completion, LLMAuthError, LLMError, LLMUsageLimitError, Message, validate_messages,
)

_QUOTA = re.compile(r"usage limit|hit your (?:\w+ )?limit")
_AUTH = ("failed to authenticate", "not logged in", "oauth", "invalid api key",
         "please run /login")


def _inheritable(key: str) -> bool:
    name = key.upper()
    if name.endswith("API_KEY") or name in {"ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"}:
        return False
    if name == "CLAUDECODE" or (name.startswith("CLAUDE_CODE_")
                                and name != "CLAUDE_CODE_OAUTH_TOKEN"):
        return False
    return True


def _environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if _inheritable(key)}


def _prompt(messages: list[Message]) -> str:
    turns = [m for m in messages if m.role not in ("system", "developer")]
    if len(turns) == 1 and turns[0].role == "user":
        return turns[0].content
    return "\n\n".join(f"[{m.role}]\n{m.content}" for m in turns)


class ClaudeChat:
    provider = "claude"

    def __init__(self, model: str, *, binary: str = "claude", timeout: float = 180.0,
                 runner=None):
        self.model = model
        self.binary = binary
        self.timeout = timeout
        self._run = runner or subprocess.run

    def argv(self, system_path: Path, schema: dict | None) -> list[str]:
        argv = [self.binary, "-p", "--output-format", "json", "--model", self.model,
                "--safe-mode", "--strict-mcp-config", "--tools=",
                "--no-session-persistence", "--exclude-dynamic-system-prompt-sections",
                "--system-prompt-file", str(system_path)]
        if schema is not None:
            argv += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
        return argv

    def complete(self, messages: list[Message], *, schema: dict | None = None,
                 timeout: float | None = None) -> Completion:
        validate_messages(messages)
        system = "\n\n".join(m.content for m in messages
                             if m.role in ("system", "developer"))
        with tempfile.TemporaryDirectory(prefix="acervo-claude-") as work:
            system_path = Path(work) / "system.txt"
            # A file, not an argument: Windows caps a command line at ~32k chars.
            system_path.write_text(system or "Answer the task directly.", encoding="utf-8")
            try:
                result = self._run(self.argv(system_path, schema), input=_prompt(messages),
                                   capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=timeout or self.timeout,
                                   env=_environment(), cwd=work)
            except subprocess.TimeoutExpired:
                raise LLMError(f"claude exceeded {timeout or self.timeout:g}s") from None
            except OSError as error:
                raise LLMError(f"could not run {self.binary!r}: {error}") from None
        try:
            payload = json.loads(result.stdout or "")
        except ValueError:
            payload = None
        return self._interpret(payload, result.returncode, schema)

    def _interpret(self, payload, code: int, schema: dict | None) -> Completion:
        if not isinstance(payload, dict):
            raise LLMError(f"claude returned no JSON result (exit {code})")
        # `subtype` says "success" even on an auth failure; `is_error` decides.
        if payload.get("is_error"):
            detail = str(payload.get("result") or payload.get("terminal_reason")
                         or "error")[:1200]
            lowered = detail.lower()
            if _QUOTA.search(lowered):
                raise LLMUsageLimitError("Claude subscription quota spent: " + detail)
            if (payload.get("api_error_status") in (401, 403)
                    or any(sign in lowered for sign in _AUTH)):
                raise LLMAuthError("Claude session invalid: " + detail
                                   + "; run `claude auth login`")
            raise LLMError("claude failed: " + detail)
        if code:
            raise LLMError(f"claude exited with {code}")
        structured = payload.get("structured_output")
        if schema is not None and isinstance(structured, dict):
            text = json.dumps(structured, ensure_ascii=False)
        else:
            text = str(payload.get("result") or "")
        if not text.strip():
            raise LLMError("claude completed without text")
        if schema is not None:
            try:
                json.loads(text)
            except ValueError:
                raise LLMError("claude returned text that is not JSON") from None
        return Completion(text=text, model=self.model, provider=self.provider,
                          usage=payload.get("usage") if isinstance(payload.get("usage"),
                                                                   dict) else {},
                          request_id=payload.get("session_id"))
