"""One LLM budget per growth cycle, kept in the ledger so a restart cannot reset it."""
from __future__ import annotations

from dataclasses import dataclass

from domain.growth.budget import BudgetExhausted
from domain.growth.ports import GrowthLedger
from domain.growth.records import LLM_ROLES


@dataclass
class LlmBudget:
    ledger: GrowthLedger
    cycle_id: str
    limit: int

    def used(self) -> int:
        return self.ledger.llm_used(self.cycle_id)

    def remaining(self) -> int:
        return max(0, self.limit - self.used())

    def spend(self, role: str) -> None:
        """Record one call; refuse (before recording) once the limit is reached."""
        if role not in LLM_ROLES:
            raise ValueError(f"unknown LLM role: {role!r}")
        if self.used() >= self.limit:
            raise BudgetExhausted(f"budget exhausted: {self.limit} LLM calls")
        self.ledger.add_llm_call(self.cycle_id, role)
