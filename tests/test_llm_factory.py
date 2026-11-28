"""chat_model: the settings pick the adapter, a per-call provider/model overrides them."""
import pytest

from infrastructure.config.settings import Settings
from infrastructure.llm.base import LLMError
from infrastructure.llm.factory import chat_model


def test_an_override_picks_the_adapter_and_its_default_model(monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "codex")
    monkeypatch.delenv("RESEARCH_LLM_MODEL", raising=False)
    chat = chat_model(Settings(), provider="lm-studio")
    assert chat.provider == "lm-studio" and chat.model == "qwen3.8-9b-distill"


def test_an_explicit_model_wins():
    assert chat_model(provider="claude", model="claude-sonnet-5-5").model == "claude-sonnet-5-5"


def test_a_foreign_provider_ignores_the_configured_model(monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "codex")
    monkeypatch.setenv("RESEARCH_LLM_MODEL", "some-codex-model")
    assert chat_model(Settings(), provider="claude").model == "claude-opus-5-5"


def test_the_settings_provider_keeps_the_configured_model(monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "lm-studio")
    monkeypatch.setenv("RESEARCH_LLM_MODEL", "my-local")
    chat = chat_model(Settings(), provider="lm-studio")
    assert chat.model == "my-local"


def test_no_override_keeps_the_settings(monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "lm-studio")
    monkeypatch.delenv("RESEARCH_LLM_MODEL", raising=False)
    chat = chat_model(Settings())
    assert chat.provider == "lm-studio" and chat.model == "qwen3.8-9b-distill"


def test_an_unknown_override_is_an_llm_error():
    with pytest.raises(LLMError):
        chat_model(provider="gpt")
