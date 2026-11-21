"""The three chat providers, against fakes — no network, no subprocess.

The codex adapter is the HTTP transport forge-videos uses; these pin the parts
that make it fail loudly instead of answering with another model or nothing.
"""
from __future__ import annotations

import base64
import json
import time
from types import SimpleNamespace

import pytest

from infrastructure.config.settings import Settings
from infrastructure.llm.base import (
    LLMAuthError, LLMError, LLMUsageLimitError, Message, strict_schema,
)
from infrastructure.llm.claude import ClaudeChat, _environment
from infrastructure.llm.codex import CodexChat
from infrastructure.llm.codex_auth import CodexCredentials, request_headers
from infrastructure.llm.factory import chat_model
from infrastructure.llm.lm_studio import LMStudioChat

ASK = [Message("system", "be brief"), Message("user", "say OK")]


def _jwt(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"h.{body}.s"


# ---- codex ------------------------------------------------------------------

class _Stream:
    def __init__(self, status: int, lines: list[str] = (), content: bytes = b""):
        self.status_code, self._lines, self.content = status, list(lines), content

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_lines(self):
        # bytes, as requests yields them for a stream with no declared charset
        return iter(line.encode("utf-8") for line in self._lines)


class _Session:
    def __init__(self, response):
        self.response, self.calls = response, []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


class _Token:
    def access_token(self):
        return "tok"


def _sse(*events: dict) -> list[str]:
    lines = []
    for event in events:
        lines += ["data: " + json.dumps(event), ""]
    return lines + ["data: [DONE]", ""]


def _completed(model="gpt-6.2-sol", text="OK"):
    return {"type": "response.completed", "response": {
        "status": "completed", "model": model, "id": "resp_1",
        "usage": {"input_tokens": 22, "output_tokens": 5},
        "output": [{"type": "message",
                    "content": [{"type": "output_text", "text": text}]}]}}


def _codex(response) -> tuple[CodexChat, _Session]:
    session = _Session(response)
    chat = CodexChat("gpt-6.2-sol", auth_file="unused", credentials=_Token(),
                     session=session)
    return chat, session


def test_codex_returns_the_completed_text_and_sends_a_pure_inference_body():
    chat, session = _codex(_Stream(200, _sse({"type": "response.created"}, _completed())))
    result = chat.complete(ASK)

    assert (result.text, result.model, result.provider) == ("OK", "gpt-6.2-sol", "codex")
    assert result.usage["output_tokens"] == 5
    url, kwargs = session.calls[0]
    assert url.endswith("/backend-api/codex/responses")
    body = kwargs["json"]
    assert body["store"] is False and body["tools"] == [] and body["stream"] is True
    assert body["instructions"] == "be brief"
    assert body["input"] == [{"role": "user", "content": "say OK"}]
    assert "temperature" not in body and "max_output_tokens" not in body


def test_codex_sends_a_strict_schema_and_checks_the_json():
    schema = {"type": "object", "properties": {"ok": {"type": "boolean", "default": True}}}
    chat, session = _codex(_Stream(200, _sse(_completed(text='{"ok": true}'))))
    assert json.loads(chat.complete(ASK, schema=schema).text) == {"ok": True}
    sent = session.calls[0][1]["json"]["text"]["format"]
    assert sent["strict"] is True
    assert sent["schema"]["additionalProperties"] is False
    assert sent["schema"]["required"] == ["ok"]


def test_codex_refuses_an_answer_from_another_model():
    chat, _ = _codex(_Stream(200, _sse(_completed(model="gpt-6-astra"))))
    with pytest.raises(LLMError, match="asked 'gpt-6.2-sol'"):
        chat.complete(ASK)


def test_codex_maps_http_statuses_to_typed_errors():
    chat, _ = _codex(_Stream(429, content=b'{"error": {"message": "slow down"}}'))
    with pytest.raises(LLMUsageLimitError):
        chat.complete(ASK)
    chat, _ = _codex(_Stream(401, content=b'{"error": {"message": "expired tok"}}'))
    with pytest.raises(LLMAuthError) as error:
        chat.complete(ASK)
    assert "expired [redacted]" in str(error.value)  # the token never leaks


def test_codex_usage_limit_inside_the_stream():
    failed = {"type": "response.failed",
              "response": {"error": {"code": "usage_limit_reached", "message": "x"}}}
    chat, _ = _codex(_Stream(200, _sse(failed)))
    with pytest.raises(LLMUsageLimitError):
        chat.complete(ASK)


def test_codex_stream_without_completion_is_an_error():
    chat, _ = _codex(_Stream(200, _sse({"type": "response.created"})))
    with pytest.raises(LLMError, match="without response.completed"):
        chat.complete(ASK)


def test_headers_carry_the_account_from_the_token():
    token = _jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "acc-1"}})
    headers = request_headers(token)
    assert headers["ChatGPT-Account-ID"] == "acc-1"
    assert headers["Authorization"] == f"Bearer {token}"


# ---- codex credentials --------------------------------------------------------

def _auth_file(tmp_path, exp: float) -> object:
    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"auth_mode": "chatgpt", "OPENAI_API_KEY": None,
                                "tokens": {"access_token": _jwt({"exp": exp}),
                                           "refresh_token": "r-old",
                                           "account_id": "acc-1"}}), encoding="utf-8")
    return path


