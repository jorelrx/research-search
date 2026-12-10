# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

**Acervo semântico** (semantic library): fetches public-domain books from the
[Gutendex API](https://gutendex.com/books) + Project Gutenberg, parses them into a
standardized structure, fragments them, and stores them across three databases
(Postgres for text — the source of truth —, Qdrant for dense+sparse vectors, and
Neo4j for a derived, disposable graph of echoes between books)
behind an HTTP API, `acervo-api`, plus a small CLI, `acervo`, that is left with
only the databases' own lifecycle — everything that touches the acervo
itself (search, catalogue, ingestion, removal, reindexing) moved to HTTP.
**No LLM during search, and nothing an LLM produced is stored unless a literal
quote from the fragment was verified by code** (see
`docs/superpowers/specs/2026-11-20-mente-de-conhecimento-design.md`). Search
never calls a generative model. The one generative model in the repository
is a *consumer* of the API, not part of it — `tools/agent/` drives
`acervo-api` over HTTP with a local model served by LM Studio (see
`docs/superpowers/specs/2026-09-01-agente-autonomo-acervo-design.md`); it
imports nothing from `src/`.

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
presentation/    — the `acervo-api` HTTP API (routers, schemas, the job worker) and
                   the `acervo` CLI (`infra` only). `presentation/container.py` is
                   the **composition root** — the only place that instantiates
                   concrete adapters and wires use cases together, built once in
                   the API's lifespan and read off `app.state` by every router
                   (`presentation/api/deps.py`).
shared/          — exceptions, type aliases, text utilities. Importable by every layer,
                   imports nothing from any of them.
```

**Dependency rule, enforced by `tests/test_dependency_rule.py`:** `domain` imports only
stdlib; `application` imports `domain` + `shared` only (never `infrastructure` or
`presentation`); `shared` imports nothing from the other four. `infrastructure`
implements the `Protocol`s declared in each domain module's `ports.py`.
`presentation` is unrestricted — it's where concrete adapters get instantiated (in
`container.py`, and inline in a few routers — `books.py`, `fragments.py`,
`discovery.py` — that reach straight for a repository the container has no field
for, rather than growing the container for a single caller).

Each domain sub-package (`domain/parsing`, `domain/chunking`, `domain/documents`,
`domain/embeddings`, `domain/vector_store`, `domain/retrieval`, `domain/ingestion`)
owns its own `ports.py` — read that file first when wiring a new adapter or use case
for that concept.

## Comandos

Duas frentes. A CLI cuida das máquinas; a API cuida do acervo.

```bash
pip install -r requirements.txt
pip install -e .                                    # console scripts `acervo` e `acervo-api`

acervo infra {start|stop|status|reset}               # ciclo de vida dos três bancos
acervo-api                                            # serve em 127.0.0.1:API_PORT (8001 no desenvolvimento), sem auth
```

Referência completa dos endpoints: `docs/COMANDOS.md`. Walkthrough com exemplos
de `curl`: `docs/COMO_USAR.md`.

**Retrieval evaluation harness** (needs the acervo up with the books the gold set
names — currently 11, 1656, 2680, 22622 and 55752):

```bash
python tools/evaluate.py             # ablation over strategy combinations
python tools/evaluate.py --rerank    # also the cross-encoder configurations
python tools/evaluate.py --refresh   # re-query the stores instead of the cache
python tools/evaluate.py --config active   # under a stored search_config (or --config 3)
```

**O que o harness mede.** Sem flag, `tools/evaluate.py` mede as **settings do
processo** (`settings()`: pesos, `rrf_k`, piso do esparso, `STRATEGIES`), e a
saída é a mesma de antes da Fase 3 do crescimento (E-m). `--config
active|<versão>` lê uma linha de `search_config` (ausente: erro de argumento,
saída 2), imprime `config: version <v> (<origin>)` antes de `corpus:` e troca os
pesos, o `rrf_k` e o piso do esparso dela nos `ReplayDefaults` que o replay usa
(os pesos de uma configuração da ablação, como `all sparse w=.5`, continuam por
cima); a lista de estratégias dela vira a configuração de produção das seções
por livro. `rerank_candidates` continua o das settings. A lógica — comparação,
captura, replay pelo `SearchAcervo` real, métricas, degradação, geração do
gabarito — mora em `application/evaluation` (portas em `domain/evaluation`);
`tools/evaluate.py`, `tools/generate_gold.py` e `tools/verify_gold.py` são
fachadas finas, com a saída fixada byte a byte por
`tests/test_evaluation_facades.py` (referências em `tests/fixtures/facades/`,
`UPDATE_GOLDEN=1` reescreve). O ajuste da busca (`TuneSearch`) usa o mesmo
replay.

Gabarito: `tests/gold/books/<id>.json`, **um arquivo por livro**, carregado por
`tools/gold.py` — o único módulo que sabe ler a pasta. **Duas pastas:** sem
diretório explícito, `tools/gold.py` lê `tests/gold/books` (à mão, no git) **e**
`settings().growth_gold_dir` (`GROWTH_GOLD_DIR`, padrão
`dados/gold/<ACERVO_VERSION>/books`, fora do git, por versão) quando existe — o
gabarito literal que o `growth_followup` gera para cada livro de crescimento
(ver "O crescimento"). Um livro com arquivo nas duas é `GoldError` nomeando as
duas; com diretório explícito (os testes, `verify_gold.py --books <dir>`), só
ele. `tools/test_instance.py down` apaga `dados/gold/<versão>/`. Hoje 109 perguntas sobre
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
que embarca, lida de `settings().strategies` (com `--config`, a lista de
estratégias da versão gravada). `--book <id>` restringe as três.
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

The regression corpus is the list in `tests/snapshots/manifest.json` — 22
books today, each one an HTML family (`FAMILIES` in `tools/snapshot.py`; see
`docs/modelo_estruturado.md`). There is a single output contract. Run it
before/after any parsing heuristic change; only `--update` when the diff is expected.
**`--update` with no `--ids` writes every cached HTML and rewrites the manifest
to all of them** — to refresh the corpus after an intended change, pass the
manifest's ids to `--ids`.

**Theme harness** — os 20 temas do canal, medidos **pela HTTP** (Fase 4a):

```bash
python tools/evaluate_themes.py                                  # pt, en, pt+book, en+book + rota por conceito
python tools/evaluate_themes.py --rerank --only pt+rerank,en+rerank
python tools/evaluate_themes.py --concepts-only --show-concepts  # só a rota por conceito, com match/score
python tools/evaluate_themes.py --claims --only en,en+book --out m.txt --append
```

Gabarito: `tests/gold/themes/themes.json` (`"source": "claude-draft"`), um
arquivo só, com `book`, `anchor`, `pt`, `en` e `concept_keys.pt`/`.en` por tema.
**Não guarda `paths`:** a âncora é resolvida a cada execução contra
`GET /fragments` (palavra inteira, depois de `normalise`, pulando índice,
sumário e notas), então re-fragmentar não invalida o gabarito — e uma âncora
que não acha fragmento nenhum para a execução (saída 1). Mede trecho@1/@3/@8,
MRR sobre o top-8, capítulo@8, livro@1 e p50/p95 do **relógio do cliente**; a
rota por conceito (`/concepts/search?limit=3` → `/positions`) acerta quando
uma afirmação do livro-alvo está num fragmento da âncora, e roda duas vezes,
com as chaves `pt` e com as `en`. `--claims` põe `claims=true` em toda busca.
Recusa (saída 2) uma API de outra versão. n = 20: um tema vale 5 pp, margem
±11 pp. `tools/measure_rerank.py` usa o mesmo gabarito para medir variantes
do cross-encoder dentro do processo (ver "Rerank").

**Instância de teste** — os testes live que **escrevem** rodam num acervo
descartável, nunca num acervo real (a 1.1.1 de produção, a 1.2.0 de
desenvolvimento):

```powershell
$env:ACERVO_VERSION = '0.0.98'
python tools/test_instance.py up      # database acervo_v0_0_98, schema, coleções *_v0_0_98
python -m pytest -q -m live tests/test_concepts_isolated_live.py
python tools/test_instance.py down    # DROP DATABASE ... WITH (FORCE), coleções, nós v='0.0.98'
Remove-Item Env:ACERVO_VERSION
```

`tools/test_instance.py` recusa (saída 2, sem abrir conexão) toda versão que
não comece por `0.0.`; o `down` apaga também `dados/gold/<versão>` e
`dados/melhorias/<versão>` (o espelho de propostas de um ensaio), nunca
`docs/melhorias`. A fixture `isolated_instance` (`tests/conftest.py`)
pula o teste quando `ACERVO_VERSION` não é `0.0.98`: os testes de
`tests/test_concepts_isolated_live.py` (conceitos sintéticos, `label_pt_key`,
`claims_for`, unificação de nomes) nunca gravam num acervo real. Os testes
live antigos que gravam (`test_annotation_repository_live.py`,
`test_relation_repository_live.py`…) ainda não foram movidos para ela: gravam
na versão do código, que desde 2026-11-28 é a 1.2.0 de desenvolvimento, nunca
na 1.1.1 de produção.

**`openapi.json`** é versionado e conferido por
`tests/test_openapi_contract.py` (os campos do contrato com o forge e a
igualdade com `app.openapi()`). Depois de mudar uma rota ou um schema:

```powershell
python -c "import json; from presentation.api.main import app; open('openapi.json','w',encoding='utf-8',newline='\n').write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n')"
```

## A fonte quando o Gutenberg está fora (`infrastructure/gutendex/catalog.py`)

Desde ~2026-11-15 `gutenberg.org` responde 503 e `gutendex.com` não responde.
`GutendexSource` continua pedindo aos dois primeiro; quando falham, os
**espelhos do Gutenberg** e o **catálogo offline** respondem no lugar — mesmos
ids, mesmo HTML, mesmo parser. Nada é configurado: é fallback automático.

- **HTML.** Depois das URLs de sempre, `fetch_html_with_source` tenta
  `mirror_html_urls(id)`: o zip gerado em `aleph.pglaf.org/cache/epub/` (o
  único espelho que o tem) e depois `<dígitos>/<id>/<id>-h/<id>-h.htm` em
  `mirrors.xmission.com`, `mirrorservice.org` e no próprio aleph. O `.htm`
  é decodificado pelos bytes (`html_utils.decode_html`: charset declarado no
  arquivo, senão UTF-8, senão cp1252), nunca por `resp.text`: os espelhos
  mandam `text/html` sem charset, o `requests` lê como ISO-8859-1 e um livro
  UTF-8 vira mojibake que passa no portão de cobertura (medido no 55752:
  `não` 0 vezes, `Ã` 7851).
- **Busca e metadado.** `search`/`discover` e `fetch_metadata` caem em
  `PgCatalog` quando o Gutendex levanta `requests.RequestException`:
  `pg_catalog.csv.gz` (5,6 MB, baixado uma vez para
  `.cache_gutendex/catalog/`, fora do git, renovado depois de 30 dias; o aleph
  é lento, o download mede ~70 s) lido em memória e respondido na
  forma do Gutendex, com `"catalog": "pg_catalog.csv"` em cada linha.
- **O que o catálogo não tem:** `download_count` (sempre 0: a lista do
  bibliotecário ordena por termos e depois pelo menor id), `summaries`, e a
  lista de formatos — toda linha `Text` é oferecida com um `text/html`
  presumido, e um livro sem edição HTML só aparece como `HTML unavailable` no
  ingest (tentativa `error`, transitória). A busca casa por **substring**,
  sem acento nem caixa: toda palavra do termo em título e nomes; `topic`, a
  frase em assuntos e estantes. Devolve as 32 linhas de menor id — para um
  termo largo o corte é arbitrário, não por popularidade.
- **Nada do catálogo é gravado nos caches do Gutendex** (`<id>.json`,
  `queries/`): quando o Gutendex voltar, a resposta rica vence. O
  `book.source_metadata` de um livro ingerido durante a queda fica com a linha
  do catálogo. Uma busca que o Gutendex já respondeu (`queries/`) continua
  vindo do cache dele durante a queda.
- **Disjuntor.** Uma falha do Gutendex faz o processo ir direto ao catálogo
  por 10 min (`GUTENDEX_RETRY_AFTER`). O JSON do Gutendex espera 15 s pela
  conexão e 30 s pela resposta (`CONNECT_TIMEOUT`, `JSON_TIMEOUT`): medido em
  2026-12-02, o gutendex.com aceitava a conexão e pendurava 113 s. Antes o
  limite era 600 s por chamada. A cada 10 min uma chamada paga esses 30 s —
  o `GET /discover` síncrono inclusive.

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
3b. `wrap_loose_text` (`html_utils.py`) — prose sitting as bare text between blocks
   (no `<p>`, one paragraph per `<br><br>`) is wrapped in a `<p data-loose>` before
   any strategy runs. Every strategy captures blocks only; without this, Eça's
   *A Illustre Casa de Ramires* (23145) and *Os Maias* (40409) parsed to 0.1%.
   HTML comments are not prose (`<!-- end chapter -->`).
4. **Strategy cascade — first that works wins, always returns something:** `toc` →
   `headings` → `containers` (`div.chapter` etc., synthesizes headings) → `pseudo`
   (paragraphs promoted to title) → `separators` (`<hr>`) → `document` (whole
   book = one division, never fails). `pseudo` promotes styled paragraphs
   (bold/centred/title class) **and** plain `<p>` whose *wording* is a title —
   `domain.parsing.label_rules.plain_heading_level`: part words (`Erster Teil`,
   `Buch`, `Part`) → h2; chapter words, `Chapter One`, `I. Titel`, role words
   (`Vorrede`, `Einleitung`, `Preface`) → h3; `A. Titel`, `§ n` → h4; `a. Titel`
   → h5. Anything that ends like a sentence stays prose. A contents list written
   as `<p>` (a run of titles each repeated exactly once later) is kept as text,
   not promoted. When styling marks nearly every line (Word-exported HTML wraps
   all text in `<span>`), only the worded titles are used. Promoted titles are the
   book's own text: `data-promoted`, not `synthetic`. The TOC guides segmentation only when raw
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
- **`diagnostics.text_coverage`** = `captured_chars / body_chars`, in
  **non-whitespace characters** (a script without spaces between words is measured
  like any other), measured **after `collect_footnotes`**: captured is paragraph
  text + titles taken from the source + footnotes that have an id — a footnote
  without one is discarded by `NoteRepository` and so is not counted. The
  `_words` pair is the same measure in words, for reading. It still cannot see
  the embedder truncating a window past 8192 tokens — that happens after the
  parser. Below ~0.9 the parser warns; below `MIN_COVERAGE` (default 0.90)
  `POST /books/{id}/ingest` refuses the book unless the body sends
  `{"allow_low_coverage": true}`.

## The pipeline behind `POST /books/{id}/ingest` (seven stages)

`IngestBook` (`application/ingestion/ingest_book.py`), assembled by
`presentation/container.py`:

1. **fetch + parse** — `FetchBook` (`application/documents`) calls the parser above;
   gate on `text_coverage`.
2. **fragment** — `ChunkBook` (`application/chunking`) groups paragraphs into
   `Fragment`s (250–450 words, hard ceiling 700, never crosses a division, verse
   blocks never split, short groups merge forward).
3. **write text** — `BookRepository`/`FragmentRepository`/`NoteRepository`
   (`infrastructure/persistence/postgres/repositories`) — text is the source of truth.
   Os três writes do estágio 3 — book, estrutura, fragmentos, mais as notas —
   correm numa transação só (`PostgresUnitOfWork`, `shared/contracts/unit_of_work.py`).
   Antes eram três `connect()` independentes; com `fragment.division_path`
   referenciando `division`, um crash no meio deixaria um banco que a próxima
   escrita rejeita. As notas são escritas depois dos fragmentos, dentro da mesma
   unidade, porque `note_reference` aponta para eles — e **passaram a ser escritas
   de fato**: `NoteRepository.save_many` era código morto, então a tabela `note`
   estava sempre vazia e a metade "notas citadas" do `Neighborhood` nunca devolveu
   nada. `note_reference` é derivada de `fragment_mark` (marcas do tipo `note`),
   não de um casamento direto contra o path do parágrafo que a chamou — os dois
   esquemas de numeração nunca coincidem.
4. **vectorise + write** — `StoreVectors` (`application/vector_store`) slices each
   indexable fragment into overlapping retrieval windows
   (`application/chunking/slice_windows.py`), encodes dense+sparse with BGE-M3
   (`infrastructure/embeddings/bge_m3.py`), writes to Qdrant
   (`FragmentVectorRepository`, batched — a single unbatched upsert can exceed
   Qdrant's request-size limit on a long book).
5. **book vector** — `StoreBookVector` monta o texto de catálogo
   (`domain/documents/book_embedding_input.py`), encoda um vetor e escreve na
   coleção `books`. Um embed, sub-segundo. Lê o metadado do Postgres, não do
   parse, e é por isso que ingestão, reindex e backfill compartilham o mesmo
   caminho.
6. **graph** — `LinkEchoes` liga os fragmentos do livro aos dos outros no Neo4j
   (derivado, não fatal; ver "O grafo derivado").
7. **annotate** — `AnnotateBook` extrai conceitos e afirmações por LLM, só com
   citação literal conferida (derivado, não fatal; ver "A anotação (Fase 2)").
   Um ingest de crescimento (`params.annotate=false`, `IngestBook(...,
   annotate=False)`) pula a etapa com a nota `annotation: deferred to
   growth_mind` e `result["annotation"] = "deferred"` (ver "O crescimento").

The stage labels reported through the job (`GET /jobs/{id}`, or streamed live by
`GET /jobs/{id}/events`) are `1/7 fetch and parse`, `2/7 fragment`, `3/7 text to
Postgres`, `4/7 vectors to Qdrant`, `5/7 book vector`, `6/7 graph`, `7/7 annotate` — the numbering lives in
`_STAGE_LABELS` in `ingest_book.py` and nowhere else.

`IngestBook` lê `ingestion` antes de iniciar: um livro `completed` com as mesmas
versões de fragmentação e de modelo é pulado sem tocar a rede. Uma mudança de versão prepara a substituição e grava texto,
estrutura, fragmentos, notas e estado em uma transação, sem remover previamente
o livro. A identidade de `chunker_version` inclui fragmentação e janelas.
A etapa 4 só reutiliza janelas com fingerprint igual das entradas, do modelo e
dos metadados; pontos legados ou incompletos são recodificados. `reingest=true`
força essa recodificação, mas não autoriza baixa cobertura.
`upsert_fragments` no longer deletes the book first; whoever calls it decides
what to remove.

### Vetor denso zerado: a falha que não levanta exceção

Duas vezes o índice denso morreu em silêncio (2026-08-03, 9,8% dos pontos;
2026-08-24, 100% deles). Um vetor de 1024 zeros mantém o ponto, o payload e
todas as contagens; cosseno contra zero é score baixo, nunca erro. A busca
responde a passagem errada com confiança e `GET /books` diz `completed`.

Três defesas, todas de 2026-08-24:

- **Escrita:** `StoreVectors._reject_zero_vectors` recusa a etapa 4 assim que o
  embedder devolve norma zero, nomeando fragmento e janela
  (`shared.exceptions.ZeroDenseVector`). Custa uma passada sobre o que o modelo
  acabou de produzir. `StoreBookVector` aplica a mesma guarda ao vetor de
  catálogo (etapa 5 / a etapa única do backfill).
- **Leitura:** `FragmentVectorRepository.zero_dense(book_id=None, limit=None)` e
  `BookVectorRepository.zero_dense(...)` devolvem `(zerados, inspecionados)`.
  `GET /books` e `GET /books/{id}` amostram 64 pontos por livro no campo
  `dense` (`ok` / `3/64` / `DEAD`), marcando `stage` como `corrupt`; `acervo
  infra status` e `GET /health` amostram 256 pontos na coleção inteira — `GET
  /health` reporta as duas coleções (`fragments` e `books`) separadamente.
- **Teste:** `tests/test_dense_integrity_live.py` varre **todos** os pontos e
  falha se algum for zero — amostrar foi o que deixou a corrupção passar duas
  vezes.

O conserto, quando acontecer de novo: dropar `fragments`, recriar por
`create_collections()`, depois `POST /books/{id}/reindex` livro por livro — não
há mais um "reindex de tudo" na API, cada chamada enfileira um job de um
`book_id` (ver "Jobs" abaixo). Nunca `acervo infra reset`, que leva o Postgres
junto.

### `POST /books/{id}/reindex` — reconstruir vetores sem rede

Devolve 202 e um job, como `ingest` — reconstruir um livro médio é minutos, não
segundos. `ReindexBook` (`application/vector_store/reindex_book.py`) lê os
fragmentos por `FragmentReader.for_book`, chama `StoreVectors` e depois
`StoreBookVector` — **três** etapas (`1/3 fragments from Postgres`, `2/3
vectors to Qdrant`, `3/3 book vector`), não duas: o vetor de catálogo é
reescrito incondicionalmente, pela mesma desconfiança que motiva o resto do
rebuild. O texto já é a fonte da verdade, então nada aqui toca em Gutendex, no
parser nem no portão de coverage. O `StoreVectors` que o container monta para
ele vai **sem inventory** de propósito: com um, ele reusaria exatamente as
janelas de que o rebuild desconfia. Sem um, apaga o livro antes de reescrever.

Não existe um "reindex de tudo" na API — cada chamada é um job de um único
`book_id`. Reconstruir o acervo inteiro depois de recriar uma coleção é um loop
no lado do cliente sobre os ids de `GET /books`, um `POST .../reindex` por vez
(o worker processa um job por vez de qualquer forma).

**Progresso de um job:** `IngestBook`/`ReindexBook` são donos do ciclo de vida
das próprias etapas; `StoreVectors` recebe o mesmo `ProgressReporter` e só chama
`set_total`/`advance` por fragmento, sem nunca abrir etapa — isso não mudou com
a API, só o renderer mudou: de um painel `rich` no terminal para
`presentation/api/progress.py` (`JobProgress`), que grava o mesmo estado num
registro de job em vez de desenhar. Ver "Jobs" logo abaixo para o que
`JobProgress` grava e onde, e "Progresso" mais adiante para a regra geral de
propriedade de etapa.

## Jobs (`domain/jobs` + `presentation/api/{worker,progress,registry}.py`)

`ingest`, `reindex`, `backfill`, `link`, `graph_rebuild`, `annotate`,
`annotate_backfill`, `resolve_concepts`, `relate`, `relate_backfill`,
`project_mind`, os cinco do crescimento — `growth_cycle` (o ciclo diário),
`growth_followup` (o que vem depois de um ingest de crescimento),
`growth_mind` (a mente de todo livro do acervo, `book_mind`), `tune_search`
(o ajuste da busca sob demanda, `POST /search/config/tune`) e `gap_analysis`
(a análise diária das lacunas), ver "O
crescimento" — e `inherit_books` (um `ingest` por livro de outra versão,
`POST /admin/inherit`, ver "A herança" em "O crescimento") rodam num único `JobWorker`, uma thread, um job
por vez — ele compartilha o mesmo BGE-M3 com os handlers de busca, e o
FlagEmbedding não se declara thread-safe. A serialização mora dentro da
própria `BgeM3` (`infrastructure/embeddings/bge_m3.py`), um `threading.RLock`
de instância em volta de `encode_documents`/`encode_query`, não num lock
mantido pelo chamador: assim `/search` e `/books/search` — que nunca passavam
por `handlers.py` — também ficam protegidos, e a serialização cobre só a
chamada real ao modelo em vez do job inteiro. `POST /books/{id}/ingest` e
`.../reindex` enfileiram e
devolvem 202 na hora; o job em si é rastreado em dois lugares que respondem
perguntas diferentes:

- **Postgres (tabela `job`)** é a metade durável. `JobRepository` escreve no
  enqueue, no claim (`FOR UPDATE SKIP LOCKED` — o que deixaria um segundo
  worker se juntar sem mudar código), a cada troca de etapa, numa **janela de
  um segundo** enquanto uma etapa está correndo, e uma última vez no fim. Um
  restart devolve à fila o que estava `running` (`requeue_running`) — seguro
  porque o trabalho é retomável: `IngestBook._decide` pula um livro já
  `completed`, e a etapa 4 recodifica só as janelas que faltam no Qdrant.
  **Seguro só com um worker por versão:** `requeue_running` devolve à fila
  *todo* job `running` da versão, inclusive o de um processo vivo. Isso
  aconteceu: dois processos na mesma versão, dois workers anotando um livro, e
  um processo com código velho falhou um job com `unknown job kind`. Por isso o
  lifespan só roda `recover()` + `start()` se pegar o **advisory lock de
  sessão** da versão (`pg_try_advisory_lock(WORKER_LOCK_KEY)`, numa conexão
  própria fora do pool, aberta pela vida do processo —
  `infrastructure/persistence/postgres/worker_lock.py`). Quem não pega fica
  **standby**: serve leitura e enfileira, mas não recupera nem roda job, loga
  um aviso e `GET /health` diz `worker: "standby (another process holds the
  worker lock)"`. O mesmo vale para `annotation_run`: `start_run` fecha como
  `failed` ("interrupted (superseded by run N)") um run anterior do livro
  ainda `running`, o que só é verdade com um worker. Três limites do lock:
  - **Um processo de antes do lock não pega lock nenhum** — roda
    `requeue_running` e o worker como sempre, e rouba jobs do dono. Numa
    atualização, **pare o processo velho primeiro**, depois suba o novo.
  - **Se a conexão do lock cair** (restart do Postgres), o lock é liberado em
    silêncio: o processo continua rodando o worker sem segurá-lo, e um segundo
    processo que subir depois pega o lock e roda o seu também. Depois de
    reiniciar o Postgres, reinicie a API.
  - **Num processo standby, `GET /jobs/{id}/events` não mostra progresso:** o
    `JobRegistry` é da memória do processo que roda o job, então o SSE do
    standby só manda heartbeats e, quando o job termina, o frame `state` final.
    `GET /jobs/{id}` continua certo, porque lê o Postgres (com o atraso da
    janela de um segundo).
