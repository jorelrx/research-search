"""The gold set on disk: hand-written files plus the per-version growth files."""
from __future__ import annotations

import json
import os
from pathlib import Path

from domain.evaluation.gold import GoldBook, GoldError, validate_books


def load_gold(directories: list[Path],
              optional: tuple[Path, ...] = ()) -> dict[int, GoldBook]:
    """Every book file of the directories, validated together.

    A directory in `directories` must exist; one in `optional` is read only if
    it does.
    """
    for directory in directories:
        if not directory.is_dir():
            raise GoldError(f"gold directory does not exist: {directory}")
    files: list[tuple[str, str, dict]] = []
    for directory in [*directories, *(d for d in optional if d.is_dir())]:
        for path in sorted(directory.glob("*.json")):
            files.append((str(directory), path.name,
                          json.loads(path.read_text(encoding="utf-8"))))
    return validate_books(files)


class GoldFiles:
    """Implements `GoldSource` and `GoldFileStore`."""

    def __init__(self, hand_dir: Path, growth_dir: Path) -> None:
        self._hand = hand_dir
        self._growth = growth_dir

    def questions(self) -> list[dict]:
        books = load_gold([self._hand], (self._growth,))
        return [q for book_id in sorted(books) for q in books[book_id].queries]

    def hand_written(self, book_id: int) -> bool:
        return (self._hand / f"{book_id}.json").is_file()

    def read(self, book_id: int) -> dict | None:
        path = self._growth / f"{book_id}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def write(self, book_id: int, payload: dict) -> str:
        self._growth.mkdir(parents=True, exist_ok=True)
        path = self._growth / f"{book_id}.json"
        tmp = self._growth / f"{book_id}.json.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)
        return str(path)
