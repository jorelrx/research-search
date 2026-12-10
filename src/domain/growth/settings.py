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
    daily_limit: int = 1
    max_book_attempts: int = 3
    invent_every: int = 3
    invent_count: int = 5
    diagnose_questions: int = 3
    librarian_provider: str = ""
    librarian_model: str = ""
    inventor_provider: str = ""
    inventor_model: str = ""
    tune_min_net_wins: int = 3
    tune_judge_calls: int = 15
    writer_provider: str = ""
    writer_model: str = ""
    # The time box of one `growth_mind` run, in minutes; 0 is no limit.
    mind_max_minutes: int = 240
    # The judge calls one `gap_analysis` run may spend.
    analysis_llm_calls: int = 40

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
        if not 0 <= self.daily_limit <= 20:
            errors.append(f"daily_limit must be between 0 and 20, got {self.daily_limit}")
        if not 1 <= self.max_book_attempts <= 20:
            errors.append(
                f"max_book_attempts must be between 1 and 20, got {self.max_book_attempts}")
        if not 1 <= self.invent_every <= 365:
            errors.append(f"invent_every must be between 1 and 365, got {self.invent_every}")
        if not 0 <= self.invent_count <= 20:
            errors.append(f"invent_count must be between 0 and 20, got {self.invent_count}")
        if not 1 <= self.diagnose_questions <= 10:
            errors.append(
                f"diagnose_questions must be between 1 and 10, got {self.diagnose_questions}")
        if not 1 <= self.tune_min_net_wins <= 100:
            errors.append(
                f"tune_min_net_wins must be between 1 and 100, got {self.tune_min_net_wins}")
        if not 0 <= self.tune_judge_calls <= 100:
            errors.append(
                f"tune_judge_calls must be between 0 and 100, got {self.tune_judge_calls}")
        if not 0 <= self.mind_max_minutes <= 1440:
            errors.append(
                f"mind_max_minutes must be between 0 and 1440, got {self.mind_max_minutes}")
        if not 0 <= self.analysis_llm_calls <= 1000:
            errors.append(
                f"analysis_llm_calls must be between 0 and 1000, got {self.analysis_llm_calls}")
        for field in ("judge_provider", "librarian_provider", "inventor_provider", "writer_provider"):
            value = getattr(self, field)
            if value and value not in providers:
                errors.append(f"{field} {value!r} is not one of {', '.join(providers)}")
        return errors
