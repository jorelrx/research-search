"""Neo4j is a derived store: only infrastructure (and the composition root in
presentation) may import its driver or its package."""
from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
_ALLOWED = ("infrastructure", "presentation")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module)
    return names


def test_neo4j_only_inside_infrastructure() -> None:
    offenders = [
        f"{path.relative_to(SRC)} imports {name}"
        for path in sorted(SRC.rglob("*.py"))
        if path.relative_to(SRC).parts[0] not in _ALLOWED
        for name in _imports(path)
        if name == "neo4j" or name.startswith(("neo4j.", "infrastructure.persistence.neo4j"))
    ]
    assert not offenders, "Neo4j leaked outside infrastructure:\n" + "\n".join(offenders)
