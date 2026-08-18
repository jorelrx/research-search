# Ingestão idempotente e retomável — plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `acervo ingest <id>` de um livro já ingerido custa uma query; de um livro parcialmente vetorizado, encoda só o que falta.

**Architecture:** `IngestBook` passa a ler o estado gravado na tabela `ingestion` antes de executar e escolhe entre pular, retomar, reingerir ou executar do zero. O estágio 4 vira retomável por fragmento perguntando ao próprio Qdrant quais janelas já existem — nenhum estado paralelo é criado. A responsabilidade de apagar sai do `upsert_fragments` e passa para quem chama, que é o que torna a retomada possível.

**Tech Stack:** Python 3.12, psycopg 3, qdrant-client, pytest. Clean Architecture em `src/` (`domain` → `application` → `infrastructure` → `presentation` + `shared`).

**Spec:** `docs/superpowers/specs/2026-08-18-ingestao-idempotente-design.md`

## Global Constraints

- **Interpretador:** `py -3.12`. O `python` do PATH é outro ambiente e **não** tem `psycopg`/`qdrant_client`. Todo comando de teste deste plano usa `py -3.12 -m pytest`.
- **Baseline da suíte antes de começar:** `242 passed, 2 failed, 2 skipped`. As duas falhas são `tests/test_verify_gold.py::test_postgres_corpus_finds_a_literal_that_is_in_the_acervo` e `::test_postgres_corpus_matches_across_typographic_quotes`, e são **pré-existentes**: o gabarito espera os livros 11, 1656, 22622 e 55752 ingeridos e só o 1656 está. Não são regressão e não devem ser "consertadas" aqui.
- **Regra de dependência**, verificada por `tests/test_dependency_rule.py`: `domain` importa só stdlib; `application` importa `domain` + `shared`, nunca `infrastructure`/`presentation`; `shared` não importa nenhuma das outras.
- **Idioma:** identificadores, docstrings, comentários e help de CLI em inglês. Prosa de documentação (`docs/*.md`, `CLAUDE.md`) em português, com identificadores e comandos citados em inglês.
- **Sem migração de schema.** Nenhuma tabela ou coluna nova. O projeto resolve schema com `acervo infra reset`.
- **Nada de retrieval é tocado.** Nenhuma tarefa aqui altera estratégia de busca, fusão ou janelas, então `tools/evaluate.py` não precisa ser rodado nem com `--refresh`.
- **Versões fixas de serviço:** `postgres:16` e `qdrant/qdrant:v1.12.4`.

---

## Estrutura de arquivos

**Criados:**

| Arquivo | Responsabilidade |
|---|---|
| `src/domain/ingestion/ingestion_state.py` | A dataclass `IngestionState` e as duas perguntas que se faz a ela. |
| `tests/test_ingestion_state.py` | `IngestionState` (puro) e `IngestionStateRepository.state_of` (com conexão falsa). |
| `tests/test_vector_inventory.py` | `existing_windows` e `delete_windows` com um cliente Qdrant falso. |
| `tests/test_port_conformance.py` | Todo adapter satisfaz o `Protocol` que diz implementar. |
| `tests/test_ingest_resume.py` | A tabela de decisão de `IngestBook`, com fakes. |
| `tests/test_vector_inventory_live.py` | `existing_windows` contra um Qdrant real; pula sem infra. |

**Modificados:**

| Arquivo | O que muda |
|---|---|
| `src/domain/documents/ports.py` | Ganha `IngestionStateReader`. |
| `src/domain/vector_store/ports.py` | Passa a descrever o adapter real; ganha `VectorInventory` e `delete_windows`. |
| `src/infrastructure/persistence/postgres/repositories/ingestion_repository.py` | Ganha `state_of`. |
| `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py` | Ganha `existing_windows` e `delete_windows`; `upsert_fragments` perde o apagamento. |
| `src/application/vector_store/store_vectors.py` | Retomada por fragmento; passa a apagar explicitamente quando não há inventário. |
| `src/application/ingestion/ingest_book.py` | Decisão de pular/retomar/reingerir; `force` vira `reingest`. |
| `tests/test_store_vectors.py` | Fakes ganham os métodos novos; casos de retomada. |
| `src/presentation/cli/container.py` | Liga o inventário, o leitor de estado e o `RemoveBook`. |
| `src/presentation/cli/commands/ingest.py` | `--force` vira `--reingest`. |
| `src/presentation/cli/commands/discover.py` | Idem, no repasse de `--ingest-all`. |
| `docs/COMANDOS.md`, `docs/COMO_USAR.md`, `docs/modelo_estruturado.md`, `CLAUDE.md` | Texto da flag e da mensagem de erro. |

---

## Task 1: `IngestionState` e a leitura do estado

**Files:**
- Create: `src/domain/ingestion/ingestion_state.py`
- Create: `tests/test_ingestion_state.py`
- Modify: `src/domain/documents/ports.py:40-42`
- Modify: `src/infrastructure/persistence/postgres/repositories/ingestion_repository.py`

**Interfaces:**
- Consumes: `domain.ingestion.ingestion_stage` (`COMPLETED`, `OK`), que já existe.
- Produces: `IngestionState(book_id: int, stage: str, status: str, chunker_version: str, model_version: str)` com `versions_match(chunker_version: str, model_version: str) -> bool` e `completed_with(chunker_version: str, model_version: str) -> bool`; o Protocol `IngestionStateReader.state_of(book_id: int) -> IngestionState | None`; e `IngestionStateRepository.state_of` com a mesma assinatura. As tasks 5 e 6 dependem desses nomes.

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_ingestion_state.py`:

```python
"""The state the ingestion table already records, and nobody reads.

`state_of` is what turns `ingestion` from a log into a decision. The
positional test below is the same guard `test_fragment_repository.py` uses:
feed a row whose value at position i IS the column name at position i, and
every attribute must come back holding its own name. Reordering the SELECT
without reordering the unpacking is otherwise silent.
"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from domain.ingestion.ingestion_state import IngestionState
from infrastructure.persistence.postgres.repositories import ingestion_repository
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)

CHUNKER = "1.0"
MODEL = "BAAI/bge-m3"


def _patch_connection(monkeypatch, row) -> None:
    """Replaces `connect` with one that always answers `row` to fetchone."""
    cursor = SimpleNamespace(execute=lambda *args, **kwargs: None,
                             fetchone=lambda: row)

    @contextmanager
    def cursor_context():
        yield cursor

    connection = SimpleNamespace(cursor=cursor_context)

    @contextmanager
    def connect():
        yield connection

    monkeypatch.setattr(ingestion_repository, "connect", connect)


def test_a_book_that_was_never_ingested_has_no_state(monkeypatch) -> None:
    _patch_connection(monkeypatch, None)

    assert IngestionStateRepository().state_of(1656) is None


def test_every_column_lands_in_its_own_attribute(monkeypatch) -> None:
    _patch_connection(monkeypatch,
                      ("stage", "status", "chunker_version", "model_version"))

    state = IngestionStateRepository().state_of(1656)

    assert state == IngestionState(
        book_id=1656, stage="stage", status="status",
        chunker_version="chunker_version", model_version="model_version")


def test_completed_with_the_same_versions_is_nothing_left_to_do() -> None:
    state = IngestionState(1656, "completed", "ok", CHUNKER, MODEL)

    assert state.completed_with(CHUNKER, MODEL)


def test_a_stage_short_of_completed_is_not_done() -> None:
    state = IngestionState(1656, "text", "ok", CHUNKER, MODEL)

    assert not state.completed_with(CHUNKER, MODEL)
    assert state.versions_match(CHUNKER, MODEL)


def test_a_failed_completion_is_not_a_completion() -> None:
    state = IngestionState(1656, "completed", "error", CHUNKER, MODEL)

    assert not state.completed_with(CHUNKER, MODEL)


def test_a_different_chunker_invalidates_everything() -> None:
    state = IngestionState(1656, "completed", "ok", "0.9", MODEL)

    assert not state.versions_match(CHUNKER, MODEL)
    assert not state.completed_with(CHUNKER, MODEL)


def test_a_different_model_invalidates_everything() -> None:
    state = IngestionState(1656, "completed", "ok", CHUNKER, "BAAI/bge-m3-old")

    assert not state.versions_match(CHUNKER, MODEL)
    assert not state.completed_with(CHUNKER, MODEL)
```

- [ ] **Step 2: Rodar para ver falhar**

Run: `py -3.12 -m pytest tests/test_ingestion_state.py -q`
Expected: FAIL na coleta, `ModuleNotFoundError: No module named 'domain.ingestion.ingestion_state'`.

- [ ] **Step 3: Criar a dataclass de domínio**

Criar `src/domain/ingestion/ingestion_state.py`:

```python
"""What the stores remember about a book's last ingestion.

