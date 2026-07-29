"""What the outside world must provide for chunking to happen."""
from __future__ import annotations

from typing import Protocol

from .fragment import Fragment
from .window import Window


class Chunker(Protocol):
    """Turns a BookStructure into a list of fragments."""

    def __call__(self, structure: object) -> list[Fragment]: ...


class WindowSlicer(Protocol):
    """Slices a fragment's text into overlapping windows."""

    def __call__(self, text: str) -> list[Window]: ...
