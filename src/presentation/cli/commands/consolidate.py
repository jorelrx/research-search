"""`acervo consolidate <ids...>` — reconsolidates assertion[] -> graph, no LLM call."""
from __future__ import annotations

import argparse
from typing import Any

from presentation.cli.container import build
from presentation.progress.rich_reporter import RichProgress


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser(
        "consolidate", help="reconsolidate assertion[] -> graph, without calling an LLM")
    parser.add_argument("ids", nargs="+", type=int)
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    with RichProgress() as progress:
        progress.begin_stage("loading models")
        try:
            container = build(progress=progress)
        finally:
            progress.end_stage()

        # `Consolidate` counts entities + relations inside this stage.
        progress.begin_stage("consolidating the knowledge graph")
        try:
            result = container.consolidate(args.ids)
        finally:
            progress.end_stage()

    print(f"consolidated: {result['entities']} entities affected")
    return 0
