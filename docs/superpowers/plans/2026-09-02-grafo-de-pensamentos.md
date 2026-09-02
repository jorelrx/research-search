# Grafo de pensamentos — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dar ao acervo uma camada derivada de achados — arestas `ECHOES` entre fragmentos de livros diferentes e comunidades `Theme` sobre elas — num Neo4j que é cache descartável, sem nenhum LLM e sem nenhuma chamada ao modelo de embedding.

**Architecture:** Um terceiro banco (Neo4j) guarda só dado derivável. O eco nasce de consultar o Qdrant pelo id do ponto já armazenado, então nenhuma etapa codifica texto. Um job `link` por livro escreve estrutura e arestas; um job `themes` global roda Louvain (plugin GDS) e rotula por estatística de `tsvector` do Postgres. Tudo pendura no `JobWorker`, no `Container` e nos routers que já existem.

**Tech Stack:** Python 3.11+, FastAPI, Neo4j + GDS, Qdrant (`qdrant-client >=1.19,<1.20`), Postgres 18.6, pytest.

**Spec:** `docs/superpowers/specs/2026-09-02-grafo-de-pensamentos-design.md`

## Global Constraints

- **Nenhum LLM e nenhum NLP de extração.** `domain/llm`, `infrastructure/llm`, `domain/knowledge`, `application/knowledge`, `infrastructure/nlp` permanecem deletados. Nada de spaCy, GLiNER, GLiREL, `openai`.
- **Nenhuma chamada ao BGE-M3.** Nenhuma etapa deste plano codifica texto. Se um passo precisar de `encode_documents` ou `encode_query`, ele está errado.
- **Postgres intocado.** Nenhuma tabela, nenhuma coluna, nenhum `ALTER`. `schema_version` fica em `'4.0'`.
- **`GET /search` intocado.** Nenhuma estratégia nova, nenhuma mudança de fusão ou de ranking.
- **Regra de camadas** (`tests/test_dependency_rule.py`): `domain` só stdlib; `application` só `domain` + `shared`; `neo4j` é infraestrutura — já está na lista `THIRD_PARTY_BANNED_IN_DOMAIN`.
- **Identificadores, docstrings e comentários em inglês.** Prosa de documentação em português.
- **Pin de dependência nos dois arquivos**: toda dependência nova entra em `requirements.txt` **e** em `pyproject.toml`. O `qdrant-client` pinado só no primeiro produziu 1024 zeros silenciosos em 2026-08-24.
- **Direção da aresta `ECHOES` não significa nada.** Grava-se uma vez por par, origem = fragmento do menor `book_id`; lê-se sempre sem direção.
- **Nenhum filtro de idioma no eco.** Um trecho em português ecoando um trecho em inglês é o achado que se quer, não ruído — é o mesmo comportamento multilíngue do BGE-M3 que prejudica a busca e beneficia o grafo. Se algum passo parecer pedir `language` no filtro do Qdrant, está errado.
- **`Theme.id` não é estável entre reconstruções.** Nada pode persistir esse id.

---

### Task 1: Neo4j de volta na infraestrutura

Sobe o serviço, restaura o driver, expõe as configurações e faz o healthcheck contar três bancos. Nada de grafo ainda — só a conexão existir e ser reportada.

**Files:**
- Modify: `docker-compose.yml`
- Modify: `.env.example`
- Modify: `requirements.txt`
- Modify: `pyproject.toml`
- Modify: `src/infrastructure/config/settings.py`
- Create: `src/infrastructure/persistence/neo4j/__init__.py`
- Create: `src/infrastructure/persistence/neo4j/driver.py`
- Modify: `src/infrastructure/provisioning/lifecycle.py`
- Modify: `src/presentation/api/routers/health.py`
- Test: `tests/test_settings_neo4j.py`

**Interfaces:**
- Consumes: nada.
- Produces: `settings().neo4j_uri: str`, `settings().neo4j_user: str`, `settings().neo4j_password: str`, `settings().echo_k: int`, `settings().echo_min_score: float`, `settings().echo_min_words: int`; `infrastructure.persistence.neo4j.driver.driver() -> neo4j.Driver`; `infrastructure.persistence.neo4j.driver.available() -> tuple[bool, str]`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_settings_neo4j.py`:

```python
"""The three Neo4j settings and the three echo knobs must exist with defaults.

No container needed: this only asserts the configuration surface other modules
import, which is what breaks first when a rename slips through.
"""
from __future__ import annotations

from infrastructure.config.settings import Settings


def test_neo4j_connection_settings_have_defaults():
    s = Settings()
    assert s.neo4j_uri == "bolt://localhost:7687"
    assert s.neo4j_user == "neo4j"
    assert s.neo4j_password == "acervo123"


def test_echo_knobs_have_defaults():
    s = Settings()
    assert s.echo_k == 5
    assert s.echo_min_score == 0.80
    assert s.echo_min_words == 40
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_settings_neo4j.py -v`
Expected: FAIL with `AttributeError: 'Settings' object has no attribute 'neo4j_uri'`

- [ ] **Step 3: Add the settings**

In `src/infrastructure/config/settings.py`, inside `class Settings`, right after the `qdrant_url` field (in the `# databases` block):

```python
    neo4j_uri: str = field(default_factory=lambda: _text(
        "NEO4J_URI", "bolt://localhost:7687"))
    neo4j_user: str = field(default_factory=lambda: _text("NEO4J_USER", "neo4j"))
    neo4j_password: str = field(default_factory=lambda: _text(
        "NEO4J_PASSWORD", "acervo123"))
```

And a new block just before `# api`:

```python
    # echoes (the derived graph)
    # Every knob here is provisional until tools/calibrate_echoes.py has run
    # against the real corpus — see the plan's calibration task. A cut chosen
    # by taste produces either an empty graph or a graph where everything
    # touches everything, and both look plausible from the outside.
    echo_k: int = field(default_factory=lambda: _integer("ECHO_K", 5))
    echo_min_score: float = field(default_factory=lambda: _real(
        "ECHO_MIN_SCORE", 0.80))
    # A short fragment echoes with anything — one line of dialogue matches any
    # dialogue — so it pollutes the graph with edges that mean nothing.
    echo_min_words: int = field(default_factory=lambda: _integer(
        "ECHO_MIN_WORDS", 40))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_settings_neo4j.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Add the service to docker-compose.yml**

Append to `services:` in `docker-compose.yml`:

```yaml
  neo4j:
    image: neo4j:5.26.0
    container_name: acervo-neo4j
    environment:
      NEO4J_AUTH: neo4j/acervo123
      NEO4J_PLUGINS: '["graph-data-science"]'
      NEO4J_dbms_security_procedures_unrestricted: gds.*
      NEO4J_dbms_security_procedures_allowlist: gds.*
    ports: ["7474:7474", "7687:7687"]
    volumes:
      - "./dados/neo4j/data:/data"
      - "./dados/neo4j/plugins:/plugins"
    healthcheck:
      test: ["CMD-SHELL", "wget -qO- http://localhost:7474 || exit 1"]
      interval: 5s
      timeout: 5s
      retries: 30
```

- [ ] **Step 6: Verify the image tag and the GDS plugin actually load**

Run:

```bash
docker compose up -d neo4j
docker compose logs neo4j | tail -30
```

Expected: the log ends with a line containing `Started.` and no `Failed to load` / `plugin` error.

Then confirm GDS is callable:

```bash
docker exec acervo-neo4j cypher-shell -u neo4j -p acervo123 "RETURN gds.version() AS v"
```

Expected: one row with a version string.

If either fails, the pinned tag and the GDS version are incompatible. Pick a `neo4j:5.x` tag whose GDS build exists, edit the tag in `docker-compose.yml`, and repeat this step until both commands succeed. **Do not proceed with an unpinned tag or with `latest`** — `postgres:18.6` and `qdrant/qdrant:v1.19.0` are pinned for the same reason.

- [ ] **Step 7: Add the dependency to both files**

In `requirements.txt`, add:

```
neo4j>=5.26,<6
```

In `pyproject.toml`, add the same string to the `dependencies` list. Both files, always — see Global Constraints.

Then: `pip install -r requirements.txt`

- [ ] **Step 8: Restore the driver**

Run:

```bash
mkdir -p src/infrastructure/persistence/neo4j
git show e9f9dea^:src/infrastructure/persistence/neo4j/__init__.py > src/infrastructure/persistence/neo4j/__init__.py
git show e9f9dea^:src/infrastructure/persistence/neo4j/driver.py > src/infrastructure/persistence/neo4j/driver.py
```

The restored `driver.py` is already correct — it reads `settings().neo4j_uri/user/password` and exposes `driver()` and `available()`. Read it and confirm those three names match what Step 3 added.

- [ ] **Step 9: Add Neo4j to the environment example**

In `.env.example`, add:

```
NEO4J_URI=bolt://localhost:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=acervo123
ECHO_K=5
ECHO_MIN_SCORE=0.80
ECHO_MIN_WORDS=40
```

- [ ] **Step 10: Wire Neo4j into lifecycle**

In `src/infrastructure/provisioning/lifecycle.py`:

Add the import next to the other two availability imports:

```python
from infrastructure.persistence.neo4j.driver import available as neo4j_available
```

In `_wait_ready`, change the `pending` dict to:

```python
    pending = {"postgres": postgres_available, "qdrant": qdrant_available,
               "neo4j": neo4j_available}
```

In `status()`, add the third row:

```python
        ("neo4j", *neo4j_available()),
```

In `wipe()`, the loop already removes `dados/neo4j`. Replace the stale comment above it — the directory is no longer legacy:

```python
        # All three stores are host bind mounts, so `docker compose down -v`
        # does not clear them. Neo4j is the one that costs nothing to lose:
        # every node and edge in it recomputes from the other two.
        for name in ("postgres", "qdrant", "neo4j"):
