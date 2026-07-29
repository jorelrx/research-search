# Clean Architecture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reorganizar o repositório em camadas de Clean Architecture (`domain` /
`application` / `infrastructure` / `presentation` / `shared`) e traduzir código e dados
persistidos de português para inglês, sem alterar comportamento.

**Architecture:** Camadas no topo de `src/`, módulos dentro de cada camada. Regra de
dependência apontando para dentro: `domain` não importa nada além da stdlib;
`application` importa só `domain` + `shared`; `infrastructure` implementa as `Protocol`s
declaradas em `domain/*/ports.py`; `presentation/cli/container.py` é o único
composition root. Execução por strangler: um bounded context por tarefa, cada uma
terminando com o sistema rodável.

**Tech Stack:** Python 3.11+, `requests`, `beautifulsoup4`, `lxml`, `psycopg[binary]`,
`qdrant-client`, `neo4j`, `FlagEmbedding`, `torch`, `openai`, `python-dotenv`, `pytest`.
Bancos: `postgres:16`, `qdrant/qdrant:v1.12.4`, `neo4j:5.26`.

**Spec:** `docs/superpowers/specs/2026-07-29-clean-architecture-design.md`. O glossário
pt→en completo é a §6 da spec — este plano referencia, não repete.

## Global Constraints

- **Nenhuma mudança de comportamento.** Nenhuma heurística de parsing, regra de
  fragmentação, fórmula de RRF ou consulta é alterada. Rename + remanejo apenas.
- **Idioma:** identificadores, docstrings, comentários e help de CLI em inglês. Prosa de
  documentação (`README.md`, `docs/COMO_USAR.md`, `docs/COMANDOS.md`, `CLAUDE.md`)
  permanece em português; só identificadores e comandos citados dentro dela mudam.
- **Regra de dependência** (§4 da spec) vale em toda tarefa e é verificada por
  `tests/test_dependency_rule.py` a partir da Task 0.
- **Glossário:** todo nome novo vem da §6 da spec. Nada de sinônimo improvisado.
- **Dados persistidos continuam em português até a Task 11.** Nas tasks 1-10 os adapters
  traduzem via `src/infrastructure/persistence/legacy_names.py`.
- **Nenhuma dependência nova** além das já em `requirements.txt`.
- **`domain/` só stdlib.** Nada de `bs4`, `psycopg`, `qdrant_client`, `neo4j`,
  `FlagEmbedding`, `requests`, `openai`.
- **Commits frequentes**, um por tarefa no mínimo, mensagem em inglês no corpo técnico
  seguindo o padrão do repo (`refactor:`, `feat:`, `test:`).
- **Encoding:** todo arquivo lido/escrito com `encoding="utf-8"` explícito (Windows).

## Estrutura de arquivos

Referência: §3 da spec. Resumo do que cada tarefa entrega:

| Task | Camada tocada | Pacote antigo removido |
|---|---|---|
| 0 | `shared/`, `infrastructure/config`, `infrastructure/logging`, `presentation/cli` (esqueleto) | — |
| 1 | `domain/parsing` | — |
| 2 | `infrastructure/parsing`, `application/parsing` | `gutendex_pro/` |
| 3 | `domain/chunking`, `application/chunking` | `research/fragmentar.py` |
| 4 | `domain/documents`, `infrastructure/gutendex`, `infrastructure/persistence/postgres` | `research/fonte.py`, `research/gravar_texto.py` |
| 5 | `domain/embeddings`, `infrastructure/embeddings` | `comum/bge.py` |
| 6 | `domain/vector_store`, `infrastructure/persistence/qdrant` | `comum/qdrant.py`, `research/gravar_vetores.py` |
| 7 | `domain/graph`, `infrastructure/persistence/neo4j` | `comum/neo4j.py`, `research/gravar_grafo.py` |
| 8 | `domain/knowledge`, `infrastructure/nlp`, `infrastructure/llm` | `research/extrair_entidades.py`, `resolver_entidade.py`, `consolidar.py`, `enriquecer.py`, `comum/nlp_local.py`, `comum/llm.py` |
| 9 | `domain/retrieval`, `application/retrieval` | `search/` |
| 10 | `application/ingestion`, `infrastructure/provisioning`, `presentation/cli` completo | `research/`, `infra/`, `comum/` |
| 11 | corte de dados + docs | `legacy_names.py` |

**Três divergências deliberadas em relação à §8 da spec**, todas registradas aqui e a
serem repetidas nos relatórios de tarefa:

1. **`chunking` vem antes de `documents`** (Task 3 antes da 4, invertendo as fases 2 e 3
   da spec). Razão: `gravar_texto.py` grava fragmentos, então o repositório Postgres
   precisa de `domain.chunking.Fragment` já existindo. `chunking` é puro, sem I/O — não
   depende de `documents`.
2. **Sem shims.** A spec previa que cada pacote antigo virasse reexportação fina. Em vez
   disso, cada tarefa atualiza os imports dos consumidores legados e deleta o pacote no
   mesmo commit. Mesmo efeito, menos peças móveis.
3. **O contrato V4 é descontinuado na Task 2** em vez de traduzido. Nada no acervo o
   consome (`research/fonte.py` chama só `obter_v5`); manter os dois contratos custaria
   traduzir `normalizar.py` + `modelos.py` + as baselines `tests/snapshots/v4/` sem
   nenhum consumidor. Redução de escopo, não adição.

---

## Task 0: Scaffold, configuração e a regra de dependência

**Files:**
- Create: `pyproject.toml`
- Create: `src/{domain,application,infrastructure,presentation,shared}/__init__.py` e os
  `__init__.py` dos submódulos listados na §3 da spec
- Create: `src/shared/exceptions/__init__.py`, `src/shared/types/__init__.py`,
  `src/shared/utils/text.py`
- Create: `src/infrastructure/config/settings.py`
- Create: `src/infrastructure/logging/logger.py`
- Create: `src/presentation/cli/main.py`
- Test: `tests/test_dependency_rule.py`

**Interfaces:**
- Consumes: nada.
- Produces:
  - `infrastructure.config.settings.Settings` — dataclass congelada com todos os campos
    de `comum/config.py` renomeados por §6.6 da spec; `settings()` devolve a instância
    única (`functools.lru_cache`).
  - `infrastructure.logging.logger.get_logger(name: str) -> logging.Logger`
  - `shared.utils.text.slug(text: str) -> str`
  - `shared.exceptions.AcervoError`, `InsufficientCoverage`, `SourceNotFound`
  - `presentation.cli.main.main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Criar `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "acervo"
version = "2.0.0"
requires-python = ">=3.11"
dependencies = [
    "requests",
    "beautifulsoup4",
    "lxml",
    "psycopg[binary]",
    "qdrant-client",
    "neo4j",
    "FlagEmbedding",
    "torch",
    "openai",
    "python-dotenv",
]

[project.scripts]
acervo = "presentation.cli.main:main"

[tool.setuptools]
package-dir = {"" = "src"}

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
```

`pythonpath = ["src"]` faz o pytest achar as camadas sem instalar o pacote.

- [ ] **Step 2: Criar a árvore de pacotes vazia**

Criar `__init__.py` vazio em cada diretório da §3 da spec. Comando:

```bash
python - <<'EOF'
from pathlib import Path
dirs = """
domain/documents domain/parsing domain/chunking domain/embeddings domain/vector_store
domain/graph domain/knowledge domain/retrieval domain/llm domain/ingestion
application/documents application/parsing application/chunking application/embeddings
application/vector_store application/graph application/knowledge application/retrieval
application/ingestion
infrastructure/config infrastructure/logging infrastructure/gutendex infrastructure/parsing
infrastructure/persistence infrastructure/persistence/postgres
infrastructure/persistence/postgres/repositories infrastructure/persistence/qdrant
infrastructure/persistence/qdrant/repositories infrastructure/persistence/neo4j
infrastructure/persistence/neo4j/repositories infrastructure/embeddings infrastructure/nlp
infrastructure/llm infrastructure/provisioning
presentation presentation/cli presentation/cli/commands
shared shared/contracts shared/exceptions shared/types shared/utils
domain application infrastructure
""".split()
for d in dirs:
    p = Path("src") / d
    p.mkdir(parents=True, exist_ok=True)
    (p / "__init__.py").touch()
