# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

**Acervo semântico** (semantic library): fetches public-domain books from the
[Gutendex API](https://gutendex.com/books) + Project Gutenberg, parses them into a
standardized structure, fragments them, and stores them across three databases
(Postgres for text, Qdrant for dense+sparse vectors, Neo4j for structural and
knowledge graphs) behind a single CLI, `acervo`. No LLM is required for ingestion or
search — an entity/relation graph is extracted for free with spaCy+GLiNER+GLiREL; an
LLM-based enrichment pass is available as an explicit opt-in on top of that.

The project went through a **Clean Architecture refactor** (branch
`refactor/clean-architecture`, see `docs/superpowers/plans/2026-07-29-clean-architecture.md`
and `docs/superpowers/specs/2026-07-29-clean-architecture-design.md`). Everything now
lives under `src/`, layered `domain` → `application` → `infrastructure` →
`presentation`, plus a cross-cutting `shared/`. The old flat packages
(`gutendex_pro/`, `research/`, `infra/`, `comum/`, most of `search/`) are gone —
`research`'s ideas live in `application/{parsing,chunking,documents,vector_store,
graph,knowledge,retrieval,ingestion}` + `infrastructure/*`, `infra`'s in
`infrastructure/provisioning`, `comum`'s in `shared/` + `infrastructure/config`.
`search/cli.py` survives only as a thin Portuguese-flag wrapper over
`presentation.cli.commands.search`, for backward compatibility.

**Identifiers, comments, docstrings, and CLI help are now in English** (this is the
opposite of the pre-refactor convention — do not revert). Prose documentation
(`README.md`, `docs/COMO_USAR.md`, `docs/COMANDOS.md`, this file's prose) stays in
**Portuguese**; only identifiers and commands cited inside it are English.

## Layers and the dependency rule

Source under `src/`, one top-level package per layer:

```
domain/          — dataclasses (contracts), pure functions, Protocol ports. stdlib only.
application/     — use cases: orchestrate domain + ports. No bs4/psycopg/qdrant_client/
                   neo4j/torch/requests/openai imports — those are infrastructure's job.
infrastructure/  — concrete adapters: HTTP clients, HTML parsing, Postgres/Qdrant/Neo4j
                   repositories, the embedding model, the LLM client, config, logging.
presentation/    — the `acervo` CLI: argument parsing, formatters, and
                   `presentation/cli/container.py`, the **composition root** — the only
                   place that instantiates concrete adapters and wires use cases together.
shared/          — exceptions, type aliases, text utilities. Importable by every layer,
                   imports nothing from any of them.
```

**Dependency rule, enforced by `tests/test_dependency_rule.py`:** `domain` imports only
stdlib; `application` imports `domain` + `shared` only (never `infrastructure` or
`presentation`); `shared` imports nothing from the other four. `infrastructure`
implements the `Protocol`s declared in each domain module's `ports.py`.
`presentation` is unrestricted — it's where concrete adapters get instantiated (in
`container.py`, and inline in `presentation/cli/commands/parse.py` for the one command
that predates the container).

Each domain sub-package (`domain/parsing`, `domain/chunking`, `domain/documents`,
`domain/embeddings`, `domain/vector_store`, `domain/graph`, `domain/knowledge`,
`domain/llm`, `domain/retrieval`, `domain/ingestion`) owns its own `ports.py` — read
that file first when wiring a new adapter or use case for that concept.

## Commands

```bash
pip install -r requirements.txt
pip install -e .                                    # console script `acervo`
python -m spacy download pt_core_news_sm en_core_web_sm   # required, see below

acervo infra {start|stop|status|reset}               # the three databases' lifecycle
acervo discover "<term>"                              # search Gutendex
acervo ingest <id> [<id> ...] [--force]               # parse -> fragment -> write everywhere
acervo list                                           # per-book status across the 3 stores
acervo enrich <id> [<id> ...]                         # optional LLM pass (costs tokens)
acervo consolidate <id> [<id> ...]                    # recompute the knowledge graph, free
acervo remove <id> [<id> ...]                         # delete a book everywhere
acervo search "<question>" [--json] [--explain]       # read-only; the one thing users want
acervo parse <id> --tree                              # parse only, print/save the structure
```

Full flag reference: `docs/COMANDOS.md`. Walkthrough with example output:
`docs/COMO_USAR.md`.

**Snapshot regression harness** (offline; no API/network — parses cached HTMLs):

```bash
python tools/snapshot.py            # compare against tests/snapshots/v5/ (exit !=0 on diff)
python tools/snapshot.py --update   # (re)write baselines after an intended change
```

The 8 cached books cover the 5 observed HTML families (see
`docs/modelo_estruturado_v5.md`). Only the V5 contract exists now (V4 was
discontinued during the refactor — see Task 2 of the clean-architecture plan). Run it
before/after any parsing heuristic change; only `--update` when the diff is expected.

## Parsing (`domain/parsing` + `infrastructure/parsing`)

`GutenbergParser` (`infrastructure/parsing/gutenberg_parser.py`) implements
`domain.parsing.ports.DocumentParser` and is the sole HTML→`BookStructure` pipeline
(ported from the pre-refactor `gutendex_pro/`, behavior preserved). It always returns
a `BookStructure`: a single recursive `Division` tree (free depth), never fails.

1. `extract_header_metadata` — bibliographic fields from `#pg-machine-header` (new
   HTML) or a `<pre>` header (legacy).
2. Strip boilerplate: CSS selectors, then the `*** START/END OF … PROJECT GUTENBERG
   ***` markers.
3. `extract_toc` — capture the book's own published table of contents, then remove
   it from the tree.
4. **Strategy cascade — first that works wins, always returns something:** `toc` →
   `headings` → `containers` (`div.chapter` etc., synthesizes headings) → `pseudo`
   (bold/centered paragraphs promoted) → `separators` (`<hr>`) → `document` (whole
   book = one division, never fails). The TOC guides segmentation only when raw
   headings are untrustworthy (sparse or inverted); when headings are coherent, they
   win and the TOC only confirms/corrects titles via anchor matching. Every
   inference is appended to `diagnostics.warnings`.
5. `normalise` — collapse the internal node tree into `Division`s with
   `role`/`type`/`origin`/**per-node `confidence`**.
6. `collect_footnotes`, `compute_statistics`, `compute_confidence`.

### Key semantic distinctions (unchanged from the pre-refactor design)

- **Depth is positional, never keyword-driven.** A node's nesting comes only from its
  rank in the tag/index tree. Detected `label`/`detected_number` are informational
  only and never move a node.
- **`role`** (`content`, `preface`, `introduction`, `appendix`, `notes`, `glossary`,
  `title_page`, …) is the semantic role, decided by heading text + position.
- **`synthetic`** marks headings the parser invented (no real title in the source).
- **`confirmed_by_toc`** marks nodes whose title was verified against the book's own
  table of contents by matching anchors.
- **`Fragment.marks[]`** (`type` = `note`|`page`|`sidenote`) — events that plain text
  would silently drop: footnote calls, printed page numbers (Stephanus/folio →
  canonical citation), sidenotes.
- **`diagnostics.text_coverage`** = captured words / body words, after boilerplate +
  TOC removal. Below ~0.9 the parser warns; below `MIN_COVERAGE` (default 0.90)
  `acervo ingest` refuses the book unless `--force` is passed.

## The pipeline behind `acervo ingest` (six stages)

`IngestBook` (`application/ingestion/ingest_book.py`), assembled by
`presentation/cli/container.py`:

1. **fetch + parse** — `FetchBook` (`application/documents`) calls the parser above;
   gate on `text_coverage`.
2. **fragment** — `ChunkBook` (`application/chunking`) groups paragraphs into
   `Fragment`s (250–450 words, hard ceiling 700, never crosses a division, verse
   blocks never split, short groups merge forward).
3. **write text** — `BookRepository`/`FragmentRepository`/`NoteRepository`
   (`infrastructure/persistence/postgres/repositories`) — text is the source of truth.
4. **vectorise + write** — `StoreVectors` (`application/vector_store`) slices each
   indexable fragment into overlapping retrieval windows
   (`application/chunking/slice_windows.py`), encodes dense+sparse with BGE-M3
   (`infrastructure/embeddings/bge_m3.py`), writes to Qdrant
   (`FragmentVectorRepository`, batched — a single unbatched upsert can exceed
   Qdrant's request-size limit on a long book).
5. **write structural graph** — `StoreGraph` (`application/graph`) writes Layer 1 to
   Neo4j: `Book`/`Division`/`Fragment` nodes and their edges, deterministic, no LLM.
6. **extract knowledge** — `ExtractEntities` (`application/knowledge`) writes Layer 2:
   spaCy segments sentences, GLiNER finds entities, GLiREL finds relations between
   them, each vote becomes an `Assertion` row; `Consolidate` folds assertions into
   `Entity`/`MENTIONS`/`RELATES` via noisy-OR aggregated first within each
   `(provider, model)` then across distinct models. Mandatory — no LLM, no cost, and
   `acervo ingest` fails the whole book if every fragment fails this stage (a spaCy
   model that didn't load must not silently look like "ingested with 0 entities").

**Progresso no terminal:** `IngestBook` é o dono do ciclo de vida das 6 etapas;
`StoreVectors` e `ExtractEntities` recebem o mesmo reporter e só chamam
`set_total`/`advance` por fragmento, sem nunca abrir etapa. Ver a seção
"Progresso" abaixo para a regra geral.

`acervo enrich` (`application/knowledge/enrich.py`) is the same `Assertion` shape,
same `Consolidate`, but an LLM votes instead of GLiNER/GLiREL — an optional pass on
top of an already-ingested book. Not resumable: reprocesses the whole book every call.

**Entity type labels and relation verbs stay in Portuguese as DATA**
(`domain/knowledge/entity.ENTITY_TYPES`, `domain/knowledge/assertion.RELATION_VERBS`)
— they're prompted to GLiNER/GLiREL as zero-shot labels, and translating them could
change what gets extracted (the multilingual model matches by label semantics). This
is a deliberate, documented exception to the "identifiers in English" rule; revisit
only with a measured before/after extraction comparison.

## `acervo search` (read-only)

`SearchAcervo` (`application/retrieval/search_acervo.py`) fans out three strategies
in parallel — `DenseStrategy`, `SparseStrategy` (Qdrant), `GraphStrategy` (Neo4j
entity match, deterministic n-gram matching first, dense-vector fallback) — with
graceful degradation (a strategy that times out or errors returns empty, not a
crash), fuses with RRF (`domain/retrieval/rrf.py`, pure function, weights/k passed
in, no config coupling), hydrates from Postgres
(`PassageHydrationRepository`), and expands the top-3 with neighbours + cited notes
(`Neighborhood`). The only write permission anywhere in `search` is logging an
unanswered question to `dados/unanswered_questions.txt`
(`infrastructure/logging/unanswered_log.py`) — never to the acervo itself.

## Persisted data: still partly Portuguese

Postgres/Neo4j/Qdrant schema and column/label names are now **English**
(`schema_version = '2.0'`; see `infrastructure/persistence/postgres/schema.sql` and
`infrastructure/persistence/neo4j/constraints.cypher`). A few **data values** —
not identifiers — remain Portuguese by design, matching the ENTITY_TYPES/
RELATION_VERBS exception above: `book_author.contribution` isn't (`author`/
`translator` are English), but GLiNER/GLiREL-facing labels and the raw `content`
JSONB blobs on `assertion` rows (built directly from model output, keyed `nome`/
`tipo`/`origem_caminho`/`confianca`) are Portuguese. Don't "fix" these without
checking `domain/knowledge/entity.py` and `assertion.py` first.

## Progresso (`shared/contracts/progress.py`)

Porta transversal `ProgressReporter` — `plan`/`begin_stage`/`set_total`/
`advance`/`detail`/`end_stage`/`note`/`paused`. Fica em `shared` porque quem
reporta vai de `application` (ingestão, enriquecimento, consolidação) a
`infrastructure` (`provisioning/lifecycle`, repositórios Qdrant/Neo4j, o
carregamento do BGE-M3).

- `plan(labels)` anuncia todas as etapas antes da primeira abrir, para o painel
  mostrar o que ainda vem. Quem não sabe as etapas de antemão simplesmente não
  chama.
- `detail(text)` é o que a etapa aberta está fazendo **agora** (qual fragmento,
  qual lote). Transiente: cada chamada substitui a anterior e fechar a etapa
  limpa. Use `note` para o que precisa continuar na tela.
- `paused()` para de desenhar enquanto quem chamou é dono do terminal — um
  `input()`, ou um bloco de resultado indo para o stdout. Sem isso o redesenho
  no stderr embaralha a saída.

**Regra de propriedade da etapa:** quem conhece o *nome e a numeração* da etapa
chama `begin_stage`/`end_stage`; o que roda dentro dela só reporta a própria
contagem (`set_total`/`advance`). Por isso `IngestBook` abre as 6 etapas e
`StoreVectors`/`ExtractEntities`/`Enrich` nunca abrem nenhuma — são chamados
por comandos diferentes e não sabem que número são. `lifecycle._wait_ready` é a
exceção legítima: ele é dono da própria etapa **e** já sabe o total, então passa
`begin_stage(total=3)`.

`Consolidate` recebe reporter **só** na instância que o comando
`acervo consolidate` usa. As instâncias aninhadas dentro de `ExtractEntities` e
`Enrich` ficam em `NullProgress`: elas rodam dentro de uma etapa que não é
delas, e um `set_total` ali zeraria a barra de quem chamou.

O default em todo lugar é `NullProgress`, então testes e scripts não passam
nada. Só a CLI injeta `presentation/progress/rich_reporter.RichProgress`, que
desenha um **painel persistente**: todas as etapas planejadas, marcadas
concluída/atual/pendente, a atual com barra, linha de detalhe e tempo
decorrido. A região `Live` fica ligada da primeira etapa até o reporter
fechar — por isso `paused()` existe. Fora de terminal (saída redirecionada, CI)
o renderer imprime linhas simples e **descarta os `detail`**: uma linha por
fragmento viraria centenas de linhas de ruído no log. `rich` só pode ser
importado em `presentation`, verificado por
`tests/test_dependency_rule.py::test_rendering_stays_in_presentation`.

**Barras de terceiros:** o FlagEmbedding desenha `pre tokenize` e
`Inference Embeddings` por cima do painel sempre que um fragmento tem 8+
janelas. O `disable=` é hardcoded lá dentro (`TQDM_DISABLE` não vence um
`disable=` explícito), então `bge_m3._silence_flagembedding_bars()` troca os
símbolos `tqdm`/`trange` do módulo `encoder_only.m3` no load do modelo. Se o
FlagEmbedding mudar de módulo, essa função vira no-op silencioso e as barras
voltam.

## Conventions

- English identifiers, docstrings, comments, and CLI help throughout the codebase.
  Portuguese prose in docs, with English identifiers/commands cited inside it.
- Respect the layer a module lives in — check that sub-package's `ports.py` before
  writing infrastructure code, and never import outward (`domain`/`application` never
  import `infrastructure`/`presentation`; `application` never imports
  `infrastructure`/`presentation` either). `tests/test_dependency_rule.py` enforces
  this and also bans third-party imports (`bs4`, `psycopg`, `qdrant_client`, `neo4j`,
  `FlagEmbedding`, `torch`, `requests`, `openai`, `dotenv`, `spacy`, `gliner`,
  `glirel`) inside `domain/`.
- `presentation/cli/container.py` is the single composition root — new use cases get
  wired there, not scattered `if __name__ == "__main__"` instantiation.
- New dependencies go in `requirements.txt`; `domain/` itself stays stdlib-only even
  as the rest of the tree isn't dependency-light anymore.
- Fixed service versions: `postgres:16`, `qdrant/qdrant:v1.12.4`, `neo4j:5.26` (see
  `docker-compose.yml`). Note: those three services are bind-mounted to
  `dados/{postgres,qdrant,neo4j}/`, not named Docker volumes — `docker compose down
  -v` does **not** clear that data; `infrastructure/provisioning/lifecycle.wipe()`
  removes the directories explicitly for this reason.
