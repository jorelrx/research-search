# Schema relacional 5.0 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Persistir tudo o que o Gutendex e o livro entregam, e fazer o Postgres impor o vocabulário que hoje é `TEXT` livre.

**Architecture:** `schema.sql` passa de 9 para 32 tabelas — 20 de dado, 12 de lookup que toda coluna de vocabulário passa a referenciar por FK. O payload cru do Gutendex fica em `book.source_metadata JSONB` para que campo novo nunca mais se perca em silêncio. Coleções (`shelves`, `subjects`, `languages`, `formats`, `summaries`, `marks`, `note references`) saem de array/JSONB e viram tabelas com FK. Registro de processo do parser (diagnostics, statistics, `origin`, `synthetic`, `confidence`) deixa de ser persistido.

**Tech Stack:** Python 3.11+, psycopg 3 + psycopg_pool, PostgreSQL 18.6, pytest. Sem dependência nova.

**Spec:** `docs/superpowers/specs/2026-09-05-schema-relacional-design.md`

## Global Constraints

- **Regra de dependência** (`tests/test_dependency_rule.py`): `domain` importa só stdlib; `application` importa `domain` + `shared`, nunca `infrastructure`/`presentation`; `shared` não importa nenhuma das outras. `bs4`, `psycopg`, `qdrant_client`, `FlagEmbedding`, `torch`, `requests`, `openai`, `dotenv`, `spacy`, `gliner`, `glirel`, `rich` são proibidos dentro de `domain/`.
- **Composition root único:** `presentation/container.py`. Adaptador concreto novo é instanciado lá, não espalhado.
- **Idiomas:** identificadores, docstrings, comentários e help de CLI em **inglês**. Prosa de documentação (`CLAUDE.md`, `docs/`) em **português**.
- **Nada muda vetor.** `book_embedding_text()` fica intacto, texto de fragmento intacto, chunker intacto, política de janela intacta. `python tools/evaluate.py --refresh` deve devolver **números idênticos** antes e depois (Task 15).
- **Reset, não migração.** Não existe script de migração; `schema.sql` é a única verdade e `acervo infra reset` é o caminho.
- `schema_version` passa de `'4.0'` para `'5.0'`.
- Versões fixas: `postgres:18.6`, `qdrant/qdrant:v1.19.0`, `qdrant-client>=1.19,<1.20` em `requirements.txt` **e** `pyproject.toml`.

## Dois achados de pré-leitura que este plano cobre

1. **Footnotes nunca são persistidas.** `collect_footnotes` roda em `infrastructure/parsing/gutenberg_parser.py:256` e o resultado fica em `BookStructure.footnotes`, mas **nada chama `NoteRepository.save_many`** — é código morto (`grep -rn "notes.save_many" src/` não devolve nada). Consequência: a tabela `note` está sempre vazia, e a metade "notas citadas" da expansão do `Neighborhood` nunca devolveu nada. Coberto pela Task 11.
2. **`NoteRepository` está quebrada de qualquer forma.** `save_many` grava `",".join(note.references)` — uma `str` — numa coluna `TEXT[]`; `get_many` chama `.split(",")` no que o psycopg devolve como `list`. As duas linhas levantariam exceção se exercitadas. Também Task 11.

## Estrutura de arquivos

**Criar:**

| arquivo | responsabilidade |
|---|---|
| `src/infrastructure/persistence/postgres/repositories/vocabulary_repository.py` | lê as tabelas de lookup; implementa `VocabularyReader` |
| `src/shared/contracts/unit_of_work.py` | porta `UnitOfWork` — uma transação atravessando três repositórios |
| `src/infrastructure/persistence/postgres/unit_of_work.py` | implementação psycopg da porta |
| `tools/preflight_schema5.py` | roda as queries de §9.1 do spec e salva a lista de ids |
| `tests/test_gutendex_cache.py` | cache do JSON |
| `tests/test_metadata_capture.py` | `BookStructure` carrega tudo que o Gutendex devolve |
| `tests/test_schema_vocabulary.py` | `schema.sql` semeia o vocabulário que o código produz |
| `tests/test_vocabulary_repository.py` | leitura das lookups |
| `tests/test_unit_of_work.py` | rollback atravessa os três repositórios |
| `tests/test_catalogue_repository.py` | escrita de shelf/subject/language/format/summary |
| `tests/test_note_repository.py` | notas e `note_reference` |

**Modificar:** `src/infrastructure/gutendex/client.py`, `src/infrastructure/parsing/gutenberg_parser.py`, `src/domain/parsing/book_structure.py`, `src/domain/documents/{book,division,ports}.py`, `src/domain/chunking/{fragment,chunking_policy}.py`, `src/domain/jobs/job.py`, `src/domain/ingestion/ingestion_stage.py`, `src/infrastructure/persistence/postgres/schema.sql`, `src/infrastructure/persistence/postgres/repositories/{book,fragment,note,passage_hydration}_repository.py`, `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py`, `src/application/chunking/chunk_book.py`, `src/application/ingestion/ingest_book.py`, `src/application/vector_store/store_vectors.py`, `src/presentation/container.py`, `src/presentation/api/schemas/books.py`, `src/presentation/api/routers/books.py`, `CLAUDE.md`.

---

### Task 1: Cache do JSON do Gutendex

Independente de todo o resto e o único que vale sozinho: torna o reingest da Task 15 inteiramente offline.

**Files:**
- Modify: `src/infrastructure/gutendex/client.py:42-45`
- Test: `tests/test_gutendex_cache.py`

**Interfaces:**
- Consumes: nada.
- Produces: `GutendexSource.fetch_metadata(book_id: int) -> Dict[str, Any]` — mesma assinatura, agora com cache em `{cache_dir}/{id}.json`.

- [ ] **Step 1: Write the failing test**

```python
"""fetch_metadata caches to disk, like fetch_html already does.

`.cache_gutendex/` holds `{id}-h.html` since the beginning; the JSON beside it
never was cached, so every ingest and every reingest paid a network round trip
for metadata that does not change.
"""
from __future__ import annotations

import json

from infrastructure.gutendex.client import GutendexSource


class _CountingSource(GutendexSource):
    """Counts network calls without making any."""

    def __init__(self, cache_dir: str, payload: dict) -> None:
        super().__init__(cache_dir=cache_dir)
        self.payload = payload
        self.calls = 0

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        self.calls += 1
        return self.payload


def test_first_call_fetches_and_writes_cache(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), {"id": 1497, "title": "The Republic"})

    data = source.fetch_metadata(1497)

    assert data["title"] == "The Republic"
    assert source.calls == 1
    cached = json.loads((tmp_path / "1497.json").read_text(encoding="utf-8"))
    assert cached == data


def test_second_call_reads_cache_and_skips_the_network(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), {"id": 1497, "title": "The Republic"})

    source.fetch_metadata(1497)
    again = source.fetch_metadata(1497)

    assert source.calls == 1, "second call must not touch the network"
    assert again["title"] == "The Republic"


def test_cache_survives_non_ascii(tmp_path) -> None:
    """Portuguese titles must round-trip; the file is written as UTF-8."""
    source = _CountingSource(str(tmp_path), {"id": 55752, "title": "Dom Casmurro",
                                             "subjects": ["Adultério -- Ficção"]})

    source.fetch_metadata(55752)
    again = source.fetch_metadata(55752)

    assert again["subjects"] == ["Adultério -- Ficção"]


def test_no_cache_dir_means_no_caching(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), {"id": 11})
    source.cache_dir = None

    source.fetch_metadata(11)
    source.fetch_metadata(11)

    assert source.calls == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_gutendex_cache.py -v`
Expected: FAIL — `test_second_call_reads_cache_and_skips_the_network` asserts `calls == 1` but gets `2`; `test_first_call_fetches_and_writes_cache` fails on the missing `1497.json`.

- [ ] **Step 3: Write minimal implementation**

Add `import json` to the imports at the top of `src/infrastructure/gutendex/client.py`, then replace `fetch_metadata`:

```python
    def fetch_metadata(self, book_id: int) -> Dict[str, Any]:
        """Raw Gutendex API JSON for one book (bibliographic fields).

        Cached beside the HTML: the metadata of a public-domain book does not
        change, and Gutendex is not always up. A reingest reads both from disk.
        """
        cache = self.cache_dir / f"{int(book_id)}.json" if self.cache_dir else None
        if cache and cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        data = self._get_json(f"{self.api_url}/{int(book_id)}")
        if cache:
            cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_gutendex_cache.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add tests/test_gutendex_cache.py src/infrastructure/gutendex/client.py
git commit -m "feat: cache the Gutendex JSON beside the HTML"
```

---

### Task 2: `BookStructure` captura tudo o que o Gutendex devolve

**Files:**
- Modify: `src/domain/parsing/book_structure.py:60-84` (campos novos), `:26-31` (`TocEntry`)
- Modify: `src/infrastructure/parsing/gutenberg_parser.py:49-63`
- Test: `tests/test_metadata_capture.py`
- Update: `tests/snapshots/*` via `python tools/snapshot.py --update`

**Interfaces:**
- Consumes: nada.
- Produces: `BookStructure.editors: list[Author]`, `.summaries: list[str]`, `.media_type: str`, `.raw_title: str`, `.copyright: bool | None`, `.source_metadata: dict`. `TocEntry` perde `found_in_text`.

- [ ] **Step 1: Write the failing test**

```python
"""Everything Gutendex returns reaches BookStructure.

Six fields were dropped at `_structure_from_metadata`: bookshelves reached the
structure and died later, but summaries, editors, media_type and copyright
never entered the domain at all, and the raw title was destroyed by
`partition(":")` with no copy kept.
"""
from __future__ import annotations

from infrastructure.parsing.gutenberg_parser import _structure_from_metadata

PAYLOAD = {
    "id": 1497,
    "title": "The Republic",
    "authors": [{"name": "Plato", "birth_year": -428, "death_year": -348}],
    "translators": [{"name": "Jowett, Benjamin", "birth_year": 1817, "death_year": 1893}],
    "editors": [{"name": "Someone, Else", "birth_year": 1900, "death_year": 1980}],
    "summaries": ["\"The Republic\" by Plato is a Socratic dialogue."],
    "subjects": ["Justice -- Early works to 1800", "Classical literature"],
    "bookshelves": ["Category: Philosophy & Ethics", "Philosophy"],
    "languages": ["en"],
    "copyright": False,
    "media_type": "Text",
    "formats": {"text/html": "https://www.gutenberg.org/ebooks/1497.html.images"},
    "download_count": 18829,
}


def test_editors_are_captured() -> None:
    structure = _structure_from_metadata(PAYLOAD)
    assert [e.name for e in structure.editors] == ["Someone, Else"]


def test_summaries_are_captured() -> None:
    structure = _structure_from_metadata(PAYLOAD)
    assert structure.summaries == ['"The Republic" by Plato is a Socratic dialogue.']


def test_media_type_and_copyright_are_captured() -> None:
    structure = _structure_from_metadata(PAYLOAD)
    assert structure.media_type == "Text"
    assert structure.copyright is False


def test_raw_title_survives_the_subtitle_split() -> None:
    payload = dict(PAYLOAD, title="The Odyssey: Rendered into English prose")
    structure = _structure_from_metadata(payload)
    assert structure.title == "The Odyssey"
    assert structure.subtitle == "Rendered into English prose"
    assert structure.raw_title == "The Odyssey: Rendered into English prose"


def test_raw_title_is_kept_when_there_is_no_colon() -> None:
    """`Frankenstein; or, the modern prometheus` has no colon: the semicolon
    subtitle stays inside `title`, and `raw_title` is the only exact copy."""
    payload = dict(PAYLOAD, title="Frankenstein; or, the modern prometheus")
    structure = _structure_from_metadata(payload)
    assert structure.subtitle == ""
    assert structure.raw_title == "Frankenstein; or, the modern prometheus"


def test_source_metadata_is_the_exact_payload() -> None:
    structure = _structure_from_metadata(PAYLOAD)
    assert structure.source_metadata == PAYLOAD
    assert structure.source_metadata["download_count"] == 18829


def test_source_metadata_is_a_copy_not_an_alias() -> None:
    """A later mutation of the caller's dict must not rewrite what was stored."""
    payload = dict(PAYLOAD)
    structure = _structure_from_metadata(payload)
    payload["title"] = "mutated"
    assert structure.source_metadata["title"] == "The Republic"


def test_toc_entry_no_longer_carries_found_in_text() -> None:
    from domain.parsing.book_structure import TocEntry
    assert not hasattr(TocEntry(title="I"), "found_in_text")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_metadata_capture.py -v`
Expected: FAIL — `AttributeError: 'BookStructure' object has no attribute 'editors'` and siblings; `test_toc_entry_no_longer_carries_found_in_text` fails because the attribute still exists.

- [ ] **Step 3: Write minimal implementation**

In `src/domain/parsing/book_structure.py`, drop `found_in_text` from `TocEntry`:

```python
@dataclass
class TocEntry:
    """One row of the book's own, published table of contents."""
    title: str
    anchor: str = ""
    level: int = 1
```

and add the six fields to `BookStructure`, right after `subtitle`:

```python
    raw_title: str = ""                                   # before partition(":")
    editors: list[Author] = field(default_factory=list)
    summaries: list[str] = field(default_factory=list)
    media_type: str = ""
    copyright: bool | None = None
    source_metadata: dict = field(default_factory=dict)   # the exact Gutendex payload
```

In `src/infrastructure/parsing/gutenberg_parser.py`, replace `_structure_from_metadata`:

```python
def _structure_from_metadata(data: dict) -> BookStructure:
    raw_title = (data.get("title") or "").strip()
    title, _, subtitle = raw_title.partition(":")
    book_id = data.get("id", 0)
    return BookStructure(
        id=book_id, title=title.strip() or raw_title, subtitle=subtitle.strip(),
        raw_title=raw_title,
        authors=[_person_from(a) for a in data.get("authors", [])],
        translators=[_person_from(t) for t in data.get("translators", [])],
        editors=[_person_from(e) for e in data.get("editors", [])],
        summaries=list(data.get("summaries") or []),
        languages=data.get("languages", []),
        subjects=sorted(data.get("subjects", [])),
        shelves=sorted(data.get("bookshelves", [])),
        media_type=data.get("media_type", ""),
        copyright=data.get("copyright"),
        rights="public domain" if data.get("copyright") is False else "verify",
        downloads=data.get("download_count", 0), formats=dict(data.get("formats") or {}),
        source_metadata=dict(data),
        url_gutenberg=f"https://www.gutenberg.org/ebooks/{book_id}")
```

Then remove every `found_in_text` reference the parser still writes:

Run: `grep -rn "found_in_text" src/ tools/ tests/ --include=*.py`
Delete each assignment found; the attribute no longer exists.

- [ ] **Step 4: Run test to verify it passes**

```bash
python -m pytest tests/test_metadata_capture.py -v
python -m pytest tests/test_dependency_rule.py -v
```
Expected: all passed. `dict` is stdlib, so `domain` stays clean.

- [ ] **Step 5: Confirm the snapshot diff is only the new fields**

```bash
python tools/snapshot.py
```
Expected: exit code != 0, with a diff showing exactly the six new keys added and `found_in_text` removed on the 9 cached books. **Read the diff.** If anything else moved, stop — a parsing behaviour changed and that is not this task.

```bash
python tools/snapshot.py --update
```

- [ ] **Step 6: Commit**

