"""The one architectural invariant this refactor exists to create."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"

FORBIDDEN = {
    "domain": ("application", "infrastructure", "presentation"),
    "application": ("infrastructure", "presentation"),
    "shared": ("domain", "application", "infrastructure", "presentation"),
}

THIRD_PARTY_BANNED_IN_DOMAIN = {
    "bs4", "psycopg", "qdrant_client", "neo4j", "FlagEmbedding",
    "torch", "requests", "openai", "dotenv", "spacy", "gliner", "glirel",
    "rich", "psycopg_pool",
}

# Rendering and transport belong to `presentation`. The `ProgressReporter` port
# exists so ingestion reports progress without knowing about rich; the same
# argument bans HTTP — no use case may learn that a request is what called it.
RENDERING_BANNED_OUTSIDE_PRESENTATION = {
    "rich", "fastapi", "starlette", "pydantic", "uvicorn", "sse_starlette",
}


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def _modules(layer: str) -> list[Path]:
    return sorted((SRC / layer).rglob("*.py"))


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_layer_does_not_import_outward(layer: str) -> None:
    offenders = []
    for path in _modules(layer):
        for root in _imported_roots(path) & set(FORBIDDEN[layer]):
            offenders.append(f"{path.relative_to(SRC)} imports {root}")
    assert not offenders, "dependency rule violated:\n" + "\n".join(offenders)


def test_domain_has_no_third_party_imports() -> None:
    offenders = []
    for path in _modules("domain"):
        for root in _imported_roots(path) & THIRD_PARTY_BANNED_IN_DOMAIN:
            offenders.append(f"{path.relative_to(SRC)} imports {root}")
    assert not offenders, "domain must depend on stdlib only:\n" + "\n".join(offenders)


@pytest.mark.parametrize("layer", ["application", "infrastructure"])
def test_rendering_stays_in_presentation(layer: str) -> None:
    offenders = []
    for path in _modules(layer):
        for root in _imported_roots(path) & RENDERING_BANNED_OUTSIDE_PRESENTATION:
            offenders.append(f"{path.relative_to(SRC)} imports {root}")
    assert not offenders, (
        "terminal rendering belongs to presentation:\n" + "\n".join(offenders))


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
    return modules


# The generative model is reached through `infrastructure.llm` and nowhere
# else: adapters in `infrastructure` use it, and the composition root in
# `presentation` wires `chat_model`; the read path's layers never see it.
@pytest.mark.parametrize("layer", ["domain", "application", "shared"])
def test_only_infrastructure_and_presentation_import_the_llm(layer: str) -> None:
    offenders = []
    for path in _modules(layer):
        for module in _imported_modules(path):
            if module == "infrastructure.llm" or module.startswith("infrastructure.llm."):
                offenders.append(f"{path.relative_to(SRC)} imports {module}")
    assert not offenders, (
        "infrastructure.llm is for infrastructure/presentation only:\n"
        + "\n".join(offenders))
