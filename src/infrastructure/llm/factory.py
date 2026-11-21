"""Which chat model the acervo's jobs use: `RESEARCH_LLM_PROVIDER` +
`RESEARCH_LLM_MODEL`. The one place that maps a provider name to an adapter."""
from __future__ import annotations

from infrastructure.config.settings import Settings, settings as current_settings
from infrastructure.llm.base import ChatModel, LLMError
from infrastructure.llm.claude import ClaudeChat
from infrastructure.llm.codex import CodexChat
from infrastructure.llm.lm_studio import LMStudioChat

PROVIDERS = ("codex", "lm-studio", "claude")


def chat_model(config: Settings | None = None) -> ChatModel:
    s = config or current_settings()
    provider, model, timeout = s.llm_provider, s.llm_resolved_model, s.llm_timeout
    if provider == "codex":
        return CodexChat(model, auth_file=s.codex_auth_file, timeout=timeout)
    if provider == "lm-studio":
        return LMStudioChat(model, base_url=s.lm_studio_url, timeout=timeout)
    if provider == "claude":
        return ClaudeChat(model, binary=s.claude_bin, timeout=timeout)
    raise LLMError(f"RESEARCH_LLM_PROVIDER must be one of {', '.join(PROVIDERS)}, "
                   f"got {provider!r}")