EOF
```

- [ ] **Step 3: Escrever `src/infrastructure/config/settings.py`**

Tradução direta de `comum/config.py` por §6.6 da spec. Continua sendo o único módulo
que lê ambiente.

```python
"""Central configuration: reads .env and exposes typed constants.

The only module allowed to read environment variables. Everything else imports
from here, so that changing a value is a one-place edit.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parents[3]


def _text(key: str, default: str) -> str:
    return os.getenv(key, default)


def _integer(key: str, default: int) -> int:
    return int(os.getenv(key, str(default)))


def _real(key: str, default: float) -> float:
    return float(os.getenv(key, str(default)))


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT

    # databases
    postgres_dsn: str = field(default_factory=lambda: _text(
        "POSTGRES_DSN", "postgresql://acervo:acervo@localhost:5432/acervo"))
    qdrant_url: str = field(default_factory=lambda: _text(
        "QDRANT_URL", "http://localhost:6333"))
    neo4j_uri: str = field(default_factory=lambda: _text(
        "NEO4J_URI", "bolt://localhost:7687"))
    neo4j_user: str = field(default_factory=lambda: _text("NEO4J_USER", "neo4j"))
    neo4j_password: str = field(default_factory=lambda: _text(
        "NEO4J_PASSWORD", "acervo123"))

    # models
    embedding_model: str = field(default_factory=lambda: _text(
        "EMBEDDING_MODEL", "BAAI/bge-m3"))
    reranker_model: str = field(default_factory=lambda: _text(
        "RERANKER_MODEL", "BAAI/bge-reranker-v2-m3"))
    models_dir: Path = field(default_factory=lambda: Path(
        _text("MODELS_DIR", "./dados/modelos")).resolve())
    device: str = field(default_factory=lambda: _text("DEVICE", "auto"))
    dense_dim: int = 1024

    # chunking
    fragment_target: int = field(default_factory=lambda: _integer("FRAGMENT_TARGET", 350))
    fragment_ceiling: int = field(default_factory=lambda: _integer("FRAGMENT_CEILING", 700))
    fragment_minimum: int = field(default_factory=lambda: _integer("FRAGMENT_MINIMUM", 25))
    min_coverage: float = field(default_factory=lambda: _real("MIN_COVERAGE", 0.90))
    chunker_version: str = "1.0"

    # retrieval windows
    window_target: int = field(default_factory=lambda: _integer("WINDOW_TARGET", 150))
    window_overlap_sentences: int = field(default_factory=lambda: _integer(
        "WINDOW_OVERLAP_SENTENCES", 1))


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()
```

**Antes de escrever, ler `comum/config.py` inteiro** e portar TODOS os campos —
incluindo os que não aparecem no recorte acima (`PESOS`, `RRF_K`, `TOP_PADRAO`,
`LIMITE_ESTRATEGIA`, `TIMEOUT_ESTRATEGIA`, `COLECAO_*`, `ARQUIVO_LACUNAS`, constantes de
LLM). Nenhum campo pode ficar para trás; a §6.6 da spec dá o nome novo de cada um.

- [ ] **Step 4: Escrever `src/infrastructure/logging/logger.py`**

```python
"""Process-wide logger. Replaces the scattered print() calls."""
from __future__ import annotations

import logging
import sys

_CONFIGURED = False


def _configure() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root = logging.getLogger("acervo")
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    _configure()
    return logging.getLogger(f"acervo.{name}")
```

Progresso destinado ao usuário (as linhas `1/6 obtendo…`, a árvore, a tabela de
`listar`) continua em `print()` dentro de `presentation/`. O logger é para o resto.

- [ ] **Step 5: Escrever `src/shared/exceptions/__init__.py`**

```python
"""Exceptions shared across layers."""
from __future__ import annotations


class AcervoError(Exception):
    """Base for every error this system raises on purpose."""


class InsufficientCoverage(AcervoError):
    """The parser lost too much content — the book does not enter the acervo."""


class SourceNotFound(AcervoError):
    """No book matched the given id or search term."""
```

- [ ] **Step 6: Escrever `src/shared/utils/text.py`**

Porte de `comum/texto.py`. A dependência de `sem_acento` some: a função é copiada para
`shared/utils/text.py` porque `shared` não pode importar `domain`.

```python
"""Text normalisation for keys and identifiers."""
from __future__ import annotations

import unicodedata


def strip_accents(text: str) -> str:
    """'Ação' -> 'Acao'."""
    normalised = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in normalised if not unicodedata.combining(c))


def slug(text: str) -> str:
    """'Machado de Assis' -> 'machado-de-assis'."""
    clean = strip_accents(text or "").lower()
    return "-".join(
        part for part in "".join(
            c if c.isalnum() else " " for c in clean
        ).split()
    )
```

**Verificar contra o original:** `gutendex_pro/texto.py::sem_acento` pode ter tratamento
extra (ex.: `ß`, `æ`). Ler a implementação atual e replicar exatamente — `slug` alimenta
chaves de entidade gravadas no grafo, e uma diferença aqui muda chave de nó.

- [ ] **Step 7: Escrever o esqueleto da CLI**

```python
"""acervo — single entrypoint for the semantic library."""
from __future__ import annotations

import argparse
import sys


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
    parser.add_subparsers(dest="command", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    parser = build_parser()
    parsed = parser.parse_args(argv)
    parser.error(f"command not wired yet: {parsed.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
```

Cada tarefa seguinte registra o seu subcomando aqui. O comentário sobre UTF-8 vem de
`gutendex_pro/cli.py` e `search/cli.py`, que fazem o mesmo — a razão é real, não
decorativa.

- [ ] **Step 8: Escrever o teste da regra de dependência**

```python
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
```

- [ ] **Step 9: Rodar o teste e confirmar que passa (vacuamente, com `src/` vazio)**

Run: `python -m pytest tests/test_dependency_rule.py -v`
Expected: 4 PASSED (3 camadas parametrizadas + o teste de terceiros). Passar com a
árvore vazia é o esperado — o teste vira significativo a partir da Task 1.

- [ ] **Step 10: Instalar em modo editável e conferir o console script**

Run:
```bash
pip install -e .
acervo --help
```
Expected: o help do `argparse` com `prog: acervo`. Qualquer subcomando ainda erra com
"command not wired yet" — correto nesta fase.

- [ ] **Step 11: Commit**

```bash
git add pyproject.toml src tests/test_dependency_rule.py
git commit -m "feat: scaffold clean architecture layers, settings and dependency rule test"
```

---

## Task 1: `domain/parsing` — o contrato de saída e as regras de rótulo

**Files:**
- Create: `src/domain/parsing/book_structure.py`
- Create: `src/domain/parsing/paragraph.py`
- Create: `src/domain/parsing/diagnostics.py`
- Create: `src/domain/parsing/label_rules.py`
- Create: `src/domain/parsing/ports.py`
- Read (não modificar ainda): `gutendex_pro/modelos.py`, `modelos_v5.py`, `texto.py`

**Interfaces:**
- Consumes: `shared.utils.text.strip_accents`.
- Produces:
  - `Mark(word_offset: int, type: str, value: str)`
  - `Paragraph(number, path, text, type, lines, items, cells, marks, page, anchor)`
  - `Footnote(id, label, text, references: list[str])`
  - `Division` — recursiva, campos traduzidos de `gutendex_pro.modelos_v5.Divisao`
  - `BookStructure` — traduzido de `LivroV5`: `divisions`, `footnotes`, `original_toc`,
    `diagnostics`, `statistics`, metadados bibliográficos
  - `Diagnostics(strategy, confidence, text_coverage, html_levels, synthetic_nodes,
    warnings: list[str])`
  - `label_rules.roman_to_int`, `parse_heading`, `classify_role`, `division_type_of`
  - `ports.DocumentParser` — `Protocol` com `parse(html: str, metadata: dict) ->
    BookStructure`

- [ ] **Step 1: Ler as três fontes por inteiro**

`gutendex_pro/modelos.py` (241 linhas), `gutendex_pro/modelos_v5.py` (133) e
`gutendex_pro/texto.py` (156). Os nomes de campo dessas dataclasses são o contrato JSON
— cada um precisa aparecer traduzido, nenhum pode sumir.

- [ ] **Step 2: Escrever `paragraph.py`**

```python
"""The paragraph payload: plain text plus every structure the HTML carried."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Mark:
    """An in-text event that plain text would silently drop.

    type: "note" | "page" | "sidenote"
    """
    word_offset: int
    type: str
    value: str


@dataclass
class Paragraph:
    number: int
    path: str
    text: str                                   # plain, always present, search-ready
    type: str = "paragraph"                     # paragraph | verse | pre | list | table
    lines: list[str] = field(default_factory=list)        # verse/pre
    items: list[str] = field(default_factory=list)        # list
    cells: list[list[str]] = field(default_factory=list)  # table
    marks: list[Mark] = field(default_factory=list)
    page: str | None = None
    anchor: str = ""


@dataclass
class Footnote:
    id: str
    label: str
    text: str
    references: list[str] = field(default_factory=list)   # paths of the calling paragraphs
