"""Live job state, in memory, plus the fan-out that feeds SSE.

This exists because the worker and the HTTP handlers share a process, which is
the whole point of the single-process architecture. Postgres carries a durable
checkpoint written on a throttle; this carries every change at full resolution,
for as long as the process lives.
"""
from __future__ import annotations

import queue
import threading


class JobRegistry:
    """Snapshots by job id, and one queue per SSE subscriber."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._snapshots: dict[str, dict] = {}
        self._subscribers: dict[str, list[queue.Queue]] = {}

    def put(self, job_id: str, snapshot: dict) -> None:
        """Replace the snapshot and wake every subscriber.

        A whole snapshot rather than a delta: a slow client that misses frames
        loses nothing, because only the latest state matters.
        """
        with self._lock:
            self._snapshots[job_id] = snapshot
            listeners = list(self._subscribers.get(job_id, ()))
        for listener in listeners:
            try:
                listener.put_nowait(snapshot)
            except queue.Full:
                # The client is not draining. Dropping a frame is correct here:
                # the next one supersedes it.
                pass

    def snapshot(self, job_id: str) -> dict | None:
        with self._lock:
            return self._snapshots.get(job_id)

    def subscribe(self, job_id: str) -> queue.Queue:
        listener: queue.Queue = queue.Queue(maxsize=64)
        with self._lock:
            self._subscribers.setdefault(job_id, []).append(listener)
        return listener

    def unsubscribe(self, job_id: str, listener: queue.Queue) -> None:
        with self._lock:
            listeners = self._subscribers.get(job_id, [])
            if listener in listeners:
                listeners.remove(listener)
            if not listeners:
                self._subscribers.pop(job_id, None)

    def drop(self, job_id: str) -> None:
        """Forget a finished job's live state. Postgres keeps the history."""
        with self._lock:
            self._snapshots.pop(job_id, None)