`ingestion` has recorded stage, chunker and model since the schema was
written; until now nothing read it back to decide whether there was any work
left to do.
"""
from __future__ import annotations

from dataclasses import dataclass

from .ingestion_stage import COMPLETED, OK


@dataclass(frozen=True)
class IngestionState:
    book_id: int
    stage: str
    status: str
    chunker_version: str
    model_version: str

    def versions_match(self, chunker_version: str, model_version: str) -> bool:
        """Whether what is stored can be resumed at all.

        A different chunker moves every fragment path, and a different model
        puts the stored vectors in another space. Either way what is on disk
        cannot be extended — only replaced.
        """
        return (self.chunker_version == chunker_version
                and self.model_version == model_version)

    def completed_with(self, chunker_version: str, model_version: str) -> bool:
        """Whether there is nothing left to do for these versions."""
        return (self.stage == COMPLETED and self.status == OK
                and self.versions_match(chunker_version, model_version))
```

- [ ] **Step 4: Adicionar o port de leitura**

Em `src/domain/documents/ports.py`, importar a dataclass logo abaixo do import de `Fragment` (linha 6):

```python
from domain.ingestion.ingestion_state import IngestionState
```

e acrescentar ao final do arquivo, depois de `IngestionStateWriter`:

```python
class IngestionStateReader(Protocol):
    def state_of(self, book_id: int) -> IngestionState | None: ...
```

- [ ] **Step 5: Implementar `state_of` no repositório**

Em `src/infrastructure/persistence/postgres/repositories/ingestion_repository.py`, importar a dataclass no topo:

```python
from domain.ingestion.ingestion_state import IngestionState
```

e acrescentar o método à classe, depois de `get_state`:

```python
    def state_of(self, book_id: int) -> IngestionState | None:
        """The last recorded state of a book's ingestion, versions included.

        `get_state` above drops the two version columns, which are exactly
        what tells a resumable ingestion from an impossible one.
        """
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT stage, status, chunker_version, model_version
                      FROM ingestion
                     WHERE book_id = %s
                    """,
                    (book_id,)
                )
                row = cursor.fetchone()

        if row is None:
            return None
        return IngestionState(book_id=book_id, stage=row[0], status=row[1],
                              chunker_version=row[2], model_version=row[3])
```

- [ ] **Step 6: Rodar os testes**

Run: `py -3.12 -m pytest tests/test_ingestion_state.py tests/test_dependency_rule.py -q`
Expected: PASS em tudo. A regra de dependência importa: `domain/ingestion/ingestion_state.py` só pode importar stdlib e outros módulos de `domain`.

- [ ] **Step 7: Commit**

```bash
git add src/domain/ingestion/ingestion_state.py src/domain/documents/ports.py src/infrastructure/persistence/postgres/repositories/ingestion_repository.py tests/test_ingestion_state.py
git commit -m "feat: read back the ingestion state the table already records"
```

---

## Task 2: o inventário de vetores no Qdrant

**Files:**
- Modify: `src/domain/vector_store/ports.py` (arquivo inteiro)
- Modify: `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py`
- Create: `tests/test_vector_inventory.py`

**Interfaces:**
- Consumes: `point_id(key: str) -> str` de `infrastructure.embeddings.bge_m3`, já importado pelo repositório na linha 8.
- Produces: `VectorInventory.existing_windows(book_id: int) -> dict[str, int]` (path do fragmento → janelas gravadas) e `VectorWriter.delete_windows(book_id: int, windows: dict[str, int]) -> None`. A task 4 depende dos dois.

**Nota:** esta task **não** mexe no apagamento dentro de `upsert_fragments`. Ela só acrescenta capacidade; mover a responsabilidade é a task 4, junto de quem passa a exercê-la. Assim nenhuma das duas deixa o sistema num estado que gera órfão.

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_vector_inventory.py`:

```python
"""What Qdrant already holds for a book, read without moving a vector.

Two things here have no fake-proof alternative and are pinned on purpose: the
scroll must follow `next_page_offset` (a single page would silently under-count
a long book, and under-counting means re-encoding), and the deletion must
address points by id — the payload has no index on `path`, and creating one on
an existing collection is not something `create_collections` does.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from infrastructure.embeddings.bge_m3 import point_id
from infrastructure.persistence.qdrant.repositories import fragment_vector_repository
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)


def _point(path: str):
    return SimpleNamespace(payload={"path": path})


class FakeQdrant:
    """Answers `scroll` from a queue of (points, next_offset) pages."""

    def __init__(self, pages) -> None:
        self.pages = list(pages)
        self.scroll_calls: list[dict] = []
        self.deleted: dict | None = None

    def scroll(self, **kwargs):
        self.scroll_calls.append(kwargs)
        return self.pages.pop(0)

    def delete(self, **kwargs) -> None:
        self.deleted = kwargs


@pytest.fixture
def qdrant(monkeypatch):
    def install(pages):
        fake = FakeQdrant(pages)
        monkeypatch.setattr(fragment_vector_repository, "client", lambda: fake)
        return fake
    return install


def test_windows_are_counted_per_fragment_path(qdrant) -> None:
    fake = qdrant([([_point("2.f1"), _point("2.f1"), _point("2.f2")], None)])

    assert FragmentVectorRepository().existing_windows(1656) == {"2.f1": 2, "2.f2": 1}


def test_a_book_with_no_vectors_is_an_empty_inventory(qdrant) -> None:
    qdrant([([], None)])

    assert FragmentVectorRepository().existing_windows(1656) == {}


def test_the_scroll_follows_the_offset_until_it_runs_out(qdrant) -> None:
    fake = qdrant([
        ([_point("2.f1"), _point("2.f1")], "page-2"),
        ([_point("2.f1"), _point("2.f2")], None),
    ])

    counts = FragmentVectorRepository().existing_windows(1656)

    assert counts == {"2.f1": 3, "2.f2": 1}
    assert len(fake.scroll_calls) == 2
    assert fake.scroll_calls[0]["offset"] is None
    assert fake.scroll_calls[1]["offset"] == "page-2"


def test_the_scroll_asks_for_no_vectors_and_one_payload_field(qdrant) -> None:
    """This runs before every resumable stage 4; the vectors are the whole
    point of not moving anything."""
    fake = qdrant([([], None)])

    FragmentVectorRepository().existing_windows(1656)

    assert fake.scroll_calls[0]["with_vectors"] is False
    assert fake.scroll_calls[0]["with_payload"] == ["path"]


def test_deleting_windows_addresses_every_point_by_id(qdrant) -> None:
    fake = qdrant([])

    FragmentVectorRepository().delete_windows(1656, {"2.f1": 2, "2.f9": 1})

    assert fake.deleted is not None
    assert set(fake.deleted["points_selector"].points) == {
        point_id("1656:2.f1#0"),
        point_id("1656:2.f1#1"),
        point_id("1656:2.f9#0"),
    }


def test_deleting_nothing_touches_qdrant_at_all(qdrant) -> None:
    fake = qdrant([])

    FragmentVectorRepository().delete_windows(1656, {})

    assert fake.deleted is None
```

- [ ] **Step 2: Rodar para ver falhar**

Run: `py -3.12 -m pytest tests/test_vector_inventory.py -q`
Expected: FAIL com `AttributeError: 'FragmentVectorRepository' object has no attribute 'existing_windows'`.

- [ ] **Step 3: Corrigir o port para descrever o adapter real**

Substituir o conteúdo de `src/domain/vector_store/ports.py`:

```python
"""Vector store interfaces. Read and write are different types on purpose."""
from __future__ import annotations

from typing import Protocol


class VectorInventory(Protocol):
    """What is already stored for a book: fragment path -> windows written."""

    def existing_windows(self, book_id: int) -> dict[str, int]: ...


class VectorWriter(Protocol):
    def upsert_fragments(self, fragments: list[dict]) -> int: ...

    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None: ...

    def delete_for_book(self, book_id: int) -> None: ...
```

O que estava escrito aqui antes — `upsert_points(collection, points)` e `delete_for_book(collection, book_id)` — nunca existiu em nenhum adapter. A task 3 impede que isso volte a acontecer.

- [ ] **Step 4: Implementar os dois métodos no adapter**

Em `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py`, acrescentar a constante junto de `_UPSERT_BATCH` (linha 12):

```python
_SCROLL_PAGE = 256
```

e os dois métodos ao final da classe, depois de `delete_for_book`:

```python
    def existing_windows(self, book_id: int) -> dict[str, int]:
        """Fragment path -> how many of its windows are already stored.

        Payload only, no vectors: this runs before a resumable stage 4, and
        the vectors are exactly what the resume exists to avoid moving.
        """
        qd = client()
        counts: dict[str, int] = {}
        offset = None
        while True:
            points, offset = qd.scroll(
                collection_name=settings().fragments_collection,
                scroll_filter=models.Filter(must=[
                    models.FieldCondition(
                        key="book_id",
                        match=models.MatchValue(value=book_id)
                    )
                ]),
                limit=_SCROLL_PAGE,
                offset=offset,
                with_payload=["path"],
                with_vectors=False,
            )
            for point in points:
                path = point.payload["path"]
                counts[path] = counts.get(path, 0) + 1
            if offset is None:
                return counts

    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None:
        """Delete every window of the given fragment paths, by id.

        A point id is `uuid5` over `f"{book_id}:{path}#{index}"`, so knowing
        how many windows a path has is enough to name all of them. That avoids
        needing a payload index on `path`, which the collection does not have
        and `create_collections` would not add to a collection that already
        exists.
        """
        if not windows:
            return
        ids = [point_id(f"{book_id}:{path}#{index}")
               for path, count in windows.items()
               for index in range(count)]
        client().delete(
            collection_name=settings().fragments_collection,
            points_selector=models.PointIdsList(points=ids),
            wait=True,
        )
```

- [ ] **Step 5: Rodar os testes**

Run: `py -3.12 -m pytest tests/test_vector_inventory.py -q`
Expected: PASS, 6 testes.

- [ ] **Step 6: Commit**

```bash
git add src/domain/vector_store/ports.py src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py tests/test_vector_inventory.py
git commit -m "feat: ask Qdrant what it already holds for a book"
```

---

## Task 3: nenhum port volta a mentir

**Files:**
- Create: `tests/test_port_conformance.py`

**Interfaces:**
- Consumes: os `Protocol`s de `domain/documents/ports.py` e `domain/vector_store/ports.py`, e os adapters concretos de `infrastructure/persistence/`.
- Produces: nada que outra task use. É uma rede de segurança.

**Contexto:** `VectorWriter` descrevia uma interface que nenhum adapter implementava, e nada acusou. Este teste é o motivo de isso não se repetir. Compara **nomes de parâmetros**, não anotações: com `from __future__ import annotations` as anotações são strings, e comparar strings acusaria diferença cosmética entre `list[dict]` e `list[dict[str, Any]]` sem que houvesse incompatibilidade real.

- [ ] **Step 1: Escrever o teste**

Criar `tests/test_port_conformance.py`:

```python
"""A Protocol nobody checks is a comment.

`domain/vector_store/ports.py` declared `upsert_points(collection, points)`
and `delete_for_book(collection, book_id)` while the only adapter had
`upsert_fragments(fragments)` and `delete_for_book(book_id)`. Both files were
edited over months, neither ever failed a test. This is that test.

Parameter names are compared, not annotations: `from __future__ import
annotations` turns every annotation into a string, and comparing strings would
flag cosmetic differences as drift.
"""
from __future__ import annotations

import inspect

import pytest

from domain.documents.ports import (
    BookWriter,
    FragmentReader,
    FragmentWriter,
    IngestionStateReader,
    IngestionStateWriter,
    NoteReader,
)
from domain.vector_store.ports import VectorInventory, VectorWriter
from infrastructure.persistence.postgres.repositories.book_repository import (
    BookRepository,
)
from infrastructure.persistence.postgres.repositories.fragment_repository import (
    FragmentRepository,
)
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)
from infrastructure.persistence.postgres.repositories.note_repository import (
    NoteRepository,
)
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)

PAIRS = [
    (VectorWriter, FragmentVectorRepository),
    (VectorInventory, FragmentVectorRepository),
    (IngestionStateReader, IngestionStateRepository),
    (IngestionStateWriter, IngestionStateRepository),
    (BookWriter, BookRepository),
    (FragmentWriter, FragmentRepository),
    (FragmentReader, FragmentRepository),
    (NoteReader, NoteRepository),
]


def _declared_methods(protocol) -> list[str]:
    return sorted(name for name in vars(protocol)
                  if not name.startswith("_") and callable(vars(protocol)[name]))


@pytest.mark.parametrize(
    "protocol,adapter", PAIRS,
    ids=[f"{p.__name__}-{a.__name__}" for p, a in PAIRS])
def test_the_adapter_implements_the_port_it_claims(protocol, adapter) -> None:
    for name in _declared_methods(protocol):
        assert hasattr(adapter, name), (
            f"{adapter.__name__} does not implement "
            f"{protocol.__name__}.{name}")
        expected = list(inspect.signature(getattr(protocol, name)).parameters)
        actual = list(inspect.signature(getattr(adapter, name)).parameters)
        assert expected == actual, (
            f"{adapter.__name__}.{name}({', '.join(actual)}) does not match "
            f"{protocol.__name__}.{name}({', '.join(expected)})")
```

