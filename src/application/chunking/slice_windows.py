"""Use case: fragment text -> overlapping windows for embedding."""
from __future__ import annotations

from dataclasses import dataclass

from domain.chunking.window import Window
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.sentences import split_sentences

@dataclass
class SliceWindows:
    policy: WindowPolicy

    def __call__(self, text: str) -> list[Window]:
        """Slice text into windows of ~target words. Overlapping on purpose."""
        sentences = split_sentences(text)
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