```

- [ ] **Step 11: Report Neo4j in `/health`**

In `src/presentation/api/routers/health.py`:

```python
from infrastructure.persistence.neo4j.driver import available as neo4j_available
```

In the `health` function, after the qdrant line:

```python
    neo4j_ok, neo4j_detail = neo4j_available()
```

Leave the 503 condition as it is — `if not (postgres_ok and qdrant_ok)`. A dead Neo4j does **not** make the acervo unanswerable: search never touches it, and the graph recomputes. Add the comment saying so, then add the response key:

```python
        # Deliberately not part of the 503 condition: the graph is a derived
        # cache. Search answers exactly the same with Neo4j down.
        "neo4j": {"ok": neo4j_ok, "detail": neo4j_detail},
```

- [ ] **Step 12: Verify the whole stack reports three**

Run:

```bash
acervo infra start
acervo infra status
```

Expected: three rows, all reachable.

- [ ] **Step 13: Run the full suite**

Run: `pytest -q`
Expected: PASS — in particular `tests/test_dependency_rule.py`, which already bans `neo4j` inside `domain/` and must stay green because nothing in `domain/` imports it.

- [ ] **Step 14: Commit**

```bash
git add docker-compose.yml .env.example requirements.txt pyproject.toml \
        src/infrastructure/config/settings.py \
        src/infrastructure/persistence/neo4j/ \
        src/infrastructure/provisioning/lifecycle.py \
        src/presentation/api/routers/health.py \
        tests/test_settings_neo4j.py
git commit -m "feat: bring Neo4j back as a third, derived-only store"
```

---

### Task 2: A agregação janela→fragmento, pura

O único pedaço de lógica deste plano que se testa sem banco nenhum. Recebe acertos no nível da janela e devolve arestas no nível do fragmento.

**Files:**
- Create: `src/domain/thoughts/__init__.py`
- Create: `src/domain/thoughts/echo.py`
- Create: `src/domain/thoughts/ports.py`
- Test: `tests/test_echo_aggregation.py`

**Interfaces:**
- Consumes: nada.
- Produces:
  - `domain.thoughts.echo.WindowHit(src_key: str, dst_key: str, score: float)` — frozen dataclass.
  - `domain.thoughts.echo.Echo(src_key: str, dst_key: str, score: float)` — frozen dataclass.
  - `domain.thoughts.echo.book_of(key: str) -> int`
  - `domain.thoughts.echo.aggregate(hits: Iterable[WindowHit]) -> list[Echo]`
  - `domain.thoughts.ports.EchoSource` (Protocol) — `hits_for_book(book_id: int, k: int, min_score: float, min_words: int) -> list[WindowHit]`
  - `domain.thoughts.ports.GraphWriter` (Protocol) — `upsert_structure(book: dict, fragments: list) -> None`, `replace_echoes(book_id: int, echoes: list[Echo]) -> None`, `delete_for_book(book_id: int) -> None`
  - `domain.thoughts.ports.EchoReader` (Protocol) — `for_book(book_id: int, limit: int) -> list[Echo]`

- [ ] **Step 1: Write the failing test**

Create `tests/test_echo_aggregation.py`:

```python
"""Window hits in, fragment edges out.

Three rules, and every one of them was a bug waiting to happen: the same pair
of fragments can be hit through many window combinations (keep the best), the
same pair arrives from both directions (keep one, oriented), and a hit inside
one book is not an echo at all.
"""
from __future__ import annotations

from domain.thoughts.echo import Echo, WindowHit, aggregate, book_of


def test_book_of_reads_the_key_prefix():
    assert book_of("2680:2.1.p3") == 2680


def test_best_window_score_wins_for_a_fragment_pair():
    hits = [
        WindowHit("11:1.p1", "84:2.p9", 0.81),
        WindowHit("11:1.p1", "84:2.p9", 0.93),
        WindowHit("11:1.p1", "84:2.p9", 0.85),
    ]
    assert aggregate(hits) == [Echo("11:1.p1", "84:2.p9", 0.93)]


def test_symmetric_pair_collapses_and_orients_by_lower_book_id():
    hits = [
        WindowHit("84:2.p9", "11:1.p1", 0.90),
        WindowHit("11:1.p1", "84:2.p9", 0.88),
    ]
    assert aggregate(hits) == [Echo("11:1.p1", "84:2.p9", 0.90)]


def test_same_book_hit_is_not_an_echo():
    assert aggregate([WindowHit("11:1.p1", "11:4.p2", 0.99)]) == []


def test_result_is_deterministic_and_sorted_by_score_desc():
    hits = [
        WindowHit("11:1.p1", "84:2.p9", 0.70),
        WindowHit("11:1.p2", "84:2.p9", 0.95),
        WindowHit("11:1.p3", "84:2.p9", 0.95),
    ]
    assert aggregate(hits) == [
        Echo("11:1.p2", "84:2.p9", 0.95),
        Echo("11:1.p3", "84:2.p9", 0.95),
        Echo("11:1.p1", "84:2.p9", 0.70),
    ]


def test_empty_input_gives_empty_output():
    assert aggregate([]) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_echo_aggregation.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'domain.thoughts'`

- [ ] **Step 3: Write the implementation**

Create `src/domain/thoughts/__init__.py` (empty file).

Create `src/domain/thoughts/echo.py`:

```python
"""Echoes: the derived edge between two fragments of different books.

Pure data and one pure function. Stdlib only, like every other domain module —
what produces the hits (Qdrant) and what stores the edges (Neo4j) are both
infrastructure's problem.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class WindowHit:
    """One neighbour found for one retrieval window.

    Keys are fragment keys (`"{book_id}:{path}"`), not point ids: the window
    index has already served its purpose by the time a hit exists.
    """
    src_key: str
    dst_key: str
    score: float


@dataclass(frozen=True)
class Echo:
    """One edge, one pair of fragments, the best score observed between them."""
    src_key: str
    dst_key: str
    score: float


def book_of(key: str) -> int:
    """`"2680:2.1.p3"` -> `2680`."""
    return int(key.split(":", 1)[0])


def aggregate(hits: Iterable[WindowHit]) -> list[Echo]:
    """Window-level hits -> one edge per fragment pair.

    Drops same-book hits, collapses the symmetric pair into a single edge
    oriented by the lower book id, and keeps the highest score seen for the
    pair. The orientation carries no meaning; it exists so that A->B and B->A
    cannot both be written, which would double the graph and distort every
    community count.
    """
    best: dict[tuple[str, str], float] = {}
    for hit in hits:
        if book_of(hit.src_key) == book_of(hit.dst_key):
            continue
        pair = ((hit.src_key, hit.dst_key)
                if book_of(hit.src_key) < book_of(hit.dst_key)
                else (hit.dst_key, hit.src_key))
        if hit.score > best.get(pair, -1.0):
            best[pair] = hit.score
    edges = [Echo(src, dst, score) for (src, dst), score in best.items()]
    # Sorted so that two runs over the same corpus produce byte-identical
    # output — the derivability test in the last task depends on it.
    edges.sort(key=lambda e: (-e.score, e.src_key, e.dst_key))
    return edges
```

Create `src/domain/thoughts/ports.py`:

```python
"""What the outside world must provide for the echo graph to exist."""
from __future__ import annotations

from typing import Protocol

from .echo import Echo, WindowHit


class EchoSource(Protocol):
    """Where window-level neighbours come from (the vector index)."""

    def hits_for_book(self, book_id: int, k: int, min_score: float,
                      min_words: int) -> list[WindowHit]: ...


class GraphWriter(Protocol):
    """Writes the derived graph. Deterministic, no LLM."""

    def upsert_structure(self, book: dict, fragments: list) -> None: ...

    def replace_echoes(self, book_id: int, echoes: list[Echo]) -> int: ...

    def delete_for_book(self, book_id: int) -> None: ...


class EchoReader(Protocol):
    def for_book(self, book_id: int, limit: int) -> list[Echo]: ...
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_echo_aggregation.py -v`
Expected: PASS (6 passed)

- [ ] **Step 5: Run the dependency rule**

Run: `pytest tests/test_dependency_rule.py -v`
Expected: PASS — `domain/thoughts` imports only stdlib and its own siblings.

- [ ] **Step 6: Commit**

```bash
git add src/domain/thoughts/ tests/test_echo_aggregation.py
git commit -m "feat: aggregate window hits into fragment-level echoes"
```

---

### Task 3: A fonte dos ecos, sobre o Qdrant

Consulta o índice pelo id do ponto já armazenado. Nenhuma codificação.

**Files:**
- Create: `src/infrastructure/persistence/qdrant/repositories/echo_source.py`
- Test: `tests/test_echo_source_live.py`

**Interfaces:**
- Consumes: `domain.thoughts.echo.WindowHit`; `FragmentVectorRepository.existing_windows(book_id) -> dict[str, int]`; `infrastructure.embeddings.bge_m3.point_id(key) -> str`.
- Produces: `infrastructure.persistence.qdrant.repositories.echo_source.QdrantEchoSource(collection: str | None = None)` implementing `EchoSource.hits_for_book`.

- [ ] **Step 1: Prove how this Qdrant client searches by stored point id**

Before writing the adapter, settle the API. With the stack up and at least two books ingested, run:

```bash
python - <<'PY'
from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from infrastructure.embeddings.bge_m3 import point_id

book = 11
windows = FragmentVectorRepository().existing_windows(book)
path = next(iter(windows))
pid = point_id(f"{book}:{path}#0")
print("probe point:", pid, path)

try:
    found = client().query_points(
        collection_name=settings().fragments_collection,
        query=pid, using="dense", limit=3, with_payload=["book_id", "path"],
    ).points
    print("BY-ID OK", [(p.payload["book_id"], round(p.score, 3)) for p in found])
except Exception as error:
    print("BY-ID FAILED:", error)
PY
```

Expected: `BY-ID OK` with three neighbours, the first one being the point itself at score ~1.0.

If it prints `BY-ID FAILED`, use the retrieve-then-query fallback in Step 3 instead (both code paths are written out there). Record which path you took in the commit message.

- [ ] **Step 2: Write the failing test**

Create `tests/test_echo_source_live.py`:

```python
"""The echo source must never return a hit inside the queried book.

