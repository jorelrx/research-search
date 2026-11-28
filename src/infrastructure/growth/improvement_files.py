"""`ImprovementMirror`: one markdown file per improvement under `docs/melhorias`.

The database row is the source of truth; the file is a readable copy,
rewritten whenever the row changes and never deleted. The acervo version is in
the file name, so two versions' mirrors never overwrite each other.
"""
from __future__ import annotations

import os
from pathlib import Path

from domain.growth.improvements import Improvement, mirror_name, render_markdown


class ImprovementFiles:
    def __init__(self, directory: Path, version: str) -> None:
        self.directory = Path(directory)
        self.version = version

    def write(self, imp: Improvement) -> str:
        """The path written; `OSError` propagates (the caller logs it)."""
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / mirror_name(imp, self.version)
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.write_text(render_markdown(imp), encoding="utf-8", newline="\n")
            os.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise
        return str(path)