- [ ] **Step 2: Rodar e ler o resultado com atenção**

Run: `py -3.12 -m pytest tests/test_port_conformance.py -v`
Expected: PASS nos 8 pares. As tasks 1 e 2 já alinharam os dois que estavam quebrados.

**Se algum par falhar**, decida assim e não improvise:
- O port é quase sempre quem envelheceu, porque o composition root chama o adapter e o adapter é o que funciona em produção. Corrija o port para descrever o adapter.
- Só corrija o adapter se o port descrever algo que o `container.py` realmente chama e o adapter não oferece — aí é bug de verdade, e o teste achou um.
- Se o conserto for maior que editar uma assinatura, remova aquele par de `PAIRS`, registre o achado em `docs/superpowers/specs/2026-08-18-ingestao-idempotente-design.md` na seção 9 (Riscos) e siga. Isso é escopo de outra task, não desta.

- [ ] **Step 3: Commit**

```bash
git add tests/test_port_conformance.py
git commit -m "test: every adapter must satisfy the port it claims"
```

---

## Task 4: `StoreVectors` encoda só o que falta

**Files:**
- Modify: `src/application/vector_store/store_vectors.py` (arquivo inteiro)
- Modify: `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py:27-30`
- Modify: `tests/test_store_vectors.py`

**Interfaces:**
- Consumes: `VectorInventory.existing_windows` e `VectorWriter.delete_windows` da task 2.
- Produces: `StoreVectors(vector_writer, embedding_model, slicer, progress=..., inventory=None)`. O parâmetro `inventory` é o último e tem default `None`; o retorno continua sendo o número de pontos **efetivamente gravados nesta chamada** (fragmento reaproveitado não conta). A task 6 passa o inventário.

- [ ] **Step 1: Escrever os testes que falham**

Em `tests/test_store_vectors.py`, substituir a classe `NullWriter` (o `StoreVectors` novo chama `delete_for_book` quando não há inventário, e a classe atual não tem o método) e acrescentar os fakes e os casos novos. Substituir:

```python
class NullWriter:
    def upsert_fragments(self, fragments: list[dict]) -> int:
        return sum(len(f["windows"]) for f in fragments)
```

por:

```python
class RecordingWriter:
    """Implements domain.vector_store.ports.VectorWriter, recording every call."""

    def __init__(self) -> None:
        self.upserted: list[dict] = []
        self.wiped_books: list[int] = []
        self.deleted_windows: list[tuple[int, dict[str, int]]] = []

    def upsert_fragments(self, fragments: list[dict]) -> int:
        self.upserted.extend(fragments)
        return sum(len(f["windows"]) for f in fragments)

    def delete_for_book(self, book_id: int) -> None:
        self.wiped_books.append(book_id)

    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None:
        self.deleted_windows.append((book_id, dict(windows)))


class FakeInventory:
    """Implements domain.vector_store.ports.VectorInventory."""

    def __init__(self, stored: dict[str, int]) -> None:
        self.stored = dict(stored)
        self.calls = 0

    def existing_windows(self, book_id: int) -> dict[str, int]:
        self.calls += 1
        return dict(self.stored)
```

e trocar a única referência a `NullWriter`, dentro de `_encode`, por `RecordingWriter()`.

Acrescentar ao final do arquivo:

```python
def _run(fragments: list[Fragment], stored: dict[str, int] | None = None,
         target: int = 40) -> tuple[RecordingEmbedder, RecordingWriter]:
    """Runs the real use case; `stored` None means no inventory at all."""
    embedder = RecordingEmbedder()
    writer = RecordingWriter()
    StoreVectors(
        vector_writer=writer,
        embedding_model=embedder,
        slicer=SliceWindows(WindowPolicy(target=target, overlap_sentences=1)),
        inventory=None if stored is None else FakeInventory(stored),
    )(fragments)
    return embedder, writer


def _second_fragment() -> Fragment:
    text = " ".join([
        "Alice took up the fan and gloves, and, as the hall was very hot,",
        "she kept fanning herself all the time she went on talking to nobody.",
        "How queer everything is to-day, she said, and yesterday things went on as usual.",
    ])
    return Fragment(
        book_id=11, path="11.f2", work_key="alice|carroll", global_order=1,
        text=text, breadcrumb=BREADCRUMB, word_count=len(text.split()),
    )


def _stored_from(writer: RecordingWriter) -> dict[str, int]:
    return {f["path"]: len(f["windows"]) for f in writer.upserted}


def test_the_second_run_over_an_unchanged_book_encodes_nothing() -> None:
    """The bug this exists for: `acervo ingest 1656` twice cost twice."""
    fragment = _fragment()
    _, first = _run([fragment], stored={})

    second_embedder, second_writer = _run([fragment], stored=_stored_from(first))

    assert second_embedder.seen == []
    assert second_writer.upserted == []


def test_only_the_missing_fragment_is_encoded() -> None:
    first, second = _fragment(), _second_fragment()
    _, complete = _run([first, second], stored={})
    stored = _stored_from(complete)
    del stored[second.path]

    embedder, writer = _run([first, second], stored=stored)

    assert embedder.seen, "the missing fragment should have been encoded"
    assert {f["path"] for f in writer.upserted} == {second.path}


def test_a_path_that_no_longer_exists_is_deleted() -> None:
    fragment = _fragment()
    _, complete = _run([fragment], stored={})
    stored = _stored_from(complete) | {"11.f99": 2}

    _, writer = _run([fragment], stored=stored)

    assert writer.deleted_windows == [(11, {"11.f99": 2})]


def test_a_fragment_whose_window_count_changed_is_deleted_and_rewritten() -> None:
    """Five windows becoming three would leave windows 3 and 4 alive: no new
    id overwrites them."""
    fragment = _fragment()
    _, complete = _run([fragment], stored={})
    real = _stored_from(complete)[fragment.path]
    stored = {fragment.path: real + 2}

    embedder, writer = _run([fragment], stored=stored)

    assert writer.deleted_windows == [(11, {fragment.path: real + 2})]
    assert embedder.seen, "the fragment must be encoded again"
    assert {f["path"] for f in writer.upserted} == {fragment.path}


def test_without_an_inventory_the_book_is_wiped_before_writing() -> None:
    """`upsert_fragments` no longer wipes; the guarantee moved here."""
    _, writer = _run([_fragment()], stored=None)

    assert writer.wiped_books == [11]
    assert writer.upserted


def test_with_an_inventory_the_book_is_never_wiped_wholesale() -> None:
    _, writer = _run([_fragment()], stored={})

    assert writer.wiped_books == []


def test_what_ends_up_stored_is_exactly_what_the_parse_asks_for() -> None:
    """The invariant `delete_for_book` used to enforce by brute force."""
    first, second = _fragment(), _second_fragment()
    _, complete = _run([first, second], stored={})
    wanted = _stored_from(complete)
    stale = {"11.f99": 3}

    _, writer = _run([first, second], stored=wanted | stale)

    survived = {path: count for path, count in (wanted | stale).items()
                if (11, {path: count}) not in writer.deleted_windows}
    written = _stored_from(writer)
    assert survived | written == wanted
```