```bash
git add tests/test_metadata_capture.py src/domain/parsing/book_structure.py \
        src/infrastructure/parsing/gutenberg_parser.py tests/snapshots
git commit -m "feat: carry every Gutendex field into BookStructure"
```

---

### Task 3: Pré-voo contra o banco de `main`

Não é TDD: é o portão de medição de §9.1 do spec. As FKs estruturais das tasks seguintes reprovam se o dado atual as viola, e a lista de ids é a única forma de saber o que reingerir depois do reset.

**Files:**
- Create: `tools/preflight_schema5.py`
- Create (gerado, não versionado): `dados/reingest_ids.txt`

**Interfaces:**
- Consumes: `infrastructure.persistence.postgres.connection.connect`.
- Produces: `dados/reingest_ids.txt`, uma linha por `book.id`. Consumido pela Task 15.

- [ ] **Step 1: Write the script**

```python
"""Pre-flight for schema 5.0: what the new foreign keys would refuse.

Run against the database `main` uses BEFORE rewriting schema.sql. Two of the
checks are gates — a non-zero count means a parsing bug to fix, not a foreign
key to loosen. The vocabulary dump is what the lookup seeds must cover, and the
id list is what Task 15 reingests (after `acervo infra reset` there is nowhere
left to read it from).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from infrastructure.persistence.postgres.connection import connect  # noqa: E402

ORPHAN_FRAGMENTS = """
SELECT count(*) FROM fragment f
  LEFT JOIN division d ON (d.book_id, d.path) = (f.book_id, f.division_path)
 WHERE d.path IS NULL
"""

ORPHAN_PARENTS = """
SELECT count(*) FROM division c
  LEFT JOIN division p ON (p.book_id, p.path) = (c.book_id, c.parent_path)
 WHERE c.parent_path IS NOT NULL AND p.path IS NULL
"""

VOCABULARY = {
    "division.role":     "SELECT DISTINCT role FROM division ORDER BY 1",
    "division.type":     "SELECT DISTINCT type FROM division ORDER BY 1",
    "division.voice":    "SELECT DISTINCT voice FROM division ORDER BY 1",
    "fragment.type":     "SELECT DISTINCT type FROM fragment ORDER BY 1",
    "fragment.role":     "SELECT DISTINCT role FROM fragment ORDER BY 1",
    "fragment.voice":    "SELECT DISTINCT voice FROM fragment ORDER BY 1",
    "fragment.language": "SELECT DISTINCT language FROM fragment ORDER BY 1",
    "book_author.contribution": "SELECT DISTINCT contribution FROM book_author ORDER BY 1",
    "job.kind":          "SELECT DISTINCT kind FROM job ORDER BY 1",
    "job.state":         "SELECT DISTINCT state FROM job ORDER BY 1",
    "ingestion.stage":   "SELECT DISTINCT stage FROM ingestion ORDER BY 1",
    "ingestion.status":  "SELECT DISTINCT status FROM ingestion ORDER BY 1",
}


def main() -> int:
    failed = False
    with connect() as connection:
        for label, sql in (("fragments with no division", ORPHAN_FRAGMENTS),
                           ("divisions with a missing parent", ORPHAN_PARENTS)):
            count = connection.execute(sql).fetchone()[0]
            mark = "FAIL" if count else "ok  "
            print(f"[{mark}] {label}: {count}")
            failed = failed or bool(count)

        print("\nvocabulary in use (every value must be seeded in schema.sql):")
        for label, sql in VOCABULARY.items():
            values = [row[0] for row in connection.execute(sql).fetchall()]
            print(f"  {label:28} {values}")

        ids = [row[0] for row in connection.execute(
            "SELECT id FROM book ORDER BY id").fetchall()]

    out = Path(__file__).resolve().parents[1] / "dados" / "reingest_ids.txt"
    out.write_text("\n".join(str(i) for i in ids) + "\n", encoding="utf-8")
    print(f"\n{len(ids)} book ids written to {out}")

    if failed:
        print("\nA gate failed. Fix the parsing bug before writing the DDL — "
              "a structural foreign key must not be loosened to accommodate it.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Start the database `main` uses**

The containers currently running (`grafo-*`, Qdrant on port 56333) belong to the `grafo-de-pensamentos` worktree and point at `dados1/`, a different cluster. Stop them first, then:

```bash
acervo infra start
```

- [ ] **Step 3: Run the pre-flight**

```bash
python tools/preflight_schema5.py
```
Expected: both gates `ok`, a vocabulary dump, and `dados/reingest_ids.txt` written.

**If a gate fails:** stop the plan. A `division_path` with no division is a parsing bug; fix it in its own change before any DDL here.

- [ ] **Step 4: Record the vocabulary**

Copy the printed vocabulary into the commit message. Task 4's seeds must be a superset of it — a value in use and not seeded fails the reingest at a foreign key.

- [ ] **Step 5: Commit**

```bash
git add tools/preflight_schema5.py
git commit -m "chore: pre-flight check for the schema 5.0 foreign keys"
```

---

### Task 4: `schema.sql` 5.0

**Files:**
- Modify: `src/infrastructure/persistence/postgres/schema.sql` (reescrita completa)
- Test: `tests/test_schema_vocabulary.py`

**Interfaces:**
- Consumes: o dump de vocabulário da Task 3.
- Produces: 32 tabelas. As de lookup: `division_role(role, editorial)`, `division_type(type)`, `voice(voice)`, `fragment_type(type)`, `mark_type(type)`, `contribution(contribution)`, `shelf_kind(kind)`, `job_kind(kind)`, `job_state(state, terminal)`, `ingestion_stage(stage)`, `ingestion_status(status)`, `language(code, fts_config)`.

- [ ] **Step 1: Write the failing test**

```python
"""schema.sql must seed every value the code can produce.

The vocabulary lives in Postgres now (spec §3, decision 4), so a role the
parser classifies but the schema never seeds fails at a foreign key during
ingestion — after the reset, when it is most expensive to discover.
"""
from __future__ import annotations

import re
from pathlib import Path

SCHEMA = (Path(__file__).resolve().parents[1]
          / "src/infrastructure/persistence/postgres/schema.sql").read_text(encoding="utf-8")


def _seeded(table: str) -> set[str]:
    """First column of every VALUES tuple inserted into `table`."""
    block = re.search(rf"INSERT INTO {table}\b.*?;", SCHEMA, re.DOTALL | re.IGNORECASE)
    assert block, f"no INSERT INTO {table} found in schema.sql"
    return set(re.findall(r"\(\s*'([^']+)'", block.group(0)))


def test_every_role_the_parser_produces_is_seeded() -> None:
    from domain.parsing.label_rules import ROLES, EPUB_TYPE_TO_ROLE
    produced = {role for role, _position, _regex in ROLES}
    produced |= set(EPUB_TYPE_TO_ROLE.values())
    produced |= {"content", "title_page", "colophon"}   # forced elsewhere in the pipeline
    assert produced <= _seeded("division_role"), produced - _seeded("division_role")


def test_every_division_type_the_parser_produces_is_seeded() -> None:
    from domain.parsing.label_rules import TYPE_BY_WORD
    assert set(TYPE_BY_WORD.values()) <= _seeded("division_type")


def test_voices_are_seeded() -> None:
    assert {"author", "translator", "editor", "unknown"} <= _seeded("voice")


def test_fragment_types_are_seeded() -> None:
    """The values Paragraph.type documents, plus the chunker's default."""
    assert {"paragraph", "text", "quote", "verse", "pre", "list", "table"} <= _seeded("fragment_type")


def test_mark_types_are_seeded() -> None:
    assert {"note", "page", "sidenote"} <= _seeded("mark_type")


def test_job_vocabulary_matches_the_domain() -> None:
    from domain.jobs.job import JobKind, JobState
    kinds = {JobKind.INGEST, JobKind.REINDEX, JobKind.BACKFILL}
    states = {JobState.QUEUED, JobState.RUNNING, JobState.COMPLETED,
              JobState.FAILED, JobState.CANCELLED}
    assert {str(k) for k in kinds} <= _seeded("job_kind")
    assert {str(s) for s in states} <= _seeded("job_state")


def test_ingestion_vocabulary_matches_the_domain() -> None:
    from domain.ingestion import ingestion_stage as stage
    assert {str(stage.TEXT), str(stage.VECTORS), str(stage.COMPLETED)} <= _seeded("ingestion_stage")
    assert {str(stage.OK), str(stage.ERROR)} <= _seeded("ingestion_status")


def test_contributions_and_shelf_kinds_are_seeded() -> None:
    assert {"author", "translator", "editor"} <= _seeded("contribution")
    assert {"category", "named"} <= _seeded("shelf_kind")


def test_the_six_fts_languages_are_seeded() -> None:
    assert {"pt", "en", "es", "fr", "de", "it"} <= _seeded("language")


def test_schema_version_is_five() -> None:
    assert "'5.0'" in SCHEMA


def test_the_removed_columns_are_gone() -> None:
    """Parser provenance is not persisted (spec §5)."""
    book = re.search(r"CREATE TABLE IF NOT EXISTS book \((.*?)\n\);", SCHEMA, re.DOTALL)
    assert book
    for column in ("strategy", "coverage", "warnings", "subjects TEXT[]", "languages TEXT[]"):
        assert column not in book.group(1), f"book still declares {column}"
    assert "synthetic_division" not in SCHEMA
    assert '"references"' not in SCHEMA


def test_the_structural_foreign_keys_exist() -> None:
    assert "FOREIGN KEY (book_id, division_path)" in SCHEMA
    assert "FOREIGN KEY (book_id, parent_path)" in SCHEMA
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_schema_vocabulary.py -v`
Expected: FAIL on every test — `schema.sql` has no `INSERT INTO division_role`.

- [ ] **Step 3: Rewrite `schema.sql`**

Replace the whole file. Order matters: lookups first, then `book`, then everything that references them.

```sql
CREATE EXTENSION IF NOT EXISTS unaccent;
-- Trigram index support, so the literal ILIKE behind the `lexical` strategy
-- stays usable as the acervo grows.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------------------
-- Vocabulary. Postgres owns it: every TEXT column that carries one of these
-- values references the table below it. Python reads the lists from here
-- (VocabularyRepository) rather than keeping a second copy.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS division_role (
  role      TEXT PRIMARY KEY,
  editorial BOOLEAN NOT NULL DEFAULT false      -- drives `voice`
);
INSERT INTO division_role (role, editorial) VALUES
  ('content', false), ('title_page', false), ('colophon', false),
  ('preface', true), ('introduction', true), ('prologue', true),
  ('epilogue', true), ('afterword', true), ('appendix', true),
  ('notes', true), ('glossary', true), ('index', true),
  ('bibliography', true), ('dedication', true), ('epigraph', true),
  ('acknowledgements', true), ('errata', true), ('biography', true),
  ('table_of_contents', true), ('list_of_illustrations', true),
  ('transcriber_note', true)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS division_type (type TEXT PRIMARY KEY);
INSERT INTO division_type (type) VALUES
  ('division'), ('part'), ('book'), ('tome'), ('volume'), ('canto'),
  ('chapter'), ('letter'), ('act'), ('scene'), ('section'), ('episode')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS voice (voice TEXT PRIMARY KEY);
INSERT INTO voice (voice) VALUES
  ('author'), ('translator'), ('editor'), ('unknown')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS fragment_type (type TEXT PRIMARY KEY);
INSERT INTO fragment_type (type) VALUES
  ('paragraph'), ('text'), ('quote'), ('verse'), ('pre'), ('list'), ('table')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS mark_type (type TEXT PRIMARY KEY);
INSERT INTO mark_type (type) VALUES ('note'), ('page'), ('sidenote')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS contribution (contribution TEXT PRIMARY KEY);
INSERT INTO contribution (contribution) VALUES ('author'), ('translator'), ('editor')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS shelf_kind (kind TEXT PRIMARY KEY);
INSERT INTO shelf_kind (kind) VALUES ('category'), ('named')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS job_kind (kind TEXT PRIMARY KEY);
INSERT INTO job_kind (kind) VALUES ('ingest'), ('reindex'), ('backfill')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS job_state (
  state    TEXT PRIMARY KEY,
  terminal BOOLEAN NOT NULL
);
INSERT INTO job_state (state, terminal) VALUES
  ('queued', false), ('running', false),
  ('completed', true), ('failed', true), ('cancelled', true)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS ingestion_stage (stage TEXT PRIMARY KEY);
INSERT INTO ingestion_stage (stage) VALUES ('text'), ('vectors'), ('completed')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS ingestion_status (status TEXT PRIMARY KEY);
INSERT INTO ingestion_status (status) VALUES ('ok'), ('error')
ON CONFLICT DO NOTHING;