```

Traduzir os nomes conforme §6.2 da spec: `linhas→lines`, `itens→items`,
`celulas→cells`, `marcas→marks`, `offset_palavra→word_offset`, `rotulo→label`,
`referencias→references`, `ancora→anchor`, `pagina→page`.

- [ ] **Step 3: Escrever `book_structure.py` e `diagnostics.py`**

`Division` traduz `gutendex_pro.modelos_v5.Divisao` campo a campo:
`numero→number` `caminho→path` `titulo→title` `rotulo→label`
`numero_detectado→detected_number` `papel→role` `tipo→type` `origem→origin`
`ancora→anchor` `sintetico→synthetic` `confirmado_pelo_indice→confirmed_by_toc`
`confianca→confidence` `paragrafos→paragraphs` `divisoes→divisions`.

`BookStructure` traduz `LivroV5`, e `Diagnostics` traduz `Diagnostico`:
`estrategia→strategy` `confianca→confidence` `cobertura_texto→text_coverage`
`niveis_html→html_levels` `nos_sinteticos→synthetic_nodes` `avisos→warnings`.

Preservar `Statistics` (`Estatisticas`) com todos os contadores traduzidos.

- [ ] **Step 4: Escrever `label_rules.py`**

Porte de `gutendex_pro/texto.py`, que já é stdlib-only. Traduzir:
`romano_para_int→roman_to_int` `sem_acento→strip_accents` (reexportar de
`shared.utils.text`, não duplicar) `analisar_titulo→parse_heading`
`classificar_papel→classify_role` `tipo_de_divisao→division_type_of`
`RE_ORD/RE_NUM/RE_DIVISAO/ORDINAIS` mantêm a forma, com nome traduzido
(`ORDINALS`, `RE_DIVISION`…).

**Os valores dos papéis (`conteudo`, `prefacio`, `apendice`, …) são dados, não
identificadores** — mas viram inglês porque vão para colunas do banco:
`content`, `preface`, `introduction`, `appendix`, `notes`, `glossary`,
`index`, `bibliography`, `dedication`, `epigraph`, `acknowledgements`, `prologue`,
`epilogue`, `title_page`, `colophon`. Os *padrões de reconhecimento* (as regex que
casam "PREFÁCIO", "PREFACE") **não mudam** — só o rótulo produzido.

- [ ] **Step 5: Escrever `ports.py`**

```python
"""What the outside world must provide for parsing to happen."""
from __future__ import annotations

from typing import Any, Protocol

from .book_structure import BookStructure


class DocumentParser(Protocol):
    """Turns a Gutenberg HTML document into the standard structure."""

    def parse(self, html: str, metadata: dict[str, Any]) -> BookStructure: ...


class BookSource(Protocol):
    """Fetches raw HTML and bibliographic metadata for a book."""

    def fetch_html(self, book_id: int) -> str: ...

    def fetch_metadata(self, book_id: int) -> dict[str, Any]: ...
```

- [ ] **Step 6: Rodar o teste da regra de dependência**

Run: `python -m pytest tests/test_dependency_rule.py -v`
Expected: PASS. Se falhar com "domain imports bs4", algum modelo trouxe import de
parsing junto — remover.

- [ ] **Step 7: Commit**

```bash
git add src/domain/parsing
git commit -m "feat: add domain/parsing contracts and pure label rules"
```

---

## Task 2: `infrastructure/parsing` + `application/parsing`, e a morte do `gutendex_pro`

**Files:**
- Create: `src/infrastructure/parsing/html_utils.py` (de `gutendex_pro/html_util.py`)
- Create: `src/infrastructure/parsing/metadata.py` (de `metadados.py`)
- Create: `src/infrastructure/parsing/toc.py` (de `indice.py`)
- Create: `src/infrastructure/parsing/strategies.py` (de `estrategias.py`)
- Create: `src/infrastructure/parsing/normalise.py` (de `normalizar_v5.py`)
- Create: `src/infrastructure/parsing/gutenberg_parser.py` (de `parser.py`, implementa
  `DocumentParser`)
- Create: `src/application/parsing/parse_document.py`
- Create: `src/presentation/cli/commands/parse.py`
- Modify: `src/presentation/cli/main.py` (registrar `parse`)
- Modify: `tools/snapshot.py` (apontar para os módulos novos)
- Modify: `research/fonte.py`, `research/fragmentar.py`, `comum/texto.py` (imports)
- Delete: `gutendex_pro/`
- Test: `tests/snapshots/{v4,v5}/` regravados

**Interfaces:**
- Consumes: tudo de `domain/parsing` (Task 1); `infrastructure.config.settings`.
- Produces:
  - `infrastructure.parsing.gutenberg_parser.GutenbergParser` — implementa
    `DocumentParser`
  - `application.parsing.parse_document.ParseDocument` — `__call__(reference: int | str,
    language: str | None = None) -> BookStructure`

**Decisão de escopo:** o contrato **V4** (`Livro`, `parsear_html`, `normalizar.py`) é
usado apenas pela CLI antiga e pelas baselines `tests/snapshots/v4/`. Nada no acervo o
consome — `research/fonte.py` chama só `obter_v5`. **V4 é descontinuado nesta tarefa**:
`normalizar.py`, `modelos.py` (parte V4) e `tests/snapshots/v4/` são removidos.
`acervo parse` passa a ter só o contrato V5. Isto é uma redução de escopo em relação à
spec, que assumia os dois contratos — registrar no relatório da tarefa.

- [ ] **Step 1: Congelar a saída atual, antes de qualquer mudança**

```bash
python tools/snapshot.py --update
git stash list   # confirmar que nada ficou pendente
cp -r tests/snapshots /tmp/snapshots-pt
```

`/tmp/snapshots-pt` é a referência para o Step 9. Sem esse passo, não há como conferir
que a tradução não mudou comportamento.

- [ ] **Step 2: Mover os módulos que tocam BeautifulSoup**

Copiar arquivo a arquivo, traduzindo identificadores e docstrings. Ordem (respeita a
dependência interna que o `CLAUDE.md` documenta): `html_utils` → `metadata` → `toc` →
`strategies` → `normalise` → `gutenberg_parser`.

Renomes de topo:

| antigo | novo |
|---|---|
| `_texto` / `_texto_com_marcas` | `_text` / `_text_with_marks` |
| `_classes` / `_epub_type` | `_classes` / `_epub_type` |
| `_tipo_paragrafo` / `_ancora_de` / `_paragrafo_de` | `_paragraph_type` / `_anchor_of` / `_paragraph_of` |
| `_eh_container_verso` / `_linhas_de` / `_itens_de` / `_celulas_de` | `_is_verse_container` / `_lines_of` / `_items_of` / `_cells_of` |
| `_headings_reais` | `_real_headings` |
| `HEADINGS` / `BLOCOS_CONTEUDO` / `TAGS_INLINE` / `SELETORES_BOILERPLATE` | `HEADINGS` / `CONTENT_BLOCKS` / `INLINE_TAGS` / `BOILERPLATE_SELECTORS` |
| `extrair_indice` / `_indice_inverte_headings` | `extract_toc` / `_toc_inverts_headings` |
| `_estrategia_indice` / `_construir_por_headings` / `_reconciliar_com_indice` | `_toc_strategy` / `_build_from_headings` / `_reconcile_with_toc` |
| `_estrategia_containers` / `_estrategia_pseudo` / `_estrategia_separadores` | `_container_strategy` / `_pseudo_strategy` / `_separator_strategy` |
| `extrair_metadados_header` | `extract_header_metadata` |
| `_parsear_estrutura` / `parsear_html_v5` | `_parse_structure` / `parse_html` |
| `coletar_notas_v5` / `calcular_estatisticas_v5` / `calcular_confianca` | `collect_footnotes` / `compute_statistics` / `compute_confidence` |
| `_No` | `_Node` |
| `data-sintetico="1"` | `data-synthetic="1"` |

Os nomes das *estratégias* gravados em `diagnostics.strategy` viram
`toc | headings | containers | pseudo | separators | document`.

**As `avisos[]` são texto para humano** e passam a inglês junto com o resto.

- [ ] **Step 3: Escrever `gutenberg_parser.py` implementando a porta**

```python
"""GutenbergParser: HTML -> BookStructure. The only DocumentParser implementation."""
from __future__ import annotations

from typing import Any

from domain.parsing.book_structure import BookStructure

from .strategies import segment
from .toc import extract_toc


class GutenbergParser:
    """Implements domain.parsing.ports.DocumentParser."""

    def parse(self, html: str, metadata: dict[str, Any]) -> BookStructure:
        ...  # o corpo é o de gutendex_pro/parser.py::parsear_html_v5, traduzido
```

O corpo é o pipeline existente, sem alteração de lógica: metadados → remover
boilerplate → extrair índice → cascata de estratégias → normalizar → notas →
estatísticas → confiança.

- [ ] **Step 4: Escrever `application/parsing/parse_document.py`**

```python
"""Use case: reference -> parsed structure. Knows no HTML."""
from __future__ import annotations

from dataclasses import dataclass

from domain.parsing.book_structure import BookStructure
from domain.parsing.ports import BookSource, DocumentParser


@dataclass
class ParseDocument:
    source: BookSource
    parser: DocumentParser

    def __call__(self, book_id: int) -> BookStructure:
        html = self.source.fetch_html(book_id)
        metadata = self.source.fetch_metadata(book_id)
        return self.parser.parse(html, metadata)