- [ ] **Step 2: Rodar para ver falhar**

Run: `py -3.12 -m pytest tests/test_store_vectors.py -q`
Expected: FAIL. `StoreVectors` ainda não aceita `inventory`: `TypeError: StoreVectors.__init__() got an unexpected keyword argument 'inventory'`.

- [ ] **Step 3: Reescrever `StoreVectors`**

Substituir o conteúdo de `src/application/vector_store/store_vectors.py`:

```python
"""Use case: store fragment vectors in Qdrant, encoding only what is missing."""
from __future__ import annotations

from dataclasses import dataclass, field

from application.chunking.slice_windows import SliceWindows
from domain.chunking.embedding_input import embedding_text
from domain.chunking.fragment import Fragment
from domain.embeddings.ports import EmbeddingModel
from domain.vector_store.ports import VectorInventory, VectorWriter
from shared.contracts.progress import NullProgress, ProgressReporter


@dataclass
class StoreVectors:
    vector_writer: VectorWriter
    embedding_model: EmbeddingModel
    slicer: SliceWindows
    # Reports inside the stage its caller opened — never opens one itself.
    progress: ProgressReporter = field(default_factory=NullProgress)
    # Without one, every window is encoded again: the behaviour before this
    # was resumable. `upsert_fragments` no longer wipes the book, so that path
    # wipes explicitly below.
    inventory: VectorInventory | None = None

    def __call__(self, fragments: list[Fragment]) -> int:
        """Encode the windows that are missing and store them.

        Returns the number of points written by *this* call — a fragment whose
        vectors were already there is reported separately, not counted here.
        """
        if not fragments:
            return 0

        indexable = [f for f in fragments if f.indexable]
        if not indexable:
            return 0

        # Every fragment of one call belongs to one book.
        book_id = indexable[0].book_id

        # Slicing is pure text work — no model — so running it for every
        # fragment before deciding what to encode costs almost nothing.
        sliced = [(fragment, self.slicer(fragment.text)) for fragment in indexable]
        wanted = {fragment.path: len(windows)
                  for fragment, windows in sliced if windows}

        stored = self._reconcile(book_id, wanted)

        # Only the encoding loop is measured. `upsert_fragments` below is
        # batched, so the bar sits at 100% during the upload — accepted,
        # encoding dominates the stage.
        self.progress.set_total(len(indexable))
        prepared_fragments = []
        windows_total = 0
        reused = 0

        for fragment, windows in sliced:
            if not windows:
                self.progress.advance()
                continue

            if stored.get(fragment.path) == len(windows):
                reused += 1
                self.progress.detail(
                    f"reusing {fragment.path} · {len(windows)} window(s) "
                    "already in Qdrant")
                self.progress.advance()
                continue

            # Encode windows. Each one is prefixed with the fragment's
            # breadcrumb — after slicing, never before, or only window 0 would
            # carry it and the rest would embed as anonymous prose.
            window_texts = [embedding_text(fragment.breadcrumb, window.text)
                            for window in windows]
            windows_total += len(window_texts)
            self.progress.detail(
                f"encoding {fragment.path} · {len(window_texts)} window(s) · "
                f"{windows_total} encoded so far")
            dense_vectors, sparse_vectors = self.embedding_model.encode_documents(
                window_texts)

            prepared_fragments.append({
                "book_id": fragment.book_id,
                "key": fragment.key,
                "path": fragment.path,
                "work_key": fragment.work_key,
                "breadcrumb": fragment.breadcrumb,
                "language": fragment.language,
                "authors": fragment.authors,
                "role": fragment.role,
                "voice": fragment.voice,
                "type": fragment.type,
                "global_order": fragment.global_order,
                "confidence": fragment.confidence,
                "year": fragment.year,
                "windows": window_texts,
                "dense_vectors": dense_vectors,
                "sparse_vectors": sparse_vectors,
            })
            self.progress.advance()

        if reused:
            self.progress.note(
                f"{reused} fragment(s) already vectorised · reused")
        if not prepared_fragments:
            return 0

        # The repository reports its own batches from here on — the bar is at
        # 100% by now, and the upload is not instant.
        self.progress.detail(f"uploading {windows_total} points to Qdrant")
        return self.vector_writer.upsert_fragments(prepared_fragments)

    def _reconcile(self, book_id: int, wanted: dict[str, int]) -> dict[str, int]:
        """What is already stored and still valid, after removing what is not.

        Two kinds of point have to go before anything is written: one whose
        fragment no longer exists in this parse, and one whose fragment now
        slices into fewer windows — five windows becoming three would leave
        windows 3 and 4 alive, since no new id overwrites them.
        """
        if self.inventory is None:
            # The upsert stopped wiping the book, so the guarantee that no
            # orphan survives has to be stated here instead.
            self.vector_writer.delete_for_book(book_id)
            return {}

        stored = self.inventory.existing_windows(book_id)
        stale = {path: count for path, count in stored.items()
                 if wanted.get(path) != count}
        if stale:
            self.progress.detail(
                f"dropping {len(stale)} stale fragment(s) from Qdrant")
            self.vector_writer.delete_windows(book_id, stale)
            for path in stale:
                del stored[path]
        return stored
```

- [ ] **Step 4: Tirar o apagamento de dentro do upsert**

Em `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py`, remover as linhas 27-30:

```python
        # Delete existing fragments for these books first
        book_ids = {f["book_id"] for f in fragments}
        for book_id in book_ids:
            self.delete_for_book(book_id)
```

e colocar no lugar, logo abaixo do `if not fragments: return 0`, um comentário que explique por que não há apagamento aqui:

```python
        # No wipe here on purpose: it made resuming impossible, since every
        # upsert destroyed exactly the windows a resume is trying to keep.
        # `StoreVectors` decides what to delete — the whole book when it has no
        # inventory, the stale paths when it has one.
```

- [ ] **Step 5: Rodar os testes**

