import pytest

from application.growth.budget import LlmBudget
from domain.growth.budget import BudgetExhausted


class FakeLedger:
    def __init__(self):
        self.calls: dict[tuple[str, str], int] = {}

    def llm_used(self, cycle_id):
        return sum(n for (c, _), n in self.calls.items() if c == cycle_id)

    def add_llm_call(self, cycle_id, role):
        self.calls[(cycle_id, role)] = self.calls.get((cycle_id, role), 0) + 1


def test_spend_records_the_role_until_the_limit():
    budget = LlmBudget(FakeLedger(), "c", 2)
    budget.spend("judge")
    budget.spend("librarian")
    assert (budget.used(), budget.remaining()) == (2, 0)
    with pytest.raises(BudgetExhausted, match="budget exhausted: 2 LLM calls"):
        budget.spend("judge")
    assert budget.ledger.calls == {("c", "judge"): 1, ("c", "librarian"): 1}


def test_a_zero_budget_spends_nothing():
    budget = LlmBudget(FakeLedger(), "c", 0)
    with pytest.raises(BudgetExhausted):
        budget.spend("judge")
    assert budget.ledger.calls == {}


def test_an_unknown_role_is_refused():
    budget = LlmBudget(FakeLedger(), "c", 9)
    with pytest.raises(ValueError):
        budget.spend("nobody")
    assert budget.ledger.calls == {}


def test_remaining_never_goes_below_zero():
    ledger = FakeLedger()
    ledger.add_llm_call("c", "judge")
    ledger.add_llm_call("c", "judge")
    assert LlmBudget(ledger, "c", 1).remaining() == 0