```

O adapter concreto de `BookSource` chega na Task 4. Até lá, `acervo parse` usa uma
implementação mínima em `infrastructure/gutendex/` movida de `gutendex_pro/cliente.py`
— **mover o cliente inteiro agora**, já que `gutendex_pro/` é deletado nesta tarefa:
`src/infrastructure/gutendex/client.py`, com `GutendexClient` → `GutendexSource`,
`obter_html→fetch_html`, `.cache_gutendex/` preservado como está.

- [ ] **Step 5: Registrar `acervo parse`**

`src/presentation/cli/commands/parse.py`, portado de `gutendex_pro/cli.py` sem as flags
`--v5` (agora é o único contrato) e com os nomes novos: `--arvore→--tree`,
`--trechos→--samples`, `--sem-cache→--no-cache`, `--idioma→--language`.

Em `main.py`, registrar o subparser e despachar.

- [ ] **Step 6: Atualizar os consumidores legados**

Sem shims: `research/fonte.py`, `research/fragmentar.py` e `comum/texto.py` passam a
importar de `infrastructure.gutendex`, `domain.parsing` e `shared.utils.text`. São 4
linhas de import em 3 arquivos. (A spec previa shims; atualizar direto é mais simples e
tem o mesmo efeito — registrar como refinamento no relatório.)

- [ ] **Step 7: Deletar `gutendex_pro/`**

```bash
git rm -r gutendex_pro
```

- [ ] **Step 8: Apontar `tools/snapshot.py` para o parser novo**

Trocar o import e remover o braço V4. A estrutura de `tests/snapshots/v5/` permanece.

- [ ] **Step 9: Conferir equivalência antes de regravar as baselines**

Este é o único ponto do plano em que a tradução é verificada mecanicamente. Script
descartável:

```bash
python - <<'EOF'
import json, pathlib, subprocess, sys

RENAMES = {  # §6.2 da spec, só as chaves que aparecem no JSON V5
    "divisoes": "divisions", "paragrafos": "paragraphs", "numero": "number",
    "caminho": "path", "titulo": "title", "rotulo": "label",
    "numero_detectado": "detected_number", "papel": "role", "tipo": "type",
    "origem": "origin", "ancora": "anchor", "sintetico": "synthetic",
    "confirmado_pelo_indice": "confirmed_by_toc", "confianca": "confidence",
    "texto": "text", "linhas": "lines", "itens": "items", "celulas": "cells",
    "marcas": "marks", "offset_palavra": "word_offset", "valor": "value",
    "pagina": "page", "referencias": "references", "notas_rodape": "footnotes",
    "indice_original": "original_toc", "diagnostico": "diagnostics",
    "estatisticas": "statistics", "estrategia": "strategy",
    "cobertura_texto": "text_coverage", "niveis_html": "html_levels",
    "nos_sinteticos": "synthetic_nodes", "avisos": "warnings",
}

def translate(node):
    if isinstance(node, dict):
        return {RENAMES.get(k, k): translate(v) for k, v in node.items()}
    if isinstance(node, list):
        return [translate(v) for v in node]
    return node

subprocess.run([sys.executable, "tools/snapshot.py", "--update"], check=True)
divergent = []
for new in sorted(pathlib.Path("tests/snapshots/v5").glob("*.json")):
    old = pathlib.Path("/tmp/snapshots-pt/v5") / new.name
    expected = translate(json.loads(old.read_text(encoding="utf-8")))
    actual = json.loads(new.read_text(encoding="utf-8"))
    if expected != actual:
        divergent.append(new.name)
print("DIVERGENTES:", divergent or "nenhum")
EOF
```

Expected: `DIVERGENTES: nenhum`.

**Se algum livro divergir, parar e investigar** — `warnings[]` traduzidos vão divergir
por serem prosa, e isso é esperado; qualquer divergência **estrutural** (número de
divisões, caminhos, textos) é bug de tradução e precisa ser corrigido antes de seguir.
Comparar ignorando `warnings` se necessário, mas conferir a lista de avisos à mão.

- [ ] **Step 10: Conferir a CLI nova**

Run:
```bash
acervo parse 1497 --tree
acervo parse 55201 --tree
```
Expected: árvore com a mesma quantidade de divisões que antes; linha de estatísticas e
avisos em inglês.

- [ ] **Step 11: Commit**

```bash
git add -A
git commit -m "refactor: move parsing into infrastructure/application layers, drop gutendex_pro and the V4 contract"
```

---

## Task 3: `domain/chunking` + `application/chunking`

**Files:**
- Create: `src/domain/chunking/fragment.py`
- Create: `src/domain/chunking/window.py`
- Create: `src/domain/chunking/chunking_policy.py`
- Create: `src/domain/chunking/ports.py`
- Create: `src/application/chunking/chunk_book.py`
- Create: `src/application/chunking/slice_windows.py`
- Modify: `research/fragmentar.py` → deletado; `research/ingerir.py` e
  `research/gravar_vetores.py` passam a usar os novos
- Test: `tests/test_windows.py` (movido de `tests/test_trechos.py`)

**Interfaces:**
- Consumes: `domain.parsing.book_structure.BookStructure`/`Division`/`Paragraph`;
  `shared.utils.text.slug`.
- Produces:
  - `Fragment` — traduzido de `comum.modelos.Fragmento`, com a `@property key`
  - `Window(index: int, text: str)`
  - `ChunkingPolicy(target: int, ceiling: int, minimum: int, editorial_roles:
    frozenset[str])` — dataclass congelada, sem acesso a `settings`
  - `application.chunking.chunk_book.policy_from_settings() -> ChunkingPolicy`
  - `WindowPolicy(target: int, overlap_sentences: int)`
  - `ChunkBook.__call__(structure: BookStructure) -> list[Fragment]`
  - `SliceWindows.__call__(text: str) -> list[Window]`

- [ ] **Step 1: Ler `research/fragmentar.py` inteiro (281 linhas)**

As regras estão no docstring do módulo e precisam sobreviver traduzidas: alvo 250-450
palavras, teto duro 700, corte em fronteira de parágrafo, sem sobreposição, nunca cruza
divisão, bloco de verso nunca é partido, `< 25` palavras funde no seguinte, grafia não é
modernizada.

- [ ] **Step 2: Escrever `fragment.py` e `window.py`**

`Fragment` traduz `comum.modelos.Fragmento` por §6.2 da spec:
`livro_id→book_id` `caminho→path` `obra_chave→work_key` `ordem_global→global_order`
`texto→text` `texto_indexado→indexed_text` `estrutura→structure` `marcas→marks`
`trilha→breadcrumb` `caminho_divisao→division_path` `titulo_divisao→division_title`
`ancora→anchor` `tipo→type` `papel→role` `voz→voice` `idioma→language`
`config_fts→fts_config` `autores→authors` `ano→year` `n_palavras→word_count`
`pagina→page` `confianca→confidence` `divisao_sintetica→synthetic_division`
`indexavel→indexable`, e `chave→key` (a property).

```python
@dataclass
class Window:
    """A retrieval slice of a fragment. Overlapping on purpose."""
    index: int
    text: str
```

- [ ] **Step 3: Escrever `chunking_policy.py`**

A regra deixa de ler config; recebe valores.

```python
"""The chunking rules, as data. No I/O, no environment."""
from __future__ import annotations

from dataclasses import dataclass

# Roles whose text belongs to the editorial apparatus, not to the author.
EDITORIAL_ROLES = frozenset({
    "preface", "introduction", "notes", "appendix", "glossary", "index",
    "bibliography", "dedication", "epigraph", "acknowledgements",
    "prologue", "epilogue",
})


@dataclass(frozen=True)
class ChunkingPolicy:
    target: int
    ceiling: int
    minimum: int
    editorial_roles: frozenset[str] = EDITORIAL_ROLES


@dataclass(frozen=True)
class WindowPolicy:
    target: int
    overlap_sentences: int
```

A lista completa de papéis vem de `research/fragmentar.py::_PAPEIS_APARATO`, traduzida
com os rótulos definidos na Task 1 Step 4. Conferir que nenhum papel ficou de fora.

- [ ] **Step 4: Escrever `chunk_book.py` e `slice_windows.py`**

Porte de `fragmentar()` e `trechos_de()`, recebendo a policy no construtor:

```python
@dataclass
class ChunkBook:
    policy: ChunkingPolicy

    def __call__(self, structure: BookStructure) -> list[Fragment]:
        ...  # corpo de research/fragmentar.py::fragmentar, traduzido
```

`ChunkingPolicy.from_settings()` fica em `application/`, não no domínio — o domínio não
conhece `settings`. Colocar como classmethod em `application/chunking/chunk_book.py`:

```python
def policy_from_settings() -> ChunkingPolicy:
    s = settings()
    return ChunkingPolicy(target=s.fragment_target, ceiling=s.fragment_ceiling,
                          minimum=s.fragment_minimum)