Run: `py -3.12 -m pytest tests/test_store_vectors.py tests/test_port_conformance.py -q`
Expected: PASS. Os quatro testes antigos de breadcrumb continuam passando — o caminho de encoding não mudou, só ganhou um desvio antes dele.

- [ ] **Step 6: Commit**

```bash
git add src/application/vector_store/store_vectors.py src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py tests/test_store_vectors.py
git commit -m "feat: encode only the windows Qdrant does not already have"
```

---

## Task 5: `IngestBook` decide antes de trabalhar

**Files:**
- Modify: `src/application/ingestion/ingest_book.py`
- Create: `tests/test_ingest_resume.py`

**Interfaces:**
- Consumes: `IngestionStateReader.state_of` e `IngestionState.versions_match`/`completed_with` da task 1.
- Produces: `IngestBook(fetch_book, chunk_book, books, structure_writer, fragments, store_vectors, state, state_reader, remove_book, chunker_version, model_version, min_coverage, progress=...)` e a chamada `ingest_book(book_id, reingest=False)`. O retorno passa a ter sempre as chaves `book_id`, `title`, `fragments`, `vectors`, `skipped`. A task 6 depende dessa assinatura.

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_ingest_resume.py`:

```python
"""What `acervo ingest` decides before it does any work.

The table already recorded stage, chunker and model; nothing read it, so
running the command twice paid for every embedding twice. These tests pin the
four outcomes: skip, resume, wipe-and-redo, and plain ingest.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from application.ingestion.ingest_book import IngestBook
from domain.chunking.fragment import Fragment
from domain.ingestion.ingestion_state import IngestionState
from shared.exceptions import InsufficientCoverage

BOOK = 1656
CHUNKER = "1.0"
MODEL = "BAAI/bge-m3"


def _structure(coverage: float = 0.99):
    return SimpleNamespace(
        id=BOOK, title="Apology",
        diagnostics=SimpleNamespace(text_coverage=coverage, strategy="toc",
                                    confidence=0.91, warnings=[]),
    )


def _fragment() -> Fragment:
    return Fragment(book_id=BOOK, path="2.f1", work_key="apology|plato",
                    global_order=0, text="Socrates speaks.", breadcrumb="Apology",
                    word_count=3)


class Spy:
    """One recorder for every collaborator IngestBook drives."""

    def __init__(self, state: IngestionState | None, coverage: float = 0.99) -> None:
        self.state = state
        self.coverage = coverage
        self.fetched: list[int] = []
        self.removed: list[int] = []
        self.vectorised = 0
        self.marked: list[tuple[int, str, str]] = []

    # IngestionStateReader
    def state_of(self, book_id: int) -> IngestionState | None:
        return self.state

    # IngestionStateWriter
    def mark_stage(self, book_id: int, stage: str, status: str,
                   error: str | None = None) -> None:
        self.marked.append((book_id, stage, status))

    # RemoveBook
    def remove(self, book_id: int) -> None:
        self.removed.append(book_id)

    # FetchBook
    def fetch(self, book_id: int):
        self.fetched.append(book_id)
        return SimpleNamespace(id=book_id), _structure(self.coverage)

    # ChunkBook
    def chunk(self, structure) -> list[Fragment]:
        return [_fragment()]

    # StoreVectors
    def store(self, fragments: list[Fragment]) -> int:
        self.vectorised += 1
        return 4

    # BookWriter / BookStructureWriter / FragmentWriter
    def save(self, book) -> None: ...
    def save_structure(self, structure, fragments) -> None: ...
    def save_many(self, fragments) -> int: return len(fragments)


def _use_case(spy: Spy) -> IngestBook:
    return IngestBook(
        fetch_book=spy.fetch, chunk_book=spy.chunk, books=spy,
        structure_writer=spy, fragments=spy, store_vectors=spy.store,
        state=spy, state_reader=spy, remove_book=spy.remove,
        chunker_version=CHUNKER, model_version=MODEL, min_coverage=0.90,
    )


def test_a_completed_book_with_the_same_versions_is_not_touched() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))

    result = _use_case(spy)(BOOK)

    assert result["skipped"] is True
    assert spy.fetched == []
    assert spy.vectorised == 0
    assert spy.removed == []


def test_a_book_never_ingested_runs_the_whole_pipeline() -> None:
    spy = Spy(None)

    result = _use_case(spy)(BOOK)

    assert result["skipped"] is False
    assert spy.fetched == [BOOK]
    assert spy.vectorised == 1
    assert spy.removed == []


def test_a_book_stopped_after_the_text_stage_runs_again_without_being_wiped() -> None:
    """This is the resume path: stage 4 sorts out what is missing."""
    spy = Spy(IngestionState(BOOK, "text", "ok", CHUNKER, MODEL))

    _use_case(spy)(BOOK)

    assert spy.fetched == [BOOK]
    assert spy.vectorised == 1
    assert spy.removed == []


def test_a_different_chunker_wipes_the_book_first() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", "0.9", MODEL))

    _use_case(spy)(BOOK)

    assert spy.removed == [BOOK]
    assert spy.fetched == [BOOK]


def test_a_different_model_wipes_the_book_first() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, "BAAI/bge-m3-old"))

    _use_case(spy)(BOOK)

    assert spy.removed == [BOOK]
    assert spy.fetched == [BOOK]


def test_reingest_wipes_and_redoes_a_book_that_was_complete() -> None:
    spy = Spy(IngestionState(BOOK, "completed", "ok", CHUNKER, MODEL))

    result = _use_case(spy)(BOOK, reingest=True)

    assert result["skipped"] is False
    assert spy.removed == [BOOK]
    assert spy.vectorised == 1


def test_low_coverage_stops_the_ingestion() -> None:
    spy = Spy(None, coverage=0.42)

    with pytest.raises(InsufficientCoverage):
        _use_case(spy)(BOOK)

    assert spy.vectorised == 0


def test_reingest_also_opens_the_coverage_gate() -> None:
    spy = Spy(None, coverage=0.42)

    _use_case(spy)(BOOK, reingest=True)

    assert spy.vectorised == 1
```

- [ ] **Step 2: Rodar para ver falhar**

Run: `py -3.12 -m pytest tests/test_ingest_resume.py -q`
Expected: FAIL com `TypeError: IngestBook.__init__() got an unexpected keyword argument 'state_reader'`.

- [ ] **Step 3: Ensinar `IngestBook` a decidir**

Em `src/application/ingestion/ingest_book.py`:

Acrescentar aos imports de domínio:

```python
from domain.documents.ports import (
    BookWriter, FragmentWriter, IngestionStateReader, IngestionStateWriter,
)
```

(substituindo a linha de import atual de `domain.documents.ports`), e declarar o port de remoção junto do `BookStructureWriter` que já existe no arquivo:

```python
class BookRemover(Protocol):
    """Deletes a book from every store — see application.ingestion.remove_book."""

    def __call__(self, book_id: int) -> None: ...
```

Acrescentar os campos novos à dataclass, depois de `state: IngestionStateWriter`:

```python
    state_reader: IngestionStateReader
    remove_book: BookRemover
    chunker_version: str
    model_version: str
```

Substituir a assinatura e a abertura de `__call__`:

```python
    def __call__(self, book_id: int, reingest: bool = False) -> dict:
        # Decided before anything is planned: a skipped book should not leave
        # four pending stages drawn on the panel.
        decision = self._decide(book_id, reingest)
        if decision == "skip":
            self.progress.note(f"book {book_id} already ingested · skipped")
            return {"book_id": book_id, "title": "", "fragments": 0,
                    "vectors": 0, "skipped": True}
        if decision == "wipe":
            self.remove_book(book_id)

        # Announced upfront so the renderer can show what is still coming.
        self.progress.plan(list(_STAGE_LABELS))
        self.progress.note(f"book {book_id}")
```

Trocar a condição da porta de cobertura (`if coverage < self.min_coverage and not force:`) por:

```python
        if coverage < self.min_coverage and not reingest:
```

e a mensagem da exceção por:

```python
            raise InsufficientCoverage(
                f"coverage {coverage:.1%} below {self.min_coverage:.0%}. "
                f"use --reingest to ignore."
            )
```

Acrescentar `"skipped": False` ao dicionário de retorno final:

```python
        return {"book_id": book_id, "title": structure.title,
                "fragments": saved, "vectors": sent, "skipped": False}
```

E acrescentar o método de decisão ao final da classe:

```python
    def _decide(self, book_id: int, reingest: bool) -> str:
        """One of 'wipe', 'skip' or 'ingest'.

        'ingest' covers both a book that was never seen and one that stopped
        halfway: stage 4 works out for itself which windows are missing.
        """
        if reingest:
            return "wipe"

        state = self.state_reader.state_of(book_id)
        if state is None:
            return "ingest"

        if not state.versions_match(self.chunker_version, self.model_version):
            self.progress.note(
                f"versions changed (chunker {state.chunker_version} -> "
                f"{self.chunker_version}, model {state.model_version} -> "
                f"{self.model_version}) · reingesting from scratch")
            return "wipe"

        if state.completed_with(self.chunker_version, self.model_version):
            return "skip"
        return "ingest"
```

- [ ] **Step 4: Rodar os testes**

Run: `py -3.12 -m pytest tests/test_ingest_resume.py tests/test_dependency_rule.py -q`
Expected: PASS. A regra de dependência confirma que `application` continua sem importar `infrastructure`.

- [ ] **Step 5: Commit**

```bash
git add src/application/ingestion/ingest_book.py tests/test_ingest_resume.py
git commit -m "feat: decide what is left to do before ingesting anything"
```

---

## Task 6: ligar tudo na CLI e acertar a documentação

**Files:**
- Modify: `src/presentation/cli/container.py:71-87`
- Modify: `src/presentation/cli/commands/ingest.py:22-23,35`
- Modify: `src/presentation/cli/commands/discover.py:17,55`
- Modify: `docs/COMANDOS.md:65,67,109`
- Modify: `docs/COMO_USAR.md:117,170`
- Modify: `docs/modelo_estruturado.md:76`
- Modify: `CLAUDE.md:69,177`

**Interfaces:**
- Consumes: tudo o que as tasks 1-5 produziram.
- Produces: `acervo ingest <ids> [--reingest]` e `acervo discover <term> --ingest-all [--reingest]`.

- [ ] **Step 1: Ligar o inventário e o leitor de estado no composition root**

Em `src/presentation/cli/container.py`, dentro de `build`, substituir o bloco das linhas 71-87 (de `ingest_book = IngestBook(` até o fecho de `remove_book = RemoveBook(...)`) por:

```python
    # One repository instance, used as writer and as inventory: the same
    # object satisfies VectorWriter and VectorInventory.
    vectors = FragmentVectorRepository(progress=progress)
    state = IngestionStateRepository()

    remove_book = RemoveBook(
        vectors=FragmentVectorRepository(), fragments=fragments, books=books,
    )

    ingest_book = IngestBook(
        fetch_book=FetchBook(source=source, parser=parser, progress=progress),
        chunk_book=ChunkBook(ChunkingPolicy(
            target=s.fragment_target, ceiling=s.fragment_ceiling, minimum=s.fragment_minimum)),
        books=books, structure_writer=books, fragments=fragments,
        store_vectors=StoreVectors(
            vectors, embedding_model,
            SliceWindows(WindowPolicy(
                target=s.window_target, overlap_sentences=s.window_overlap_sentences)),
            progress=progress, inventory=vectors),
        state=state, state_reader=state, remove_book=remove_book,
        chunker_version=s.chunker_version, model_version=s.embedding_model,
        min_coverage=s.min_coverage, progress=progress,
    )
```

`remove_book` passa a ser definido **antes** de `ingest_book`, que agora depende dele.

- [ ] **Step 2: Trocar a flag em `ingest`**

Em `src/presentation/cli/commands/ingest.py`, substituir:

```python
    parser.add_argument("--force", action="store_true",
                        help="ignore the minimum-coverage gate")
```

por:

```python
    parser.add_argument("--reingest", action="store_true",
                        help="delete the book and ingest it from scratch, "
                             "ignoring the minimum-coverage gate")
```

e a chamada:

```python
                container.ingest_book(book_id, force=args.force)
```

por:

```python
                container.ingest_book(book_id, reingest=args.reingest)
```

- [ ] **Step 3: Trocar a flag em `discover`**

Em `src/presentation/cli/commands/discover.py`, substituir `parser.add_argument("--force", action="store_true")` por:

```python
    parser.add_argument("--reingest", action="store_true")
```

e `container.ingest_book(raw["id"], force=args.force)` por:

```python
                container.ingest_book(raw["id"], reingest=args.reingest)
```

- [ ] **Step 4: Rodar a suíte inteira**

Run: `py -3.12 -m pytest tests -q`
Expected: `2 failed` — e **só** as duas de `test_verify_gold.py` descritas nas Global Constraints. Qualquer outra falha é regressão desta task.

- [ ] **Step 5: Atualizar a documentação**

`docs/COMANDOS.md` linha 65 — a flag do `discover`:

```
| | | `--reingest` | Combinado com `--ingest-all`, apaga e reingere cada livro do zero, ignorando a porta de cobertura mínima. |
```

`docs/COMANDOS.md` linha 67 — a flag do `ingest`:

```
| | | `--reingest` | Apaga o livro dos dois bancos e reingere do zero, ignorando a porta de cobertura mínima. Sem ela, um livro já completo é pulado e um livro pela metade retoma de onde parou. |
```

Ainda em `docs/COMANDOS.md`, na descrição do `ingest` (linha 66), acrescentar ao final da célula:

```
Antes de tudo, lê a tabela `ingestion`: livro `completed` com o mesmo `chunker_version` e o mesmo `embedding_model` é pulado sem tocar na rede; versões diferentes disparam reingestão automática.
```

`docs/COMANDOS.md` linha 109 — a mensagem citada:

```
Quando a cobertura fica abaixo de `MIN_COVERAGE` e `--reingest` não foi passado, a
etapa 1 imprime até 5 avisos do parser e levanta `InsufficientCoverage`; `acervo
ingest` captura isso como qualquer outra falha e imprime `FAILED: coverage NN.N%
below 90%. use --reingest to ignore.` antes do `balance:` final, contando esse id
```

`docs/COMO_USAR.md` linha 117: trocar `(combine com --force se algum tiver cobertura baixa)` por `(combine com --reingest se algum tiver cobertura baixa)`.

`docs/COMO_USAR.md` linha 170: trocar `a mensagem sugere --force para ingerir mesmo assim` por `a mensagem sugere --reingest para ingerir mesmo assim`.

`docs/modelo_estruturado.md` linha 76: trocar `o acervo ingest recusa o livro sem --force` por `o acervo ingest recusa o livro sem --reingest`.

`CLAUDE.md` linha 69:

```
acervo ingest <id> [<id> ...] [--reingest]           # parse -> fragment -> write everywhere
```

`CLAUDE.md` linha 177: trocar `acervo ingest refuses the book unless --force is passed` por `acervo ingest refuses the book unless --reingest is passed`.

Ainda em `CLAUDE.md`, na seção "The pipeline behind `acervo ingest`", acrescentar depois da lista de 4 estágios:

```
`IngestBook` reads `ingestion` before doing anything: a book recorded as
`completed` under the same `chunker_version` and `embedding_model` is skipped
without touching the network, and a change to either version wipes the book
and reingests it. Stage 4 resumes per fragment — `StoreVectors` asks Qdrant
which windows exist (`VectorInventory`) and encodes only what is missing.
`upsert_fragments` no longer deletes the book first; whoever calls it decides
what to remove.
```

- [ ] **Step 6: Conferir que a ajuda da CLI mudou**

Run: `py -3.12 -m presentation.cli.main ingest --help`
Expected: a saída mostra `--reingest` e nenhuma menção a `--force`.

- [ ] **Step 7: Commit**

```bash
git add src/presentation/cli/container.py src/presentation/cli/commands/ingest.py src/presentation/cli/commands/discover.py docs/COMANDOS.md docs/COMO_USAR.md docs/modelo_estruturado.md CLAUDE.md
git commit -m "feat: --reingest replaces --force, and the container wires the inventory"
```

---

## Task 7: provar contra o Qdrant de verdade

**Files:**
- Create: `tests/test_vector_inventory_live.py`

**Interfaces:**
- Consumes: `FragmentVectorRepository.existing_windows` da task 2, contra a infra real.
- Produces: nada. É verificação.

**Contexto do ambiente:** hoje só o livro 1656 está ingerido, com `stage='text'` e 165 pontos no Qdrant — ou seja, a infra já está exatamente no estado que a retomada existe para atender.

- [ ] **Step 1: Escrever o teste de integração**

Criar `tests/test_vector_inventory_live.py`:

```python
"""`existing_windows` against a real Qdrant.