- **`JobRegistry`, em memória**, é a metade viva — toda mudança de estado em
  resolução total, enquanto o processo existir, e nada além disso. Existe
  porque `GET /jobs/{id}/events` (SSE) precisa reagir a *este* fragmento
  terminando, não ao que o Postgres tinha um segundo atrás. Cada frame do SSE é
  um **snapshot inteiro, não um delta**: um cliente lento que perde frames não
  perde nada, e uma fila de assinante cheia derruba um frame em vez de travar o
  worker (`JobRegistry.put`).

`JobProgress` (`presentation/api/progress.py`) é a implementação de
`ProgressReporter` por trás dos dois — o renderer que a API põe no lugar de
`RichProgress`, sem que `IngestBook`, `StoreVectors` ou `ReindexBook` tenham
mudado uma linha para isso (ver "Progresso" abaixo). `advance()` é onde um loop
de fragmentos de fato para por cancelamento: ele lê
`store.cancel_requested(job_id)` e levanta `JobCancelled` antes de gravar o
próximo fragmento — é também o único ponto onde um `DELETE /jobs/{id}` num job
**running** surte efeito (a flag sobe na hora, 202, `cancel_requested: true`; o
loop só percebe no próximo fragmento). `DELETE` num job **queued** o encerra na
hora, sem flag (200, `state: cancelled`, nada chegou a rodar); num job já
terminal (`TERMINAL_STATES`) é 409 — não há mais o que parar.

**Parada por cota: o estado `quota_exhausted`** (terminal, em
`TERMINAL_STATES`, `domain/jobs/job.py`). Só a cota de verdade chega a ele: `QuotaExhausted`
(`shared/exceptions`, subclasse de `AnnotatorUnavailable`, com `role` e
`resets_at`) só é levantada onde um `LLMUsageLimitError` é convertido
(`infrastructure/llm/base.py::unavailable(exc, role)`, em todo adaptador
LLM). Login vencido, provider mal configurado e as paradas por "3 seguidas"
continuam `AnnotatorUnavailable` comum e terminam `failed`. O worker grava
o `partial` da exceção como `result` — também num `failed` ou `cancelled`
que tenha um (antes era jogado fora) — e, quando o 429 do Codex diz quando a
cota volta (`resets_at`/`resets_in_seconds` do corpo, ou o cabeçalho
`x-codex-*-reset-after-seconds` de uma janela em 100%), a mensagem e a chave
`quota_resets_at` do resultado trazem a hora. Nada retoma sozinho, salvo o
`growth_followup` (ver "O crescimento"); os jobs de LLM que estão na fila
rodam como sempre e, com a cota ainda fora, param na primeira chamada.

**Retomar** (`POST /jobs/{id}/resume`, `JobRepository.resume`): um job
`failed`, `cancelled` ou `quota_exhausted` volta a `queued` **com o mesmo id** e os mesmos
`kind`/`book_id`/`params` — o mesmo caminho do `requeue_running`, e seguro
pelo mesmo motivo (o trabalho é retomável). Uma instrução só, condicionada ao
estado no `WHERE`: dois cliques retomam uma vez, o segundo é 409. Zera
`cancel_requested` (senão `advance()` pararia o job de novo no primeiro
fragmento), limpa `error`/`result`/`started_at`/`finished_at` e acrescenta a
`notes` `resumed after: <erro>`, `resumed after cancel` ou `resumed after
quota`. O retomado guarda
o lugar da `created_at` original na FIFO. No `growth_cycle`/`tune_search`/`gap_analysis` o
id é a chave do orçamento, então o saldo continua; o número do ciclo é fixado
por `cycle_id` (`growth_cycle_number`). `reindex` e `graph_rebuild` apagam
antes de reconstruir: neles, retomar é refazer — e também num job lançado com
`force` (`annotate`/`relate`: a LLM é paga de novo), `reingest` ou `all`; o
painel diz **Refazer job…** e avisa. Um `ingest` de crescimento cuja
tentativa o `growth_followup` já encerrou é 409 (retomá-lo traria o livro
sem `growth_book`). O worker esquece o snapshot vivo do `JobRegistry` ao
terminar um job, para que um retomado não reapresente a etapa da execução
anterior, e o `JobProgress` começa das `notes` do job. O painel tem o botão
**Retomar job…** no detalhe de um job parado.

## O grafo derivado (Neo4j)

O terceiro banco, **Neo4j 5.26 Community**, guarda só o que dá para recomputar:
`Book -> Division -> Fragment` e as arestas `ECHOES` entre fragmentos de livros
diferentes (`GraphRepository`, `infrastructure/persistence/neo4j`; caso de uso
`LinkEchoes`, `application/thoughts/link_echoes.py`; domínio puro em
`domain/thoughts`). **Postgres e Qdrant continuam sendo a verdade.** Perder o
Neo4j custa consultas ao índice, nunca dados — e
`tests/test_graph_derivable_live.py` prova a propriedade: apagar o subgrafo e
religar reproduz contagens e arestas idênticas. A ordem em que os livros são
ligados também não muda o resultado (`tests/test_graph_repository_live.py`):
ver "Arestas com dois lados" abaixo.

- **Versão por nó.** A Community tem um database só, então cada nó carrega `v`
  (a `ACERVO_VERSION`) e toda instrução filtra por ele; `constraints.cypher`
  declara constraints compostas `(v, id)` / `(v, key)`. Duas versões convivem
  sem se ver. `GraphRepository(version=None)` usa a versão do processo.
- **Etapa 6 da ingestão (`6/7 graph`) não é fatal.** O livro é marcado
  `completed` *antes* dela: se o Neo4j estiver fora, a ingestão termina e o
  grafo se conserta depois com `POST /books/{id}/link`.
- **Arestas com dois lados.** O kNN do Qdrant é assimétrico: um par de
  fragmentos pode ser achado só a partir de um dos dois livros. Cada `ECHOES`
  (orientada pelo menor `book_id`, `domain/thoughts/echo.py::aggregate`) guarda
  um score por lado — `s_src`, o que o livro da ponta `src` achou ao ser
  ligado, e `s_dst`, o do livro `dst` — e `score`, o máximo dos lados não
  nulos, mantido em sincronia e devolvido por `GET /books/{id}/echoes`.
  `replace_echoes(X)` zera só o lado de X nas arestas que o tocam, apaga as que
  ficaram sem lado nenhum e grava os hits de X, numa transação. O grafo é a
  **união** dos hits dos dois lados: ligar A e depois B, ou B e depois A, dá as
  mesmas arestas com os mesmos scores, e religar A sozinho preserva os pares
  que só B achou. (Medido antes da troca, quando a aresta tinha um score só e
  religar apagava o lado do outro: entre 35958 e 37358, o rebuild mantinha
  288/320 pares e religar 35958 sozinho, 67/320.) Arestas gravadas antes da
  troca não têm `s_src`/`s_dst` e somem no primeiro religamento que as toca:
  depois de atualizar, rode um rebuild.
- **`POST /admin/graph/rebuild` recria.** Começa apagando o subgrafo inteiro da
  versão (`GraphRepository.wipe_version()`, `DETACH DELETE` em lotes de 1000
  via `CALL … IN TRANSACTIONS`) e depois religa todos, **um livro por vez** (o
  worker é serial de qualquer forma), na etapa `1/2 relink books`, e reprojeta conceitos, afirmações, autores e
  relações na etapa `2/2 project mind`; o
  resultado conta livros, registra falha por livro em `failed` sem parar o
  laço, e o cancelamento propaga — um rebuild cancelado deixa o grafo parcial
  até o próximo. Livros removidos, stubs e arestas de cortes `ECHO_*` antigos
  não sobrevivem. Independente do rebuild, `upsert_structure` poda os
  `Fragment`/`Division` do próprio livro que não estão mais nas linhas do
  Postgres (re-fragmentação), com `DETACH DELETE`.
- **Cortes do eco**, calibrados no branch antigo: `ECHO_K=5` vizinhos por
  janela, `ECHO_MIN_SCORE=0.55`, `ECHO_MIN_WORDS=40` (fragmentos mais curtos
  ecoam com qualquer coisa: ficam fora do grafo, não do índice). Mudar um deles
  pede um rebuild. **`ECHO_MIN_SCORE=0.55` hoje não filtra nada com o BGE-M3:**
  medido em 2026-11-20, o livro 37358 devolveu exatamente janelas×k hits — todo
  vizinho passa do corte. Recalibrar antes da Fase 3. Conexão: `NEO4J_URI`,
  `NEO4J_USER`, `NEO4J_PASSWORD`. Índice `fragment_v_book` em
  `(f.v, f.book_id)` (`constraints.cypher`), para as consultas por livro.
- **Neo4j fora.** As rotas do grafo respondem **503** (`ServiceUnavailable`/
  `SessionExpired`, `presentation/api/main.py`), não 500. `acervo infra start`
  trata o Neo4j como opcional: Postgres e Qdrant continuam obrigatórios, mas um
  Neo4j que não responde vira aviso, e `provision()` aplica o schema e as
  coleções e pula (com nota) só as constraints. `acervo infra status` **sai
  com código 1** com o Neo4j fora, enquanto `GET /health` continua `200` — o
  grafo é derivado e a busca segue respondendo.
- **Rotas:** `POST /books/{id}/link` (job `link`), `POST /admin/graph/rebuild`
  (job `graph_rebuild`), `GET /books/{id}/echoes?limit=`.

## A LLM dos jobs (`infrastructure/llm/`)

Só jobs chamam modelo gerativo; a busca nunca. `chat_model()`
(`infrastructure/llm/factory.py`) é o único lugar que mapeia
`RESEARCH_LLM_PROVIDER` para um adaptador, todos com o mesmo
`complete(messages, schema=None) -> Completion`:

- **`codex`** (padrão, modelo `gpt-6.2-sol`) — HTTP direto em
  `chatgpt.com/backend-api/codex/responses`, o mesmo transporte que o
  forge-videos usa para o roteiro (`FORGE_CODEX_TRANSPORT=native`). Lê e
  renova **no lugar** o login oficial do Codex (`~/.codex/auth.json`,
  `RESEARCH_CODEX_AUTH_FILE`), com o mesmo `<arquivo>.lock` (`filelock`) do
  forge, para os dois projetos nunca girarem o refresh token ao mesmo tempo.
  Não passa pelo `codex exec`: medido em 2026-11-20, o CLI devolve
  `model_not_found` para `gpt-6.2-sol`/`gpt-6.1-sol` mesmo logado de novo,
  e o endpoint serve os dois. `store=false`, sem ferramentas, sem
  `temperature`; resposta de outro modelo, incompleta ou vazia é erro.
- **`lm-studio`** — `/chat/completions` OpenAI-compatible em `LM_STUDIO_URL`,
  com `requests` (o pacote `openai` é só extra do `tools/agent`).
- **`claude`** — `claude -p` com a assinatura, com as flags que o forge
  mediu (`--safe-mode`, `--tools=`), chaves de API herdadas removidas do
  ambiente. Nunca token extraído: o login da assinatura Anthropic só pode ser
  usado pelas ferramentas da Anthropic.

Falha é tipada (`LLMAuthError`, `LLMUsageLimitError`, `LLMError`), sem retry
que gaste cota e sem fallback para outro modelo ou API paga.
`python tools/check_llm.py [--provider X] [--model Y]` faz uma chamada de
texto e uma de JSON — custa duas chamadas da cota.

## A anotação (Fase 2)

Conceitos e afirmações tipadas de cada fragmento, produzidos por LLM e **só
gravados depois de conferidos por código**: a regra D1 vale aqui — a busca nunca
chama modelo, e nada que o modelo devolveu entra sem uma citação literal
verificada contra o `fragment.text`.

- **Quem anota.** `AnnotateBook` (`application/annotation`) seleciona os
  fragmentos (`indexable`, `word_count >= ANNOTATE_MIN_WORDS`, `role` em
  `ANNOTATED_ROLES`), manda lotes ao `Annotator` (`LLMAnnotator`,
  `infrastructure/annotation`, sobre o `chat_model()` selecionável) e grava via
  `AnnotationRepository`. Lotes: até `ANNOTATE_BATCH_MAX` fragmentos ou
  `ANNOTATE_BATCH_WORDS` palavras.
- **Tabelas** (aditivas, `schema_version` continua `'5.0'`): `annotation_run`,
  `fragment_annotation`, `concept`, `concept_alias`, `fragment_concept`, `claim`,
  `claim_concept`, mais os vocabulários `claim_stance`, `claim_speaker` e
  `annotation_status`. Referenciam `book(id) ON DELETE CASCADE`, **não**
  `fragment`: o reingest apaga e reinsere os fragmentos, e um FK jogaria fora o
  trabalho da LLM. O `concept` é global e resolvido **só** pelo rótulo
  normalizado mais os aliases ("Free Will" e "free-will" são um conceito só).
  A vizinhança densa com desempate por LLM fica para a Fase 3.
- **Âncora literal.** Todo conceito e toda `claim` carrega uma `quote` que
  precisa ser substring do texto do fragmento depois da normalização (NFKC,
  casefold, aspas e travessões unificados, espaços colapsados), com no mínimo 3
  palavras. Falhou, `stance`/`speaker` fora do vocabulário, `label_en`/
  `label_pt`/`text_pt` vazio ou não-string, rótulo sem `concept_key` (só
  letras não latinas), ou `text_pt` com mais palavras que
  `max(2,5 × citação, citação + 12)` (`domain.annotation.anchor.supported`:
  citação curta esticada num resumo da passagem é literal, mas não sustenta a
  afirmação): descartado e contado em `quotes_rejected`;
  `anchor_rate` é aceitas / (aceitas + rejeitadas).
- **Retomada.** A identidade é `(book_id, path, text_sha, prompt_version)`: um
  fragmento já anotado com o mesmo texto e a mesma versão do prompt é pulado
  (nenhuma chamada nova); texto que mudou é reanotado; `path` que sumiu é
  podado. `force=true` reanota tudo.
- **Etapa 7 (`7/7 annotate`) não é fatal.** Corre depois de `completed`, como o
  grafo: provider fora deixa o livro pesquisável e a anotação pendente
  (`result["annotation"] = "failed: …"`); `JobCancelled` sobe.
  `ANNOTATE_ON_INGEST=false` desliga a etapa (nota `annotation: not configured`).
  O livro fica `pending` em `book_mind` ao marcar `completed` e passa a
  `annotated` só depois de uma etapa 7 sem fragmento falhado; o resto da
  mente é do `growth_mind`, para todo livro (ver "O crescimento"). Os jobs
  `annotate`/`annotate_backfill`/`relate`/`project_mind` à mão **não** mexem
  em `book_mind`: o `growth_mind` seguinte refaz o passo de graça (anotação
  pela identidade, relação pela impressão).
- **Cota.** Sem retry que gaste cota: `LLMAuthError`/`LLMUsageLimitError` viram
  `AnnotatorUnavailable` (o segundo, a `QuotaExhausted`: o job termina
  `quota_exhausted`, ver "Jobs") e param o livro com o progresso já gravado; outra falha
  de um lote marca os fragmentos dele como `error` e segue; 3 lotes seguidos com
  falha também param — e um lote cuja resposta não nomeia nenhum fragmento dele
  conta como falha. Os contadores do run são gravados a cada lote
  (`update_run`), não só no fim. `mark_failed` só apaga conceitos e afirmações
  antigos quando o `text_sha` mudou: uma reanotação do mesmo texto que falhou
  (`force=true`, prompt novo) mantém a leitura anterior. Isso vale igual para o backfill: três lotes seguidos com
  falha o param com a mesma semântica da cota (job `failed`, progresso mantido) e
  relançar retoma.
- **Configuração ruim do provider** não derruba a API: o modelo é resolvido só na
  primeira anotação, e um `RESEARCH_LLM_PROVIDER` inválido vira falha da etapa 7
  (`failed: …`) ou do job `annotate`, nunca erro de startup.
- **Backfill.** `POST /admin/annotations/backfill` percorre `book_ids()` numa
  etapa só (`1/1 annotate books`). `AnnotatorUnavailable` **para o laço** e o job
  termina `failed` com a mensagem — os livros feitos ficam e relançar não repete
  chamadas para eles; outra exceção por livro vai para `failed` no resultado e o
  laço segue. Três livros seguidos com tudo falhado (`annotated == 0 and failed
  > 0`) também param como `AnnotatorUnavailable` — livro pequeno nunca chega a
  três lotes; livro sem nada pendente não mexe na sequência. Resultado: `{"books", "annotated", "claims", "concepts", "failed"?}`.
- **Uma lista de fragmentos.** `AnnotateBook(book_id, paths=[...])` só anota os
  fragmentos elegíveis com esses `path` (ainda pulando os já feitos na versão
  do prompt, salvo `force`). **Não poda**: uma seleção parcial não diz nada
  sobre os outros fragmentos, e podar apagaria as anotações deles. Path que não
  nomeia fragmento elegível é ignorado e listado em `unknown_paths` no
  resultado; com `paths`, `eligible`/`skipped` falam da seleção.
- **Rotas:** `POST /books/{id}/annotate` (corpo opcional `{"force": bool,
  "paths": [str]}`, job `annotate`, etapa única `1/1 annotate`, 404 sem texto
  no Postgres),
  `POST /admin/annotations/backfill` (job `annotate_backfill`),
  `GET /books/{id}/annotations?limit=50` (somente leitura: execuções, contagem de
  fragmentos, conceitos e afirmações; livro sem anotação devolve listas vazias).

### Medir a anotação: `tools/evaluate_annotations.py`

```bash
python tools/evaluate_annotations.py                 # todos os livros do gabarito
python tools/evaluate_annotations.py --book 56852    # só um (repetível)
python tools/evaluate_annotations.py --json          # o relatório em JSON
python tools/evaluate_annotations.py --prompt-version a1
python tools/evaluate_annotations.py --annotate-gold  # enfileira os 30 fragmentos
```

`--annotate-gold` não mede nem chama modelo: faz, pela API (`--api`, padrão
`http://127.0.0.1:8000`), um `POST /books/{id}/annotate` por livro do gabarito
com os `paths` do gabarito daquele livro, imprime os ids dos jobs e sai
(respeita `--book`). Quem chama a LLM é o worker da API. Antes de enfileirar,
lê o `/openapi.json` e o `/health` e se recusa (saída 2, nada enviado) se o
corpo da rota não tiver `paths` — um processo de código anterior ignoraria o
campo e anotaria os livros inteiros — ou se `worker` não for `"running"`: o job
roda em quem segura o worker lock, e de um standby ele iria para outro
processo, talvez de código anterior. `--api` é o processo que roda o worker. É o jeito de medir uma versão nova do prompt sem anotar sete
livros: rode-o, espere os jobs, e meça.