Live by necessity: it asserts a property of the real index. Skips when there
is no Qdrant or fewer than two books ingested, so a checkout with no stack up
is never blocked.
"""
from __future__ import annotations

import pytest

from domain.thoughts.echo import book_of
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.echo_source import QdrantEchoSource
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from infrastructure.config.settings import settings


def _two_books_or_skip() -> list[int]:
    try:
        names = {c.name for c in client().get_collections().collections}
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Qdrant: {error}")
    if settings().fragments_collection not in names:
        pytest.skip("fragments collection missing")
    found, offset = client().scroll(
        collection_name=settings().fragments_collection,
        limit=2000, offset=None, with_payload=["book_id"], with_vectors=False)
    books = sorted({p.payload["book_id"] for p in found})
    if len(books) < 2:
        pytest.skip("fewer than two books ingested")
    return books


def test_hits_never_come_from_the_queried_book():
    books = _two_books_or_skip()
    book = books[0]
    hits = QdrantEchoSource().hits_for_book(
        book, k=5, min_score=0.0, min_words=0)
    assert hits, "expected at least one cross-book neighbour"
    assert all(book_of(hit.src_key) == book for hit in hits)
    assert all(book_of(hit.dst_key) != book for hit in hits)


def test_every_hit_names_a_window_of_the_queried_book():
    books = _two_books_or_skip()
    book = books[0]
    paths = set(FragmentVectorRepository().existing_windows(book))
    hits = QdrantEchoSource().hits_for_book(
        book, k=3, min_score=0.0, min_words=0)
    assert all(hit.src_key.split(":", 1)[1] in paths for hit in hits)
```

- [ ] **Step 3: Run test to verify it fails**

Run: `pytest tests/test_echo_source_live.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named '...echo_source'`

- [ ] **Step 4: Write the adapter**

Create `src/infrastructure/persistence/qdrant/repositories/echo_source.py`:

```python
"""Window neighbours from the vector index, for the derived echo graph.

The one thing worth saying about this file: it never encodes anything. The
vector it searches with is the one already sitting in the collection, reached
by point id. Building the whole echo graph of the acervo costs index queries
and no GPU at all.
"""
from __future__ import annotations

from qdrant_client import models

from domain.thoughts.echo import WindowHit
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import point_id
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from shared.contracts.progress import NullProgress, ProgressReporter


class QdrantEchoSource:
    """Implements `domain.thoughts.ports.EchoSource`."""

    def __init__(self, collection: str | None = None,
                 progress: ProgressReporter | None = None) -> None:
        self._collection = collection
        self.progress = progress or NullProgress()

    @property
    def collection(self) -> str:
        return self._collection or settings().fragments_collection

    def hits_for_book(self, book_id: int, k: int, min_score: float,
                      min_words: int) -> list[WindowHit]:
        """Every cross-book neighbour of every window this book has stored.

        `min_words` is applied by the caller's fragment list, not here — the
        index payload carries no word count. It stays in the signature because
        the port declares it and a future payload change could serve it.
        """
        vectors = FragmentVectorRepository(collection=self._collection)
        windows = vectors.existing_windows(book_id)
        other_books = models.Filter(must_not=[
            models.FieldCondition(key="book_id",
                                  match=models.MatchValue(value=book_id))
        ])
        hits: list[WindowHit] = []
        total = sum(windows.values())
        self.progress.set_total(total)
        for path, count in sorted(windows.items()):
            src_key = f"{book_id}:{path}"
            for index in range(count):
                self.progress.detail(f"{src_key}#{index}")
                found = client().query_points(
                    collection_name=self.collection,
                    query=point_id(f"{src_key}#{index}"),
                    using="dense",
                    query_filter=other_books,
                    limit=k,
                    score_threshold=min_score or None,
                    with_payload=["book_id", "path"],
                ).points
                hits.extend(
                    WindowHit(
                        src_key=src_key,
                        dst_key=f"{point.payload['book_id']}:{point.payload['path']}",
                        score=float(point.score),
                    )
                    for point in found
                )
                self.progress.advance()
        return hits
```

**Fallback**, only if Step 1 printed `BY-ID FAILED`: replace the `query=point_id(...)` line with a retrieved vector. Add above the loop over `range(count)`:

```python
                stored = client().retrieve(
                    collection_name=self.collection,
                    ids=[point_id(f"{src_key}#{index}")],
                    with_vectors=["dense"],
                )
                if not stored:
                    continue
                dense = stored[0].vector["dense"]
```

and use `query=dense` in the `query_points` call. Everything else stays identical.

- [ ] **Step 5: Run test to verify it passes**

Run: `pytest tests/test_echo_source_live.py -v`
Expected: PASS (2 passed), or SKIPPED if the stack is down — in which case bring it up (`acervo infra start`) and rerun, because a skip here proves nothing.

- [ ] **Step 6: Commit**

```bash
git add src/infrastructure/persistence/qdrant/repositories/echo_source.py \
        tests/test_echo_source_live.py
git commit -m "feat: read cross-book window neighbours from the stored vectors"
```

---

### Task 4: O repositório do grafo, sobre o Neo4j

Escreve estrutura e arestas. Constraints incluídas.

**Files:**
- Create: `src/infrastructure/persistence/neo4j/constraints.cypher`
- Create: `src/infrastructure/persistence/neo4j/repositories/__init__.py`
- Create: `src/infrastructure/persistence/neo4j/repositories/graph_repository.py`
- Test: `tests/test_graph_repository_live.py`

**Interfaces:**
- Consumes: `domain.thoughts.echo.Echo`; `driver()` from Task 1.
- Produces: `infrastructure.persistence.neo4j.repositories.graph_repository.GraphRepository` with `apply_constraints() -> None`, `upsert_structure(book: dict, fragments: list) -> None`, `replace_echoes(book_id: int, echoes: list[Echo]) -> int`, `delete_for_book(book_id: int) -> None`, `for_book(book_id: int, limit: int) -> list[Echo]`, `counts() -> dict`.

Note on provenance: `git show 200ff4d^:src/infrastructure/persistence/neo4j/repositories/structure_graph_repository.py` is worth reading first, but it is **not** restored verbatim — its `store_structure` consumed a `BookStructure` straight from the parser, and this graph is built from the rows already in Postgres. Read it for the Cypher idioms, write the file fresh.

- [ ] **Step 1: Write the failing test**

Create `tests/test_graph_repository_live.py`:

```python
"""The graph repository against a real Neo4j.

Uses two synthetic book ids far outside anything Gutenberg has, so it can
create and destroy freely without touching a real book's subgraph.
"""
from __future__ import annotations

import pytest

from domain.thoughts.echo import Echo
from infrastructure.persistence.neo4j.driver import available
from infrastructure.persistence.neo4j.repositories.graph_repository import (
    GraphRepository,
)

BOOK_A = 999_001
BOOK_B = 999_002


def _repo_or_skip() -> GraphRepository:
    ok, detail = available()
    if not ok:
        pytest.skip(f"no Neo4j: {detail}")
    return GraphRepository()


@pytest.fixture
def repo():
    repository = _repo_or_skip()
    repository.apply_constraints()
    repository.delete_for_book(BOOK_A)
    repository.delete_for_book(BOOK_B)
    yield repository
    repository.delete_for_book(BOOK_A)
    repository.delete_for_book(BOOK_B)


def _fragments(book_id: int) -> list[dict]:
    return [
        {"key": f"{book_id}:1.p1", "book_id": book_id, "path": "1.p1",
         "division_path": "1", "division_title": "Chapter One",
         "role": "content", "global_order": 1, "word_count": 120},
        {"key": f"{book_id}:1.p2", "book_id": book_id, "path": "1.p2",
         "division_path": "1", "division_title": "Chapter One",
         "role": "content", "global_order": 2, "word_count": 200},
    ]


def _book(book_id: int) -> dict:
    return {"id": book_id, "title": f"Book {book_id}", "language": "en",
            "year": 1800}


def test_structure_is_idempotent(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    counts = repo.counts()
    assert counts["fragments"] >= 2
    # Two upserts of the same book must not double its fragments.
    assert repo.fragment_count(BOOK_A) == 2


def test_replace_echoes_is_destructive_within_the_book(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))

    first = [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.91),
             Echo(f"{BOOK_A}:1.p2", f"{BOOK_B}:1.p2", 0.88)]
    repo.replace_echoes(BOOK_A, first)
    assert len(repo.for_book(BOOK_A, limit=10)) == 2

    second = [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p2", 0.95)]
    repo.replace_echoes(BOOK_A, second)
    edges = repo.for_book(BOOK_A, limit=10)
    assert len(edges) == 1
    assert edges[0].dst_key == f"{BOOK_B}:1.p2"


def test_edge_is_readable_from_either_side(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))
    repo.replace_echoes(BOOK_A, [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.9)])
    assert len(repo.for_book(BOOK_B, limit=10)) == 1


def test_delete_for_book_removes_its_fragments_and_edges(repo):
    repo.upsert_structure(_book(BOOK_A), _fragments(BOOK_A))
    repo.upsert_structure(_book(BOOK_B), _fragments(BOOK_B))
    repo.replace_echoes(BOOK_A, [Echo(f"{BOOK_A}:1.p1", f"{BOOK_B}:1.p1", 0.9)])
    repo.delete_for_book(BOOK_A)
    assert repo.fragment_count(BOOK_A) == 0
    assert repo.for_book(BOOK_B, limit=10) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_graph_repository_live.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named '...graph_repository'`

- [ ] **Step 3: Write the constraints file**

Create `src/infrastructure/persistence/neo4j/constraints.cypher`:

```cypher
CREATE CONSTRAINT book_id IF NOT EXISTS
FOR (b:Book) REQUIRE b.id IS UNIQUE;

CREATE CONSTRAINT fragment_key IF NOT EXISTS
FOR (f:Fragment) REQUIRE f.key IS UNIQUE;

CREATE CONSTRAINT theme_id IF NOT EXISTS
FOR (t:Theme) REQUIRE t.id IS UNIQUE;

CREATE CONSTRAINT division_key IF NOT EXISTS
FOR (d:Division) REQUIRE (d.book_id, d.path) IS NODE KEY;
```

`Division` is a composite node key because `path` is only unique inside a book — `"1.2"` exists in every book that has a second section of a first chapter.

- [ ] **Step 4: Write the repository**

Create `src/infrastructure/persistence/neo4j/repositories/__init__.py` (empty file).

Create `src/infrastructure/persistence/neo4j/repositories/graph_repository.py`:

```python
"""The derived graph: structure, echoes, and nothing that is not recomputable.

