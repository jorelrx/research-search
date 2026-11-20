# Mente de conhecimento — Fase 1: grafo derivado (Neo4j, sem LLM) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Trazer o Neo4j de volta como terceiro banco **derivado** — grafo estrutural (Book → Division → Fragment) e arestas `ECHOES` entre fragmentos de livros diferentes —, alimentado pela ingestão e reconstruível a partir de Postgres + Qdrant.

**Architecture:** Porta o que já foi construído e calibrado no branch `worktree-grafo-de-pensamentos` (commits `a387a4d`..`67f8288`) para a `main` atual: domínio `thoughts` puro, `LinkEchoes`, `EchoSource` no Qdrant, `GraphRepository` no Neo4j. Três mudanças em relação ao branch: (1) a ligação vira a etapa 6 da ingestão (decisão D3) e um job de reconstrução sequencial religa os livros já ingeridos; (2) todo nó carrega `v` (a `ACERVO_VERSION`), porque o Neo4j Community tem um único banco e as APIs 1.0 e 1.0.1 convivem; (3) temas/GDS ficam fora (não são da Fase 1).

**Tech Stack:** Python 3.12, `neo4j` driver 5.x, `neo4j:5.26.0` (Community, sem plugins), Qdrant, Postgres, FastAPI, pytest (`-m live` para os bancos).

**Spec:** `docs/superpowers/specs/2026-11-20-mente-de-conhecimento-design.md` (seções 6.1, 6.2, 7 "Fase 1", 9)

## Global Constraints

- Postgres é a verdade; o Neo4j é derivado: perder o Neo4j custa um rebuild, nunca dado.
- Nenhuma LLM nesta fase. `domain/` continua stdlib.
- `neo4j` só pode ser importado em `src/infrastructure/` (e `presentation/` através do container); `tests/test_stores.py` passa a impor isso em vez de banir o driver.
- Todo nó do grafo tem `v = settings().acervo_version`; toda leitura e escrita filtra por `v`. Restrições de unicidade compostas incluem `v`.
- A falha do Neo4j nunca derruba a ingestão: a etapa 6 registra a falha e o livro termina `completed` e pesquisável.
- Cortes do eco (calibrados no branch, `tools/calibrate_echoes.py`): `ECHO_K=5`, `ECHO_MIN_SCORE=0.55`, `ECHO_MIN_WORDS=40`.
- Identificadores/docstrings em inglês; prosa de docs em português.
- Imagem fixa `neo4j:5.26.0`; bind mount em `dados/neo4j/data`; senha padrão `acervo123` via `NEO4J_AUTH`.

## Review Focus

- Neo4j fora do ar durante uma ingestão: o livro termina `completed`, o resultado do job diz `graph: failed: <erro>`, nada levanta.
- Duas APIs (versões 1.0 e 1.0.1) ligando o mesmo `book_id` ao mesmo tempo: os grafos não se misturam (o `v` separa) e `delete_for_book` de uma versão não apaga a outra.
- Livro removido: `DELETE /books/{id}` apaga o subgrafo do livro **dessa versão**, inclusive as arestas que outros livros tinham para ele.
- `GET /books/{id}/echoes` de um livro ainda não ligado: 200 com lista vazia, não 404 nem 500.
- Rebuild com acervo vazio (0 livros): o job termina `completed` com `{"books": 0}`.

---

### Task 1: Neo4j de volta como serviço, configurado e permitido só na infraestrutura

**Files:**
- Modify: `docker-compose.yml`, `requirements.txt`, `pyproject.toml`, `.env.example`
- Modify: `src/infrastructure/config/settings.py`
- Create: `src/infrastructure/persistence/neo4j/__init__.py`, `driver.py`, `constraints.cypher`
- Modify: `src/infrastructure/provisioning/lifecycle.py` (espera, provisiona, status, wipe)
- Modify: `src/presentation/api/routers/health.py`
- Modify: `tests/test_stores.py`
- Test: `tests/test_settings_neo4j.py`, `tests/test_neo4j_provisioning_live.py`

