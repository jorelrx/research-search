"""Job handlers: what the worker runs for each `kind`.

Filled in by the mutation endpoints (Task 15). Empty here so the lifespan can
import it — a worker with no handlers fails a job cleanly rather than hanging.
"""
from __future__ import annotations


def build_handlers(container, encode_lock) -> dict:
    return {}
