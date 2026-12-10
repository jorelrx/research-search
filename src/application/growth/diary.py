"""Write a cycle's diary, and never fail the stage that feeds it.

The diary is derived bookkeeping: a store outage, or a result the translator
cannot read (a partial result, a fake's), is a warning in the log and no
events, never an error of the caller.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from domain.growth.diary import GrowthEvent
from domain.growth.ports import GrowthEventStore

log = logging.getLogger(__name__)

Translator = Callable[..., list[GrowthEvent]]


@dataclass
class GrowthDiary:
    store: GrowthEventStore

    def write(self, cycle_id: str, events: list[GrowthEvent] | Translator, *args) -> int:
        """Write `events` under the cycle `cycle_id`; how many were written.

        `events` is the list itself, or a translator (`stage_events`,
        `launch_events`, ...) called here with `*args`, so that a translator
        that raises is caught like the store. No event never touches the store."""
        if callable(events):
            try:
                events = events(*args)
            except Exception as exc:                              # noqa: BLE001
                log.warning("growth diary: events of %s not translated: %s", cycle_id, exc)
                return 0
        if not events:
            return 0
        try:
            return self.store.add(cycle_id, list(events))
        except Exception as exc:                                  # noqa: BLE001
            log.warning("growth diary: %d events of %s not written: %s",
                        len(events), cycle_id, exc)
            return 0