**Interfaces:**
- Produces: `settings().neo4j_uri` (`NEO4J_URI`, `bolt://localhost:7687`), `neo4j_user` (`neo4j`), `neo4j_password` (`acervo123`), `echo_k` (5), `echo_min_score` (0.55), `echo_min_words` (40); `infrastructure.persistence.neo4j.driver.driver() -> neo4j.Driver` (singleton) e `available() -> tuple[bool, str]`; `apply_neo4j_constraints() -> None` em `infrastructure/provisioning/schema.py`.

- [ ] **Step 1: Write the failing tests**
  - `test_settings_neo4j.py::test_neo4j_defaults` — `Settings()` tem os seis valores acima; `NEO4J_URI` no ambiente sobrescreve.
  - `test_stores.py::test_neo4j_only_inside_infrastructure` — nenhum módulo fora de `src/infrastructure/` e `src/presentation/` importa `neo4j`; troca o teste atual que bane o driver.
  - `test_neo4j_provisioning_live.py::test_provision_creates_versioned_constraints` (`@pytest.mark.live`) — após `lifecycle.provision()`, `SHOW CONSTRAINTS` lista `book_v_id`, `fragment_v_key`, `division_v_book_path`.
- [ ] **Step 2: Run** `python -m pytest tests/test_settings_neo4j.py tests/test_stores.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `docker-compose.yml`: serviço `neo4j` com `image: neo4j:5.26.0`, `container_name: acervo-neo4j`, `NEO4J_AUTH: neo4j/acervo123`, portas `7474`/`7687`, volume `./dados/neo4j/data:/data`, healthcheck `wget -qO- http://localhost:7474 || exit 1`. Sem plugins.
  - `requirements.txt` e `pyproject.toml`: `neo4j>=5.26,<6` (nos dois, como a regra do qdrant-client).
  - `constraints.cypher`: `CREATE CONSTRAINT book_v_id IF NOT EXISTS FOR (b:Book) REQUIRE (b.v, b.id) IS UNIQUE;`, `fragment_v_key … (f.v, f.key)`, `division_v_book_path … (d.v, d.book_id, d.path)`.
  - `lifecycle`: `_wait_ready` espera também o Neo4j (`available()`); `provision()` chama `apply_neo4j_constraints()` depois das coleções; `status()` inclui `neo4j`; `wipe()` passa a tratar `dados/neo4j` como diretório **atual**, não legado.
  - `/health`: chave `neo4j` com `ok`/`detail`; Neo4j fora **não** muda o status HTTP (o grafo é derivado; a busca segue).
- [ ] **Step 4: Run** `python -m pytest -q` e, com `docker compose up -d neo4j`, `python -m pytest -m live tests/test_neo4j_provisioning_live.py -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat: Neo4j volta como banco derivado, versionado por v`

### Task 2: domínio `thoughts` e o caso de uso `LinkEchoes`

**Files:**
- Create: `src/domain/thoughts/__init__.py`, `echo.py`, `ports.py`
- Create: `src/application/thoughts/__init__.py`, `link_echoes.py`
- Test: `tests/test_echo_aggregation.py`, `tests/test_link_echoes.py`

**Interfaces:**
- Produces (portados do branch `worktree-grafo-de-pensamentos`, use `git show worktree-grafo-de-pensamentos:<path>` como ponto de partida): `WindowHit(src_key, dst_key, score)`, `Echo(src_key, dst_key, score)`, `book_of(key) -> int`, `aggregate(hits) -> list[Echo]`; ports `EchoSource.hits_for_book(book_id, k, min_score, min_words) -> list[WindowHit]`, `GraphWriter.upsert_structure(book: dict, fragments: list[dict]) -> None`, `GraphWriter.replace_echoes(book_id, echoes) -> int`, `GraphWriter.delete_for_book(book_id) -> None`, `EchoReader.for_book(book_id, limit) -> list[Echo]`. **Sem** `Theme`/`ThemeWriter`.
- `LinkEchoes(fragments, books, source, graph, k, min_score, min_words, progress)` com `__call__(book_id) -> int`; **sem** `plan()`/`begin_stage()` próprios quando chamado de dentro da ingestão — ver Task 4: recebe `own_stages: bool = True`; com `False` só reporta `detail`/`note` dentro da etapa que o chamador abriu.

