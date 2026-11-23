# Mente de conhecimento — Fase 3: relações entre autores — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Afirmações de autores diferentes que falam do mesmo conceito passam a ter uma relação tipada (`agrees`, `opposes`, `refines`, `answers`) com os dois trechos literais conferidos por código, e o forge pode perguntar `GET /concepts/search`, `/concepts/{id}/positions` e `/concepts/{id}/debate`.

**Architecture:** Três peças em ordem. (1) **Resolução de conceito** — o item 3 da Fase 2 que ficou para trás: os rótulos viram vetores numa coleção Qdrant própria, pares muito próximos se fundem, pares na faixa de dúvida vão a um juiz LLM, e a fusão é gravada em `concept_merge` para que a próxima anotação já caia no conceito canônico. (2) **`RelateBook`** — pares `ECHOES` entre livros de autores diferentes cujas afirmações compartilham conceito vão em lotes ao `RelationJudge`; o código confere âncora, vocabulário e lado de cada afirmação antes de gravar em `claim_relation`. (3) **Projeção e leitura** — `ProjectMind` copia conceitos, afirmações, autores e relações do Postgres para o Neo4j (derivado, recriável); os endpoints `/concepts/*` leem o **Postgres**, para que o forge continue respondido com o Neo4j fora.

**Tech Stack:** Python 3.12, Postgres 18 (psycopg 3), Qdrant 1.19 (`qdrant-client>=1.19,<1.20`), Neo4j 5.26 Community, BGE-M3 (`infrastructure/embeddings/bge_m3.py`), FastAPI, pytest (`-m live`), `infrastructure/llm` (`chat_model()`, padrão `codex`/`gpt-6.2-sol`).

**Spec:** `docs/superpowers/specs/2026-11-20-mente-de-conhecimento-design.md` (6.1, 6.2, 6.3, 6.4, 7 "Fase 2" item 3 e "Fase 3", 8, 9 D1–D3)

## Estado de partida (2026-11-22)

- Acervo de desenvolvimento **1.1.0** na porta 8001: 29 de 30 livros (`docs/acervo-1.1.0.md`; o 24401 espera o Gutendex parar de responder 503). A 1.0.1 (porta 8000) é do forge: **nenhuma escrita a partir desta fase**, e nenhum teste ou ferramenta desta fase aponta para ela.
- A 1.1.0 foi ingerida com `ANNOTATE_ON_INGEST=false` e não tem nenhuma anotação. Antes da Task 3, o prompt `a3` roda nos 16 livros de filosofia da 1.1.0, com um `POST /books/{id}/annotate` por livro (cerca de 3.600 fragmentos, umas 24 h de cota): 4280, 4363, 55201, 55761, 56852, 57628, 60333 (gabarito de anotação), 57634, 216, 2680 (temas de controle), 37358, 35958 (pares de livre-arbítrio), 1600, 1656, 1658, 34901 (Platão e Mill). Os 13 de ficção não são anotados. A Task 1 pode começar antes de a anotação terminar, mas as medições das Tasks 3 e 6 precisam dela.
- `ECHOES` na 1.1.0, medido em 2026-11-22: 64.984 arestas, todas ≥ 0,55 (o corte não filtra nada), mediana 0,632, p90 0,729, p99 0,782. Entre os livros de filosofia são 41.422 arestas: 37.415 ≥ 0,60, 26.504 ≥ 0,65, 13.050 ≥ 0,70, 3.240 ≥ 0,75 e 174 ≥ 0,80.
- Conceitos na 1.0.1 com `a2`: dos 1.142, 1.115 aparecem num livro só, e a "duração" de Bergson virou 7 conceitos. É o número que a Task 3 precisa mover.
- Suíte: 1109 testes unit passando.

## Global Constraints