Gabarito: `tests/gold/annotations/<book_id>.json`, 30 fragmentos em 7 livros
(8 do Bergson 56852, com passos de redução ao absurdo e posições de outros; 8
do 60333, com introdução do organizador, falas de Kierkegaard e de personagens
do *In Vino Veritas*). **É um rascunho feito pelo Claude, pendente de revisão
humana** (`"source": "claude-draft"`; quem revisar troca para `"human"`). Cada
afirmação tem `anchor` (substring **fatiada** de `fragment.text` por código,
nunca digitada, 3–25 palavras, única no fragmento), `stance` e `speaker`.
Antes de medir, a ferramenta confere toda âncora contra o Postgres e se recusa (saída 1) se alguma deixou de ser literal;
`tests/test_evaluate_annotations.py::test_gold_anchors_are_literal` (live) faz
o mesmo.

Uma afirmação do gabarito pareia com uma prevista (linha de `claim`) quando as
citações `match`: uma contém a outra depois de `normalise` (em fronteira de
palavra: "is immortal" não está em "this immortal"), ou ≥ 50% das
palavras da menor estão na outra; o pareamento é um-para-um, a mais próxima
primeiro. O relatório:

- **`anchor_rate`** — aceitas / (aceitas + rejeitadas) nos `annotation_run`
  dos livros do gabarito que **terminaram e registraram fragmentos**
  (`fragments_done + fragments_failed > 0`). Ficam fora, e são contados à
  parte: o run ainda correndo, ou morto (contadores zerados até `finish_run`),
  e o terminado antes de 55190a1, que gravava 0 aceitas ao lado das rejeitadas
  reais. O relatório diz também quantos fragmentos `ok` dos livros do gabarito
  vêm dos runs contados — a fatia da anotação pela qual a taxa responde;
- **`coverage`** — afirmações do gabarito com par;
- **`stance_precision` / `speaker_precision`** — sobre os pares;
- a lista de desacordos e de afirmações não encontradas.

Só contam fragmentos anotados `ok` na versão do prompt medida (a do run mais
recente, salvo `--prompt-version`); livro ainda não anotado aparece como `no
annotations for these books`, não como zero. **Corte da Fase 2:** `anchor_rate
≥ 0.95` e as duas precisões ≥ 0.85.

Convenções do gabarito — as mesmas do `SYSTEM_PROMPT` do anotador
(`infrastructure/annotation/llm_annotator.py`), para que o corte meça o
anotador e não uma convenção: `speaker` é **quem de fato sustenta a posição**.
Posição de outro que não o autor é `quoted`, seja um autor nomeado citado ou
parafraseado (Fechner, Hume, a conclusão de Kant segundo Steiner), seja um
interlocutor anônimo que o autor encena ("the determinist", o objetor entre
aspas, o metafísico de Nietzsche); `stance` continua sendo o que a passagem faz
com ela (`reports`, `rejects`, …). As afirmações do próprio autor são
`author`; os interlocutores do diálogo de Platão e os oradores do *In Vino
Veritas* são `character`. `editor` é a introdução ou nota do organizador;
`translator` só um prefácio assinado como do tradutor. **O organizador ou
tradutor relatando a posição do próprio autor do livro numa passagem
editorial é `reports` + `editor` (ou `translator`)** — a voz do texto, o caso
F4 da spec. Afirmações de leitura genuinamente dupla ficam **fora** do gabarito
em vez de ganhar um rótulo arbitrário: uma citação literal do autor dentro da
introdução (quoted ou editor?), uma citação que o autor endossa (reports ou
asserts?), a hipótese do determinista só anunciada (reports ou hypothesis?).
`voice` do fragmento não decide nada: várias divisões estão com a voz errada no
acervo (a conclusão de Bergson e os prefácios de Kant, Nietzsche e
Steiner como `translator`; o prefácio do tradutor de Bergson e a nota do editor
de Steiner como `author`), e o gabarito inclui esses casos de propósito.
`rejects` quando a posição é recusada no próprio fragmento; `reports` quando é
apenas relatada, sem veredito ali.

**Versões do prompt.** `a1` foi a primeira medição real (2026-11-21, livros
56852 e 60333, 20 pares): `anchor_rate` 99,9% (2188 aceitas, 2 rejeitadas) passou, mas `stance`
80% e `speaker` 75% ficaram abaixo do corte. Os desacordos eram de convenção:
o introdutor-tradutor Hollander lido como `translator`, posições de outros
(parafraseadas, encenadas, entre aspas) lidas como `author`, e um passo de
redução ao absurdo lido como `asserts`. `a2` (`PROMPT_VERSION`) escreve no
prompt as convenções acima — posição de terceiro (nem quem escreve a seção, nem
o autor do livro, nem os seus personagens) é `quoted` com a `stance` do que a
passagem faz com ela, e `rejects` só quando a recusa está no próprio
fragmento; veredito do autor na mesma frase é outra afirmação; a seção
editorial é `editor` mesmo quando o organizador traduziu, `translator` só numa
seção intitulada ou assinada como do tradutor (o crédito "Translated by …" no
`breadcrumb` não basta), e os dois, relatando o autor ou os personagens do
livro, são `reports`, nunca `quoted`; quem decide a seção é o título e a
assinatura no texto, porque `role` e `voice` erram nos dois sentidos; e
`reductio` com uma definição genérica (assumir a tese, derivar o absurdo,
recusá-la por isso) — sem mexer nas regras de citação. **Os
exemplos do prompt são inventados:** como o `a2` é medido só nos fragmentos do
gabarito, um exemplo copiado de lá seria corrigido contra si mesmo.
`tests/test_evaluate_annotations.py::test_prompt_shares_no_text_with_the_gold`
falha se o `SYSTEM_PROMPT` dividir uma sequência de 4 palavras com uma âncora
do gabarito (a versão `live` confere contra o texto dos 30 fragmentos), e
`test_prompt_names_nobody_from_the_gold` se um nome próprio do prompt aparecer
nas âncoras ou notas (a versão `live`, em qualquer fragmento dos sete livros).
Paráfrase de uma âncora nenhum dos dois pega: isso é revisão. Subir a versão
deixa tudo pendente de novo: meça a versão nova com `--annotate-gold` antes de
gastar cota com o resto do acervo.

`a3` (`PROMPT_VERSION` desde 2026-11-21). O `a2` passou no corte (`stance`
88,1%, `speaker` 95,2%), mas pareou só 47,7% das afirmações do gabarito e
saturava o teto fixo de 4 (3,87 por fragmento). O `a3` dá a cada fragmento o
seu `max claims` (`domain.annotation.drafts.claim_limit`: 3 + uma a cada 100
palavras, no máximo 8, enviado no bloco do fragmento), limita o `text_pt` ao
que a própria citação diz (com o portão `supported` acima de rede), pede que
a posição recusada e o veredito tenham citações separadas, e deixa o texto
vencer um título de seção enganoso. Medido nos 30 fragmentos
(`docs/medicoes/2026-11-21-anotacao-a3.txt`): `anchor_rate` 99,4%, cobertura
72,7% (64/88), `stance` 87,5%, `speaker` 95,3%. O custo sobe: 6,9 afirmações
por fragmento contra 3,9, e ~40% mais tempo por fragmento. Duas coisas o `a3`
não resolveu: 27 dos 30 fragmentos vão até o teto (o gabarito não é exaustivo,
então não mede se as afirmações a mais são enchimento), e o prefácio de *Fear
and Trembling* no 60333, guardado como `INTRODUCTION II` com `voice`
`translator`, continua lido como do organizador — o conserto é na divisão,
não no prompt.

## As relações (Fase 3)

Plano: `docs/superpowers/plans/2026-11-22-mente-fase-3-relacoes.md`. Três
passos, cada um um job, todos derivados do que a Fase 2 gravou, e uma leitura
para o forge.

- **Resolver conceitos** (`ResolveConcepts`, `application/annotation`, job
  `resolve_concepts`). Vetores dos rótulos em `concepts_<versão>` no Qdrant
  (`ConceptVectorRepository`, só denso). Par com cosseno ≥
  `CONCEPT_MERGE_SCORE` (0,94, medido em 2026-11-25) funde sem perguntar; entre
  `CONCEPT_JUDGE_MIN` (0,84, medido em 2026-11-25) e ele vai ao `LLMConceptJudge` (prompt `c1`):
  `same` funde, `broader`/`narrower`/`related` viram `concept_link`, todo
  veredito fica em `concept_judgement` para nunca ser perguntado de novo.
  Fundir apaga o conceito e grava a chave dele em `concept_merge` (com o
  `from_id`), e `save_fragment` lê essa tabela primeiro: anotação nova com o
  rótulo antigo cai no sobrevivente; fusão em cadeia reaponta as anteriores.
  A prévia (`dry_run`) não funde nem liga nada, mas guarda os vereditos do
  juiz: a resolução real os aplica sem perguntar de novo, e
  `concept_judgement` grava o veredito orientado da primeira chave para a
  segunda. Prévia sem cota: `python tools/measure_concepts.py --dry-run --no-judge`
  (2026-11-24, 7 livros anotados: 273 fusões por vetor, as 12 sorteadas
  certas).
- **Relacionar afirmações** (`RelateBook`, `application/relations`, jobs
  `relate` e `relate_backfill`). Candidatos: arestas `ECHOES` do livro com
  score ≥ `RELATE_MIN_ECHO` (0,65, calibrado em 2026-11-25: 711 pares), entre livros **sem
  autor em comum** (`book_author`, contribuição `author`), cujas afirmações em
  `RELATABLE_STANCES` (`asserts`, `rejects`, `reports`) dividem conceito. O
  `LLMRelationJudge` (prompt `r3`) responde por par; a porta de código só
  aceita relação em `RELATIONS` (`agrees`, `opposes`, `refines`, `answers`)
  entre uma afirmação de cada lado (em qualquer ordem: a direção de
  `refines`/`answers` é do juiz), que dividam conceito, com cada citação
  ancorada no fragmento da sua afirmação. Par respondido sem relação é `ok`.
  Retomada pela impressão das afirmações dos dois lados, com os conceitos
  de cada uma (`relation_pair.fingerprint`): uma nova resolução de conceitos
  que mude o que duas afirmações dividem faz o par ser julgado de novo; `claim_relation` cai em cascata com as
  afirmações, então reanotar faz o par ser julgado de novo. Mesma regra de
  cota da anotação (`AnnotatorUnavailable`, três lotes seguidos).