-- The only open vocabulary here: Gutendex returns any ISO code, and a book in
-- an unseeded language would fail a foreign key. The six with a real FTS
-- dictionary are seeded; the writer inserts the rest on demand with 'simple',
-- which is the fallback the code already applied.
CREATE TABLE IF NOT EXISTS language (
  code       TEXT PRIMARY KEY,
  fts_config TEXT NOT NULL
);
INSERT INTO language (code, fts_config) VALUES
  ('pt', 'portuguese'), ('en', 'english'), ('es', 'spanish'),
  ('fr', 'french'), ('de', 'german'), ('it', 'italian')
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------------------
-- Catalogue
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS book (
  id                   INTEGER PRIMARY KEY,
  work_key             TEXT NOT NULL,
  title                TEXT NOT NULL,
  subtitle             TEXT NOT NULL DEFAULT '',
  raw_title            TEXT NOT NULL DEFAULT '',
  publication_year     INTEGER,
  publisher            TEXT,
  publication_place    TEXT,
  original_publication TEXT,
  release_date         TEXT,
  credits              TEXT,
  rights               TEXT,
  copyright            BOOLEAN,
  media_type           TEXT,
  download_count       INTEGER,
  gutenberg_url        TEXT,
  html_url             TEXT,
  source_metadata      JSONB,
  source_fetched_at    TIMESTAMPTZ,
  ingested_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS book_work ON book (work_key);

CREATE TABLE IF NOT EXISTS author (
  slug        TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  birth_year  INTEGER,
  death_year  INTEGER
);

CREATE TABLE IF NOT EXISTS book_author (
  book_id      INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  slug         TEXT    NOT NULL REFERENCES author(slug),
  contribution TEXT    NOT NULL REFERENCES contribution(contribution),
  PRIMARY KEY (book_id, slug, contribution)
);

CREATE TABLE IF NOT EXISTS book_language (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  code     TEXT    NOT NULL REFERENCES language(code),
  position INTEGER NOT NULL,          -- Gutendex order; the first is the main one
  PRIMARY KEY (book_id, code)
);

CREATE TABLE IF NOT EXISTS shelf (
  label TEXT PRIMARY KEY,
  kind  TEXT NOT NULL REFERENCES shelf_kind(kind)
);
CREATE TABLE IF NOT EXISTS book_shelf (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  shelf   TEXT    NOT NULL REFERENCES shelf(label) ON UPDATE CASCADE,
  PRIMARY KEY (book_id, shelf)
);
CREATE INDEX IF NOT EXISTS book_shelf_shelf ON book_shelf (shelf);

CREATE TABLE IF NOT EXISTS subject (label TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS book_subject (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  subject TEXT    NOT NULL REFERENCES subject(label) ON UPDATE CASCADE,
  PRIMARY KEY (book_id, subject)
);
CREATE INDEX IF NOT EXISTS book_subject_subject ON book_subject (subject);

CREATE TABLE IF NOT EXISTS book_format (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  mime    TEXT    NOT NULL,
  url     TEXT    NOT NULL,
  PRIMARY KEY (book_id, mime)
);

CREATE TABLE IF NOT EXISTS book_summary (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  text     TEXT    NOT NULL,
  PRIMARY KEY (book_id, position)
);

CREATE TABLE IF NOT EXISTS book_toc_entry (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  title    TEXT NOT NULL,
  anchor   TEXT NOT NULL DEFAULT '',
  level    INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (book_id, position)
);

-- ---------------------------------------------------------------------------
-- Structure and text
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS division (
  book_id             INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path                TEXT NOT NULL,
  parent_path         TEXT,
  "order"             INTEGER NOT NULL CHECK ("order" > 0),
  depth               INTEGER NOT NULL CHECK (depth >= 0),
  type                TEXT REFERENCES division_type(type),
  role                TEXT NOT NULL REFERENCES division_role(role),
  voice               TEXT NOT NULL REFERENCES voice(voice),
  title               TEXT NOT NULL DEFAULT '',
  label               TEXT NOT NULL DEFAULT '',
  detected_number     INTEGER,
  anchor              TEXT NOT NULL DEFAULT '',
  summary             TEXT,
  summary_level       REAL,
  global_order_start  INTEGER,
  global_order_end    INTEGER,
  fragment_count      INTEGER NOT NULL DEFAULT 0,
  paragraph_count     INTEGER NOT NULL DEFAULT 0,
  word_count          INTEGER NOT NULL DEFAULT 0,
  title_tsv           TSVECTOR,
  PRIMARY KEY (book_id, path),
  FOREIGN KEY (book_id, parent_path) REFERENCES division(book_id, path) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS division_tsv ON division USING GIN (title_tsv);
CREATE INDEX IF NOT EXISTS division_parent ON division (book_id, parent_path);

CREATE TABLE IF NOT EXISTS illustration (
  book_id       INTEGER NOT NULL,
  division_path TEXT    NOT NULL,
  position      INTEGER NOT NULL,
  src           TEXT    NOT NULL,
  alt           TEXT    NOT NULL DEFAULT '',
  FOREIGN KEY (book_id, division_path) REFERENCES division(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, division_path, position)
);

CREATE TABLE IF NOT EXISTS fragment (
  book_id            INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path               TEXT NOT NULL,
  division_path      TEXT NOT NULL,
  work_key           TEXT NOT NULL,
  global_order       INTEGER NOT NULL CHECK (global_order >= 0),
  breadcrumb         TEXT NOT NULL,
  division_title     TEXT NOT NULL DEFAULT '',
  text               TEXT NOT NULL,
  type               TEXT NOT NULL REFERENCES fragment_type(type),
  role               TEXT NOT NULL REFERENCES division_role(role),
  voice              TEXT NOT NULL REFERENCES voice(voice),
  language           TEXT NOT NULL REFERENCES language(code),
  fts_config         TEXT NOT NULL,
  authors            TEXT[] NOT NULL DEFAULT '{}',
  year               INTEGER,
  word_count         INTEGER NOT NULL CHECK (word_count >= 0),
  page               TEXT,
  anchor             TEXT NOT NULL DEFAULT '',
  indexable          BOOLEAN NOT NULL DEFAULT true,
  structure          JSONB,
  tsv                TSVECTOR NOT NULL,
  PRIMARY KEY (book_id, path),
  FOREIGN KEY (book_id, division_path) REFERENCES division(book_id, path) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS fragment_tsv      ON fragment USING GIN (tsv);
CREATE INDEX IF NOT EXISTS fragment_text_trgm ON fragment USING GIN (text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS fragment_order    ON fragment (book_id, global_order);
CREATE INDEX IF NOT EXISTS fragment_role     ON fragment (role);
CREATE INDEX IF NOT EXISTS fragment_language ON fragment (language);
CREATE INDEX IF NOT EXISTS fragment_voice    ON fragment (voice);
CREATE INDEX IF NOT EXISTS fragment_work     ON fragment (work_key);

CREATE TABLE IF NOT EXISTS fragment_mark (
  book_id     INTEGER NOT NULL,
  path        TEXT    NOT NULL,
  word_offset INTEGER NOT NULL CHECK (word_offset >= 0),
  type        TEXT    NOT NULL REFERENCES mark_type(type),
  value       TEXT    NOT NULL,
  FOREIGN KEY (book_id, path) REFERENCES fragment(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, path, word_offset, type)
);
CREATE INDEX IF NOT EXISTS fragment_mark_type ON fragment_mark (type, value);

CREATE TABLE IF NOT EXISTS note (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  note_id  TEXT NOT NULL,
  label    TEXT NOT NULL DEFAULT '',
  text     TEXT NOT NULL,
  anchor   TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (book_id, note_id)
);

CREATE TABLE IF NOT EXISTS note_reference (
  book_id       INTEGER NOT NULL,
  note_id       TEXT    NOT NULL,
  fragment_path TEXT    NOT NULL,
  FOREIGN KEY (book_id, note_id)       REFERENCES note(book_id, note_id) ON DELETE CASCADE,
  FOREIGN KEY (book_id, fragment_path) REFERENCES fragment(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, note_id, fragment_path)
);

-- ---------------------------------------------------------------------------
-- Operational
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS ingestion (
  book_id         INTEGER PRIMARY KEY REFERENCES book(id) ON DELETE CASCADE,
  stage           TEXT NOT NULL REFERENCES ingestion_stage(stage),
  status          TEXT NOT NULL REFERENCES ingestion_status(status),
  error           TEXT,
  chunker_version TEXT NOT NULL,
  model_version   TEXT NOT NULL,
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Long work the API cannot answer inside a request: ingest and reindex take
-- minutes. `book_id` carries no foreign key because a job for a book never
-- seen is enqueued before any row in `book` exists, and is nullable because a
-- backfill job is not about one book.
CREATE TABLE IF NOT EXISTS job (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL REFERENCES job_kind(kind),
  book_id       INTEGER,
  params        JSONB NOT NULL DEFAULT '{}',
  state         TEXT NOT NULL REFERENCES job_state(state),
  stages        JSONB,
  stage         TEXT,
  stage_index   INTEGER,
  done          INTEGER NOT NULL DEFAULT 0 CHECK (done >= 0),
  total         INTEGER CHECK (total IS NULL OR total >= 0),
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

CREATE TABLE IF NOT EXISTS schema_version (
  version     TEXT PRIMARY KEY,
  applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO schema_version (version) VALUES ('5.0') ON CONFLICT DO NOTHING;

-- Derived, never stored: the source of truth is book<->subject and
-- book<->author; this is a join.
CREATE OR REPLACE VIEW author_subject AS
  SELECT ba.slug, bs.subject, count(DISTINCT ba.book_id) AS books
    FROM book_author ba
    JOIN book_subject bs USING (book_id)
   WHERE ba.contribution = 'author'
   GROUP BY ba.slug, bs.subject;
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_schema_vocabulary.py -v`
Expected: 12 passed.

- [ ] **Step 5: Apply it to a scratch database**

```bash
acervo infra reset
acervo infra status
```
Expected: both services up, no DDL error. A syntax error or a forward reference surfaces here.

- [ ] **Step 6: Commit**

```bash
git add tests/test_schema_vocabulary.py src/infrastructure/persistence/postgres/schema.sql
git commit -m "feat: schema 5.0 — lookup tables, real foreign keys, no parser provenance"
```

---

### Task 5: `VocabularyReader` — uma fonte só para o vocabulário

Apaga as duas duplicações que existem hoje: `editorial_roles` escrito em `book_repository.py:110-114` e em `chunking_policy.py:7-13`; o dicionário FTS escrito em `chunk_book.py:90-94` e em `book_repository.py:121-126`.

**Files:**
- Modify: `src/domain/documents/ports.py` (porta nova)
- Modify: `src/domain/chunking/chunking_policy.py` (campos obrigatórios, constante deletada)
- Modify: `src/application/chunking/chunk_book.py:88-107`
- Create: `src/infrastructure/persistence/postgres/repositories/vocabulary_repository.py`
- Modify: `src/presentation/container.py:99-101`
- Test: `tests/test_vocabulary_repository.py`

**Interfaces:**
- Consumes: as tabelas `division_role` e `language` da Task 4.
- Produces: `VocabularyReader` Protocol com `editorial_roles() -> frozenset[str]` e `fts_configs() -> dict[str, str]`. `ChunkingPolicy(target, ceiling, minimum, editorial_roles, fts_configs)` — os dois últimos **obrigatórios**, sem default.

- [ ] **Step 1: Write the failing test**

```python
"""The vocabulary lives in Postgres; nothing keeps a second copy.

Two rules were written twice before this: the editorial role set (in the book
repository and in ChunkingPolicy) and the language -> FTS dictionary map (in
the book repository and in ChunkBook). Two copies of one rule in two layers
can diverge in silence.
"""
from __future__ import annotations

import pytest

from domain.chunking.chunking_policy import ChunkingPolicy
from infrastructure.persistence.postgres.repositories.vocabulary_repository import (
    VocabularyRepository,
)


def test_chunking_policy_requires_the_vocabulary() -> None:
    """No default: a stale in-memory copy must be impossible to construct."""
    with pytest.raises(TypeError):
        ChunkingPolicy(target=350, ceiling=700, minimum=250)  # type: ignore[call-arg]


def test_chunking_policy_takes_the_vocabulary_it_is_given() -> None:
    policy = ChunkingPolicy(target=350, ceiling=700, minimum=250,
                            editorial_roles=frozenset({"preface"}),
                            fts_configs={"pt": "portuguese"})
    assert policy.editorial_roles == frozenset({"preface"})
    assert policy.fts_configs["pt"] == "portuguese"


def test_the_module_no_longer_exports_a_hardcoded_role_set() -> None:
    import domain.chunking.chunking_policy as module
    assert not hasattr(module, "EDITORIAL_ROLES")


@pytest.mark.live
def test_editorial_roles_come_from_the_database() -> None:
    roles = VocabularyRepository().editorial_roles()
    assert "preface" in roles
    assert "content" not in roles, "content is the author's own voice"


@pytest.mark.live
def test_fts_configs_come_from_the_database() -> None:
    configs = VocabularyRepository().fts_configs()
    assert configs["pt"] == "portuguese"
    assert configs["en"] == "english"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_vocabulary_repository.py -v`
Expected: FAIL — `ModuleNotFoundError: vocabulary_repository`, and `ChunkingPolicy` accepts three arguments today.

- [ ] **Step 3: Write the port**

Append to `src/domain/documents/ports.py`:

```python
class VocabularyReader(Protocol):
    """The controlled vocabularies Postgres owns.

    Read once at composition time, not per call: the values change only when
    `schema.sql` changes, and the process is restarted for that anyway.
    """

    def editorial_roles(self) -> frozenset[str]: ...

    def fts_configs(self) -> dict[str, str]: ...
```

- [ ] **Step 4: Make the policy carry it**

Replace `src/domain/chunking/chunking_policy.py` entirely:

```python
"""Chunking rules as data. No I/O, no environment."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class ChunkingPolicy:
    """`editorial_roles` and `fts_configs` have no default on purpose.

    Both are Postgres' vocabulary (`division_role.editorial`,
    `language.fts_config`). A default here would be a second copy that a
    caller could silently keep using after the table changed.
    """
    target: int
    ceiling: int
    minimum: int
    editorial_roles: frozenset[str]
    fts_configs: Mapping[str, str]


@dataclass(frozen=True)
class WindowPolicy:
    target: int
    overlap_sentences: int
```

- [ ] **Step 5: Make ChunkBook read from the policy**

In `src/application/chunking/chunk_book.py`, replace `_fts_config_from` (lines 88-94) and `_voice_from` (96-107):

```python
    def _fts_config_from(self, language: str) -> str:
        """The Postgres FTS dictionary for a language, 'simple' when there is none."""
        return self.policy.fts_configs.get((language or "").lower()[:2], "simple")

    def _voice_from(self, role: str, has_translator: bool) -> str:
        """Who speaks in this passage.

        In Jowett's Republic, Analysis and Introduction are by the translator —
        attributing them to Plato would be a serious error. Deterministic rule by role.
        """
        if role == "content":
            return "author"
        if role == "title_page":
            return "editor"
        if role in self.policy.editorial_roles:
            return "translator" if has_translator else "editor"
        return "unknown"
```

- [ ] **Step 6: Write the repository**

Create `src/infrastructure/persistence/postgres/repositories/vocabulary_repository.py`:

```python
"""The controlled vocabularies, read from the tables that own them."""
from __future__ import annotations

from infrastructure.persistence.postgres.connection import connect


class VocabularyRepository:
    """Implements domain.documents.ports.VocabularyReader."""

    def editorial_roles(self) -> frozenset[str]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT role FROM division_role WHERE editorial"
            ).fetchall()
        return frozenset(row[0] for row in rows)

    def fts_configs(self) -> dict[str, str]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT code, fts_config FROM language"
            ).fetchall()
        return {row[0]: row[1] for row in rows}
```

- [ ] **Step 7: Wire it in the container**

In `src/presentation/container.py`, add the import beside the other repositories:

```python
from infrastructure.persistence.postgres.repositories.vocabulary_repository import (
    VocabularyRepository,
)
```

and replace the `ChunkBook` construction at line 99:

```python
    vocabulary = VocabularyRepository()
    chunking_policy = ChunkingPolicy(
        target=s.fragment_target, ceiling=s.fragment_ceiling, minimum=s.fragment_minimum,
        editorial_roles=vocabulary.editorial_roles(),
        fts_configs=vocabulary.fts_configs())
```

then pass `chunk_book=ChunkBook(chunking_policy)` to `IngestBook`.

- [ ] **Step 8: Register the `live` marker**

Create `pytest.ini` if it does not exist, or add to the existing config:

```ini
[pytest]
markers =
    live: needs the two databases running (acervo infra start)
```

- [ ] **Step 9: Run the tests**

```bash
python -m pytest tests/test_vocabulary_repository.py -v
python -m pytest tests/test_dependency_rule.py -v
```
Expected: all passed. `domain/chunking/chunking_policy.py` imports only `dataclasses` and `typing`.

- [ ] **Step 10: Commit**

```bash
git add src/domain/documents/ports.py src/domain/chunking/chunking_policy.py \
        src/application/chunking/chunk_book.py src/presentation/container.py \
        src/infrastructure/persistence/postgres/repositories/vocabulary_repository.py \
        tests/test_vocabulary_repository.py pytest.ini
git commit -m "refactor: read the controlled vocabulary from Postgres, not from two copies"
```

---

### Task 6: `UnitOfWork` — uma transação para os três writes

Sem isto as FKs estruturais da Task 4 tornam a ingestão *mais* frágil: hoje `ingest_book.py:117-119` usa três `connect()` independentes, e um crash no meio deixa livro sem divisões.

**Files:**
- Create: `src/shared/contracts/unit_of_work.py`
- Create: `src/infrastructure/persistence/postgres/unit_of_work.py`
- Modify: `src/infrastructure/persistence/postgres/connection.py` (contexto de transação compartilhada)
- Modify: `src/application/ingestion/ingest_book.py:115-124`
- Modify: `src/presentation/container.py`
- Test: `tests/test_unit_of_work.py`

**Interfaces:**
- Consumes: `connect()`.
- Produces: `UnitOfWork` Protocol com `__enter__`/`__exit__` (context manager). `PostgresUnitOfWork` implementa-o rebindando o `connect()` das repositórios para uma conexão única via `contextvars`.

- [ ] **Step 1: Write the failing test**

```python
"""The three writers of stage 3 must commit or fail together.

`IngestBook` writes the book row, then the structure, then the fragments —
three repositories, three `connect()` calls, three transactions today. With
`fragment.division_path` now referencing `division`, a crash between the
second and third leaves a database whose next write is rejected.
"""
from __future__ import annotations

import pytest

from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.unit_of_work import PostgresUnitOfWork


@pytest.mark.live
def test_two_writes_in_one_unit_share_a_transaction() -> None:
    with connect() as connection:
        connection.execute("DROP TABLE IF EXISTS uow_probe")
        connection.execute("CREATE TABLE uow_probe (n INTEGER)")

    with pytest.raises(RuntimeError):
        with PostgresUnitOfWork():
            with connect() as connection:
                connection.execute("INSERT INTO uow_probe VALUES (1)")
            with connect() as connection:
                connection.execute("INSERT INTO uow_probe VALUES (2)")
            raise RuntimeError("boom")

    with connect() as connection:
        rows = connection.execute("SELECT count(*) FROM uow_probe").fetchone()[0]
    assert rows == 0, "the failed unit must have rolled both inserts back"

    with connect() as connection:
        connection.execute("DROP TABLE uow_probe")


@pytest.mark.live
def test_a_successful_unit_commits_everything() -> None:
    with connect() as connection:
        connection.execute("DROP TABLE IF EXISTS uow_probe")
        connection.execute("CREATE TABLE uow_probe (n INTEGER)")

    with PostgresUnitOfWork():
        with connect() as connection:
            connection.execute("INSERT INTO uow_probe VALUES (1)")
        with connect() as connection:
            connection.execute("INSERT INTO uow_probe VALUES (2)")

    with connect() as connection:
        rows = connection.execute("SELECT count(*) FROM uow_probe").fetchone()[0]
        connection.execute("DROP TABLE uow_probe")
    assert rows == 2


@pytest.mark.live
def test_connect_outside_a_unit_still_commits_on_its_own() -> None:
    """The pooled behaviour must be unchanged for every caller that is not in a unit."""
    with connect() as connection:
        connection.execute("DROP TABLE IF EXISTS uow_probe")
        connection.execute("CREATE TABLE uow_probe (n INTEGER)")
        connection.execute("INSERT INTO uow_probe VALUES (7)")

    with connect() as connection:
        value = connection.execute("SELECT n FROM uow_probe").fetchone()[0]
        connection.execute("DROP TABLE uow_probe")
    assert value == 7
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_unit_of_work.py -v -m live`
Expected: FAIL — `ModuleNotFoundError: infrastructure.persistence.postgres.unit_of_work`.

- [ ] **Step 3: Write the port**

Create `src/shared/contracts/unit_of_work.py`:

```python
"""One transaction spanning several repositories.

Cross-cutting, like `ProgressReporter`: the caller that needs it is an
application use case, and the implementation is infrastructure's.
"""
from __future__ import annotations

from types import TracebackType
from typing import Protocol


class UnitOfWork(Protocol):
    """A context manager whose body commits once, or not at all."""

    def __enter__(self) -> "UnitOfWork": ...

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None,
                 tb: TracebackType | None) -> bool | None: ...


class NullUnitOfWork:
    """The default: each repository commits on its own, as before."""

    def __enter__(self) -> "NullUnitOfWork":
        return self

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None,
                 tb: TracebackType | None) -> bool | None:
        return None
```

- [ ] **Step 4: Let `connect()` join an open unit**

Replace `connect` in `src/infrastructure/persistence/postgres/connection.py` and add the context variable above it:

```python
_current: contextvars.ContextVar["psycopg.Connection | None"] = contextvars.ContextVar(
    "acervo_current_connection", default=None)


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    """Opens a transactional connection. Commit on success, rollback on error.

    Inside an open `PostgresUnitOfWork` this yields that unit's connection
    instead, without committing — the unit owns the transaction. Outside one
    the behaviour is what it always was, and callers still must not know a
    pool is underneath.
    """
    joined = _current.get()
    if joined is not None:
        yield joined
        return
    with pool().connection() as conn:
        yield conn
```

Add `import contextvars` to the imports.

- [ ] **Step 5: Write the implementation**

Create `src/infrastructure/persistence/postgres/unit_of_work.py`:

```python
"""Postgres implementation of shared.contracts.unit_of_work.UnitOfWork."""
from __future__ import annotations

from types import TracebackType

from infrastructure.persistence.postgres.connection import _current, pool


class PostgresUnitOfWork:
    """Binds one pooled connection for the duration of the block.

    Every `connect()` inside the block yields this connection and does not
    commit; the commit (or the rollback) happens once, here, on exit.
    """

    def __init__(self) -> None:
        self._cm = None
        self._connection = None
        self._token = None

    def __enter__(self) -> "PostgresUnitOfWork":
        self._cm = pool().connection()
        self._connection = self._cm.__enter__()
        self._token = _current.set(self._connection)
        return self

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None,
                 tb: TracebackType | None) -> bool | None:
        _current.reset(self._token)
        return self._cm.__exit__(exc_type, exc, tb)
```

- [ ] **Step 6: Use it in stage 3**

In `src/application/ingestion/ingest_book.py`, add the field to the dataclass (default keeps every existing test working):

```python
    unit_of_work: UnitOfWork = field(default_factory=NullUnitOfWork)
```

with `from shared.contracts.unit_of_work import NullUnitOfWork, UnitOfWork` at the top, then wrap the three writes:

```python
        self.progress.begin_stage(_STAGE_LABELS[2])
        try:
            with self.unit_of_work:
                self.books.save(book)
                self.structure_writer.save_structure(structure, fragments)
                saved = self.fragments.save_many(fragments)
            self.state.mark_stage(book_id, stage.TEXT, stage.OK)
        except BaseException:
            self.progress.end_stage()
            raise
        self.progress.end_stage(f"{saved} fragments")
```

`mark_stage` stays outside the unit on purpose: it records that the text landed, and must not be rolled back with the write it is describing — it is written only after the unit committed.

- [ ] **Step 7: Wire it**

In `src/presentation/container.py`, import `PostgresUnitOfWork` and pass `unit_of_work=PostgresUnitOfWork()` to `IngestBook`.

- [ ] **Step 8: Run the tests**

```bash
python -m pytest tests/test_unit_of_work.py -v -m live
python -m pytest tests/test_connection_pool.py tests/test_ingest_book_stages.py tests/test_ingest_resume.py -v
```
Expected: all passed. The stage labels are untouched, so `test_ingest_book_stages.py` must not need editing.

- [ ] **Step 9: Commit**

```bash
git add src/shared/contracts/unit_of_work.py \
        src/infrastructure/persistence/postgres/unit_of_work.py \
        src/infrastructure/persistence/postgres/connection.py \
        src/application/ingestion/ingest_book.py src/presentation/container.py \
        tests/test_unit_of_work.py
git commit -m "feat: one transaction for the three writes of the text stage"
```

---

### Task 7: Domínio — `StrEnum` e dataclasses sem procedência de parser

**Files:**
- Modify: `src/domain/jobs/job.py:8-22`
- Modify: `src/domain/ingestion/ingestion_stage.py`
- Modify: `src/domain/documents/book.py:19-58`
- Modify: `src/domain/documents/division.py`
- Modify: `src/domain/chunking/fragment.py:24-36`
- Modify: `src/application/chunking/chunk_book.py:64-67`
- Test: `tests/test_domain_vocabulary.py`

**Interfaces:**
- Consumes: nada.
- Produces: `JobState`/`JobKind`/`IngestionStage`/`IngestionStatus` como `StrEnum`. `Book` sem `strategy`/`confidence`/`coverage`/`warnings`/`subjects`/`languages` e com os 10 escalares novos. `Division` sem `origin`/`synthetic`/`confidence`/`confirmed_by_toc`. `Fragment` sem `confidence`/`synthetic_division`.

- [ ] **Step 1: Write the failing test**

```python
"""Vocabulary as StrEnum, and no parser provenance on the persisted shapes."""
from __future__ import annotations

import json

from domain.chunking.fragment import Fragment
from domain.documents.book import Book
from domain.documents.division import Division
from domain.jobs.job import Job, JobKind, JobState


def test_job_state_is_a_str_enum() -> None:
    assert JobState.RUNNING == "running"
    assert isinstance(JobState.RUNNING, str)
    assert json.dumps({"state": JobState.RUNNING}) == '{"state": "running"}'


def test_job_kind_is_a_str_enum() -> None:
    assert JobKind.INGEST == "ingest"
    assert isinstance(JobKind.INGEST, str)


def test_terminal_still_answers_finished() -> None:
    assert Job(id="x", kind=JobKind.INGEST, state=JobState.FAILED).finished()
    assert not Job(id="x", kind=JobKind.INGEST, state=JobState.RUNNING).finished()


def test_ingestion_stage_is_a_str_enum() -> None:
    from domain.ingestion.ingestion_stage import IngestionStage, IngestionStatus
    assert IngestionStage.COMPLETED == "completed"
    assert IngestionStatus.OK == "ok"
    assert isinstance(IngestionStage.COMPLETED, str)


def test_book_carries_the_gutendex_scalars() -> None:
    book = Book(id=1497, work_key="the-republic|plato", title="The Republic",
                media_type="Text", download_count=18829, copyright=False,
                rights="public domain", raw_title="The Republic")
    assert book.media_type == "Text"
    assert book.download_count == 18829
    assert book.copyright is False


def test_book_no_longer_carries_parser_provenance() -> None:
    book = Book(id=1, work_key="k", title="t")
    for gone in ("strategy", "confidence", "coverage", "warnings"):
        assert not hasattr(book, gone), f"Book still carries {gone}"


def test_book_no_longer_carries_the_collections() -> None:
    """subjects and languages are tables now; they come by join, not on the row."""
    book = Book(id=1, work_key="k", title="t")
    assert not hasattr(book, "subjects")
    assert not hasattr(book, "languages")


def test_division_no_longer_carries_parser_provenance() -> None:
    division = Division(path="1")
    for gone in ("origin", "synthetic", "confidence", "confirmed_by_toc"):
        assert not hasattr(division, gone), f"Division still carries {gone}"


def test_fragment_no_longer_carries_parser_provenance() -> None:
    fragment = Fragment(book_id=1, path="1.f1", work_key="k", global_order=0, text="t")
    assert not hasattr(fragment, "confidence")
    assert not hasattr(fragment, "synthetic_division")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_domain_vocabulary.py -v`
Expected: FAIL — `JobState.RUNNING` is a plain class attribute (the `isinstance` passes but `IngestionStage` does not exist), and every `not hasattr` assertion fails.

- [ ] **Step 3: Rewrite the job vocabulary**

In `src/domain/jobs/job.py`, replace the two constant classes:

```python
from enum import StrEnum


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobKind(StrEnum):
    INGEST = "ingest"
    REINDEX = "reindex"
    BACKFILL = "backfill"


TERMINAL_STATES = (JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED)
```

and `Job.finished`:

```python
    def finished(self) -> bool:
        return self.state in TERMINAL_STATES
```

Then update every `JobState.TERMINAL` reference:

Run: `grep -rn "JobState.TERMINAL" src/ tests/ --include=*.py`
Replace each with `TERMINAL_STATES`, importing it from `domain.jobs.job`.

- [ ] **Step 4: Rewrite the ingestion vocabulary**

Replace `src/domain/ingestion/ingestion_stage.py`:

```python
"""Ingestion pipeline stages."""
from __future__ import annotations

from enum import StrEnum


class IngestionStage(StrEnum):
    TEXT = "text"
    VECTORS = "vectors"
    COMPLETED = "completed"


class IngestionStatus(StrEnum):
    OK = "ok"
    ERROR = "error"


# Module-level aliases: the pipeline imports this module as `stage` and writes
# `stage.TEXT`, which must keep working.
TEXT = IngestionStage.TEXT
VECTORS = IngestionStage.VECTORS
COMPLETED = IngestionStage.COMPLETED
OK = IngestionStatus.OK
ERROR = IngestionStatus.ERROR
```

- [ ] **Step 5: Slim the three persisted dataclasses**

In `src/domain/documents/book.py`, replace the `Book` dataclass body and `from_structure`:

```python
@dataclass
class Book:
    """The bibliographic row.

    Collections — subjects, languages, shelves, formats, summaries — are tables
    of their own and come by join, the way authors always did. Parser
    provenance is not persisted at all (spec §5).
    """
    id: int
    work_key: str
    title: str
    subtitle: str = ""
    raw_title: str = ""
    publication_year: Optional[int] = None
    publisher: str = ""
    publication_place: str = ""
    original_publication: str = ""
    release_date: str = ""
    credits: str = ""
    rights: str = ""
    copyright: Optional[bool] = None
    media_type: str = ""
    download_count: Optional[int] = None
    gutenberg_url: str = ""
    html_url: str = ""

    @classmethod
    def from_structure(cls, structure: object) -> "Book":
        """Build Book from a BookStructure (domain.parsing)."""
        from domain.parsing.book_structure import BookStructure
        from shared.utils.text import slug

        if not isinstance(structure, BookStructure):
            raise TypeError(f"Expected BookStructure, got {type(structure)}")

        author_slug = slug(structure.authors[0].name) if structure.authors else "anonymous"
        work_key = f"{slug(structure.title)}|{author_slug}"

        return cls(
            id=structure.id,
            work_key=work_key,
            title=structure.title,
            subtitle=structure.subtitle,
            raw_title=structure.raw_title,
            publication_year=structure.publication_year,
            publisher=structure.publisher,
            publication_place=structure.publication_place,
            original_publication=structure.original_publication,
            release_date=structure.gutenberg_release_date,
            credits=structure.credits,
            rights=structure.rights,
            copyright=structure.copyright,
            media_type=structure.media_type,
            download_count=structure.downloads,
            gutenberg_url=structure.url_gutenberg,
            html_url=structure.url_html,
        )
```

`BookMetadata` is unchanged — it keeps `subjects` and `languages`, which the repository now fills by join (Task 9).

In `src/domain/documents/division.py`, delete `synthetic`, `confirmed_by_toc`, `origin` and `confidence`, and add `paragraph_count` (already present) — the remaining fields are `path`, `type`, `role`, `title`, `label`, `detected_number`, `anchor`, `source_tag`, `classes`, `depth`, `word_count`, `paragraph_count`.

In `src/domain/chunking/fragment.py`, delete `confidence: float = 0.0` and `synthetic_division: bool = False`.

- [ ] **Step 6: Stop populating them in ChunkBook**

In `src/application/chunking/chunk_book.py`, delete the two lines inside the `Fragment(...)` construction:

```python
                    confidence=division.confidence,
                    synthetic_division=division.synthetic,
```

- [ ] **Step 7: Run the tests**

```bash
python -m pytest tests/test_domain_vocabulary.py tests/test_dependency_rule.py -v
python -m pytest tests/test_worker.py tests/test_job_repository.py tests/test_ingestion_state.py -v
```
Expected: all passed. `enum` is stdlib.

- [ ] **Step 8: Commit**

```bash
git add src/domain tests/test_domain_vocabulary.py src/application/chunking/chunk_book.py
git commit -m "refactor: StrEnum vocabulary, and drop parser provenance from the persisted shapes"
```

---

### Task 8: `BookRepository` escreve o catálogo

**Files:**
- Modify: `src/infrastructure/persistence/postgres/repositories/book_repository.py:128-158` (`_save_book`), `:36-60` (`_save_authors`)
- Add: `_save_catalogue` no mesmo arquivo
- Test: `tests/test_catalogue_repository.py`

**Interfaces:**
- Consumes: `BookStructure` da Task 2, tabelas da Task 4.
- Produces: `BookRepository.save_structure(structure, fragments)` passa a gravar `book_shelf`, `book_subject`, `book_language`, `book_format`, `book_summary` e os `editors`. `BookRepository._shelf_kind(label) -> tuple[str, str]` devolve `(label_sem_prefixo, kind)`.

- [ ] **Step 1: Write the failing test**

```python
"""The catalogue Gutendex returns reaches Postgres as relations.

`bookshelves` was the biggest loss: measured over the 49 cached books it
accounts for 611 of 611 book-to-book edges, and every subject edge was already
a shelf edge (spec §2).
"""
from __future__ import annotations

import pytest

from infrastructure.persistence.postgres.repositories.book_repository import BookRepository


def test_category_prefix_becomes_the_kind() -> None:
    assert BookRepository._shelf_kind("Category: Philosophy & Ethics") == (
        "Philosophy & Ethics", "category")


def test_a_bare_shelf_is_named() -> None:
    assert BookRepository._shelf_kind("Harvard Classics") == ("Harvard Classics", "named")


def test_the_prefix_must_be_exact() -> None:
    """`Categorical imperative` is not a category shelf."""
    assert BookRepository._shelf_kind("Categorical imperative") == (
        "Categorical imperative", "named")


@pytest.mark.live
def test_shelves_subjects_and_languages_are_written(clean_book) -> None:
    from domain.parsing.book_structure import Author, BookStructure
    from infrastructure.persistence.postgres.connection import connect

    structure = BookStructure(
        id=999999, title="Probe", languages=["en", "la"],
        authors=[Author(name="Plato")],
        editors=[Author(name="Someone, Else")],
        subjects=["Justice -- Early works to 1800", "Classical literature"],
        shelves=["Category: Philosophy & Ethics", "Philosophy"],
        summaries=["A probe."],
        formats={"text/html": "https://example.invalid/1"},
    )
    repository = BookRepository()
    repository.save(__import__("domain.documents.book", fromlist=["Book"]).Book
                    .from_structure(structure))
    repository.save_structure(structure, [])

    with connect() as connection:
        shelves = {r[0] for r in connection.execute(
            "SELECT shelf FROM book_shelf WHERE book_id = 999999").fetchall()}
        kinds = dict(connection.execute("SELECT label, kind FROM shelf").fetchall())
        subjects = {r[0] for r in connection.execute(
            "SELECT subject FROM book_subject WHERE book_id = 999999").fetchall()}
        languages = connection.execute(
            "SELECT code, position FROM book_language WHERE book_id = 999999"
            " ORDER BY position").fetchall()
        summaries = connection.execute(
            "SELECT text FROM book_summary WHERE book_id = 999999").fetchall()
        formats = connection.execute(
            "SELECT mime, url FROM book_format WHERE book_id = 999999").fetchall()
        editors = connection.execute(
            "SELECT slug FROM book_author WHERE book_id = 999999"
            " AND contribution = 'editor'").fetchall()

    assert shelves == {"Philosophy & Ethics", "Philosophy"}
    assert kinds["Philosophy & Ethics"] == "category"
    assert kinds["Philosophy"] == "named"
    assert subjects == {"Justice -- Early works to 1800", "Classical literature"}
    assert [row[0] for row in languages] == ["en", "la"], "Gutendex order is preserved"
    assert summaries == [("A probe.",)]
    assert formats == [("text/html", "https://example.invalid/1")]
    assert editors == [("someone-else",)]


@pytest.mark.live
def test_an_unseeded_language_is_inserted_on_demand(clean_book) -> None:
    """`la` has no FTS dictionary; it must still not fail the foreign key."""
    from infrastructure.persistence.postgres.connection import connect
    with connect() as connection:
        config = connection.execute(
            "SELECT fts_config FROM language WHERE code = 'la'").fetchone()
    assert config == ("simple",)


@pytest.mark.live
def test_source_metadata_is_stored(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure
    from infrastructure.persistence.postgres.connection import connect

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              source_metadata={"id": 999999, "download_count": 42})
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    with connect() as connection:
        raw = connection.execute(
            "SELECT source_metadata FROM book WHERE id = 999999").fetchone()[0]
    assert raw["download_count"] == 42
```

Add the fixture in a new `tests/conftest.py`:

```python
"""Shared fixtures. The live tests write to the real database."""
from __future__ import annotations

import pytest


@pytest.fixture
def clean_book():
    """Removes book 999999 before and after, so a live test starts from nothing."""
    from infrastructure.persistence.postgres.connection import connect

    def wipe() -> None:
        with connect() as connection:
            connection.execute("DELETE FROM book WHERE id = 999999")

    wipe()
    yield 999999
    wipe()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_catalogue_repository.py -v`
Expected: FAIL — `AttributeError: type object 'BookRepository' has no attribute '_shelf_kind'`.

- [ ] **Step 3: Write the shelf classifier**

Add to `BookRepository` in `src/infrastructure/persistence/postgres/repositories/book_repository.py`:

```python
    _CATEGORY_PREFIX = "Category: "

    @staticmethod
    def _shelf_kind(label: str) -> tuple[str, str]:
        """(label without the prefix, kind).

        Gutendex ships two shelf taxonomies in one list: `Category: X` is
        Project Gutenberg's browse tree, a bare label is a curated bookshelf
        (`Harvard Classics`, `PT Contos`). Reading the literal prefix, not
        guessing.
        """
        if label.startswith(BookRepository._CATEGORY_PREFIX):
            return label[len(BookRepository._CATEGORY_PREFIX):].strip(), "category"
        return label.strip(), "named"
```

- [ ] **Step 4: Write `_save_catalogue` and call it**

Add the method, and call it from `save_structure` right after `_save_authors`:

```python
    def save_structure(self, structure: BookStructure, fragments: list[Fragment]) -> None:
        """Save the catalogue, authors/translators/editors and the division tree.

        Divisions are aggregated from `fragments` (word/fragment counts per
        division path) because that is where those totals are computed —
        mirrors `ChunkBook`'s reading-order traversal.
        """
        with connect() as connection:
            with connection.cursor() as cursor:
                self._save_catalogue(cursor, structure)
                self._save_authors(cursor, structure)
                self._save_divisions(cursor, structure, fragments)

    def _save_catalogue(self, cursor, structure: BookStructure) -> None:
        """Shelves, subjects, languages, formats and summaries — all as relations."""
        book_id = structure.id
        for table in ("book_shelf", "book_subject", "book_language",
                      "book_format", "book_summary"):
            cursor.execute(f"DELETE FROM {table} WHERE book_id = %s", (book_id,))

        for raw in structure.shelves:
            label, kind = self._shelf_kind(raw)
            if not label:
                continue
            cursor.execute(
                "INSERT INTO shelf (label, kind) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                (label, kind))
            cursor.execute(
                "INSERT INTO book_shelf (book_id, shelf) VALUES (%s,%s)"
                " ON CONFLICT DO NOTHING", (book_id, label))

        for label in structure.subjects:
            label = label.strip()
            if not label:
                continue
            cursor.execute(
                "INSERT INTO subject (label) VALUES (%s) ON CONFLICT DO NOTHING",
                (label,))
            cursor.execute(
                "INSERT INTO book_subject (book_id, subject) VALUES (%s,%s)"
                " ON CONFLICT DO NOTHING", (book_id, label))

        for position, code in enumerate(structure.languages):
            code = (code or "").strip().lower()
            if not code:
                continue
            # Gutendex returns any ISO code; a language with no FTS dictionary
            # falls back to 'simple', which is what the old code did anyway.
            cursor.execute(
                "INSERT INTO language (code, fts_config) VALUES (%s,'simple')"
                " ON CONFLICT (code) DO NOTHING", (code,))
            cursor.execute(
                "INSERT INTO book_language (book_id, code, position) VALUES (%s,%s,%s)"
                " ON CONFLICT DO NOTHING", (book_id, code, position))

        for mime, url in (structure.formats or {}).items():
            cursor.execute(
                "INSERT INTO book_format (book_id, mime, url) VALUES (%s,%s,%s)"
                " ON CONFLICT (book_id, mime) DO UPDATE SET url = EXCLUDED.url",
                (book_id, mime, url))

        for position, text in enumerate(structure.summaries):
            cursor.execute(
                "INSERT INTO book_summary (book_id, position, text) VALUES (%s,%s,%s)"
                " ON CONFLICT DO NOTHING", (book_id, position, text))
```

- [ ] **Step 5: Add editors to `_save_authors`**

In `_save_authors`, extend the contribution loop:

```python
        for contribution, people in (("author", structure.authors),
                                      ("translator", structure.translators),
                                      ("editor", structure.editors)):
```

- [ ] **Step 6: Rewrite `_save_book` for the new columns**

`source_metadata` is deliberately **not** here: the raw payload belongs to the
`BookStructure`, not to `Book`, so it is written in `_save_catalogue` (Step 4),
which has the structure in hand. `_save_book` takes 17 values.

```python
    def _save_book(self, cursor, book: Book) -> None:
        cursor.execute(
            """
            INSERT INTO book (
                id, work_key, title, subtitle, raw_title,
                publication_year, publisher, publication_place,
                original_publication, release_date, credits, rights,
                copyright, media_type, download_count,
                gutenberg_url, html_url
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO UPDATE SET
                work_key=EXCLUDED.work_key,
                title=EXCLUDED.title,
                subtitle=EXCLUDED.subtitle,
                raw_title=EXCLUDED.raw_title,
                publication_year=EXCLUDED.publication_year,
                publisher=EXCLUDED.publisher,
                publication_place=EXCLUDED.publication_place,
                original_publication=EXCLUDED.original_publication,
                release_date=EXCLUDED.release_date,
                credits=EXCLUDED.credits,
                rights=EXCLUDED.rights,
                copyright=EXCLUDED.copyright,
                media_type=EXCLUDED.media_type,
                download_count=EXCLUDED.download_count,
                gutenberg_url=EXCLUDED.gutenberg_url,
                html_url=EXCLUDED.html_url
            """,
            (
                book.id, book.work_key, book.title, book.subtitle, book.raw_title,
                book.publication_year, book.publisher, book.publication_place,
                book.original_publication, book.release_date, book.credits, book.rights,
                book.copyright, book.media_type, book.download_count,
                book.gutenberg_url, book.html_url,
            ),
        )
```

Then add the raw payload as the **last** statement of `_save_catalogue`, after
the five loops:

```python
        cursor.execute(
            "UPDATE book SET source_metadata = %s, source_fetched_at = now()"
            " WHERE id = %s",
            (json.dumps(structure.source_metadata, ensure_ascii=False), book_id))
```

- [ ] **Step 7: Run the tests**

```bash
acervo infra start
python -m pytest tests/test_catalogue_repository.py -v
```
Expected: all passed.

- [ ] **Step 8: Commit**

```bash
git add src/infrastructure/persistence/postgres/repositories/book_repository.py \
        tests/test_catalogue_repository.py tests/conftest.py
git commit -m "feat: persist shelves, subjects, languages, formats and summaries"
```

---

### Task 9: `BookRepository` — leitura e árvore de divisões

**Files:**
- Modify: `src/infrastructure/persistence/postgres/repositories/book_repository.py` — `_save_divisions`, `get`, `list_all`, `metadata_for`
- Test: `tests/test_book_repository_reads.py`

**Interfaces:**
- Consumes: Tasks 4, 5, 7, 8.
- Produces: `BookRepository.get(book_id) -> Book | None` sem os campos removidos; `metadata_for` lê `subjects`/`languages` por join; `_save_divisions` grava `paragraph_count`, `book_toc_entry` e `illustration`, sem `origin`/`synthetic`/`confidence`.

- [ ] **Step 1: Write the failing test**

```python
"""The read paths must match the new projection, and the tree must carry
what the book printed: its own table of contents and its illustrations."""
from __future__ import annotations

import pytest


@pytest.mark.live
def test_divisions_carry_paragraph_count_and_no_provenance(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division, TocEntry
    from domain.parsing.paragraph import Paragraph
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(
        id=999999, title="Probe", languages=["en"],
        original_toc=[TocEntry(title="Chapter I", anchor="c1", level=1)],
        divisions=[Division(path="1", title="Chapter I", role="content", type="chapter",
                            depth=0,
                            paragraphs=[Paragraph(number=1, path="1.p1", text="a"),
                                        Paragraph(number=2, path="1.p2", text="b")])],
    )
    repository = BookRepository()
    repository.save(Book.from_structure(structure))
    repository.save_structure(structure, [])

    with connect() as connection:
        row = connection.execute(
            "SELECT paragraph_count, role, type FROM division"
            " WHERE book_id = 999999 AND path = '1'").fetchone()
        toc = connection.execute(
            "SELECT position, title, anchor, level FROM book_toc_entry"
            " WHERE book_id = 999999 ORDER BY position").fetchall()
        columns = {r[0] for r in connection.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'division'").fetchall()}

    assert row == (2, "content", "chapter")
    assert toc == [(0, "Chapter I", "c1", 1)]
    assert not ({"origin", "synthetic", "confidence"} & columns)


@pytest.mark.live
def test_an_unrecognised_division_type_is_null_not_empty(clean_book) -> None:
    """`division_type_of` returns '' when it does not recognise the label;
    '' is not a type, and the foreign key would refuse it."""
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(
        id=999999, title="Probe", languages=["en"],
        divisions=[Division(path="1", title="Untitled", role="content", type="")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    with connect() as connection:
        value = connection.execute(
            "SELECT type FROM division WHERE book_id = 999999 AND path = '1'").fetchone()[0]
    assert value is None


@pytest.mark.live
def test_metadata_for_reads_subjects_and_languages_by_join(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import Author, BookStructure
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(
        id=999999, title="Probe", languages=["en"], authors=[Author(name="Plato")],
        subjects=["Ethics", "Stoics"])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    metadata = BookRepository().metadata_for(999999)
    assert metadata is not None
    assert sorted(metadata.subjects) == ["Ethics", "Stoics"]
    assert metadata.languages == ["en"]
    assert metadata.authors == ["Plato"]


@pytest.mark.live
def test_get_returns_the_new_scalars(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              media_type="Text", downloads=42, copyright=False)
    BookRepository().save(Book.from_structure(structure))

    book = BookRepository().get(999999)
    assert book is not None
    assert book.media_type == "Text"
    assert book.download_count == 42
    assert book.copyright is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_book_repository_reads.py -v`
Expected: FAIL — `_save_divisions` still inserts `origin`, `synthetic` and `confidence`, columns that no longer exist.

- [ ] **Step 3: Rewrite `_save_divisions`**

```python
    def _save_divisions(self, cursor, structure: BookStructure,
                         fragments: list[Fragment]) -> None:
        cursor.execute("DELETE FROM division WHERE book_id = %s", (structure.id,))
        cursor.execute("DELETE FROM book_toc_entry WHERE book_id = %s", (structure.id,))

        for position, entry in enumerate(structure.original_toc):
            cursor.execute(
                "INSERT INTO book_toc_entry (book_id, position, title, anchor, level)"
                " VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (structure.id, position, entry.title, entry.anchor, entry.level))

        has_translator = bool(structure.translators)
        fts_config = self._fts_config_of((structure.languages or ["en"])[0])
        ranges: dict[str, list[int]] = {}
        counts: dict[str, list[int]] = {}
        for fragment in fragments:
            span = ranges.setdefault(fragment.division_path, [fragment.global_order] * 2)
            span[0] = min(span[0], fragment.global_order)
            span[1] = max(span[1], fragment.global_order)
            count = counts.setdefault(fragment.division_path, [0, 0])
            count[0] += 1
            count[1] += fragment.word_count

        illustrations: list[tuple] = []

        def descend(division: Division, parent: str | None, order: int) -> None:
            title = division.title or division.label or ""
            start, end = ranges.get(division.path, (None, None))
            n_fragments, n_words = counts.get(division.path, (0, 0))
            cursor.execute(
                """
                INSERT INTO division (
                    book_id, path, parent_path, "order",
                    depth, type, role, voice, title,
                    label, detected_number, anchor,
                    global_order_start, global_order_end,
                    fragment_count, paragraph_count, word_count,
                    title_tsv)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        to_tsvector(%s::regconfig, unaccent(%s)))
                """,
                (structure.id, division.path, parent, order, division.depth,
                 division.type or None,                 # '' is not a type
                 division.role, self._voice_of(division.role, has_translator),
                 title, division.label, division.detected_number, division.anchor,
                 start, end, n_fragments, len(division.paragraphs), n_words,
                 fts_config, title),
            )
            for position, illustration in enumerate(division.illustrations):
                illustrations.append((structure.id, division.path, position,
                                      illustration.src, illustration.alt))
            for index, child in enumerate(division.divisions, start=1):
                descend(child, division.path, index)

        for index, root in enumerate(structure.divisions, start=1):
            descend(root, None, index)

        # After every division exists: the foreign key is composite.
        for row in illustrations:
            cursor.execute(
                "INSERT INTO illustration (book_id, division_path, position, src, alt)"
                " VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", row)
```

- [ ] **Step 4: Read the vocabulary instead of hardcoding it**

Replace `_voice_of` and `_fts_config_of` so they query the tables:

```python
    def _voice_of(self, role: str, has_translator: bool) -> str:
        if role == "content":
            return "author"
        if role == "title_page":
            return "editor"
        if role in self._editorial_roles():
            return "translator" if has_translator else "editor"
        return "unknown"

    def _editorial_roles(self) -> frozenset[str]:
        """Cached per instance: the table changes only when schema.sql does."""
        if self._roles is None:
            with connect() as connection:
                rows = connection.execute(
                    "SELECT role FROM division_role WHERE editorial").fetchall()
            self._roles = frozenset(row[0] for row in rows)
        return self._roles

    def _fts_config_of(self, language: str) -> str:
        code = (language or "").lower()[:2]
        with connect() as connection:
            row = connection.execute(
                "SELECT fts_config FROM language WHERE code = %s", (code,)).fetchone()
        return row[0] if row else "simple"
```

Add `self._roles: frozenset[str] | None = None` in an `__init__`.

- [ ] **Step 5: Rewrite `get`, `list_all` and `metadata_for`**

Define the projection once, so the positional unpacking cannot drift (this is what `tests/test_fragment_repository.py` guards for fragments):

```python
_BOOK_COLUMNS = """id, work_key, title, subtitle, raw_title,
                   publication_year, publisher, publication_place,
                   original_publication, release_date, credits, rights,
                   copyright, media_type, download_count,
                   gutenberg_url, html_url"""


def _row_to_book(row) -> Book:
    return Book(
        id=row[0], work_key=row[1], title=row[2], subtitle=row[3], raw_title=row[4],
        publication_year=row[5], publisher=row[6] or "", publication_place=row[7] or "",
        original_publication=row[8] or "", release_date=row[9] or "",
        credits=row[10] or "", rights=row[11] or "", copyright=row[12],
        media_type=row[13] or "", download_count=row[14],
        gutenberg_url=row[15] or "", html_url=row[16] or "",
    )
```

then:

```python
    def get(self, book_id: int) -> Book | None:
        with connect() as connection:
            row = connection.execute(
                f"SELECT {_BOOK_COLUMNS} FROM book WHERE id = %s", (book_id,)).fetchone()
        return _row_to_book(row) if row else None

    def list_all(self) -> list[Book]:
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_BOOK_COLUMNS} FROM book ORDER BY title").fetchall()
        return [_row_to_book(row) for row in rows]
```

and `metadata_for`, whose subjects and languages now come by join:

```python
    def metadata_for(self, book_id: int) -> BookMetadata | None:
        """Implements domain.documents.ports.BookMetadataReader.

        Authors, subjects and languages all come from their own tables, each
        ordered so the embedded text is stable across rebuilds — an unordered
        aggregate would change the vector without the book changing.
        """
        with connect() as connection:
            row = connection.execute(
                """
                SELECT b.id, b.title, b.subtitle,
                       (SELECT coalesce(array_agg(bs.subject ORDER BY bs.subject), '{}')
                          FROM book_subject bs WHERE bs.book_id = b.id),
                       (SELECT coalesce(array_agg(bl.code ORDER BY bl.position), '{}')
                          FROM book_language bl WHERE bl.book_id = b.id),
                       (SELECT coalesce(array_agg(a.name ORDER BY a.name), '{}')
                          FROM book_author ba JOIN author a ON a.slug = ba.slug
                         WHERE ba.book_id = b.id AND ba.contribution = 'author')
                  FROM book b
                 WHERE b.id = %(book_id)s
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
```

The subject ordering changed from Gutendex order to alphabetical — but `_structure_from_metadata` already did `sorted(data.get("subjects", []))`, so `book_embedding_text` receives the same list it always did. **Verify this in Task 15 before reingesting**: a different order would change every book vector.

- [ ] **Step 6: Run the tests**

```bash
python -m pytest tests/test_book_repository_reads.py tests/test_store_book_vector.py \
                 tests/test_book_embedding_input.py -v
```
Expected: all passed.

- [ ] **Step 7: Commit**

```bash
git add src/infrastructure/persistence/postgres/repositories/book_repository.py \
        tests/test_book_repository_reads.py
git commit -m "feat: divisions carry the printed TOC and illustrations; reads drop provenance"
```

---

### Task 10: `fragment_mark` e a hidratação

**Files:**
- Modify: `src/infrastructure/persistence/postgres/repositories/fragment_repository.py:9-75`
- Modify: `src/infrastructure/persistence/postgres/repositories/passage_hydration_repository.py:20-56`
- Test: `tests/test_fragment_marks.py`
- Modify: `tests/test_fragment_repository.py` (a coluna `marks` saiu da projeção)

**Interfaces:**
- Consumes: Tasks 4, 7.
- Produces: `fragment` sem `confidence`, `synthetic_division` e `marks`; marcas em `fragment_mark`. `_FRAGMENT_COLUMNS` encolhe para 20 colunas; `_row_to_fragment` acompanha.

- [ ] **Step 1: Write the failing test**

```python
"""Marks are rows, not JSONB.

`marks` has a fixed shape ({word_offset, type, value}) and `type` is a
three-value vocabulary — exactly the thing a table with a foreign key is for.
`structure` stays JSONB: lines/items/cells vary by paragraph type and are
always read whole.
"""
from __future__ import annotations

import pytest

from domain.chunking.fragment import Fragment


@pytest.mark.live
def test_marks_are_written_as_rows(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    fragment = Fragment(
        book_id=999999, path="1.f1", division_path="1", work_key="probe|anon",
        global_order=0, text="Socrates spoke.", type="paragraph", role="content",
        voice="author", language="en", fts_config="english", word_count=2,
        marks=[{"word_offset": 1, "type": "page", "value": "327a"},
               {"word_offset": 2, "type": "note", "value": "n1"}])
    FragmentRepository().save_many([fragment])

    with connect() as connection:
        rows = connection.execute(
            "SELECT word_offset, type, value FROM fragment_mark"
            " WHERE book_id = 999999 AND path = '1.f1' ORDER BY word_offset").fetchall()
    assert rows == [(1, "page", "327a"), (2, "note", "n1")]


@pytest.mark.live
def test_marks_come_back_on_read(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])
    FragmentRepository().save_many([Fragment(
        book_id=999999, path="1.f1", division_path="1", work_key="probe|anon",
        global_order=0, text="Socrates spoke.", type="paragraph", role="content",
        voice="author", language="en", fts_config="english", word_count=2,
        marks=[{"word_offset": 1, "type": "page", "value": "327a"}])])

    [back] = FragmentRepository().for_book(999999)
    assert back.marks == [{"word_offset": 1, "type": "page", "value": "327a"}]


@pytest.mark.live
def test_an_invalid_mark_type_is_refused(clean_book) -> None:
    """The vocabulary is Postgres', not a convention."""
    import psycopg
    from infrastructure.persistence.postgres.connection import connect

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with connect() as connection:
            connection.execute(
                "INSERT INTO mark_type (type) VALUES ('note') ON CONFLICT DO NOTHING")
            connection.execute(
                "INSERT INTO fragment_mark (book_id, path, word_offset, type, value)"
                " VALUES (999999, '1.f1', 0, 'marginalia', 'x')")


@pytest.mark.live
def test_a_fragment_pointing_at_no_division_is_refused(clean_book) -> None:
    """The structural foreign key of spec §6.4.

    `fragment.division_path` referenced nothing before; a chunker that emitted
    a path outside the tree produced a fragment no neighbour lookup could
    place, and nothing complained.
    """
    import psycopg
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        FragmentRepository().save_many([Fragment(
            book_id=999999, path="9.f1", division_path="9",   # no division "9"
            work_key="probe|anon", global_order=0, text="orphan", type="paragraph",
            role="content", voice="author", language="en", fts_config="english",
            word_count=1)])


@pytest.mark.live
def test_an_invalid_role_is_refused(clean_book) -> None:
    """Vocabulary foreign keys cover division and fragment alike."""
    import psycopg
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="marginalia")])
    BookRepository().save(Book.from_structure(structure))

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        BookRepository().save_structure(structure, [])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_fragment_marks.py -v`
Expected: FAIL — `save_many` still inserts into a `marks` column that no longer exists (`UndefinedColumn`).

- [ ] **Step 3: Rewrite the fragment repository**

Replace the module constants and `save_many`:

```python
_FRAGMENT_COLUMNS = """book_id, path, division_path, work_key,
                       global_order, breadcrumb, division_title,
                       text, type, role,
                       voice, language, fts_config, authors,
                       year, word_count, page, anchor,
                       indexable, structure"""


def _row_to_fragment(row) -> Fragment:
    return Fragment(
        book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
        global_order=row[4], breadcrumb=row[5], division_title=row[6],
        text=row[7], type=row[8], role=row[9],
        voice=row[10], language=row[11], fts_config=row[12], authors=row[13],
        year=row[14], word_count=row[15], page=row[16], anchor=row[17],
        indexable=row[18], structure=row[19] if row[19] else {},
    )


_MARKS_FOR_BOOK = """
SELECT path, word_offset, type, value
  FROM fragment_mark
 WHERE book_id = %s
 ORDER BY path, word_offset
"""
```

and inside `FragmentRepository`:

```python
    def save_many(self, fragments: list[Fragment]) -> int:
        """Save multiple fragments and their marks."""
        if not fragments:
            return 0

        book_id = fragments[0].book_id
        with connect() as connection:
            with connection.cursor() as cursor:
                # fragment_mark cascades from fragment, so this clears both.
                cursor.execute("DELETE FROM fragment WHERE book_id = %s", (book_id,))

                for fragment in fragments:
                    cursor.execute(
                        f"""
                        INSERT INTO fragment ({_FRAGMENT_COLUMNS}, tsv)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                                to_tsvector(%s::regconfig, unaccent(%s)))
                        """,
                        (
                            fragment.book_id, fragment.path, fragment.division_path,
                            fragment.work_key, fragment.global_order, fragment.breadcrumb,
                            fragment.division_title, fragment.text, fragment.type,
                            fragment.role, fragment.voice, fragment.language,
                            fragment.fts_config, fragment.authors, fragment.year,
                            fragment.word_count, fragment.page, fragment.anchor,
                            fragment.indexable,
                            json.dumps(fragment.structure, ensure_ascii=False),
                            fragment.fts_config, fragment.text,
                        ),
                    )
                    for mark in fragment.marks:
                        cursor.execute(
                            """
                            INSERT INTO fragment_mark (
                                book_id, path, word_offset, type, value)
                            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
                            """,
                            (fragment.book_id, fragment.path, mark["word_offset"],
                             mark["type"], mark["value"]),
                        )

        return len(fragments)

    def _marks_for_book(self, book_id: int) -> dict[str, list[dict]]:
        with connect() as connection:
            rows = connection.execute(_MARKS_FOR_BOOK, (book_id,)).fetchall()
        grouped: dict[str, list[dict]] = {}
        for path, word_offset, type_, value in rows:
            grouped.setdefault(path, []).append(
                {"word_offset": word_offset, "type": type_, "value": value})
        return grouped
```

In `for_book`, attach them after building the fragments:

```python
        marks = self._marks_for_book(book_id)
        for fragment in fragments:
            fragment.marks = marks.get(fragment.path, [])
        return fragments
```

Apply the same attachment in `get_many` and `neighbours`, grouping by `book_id` first.

- [ ] **Step 4: Update the hydration repository**

In `passage_hydration_repository.py`, drop `f.confidence`, `f.synthetic_division` and `f.marks` from the projection, add the marks as an aggregate, and renumber the unpacking:

```python
                SELECT f.book_id, f.path, f.division_path,
                       f.work_key, f.global_order, f.breadcrumb,
                       f.division_title, f.text, f.type,
                       f.role, f.voice, f.language,
                       f.fts_config, f.authors, f.year,
                       f.word_count, f.page, f.anchor, f.structure,
                       l.title, l.gutenberg_url,
                       array_agg(DISTINCT a.name) FILTER (WHERE a.name IS NOT NULL) AS names,
                       coalesce(
                         (SELECT jsonb_agg(jsonb_build_object(
                                   'word_offset', m.word_offset,
                                   'type', m.type, 'value', m.value)
                                 ORDER BY m.word_offset)
                            FROM fragment_mark m
                           WHERE m.book_id = f.book_id AND m.path = f.path),
                         '[]'::jsonb) AS marks
                  FROM fragment f
                  JOIN book l ON l.id = f.book_id
                  LEFT JOIN book_author la
                         ON la.book_id = f.book_id AND la.contribution='author'
                  LEFT JOIN author a ON a.slug = la.slug
                 WHERE (f.book_id, f.path) IN (SELECT * FROM unnest(%s::int[], %s::text[]))
                 GROUP BY f.book_id, f.path, l.title, l.gutenberg_url
```

Positions in the new projection: 0-18 the fragment columns, **19** `l.title`,
**20** `l.gutenberg_url`, **21** `names`, **22** `marks`.

```python
            fragment = Fragment(
                book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
                global_order=row[4], breadcrumb=row[5], division_title=row[6],
                text=row[7], type=row[8], role=row[9], voice=row[10],
                language=row[11], fts_config=row[12], authors=row[13] or [], year=row[14],
                word_count=row[15], page=row[16], anchor=row[17],
                structure=row[18] or {}, marks=row[22] or [],
            )
            hydrated[fragment.key] = HydratedFragment(
                fragment=fragment, book_title=row[19],
                author_names=list(row[21] or []), url=row[20],
            )
```

- [ ] **Step 5: Update the projection guard**

`tests/test_fragment_repository.py` asserts that every column in the projection maps to a `Fragment` attribute of the same name. `marks` is no longer in the projection, so remove it from `_DEFAULTED`:

```python
_DEFAULTED = {"structure"}
```

- [ ] **Step 6: Run the tests**

```bash
python -m pytest tests/test_fragment_marks.py tests/test_fragment_repository.py -v
python -m pytest tests/test_api_search.py -v
```
Expected: all passed.

- [ ] **Step 7: Commit**

```bash
git add src/infrastructure/persistence/postgres/repositories/fragment_repository.py \
        src/infrastructure/persistence/postgres/repositories/passage_hydration_repository.py \
        tests/test_fragment_marks.py tests/test_fragment_repository.py
git commit -m "feat: marks become rows with a foreign key, not JSONB"
```

---

### Task 11: Notas — consertar, e começar a escrevê-las

Hoje `NoteRepository.save_many` é código morto e está quebrada: grava `",".join(...)` (uma `str`) numa coluna `TEXT[]`, e `get_many` chama `.split(",")` no que o psycopg devolve como `list`. Como ninguém a chama, nada nunca levantou.

**Files:**
- Modify: `src/infrastructure/persistence/postgres/repositories/note_repository.py` (reescrita)
- Modify: `src/domain/documents/note.py` (campo `anchor`, se ausente)
- Modify: `src/application/ingestion/ingest_book.py` (passar a escrever)
- Modify: `src/presentation/container.py` (injetar `notes`)
- Test: `tests/test_note_repository.py`

**Interfaces:**
- Consumes: Tasks 4, 6, 10 (`note_reference` referencia `fragment`, então as notas são escritas depois dos fragmentos, dentro da mesma unidade de trabalho).
- Produces: `NoteRepository.save_many(book_id: int, notes: list[Note]) -> None` gravando `note` + `note_reference`. `IngestBook.notes: NoteWriter`.

- [ ] **Step 1: Write the failing test**

```python
"""Footnotes are parsed and were never stored.

`collect_footnotes` runs at gutenberg_parser.py:256 and the result sits on
`BookStructure.footnotes`, but nothing called `NoteRepository.save_many` — so
the `note` table was always empty, and the "cited notes" half of the
Neighborhood expansion never returned anything.
"""
from __future__ import annotations

import pytest

from domain.documents.note import Note


@pytest.mark.live
def test_notes_and_their_references_are_written(clean_book) -> None:
    from domain.chunking.fragment import Fragment
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    from infrastructure.persistence.postgres.repositories.note_repository import (
        NoteRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])
    FragmentRepository().save_many([Fragment(
        book_id=999999, path="1.f1", division_path="1", work_key="probe|anon",
        global_order=0, text="Socrates spoke.", type="paragraph", role="content",
        voice="author", language="en", fts_config="english", word_count=2)])

    NoteRepository().save_many(999999, [
        Note(id="n1", label="[1]", text="See Book II.", references=["1.f1"])])

    with connect() as connection:
        notes = connection.execute(
            "SELECT note_id, label, text FROM note WHERE book_id = 999999").fetchall()
        references = connection.execute(
            "SELECT note_id, fragment_path FROM note_reference"
            " WHERE book_id = 999999").fetchall()

    assert notes == [("n1", "[1]", "See Book II.")]
    assert references == [("n1", "1.f1")]


@pytest.mark.live
def test_notes_round_trip(clean_book) -> None:
    from domain.chunking.fragment import Fragment
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    from infrastructure.persistence.postgres.repositories.note_repository import (
        NoteRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])
    FragmentRepository().save_many([Fragment(
        book_id=999999, path="1.f1", division_path="1", work_key="probe|anon",
        global_order=0, text="t", type="paragraph", role="content", voice="author",
        language="en", fts_config="english", word_count=1)])
    NoteRepository().save_many(999999, [
        Note(id="n1", label="[1]", text="See Book II.", references=["1.f1"])])

    [back] = NoteRepository().get_many(999999)
    assert back.id == "n1"
    assert back.references == ["1.f1"]


@pytest.mark.live
def test_a_reference_to_a_missing_fragment_is_dropped_not_fatal(clean_book) -> None:
    """The parser links a footnote to the paragraph that called it; chunking
    then merges paragraphs into fragments, so a call site can land in no
    fragment at all. That must not fail the ingestion."""
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.note_repository import (
        NoteRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    NoteRepository().save_many(999999, [
        Note(id="n1", label="[1]", text="orphan", references=["1.f404"])])

    with connect() as connection:
        notes = connection.execute(
            "SELECT count(*) FROM note WHERE book_id = 999999").fetchone()[0]
        references = connection.execute(
            "SELECT count(*) FROM note_reference WHERE book_id = 999999").fetchone()[0]
    assert notes == 1, "the note itself is kept"
    assert references == 0, "the dangling reference is dropped"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_note_repository.py -v`
Expected: FAIL — `save_many` inserts into `"references"`, a column that no longer exists.

- [ ] **Step 3: Rewrite the repository**

Replace `src/infrastructure/persistence/postgres/repositories/note_repository.py`:

```python
"""Footnote persistence.

A note's call sites are a relation (`note_reference`), not a TEXT[]: the same
paths are foreign keys into `fragment`, which is what makes "which notes does
this passage cite" a join rather than an array scan.
"""
from __future__ import annotations

from infrastructure.persistence.postgres.connection import connect

from domain.documents.note import Note


class NoteRepository:
    """Footnote CRUD operations."""

    def save_many(self, book_id: int, notes: list[Note]) -> None:
        if not notes:
            return

        with connect() as connection:
            with connection.cursor() as cursor:
                # note_reference cascades from note, so this clears both.
                cursor.execute("DELETE FROM note WHERE book_id = %s", (book_id,))

                cursor.execute(
                    "SELECT path FROM fragment WHERE book_id = %s", (book_id,))
                known = {row[0] for row in cursor.fetchall()}

                for note in notes:
                    note_id = note.id or note.anchor or ""
                    if not note_id:
                        continue
                    cursor.execute(
                        """
                        INSERT INTO note (book_id, note_id, label, text, anchor)
                        VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
                        """,
                        (book_id, note_id, note.label, note.text, note.anchor),
                    )
                    for path in note.references:
                        # The parser links a footnote to the paragraph that
                        # called it; chunking merges paragraphs into fragments,
                        # so a call site can land in no fragment. Drop it rather
                        # than fail the book.
                        if path not in known:
                            continue
                        cursor.execute(
                            """
                            INSERT INTO note_reference (book_id, note_id, fragment_path)
                            VALUES (%s,%s,%s) ON CONFLICT DO NOTHING
                            """,
                            (book_id, note_id, path),
                        )

    def delete_for_book(self, book_id: int) -> None:
        with connect() as connection:
            connection.execute("DELETE FROM note WHERE book_id = %s", (book_id,))

    def get_many(self, book_id: int) -> list[Note]:
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT n.note_id, n.label, n.text, n.anchor,
                       coalesce(array_agg(r.fragment_path ORDER BY r.fragment_path)
                                FILTER (WHERE r.fragment_path IS NOT NULL), '{}')
                  FROM note n
                  LEFT JOIN note_reference r
                         ON r.book_id = n.book_id AND r.note_id = n.note_id
                 WHERE n.book_id = %s
                 GROUP BY n.note_id, n.label, n.text, n.anchor
                """,
                (book_id,),
            ).fetchall()
        return [Note(id=row[0], label=row[1], text=row[2], anchor=row[3],
                     references=list(row[4] or [])) for row in rows]
```

Check `src/domain/documents/note.py`: if `Note` has no `anchor` field, add `anchor: str = ""`.

- [ ] **Step 4: Start writing them during ingestion**

In `src/application/ingestion/ingest_book.py`, add the port beside the others:

```python
class NoteWriter(Protocol):
    """See infrastructure.persistence.postgres.repositories.note_repository."""

    def save_many(self, book_id: int, notes: list[Note]) -> None: ...
```

`structure.footnotes` holds `domain.parsing.paragraph.Footnote`, while
`NoteRepository` expects `domain.documents.note.Note`. They carry the same five
fields, so add the conversion to `domain/documents/note.py`:

```python
    @classmethod
    def from_footnote(cls, footnote: object) -> "Note":
        """Build a Note from a domain.parsing.paragraph.Footnote.

        Typed as `object` rather than importing Footnote: `documents` and
        `parsing` are sibling packages, and `Book.from_structure` already takes
        the same approach for the same reason.
        """
        return cls(id=footnote.id, label=footnote.label, text=footnote.text,
                   references=list(footnote.references), anchor=footnote.anchor)
```

Then add the field `notes: NoteWriter | None = None` to `IngestBook` and write
them inside the unit of work, **after** the fragments — `note_reference` has a
foreign key pointing at them:

```python
            with self.unit_of_work:
                self.books.save(book)
                self.structure_writer.save_structure(structure, fragments)
                saved = self.fragments.save_many(fragments)
                if self.notes is not None:
                    self.notes.save_many(
                        book_id, [Note.from_footnote(f) for f in structure.footnotes])
```

with `from domain.documents.note import Note` at the top of `ingest_book.py`.

- [ ] **Step 5: Wire it**

In `src/presentation/container.py`, pass `notes=notes` to `IngestBook` (the `NoteRepository` instance already exists at line 81).

- [ ] **Step 6: Run the tests**

```bash
python -m pytest tests/test_note_repository.py -v
python -m pytest tests/test_ingest_book_stages.py -v
```
Expected: all passed.

- [ ] **Step 7: Commit**

```bash
git add src/infrastructure/persistence/postgres/repositories/note_repository.py \
        src/domain/documents/note.py src/application/ingestion/ingest_book.py \
        src/presentation/container.py tests/test_note_repository.py
git commit -m "fix: actually persist footnotes, with their call sites as a relation"
```

---

### Task 12: `DivisionRepository` e a terceira cópia do mapa FTS

Duas coisas que a leitura do plano descobriu depois de escrito: `division_repository.tree()` projeta `synthetic` e `confidence`, colunas que a Task 4 removeu, e `search_titles` monta `fts_config_case_sql("b.languages[1]")` — `book.languages` também saiu. `GET /divisions/*` quebra sem esta task.

E o mapa idioma→dicionário FTS está escrito **três** vezes, não duas: além de `chunk_book.py:90-94` e `book_repository.py:121-126`, há `_DICTIONARIES` em `infrastructure/config/settings.py`, servindo `fts_config_for` e `fts_config_case_sql`. Com a tabela `language`, o `CASE` gerado vira um `JOIN` — melhor que gerar SQL, e sem cópia.

**Files:**
- Modify: `src/infrastructure/persistence/postgres/repositories/division_repository.py:30-70`
- Modify: `src/infrastructure/config/settings.py` (remover `_DICTIONARIES`, `fts_config_for`, `fts_config_case_sql`)
- Test: `tests/test_division_repository.py` (existente, atualizar)

**Interfaces:**
- Consumes: Tasks 4, 9.
- Produces: `DivisionRepository.tree()` sem `synthetic`/`confidence`, com `paragraph_count`. `search_titles` junta `book_language` + `language` no lugar do `CASE`.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_division_repository.py`:

```python
def test_the_tree_projection_carries_no_provenance() -> None:
    import inspect

    from infrastructure.persistence.postgres.repositories import division_repository

    source = inspect.getsource(division_repository.DivisionRepository.tree)
    assert "synthetic" not in source
    assert "confidence" not in source
    assert "paragraph_count" in source


def test_no_generated_case_for_the_fts_dictionary() -> None:
    """`language` is a table now; a JOIN beats a CASE built in Python."""
    import inspect

    from infrastructure.persistence.postgres.repositories import division_repository

    source = inspect.getsource(division_repository)
    assert "fts_config_case_sql" not in source
    assert "b.languages[1]" not in source


def test_settings_no_longer_holds_a_dictionary_map() -> None:
    import infrastructure.config.settings as module
    assert not hasattr(module, "_DICTIONARIES")
    assert not hasattr(module, "fts_config_case_sql")
    assert not hasattr(module, "fts_config_for")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_division_repository.py -v`
Expected: FAIL — the three new tests fail; the pre-existing ones may also fail once the schema changed.

- [ ] **Step 3: Rewrite `tree()`**

```python
    def tree(self, book_id: int) -> list[dict]:
        """The whole tree, nested. Depth is free, so recursion is by parent."""
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT path, parent_path, title, label, depth, type, role,
                       voice, fragment_count, paragraph_count, word_count
                  FROM division WHERE book_id = %s ORDER BY "order"
                """,
                (book_id,)).fetchall()

        nodes = {row[0]: {
            "path": row[0], "title": row[2], "label": row[3], "depth": row[4],
            "type": row[5] or "", "role": row[6], "voice": row[7],
            "fragment_count": row[8], "paragraph_count": row[9],
            "word_count": row[10], "children": [],
        } for row in rows}

        roots: list[dict] = []
        for row in rows:
            parent = nodes.get(row[1]) if row[1] else None
            (parent["children"] if parent else roots).append(nodes[row[0]])
        return roots
```

- [ ] **Step 4: Replace the generated CASE with a join**

In `search_titles`, drop `config = fts_config_case_sql("b.languages[1]")` and the
`from infrastructure.config.settings import fts_config_case_sql` import, then
join the language of the book through its first `book_language` row:

```python
        with connect() as connection:
            rows = connection.execute(
                f"""
                WITH main_language AS (
                    SELECT DISTINCT ON (bl.book_id) bl.book_id, l.fts_config
                      FROM book_language bl
                      JOIN language l ON l.code = bl.code
                     ORDER BY bl.book_id, bl.position
                )
                SELECT d.book_id, d.path, d.title, d.label, d.role, b.title
                  FROM division d
                  JOIN book b ON b.id = d.book_id
                  LEFT JOIN main_language m ON m.book_id = d.book_id
                 WHERE d.title_tsv @@ websearch_to_tsquery(
                         coalesce(m.fts_config, 'simple')::regconfig,
                         unaccent(%(query)s)){clause}
                 LIMIT %(limit)s
                """,
                params).fetchall()
```

Keep the existing result shape — read the current `search_titles` body and
preserve whatever columns it already returns; only the `WHERE` clause's
regconfig source changes.

- [ ] **Step 5: Delete the third copy**

In `src/infrastructure/config/settings.py`, delete `_DICTIONARIES`,
`fts_config_for` and `fts_config_case_sql`.

Run: `grep -rn "fts_config_for\|fts_config_case_sql\|_DICTIONARIES" src/ tools/ tests/ --include=*.py`
Expected: no hits. If there are, replace each with a `language` lookup.

- [ ] **Step 6: Run the tests**

```bash
python -m pytest tests/test_division_repository.py -v
python -m pytest tests/test_api_books.py -k division -v
```
Expected: all passed.

- [ ] **Step 7: Commit**

```bash
git add src/infrastructure/persistence/postgres/repositories/division_repository.py \
        src/infrastructure/config/settings.py tests/test_division_repository.py
git commit -m "refactor: the division tree drops provenance, and the FTS map lives only in Postgres"
```

---

### Task 13: Payload do Qdrant sem `confidence`

**Files:**
- Modify: `src/application/vector_store/store_vectors.py:105-118`
- Modify: `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py:100-110`
- Test: `tests/test_store_vectors.py` (asserção nova)

**Interfaces:**
- Consumes: Task 7 (`Fragment` já não tem `confidence`).
- Produces: payload sem a chave `confidence`. Nenhum filtro de retrieval a usava.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_store_vectors.py`:

```python
def test_payload_carries_no_parser_confidence() -> None:
    """Nothing filters on it, and it is parser provenance (spec §5)."""
    import inspect

    from application.vector_store import store_vectors

    source = inspect.getsource(store_vectors)
    assert '"confidence"' not in source
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_store_vectors.py::test_payload_carries_no_parser_confidence -v`
Expected: FAIL — `store_vectors.py:113` still writes `"confidence": fragment.confidence`.

- [ ] **Step 3: Remove it**

Delete the line `"confidence": fragment.confidence,` from the payload dict in `store_vectors.py`, and the matching `"confidence": fragment["confidence"],` from `fragment_vector_repository.py`.

- [ ] **Step 4: Run the tests**

```bash
python -m pytest tests/test_store_vectors.py tests/test_vector_inventory.py -v
```
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add src/application/vector_store/store_vectors.py \
        src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py \
        tests/test_store_vectors.py
git commit -m "refactor: drop parser confidence from the Qdrant payload"
```

---

### Task 14: API — schemas e routers

**Files:**
- Modify: `src/presentation/api/schemas/books.py:23-44`
- Modify: `src/presentation/api/routers/books.py:95-120`
- Modify: `src/presentation/api/routers/discovery.py:70-74`
- Test: `tests/test_api_books.py` (asserções novas)

**Interfaces:**
- Consumes: Tasks 8, 9.
- Produces: `BookDetail` sem `coverage`/`parse_strategy`/`confidence`/`warnings`, com `shelves`/`formats`/`summaries`/`editors`. `DivisionOut` sem `synthetic`/`confidence`. `BookRepository.catalogue_for(book_id) -> dict` novo.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_api_books.py`:

```python
def test_book_detail_no_longer_reports_parser_provenance() -> None:
    from presentation.api.schemas.books import BookDetail
    fields = set(BookDetail.model_fields)
    assert not (fields & {"coverage", "parse_strategy", "confidence", "warnings"})


def test_book_detail_reports_the_catalogue() -> None:
    from presentation.api.schemas.books import BookDetail
    fields = set(BookDetail.model_fields)
    assert {"shelves", "formats", "summaries", "editors"} <= fields


def test_division_out_no_longer_reports_provenance() -> None:
    from presentation.api.schemas.books import DivisionOut
    fields = set(DivisionOut.model_fields)
    assert not (fields & {"synthetic", "confidence"})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_api_books.py -k "provenance or catalogue" -v`
Expected: FAIL — the four provenance fields are still declared.

- [ ] **Step 3: Update the schemas**

In `src/presentation/api/schemas/books.py`:

```python
class BookDetail(BookSummary):
    subtitle: str = ""
    publication_year: int | None = None
    url: str = ""
    editors: list[str] = []
    shelves: list[str] = []
    summaries: list[str] = []
    formats: dict[str, str] = {}


class DivisionOut(BaseModel):
    path: str
    title: str
    label: str = ""
    depth: int
    type: str = ""
    role: str = ""
    voice: str = ""
    fragment_count: int
    word_count: int
    paragraph_count: int = 0
    children: list["DivisionOut"] = []
```

- [ ] **Step 4: Add the catalogue read**

In `BookRepository`:

```python
    def catalogue_for(self, book_id: int) -> dict:
        """Shelves, subjects, languages, summaries, formats and editors of one book."""
        with connect() as connection:
            row = connection.execute(
                """
                SELECT (SELECT coalesce(array_agg(shelf ORDER BY shelf), '{}')
                          FROM book_shelf WHERE book_id = %(id)s),
                       (SELECT coalesce(array_agg(subject ORDER BY subject), '{}')
                          FROM book_subject WHERE book_id = %(id)s),
                       (SELECT coalesce(array_agg(code ORDER BY position), '{}')
                          FROM book_language WHERE book_id = %(id)s),
                       (SELECT coalesce(array_agg(text ORDER BY position), '{}')
                          FROM book_summary WHERE book_id = %(id)s),
                       (SELECT coalesce(jsonb_object_agg(mime, url), '{}'::jsonb)
                          FROM book_format WHERE book_id = %(id)s),
                       (SELECT coalesce(array_agg(a.name ORDER BY a.name), '{}')
                          FROM book_author ba JOIN author a ON a.slug = ba.slug
                         WHERE ba.book_id = %(id)s AND ba.contribution = 'editor')
                """,
                {"id": book_id},
            ).fetchone()
        return {"shelves": list(row[0] or []), "subjects": list(row[1] or []),
                "languages": list(row[2] or []), "summaries": list(row[3] or []),
                "formats": dict(row[4] or {}), "editors": list(row[5] or [])}
```

- [ ] **Step 5: Update the router**

In `src/presentation/api/routers/books.py`, replace the `BookDetail` construction (around line 114):

```python
    catalogue = repository.catalogue_for(book.id)
    return BookDetail(
        id=book.id, title=book.title, subtitle=book.subtitle,
        authors=author_names, languages=catalogue["languages"],
        subjects=catalogue["subjects"], shelves=catalogue["shelves"],
        summaries=catalogue["summaries"], formats=catalogue["formats"],
        editors=catalogue["editors"],
        publication_year=book.publication_year, url=book.gutenberg_url,
        stage=_reported_stage(_stage_of(book.id), dense), dense=dense,
    )
```

Do the same for the `BookSummary` list in `GET /books` (line 99) and in `discovery.py` (line 72), reading `languages`/`subjects` from `catalogue_for`. For the list endpoint, fetch the whole catalogue in one query instead of N — add `catalogue_for_all() -> dict[int, dict]` mirroring the method above with `GROUP BY book_id`.

- [ ] **Step 6: Run the tests**

```bash
python -m pytest tests/test_api_books.py tests/test_api_book_search.py \
                 tests/test_api_discover.py -v
```
Expected: all passed.

- [ ] **Step 7: Commit**

```bash
git add src/presentation/api tests/test_api_books.py \
        src/infrastructure/persistence/postgres/repositories/book_repository.py
git commit -m "feat: the API reports the catalogue and stops reporting parser provenance"
```

---

### Task 15: Reset, reingest e verificação

**Files:** nenhum de código. Este é o portão de §9.2 do spec.

**Interfaces:**
- Consumes: `dados/reingest_ids.txt` da Task 3; todas as tasks anteriores.
- Produces: um acervo em `schema_version 5.0` com os mesmos números de retrieval.

- [ ] **Step 1: Baseline de retrieval, ANTES do reset**

```bash
python tools/evaluate.py --refresh > /tmp/evaluate_before.txt
cat /tmp/evaluate_before.txt
```

Guarde o arquivo. É a única forma de provar que nada mudou.

- [ ] **Step 2: Confirmar que a ordem dos subjects não mudou**

`metadata_for` passou a ordenar os subjects alfabeticamente (Task 9, Step 5). `_structure_from_metadata` já fazia `sorted(...)`, então deveria ser a mesma lista — mas se não for, todo vetor de livro muda.

```bash
python - <<'PY'
import sys; sys.path.insert(0, "src")
from infrastructure.persistence.postgres.repositories.book_repository import BookRepository
r = BookRepository()
for book_id in r.all_ids()[:5]:
    m = r.metadata_for(book_id)
    print(book_id, m.subjects)
PY
```
Expected: cada lista já em ordem alfabética. Se alguma não estiver, pare: `book_embedding_text` receberia uma string diferente e todo vetor de catálogo mudaria.

- [ ] **Step 3: Reset**

```bash
acervo infra reset
acervo infra status
```
Expected: os dois serviços de pé, `schema_version` 5.0.

- [ ] **Step 4: Reingest**

```bash
acervo-api &
while read id; do
  curl -s -X POST "http://127.0.0.1:8000/books/$id/ingest" -H 'Content-Type: application/json' -d '{}'
  echo
done < dados/reingest_ids.txt
```

O worker processa um job por vez. Acompanhe com `curl -s http://127.0.0.1:8000/jobs | python -m json.tool`.

Como `.cache_gutendex/` tem o HTML **e** agora o JSON (Task 1), isto não faz nenhuma chamada de rede.

- [ ] **Step 5: Verificar a integridade densa**

```bash
python -m pytest tests/test_dense_integrity_live.py -v
```
Expected: PASS. Varre **todos** os pontos; amostrar foi o que deixou a corrupção passar duas vezes.

- [ ] **Step 6: Verificar que retrieval não mudou**

```bash
python tools/evaluate.py --refresh > /tmp/evaluate_after.txt
diff /tmp/evaluate_before.txt /tmp/evaluate_after.txt
```
Expected: **diff vazio**. Nada neste plano toca embedding, chunking ou filtro de retrieval. Qualquer diferença é erro, não melhoria — investigue antes de seguir.

- [ ] **Step 7: Suíte completa**

```bash
python -m pytest tests/ -v -x
```
Expected: all passed.

- [ ] **Step 8: Confirmar que os dados novos chegaram**

```bash
docker exec acervo-postgres psql -U acervo -d acervo -c "
SELECT (SELECT count(*) FROM book) books,
       (SELECT count(*) FROM shelf) shelves,
       (SELECT count(*) FROM subject) subjects,
       (SELECT count(*) FROM book_shelf) book_shelves,
       (SELECT count(*) FROM note) notes,
       (SELECT count(*) FROM note_reference) note_refs,
       (SELECT count(*) FROM fragment_mark) marks,
       (SELECT count(*) FROM book_summary) summaries;"
```
Expected: `shelves` e `subjects` não-zero; `notes` não-zero **pela primeira vez** (Task 11).

- [ ] **Step 9: Commit**

```bash
git add dados/reingest_ids.txt
git commit -m "chore: record the reingested book ids for schema 5.0"
```

---

### Task 16: CLAUDE.md

**Files:**
- Modify: `CLAUDE.md` — seções "Persisted data", "The pipeline behind POST /books/{id}/ingest", "A coleção books", "Conventions"

**Interfaces:**
- Consumes: tudo.
- Produces: documentação que descreve o schema que existe.

- [ ] **Step 1: Reescrever "Persisted data"**

Substitua o parágrafo que diz "the nine tables" e `schema_version '4.0'`:

```markdown
## Persisted data

Postgres schema and column names are **English**, and so are the enumerated data
values. `schema_version` is now `'5.0'` and
`infrastructure/persistence/postgres/schema.sql` declares **32 tables**: 20 of
data and 12 of vocabulary.

**As de dado:** `book`, `author`, `book_author`, `book_language`, `book_shelf`,
`book_subject`, `book_format`, `book_summary`, `book_toc_entry`, `shelf`,
`subject`, `division`, `illustration`, `fragment`, `fragment_mark`, `note`,
`note_reference`, `ingestion`, `job`, `schema_version`.

**As de vocabulário** — `division_role`, `division_type`, `voice`,
`fragment_type`, `mark_type`, `contribution`, `shelf_kind`, `job_kind`,
`job_state`, `ingestion_stage`, `ingestion_status`, `language` — são semeadas
por `INSERT` no próprio `schema.sql`, e **toda coluna `TEXT` que carrega um
desses valores as referencia por FK**. O Postgres é a única fonte do
vocabulário: `VocabularyRepository` lê `division_role.editorial` e
`language.fts_config` de lá, no lugar das duas cópias em Python que existiam.
`language` é a única de vocabulário aberto — o Gutendex devolve qualquer código
ISO, então o writer insere sob demanda com `fts_config = 'simple'`.

**O payload cru do Gutendex fica em `book.source_metadata JSONB`.** Campo que
o Gutendex inventar depois já estará gravado, e vira coluna com um `UPDATE`,
sem rede e sem reingest. As coleções que eram array ou JSONB —
`book.subjects`, `book.languages`, `note."references"`, `fragment.marks` — são
tabelas com FK. `fragment.structure` continua JSONB de propósito:
`lines`/`items`/`cells` mudam de forma por tipo de parágrafo e são sempre lidas
inteiras.

**Registro de processo do parser não é persistido.** `Diagnostics`,
`Statistics`, `division.origin`, `division.synthetic`, `confidence` (nas três
tabelas) e `confirmed_by_toc` existem durante o parse e morrem ali. `GET
/books/{id}` não reporta mais `coverage`, `parse_strategy`, `confidence` nem
`warnings`; o portão de `MIN_COVERAGE` continua funcionando porque roda sobre o
parse fresco, nunca sobre o banco.

**There is deliberately no migration.** `acervo infra reset` é o caminho, como
sempre foi.
```

- [ ] **Step 2: Corrigir a menção a `book.subjects` na seção "A coleção `books`"**

A seção diz que `book_embedding_text` usa `subjects`. Continua verdade, mas a origem mudou — acrescente:

```markdown
`subjects` vem de `book_subject`, não mais de um `TEXT[]` em `book`, ordenado
alfabeticamente para que o texto embutido seja estável entre rebuilds. Os
`summaries` que o Gutendex devolve são guardados em `book_summary` e servidos
por `GET /books/{id}`, mas **não entram no vetor** — o contrato de
`/books/search` continua sendo "casa como o livro está catalogado".
```

- [ ] **Step 3: Anotar a transação única na seção do pipeline**

Na descrição do estágio 3 ("write text"), acrescente:

```markdown
Os três writes do estágio 3 — book, estrutura, fragmentos, mais as notas —
correm numa transação só (`PostgresUnitOfWork`, `shared/contracts/unit_of_work.py`).
Antes eram três `connect()` independentes; com `fragment.division_path`
referenciando `division`, um crash no meio deixaria um banco que a próxima
escrita rejeita. As notas são escritas depois dos fragmentos, dentro da mesma
unidade, porque `note_reference` aponta para eles — e **passaram a ser escritas
de fato**: `NoteRepository.save_many` era código morto, então a tabela `note`
estava sempre vazia e a metade "notas citadas" do `Neighborhood` nunca devolveu
nada.
```

- [ ] **Step 4: Verificar**

```bash
grep -n "nine tables\|'4.0'\|schema_version 4" CLAUDE.md
```
Expected: nenhuma linha.

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: describe schema 5.0 in CLAUDE.md"
```

---

## Notas de execução

- **Tasks 1 e 2 valem sozinhas** e não dependem do schema. Se o plano parar por qualquer motivo, essas duas já tornam o reingest offline e param a perda de dado no parser.
- **Task 3 é um portão.** Se um dos dois contadores der diferente de zero, o plano para: é bug de parsing, e afrouxar a FK para acomodá-lo derrotaria o propósito.
- **Tasks 4 a 14 quebram o banco em uso.** Entre a Task 4 e a Task 15 o acervo não responde — o schema mudou e os repositórios ainda estão sendo ajustados. Faça em branch.
- **`RemoveBook` não muda.** Toda tabela nova referencia `book(id) ON DELETE CASCADE`, então `DELETE FROM book` continua limpando tudo. `shelf` e `subject` ficam com linhas órfãs — são um vocabulário de rótulos, e limpá-las seria trabalho sem consumidor.