- **D1:** nenhuma LLM durante a busca nem nas rotas de leitura (`/concepts/*` incluídas); nada gravado sem trecho literal conferido. Os dois juízes desta fase só rodam dentro de jobs no `JobWorker`.
- **Âncora literal:** `quote_a` precisa passar em `domain.annotation.anchor.anchored(quote_a, text_do_fragmento_de_claim_a)` (mínimo 3 palavras, mesma normalização da Fase 2), e `quote_b` o mesmo contra o fragmento de `claim_b`. Falhou → relação descartada e contada em `relations_rejected`.
- **Vocabulário:** `RELATIONS = ("agrees", "opposes", "refines", "answers")`, gravado em minúsculas e projetado no Neo4j como `AGREES|OPPOSES|REFINES|ANSWERS`. `agrees` e `opposes` são simétricas; `refines` e `answers` são orientadas: `claim_a REFINES claim_b` quer dizer que `a` qualifica, estreita ou estende `b`, e `claim_a ANSWERS claim_b` quer dizer que `a` responde a `b`.
- **Só posições se relacionam:** afirmações com `stance` em `RELATABLE_STANCES = ("asserts", "rejects", "reports")`. `example`, `hypothesis` e `reductio` não são posições de ninguém e ficam fora dos lotes.
- **Só autores diferentes:** um par candidato liga dois livros **sem autor em comum** (`book_author`). James vol. 1 (57628) contra James vol. 2 (57634) não é debate.
- **Uma relação por par de afirmações:** as duas afirmações compartilham ao menos um conceito (`claim_concept`, depois da resolução da Task 3). É a regra "pares ECHOES cujas afirmações compartilham conceito" da spec 7, aplicada por afirmação e não por fragmento.
- **Postgres é a verdade, Neo4j é derivado:** tabelas novas, aditivas (`CREATE TABLE IF NOT EXISTS`, seeds `ON CONFLICT DO NOTHING`); `schema_version` continua `'5.0'`; `ACERVO_VERSION` não sobe. `claim_relation` referencia `claim(id) ON DELETE CASCADE`: a reanotação de um fragmento apaga as relações das afirmações dele, e a identidade de retomada (Task 4) faz o par ser julgado de novo. **Nunca `acervo infra reset`.**
- **Cota:** sem retry que gaste cota. `LLMAuthError`/`LLMUsageLimitError` viram `AnnotatorUnavailable` (a mesma exceção da Fase 2, reaproveitada pelos dois juízes); 3 lotes seguidos com falha param o job com o progresso gravado.
- **Exemplos dos prompts são inventados:** nenhum dos dois `SYSTEM_PROMPT` desta fase pode dividir uma sequência de 4 palavras com o texto da amostra de auditoria nem com as âncoras do gabarito de anotação. O teste da Fase 2 (`test_prompt_shares_no_text_with_the_gold`) ganha os dois prompts novos.
- Configuração nova em `settings()`, todas por variável de ambiente: `CONCEPT_NEIGHBOURS_K=8`, `CONCEPT_JUDGE_MIN=0.80`, `CONCEPT_MERGE_SCORE=0.92`, `RELATE_MIN_ECHO=0.65`, `RELATE_BATCH_MAX=4`, `RELATE_BATCH_WORDS=2400`. Os dois limites de conceito e o de eco são **pontos de partida**, e as Tasks 3 e 6 os medem antes de valerem para o acervo inteiro.
- `domain/` stdlib-only; `application/` não importa `infrastructure`; `neo4j` e `infrastructure.llm` só em `infrastructure/` (`tests/test_dependency_rule.py`, `tests/test_stores.py`).
- Identificadores, docstrings e comentários em inglês; prosa de docs em português.

## Review Focus

- **Reanotar um fragmento que já tem relações** (`force=true` ou prompt novo): as afirmações antigas somem, as relações delas caem em cascata, e o próximo `relate` julga o par de novo porque a impressão digital das afirmações mudou. Teste na Task 4: `test_reannotated_fragment_is_judged_again`.
- **Mesmo autor em dois livros** (James 57628 e 57634, que se ecoam muito): nenhum par candidato entre eles. Teste na Task 4: `test_same_author_books_are_never_paired`.
- **Juiz devolve uma afirmação que não estava no par, duas do mesmo lado, ou a ordem trocada:** a estranha e a de um lado só são descartadas e contadas; a ordem trocada é aceita **se** cada citação conferir no fragmento da sua própria afirmação, porque a direção de `refines`/`answers` é decisão do juiz. Teste na Task 4: `test_judge_sides_are_checked_per_claim`.
- **Fusão em cadeia** (A fundido em B, depois B fundido em C): a linha `concept_merge` de A passa a apontar para C, nada se perde na cascata do `DELETE` de B, e uma anotação nova com o rótulo de A cai em C. Teste na Task 1: `test_merge_chain_repoints_earlier_merges`.
- **Neo4j fora durante `project_mind`:** o job falha com a mensagem do driver, e `GET /concepts/*` continua respondendo 200, porque lê o Postgres. Teste na Task 5 (`test_project_fails_cleanly_without_neo4j`) e na Task 6 (`test_concept_routes_do_not_touch_neo4j`).

---

### Task 1: Fusão de conceitos no Postgres — `concept_merge`, `concept_link` e o redirecionamento na anotação

**Files:**
- Create: `src/domain/annotation/resolution.py`
- Modify: `src/domain/annotation/ports.py` (porta `ConceptStore`), `src/infrastructure/persistence/postgres/schema.sql` (tabelas novas depois de `claim_concept`), `src/infrastructure/persistence/postgres/repositories/annotation_repository.py` (`save_fragment` e os métodos de `ConceptStore`)
- Test: `tests/test_concept_resolution_domain.py`, `tests/test_annotation_repository_live.py` (live)

**Interfaces:**
- Produces (em `domain/annotation/resolution.py`, `@dataclass(frozen=True)`):
  - `CONCEPT_VERDICTS = ("same", "broader", "narrower", "related", "distinct")`.
  - `ConceptLabel(id: int, key: str, label_en: str, label_pt: str, books: int, fragments: int, quotes: tuple[str, ...])` — `quotes` são até 2 citações de `fragment_concept`, para o juiz ver o uso.
  - `ConceptPair(a: ConceptLabel, b: ConceptLabel, score: float)`.
  - `ConceptVerdict(a_id: int, b_id: int, verdict: str)`.
  - `canonical(a: ConceptLabel, b: ConceptLabel) -> tuple[ConceptLabel, ConceptLabel]` — `(fica, sai)`: fica o que aparece em mais livros, depois em mais fragmentos, depois o de menor `id`.
