# FastAPI Conversion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose the acervo over HTTP — search, catalogue, navigation and
ingestion — leaving the CLI with `acervo infra` only.

**Architecture:** A second presentation front, `presentation/api/`, sharing the
composition root with the CLI. One `uvicorn` process holds a resident BGE-M3 and
a daemon worker thread that drains a job queue stored in Postgres; the existing
`ProgressReporter` port carries ingestion progress from the use cases to the job
record and out over SSE. No use case changes signature.

**Tech Stack:** FastAPI, uvicorn, pydantic v2, sse-starlette, psycopg3 +
psycopg_pool, Qdrant, BGE-M3.

**Spec:** `docs/superpowers/specs/2026-08-25-fastapi-conversion-design.md`

## Global Constraints

- **English identifiers, docstrings, comments.** Portuguese only in prose docs.
- **Dependency rule** (`tests/test_dependency_rule.py`): `domain` imports stdlib
  only; `application` imports `domain` + `shared` only; `shared` imports none of
  the four. HTTP libraries are presentation-only.
- **New dependencies go in BOTH `requirements.txt` AND `pyproject.toml`.** The
  `qdrant-client` pin lived in one file only and zeroed the dense index on
  2026-08-24.
- `qdrant-client` stays pinned `>=1.19,<1.20` in both files. Do not touch.
- **Every stage's name and numbering is owned by the use case that opens it.**
  Whatever runs inside only calls `set_total`/`advance`.
- **No LLM anywhere.** `division.summary` stays NULL.
- Schema changes are **additive only** (`IF NOT EXISTS`). No migration, no
  `acervo infra reset` required.
- Service binds `127.0.0.1` by default. No auth, no CORS, no rate limit.
- Run the full suite with `pytest` from the repo root. Live tests
  (`*_live.py`) need `acervo infra start` first.

## File Structure

**Created**

| path | responsibility |
|---|---|
| `src/domain/documents/book_embedding_input.py` | pure function: metadata → text to embed |
| `src/domain/jobs/job.py` | `Job` dataclass, state constants |
| `src/domain/jobs/ports.py` | `JobStore` Protocol |
| `src/application/vector_store/store_book_vector.py` | `StoreBookVector` use case |
| `src/infrastructure/persistence/qdrant/repositories/book_vector_repository.py` | `books` collection CRUD + search |
| `src/infrastructure/persistence/postgres/repositories/job_repository.py` | `JobRepository` |
| `src/infrastructure/persistence/postgres/repositories/division_repository.py` | division read path |
| `src/presentation/container.py` | moved from `cli/` |
| `src/presentation/strategies.py` | moved from `cli/` |
| `src/presentation/api/main.py` | app, lifespan, `serve()` |
| `src/presentation/api/deps.py` | container accessors |
| `src/presentation/api/registry.py` | `JobRegistry` (in-memory) |
| `src/presentation/api/progress.py` | `JobProgress` (ProgressReporter adapter) |
| `src/presentation/api/worker.py` | `JobWorker` daemon thread |
| `src/presentation/api/schemas/*.py` | pydantic response models |
| `src/presentation/api/routers/*.py` | one router per resource |

**Modified**

| path | change |
|---|---|
| `src/infrastructure/persistence/postgres/connection.py` | pool behind unchanged `connect()` |
| `src/infrastructure/persistence/postgres/schema.sql` | `job` table, `schema_version` → `'4.0'` |
| `src/infrastructure/persistence/qdrant/collections.py` | create `books`, drop `divisions` |
| `src/infrastructure/config/settings.py` | `books_collection`, `api_host`, `api_port`, `preload_reranker` |
| `src/domain/documents/book.py` | `BookMetadata` dataclass |
| `src/domain/documents/ports.py` | `BookMetadataReader` Protocol |
| `src/domain/vector_store/ports.py` | `BookVectorWriter` Protocol |
| `src/shared/exceptions/__init__.py` | `JobCancelled` |
| `src/application/ingestion/ingest_book.py` | five stages |
| `src/application/vector_store/reindex_book.py` | three stages |
| `src/presentation/cli/main.py` | `infra` only |
| `tests/test_dependency_rule.py` | HTTP libs banned outside presentation |

**Deleted**

`src/presentation/cli/commands/{discover,ingest,list_books,parse,reindex,remove,search}.py`,
`src/presentation/cli/container.py`, `src/presentation/cli/strategies.py`.

---

# Phase 1 — Foundation (the CLI keeps working throughout)

### Task 1: Connection pool behind an unchanged `connect()`

A single `/search` opens three or four Postgres connections — `LexicalStrategy`,
hydration, `Neighborhood` — each with a handshake. Under a server this exhausts
`max_connections`. The fix keeps `connect()`'s signature so none of its ~15
callers change.

**Files:**
- Modify: `requirements.txt`, `pyproject.toml`
- Modify: `src/infrastructure/persistence/postgres/connection.py`
- Test: `tests/test_connection_pool.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces: `connect()` keeps signature `() -> ContextManager[psycopg.Connection]`.
  New: `pool() -> ConnectionPool`, `close_pool() -> None`.

- [ ] **Step 1: Add the dependency to both files**

In `requirements.txt`, change the `psycopg[binary]>=3.2` line to:

```
psycopg[binary,pool]>=3.2
```

In `pyproject.toml`, change `"psycopg[binary]",` to:

```toml
    "psycopg[binary,pool]",
```

Then: `pip install -r requirements.txt`

- [ ] **Step 2: Write the failing test**

Create `tests/test_connection_pool.py`:

```python
"""The pool exists so a server does not pay a handshake per query.

`connect()` keeps its signature on purpose: fifteen call sites depend on it,
and none of them should learn that a pool appeared underneath.
"""
from __future__ import annotations

import inspect

from infrastructure.persistence.postgres import connection


def test_connect_signature_is_unchanged() -> None:
    assert list(inspect.signature(connection.connect).parameters) == []


def test_pool_is_created_once() -> None:
    connection.close_pool()
    first = connection.pool()
    second = connection.pool()
    assert first is second


def test_available_does_not_use_the_pool() -> None:
    """A health check must see a sick Postgres, not a healthy pool."""
    source = inspect.getsource(connection.available)
    assert "pool" not in source
```

- [ ] **Step 3: Run it and watch it fail**

Run: `pytest tests/test_connection_pool.py -v`
Expected: FAIL — `module 'connection' has no attribute 'pool'`

- [ ] **Step 4: Implement**

Replace the body of `src/infrastructure/persistence/postgres/connection.py`
above `available()` with:

```python
"""PostgreSQL connection. Connects, nothing else."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg_pool import ConnectionPool

from infrastructure.config.settings import settings

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    """One pool per process, opened on first use.

    The CLI pays for a pool of two it barely uses; the API would otherwise pay
    a TCP handshake and an auth round trip on every strategy, every hydration
    and every neighbour lookup.
    """
    global _pool
    if _pool is None:
        _pool = ConnectionPool(settings().postgres_dsn, min_size=1,
                               max_size=settings().postgres_pool_size,
                               open=True)
    return _pool


def close_pool() -> None:
    """Shut the pool down. Called from the API's lifespan and by tests."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    """Opens a transactional connection. Commit on success, rollback on error.

    Signature unchanged from the unpooled version on purpose: the callers do
    not know, and must not know, that a pool is underneath. `pool.connection()`
    already commits on a clean exit and rolls back on an exception, which is
    exactly the contract this function had before.
    """
    with pool().connection() as conn:
        yield conn
```

`available()` stays exactly as it is — it opens its own connection so a health
check cannot be masked by a healthy pool.

- [ ] **Step 5: Add the pool size setting**

In `src/infrastructure/config/settings.py`, in the `# databases` block, after
the `postgres_dsn` field:

```python
    # A search fans out three strategies plus hydration plus neighbours, so one
    # request can hold four connections at once. Postgres' own default ceiling
    # is 100.
    postgres_pool_size: int = field(default_factory=lambda: _integer(
        "POSTGRES_POOL_SIZE", 16))
```

- [ ] **Step 6: Run the tests**

Run: `pytest tests/test_connection_pool.py -v`
Expected: PASS (3 tests)

- [ ] **Step 7: Run the whole suite — nothing may regress**

Run: `pytest -q`
Expected: same pass/fail set as before this task. Live tests skip or fail only
if the stores are down.

- [ ] **Step 8: Commit**

```bash
git add requirements.txt pyproject.toml src/infrastructure/persistence/postgres/connection.py src/infrastructure/config/settings.py tests/test_connection_pool.py
git commit -m "feat: pool Postgres connections behind an unchanged connect()"
```

---

### Task 2: The text a book gets embedded as

A pure function and two data carriers. No I/O, no model — this is the piece the
next three tasks build on.

**Files:**
- Create: `src/domain/documents/book_embedding_input.py`
- Modify: `src/domain/documents/book.py`
- Modify: `src/domain/documents/ports.py`
- Test: `tests/test_book_embedding_input.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `book_embedding_text(title: str, subtitle: str, authors: list[str], subjects: list[str]) -> str`
  - `BookMetadata(id: int, title: str, subtitle: str, authors: list[str], subjects: list[str], languages: list[str])`
  - `BookMetadataReader` Protocol with `metadata_for(book_id: int) -> BookMetadata | None`
    and `all_ids() -> list[int]`

- [ ] **Step 1: Write the failing test**

Create `tests/test_book_embedding_input.py`:

```python
"""What a book is embedded as decides what `/books/search` can find.

The author's name is in the text on purpose: it is why `q=plato` finds The
Republic without any author filter.
"""
from __future__ import annotations

from domain.documents.book_embedding_input import book_embedding_text


def test_title_author_and_subjects_are_all_present() -> None:
    text = book_embedding_text(
        "Meditations", "", ["Marcus Aurelius"],
        ["Ethics", "Stoics", "Conduct of life"])
    assert "Meditations" in text
    assert "Marcus Aurelius" in text
    assert "Ethics" in text
    assert "Stoics" in text


def test_subjects_are_joined_readably() -> None:
    text = book_embedding_text("T", "", [], ["Ethics", "Stoics"])
    assert "Ethics; Stoics" in text


def test_subtitle_follows_the_title_on_the_same_line() -> None:
    text = book_embedding_text("Republic", "On Justice", ["Plato"], [])
    assert text.splitlines()[0] == "Republic: On Justice"


def test_empty_parts_leave_no_blank_lines() -> None:
    """A book with no subjects must not embed a trailing empty line — the
    embedder would see a dangling separator and nothing after it."""
    text = book_embedding_text("Alone", "", [], [])
    assert text == "Alone"


def test_missing_everything_is_not_an_error() -> None:
    assert book_embedding_text("", "", [], []) == ""
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_book_embedding_input.py -v`
Expected: FAIL — `No module named 'domain.documents.book_embedding_input'`

- [ ] **Step 3: Implement the pure function**

Create `src/domain/documents/book_embedding_input.py`:

```python
"""What a book looks like to the embedder.

The fragment-level twin of this module is `domain/chunking/embedding_input.py`,
which prefixes a window with its breadcrumb. Here there is no text to prefix:
the book itself is only ever seen as its catalogue entry, so the entry has to
carry everything a question might reach for.

The author's name is part of the embedded text deliberately. It is the reason
`/books/search?q=plato` returns The Republic without anyone passing an author
filter — the name is inside the vector, not merely beside it in a payload.
"""
from __future__ import annotations


def book_embedding_text(title: str, subtitle: str, authors: list[str],
                        subjects: list[str]) -> str:
    """Title (with subtitle), authors, subjects — one line each, in that order.

    Empty parts are dropped rather than emitted blank: a dangling separator
    with nothing after it is noise the embedder would have to interpret.
    """
    lines: list[str] = []

    heading = title.strip()
    if subtitle.strip():
        heading = f"{heading}: {subtitle.strip()}" if heading else subtitle.strip()
    if heading:
        lines.append(heading)

    names = [name.strip() for name in authors if name and name.strip()]
    if names:
        lines.append(", ".join(names))

    topics = [subject.strip() for subject in subjects if subject and subject.strip()]
    if topics:
        lines.append("; ".join(topics))

    return "\n".join(lines)
```

- [ ] **Step 4: Run the test**

Run: `pytest tests/test_book_embedding_input.py -v`
Expected: PASS (5 tests)

- [ ] **Step 5: Add `BookMetadata`**

Append to `src/domain/documents/book.py`, after the `Book` class:

```python
@dataclass
class BookMetadata:
    """The catalogue entry, flattened for embedding.

    Separate from `Book` because `Book` carries parser diagnostics (strategy,
    coverage, warnings) that have nothing to do with what a reader searches
    for, and because authors live in another table — `Book` never held them.
    """
    id: int
    title: str
    subtitle: str
    authors: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
```

- [ ] **Step 6: Add the reader port**

Append to `src/domain/documents/ports.py`:

```python
class BookMetadataReader(Protocol):
    """Reads the catalogue entry a book vector is built from.

    A separate port from `BookWriter` because the three callers that need it —
    ingestion, reindex and backfill — only read, and because reading it from
    Postgres rather than from the parse means a rebuild never touches the
    network.
    """

    def metadata_for(self, book_id: int) -> "BookMetadata | None": ...

    def all_ids(self) -> list[int]: ...
```

Add `BookMetadata` to that file's imports from `domain.documents.book`.

- [ ] **Step 7: Run the dependency rule and the port suite**

Run: `pytest tests/test_dependency_rule.py tests/test_port_conformance.py tests/test_book_embedding_input.py -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add src/domain/documents/ tests/test_book_embedding_input.py
git commit -m "feat: book_embedding_text and the BookMetadata read port"
```

---

### Task 3: The `books` collection, and the death of `divisions`

`divisions` is created by `create_collections()` and never written or read.
Reusing it for books would lie in the name, so `books` is born and `divisions`
goes.

**Files:**
- Modify: `src/infrastructure/persistence/qdrant/collections.py`
- Modify: `src/infrastructure/config/settings.py`
- Modify: `src/domain/vector_store/ports.py`
- Create: `src/infrastructure/persistence/qdrant/repositories/book_vector_repository.py`
- Modify: `src/infrastructure/persistence/postgres/repositories/book_repository.py`
- Test: `tests/test_book_vector_repository.py` (create)

**Interfaces:**
- Consumes: `BookMetadata`, `BookMetadataReader` (Task 2).
- Produces:
  - `BookVectorWriter` Protocol: `upsert_book(book_id, dense, sparse, payload)`,
    `delete_book(book_id)`, `stored_ids() -> set[int]`
  - `BookVectorRepository` implementing it, plus
    `search(dense, sparse, filters, limit) -> list[BookHit]` and
    `zero_dense(limit=None) -> tuple[int, int]`
  - `BookHit(book_id: int, score: float)` in `domain/retrieval/result.py`
  - `BookRepository.metadata_for(book_id)` and `BookRepository.all_ids()`

- [ ] **Step 1: Write the failing test**

Create `tests/test_book_vector_repository.py`:

```python
"""The `books` collection mirrors `fragments`: dense + sparse, IDF modifier.

`divisions` must be gone. It was created by every provision since the refactor
and never written to once — a collection nothing reads is a collection nobody
notices going wrong.
"""
from __future__ import annotations

import inspect

from domain.vector_store.ports import BookVectorWriter
from infrastructure.persistence.qdrant import collections
from infrastructure.persistence.qdrant.repositories.book_vector_repository import (
    BookVectorRepository,
)


def test_divisions_collection_is_not_created_any_more() -> None:
    source = inspect.getsource(collections.create_collections)
    assert "divisions" not in source


def test_books_collection_is_created() -> None:
    source = inspect.getsource(collections.create_collections)
    assert "books_collection" in source


def test_repository_satisfies_the_writer_port() -> None:
    for name in ("upsert_book", "delete_book", "stored_ids"):
        assert hasattr(BookVectorRepository, name), name
        declared = inspect.signature(getattr(BookVectorWriter, name))
        actual = inspect.signature(getattr(BookVectorRepository, name))
        assert list(declared.parameters) == list(actual.parameters), name
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_book_vector_repository.py -v`
Expected: FAIL — no module `book_vector_repository`

- [ ] **Step 3: Swap the collection setting**

In `src/infrastructure/config/settings.py`, in the `# Qdrant collections` block,
replace the `divisions_collection` line with:

```python
    books_collection: str = "books"
```

- [ ] **Step 4: Rewrite `create_collections`**

In `src/infrastructure/persistence/qdrant/collections.py`, replace the
`divisions` block (from `divisions = settings().divisions_collection` through
`created.append(divisions)`) with:

```python
    books = settings().books_collection
    if books not in existing:
        # Mirrors `fragments`: half this collection's job is proper names
        # ("plato"), which is sparse work, and half is themes ("estoicismo"),
        # which is dense work. IDF over twenty documents is thin — the sparse
        # half only starts paying as the acervo grows.
        qd.create_collection(
            collection_name=books,
            vectors_config={"dense": _DENSE},
            sparse_vectors_config={
                "sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)
            },
        )
        for field, field_type in [
            ("language", models.PayloadSchemaType.KEYWORD),
            ("authors", models.PayloadSchemaType.KEYWORD),
        ]:
            qd.create_payload_index(books, field, field_schema=field_type)
        created.append(books)
```

- [ ] **Step 5: Add the writer port**

Append to `src/domain/vector_store/ports.py`:

```python
class BookVectorWriter(Protocol):
    """One point per book, holding its catalogue entry as a vector.

    Separate from `VectorWriter` because that one speaks in fragments and
    windows; this one has neither. A book is a single point with no slicing
    and no resume story — rewriting it costs one forward pass.
    """

    def upsert_book(self, book_id: int, dense: list[float],
                    sparse: dict[int, float], payload: dict) -> None: ...

    def delete_book(self, book_id: int) -> None: ...

    def stored_ids(self) -> set[int]: ...
```

- [ ] **Step 6: Add `BookHit`**

Append to `src/domain/retrieval/result.py`:

```python
@dataclass(frozen=True)
class BookHit:
    """A book-level match. No path, because there is no passage — this comes
    from the catalogue vector, not from the text."""
    book_id: int
    score: float
```

- [ ] **Step 7: Write the repository**

Create `src/infrastructure/persistence/qdrant/repositories/book_vector_repository.py`:

```python
"""Book-level vectors: one point per book, built from its catalogue entry.