```

- [ ] **Step 5: Mover e traduzir o teste**

`tests/test_trechos.py` → `tests/test_windows.py`, com os nomes novos. Ler o arquivo
atual (93 linhas) e traduzir nomes de teste e asserções; **os casos de teste em si não
mudam**.

- [ ] **Step 6: Rodar os testes**

Run: `python -m pytest tests/test_windows.py tests/test_dependency_rule.py -v`
Expected: todos PASSED.

- [ ] **Step 7: Ligar o pipeline antigo aos módulos novos**

`research/ingerir.py` e `research/gravar_vetores.py` passam a importar `ChunkBook` /
`SliceWindows`. `research/fragmentar.py` é deletado.

- [ ] **Step 8: Verificação manual**

Run: `python -m research ingerir 1497 --forcar`
Expected: mesma contagem de fragmentos e de indexáveis que a execução anterior. Anotar
os números; se mudarem, é regressão na fragmentação.

- [ ] **Step 9: Commit**

```bash
git add -A
git commit -m "refactor: move chunking rules into domain, policy injected instead of read from config"
```

---

## Task 4: `domain/documents` + persistência Postgres + fonte Gutendex

**Files:**
- Create: `src/domain/documents/{book,author,division,note}.py`, `ports.py`
- Create: `src/infrastructure/persistence/legacy_names.py`
- Create: `src/infrastructure/persistence/postgres/connection.py`
- Create: `src/infrastructure/persistence/postgres/repositories/{book,fragment,note,ingestion}_repository.py`
- Create: `src/application/documents/{fetch_book,discover_books,hydrate_passages}.py`
- Modify: `src/infrastructure/gutendex/client.py` (implementa `BookSource` + `discover`)
- Delete: `research/fonte.py`, `research/gravar_texto.py`
- Test: verificação manual

**Interfaces:**
- Consumes: `domain.parsing.*`, `domain.chunking.Fragment`, `application.parsing.ParseDocument`.
- Produces:
  - `Book(id, work_key, title, subtitle, languages, publication_year, publisher,
    subjects, gutenberg_url, html_url, strategy, confidence, coverage, warnings)`
  - `Author(slug, name, birth_year, death_year)`
  - `ports.BookWriter` / `ports.BookReader` / `ports.FragmentWriter` /
    `ports.FragmentReader` / `ports.IngestionStateWriter`
  - `FetchBook.__call__(book_id) -> tuple[Book, BookStructure]`
  - `DiscoverBooks.__call__(term, language=None, limit=10) -> list[dict]`
  - `HydratePassages.__call__(keys: list[str]) -> list[Fragment]`

- [ ] **Step 1: Escrever `legacy_names.py`**

O módulo que permite código inglês escrever em banco português até a Task 11.

```python
"""Temporary bridge: English attribute names -> the Portuguese schema still in place.

Deleted in the final task, when the schema itself is translated. Until then every
SQL string is built through `table()` and `column()` so that the flip is a
one-file change.
"""
from __future__ import annotations

TABLES = {
    "book": "livro", "author": "autor", "book_author": "livro_autor",
    "division": "divisao", "fragment": "fragmento", "note": "nota",
    "ingestion": "ingestao", "enrichment": "enriquecimento",
    "enrichment_batch": "enriquecimento_janela", "assertion": "assercao",
    "schema_version": "versao_esquema",
}

COLUMNS = {
    "book_id": "livro_id", "work_key": "obra_chave", "title": "titulo",
    "subtitle": "subtitulo", "languages": "idiomas",
    "publication_year": "ano_publicacao", "publisher": "editora",
    "subjects": "assuntos", "gutenberg_url": "url_gutenberg",
    "html_url": "url_html", "strategy": "estrategia", "confidence": "confianca",
    "coverage": "cobertura", "warnings": "avisos", "ingested_at": "ingerido_em",
    "name": "nome", "birth_year": "ano_nascimento", "death_year": "ano_morte",
    "contribution": "papel", "path": "caminho", "parent_path": "caminho_pai",
    "order": "ordem", "depth": "profundidade", "type": "tipo", "role": "papel",
    "voice": "voz", "label": "rotulo", "detected_number": "numero_detectado",
    "anchor": "ancora", "origin": "origem", "synthetic": "sintetico",
    "summary": "resumo", "summary_level": "resumo_nivel",
    "global_order_start": "ordem_global_inicio", "global_order_end": "ordem_global_fim",
    "fragment_count": "n_fragmentos", "word_count": "n_palavras",
    "title_tsv": "tsv_titulo", "division_path": "caminho_divisao",
    "global_order": "ordem_global", "breadcrumb": "trilha",
    "division_title": "titulo_divisao", "text": "texto",
    "indexed_text": "texto_indexado", "language": "idioma",
    "fts_config": "config_fts", "authors": "autores", "year": "ano",
    "page": "pagina", "synthetic_division": "divisao_sintetica",
    "indexable": "indexavel", "structure": "estrutura", "marks": "marcas",
    "note_id": "id_nota", "references": "referencias", "stage": "etapa",
    "status": "estado", "error": "erro", "chunker_version": "versao_fragmentador",
    "model_version": "versao_modelo", "updated_at": "atualizado_em",
    "provider": "provedor", "model": "modelo", "tier": "nivel",
    "tier_label": "rotulo_nivel", "started_at": "iniciado_em",
    "finished_at": "concluido_em", "batches_ok": "janelas_ok",
    "batches_failed": "janelas_erro", "enrichment_id": "enriquecimento_id",
    "batch": "janela", "start_path": "caminho_inicio", "end_path": "caminho_fim",
    "subject": "sujeito", "predicate": "verbo", "object": "objeto",
    "source_path": "origem_caminho", "content": "conteudo", "weight": "peso",
    "created_at": "criado_em", "version": "versao", "applied_at": "aplicado_em",
}


def table(name: str) -> str:
    return TABLES.get(name, name)


def column(name: str) -> str:
    return COLUMNS.get(name, name)
