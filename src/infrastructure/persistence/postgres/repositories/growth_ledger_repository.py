"""Cycle counter and per-role LLM call count. Implements
`domain.growth.ports.GrowthLedger`."""
from __future__ import annotations

from infrastructure.persistence.postgres.connection import connect


class GrowthLedgerRepository:
    def next_cycle(self) -> int:
        with connect() as connection:
            return connection.execute(
                "UPDATE growth_state SET cycles = cycles + 1 WHERE id = 1 RETURNING cycles"
            ).fetchone()[0]

    def last_invented(self) -> int:
        with connect() as connection:
            return connection.execute(
                "SELECT last_invented FROM growth_state WHERE id = 1").fetchone()[0]

    def set_last_invented(self, cycle: int) -> None:
        with connect() as connection:
            connection.execute("UPDATE growth_state SET last_invented = %s WHERE id = 1",
                               (cycle,))

    def llm_used(self, cycle_id: str) -> int:
        with connect() as connection:
            return int(connection.execute(
                "SELECT coalesce(sum(calls), 0) FROM growth_llm_call WHERE cycle_id = %s",
                (cycle_id,)).fetchone()[0])

    def llm_calls(self, cycle_id: str) -> dict[str, int]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT role, calls FROM growth_llm_call WHERE cycle_id = %s",
                (cycle_id,)).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    def add_llm_call(self, cycle_id: str, role: str) -> None:
        with connect() as connection:
            connection.execute(
                "INSERT INTO growth_llm_call (cycle_id, role, calls) VALUES (%s, %s, 1)"
                " ON CONFLICT (cycle_id, role) DO UPDATE SET calls = growth_llm_call.calls + 1",
                (cycle_id, role))