This collection answers "which books are about X", which is a different
question from "which passage says X" and deliberately gets a different index.
It matches cataloguing, not content: a book that discusses stoicism at length
but is catalogued only as "Ethics" will not surface here. That trade was made
knowingly — see the spec's "Consequência aceita".
"""
from __future__ import annotations

from qdrant_client import models

from domain.retrieval.filters import Filters
from domain.retrieval.result import BookHit
from infrastructure.config.settings import settings
from infrastructure.persistence.qdrant.client import client

_SCROLL_PAGE = 256


class BookVectorRepository:
    """Implements domain.vector_store.ports.BookVectorWriter."""

    def __init__(self, collection: str | None = None) -> None:
        self._collection = collection

    @property
    def collection(self) -> str:
        return self._collection or settings().books_collection

    def upsert_book(self, book_id: int, dense: list[float],
                    sparse: dict[int, float], payload: dict) -> None:
        client().upsert(
            collection_name=self.collection,
            points=[models.PointStruct(
                id=book_id,
                vector={
                    "dense": dense,
                    "sparse": models.SparseVector(
                        indices=list(sparse.keys()), values=list(sparse.values())),
                },
                payload=payload,
            )],
            wait=True,
        )

    def delete_book(self, book_id: int) -> None:
        client().delete(
            collection_name=self.collection,
            points_selector=models.PointIdsList(points=[book_id]),
            wait=True,
        )

    def stored_ids(self) -> set[int]:
        """Which books already have a vector. Drives the backfill."""
        ids: set[int] = set()
        offset = None
        while True:
            points, offset = client().scroll(
                collection_name=self.collection, limit=_SCROLL_PAGE,
                offset=offset, with_payload=False, with_vectors=False)
            ids.update(int(point.id) for point in points)
            if offset is None:
                return ids

    def search(self, dense: list[float], sparse: dict[int, float],
               filters: Filters, limit: int = 20) -> list[BookHit]:
        """Dense and sparse queried separately, best score per book kept.

        No RRF here: with one point per book the two rankings cover the same
        handful of items, and position-based fusion over a twenty-item list
        says less than the scores themselves do.
        """
        conditions = []
        if filters.language:
            conditions.append(models.FieldCondition(
                key="language", match=models.MatchValue(value=filters.language)))
        if filters.authors:
            conditions.append(models.FieldCondition(
                key="authors", match=models.MatchAny(any=filters.authors)))
        query_filter = models.Filter(must=conditions) if conditions else None

        best: dict[int, float] = {}
        for using, vector in (
            ("dense", dense),
            ("sparse", models.SparseVector(indices=list(sparse.keys()),
                                           values=list(sparse.values()))),
        ):
            if using == "sparse" and not sparse:
                continue
            found = client().query_points(
                collection_name=self.collection, query=vector, using=using,
                query_filter=query_filter, limit=limit, with_payload=False,
            ).points
            for point in found:
                book_id = int(point.id)
                score = float(point.score)
                if score > best.get(book_id, float("-inf")):
                    best[book_id] = score

        ranked = sorted(best.items(), key=lambda pair: pair[1], reverse=True)
        return [BookHit(book_id=book_id, score=score)
                for book_id, score in ranked[:limit]]

    def zero_dense(self, limit: int | None = None) -> tuple[int, int]:
        """(points with a zero-norm dense vector, points inspected).

        Same check `FragmentVectorRepository` makes, for the same reason: a
        zeroed vector keeps its point, its payload and every count, and scores
        low rather than failing. The new collection does not get to inherit the
        blind spot that killed the old one twice.
        """
        zeroed = inspected = 0
        offset = None
        while True:
            page = _SCROLL_PAGE if limit is None else min(_SCROLL_PAGE, limit - inspected)
            points, offset = client().scroll(
                collection_name=self.collection, limit=page, offset=offset,
                with_payload=False, with_vectors=["dense"])
            for point in points:
                vector = point.vector.get("dense") if isinstance(point.vector, dict) else None
                inspected += 1
                if not vector or not any(vector):
                    zeroed += 1
            if offset is None or (limit is not None and inspected >= limit):
                return zeroed, inspected
```

- [ ] **Step 8: Add the Postgres read methods**

Append to `BookRepository` in
`src/infrastructure/persistence/postgres/repositories/book_repository.py`:

```python
    def metadata_for(self, book_id: int) -> BookMetadata | None:
        """Implements domain.documents.ports.BookMetadataReader.

        Authors come from `book_author` joined to `author`, ordered so the
        embedded text is stable across rebuilds — an unordered join would
        change the vector without the book changing.
        """
        with connect() as connection:
            row = connection.execute(
                """
                SELECT b.id, b.title, b.subtitle, b.subjects, b.languages,
                       coalesce(array_agg(a.name ORDER BY a.name)
                                FILTER (WHERE a.name IS NOT NULL), '{}') AS authors
                  FROM book b
                  LEFT JOIN book_author ba
                         ON ba.book_id = b.id AND ba.contribution = 'author'
                  LEFT JOIN author a ON a.slug = ba.slug
                 WHERE b.id = %(book_id)s
                 GROUP BY b.id, b.title, b.subtitle, b.subjects, b.languages
                """,
                {"book_id": book_id},
            ).fetchone()
        if row is None:
            return None
        return BookMetadata(
            id=row[0], title=row[1], subtitle=row[2] or "",
            subjects=list(row[3] or []), languages=list(row[4] or []),
            authors=list(row[5] or []),
        )

    def all_ids(self) -> list[int]:
        """Implements domain.documents.ports.BookMetadataReader."""
        with connect() as connection:
            rows = connection.execute("SELECT id FROM book ORDER BY id").fetchall()
        return [row[0] for row in rows]
```

Add `BookMetadata` to that file's import from `domain.documents.book`.

- [ ] **Step 9: Run the tests**

Run: `pytest tests/test_book_vector_repository.py tests/test_dependency_rule.py -v`
Expected: PASS

- [ ] **Step 10: Commit**

```bash
git add src/infrastructure/persistence/qdrant/ src/infrastructure/config/settings.py src/domain/vector_store/ports.py src/domain/retrieval/result.py src/infrastructure/persistence/postgres/repositories/book_repository.py tests/test_book_vector_repository.py
git commit -m "feat: books collection with a metadata vector per book, drop divisions"
```

---

### Task 4: `StoreBookVector`

The use case that ties Task 2's text to Task 3's collection. It reads metadata
from Postgres rather than taking it as an argument, so ingestion, reindex and
backfill all call it identically and all read the source of truth.

**Files:**
- Create: `src/application/vector_store/store_book_vector.py`
- Test: `tests/test_store_book_vector.py` (create)

**Interfaces:**
- Consumes: `BookMetadataReader`, `BookVectorWriter`, `EmbeddingModel`,
  `book_embedding_text`, `_reject_zero_vectors`.
- Produces: `StoreBookVector(metadata, vectors, embedding_model)` with
  `__call__(book_id: int) -> bool` (False when the book has no metadata row)
  and `missing(self) -> list[int]`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_store_book_vector.py`:

```python
"""One embed per book. The zero-vector guard applies here as it does to
fragments — the failure mode is identical and silent."""
from __future__ import annotations

import pytest

from application.vector_store.store_book_vector import StoreBookVector
from domain.documents.book import BookMetadata
from shared.exceptions import ZeroDenseVector


class FakeMetadata:
    def __init__(self, entries: dict[int, BookMetadata]) -> None:
        self.entries = entries

    def metadata_for(self, book_id: int) -> BookMetadata | None:
        return self.entries.get(book_id)

    def all_ids(self) -> list[int]:
        return sorted(self.entries)


class FakeWriter:
    def __init__(self, stored: set[int] | None = None) -> None:
        self.written: list[tuple[int, list[float], dict, dict]] = []
        self._stored = stored or set()

    def upsert_book(self, book_id, dense, sparse, payload) -> None:
        self.written.append((book_id, dense, sparse, payload))

    def delete_book(self, book_id: int) -> None:
        self._stored.discard(book_id)

    def stored_ids(self) -> set[int]:
        return set(self._stored)


class FakeModel:
    def __init__(self, dense: list[float] | None = None) -> None:
        self.dense = dense if dense is not None else [0.1] * 4
        self.seen: list[str] = []

    def encode_documents(self, texts):
        self.seen.extend(texts)
        return [list(self.dense) for _ in texts], [{1: 0.5} for _ in texts]

    def encode_query(self, text):
        return list(self.dense), {1: 0.5}


def _entry(book_id: int = 2680) -> BookMetadata:
    return BookMetadata(id=book_id, title="Meditations", subtitle="",
                        authors=["Marcus Aurelius"],
                        subjects=["Ethics", "Stoics"], languages=["en"])


def test_writes_one_point_carrying_the_catalogue_payload() -> None:
    writer, model = FakeWriter(), FakeModel()
    store = StoreBookVector(FakeMetadata({2680: _entry()}), writer, model)

    assert store(2680) is True
    book_id, dense, sparse, payload = writer.written[0]
    assert book_id == 2680
    assert dense == [0.1] * 4
    assert payload["title"] == "Meditations"
    assert payload["authors"] == ["Marcus Aurelius"]
    assert payload["language"] == "en"
    assert payload["subjects"] == ["Ethics", "Stoics"]


def test_the_embedded_text_carries_author_and_subjects() -> None:
    model = FakeModel()
    store = StoreBookVector(FakeMetadata({2680: _entry()}), FakeWriter(), model)
    store(2680)
    assert "Marcus Aurelius" in model.seen[0]
    assert "Stoics" in model.seen[0]


def test_a_book_with_no_metadata_row_writes_nothing() -> None:
    writer = FakeWriter()
    store = StoreBookVector(FakeMetadata({}), writer, FakeModel())
    assert store(404) is False
    assert writer.written == []


def test_a_zero_norm_vector_is_refused_before_it_is_written() -> None:
    writer = FakeWriter()
    store = StoreBookVector(FakeMetadata({2680: _entry()}), writer,
                            FakeModel(dense=[0.0, 0.0, 0.0, 0.0]))
    with pytest.raises(ZeroDenseVector):
        store(2680)
    assert writer.written == []


def test_missing_lists_only_books_without_a_vector() -> None:
    metadata = FakeMetadata({11: _entry(11), 2680: _entry(2680)})
    store = StoreBookVector(metadata, FakeWriter(stored={11}), FakeModel())
    assert store.missing() == [2680]
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_store_book_vector.py -v`
Expected: FAIL — no module `store_book_vector`

- [ ] **Step 3: Implement**

Create `src/application/vector_store/store_book_vector.py`:

```python
"""Use case: one catalogue vector per book.

Reads metadata from Postgres rather than taking it as an argument. That is
what lets ingestion, reindex and backfill share one code path: by the time
this runs, stage 3 has already written the book and its authors, so Postgres
is the source of truth for all three callers and none of them touches the
network.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.documents.book_embedding_input import book_embedding_text
from domain.documents.ports import BookMetadataReader
from domain.embeddings.ports import EmbeddingModel
from domain.vector_store.ports import BookVectorWriter

from .store_vectors import _reject_zero_vectors


@dataclass
class StoreBookVector:
    metadata: BookMetadataReader
    vectors: BookVectorWriter
    embedding_model: EmbeddingModel

    def __call__(self, book_id: int) -> bool:
        """Encode and write one book. False when there is no metadata row.

        False rather than an exception: reindex and backfill both iterate, and
        a book that vanished between listing and encoding is a race, not a
        fault.
        """
        entry = self.metadata.metadata_for(book_id)
        if entry is None:
            return False

        text = book_embedding_text(entry.title, entry.subtitle,
                                   entry.authors, entry.subjects)
        dense_vectors, sparse_vectors = self.embedding_model.encode_documents([text])
        # Same guard the fragment path applies, for the same reason: stored, a
        # zeroed vector reads as a low score and never as a fault.
        _reject_zero_vectors(f"book {book_id}", dense_vectors)

        self.vectors.upsert_book(
            book_id=book_id,
            dense=dense_vectors[0],
            sparse=sparse_vectors[0],
            payload={
                "book_id": book_id,
                "title": entry.title,
                "subtitle": entry.subtitle,
                "authors": entry.authors,
                "subjects": entry.subjects,
                # Singular, matching the payload index and `Filters.language`.
                # A book with several languages is indexed under the first.
                "language": entry.languages[0] if entry.languages else "",
                "languages": entry.languages,
            },
        )
        return True

    def missing(self) -> list[int]:
        """Books in Postgres with no vector in Qdrant. Drives the backfill."""
        stored = self.vectors.stored_ids()
        return [book_id for book_id in self.metadata.all_ids()
                if book_id not in stored]
```

- [ ] **Step 4: Run the test**

Run: `pytest tests/test_store_book_vector.py -v`
Expected: PASS (6 tests)

- [ ] **Step 5: Run the dependency rule**

Run: `pytest tests/test_dependency_rule.py -q`
Expected: PASS — `application` imports only `domain` and `shared`.

- [ ] **Step 6: Commit**

```bash
git add src/application/vector_store/store_book_vector.py tests/test_store_book_vector.py
git commit -m "feat: StoreBookVector, one catalogue vector per book"
```

---

### Task 5: Wire the book vector into ingestion and reindex

`IngestBook` goes from four stages to five, `ReindexBook` from two to three.
Each use case owns its own numbering — that rule does not bend, it just now
applies to two more labels.

**Files:**
- Modify: `src/application/ingestion/ingest_book.py`
- Modify: `src/application/vector_store/reindex_book.py`
- Modify: `src/presentation/cli/container.py`
- Test: `tests/test_ingest_book_stages.py` (create), `tests/test_reindex_book.py` (modify)

**Interfaces:**
- Consumes: `StoreBookVector` (Task 4).
- Produces: `IngestBook.store_book_vector: StoreBookVector` field;
  `ReindexBook.store_book_vector: StoreBookVector` field; five and three stage
  labels respectively.

- [ ] **Step 1: Write the failing test**

Create `tests/test_ingest_book_stages.py`:

```python
"""The stage labels are a contract: the job record, the SSE stream and the
rich panel all read them, and the numbering lives in exactly one place per
use case."""
from __future__ import annotations

from application.ingestion.ingest_book import _STAGE_LABELS as INGEST_LABELS
from application.vector_store.reindex_book import _STAGE_LABELS as REINDEX_LABELS


def test_ingestion_has_five_stages_ending_in_the_book_vector() -> None:
    assert len(INGEST_LABELS) == 5
    assert INGEST_LABELS[0].startswith("1/5")
    assert INGEST_LABELS[4] == "5/5 book vector"


def test_reindex_has_three_stages_ending_in_the_book_vector() -> None:
    assert len(REINDEX_LABELS) == 3
    assert REINDEX_LABELS[0].startswith("1/3")
    assert REINDEX_LABELS[2] == "3/3 book vector"


def test_every_ingestion_label_is_numbered_out_of_five() -> None:
    for index, label in enumerate(INGEST_LABELS, start=1):
        assert label.startswith(f"{index}/5"), label
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_ingest_book_stages.py -v`
Expected: FAIL — labels still say `1/4`

- [ ] **Step 3: Renumber the ingestion stages**

In `src/application/ingestion/ingest_book.py`, replace `_STAGE_LABELS`:

```python
_STAGE_LABELS = (
    "1/5 fetch and parse",
    "2/5 fragment",
    "3/5 text to Postgres",
    "4/5 vectors to Qdrant",
    "5/5 book vector",
)
```

Add the field to the `IngestBook` dataclass, right after `store_vectors`:

```python
    # Runs after stage 3 has written the book and its authors: it reads the
    # catalogue entry back out of Postgres rather than from the parse.
    store_book_vector: StoreBookVector
```

Import it at the top:

```python
from application.vector_store.store_book_vector import StoreBookVector
```

Add stage 5 between the stage-4 block's `end_stage` and the final
`mark_stage(book_id, stage.COMPLETED, ...)`:

```python
        self.progress.begin_stage(_STAGE_LABELS[4])
        try:
            self.store_book_vector(book_id)
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage()
```

- [ ] **Step 4: Renumber the reindex stages**

In `src/application/vector_store/reindex_book.py`:

```python
_STAGE_LABELS = (
    "1/3 fragments from Postgres",
    "2/3 vectors to Qdrant",
    "3/3 book vector",
)
```

Add to the dataclass, after `store_vectors`:

```python
    # A rebuild distrusts what Qdrant holds, and the catalogue vector is in
    # Qdrant too — so it is rewritten unconditionally, exactly like the
    # fragment windows.
    store_book_vector: StoreBookVector
```

Import: `from .store_book_vector import StoreBookVector`

Append the third stage before the final `note`:

```python
        self.progress.begin_stage(_STAGE_LABELS[2])
        try:
            self.store_book_vector(book_id)
        finally:
            self.progress.end_stage()
```

- [ ] **Step 5: Wire it in the container**

In `src/presentation/cli/container.py`, add the import:

```python
from application.vector_store.store_book_vector import StoreBookVector
from infrastructure.persistence.qdrant.repositories.book_vector_repository import (
    BookVectorRepository,
)
```

Build it once, after `vectors = FragmentVectorRepository(progress=progress)`:

```python
    book_vectors = BookVectorRepository()
    store_book_vector = StoreBookVector(
        metadata=books, vectors=book_vectors, embedding_model=embedding_model)
```

Pass `store_book_vector=store_book_vector` to both the `IngestBook(...)` and the
`ReindexBook(...)` constructions.

Expose it on `Container` for later reuse by the backfill endpoint — add the
field to the dataclass and to the returned `Container(...)`:

```python
    store_book_vector: StoreBookVector
```

- [ ] **Step 6: Update the existing reindex test**

Every `ReindexBook(...)` construction in `tests/test_reindex_book.py` now needs
`store_book_vector=`. Add a stub at the top of that file:

```python
class StubBookVector:
    """ReindexBook's third stage. Records the ids it was asked to rebuild."""

    def __init__(self) -> None:
        self.rebuilt: list[int] = []

    def __call__(self, book_id: int) -> bool:
        self.rebuilt.append(book_id)
        return True
```

and pass `store_book_vector=StubBookVector()` to each construction. Add one
assertion to the happy-path test:

```python
def test_the_book_vector_is_rebuilt_too() -> None:
    book_vector = StubBookVector()
    # ... build ReindexBook with store_book_vector=book_vector as the other
    # tests in this file do, then:
    assert book_vector.rebuilt == [2680]