Everything this class writes can be rebuilt from Postgres and Qdrant, which is
the property that makes a third store affordable at all. Losing this database
costs index queries, never data.
"""
from __future__ import annotations

from pathlib import Path

from domain.thoughts.echo import Echo
from infrastructure.persistence.neo4j.driver import driver

_CONSTRAINTS = Path(__file__).resolve().parents[1] / "constraints.cypher"
_BATCH = 500


class GraphRepository:
    """Implements `domain.thoughts.ports.GraphWriter` and `EchoReader`."""

    def apply_constraints(self) -> None:
        statements = [s.strip() for s in _CONSTRAINTS.read_text(
            encoding="utf-8").split(";") if s.strip()]
        with driver().session() as session:
            for statement in statements:
                session.run(statement).consume()

    def upsert_structure(self, book: dict, fragments: list) -> None:
        """Book -> Division -> Fragment, from rows already in Postgres.

        `MERGE` throughout: re-running a link job must not double anything.
        """
        rows = [
            {"key": f["key"], "book_id": f["book_id"], "path": f["path"],
             "division_path": f["division_path"] or "",
             "division_title": f["division_title"] or "",
             "role": f["role"], "order": f["global_order"],
             "words": f["word_count"]}
            for f in fragments
        ]
        with driver().session() as session:
            session.run(
                "MERGE (b:Book {id: $id}) "
                "SET b.title = $title, b.language = $language, b.year = $year",
                **book).consume()
            for start in range(0, len(rows), _BATCH):
                session.run(
                    "UNWIND $rows AS row "
                    "MATCH (b:Book {id: row.book_id}) "
                    "MERGE (d:Division {book_id: row.book_id, "
                    "                   path: row.division_path}) "
                    "SET d.title = row.division_title, d.role = row.role "
                    "MERGE (b)-[:HAS_DIVISION]->(d) "
                    "MERGE (f:Fragment {key: row.key}) "
                    "SET f.book_id = row.book_id, f.path = row.path, "
                    "    f.order = row.order, f.words = row.words "
                    "MERGE (d)-[:HAS_FRAGMENT]->(f)",
                    rows=rows[start:start + _BATCH]).consume()

    def replace_echoes(self, book_id: int, echoes: list[Echo]) -> int:
        """Wipe every edge touching this book, then write the given ones.

        Destructive within the book's scope on purpose: a link job re-run must
        produce the same graph, not a superset of two runs.
        """
        rows = [{"src": e.src_key, "dst": e.dst_key, "score": e.score}
                for e in echoes]
        with driver().session() as session:
            session.run(
                "MATCH (f:Fragment {book_id: $book_id})-[r:ECHOES]-() DELETE r",
                book_id=book_id).consume()
            for start in range(0, len(rows), _BATCH):
                session.run(
                    "UNWIND $rows AS row "
                    "MATCH (a:Fragment {key: row.src}) "
                    "MATCH (b:Fragment {key: row.dst}) "
                    "MERGE (a)-[e:ECHOES]->(b) "
                    "SET e.score = row.score",
                    rows=rows[start:start + _BATCH]).consume()
        return len(rows)

    def delete_for_book(self, book_id: int) -> None:
        """Everything the book put in the graph, edges included.

        `DETACH DELETE` on the fragments takes their ECHOES with them, which is
        what keeps a removed book from leaving an edge pointing at a fragment
        that no longer exists anywhere.
        """
        with driver().session() as session:
            session.run(
                "MATCH (f:Fragment {book_id: $book_id}) DETACH DELETE f",
                book_id=book_id).consume()
            session.run(
                "MATCH (d:Division {book_id: $book_id}) DETACH DELETE d",
                book_id=book_id).consume()
            session.run(
                "MATCH (b:Book {id: $book_id}) DETACH DELETE b",
                book_id=book_id).consume()

    def for_book(self, book_id: int, limit: int = 50) -> list[Echo]:
        """Edges touching this book, read without direction.

        The stored direction is an artefact of deduplication, so a read that
        respected it would hide half the book's echoes.
        """
        with driver().session() as session:
            rows = session.run(
                "MATCH (f:Fragment {book_id: $book_id})-[e:ECHOES]-(o:Fragment) "
                "RETURN f.key AS src, o.key AS dst, e.score AS score "
                "ORDER BY score DESC, src, dst LIMIT $limit",
                book_id=book_id, limit=limit).data()
        return [Echo(r["src"], r["dst"], float(r["score"])) for r in rows]

    def fragment_count(self, book_id: int) -> int:
        with driver().session() as session:
            row = session.run(
                "MATCH (f:Fragment {book_id: $book_id}) RETURN count(f) AS n",
                book_id=book_id).single()
        return int(row["n"])

    def counts(self) -> dict:
        with driver().session() as session:
            row = session.run(
                "MATCH (f:Fragment) WITH count(f) AS fragments "
                "MATCH ()-[e:ECHOES]->() WITH fragments, count(e) AS echoes "
                "OPTIONAL MATCH (t:Theme) "
                "RETURN fragments, echoes, count(t) AS themes").single()
        return {"fragments": int(row["fragments"]),
                "echoes": int(row["echoes"]),
                "themes": int(row["themes"])}
```

- [ ] **Step 5: Run test to verify it passes**

Run: `pytest tests/test_graph_repository_live.py -v`
Expected: PASS (4 passed). A SKIP means Neo4j is down — start it and rerun.

- [ ] **Step 6: Commit**

```bash
git add src/infrastructure/persistence/neo4j/constraints.cypher \
        src/infrastructure/persistence/neo4j/repositories/ \
        tests/test_graph_repository_live.py
git commit -m "feat: write the structural graph and echo edges to Neo4j"
```

---

### Task 5: O caso de uso `LinkEchoes`, o job e os dois endpoints

Três etapas, o caso de uso é dono da numeração — mesma regra que `ReindexBook` segue.

**Files:**
- Create: `src/application/thoughts/__init__.py`
- Create: `src/application/thoughts/link_echoes.py`
- Modify: `src/domain/jobs/job.py`
- Modify: `src/presentation/container.py`
- Modify: `src/presentation/api/handlers.py`
- Modify: `src/presentation/api/routers/ingestion.py`
- Create: `src/presentation/api/routers/thoughts.py`
- Modify: `src/presentation/api/main.py`
- Test: `tests/test_link_echoes.py`

**Interfaces:**
- Consumes: `EchoSource`, `GraphWriter` (Task 2 ports), `FragmentReader.for_book`, `BookRepository.get`.
- Produces:
  - `application.thoughts.link_echoes.LinkEchoes(fragments, books, source, graph, progress)` — callable `__call__(book_id: int) -> int` returning the number of edges written.
  - `domain.jobs.job.JobKind.LINK == "link"`.
  - `Container.link_echoes: LinkEchoes`, `Container.graph: GraphRepository`.
  - `POST /books/{book_id}/link` -> 202 `JobAccepted`.
  - `GET /books/{book_id}/echoes?limit=` -> `{"book_id": int, "echoes": [...]}`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_link_echoes.py`:

```python
"""LinkEchoes with fakes: no Neo4j, no Qdrant, no Postgres.

