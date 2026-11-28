"""What a stage had done when quota or a cancellation stopped it.

A stage use case writes state (a diagnosis, a gap made stuck, a proposal row)
before it can raise `AnnotatorUnavailable` or `JobCancelled`. Its result so far
rides on the exception (`exc.partial`), so the cycle can still write the
stage's diary before the job fails.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from shared.exceptions import AnnotatorUnavailable, JobCancelled


@contextmanager
def keeps_partial(out: dict) -> Iterator[None]:
    """Sets `partial = out` on an `AnnotatorUnavailable` or `JobCancelled`
    leaving the block, then lets it rise. `out` is the stage's own result:
    it replaces a `partial` an inner use case set on the way up."""
    try:
        yield
    except (AnnotatorUnavailable, JobCancelled) as exc:
        exc.partial = out
        raise