```

**Cuidado com o homônimo:** `role` e `contribution` mapeiam ambos para `papel`, em
tabelas diferentes (`fragment.role` / `division.role` vs `book_author.contribution`).
Está correto — é o mesmo nome de coluna em tabelas distintas.

- [ ] **Step 2: Escrever `connection.py`**

Porte de `comum/postgres.py`, lendo `settings().postgres_dsn`:

```python
"""PostgreSQL connection. Connects, nothing else."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg

from infrastructure.config.settings import settings


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    """Opens a transactional connection. Commit on success, rollback on error."""
    connection = psycopg.connect(settings().postgres_dsn)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def available() -> tuple[bool, str]:
    """(ok, description) — used by `acervo infra status`."""
    try:
        with psycopg.connect(settings().postgres_dsn, connect_timeout=3) as connection:
            version = connection.execute("SELECT version()").fetchone()[0]
        return True, version.split(",")[0]
    except Exception as error:                                     # noqa: BLE001
        return False, str(error).strip().splitlines()[0]
```

- [ ] **Step 3: Escrever as portas em `domain/documents/ports.py`**

A separação leitura/escrita que substitui a convenção "research escreve, search lê":

```python
"""Read and write are different types on purpose."""
from __future__ import annotations

from typing import Protocol

from domain.chunking.fragment import Fragment

from .book import Book


class BookWriter(Protocol):
    def save(self, book: Book) -> None: ...
    def delete(self, book_id: int) -> None: ...


class BookReader(Protocol):
    def get(self, book_id: int) -> Book | None: ...
    def list_all(self) -> list[Book]: ...


class FragmentWriter(Protocol):
    def save_many(self, fragments: list[Fragment]) -> int: ...
    def delete_for_book(self, book_id: int) -> None: ...


class FragmentReader(Protocol):
    def get_many(self, keys: list[str]) -> list[Fragment]: ...
    def neighbours(self, book_id: int, global_order: int, radius: int) -> list[Fragment]: ...


class IngestionStateWriter(Protocol):
    def mark_stage(self, book_id: int, stage: str, status: str,
                   error: str | None = None) -> None: ...
```

- [ ] **Step 4: Escrever os repositórios Postgres**

Porte de `research/gravar_texto.py` (169 linhas), quebrado por responsabilidade:
`book_repository.py` (livro + autor + livro_autor + divisao),
`fragment_repository.py` (fragmento), `note_repository.py` (nota),
`ingestion_repository.py` (ingestao / `marcar_etapa`).

Todo SQL construído com `table()` / `column()` do Step 1. Exemplo do padrão:

```python
from infrastructure.persistence.legacy_names import column as c, table as t

INSERT_FRAGMENT = f"""
INSERT INTO {t('fragment')} (
  {c('book_id')}, {c('path')}, {c('division_path')}, {c('work_key')},
  {c('global_order')}, {c('breadcrumb')}, {c('division_title')},
  {c('text')}, {c('indexed_text')}, {c('type')}, {c('role')}, {c('voice')},
  {c('language')}, {c('fts_config')}, {c('authors')}, {c('year')},
  {c('word_count')}, {c('page')}, {c('anchor')}, {c('confidence')},
  {c('synthetic_division')}, {c('indexable')}, {c('structure')}, {c('marks')}, tsv
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s, %s, %s, to_tsvector(%s::regconfig, %s))
ON CONFLICT ({c('book_id')}, {c('path')}) DO UPDATE SET ...
"""
```

**A coluna `tsv` não está no mapa** porque o nome já é o mesmo nos dois idiomas —
`table()`/`column()` devolvem a entrada quando não há tradução, então usar o helper em
tudo é seguro e uniforme.

- [ ] **Step 5: Completar `infrastructure/gutendex/client.py`**

`GutendexSource` implementa `domain.parsing.ports.BookSource` e ganha `discover()`,
portado de `research/fonte.py::descobrir` (busca em duas frentes, `search` e `topic`,
fundidas por id).

- [ ] **Step 6: Escrever os casos de uso**

```python
@dataclass
class FetchBook:
    parse_document: ParseDocument

    def __call__(self, book_id: int) -> tuple[Book, BookStructure]:
        structure = self.parse_document(book_id)
        return Book.from_structure(structure), structure
```

`Book.from_structure` é um classmethod em `domain/documents/book.py` — mapeia os
metadados de `BookStructure` para a entidade. Sem I/O, cabe no domínio.

- [ ] **Step 7: Ligar o pipeline antigo e deletar os módulos substituídos**

`research/ingerir.py` passa a usar `FetchBook` + os repositórios.
`git rm research/fonte.py research/gravar_texto.py`.

- [ ] **Step 8: Verificação manual**

Run:
```bash
python -m research ingerir 1497 --forcar
python -m research listar
```
Expected: o livro aparece com a mesma cobertura e a mesma contagem `pg`/`idx` de antes.

- [ ] **Step 9: Commit**

```bash
git add -A
git commit -m "refactor: add documents domain, postgres repositories and the legacy column bridge"
```

---

## Task 5: `embeddings`

**Files:**
- Create: `src/domain/embeddings/vector.py`, `ports.py`
- Create: `src/infrastructure/embeddings/bge_m3.py`
- Create: `src/application/embeddings/{embed_windows,embed_query}.py`
- Delete: `comum/bge.py`

**Interfaces:**
- Consumes: `domain.chunking.Window`, `infrastructure.config.settings`.
- Produces:
  - `DenseVector = list[float]`, `SparseVector = dict[int, float]` (em `shared/types`)
  - `ports.EmbeddingModel` — `encode_documents(texts) -> tuple[list[DenseVector],
    list[SparseVector]]`, `encode_query(text) -> tuple[DenseVector, SparseVector]`
  - `infrastructure.embeddings.bge_m3.BgeM3` — implementação
  - `point_id(key: str) -> str` (UUID5 determinístico)

- [ ] **Step 1: Escrever a porta e os tipos**

```python
# src/domain/embeddings/ports.py
class EmbeddingModel(Protocol):
    def encode_documents(self, texts: list[str]) -> tuple[list[list[float]], list[dict[int, float]]]: ...
    def encode_query(self, text: str) -> tuple[list[float], dict[int, float]]: ...
```

- [ ] **Step 2: Portar `comum/bge.py` para `infrastructure/embeddings/bge_m3.py`**

Traduzir: `modelo→model` `_dispositivo→_device` `codificar_documentos→encode_documents`
`codificar_pergunta→encode_query` `_converter_esparso→_convert_sparse`
`ponto_id→point_id`.

**Preservar `max_length=8192` e o comentário que explica por quê** (com 1024, treze
fragmentos deste acervo eram cortados em silêncio). Traduzir o comentário, não apagar.

O carregamento preguiçoso do modelo (15-25 s em CPU) e o cache por processo continuam.

- [ ] **Step 3: Escrever os casos de uso**

```python
@dataclass
class EmbedWindows:
    model: EmbeddingModel

    def __call__(self, texts: list[str]) -> tuple[list[list[float]], list[dict[int, float]]]:
        if not texts:
            return [], []
        return self.model.encode_documents(texts)
```

- [ ] **Step 4: Ligar e deletar**

`research/gravar_vetores.py` e `search/preparar.py` passam a importar de
`infrastructure.embeddings`. `git rm comum/bge.py`.

- [ ] **Step 5: Verificação manual**

Run: `python -m research ingerir 1497 --forcar`
Expected: mesma contagem de vetores enviados que na Task 4.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "refactor: move BGE-M3 behind an EmbeddingModel port"
```

---

## Task 6: `vector_store`

**Files:**
- Create: `src/domain/vector_store/point.py`, `ports.py`
- Create: `src/infrastructure/persistence/qdrant/{client,collections}.py`
- Create: `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py`
- Create: `src/application/vector_store/{store_vectors,remove_vectors}.py`
- Delete: `comum/qdrant.py`, `research/gravar_vetores.py`, `infra/colecoes.py`

**Interfaces:**
- Consumes: `domain.chunking.{Fragment,Window}`, `domain.embeddings.ports.EmbeddingModel`,
  `domain.retrieval` ainda não existe — os `Result` vêm na Task 9, então esta tarefa
  expõe só escrita e uma busca crua.
- Produces:
  - `ports.VectorWriter` — `upsert(points)`, `delete_for_book(book_id)`
  - `ports.VectorReader` — `search_dense(vector, filters, limit)`,
    `search_sparse(vector, filters, limit)`
  - `StoreVectors.__call__(fragments: list[Fragment]) -> int`

- [ ] **Step 1: Escrever as portas, separadas em leitura e escrita**

O `VectorReader` devolve tuplas cruas `(book_id, path, score)`; a tradução para
`Result` acontece na Task 9. Isso evita que `vector_store` dependa de `retrieval`.

- [ ] **Step 2: Portar `comum/qdrant.py` e `infra/colecoes.py`**

`cliente→client`, `disponivel→available`, `criar_colecoes→create_collections`.
Os nomes de coleção e de vetor continuam em português nesta fase, vindos de
`settings()` — a tradução é da Task 11.

- [ ] **Step 3: Portar `research/gravar_vetores.py`**

Traduzir `_payload→_payload`, `gravar→upsert_fragments`, `remover→delete_for_book`.
As chaves do payload continuam em português nesta fase; usar um dicionário
`PAYLOAD_KEYS` no mesmo espírito de `legacy_names.py`, para a Task 11 ser uma edição só.

**Preservar a lógica de limpeza antes do insert** e o comentário que a justifica (a
relação fragmento→trecho é 1:N e o N pode cair entre ingestões, deixando pontos órfãos).

- [ ] **Step 4: Verificação manual**

Run:
```bash
python -m research ingerir 1497 --forcar
python -m search "o que e a justica"
```
Expected: mesma contagem de vetores; a busca ainda devolve passagens.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: move Qdrant behind VectorReader/VectorWriter ports"
```

---

## Task 7: `graph`

**Files:**
- Create: `src/domain/graph/{node,edge}.py`, `ports.py`
- Create: `src/infrastructure/persistence/neo4j/driver.py`
- Create: `src/infrastructure/persistence/neo4j/repositories/structure_graph_repository.py`
- Create: `src/application/graph/{store_graph,remove_graph}.py`
- Delete: `comum/neo4j.py`, `research/gravar_grafo.py`

**Interfaces:**
- Consumes: `domain.documents.Book`, `domain.parsing.BookStructure`,
  `domain.chunking.Fragment`.
- Produces: `ports.GraphWriter` (`store_structure`, `delete_for_book`),
  `ports.GraphReader` (`neighbours_by_entity`, `fragments_for_entity`).

- [ ] **Step 1: Portar `comum/neo4j.py`**

`driver()` lê `settings().neo4j_uri/user/password`. `disponivel→available`.

- [ ] **Step 2: Portar `research/gravar_grafo.py` (143 linhas)**

Labels e propriedades **continuam em português** nesta fase. Criar
`GRAPH_LABELS` / `GRAPH_PROPERTIES` em `legacy_names.py`, mesmo padrão das colunas,
para a Task 11 ser uma edição só.

**Preservar a ordem de remoção** (Neo4j primeiro) — o comentário em `ingerir.remover`
explica que é o que impede órfão.

- [ ] **Step 3: Verificação manual**

Run:
```bash
python -m research ingerir 1497 --forcar
python -m infra status
```
Expected: `postgres` e `neo4j` com a mesma contagem de fragmentos; sem linha de
divergência.

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "refactor: move Neo4j behind GraphReader/GraphWriter ports"
```

---

## Task 8: `knowledge`

**Files:**
- Create: `src/domain/knowledge/{entity,assertion,relation}.py`, `ports.py`
- Create: `src/infrastructure/nlp/spacy_gliner_glirel.py`
- Create: `src/infrastructure/llm/openai_client.py`
- Create: `src/infrastructure/persistence/postgres/repositories/assertion_repository.py`
- Create: `src/application/knowledge/{extract_entities,resolve_entity,consolidate,enrich}.py`
- Delete: `research/extrair_entidades.py`, `resolver_entidade.py`, `consolidar.py`,
  `enriquecer.py`, `comum/nlp_local.py`, `comum/llm.py`

**Interfaces:**
- Consumes: `domain.chunking.Fragment`, `domain.graph.ports.GraphWriter`,
  `domain.llm.ports.CompletionModel`.
- Produces:
  - `Entity(key, canonical_name, type, aliases)`
  - `Assertion(type, subject, predicate, object, source_path, confidence, weight, content)`
  - `ports.EntityExtractor` — `extract(text) -> list[Assertion]`
  - `ports.AssertionRepository`
  - `ExtractEntities.__call__(book_id) -> int`
  - `Consolidate.__call__(book_ids) -> dict`

- [ ] **Step 1: Ler os quatro módulos de `research/` (785 linhas somadas)**

`extrair_entidades.py` (230), `enriquecer.py` (264), `consolidar.py` (161),
`resolver_entidade.py` (65). Os docstrings carregam regras que não podem se perder:
extração é Camada 2 grátis e obrigatória, não é resumível, erro num fragmento pula sem
travar os outros, mas nenhum fragmento passando é falha total; `consolidar` agrega por
`(provider, model)` com noisy-OR para repetição não contar como corroboração
independente.

- [ ] **Step 2: Traduzir os tipos de entidade**

`_TIPOS_ENTIDADE = ["pessoa", "conceito", "lugar", "obra", "escola"]` →
`ENTITY_TYPES = ["person", "concept", "place", "work", "school"]`.

**Atenção:** esses rótulos são passados ao GLiNER como *prompt de tipo* — o modelo é
multilíngue e casa por semântica do rótulo. Traduzir muda o resultado da extração.
Verificar no Step 5 se a contagem de entidades por livro se manteve na mesma ordem de
grandeza; se cair muito, manter os rótulos em português como **dados** (com um
comentário explicando) e traduzir só os identificadores.

- [ ] **Step 3: Portar os módulos**

`nlp_local.py` → `infrastructure/nlp/spacy_gliner_glirel.py` (`spacy_de→spacy_for`).
`llm.py` → `infrastructure/llm/openai_client.py`.
Os quatro casos de uso vão para `application/knowledge/`.

- [ ] **Step 4: Verificação manual**

Run: `python -m research ingerir 1497 --forcar`
Expected: etapa 6/6 conclui; conferir no Postgres
`SELECT count(*) FROM assercao WHERE livro_id = 1497` contra o valor anterior.

- [ ] **Step 5: Conferir a decisão do Step 2**

Se a contagem de asserções caiu mais que ~20%, reverter os rótulos de tipo para
português e registrar a razão no código.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "refactor: move knowledge extraction and enrichment into layered modules"
```

---

## Task 9: `retrieval`

**Files:**
- Create: `src/domain/retrieval/{query,result,passage,filters,rrf,strategy}.py`
- Create: `src/application/retrieval/{search_acervo,prepare_query,neighborhood,log_unanswered}.py`
- Create: `src/infrastructure/persistence/qdrant/repositories/{dense,sparse}_strategy.py`
- Create: `src/infrastructure/persistence/neo4j/repositories/graph_strategy.py`
- Create: `src/presentation/cli/commands/search.py`
- Create: `src/presentation/formatters/{console,json_output}.py`
- Delete: `search/`
- Test: `tests/test_fusion.py` (movido de `tests/test_fusao.py`)

**Interfaces:**
- Consumes: `VectorReader`, `GraphReader`, `FragmentReader`, `EmbeddingModel`.
- Produces:
  - `Query(text, dense, sparse, ngrams)`
  - `Result(book_id, path, score, strategy)` com `.key`
  - `Passage(fragment, score, strategies, scores_by_strategy, book_title,
    author_names, url, notes, neighbours)`
  - `Filters(books, authors, language, role, voice)` com `.empty()`
  - `rrf.fuse(lists: dict[str, list[Result]], cutoff: int = 40) ->
    list[tuple[str, float, dict[str, float]]]`
  - `strategy.RetrievalStrategy` — `Protocol` com `name: str` e
    `execute(query, filters, limit) -> list[Result]`
  - `SearchAcervo.__call__(question, filters, top) -> tuple[list[Passage], int, list[str]]`

- [ ] **Step 1: Escrever `rrf.py` no domínio**

Porte de `search/fusao.py`, sem I/O e sem `config` — os pesos e o `k` entram como
argumento.

```python
"""Reciprocal Rank Fusion across strategy rankings.