What is worth pinning here is the orchestration — which stages open, what gets
filtered before the source is asked, and that a book with no text fails loudly
instead of silently writing an empty graph.
"""
from __future__ import annotations

import pytest

from application.thoughts.link_echoes import LinkEchoes
from domain.chunking.fragment import Fragment
from domain.documents.book import Book
from domain.thoughts.echo import WindowHit
from shared.exceptions import SourceNotFound


class FakeFragments:
    def __init__(self, fragments):
        self._fragments = fragments

    def for_book(self, book_id):
        return list(self._fragments)


class FakeBooks:
    def get(self, book_id):
        # `BookRepository.get` returns a Book, so the fake must too.
        return Book(id=book_id, work_key="w", title="T", languages=["en"],
                    publication_year=1800)


class FakeSource:
    def __init__(self, hits):
        self.hits = hits
        self.calls = []

    def hits_for_book(self, book_id, k, min_score, min_words):
        self.calls.append((book_id, k, min_score, min_words))
        return list(self.hits)


class FakeGraph:
    def __init__(self):
        self.structure = None
        self.echoes = None

    def upsert_structure(self, book, fragments):
        self.structure = (book, fragments)

    def replace_echoes(self, book_id, echoes):
        self.echoes = (book_id, echoes)
        return len(echoes)

    def apply_constraints(self):
        pass


def _fragment(book_id, path, words=200):
    return Fragment(book_id=book_id, path=path, work_key="w", global_order=1,
                    text="x " * words, word_count=words,
                    division_path="1", division_title="One")


def test_writes_structure_and_edges_and_returns_the_count():
    graph = FakeGraph()
    source = FakeSource([WindowHit("11:1.p1", "84:2.p1", 0.9)])
    use_case = LinkEchoes(fragments=FakeFragments([_fragment(11, "1.p1")]),
                          books=FakeBooks(), source=source, graph=graph,
                          k=5, min_score=0.8, min_words=40)

    written = use_case(11)

    assert written == 1
    assert graph.structure[0]["id"] == 11
    assert graph.echoes[0] == 11
    assert graph.echoes[1][0].src_key == "11:1.p1"


def test_short_fragments_are_dropped_before_the_edge_is_written():
    graph = FakeGraph()
    source = FakeSource([WindowHit("11:1.short", "84:2.p1", 0.9)])
    use_case = LinkEchoes(
        fragments=FakeFragments([_fragment(11, "1.short", words=10)]),
        books=FakeBooks(), source=source, graph=graph,
        k=5, min_score=0.8, min_words=40)

    assert use_case(11) == 0
    assert graph.echoes[1] == []


def test_a_book_with_no_text_raises_instead_of_writing_nothing():
    use_case = LinkEchoes(fragments=FakeFragments([]), books=FakeBooks(),
                          source=FakeSource([]), graph=FakeGraph(),
                          k=5, min_score=0.8, min_words=40)
    with pytest.raises(SourceNotFound):
        use_case(11)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_link_echoes.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'application.thoughts'`

- [ ] **Step 3: Write the use case**

Create `src/application/thoughts/__init__.py` (empty file).

Create `src/application/thoughts/link_echoes.py`:

```python
"""Use case: rebuild one book's place in the derived graph.

Outside the ingest on purpose. A book's echoes depend on every other book, so
computed inside ingestion the result would depend on the order books arrived —
the first book of the acervo would have no echo and would never gain one.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.documents.ports import FragmentReader
from domain.thoughts.echo import Echo, aggregate
from domain.thoughts.ports import EchoSource, GraphWriter
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import SourceNotFound

_STAGE_LABELS = (
    "1/3 fragments from Postgres",
    "2/3 echoes from Qdrant",
    "3/3 graph write",
)


@dataclass
class LinkEchoes:
    fragments: FragmentReader
    books: object          # BookRepository — `get(book_id) -> dict | None`
    source: EchoSource
    graph: GraphWriter
    k: int
    min_score: float
    min_words: int
    # This use case knows the stage names and their numbering, so it opens and
    # closes them; the source only counts windows inside stage 2.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, book_id: int) -> int:
        """Returns the number of edges written."""
        self.progress.plan(list(_STAGE_LABELS))
        self.progress.note(f"book {book_id}")

        self.progress.begin_stage(_STAGE_LABELS[0])
        try:
            fragments = self.fragments.for_book(book_id)
        finally:
            self.progress.end_stage()

        if not fragments:
            raise SourceNotFound(
                f"book {book_id} has no fragment in Postgres — nothing to "
                f"link. Ingest it first:  POST /books/{book_id}/ingest")

        # A short fragment echoes with anything, so it is excluded from the
        # graph rather than from the index: the vectors stay, the edges do not.
        long_enough = {
            f.key for f in fragments if f.word_count >= self.min_words
        }
        self.progress.note(
            f"{len(fragments)} fragments · {len(long_enough)} long enough")

        self.progress.begin_stage(_STAGE_LABELS[1])
        try:
            hits = self.source.hits_for_book(
                book_id, k=self.k, min_score=self.min_score,
                min_words=self.min_words)
        finally:
            self.progress.end_stage()

        # Only this book's end of the edge is filtered here. The other end
        # belongs to a book with its own link job and its own floor — filtering
        # it from here would apply this book's rules to someone else's graph.
        edges = [e for e in aggregate(hits)
                 if _side_of(e, book_id) in long_enough]

        self.progress.begin_stage(_STAGE_LABELS[2])
        try:
            # `BookRepository.get` returns a `domain.documents.book.Book`, not
            # a dict — attributes, and `publication_year`, not `year`.
            book = self.books.get(book_id)
            self.graph.upsert_structure(
                {"id": book_id,
                 "title": book.title if book else "",
                 "language": (book.languages or [""])[0] if book else "",
                 "year": book.publication_year if book else None},
                [_row(f) for f in fragments])
            written = self.graph.replace_echoes(book_id, edges)
        finally:
            self.progress.end_stage()

        self.progress.note(f"done: {written} echoes")
        return written


def _side_of(echo: Echo, book_id: int) -> str:
    """The key of this book's end of the edge."""
    prefix = f"{book_id}:"
    return echo.src_key if echo.src_key.startswith(prefix) else echo.dst_key


def _row(fragment) -> dict:
    return {"key": fragment.key, "book_id": fragment.book_id,
            "path": fragment.path, "division_path": fragment.division_path,
            "division_title": fragment.division_title, "role": fragment.role,
            "global_order": fragment.global_order,
            "word_count": fragment.word_count}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_link_echoes.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Add the job kind**

In `src/domain/jobs/job.py`, inside `class JobKind`:

```python
    LINK = "link"
```

- [ ] **Step 6: Wire the container**

In `src/presentation/container.py`:

Imports:

```python
from application.thoughts.link_echoes import LinkEchoes
from infrastructure.persistence.neo4j.repositories.graph_repository import (
    GraphRepository,
)
from infrastructure.persistence.qdrant.repositories.echo_source import QdrantEchoSource
```

Fields on `class Container`:

```python
    link_echoes: LinkEchoes
    graph: GraphRepository
```

In `build()`, after `reindex_book` is constructed:

```python
    graph = GraphRepository()
    link_echoes = LinkEchoes(
        fragments=fragments,
        books=books,
        source=QdrantEchoSource(progress=progress),
        graph=graph,
        k=s.echo_k,
        min_score=s.echo_min_score,
        min_words=s.echo_min_words,
        progress=progress,
    )
```

And in the `Container(...)` construction at the end:

```python
        link_echoes=link_echoes,
        graph=graph,
```

- [ ] **Step 7: Add the handler**

In `src/presentation/api/handlers.py`, inside `build_handlers`, next to `reindex`:

```python
    def link(job: Job, progress: JobProgress) -> dict:
        use_case = _with_progress(container.link_echoes, progress)
        return {"book_id": job.book_id, "echoes": use_case(job.book_id)}
```

and add it to the returned dict:

```python
    return {JobKind.INGEST: ingest, JobKind.REINDEX: reindex,
            JobKind.BACKFILL: backfill, JobKind.LINK: link}
```

- [ ] **Step 8: Add the enqueue endpoint**

In `src/presentation/api/routers/ingestion.py`, after `reindex`:

```python
@router.post("/books/{book_id}/link", response_model=JobAccepted, status_code=202)
def link(request: Request, book_id: int) -> JobAccepted:
    """Rebuild this book's echoes against every other book.

    Separate from ingest because the result depends on the rest of the acervo,
    not on this book alone. Relinking the whole acervo is a client-side loop
    over `GET /books`, one call at a time — the worker runs one job at a time
    regardless.
    """
    if not _exists(request, book_id):
        raise HTTPException(
            status_code=404,
            detail=f"book {book_id} has no text in Postgres — nothing to "
                   f"link. Ingest it first: POST /books/{book_id}/ingest")
    return _accepted(_store(request).enqueue(
        kind=JobKind.LINK, book_id=book_id, params={}))
```

- [ ] **Step 9: Add the read endpoint**

Create `src/presentation/api/routers/thoughts.py`:

```python
"""Reading the derived graph. Read-only, like `GET /search`."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from presentation.api.deps import get_container

router = APIRouter(tags=["thoughts"])


@router.get("/books/{book_id}/echoes")
def echoes(request: Request, book_id: int, limit: int = 50) -> dict:
    """This book's edges, read without direction.

    The stored direction is an artefact of deduplication — an edge is written
    once, from the lower book id — so reading it directionally would hide half
    of any book's echoes.
    """
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=422, detail="limit must be 1..500")
    graph = get_container(request).graph
    found = graph.for_book(book_id, limit=limit)
    return {
        "book_id": book_id,
        "echoes": [{"src": e.src_key, "dst": e.dst_key,
                    "score": round(e.score, 4)} for e in found],
    }
```

In `src/presentation/api/main.py`, import the router and include it exactly the way the existing routers are included (find the block with `app.include_router(...)` and add `app.include_router(thoughts.router)` alongside them).

- [ ] **Step 10: Apply the constraints at boot**

In `src/presentation/api/main.py`, inside the lifespan, right after the container is built:

```python
    # Cheap and idempotent (`IF NOT EXISTS`), and it means a fresh Neo4j is
    # usable without a provisioning step of its own.
    try:
        container.graph.apply_constraints()
    except Exception as error:                                     # noqa: BLE001
        # A dead Neo4j must not stop the API from answering searches.
        print(f"neo4j constraints skipped: {error}")
```

- [ ] **Step 11: Verify end to end**

With the stack up and at least two books ingested:

