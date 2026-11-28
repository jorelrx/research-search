"""Growth settings and their validation."""
from __future__ import annotations

import re
from dataclasses import dataclass

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# A ceiling on a typo: the budget is spent on the subscription's quota.
MAX_LLM_CALLS = 10000


@dataclass
class GrowthSettings:
    enabled: bool = False
    daily_at: str = "03:00"
    judge_sample: int = 20
    gap_merge_score: float = 0.80
    max_llm_calls: int = 80
    judge_provider: str = ""
    judge_model: str = ""

    def validate(self, providers: tuple[str, ...]) -> list[str]:
        errors: list[str] = []
        if not _HHMM.match(self.daily_at):
            errors.append(f"daily_at must be HH:MM (00:00-23:59), got {self.daily_at!r}")
        if not 0 <= self.judge_sample <= 500:
            errors.append(f"judge_sample must be between 0 and 500, got {self.judge_sample}")
        if not 0 < self.gap_merge_score <= 1:
            errors.append(f"gap_merge_score must be in (0, 1], got {self.gap_merge_score}")
        if not 0 <= self.max_llm_calls <= MAX_LLM_CALLS:
            errors.append(f"max_llm_calls must be between 0 and {MAX_LLM_CALLS}, "
                          f"got {self.max_llm_calls}")
        if self.judge_provider and self.judge_provider not in providers:
            errors.append(
                f"judge_provider {self.judge_provider!r} is not one of {', '.join(providers)}")
        return errors