- Produces (em `ports.py`), `ConceptStore(Protocol)`:
  - `labels() -> list[ConceptLabel]`
  - `merge(from_id: int, into_id: int, method: str, score: float, prompt_version: str = "") -> None` — `method` ∈ `("vector", "judge")`.
  - `link(a_id: int, b_id: int, kind: str) -> None` — `kind` ∈ `("broader", "related")`; `a broader b` quer dizer que `a` é o conceito mais geral.
  - `judged(prompt_version: str) -> set[tuple[str, str]]` — pares de `key` já julgados, ordenados.
  - `record_verdict(a_key: str, b_key: str, verdict: str, prompt_version: str) -> None`.
- Schema:
  - `concept_merge (key TEXT PRIMARY KEY, into_id BIGINT NOT NULL REFERENCES concept(id) ON DELETE CASCADE, method TEXT NOT NULL CHECK (method IN ('vector','judge')), score REAL NOT NULL, prompt_version TEXT NOT NULL DEFAULT '', merged_at TIMESTAMPTZ NOT NULL DEFAULT now())`
  - `concept_link (a_id BIGINT REFERENCES concept(id) ON DELETE CASCADE, b_id BIGINT REFERENCES concept(id) ON DELETE CASCADE, kind TEXT NOT NULL CHECK (kind IN ('broader','related')), PRIMARY KEY (a_id, b_id, kind))`
  - `concept_judgement (a_key TEXT, b_key TEXT, verdict TEXT NOT NULL, prompt_version TEXT, judged_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (a_key, b_key, prompt_version))` — guarda também os `distinct`, para não perguntar de novo.

