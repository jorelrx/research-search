"""`acervo` — the two databases' lifecycle, and nothing else.

Everything that touches the acervo itself moved to the HTTP API
(`acervo-api`): search, catalogue, ingestion, removal, reindexing. What is left
here needs a local shell — starting containers, wiping bind-mounted data — and
would be strange over a network.
"""
from __future__ import annotations

import argparse
import sys

from presentation.cli.commands import infra as infra_command


def _force_utf8() -> None:
    """Windows consoles default to a legacy codepage; the tree/表 output is Unicode."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="acervo", description="Semantic library: parse, ingest and search books."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    infra_command.add_parser(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    parser = build_parser()
    parsed = parser.parse_args(argv)
    return parsed.func(parsed)


if __name__ == "__main__":
    sys.exit(main())