```bash
acervo-api &
curl -s -X POST http://127.0.0.1:8000/books/11/link
# take the job_id from the response
curl -s http://127.0.0.1:8000/jobs/<job_id>
curl -s "http://127.0.0.1:8000/books/11/echoes?limit=5"
```

Expected: the job reaches `completed` with `result.echoes` > 0, and the echoes endpoint returns edges whose `dst` never starts with `11:`.

- [ ] **Step 12: Run the full suite**

Run: `pytest -q`
Expected: PASS.

- [ ] **Step 13: Commit**

```bash
git add src/application/thoughts/ src/domain/jobs/job.py \
        src/presentation/container.py src/presentation/api/handlers.py \
        src/presentation/api/routers/ingestion.py \
        src/presentation/api/routers/thoughts.py \
        src/presentation/api/main.py tests/test_link_echoes.py
git commit -m "feat: link job builds a book's echoes and serves them over HTTP"
```

---

### Task 6: Remover um livro apaga o grafo dele

**Files:**
- Modify: `src/application/ingestion/remove_book.py`
- Modify: `src/presentation/container.py`
- Test: `tests/test_remove_book.py`

**Interfaces:**
- Consumes: `GraphWriter.delete_for_book` (Task 2/4).
- Produces: `RemoveBook(vectors, fragments, books, book_vectors, graph)`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_remove_book.py`:

```python
"""Removal must reach all three stores, graph last.

An edge pointing at a fragment that no longer exists anywhere is the failure
this test exists to prevent.
"""
from __future__ import annotations

from application.ingestion.remove_book import RemoveBook


class Spy:
    def __init__(self, log, name):
        self.log = log
        self.name = name

    def delete_for_book(self, book_id):
        self.log.append((self.name, book_id))

    def delete_book(self, book_id):
        self.log.append((self.name, book_id))

    def delete(self, book_id):
        self.log.append((self.name, book_id))


def test_removal_touches_every_store():
    log = []
    RemoveBook(vectors=Spy(log, "vectors"), fragments=Spy(log, "fragments"),
               books=Spy(log, "books"), book_vectors=Spy(log, "book_vectors"),
               graph=Spy(log, "graph"))(11)
    assert [name for name, _ in log] == [
        "vectors", "book_vectors", "graph", "fragments", "books"]
    assert {book_id for _, book_id in log} == {11}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_remove_book.py -v`
Expected: FAIL with `TypeError: RemoveBook.__init__() got an unexpected keyword argument 'graph'`

- [ ] **Step 3: Add the third store to the use case**

In `src/application/ingestion/remove_book.py`:

```python
from domain.thoughts.ports import GraphWriter
```

Add the field and the call:

```python
@dataclass
class RemoveBook:
    vectors: VectorWriter
    fragments: FragmentWriter
    books: BookWriter
    book_vectors: BookVectorWriter
    graph: GraphWriter

    def __call__(self, book_id: int) -> None:
        self.vectors.delete_for_book(book_id)
        self.book_vectors.delete_book(book_id)
        # Before Postgres: the graph's edges name fragments, so it must lose
        # them while the rows they name still exist.
        self.graph.delete_for_book(book_id)
        self.fragments.delete_for_book(book_id)
        self.books.delete(book_id)
```

Update the module docstring's order line to `Qdrant -> Neo4j -> Postgres.`

- [ ] **Step 4: Wire it**

In `src/presentation/container.py`, find the `RemoveBook(...)` construction and add `graph=graph,`. It must come after `graph = GraphRepository()` from Task 5 — if `RemoveBook` is built earlier in the function, move the `graph = GraphRepository()` line above it.

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_remove_book.py -q && pytest -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/application/ingestion/remove_book.py src/presentation/container.py \
        tests/test_remove_book.py
git commit -m "feat: removing a book clears its subgraph too"
```

---

### Task 7: Calibrar os cortes contra o corpus real

Os três parâmetros do Task 1 são chute até aqui. Este task os substitui por números lidos da distribuição real.

**Files:**
- Create: `tools/calibrate_echoes.py`
- Modify: `src/infrastructure/config/settings.py`
- Modify: `.env.example`
- Create: `docs/medicoes/2026-09-02-calibracao-ecos.txt`

**Interfaces:**
- Consumes: `QdrantEchoSource`, `FragmentRepository`.
- Produces: um relatório em `docs/medicoes/` e os defaults finais de `echo_min_score` / `echo_min_words`.

- [ ] **Step 1: Write the calibration tool**

Create `tools/calibrate_echoes.py`:

```python
"""What cut makes the echo graph informative instead of empty or total?

Runs the real source over a sample of books with the floor wide open, then
reports the score distribution and what each candidate cut would keep. No
model is loaded and nothing is written — this only reads the index.

    python tools/calibrate_echoes.py
    python tools/calibrate_echoes.py --books 11 84 2680 --k 10
"""
from __future__ import annotations

import argparse
import statistics
import sys
from collections import Counter

sys.path.insert(0, "src")

from domain.thoughts.echo import aggregate, book_of                # noqa: E402
from infrastructure.persistence.postgres.repositories.book_repository import (  # noqa: E402
    BookRepository,
)
from infrastructure.persistence.qdrant.repositories.echo_source import (  # noqa: E402
    QdrantEchoSource,
)

CUTS = (0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95)
WORD_FLOORS = (0, 20, 40, 80)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--books", type=int, nargs="*", default=None)
    parser.add_argument("--k", type=int, default=10)
    args = parser.parse_args()

    books = args.books or BookRepository().all_ids()
    source = QdrantEchoSource()

    all_edges = []
    for book_id in books:
        hits = source.hits_for_book(book_id, k=args.k, min_score=0.0,
                                    min_words=0)
        edges = aggregate(hits)
        all_edges.extend(edges)
        print(f"book {book_id}: {len(hits)} window hits -> {len(edges)} edges")

    if not all_edges:
        print("no edges at all — is more than one book ingested?")
        return 1

    scores = sorted(e.score for e in all_edges)
    print(f"\nedges: {len(scores)}")
    print(f"min {scores[0]:.3f}  median {statistics.median(scores):.3f}  "
          f"max {scores[-1]:.3f}")

    print("\ncut     edges   books touched   pairs of books")
    for cut in CUTS:
        kept = [e for e in all_edges if e.score >= cut]
        touched = {book_of(e.src_key) for e in kept} | {
            book_of(e.dst_key) for e in kept}
        pairs = Counter(
            tuple(sorted((book_of(e.src_key), book_of(e.dst_key))))
            for e in kept)
        print(f"{cut:.2f}  {len(kept):8d}   {len(touched):8d}   {len(pairs):8d}")

    print("\nA cut is right when the graph is neither empty nor complete: most")
    print("books touched, but far fewer than every possible pair connected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Run it against the real acervo**

Run: `python tools/calibrate_echoes.py`

Expected: a table. Read it and pick `ECHO_MIN_SCORE` by this rule, in order:

1. Reject any cut where fewer than half the ingested books are touched — the graph is too sparse to be a graph.
2. Reject any cut where the number of connected book pairs is above 80% of all possible pairs (`n*(n-1)/2`) — everything touches everything and the edges carry no information.
3. Among what survives, take the **highest** cut. A tighter graph with real edges beats a loose one with plausible ones.

- [ ] **Step 3: Measure the word floor**

Run: `python tools/calibrate_echoes.py --k 10 --books <three book ids>` and inspect a handful of the surviving edges by hand:

```bash
curl -s "http://127.0.0.1:8000/books/<id>/fragments/<path>?radius=0"
```

Read five edges at the chosen cut whose fragments are short. If they read as generic (a line of dialogue matching any dialogue), raise `ECHO_MIN_WORDS`. Start at 40; 80 is the next step up.

- [ ] **Step 4: Write down what you measured**

Create `docs/medicoes/2026-09-02-calibracao-ecos.txt` containing: the command run, the full table, the chosen `ECHO_MIN_SCORE` and `ECHO_MIN_WORDS`, and three example edges at the chosen cut with the two fragments quoted. This file is the reason the numbers are what they are; without it the next person re-derives them from nothing.

- [ ] **Step 5: Set the defaults**

Update the defaults in `src/infrastructure/config/settings.py` and the values in `.env.example` to the measured numbers. Replace the "provisional until calibration" comment with a pointer to the measurement file, in the style of `sparse_min_top_score`:

```python
    # Measured 2026-09-02 over the ingested corpus: see
    # docs/medicoes/2026-09-02-calibracao-ecos.txt. Below this the graph
    # connects nearly every pair of books; above it most books fall out.