`merge` numa transação: (1) `UPDATE concept_merge SET into_id = into WHERE into_id = from` (cadeias); (2) `INSERT INTO concept_merge (key do from, into, ...)`; (3) mover `fragment_concept`, `claim_concept`, `concept_alias` e `concept_link` de `from` para `into` com `ON CONFLICT DO NOTHING`; (4) acrescentar `label_en` de `from` como alias de `into`; (5) `DELETE FROM concept WHERE id = from`. `save_fragment` resolve `key → concept_merge.into_id` **antes** do `INSERT … ON CONFLICT (key)`.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_concept_resolution_domain.py::test_canonical_prefers_wider_concept` — o conceito em 3 livros fica contra o de 1; com empate de livros, o de mais fragmentos; com empate total, o de menor `id`.
  - live `test_merge_moves_rows_and_redirects_future_annotations` — dois livros de teste com "Duration" e "Real duration"; `merge(real, duration, "vector", 0.95)`; depois disso `fragment_concept` e `claim_concept` apontam para "Duration", `concept` não tem mais "real duration", e um `save_fragment` novo com `label_en="Real Duration"` grava em "Duration" sem criar linha em `concept`.
  - live `test_merge_chain_repoints_earlier_merges` — A→B e depois B→C: `concept_merge` tem `a`→C e `b`→C, e um rascunho com o rótulo de A cai em C.
  - live `test_link_and_verdicts_are_idempotent` — `link` duas vezes cria uma linha; `record_verdict` + `judged("c1")` devolve o par ordenado.

- [ ] **Step 2: Run to verify they fail**

Run: `pytest tests/test_concept_resolution_domain.py -v` e `pytest -m live tests/test_annotation_repository_live.py -k "merge or link" -v`
Expected: FAIL (`ImportError: resolution`, `AttributeError: merge`)

- [ ] **Step 3: Implement** `resolution.py`, as três tabelas, os cinco métodos de `ConceptStore` em `AnnotationRepository` e o redirecionamento em `save_fragment`.

- [ ] **Step 4: Run to verify they pass**, mais `pytest -m live tests/test_annotate_book_live.py` (a anotação de sempre não pode mudar).

- [ ] **Step 5: Commit** — `feat(annotation): concept merges recorded and honoured by later annotations`

---

### Task 2: Vetores de rótulo — a coleção `concepts` no Qdrant

**Files:**
- Create: `src/infrastructure/persistence/qdrant/concept_vectors.py`
- Modify: `src/infrastructure/persistence/qdrant/collections.py` (`concepts_collection` com o mesmo sufixo de versão de `fragments`/`books`; `create_collections()` a cria, só densa, 1024, cosseno), `src/infrastructure/config/settings.py` (`concepts_collection`, `concept_neighbours_k`, `concept_judge_min`, `concept_merge_score`), `src/domain/annotation/ports.py` (porta `ConceptNeighbours`)
- Test: `tests/test_concept_vectors_live.py` (live), `tests/test_acervo_version.py` (nome da coleção por versão)

**Interfaces:**
- Consumes: `ConceptLabel` (Task 1), `EmbeddingModel.encode_documents` (`domain/embeddings/ports.py`).
- Produces: `ConceptNeighbours(Protocol)`:
  - `sync(labels: list[ConceptLabel]) -> int` — upsert do texto `f"{label_en} — {label_pt}"` para os ids sem ponto ou com texto mudado (fingerprint `sha256` do texto no payload); apaga os pontos de conceitos que não existem mais. Devolve quantos codificou.
  - `neighbours(concept_id: int, k: int, min_score: float) -> list[tuple[int, float]]` — sem o próprio conceito.
- `ConceptVectorRepository` aplica a mesma guarda de vetor zerado de `StoreVectors._reject_zero_vectors` (`shared.exceptions.ZeroDenseVector`).

- [ ] **Step 1: Write the failing tests**
  - live `test_sync_is_incremental` — `sync` de 3 rótulos devolve 3; repetir devolve 0; mudar o `label_pt` de um devolve 1; remover um apaga o ponto dele.
  - live `test_neighbours_find_the_variant` — "Duration — duração" tem "Real duration — duração real" entre os vizinhos com score ≥ 0,80, e "Habit — hábito" não aparece.
  - `test_concepts_collection_follows_the_version` — `1.1.0` → `concepts_v1_1_0`; `1.0` → `concepts`.

- [ ] **Step 2–4:** rodar, implementar, rodar (`pytest -m live tests/test_concept_vectors_live.py tests/test_dense_integrity_live.py`).

- [ ] **Step 5: Commit** — `feat(qdrant): concept label vectors in their own collection`

---

### Task 3: `ResolveConcepts` — fundir por vizinhança, desempatar por LLM, medir

**Files:**
- Create: `src/application/annotation/resolve_concepts.py`, `src/infrastructure/annotation/llm_concept_judge.py`, `tools/measure_concepts.py`
- Modify: `src/domain/annotation/ports.py` (porta `ConceptJudge`), `src/domain/jobs/job.py` (`JobKind.RESOLVE_CONCEPTS = "resolve_concepts"`), `schema.sql` (`job_kind` ganha `'resolve_concepts'`), `src/presentation/container.py`, `src/presentation/api/handlers.py`, `src/presentation/api/routers/annotations.py` (`POST /admin/concepts/resolve`, 202 + job)
- Test: `tests/test_resolve_concepts.py`, `tests/test_llm_concept_judge.py`, `tests/test_evaluate_annotations.py` (os prompts novos no teste de texto compartilhado)

**Interfaces:**
- Consumes: `ConceptStore` (Task 1), `ConceptNeighbours` (Task 2).
- Produces: `ConceptJudge(Protocol)`: `provider`, `model`, `prompt_version`; `judge(pairs: list[ConceptPair]) -> list[ConceptVerdict]`. `LLMConceptJudge.prompt_version = "c1"`, lotes de até 20 pares, JSON Schema `{"verdicts": [{"a": int, "b": int, "verdict": enum CONCEPT_VERDICTS}]}`.
- Produces: `ResolveConcepts(store, neighbours, judge, k, judge_min, merge_score, progress)` com `__call__(dry_run: bool = False) -> dict` → `{"concepts_before", "concepts_after", "merged_vector", "merged_judge", "linked", "distinct", "judged_pairs", "multi_book_before", "multi_book_after"}`. Etapas `1/2 concept vectors` e `2/2 resolve`.

Regra, nesta ordem: `sync` → para cada conceito, os vizinhos com score ≥ `judge_min` (pares ordenados, cada um uma vez) → score ≥ `merge_score` funde direto (`method="vector"`) → na faixa `[judge_min, merge_score)`, o par vai ao juiz se não estiver em `judged(prompt_version)` → `same` funde (`method="judge"`), `broader`/`narrower` viram `link(geral, específico, "broader")`, `related` vira `link(..., "related")`, `distinct` só fica registrado. A fusão sempre usa `canonical()`. Um par cujo conceito já foi fundido no mesmo job é pulado. `dry_run=True` faz tudo menos escrever e devolve os mesmos contadores.

O prompt `c1` diz: `same` só quando os dois rótulos nomeiam a mesma noção na obra ("Duration" e "Real duration" em Bergson); um qualificador que muda a noção ("Free will" e "Will") é `broader`; mesma área sem ser a mesma noção é `related`. Exemplos inventados, nunca tirados do acervo.

- [ ] **Step 1: Write the failing tests** (`tests/test_resolve_concepts.py`, com `ConceptStore`, `ConceptNeighbours` e `ConceptJudge` falsos)
  - `test_high_score_merges_without_the_judge` — par 0,95 funde com `method="vector"`, e o juiz não é chamado.
  - `test_band_goes_to_the_judge_once` — par 0,85 vai ao juiz; uma segunda execução com o mesmo `prompt_version` não chama o juiz.
  - `test_broader_and_related_become_links` — `broader` (a, b) grava `link(a, b, "broader")`; `narrower` (a, b) grava `link(b, a, "broader")`.
  - `test_pair_of_an_already_merged_concept_is_skipped` — A~B 0,95 e A~C 0,85: depois que A se funde, o par A~C não vai ao juiz como A.
  - `test_dry_run_writes_nothing` — `merge`, `link` e `record_verdict` nunca chamados; contadores preenchidos.
  - `test_three_failed_judge_batches_stop_the_job` — o juiz levanta `ValueError` três vezes seguidas → `AnnotatorUnavailable`, e o que já foi fundido fica.
  - `tests/test_llm_concept_judge.py::test_reply_with_unknown_ids_is_dropped` — um veredito com id fora do lote some do retorno.

- [ ] **Step 2–4:** rodar, implementar, rodar (`pytest tests/test_resolve_concepts.py tests/test_llm_concept_judge.py tests/test_evaluate_annotations.py`).

- [ ] **Step 5: Medir, antes de escrever no acervo.** Com a anotação dos 16 livros terminada:

Run: `python tools/measure_concepts.py --dry-run`. Ele faz um `ResolveConcepts(dry_run=True)` com o juiz real e imprime os contadores, mais 30 pares fundidos por vetor e 30 pares `same` do juiz, sorteados com semente fixa.
Expected: a pessoa lê os 60 pares. Se mais de 3 dos 30 por vetor estiverem errados, subir `CONCEPT_MERGE_SCORE` em 0,02 e repetir. Anotar o resultado em `docs/medicoes/2026-11-XX-resolucao-de-conceitos.txt`.

- [ ] **Step 6: Resolver de verdade:** `POST /admin/concepts/resolve` na 8001. **Pronto quando** `multi_book_after` for pelo menos o triplo de `multi_book_before`, e os 7 rótulos da "duração" de Bergson forem 1 conceito, ou 1 conceito mais `broader`.

- [ ] **Step 7: Commit** — `feat(annotation): resolve concepts by label neighbourhood, LLM breaks ties`

---

### Task 4: `RelateBook` — relações entre afirmações de autores diferentes

**Files:**
- Create: `src/domain/relations/__init__.py`, `drafts.py`, `ports.py`; `src/application/relations/__init__.py`, `relate_book.py`; `src/infrastructure/relations/__init__.py`, `llm_relation_judge.py`; `src/infrastructure/persistence/postgres/repositories/relation_repository.py`
- Modify: `schema.sql` (tabelas abaixo; `job_kind` ganha `'relate'` e `'relate_backfill'`), `src/infrastructure/persistence/neo4j/repositories/graph_repository.py` (`pairs_for_book`), `src/domain/thoughts/ports.py` (`EchoReader.pairs_for_book`), `src/domain/jobs/job.py`, `src/infrastructure/config/settings.py`, `src/presentation/container.py`, `src/presentation/api/handlers.py`, novo `src/presentation/api/routers/relations.py` (registrado em `main.py`)
- Test: `tests/test_relations_domain.py`, `tests/test_relate_book.py`, `tests/test_llm_relation_judge.py`, `tests/test_relation_repository_live.py` (live), `tests/test_evaluate_annotations.py` (prompt `r1` no teste de texto compartilhado)

**Interfaces:**
- Produces (em `domain/relations/drafts.py`, `@dataclass(frozen=True)`):
  - `RELATIONS`, `RELATABLE_STANCES` (Global Constraints).
  - `ClaimRef(id: int, book_id: int, path: str, text_pt: str, stance: str, speaker: str, speaker_name: str, quote: str, concept_ids: frozenset[int])`
  - `Side(book_id: int, path: str, text: str, breadcrumb: str, authors: tuple[str, ...], claims: tuple[ClaimRef, ...])`
  - `PairInput(key: str, a: Side, b: Side, echo_score: float, shared_concepts: tuple[str, ...])` — `key = f"{a.book_id}:{a.path}|{b.book_id}:{b.path}"`, com `a` no livro de menor id (a mesma orientação de `domain.thoughts.echo.aggregate`).
  - `RelationDraft(pair_key: str, claim_a: int, claim_b: int, relation: str, quote_a: str, quote_b: str, note_pt: str)`
  - `claims_fingerprint(a: Side, b: Side) -> str` — sha256 dos ids de afirmação ordenados dos dois lados. Muda quando qualquer lado é reanotado.
- Produces (em `domain/relations/ports.py`):
  - `RelationJudge(Protocol)`: `provider`, `model`, `prompt_version`; `judge(pairs: list[PairInput]) -> list[RelationDraft]`.
  - `RelationStore(Protocol)`: `sides(book_id: int, path: str) -> Side | None` (só afirmações em `RELATABLE_STANCES`); `authors_overlap(a_book: int, b_book: int) -> bool`; `done(prompt_version: str) -> dict[str, str]` (`pair_key` → fingerprint dos pares `ok`); `start_run(book_id, provider, model, prompt_version, total) -> int`; `save_pair(run_id, pair: PairInput, fingerprint: str, relations: list[RelationDraft]) -> None`; `mark_failed(run_id, pair_key, fingerprint, error) -> None`; `update_run(run_id, counters)`; `finish_run(run_id, status, counters, error=None)`.
- Produces: `EchoReader.pairs_for_book(book_id: int, min_score: float) -> list[Echo]` — todas as arestas do livro com `score >= min_score`, sem `LIMIT`.
- Schema:
  - `relation_kind (relation TEXT PRIMARY KEY)` semeada com `RELATIONS`.
  - `relation_run` com as colunas de `annotation_run` trocando `fragments_*`/`concepts_kept`/`claims_kept`/`quotes_rejected` por `pairs_total`, `pairs_done`, `pairs_failed`, `relations_kept`, `relations_rejected`.
  - `relation_pair (book_a INTEGER, path_a TEXT, book_b INTEGER, path_b TEXT, fingerprint TEXT NOT NULL, prompt_version TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('ok','error')), error TEXT, run_id BIGINT REFERENCES relation_run(id) ON DELETE SET NULL, judged_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (book_a, path_a, book_b, path_b), FOREIGN KEY (book_a) REFERENCES book(id) ON DELETE CASCADE, FOREIGN KEY (book_b) REFERENCES book(id) ON DELETE CASCADE)`.
  - `claim_relation (id BIGSERIAL PRIMARY KEY, claim_a BIGINT NOT NULL REFERENCES claim(id) ON DELETE CASCADE, claim_b BIGINT NOT NULL REFERENCES claim(id) ON DELETE CASCADE, relation TEXT NOT NULL REFERENCES relation_kind(relation), quote_a TEXT NOT NULL, quote_b TEXT NOT NULL, note_pt TEXT NOT NULL DEFAULT '', echo_score REAL NOT NULL, run_id BIGINT REFERENCES relation_run(id) ON DELETE SET NULL, UNIQUE (claim_a, claim_b, relation))`.
- Rotas: `POST /books/{id}/relate` (corpo opcional `{"force": bool}`, job `relate`, etapa única `1/1 relate`, 404 sem livro), `POST /admin/relations/backfill` (job `relate_backfill`, etapa `1/1 relate books`, mesma semântica de parada do `annotate_backfill`), `GET /books/{id}/relations?limit=50` (somente leitura: execuções e relações).

`RelateBook.candidates(book_id: int, min_echo: float) -> list[PairInput]` faz os quatro primeiros passos abaixo e não chama o juiz (a Task 6 usa para calibrar). `RelateBook.__call__(book_id: int, force: bool = False) -> dict`, nesta ordem: arestas de `pairs_for_book(book_id, RELATE_MIN_ECHO)` → descarta as de livros com autor em comum → monta os dois `Side` → descarta o par se nenhuma afirmação de `a` dividir conceito com uma de `b` → pula o par cujo `done()[key]` é igual ao fingerprint atual (a não ser com `force`) → lotes de até `RELATE_BATCH_MAX` pares ou `RELATE_BATCH_WORDS` palavras (texto dos dois lados) → juiz → porta de código por rascunho. A porta aceita um rascunho quando: `relation` ∈ `RELATIONS`; `claim_a` e `claim_b` são afirmações do par, **uma de cada lado**, em qualquer ordem; as duas dividem ao menos um conceito; `quote_a` confere no texto do lado de `claim_a`, e `quote_b` no lado de `claim_b`. O resto é descartado e contado em `relations_rejected`. Par respondido sem relação nenhuma é `ok` com zero relações: "não se relacionam" é uma resposta. Par que o juiz não nomeia vira `error` ("no judgement returned"). Contadores: `{"book_id", "candidates", "skipped", "judged", "failed", "relations", "relations_rejected", "anchor_rate"}`.

O prompt `r1` recebe, por par, os dois trechos inteiros, o `breadcrumb`, os autores e as afirmações numeradas pelo id com `stance`, `speaker` e `concepts`, e pede no máximo 3 relações por par, só entre afirmações que dividem conceito. Diz quando usar cada relação, que `note_pt` tem uma frase, e que a citação de cada lado é a frase onde a relação aparece, copiada literalmente. Exemplos inventados.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_relations_domain.py::test_fingerprint_changes_with_claims` — mesmo conjunto de ids, mesma impressão; um id a mais ou trocado, outra.
  - `tests/test_relate_book.py` (fakes de `EchoReader`, `RelationStore`, `RelationJudge`):
    - `test_same_author_books_are_never_paired` — aresta entre 57628 e 57634 com `authors_overlap=True` → zero candidatos, juiz não chamado.
    - `test_pair_without_shared_concept_is_not_sent`.
    - `test_judge_sides_are_checked_per_claim` — rascunho com `claim_a` do lado `b` e `claim_b` do lado `a`, citações conferindo cada uma no seu lado: aceito. Duas afirmações do mesmo lado: rejeitado. Id fora do par: rejeitado. `quote_a` que só existe no texto do outro lado: rejeitado.
    - `test_unshared_concept_relation_is_rejected` — as duas afirmações de lados diferentes, mas sem conceito em comum.
    - `test_reannotated_fragment_is_judged_again` — `done()` com fingerprint velho → o par vai ao juiz; com fingerprint igual → pulado.
    - `test_no_relation_is_an_answer` — juiz devolve zero relações para um par: `save_pair` com lista vazia, e o par não volta na próxima execução.
    - `test_missing_pair_is_marked_failed` e `test_three_failed_batches_stop_the_book`.
  - live `tests/test_relation_repository_live.py::test_relations_cascade_with_their_claims` — grava uma relação e reanota o fragmento de `claim_a` com `AnnotationRepository.save_fragment`: a relação some e `relation_pair` continua lá, com o fingerprint antigo.
  - live `test_pairs_for_book_has_no_limit` (em `tests/test_graph_repository_live.py`) — um livro com 120 arestas ≥ 0,65 devolve as 120.

