"""The CLI is now one command. Anything else moved to the API, and a stale
help entry pointing at a deleted command is worse than no help at all."""
from __future__ import annotations

import argparse
from pathlib import Path

from presentation.cli.main import build_parser

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ROOT / "src" / "presentation" / "cli" / "commands"
_THIS_FILE = Path(__file__).resolve()


def _project_py_files(root: Path):
    """Every `.py` file that ships or is exercised — not `.venv`, `.git`,
    `.pytest_cache` or any other dot-directory of tooling state."""
    for path in root.rglob("*.py"):
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        yield path


def test_only_infra_survives_as_a_subcommand() -> None:
    parser = build_parser()
    actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    assert [name for name in actions[0].choices] == ["infra"]


def test_the_deleted_command_modules_are_gone() -> None:
    remaining = {path.stem for path in COMMANDS.glob("*.py")} - {"__init__"}
    assert remaining == {"infra"}


def test_no_user_facing_string_still_names_a_deleted_command() -> None:
    """Two of these leaked into API responses: the coverage gate's
    `use --reingest to ignore` and reindex's `acervo ingest <id>`.

    Rooted at the repo root, not just `src/`: `tools/generate_gold.py` and
    `tests/test_dense_integrity_live.py` both told a reader to run a command
    that no longer exists, and neither lives under `src/` — a scan limited to
    `src/` structurally cannot see either one.
    """
    offenders = []
    for path in _project_py_files(ROOT):
        if "cli" in path.relative_to(ROOT).parts:
            continue
        if path == _THIS_FILE:
            continue  # the stale strings below are this test's data, not a violation
        text = path.read_text(encoding="utf-8")
        for stale in ("acervo ingest", "acervo search", "acervo discover",
                      "acervo reindex", "acervo list", "acervo remove",
                      "--reingest"):
            if stale in text:
                offenders.append(f"{path.relative_to(ROOT)}: {stale!r}")
    assert not offenders, "stale CLI references:\n" + "\n".join(offenders)


def test_no_cli_help_text_still_names_a_deleted_command() -> None:
    """`cli/` is exempt above because `infra`'s own help legitimately says
    `acervo infra ...` — but that exemption was never meant to cover a
    *different* deleted command's name surviving, such as `acervo infra
    status` once telling an operator mid-incident to run `acervo list`, a
    command this same task deleted."""
    src = Path(__file__).resolve().parents[1] / "src"
    cli = src / "presentation" / "cli"
    offenders = []
    for path in cli.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for stale in ("acervo list", "acervo reindex", "acervo search",
                      "acervo discover", "acervo remove"):
            if stale in text:
                offenders.append(f"{path.relative_to(src)}: {stale!r}")
    assert not offenders, "stale command references inside cli/:\n" + "\n".join(offenders)