RRF combines rankings without requiring the scores to be comparable — Qdrant's
dense score and its sparse score live on different scales, which is why summing
raw scores does not work.
"""
from __future__ import annotations

from .result import Result


def _best_per_key(results: list[Result]) -> list[Result]:
    """Collapse several windows of the same fragment onto its best occurrence.

    The index holds one point per window, but the payload carries the PARENT
    fragment key — so one list can bring the same parent several times. Summing
    the contributions would favour long fragments, which have more windows and
    therefore more lottery tickets. Keeping only the first occurrence makes the
    parent worth the rank of its best window, which is the standard behaviour
    for parent-document retrieval.

    The list arrives sorted by relevance, so the first one is the best.
    """
    seen: set[str] = set()
    collapsed: list[Result] = []
    for result in results:
        if result.key in seen:
            continue
        seen.add(result.key)
        collapsed.append(result)
    return collapsed


def fuse(lists: dict[str, list[Result]], weights: dict[str, float],
         k: int, cutoff: int = 40) -> list[tuple[str, float, dict[str, float]]]:
    """Returns [(key, fused_score, {strategy: raw_score}), …] sorted."""
    accumulated: dict[str, float] = {}
    detail: dict[str, dict[str, float]] = {}

    for strategy, results in lists.items():
        weight = weights.get(strategy, 1.0)
        for position, result in enumerate(_best_per_key(results), start=1):
            key = result.key
            accumulated[key] = accumulated.get(key, 0.0) + weight / (k + position)
            detail.setdefault(key, {})[strategy] = result.score

    ordered = sorted(accumulated.items(), key=lambda pair: pair[1], reverse=True)
    return [(key, score, detail[key]) for key, score in ordered[:cutoff]]
```

- [ ] **Step 2: Mover e traduzir `tests/test_fusao.py` → `tests/test_fusion.py`**

Ler as 41 linhas atuais, traduzir nomes e passar `weights`/`k` explicitamente. Rodar:

Run: `python -m pytest tests/test_fusion.py -v`
Expected: PASS, com os mesmos casos de antes.

- [ ] **Step 3: Escrever `strategy.py` e as três implementações**

```python
# src/domain/retrieval/strategy.py
class RetrievalStrategy(Protocol):
    name: str

    def execute(self, query: Query, filters: Filters, limit: int) -> list[Result]: ...
```

`DenseStrategy` (`name = "dense"`), `SparseStrategy` (`"sparse"`) e `GraphStrategy`
(`"graph"`), portadas de `search/estrategias/`. Os nomes gravados em
`Result.strategy` viram `dense | sparse | graph`.

- [ ] **Step 4: Portar `search/buscar.py` para `SearchAcervo`**

O dict hardcoded `ESTRATEGIAS` vira lista injetada no construtor:

```python
@dataclass
class SearchAcervo:
    strategies: list[RetrievalStrategy]
    fragments: FragmentReader
    weights: dict[str, float]
    rrf_k: int
    strategy_limit: int
    strategy_timeout: float
```

**Preservar a degradação graciosa:** estratégia que estoura o timeout ou falha devolve
lista vazia e a busca segue; só falha de vez se todas falharem.

- [ ] **Step 5: Portar `preparar.py`, `vizinhanca.py`, `lacuna.py`, `apresentar.py`, `serializar.py`**

`preparar→prepare_query` (**preservar o comentário longo sobre preservar a CAIXA nos
n-gramas** — é medição, não opinião), `vizinhanca→neighborhood`,
`lacuna→log_unanswered`, `apresentar→console formatter`,
`serializar→json_output formatter`.

Os dois últimos vão para `presentation/formatters/`, não para `application/`.

- [ ] **Step 6: Registrar `acervo search`**

Portar `search/cli.py`, incluindo `--interativo→--interactive` e o motivo dele (carregar
o modelo uma vez). Flags: `--livro→--book` `--autor→--author` `--idioma→--language`
`--papel→--role` `--voz→--voice` `--trecho→--excerpt` `--explicar→--explain`.

- [ ] **Step 7: Verificação manual**

Run:
```bash
acervo search "o que e a justica"
acervo search "o que e a justica" --explain
python -m pytest tests/ -v
```
Expected: passagens equivalentes às da execução anterior (mesma ordem nos 3 primeiros);
todos os testes passando.

- [ ] **Step 8: Commit**

```bash
git add -A
git commit -m "refactor: move retrieval into domain/application, strategies injected at the root"
```

---

## Task 10: `ingestion`, provisionamento, CLI completa e a morte dos pacotes antigos

**Files:**
- Create: `src/domain/ingestion/ingestion_stage.py`
- Create: `src/application/ingestion/{ingest_book,remove_book}.py`
- Create: `src/infrastructure/provisioning/{lifecycle,schema}.py`
- Move: `infra/esquema.sql` → `src/infrastructure/persistence/postgres/schema.sql`
- Move: `infra/constraints.cypher` → `src/infrastructure/persistence/neo4j/constraints.cypher`
- Create: `src/presentation/cli/container.py`
- Create: `src/presentation/cli/commands/{infra,ingest,discover,list_books,remove}.py`
- Delete: `research/`, `infra/`, `comum/`
- Modify: `tools/snapshot.py`, `tools/avaliar_busca.py`, `tools/experimentos/*`

**Interfaces:**
- Consumes: todos os casos de uso das tarefas 2-9.
- Produces:
  - `IngestBook.__call__(book_id: int, force: bool = False) -> dict`
  - `RemoveBook.__call__(book_id: int) -> None`
  - `container.build()` — monta e devolve todos os casos de uso já ligados

- [ ] **Step 1: Escrever `IngestBook`**

Porte de `research/ingerir.py`, com as seis etapas e o `mark_stage` de cada uma
preservados:

```python
@dataclass
class IngestBook:
    fetch_book: FetchBook
    chunk_book: ChunkBook
    slice_windows: SliceWindows
    embed_windows: EmbedWindows
    books: BookWriter
    fragments: FragmentWriter
    vectors: VectorWriter
    graph: GraphWriter
    knowledge: ExtractEntities
    state: IngestionStateWriter
    min_coverage: float
    report: Callable[[str], None]

    def __call__(self, book_id: int, force: bool = False) -> dict:
        ...
```

`report` é injetado pela CLI para as linhas `1/6 …` continuarem indo para stdout sem
que o caso de uso conheça `print`.

**Preservar o gate de cobertura** (`coverage < min_coverage and not force` levanta
`InsufficientCoverage`, imprimindo os 5 primeiros avisos) e a **ordem invertida em
`RemoveBook`**: Neo4j → Qdrant → Postgres.

- [ ] **Step 2: Escrever o composition root**

```python
"""The only place that instantiates concrete adapters and reads settings."""
from __future__ import annotations

from dataclasses import dataclass

from application.chunking.chunk_book import ChunkBook, policy_from_settings
# … demais imports

from infrastructure.config.settings import settings


@dataclass
class Container:
    ingest_book: IngestBook
    remove_book: RemoveBook
    search_acervo: SearchAcervo
    parse_document: ParseDocument
    discover_books: DiscoverBooks
    # …


def build() -> Container:
    s = settings()
    ...
```

- [ ] **Step 3: Portar `infra/ciclo.py` para `infrastructure/provisioning/lifecycle.py`**

`subir→start`, `derrubar→stop`, `zerar→wipe`, `_esperar→_wait_ready`,
`provisionar→provision`, `situacao→status`. `ESPERA_MAXIMA→MAX_WAIT` (180 s).
Os arquivos `schema.sql` e `constraints.cypher` mudam de lugar — atualizar os caminhos.

- [ ] **Step 4: Registrar os subcomandos restantes**

`acervo infra {start|stop|status|reset}` — **o reset continua exigindo digitar `APAGAR`**
para confirmar. `acervo discover`, `acervo ingest`, `acervo list`, `acervo remove`.

Portar as tabelas de `research/cli.py::_listar` e `infra/cli.py::_status` inteiras,
**incluindo os comentários que explicam por que `qd > idx` é o estado esperado** e por
que só `qd < idx` é problema — sem eles alguém "conserta" a comparação e cria um falso
alarme permanente.

- [ ] **Step 5: Deletar os pacotes antigos**

```bash
git rm -r research infra comum
```

- [ ] **Step 6: Atualizar `tools/`**

`tools/snapshot.py`, `tools/avaliar_busca.py` e `tools/experimentos/*` importam dos
pacotes deletados. Atualizar os imports; os scripts em si não mudam de comportamento.

- [ ] **Step 7: Verificação manual — o roteiro completo**

Run:
```bash
acervo infra status
acervo parse 1497 --tree
acervo ingest 1497 --force
acervo list
acervo search "o que e a justica"
acervo remove 1497
python -m pytest tests/ -v
```
Expected: seis etapas na ingestão, livro listado com `concluido`, busca devolvendo
passagens, remoção limpando os três bancos, testes passando.

- [ ] **Step 8: Commit**

```bash
git add -A
git commit -m "refactor: single acervo CLI, composition root, remove research/infra/comum packages"
```

---

## Task 11: corte de dados e documentação

**Files:**
- Modify: `src/infrastructure/persistence/postgres/schema.sql`
- Modify: `src/infrastructure/persistence/neo4j/constraints.cypher`
- Modify: `src/infrastructure/persistence/qdrant/collections.py`
- Delete: `src/infrastructure/persistence/legacy_names.py`
- Modify: todos os repositórios (remover `table()`/`column()`)
- Modify: `.env.example`, `docker-compose.yml` (se citar nomes), `requirements.txt`
- Modify: `CLAUDE.md`, `README.md`, `docs/COMO_USAR.md`, `docs/COMANDOS.md`
- Modify: `dados/perguntas_sem_resposta.txt` → `dados/unanswered_questions.txt`

**Interfaces:**
- Consumes: tudo.
- Produces: esquema 2.0 em inglês.

- [ ] **Step 1: Traduzir `schema.sql`**

11 tabelas, colunas e índices, por §6.3 da spec. `versao_esquema`→`schema_version`, com
`INSERT ... VALUES ('2.0')`. Manter `CREATE EXTENSION IF NOT EXISTS unaccent`.

Nomes de índice acompanham: `livro_obra→book_work`, `divisao_tsv→division_tsv`,
`divisao_pai→division_parent`, `fragmento_tsv→fragment_tsv`,
`fragmento_ordem→fragment_order`, `fragmento_papel→fragment_role`,
`fragmento_idioma→fragment_language`, `fragmento_voz→fragment_voice`,
`fragmento_obra→fragment_work`, `enriquecimento_livro→enrichment_book`,
`assercao_livro→assertion_book`, `assercao_tripla→assertion_triple`,
`assercao_passe→assertion_pass`.

- [ ] **Step 2: Traduzir `constraints.cypher`**

```cypher
CREATE CONSTRAINT book_id IF NOT EXISTS FOR (n:Book) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT author_slug IF NOT EXISTS FOR (n:Author) REQUIRE n.slug IS UNIQUE;
CREATE CONSTRAINT subject_name IF NOT EXISTS FOR (n:Subject) REQUIRE n.name IS UNIQUE;
CREATE CONSTRAINT division_key IF NOT EXISTS FOR (n:Division) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT fragment_key IF NOT EXISTS FOR (n:Fragment) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT note_key IF NOT EXISTS FOR (n:Note) REQUIRE n.key IS UNIQUE;
CREATE CONSTRAINT entity_key IF NOT EXISTS FOR (n:Entity) REQUIRE n.key IS UNIQUE;
CREATE INDEX entity_name IF NOT EXISTS FOR (n:Entity) ON (n.canonical_name);
CREATE INDEX fragment_book IF NOT EXISTS FOR (n:Fragment) ON (n.book_id);
```

Os **tipos de relacionamento** (`CONTEM`, `SEGUE`, `MENCIONA`…) também traduzem —
ler `research/gravar_grafo.py` (já portado) e traduzir cada um; `constraints.cypher` não
os declara, mas as queries sim.

- [ ] **Step 3: Traduzir coleções e payload do Qdrant**

Coleções `fragments|divisions|entities`, vetores `dense|sparse`, chaves de payload por
§6.4 da spec. Atualizar `settings()` (os campos `*_collection`).

- [ ] **Step 4: Deletar a ponte e simplificar os repositórios**

```bash
git rm src/infrastructure/persistence/legacy_names.py
```

Em cada repositório, substituir `{t('fragment')}` por `fragment` e `{c('book_id')}` por
`book_id`. Mecânico, mas é onde mora o risco 1 da spec — **reler cada SQL depois da
substituição**, conferindo que a lista de colunas do `INSERT` continua na mesma ordem
dos `%s`.

- [ ] **Step 5: Reescrever `.env.example`**

Todos os nomes por §6.6 da spec. Manter os comentários explicativos (a calibração de
trechos, os limites de estratégia), traduzidos.

- [ ] **Step 6: Recriar tudo do zero**

Run:
```bash
acervo infra reset          # digitar APAGAR
acervo infra status
```
Expected: três serviços ok, acervo vazio.

**Antes disto, reescrever o `.env` local à mão** — ele não está no git e ainda usa os
nomes antigos. Sem isso, o sistema roda em defaults sem avisar (risco 4 da spec).

- [ ] **Step 7: Reingerir o acervo**

Run:
```bash
acervo ingest 1497 11 55201 <demais ids do acervo anterior>
acervo list
```
Expected: mesmas coberturas e contagens registradas antes da Task 11.

- [ ] **Step 8: Verificação de busca ponta a ponta**

Run:
```bash
acervo search "o que e a justica" --explain
acervo search "virtue and habit" --language en
```
Expected: as três estratégias respondendo, passagens plausíveis.

- [ ] **Step 9: Reescrever `CLAUDE.md`**

O arquivo descreve a estrutura antiga inteira e a convenção "não traduzir para inglês" —
ambas mortas. Reescrever: nova árvore de camadas, regra de dependência, comandos
`acervo`, glossário, e a convenção nova (identificadores em inglês, prosa de docs em
português). Manter as seções que continuam verdadeiras (as 5 famílias de HTML, o papel
do `cobertura_texto`, o significado de `synthetic`/`confirmed_by_toc`).

- [ ] **Step 10: Atualizar `README.md`, `docs/COMO_USAR.md`, `docs/COMANDOS.md`**

Prosa continua em português; todo comando, nome de tabela e identificador citado passa
a inglês.

- [ ] **Step 11: Renomear o arquivo de lacunas**

`dados/perguntas_sem_resposta.txt` → `dados/unanswered_questions.txt`, e o campo
correspondente em `settings()`.

- [ ] **Step 12: Rodar a suíte inteira uma última vez**

Run: `python -m pytest tests/ -v`
Expected: todos PASSED, incluindo `test_dependency_rule.py`.

- [ ] **Step 13: Commit**

```bash
git add -A
git commit -m "refactor: translate the persisted schema, drop the legacy bridge, rewrite the docs"
```

---

## Notas de execução

**Ordem é obrigatória.** Cada tarefa depende das anteriores. Não paralelizar.

**Ao fim de cada tarefa, o sistema roda.** Se não roda, a tarefa não terminou — não
seguir para a próxima.

**Números para anotar** e comparar entre tarefas (a verificação é manual, então esses
valores são a única linha de base):

- `acervo parse 1497` — número de divisões, cobertura, confiança
- `acervo ingest 1497` — fragmentos, indexáveis, vetores enviados, asserções
- `acervo search "o que e a justica"` — as três primeiras passagens, em ordem

Registrá-los no relatório da Task 2 e conferi-los em cada tarefa seguinte.