- [ ] **Step 2–4:** rodar, implementar, rodar (`pytest tests/test_relations_domain.py tests/test_relate_book.py tests/test_llm_relation_judge.py tests/test_dependency_rule.py tests/test_stores.py` e `pytest -m live tests/test_relation_repository_live.py tests/test_graph_repository_live.py`).

- [ ] **Step 5: Commit** — `feat(relations): RelateBook judges echoed claims of different authors`

---

### Task 5: `ProjectMind` — conceitos, afirmações, autores e relações no Neo4j

**Files:**
- Create: `src/application/thoughts/project_mind.py`
- Modify: `src/domain/thoughts/ports.py` (`MindWriter`, `MindSource`), `src/infrastructure/persistence/neo4j/repositories/graph_repository.py` (`replace_mind`), `src/infrastructure/persistence/neo4j/constraints.cypher` (`(v, id)` para `Concept` e `Claim`, `(v, key)` para `Author`), `src/infrastructure/persistence/postgres/repositories/relation_repository.py` (`MindSource`), `src/presentation/api/handlers.py` (o `graph_rebuild` ganha a etapa `2/2 project mind`; job novo `project_mind`, etapa `1/1 project mind`), `src/domain/jobs/job.py`, `schema.sql` (`job_kind` `'project_mind'`), `src/presentation/api/routers/graph.py` (`POST /admin/mind/project`)
- Test: `tests/test_project_mind.py`, `tests/test_mind_derivable_live.py` (live)