- [ ] **Step 1: Write the failing tests** — portar `tests/test_echo_aggregation.py` e `tests/test_link_echoes.py` do branch; acrescentar `test_link_inside_a_callers_stage_opens_no_stage`: com `own_stages=False`, um `ProgressReporter` falso registra zero chamadas a `plan`/`begin_stage`.
- [ ] **Step 2: Run** — Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** portando do branch; `books.get(book_id)` hoje devolve `domain.documents.book.Book` (sem `languages`): o idioma do nó `Book` vem do primeiro fragmento (`fragments[0].language`) — confirme o atributo no `Book` atual antes de escolher.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS (inclui `tests/test_dependency_rule.py`).
- [ ] **Step 5: Commit** — `feat(thoughts): ecos entre livros como domínio puro e caso de uso`

### Task 3: adaptadores — `EchoSource` no Qdrant e `GraphRepository` no Neo4j, ambos por versão

**Files:**
- Create: `src/infrastructure/persistence/qdrant/repositories/echo_source.py`
- Create: `src/infrastructure/persistence/neo4j/repositories/__init__.py`, `graph_repository.py`
- Test: `tests/test_echo_source_live.py`, `tests/test_graph_repository_live.py`

**Interfaces:**
- Consumes: Task 1 (`driver()`, settings), Task 2 (ports, `Echo`).
- Produces: `EchoSource` (lê `settings().fragments_collection` — já versionada); `GraphRepository(version: str | None = None)` — `version` padrão `settings().acervo_version` — implementa `GraphWriter` e `EchoReader`, mais `fragment_count(book_id) -> int` e `counts() -> dict` (`fragments`, `echoes`).

- [ ] **Step 1: Write the failing tests** (portar do branch e acrescentar):
  - `test_two_versions_do_not_mix` (`live`): `GraphRepository("0.0.97")` e `GraphRepository("0.0.98")` gravam o mesmo `book_id`; `delete_for_book` na 0.0.97 deixa `fragment_count` da 0.0.98 intacto. Limpa as duas versões no fim.
  - `test_echoes_of_an_unlinked_book_are_empty` (`live`): `for_book(999999)` → `[]`.
  - `test_removing_a_book_takes_the_other_ends_edges` (`live`): A e B ligados; `delete_for_book(B)` → `for_book(A) == []`.
- [ ] **Step 2: Run** `python -m pytest -m live tests/test_graph_repository_live.py tests/test_echo_source_live.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** portando do branch; toda cláusula `MERGE`/`MATCH` de `Book`, `Division`, `Fragment` inclui `v: $v`; os stubs de `replace_echoes` também (`ON CREATE SET a.book_id = …` e `v` no próprio `MERGE`).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(thoughts): fonte de ecos no Qdrant e grafo no Neo4j, separados por versão`

### Task 4: ingestão, jobs e API

**Files:**
- Modify: `src/domain/jobs/job.py` (`JobKind.LINK = "link"`, `JobKind.GRAPH_REBUILD = "graph_rebuild"`)
- Modify: `src/infrastructure/persistence/postgres/schema.sql` (seed `job_kind`: `link`, `graph_rebuild`, `ON CONFLICT DO NOTHING`)
- Modify: `src/application/ingestion/ingest_book.py` (etapa 6), `src/application/ingestion/remove_book.py`
- Modify: `src/presentation/container.py`, `src/presentation/api/handlers.py`
- Create: `src/presentation/api/routers/graph.py` (registrar em `main.py`)
- Test: `tests/test_ingest_graph_stage.py`, `tests/test_job_handlers.py`, `tests/test_api_graph.py`, `tests/test_remove_book.py`

