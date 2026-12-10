"""The cycle's LLM budget."""
from __future__ import annotations


class BudgetExhausted(Exception):
    """The cycle spent its `max_llm_calls`."""