**Interfaces:**
- Produces: `MindSource.snapshot() -> dict` com as listas `concepts`, `concept_links`, `authors`, `wrote`, `claims`, `discusses`, `about`, `spoken_by`, `relations`. Cada item é um `dict` com chaves estáveis, ordenado, para que duas leituras do mesmo banco sejam iguais.
- Produces: `MindWriter.replace_mind(snapshot: dict) -> dict` — numa sessão: apaga os nós `Concept`, `Claim` e `Author` da versão (`DETACH DELETE` em lotes, como `wipe_version`) e grava o snapshot com `UNWIND` em lotes de 1000; devolve as contagens.
- Produces: `ProjectMind(source, writer, progress)` com `__call__() -> dict`.

Forma no grafo (spec 6.1): `(:Author {v, key, name})-[:WROTE]->(:Book)`; `(:Fragment)-[:DISCUSSES {quote}]->(:Concept {v, id, key, label_en, label_pt, aliases})`; `(:Concept)-[:BROADER|RELATED]->(:Concept)`; `(:Fragment)-[:STATES]->(:Claim {v, id, text_pt, stance, speaker, speaker_name, quote})-[:ABOUT]->(:Concept)`; `(:Claim)-[:SPOKEN_BY]->(:Author)`; `(:Claim)-[:AGREES|OPPOSES|REFINES|ANSWERS {quote_a, quote_b, note_pt, echo_score}]->(:Claim)`. `Author.key` é `concept_key(name)`. `SPOKEN_BY`: `speaker="author"` liga aos autores do livro; `editor`, `translator` e `quoted` ligam a `speaker_name` quando ele não é vazio; `character` não liga a ninguém (o `speaker` fica na propriedade).