- **Projetar a mente** (`ProjectMind`, `application/thoughts`, job
  `project_mind` e a etapa `2/2 project mind` do rebuild). Troca os nós
  `Concept`, `Claim` e `Author` da versão; estrutura e `ECHOES` ficam.
  `SPOKEN_BY`: afirmação do autor liga aos autores do livro; `editor`,
  `translator` e `quoted` ao `speaker_name`; personagem a ninguém.
  `Author.key` é `concept_key` do nome na forma de leitura ("Kant,
  Immanuel" → "Immanuel Kant"). Aresta cuja ponta não está no grafo é
  pulada, nunca vira nó vazio. `tests/test_mind_derivable_live.py` prova que
  projetar duas vezes dá o mesmo grafo.
- **Leitura para o forge** (`ConceptReader`, `/concepts/search`,
  `/concepts/{id}/positions`, `/concepts/{id}/debate`). Sem Neo4j:
  respondem com ele fora (`test_concept_routes_do_not_touch_neo4j`). Id
  fundido → 308 para o sobrevivente.
- **`/concepts/search` em três camadas** (`SearchConcepts`,
  `application/annotation/search_concepts.py`; regras puras em
  `domain/annotation/concept_search.py`). Nenhuma LLM (D1); a pergunta é
  codificada pelo BGE-M3, como em `/search`.
  1. **Rótulo** (`match: "label"`): `concept_key` da pergunta igual a
     `concept.key` (inglês), a `concept.label_pt_key` (português) ou a uma
     chave fundida (`concept_merge.key`) — score 1,0; prefixo, 0,5.
  2. **Alias** (`"alias"`): igual a `concept_alias.key`, 0,9; prefixo, 0,4.
  3. **Vetor** (`"vector"`): os vizinhos densos do rótulo em
     `concepts_<versão>`, score = cosseno, a partir de
     `CONCEPT_SEARCH_MIN_SCORE`, até `CONCEPT_SEARCH_VECTOR_LIMIT` conceitos
     vivos.

  Um conceito achado por várias camadas fica com o melhor score (empate:
  rótulo > alias > vetor); ordem por score, livros, afirmações, id. Por isso
  "sensação" não devolve mais Free will em 1º (um prefixo de alias, 0,4, fica
  abaixo de rótulo exato e de vizinho denso). Resposta: `ConceptOut` +
  `match` + `score`, e `warnings`: Qdrant fora ou coleção ausente vira
  `"concepts: vector search unavailable: …"` com as camadas léxicas
  respondendo 200, nunca 503. Pergunta sem letra nem dígito: 422 antes de
  codificar.
  - **`label_pt_key`** é `concept_key(label_pt)` calculado **em Python** e
    guardado (coluna aditiva em `concept`, índice `text_pattern_ops`): o
    `lower(unaccent(...))` do Postgres difere do Python em ligaduras (æ, œ)
    e em ß. `AnnotationRepository` o grava nos dois pontos que escrevem
    `label_pt`; `backfill_label_pt_keys()` preenche o que é NULL e
    `provision()` o chama depois do schema. O leitor usa
    `coalesce(label_pt_key, '')`.
  - **Pontos fora de conceito vivo.** Os vetores de rótulo só se sincronizam
    dentro de `ResolveConcepts`; entre uma resolução e outra a coleção tem
    pontos de conceitos fundidos (e conceito novo fica sem ponto — a camada
    léxica cobre). Cada página de vizinhos passa por `canonical_many`
    (fundido → sobrevivente, id sem rastro → descartado) e a busca pede a
    próxima página (até 5) até juntar `vector_limit` conceitos vivos.
  - Índices novos (aditivos): `concept_label_pt_key`, `concept_key_prefix`,
    `concept_alias_key_prefix`, `concept_merge_key_prefix`,
    `fragment_concept_concept (concept_id, book_id)` e
    `claim_concept_concept (concept_id)` — os dois últimos servem também a
    `/positions`, `/debate` e `claims_for`. As contagens de livros e
    afirmações são um `GROUP BY` sobre os candidatos, não subconsulta
    correlacionada.
- **As afirmações na leitura** (spec 6.4). `GET /search?…&claims=true` e
  `GET /books/{id}/fragments/{path}?claims=true` devolvem, por passagem,
  `claims: [{id, speaker, speaker_name, stance, quote, text_pt, concepts:
  [{id, label_en, label_pt}]}]` — `ConceptReader.claims_for`, **uma**
  consulta para todas as passagens, só Postgres, nunca os vizinhos. `[]` =
  fragmento não anotado; `null` = não pedido, ou a leitura falhou (então
  `warnings` traz `"claims: …"` e o status é o da busca). `speaker_name` vem
  como gravado. `took_ms` continua medindo só o `SearchAcervo`: o custo de
  `claims=true` se mede no relógio do cliente.
- **Segunda passada da resolução** (`same_label_pt_pairs`,
  `domain/annotation/resolution.py`). Conceitos distintos com o mesmo
  `concept_key(label_pt)` ("vontade": Will e Volition) entram nos pares de
  `ResolveConcepts`, com o cosseno de `ConceptNeighbours.similarity`. Nunca
  se fundem só pelo rótulo: ≥ `merge_score` funde por vetor; abaixo disso vão
  ao juiz **mesmo abaixo de `judge_min`**. `ask_judge=False` não chama o juiz
  nem grava veredito e conta os que iriam em `pending_judge` (contador
  `label_pt_pairs` ao lado); `tools/measure_concepts.py --dry-run --no-judge`
  usa isso e mantém o `judge_min` das settings.
- **Um nome por pessoa** (`unify_names`, `domain/thoughts/mind.py`). Função
  pura sobre a contagem de `speaker_name` (forma de leitura) mais os autores
  de catálogo: mesma chave; nomes do meio (mesma primeira e última palavra);
  iniciais ("G. T. Fechner") e sobrenome sozinho ("Edwards") só quando há um
  único grupo possível — o sobrenome, só num grupo com autor de catálogo ou
  com ao menos metade das afirmações dele; nome de duas pessoas ("Volkmann e
  Fechner", `&`, `;`), sobrenome ambíguo ("Mill"), descrição de gente
  ("Primeiros discípulos de Platão": palavra minúscula que não é partícula)
  e nome curto dentro de dois nomes que não se contêm ("Johann Bach" entre
  Johann Sebastian e Johann Christian) não se juntam a nada. Canônico: o nome de
  catálogo, senão o nome de 2+ palavras mais curto. Vale no grafo
  (`ProjectMind` → `spoken_by(..., aliases)`) e no `author` de `/positions` e
  `/debate` (`NameAliases`, `infrastructure/persistence/postgres/repositories/
  name_aliases.py`: recalcula só quando muda `count(*), max(id)` das
  afirmações nomeadas — um nome novo é unificado na próxima leitura, sem
  job). O `speaker_name` das afirmações devolvidas fica como gravado.
  Tradução de nome ("Plato" × "Platão") fica de fora.
- **Corte da Fase 3:** concordância humana ≥ 80% numa amostra de 40 relações
  (`tools/audit_relations.py`, planilhas em `tests/gold/relations/`).
  **Atingido em 2026-11-25** com o `r3`: 711 pares, 268 relações, 40/40 de
  acordo na leitura humana (a do Claude, feita antes: 34 certas, 2 erradas,
  4 discutíveis). O `r2` ficava em 81,6%. O erro que sobra é o equívoco de
  termo — "intuição" em Kant e em Steiner lida como a mesma pergunta. Ver
  `docs/medicoes/2026-11-25-relacoes.txt`.

## O crescimento (Fases 1 a 4)

Spec: `docs/superpowers/specs/2026-11-28-crescimento-autonomo-design.md`;
planos `docs/superpowers/plans/2026-11-28-crescimento-fase-1-medida.md`,
`docs/superpowers/plans/2026-11-28-crescimento-fase-2-livro.md` (as decisões
R1–R11 e D-a…D-j), `docs/superpowers/plans/2026-11-28-crescimento-fase-3-ajuste.md`
(T1–T8 e E-a…E-p) e `docs/superpowers/plans/2026-11-28-crescimento-fase-4-propostas.md`
(U1–U7 e P-a…P-p). A Fase 4 **fecha o que o ajuste consertou, propõe o que
nada consertou, guarda um diário de cada ciclo e herda livros de outra
versão** (ver "Fase 4: propostas, diário e herança" abaixo). A Fase 3
**ajusta a busca** para as lacunas que livro
nenhum fechou (ver "Fase 3: o ajuste da busca" abaixo). A Fase 1 **mede**: registra cada busca,
junta o aviso de quem buscou e o veredito de um juiz LLM, e agrupa as buscas
ruins em lacunas (`gap`). A Fase 2 **age sobre as lacunas**: diagnostica cada
uma (`missing` × `misranked`), acha e enfileira o ingest de um livro para as
`missing` (ou, sem demanda, de um livro citado ou para uma pergunta
inventada), confere depois do ingest se a lacuna fechou e completa a mente dos
livros novos num job à parte — dentro de um limite diário de livros e de um
orçamento de LLM único por ciclo. D1 continua valendo: `GET /search` nunca
chama modelo; juiz, bibliotecário, inventor e redator só rodam dentro de jobs.

### Fase 1: a medida

- **Origens de busca** (`domain.growth.records.SEARCH_ORIGINS`): `api` (uma
  `GET /search`), `backlog` (a fila herdada), `invented` (pergunta do
  inventor), `request` (a descrição de um `POST /growth/requests`, buscada uma
  vez como linha de base), `rerun` (a re-execução que confere uma lacuna,
  com `params.of` apontando para a busca original), `tune` (o juízo do
  ajuste da Fase 3, E-e) e `analysis` (o juízo da análise das lacunas). **Só `api` e `backlog`
  alimentam a amostra do juiz e o agrupamento** (`TRAFFIC_ORIGINS`,
  `SearchLogRepository.to_judge`/`bad_unassigned`): as outras cinco são buscas
  dos próprios jobs e nunca viram lacuna pelo agrupamento. Toda linha de
  `search_log` grava também `config_version`, a versão de `search_config`
  sob a qual a busca rodou (`NULL` quando o leitor caiu nas settings).
- **O que se grava por busca.** `RecordSearch` (`application/growth`) grava
  `search_log` (pergunta, `question_norm`, parâmetros, `took_ms`, status HTTP,
  `origin`) e um `search_hit` por passagem devolvida
  (rank, livro, `path`, score, título — os hits num `executemany` só).
  `GET /search` devolve `search_id`; se gravar falhar vira linha de log e
  `search_id: null` — o log nunca quebra nem atrasa a busca: espera no máximo
  1 s por uma conexão do pool e grava sob `SET LOCAL statement_timeout =
  '1s'`. Uma busca 503 também é gravada (status 503). `question_norm` é
  `normalise_question` (NFKC, casefold, espaços colapsados, **sem a pontuação
  final** `?!.…`): "O que é a ética?" e "O que é a ética" são uma pergunta.
- **O aviso de quem buscou.** `POST /search/{search_id}/feedback` com
  `{"verdict": "useless"|"partial"|"useful", "reason": "", "passages":
  [{"book_id": 2680, "path": "2.1.p3"}]}` — `reason` até 2000 caracteres,
  `passages` até 50, opcionais; 404 se o `search_id` não existe, 422 fora de
  `1..2**63-1`. **Uma passagem é livro e `path`** (`passage_key`, o mesmo
  `"<book_id>:<path>"` de `Fragment.key`): o `path` sozinho se repete entre
  livros. Grava `search_feedback` e `search_feedback_passage`. **O aviso do
  cliente vence o juiz** (`domain.growth.gaps.search_is_bad`): com aviso, a
  busca é ruim se for `useless` ou `partial`; sem aviso, se o juiz disse
  `unserved` ou `partial`. Aviso numa busca 503 é aceito e gravado, mas
  **nunca vira lacuna**: 503 diz que o acervo estava quebrado, não que lhe
  falta a resposta (o contrato 503).
- **O juiz `j1`** (`infrastructure/growth/llm_relevance_judge.py`,
  `PROMPT_VERSION = "j1"`, exemplos inventados). Recebe a pergunta e o texto
  inteiro das passagens e dá um veredito por passagem (`relevant`/`partial`/
  `irrelevant`) e um da busca: `served` se alguma passagem é `relevant`;
  `partial` se nenhuma é e a melhor é `partial`; `unserved` no resto. Cada
  passagem vai com o cabeçalho `=== passage=<book_id>:<path> book=<título>`, a
  resposta devolve essa chave em `path`, e `search_judgement_passage` guarda
  `(judgement_id, book_id, path)`: duas passagens de mesmo `path` em livros
  diferentes têm dois vereditos. **O
  critério é responder ao que foi perguntado, não ser do mesmo assunto**: para
  uma afirmação a conferir, só conta a passagem que a sustenta ou a refuta.
  Busca sem passagem (ou sem texto no Postgres) é `unserved` **por regra**, sem
  chamar modelo (`provider` = `rule`). Mesma disciplina de cota da anotação:
  `LLMAuthError`/`LLMUsageLimitError` viram `AnnotatorUnavailable` e param o
  job com o progresso gravado; outra falha conta e segue; 3 seguidas também
  param; nenhum retry. Retomada por `(search_id, prompt_version)`.
- **A fila herdada.** `ImportBacklog` lê `dados/unanswered_questions.txt` e
  `dados/respostas_ruins.jsonl`, passa cada pergunta pela busca real e grava
  como `origin=backlog`. **Importa uma vez só** (spec 6.3): enquanto o
  `search_log` da versão não tem nenhuma busca `backlog`
  (`SearchLog.has_backlog`); depois a etapa 1 grava `{"imported": 0,
  "skipped": 0, "already_imported": true}` sem abrir os arquivos. Linhas que
  forem acrescentadas a `unanswered_questions.txt` depois (todas as versões
  escrevem nele) **não são importadas**: o aviso do cliente as substitui.
  Dentro da importação, pergunta já respondida (status 200) com essa origem é
  pulada sem tocar a busca; uma pergunta cuja busca levanta conta em `failed`
  e o laço segue (`JobCancelled` sobe).
- **O agrupamento.** `GroupGaps` codifica a pergunta de cada busca ruim (só
  status 200) com o BGE-M3 e a junta à lacuna aberta mais próxima se o cosseno
  do centroide for ≥ `gap_merge_score`; senão abre uma nova. Uma busca
  pertence a no máximo uma lacuna. Estados: `open`, `diagnosed`, `closed`,
  `stuck`; o agrupamento só cria `open` (origem `demand`) e junta a qualquer
  lacuna `open`, `diagnosed` ou `stuck` — juntar a uma `stuck` a reabre (ver
  "Fechamento" abaixo). **0,80 é compromisso, não calibração**
  (`tools/calibrate_gaps.py`, `docs/medicoes/2026-11-28-calibracao-lacunas.txt`):
  sobre as 84 `query` de `respostas_ruins.jsonl`, nenhum corte de 0,40 a 0,90
  põe as 19 da ética numa lacuna só sem misturar temas — são subperguntas do
  agente (cosseno mediano 0,47 entre elas), não paráfrases. De 0,74 a 0,90 não
  há mistura real; 0,80 fica a três passos da primeira. Recalibrar com
  perguntas `origin=api` que receberem aviso.
- **O relógio** (`presentation/api/growth_clock.py`) só roda no processo dono
  do worker lock (um standby não tem relógio). A cada minuto lê os ajustes:
  **`enabled` é `false` por padrão** (opt-in) e, ligado, só começa o ciclo do dia
  quando `HH:MM` local ≥ `daily_at` — compara texto zero-padded, então o ciclo
  nunca começa antes desse minuto, e depois dele, no primeiro tick. O dia é
  reservado em `growth_run` antes do enfileiramento (a reserva é o lock: um
  restart depois da hora não repete). **Dia reservado e não enfileirado:** se o
  enqueue falha, a linha fica com `job_id = ''` (sentinela) e o dia continua
  tomado; `POST /growth/run` é a saída manual.
### Fase 2: o livro

- **O `growth_cycle`** (`RunGrowthCycle`, `application/growth/run_cycle.py`, um
  job no mesmo worker, **sete etapas** numa constante só, `run_cycle.STAGES`:
  `1/7 import backlog`, `2/7 judge sample`, `3/7 group gaps`, `4/7 diagnose`,
  `5/7 grow`, `6/7 tune`, `7/7 close and propose` — a etapa 6 é da Fase 3, a 7
  da Fase 4). Os ajustes são lidos uma vez no começo; uma mudança durante o
  ciclo vale para o próximo. O resultado:
  `{"cycle": n, "backlog": {imported, skipped, failed}, "judge": {judged,
  failed, served, partial, unserved}, "gaps": {assigned, created, opened,
  reopened}, "diagnose": {diagnosed, missing, misranked, failed, diagnoses,
  reserved?}, "grow": {swept, resumed, rechecked, closed, deferred_out, launched,
  no_candidate, failed, citation, invented, awaiting_tune, incomplete_books},
  "tune": {...} (ver Fase 3), "close": {...} (ver Fase 4), "budget": {limit,
  used}, "analysis_job_id", "mind_job_id"}` (com a fila já importada, `backlog` é
  `{imported: 0, skipped: 0, already_imported: true}`; `opened`/`reopened`,
  `diagnoses` (`[[gap_id, diagnosis], …]`) e `closed` são os ids que o diário
  lê, P-k). **Uma etapa que não
  rodou não tem chave**: quando uma das cinco primeiras devolve `budget_exhausted: true`, o
  ciclo grava `"note": "budget exhausted"` e não roda as seguintes — **salvo a
  `6/7 tune` e a `7/7 close and propose`, que rodam sempre** (P-b). A 6 roda
  com o juízo desligado (`tune_judge_calls = 0`
  só naquela execução): mede, aceita ou rejeita com o que já está julgado e
  não começa reconferência (`budget.remaining() == 0`); a 7 grava as linhas de
  proposta (sem LLM) e o diário, e os reruns e o redator acham o orçamento
  vazio e não rodam (linhas `drafted=false`). O último
  ato, com orçamento ou sem, é enfileirar os **seguidores**
  (`queue_followers`): um `gap_analysis` e depois um `growth_mind` — na FIFO a
  análise, de orçamento limitado, roda antes da mente, que não tem teto; cada
  um só se não houver um igual na fila, e **`analysis_job_id`/`mind_job_id`
  faltam quando já havia** (não se enfileira outro). **Parada por cota em
  qualquer etapa** (`QuotaExhausted`): o ciclo grava o diário da etapa, o
  `budget` e `"note": "quota exhausted"` no resultado, enfileira os
  seguidores (um erro ao enfileirar vira log, nunca esconde a cota) e relança;
  o job termina `quota_exhausted` com esse resultado parcial e é retomado
  pelo painel ou pela rota. Cancelamento e outro `AnnotatorUnavailable`
  (login, "3 seguidas") falham o job sem enfileirar nada — salvo durante a
  etapa 7: ela termina com `unavailable`, o ciclo grava o diário dela e
  enfileira os seguidores, e **depois** falha o job (`QuotaExhausted` se foi a
  cota, `AnnotatorUnavailable` se não), com tudo o que foi feito gravado. A amostra do juiz
  é `min(judge_sample, max_llm_calls)`, das buscas `api`/`backlog` das
  últimas 24 h.
- **Diagnóstico (`4/7 diagnose`, `DiagnoseGaps`).** Cada lacuna `open`: até
  `diagnose_questions` (3) perguntas. Para cada uma, um **pool largo** de
  passagens que a busca original não mostrou (o top-8 dela,
  `ORIGINAL_TOP`): a busca fundida cortada em 50 (`WIDE_FUSED_TOP`) e depois a
  de cada livro do acervo (filtro `book`) cortada em 8 (`WIDE_PER_BOOK_TOP`),
  sem repetir `(book_id, path)`, até 24 (`MAX_JUDGED_PASSAGES`), na ordem do
  rank fundido e depois do rank dentro do livro (`domain.growth.gaps.wide_pool`).
  Uma passagem `relevant` ⇒ `misranked` (o acervo tinha a resposta e a busca a
  enterrou: fica `diagnosed`, fora da fila de livros, para o ajuste da Fase 3);
  nenhuma depois de todas as perguntas ⇒ `missing` (entra na fila). Um juízo
  por pergunta (gasta do orçamento como `judge`); pool vazio não chama o juiz.
  **As buscas do diagnóstico não são gravadas** em `search_log` (R4):
  chamam o `SearchAcervo` direto, sem `RecordSearch`, e os vereditos ficam em
  `gap.evidence` (`{"relevant": [...], "questions": [search_id...]}`).
  **A reserva da etapa 5** (`GROW_RESERVE = 15`,
  `application/growth/diagnose_gaps.py`): antes de cada juízo, se o orçamento
  do ciclo tem `GROW_RESERVE` chamadas ou menos sobrando, o diagnóstico para,
  deixa a lacuna da vez `open` e devolve `"reserved": true` — **não**
  `budget_exhausted`, então o ciclo segue para `5/7 grow`, que pode gastar a
  reserva (pedido do usuário, conferência adiada, bibliotecário). Com o
  orçamento já na reserva ao começar, não diagnostica nada. Sem isso, uma fila
  de lacunas abertas consumia o orçamento inteiro e a etapa 5 nunca rodava.
- **Busca quebrada** (`application/growth/search_and_judge.py`). Uma regra só
  dentro de `application/growth`, `search_is_broken`: toda estratégia
  configurada avisou e nenhuma passagem voltou — a mesma do contrato 503 de
  `GET /search`. Diz que o acervo está doente, não que lhe falta a resposta,
  então **nunca vira evidência sobre uma lacuna**: o diagnóstico deixa a lacuna
  `open` (conta em `failed`, nenhum juízo gasto) e ela é diagnosticada no
  próximo ciclo; a conferência devolve `deferred`; a importação e as perguntas
  inventadas gravam a busca como 503 e não a julgam. `SearchAndJudge` é a
  sequência busca → grava (com a origem do chamador) → relê → julga → grava o
  veredito, usada pela conferência (`rerun`) e pelo inventor (`invented`).
- **O bibliotecário `l1`** (`infrastructure/growth/llm_librarian.py`,
  `PROMPT_VERSION = "l1"`, exemplos inventados). `terms(questions)`: até 6
  termos de busca no catálogo do Gutenberg (título, sobrenome ou assunto, 1–5
  palavras; uma obra nomeada na pergunta vem primeiro), cada um com até 80
  caracteres, sem repetição. `ChooseBook.shortlist` busca cada termo pelo
  `discover` do Gutendex (com o cache em disco, `GutendexFinder`) e monta os
  candidatos: só livro com formato HTML (o único que o parser lê), fora os
  ingeridos, os já tentados para a lacuna (fora as tentativas `error`, que
  são transitórias), **os de ingest que falhou por causa do livro para
  qualquer lacuna** (D-g, `GrowthBooks.failed_books`: a recusa de cobertura se
  repetiria; também o livro cujo **ingest falhou de forma transitória em 3
  dias distintos** (data local, qualquer lacuna — `failed_books_of` e
  `MAX_TRANSIENT_ERRORS`, `domain.growth.books`): uma queda só, por mais
  tentativas que termine, é um dia, e `error` por cancelamento à mão,
  ingest que não terminou ou followup perdido nunca conta) e os que uma
  tentativa viva de qualquer lacuna ainda está trazendo (`GrowthBooks.pending_books`), ordenados por quantos termos os
  acharam e depois `download_count`; os 10 primeiros vão a
  `choose(questions, candidates)`, que devolve `book_id` e uma linha de motivo. **Um candidato só é escolhido sem
  chamar o modelo** (`reason = "only candidate"`, D-f); um `book_id` fora da
  lista é `ValueError` e a lacuna é pulada no ciclo, nada ingerido. Provider e
  modelo próprios (`librarian_provider`/`librarian_model`, vazio herda).
- **Uma queda do Gutendex nunca grava estado permanente.** `shortlist`
  devolve `Shortlist(candidates, matched, failed_terms)`: o termo cuja busca
  levantou conta em `failed_terms`. Lista vazia com algum termo falhado **não
  gasta tentativa** (não é `no_candidate`: a lacuna espera o próximo ciclo);
  a busca de um autor citado que falhou conta em `failed` e o autor é tentado
  de novo no próximo ciclo (nunca vai para `growth_author_skip`, que só
  recebe autor com zero resultados de verdade). Falhas do buscador **não
  contam na sequência de 3 falhas seguidas do bibliotecário** (que para o job
  como `AnnotatorUnavailable`): dizem do Gutendex, não do modelo. Custo
  aceito: um termo que sempre levanta mantém a lacuna ou o autor em retentativa.
  O mesmo vale para o ingest: um HTML que não baixou (`HTML unavailable`, o
  que uma queda levanta) termina a tentativa `error`, nunca `failed` (ver o
  par `ingest` + `growth_followup` abaixo), então o livro não entra em
  `failed_books` e nenhum candidato é queimado durante a queda — salvo um
  ingest que falha assim em 3 dias distintos (acima): uma fonte que nunca
  responde por aquele livro, não uma queda.
- **`5/7 grow`** (`GrowBooks`), cada passo lendo o que o anterior deixou:
  0. **followups perdidos, depois conferências adiadas** (D-h). Tentativa
     `pending` com ingest e followup já terminados (o followup cancelado à
     mão ou falhado, `GrowthBooks.orphans`) ganha um `growth_followup` novo
     com os params do perdido (`LaunchIngest.follow_again`), no máximo
     `MAX_SWEEPS = 3` vezes (`growth_attempt.sweeps`), depois termina `error`
     (`followup lost 3 times`); o resultado conta `swept`. **Um followup
     parado por cota não é perdido:** é retomado pelo mesmo id
     (`LaunchIngest.resume_followup`, `JobStore.resume`), sem followup novo e
     sem contar em `sweeps` (conta em `resumed`) — a única retomada
     automática; um segundo resume (o do painel) é 409, então nunca há dois
     followups para uma tentativa. Todo ciclo que o acha parado o retoma, sem
     olhar a hora de volta (sem custo: com a cota fora ele para na primeira
     chamada).
     Um ingest que terminou `quota_exhausted` é, para o followup, falha
     transitória (`error`, `ingest stopped by quota`, sem cadeia). Depois, toda
     tentativa `completed` com `checked = false` é conferida de novo antes de
     escolher livro; lacuna ainda aberta depois disso continua `open`, mesmo
     em `max_book_attempts` (só a etapa 6 faz `stuck`); **lacuna cuja conferência foi adiada de novo não
     recebe livro novo neste ciclo** (o livro que já entrou pode fechá-la),
     salvo na terceira vez (`growth_attempt.deferrals`, `MAX_DEFERRALS`;
     só conta o adiamento por re-execução quebrada ou por falha do juiz que
     não é cota — orçamento esgotado e `AnnotatorUnavailable` não contam,
     `check_attempt(..., count_deferral=False)`): a tentativa é conferida
     `deferred_out`, sai de `unchecked()`, a lacuna vai para `deferred_out`
     no resultado e pode receber livro — sem ser assentada (um acervo
     quebrado não diz nada da lacuna), e só abaixo de `max_book_attempts`;
  1. **vagas**: `daily_limit` menos os livros de crescimento de hoje menos os
     ingests de crescimento ainda pendentes (`pending_counted`, inclusive o
     ingest concluído que espera o seu followup);
  2. **demanda**: cada lacuna da fila (`GapStore.queue`: `diagnosed` +
     `missing`, na ordem de prioridade) recebe termos, lista e escolha; lacuna
     com tentativa pendente é pulada, e **lacuna com `book_attempts >=
     max_book_attempts` nunca recebe livro** (espera a etapa `6/7 tune`; a
     `missing` nesse limite sem ajuste depois da última tentativa de livro,
     `tuned_after_book` falso, vai para `awaiting_tune` no resultado, E-j);
     **lacuna do usuário não ocupa vaga**. Sem candidato a tentativa é gasta
     e a lacuna fica `open`, também no limite. O resultado traz
     `incomplete_books`: livros de crescimento cuja ingestão não terminou
     `completed` (continuam excluídos como candidatos; ficam fora da medida e
     do diagnóstico até terminar);
  3. **citação** (6.7.1), só com vaga sobrando e nenhum livro contado lançado;
  4. **inventor** (6.7.2), quando a citação não rendeu nada ou a cada
     `invent_every` ciclos (`growth_state(cycles, last_invented)`, D-i). Uma
     falha que não é cota, orçamento nem cancelamento (resposta malformada,
     erro de banco) vira `invented = {"failed": "<erro>"}`, vai para o log e o
     ciclo segue; `last_invented` é gravado mesmo assim, para um inventor
     quebrado não tentar de novo a cada ciclo.
  Nada é ingerido dentro do job: `LaunchIngest` grava a tentativa
  (`growth_attempt`, com a lista de candidatos e as perguntas) e enfileira o
  par abaixo. **Sem candidato gasta uma tentativa** (D-c, `state =
  'no_candidate'`), para que uma lacuna que o Gutendex não tem não gire para
  sempre.
- **O par `ingest` + `growth_followup`** (R2). O `ingest` vai com `params =
  {origin: growth|user, annotate: false (crescimento) / true (usuário), gap_id,
  attempt_id}`; o handler só passa `annotate=False` quando
  `params["annotate"] is False`. Logo depois, um `growth_followup` com
  `{ingest_job_id, attempt_id, cycle_id, waits, chain}`. **FIFO basta**: o
  worker é um só e `claim_next` ordena por `created_at`, então o followup roda
  depois do seu ingest. `GrowthFollowup` (`application/growth/followup.py`,
  etapa `1/1 follow up`) lê o estado terminal do ingest:
  - `completed`: livro gravado em `growth_book` e contado na lacuna, **depois**
    tentativa `completed` (um restart no meio roda o followup de novo: o
    `growth_book` é `ON CONFLICT DO NOTHING` e `add_book_attempt(gap_id,
    attempt_id)` conta a tentativa uma vez só, `growth_attempt.counted` na
    mesma transação), e a lacuna conferida; ainda aberta, é assentada. Livro do usuário cuja etapa 7 teve
    fragmentos falhados entra `pending`, não `annotated` (a regra do
    `growth_mind`). **Ingest `skipped`** é D-j (o livro entrou por outro
    caminho: tentativa `completed` sem `growth_book`, sem `add_book_attempt`,
    e a conferência roda mesmo assim, porque o livro está no acervo e pode
    fechar a lacuna) **só quando `growth_attempt.preexisting`** — o
    `LaunchIngest` grava se o `ingestion` do livro já estava `completed` no
    lançamento. Sem isso, é este ingest terminando depois de um restart (o
    livro fica `completed` antes da etapa 6, e o ingest re-enfileirado pula):
    tratado como `completed`, com `growth_book`, tentativa contada e mente
    `pending`;
  - `failed` **por causa do livro** (`domain.growth.books.failed_attempt_state`,
    a única classificação, sobre o `job.error`: `InsufficientCoverage` —
    `coverage N% below M%` — ou o `ValueError` `has no indexable fragments`):
    tentativa `failed`, o livro entra em `failed_books`, e o próximo candidato
    da mesma lista vai a `choose` e ganha o seu `ingest`+`growth_followup`, no
    máximo `MAX_CHAIN = 3` vezes seguidas, do orçamento do mesmo ciclo; um
    ingest que falhou não conta no limite;
  - `failed` por qualquer outra coisa (rede, Gutendex, Qdrant, Postgres):
    tentativa `error` (estado transitório, vocabulário `attempt_state`), fora
    de `failed_books` e de `tried_for_gap`, **sem cadeia** (o próximo
    candidato falharia igual agora), e a lacuna continua elegível no próximo
    ciclo. **Quando lança essa cadeia, o followup enfileira também um
    `growth_mind` se nenhum estiver na fila** (P8) — se o `growth_mind` do
    ciclo ainda está na fila, ele está à frente do ingest encadeado na FIFO, e
    a mente desse livro espera o ciclo do dia seguinte;
  - não terminal (um restart re-enfileirou o ingest atrás dele): o followup se
    re-enfileira, no máximo `MAX_FOLLOWUP_WAITS = 3` vezes, e depois marca a
    tentativa `error` (`ingest did not finish`). `attach_jobs` com string
    vazia deixa a coluna como está, então o id do ingest nunca se perde;
  - `cancelled`: tentativa `error` (quem cancelou decidiu sobre esta
    execução, não sobre o livro), nada segue.
  Nada roda contra um livro cujo ingest não terminou `completed`. **O
  followup é idempotente**: com a tentativa já fora de `pending` (um
  `requeue_running` o rodou de novo depois de um restart) ele devolve
  `{"attempt": id, "note": "already followed"}` e não faz nada — nem um
  segundo `add_book_attempt`, nem uma segunda cadeia. Uma tentativa
  `completed` que ficou sem conferência é o passo 0 do próximo ciclo.
- **Fechamento, `stuck`, reabertura, prioridade** (6.4). `CheckGap`
  re-executa as perguntas distintas da lacuna (gravadas como `rerun`, com
  `params.of` = a busca original) e as rejulga; pergunta com aviso `useful` do
  cliente conta como `served` sem re-execução. **Maioria `served` ⇒ `closed`**
  (`closure_outcome`; o laço para assim que a maioria se decide). `deferred` —
  orçamento esgotado, uma re-execução quebrada ou vereditos de menos para
  decidir — deixa a tentativa `checked = false` para o passo 0 do próximo
  ciclo. **Uma conferência nunca faz `stuck`** (não há mais
  `CheckGap.settle`): lacuna ainda aberta com `book_attempts >=
  max_book_attempts` fica `open`, e só a etapa `6/7 tune` a assenta, depois de
  um ajuste que rodou **depois da última tentativa de livro** — o ajuste no
  acervo que esse livro deixou (T5, ver Fase 3). `POST /growth/gaps/{id}/reopen` reabre uma `stuck` ou `closed`
  (409 em outro estado); uma pergunta ruim nova que o agrupamento junta a uma
  `stuck` também a reabre — **só tráfego** (`demand`): uma pergunta inventada
  nunca cai numa lacuna `stuck` (`GroupGaps.place(origin="invented")` tira
  as `stuck` dos centroides, `GapCentroid.state`), para o inventor não zerar
  as tentativas dela. **Reabrir zera `book_attempts`** (D-e) — e
  `tune_attempts`, `rechecked_config`, `last_book_at`, `last_tune_at` e a
  marca `(tune_counted_config, tune_counted_day)` (Fase 3) —, limpa
  `evidence` e `diagnosed_at` e volta a lacuna a `open` (a do usuário, a
  `diagnosed`/`missing`, com `diagnosed_at` de agora); os livros já tentados
  continuam excluídos. Prioridade da fila (`gap_priority`): as do
  usuário primeiro, depois mais perguntas distintas, depois ter aviso de
  cliente, depois a mais antiga.
- **Citações e o inventor `q1`** (R6). Sem demanda: os autores citados
  (`claim.speaker = 'quoted'`, `speaker_name` contado e unificado por
  `unify_names`), menos os autores de catálogo do acervo e os de
  `growth_author_skip`, os mais citados primeiro, até 5 por ciclo; busca por
  autor no buscador (`by_author`, `same_thinker`), e o bibliotecário escolhe a
  obra a partir das citações. Autor com zero resultados vai para
  `growth_author_skip`. O livro vem com origem `citation` e sem lacuna. O
  inventor (`infrastructure/growth/llm_question_inventor.py`, `PROMPT_VERSION
  = "q1"`, exemplos inventados) lê uma linha por livro do catálogo e inventa
  `invent_count` perguntas que o acervo provavelmente não responde; cada uma
  passa pela busca real (`origin = invented`) e pelo juiz, e **só as
  `unserved` viram lacuna** (`gap.origin = 'invented'`), que segue o caminho
  normal (diagnóstico, depois livro).
- **`growth_mind`** (`GrowMind`, `application/growth/grow_mind.py`, quatro
  etapas: `1/4 resolve concepts`, `2/4 relate`, `3/4 project mind`, `4/4
  annotate`) — a mente de **todo livro** `completed` do acervo, não só dos que
  o crescimento trouxe (spec `docs/superpowers/specs/2026-12-10-analise-de-lacunas-e-mente-completa-design.md`,
  6.2). A fase de cada livro mora em **`book_mind(book_id, phase, updated_at)`**,
  a única fonte (`growth_book.mind_phase` fica, sem ser lida nem escrita, salvo
  uma vez pela semeadura). Ela anda `pending → annotated → related →
  projected` e é gravada assim que alcançada. **Ordem de um run**, para que uma
  parada por cota no meio da anotação nunca deixe livros parados em
  `annotated`: primeiro termina o que está perto — resolve conceitos **uma
  vez** se há livro `annotated`, relaciona cada `annotated`, projeta o grafo
  **uma vez** se há `related` —, por último anota os `pending`, na ordem de
  `GrowthBooks.mind_pending()`: livros do crescimento primeiro, depois pelos
  fragmentos que **faltam** anotar — elegíveis (a regra do `AnnotateBook`)
  sem linha `ok` na versão atual do prompt —, do menor para o maior.
  **Um run não leva mais um livro `pending` a `projected`**: o anotado hoje é
  terminado pelo run seguinte (numa versão com o relógio parado, herdados e
  livros de crescimento ficam em `annotated` até outro `growth_mind`). **A
  janela de tempo** (`mind_max_minutes`, padrão 240, 0 = sem limite, lida no
  começo do job) é conferida **entre livros**, nos laços de relacionar e de
  anotar, nunca no meio de um: um livro grande pode passar do tempo. Vencida,
  o run para ali — nada mais é projetado nem anotado —, devolve `"time_box":
  true` e termina `completed`; as quatro etapas abrem e fecham assim mesmo.
  Resultado: `annotated` (os livros que a etapa de relacionar leu), `related`
  (os que a projeção leu), `projected`, `moved` (o que o diário lê; os
  anotados neste run estão em `moved["annotated"]`), `failed`, `missing`. Livro com fragmentos falhados fica `pending` (e com pares falhados na
  relação, `annotated`), com a contagem em `failed` (`{book_id: "3 fragments
  failed"}`); Neo4j fora deixa os livros `related`. `mind_pending` só lê
  livros com `book_mind` e ingestão `completed` (os dois caem em cascata com
  o livro), então `missing` fica quase sempre vazio. `AnnotatorUnavailable`
  (e a `QuotaExhausted`, que termina o job `quota_exhausted`) sobe com o
  feito em `partial`, `JobCancelled` sobe sem nada (o handler guarda o
  `moved` para o diário); outro erro vai para `failed`. Sem teto
  próprio de orçamento LLM.
  - **Quem grava `book_mind`.** `acervo infra start` (`provision()`,
    `GrowthBookRepository.seed_minds()`) insere todo livro com ingestão
    `completed` que falta, com a fase de `growth_book` quando existe, senão
    `pending` (nota `book mind: seeded N books`); `pending` para um livro já
    anotado é barato — a anotação pula pela identidade, a relação pela
    impressão. O `IngestBook` chama `on_completed` (no container,
    `growth_books.mind_ingested`) **duas vezes**: `(id, False)` ao marcar
    `completed` (→ `pending`, sempre: todo ingest que não pulou reescreveu o
    texto) e `(id, True)` depois de uma etapa 7 sem fragmento falhado (→
    `annotated`) — assim um restart nas etapas 6–7, que faz o ingest
    re-enfileirado pular, não deixa livro sem linha. Falha do callback vira
    log, nunca falha o ingest; um `skip` não chama. `record_book` (o
    followup, a herança) só escreve se o livro já está em `book` e só move
    uma linha `pending`. Livro do usuário já chega `annotated` (a etapa 7 do
    ingest dele rodou).
- **Orçamento por ciclo, persistido** (R7, D-a, D-b). Um contador só,
  `max_llm_calls`, chaveado pelo id do job do ciclo em `growth_llm_call(cycle_id,
  role, calls)`, `role ∈ judge|librarian|inventor|writer` (vocabulário
  `llm_role`; `writer` é o redator de propostas da Fase 4) — o ciclo e os followups
  que ele enfileirou (que chamam juiz e bibliotecário depois do ciclo
  terminar) gastam do mesmo, e um restart não o zera. O número do ciclo também
é fixado pelo id do job (`GrowthLedger.cycle_number`, tabela
`growth_cycle_number`): um ciclo retomado por `POST /jobs/{id}/resume`
continua com o seu número e o saldo do seu orçamento. Ordem de consumo: o juiz
  da amostra primeiro, depois diagnóstico (até a reserva `GROW_RESERVE`),
  bibliotecário, inventor, o juízo do ajuste e, por último, na etapa 7, os
  reruns (juiz) e o redator.
  `LlmBudget.spend` recusa antes de gravar; esgotar não é exceção para o job:
  cada caso de uso captura `BudgetExhausted`, para o laço e devolve
  `"budget_exhausted": true`. Juízo por regra (busca sem passagem) e escolha
  de candidato único não gastam. Provider/model por papel: `judge_*`,
  `librarian_*`, `inventor_*`, `writer_*`, vazio herda.
- **`daily_limit` e o que conta** (R3). O limite conta as linhas de
  `growth_book(book_id, origin, gap_id, attempt_id, completed_day,
  mind_phase)` com `origin <> 'user'` e `completed_day` = hoje (data local),
  **mais** os ingests de crescimento ainda pendentes (tentativa `pending` cujo
  ingest **ou** followup — o último que `attach_jobs` gravou — está `queued`
  ou `running`: um ingest concluído que espera o seu followup ainda conta; um
  cujo followup foi cancelado à mão não conta e é varrido no passo 0): um `POST /growth/run` e o ciclo do relógio no
  mesmo dia não passam do limite. O mesmo critério de "viva" vale para
  `has_pending` e `pending_books`. `origin ∈ demand|citation|invented|user`.
  O livro do usuário não conta, nem um ingest que falhou, nem um `skipped`.
- **`POST /growth/requests`** (R10, `RequestBook`). `{"description": str
  (3–2000), "run_now": bool}` busca a descrição uma vez (`origin = request`,
  a linha de base) e cria uma lacuna de origem `user` já `diagnosed` como
  `missing` — prioridade máxima, sem diagnóstico. Uma busca de base quebrada
  (`search_is_broken`) é gravada como 503 e a lacuna é criada assim mesmo (a
  palavra do usuário é o diagnóstico). 201 `{gap_id, job_id}`;
  `run_now` enfileira um `growth_cycle` (`job_id`, senão `null`). 422 sem
  letra nem dígito; 503 se a busca não pôde ser gravada. O livro ingerido para
  ela tem origem `user`: **não conta no limite e a etapa 7 roda** (anotado no
  próprio ingest).
- **Decisões deste plano** (D-a…D-j, texto inteiro no plano): D-a orçamento
  persistido por ciclo em `growth_llm_call`; D-b esgotar não é exceção, a
  etapa devolve `budget_exhausted` e o ciclo ainda enfileira o
  `growth_mind` (hoje, os dois seguidores); D-c sem candidato gasta uma tentativa (`no_candidate`); D-d
  origens `invented`, `request`, `rerun`, só `api`/`backlog` alimentam
  juiz e agrupamento; D-e reabrir zera `book_attempts`, tentados continuam
  excluídos; D-f candidato único sem chamar o modelo; D-g livro com ingest
  falhado **por causa dele** excluído para todas as lacunas (falha
  transitória é `error` e não exclui); D-h conferência adiada
  (`checked = false`) refeita no passo 0 do próximo ciclo; D-i cadência do
  inventor em `growth_state`; D-j ingest `skipped` de um livro que já estava
  no acervo no lançamento (`preexisting`) termina a tentativa `completed` sem
  `growth_book`.

### Fase 3: o ajuste da busca

- **A configuração da busca é dado, versionado** (`search_config(version,
  params, created_at, origin, active, measures, activated_at)`, origem
  `env|growth|user` por FK em `search_config_origin`, no máximo uma linha
  `active` — índice único parcial). `params` = `SearchParams`
  (`domain/retrieval/search_config.py`): `strategies`, `weights`, `rrf_k`,
  `sparse_min_top_score`, `rerank_candidates`; faixas validadas
  (`SearchParams.validate`: estratégias não vazias de `dense|sparse|lexical`,
  sem repetir; peso 0..10, só para estratégia conhecida — `POST /search/config`
  com peso de nome desconhecido é 422; `rrf_k` 1..1000; piso 0..1; candidatos 1..200).
  **Versão 1** = as settings do ambiente (`env_search_params`), gravada pelo
  `acervo infra start` (`provision` imprime `search config: version 1 active
  (env)`) e, preguiçosamente, pelo leitor quando a tabela está vazia
  (`SearchConfigRepository.ensure_initial`, sob `LOCK TABLE`). Depois disso as
  variáveis de ambiente não mudam mais a busca: só semeiam a versão 1.
- **O leitor** (`ActiveSearchConfig`, `application/retrieval/active_config.py`,
  E-l). Cache em memória com **TTL de 30 s**; a leitura do banco espera no
  máximo 1 s por conexão (`connect(timeout=1.0)`); quem já tem um valor em
  cache não espera um refresh em curso (lê o velho). Sem nada lido ainda
  (tabela ausente, banco fora desde a subida) ⇒ um aviso por TTL e as
  **settings do processo, sem versão** (`config_version` `NULL`). Uma leitura
  que falha **depois** de uma que deu certo mantém a última versão boa (params
  e versão), loga e tenta de novo em 5 s (`back_off`): uma falha só nunca troca
  a configuração gravada pelas settings por um TTL inteiro. A busca nunca falha
  por isso. `activate` e um
  ajuste aceito chamam `invalidate()` no próprio processo; outro processo da
  mesma versão vê a troca em até um TTL. `SearchAcervo.resolve()` aplica a
  ativa (estratégias por `strategy_factory`, pesos, `rrf_k`, piso do esparso,
  `rerank_candidates`) e carrega `config_version`. **O piso do esparso mora no
  `SearchAcervo`** (`sparse_floor`, E-k): as estratégias de produção são
  construídas com `SparseStrategy(min_top_score=0.0)`, e o corte é o mesmo
  que o replay aplica às linhas capturadas.
- **Gabarito dos livros de crescimento** (T3, E-n). Depois de um ingest de
  crescimento `completed`, antes de fechar a tentativa (`finish_attempt`: um
  restart no meio gera de novo, idempotente) e do `CheckGap`, o
  `growth_followup` roda `GenerateGrowthGold` (`application/evaluation/generate_gold.py`, sem LLM): as
  perguntas literais (`phrase`, `phrase_stopword`, `rare_term`, cada uma com a
  guarda `books_containing(c) == {id}`) em
  `<GROWTH_GOLD_DIR>/<book_id>.json` com `"source": "generated"`, nunca em
  `tests/gold/`. Idempotente (segunda passada não acrescenta nem escreve);
  livro com arquivo à mão é pulado; falha vira log, nunca falha o followup. O
  resultado do followup ganha `gold: {book_id, added, path}`.
- **Quem dispara o ajuste.** A etapa `6/7 tune` (`TuneGaps`,
  `application/growth/tune_gaps.py`) só roda com um **alvo**
  (`GapStore.tune_targets()`: lacuna `open`/`diagnosed` `misranked`, ou
  `missing` com `book_attempts >= 1`); sem alvo, `{"ran": false, "reason": "no
  gap to tune"}`. O job manual `tune_search` (`POST /search/config/tune`,
  `TuneSearchJob`, etapa `1/1 tune`) roda o mesmo `TuneSearch` sem exigir
  alvo, com orçamento próprio (`max_llm_calls` chaveado pelo id do job), e
  não assenta lacuna nenhuma. Sem configuração gravada (leitor nas settings),
  `TuneSearch` não roda: `{"ran": false, "reason": "no search config"}`.
- **A medida** (`TuneMeasure`, E-p). Conjunto: as perguntas do gabarito cujos
  `anchor_books` estão **todos** com a ingestão `completed`
  (`BookRepository.completed_ids`, as duas pastas; a `DiagnoseGaps` lê os
  mesmos — a linha em `book` nasce na etapa 3, antes dos vetores), depois as das
  lacunas `closed`/`open`/`diagnosed` (a `closed` primeiro), depois as
  perguntas de tráfego (`api`/`backlog`) servidas — último aviso `useful`, ou
  sem aviso e último juízo `served` —, as `MAX_SERVED_QUESTIONS = 200` mais
  recentes; sem gabarito, uma por
  `question_norm`, a primeira que aparece. Cada estratégia que alguma
  configuração usa é capturada **uma vez** por pergunta (BGE-M3 real, Qdrant,
  Postgres, piso 0) e toda configuração é reproduzida pelo `SearchAcervo` real
  (`application/evaluation/replay.py`, um `CachingHydrator` por execução).
  Falha de estratégia, de codificação ou de hidratação ⇒ `CaptureFailed`: a
  execução não mede (`measured: false`), não grava `search_config` e não
  conta tentativa; toda captura e todo replay, a família da degradação
  inclusive, acontecem antes do juízo.
- **A grade** (`domain.evaluation.tuning.grid`, E-b): em volta da ativa, cada
  peso −0,2/0/+0,2 (piso 0, teto 10 = `MAX_WEIGHT`, `WEIGHT_STEP`), `rrf_k ∈ {30, 60, 90} ∪ {k da
  ativa}` (`RRF_KS`), todos os subconjuntos não vazios das estratégias da
  ativa; uma estratégia sozinha gera uma candidata só; candidatas com a mesma
  `SearchParams.key()` contam uma vez; a ativa fica fora. Com a ativa
  `dense,lexical` (1,0/1,2, `k` 60): **28 candidatas**. Rerank fora da grade;
  uma estratégia que a ativa não tem só volta por `POST /search/config` (E-a).
- **O acerto** (E-c, E-d), sempre no top-8 (`TOP`): pergunta do gabarito pela
  sua expectativa (`rank_of_hit`); as outras quando o top-8 contém um
  `(book_id, path)` relevante para aquela `question_norm` — juiz `relevant`
  em qualquer busca com a mesma `norm`, passagem de um aviso `useful`/`partial`
  do cliente (`client`) ou, numa lacuna `misranked`, as chaves
  `evidence["relevant"]` do diagnóstico. Um veredito novo nunca rebaixa
  `client`/`relevant`. **Ganho líquido** = acertos só da candidata − acertos
  só da ativa, pergunta a pergunta (`compare`).
- **A melhor e o juízo** (E-e, E-f, E-g). A melhor candidata é a primeira por
  `(-net, -mrr no gabarito, distância à ativa, posição na grade)`
  (`rank_scored`). **O gabarito decide antes do juízo**: se
  `gold_rejection` já rejeita a melhor (abaixo), nenhuma chamada — veredito
  nenhum muda um acerto do gabarito. Senão o juízo cobre **a melhor e a ativa
  juntas**: cada pergunta sem gabarito em que um veredito pode mudar a
  comparação — a melhor erra e tem passagem não julgada no top-8, ou a ativa
  erra e tem passagem não julgada — ganha **um**
  `SearchAndJudge.judge_passages` com a **união** das passagens não julgadas
  do top-8 das duas (ordem: lacuna aberta, lacuna fechada, `served`), gravado
  como busca de origem `tune` (`params = {"tune": run_id, "config": ...,
  "active": ..., "unjudged_only": true}`). Julgar só as da melhor contaria
  como vitória uma pergunta que as duas servem por passagens diferentes ainda
  não julgadas. No máximo `tune_judge_calls` (15) chamadas do orçamento do
  ciclo (ou do job), e só enquanto `net + potencial >= tune_min_net_wins`
  (potencial = perguntas que a melhor erra com passagem não julgada) — senão
  nenhuma chamada.
  O veredito vale para a `norm` nas execuções seguintes (retomar não paga de
  novo). Mesma disciplina de cota: `AnnotatorUnavailable`/`JobCancelled`
  sobem sem gravar nada; `BudgetExhausted` para o juízo (`budget_exhausted`);
  outra falha conta `judge_failed`, 3 seguidas ⇒ `AnnotatorUnavailable`.
- **O aceite** (`domain.evaluation.tuning.acceptance`): `net >=
  tune_min_net_wins` (3); o gabarito não rejeita (`gold_rejection`, abaixo);
  nenhuma pergunta de lacuna `closed` perde o acerto. `gold_rejection`: a
  tabela de degradação do gabarito
  (`application.evaluation.metrics.degradation`, sobre a família da
  configuração — todos os subconjuntos das suas estratégias com os mesmos
  pesos e `k`) da candidata **não é maior** que a da ativa — e, como essas
  tabelas comparam cada configuração com a própria família, nunca a candidata
  com a ativa, **a guarda par a par**: a candidata não pode perder mais
  top-1 do gabarito do que ganha (`gold top-1 lost`), nem ficar mais de 0,01
  abaixo do MRR do gabarito da ativa (`gold mrr dropped`,
  `GOLD_MRR_TOLERANCE`). Sem pergunta do gabarito (instância nova), as
  métricas do gabarito são `null` e o gabarito conta como "não piora" (Q4) —
  só as perguntas de lacuna e `served` decidem. **Aceita ou
  rejeitada, a melhor é gravada** em `search_config` (origem `growth`;
  aceita ⇒ `active=true` e a anterior desativada; rejeitada ⇒
  `active=false`), com `measures = {run, compared_to, questions: {gold, gap,
  served}, candidates, net_wins, candidate_only, active_only, gold: {active,
  candidate}, degradation: {active, candidate}, closed_lost, judged,
  judge_failed, budget_exhausted, accepted, reasons}` (motivos `net wins N <
  M`, `degradation C > A`, `gold top-1 lost: L lost, G gained`, `gold mrr
  dropped: C < A`, `closed gap questions lost: …`). **A aceita só vira a ativa
  se a versão com que foi comparada (`compared_to`) ainda é a ativa**,
  conferido sob o `LOCK TABLE` (`SearchConfigStore.add(...,
  expected_active=)`); senão é gravada inativa, com `accepted: false` e o
  motivo `active changed during the tune`, e o resultado diz `accepted:
  false`. Resultado:
  `{ran, captured, measured, candidates, accepted, version, net_wins, judged,
  covered_gaps, tuned_gaps, budget_exhausted?}`; execução sem pergunta ou sem
  candidata devolve `measured: false` e não muda nada (Q5).
- **`tune_attempts` e o `stuck`** (T5, E-h, E-i, E-j; `gap.tune_attempts`,
  `gap.rechecked_config`, `gap.last_book_at`, `gap.last_tune_at`). Uma
  execução que **mediu** marca só as lacunas cobertas pelo conjunto **que são
  alvo naquele momento** (`covered ∩ tune_targets()`, Q3; uma `missing` sem
  livro tentado que só aparece no conjunto não conta): `last_tune_at` anda
  sempre, e `tune_attempts` soma 1 **no máximo uma vez por lacuna por (versão
  ativa, dia local)** (`tune_counted_config`/`tune_counted_day`: um ajuste
  manual no mesmo dia não gasta outra tentativa). `add_book_attempt` grava
  `last_book_at`; `GapSummary.tuned_after_book` é `last_tune_at >
  last_book_at`. Depois do ajuste e da rota por conceito, `TuneGaps` relê os
  alvos e assenta os que `stuck_after_tune` (`missing` com `book_attempts >=
  max_book_attempts` **e um ajuste depois da última tentativa de livro** — um
  ajuste de antes dela não conta —, ou `misranked` com `tune_attempts >=
  MAX_TUNE_ATTEMPTS = 3`), aceito o ajuste ou não, **sempre sob a
  configuração ativa**: lacuna ainda não reconferida sob a versão ativa
  (`rechecked_config` diferente) é reconferida primeiro (`CheckGap` sem
  tentativa de livro, do orçamento do ciclo) e a versão é gravada quando a
  conferência decide — `closed` fecha, `open` vira `stuck`; `deferred`, uma
  conferência que falhou ou orçamento esgotado deixam `open` para o próximo
  ciclo. Assim nenhuma lacuna vira `stuck` sem uma reconferência que decidiu
  sob a versão ativa, e um aceite cuja reconferência esperou ainda é
  reconferido antes de um ajuste rejeitado posterior decidir. Execução que não
  mediu não assenta nada. Do lado do livro nada assenta: a terceira
  tentativa que falha deixa a lacuna `open`, e `GrowBooks` não dá livro à
  `missing` no limite (`awaiting_tune` enquanto não há ajuste depois do
  último livro).
- **A rota por conceito** (`ConceptRoute`, `application/growth/concept_route.py`,
  T6, E-o). Na mesma etapa, para cada alvo `misranked`: até
  `diagnose_questions` perguntas, até 3 conceitos por pergunta
  (`SearchConcepts(q, 3)`, no processo, sem HTTP), `positions(id, 500)`; se
  uma afirmação de um desses conceitos está num fragmento que o juiz marcou
  relevante para a lacuna, a rota já alcança a passagem. Então enfileira
  **um** `resolve_concepts` (nenhum se já há um na fila) e, **só depois de
  enfileirado**, grava `concept_route: true` (com o conceito) na evidência da
  lacuna — um enqueue que falhou não esconde a lacuna. A conferência não chama
  modelo, mas **o `resolve_concepts` gasta LLM (o juiz de conceitos) fora do
  orçamento do ciclo**, como o `growth_mind` (Q13). Resultado: `{checked,
  reached, failed, resolve_job_id}`.
- **O resultado da etapa 6**: `{"ran": true, "tune": {…TuneSearch…},
  "concepts": {…}, "closed": [ids], "stuck": [ids], "failed": n,
  "budget_exhausted"?}`. Um erro inesperado do ajuste vira `tune: {measured:
  false, error}` e nunca falha a etapa.
- **Decisões deste plano** (E-a…E-p, texto inteiro no plano): E-a `POST
  /search/config` cria versão de origem `user` (campos ausentes herdam da
  ativa, `weights` mescla, `activate` opcional); E-b a grade colapsa o que não
  muda o ranking (28 em volta de `dense,lexical`); E-c acerto no top-8, "não
  piora" = degradação da candidata ≤ da ativa; E-d relevante = qualquer busca
  da mesma `norm` (juiz, cliente, evidência `misranked`); E-e o juízo grava
  buscas `tune`; E-f juízo só quando pode mudar o aceite; E-g ordem da melhor;
  E-h tentativa de ajuste = execução que mediu (no código, só para os alvos,
  Q3), reabrir zera; E-i `stuck` só dos elegíveis, depois de reconferir sob a
  ativa; E-j `missing` esperando o ajuste não ganha livro; E-k piso do esparso
  no `SearchAcervo`; E-l leitor tolerante (TTL 30 s, settings sem versão);
  E-m `tools/evaluate.py` mede as settings por padrão, `--config` uma versão
  gravada; E-n gabarito em duas pastas; E-o limites da rota por conceito; E-p
  o conjunto de medida.

### Fase 4: propostas, diário e herança

- **A etapa `7/7 close and propose`** (`CloseAndPropose`,
  `application/growth/close_and_propose.py`) **roda sempre** (P-b), mesmo
  depois de um `budget_exhausted`. Três passos:
  1. **Os reruns** (P-c), só quando a etapa 6 **mediu e aceitou** neste ciclo:
     as lacunas `open`/`diagnosed` relidas agora que estão nas `covered_gaps`
     do ajuste aceito são reconferidas (`CheckGap` sem tentativa, origem
     `rerun`) sob a nova ativa; a já reconferida sob a versão ativa (o
     assentamento da etapa 6 fez isso) é pulada; a que decide (`closed`/`open`)
     grava a versão (`set_rechecked`); `closed` fecha, `deferred` (rerun
     quebrado, vereditos de menos) não toca a lacuna, e um rerun `open` não a
     prende (o `stuck` é só da etapa 6). Um `tune_search` manual aceito ou um
     `activate` não disparam rerun. Orçamento esgotado para os reruns; um
     orçamento já vazio no começo não roda nenhum (nem redação).
  2. **As linhas** (`ProposeImprovements.collect`, `application/growth/propose.py`),
     sempre: não custam LLM.
  3. **As redações** (`ProposeImprovements.draft`), só com orçamento sobrando
     depois dos reruns (o juiz gasta antes do redator).
  Resultado: `{"rechecked", "closed": [ids], "deferred": [ids], "failed",
  "improvements": {"written": [...], "drafted": [...], "failed"},
  "budget_exhausted"?, "unavailable"?}`. **`AnnotatorUnavailable` num rerun
  ou na redação termina a etapa com `unavailable`** (V4): o rerun para os
  reruns, as linhas ainda são escritas e nenhuma redação é tentada; na
  redação, fica o que foi redigido. O ciclo grava o diário da etapa, o
  `budget` e os seguidores (`gap_analysis`, `growth_mind`), depois para o job
  — `quota_exhausted` se foi a cota (`"quota": true` na etapa), `failed` se
  não — com o resultado em `partial`. `JobCancelled` sobe; outra falha de
  rerun conta em `failed` e o próximo segue.
- **As propostas** (`improvement`, spec 6.9; `domain/growth/improvements.py`).
  Duas fontes, escritas por código, sem LLM: **toda lacuna `stuck`** sem
  proposta ainda (`from_stuck_gap`: evidência = a lacuna, até
  `MAX_EVIDENCE_QUESTIONS = 20` perguntas com aviso e veredito, a evidência do
  diagnóstico e as tentativas) e **toda tentativa de crescimento recusada pela
  cobertura** (`from_coverage_refusal`, lida de `growth_attempt` com `error`
  `coverage N% below M%`: livro, cobertura, mínimo, a lacuna e a tentativa).
  **Uma por lacuna e uma por `(livro, kind)`** (P-d, dois índices únicos
  parciais e `ON CONFLICT DO NOTHING`): a recusa guarda a lacuna só na
  evidência (`gap_id` NULL), então a mesma lacuna, presa depois, ainda ganha a
  sua; uma lacuna reaberta que volta a `stuck` não ganha segunda proposta.
  **`kind`** (P-e, vocabulário `improvement_kind`): `misranked` ⇒ `retrieval`;
  `missing` com alguma tentativa `completed` (o livro entrou e a busca não o
  achou) ⇒ `retrieval`; `missing` sem nenhuma ⇒ `other`; a recusa ⇒ `parsing`.
  **Título por código** (P-f), estável (o nome do arquivo espelho também):
  `Lacuna <id> sem saída: <rótulo>` (o rótulo cortado em 80 caracteres,
  `TITLE_LABEL_CHARS`; sem rótulo, `gap <id>`) ou `Livro <id> recusado: cobertura N%
  abaixo de M%`. `status` (vocabulário `improvement_status`): `open` →
  `accepted`/`dismissed`/`done`, só por `PATCH`; `note` até 2000 caracteres.
- **O redator `p1`** (`infrastructure/growth/llm_improvement_writer.py`,
  `PROMPT_VERSION = "p1"`, exemplo inventado, nunca do acervo nem do gabarito;
  papel `writer`, `writer_provider`/`writer_model` em `growth_settings`, vazio
  herda). Recebe o `kind`, o título, a lista de arquivos daquele kind
  (`KIND_FILES`, caminhos conferidos por teste) e a evidência gravada, e
  redige em português `diagnosis` e `suggestion` (até `MAX_DRAFT_CHARS = 3000`
  cada). **Só é aceito citando um arquivo da lista** (P-g, `cites_a_file`
  sobre `ALL_FILES`): resposta sem arquivo é malformada e conta como falha. A
  linha grava `prompt_version`, `provider`, `model` e `drafted = true`. **No
  máximo `MAX_DRAFTS_PER_CYCLE = 10` redações por ciclo** (P-h), as linhas
  mais antigas primeiro — **depois das que nunca falharam** (`undrafted`
  ordena por `draft_failures, created_at`). Falha (resposta malformada,
  orçamento) deixa a linha `drafted = false`, e **ela é redigida num ciclo
  seguinte**. Uma resposta malformada soma 1 em `improvement.draft_failures`
  (coluna aditiva) e conta em `failed`; 3 seguidas **encerram as redações do
  ciclo em silêncio** (log, sem exceção): a causa provável são as linhas, não
  o redator, e elas afundam na fila, então três linhas irredigíveis no topo
  não falham mais o ciclo todo dia. Só cota/autenticação de verdade
  (`AnnotatorUnavailable`, nenhum retry) sobe. Nada do que o redator escreve
  é conhecimento do acervo: é texto para uma pessoa ler.
- **O espelho em Markdown** (`ImprovementFiles`,
  `infrastructure/growth/improvement_files.py`). Um arquivo por proposta em
  `GROWTH_IMPROVEMENTS_DIR` (padrão `docs/melhorias` na raiz do projeto,
  `settings().growth_improvements_dir`; numa versão descartável `0.0.*` o
  padrão é `dados/melhorias/<versão>`, fora do git, para que um teste `live`
  nunca escreva em `docs/melhorias`), nome
  `<AAAA-MM-DD>-v<versão>-<id>-<slug>.md` — **a versão no nome** (desvio do
  spec, que não a tinha) para que a 1.1.0 e a 1.2.0, cujos ids recomeçam por
  database, nunca escrevam uma por cima da outra. Reescrito (um temporário
  próprio por escrita, na mesma pasta, + `os.replace`) sempre que a linha
  muda (escrita, redação, `PATCH`), nunca apagado. **A tabela é o registro; o arquivo é cópia de leitura:** falha de
  escrita vira log e nunca falha o job nem o `PATCH` (P-i). **Sem commit**: o
  usuário vê os arquivos novos no `git status`. **O ensaio nunca escreve em
  `docs/melhorias`** (P-j): `tools/growth_rehearsal.py` põe
  `GROWTH_IMPROVEMENTS_DIR = dados/melhorias/<versão>` quando ela não está
  definida, recusa (saída 2) uma pasta dentro de `docs/melhorias`, e
  `tools/test_instance.py down` apaga `dados/melhorias/<versão>`.
- **O diário** (`growth_event(id, cycle_job_id, ts, kind, gap_id, book_id,
  data)`, kinds no vocabulário `growth_event_kind`, sem FK para lacuna nem
  livro: o diário sobrevive a eles). Kinds (`domain.growth.diary.EVENT_KINDS`):
  `gap_opened`, `gap_reopened`, `gap_diagnosed`, `book_chosen` (com o motivo
  do bibliotecário e o título), `ingest_launched`, `ingest_finished`,
  `gap_closed` (`data.by` = `grow`, `book`, `tune` ou `rerun`), `gap_stuck`,
  `tune_accepted`/`tune_rejected` (com `version`, `net_wins`, `judged`,
  `candidates`, `covered_gaps`, `tuned_gaps`), `concept_route`,
  `improvement_written`, `improvement_drafted`, `budget_exhausted` (com a
  etapa) e `mind_phase` (só quando a fase de um livro **mudou** naquele run).
  **Gravado ao fim de cada etapa** (P-a), não só na sétima — a cota que para o
  job na etapa 4 não apaga o diário das três primeiras —, e também da etapa
  que a cota ou o cancelamento param no meio: `DiagnoseGaps`, `GroupGaps`,
  `GrowBooks`, `TuneGaps` e `CloseAndPropose` põem o resultado até ali em
  `exc.partial` (`application/growth/partial.py::keeps_partial`;
  `JobCancelled` também declara `partial`), e o `run_stage` do ciclo grava o
  diário dele antes de relançar. O `growth_followup` faz o mesmo depois que a
  tentativa terminou (o `ingest_finished` sobrevive à cota na conferência da
  lacuna). Pelo `LaunchIngest`
  (`book_chosen` + `ingest_launched`), pelo `growth_followup`
  (`ingest_finished`, `gap_closed`/`gap_stuck` por livro) e pelo `growth_mind`
  (que grava as fases que moveu mesmo quando para por cota), todos sob o id
  do job do ciclo (`params.cycle_id`). Os tradutores
  (`stage_events`/`followup_events`/`mind_events`) leem os ids que os
  resultados passaram a carregar (P-k) e são tolerantes: chave que falta não
  é evento. **Gravar nunca falha quem chamou** (`GrowthDiary.write` recebe o
  tradutor e o resultado e loga qualquer erro, da tradução inclusive).
  Limitações: as lacunas que o inventor abre não ganham `gap_opened` (o diário
  as vê só nas contagens do `grow`); a lacuna de um `POST /growth/requests`
  também não (nasce fora do ciclo, já diagnosticada, e por isso nem
  `gap_diagnosed`); uma tentativa `no_candidate` não tem evento próprio (só a
  contagem do `grow`); e `gap_reopened` por `POST
  /growth/gaps/{id}/reopen` é gravado com `cycle_job_id = ''` e `data.by =
  "api"` (P-l; por pergunta nova, no ciclo, `"question"`) — por isso o detalhe
  da lacuna traz os eventos dela, de qualquer ciclo.
- **`GET /growth/runs` e `GET /growth/runs/{job_id}`** (`GrowthRuns`,
  `application/growth/runs.py`). **Desvio do spec:** a fonte é a tabela `job`,
  não `growth_run` — esta só reserva o dia do relógio, e um `POST /growth/run`
  manual não tem linha nela. A lista são os jobs `growth_cycle`, os mais novos
  primeiro, com `cycle`, `note`, `budget`, `event_count`, `error`; job sem
  resultado ainda (na fila, rodando, quebrado) vem com esses campos nulos, nunca
  500. O detalhe responde também um job `inherit_books` e traz `result`,
  `events`, `llm_calls` por papel (`growth_llm_call`) e `books` — os livros
  lançados por aquele ciclo (de `growth_attempt.cycle_id`) com o estado da
  tentativa e a fase da mente, ou, para a herança, os livros com
  `growth_book.inherited_from` = a versão de origem (duas heranças da mesma
  versão mostram os mesmos livros). Outro kind ou id inexistente: 404.
- **A herança** (`POST /admin/inherit {"from": "<versão>"}`, job
  `inherit_books`, `InheritBooks`, `application/growth/inherit_books.py`;
  fonte `PostgresInheritSource`). Lê o database de outra versão por uma
  **conexão própria, somente leitura** (nunca escreve nele) e recusa antes de
  enfileirar: a versão que o processo serve ou uma versão malformada é 422,
  versão sem database 404, servidor ilegível 503. O job lê os livros
  `completed` da fonte com a origem de `growth_book` (P-n) e separa
  (`domain.growth.inheritance.plan_inheritance`): **pula** o que a versão atual
  já tem `completed` ou tem num `ingest` `queued`/`running` (relançar não
  duplica nada); **livro de crescimento** (`demand`/`citation`/`invented`)
  mantém a origem — a linha `growth_book` é gravada **antes** do enqueue, com
  `completed_day` NULL (P-o: nunca conta no `daily_limit` de hoje) e
  `inherited_from = <versão>` (a linha de `book_mind` nasce quando o ingest
  grava o livro; até lá `inherited` lê `pending`), e o `ingest` vai com
  `annotate=false`; **os outros** (à mão, do usuário) são ingeridos
  normalmente, com a etapa 7 — **cada livro comum herdado é reanotado pela
  LLM**, o que gasta cota por horas numa herança grande; `ANNOTATE_ON_INGEST=false`
  adia essa anotação. Etapa única `1/1 inherit books`. Resultado:
  `{"from", "books", "growth", "plain", "skipped", "enqueued",
  "mind_job_id"?}`. Havendo livro de crescimento, **enfileira sempre um
  `growth_mind` novo depois dos ingests** (P-m, `{"cycle_id": <id do job>,
  "inherited_from": v}`; um já na fila é mais velho que eles e rodaria antes):
  sem isso, numa versão de desenvolvimento com o relógio desligado, os livros
  herdados ficariam `pending` para sempre (e, como um run anota por último,
  esse `growth_mind` os deixa `annotated`: terminá-los pede outro). **Relançar** (depois de um
  cancelamento, ou de um `growth_mind` perdido) enfileira um `growth_mind`
  novo também quando nada mais entra na fila, enquanto um livro de
  crescimento da fonte ainda está num `ingest` `queued`/`running` aqui ou uma
  linha de `books.inherited(<versão>)` não está `projected`; com tudo
  `projected`, nenhum. **O estado do crescimento** (lacunas,
  buscas, configurações da busca, propostas) **nunca é herdado**: a versão
  nova mede o seu. A CLI `acervo infra start --inherit` **não existe** (U5).

### A análise das lacunas (`gap_analysis`)

Spec `docs/superpowers/specs/2026-12-10-analise-de-lacunas-e-mente-completa-design.md`
(6.3–6.5), plano `docs/superpowers/plans/2026-12-10-analise-de-lacunas-e-mente-completa.md`.
Para cada lacuna, o que cada caminho de busca acha e o que a melhoraria —
medida, não conserto: **nunca** grava tráfego em `search_log`, nunca abre
lacuna e nunca muda `gap.state` (a lacuna continua fechando só pelo
`CheckGap`).

- **Quem enfileira.** O fim do `growth_cycle` (e a parada por cota),
  **antes** do `growth_mind` (`queue_followers`); `POST /growth/analysis/run`
  (202, devolve o que já está na fila em vez de duplicar). Uma execução por
  dia; a fase "depois da mente" de um livro aparece na análise do dia
  seguinte ao que a mente andou.
- **Etapas** (`AnalyseGaps`, `application/growth/analyse_gaps.py`; regras
  puras em `domain/growth/analysis.py`): `1/3 sync claim vectors`, `2/3
  analyse gaps`, `3/3 summarise`.
- **Os caminhos pela mente** (`application/retrieval/mind_strategies.py`;
  portas em `domain/retrieval/ports.py`; montados por
  `presentation/strategies.build_mind_strategies`, **fora de
  `KNOWN_STRATEGIES`**: não entram em `search_config` nem em `GET /search`).
  `concept` (B1): `SearchConcepts(pergunta, 3, dense=…)` — reaproveita o denso
  da `Query` — e `ConceptReader.positions(id, 500, book_ids=)`; score do
  fragmento = Σ (score do conceito × afirmações dele no fragmento). `claim`
  (B2): as 64 afirmações mais próximas do denso da pergunta na coleção
  `claims_<versão>` (`ClaimVectorRepository`, só denso; o id do ponto é o id
  da afirmação, payload `book_id`/`path`); score = maior cosseno. Desempate
  pela ordem de leitura (`reading_key`). Só o filtro de livro vale (afirmação
  não tem idioma, papel nem voz). Nenhum chama LLM.
- **Etapa 1** (`SyncClaimVectors`): codifica com o BGE-M3 o `text_pt` das
  afirmações sem ponto (em lotes de 64, só o texto das que faltam,
  `claims_by_ids`), apaga os pontos de afirmações que sumiram (reanotação);
  recusa vetor zerado (`ZeroDenseVector`). Não há escrita no caminho da
  anotação. Falhou: `claim_sync = "failed: …"`, a execução segue com `claim` e
  `active+claim` **indisponíveis**.
- **Etapa 2, quais lacunas.** Toda lacuna `open`/`diagnosed`/`stuck`, primeiro
  as nunca analisadas, depois a prioridade da fila. **Marca**
  (`fingerprint`): versão ativa de `search_config`, as primeiras
  `diagnose_questions` perguntas distintas, e os livros das tentativas
  `completed` com a fase de `book_mind` de cada um — não o tamanho da mente do
  acervo inteiro. Marca igual à da última análise e com menos de **7 dias**
  (`MAX_AGE`) ⇒ pulada, sem custo; os 7 dias deixam B1/B2 enxergarem a mente
  que cresceu em outros livros. **A fase** (`stage`, vocabulário
  `analysis_stage`), pelo livro da tentativa `completed` mais recente:
  `baseline` (nenhum), `after_ingest` (`pending`/`annotated`), `after_mind`
  (`related`/`projected` — o corte é `related` porque nenhum caminho lê o
  Neo4j).
- **Etapa 2, por pergunta.** Cada estratégia (`dense`, `lexical`, `sparse`,
  `concept`, `claim`) é capturada **uma vez**, 150 de fundo, contra uma
  `Query` preparada (`replay.capture`); os **dez caminhos**
  (`analysis.PATHS`) saem da captura: os cinco sozinhos, e a configuração
  ativa pelo `SearchAcervo` real (`replay_search`) — `active`,
  `active+rerank12`, `active+rerank40` (o cross-encoder, carregado uma vez e
  o mesmo de `/search?rerank=true`, `Container.reranker`), `active+concept`,
  `active+claim` (a estratégia somada com peso 1,0). Por caminho: o top-8
  `(book_id, path)`, `empty`, `took_ms`, a posição do primeiro relevante
  (`rank`; `unknown` se o top-8 só tem não julgadas) e, no `dense`,
  `deep_rank` (o primeiro relevante nos 150). **Relevante** = o critério do
  ajuste (E-d, `lend_evidence`, compartilhado com o `TuneMeasure`). O que
  falta julgar — a união do top-8 de todos os caminhos, as de melhor posição
  primeiro — vai ao juiz `j1`, 24 passagens por chamada e **duas chamadas por
  pergunta** (`JUDGE_PER_CALL`, `JUDGE_CALLS`), gravado como busca de origem
  `analysis` (`params = {"analysis": job, "gap": id, "paths": [...]}`); o
  veredito vale para a `norm` dali em diante. **Causas**, por regra, sem LLM
  (`analysis.CAUSES`): `lexical_empty`, `or_operator` (um `or` entre duas
  palavras), `minus_operator` (` -palavra`), `dense_deep`, `rerank_rescues`,
  `mind_rescues`, `nobody`.
- **Salva inteira ou nada.** Uma linha em `gap_analysis` (job, lacuna, fase,
  marca, `config_version`, `books`, `summary` com `served_by`, `judged`,
  `warnings`, `unavailable`) e uma por (pergunta, caminho) em
  `gap_analysis_path`; sem FK para `gap` (sobrevive à lacuna, como o diário);
  evento `gap_analysed` no diário (`{stage, served_by}`). Falha de `dense`/
  `lexical`/`sparse`, de um replay ou um juízo que não foi gravado falham a
  lacuna, sem salvar (uma queda nunca deixa marca que a pularia por 7 dias);
  três lacunas seguidas com o juiz falhando ⇒ `AnnotatorUnavailable`. Uma
  captura `concept`/`claim` que falha deixa o caminho e o `active+` dele
  **indisponíveis** (`rank` `unknown`, `unavailable`): nunca vira `nobody` nem
  `mind_rescues`, e a análise é salva sob uma marca que nomeia esses caminhos,
  que a execução seguinte nunca calcula — a lacuna é reanalisada no dia
  seguinte.
- **Orçamento** `analysis_llm_calls` (padrão 40, 0–1000), chaveado pelo id do
  job em `growth_llm_call` (papel `judge`), conferido antes de cada chamada.
  Esgotado: a lacuna da vez não é salva (fica a marca antiga), a execução
  para com `budget_exhausted: true` e termina `completed`; as que faltam ficam
  para o dia seguinte. **Com 0, ou quando o orçamento acaba, a execução para
  na primeira lacuna que precisa do juiz**: só as anteriores a ela (na ordem
  da fila) são analisadas. Chave que o hidratador não acha (sem texto para o
  juiz) não ocupa vaga no juízo, e `judged` conta só as chamadas feitas. Cota: `quota_exhausted` com o
  parcial; cancelamento também carrega o parcial.
- **Etapa 3** (`summarise`): por caminho, quantas lacunas serve (alguma
  pergunta com relevante no top-8) e a posição mediana; `by_stage`;
  `mind_helped` (a última `after_mind` servida por um caminho da mente e com
  todo outro caminho sem relevante e tudo julgado — `rank` nulo, nem
  `unknown` nem indisponível; a mesma regra de `mind_rescues`, e
  `rerank_rescues` só com o `active` assim — "a mente ajudou"); `unserved`; contagem de causas.
  Resultado: `{claim_sync, analysed, skipped, no_questions?, budget: {limit,
  used}, budget_exhausted?, failed?, summary, run_summary}` (`no_questions`:
  as lacunas sem pergunta, à parte de `skipped`) — `summary` sobre a
  última análise de cada (lacuna, fase) gravada, `run_summary` só desta
  execução (num job retomado, só da retomada).
- **Custo medido** no ensaio de 2026-12-10 na 0.0.98 (`docs/medicoes/2026-12-10-analise-lacunas.txt`,
  papéis roteirizados, três livros): 14 lacunas, 21 perguntas em 712 s
  (~34 s por pergunta); `active+rerank40` ~24,6 s e `active+rerank12`
  ~8,5 s por pergunta, os outros oito caminhos 6–17 ms. A sincronização
  codificou 19–24 afirmações curtas por segundo; as 56 669 da 1.1.1 **não
  foram medidas**.
- **Rotas:** `GET /growth/gaps/{id}/analysis?limit=20` (`{gap_id, latest:
  {<fase>: análise}, history}`, cada análise com a tabela pergunta ×
  caminho; 404 só sem lacuna **e** sem análise), `GET /growth/analysis`
  (`last_run` com o `run_summary` da última execução, `summary` sobre as
  lacunas que não estão `closed` agora, `closed_gap_ids` à parte), `POST
  /growth/analysis/run` (202). `GET /books/{id}/process` (o processo do
  livro: o job de ingestão mais recente, `book_mind`, a anotação — elegíveis
  pela regra do `AnnotateBook`, `ok`/`error` na versão do prompt corrente,
  `pending` o resto —, os pares de `relation_pair` do livro, e as análises
  cujos `books` o incluem; `BookProcessRepository`), e `mind_phase` em `GET
  /books` e `GET /books/{id}`.
- **`tools/evaluate.py --mind`** (opt-in, como `--rerank`) acrescenta à
  ablação `concept`, `claim`, `<produção>+concept` e `<produção>+claim`, com
  uma impressão própria da mente no cache (afirmações, conceitos, fusões,
  pontos de `claims`); uma estratégia da mente que falha mede vazio, avisa e
  não entra no cache. Sem a flag, a saída é a de antes, byte a byte.

### Rotas e ajustes

- **Rotas:** `GET`/`PATCH /growth/settings` (PATCH mescla com a linha atual e
  valida o conjunto: 422 com todos os erros, nada gravado); `POST /growth/run`
  (202, job `growth_cycle` manual — **não reserva dia**: o ciclo do relógio de
  hoje ainda roda); `POST /growth/requests` (201, acima);
  `GET /growth/gaps?state=&limit=` (cada lacuna com `origin`, `diagnosis` e
  `book_attempts`); `GET /growth/gaps/{id}` (com as perguntas — `origin`,
  aviso, veredito —, a `evidence` do diagnóstico e as tentativas de livro);
  `POST /growth/gaps/{id}/reopen` (200 com o detalhe; 404; 409 fora de
  `stuck`/`closed`). Cada lacuna traz também `tune_attempts`, e o detalhe os
  `events` do diário dela (os 200 **mais recentes**, de qualquer ciclo, em
  ordem cronológica); se a leitura do diário falhar, `events: []` e um aviso
  no log — o `reopen`, que já gravou, nunca responde 500 por isso.
- **Rotas da Fase 4:** `GET /growth/runs?limit=` (1–200, padrão 20) e `GET
  /growth/runs/{job_id}` (404 fora de `growth_cycle`/`inherit_books`);
  `GET /improvements?status=&limit=` (status fora do vocabulário é 422;
  `limit` 1–500, padrão 50; as mais novas primeiro), `GET /improvements/{id}`
  e `PATCH /improvements/{id}` `{"status"?, "note"?}` (ao menos um dos dois;
  422 com os erros; 404; reescreve o espelho), em
  `presentation/api/routers/improvements.py`; `POST /admin/inherit` (202,
  job `inherit_books`; ver "A herança").
- **Rotas da análise e do processo do livro:** ver "A análise das lacunas"
  acima.
- **Rotas da configuração da busca** (`presentation/api/routers/search_config.py`):
  `GET /search/config?limit=50` (`{active, configs}`, as mais novas primeiro,
  cada uma com `version`, `origin`, `active`, `created_at`, `activated_at`,
  `params` e `measures`); `POST /search/config` (201, cria uma versão de
  origem `user`: campos ausentes herdam da ativa, `weights` mescla sobre os
  dela, `"activate": true` a ativa já; 422 com todos os erros de
  `SearchParams.validate`, nada gravado); `POST /search/config/{version}/activate`
  (200; 404 para versão que não existe; invalida o cache do processo);
  `POST /search/config/tune` (202, job `tune_search`).
- **Ajustes** (`growth_settings`): `enabled` (falso), `daily_at` (03:00),
  `judge_sample` (20, 0–500), `gap_merge_score` (0,80), `max_llm_calls` (80,
  até 10000), `daily_limit` (1, 0–20), `max_book_attempts` (3, 1–20),
  `invent_every` (3, 1–365), `invent_count` (5, 0–20: 0 desliga o inventor),
  `diagnose_questions` (3, 1–10), `tune_min_net_wins` (3, 1–100),
  `tune_judge_calls` (15, 0–100), `mind_max_minutes` (240, 0–1440: a janela
  de um `growth_mind`, conferida entre livros; 0 = sem limite),
  `analysis_llm_calls` (40, 0–1000: as chamadas do juiz de um `gap_analysis`;
  com 0 a execução para na primeira lacuna que pede juízo), e os pares `judge_provider`/`judge_model`,
  `librarian_provider`/`librarian_model`, `inventor_provider`/`inventor_model`,
  `writer_provider`/`writer_model` (o redator de propostas, Fase 4)
  (vazio herda `RESEARCH_LLM_PROVIDER`/`RESEARCH_LLM_MODEL`; provider fora de
  `PROVIDERS` é 422).
- **Atualizar uma versão que já roda.** A API nunca aplica o schema: uma versão
  reiniciada neste código sem as tabelas do crescimento loga um aviso por
  busca e por tick do relógio e responde 500 em `/growth/*`. **Antes de
  reiniciar o `acervo-api` de qualquer versão neste código, rode `acervo infra
  start` com as variáveis daquela versão** (`ACERVO_VERSION`, `API_PORT`): as
  tabelas são aditivas e `enabled=false` mantém o relógio parado. É também o
  que grava a versão 1 de `search_config`; sem a tabela, a busca cai nas
  settings (um aviso por TTL, `config_version` nulo) e `/search/config*`
  responde 500. Desde 2026-12-10 é ele também que semeia `book_mind` (todo
  livro `completed`: depois dele, o `growth_mind` anda sobre **todos** os
  livros, não só os do crescimento) e cria a coleção `claims_<versão>`.
- **Medido:** `docs/medicoes/2026-11-28-crescimento-fase-1.txt` — o ciclo de
  ponta a ponta na instância descartável 0.0.98 (sem livros: o juiz LLM não foi
  exercitado, só a regra `unserved`); e
  `docs/medicoes/2026-11-28-crescimento-fase-2.txt` — as cinco etapas, os pares
  ingest+followup, o `growth_mind` e o limite diário na mesma instância, com
  `tools/growth_rehearsal.py`; e `docs/medicoes/2026-11-28-crescimento-fase-3.txt`
  — as seis etapas, o gabarito do livro de crescimento, a captura e a grade
  reais (28 candidatas), a linha nova em `search_config`, `tune_attempts` e o
  `tune_search` manual, e `tools/evaluate.py --config active`; e
  `docs/medicoes/2026-11-28-crescimento-fase-4.txt` — as sete etapas na
  0.0.97, a herança 0.0.97 → 0.0.98 (`growth: 1, plain: 1, skipped: 0`, e
  `enqueued: 0` ao relançar), uma lacuna sem candidato presa pela etapa 6 e a
  proposta `other` redigida e espelhada em `dados/melhorias/0.0.98`, o diário
  e os runs, com papéis roteirizados. E
  `docs/medicoes/2026-11-30-crescimento-ponta-a-ponta.txt` — dois ciclos
  com `j1`, `l1`, `q1`, `p1` e o anotador reais e o Gutendex real na 0.0.98:
  uma lacuna fechada por um livro escolhido pelo `l1` (Pascal), uma presa e
  redigida pelo `p1`, quedas reais do Gutendex e do gutenberg.org sem
  estado permanente, e a herança 1.1.0 → 0.0.97 com cancelamento e
  relançamento. **Anotar um livro de crescimento grande não tem teto** (o
  Pascal: 604 fragmentos elegíveis, horas de cota, fora do orçamento do
  ciclo). Não exercitados de verdade: um ajuste aceito e o rerun depois
  dele (cobertos pelos testes), e as etapas 2–4 do `growth_mind` com o
  livro novo.
- **Ensaio:** `tools/growth_rehearsal.py [--request "..."] [--unanswerable
  "..."] [--daily-limit N] [--judge-sample N] [--max-book-attempts N] [--seed
  ID] [--tune] [--inherit VERSÃO] [--second-day] [--quota-at judge|annotate]` recusa (saída 2, sem abrir conexão) versão
  que não comece por `0.0.`, e recusa (saída 2) se outro processo segura o
  worker lock da versão. Monta o container real e troca, nos objetos já
  montados, todo papel LLM — do ciclo, do `growth_followup`, do
  `tune_search` e do `gap_analysis` (`Container.judge_factory`) — por um roteirizado (o juiz diz `relevant` só para
  passagem de livro de `growth_book`; o bibliotecário dá como termo o título
  em cache com mais palavras em comum e escolhe o primeiro candidato; o
  inventor devolve uma pergunta fixa; o redator, `ScriptedWriter`, uma
  redação fixa que cita `src/application/retrieval/search_acervo.py`), o
  buscador por `CachedFinder` (só as
  linhas de `.cache_gutendex/<id>.json` com `<id>-h.html` ao lado), o modelo
  do anotador por `ScriptedAnnotator` — o `AnnotateBook` real roda (etapa 7
  do ingest e `growth_mind`) e grava, por fragmento elegível, um conceito e
  uma afirmação que citam literalmente as primeiras 12 palavras, na versão do
  prompt corrente com provider `scripted`, para que `claims_<versão>`, os
  caminhos `concept`/`claim` e `GET /books/{id}/process` tenham o que ler —,
  e a resolução, relação e projeção por gravadores. Bloqueia os hosts
  do Gutendex, do Gutenberg e dos providers LLM no processo todo, **nas
  chamadas feitas por `requests`** (remenda `HTTPAdapter.send`): uma chamada
  por `urllib` ou outro cliente HTTP passaria pela guarda. `--seed`
  (1656 por padrão) ingere um livro fora do crescimento antes, para que as
  buscas tenham passagem a julgar. Esvazia a fila com o `JobWorker` real (com
  `--tune`, enfileira depois do ciclo um `tune_search` manual e esvazia de
  novo) e imprime cada job, as tabelas do crescimento (lacunas com
  `tune_attempts` e `rechecked_config`; `growth_book` com `completed_day` e
  `inherited_from`), as linhas de `search_config` (versão,
  origem, ativa, `net_wins`, `accepted`, `reasons`), os arquivos do
  gabarito de crescimento com o número de perguntas, as propostas (id, kind,
  status, `drafted`, arquivo) e os arquivos do espelho, e os runs como `GET
  /growth/runs` e `GET /growth/runs/{job_id}` os veem (eventos por kind,
  `llm_calls`, livros). O espelho vai para `dados/melhorias/<versão>` (P-j).
  `--unanswerable "<pergunta>"` é um pedido do usuário que livro nenhum
  responde: para ela o bibliotecário dá a própria pergunta como termo, o
  `CachedFinder` devolve `[]` (em vez de cair em todas as linhas) e o juiz
  não acha passagem relevante, então a lacuna gasta as tentativas sem
  candidato e espera a etapa 6 prendê-la. `--max-book-attempts` grava o
  ajuste antes do ciclo, como `--daily-limit`. `--inherit <versão>` (só outra
  `0.0.*`, saída 2 para qualquer outra) enfileira `inherit_books` em vez do
  ciclo, sem semente (`--seed` passa a 0: a semente já ingerida faria o livro
  da fonte sair `skipped`), e esvazia os ingests e o `growth_mind` dela. O
  ciclo enfileira no fim um `gap_analysis` e um `growth_mind`, e o esvaziamento
  roda os dois. `--second-day` faz depois "o dia seguinte": mais um
  `growth_mind` e só então mais um `gap_analysis` (a análise lê as fases que a
  mente moveu), e esvazia; com ele o juiz da conferência do
  `growth_followup` fica fora do ar (`DownJudge`, erro comum: a conferência é
  `deferred`), senão o juiz roteirizado, que serve toda passagem de livro de
  crescimento, fecharia a lacuna antes de ela ser analisada. `--quota-at
  judge|annotate` faz o juiz do ciclo, ou o anotador do `growth_mind`, levantar
  `QuotaExhausted` (com hora de volta) na primeira chamada; depois do
  esvaziamento o ensaio imprime os jobs parados por cota, os retoma pelo id
  (`JobRepository.resume`) e esvazia de novo — uma cota que não disparou ou um
  job que não completou depois de retomado saem com 1 (para `annotate` é
  preciso um livro `pending`: uma `--seed` nova). O relatório acrescenta
  `book_mind`, as afirmações contra os pontos de `claims_<versão>`, cada
  sincronização de vetores (contagens e segundos), as contagens de anotação de
  `GET /books/{id}/process` conferidas contra a regra de elegibilidade do
  `AnnotateBook`, as análises por lacuna como `GET
  /growth/gaps/{id}/analysis` as devolve e o `GET /growth/analysis`.

## A coleção `books`

Uma segunda coleção no Qdrant, `books` (`settings().books_collection`,
`infrastructure/persistence/qdrant/collections.py`), ao lado de `fragments`. Um
ponto por livro, codificado por `StoreBookVector`
(`application/vector_store/store_book_vector.py`) a partir de
`book_embedding_text(title, subtitle, authors, subjects)`
(`domain/documents/book_embedding_input.py`) — título, autores e assuntos, uma
linha cada, **nunca o texto do livro**. É uma troca deliberada, não um
esquecimento: `GET /books/search?q=estoicismo` casa como o livro está
**catalogado**, não o que ele discute — um livro que fala de estoicismo à
exaustão mas está catalogado só como "Ética" não aparece ali. O fluxo pensado é
duas chamadas: `GET /books/search` para achar o livro, `GET
/search?book=<id>` para ler o conteúdo de fato.

`subjects` vem de `book_subject`, não mais de um `TEXT[]` em `book`, ordenado
alfabeticamente para que o texto embutido seja estável entre rebuilds. Os
`summaries` que o Gutendex devolve são guardados em `book_summary` e servidos
por `GET /books/{id}`, mas **não entram no vetor** — o contrato de
`/books/search` continua sendo "casa como o livro está catalogado".

Escrita pelos três jobs longos (etapa 5 do ingest, etapa 3 do reindex, e o
dedicado `POST /admin/book-vectors/backfill`, que codifica só os livros que
`StoreBookVector.missing()` acha ausentes, a menos que `all=true` peça para
recodificar todos). Lida só por `/books/search` — `GET /search` nunca toca essa
coleção. `create_collections()` não cria mais uma coleção `divisions` no
Qdrant — nada mais indexa título de divisão como vetor, `GET /divisions/search`
lê `division_tsv`, um índice GIN do Postgres, em vez disso. Como as três
tabelas do Postgres em "Persisted data" abaixo, não há migração: um Qdrant
provisionado antes da troca mantém a coleção `divisions` antiga, órfã e não
lida, até um `acervo infra reset`.

**A coleção `claims`** (`settings().claims_collection`, 2026-12-10), irmã das
duas: um ponto por afirmação (`claim`), só denso, o vetor do `text_pt`; o id
do ponto é o id da afirmação, payload `book_id`/`path` (índice em
`book_id`). Criada por `create_collections()` (`acervo infra start`), escrita
só pela etapa `1/3 sync claim vectors` do `gap_analysis` (`SyncClaimVectors`,
ver "A análise das lacunas") e lida só pelo caminho `claim` da análise e do
`tools/evaluate.py --mind` — `GET /search` nunca a toca. Derivada: apagá-la
custa uma sincronização, nunca dado. `tools/test_instance.py down` a apaga
com as outras.

## `GET /search` (read-only)

`SearchAcervo` (`application/retrieval/search_acervo.py`) fans out the configured
strategies in parallel — `DenseStrategy` and `SparseStrategy` over Qdrant,
`LexicalStrategy` over Postgres (literal `ILIKE` + `websearch_to_tsquery`) — with
graceful degradation
(a strategy that times out or errors returns empty, not a crash), fuses with RRF
(`domain/retrieval/rrf.py`, pure function, weights/k passed in, no config coupling),
hydrates from Postgres (`PassageHydrationRepository`), optionally reranks
(below), and always expands the top-3 with neighbours + cited notes
(`Neighborhood`) — unconditionally, regardless of any query parameter.
`neighbours=true` does not gate that computation; it only controls whether
`GET /search`'s response *includes* the neighbours already sitting on the
passage (`_to_out` in `presentation/api/routers/search.py`) — `false` (the
default) just drops them from the payload. The only write permission anywhere in `search` is
logging an unanswered question to `dados/unanswered_questions.txt`
(`infrastructure/logging/unanswered_log.py`) — never to the acervo itself, and
only for one of the two ways a search can come back empty (see "O contrato
503" below).

**The search configuration is data (`search_config`), with a per-request
override of the list.** The strategy set, the RRF weights, `rrf_k`, the sparse
floor and `rerank_candidates` live in the active `search_config` row (see "O
crescimento", Fase 3), read through `ActiveSearchConfig` (30 s TTL, settings as
fallback) and applied by `SearchAcervo.resolve()` on every search; the response
path records the version in `search_log.config_version`. The process settings
(`STRATEGIES`, default `dense,lexical`; `SPARSE_MIN_TOP_SCORE`;
`RERANK_CANDIDATES`; and the code constants `weights` and `rrf_k = 60`) **only
seed version 1** at the first
`acervo infra start` (or the reader's first read of an empty table); after that,
changing them changes nothing until a new version is added (`POST
/search/config`) or activated (`POST /search/config/{version}/activate`).
`presentation/strategies.py` is still the one place that maps a name to an
adapter (`build_strategies`, the container's `strategy_factory`). `GET
/search?strategy=dense,sparse,lexical` overrides **only the list** for one
request: the active weights, `k` and sparse floor still hold. `sparse` is **out of the default**, and the bilingual
corpus made the case stronger rather than weaker: adding it to `dense,lexical`
costs four cross-lingual hits, two of which fall out of the returned eight
entirely. A Portuguese question now matches Portuguese *vocabulary* with high
confidence — in whichever book happens to be Portuguese, which for a question
about *Alice* is the wrong book. `presentation/container.py` is the only
composition root — `presentation/api/main.py` builds it once in the lifespan and
every router reads it off `app.state` (`presentation/api/deps.py`).

**Two noise floors, and one of them no longer fires.** RRF reads positions, never
scores, so a ranking of near-zero scores votes as loudly as a good one.
`SearchAcervo` drops the whole `sparse` list when its top score is below the
active configuration's `sparse_min_top_score` (`sparse_floor`; production
builds `SparseStrategy(min_top_score=0.0)` so the replay and the live search
cut in the same place), and keeps the fused order when every rerank score
falls below `rerank_min_top_score` (both 0.05; the first now in
`search_config`, the second still env-tunable). The sparse floor was calibrated
against a monolingual acervo, where a cross-lingual ranking scored 0.011–0.177 and
was therefore detectable as *weak*. With Portuguese books ingested the same
rankings score 0.097–0.868: the failure mode changed from a weak signal to a
confident wrong-book one, and no score threshold separates those — `all` and
`all (no floor)` now measure identically. The floor stays as a guard against empty
and genuinely noisy rankings; it is no longer the defence against cross-lingual
drift. See `docs/medicoes/2026-07-31-ablacao-4-livros.txt` §3.

**Rerank (`rerank=true`, opt-in).** `BgeReranker`
(`infrastructure/embeddings/bge_reranker.py`) scores `rerank_candidates` (12
since 2026-11-26; it was 40, and 16 before that)
hydrated passages **before** the cut to `top`, so it can promote what fusion
buried. It drives `transformers` directly rather than FlagEmbedding's
`FlagReranker`, which calls `tokenizer.prepare_for_model` — removed in
transformers 5.x. Deferred by design (`presentation/api/deps.get_reranker`):
loading it costs ~2GB most requests never touch, so the first `rerank=true`
request pays ~20s to load it and every request after reuses the cached
instance, guarded by a lock so two concurrent first requests can't load it
twice — set `PRELOAD_RERANKER=true` to pay that cost once in the lifespan
instead. It stays opt-in because it **ties on top-1** (81% either way) at ~3x
the latency — a reader who only looks at the first result gains nothing. It is
not, however, harmful: on top of the *current* default it improves top-3 (89% →
92%), recall@8 (93% → 95%) and MRR (0.854 → 0.864), and it is the only
configuration that recovers old-orthography questions (1/5 → 3/5). The earlier
verdict that it "makes results worse" was measured on top of `dense+sparse+lexical`
and did not survive being re-measured on top of what actually ships.

**Rerank em segundos (Fase 4a, 2026-11-26).** Na CPU desta máquina (Ryzen 7
5700X, torch `2.13.0+cpu`), 40 pares de até 1024 tokens em fp32 custavam ~70 s
por busca — no modelo, não no caminho da API (`tools/measure_rerank.py`: V0
dentro do processo 71 s = 70 s pela HTTP). Medido variante por variante nos 20
temas: int8 (`torch.ao.quantization.quantize_dynamic` nas Linear) 71 → 40 s
sem perda; lotes ordenados por tamanho (padding pago por lote, scores
devolvidos na ordem de entrada) 71 → 53 s, idêntico; 16 threads ~10%; 512
tokens perde 2 temas (descartado); bf16 é mais lento que fp32 neste CPU. Os
padrões agora são `RERANK_PRECISION=int8`, `RERANK_CANDIDATES=12`,
`RERANK_THREADS=16` (vale para o processo inteiro, BGE-M3 incluído),
`RERANK_MAX_LENGTH=1024`, `RERANK_BATCH=8`: ~11 s por busca com o mesmo
trecho@1 e MRR dos temas (75%, 0,80) e 95% de concordância de top-1 com a
configuração antiga. **A meta de 5 s não foi alcançada na CPU** (o custo é
~1 s por par; 8 candidatos dão ~9 s mas mudam o top-1 em 15% dos temas) — GPU
ou outro modelo ficam para decisão do usuário. Ver
`docs/medicoes/2026-11-26-rerank-latencia.txt`. O cache do `tools/evaluate.py
--rerank` (`CachingReranker`) é chaveado também por `rerank_fingerprint`
(modelo, comprimento, precisão, lote, ordenação, candidatos): mudar qualquer
um recalcula os pares, nunca reaproveita um score de outra configuração.

### O contrato 503

`SearchAcervo` devolve a mesmíssima lista de passagens vazia tanto quando nada
no acervo bate com a pergunta quanto quando toda estratégia simplesmente
falhou (Qdrant fora do ar, Postgres travado) — de dentro da busca as duas
situações são indistinguíveis, e um terminal lê as duas como "nada
encontrado". Sobre HTTP elas não são o mesmo fato: "nada encontrado" diz algo
sobre a *cobertura* do acervo; "toda estratégia falhou" diz algo sobre a sua
*saúde*, e só uma das duas deveria fazer um agente parar de perguntar. `GET
/search` separa as duas por conta própria, no handler
(`presentation/api/routers/search.py`), não em `SearchAcervo`:

- **Toda estratégia configurada avisou, e nada voltou**
  (`len(warnings) >= len(strategies) and warnings`) → **503**, `passages: []`,
  `warnings` preenchido. Não é registrada como sem resposta — um acervo
  quebrado não é uma lacuna de cobertura.
- **Sem avisos, só não bateu nada** → **200**, `passages: []`. É o único caso
  anexado a `dados/unanswered_questions.txt` (`container.log_unanswered`).

### Leitura: um capítulo inteiro, stopwords, aquecimento (Fase 4a)

- **`GET /fragments?book=<id>&division=<path>`** lista **todos** os fragmentos
  da divisão e das subdivisões, indexáveis ou não (um título ou epígrafe fora
  do índice faz parte do capítulo), em ordem de leitura
  (`FragmentRepository.page(..., division=)`, `LIKE` com `%`/`_` escapados).
  Exige exatamente um `book` (422) e uma divisão que exista nele (404). Sem
  `division`, nada muda: só indexáveis. `FragmentOut.indexable` diz qual é qual.
- **`GET /divisions/search`** ganha `warnings`: quando `q` é só stopwords na
  configuração de busca textual de algum livro do escopo
  (`DivisionRepository.stopword_configs`, `numnode(websearch_to_tsquery(...)) =
  0`) — `will` em inglês nunca casa título, e a lista vazia não deve parecer
  falta de capítulo.
- **Aquecimento.** O lifespan chama `main._warm_up` depois de
  `composition.build()` e antes de `_start_worker`: uma `encode_query` no
  BGE-M3 e, com `PRELOAD_RERANKER`, um par no cross-encoder. Bloqueia a subida
  (~15–25 s) de propósito: a API só aceita conexão já quente (medido em
  2026-11-26: primeira busca 0,49 s depois da subida). Falha vira aviso no log.
  `WARMUP=0` desliga. **`/health` ficou honesto:** `models.embedder` é
  `"loaded"` só com o modelo na memória (`BgeM3.loaded`), e `models.reranker`
  só com o cross-encoder carregado (`BgeReranker.loaded`).
- **O teste live do lifespan (`tests/test_api_live.py`) exige a 8001
  parada:** com ela de pé o processo do teste não pega o advisory lock da
  versão, fica standby e `"worker": "running"` falha por desenho. Sequência:
  fila vazia (`/jobs`) → parar a 8001 (pelo PID que escuta na porta, nunca
  pelo nome: as duas APIs são `acervo-api.exe`) → o teste → subir a 8001.

## Versões do acervo: um banco por versão

`ACERVO_VERSION` (`infrastructure/config/settings.py`) escolhe **qual acervo**
o processo lê e escreve. Cada versão tem o seu database no mesmo Postgres e o
suas coleções no mesmo Qdrant, então reingerir numa versão nova nunca
sobrescreve uma antiga:

| versão | database | coleções |
|---|---|---|
| `1.0` | `acervo` | `fragments`, `books`, `concepts`, `claims` |
| `1.0.1` | `acervo_v1_0_1` | `fragments_v1_0_1`, `books_v1_0_1`, `concepts_v1_0_1`, `claims_v1_0_1` |
| `1.1.0` | `acervo_v1_1_0` | `fragments_v1_1_0`, `books_v1_1_0`, `concepts_v1_1_0`, `claims_v1_1_0` |
| `1.1.1` | `acervo_v1_1_1` | `fragments_v1_1_1`, `books_v1_1_1`, `concepts_v1_1_1`, `claims_v1_1_1` |
| `1.2.0` | `acervo_v1_2_0` | `fragments_v1_2_0`, `books_v1_2_0`, `concepts_v1_2_0`, `claims_v1_2_0` |

A coleção `claims_*` (2026-12-10) só existe depois de um `acervo infra start`
da versão com este código.

**Desde 2026-11-30 (troca decidida pelo usuário) a produção é a 1.1.1:**

- **`1.1.1` — a de produção.** O forge-videos a lê na porta **8000** (onde
  procura, `acervo_url`) e o laço do crescimento está **ligado** nela
  (`enabled=true`, ciclo diário às 03:00). É uma **cópia** da 1.1.0, não
  uma herança: o database por `pg_dump | pg_restore`, os pontos das três
  coleções copiados um a um (id, payload, denso e esparso, conferidos ponto
  a ponto contra a origem: nenhum diferente, nenhum denso zerado) e o grafo
  reconstruído por `POST /admin/graph/rebuild` — nenhum livro reingerido,
  nenhuma chamada de LLM. Herdar teria reingerido e reanotado os 29 livros.
  Nada de ingestão, reindex nem backfill nela a partir do desenvolvimento.
  Sobe com a versão e a porta explícitas, pela venv (o `acervo-api` não está
  no PATH do PowerShell interativo):

  ```powershell
  $env:ACERVO_VERSION='1.1.1'; $env:API_PORT='8000'; & C:\dev\research\.venv\Scripts\acervo-api.exe
  ```

  O acompanhamento do crescimento fica em
  `docs/medicoes/crescimento-1.1.1.md`, uma entrada por dia.

  **Ordem obrigatória ao atualizar o código dela:** parar a API, rodar `acervo
  infra start` com as variáveis da 1.1.1, só então subir de novo — sem isso
  `/books` responde 500, os ajustes do crescimento falham e há erros de FK
  em `job_kind`/`job_state` (`gap_analysis`, `quota_exhausted`). O
  primeiro `gap_analysis` carrega o cross-encoder (~2 GB) e o mantém na
  memória do processo; daí em diante `RERANK_THREADS` vale para o processo
  inteiro, BGE-M3 incluído.

- **`1.1.0` — guardada, sem processo**, a volta atrás da 1.1.1: produção de
  2026-11-28 a 2026-11-30, subconjunto curado de 29 livros (lista e motivo
  em `docs/acervo-1.1.0.md`). Nada a lê nem grava.

- **`1.2.0` — a de desenvolvimento**, a constante `ACERVO_VERSION` do código.
  Herda a lista da 1.1.0 (`POST /admin/inherit`); mesma forma da 1.1.0. Serve
  na **8001**, e sobe também com a versão e a porta explícitas:

  ```powershell
  $env:ACERVO_VERSION='1.2.0'; $env:API_PORT='8001'; acervo-api
  ```

  **Cuidado com o `.env`:** hoje ele diz `API_PORT=8000` (e o padrão do código
  também é 8000). Então um `acervo-api` sem variáveis serve a 1.2.0 —
  vazia até ser herdada — **na 8000**: com a 1.1.0 de pé ele só falha ao
  abrir a porta, mas com a 1.1.0 parada o forge passa a ler a 1.2.0.
  Recomendado: pôr `API_PORT=8001` no `.env`, para que esquecer as variáveis
  deixe o forge sem resposta em vez de lendo o acervo errado.

- **`1.0.1` — guardada, sem processo.** 41 livros, o acervo que o forge lia
  até 2026-11-28. Nada a lê nem grava; fica como estava.

**Provisionar a 1.2.0** (uma vez): `acervo infra start` com as variáveis da
1.2.0, subir o `acervo-api` dela na 8001 e pedir a herança a ele:

```powershell
$env:ACERVO_VERSION='1.2.0'; $env:API_PORT='8001'
acervo infra start      # cria acervo_v1_2_0, o schema e as coleções *_v1_2_0
acervo-api              # a 1.2.0, na 8001
curl -X POST http://127.0.0.1:8001/admin/inherit -H 'Content-Type: application/json' -d '{"from": "1.1.0"}'
```

`/admin/inherit` só **lê** a 1.1.0 (conexão própria, somente leitura) e
enfileira um `ingest` por livro que ela tem e a 1.2.0 não.

**O agente (`python -m tools.agent`) fala com `--api`, padrão
`http://127.0.0.1:8000`:** sem `--api` ele dirige a 1.1.1 de produção, e tem
ferramentas que gravam (ingerir, reindexar, remover livro). A partir do
desenvolvimento, passe `--api http://127.0.0.1:8001`.

**Os testes `live`, `tools/evaluate.py`, `tools/evaluate_annotations.py` e
`tools/evaluate_themes.py` leem a versão do código, então medem a 1.2.0 por
padrão** — vazia até ser provisionada e herdada como acima. Medir a
produção (`$env:ACERVO_VERSION='1.1.1'`, com `$env:API_PORT='8000'` ou
`--api http://127.0.0.1:8000` nas ferramentas que falam HTTP) é **só com
as ferramentas de leitura** — `tools/evaluate.py`,
`tools/evaluate_themes.py` e `tools/evaluate_annotations.py` sem
`--annotate-gold` —, **nunca com o pytest**: `tests/conftest.py` pula todo
teste `live` quando a versão efetiva é `1.0`, `1.0.1`, `1.1.0` ou `1.1.1` ("protected
acervo version; live tests never run against production"), salvo um teste
marcado também `live_readonly` — marcador reservado a testes que
comprovadamente só leem, e hoje aplicado a nenhum. `--annotate-gold` grava
(enfileira jobs): usa `127.0.0.1:API_PORT` e se recusa a enfileirar numa API
de outra versão.

**A ordem da troca no dia é do usuário:** parar a 1.0.1 da 8000; rodar
`acervo infra start` com as variáveis da 1.1.0 e subi-la na 8000; depois
`acervo infra start` e a 1.2.0 na 8001. Nenhuma task para processos das
portas 8000/8001. **Antes de reiniciar o `acervo-api` de qualquer versão neste
código, rode `acervo infra start` com as variáveis daquela versão**
(`ACERVO_VERSION`, `API_PORT`): as tabelas e colunas do crescimento das Fases
1–4 são aditivas, e a API nunca aplica o schema.

`1.0` é o legado — tudo o que foi ingerido antes das versões existirem — e
mantém os nomes originais para que nada precise mudar de lugar. Sem a variável
vale a constante `ACERVO_VERSION` do código, **a versão atual da ingestão**:
suba-a (1.0.2, 1.1…) sempre que uma mudança em parsing, fragmentação ou schema
mudar a *forma* do que fica gravado, e anote o porquê no comentário ao lado.
`POSTGRES_DSN` nomeia só o servidor e o database base; `settings().postgres_dsn`
é ele com o database da versão. `acervo infra start` cria o database da versão
quando ele falta (`schema.ensure_database`, contra o database de manutenção
`postgres`), aplica o schema e cria as coleções. `GET /health` e `acervo infra
status` dizem qual versão o processo serve.

Duas versões ao mesmo tempo são dois processos: a API de produção numa versão,
e outra `acervo-api` com `ACERVO_VERSION`/`API_PORT` diferentes ingerindo na
nova — cada uma tem a sua tabela `job` e o seu worker. Dois processos na
**mesma** versão (outro `API_PORT`, por exemplo) podem conviver, mas só um roda
o worker: o primeiro a pegar o advisory lock do database da versão; o outro
fica standby — lê e enfileira, e o job dele é executado pelo dono do lock (ver
"Jobs"). Um processo com código de antes do lock não respeita isso: numa
atualização, pare o velho antes de subir o novo. Ao trocar, basta
reiniciar a de produção na versão nova. **Código que acrescenta tabelas (o
crescimento, por exemplo) pede `acervo infra start` com as variáveis da versão
antes do restart** — a API não aplica o schema, e sem as tabelas novas as rotas
que as usam respondem 500. **`acervo infra reset` apaga todas as
versões**, porque apaga os diretórios de dados.

Distinto de `chunker_version`: aquele é a identidade de retomada *dentro* de um
acervo (decide pular ou refazer um livro); `ACERVO_VERSION` decide *qual*
acervo.

## Persisted data

Postgres schema and column names are **English**, and so are the enumerated data
values. `schema_version` is now `'5.0'` and
`infrastructure/persistence/postgres/schema.sql` declares **87 tables**: 55 of
data and 32 of vocabulary (a Fase 3 da mente e as Fases 1 a 4 do crescimento
acrescentaram as que a lista abaixo ainda não nomeia: `concept_merge`,
`concept_link`, `concept_judgement`, `relation_run`, `relation_pair`,
`claim_relation`, `relation_kind`; as 15 da Fase 1 de "O crescimento":
`feedback_verdict`, `search_verdict`, `passage_verdict`, `search_origin`,
`gap_state` — vocabulário — `search_log`, `search_hit`, `search_feedback`,
`search_feedback_passage`, `search_judgement`, `search_judgement_passage`,
`gap`, `gap_question`, `growth_settings`, `growth_run`; e as 11 da Fase 2:
`gap_origin`, `gap_diagnosis`, `book_origin`, `attempt_state`, `mind_phase`,
`llm_role` — vocabulário — `growth_attempt`, `growth_book`,
`growth_author_skip`, `growth_state`, `growth_llm_call`; as 2 da Fase 3 do
crescimento: `search_config_origin` — vocabulário — e `search_config`; e as
5 da Fase 4: `growth_event_kind`, `improvement_kind`, `improvement_status` —
vocabulário — `growth_event` e `improvement`; e `growth_cycle_number`, o
número de cada ciclo por id do job, para um ciclo retomado manter o seu; e
as 4 da análise das lacunas e da mente completa, 2026-12-10, que as listas
abaixo já nomeiam: `analysis_stage` — vocabulário — `book_mind`,
`gap_analysis` e `gap_analysis_path`). A
Fase 2 também
acrescenta colunas, por `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`: em `gap`
(`origin`, `diagnosis`, `evidence`, `book_attempts`, `diagnosed_at`,
`closed_at`) e em `growth_settings` (os nove ajustes novos); e semeia
`invented`, `request` e `rerun` em `search_origin` e `growth_followup`,
`growth_mind` em `job_kind`. A Fase 3 do crescimento acrescenta
`search_log.config_version`, `gap.tune_attempts`, `gap.rechecked_config` (as
duas versões sem FK: o histórico não depende da tabela de configurações) e
`growth_settings.tune_min_net_wins`/`tune_judge_calls`, e semeia `tune` em
`search_origin` e `tune_search` em `job_kind`. A Fase 4 acrescenta
`growth_settings.writer_provider`/`writer_model` e
`growth_book.inherited_from` (`''` para livro não herdado), solta o `NOT
NULL` de `growth_book.completed_day` (`ALTER COLUMN ... DROP NOT NULL`,
idempotente: o livro herdado não tem dia), e semeia `writer` em `llm_role` e
`inherit_books` em `job_kind`. A de 2026-12-10 acrescenta
`growth_settings.mind_max_minutes`/`analysis_llm_calls` e semeia
`quota_exhausted` (terminal) em `job_state`, `gap_analysis` em `job_kind`,
`analysis` em `search_origin` e `gap_analysed` em `growth_event_kind`;
`growth_book.mind_phase` fica, sem ser lida nem escrita (a fase mora em
`book_mind`).

**As de dado:** `book`, `author`, `book_author`, `book_language`, `book_shelf`,
`book_subject`, `book_format`, `book_summary`, `book_toc_entry`, `shelf`,
`subject`, `division`, `illustration`, `fragment`, `fragment_mark`, `note`,
`note_reference`, `ingestion`, `job`, `schema_version`, `annotation_run`,
`fragment_annotation`, `concept`, `concept_alias`, `fragment_concept`, `claim`,
`claim_concept`, `book_mind`, `gap_analysis`, `gap_analysis_path`.

**As de vocabulário** — `division_role`, `division_type`, `voice`,
`fragment_type`, `mark_type`, `contribution`, `shelf_kind`, `job_kind`,
`job_state`, `ingestion_stage`, `ingestion_status`, `language`, `claim_stance`, `claim_speaker`,
`annotation_status`, `analysis_stage` — são semeadas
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

### O pool

`connect()` (`infrastructure/persistence/postgres/connection.py`) é pooled —
um `psycopg_pool.ConnectionPool` por processo, aberto no primeiro uso, com
`POSTGRES_POOL_SIZE` conexões de largura (padrão 16). Na CLI antiga isso não
comprava quase nada (um processo, um comando, pronto); na API é o que evita
que uma estratégia, uma hidratação e uma busca de vizinhos paguem cada uma um
handshake TCP e uma volta de autenticação a cada request — uma busca sozinha
pode segurar várias conexões ao mesmo tempo. `available()` — usada por
`acervo infra status` e `GET /health` — deliberadamente **não** passa pelo
pool: abre sua própria `psycopg.connect(..., connect_timeout=3)` de vida
curta, então um healthcheck reporta a alcançabilidade do próprio banco, não se
o pool por acaso tem uma conexão sobrando ociosa.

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
contagem (`set_total`/`advance`). Por isso `IngestBook` abre as 7 etapas
(`ReindexBook` as suas 3) e `StoreVectors` nunca abre nenhuma — é chamado por
casos de uso diferentes e não sabe que número é. `lifecycle._wait_ready` é a
exceção legítima: ele é dono da própria etapa **e** já sabe o total (um por
serviço), então passa `begin_stage(total=len(pending))`.

O default em todo lugar é `NullProgress`, então testes e scripts não passam
nada. Há dois renderers concretos, escolhidos por quem chama, não pelo
`ProgressReporter` em si: a CLI (`acervo infra`) injeta
`presentation/progress/rich_reporter.RichProgress`, que desenha um **painel
persistente** — todas as etapas planejadas, marcadas concluída/atual/pendente,
a atual com barra, linha de detalhe e tempo decorrido; a região `Live` fica
ligada da primeira etapa até o reporter fechar, por isso `paused()` existe. Fora
de terminal (saída redirecionada, CI) o renderer imprime linhas simples e
**descarta os `detail`**: uma linha por fragmento viraria centenas de linhas de
ruído no log. `rich` só pode ser importado em `presentation`, verificado por
`tests/test_dependency_rule.py::test_rendering_stays_in_presentation`. A API
injeta `presentation/api/progress.JobProgress` em vez disso — sem terminal
nenhum para desenhar, ela grava o mesmo estado (`stages`/`stage`/`done`/`total`/
`detail`/`notes`) num registro de job (ver "Jobs" acima), e é onde `advance()`
lê o pedido de cancelamento.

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
  the whole of `src/`, and confines `neo4j` to `infrastructure`.
- **Nenhum teste chama gutendex.com ou gutenberg.org.** A regra é imposta, não
  combinada: a fixture autouse `no_external_calls` (`tests/conftest.py`) remenda
  o transporte do `requests` e do `urllib` e levanta `ExternalCallInTest` para
  esses dois hosts e para os espelhos (`pglaf.org`, `xmission.com`,
  `mirrorservice.org`). Quem exercita a fonte substitui o fetch (`_get_json`,
  `fetch_html`) ou lê de `.cache_gutendex/`. Postgres, Qdrant, `acervo-api` e o
  LM Studio continuam alcançáveis — é dos testes `live` que eles vivem.
- `presentation/container.py` is the single composition root — new use cases get
  wired there, not scattered `if __name__ == "__main__"` instantiation.
- New dependencies go in `pyproject.toml` (`requirements.txt` only holds
  `-e .[test,agent]`); `domain/` itself stays stdlib-only even
  as the rest of the tree isn't dependency-light anymore.
- Fixed service versions: `postgres:18.6`, `qdrant/qdrant:v1.19.0` and
  `neo4j:5.26.0` (see `docker-compose.yml`). Note: the three services are
  bind-mounted to `dados/{postgres,qdrant}/` and `dados/neo4j/data`, not named Docker volumes — `docker compose down
  -v` does **not** clear that data; `infrastructure/provisioning/lifecycle.wipe()`
  removes the directories explicitly for this reason.
- **`qdrant-client` is pinned to the server's minor** (`>=1.19,<1.20`) in
  `pyproject.toml` (`requirements.txt` just installs it with `-e .`, so the pin
  lives there and only there). Not a style preference: a client
  several minors ahead of the server writes dense vectors that arrive as 1024
  zeros, in whole `_UPSERT_BATCH` chunks, silently. It happened on 2026-08-03 with
  1.18.0 against 1.12.4, and again on 2026-08-24 with 1.19.0 against the same
  server — the second time because the pin lived only in `requirements.txt` while
  `pip install -e .` resolves `pyproject.toml`. That is why there is now a
  single place.
- `postgres:18` moved the image's default `PGDATA` to `/var/lib/postgresql/18/docker`
  and the declared volume up to `/var/lib/postgresql`. `docker-compose.yml` sets
  `PGDATA` back to `/var/lib/postgresql/data` explicitly so the bind mount keeps
  holding the cluster. A major-version bump cannot read the previous `PGDATA`:
  it needs `pg_dump`/`pg_restore`, never a straight image swap.
