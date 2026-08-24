# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

**Acervo semântico** (semantic library): fetches public-domain books from the
[Gutendex API](https://gutendex.com/books) + Project Gutenberg, parses them into a
standardized structure, fragments them, and stores them across two databases
(Postgres for text — the source of truth — and Qdrant for dense+sparse vectors)
behind a single CLI, `acervo`. **No LLM is involved anywhere**: neither ingestion
nor search calls a generative model. The only models are the BGE-M3 embedder and,
behind the opt-in `acervo search --rerank`, the `bge-reranker-v2-m3` cross-encoder
— both local scorers, neither of them generates text.

The project also went through a **Clean Architecture refactor** (see
`docs/superpowers/plans/2026-07-29-clean-architecture.md`
and `docs/superpowers/specs/2026-07-29-clean-architecture-design.md`). Everything now
lives under `src/`, layered `domain` → `application` → `infrastructure` →
`presentation`, plus a cross-cutting `shared/`. The old flat packages
(`gutendex_pro/`, `research/`, `infra/`, `comum/`, `search/`) are gone —
`research`'s ideas live in `application/{parsing,chunking,documents,vector_store,
retrieval,ingestion}` + `infrastructure/*`, `infra`'s in
`infrastructure/provisioning`, `comum`'s in `shared/` + `infrastructure/config`.

**Identifiers, comments, docstrings, and CLI help are now in English** (this is the
opposite of the pre-refactor convention — do not revert). Prose documentation
(`README.md`, `docs/COMO_USAR.md`, `docs/COMANDOS.md`, this file's prose) stays in
**Portuguese**; only identifiers and commands cited inside it are English.

## Layers and the dependency rule

Source under `src/`, one top-level package per layer:

```
domain/          — dataclasses (contracts), pure functions, Protocol ports. stdlib only.
application/     — use cases: orchestrate domain + ports. No bs4/psycopg/qdrant_client/
                   torch/requests imports — those are infrastructure's job.
infrastructure/  — concrete adapters: HTTP clients, HTML parsing, Postgres/Qdrant
                   repositories, the embedding model, config, logging.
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
`domain/embeddings`, `domain/vector_store`, `domain/retrieval`, `domain/ingestion`)
owns its own `ports.py` — read that file first when wiring a new adapter or use case
for that concept.

## Commands

```bash
pip install -r requirements.txt
pip install -e .                                    # console script `acervo`

acervo infra {start|stop|status|reset}               # the two databases' lifecycle
acervo discover "<term>"                              # search Gutendex
acervo ingest <id> [<id> ...] [--reingest]           # parse -> fragment -> write everywhere
acervo list                                           # per-book status across the 2 stores
acervo remove <id> [<id> ...]                         # delete a book everywhere
acervo reindex [<id> ...]                             # rebuild vectors from Postgres, no network
acervo search "<question>" [--json] [--explain] [--rerank]   # read-only
acervo parse <id> --tree                              # parse only, print/save the structure
```

Full flag reference: `docs/COMANDOS.md`. Walkthrough with example output:
`docs/COMO_USAR.md`.

**Retrieval evaluation harness** (needs the acervo up with the books the gold set
names — currently 11, 1656, 2680, 22622 and 55752):

```bash
python tools/evaluate.py             # ablation over strategy combinations
python tools/evaluate.py --rerank    # also the cross-encoder configurations
python tools/evaluate.py --refresh   # re-query the stores instead of the cache
```

Gabarito: `tests/gold/books/<id>.json`, **um arquivo por livro**, carregado por
`tools/gold.py` — o único módulo que sabe ler a pasta. Hoje 109 perguntas sobre
6 livros (11, 1656, 2680, 22622, 55752, 34901), tagueadas `phrase`, `phrase_stopword`,
`rare_term`, `spelling_drift`, `thematic_native` e `thematic_cross`. As duas
últimas são sobre a *relação* entre o idioma da pergunta e o do livro-alvo,
não sobre qual idioma é — com livros em dois idiomas é essa relação que
prediz o comportamento da busca. `spelling_drift` pergunta na ortografia de
hoje contra livros impressos na década de 1890, onde não existe
correspondência literal para cair de volta. As expectativas são `contains`
(uma string literal verificada, copiada do corpus, nunca digitada),
`division` (um capítulo, então re-fragmentar não invalida) ou `paths`.

`python tools/generate_gold.py <id>` gera as perguntas dos três kinds
puramente literais (`phrase`, `phrase_stopword`, `rare_term`) a partir do texto
que o Postgres já guarda, e as anexa ao arquivo do livro com
`"source": "generated"`. Todo candidato passa por
`verify_gold.books_containing(c) == {id}` antes de ser escrito, então o
verificador não consegue reprovar o que a geração produz — nem por âncora
inexistente, nem por âncora ambígua. Os outros três kinds continuam à mão:
`spelling_drift` exige conhecer duas ortografias, e os dois `thematic` exigem
ter lido o livro. Ver
`docs/superpowers/specs/2026-08-24-gabarito-gerado-design.md`.

A cobertura é **derivada dos arquivos que existem**, não declarada: um livro
ingerido sem arquivo aparece no relatório como `no gold coverage`, e um arquivo
sem livro ingerido é erro no `verify_gold.py`. O acervo corre na frente do
gabarito por construção — em 2026-08-19 são 20 livros ingeridos e 5 cobertos.

O relatório termina com três seções recortadas por livro: `BY BOOK`,
`BY BOOK x KIND` e `ABLATION BY BOOK`. As duas primeiras medem a configuração
que embarca, lida de `settings().strategies`. `--book <id>` restringe as três.
Por livro o n é pequeno (~15 perguntas, ±12pp): serve para achar um livro
quebrado, não para ajuste fino.

Each strategy is queried **once** per question and cached in `.cache_evaluation/`;
every configuration then replays those rankings through the real `SearchAcervo`,
so the ablation measures the production path rather than a copy of it. The cache
carries a fingerprint of the corpus it saw (indexable fragments per book) and
invalidates itself when a book is ingested, removed or re-chunked — but it cannot
see a change to the *retrieval code*, so `--refresh` after touching a strategy.
The report ends with a **degradation** table: hits that a smaller configuration
had and a larger one lost. Any change to retrieval should leave that table no
worse.

**Window-size harness** — what the embedding actually sees:

```bash
python tools/experiment_windows.py                            # the default sweep
python tools/experiment_windows.py --only "w150/o1,w250/o1"   # a subset
```

Indexes the corpus once per candidate slicing policy into its **own throwaway
Qdrant collection** (so production's is never touched) and runs the gold set
against each through the real `SearchAcervo`. `DenseStrategy`/`SparseStrategy`
take an optional `collection` for exactly this. Measured 2026-07-31: window size
is **not a lever** — everything from 80 to 250 words sits inside the sampling
noise of an 85-question set (±4.3pp), while 400 words and no-windowing lose ~2pp
top-1 and 0.02 MRR. See `docs/medicoes/2026-07-31-janelas-e-variaveis.txt`.

> `tools/avaliar_busca.py` is **broken and superseded** — it queries the
> pre-refactor Portuguese schema (`FROM fragmento WHERE indexavel`) and prints a
> table of zeros rather than failing. Use the two harnesses above.

**Snapshot regression harness** (offline; no API/network — parses cached HTMLs):

```bash
python tools/snapshot.py            # compare against tests/snapshots/ (exit !=0 on diff)
python tools/snapshot.py --update   # (re)write baselines after an intended change
```

The 9 cached books cover the 5 observed HTML families (see
`docs/modelo_estruturado.md`). There is a single output contract. Run it
before/after any parsing heuristic change; only `--update` when the diff is expected.

## Parsing (`domain/parsing` + `infrastructure/parsing`)

`GutenbergParser` (`infrastructure/parsing/gutenberg_parser.py`) implements
`domain.parsing.ports.DocumentParser` and is the sole HTML→`BookStructure` pipeline.
It always returns a `BookStructure`: a single recursive `Division` tree (free depth),
never fails.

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
6. `collect_footnotes`, `compute_statistics`.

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
  `acervo ingest` refuses the book unless `--reingest` is passed.

## The pipeline behind `acervo ingest` (four stages)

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
The stage labels the CLI prints are `1/4 fetch and parse`, `2/4 fragment`,
`3/4 text to Postgres`, `4/4 vectors to Qdrant` — the numbering lives in
`_STAGE_LABELS` in `ingest_book.py` and nowhere else.

`IngestBook` reads `ingestion` before doing anything: a book recorded as
`completed` under the same `chunker_version` and `embedding_model` is skipped
without touching the network, and a change to either version wipes the book
and reingests it. Stage 4 resumes per fragment — `StoreVectors` asks Qdrant
which windows exist (`VectorInventory`) and encodes only what is missing.
`upsert_fragments` no longer deletes the book first; whoever calls it decides
what to remove.

### Vetor denso zerado: a falha que não levanta exceção

Duas vezes o índice denso morreu em silêncio (2026-08-03, 9,8% dos pontos;
2026-08-24, 100% deles). Um vetor de 1024 zeros mantém o ponto, o payload e
todas as contagens; cosseno contra zero é score baixo, nunca erro. A busca
responde a passagem errada com confiança e `acervo list` diz `completed`.

Três defesas, todas de 2026-08-24:

- **Escrita:** `StoreVectors._reject_zero_vectors` recusa a etapa 4 assim que o
  embedder devolve norma zero, nomeando fragmento e janela
  (`shared.exceptions.ZeroDenseVector`). Custa uma passada sobre o que o modelo
  acabou de produzir.
- **Leitura:** `FragmentVectorRepository.zero_dense(book_id=None, limit=None)`
  devolve `(zerados, inspecionados)`. `acervo list` amostra 64 pontos por livro
  e mostra a coluna `dense` (`ok` / `3/64` / `DEAD`), marcando o stage como
  `corrupt`; `acervo infra status` amostra 256 na coleção inteira.
- **Teste:** `tests/test_dense_integrity_live.py` varre **todos** os pontos e
  falha se algum for zero — amostrar foi o que deixou a corrupção passar duas
  vezes.

O conserto, quando acontecer de novo: dropar `fragments`, recriar por
`create_collections()`, `acervo reindex`. Nunca `acervo infra reset`, que leva o
Postgres junto.

### `acervo reindex` — reconstruir vetores sem rede

`ReindexBook` (`application/vector_store/reindex_book.py`) lê os fragmentos por
`FragmentReader.for_book` e chama `StoreVectors`. O texto já é a fonte da
verdade, então um rebuild não toca em Gutendex, no parser nem no portão de
coverage. O `StoreVectors` que o container monta para ele vai **sem inventory**
de propósito: com um, ele reusaria exatamente as janelas de que o rebuild
desconfia. Sem um, apaga o livro antes de reescrever.

**Progresso no terminal:** `IngestBook` é o dono do ciclo de vida das 4 etapas;
`StoreVectors` recebe o mesmo reporter e só chama `set_total`/`advance` por
fragmento, sem nunca abrir etapa. Ver a seção "Progresso" abaixo para a regra
geral.

## `acervo search` (read-only)

`SearchAcervo` (`application/retrieval/search_acervo.py`) fans out the configured
strategies in parallel — `DenseStrategy` and `SparseStrategy` over Qdrant,
`LexicalStrategy` over Postgres (literal `ILIKE` + `websearch_to_tsquery`) — with
graceful degradation
(a strategy that times out or errors returns empty, not a crash), fuses with RRF
(`domain/retrieval/rrf.py`, pure function, weights/k passed in, no config coupling),
hydrates from Postgres (`PassageHydrationRepository`), optionally reranks
(below), and expands the top-3 with neighbours + cited notes (`Neighborhood`). The
progress label is built from the wired strategy names, so it cannot drift from the
configuration. The only write permission anywhere in `search` is logging an unanswered
question to `dados/unanswered_questions.txt`
(`infrastructure/logging/unanswered_log.py`) — never to the acervo itself.

**The strategy set is configuration, not a constant.** `STRATEGIES`
(`settings.strategies`, default `dense,lexical`) is resolved by
`presentation/cli/strategies.py`, the one place that maps a name to an adapter.
`sparse` is **out of the default**, and the bilingual corpus made the case
stronger rather than weaker: adding it to `dense,lexical` costs four cross-lingual
hits, two of which fall out of the returned eight entirely. A Portuguese question
now matches Portuguese *vocabulary* with high confidence — in whichever book
happens to be Portuguese, which for a question about *Alice* is the wrong book.
`presentation/cli/container.py` is the only composition root — `search.py` calls
`container.build()` instead of assembling its own.

**Two noise floors, and one of them no longer fires.** RRF reads positions, never
scores, so a ranking of near-zero scores votes as loudly as a good one.
`SparseStrategy` drops its whole list below `sparse_min_top_score`, and
`SearchAcervo` keeps the fused order when every rerank score falls below
`rerank_min_top_score` (both 0.05, env-tunable). The sparse floor was calibrated
against a monolingual acervo, where a cross-lingual ranking scored 0.011–0.177 and
was therefore detectable as *weak*. With Portuguese books ingested the same
rankings score 0.097–0.868: the failure mode changed from a weak signal to a
confident wrong-book one, and no score threshold separates those — `all` and
`all (no floor)` now measure identically. The floor stays as a guard against empty
and genuinely noisy rankings; it is no longer the defence against cross-lingual
drift. See `docs/medicoes/2026-07-31-ablacao-4-livros.txt` §3.

**Rerank (`--rerank`, opt-in).** `BgeReranker`
(`infrastructure/embeddings/bge_reranker.py`) scores `rerank_candidates` (16)
hydrated passages **before** the cut to `top`, so it can promote what fusion
buried. It drives `transformers` directly rather than FlagEmbedding's
`FlagReranker`, which calls `tokenizer.prepare_for_model` — removed in
transformers 5.x. It stays opt-in because it **ties on top-1** (81% either way)
at ~3x the latency — a reader who only looks at the first result gains nothing.
It is not, however, harmful: on top of the *current* default it improves top-3
(89% → 92%), recall@8 (93% → 95%) and MRR (0.854 → 0.864), and it is the only
configuration that recovers old-orthography questions (1/5 → 3/5). The earlier
verdict that it "makes results worse" was measured on top of `dense+sparse+lexical`
and did not survive being re-measured on top of what actually ships.

## Persisted data

Postgres schema and column names are **English**, and so are the enumerated data
values (`book_author.contribution` is `author`/`translator`) — `schema_version` is
now `'3.0'`, and the eight tables in
`infrastructure/persistence/postgres/schema.sql` are `book`, `author`,
`book_author`, `division`, `fragment`, `note`, `ingestion` and `schema_version`.
The `assertion`, `enrichment` and `enrichment_batch` tables went away with the
graph, along with the Portuguese-keyed JSONB blobs they held. The only Portuguese
left in the stores is the book text itself, when the book is in Portuguese.

**There is deliberately no migration.** A database provisioned before the removal
keeps those three tables sitting there, orphaned and unread; nothing writes to them
and nothing breaks. `acervo infra reset` is the way to get a clean schema.

## Progresso (`shared/contracts/progress.py`)

Porta transversal `ProgressReporter` — `plan`/`begin_stage`/`set_total`/
`advance`/`detail`/`end_stage`/`note`/`paused`. Fica em `shared` porque quem
reporta vai de `application` (ingestão, vetorização) a
`infrastructure` (`provisioning/lifecycle`, repositórios Qdrant, o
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
contagem (`set_total`/`advance`). Por isso `IngestBook` abre as 4 etapas e
`StoreVectors` nunca abre nenhuma — é chamado por comandos diferentes e não sabe
que número é. `lifecycle._wait_ready` é a exceção legítima: ele é dono da própria
etapa **e** já sabe o total (um por serviço), então passa
`begin_stage(total=len(pending))`.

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
  this and also bans third-party imports (`bs4`, `psycopg`, `qdrant_client`,
  `FlagEmbedding`, `torch`, `requests`, `openai`, `dotenv`, `spacy`, `gliner`,
  `glirel`, `rich`) inside `domain/`. `tests/test_stores.py` guards the same line for
  the whole of `src/`.
- `presentation/cli/container.py` is the single composition root — new use cases get
  wired there, not scattered `if __name__ == "__main__"` instantiation.
- New dependencies go in `requirements.txt`; `domain/` itself stays stdlib-only even
  as the rest of the tree isn't dependency-light anymore.
- Fixed service versions: `postgres:18.6` and `qdrant/qdrant:v1.19.0` (see
  `docker-compose.yml`). Note: both services are bind-mounted to
  `dados/{postgres,qdrant}/`, not named Docker volumes — `docker compose down
  -v` does **not** clear that data; `infrastructure/provisioning/lifecycle.wipe()`
  removes the directories explicitly for this reason.
- **`qdrant-client` is pinned to the server's minor** (`>=1.19,<1.20`) in
  `requirements.txt` **and in `pyproject.toml`**. Not a style preference: a client
  several minors ahead of the server writes dense vectors that arrive as 1024
  zeros, in whole `_UPSERT_BATCH` chunks, silently. It happened on 2026-08-03 with
  1.18.0 against 1.12.4, and again on 2026-08-24 with 1.19.0 against the same
  server — the second time because the pin lived only in `requirements.txt` while
  `pip install -e .` resolves `pyproject.toml`. Both files, always.
- `postgres:18` moved the image's default `PGDATA` to `/var/lib/postgresql/18/docker`
  and the declared volume up to `/var/lib/postgresql`. `docker-compose.yml` sets
  `PGDATA` back to `/var/lib/postgresql/data` explicitly so the bind mount keeps
  holding the cluster. A major-version bump cannot read the previous `PGDATA`:
  it needs `pg_dump`/`pg_restore`, never a straight image swap.