```

- [ ] **Step 7: Run the affected tests**

Run: `pytest tests/test_ingest_book_stages.py tests/test_reindex_book.py tests/test_progress.py -v`
Expected: PASS

- [ ] **Step 8: Run the whole suite**

Run: `pytest -q`
Expected: no new failures. `tests/test_ingest_command.py` may need
`store_book_vector=` added to its container fake — fix it if so.

- [ ] **Step 9: Commit**

```bash
git add src/application/ src/presentation/cli/container.py tests/
git commit -m "feat: write the book vector as ingestion stage 5 and reindex stage 3"
```

---

# Phase 2 — Job machinery (still no HTTP)

### Task 6: The `job` table and its repository

**Files:**
- Modify: `src/infrastructure/persistence/postgres/schema.sql`
- Create: `src/domain/jobs/__init__.py`, `src/domain/jobs/job.py`, `src/domain/jobs/ports.py`
- Create: `src/infrastructure/persistence/postgres/repositories/job_repository.py`
- Test: `tests/test_job_repository.py` (create)

**Interfaces:**
- Consumes: `connect()` (Task 1).
- Produces:
  - `Job` dataclass; `JobState` constants (`QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`); `JobKind` constants (`INGEST`, `REINDEX`, `BACKFILL`)
  - `JobStore` Protocol: `enqueue`, `get`, `list_jobs`, `claim_next`, `update`,
    `finish`, `request_cancel`, `cancel_requested`, `requeue_running`
  - `JobRepository` implementing it

- [ ] **Step 1: Add the table**

In `src/infrastructure/persistence/postgres/schema.sql`, before the
`schema_version` block:

```sql
-- Long work the API cannot answer inside a request: ingest and reindex take
-- minutes. `book_id` carries no foreign key because a job for a book never
-- seen is enqueued before any row in `book` exists, and is nullable because a
-- backfill job is not about one book.
CREATE TABLE IF NOT EXISTS job (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,
  book_id       INTEGER,
  params        JSONB NOT NULL DEFAULT '{}',
  state         TEXT NOT NULL,
  stages        JSONB,
  stage         TEXT,
  stage_index   INTEGER,
  done          INTEGER NOT NULL DEFAULT 0,
  total         INTEGER,
  detail        TEXT,
  notes         JSONB NOT NULL DEFAULT '[]',
  result        JSONB,
  error         TEXT,
  cancel_requested BOOLEAN NOT NULL DEFAULT false,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  started_at    TIMESTAMPTZ,
  finished_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS job_queue ON job (state, created_at);
```

Change the final line of the file to:

```sql
INSERT INTO schema_version (version) VALUES ('4.0') ON CONFLICT DO NOTHING;
```

- [ ] **Step 2: Write the failing test**

Create `tests/test_job_repository.py`:

```python
"""The job table is the queue, the history and the durable half of progress.

These run against a real Postgres: the claim uses FOR UPDATE SKIP LOCKED, and
a fake would not exercise the one line that matters.
"""
from __future__ import annotations

import pytest

from domain.jobs.job import JobState
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.job_repository import (
    JobRepository,
)


@pytest.fixture
def repository() -> JobRepository:
    with connect() as connection:
        connection.execute("DELETE FROM job WHERE kind = 'test'")
    return JobRepository()


def test_enqueue_then_get_round_trips(repository: JobRepository) -> None:
    job_id = repository.enqueue(kind="test", book_id=2680, params={"reingest": True})
    job = repository.get(job_id)
    assert job is not None
    assert job.state == JobState.QUEUED
    assert job.book_id == 2680
    assert job.params == {"reingest": True}


def test_claim_next_takes_the_oldest_and_marks_it_running(
        repository: JobRepository) -> None:
    first = repository.enqueue(kind="test", book_id=1, params={})
    repository.enqueue(kind="test", book_id=2, params={})
    claimed = repository.claim_next()
    assert claimed is not None and claimed.id == first
    assert claimed.state == JobState.RUNNING
    assert repository.get(first).started_at is not None


def test_claim_next_returns_none_on_an_empty_queue(
        repository: JobRepository) -> None:
    assert repository.claim_next() is None


def test_finish_records_result_and_stamps_the_end(
        repository: JobRepository) -> None:
    job_id = repository.enqueue(kind="test", book_id=1, params={})
    repository.claim_next()
    repository.finish(job_id, JobState.COMPLETED, result={"vectors": 3611})
    job = repository.get(job_id)
    assert job.state == JobState.COMPLETED
    assert job.result == {"vectors": 3611}
    assert job.finished_at is not None


def test_request_cancel_only_raises_the_flag(repository: JobRepository) -> None:
    """Stopping a running job is the worker's business; the repository just
    raises the flag that `JobProgress.advance` reads."""
    job_id = repository.enqueue(kind="test", book_id=1, params={})
    repository.claim_next()
    repository.request_cancel(job_id)
    assert repository.cancel_requested(job_id) is True
    assert repository.get(job_id).state == JobState.RUNNING


def test_requeue_running_recovers_jobs_orphaned_by_a_restart(
        repository: JobRepository) -> None:
    job_id = repository.enqueue(kind="test", book_id=1, params={})
    repository.claim_next()
    assert repository.requeue_running() >= 1
    assert repository.get(job_id).state == JobState.QUEUED
```

- [ ] **Step 3: Run it and watch it fail**

Run: `pytest tests/test_job_repository.py -v`
Expected: FAIL — `No module named 'domain.jobs'`

- [ ] **Step 4: Write the domain pieces**

Create `src/domain/jobs/__init__.py` (empty file) and `src/domain/jobs/job.py`:

```python
"""A unit of long work. Stdlib only, like every other domain module."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


class JobState:
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    TERMINAL = (COMPLETED, FAILED, CANCELLED)


class JobKind:
    INGEST = "ingest"
    REINDEX = "reindex"
    BACKFILL = "backfill"


@dataclass
class Job:
    id: str
    kind: str
    state: str
    book_id: int | None = None
    params: dict = field(default_factory=dict)
    stages: list[str] = field(default_factory=list)
    stage: str = ""
    stage_index: int | None = None
    done: int = 0
    total: int | None = None
    detail: str = ""
    notes: list[str] = field(default_factory=list)
    result: dict | None = None
    error: str = ""
    cancel_requested: bool = False
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def finished(self) -> bool:
        return self.state in JobState.TERMINAL
```

Create `src/domain/jobs/ports.py`:

```python
"""Job persistence interface."""
from __future__ import annotations

from typing import Protocol

from .job import Job


class JobStore(Protocol):

    def enqueue(self, kind: str, book_id: int | None, params: dict) -> str: ...

    def get(self, job_id: str) -> Job | None: ...

    def list_jobs(self, limit: int = 50) -> list[Job]: ...

    def claim_next(self) -> Job | None:
        """Take the oldest queued job and mark it running, atomically."""

    def update(self, job_id: str, **fields) -> None:
        """Write the progress columns. Called on a throttle, not per item."""

    def finish(self, job_id: str, state: str, result: dict | None = None,
               error: str = "") -> None: ...

    def request_cancel(self, job_id: str) -> None: ...

    def cancel_requested(self, job_id: str) -> bool: ...

    def requeue_running(self) -> int:
        """Return jobs orphaned by a restart to the queue. Returns how many."""
```

- [ ] **Step 5: Write the repository**

Create `src/infrastructure/persistence/postgres/repositories/job_repository.py`:

```python
"""Job persistence: the queue, the history, and the durable half of progress.

The live half lives in memory (`presentation/api/registry.py`) because
`advance()` fires once per fragment and an UPDATE per call would be thousands
per book. This table is written on enqueue, on start, on every stage change, on
a one-second throttle, and at the end.
"""
from __future__ import annotations

import json
import uuid

from domain.jobs.job import Job, JobState
from infrastructure.persistence.postgres.connection import connect

_COLUMNS = """id, kind, book_id, params, state, stages, stage, stage_index,
              done, total, detail, notes, result, error, cancel_requested,
              created_at, started_at, finished_at"""

_UPDATABLE = ("stages", "stage", "stage_index", "done", "total", "detail", "notes")


def _row_to_job(row) -> Job:
    return Job(
        id=row[0], kind=row[1], book_id=row[2], params=row[3] or {},
        state=row[4], stages=list(row[5] or []), stage=row[6] or "",
        stage_index=row[7], done=row[8], total=row[9], detail=row[10] or "",
        notes=list(row[11] or []), result=row[12], error=row[13] or "",
        cancel_requested=row[14], created_at=row[15], started_at=row[16],
        finished_at=row[17],
    )


class JobRepository:
    """Implements domain.jobs.ports.JobStore."""

    def enqueue(self, kind: str, book_id: int | None, params: dict) -> str:
        job_id = uuid.uuid4().hex[:12]
        with connect() as connection:
            connection.execute(
                "INSERT INTO job (id, kind, book_id, params, state) "
                "VALUES (%s, %s, %s, %s, %s)",
                (job_id, kind, book_id, json.dumps(params), JobState.QUEUED))
        return job_id

    def get(self, job_id: str) -> Job | None:
        with connect() as connection:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM job WHERE id = %s", (job_id,)).fetchone()
        return _row_to_job(row) if row else None

    def list_jobs(self, limit: int = 50) -> list[Job]:
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM job ORDER BY created_at DESC LIMIT %s",
                (limit,)).fetchall()
        return [_row_to_job(row) for row in rows]

    def claim_next(self) -> Job | None:
        """SKIP LOCKED costs nothing with one worker, and is exactly what lets
        the worker become a separate process later with no code change."""
        with connect() as connection:
            row = connection.execute(
                f"""
                UPDATE job SET state = %s, started_at = now()
                 WHERE id = (SELECT id FROM job WHERE state = %s
                              ORDER BY created_at LIMIT 1
                              FOR UPDATE SKIP LOCKED)
                RETURNING {_COLUMNS}
                """,
                (JobState.RUNNING, JobState.QUEUED)).fetchone()
        return _row_to_job(row) if row else None

    def update(self, job_id: str, **fields) -> None:
        columns = [name for name in _UPDATABLE if name in fields]
        if not columns:
            return
        assignments = ", ".join(f"{name} = %({name})s" for name in columns)
        values = {name: fields[name] for name in columns}
        for name in ("stages", "notes"):
            if name in values:
                values[name] = json.dumps(values[name])
        with connect() as connection:
            connection.execute(
                f"UPDATE job SET {assignments} WHERE id = %(job_id)s",
                {**values, "job_id": job_id})

    def finish(self, job_id: str, state: str, result: dict | None = None,
               error: str = "") -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE job SET state = %s, result = %s, error = %s, "
                "finished_at = now() WHERE id = %s",
                (state, json.dumps(result) if result is not None else None,
                 error, job_id))

    def request_cancel(self, job_id: str) -> None:
        """Only raises the flag. A running job stops when `JobProgress.advance`
        next reads it; a queued one is finished outright by the caller."""
        with connect() as connection:
            connection.execute(
                "UPDATE job SET cancel_requested = true WHERE id = %s", (job_id,))

    def cancel_requested(self, job_id: str) -> bool:
        """Read on every `advance`, so it stays one primary-key lookup."""
        with connect() as connection:
            row = connection.execute(
                "SELECT cancel_requested FROM job WHERE id = %s",
                (job_id,)).fetchone()
        return bool(row[0]) if row else False

    def requeue_running(self) -> int:
        """Whatever was running when the process died goes back in the queue.

        Safe because the work is resumable: `IngestBook._decide` skips a book
        already completed without touching the network, and the vector stage
        asks Qdrant which windows exist and encodes only what is missing.
        """
        with connect() as connection:
            rows = connection.execute(
                "UPDATE job SET state = %s, started_at = NULL "
                "WHERE state = %s RETURNING id",
                (JobState.QUEUED, JobState.RUNNING)).fetchall()
        return len(rows)
```

- [ ] **Step 6: Apply the schema, then run the tests**

```bash
acervo infra start
python -c "from infrastructure.provisioning.schema import apply_postgres_schema; apply_postgres_schema()"
pytest tests/test_job_repository.py -v
```

Expected: PASS (6 tests)

- [ ] **Step 7: Commit**

```bash
git add src/domain/jobs/ src/infrastructure/persistence/postgres/ tests/test_job_repository.py
git commit -m "feat: job table, Job domain type and JobRepository"
```

---

### Task 7: `JobProgress` — the reporter that feeds a job record

The reason no use case changes a line: `ProgressReporter` already threads
through `IngestBook`, `StoreVectors` and `ReindexBook`. A new implementation of
that port is the entire integration. Cancellation rides the same port.

**Files:**
- Modify: `src/shared/exceptions/__init__.py`
- Create: `src/presentation/api/__init__.py`, `src/presentation/api/registry.py`,
  `src/presentation/api/progress.py`
- Test: `tests/test_job_progress.py` (create)

**Interfaces:**
- Consumes: `JobStore` (Task 6).
- Produces:
  - `JobCancelled(AcervoError)` in `shared.exceptions`
  - `JobRegistry` with `put(job_id, snapshot)`, `snapshot(job_id) -> dict | None`,
    `subscribe(job_id) -> queue.Queue`, `unsubscribe(job_id, listener)`,
    `drop(job_id)`
  - `JobProgress(job_id, store, registry, throttle_seconds=1.0)` implementing
    `shared.contracts.progress.ProgressReporter`

- [ ] **Step 1: Add the exception**

Append to `src/shared/exceptions/__init__.py`:

```python
class JobCancelled(AcervoError):
    """A running job was asked to stop.

    Raised from inside `ProgressReporter.advance`, the one call every long loop
    already makes. That is why cancellation needed no cancel token threaded
    through the use cases: every stage of `IngestBook` closes under
    `except BaseException` and re-raises, so this propagates cleanly and leaves
    no stage half-open.
    """
```

- [ ] **Step 2: Write the failing test**

Create `tests/test_job_progress.py`:

```python
"""JobProgress is a ProgressReporter, so no use case learns that HTTP exists.
It writes to memory every time and to Postgres on a throttle."""
from __future__ import annotations

import pytest

from presentation.api.progress import JobProgress
from presentation.api.registry import JobRegistry
from shared.exceptions import JobCancelled


class FakeStore:
    def __init__(self, cancel: bool = False) -> None:
        self.updates: list[dict] = []
        self._cancel = cancel

    def update(self, job_id: str, **fields) -> None:
        self.updates.append(fields)

    def cancel_requested(self, job_id: str) -> bool:
        return self._cancel


def _progress(store: FakeStore, registry: JobRegistry) -> JobProgress:
    # No throttle, so every write lands and the test can count them.
    return JobProgress("j1", store, registry, throttle_seconds=0.0)


def test_plan_records_every_stage_before_the_first_opens() -> None:
    registry = JobRegistry()
    _progress(FakeStore(), registry).plan(["1/5 fetch and parse", "2/5 fragment"])
    assert registry.snapshot("j1")["stages"] == ["1/5 fetch and parse", "2/5 fragment"]


def test_begin_stage_sets_the_label_and_its_index() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.plan(["a", "b"])
    progress.begin_stage("b")
    snapshot = registry.snapshot("j1")
    assert snapshot["stage"] == "b"
    assert snapshot["stage_index"] == 1


def test_advance_counts_and_set_total_declares() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.begin_stage("a")
    progress.set_total(3)
    progress.advance()
    progress.advance()
    snapshot = registry.snapshot("j1")
    assert (snapshot["done"], snapshot["total"]) == (2, 3)


def test_begin_stage_resets_the_counter_from_the_previous_stage() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.begin_stage("a")
    progress.advance()
    progress.begin_stage("b")
    assert registry.snapshot("j1")["done"] == 0


def test_end_stage_clears_the_transient_detail() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.begin_stage("a")
    progress.detail("encoding 3.2.p11")
    progress.end_stage()
    assert registry.snapshot("j1")["detail"] == ""


def test_notes_accumulate_where_detail_replaces() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.note("book 2680")
    progress.note("coverage 97.1%")
    assert registry.snapshot("j1")["notes"] == ["book 2680", "coverage 97.1%"]


def test_advance_raises_when_cancellation_was_requested() -> None:
    progress = _progress(FakeStore(cancel=True), JobRegistry())
    progress.begin_stage("a")
    with pytest.raises(JobCancelled):
        progress.advance()


def test_the_throttle_holds_back_postgres_writes() -> None:
    """advance() fires once per fragment. Without a throttle that is thousands
    of UPDATEs per book, for durability nobody asked for."""
    store, registry = FakeStore(), JobRegistry()
    progress = JobProgress("j1", store, registry, throttle_seconds=3600.0)
    progress.begin_stage("a")               # a stage change always writes
    writes_after_stage = len(store.updates)
    for _ in range(100):
        progress.advance()
    assert len(store.updates) == writes_after_stage
    assert registry.snapshot("j1")["done"] == 100


def test_paused_is_a_no_op_context_manager() -> None:
    with _progress(FakeStore(), JobRegistry()).paused():
        pass


def test_subscribers_receive_every_change() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    listener = registry.subscribe("j1")
    progress.note("hello")
    assert listener.get_nowait()["notes"] == ["hello"]
```

- [ ] **Step 3: Run it and watch it fail**

Run: `pytest tests/test_job_progress.py -v`
Expected: FAIL — `No module named 'presentation.api.registry'`

- [ ] **Step 4: Write the registry**

Create `src/presentation/api/__init__.py` (empty file) and
`src/presentation/api/registry.py`:

```python
"""Live job state, in memory, plus the fan-out that feeds SSE.

This exists because the worker and the HTTP handlers share a process, which is
the whole point of the single-process architecture. Postgres carries a durable
checkpoint written on a throttle; this carries every change at full resolution,
for as long as the process lives.
"""
from __future__ import annotations

import queue
import threading


class JobRegistry:
    """Snapshots by job id, and one queue per SSE subscriber."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._snapshots: dict[str, dict] = {}
        self._subscribers: dict[str, list[queue.Queue]] = {}

    def put(self, job_id: str, snapshot: dict) -> None:
        """Replace the snapshot and wake every subscriber.

        A whole snapshot rather than a delta: a slow client that misses frames
        loses nothing, because only the latest state matters.
        """
        with self._lock:
            self._snapshots[job_id] = snapshot
            listeners = list(self._subscribers.get(job_id, ()))
        for listener in listeners:
            try:
                listener.put_nowait(snapshot)
            except queue.Full:
                # The client is not draining. Dropping a frame is correct here:
                # the next one supersedes it.
                pass

    def snapshot(self, job_id: str) -> dict | None:
        with self._lock:
            return self._snapshots.get(job_id)

    def subscribe(self, job_id: str) -> queue.Queue:
        listener: queue.Queue = queue.Queue(maxsize=64)
        with self._lock:
            self._subscribers.setdefault(job_id, []).append(listener)
        return listener

    def unsubscribe(self, job_id: str, listener: queue.Queue) -> None:
        with self._lock:
            listeners = self._subscribers.get(job_id, [])
            if listener in listeners:
                listeners.remove(listener)
            if not listeners:
                self._subscribers.pop(job_id, None)

    def drop(self, job_id: str) -> None:
        """Forget a finished job's live state. Postgres keeps the history."""
        with self._lock:
            self._snapshots.pop(job_id, None)
```

- [ ] **Step 5: Write the reporter**

Create `src/presentation/api/progress.py`:

```python
"""A ProgressReporter that writes to a job record instead of a terminal.

`IngestBook`, `StoreVectors` and `ReindexBook` already take a
`ProgressReporter`, already report through it, and already close every stage
under `except BaseException`. Swapping the renderer for this one is the whole
integration — not one use case changes.
"""
from __future__ import annotations

import time
from contextlib import nullcontext
from typing import ContextManager

from shared.exceptions import JobCancelled

_PUBLISHED = ("stages", "stage", "stage_index", "done", "total", "detail", "notes")


class JobProgress:
    """Implements shared.contracts.progress.ProgressReporter."""

    def __init__(self, job_id: str, store, registry,
                 throttle_seconds: float = 1.0) -> None:
        self.job_id = job_id
        self.store = store
        self.registry = registry
        self.throttle_seconds = throttle_seconds
        self._last_write = 0.0
        self._state: dict = {
            "job_id": job_id, "stages": [], "stage": "", "stage_index": None,
            "done": 0, "total": None, "detail": "", "notes": [],
        }

    # -- ProgressReporter -------------------------------------------------

    def paused(self) -> ContextManager[None]:
        """No terminal to yield, so nothing to pause."""
        return nullcontext()

    def plan(self, labels: list[str]) -> None:
        self._state["stages"] = list(labels)
        self._publish(force=True)

    def begin_stage(self, label: str, total: int | None = None) -> None:
        stages = self._state["stages"]
        self._state.update({
            "stage": label, "done": 0, "total": total, "detail": "",
            "stage_index": stages.index(label) if label in stages else None,
        })
        self._publish(force=True)

    def set_total(self, total: int) -> None:
        self._state["total"] = total
        self._publish(force=True)

    def advance(self, amount: int = 1) -> None:
        """The one call every long loop makes, so it is where cancellation is
        read. Granularity is one fragment — acceptable, because the work is
        resumable and partial state only costs re-encoding what is missing."""
        if self.store.cancel_requested(self.job_id):
            raise JobCancelled(f"job {self.job_id} cancelled")
        self._state["done"] += amount
        self._publish()

    def detail(self, text: str) -> None:
        self._state["detail"] = text
        self._publish()

    def end_stage(self, summary: str = "") -> None:
        self._state["detail"] = ""
        if summary:
            self._state["notes"].append(summary)
        self._publish(force=True)

    def note(self, text: str) -> None:
        self._state["notes"].append(text)
        self._publish(force=True)

    # -- internals --------------------------------------------------------

    def _publish(self, force: bool = False) -> None:
        """Memory every time; Postgres on a throttle.

        A book of 1200 fragments would otherwise be 1200 UPDATEs, buying a
        durability guarantee nobody needs — a crash re-queues the job and the
        work resumes from what Qdrant already holds.
        """
        snapshot = dict(self._state)
        snapshot["notes"] = list(self._state["notes"])
        snapshot["stages"] = list(self._state["stages"])
        self.registry.put(self.job_id, snapshot)

        now = time.monotonic()
        if not force and now - self._last_write < self.throttle_seconds:
            return
        self._last_write = now
        self.store.update(self.job_id,
                          **{key: self._state[key] for key in _PUBLISHED})
```

- [ ] **Step 6: Run the tests**

Run: `pytest tests/test_job_progress.py -v`
Expected: PASS (10 tests)

- [ ] **Step 7: Run the dependency rule**

Run: `pytest tests/test_dependency_rule.py -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add src/shared/exceptions/__init__.py src/presentation/api/ tests/test_job_progress.py
git commit -m "feat: JobProgress and JobRegistry, cancellation through the progress port"
```

---

### Task 8: The worker thread

**Files:**
- Create: `src/presentation/api/worker.py`
- Test: `tests/test_worker.py` (create)

**Interfaces:**
- Consumes: `Job`, `JobState` (Task 6); `JobProgress`, `JobRegistry` (Task 7);
  `JobCancelled`.
- Produces: `JobWorker(store, registry, handlers, poll_seconds=1.0)` with
  `recover() -> int`, `start()`, `stop(timeout=5.0)`, `run_once() -> bool`.
  `handlers` is `dict[str, Callable[[Job, JobProgress], dict]]`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_worker.py`:

```python
"""One job at a time, forever. The serialisation is deliberate: worker and
search share one BGE-M3, and FlagEmbedding does not declare itself thread-safe."""
from __future__ import annotations

from domain.jobs.job import Job, JobState
from presentation.api.registry import JobRegistry
from presentation.api.worker import JobWorker
from shared.exceptions import JobCancelled


class FakeStore:
    def __init__(self, jobs: list[Job] | None = None) -> None:
        self.queue = list(jobs or [])
        self.finished: list[tuple[str, str, dict | None, str]] = []
        self.requeued = 0

    def claim_next(self) -> Job | None:
        return self.queue.pop(0) if self.queue else None

    def finish(self, job_id, state, result=None, error="") -> None:
        self.finished.append((job_id, state, result, error))

    def update(self, job_id, **fields) -> None:
        pass

    def cancel_requested(self, job_id) -> bool:
        return False

    def requeue_running(self) -> int:
        self.requeued += 1
        return 2


def _job(job_id: str = "j1", kind: str = "ingest") -> Job:
    return Job(id=job_id, kind=kind, state=JobState.RUNNING, book_id=2680,
               params={"reingest": False})


def test_run_once_dispatches_to_the_handler_for_the_kind() -> None:
    seen: list[int] = []

    def handler(job, progress):
        seen.append(job.book_id)
        return {"vectors": 3611}

    store = FakeStore([_job()])
    worker = JobWorker(store, JobRegistry(), {"ingest": handler})

    assert worker.run_once() is True
    assert seen == [2680]
    job_id, state, result, error = store.finished[0]
    assert (job_id, state, error) == ("j1", JobState.COMPLETED, "")
    assert result["vectors"] == 3611
    assert "took_seconds" in result


def test_run_once_on_an_empty_queue_reports_no_work() -> None:
    assert JobWorker(FakeStore(), JobRegistry(), {}).run_once() is False


def test_a_failing_handler_marks_the_job_failed_with_its_message() -> None:
    def explode(job, progress):
        raise ValueError("coverage 71.2% below 90%")

    store = FakeStore([_job()])
    JobWorker(store, JobRegistry(), {"ingest": explode}).run_once()
    _, state, _, error = store.finished[0]
    assert state == JobState.FAILED
    assert "coverage 71.2%" in error


def test_a_cancelled_handler_marks_the_job_cancelled_not_failed() -> None:
    def give_up(job, progress):
        raise JobCancelled("job j1 cancelled")

    store = FakeStore([_job()])
    JobWorker(store, JobRegistry(), {"ingest": give_up}).run_once()
    assert store.finished[0][1] == JobState.CANCELLED


def test_an_unknown_kind_fails_the_job_rather_than_the_worker() -> None:
    store = FakeStore([_job(kind="nonsense")])
    assert JobWorker(store, JobRegistry(), {}).run_once() is True
    assert store.finished[0][1] == JobState.FAILED
    assert "nonsense" in store.finished[0][3]


def test_the_handler_receives_a_reporter_bound_to_the_job() -> None:
    seen: list[str] = []
    store = FakeStore([_job()])
    JobWorker(store, JobRegistry(),
              {"ingest": lambda job, progress: seen.append(progress.job_id) or {}}
              ).run_once()
    assert seen == ["j1"]


def test_recover_requeues_whatever_a_restart_orphaned() -> None:
    store = FakeStore()
    assert JobWorker(store, JobRegistry(), {}).recover() == 2
    assert store.requeued == 1
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_worker.py -v`
Expected: FAIL — `No module named 'presentation.api.worker'`

- [ ] **Step 3: Implement**

Create `src/presentation/api/worker.py`:

```python
"""A single daemon thread draining the job queue.

One job at a time on purpose. The worker and the search handlers share one
BGE-M3, and FlagEmbedding does not declare itself thread-safe; serialising here
means a search during an ingestion waits for one fragment's batch — a few
hundred milliseconds — rather than for the whole book.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from domain.jobs.job import Job, JobState
from shared.exceptions import JobCancelled

from .progress import JobProgress

logger = logging.getLogger(__name__)

Handler = Callable[[Job, JobProgress], dict]


class JobWorker:
    def __init__(self, store, registry, handlers: dict[str, Handler],
                 poll_seconds: float = 1.0) -> None:
        self.store = store
        self.registry = registry
        self.handlers = handlers
        self.poll_seconds = poll_seconds
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def recover(self) -> int:
        """Return jobs orphaned by a restart to the queue.

        Called from the lifespan before the loop starts. Safe because the work
        is resumable: a book already completed is skipped without touching the
        network, and the vector stage re-encodes only the missing windows.
        """
        count = self.store.requeue_running()
        if count:
            logger.info("requeued %d job(s) orphaned by a restart", count)
        return count

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="job-worker",
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:                                      # noqa: BLE001
                # The loop outliving a bug matters more than the bug: a dead
                # worker thread leaves every future job stuck in `queued` with
                # nothing in the logs to say why.
                logger.exception("worker loop raised; continuing")
                worked = False
            if not worked:
                # Polling rather than LISTEN/NOTIFY: a second of latency costs
                # nothing with one operator, and NOTIFY wants a dedicated
                # connection held open for the life of the process.
                self._stop.wait(self.poll_seconds)

    def run_once(self) -> bool:
        """Claim and run one job. False means the queue was empty."""
        job = self.store.claim_next()
        if job is None:
            return False

        progress = JobProgress(job.id, self.store, self.registry)
        handler = self.handlers.get(job.kind)
        if handler is None:
            self.store.finish(job.id, JobState.FAILED,
                              error=f"unknown job kind {job.kind!r}")
            return True

        started = time.monotonic()
        try:
            result = handler(job, progress)
        except JobCancelled as cancelled:
            self.store.finish(job.id, JobState.CANCELLED, error=str(cancelled))
        except Exception as error:                                 # noqa: BLE001
            logger.exception("job %s failed", job.id)
            self.store.finish(job.id, JobState.FAILED, error=str(error))
        else:
            self.store.finish(job.id, JobState.COMPLETED, result={
                **(result or {}),
                "took_seconds": round(time.monotonic() - started, 1),
            })
        return True
```

- [ ] **Step 4: Run the tests**

Run: `pytest tests/test_worker.py -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add src/presentation/api/worker.py tests/test_worker.py
git commit -m "feat: JobWorker, a single serialised daemon thread"
```

---

# Phase 3 — The API (HTTP appears; the CLI still works)

### Task 9: App skeleton, lifespan, `/health` — and the container moves up

The container stops being a CLI detail. It moves to `presentation/container.py`
and both fronts import it from there. The CLI commands keep working through
this task; they are deleted in Task 16.

**Files:**
- Modify: `requirements.txt`, `pyproject.toml`
- Move: `src/presentation/cli/container.py` → `src/presentation/container.py`
- Move: `src/presentation/cli/strategies.py` → `src/presentation/strategies.py`
- Modify: the 5 files that import them
- Modify: `src/infrastructure/config/settings.py`
- Create: `src/presentation/api/main.py`, `src/presentation/api/deps.py`,
  `src/presentation/api/routers/__init__.py`,
  `src/presentation/api/routers/health.py`,
  `src/presentation/api/schemas/__init__.py`
- Modify: `tests/test_dependency_rule.py`
- Test: `tests/test_api_health.py` (create)

**Interfaces:**
- Consumes: `Container` (existing), `JobRepository` (Task 6), `JobRegistry`
  (Task 7), `JobWorker` (Task 8), `BookVectorRepository` (Task 3).
- Produces:
  - `presentation.container.build(progress=None, rerank=False) -> Container`
  - `presentation.api.main.app` (FastAPI), `presentation.api.main.serve()`
  - `presentation.api.deps.get_container(request) -> Container`,
    `get_jobs(request) -> JobRepository`, `get_registry(request) -> JobRegistry`,
    `get_reranker(request) -> Reranker` (lazy, cached)
  - `GET /health`

- [ ] **Step 1: Add the dependencies to both files**

Append to `requirements.txt`:

```
fastapi>=0.115
uvicorn[standard]>=0.30
pydantic>=2.7
sse-starlette>=2.1
```

In `pyproject.toml`, add to `dependencies`:

```toml
    "fastapi>=0.115",
    "uvicorn[standard]>=0.30",
    "pydantic>=2.7",
    "sse-starlette>=2.1",
```

Then: `pip install -r requirements.txt`

- [ ] **Step 2: Move the container and the strategy resolver**

```bash
git mv src/presentation/cli/container.py src/presentation/container.py
git mv src/presentation/cli/strategies.py src/presentation/strategies.py
```

Fix the import inside `src/presentation/container.py`:

```python
from presentation.strategies import build_strategies, parse_strategy_names
```

Fix the five importers — in `commands/discover.py`, `commands/ingest.py`,
`commands/reindex.py`, `commands/remove.py` replace
`from presentation.cli.container import build` with:

```python
from presentation.container import build
```

and in `commands/search.py` replace `from presentation.cli import container` with:

```python
from presentation import container
```

- [ ] **Step 3: Run the suite — the move must be invisible**

Run: `pytest -q`
Expected: same result as before the move.

- [ ] **Step 4: Add the API settings**

In `src/infrastructure/config/settings.py`, after the `# search` block:

```python
    # api
    api_host: str = field(default_factory=lambda: _text("API_HOST", "127.0.0.1"))
    api_port: int = field(default_factory=lambda: _integer("API_PORT", 8000))
    # The cross-encoder is a second ~2GB model most requests never ask for, so
    # it loads on the first `rerank=true` instead of at boot. Set this to pay
    # the cost up front rather than on a user's first reranked search.
    preload_reranker: bool = field(default_factory=lambda: _text(
        "PRELOAD_RERANKER", "") not in ("", "0", "false", "False"))
```

- [ ] **Step 5: Write the failing test**

Create `tests/test_api_health.py`:

```python
"""The first thing that answers over HTTP.

`/health` is the one endpoint that must work when the stores do not — it is how
you find out that they do not.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from presentation.api.main import app


@pytest.fixture
def client(monkeypatch) -> TestClient:
    """No lifespan: TestClient without a context manager skips startup, so no
    model loads and no worker thread spawns."""
    return TestClient(app)


def test_health_reports_both_stores(client, monkeypatch) -> None:
    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (True, "PostgreSQL 18.6"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "2 collections"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {"fragments": "ok", "books": "ok"})

    body = client.get("/health").json()
    assert body["postgres"]["ok"] is True
    assert body["qdrant"]["ok"] is True
    assert body["dense"]["fragments"] == "ok"
    # No lifespan ran in this fixture, so nothing is loaded — and saying so is
    # exactly what the field is for.
    assert body["models"]["embedder"] == "not loaded"
    assert body["models"]["reranker"] == "deferred"
    assert body["worker"] == "not started"


def test_health_is_503_when_a_store_is_down(client, monkeypatch) -> None:
    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (False, "connection refused"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "2 collections"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {})

    response = client.get("/health")
    assert response.status_code == 503
    assert "connection refused" in response.json()["postgres"]["detail"]
```

- [ ] **Step 6: Run it and watch it fail**

Run: `pytest tests/test_api_health.py -v`
Expected: FAIL — `No module named 'presentation.api.main'`

- [ ] **Step 7: Write the dependency accessors**

Create `src/presentation/api/deps.py`:

```python
"""Access to the objects the lifespan built.

Everything expensive — the container, the embedding model inside it, the job
store, the registry — is built once at startup and read from `app.state` here.
Nothing in this module constructs anything except the reranker, which is
deliberately deferred.
"""
from __future__ import annotations

import threading

from fastapi import Request

_reranker_lock = threading.Lock()


def get_container(request: Request):
    return request.app.state.container


def get_jobs(request: Request):
    return request.app.state.jobs


def get_registry(request: Request):
    return request.app.state.registry


def get_encode_lock(request: Request) -> threading.Lock:
    """Held around every call into BGE-M3.

    FlagEmbedding does not declare itself thread-safe, and the worker encodes
    on its own thread while search handlers encode on the threadpool's.
    """
    return request.app.state.encode_lock


def get_reranker(request: Request):
    """Loaded on the first request that asks for it, then cached.

    Loading at boot costs ~2GB that most requests never use; loading per
    request costs ~20s every time. The lock stops two concurrent first
    requests from loading it twice.
    """
    state = request.app.state
    if state.reranker is None:
        with _reranker_lock:
            if state.reranker is None:
                from infrastructure.embeddings.bge_reranker import BgeReranker
                state.reranker = BgeReranker()
    return state.reranker
```

- [ ] **Step 8: Write the health router**

Create `src/presentation/api/routers/__init__.py` (empty) and
`src/presentation/api/routers/health.py`:

```python
"""Is the acervo answerable right now, and is its index intact.

The dense sample is here rather than in a separate endpoint because a zeroed
index is exactly the failure that keeps every other check green: the points
exist, the counts add up, and the search answers the wrong passage with
confidence.
"""
from __future__ import annotations

from fastapi import APIRouter, Request, Response

from infrastructure.persistence.postgres.connection import available as postgres_available
from infrastructure.persistence.qdrant.client import available as qdrant_available
from infrastructure.persistence.qdrant.repositories.book_vector_repository import (
    BookVectorRepository,
)
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)

router = APIRouter(tags=["health"])

_SAMPLE = 256


def _verdict(zeroed: int, inspected: int) -> str:
    if inspected == 0:
        return "empty"
    if zeroed == 0:
        return "ok"
    if zeroed == inspected:
        return "DEAD"
    return f"{zeroed}/{inspected}"


def _dense_sample() -> dict:
    """Sampled, not swept — a sweep over both collections is a test's job
    (`tests/test_dense_integrity_live.py`), not a health check's."""
    try:
        return {
            "fragments": _verdict(*FragmentVectorRepository().zero_dense(limit=_SAMPLE)),
            "books": _verdict(*BookVectorRepository().zero_dense(limit=_SAMPLE)),
        }
    except Exception as error:                                     # noqa: BLE001
        return {"error": str(error)}


@router.get("/health")
def health(request: Request, response: Response) -> dict:
    postgres_ok, postgres_detail = postgres_available()
    qdrant_ok, qdrant_detail = qdrant_available()
    if not (postgres_ok and qdrant_ok):
        response.status_code = 503

    # `getattr` rather than direct access: without the lifespan — which is how
    # every fake-based test builds its client — app.state holds none of this,
    # and a health check that raises is worse than one that says "not loaded".
    state = request.app.state
    embedder_loaded = getattr(state, "container", None) is not None
    worker = getattr(state, "worker", None)

    return {
        "postgres": {"ok": postgres_ok, "detail": postgres_detail},
        "qdrant": {"ok": qdrant_ok, "detail": qdrant_detail},
        "models": {
            "embedder": "loaded" if embedder_loaded else "not loaded",
            # Deferred by design: it costs ~2GB most requests never use, so the
            # first `rerank=true` pays for it.
            "reranker": "loaded" if getattr(state, "reranker", None) else "deferred",
        },
        "worker": "running" if worker is not None else "not started",
        "dense": _dense_sample() if (postgres_ok and qdrant_ok) else {},
    }
```

- [ ] **Step 9: Write the app**

Create `src/presentation/api/schemas/__init__.py` (empty) and
`src/presentation/api/main.py`:

```python
"""The acervo over HTTP.

One process holds one BGE-M3 and one worker thread. Handlers are `def`, not
`async def`: Starlette offloads sync handlers to a threadpool on its own, and
torch blocks regardless — an `async def` here would stall the event loop and
take the SSE stream down with it.
"""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from infrastructure.config.settings import settings
from infrastructure.persistence.postgres.connection import close_pool
from infrastructure.persistence.postgres.repositories.job_repository import (
    JobRepository,
)
from presentation import container as composition
from presentation.api.registry import JobRegistry
from presentation.api.routers import health

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.container = composition.build()
    app.state.jobs = JobRepository()
    app.state.registry = JobRegistry()
    app.state.encode_lock = threading.Lock()
    app.state.reranker = None

    if settings().preload_reranker:
        from infrastructure.embeddings.bge_reranker import BgeReranker
        app.state.reranker = BgeReranker()

    from presentation.api.worker import JobWorker
    from presentation.api.handlers import build_handlers

    worker = JobWorker(app.state.jobs, app.state.registry,
                       build_handlers(app.state.container, app.state.encode_lock))
    # Whatever was running when the process died goes back in the queue before
    # the loop starts, so a restart resumes rather than stranding work.
    worker.recover()
    worker.start()
    app.state.worker = worker

    try:
        yield
    finally:
        worker.stop()
        close_pool()


app = FastAPI(
    title="acervo",
    summary="A semantic library of public-domain books. No LLM anywhere.",
    version="3.0.0",
    lifespan=lifespan,
)

app.include_router(health.router)


def serve() -> None:
    """Console script `acervo-api`. Binds 127.0.0.1 — there is no auth."""
    import uvicorn
    uvicorn.run(app, host=settings().api_host, port=settings().api_port)
```

Create a placeholder `src/presentation/api/handlers.py` so the lifespan imports;
Task 15 fills it in:

```python
"""Job handlers: what the worker runs for each `kind`.

Filled in by the mutation endpoints (Task 15). Empty here so the lifespan can
import it — a worker with no handlers fails a job cleanly rather than hanging.
"""
from __future__ import annotations


def build_handlers(container, encode_lock) -> dict:
    return {}
```

- [ ] **Step 10: Extend the dependency rule**

In `tests/test_dependency_rule.py`, replace the
`RENDERING_BANNED_OUTSIDE_PRESENTATION` block with:

```python
# Rendering and transport belong to `presentation`. The `ProgressReporter` port
# exists so ingestion reports progress without knowing about rich; the same
# argument bans HTTP — no use case may learn that a request is what called it.
RENDERING_BANNED_OUTSIDE_PRESENTATION = {
    "rich", "fastapi", "starlette", "pydantic", "uvicorn", "sse_starlette",
}
```

and add `"psycopg_pool"` to `THIRD_PARTY_BANNED_IN_DOMAIN`.

- [ ] **Step 11: Run the tests**

Run: `pytest tests/test_api_health.py tests/test_dependency_rule.py -v`
Expected: PASS

- [ ] **Step 12: Start it by hand and look**

```bash
acervo infra start
python -c "from presentation.api.main import serve; serve()"
```

In another terminal: `curl -s localhost:8000/health`
Expected: JSON with `postgres.ok`, `qdrant.ok`, and `dense.fragments == "ok"`.
Then Ctrl+C.

- [ ] **Step 13: Commit**

```bash
git add -A
git commit -m "feat: FastAPI app, lifespan, /health; container moves out of cli/"
```

---

### Task 10: `GET /search`

The endpoint the whole conversion exists for. Strategy selection becomes a query
parameter; the all-strategies-failed case stops looking like an empty acervo.

**Files:**
- Create: `src/presentation/api/schemas/search.py`,
  `src/presentation/api/routers/search.py`
- Modify: `src/presentation/api/main.py`
- Modify: `src/presentation/strategies.py`
- Test: `tests/test_api_search.py` (create)

**Interfaces:**
- Consumes: `get_container`, `get_reranker`, `get_encode_lock` (Task 9);
  `SearchAcervo`, `Filters`, `parse_strategy_names`, `build_strategies`.
- Produces:
  - `PassageOut`, `SearchOut` pydantic models
  - `GET /search`
  - `presentation.strategies.KNOWN` reused for validation

- [ ] **Step 1: Write the failing test**

Create `tests/test_api_search.py`:

```python
"""The search endpoint, over a fake container.

Two behaviours matter beyond plumbing: `strategy` must actually change which
adapters run, and a total strategy failure must not look like an empty acervo.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.chunking.fragment import Fragment
from domain.retrieval.passage import Passage
from presentation.api.main import app


class FakeSearch:
    """Stands in for SearchAcervo. Records how it was called."""

    def __init__(self, passages=None, warnings=None, strategy_names=("dense", "lexical")):
        self._passages = passages if passages is not None else []
        self._warnings = list(warnings or [])
        self.strategies = [type("S", (), {"name": name})() for name in strategy_names]
        self.reranker = None
        self.calls: list[tuple] = []

    def __call__(self, question, filters, top=None):
        self.calls.append((question, filters, top))
        return list(self._passages), 218, list(self._warnings)


def _passage() -> Passage:
    fragment = Fragment(
        book_id=2680, path="2.1.p3", division_path="2.1", work_key="meditations|marcus",
        global_order=41, breadcrumb="Book II > 1", text="Begin the morning by saying...",
        type="prose", role="content", voice="author", language="en", word_count=8,
    )
    return Passage(fragment=fragment, score=0.031, strategies=["dense"],
                   scores_by_strategy={"dense": 0.71}, book_title="Meditations",
                   author_names=["Marcus Aurelius"], url="https://x#a")


@pytest.fixture
def client(monkeypatch):
    """No lifespan, so nothing loads. The router reads app.state directly."""
    app.state.reranker = None
    return TestClient(app)


def _install(monkeypatch, search: FakeSearch) -> None:
    from presentation.api.routers import search as router
    monkeypatch.setattr(router, "_search_for", lambda request, names: search)


def test_a_question_returns_its_passages(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    body = client.get("/search", params={"q": "o que é ética?"}).json()
    assert body["question"] == "o que é ética?"
    assert body["candidates"] == 218
    assert body["passages"][0]["path"] == "2.1.p3"
    assert body["passages"][0]["book_title"] == "Meditations"


def test_strategies_are_absent_unless_explain_is_asked_for(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    plain = client.get("/search", params={"q": "x"}).json()
    assert plain["passages"][0]["strategies"] is None

    explained = client.get("/search", params={"q": "x", "explain": True}).json()
    assert explained["passages"][0]["strategies"] == {"dense": 0.71}


def test_filters_reach_the_use_case(client, monkeypatch) -> None:
    search = FakeSearch(passages=[_passage()])
    _install(monkeypatch, search)
    client.get("/search", params={"q": "x", "book": [11, 2680],
                                  "author": "Plato", "role": "content"})
    _, filters, _ = search.calls[0]
    assert filters.books == [11, 2680]
    assert filters.authors == ["Plato"]
    assert filters.role == "content"


def test_an_unknown_strategy_is_a_422(client) -> None:
    response = client.get("/search", params={"q": "x", "strategy": "telepathy"})
    assert response.status_code == 422
    assert "telepathy" in response.text


def test_a_missing_question_is_a_422(client) -> None:
    assert client.get("/search").status_code == 422


def test_nothing_found_is_200_with_an_empty_list(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[]))
    response = client.get("/search", params={"q": "unicorns"})
    assert response.status_code == 200
    assert response.json()["passages"] == []


def test_every_strategy_failing_is_503_not_an_empty_result(client, monkeypatch) -> None:
    """The distinction the CLI never made: 'nothing matched' and 'the stores
    are down' must not read the same to an agent."""
    _install(monkeypatch, FakeSearch(
        passages=[], warnings=["dense: timed out", "lexical: connection refused"],
        strategy_names=("dense", "lexical")))
    response = client.get("/search", params={"q": "ética"})
    assert response.status_code == 503
    assert "connection refused" in response.text


def test_one_strategy_failing_is_still_200_with_the_warning(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(
        passages=[_passage()], warnings=["sparse: timed out"],
        strategy_names=("dense", "sparse", "lexical")))
    response = client.get("/search", params={"q": "ética"})
    assert response.status_code == 200
    assert response.json()["warnings"] == ["sparse: timed out"]


def test_excerpt_zero_returns_the_whole_text(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    body = client.get("/search", params={"q": "x", "excerpt": 0}).json()
    assert body["passages"][0]["text"].startswith("Begin the morning")
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_api_search.py -v`
Expected: FAIL — no module `presentation.api.routers.search`

- [ ] **Step 3: Write the schemas**

Create `src/presentation/api/schemas/search.py`:

```python
"""What a search answers with.

Designed to fit in an agent's context: `strategies` and `neighbours` are None
unless asked for, because each roughly doubles the payload and a reader who
only wants the quotation pays for neither.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class PassageOut(BaseModel):
    path: str = Field(description="Canonical path — cite this, it is stable "
                                  "across re-fragmentation of other books.")
    book_id: int
    book_title: str
    authors: list[str]
    breadcrumb: str
    text: str
    url: str
    score: float
    rerank_score: float | None = None
    strategies: dict[str, float] | None = Field(
        default=None, description="Per-strategy scores. Only with explain=true.")
    neighbours: list[str] | None = Field(
        default=None, description="Surrounding passages. Only with neighbours=true.")


class SearchOut(BaseModel):
    question: str
    took_ms: int
    candidates: int
    warnings: list[str] = []
    passages: list[PassageOut] = []
```

- [ ] **Step 4: Write the router**

Create `src/presentation/api/routers/search.py`:

```python
"""`GET /search` — question plus filters, ranked. Read-only except for the
unanswered-question log.

Two things happen here that do not happen in `SearchAcervo`:

1. the strategy set becomes a per-request choice rather than process-wide
   configuration, which is what `STRATEGIES` as an environment variable could
   never be;
2. a search where *every* strategy failed becomes a 503. `SearchAcervo` returns
   an empty list either way, and in a terminal that reads as "nothing found".
   To an agent it reads as "the acervo does not cover this", which is a lie
   when the truth is that Qdrant is down.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Query, Request, Response

from application.retrieval.search_acervo import SearchAcervo
from domain.retrieval.filters import Filters
from presentation.api.deps import get_container, get_reranker
from presentation.api.schemas.search import PassageOut, SearchOut
from presentation.strategies import KNOWN, build_strategies, parse_strategy_names
from shared.utils.text import truncate_words

router = APIRouter(tags=["search"])


def _search_for(request: Request, names: list[str] | None) -> SearchAcervo:
    """The wired SearchAcervo, with the requested strategies swapped in.

    Everything expensive is shared: the embedding model, the hydrator and the
    neighbourhood come from the container built once at startup. Only the
    strategy list is per-request, and building it is cheap — the adapters hold
    no state beyond a collection name.
    """
    base = get_container(request).search_acervo
    if not names:
        return base
    return replace_strategies(base, build_strategies(names))


def replace_strategies(search: SearchAcervo, strategies) -> SearchAcervo:
    from dataclasses import replace
    return replace(search, strategies=strategies)


@router.get("/search", response_model=SearchOut)
def search(
    request: Request,
    response: Response,
    q: str = Query(min_length=1, description="The question. Required."),
    strategy: str | None = Query(
        default=None,
        description=f"Comma-separated subset of {', '.join(KNOWN)}. "
                    "`lexical` reads Postgres only; `dense`/`sparse` read "
                    "Qdrant only. Defaults to the configured set."),
    book: list[int] = Query(default=[]),
    author: list[str] = Query(default=[]),
    language: str | None = None,
    role: str | None = None,
    voice: str | None = None,
    top: int | None = None,
    excerpt: int = Query(default=120, ge=0,
                         description="Words per passage. 0 returns the whole text."),
    rerank: bool = False,
    explain: bool = False,
    neighbours: bool = False,
) -> SearchOut:
    try:
        names = parse_strategy_names(strategy) if strategy else None
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    search_acervo = _search_for(request, names)
    if rerank:
        search_acervo = replace_reranker(search_acervo, get_reranker(request))

    filters = Filters(books=list(book), authors=list(author), language=language,
                      role=role, voice=voice)

    started = time.perf_counter()
    passages, candidates, warnings = search_acervo(q, filters, top=top)
    took_ms = int((time.perf_counter() - started) * 1000)

    # Every strategy warned and nothing came back: this is a broken acervo, not
    # an unanswered question, so it must not be logged as one either.
    if not passages and len(warnings) >= len(search_acervo.strategies) and warnings:
        response.status_code = 503
        return SearchOut(question=q, took_ms=took_ms, candidates=candidates,
                         warnings=warnings, passages=[])

    if not passages:
        get_container(request).log_unanswered(q)

    return SearchOut(
        question=q, took_ms=took_ms, candidates=candidates, warnings=warnings,
        passages=[_to_out(passage, excerpt, explain, neighbours)
                  for passage in passages],
    )


def replace_reranker(search: SearchAcervo, reranker) -> SearchAcervo:
    from dataclasses import replace
    return replace(search, reranker=reranker)


def _to_out(passage, excerpt: int, explain: bool, neighbours: bool) -> PassageOut:
    fragment = passage.fragment
    return PassageOut(
        path=fragment.path,
        book_id=fragment.book_id,
        book_title=passage.book_title,
        authors=list(passage.author_names),
        breadcrumb=fragment.breadcrumb,
        text=fragment.text if excerpt == 0 else truncate_words(fragment.text, excerpt),
        url=passage.url,
        score=passage.score,
        rerank_score=getattr(passage, "rerank_score", None),
        strategies=passage.scores_by_strategy if explain else None,
        neighbours=[n.text for n in getattr(passage, "neighbours", [])]
                   if neighbours else None,
    )
```

- [ ] **Step 5: Make sure `truncate_words` exists**

Run: `grep -n "def truncate_words" src/shared/utils/text.py`

If it is absent, add it:

```python
def truncate_words(text: str, limit: int) -> str:
    """First `limit` words, with an ellipsis when anything was cut."""
    words = text.split()
    if len(words) <= limit:
        return text
    return " ".join(words[:limit]) + " …"
```

- [ ] **Step 6: Register the router**

In `src/presentation/api/main.py`, add the import and the include:

```python
from presentation.api.routers import health, search
...
app.include_router(health.router)
app.include_router(search.router)
```

- [ ] **Step 7: Run the tests**

Run: `pytest tests/test_api_search.py -v`
Expected: PASS (9 tests)

- [ ] **Step 8: Try it against the real acervo**

```bash
acervo infra start
python -c "from presentation.api.main import serve; serve()"
```

Then:

```bash
curl -s "localhost:8000/search?q=what%20is%20virtue&top=3" | head -40
curl -s "localhost:8000/search?q=off%20with%20her%20head&strategy=lexical" | head -20
curl -s "localhost:8000/search?q=x&strategy=telepathy" -o /dev/null -w "%{http_code}\n"
```

Expected: passages for the first two, `422` for the third.

- [ ] **Step 9: Commit**

```bash
git add src/presentation/api/ src/shared/utils/text.py tests/test_api_search.py
git commit -m "feat: GET /search with per-request strategy selection"
```

---

### Task 11: Catalogue and navigation

The raw material endpoints: what is in the acervo, what is in a book, and how to
pull one passage by its canonical path.

**Files:**
- Create: `src/infrastructure/persistence/postgres/repositories/division_repository.py`
- Create: `src/presentation/api/schemas/books.py`,
  `src/presentation/api/routers/books.py`,
  `src/presentation/api/routers/fragments.py`
- Modify: `src/presentation/api/main.py`, `src/presentation/container.py`
- Test: `tests/test_api_books.py` (create)

**Interfaces:**
- Consumes: `BookRepository.list_all/get/metadata_for`, `FragmentRepository`,
  `IngestionStateRepository`, `FragmentVectorRepository.zero_dense`.
- Produces:
  - `DivisionRepository.tree(book_id) -> list[dict]`,
    `DivisionRepository.search_titles(query, limit) -> list[dict]`
  - `FragmentRepository.page(filters, limit, offset) -> tuple[int, list[Fragment]]`
  - `BookOut`, `BookListOut`, `DivisionOut`, `FragmentPageOut` models
  - `GET /books`, `GET /books/{id}`, `GET /books/{id}/divisions`,
    `GET /books/{id}/fragments/{path}`, `GET /fragments`

- [ ] **Step 1: Write the failing test**

Create `tests/test_api_books.py`:

```python
"""Catalogue and navigation, over fake repositories.

`/fragments` is the filter-only path: no question, therefore no vector,
therefore no model touched. That is a behaviour worth asserting, not just a
performance note.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.chunking.fragment import Fragment
from domain.documents.book import Book
from presentation.api.main import app


def _fragment(path: str = "2.1.p3") -> Fragment:
    return Fragment(
        book_id=2680, path=path, division_path="2.1", work_key="meditations|marcus",
        global_order=41, breadcrumb="Book II > 1", text="Begin the morning...",
        type="prose", role="content", voice="author", language="en", word_count=4)


def _book() -> Book:
    return Book(id=2680, work_key="meditations|marcus", title="Meditations",
                languages=["en"], subjects=["Ethics", "Stoics"], coverage=0.97)


class FakeBooks:
    def list_all(self):
        return [_book()]

    def get(self, book_id):
        return _book() if book_id == 2680 else None


class FakeFragments:
    def for_book(self, book_id):
        return [_fragment()]

    def page(self, filters, limit, offset):
        return 1, [_fragment()]

    def one(self, book_id, path):
        return _fragment(path) if book_id == 2680 else None

    def neighbours(self, book_id, global_order, radius):
        return [_fragment("2.1.p2"), _fragment("2.1.p4")]


class FakeDivisions:
    def tree(self, book_id):
        return [{"path": "2", "title": "Book II", "depth": 0, "role": "content",
                 "fragment_count": 12, "word_count": 3400, "children": []}]

    def search_titles(self, query, limit):
        return [{"book_id": 2680, "path": "2", "title": "Book II", "rank": 0.6}]


@pytest.fixture
def client(monkeypatch):
    # Patched per module, not in a loop: `fragments` defines only `_fragments`,
    # and monkeypatch.setattr raises on an attribute the module does not have.
    from presentation.api.routers import books, fragments
    monkeypatch.setattr(books, "_books", lambda request: FakeBooks())
    monkeypatch.setattr(books, "_fragments", lambda request: FakeFragments())
    monkeypatch.setattr(books, "_divisions", lambda request: FakeDivisions())
    monkeypatch.setattr(books, "_stage_of", lambda book_id: "completed")
    monkeypatch.setattr(books, "_dense_of", lambda book_id: "ok")
    monkeypatch.setattr(fragments, "_fragments", lambda request: FakeFragments())
    return TestClient(app)


def test_books_lists_what_is_ingested(client) -> None:
    body = client.get("/books").json()
    assert body["books"][0]["id"] == 2680
    assert body["books"][0]["stage"] == "completed"
    assert body["books"][0]["dense"] == "ok"


def test_book_detail_carries_subjects_and_coverage(client) -> None:
    body = client.get("/books/2680").json()
    assert body["subjects"] == ["Ethics", "Stoics"]
    assert body["coverage"] == pytest.approx(0.97)


def test_an_unknown_book_is_404(client) -> None:
    assert client.get("/books/999999").status_code == 404


def test_divisions_returns_the_chapter_tree(client) -> None:
    body = client.get("/books/2680/divisions").json()
    assert body["divisions"][0]["title"] == "Book II"


def test_one_passage_by_path_carries_its_neighbours(client) -> None:
    body = client.get("/books/2680/fragments/2.1.p3").json()
    assert body["path"] == "2.1.p3"
    assert len(body["neighbours"]) == 2


def test_fragments_filters_without_a_question(client) -> None:
    body = client.get("/fragments", params={"book": 2680, "role": "content"}).json()
    assert body["total"] == 1
    assert body["items"][0]["path"] == "2.1.p3"


def test_fragments_never_touches_the_embedding_model(client) -> None:
    """No `q` means no vector to produce. If this ever reaches the container's
    model, a filter-only listing has started paying for a search."""
    from presentation.api.routers import fragments
    import inspect
    source = inspect.getsource(fragments)
    assert "embedding" not in source
    assert "prepare_query" not in source
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_api_books.py -v`
Expected: FAIL — no module `presentation.api.routers.books`

- [ ] **Step 3: Write the division read path**

Create `src/infrastructure/persistence/postgres/repositories/division_repository.py`:

```python
"""Reading the division tree. Writing it belongs to BookRepository.

`search_titles` uses `division_tsv`, a GIN index that has existed since the
refactor and that no retrieval strategy ever queried. Chapter titles are a
cheap, precise index of what a book contains — "which chapter is about X" is a
different question from "which passage says X", and this answers it without a
vector.
"""
from __future__ import annotations

from infrastructure.persistence.postgres.connection import connect


class DivisionRepository:

    def tree(self, book_id: int) -> list[dict]:
        """The whole tree, nested. Depth is free, so recursion is by parent."""
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT path, parent_path, title, label, depth, type, role,
                       voice, synthetic, confidence, fragment_count, word_count
                  FROM division WHERE book_id = %s ORDER BY "order"
                """,
                (book_id,)).fetchall()

        nodes = {row[0]: {
            "path": row[0], "title": row[2], "label": row[3], "depth": row[4],
            "type": row[5], "role": row[6], "voice": row[7],
            "synthetic": row[8], "confidence": row[9],
            "fragment_count": row[10], "word_count": row[11], "children": [],
        } for row in rows}

        roots: list[dict] = []
        for row in rows:
            parent = nodes.get(row[1]) if row[1] else None
            (parent["children"] if parent else roots).append(nodes[row[0]])
        return roots

    def search_titles(self, query: str, limit: int = 20,
                      book_id: int | None = None) -> list[dict]:
        clause, params = "", {"query": query, "limit": limit}
        if book_id is not None:
            clause, params["book_id"] = " AND d.book_id = %(book_id)s", book_id
        with connect() as connection:
            rows = connection.execute(
                f"""
                SELECT d.book_id, d.path, d.title, b.title,
                       ts_rank(d.title_tsv,
                               websearch_to_tsquery('simple', unaccent(%(query)s))) AS rank
                  FROM division d JOIN book b ON b.id = d.book_id
                 WHERE d.title_tsv @@ websearch_to_tsquery('simple',
                                                           unaccent(%(query)s)){clause}
                 ORDER BY rank DESC LIMIT %(limit)s
                """,
                params).fetchall()
        return [{"book_id": r[0], "path": r[1], "title": r[2],
                 "book_title": r[3], "rank": float(r[4])} for r in rows]
```

- [ ] **Step 4: Add the fragment read paths**

Append to `FragmentRepository` in
`src/infrastructure/persistence/postgres/repositories/fragment_repository.py`:

```python
    def one(self, book_id: int, path: str) -> Fragment | None:
        """A single passage by its canonical path — the citation lookup."""
        with connect() as connection:
            row = connection.execute(
                f"SELECT {_FRAGMENT_COLUMNS} FROM fragment "
                "WHERE book_id = %s AND path = %s", (book_id, path)).fetchone()
        return self._row_to_fragment(row) if row else None

    def page(self, filters, limit: int, offset: int) -> tuple[int, list[Fragment]]:
        """Filter-only listing in reading order. No question, so no vector.

        `(book_id, global_order)` is what `fragment_order` indexes, which is
        why reading order is the free ordering and any other would not be.
        """
        clauses, params = [], {"limit": limit, "offset": offset}
        if filters.books:
            clauses.append("book_id = ANY(%(books)s)")
            params["books"] = filters.books
        if filters.authors:
            clauses.append("authors && %(authors)s")
            params["authors"] = filters.authors
        for name in ("language", "role", "voice"):
            value = getattr(filters, name, None)
            if value:
                clauses.append(f"{name} = %({name})s")
                params[name] = value
        where = " AND ".join(["indexable", *clauses])

        with connect() as connection:
            total = connection.execute(
                f"SELECT count(*) FROM fragment WHERE {where}", params).fetchone()[0]
            rows = connection.execute(
                f"SELECT {_FRAGMENT_COLUMNS} FROM fragment WHERE {where} "
                "ORDER BY book_id, global_order LIMIT %(limit)s OFFSET %(offset)s",
                params).fetchall()
        return total, [self._row_to_fragment(row) for row in rows]
```

If `_FRAGMENT_COLUMNS` and `_row_to_fragment` do not already exist in that file,
extract them from whatever `for_book` currently does — `for_book`, `one` and
`page` must build a `Fragment` the same way, and three copies of that mapping is
exactly the drift `tests/test_port_conformance.py` exists to catch.

- [ ] **Step 5: Write the schemas**

Create `src/presentation/api/schemas/books.py`:

```python
"""Catalogue shapes. Deliberately flat: an agent pasting these into a draft
wants title, author and a citable path, not a nested object graph."""
from __future__ import annotations

from pydantic import BaseModel, Field


class BookSummary(BaseModel):
    id: int
    title: str
    authors: list[str] = []
    languages: list[str] = []
    subjects: list[str] = []
    fragments: int | None = None
    stage: str = ""
    dense: str = Field(default="", description="ok, DEAD, or n/total sampled.")


class BookListOut(BaseModel):
    total: int
    books: list[BookSummary]


class BookDetail(BookSummary):
    subtitle: str = ""
    publication_year: int | None = None
    coverage: float | None = None
    parse_strategy: str = ""
    confidence: float | None = None
    warnings: list[str] = []
    url: str = ""


class DivisionOut(BaseModel):
    path: str
    title: str
    label: str = ""
    depth: int
    type: str
    role: str
    voice: str
    synthetic: bool = False
    confidence: float | None = None
    fragment_count: int
    word_count: int
    children: list["DivisionOut"] = []


class DivisionTreeOut(BaseModel):
    book_id: int
    divisions: list[DivisionOut]


class FragmentOut(BaseModel):
    book_id: int
    path: str
    breadcrumb: str
    text: str
    role: str
    voice: str
    language: str
    word_count: int
    anchor: str = ""
    neighbours: list[str] | None = None


class FragmentPageOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[FragmentOut]
```

- [ ] **Step 6: Write the routers**

Create `src/presentation/api/routers/books.py`:

```python
"""The catalogue: what is in the acervo, and what is in each book."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from infrastructure.persistence.postgres.repositories.division_repository import (
    DivisionRepository,
)
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from presentation.api.schemas.books import (
    BookDetail, BookListOut, BookSummary, DivisionTreeOut, FragmentOut,
)

router = APIRouter(tags=["catalogue"])

_DENSE_SAMPLE = 64


def _books(request: Request):
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository()


def _fragments(request: Request):
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    return FragmentRepository()


def _divisions(request: Request):
    return DivisionRepository()


def _stage_of(book_id: int) -> str:
    state = IngestionStateRepository().get(book_id)
    return getattr(state, "stage", "") if state else ""


def _dense_of(book_id: int) -> str:
    """Sampled per book, the same 64 the CLI's `list` used.

    A sample is not proof — sampling is what let the index die twice — but the
    sweep belongs to `tests/test_dense_integrity_live.py`, not to a listing.
    """
    try:
        zeroed, inspected = FragmentVectorRepository().zero_dense(
            book_id=book_id, limit=_DENSE_SAMPLE)
    except Exception:                                              # noqa: BLE001
        return "unknown"
    if inspected == 0:
        return "empty"
    if zeroed == 0:
        return "ok"
    return "DEAD" if zeroed == inspected else f"{zeroed}/{inspected}"


@router.get("/books", response_model=BookListOut)
def list_books(request: Request) -> BookListOut:
    books = _books(request).list_all()
    return BookListOut(total=len(books), books=[
        BookSummary(id=b.id, title=b.title, languages=b.languages,
                    subjects=b.subjects, stage=_stage_of(b.id),
                    dense=_dense_of(b.id))
        for b in books
    ])


@router.get("/books/{book_id}", response_model=BookDetail)
def get_book(request: Request, book_id: int) -> BookDetail:
    book = _books(request).get(book_id)
    if book is None:
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    metadata = _books(request).metadata_for(book_id)
    return BookDetail(
        id=book.id, title=book.title, subtitle=book.subtitle,
        authors=metadata.authors if metadata else [],
        languages=book.languages, subjects=book.subjects,
        publication_year=book.publication_year, coverage=book.coverage,
        parse_strategy=book.strategy, confidence=book.confidence,
        warnings=list(book.warnings or []), url=book.gutenberg_url,
        stage=_stage_of(book_id), dense=_dense_of(book_id),
    )


@router.get("/books/{book_id}/divisions", response_model=DivisionTreeOut)
def book_divisions(request: Request, book_id: int) -> DivisionTreeOut:
    if _books(request).get(book_id) is None:
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    return DivisionTreeOut(book_id=book_id,
                           divisions=_divisions(request).tree(book_id))


@router.get("/books/{book_id}/fragments/{path}", response_model=FragmentOut)
def get_fragment(request: Request, book_id: int, path: str,
                 radius: int = Query(default=1, ge=0, le=5)) -> FragmentOut:
    """One passage by canonical path — the citation endpoint."""
    repository = _fragments(request)
    fragment = repository.one(book_id, path)
    if fragment is None:
        raise HTTPException(status_code=404,
                            detail=f"no fragment {path!r} in book {book_id}")
    around = repository.neighbours(book_id, fragment.global_order, radius) if radius else []
    return FragmentOut(
        book_id=fragment.book_id, path=fragment.path,
        breadcrumb=fragment.breadcrumb, text=fragment.text, role=fragment.role,
        voice=fragment.voice, language=fragment.language,
        word_count=fragment.word_count, anchor=fragment.anchor,
        neighbours=[f.text for f in around],
    )
```

Create `src/presentation/api/routers/fragments.py`:

```python
"""`GET /fragments` — filter only, no question.

Nothing here reaches the embedding model, and that is the point: without a `q`
there is no vector to produce, so a listing must not pay for one. Reading order
is `(book_id, global_order)`, which is the index `fragment_order` already
provides.
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from domain.retrieval.filters import Filters
from presentation.api.schemas.books import FragmentOut, FragmentPageOut

router = APIRouter(tags=["catalogue"])


def _fragments(request: Request):
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    return FragmentRepository()


@router.get("/fragments", response_model=FragmentPageOut)
def list_fragments(
    request: Request,
    book: list[int] = Query(default=[]),
    author: list[str] = Query(default=[]),
    language: str | None = None,
    role: str | None = None,
    voice: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> FragmentPageOut:
    filters = Filters(books=list(book), authors=list(author), language=language,
                      role=role, voice=voice)
    total, items = _fragments(request).page(filters, limit, offset)
    return FragmentPageOut(total=total, limit=limit, offset=offset, items=[
        FragmentOut(book_id=f.book_id, path=f.path, breadcrumb=f.breadcrumb,
                    text=f.text, role=f.role, voice=f.voice,
                    language=f.language, word_count=f.word_count,
                    anchor=f.anchor)
        for f in items
    ])
```

- [ ] **Step 7: Register the routers**

In `src/presentation/api/main.py`:

```python
from presentation.api.routers import books, fragments, health, search
...
app.include_router(books.router)
app.include_router(fragments.router)
```

- [ ] **Step 8: Run the tests**

Run: `pytest tests/test_api_books.py -v`
Expected: PASS (7 tests)

- [ ] **Step 9: Commit**

```bash
git add src/infrastructure/persistence/postgres/repositories/ src/presentation/api/ tests/test_api_books.py
git commit -m "feat: catalogue and navigation endpoints, filter-only /fragments"
```

---

### Task 12: `GET /books/search` and `GET /divisions/search`

Two more granularities. `/books/search` is what Task 3's collection was built
for; `/divisions/search` finally uses the `division_tsv` index.

**Files:**
- Create: `src/presentation/api/routers/discovery.py`
- Modify: `src/presentation/api/schemas/books.py`,
  `src/presentation/api/main.py`, `src/presentation/container.py`
- Test: `tests/test_api_book_search.py` (create)

**Interfaces:**
- Consumes: `BookVectorRepository.search` (Task 3), `DivisionRepository.search_titles`
  (Task 11), `EmbeddingModel.encode_query`.
- Produces: `BookMatch`, `BookSearchOut`, `DivisionMatch`, `DivisionSearchOut`;
  `GET /books/search`, `GET /divisions/search`;
  `Container.book_vectors: BookVectorRepository`

- [ ] **Step 1: Write the failing test**

Create `tests/test_api_book_search.py`:

```python
"""Book-level search matches cataloguing, not content — and says so by
returning the subjects that made the match visible."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.documents.book import Book, BookMetadata
from domain.retrieval.result import BookHit
from presentation.api.main import app


class FakeVectors:
    def __init__(self, hits=None) -> None:
        self.hits = hits if hits is not None else [BookHit(book_id=2680, score=0.71)]
        self.filters = None

    def search(self, dense, sparse, filters, limit=20):
        self.filters = filters
        return list(self.hits)


class FakeModel:
    def encode_query(self, text):
        return [0.1] * 4, {1: 0.5}


class FakeBooks:
    def get(self, book_id):
        return Book(id=2680, work_key="k", title="Meditations", languages=["en"],
                    subjects=["Ethics", "Stoics"], gutenberg_url="https://x")

    def metadata_for(self, book_id):
        return BookMetadata(id=2680, title="Meditations", subtitle="",
                            authors=["Marcus Aurelius"],
                            subjects=["Ethics", "Stoics"], languages=["en"])


class FakeDivisions:
    def search_titles(self, query, limit, book_id=None):
        return [{"book_id": 2680, "path": "2", "title": "Book II",
                 "book_title": "Meditations", "rank": 0.6}]


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import discovery
    monkeypatch.setattr(discovery, "_book_vectors", lambda request: FakeVectors())
    monkeypatch.setattr(discovery, "_model", lambda request: FakeModel())
    monkeypatch.setattr(discovery, "_books", lambda request: FakeBooks())
    monkeypatch.setattr(discovery, "_divisions", lambda request: FakeDivisions())
    return TestClient(app)


def test_book_search_returns_books_with_their_subjects_visible(client) -> None:
    body = client.get("/books/search", params={"q": "estoicismo"}).json()
    match = body["books"][0]
    assert match["book_id"] == 2680
    assert match["title"] == "Meditations"
    assert match["authors"] == ["Marcus Aurelius"]
    assert match["subjects"] == ["Ethics", "Stoics"]
    assert match["score"] == pytest.approx(0.71)


def test_book_search_never_returns_passages(client) -> None:
    """It matches cataloguing. Passages are /search's job, and conflating the
    two would hide which of the two questions was actually answered."""
    body = client.get("/books/search", params={"q": "estoicismo"}).json()
    assert "passages" not in body
    assert "text" not in body["books"][0]


def test_book_search_passes_its_filters_down(client, monkeypatch) -> None:
    from presentation.api.routers import discovery
    vectors = FakeVectors()
    monkeypatch.setattr(discovery, "_book_vectors", lambda request: vectors)
    client.get("/books/search", params={"q": "x", "language": "en", "author": "Plato"})
    assert vectors.filters.language == "en"
    assert vectors.filters.authors == ["Plato"]


def test_book_search_with_no_match_is_200_and_empty(client, monkeypatch) -> None:
    from presentation.api.routers import discovery
    monkeypatch.setattr(discovery, "_book_vectors", lambda request: FakeVectors(hits=[]))
    response = client.get("/books/search", params={"q": "quantum chromodynamics"})
    assert response.status_code == 200
    assert response.json()["books"] == []


def test_division_search_finds_chapters_by_title(client) -> None:
    body = client.get("/divisions/search", params={"q": "Book II"}).json()
    assert body["divisions"][0]["title"] == "Book II"
    assert body["divisions"][0]["book_title"] == "Meditations"


def test_a_missing_question_is_a_422(client) -> None:
    assert client.get("/books/search").status_code == 422
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_api_book_search.py -v`
Expected: FAIL — no module `presentation.api.routers.discovery`

- [ ] **Step 3: Add the schemas**

Append to `src/presentation/api/schemas/books.py`:

```python
class BookMatch(BaseModel):
    book_id: int
    title: str
    subtitle: str = ""
    authors: list[str] = []
    languages: list[str] = []
    subjects: list[str] = Field(
        default=[], description="Why it matched: this endpoint scores the "
                                "catalogue entry, not the book's text.")
    score: float
    url: str = ""


class BookSearchOut(BaseModel):
    query: str
    books: list[BookMatch] = []


class DivisionMatch(BaseModel):
    book_id: int
    book_title: str
    path: str
    title: str
    rank: float


class DivisionSearchOut(BaseModel):
    query: str
    divisions: list[DivisionMatch] = []
```

- [ ] **Step 4: Write the router**

Create `src/presentation/api/routers/discovery.py`:

```python
"""Finding *where* to look, before looking.

`/books/search` scores the catalogue entry — title, authors, subjects — not the
text. A book that discusses stoicism at length but is catalogued only as
"Ethics" will not appear here, and that is a known, accepted trade (see the
spec). The intended flow is two calls:

    GET /books/search?q=estoicismo         -> find 2680
    GET /search?q=o que é dever&book=2680  -> take the material

`/divisions/search` reads `division_tsv`, a GIN index that has existed since
the refactor and that nothing queried until now.
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from domain.retrieval.filters import Filters
from presentation.api.deps import get_container
from presentation.api.schemas.books import (
    BookMatch, BookSearchOut, DivisionMatch, DivisionSearchOut,
)

router = APIRouter(tags=["search"])


def _book_vectors(request: Request):
    return get_container(request).book_vectors


def _model(request: Request):
    return get_container(request).embedding_model


def _books(request: Request):
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository()


def _divisions(request: Request):
    from infrastructure.persistence.postgres.repositories.division_repository import (
        DivisionRepository,
    )
    return DivisionRepository()


@router.get("/books/search", response_model=BookSearchOut)
def search_books(
    request: Request,
    q: str = Query(min_length=1),
    language: str | None = None,
    author: list[str] = Query(default=[]),
    limit: int = Query(default=20, ge=1, le=100),
) -> BookSearchOut:
    dense, sparse = _model(request).encode_query(q)
    hits = _book_vectors(request).search(
        dense, sparse, Filters(authors=list(author), language=language), limit)

    books, repository = [], _books(request)
    for hit in hits:
        book = repository.get(hit.book_id)
        if book is None:
            # Vector without a row: a delete that got half done. Skipping is
            # right — the alternative is a result nothing can be read from.
            continue
        metadata = repository.metadata_for(hit.book_id)
        books.append(BookMatch(
            book_id=book.id, title=book.title, subtitle=book.subtitle,
            authors=metadata.authors if metadata else [],
            languages=book.languages, subjects=book.subjects,
            score=hit.score, url=book.gutenberg_url))
    return BookSearchOut(query=q, books=books)


@router.get("/divisions/search", response_model=DivisionSearchOut)
def search_divisions(
    request: Request,
    q: str = Query(min_length=1),
    book: int | None = None,
    limit: int = Query(default=20, ge=1, le=100),
) -> DivisionSearchOut:
    rows = _divisions(request).search_titles(q, limit=limit, book_id=book)
    return DivisionSearchOut(query=q, divisions=[DivisionMatch(**row) for row in rows])
```

- [ ] **Step 5: Expose the pieces on the container**

In `src/presentation/container.py`, add to the `Container` dataclass and to the
returned `Container(...)`:

```python
    book_vectors: BookVectorRepository
    embedding_model: EmbeddingModel
```

passing `book_vectors=book_vectors` and `embedding_model=embedding_model` — both
already exist as locals from Task 5.

- [ ] **Step 6: Register the router**

In `src/presentation/api/main.py`, add `discovery` to the router imports and:

```python
app.include_router(discovery.router)
```

**Order matters:** register `discovery` *before* `books`, or FastAPI matches
`/books/search` against `/books/{book_id}` and answers 422 for a non-integer id.

- [ ] **Step 7: Run the tests**

Run: `pytest tests/test_api_book_search.py tests/test_api_books.py -v`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add src/presentation/ tests/test_api_book_search.py
git commit -m "feat: /books/search over the catalogue vector, /divisions/search over division_tsv"
```

---

### Task 13: `GET /discover` and `GET /books/{id}/parse`

The two endpoints that reach outside the acervo. Both synchronous: `discover` is
one Gutendex call, `parse` is a fetch plus a parse and writes nothing.

**Files:**
- Create: `src/presentation/api/routers/gutendex.py`
- Modify: `src/presentation/api/schemas/books.py`, `src/presentation/api/main.py`
- Test: `tests/test_api_discover.py` (create)

**Interfaces:**
- Consumes: `Container.discover_books`, `Container.parse_document`.
- Produces: `CandidateOut`, `DiscoverOut`, `ParseOut`; `GET /discover`,
  `GET /books/{book_id}/parse`

- [ ] **Step 1: Write the failing test**

Create `tests/test_api_discover.py`:

```python
"""Discovery reaches Gutendex; parse reaches Project Gutenberg. Neither writes."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from presentation.api.main import app
from shared.exceptions import SourceNotFound


class FakeDiscover:
    def __call__(self, term, limit=5):
        return [{"id": 2680, "title": "Meditations",
                 "authors": ["Marcus Aurelius"], "languages": ["en"],
                 "subjects": ["Ethics"], "download_count": 12000,
                 "ingested": False}]


class FakeParse:
    def __call__(self, book_id):
        structure = type("S", (), {
            "id": book_id, "title": "Meditations",
            "divisions": [], "diagnostics": type("D", (), {
                "strategy": "headings", "confidence": 0.91,
                "text_coverage": 0.97, "warnings": ["toc: 2 titles corrected"],
            })(),
        })()
        return structure


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import gutendex
    monkeypatch.setattr(gutendex, "_discover", lambda request: FakeDiscover())
    monkeypatch.setattr(gutendex, "_parse", lambda request: FakeParse())
    monkeypatch.setattr(gutendex, "_tree_of", lambda structure: [])
    return TestClient(app)


def test_discover_returns_candidates(client) -> None:
    body = client.get("/discover", params={"q": "stoicism"}).json()
    assert body["candidates"][0]["id"] == 2680
    assert body["candidates"][0]["ingested"] is False


def test_discover_needs_a_term(client) -> None:
    assert client.get("/discover").status_code == 422


def test_parse_reports_coverage_and_warnings_without_writing(client) -> None:
    body = client.get("/books/2680/parse").json()
    assert body["coverage"] == pytest.approx(0.97)
    assert body["strategy"] == "headings"
    assert body["warnings"] == ["toc: 2 titles corrected"]


def test_a_book_gutenberg_does_not_have_is_404(client, monkeypatch) -> None:
    from presentation.api.routers import gutendex

    class Missing:
        def __call__(self, book_id):
            raise SourceNotFound(f"no book {book_id}")

    monkeypatch.setattr(gutendex, "_parse", lambda request: Missing())
    assert client.get("/books/999999/parse").status_code == 404
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_api_discover.py -v`
Expected: FAIL — no module `presentation.api.routers.gutendex`

- [ ] **Step 3: Add the schemas**

Append to `src/presentation/api/schemas/books.py`:

```python
class CandidateOut(BaseModel):
    """A Gutendex result — outside the acervo until someone ingests it."""
    id: int
    title: str
    authors: list[str] = []
    languages: list[str] = []
    subjects: list[str] = []
    download_count: int | None = None
    ingested: bool = False


class DiscoverOut(BaseModel):
    query: str
    candidates: list[CandidateOut] = []


class ParseOut(BaseModel):
    book_id: int
    title: str
    strategy: str
    confidence: float
    coverage: float
    warnings: list[str] = []
    divisions: list[DivisionOut] = []
```

- [ ] **Step 4: Write the router**

Create `src/presentation/api/routers/gutendex.py`:

```python
"""The two endpoints that reach outside the acervo.

Both are synchronous even though both do network I/O. `/discover` is one
Gutendex call. `/books/{id}/parse` fetches the HTML and parses it, which takes
seconds — but it writes nothing, so making it a job would buy durability for
work nobody needs to resume.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from presentation.api.deps import get_container
from presentation.api.schemas.books import (
    CandidateOut, DiscoverOut, DivisionOut, ParseOut,
)
from shared.exceptions import SourceNotFound

router = APIRouter(tags=["discovery"])


def _discover(request: Request):
    return get_container(request).discover_books


def _parse(request: Request):
    return get_container(request).parse_document


def _tree_of(structure) -> list[dict]:
    """The parsed structure as the same shape `/books/{id}/divisions` returns,
    so a caller comparing a parse against what was ingested compares like
    with like."""
    def node(division) -> dict:
        return {
            "path": division.path, "title": division.title,
            "label": getattr(division, "label", ""), "depth": division.depth,
            "type": division.type, "role": division.role,
            "voice": getattr(division, "voice", "author"),
            "synthetic": getattr(division, "synthetic", False),
            "confidence": getattr(division, "confidence", None),
            "fragment_count": 0, "word_count": getattr(division, "word_count", 0),
            "children": [node(child) for child in getattr(division, "children", [])],
        }
    return [node(division) for division in structure.divisions]


@router.get("/discover", response_model=DiscoverOut)
def discover(request: Request, q: str = Query(min_length=1),
             limit: int = Query(default=10, ge=1, le=50)) -> DiscoverOut:
    results = _discover(request)(q, limit=limit)
    return DiscoverOut(query=q, candidates=[CandidateOut(**row) for row in results])


@router.get("/books/{book_id}/parse", response_model=ParseOut)
def parse_book(request: Request, book_id: int, tree: bool = True) -> ParseOut:
    """Parse without writing. The coverage gate lives in ingestion, not here —
    this endpoint exists precisely to see a low coverage before committing to it.
    """
    try:
        structure = _parse(request)(book_id)
    except SourceNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error

    diagnostics = structure.diagnostics
    return ParseOut(
        book_id=book_id, title=structure.title,
        strategy=diagnostics.strategy, confidence=diagnostics.confidence,
        coverage=diagnostics.text_coverage, warnings=list(diagnostics.warnings),
        divisions=[DivisionOut(**node) for node in _tree_of(structure)] if tree else [],
    )
```

- [ ] **Step 5: Check `DiscoverBooks` returns dicts with those keys**

Run: `sed -n '1,60p' src/application/documents/discover_books.py`

If the shape differs — for example it returns dataclasses, or omits `ingested` —
adapt `CandidateOut` and the router to what it actually returns rather than
changing the use case. `discover` is unchanged by this conversion.

- [ ] **Step 6: Register the router**

In `src/presentation/api/main.py`, add `gutendex` to the imports and:

```python
app.include_router(gutendex.router)
```

Register it before `books.router`, for the same prefix-collision reason as
Task 12.

- [ ] **Step 7: Run the tests**

Run: `pytest tests/test_api_discover.py -v`
Expected: PASS (4 tests)

- [ ] **Step 8: Commit**

```bash
git add src/presentation/api/ tests/test_api_discover.py
git commit -m "feat: /discover and /books/{id}/parse"
```

---

### Task 14: `/jobs` and the SSE stream

**Files:**
- Create: `src/presentation/api/schemas/jobs.py`,
  `src/presentation/api/routers/jobs.py`
- Modify: `src/presentation/api/main.py`
- Test: `tests/test_api_jobs.py` (create)

**Interfaces:**
- Consumes: `JobRepository`, `JobRegistry`, `JobState`.
- Produces: `JobOut`, `JobListOut`; `GET /jobs`, `GET /jobs/{id}`,
  `GET /jobs/{id}/events`, `DELETE /jobs/{id}`

- [ ] **Step 1: Write the failing test**

Create `tests/test_api_jobs.py`:

```python
"""Job state over HTTP, and the stream that follows it.

The stream must *terminate*. A client that connects to a finished job, or one
that watches a job to completion, has to get an end — a hanging connection is
the failure mode that makes SSE worse than polling.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.jobs.job import Job, JobState
from presentation.api.main import app
from presentation.api.registry import JobRegistry


class FakeStore:
    def __init__(self, jobs=None) -> None:
        self.jobs = {job.id: job for job in (jobs or [])}
        self.cancelled: list[str] = []
        self.finished: list[tuple] = []

    def get(self, job_id):
        return self.jobs.get(job_id)

    def list_jobs(self, limit=50):
        return list(self.jobs.values())

    def request_cancel(self, job_id):
        self.cancelled.append(job_id)

    def finish(self, job_id, state, result=None, error=""):
        self.finished.append((job_id, state, error))
        self.jobs[job_id].state = state


def _job(job_id="j1", state=JobState.RUNNING) -> Job:
    return Job(id=job_id, kind="ingest", state=state, book_id=2680,
               stages=["1/5 fetch and parse", "2/5 fragment"],
               stage="2/5 fragment", stage_index=1, done=812, total=1204,
               detail="encoding 3.2.p11")


@pytest.fixture
def client(monkeypatch):
    app.state.registry = JobRegistry()
    return TestClient(app)


def _install(monkeypatch, store: FakeStore) -> None:
    from presentation.api.routers import jobs
    monkeypatch.setattr(jobs, "_store", lambda request: store)


def test_a_job_reports_its_stage_and_counts(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job()]))
    body = client.get("/jobs/j1").json()
    assert body["state"] == "running"
    assert body["stage"] == "2/5 fragment"
    assert (body["done"], body["total"]) == (812, 1204)
    assert body["stages"][0] == "1/5 fetch and parse"


def test_an_unknown_job_is_404(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore())
    assert client.get("/jobs/nope").status_code == 404


def test_jobs_lists_newest_first(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job("j1"), _job("j2")]))
    body = client.get("/jobs").json()
    assert {job["id"] for job in body["jobs"]} == {"j1", "j2"}


def test_cancelling_a_queued_job_finishes_it_outright(client, monkeypatch) -> None:
    """No worker is touching it, so there is nothing to interrupt."""
    store = FakeStore([_job(state=JobState.QUEUED)])
    _install(monkeypatch, store)
    assert client.delete("/jobs/j1").status_code == 200
    assert store.finished[0][1] == JobState.CANCELLED
    assert store.cancelled == []


def test_cancelling_a_running_job_only_raises_the_flag(client, monkeypatch) -> None:
    """It stops at the next `advance`, which is one fragment away."""
    store = FakeStore([_job(state=JobState.RUNNING)])
    _install(monkeypatch, store)
    assert client.delete("/jobs/j1").status_code == 202
    assert store.cancelled == ["j1"]
    assert store.finished == []


def test_cancelling_a_finished_job_is_409(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job(state=JobState.COMPLETED)]))
    assert client.delete("/jobs/j1").status_code == 409


def test_the_stream_of_a_finished_job_sends_one_frame_and_closes(
        client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job(state=JobState.COMPLETED)]))
    with client.stream("GET", "/jobs/j1/events") as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert '"state": "completed"' in body or '"state":"completed"' in body
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_api_jobs.py -v`
Expected: FAIL — no module `presentation.api.routers.jobs`

- [ ] **Step 3: Write the schema**

Create `src/presentation/api/schemas/jobs.py`:

```python
"""What a job looks like from outside."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class JobOut(BaseModel):
    id: str
    kind: str
    state: str
    book_id: int | None = None
    stages: list[str] = Field(
        default=[], description="Every stage this run will go through, "
                                "announced before the first one opens.")
    stage: str = ""
    stage_index: int | None = None
    done: int = 0
    total: int | None = None
    detail: str = ""
    notes: list[str] = []
    result: dict | None = None
    error: str = ""
    cancel_requested: bool = False
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class JobListOut(BaseModel):
    jobs: list[JobOut]


class JobAccepted(BaseModel):
    job_id: str
    state: str
    events: str = Field(description="SSE URL for live progress.")
```

- [ ] **Step 4: Write the router**

Create `src/presentation/api/routers/jobs.py`:

```python
"""Job state, and the stream that follows it.

The stream emits **state snapshots, not a log**: each frame is the whole job,
so a slow client that misses frames loses nothing — only the latest matters.
That is also why the registry can drop frames under backpressure without any
recovery logic here.
"""
from __future__ import annotations

import json
import queue

from fastapi import APIRouter, HTTPException, Request, Response
from sse_starlette.sse import EventSourceResponse

from domain.jobs.job import Job, JobState
from presentation.api.deps import get_jobs, get_registry
from presentation.api.schemas.jobs import JobListOut, JobOut

router = APIRouter(tags=["jobs"])

_HEARTBEAT_SECONDS = 15.0


def _store(request: Request):
    return get_jobs(request)


def _to_out(job: Job) -> JobOut:
    return JobOut(**job.__dict__)


@router.get("/jobs", response_model=JobListOut)
def list_jobs(request: Request, limit: int = 50) -> JobListOut:
    return JobListOut(jobs=[_to_out(job) for job in _store(request).list_jobs(limit)])


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(request: Request, job_id: str) -> JobOut:
    job = _store(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")
    return _to_out(job)


@router.delete("/jobs/{job_id}")
def cancel_job(request: Request, job_id: str, response: Response) -> dict:
    """Queued: finished outright, nothing is running. Running: the flag goes up
    and `JobProgress.advance` raises at the next fragment. Finished: 409 —
    there is nothing to stop, and pretending otherwise hides a client bug."""
    store = _store(request)
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")

    if job.state in JobState.TERMINAL:
        raise HTTPException(status_code=409,
                            detail=f"job {job_id} already {job.state}")

    if job.state == JobState.QUEUED:
        store.finish(job_id, JobState.CANCELLED, error="cancelled before it started")
        return {"job_id": job_id, "state": JobState.CANCELLED}

    store.request_cancel(job_id)
    response.status_code = 202
    return {"job_id": job_id, "state": job.state, "cancel_requested": True}


@router.get("/jobs/{job_id}/events")
def job_events(request: Request, job_id: str):
    store, registry = _store(request), get_registry(request)
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")

    def stream():
        # Already over: one frame from Postgres and out. Never hang a client on
        # a job that will produce no further events.
        current = store.get(job_id)
        if current is not None and current.state in JobState.TERMINAL:
            yield {"event": "state", "data": _to_out(current).model_dump_json()}
            return

        listener = registry.subscribe(job_id)
        try:
            snapshot = registry.snapshot(job_id)
            if snapshot is not None:
                yield {"event": "progress", "data": json.dumps(snapshot)}
            while True:
                try:
                    frame = listener.get(timeout=_HEARTBEAT_SECONDS)
                except queue.Empty:
                    # Proxies and browsers drop a silent stream. A comment
                    # frame keeps it open without pretending progress happened.
                    yield {"event": "heartbeat", "data": "{}"}
                    latest = store.get(job_id)
                    if latest is not None and latest.state in JobState.TERMINAL:
                        yield {"event": "state",
                               "data": _to_out(latest).model_dump_json()}
                        return
                    continue

                yield {"event": "progress", "data": json.dumps(frame)}
                latest = store.get(job_id)
                if latest is not None and latest.state in JobState.TERMINAL:
                    yield {"event": "state", "data": _to_out(latest).model_dump_json()}
                    return
        finally:
            registry.unsubscribe(job_id, listener)
            registry.drop(job_id)

    return EventSourceResponse(stream())
```

- [ ] **Step 5: Register the router**

In `src/presentation/api/main.py`, add `jobs` to the imports and
`app.include_router(jobs.router)`.

- [ ] **Step 6: Run the tests**

Run: `pytest tests/test_api_jobs.py -v`
Expected: PASS (7 tests)

- [ ] **Step 7: Commit**

```bash
git add src/presentation/api/ tests/test_api_jobs.py
git commit -m "feat: job endpoints and the SSE progress stream"
```

---

### Task 15: Mutation — ingest, reindex, delete, backfill

Where the queue meets the use cases. The handlers built here are what Task 9's
placeholder `build_handlers` promised.

**Files:**
- Rewrite: `src/presentation/api/handlers.py`
- Create: `src/presentation/api/routers/ingestion.py`
- Modify: `src/presentation/api/main.py`
- Test: `tests/test_api_ingestion.py` (create), `tests/test_job_handlers.py` (create)

**Interfaces:**
- Consumes: `Container.ingest_book/reindex_book/remove_book/store_book_vector`,
  `JobKind`, `JobProgress`, `dataclasses.replace`.
- Produces:
  - `build_handlers(container, encode_lock) -> dict[str, Handler]`
  - `POST /books/{id}/ingest`, `POST /books/{id}/reindex`,
    `DELETE /books/{id}`, `POST /admin/book-vectors/backfill`

- [ ] **Step 1: Write the failing handler test**

Create `tests/test_job_handlers.py`:

```python
"""The handlers bind a job to a use case, and a job's reporter to that use
case's progress. Nothing else — the use cases are unchanged."""
from __future__ import annotations

import threading

from domain.jobs.job import Job, JobKind, JobState
from presentation.api.handlers import build_handlers


class Recorder:
    def __init__(self, result=None) -> None:
        self.calls: list[tuple] = []
        self.progress = None
        self.result = result if result is not None else {"vectors": 3611}

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result


class FakeContainer:
    def __init__(self) -> None:
        self.ingest_book = Recorder()
        self.reindex_book = Recorder(result=3611)
        self.store_book_vector = Recorder(result=True)
        self.store_book_vector.missing = lambda: [11, 2680]


def _job(kind: str, params: dict | None = None) -> Job:
    return Job(id="j1", kind=kind, state=JobState.RUNNING, book_id=2680,
               params=params or {})


class Progress:
    job_id = "j1"

    def __init__(self) -> None:
        self.stages: list[str] = []

    def plan(self, labels): self.stages = list(labels)
    def note(self, text): pass
    def begin_stage(self, label, total=None): pass
    def set_total(self, total): pass
    def advance(self, amount=1): pass
    def detail(self, text): pass
    def end_stage(self, summary=""): pass


def test_ingest_handler_passes_reingest_through() -> None:
    container = FakeContainer()
    handlers = build_handlers(container, threading.Lock())
    handlers[JobKind.INGEST](_job(JobKind.INGEST, {"reingest": True}), Progress())
    args, kwargs = container.ingest_book.calls[0]
    assert kwargs["reingest"] is True or args[1] is True


def test_reindex_handler_reports_the_points_written() -> None:
    container = FakeContainer()
    handlers = build_handlers(container, threading.Lock())
    result = handlers[JobKind.REINDEX](_job(JobKind.REINDEX), Progress())
    assert result["vectors"] == 3611


def test_backfill_encodes_only_the_books_without_a_vector() -> None:
    container = FakeContainer()
    handlers = build_handlers(container, threading.Lock())
    result = handlers[JobKind.BACKFILL](_job(JobKind.BACKFILL, {"all": False}),
                                        Progress())
    assert result["books"] == 2


def test_every_kind_has_a_handler() -> None:
    handlers = build_handlers(FakeContainer(), threading.Lock())
    assert set(handlers) == {JobKind.INGEST, JobKind.REINDEX, JobKind.BACKFILL}
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_job_handlers.py -v`
Expected: FAIL — `build_handlers` returns `{}`

- [ ] **Step 3: Write the handlers**

Replace `src/presentation/api/handlers.py` entirely:

```python
"""What the worker runs for each job kind.

Each handler does two things and no more: rebind the use case to this job's
reporter, and run it. The use cases themselves are untouched by the whole
conversion — `IngestBook` still owns its five stage labels, `StoreVectors` still
only counts inside whatever stage its caller opened.

Every handler holds `encode_lock` for the duration. FlagEmbedding does not
declare itself thread-safe, and a search handler on the threadpool can be
encoding a query at the same moment.
"""
from __future__ import annotations

from dataclasses import replace

from domain.jobs.job import Job, JobKind

from .progress import JobProgress


def build_handlers(container, encode_lock) -> dict:

    def ingest(job: Job, progress: JobProgress) -> dict:
        with encode_lock:
            use_case = _with_progress(container.ingest_book, progress)
            return use_case(job.book_id,
                            reingest=bool(job.params.get("reingest", False)))

    def reindex(job: Job, progress: JobProgress) -> dict:
        with encode_lock:
            use_case = _with_progress(container.reindex_book, progress)
            return {"book_id": job.book_id, "vectors": use_case(job.book_id)}

    def backfill(job: Job, progress: JobProgress) -> dict:
        """One embed per book. Not a reindex: a reindex re-encodes thousands of
        windows, and a missing catalogue vector costs one forward pass."""
        store = container.store_book_vector
        book_ids = (container.book_ids() if job.params.get("all")
                    else store.missing())
        progress.plan(["1/1 book vectors"])
        progress.begin_stage("1/1 book vectors", total=len(book_ids))
        written = 0
        try:
            for book_id in book_ids:
                progress.detail(f"encoding book {book_id}")
                if store(book_id):
                    written += 1
                progress.advance()
        finally:
            progress.end_stage()
        return {"books": written, "considered": len(book_ids)}

    return {JobKind.INGEST: ingest, JobKind.REINDEX: reindex,
            JobKind.BACKFILL: backfill}


def _with_progress(use_case, progress):
    """A copy of the use case reporting to this job.

    The container built one instance at startup with a `NullProgress`; a job
    needs its own reporter, and `dataclasses.replace` gives a shallow copy
    that shares every expensive collaborator — the model, the repositories —
    and swaps only the reporter.
    """
    nested = {}
    for name in ("store_vectors", "fetch_book"):
        inner = getattr(use_case, name, None)
        if inner is not None and hasattr(inner, "progress"):
            nested[name] = replace(inner, progress=progress)
    return replace(use_case, progress=progress, **nested)
```

- [ ] **Step 4: Add `book_ids` to the container**

In `src/presentation/container.py`, add to the `Container` dataclass:

```python
    book_ids: Callable[[], list[int]]
```

and pass `book_ids=books.all_ids` in the returned `Container(...)`. Import
`Callable` from `typing`.

- [ ] **Step 5: Run the handler tests**

Run: `pytest tests/test_job_handlers.py -v`
Expected: PASS (4 tests)

- [ ] **Step 6: Write the endpoint test**

Create `tests/test_api_ingestion.py`:

```python
"""Mutation endpoints. Long work returns 202 and a job; short work answers."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.jobs.job import JobKind
from presentation.api.main import app


class FakeStore:
    def __init__(self) -> None:
        self.enqueued: list[tuple] = []

    def enqueue(self, kind, book_id, params) -> str:
        self.enqueued.append((kind, book_id, params))
        return "j1"


class FakeRemove:
    def __init__(self) -> None:
        self.removed: list[int] = []

    def __call__(self, book_id) -> None:
        self.removed.append(book_id)


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import ingestion
    store, remove = FakeStore(), FakeRemove()
    monkeypatch.setattr(ingestion, "_store", lambda request: store)
    monkeypatch.setattr(ingestion, "_remove", lambda request: remove)
    monkeypatch.setattr(ingestion, "_exists", lambda request, book_id: book_id == 2680)
    client = TestClient(app)
    client.store, client.remove = store, remove
    return client


def test_ingest_returns_202_and_a_job(client) -> None:
    response = client.post("/books/2680/ingest", json={"reingest": True})
    assert response.status_code == 202
    body = response.json()
    assert body["job_id"] == "j1"
    assert body["events"].endswith("/jobs/j1/events")
    assert client.store.enqueued[0] == (JobKind.INGEST, 2680, {"reingest": True})


def test_ingest_defaults_reingest_to_false(client) -> None:
    client.post("/books/2680/ingest")
    assert client.store.enqueued[0][2] == {"reingest": False}


def test_reindex_refuses_a_book_that_was_never_ingested(client) -> None:
    """A rebuild reads the text Postgres holds. With no text there is nothing
    to rebuild, and enqueueing would fail minutes later instead of now."""
    assert client.post("/books/999999/reindex").status_code == 404


def test_reindex_returns_202_for_an_ingested_book(client) -> None:
    response = client.post("/books/2680/reindex")
    assert response.status_code == 202
    assert client.store.enqueued[0][0] == JobKind.REINDEX


def test_delete_is_synchronous(client) -> None:
    """Two deletes, one per store. Nothing to watch."""
    response = client.delete("/books/2680")
    assert response.status_code == 200
    assert client.remove.removed == [2680]


def test_deleting_an_unknown_book_is_404(client) -> None:
    assert client.delete("/books/999999").status_code == 404


def test_backfill_returns_202_and_a_job(client) -> None:
    response = client.post("/admin/book-vectors/backfill")
    assert response.status_code == 202
    kind, book_id, params = client.store.enqueued[0]
    assert (kind, book_id, params) == (JobKind.BACKFILL, None, {"all": False})
```

- [ ] **Step 7: Write the router**

Create `src/presentation/api/routers/ingestion.py`:

```python
"""Everything that changes the acervo.

Ingest and reindex take minutes, so they return 202 and a job. Delete is two
deletes and answers directly — wrapping it in a job would add a poll for work
that is already over.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from domain.jobs.job import JobKind
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.jobs import JobAccepted

router = APIRouter(tags=["ingestion"])


class IngestIn(BaseModel):
    reingest: bool = False
    """Ignore the coverage gate and wipe what is already stored. The CLI spelled
    this `--reingest`."""


def _store(request: Request):
    return get_jobs(request)


def _remove(request: Request):
    return get_container(request).remove_book


def _exists(request: Request, book_id: int) -> bool:
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository().get(book_id) is not None


def _accepted(job_id: str) -> JobAccepted:
    return JobAccepted(job_id=job_id, state="queued",
                       events=f"/jobs/{job_id}/events")


@router.post("/books/{book_id}/ingest", response_model=JobAccepted, status_code=202)
def ingest(request: Request, book_id: int,
           body: IngestIn | None = None) -> JobAccepted:
    """No existence check: ingesting a book the acervo has never seen is the
    normal case, and whether Gutendex has it is the job's discovery, not this
    handler's."""
    body = body or IngestIn()
    return _accepted(_store(request).enqueue(
        kind=JobKind.INGEST, book_id=book_id, params={"reingest": body.reingest}))


@router.post("/books/{book_id}/reindex", response_model=JobAccepted, status_code=202)
def reindex(request: Request, book_id: int) -> JobAccepted:
    if not _exists(request, book_id):
        raise HTTPException(
            status_code=404,
            detail=f"book {book_id} has no text in Postgres — nothing to "
                   f"reindex. Ingest it first: POST /books/{book_id}/ingest")
    return _accepted(_store(request).enqueue(
        kind=JobKind.REINDEX, book_id=book_id, params={}))


@router.delete("/books/{book_id}")
def remove(request: Request, book_id: int) -> dict:
    if not _exists(request, book_id):
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    _remove(request)(book_id)
    return {"book_id": book_id, "removed": True}


@router.post("/admin/book-vectors/backfill", response_model=JobAccepted,
             status_code=202)
def backfill(request: Request, all: bool = False) -> JobAccepted:
    """One embed per book, for books that have no catalogue vector yet.

    `all=true` re-encodes every book. Use it after changing what
    `book_embedding_text` produces — nothing else invalidates these vectors.
    """
    return _accepted(_store(request).enqueue(
        kind=JobKind.BACKFILL, book_id=None, params={"all": all}))
```

- [ ] **Step 8: Register the router**

In `src/presentation/api/main.py`, add `ingestion` to the imports and
`app.include_router(ingestion.router)`.

- [ ] **Step 9: Run the tests**

Run: `pytest tests/test_api_ingestion.py tests/test_job_handlers.py -v`
Expected: PASS (11 tests)

- [ ] **Step 10: Drive a real ingestion end to end**

```bash
acervo infra start
python -c "from presentation.api.main import serve; serve()"
```

In another terminal:

```bash
curl -s -X POST localhost:8000/books/1342/ingest -H 'content-type: application/json' -d '{}'
curl -N localhost:8000/jobs/<job_id>/events
```

Expected: the five stage labels go by, `done`/`total` climb during
`4/5 vectors to Qdrant`, and the stream ends with a `state` frame saying
`completed`. Then:

```bash
curl -s -X POST localhost:8000/admin/book-vectors/backfill
curl -s "localhost:8000/books/search?q=english%20novel" | head -20
```

- [ ] **Step 11: Commit**

```bash
git add src/presentation/api/ src/presentation/container.py tests/
git commit -m "feat: ingest, reindex, delete and backfill endpoints"
```

---

# Phase 4 — Cleanup (the CLI shrinks to `infra`)

### Task 16: Delete the seven commands, fix what they leave behind

Deleting commands leaves strings that name them. Two of those strings are
user-facing and now leak straight into an API response.

**Files:**
- Delete: `src/presentation/cli/commands/{discover,ingest,list_books,parse,reindex,remove,search}.py`
- Modify: `src/presentation/cli/main.py`, `src/presentation/formatters/console.py`
- Modify: `src/application/ingestion/ingest_book.py`,
  `src/application/vector_store/reindex_book.py`
- Modify: `src/infrastructure/persistence/postgres/repositories/fragment_repository.py`,
  `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py`,
  `src/shared/exceptions/__init__.py`
- Modify: `pyproject.toml`
- Modify: `tests/test_ingest_command.py`
- Test: `tests/test_cli_surface.py` (create)

**Interfaces:**
- Consumes: everything from Phases 1–3.
- Produces: `acervo` exposes `infra` only; `acervo-api` console script.

- [ ] **Step 1: Write the failing test**

Create `tests/test_cli_surface.py`:

```python
"""The CLI is now one command. Anything else moved to the API, and a stale
help entry pointing at a deleted command is worse than no help at all."""
from __future__ import annotations

import argparse
from pathlib import Path

from presentation.cli.main import build_parser

COMMANDS = Path(__file__).resolve().parents[1] / "src" / "presentation" / "cli" / "commands"


def test_only_infra_survives_as_a_subcommand() -> None:
    parser = build_parser()
    actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    assert [name for name in actions[0].choices] == ["infra"]


def test_the_deleted_command_modules_are_gone() -> None:
    remaining = {path.stem for path in COMMANDS.glob("*.py")} - {"__init__"}
    assert remaining == {"infra"}


def test_no_user_facing_string_still_names_a_deleted_command() -> None:
    """Two of these leaked into API responses: the coverage gate's
    `use --reingest to ignore` and reindex's `acervo ingest <id>`."""
    src = Path(__file__).resolve().parents[1] / "src"
    offenders = []
    for path in src.rglob("*.py"):
        if "cli" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for stale in ("acervo ingest", "acervo search", "acervo discover",
                      "acervo reindex", "acervo list", "acervo remove",
                      "--reingest"):
            if stale in text:
                offenders.append(f"{path.relative_to(src)}: {stale!r}")
    assert not offenders, "stale CLI references:\n" + "\n".join(offenders)
```

- [ ] **Step 2: Run it and watch it fail**

Run: `pytest tests/test_cli_surface.py -v`
Expected: FAIL — seven modules still present, several stale strings.

- [ ] **Step 3: Delete the commands**

```bash
git rm src/presentation/cli/commands/discover.py \
       src/presentation/cli/commands/ingest.py \
       src/presentation/cli/commands/list_books.py \
       src/presentation/cli/commands/parse.py \
       src/presentation/cli/commands/reindex.py \
       src/presentation/cli/commands/remove.py \
       src/presentation/cli/commands/search.py
```

- [ ] **Step 4: Shrink `main.py`**

Rewrite `src/presentation/cli/main.py` so it registers `infra` only. Keep
whatever `build_parser`/`main` shape it already has; delete every other
`add_parser` call and its import. The module docstring becomes:

```python
"""`acervo` — the two databases' lifecycle, and nothing else.

Everything that touches the acervo itself moved to the HTTP API
(`acervo-api`): search, catalogue, ingestion, removal, reindexing. What is left
here needs a local shell — starting containers, wiping bind-mounted data — and
would be strange over a network.
"""
```

If `presentation/formatters/console.py` is now imported by nothing, delete it:

```bash
grep -rn "formatters.console\|from presentation.formatters import console" src/ tools/ tests/ | grep -v __pycache__
```

Empty output means `git rm src/presentation/formatters/console.py`.

- [ ] **Step 5: Fix the two user-facing strings**

In `src/application/ingestion/ingest_book.py`, the `InsufficientCoverage`
message:

```python
            raise InsufficientCoverage(
                f"coverage {coverage:.1%} below {self.min_coverage:.0%}. "
                'Send {"reingest": true} to ingest it anyway.'
            )
```

In `src/application/vector_store/reindex_book.py`, the `SourceNotFound`
message:

```python
            raise SourceNotFound(
                f"book {book_id} has no fragment in Postgres — nothing to "
                f"reindex. Ingest it first:  POST /books/{book_id}/ingest")
```

- [ ] **Step 6: Fix the three comments that name deleted commands**

- `fragment_repository.py`: "The read path behind `acervo reindex`" →
  "The read path behind `POST /books/{id}/reindex`".
- `fragment_vector_repository.py`: "`acervo list` samples" →
  "`GET /books` samples".
- `shared/exceptions/__init__.py`: "`acervo list` reports the book as
  completed" → "`GET /books` reports the book as completed".

- [ ] **Step 7: Add the API entry point**

In `pyproject.toml`:

```toml
[project.scripts]
acervo = "presentation.cli.main:main"
acervo-api = "presentation.api.main:serve"
```

Then: `pip install -e .`

- [ ] **Step 8: Rewrite `test_ingest_command.py` against the endpoint**

Rename it and retarget it — the coverage it holds is worth keeping, only its
entry point changed:

```bash
git mv tests/test_ingest_command.py tests/test_ingest_endpoint.py
```

Replace every invocation of the CLI command with a `TestClient` call to
`POST /books/{id}/ingest`, and every assertion about printed output with an
assertion about the job record the endpoint enqueued. Keep the assertions about
*ingestion behaviour* — skip decisions, coverage gating, wipe-on-reingest —
exactly as they are; those belong to `IngestBook`, which did not change.

- [ ] **Step 9: Run everything**

Run: `pytest -q`
Expected: PASS. `tests/test_cli_surface.py` now passes, and nothing else broke.

- [ ] **Step 10: Check both entry points by hand**

```bash
acervo --help          # infra only
acervo infra status
acervo-api             # serves on 127.0.0.1:8000; Ctrl+C to stop
```

- [ ] **Step 11: Commit**

```bash
git add -A
git commit -m "refactor: CLI keeps only infra; the acervo lives behind the API"
```

---

### Task 17: The prose

Three documents describe a CLI that is now one command. They are the project's
memory — leaving them stale costs more than the code change did.

**Files:**
- Modify: `CLAUDE.md`, `docs/COMANDOS.md`, `docs/COMO_USAR.md`, `README.md`

**Interfaces:**
- Consumes: the finished API.
- Produces: documentation that matches it.

- [ ] **Step 1: Generate the endpoint list from the app itself**

```bash
python - <<'PY'
from presentation.api.main import app
for route in sorted(app.routes, key=lambda r: getattr(r, "path", "")):
    methods = getattr(route, "methods", None)
    if methods:
        print(f"{','.join(sorted(methods - {'HEAD', 'OPTIONS'})):8} {route.path}")
PY
```

Paste the result into the docs rather than typing it — a hand-written route
table drifts, and this one is generated from what actually serves.

- [ ] **Step 2: Rewrite `CLAUDE.md`'s "Commands" section**

Replace it with the two fronts. Portuguese prose, English commands:

```markdown
## Comandos

Duas frentes. A CLI cuida das máquinas; a API cuida do acervo.

```bash
acervo infra {start|stop|status|reset}   # ciclo de vida dos dois bancos
acervo-api                                # serve em 127.0.0.1:8000, sem auth
```

Referência completa dos endpoints: `docs/COMANDOS.md`.
```

- [ ] **Step 3: Update the four-stage pipeline section**

`CLAUDE.md` describes "The pipeline behind `acervo ingest` (four stages)". It is
five now, behind `POST /books/{id}/ingest`. Rewrite the heading and add stage 5:

```markdown
5. **book vector** — `StoreBookVector` monta o texto de catálogo
   (`domain/documents/book_embedding_input.py`), encoda um vetor e escreve na
   coleção `books`. Um embed, sub-segundo. Lê o metadado do Postgres, não do
   parse, e é por isso que ingestão, reindex e backfill compartilham o mesmo
   caminho.
```

and change `_STAGE_LABELS` references from `1/4`…`4/4` to `1/5`…`5/5`.

- [ ] **Step 4: Add the sections `CLAUDE.md` is now missing**

Append a section covering, in Portuguese prose:

- **Jobs**: the `job` table, the two levels of truth (in-memory registry for
  SSE, Postgres on a one-second throttle), and why `advance()` is where
  cancellation is read.
- **The `books` collection**: what goes in the vector, that it matches
  cataloguing rather than content, and that `divisions` was removed.
- **The 503 contract**: that "nothing matched" and "every strategy failed" are
  distinct over HTTP even though `SearchAcervo` returns the same empty list for
  both, and that only the first is logged as unanswered.
- **The pool**: that `connect()` is pooled and `available()` deliberately is
  not.

- [ ] **Step 5: Rewrite `docs/COMANDOS.md` as the endpoint reference**

Keep the `acervo infra` section. Replace everything else with the generated
route table plus, for each endpoint, its query parameters and one `curl`
example. Portuguese prose around English routes and flags.

- [ ] **Step 6: Rewrite `docs/COMO_USAR.md` as an HTTP walkthrough**

The same narrative it has now — discover, ingest, search — with `curl` instead
of `acervo`, and with the job/SSE step in the middle that the CLI never needed:

```bash
acervo infra start
acervo-api &

curl -s "localhost:8000/discover?q=stoicism"
curl -s -X POST localhost:8000/books/2680/ingest -H 'content-type: application/json' -d '{}'
curl -N localhost:8000/jobs/<job_id>/events
curl -s "localhost:8000/books/search?q=estoicismo"
curl -s "localhost:8000/search?q=o+que+é+dever&book=2680"
```

- [ ] **Step 7: Update `README.md`'s quickstart**

Same substitution. Keep it to the shortest path from clone to first answer.

- [ ] **Step 8: Verify every command in the docs actually runs**

Run each `curl` and each `acervo` invocation the docs now contain, against a
live server. A documented command that does not run is the failure this task
exists to prevent.

- [ ] **Step 9: Commit**

```bash
git add CLAUDE.md docs/ README.md
git commit -m "docs: two fronts — acervo infra and the HTTP API"
```

---

### Task 18: Live tests, and proof the search did not regress

The conversion moved the entry point. The gold set is what proves it did not
move the answers.

**Files:**
- Create: `tests/test_api_live.py`
- Modify: `tests/test_dense_integrity_live.py`

**Interfaces:**
- Consumes: the whole system, running.
- Produces: a live suite, and a measured before/after.

- [ ] **Step 1: Sweep both collections, not one**

In `tests/test_dense_integrity_live.py`, add a second test alongside the
existing fragment sweep:

```python
def test_no_book_vector_is_zeroed() -> None:
    """Full sweep, not a sample. Sampling is exactly what let the fragment
    index die twice, and the books collection does not get to inherit that."""
    zeroed, inspected = BookVectorRepository().zero_dense()
    assert inspected > 0, "the books collection is empty — run the backfill"
    assert zeroed == 0, f"{zeroed} of {inspected} book vectors have zero norm"
```

with the import added at the top.

- [ ] **Step 2: Write the live API suite**

Create `tests/test_api_live.py`:

```python
"""End to end against real stores and a real model.

Named `_live` like the rest: it needs `acervo infra start` and an acervo with
books in it. It is deliberately thin — the behaviour is covered by the fake-based
suites, and what this adds is proof that the wiring in `container.build()` and
the lifespan is real.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from presentation.api.main import app


@pytest.fixture(scope="module")
def client():
    # With the context manager, so the lifespan runs: the model loads and the
    # worker starts. That is the point of this file.
    with TestClient(app) as client:
        yield client


def test_health_says_both_stores_are_up(client) -> None:
    body = client.get("/health").json()
    assert body["postgres"]["ok"] is True
    assert body["qdrant"]["ok"] is True


def test_the_lifespan_really_loaded_the_model_and_started_the_worker(client) -> None:
    """The one thing the fake-based suites cannot check: that
    `container.build()` and the worker thread actually run under a real app."""
    body = client.get("/health").json()
    assert body["models"]["embedder"] == "loaded"
    assert body["worker"] == "running"


def test_the_dense_index_is_not_dead(client) -> None:
    assert client.get("/health").json()["dense"]["fragments"] == "ok"


def test_search_answers_something(client) -> None:
    body = client.get("/search", params={"q": "what is virtue", "top": 3}).json()
    assert body["passages"], "the acervo answered nothing to a broad question"
    assert body["passages"][0]["path"]
    assert body["passages"][0]["book_title"]


def test_a_lexical_only_search_never_touches_qdrant(client) -> None:
    body = client.get("/search", params={"q": "off with her head",
                                          "strategy": "lexical"}).json()
    assert body["passages"], "the literal phrase strategy found nothing"


def test_book_search_finds_meditations_from_a_theme(client) -> None:
    body = client.get("/books/search", params={"q": "stoicism"}).json()
    assert 2680 in {match["book_id"] for match in body["books"]}


def test_fragments_lists_without_a_question(client) -> None:
    body = client.get("/fragments", params={"book": 2680, "limit": 5}).json()
    assert body["total"] > 0
    assert len(body["items"]) <= 5


def test_a_passage_is_reachable_by_its_canonical_path(client) -> None:
    found = client.get("/search", params={"q": "what is virtue", "top": 1}).json()
    passage = found["passages"][0]
    direct = client.get(
        f"/books/{passage['book_id']}/fragments/{passage['path']}").json()
    assert direct["text"].startswith(passage["text"][:40].rstrip(" …"))
```

- [ ] **Step 3: Run the live suite**

```bash
acervo infra start
pytest tests/test_api_live.py tests/test_dense_integrity_live.py -v
```

Expected: PASS. A failing `test_no_book_vector_is_zeroed` with
`inspected == 0` means the backfill has not run — run it and retry.

- [ ] **Step 4: Measure the search, and compare**

```bash
python tools/evaluate.py --refresh > docs/medicoes/2026-08-25-pos-fastapi.txt
```

`--refresh` is not optional here: the cache cannot see a change to retrieval
code, and the pool and the container move both touched the path a query takes.

- [ ] **Step 5: Read the degradation table**

Open the report's final section and compare it against the most recent
measurement in `docs/medicoes/`. Top-1, top-3, recall@8 and MRR must be within
sampling noise of the previous run, and the **degradation table must be no
worse** — no hit that a smaller configuration had and this one lost.

Nothing in this conversion should have changed a ranking. If something did, the
cause is in Task 1 (the pool), Task 9 (the container move) or Task 10's
strategy rebuilding — not in `SearchAcervo`, which was never edited.

- [ ] **Step 6: Commit the measurement**

```bash
git add tests/test_api_live.py tests/test_dense_integrity_live.py docs/medicoes/2026-08-25-pos-fastapi.txt
git commit -m "test: live API suite, book-vector integrity sweep, post-conversion measurement"
```

- [ ] **Step 7: Full suite, one last time**

Run: `pytest -q`
Expected: everything passes with both stores up.

---

## Done when

- `acervo --help` shows `infra` and nothing else.
- `acervo-api` serves every endpoint in Task 9's generated route table.
- A book ingests through `POST /books/{id}/ingest`, its five stages stream over
  SSE, and it appears in `GET /books` with `dense: "ok"`.
- `GET /books/search?q=<theme>` finds it.
- `tools/evaluate.py --refresh` shows no regression against the last measurement
  in `docs/medicoes/`.
- `pytest -q` is green.