- [ ] **Step 1: Write the failing tests**
  - `tests/test_project_mind.py::test_spoken_by_rules` — com uma fonte falsa: `author` vazio → os 2 autores do livro; `quoted` "Zeno" → `Author` "zeno"; `character` → nenhum `SPOKEN_BY`.
  - `test_project_fails_cleanly_without_neo4j` — o writer levanta `ServiceUnavailable` → a exceção sobe do caso de uso e nada em Postgres é tocado.
  - live `tests/test_mind_derivable_live.py::test_projection_is_derivable` — projetar, contar nós e arestas por tipo, projetar de novo: contagens idênticas, e as arestas `ECHOES` e a estrutura não mudam (mesma propriedade de `test_graph_derivable_live.py`).

- [ ] **Step 2–4:** rodar, implementar, rodar (mais `pytest -m live tests/test_graph_derivable_live.py`).

- [ ] **Step 5: Commit** — `feat(graph): project concepts, claims, authors and relations into Neo4j`

---

### Task 6: Leitura para o forge, auditoria e medição

**Files:**
- Create: `src/presentation/api/routers/concepts.py`, `src/presentation/api/schemas/concepts.py`, `src/infrastructure/persistence/postgres/repositories/concept_reader.py`, `tools/audit_relations.py`, `tests/gold/relations/` (amostra de auditoria)
- Modify: `src/presentation/api/main.py` (router), `docs/COMANDOS.md`, `docs/COMO_USAR.md`, `CLAUDE.md` (seção "As relações (Fase 3)"), `docs/acervo-1.1.0.md` (o que está anotado e relacionado)
- Test: `tests/test_concepts_api.py`, `tests/test_concepts_live.py` (live), `tests/test_audit_relations.py`

