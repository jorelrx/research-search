"""The cycle number a growth cycle job keeps across a resume.

Live: the get-or-assign is SQL over `growth_cycle_number` and `growth_state`,
and only the throwaway acervo (`isolated_instance`) may have its counter moved.
"""
from __future__ import annotations

import uuid

import pytest

from infrastructure.persistence.postgres.repositories.growth_ledger_repository import (
    GrowthLedgerRepository,
)

pytestmark = pytest.mark.live


def test_cycle_number_is_stable_per_cycle_id(isolated_instance) -> None:
    ledger = GrowthLedgerRepository()
    first, second = (f"resume-test-{uuid.uuid4().hex[:8]}" for _ in range(2))
    number = ledger.cycle_number(first)
    assert ledger.cycle_number(first) == number
    assert ledger.cycle_number(second) == number + 1


def test_a_cycle_number_moves_the_shared_counter(isolated_instance) -> None:
    """The counter stays the one source: a cycle with no job id
    (`next_cycle`) after one with an id gets the next number, never a
    repeat."""
    ledger = GrowthLedgerRepository()
    number = ledger.cycle_number(f"resume-test-{uuid.uuid4().hex[:8]}")
    assert ledger.next_cycle() == number + 1