def test_valid_token_is_used_without_refreshing(tmp_path):
    path = _auth_file(tmp_path, time.time() + 3600)
    session = SimpleNamespace(post=lambda *a, **k: pytest.fail("refreshed a valid token"))
    assert CodexCredentials(path, session=session).access_token().startswith("h.")


def test_expiring_token_is_refreshed_in_place_keeping_other_fields(tmp_path):
    path = _auth_file(tmp_path, time.time() + 10)
    fresh = _jwt({"exp": time.time() + 3600})
    sent = {}

    def post(url, json=None, timeout=None):
        sent.update(json)
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
            "access_token": fresh, "refresh_token": "r-new", "expires_in": 3600})

    token = CodexCredentials(path, session=SimpleNamespace(post=post)).access_token()

    assert token == fresh
    assert sent["grant_type"] == "refresh_token" and sent["refresh_token"] == "r-old"
    store = json.loads(path.read_text(encoding="utf-8"))
    assert store["tokens"]["refresh_token"] == "r-new"
    assert store["tokens"]["account_id"] == "acc-1"
    assert "OPENAI_API_KEY" in store


def test_missing_login_is_an_auth_error(tmp_path):
    with pytest.raises(LLMAuthError, match="codex login"):
        CodexCredentials(tmp_path / "nope.json").access_token()
    assert not (tmp_path / "nope.json.lock").exists()


# ---- lm studio ------------------------------------------------------------------

def test_lm_studio_posts_chat_completions_with_a_json_schema():
    sent = {}

    def post(url, json=None, timeout=None):
        sent.update(url=url, body=json)
        return SimpleNamespace(status_code=200, text="", json=lambda: {
            "model": "qwen", "choices": [{"message": {"content": '{"ok": true}'}}]})

    chat = LMStudioChat("qwen", base_url="http://lm:1234/v1/",
                        session=SimpleNamespace(post=post))
    result = chat.complete([Message("developer", "d"), Message("user", "u")],
                           schema={"type": "object"})

    assert sent["url"] == "http://lm:1234/v1/chat/completions"
    assert sent["body"]["messages"][0]["role"] == "system"
    assert sent["body"]["response_format"]["type"] == "json_schema"
    assert (result.text, result.provider) == ('{"ok": true}', "lm-studio")


# ---- claude ----------------------------------------------------------------------

def test_claude_runs_the_cli_isolated_and_reads_the_result(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    seen = {}

    def runner(argv, **kwargs):
        seen.update(argv=argv, **kwargs)
        return SimpleNamespace(returncode=0, stdout=json.dumps(
            {"is_error": False, "result": "OK", "usage": {"output_tokens": 1}}))

    result = ClaudeChat("claude-opus-5-5", runner=runner).complete(ASK)

    assert result.text == "OK"
    assert seen["input"] == "say OK"
    for flag in ("-p", "--safe-mode", "--tools=", "--no-session-persistence"):
        assert flag in seen["argv"]
    assert "ANTHROPIC_API_KEY" not in seen["env"]


def test_claude_error_payloads_are_typed():
    def answer(payload):
        return ClaudeChat("m", runner=lambda *a, **k: SimpleNamespace(
            returncode=1, stdout=json.dumps(payload)))

    with pytest.raises(LLMUsageLimitError):
        answer({"is_error": True, "result": "You've hit your session limit"}).complete(ASK)
    with pytest.raises(LLMAuthError):
        answer({"is_error": True, "result": "Not logged in"}).complete(ASK)


def test_claude_environment_drops_api_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    env = _environment()
    assert "OPENAI_API_KEY" not in env and "CLAUDECODE" not in env


# ---- selection ---------------------------------------------------------------------

@pytest.fixture
def no_llm_env(monkeypatch):
    for name in ("RESEARCH_LLM_PROVIDER", "RESEARCH_LLM_MODEL", "RESEARCH_LLM_TIMEOUT",
                 "RESEARCH_CODEX_AUTH_FILE", "LM_STUDIO_URL", "CLAUDE_BIN"):
        monkeypatch.delenv(name, raising=False)


def test_default_is_codex_with_gpt_6_2_sol(no_llm_env):
    chat = chat_model(Settings())
    assert isinstance(chat, CodexChat)
    assert chat.model == "gpt-6.2-sol"
    assert chat.credentials.path.name == "auth.json"
    assert chat.credentials.path.parent.name == ".codex"


@pytest.mark.parametrize("provider, kind, model", [
    ("lm-studio", LMStudioChat, "qwen3.8-9b-distill"),
    ("claude", ClaudeChat, "claude-opus-5-5"),
])
def test_provider_is_selected_by_configuration(no_llm_env, monkeypatch, provider, kind,
                                               model):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", provider)
    chat = chat_model(Settings())
    assert isinstance(chat, kind) and chat.model == model


def test_explicit_model_wins(no_llm_env, monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_MODEL", "gpt-6.1-sol")
    assert chat_model(Settings()).model == "gpt-6.1-sol"


def test_unknown_provider_is_refused(no_llm_env, monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "openai")
    with pytest.raises(LLMError, match="RESEARCH_LLM_PROVIDER"):
        chat_model(Settings())


def test_strict_schema_closes_nested_objects():
    schema = strict_schema({"type": "object", "properties": {
        "items": {"type": "array", "items": {"type": "object",
                                             "properties": {"q": {"type": "string"}}}}}})
    inner = schema["properties"]["items"]["items"]
    assert inner["additionalProperties"] is False and inner["required"] == ["q"]