**Interfaces:**
- `GET /concepts/search?q=&limit=20` → `{"concepts": [{"id", "label_en", "label_pt", "aliases", "books", "claims"}]}`. Casa `concept_key(q)` contra `concept.key`, `concept_alias.key` e `concept_merge.key` (igualdade primeiro, depois prefixo), ordenado por `books DESC, claims DESC`. `q` vazio → 422.
- `GET /concepts/{id}/positions?limit=100` → `{"concept": {...}, "positions": [{"author", "book_id", "title", "claims": [{"id", "path", "text_pt", "stance", "speaker", "speaker_name", "quote"}]}]}`. Agrupado pelo autor que sustenta a afirmação, pela mesma regra de `SPOKEN_BY` da Task 5; `character` agrupa sob o autor do livro, com `speaker: "character"`. Id fundido (presente em `concept_merge`) → **308** para o canônico; id inexistente → 404.
- `GET /concepts/{id}/debate?limit=50` → `{"concept": {...}, "relations": [{"relation", "a": {claim + author + book}, "b": {...}, "quote_a", "quote_b", "note_pt", "echo_score"}]}` — relações em que as duas afirmações são `ABOUT` o conceito.
- `python tools/audit_relations.py --sample 40 --seed 20261122` → grava `tests/gold/relations/audit-<data>.json`: 40 relações sorteadas, estratificadas por `relation` (10 de cada, ou todas quando houver menos), com os dois trechos inteiros, as duas afirmações e `"human": null`. `python tools/audit_relations.py --score <arquivo>` → concordância = `human == "agree"` / julgadas, com o detalhe por relação. Sai com código 1 se faltar julgamento.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_concepts_api.py` (leitor falso injetado pelo `app.state`):
    - `test_search_matches_alias_and_merged_label` — "procrastinação" (alias) e "real duration" (rótulo fundido) acham o conceito canônico.
    - `test_merged_id_redirects` — 308 com `Location: /concepts/<canônico>/positions`.
    - `test_concept_routes_do_not_touch_neo4j` — com o driver do Neo4j trocado por um que levanta `ServiceUnavailable`, as três rotas dão 200.
    - `test_empty_query_is_422`.
  - live `tests/test_concepts_live.py::test_positions_group_by_holder` — no 56852, uma afirmação `quoted` de Zenão aparece sob "Zeno", não sob Bergson.
  - `tests/test_audit_relations.py::test_sample_is_stratified_and_reproducible` e `test_score_refuses_unjudged_sheet`.

- [ ] **Step 2–4:** rodar, implementar, rodar (`pytest` inteiro e `pytest -m live`).

- [ ] **Step 5: Calibrar `RELATE_MIN_ECHO` antes do backfill.** Com os conceitos resolvidos, `POST /books/37358/relate` e `POST /books/35958/relate` (os pares de livre-arbítrio). Ler `candidates`, `judged` e `relations` dos dois jobs, e contar os candidatos do acervo em 0,60, 0,65 e 0,70 somando `len(RelateBook.candidates(b, corte))` sobre os 16 livros anotados. Escolher o corte em que (a) pelo menos metade dos pares julgados rende relação e (b) o backfill cabe em ~6 h de cota no ritmo medido nos dois livros. Anotar em `docs/medicoes/2026-11-XX-relacoes.txt`.

- [ ] **Step 6: Backfill e auditoria.** `POST /admin/relations/backfill` na 8001, depois `POST /admin/mind/project`, depois `python tools/audit_relations.py --sample 40`. **A pessoa** preenche `human` (`agree`/`disagree`) em cada uma das 40. `python tools/audit_relations.py --score …`. **Fase 3 pronta quando** a concordância for ≥ 80%. Abaixo disso: ler as discordâncias, subir para o prompt `r2` e medir de novo só os pares da amostra (`POST /books/{id}/relate` com `force`), antes de refazer o acervo.

- [ ] **Step 7: Commit** — `feat(api): concept search, positions and debate for the forge`

---

## Fora deste plano

- **O prefácio de *Temor e Tremor* no 60333**, gravado como `INTRODUCTION II` com `voice=translator`: as afirmações saem como do organizador nas duas versões do prompt, e as relações delas vão herdar o `speaker` errado. O conserto é na divisão, não aqui.
- **`ECHO_MIN_SCORE` do grafo:** continua 0,55. O corte que importa para a Fase 3 é `RELATE_MIN_ECHO`, que escolhe os pares a julgar. Mudar o do grafo pede um `POST /admin/graph/rebuild` e só se justifica se a Fase 4 quiser ecos sem relação.
- **Integração no forge (Fase 4)** e a branch `feat/mente-fase-0` do forge, que tem 5 commits sem merge enquanto o `main` do forge já avançou 21.
- **Revisão humana do gabarito de anotação** (`"source": "claude-draft"`): não bloqueia a Fase 3, mas o corte de 80% desta fase é contra leitura humana, ao contrário do da Fase 2.
