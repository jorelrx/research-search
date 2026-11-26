"""One name per speaker, cached per state of the claims.

`unify_names` is derived from what Postgres holds (the speakers' names and
the catalogue's authors), so nothing is stored: this keeps the last result
and recomputes it only when `fingerprint()` changes — a new annotation brings
a new name and the next read unifies it, with no job.
"""
from __future__ import annotations

import threading
from typing import Callable

from domain.thoughts.mind import unify_names


class NameAliases:
    def __init__(self, fingerprint: Callable[[], tuple[int, int]],
                 load: Callable[[], tuple[dict[str, int], set[str]]]) -> None:
        self._fingerprint = fingerprint
        self._load = load
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None
        self._aliases: dict[str, str] = {}

    def __call__(self) -> dict[str, str]:
        current = self._fingerprint()
        with self._lock:
            if current != self._seen:
                counts, preferred = self._load()
                self._aliases = unify_names(counts, preferred)
                self._seen = current
            return self._aliases