```

- [ ] **Step 6: Relink and confirm**

```bash
for id in $(curl -s http://127.0.0.1:8000/books | python -c "import json,sys; print(' '.join(str(b['id']) for b in json.load(sys.stdin)['books']))"); do
  curl -s -X POST "http://127.0.0.1:8000/books/$id/link" > /dev/null
done
```

Wait for the queue to drain (`curl -s http://127.0.0.1:8000/jobs`), then spot-check three books' echoes.

- [ ] **Step 7: Commit**

```bash
git add tools/calibrate_echoes.py src/infrastructure/config/settings.py \
        .env.example docs/medicoes/2026-09-02-calibracao-ecos.txt
git commit -m "feat: calibrate the echo cuts against the real corpus"
```

---

### Task 8: Temas — Louvain e rótulo estatístico

**Files:**
- Create: `src/application/thoughts/build_themes.py`
- Create: `src/infrastructure/persistence/neo4j/repositories/theme_repository.py`
- Create: `src/infrastructure/persistence/postgres/repositories/term_repository.py`
- Modify: `src/domain/jobs/job.py`
- Modify: `src/domain/thoughts/ports.py`
- Modify: `src/presentation/container.py`
- Modify: `src/presentation/api/handlers.py`
- Modify: `src/presentation/api/routers/ingestion.py`
- Modify: `src/presentation/api/routers/thoughts.py`
- Test: `tests/test_theme_labels.py`

**Interfaces:**
- Consumes: `GraphRepository`, `driver()`.
- Produces:
  - `domain.thoughts.echo.Theme(id: str, label: str, size: int, books: list[int])`
  - `domain.thoughts.echo.label_for(term_counts: dict[str, int], background: dict[str, int], top: int = 3) -> str`
  - `ThemeRepository.detect_communities(min_books: int) -> list[dict]`, `.replace_all(themes: list[Theme], membership: dict[str, str]) -> int`, `.all(limit: int) -> list[Theme]`, `.get(theme_id: str) -> dict | None`
  - `TermRepository.terms_for_keys(keys: list[str]) -> dict[str, int]`, `.background() -> dict[str, int]`
  - `JobKind.THEMES == "themes"`; `POST /admin/themes/rebuild`; `GET /themes`; `GET /themes/{theme_id}`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_theme_labels.py`:

```python
"""The label is statistics, not a model.

A term that is frequent everywhere in the acervo says nothing about one
community, so the label is what stands out AGAINST the corpus, not what is
merely common inside the cluster.
"""
from __future__ import annotations

from domain.thoughts.echo import Theme, label_for


def test_label_prefers_terms_that_stand_out_against_the_corpus():
    cluster = {"cave": 40, "man": 38, "shadow": 30, "light": 12}
    background = {"cave": 45, "man": 9000, "shadow": 60, "light": 4000}
    assert label_for(cluster, background, top=3) == "cave · shadow · light"


def test_label_of_an_empty_cluster_is_a_placeholder_not_a_crash():
    assert label_for({}, {"man": 10}, top=3) == "(unlabelled)"


def test_theme_carries_its_books():
    theme = Theme(id="c-3", label="cave · shadow", size=12, books=[11, 2680])
    assert theme.books == [11, 2680]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_theme_labels.py -v`
Expected: FAIL with `ImportError: cannot import name 'Theme'`

- [ ] **Step 3: Add `Theme` and `label_for` to the domain**

Append to `src/domain/thoughts/echo.py`:

```python
@dataclass(frozen=True)
class Theme:
    """A community of echoing fragments.

    `id` is NOT stable across rebuilds — Louvain's community id depends on the
    graph of that run, and one new book can redistribute everything. It
    addresses a theme now, over HTTP; nothing may persist it.
    """
    id: str
    label: str
    size: int
    books: list[int]


def label_for(term_counts: dict[str, int], background: dict[str, int],
              top: int = 3) -> str:
    """Name a community by what is unusual in it, not by what is common.

    A term frequent inside the cluster AND frequent across the acervo says
    nothing — "man" labels every community in a corpus of novels. The score is
    the cluster count over the corpus count, so a term earns the label by
    concentration, not by volume.
    """
    if not term_counts:
        return "(unlabelled)"
    ranked = sorted(
        term_counts.items(),
        key=lambda item: (-(item[1] / (background.get(item[0], 0) + 1)),
                          item[0]),
    )
    return " · ".join(term for term, _ in ranked[:top])
```

Add `Theme` to the `ports.py` imports and declare the writer port:

```python
class ThemeWriter(Protocol):
    def detect_communities(self, min_books: int) -> list[dict]: ...

    def replace_all(self, themes: list, membership: dict) -> int: ...
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_theme_labels.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Write the term repository**

Create `src/infrastructure/persistence/postgres/repositories/term_repository.py`:

```python
"""Term frequencies for labelling a community. No model, only tsvector.

Reuses the per-row regconfig trick the division search already relies on, so a
Portuguese book is stemmed as Portuguese and an English one as English inside
the same query.
"""
from __future__ import annotations

from infrastructure.config.settings import fts_config_case_sql
from infrastructure.persistence.postgres.connection import connect

_STOP_SHORT = 3


def _split_keys(keys: list[str]) -> tuple[list[int], list[str]]:
    books, paths = [], []
    for key in keys:
        book_id, path = key.split(":", 1)
        books.append(int(book_id))
        paths.append(path)
    return books, paths


class TermRepository:
    def terms_for_keys(self, keys: list[str]) -> dict[str, int]:
        """Lexeme -> occurrences, across exactly these fragments."""
        if not keys:
            return {}
        books, paths = _split_keys(keys)
        regconfig = fts_config_case_sql("f.language")
        with connect() as connection:
            rows = connection.execute(
                f"SELECT word, sum(ndoc)::int AS n FROM ts_stat($stat$ "
                f"  SELECT to_tsvector({regconfig}::regconfig, f.text) "
                f"  FROM fragment f "
                f"  WHERE (f.book_id, f.path) IN "
                f"        (SELECT * FROM unnest(%s::int[], %s::text[])) "
                f"$stat$) WHERE length(word) > {_STOP_SHORT} "
                f"GROUP BY word ORDER BY n DESC LIMIT 50",
                (books, paths)).fetchall()
        return {row[0]: int(row[1]) for row in rows}

    def background(self) -> dict[str, int]:
        """The same statistic over the whole acervo, to divide by."""
        regconfig = fts_config_case_sql("f.language")
        with connect() as connection:
            rows = connection.execute(
                f"SELECT word, sum(ndoc)::int AS n FROM ts_stat($stat$ "
                f"  SELECT to_tsvector({regconfig}::regconfig, f.text) "
                f"  FROM fragment f WHERE f.indexable "
                f"$stat$) WHERE length(word) > {_STOP_SHORT} "
                f"GROUP BY word ORDER BY n DESC LIMIT 4000").fetchall()
        return {row[0]: int(row[1]) for row in rows}
```

Verify the two queries run before moving on:

```bash
python -c "
import sys; sys.path.insert(0,'src')
from infrastructure.persistence.postgres.repositories.term_repository import TermRepository
b = TermRepository().background()
print(len(b), list(b.items())[:5])
"
```

Expected: a count and five `(lexeme, n)` pairs. If `ts_stat` rejects the dollar-quoted subquery, replace the `$stat$...$stat$` literal with a plain single-quoted string and double any internal quotes — the rest of the query is unchanged.

- [ ] **Step 6: Write the theme repository**

Create `src/infrastructure/persistence/neo4j/repositories/theme_repository.py`:

```python
"""Communities over the echo graph, via GDS Louvain.

Rebuild is global and destructive: a community is a property of the whole
graph, not of the edge that just arrived, so there is no incremental version
of this that would be correct.
"""
from __future__ import annotations

from domain.thoughts.echo import Theme
from infrastructure.persistence.neo4j.driver import driver

_PROJECTION = "echoes"


class ThemeRepository:
    def detect_communities(self, min_books: int = 2) -> list[dict]:
        """[{community, keys: [fragment keys], books: [book ids]}, ...]

        A community confined to one book is that book's internal repetition,
        not a theme, and is dropped by `min_books`.
        """
        with driver().session() as session:
            session.run(
                "CALL gds.graph.exists($name) YIELD exists "
                "WITH exists WHERE exists "
                "CALL gds.graph.drop($name) YIELD graphName RETURN graphName",
                name=_PROJECTION).consume()
            session.run(
                "CALL gds.graph.project($name, 'Fragment', "
                "  {ECHOES: {orientation: 'UNDIRECTED', "
                "            properties: 'score'}})",
                name=_PROJECTION).consume()
            rows = session.run(
                "CALL gds.louvain.stream($name, "
                "  {relationshipWeightProperty: 'score'}) "
                "YIELD nodeId, communityId "
                "WITH communityId, gds.util.asNode(nodeId) AS f "
                "WITH communityId, collect(f.key) AS keys, "
                "     collect(DISTINCT f.book_id) AS books "
                "WHERE size(books) >= $min_books "
                "RETURN communityId AS community, keys, books "
                "ORDER BY size(keys) DESC",
                name=_PROJECTION, min_books=min_books).data()
            session.run("CALL gds.graph.drop($name) YIELD graphName "
                        "RETURN graphName", name=_PROJECTION).consume()
        return rows

    def replace_all(self, themes: list[Theme],
                    membership: dict[str, str]) -> int:
        """Drop every Theme and rewrite. `membership` is fragment key -> theme id."""
        rows = [{"id": t.id, "label": t.label, "size": t.size,
                 "books": t.books} for t in themes]
        links = [{"key": key, "theme": theme_id}
                 for key, theme_id in membership.items()]
        with driver().session() as session:
            session.run("MATCH (t:Theme) DETACH DELETE t").consume()
            session.run(
                "UNWIND $rows AS row "
                "CREATE (t:Theme {id: row.id, label: row.label, "
                "                 size: row.size, books: row.books})",
                rows=rows).consume()
            session.run(
                "UNWIND $links AS link "
                "MATCH (f:Fragment {key: link.key}) "
                "MATCH (t:Theme {id: link.theme}) "
                "MERGE (f)-[:IN_THEME]->(t)",
                links=links).consume()
        return len(rows)

    def all(self, limit: int = 100) -> list[Theme]:
        with driver().session() as session:
            rows = session.run(
                "MATCH (t:Theme) RETURN t.id AS id, t.label AS label, "
                "t.size AS size, t.books AS books "
                "ORDER BY t.size DESC LIMIT $limit", limit=limit).data()
        return [Theme(r["id"], r["label"], int(r["size"]),
                      [int(b) for b in r["books"]]) for r in rows]

    def get(self, theme_id: str) -> dict | None:
        with driver().session() as session:
            row = session.run(
                "MATCH (t:Theme {id: $id}) "
                "OPTIONAL MATCH (f:Fragment)-[:IN_THEME]->(t) "
                "RETURN t.id AS id, t.label AS label, t.size AS size, "
                "       t.books AS books, collect(f.key)[0..50] AS keys",
                id=theme_id).single()
        if row is None or row["id"] is None:
            return None
        return {"id": row["id"], "label": row["label"],
                "size": int(row["size"]),
                "books": [int(b) for b in row["books"]],
                "fragments": row["keys"]}
```

- [ ] **Step 7: Write the use case**

Create `src/application/thoughts/build_themes.py`:

```python
"""Use case: rebuild every theme over the whole echo graph.

Two stages, and this use case owns both labels — nothing inside them knows the
numbering.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.thoughts.echo import Theme, label_for
from shared.contracts.progress import NullProgress, ProgressReporter

_STAGE_LABELS = ("1/2 communities", "2/2 labels")


@dataclass
class BuildThemes:
    themes: object          # ThemeRepository
    terms: object           # TermRepository
    min_books: int = 2
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self) -> int:
        """Returns the number of themes written."""
        self.progress.plan(list(_STAGE_LABELS))

        self.progress.begin_stage(_STAGE_LABELS[0])
        try:
            communities = self.themes.detect_communities(self.min_books)
        finally:
            self.progress.end_stage()

        self.progress.note(f"{len(communities)} communities")

        self.progress.begin_stage(_STAGE_LABELS[1], total=len(communities))
        built: list[Theme] = []
        membership: dict[str, str] = {}
        try:
            background = self.terms.background()
            for community in communities:
                theme_id = f"c-{community['community']}"
                counts = self.terms.terms_for_keys(community["keys"])
                built.append(Theme(
                    id=theme_id,
                    label=label_for(counts, background),
                    size=len(community["keys"]),
                    books=sorted(int(b) for b in community["books"]),
                ))
                for key in community["keys"]:
                    membership[key] = theme_id
                self.progress.detail(theme_id)
                self.progress.advance()
        finally:
            self.progress.end_stage()

        written = self.themes.replace_all(built, membership)
        self.progress.note(f"done: {written} themes")
        return written
```

- [ ] **Step 8: Wire the job and the endpoints**

`src/domain/jobs/job.py`, in `JobKind`:

```python
    THEMES = "themes"
```

`src/presentation/container.py` — imports, fields `build_themes: BuildThemes` and `themes: ThemeRepository`, and in `build()`:

```python
    theme_repository = ThemeRepository()
    build_themes = BuildThemes(themes=theme_repository,
                               terms=TermRepository(), progress=progress)
```

plus `build_themes=build_themes, themes=theme_repository,` in the `Container(...)` call.

`src/presentation/api/handlers.py`:

```python
    def themes(job: Job, progress: JobProgress) -> dict:
        use_case = _with_progress(container.build_themes, progress)
        return {"themes": use_case()}
```

and `JobKind.THEMES: themes` in the returned dict.

`src/presentation/api/routers/ingestion.py`:

```python
@router.post("/admin/themes/rebuild", response_model=JobAccepted, status_code=202)
def rebuild_themes(request: Request) -> JobAccepted:
    """Global and destructive: every Theme is dropped and recreated.

    Takes no book id — a community is a property of the whole graph, so there
    is no correct per-book version of this.
    """
    return _accepted(_store(request).enqueue(
        kind=JobKind.THEMES, book_id=None, params={}))
```

`src/presentation/api/routers/thoughts.py`:

```python
@router.get("/themes")
def themes(request: Request, limit: int = 50) -> dict:
    """Themes, biggest first.

    `id` is valid only until the next rebuild — Louvain renumbers communities
    whenever the graph changes. Do not store it.
    """
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=422, detail="limit must be 1..500")
    found = get_container(request).themes.all(limit=limit)
    return {"themes": [{"id": t.id, "label": t.label, "size": t.size,
                        "books": t.books} for t in found]}


@router.get("/themes/{theme_id}")
def theme(request: Request, theme_id: str) -> dict:
    found = get_container(request).themes.get(theme_id)
    if found is None:
        raise HTTPException(
            status_code=404,
            detail=f"no theme {theme_id} — ids change on every rebuild; "
                   f"list them again with GET /themes")
    return found
```

- [ ] **Step 9: Verify end to end**

```bash
curl -s -X POST http://127.0.0.1:8000/admin/themes/rebuild
curl -s http://127.0.0.1:8000/jobs/<job_id>
curl -s "http://127.0.0.1:8000/themes?limit=10"
```

Expected: themes with `books` of length >= 2 and a readable label. If every label is a stopword-ish term, raise `_STOP_SHORT` in `term_repository.py` or lower the `LIMIT 4000` background — record whichever you changed in `docs/medicoes/2026-09-02-calibracao-ecos.txt`.

- [ ] **Step 10: Run the full suite and commit**

Run: `pytest -q`
Expected: PASS.

```bash
git add src/domain/thoughts/ src/application/thoughts/build_themes.py \
        src/infrastructure/persistence/neo4j/repositories/theme_repository.py \
        src/infrastructure/persistence/postgres/repositories/term_repository.py \
        src/domain/jobs/job.py src/presentation/ tests/test_theme_labels.py
git commit -m "feat: themes as Louvain communities labelled by term statistics"
```

---

### Task 9: A propriedade que justifica o terceiro banco, e a documentação

Se reconstruir não der o mesmo grafo, o argumento inteiro do spec cai. Este task prova que dá.

**Files:**
- Create: `tests/test_graph_derivable_live.py`
- Modify: `CLAUDE.md`
- Modify: `README.md`
- Modify: `docs/COMANDOS.md`

**Interfaces:**
- Consumes: tudo dos tasks anteriores.
- Produces: nada de código novo.

- [ ] **Step 1: Write the failing test**

Create `tests/test_graph_derivable_live.py`:

```python
"""Rebuilding the graph must produce the same graph.

This is the property the spec leans on to justify a third store: nothing in
Neo4j is a source of truth, so losing it costs index queries and no data. If
this test fails, that argument fails with it and the store is a liability.

Skips when the stack is down or fewer than two books are ingested.
"""
from __future__ import annotations

import pytest

from domain.thoughts.echo import book_of
from infrastructure.persistence.neo4j.driver import available
from infrastructure.persistence.neo4j.repositories.graph_repository import (
    GraphRepository,
)
from infrastructure.persistence.postgres.repositories.book_repository import (
    BookRepository,
)
from presentation import container as container_module


def _setup_or_skip():
    ok, detail = available()
    if not ok:
        pytest.skip(f"no Neo4j: {detail}")
    try:
        books = BookRepository().all_ids()
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Postgres: {error}")
    if len(books) < 2:
        pytest.skip("fewer than two books ingested")
    return books


def _edges(repo: GraphRepository, book_id: int) -> set:
    return {(e.src_key, e.dst_key, round(e.score, 5))
            for e in repo.for_book(book_id, limit=100_000)}


def test_relinking_a_book_reproduces_its_edges_exactly():
    books = _setup_or_skip()
    book_id = books[0]
    container = container_module.build()

    container.link_echoes(book_id)
    first = _edges(container.graph, book_id)

    container.link_echoes(book_id)
    second = _edges(container.graph, book_id)

    assert first == second, "a rebuild changed the graph"
    assert first, "no edges at all — check ECHO_MIN_SCORE"


def test_no_edge_lives_inside_a_single_book():
    books = _setup_or_skip()
    repo = GraphRepository()
    for book_id in books[:5]:
        for edge in repo.for_book(book_id, limit=1000):
            assert book_of(edge.src_key) != book_of(edge.dst_key)
```

- [ ] **Step 2: Run test to verify it fails, then passes**

Run: `pytest tests/test_graph_derivable_live.py -v`

If it fails on `first == second`, the non-determinism is real and must be fixed before anything else — the usual causes, in order of likelihood: `aggregate` not sorting (Task 2), `replace_echoes` not deleting before writing (Task 4), or a `score_threshold` of exactly a stored score making Qdrant's tie-breaking decide membership (nudge `ECHO_MIN_SCORE` off the boundary).

Expected once correct: PASS (2 passed).

- [ ] **Step 3: Document the graph in CLAUDE.md**

Add a section after "A coleção `books`", in Portuguese, covering: os três bancos e qual é descartável; a forma do grafo; que o eco não chama o BGE-M3; que a direção da aresta não significa nada; que `Theme.id` não é estável; o job `link` e o `themes`; e que `GET /search` não mudou. Cite `docs/superpowers/specs/2026-09-02-grafo-de-pensamentos-design.md` e `docs/medicoes/2026-09-02-calibracao-ecos.txt`.

Update the two places that say the acervo has two stores: the Overview paragraph and the "Persisted data" section.

- [ ] **Step 4: Document the endpoints**

In `docs/COMANDOS.md`, add `POST /books/{id}/link`, `GET /books/{id}/echoes`, `POST /admin/themes/rebuild`, `GET /themes` and `GET /themes/{id}`, matching the format the file already uses for `reindex` and `backfill`. Include the warning about `Theme.id` under `GET /themes`.

In `README.md`, update the store count and add one paragraph on what the graph is for.

- [ ] **Step 5: Run everything one last time**

```bash
pytest -q
acervo infra status
curl -s http://127.0.0.1:8000/health
```

Expected: suite green, three stores reachable, `/health` reporting `neo4j.ok: true`.

- [ ] **Step 6: Commit**

```bash
git add tests/test_graph_derivable_live.py CLAUDE.md README.md docs/COMANDOS.md
git commit -m "test: prove the graph is derivable, and document it"
```