**Interfaces:**
- Consumes: Tasks 2–3.
- Produces:
  - `IngestBook.link_echoes: Callable[[int], int] | None = None`; `_STAGE_LABELS` ganha `"6/6 graph"` (os rótulos `n/5` viram `n/6`). Exceção na etapa 6 vira `progress.note("graph: failed: …")` e `result["graph"] = "failed: <msg>"`; sucesso dá `result["echoes"] = <int>`. O estado `completed` é marcado depois da etapa 5, antes da 6.
  - `RemoveBook.graph: GraphWriter | None = None` — chamado primeiro, falha vira log, não exceção.
  - Rotas: `POST /books/{id}/link` → 202 job `link` (404 se o livro não está no Postgres); `POST /admin/graph/rebuild` → 202 job `graph_rebuild`, que liga cada id de `container.book_ids()` em ordem, um por vez, reportando `set_total(n)`/`advance()` e devolvendo `{"books": n, "echoes": total}`; `GET /books/{id}/echoes?limit=50` → `{"book_id", "echoes": [{"fragment", "other", "other_book_id", "score"}]}`.

- [ ] **Step 1: Write the failing tests**
  - `test_graph_stage_runs_after_vectors_and_reports_echoes`: `IngestBook` com fakes e `link_echoes=lambda b: 7` → `result["echoes"] == 7`, rótulos terminam em `"6/6 graph"`.
  - `test_graph_stage_failure_keeps_the_book_completed`: `link_echoes` levanta → sem exceção, `result["graph"].startswith("failed:")`, estado `completed` marcado.
  - `test_rebuild_links_every_book_in_order` (handlers): fake `link` registra `[1, 2, 3]` para `book_ids=[1,2,3]`; resultado `{"books": 3, "echoes": …}`; com `[]` → `{"books": 0, "echoes": 0}`.
  - `test_link_unknown_book_is_404`, `test_echoes_of_unlinked_book_is_empty_list` (API, fakes).
  - `test_remove_clears_graph_first` e `test_remove_survives_graph_down`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**; ajuste os testes existentes que fixam `n/5` (procure `"1/5"` em `tests/`) e a documentação de rótulos no `ingest_book.py`.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat: ligação de ecos como etapa 6 da ingestão, reconstrução sequencial e rotas do grafo`

### Task 5: o grafo é derivável, e está documentado

**Files:**
- Create: `tests/test_graph_derivable_live.py` (portar do branch, por versão)
- Modify: `CLAUDE.md` (seção "O grafo derivado (Neo4j)"; "Persisted data" e "Conventions" citam o terceiro banco), `docs/COMANDOS.md` (rotas novas), `docs/COMO_USAR.md` (Neo4j no `infra start`)

- [ ] **Step 1: Write the failing test** — `test_rebuild_from_scratch_reproduces_the_graph` (`live`): para dois livros já ingeridos na versão servida, liga os dois, lê `counts()` e as arestas ordenadas, apaga o subgrafo da versão (`MATCH (n {v:$v}) DETACH DELETE n`), liga de novo, compara: idênticos.
- [ ] **Step 2: Run** — Expected: FAIL até haver ingestão/grafo; depois PASS.
- [ ] **Step 3: Docs** — a seção nova do CLAUDE.md explica: derivado, `v` por versão, etapa 6 não fatal, rebuild sequencial e por que existe (kNN assimétrico: um par só aparece de um lado), cortes do eco.
- [ ] **Step 4: Run** `python -m pytest -q` e `python -m pytest -m live tests/test_graph_derivable_live.py -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `test: o grafo é derivável; docs do terceiro banco`

---

**Depois das tarefas (controlador):** `docker compose up -d neo4j`, `ACERVO_VERSION=1.0.1 acervo infra start`, reiniciar a API da 8001 com o código novo **depois** que a fila de ingestão terminar, e disparar `POST /admin/graph/rebuild` nela. Medida de saída da fase: `GET /books/{id}/echoes` responde para os livros da 1.0.1 e o rebuild do zero reproduz o grafo.
