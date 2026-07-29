"""Record of questions the acervo did not answer.

Holds ONLY the question, no duplicates. The one file `search` is allowed to write.
"""
from __future__ import annotations

from infrastructure.config.settings import settings


class FileUnansweredLog:
    """Implements domain.retrieval.ports.UnansweredLog."""

    def register(self, question: str) -> None:
        clean = " ".join(question.split())
        if not clean:
            return
        path = settings().gaps_file
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = set()
        if path.exists():
            existing = {
                line.strip() for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()
            }
        if clean in existing:
            return
        with path.open("a", encoding="utf-8") as file:
            file.write(clean + "\n")