The pagination is the part no fake proves: a stub always returns the page it
was handed, while a real collection decides for itself when to hand back an
offset. Under-counting here means re-encoding a book that did not need it.
"""
from __future__ import annotations

import pytest

from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from infrastructure.config.settings import settings


def _book_or_skip() -> int:
    try:
        qd = client()
        collections = {c.name for c in qd.get_collections().collections}
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Qdrant: {error}")

    if settings().fragments_collection not in collections:
        pytest.skip("fragments collection does not exist")

    points, _ = qd.scroll(collection_name=settings().fragments_collection,
                          limit=1, with_payload=["book_id"], with_vectors=False)
    if not points:
        pytest.skip("no vectors ingested")
    return points[0].payload["book_id"]


def test_the_inventory_counts_every_point_of_the_book() -> None:
    book_id = _book_or_skip()

    counts = FragmentVectorRepository().existing_windows(book_id)

    from qdrant_client import models
    total = client().count(
        collection_name=settings().fragments_collection,
        count_filter=models.Filter(must=[
            models.FieldCondition(key="book_id",
                                  match=models.MatchValue(value=book_id))
        ]),
        exact=True,
    ).count

    assert sum(counts.values()) == total
    assert counts, "a book with points must have paths"


def test_an_unknown_book_has_an_empty_inventory() -> None:
    _book_or_skip()

    assert FragmentVectorRepository().existing_windows(999_999_999) == {}
```

- [ ] **Step 2: Rodar**

Run: `py -3.12 -m pytest tests/test_vector_inventory_live.py -q`
Expected: PASS com a infra de pé (`acervo infra status`), SKIP sem ela.

- [ ] **Step 3: Aceite manual — a segunda ingestão não custa nada**

```bash
py -3.12 -m presentation.cli.main list
py -3.12 -m presentation.cli.main ingest 1656
```

A primeira rodada completa o que falta do 1656 (hoje em `stage='text'`) e deve reaproveitar os fragmentos já vetorizados — a nota `N fragment(s) already vectorised · reused` aparece no painel.

```bash
py -3.12 -m presentation.cli.main ingest 1656
```

Expected: sai em ~0 s com `book 1656 already ingested · skipped` e `balance: 0 ingested · 1 skipped · 0 failed`. Sem download, sem parse, sem carregar o BGE-M3.

- [ ] **Step 4: Aceite manual — retomada depois de interromper**

```bash
py -3.12 -m presentation.cli.main remove 1656
py -3.12 -m presentation.cli.main ingest 1656
```

Interromper com `Ctrl+C` durante a etapa `4/4 vectors to Qdrant`, depois:

```bash
py -3.12 -m presentation.cli.main ingest 1656
```

Expected: as etapas 1 a 3 rodam de novo (são baratas), e a etapa 4 reaproveita os fragmentos já gravados — o número de janelas encodadas é menor que o total, e a nota de reaproveitamento diz quantas.

- [ ] **Step 5: Aceite manual — `--reingest` refaz mesmo**

```bash
py -3.12 -m presentation.cli.main ingest 1656 --reingest
```

Expected: nada é pulado, a etapa 4 encoda todos os fragmentos, e ao final `acervo list` mostra o mesmo número de pontos no Qdrant de antes — nem órfão, nem faltante.

- [ ] **Step 6: Suíte completa e commit**

Run: `py -3.12 -m pytest tests -q`
Expected: as mesmas 2 falhas pré-existentes de `test_verify_gold.py`, nada mais.

```bash
git add tests/test_vector_inventory_live.py
git commit -m "test: prove the inventory against a real Qdrant"
```

---

## Notas para quem executa

- **Não rode `tools/evaluate.py`.** Nenhuma task toca em recuperação; a ablação não muda e rodar leva minutos.
- **Não rode `tools/snapshot.py --update`.** Parsing não é tocado; se o snapshot acusar diferença, é bug desta implementação, não expectativa desatualizada.
- **A ordem importa.** A task 4 remove o apagamento de dentro do `upsert_fragments` e, no mesmo commit, coloca a garantia em `StoreVectors`. Fazer só metade disso deixa órfãos no Qdrant.
- **Se a task 3 acusar um port além dos dois já corrigidos**, siga a regra escrita no Step 2 dela; não amplie o escopo.
