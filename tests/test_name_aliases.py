"""`NameAliases`: `unify_names` computed once per state of the claims."""
from __future__ import annotations

from infrastructure.persistence.postgres.repositories.name_aliases import NameAliases


def test_aliases_are_computed_once_per_fingerprint() -> None:
    state = {"fingerprint": (10, 99)}
    loads = []

    def load():
        loads.append(1)
        return {"Wundt": 50, "Wilhelm Wundt": 36}, set()

    aliases = NameAliases(fingerprint=lambda: state["fingerprint"], load=load)
    assert aliases()["Wundt"] == "Wilhelm Wundt"
    assert aliases()["Wundt"] == "Wilhelm Wundt"
    assert len(loads) == 1
    state["fingerprint"] = (11, 100)
    aliases()
    assert len(loads) == 2
