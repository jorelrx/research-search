"""Use case: fragment text -> overlapping windows for embedding."""
from __future__ import annotations

import re
from dataclasses import dataclass

from domain.chunking.window import Window
from domain.chunking.chunking_policy import WindowPolicy



@dataclass
class SliceWindows:
    policy: WindowPolicy

    def __call__(self, text: str) -> list[Window]:
        """Slice text into windows of ~target words. Overlapping on purpose."""
        sentences = self._sentences(text)
        if not sentences:
            return []

        sizes = [len(sentence.split()) for sentence in sentences]
        windows: list[Window] = []
        start = 0
        total = len(sentences)

        index = 0
        while start < total:
            end = start
            words = 0
            # first sentence always enters, even if alone it exceeds the target
            while end < total and (end == start or words + sizes[end] <= self.policy.target):
                words += sizes[end]
                end += 1

            windows.append(Window(
                index=index,
                text=" ".join(sentences[start:end])
            ))
            index += 1

            if end >= total:
                break
            # +1 ensures progress even when overlap would ask for regression
            start = max(end - self.policy.overlap_sentences, start + 1)

        return windows

    def _sentences(self, text: str) -> list[str]:
        """Sentence boundary: .!? followed by space.

        Deliberately simple heuristic. Abbreviation ("Mr. Smith") generates an
        extra boundary — the cost is a slightly smaller window, never lost text,
        because no character is discarded along the way.
        """
        parts = re.split(r"(?<=[.!?])\s+", text.strip())
        return [part for part in parts if part]


def window_policy_from_settings() -> WindowPolicy:
    """Build window policy from the current settings."""
    from infrastructure.config.settings import settings
    s = settings()
    return WindowPolicy(
        target=s.window_target,
        overlap_sentences=s.window_overlap_sentences,
    )



