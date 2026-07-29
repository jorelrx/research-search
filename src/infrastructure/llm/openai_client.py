"""LLM provider: one method, `complete_structured`. `search` never imports this.

LM Studio and the real OpenAI API speak the same protocol (Chat Completions +
strict JSON Schema) — one client serves both, swapping base_url/key.
"""
from __future__ import annotations

import json

from openai import OpenAI

from domain.llm.ports import CompletionModel, EmptyResponse
from infrastructure.config.settings import settings


class OpenAiCompatibleClient:
    """Implements domain.llm.ports.CompletionModel."""

    def __init__(self, model: str, base_url: str | None, api_key: str, timeout: int,
                 reasoning_effort: str = ""):
        self._model = model
        self._reasoning_effort = reasoning_effort
        self._client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def complete_structured(self, system: str, message: str, schema: dict) -> dict:
        extras = {"reasoning_effort": self._reasoning_effort} if self._reasoning_effort else {}
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": message}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "extraction", "strict": True, "schema": schema},
            },
            max_completion_tokens=settings().max_output_tokens,
            timeout=settings().llm_timeout,
            **extras,
        )
        choice = response.choices[0]
        # "thinking" models (local or reasoning) return the JSON in
        # reasoning_content when content comes back empty
        content = choice.message.content or getattr(
            choice.message, "reasoning_content", None)
        if not content:
            # Without this the error arrives as "the JSON object must be str…
            # not NoneType", which hides the real cause (reasoning ate the
            # whole max_completion_tokens budget).
            usage = response.usage
            detail = getattr(getattr(usage, "completion_tokens_details", None),
                              "reasoning_tokens", None)
            raise EmptyResponse(
                f"response with no content (finish_reason={choice.finish_reason}, "
                f"output_tokens={getattr(usage, 'completion_tokens', '?')}, "
                f"reasoning_tokens={detail}) — raise max_output_tokens or "
                f"reduce llm_reasoning_effort/extraction_batch"
            )
        return json.loads(content)


def get_completion_model() -> CompletionModel:
    """Reads `LLM_PROVIDER` from .env. 'local' (default) talks to LM Studio; 'openai' the real API."""
    s = settings()
    if s.llm_provider == "openai":
        return OpenAiCompatibleClient(s.llm_model, None, s.llm_api_key,
                                       s.llm_timeout, s.llm_reasoning_effort)
    return OpenAiCompatibleClient(s.llm_model, s.llm_base_url, s.llm_api_key, s.llm_timeout)


def model_tier() -> tuple[float, str]:
    """(tier, label) of the configured model — falls back to DEFAULT_TIER if uncatalogued."""
    key = f"{settings().llm_provider}:{settings().llm_model}"
    return settings().model_tier.get(key, settings().default_tier)
