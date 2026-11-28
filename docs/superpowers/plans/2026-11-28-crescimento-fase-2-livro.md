# Crescimento autônomo — Fase 2: o livro (diagnóstico, bibliotecário, ingestão, mente) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** O ciclo diário passa a agir sobre as lacunas que a Fase 1 mede:
diagnostica cada lacuna (`missing` × `misranked`), acha e ingere um livro para
as `missing` (ou, sem demanda, um livro citado ou uma pergunta inventada),
confere depois da ingestão se a lacuna fechou, e completa a mente dos livros
novos num job à parte — dentro de um limite diário de livros e de um orçamento
de LLM único por ciclo.

**Architecture:** O `growth_cycle` ganha duas etapas (`4/5 diagnose`,
`5/5 grow`). A etapa de crescimento nunca ingere dentro do próprio job: enfileira
um `ingest` normal e um `growth_followup`, que roda depois dele na fila FIFO,
lê o estado terminal do ingest e só então confere a lacuna (re-executa e
rejulga as perguntas). O último ato do ciclo é enfileirar um `growth_mind`, que
anota, resolve conceitos, relaciona e projeta os livros de crescimento depois
que as ingestões do dia passaram. Domínio puro em `domain/growth`, casos de uso
em `application/growth`, repositórios Postgres e os dois papéis LLM novos
(`l1`, `q1`) em `infrastructure`, ligação em `presentation/container.py`.

**Tech Stack:** Python 3, FastAPI, psycopg (pool de `connect()`), BGE-M3
(`encode_query`), `SearchAcervo` real, `GutendexSource.discover` (cache em
disco), `chat_model(provider=, model=)`, pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-crescimento-autonomo-design.md`
— seções 6.4 (fechamento, `stuck`, prioridade, reabertura), 6.5, 6.6, 6.7,
6.10 (papéis `librarian` e `inventor`), 6.11 (só o `growth_mind`,
`params.annotate=false`, orçamento único, o juiz primeiro), 6.12
(`daily_limit`, `max_book_attempts`, `invent_every`, `invent_count`,
`POST /growth/requests`, contagem do limite). Plano anterior, cujo formato este
segue: `docs/superpowers/plans/2026-11-28-crescimento-fase-1-medida.md`.

## O que já existe (Fase 1, neste branch) e muda de forma aqui

- O ciclo tem 3 etapas (`1/3 import backlog`, `2/3 judge sample`,
  `3/3 group gaps`); a fila herdada é a etapa 1 e roda uma vez por versão
  (`SearchLog.has_backlog`). Passa a ter 5 (decisão R1).
- Uma passagem é `(book_id, path)` em todo lugar (`passage_key`). O aviso
  carrega `passages: [{book_id, path}]`.
- Busca 503 nunca vira lacuna; lacuna só nasce de busca 200.
- `growth_run(day PK, job_id)` é só a trava do dia do relógio (`job_id ''` é
  sentinela). O diário (`growth_event`, `GET /growth/runs`) é da Fase 4: nada
  aqui o constrói, e nada aqui o impede (os eventos que ele vai querer —
  tentativas, vereditos, chamadas por papel — ficam gravados em tabelas
  próprias desta fase).

## Decisões do controlador (vinculantes; copiadas para cá)

- **R1.** Etapas do ciclo: `1/5 import backlog`, `2/5 judge sample`,
  `3/5 group gaps`, `4/5 diagnose`, `5/5 grow`, numa constante só
  (`run_cycle.STAGES`). A Fase 3 acrescenta `tune`, a Fase 4
  `close and propose`, e renumeram.
- **R2.** A etapa de crescimento enfileira um `ingest` com
  `params = {origin: 'growth'|'user', annotate: false (growth) / true (user),
  gap_id, attempt_id}` e depois um `growth_followup` com
  `{ingest_job_id, attempt_id, cycle_id, waits, chain}`. O worker é serial e
  FIFO (`claim_next` ordena por `created_at`), então o followup roda depois do
  ingest. O followup lê o estado terminal do ingest: `completed` ⇒ conferência
  da lacuna (6.4) e registro da tentativa; `failed` ⇒ candidato marcado tentado
  e, havendo candidato e tentativas, o próximo `ingest`+`growth_followup` (um
  ingest que falhou não conta no limite); não terminal (re-enfileirado por um
  restart) ⇒ o followup se re-enfileira, no máximo `MAX_FOLLOWUP_WAITS = 3`
  vezes. Nenhum passo roda contra um livro cujo ingest não terminou `completed`.
- **R3.** `IngestBook` ganha `annotate: bool = True` por chamada (falso: etapa 7
  pulada com nota `annotation: deferred to growth_mind`). Proveniência em
  `growth_book(book_id PK, origin, gap_id, attempt_id, created_at,
  completed_day, mind_phase)`, `origin ∈ demand|citation|invented|user`. O
  limite diário conta as linhas com `origin <> 'user'` e
  `completed_day = hoje` (data local).
- **R4.** Diagnóstico: no máximo `diagnose_questions` (padrão 3) perguntas por
  lacuna; pool largo = top-50 fundido + top-8 de cada livro (filtro de livro);
  o juiz recebe só passagens **fora** do top-8 original, sem repetir
  `(book_id, path)`, no máximo 24, ordenadas pelo rank fundido e depois pelo
  rank dentro do livro. Alguma `relevant` ⇒ `misranked`; senão `missing`.
  **Escolha deste plano:** as buscas do diagnóstico **não são gravadas** em
  `search_log` (chamam o `SearchAcervo` direto, sem `RecordSearch`).
- **R5.** `Librarian` (prompt `l1`): `terms(questions) -> list[str]` e
  `choose(questions, candidates) -> (book_id, reason)`. Busca de candidatos pelo
  `discover` do Gutendex (com o cache em disco); teste nenhum toca
  gutendex.com (fakes). Candidatos: fora os ingeridos e os já tentados para a
  lacuna, com HTML, ordenados por quantos termos os acharam e depois
  `download_count`; os 10 primeiros vão ao `choose`. Pergunta que nomeia uma
  obra: os termos põem a obra primeiro (regra do prompt).
- **R6.** Sem demanda (6.7): citações primeiro (`claim.speaker='quoted'`,
  `speaker_name` contado, unificado por `unify_names`, menos os autores de
  `book_author`, menos os marcados sem Gutendex); busca por autor no
  `discover`; o `Librarian` escolhe a obra. Autor com zero resultados vai para
  a tabela de pulo. `QuestionInventor` (prompt `q1`) quando as citações não
  rendem nada ou a cada `invent_every` ciclos: inventa `invent_count`
  perguntas a partir do catálogo, cada uma buscada (gravada com
  `search_log.origin = 'invented'`) e julgada; só as `unserved` viram lacuna,
  com `gap.origin = 'invented'`.
- **R7.** Orçamento de LLM: um contador por ciclo, `max_llm_calls`
  compartilhado; o juiz da amostra consome primeiro, depois diagnóstico,
  bibliotecário, inventor. Esgotado ⇒ a etapa atual termina, o ciclo termina
  `completed` com nota `budget exhausted`. Provider/model por papel:
  `judge_*` (existe), `librarian_provider/model`, `inventor_provider/model`;
  vazio herda.
- **R8.** Job `growth_mind`: enfileirado pelo ciclo como último ato (roda depois
  dos ingests/followups do dia); processa os livros de crescimento com a mente
  incompleta, em ordem: `annotate` de cada `pending`, `resolve_concepts` uma vez
  para o lote, `relate` de cada um, `project_mind` uma vez; atualiza
  `growth_book.mind_phase` (`pending`, `annotated`, `related`, `projected`).
  `AnnotatorUnavailable` para o job com o progresso gravado. Sem teto próprio.
- **R9.** Fechamento (6.4): a maioria das perguntas distintas da lacuna
  `served` depois de re-execução + rejulgamento (aviso `useful` do cliente
  conta como `served`) ⇒ `closed`. Lacuna com `book_attempts >=
  max_book_attempts` ainda aberta ⇒ `stuck` (a Fase 3 põe o ajuste antes do
  `stuck`: `CheckGap.settle` é a costura). `POST /growth/gaps/{id}/reopen`.
  Pergunta ruim nova numa lacuna `stuck` a reabre. Prioridade: perguntas
  distintas, depois ter aviso de cliente, depois a mais antiga; pedidos do
  usuário primeiro.
- **R10.** `POST /growth/requests {"description": str, "run_now": bool}` cria
  uma lacuna de origem `user` já diagnosticada `missing`, prioridade máxima;
  `run_now` enfileira um `growth_cycle`. Livro ingerido para ela: origem
  `user` (não conta, etapa 7 roda).
- **R11.** Tabela nova aditiva, vocabulário por FK, `schema_version` `'5.0'`;
  `openapi.json` regenerado e `tests/test_openapi_contract.py` atualizado;
  docs numa task final; medição ponta a ponta na instância 0.0.98 sem gastar
  cota, escrita em `docs/medicoes/2026-11-28-crescimento-fase-2.txt`. Nunca
  escrever nas versões 1.0.1 nem 1.1.0, nunca parar processos nas portas
  8000/8001.

## Decisões deste plano (onde o spec e as regras deixavam escolha)

- **D-a. O orçamento é persistido por ciclo.** `growth_llm_call(cycle_id, role,
  calls)`: o ciclo e os followups que ele enfileirou (que chamam juiz e
  bibliotecário depois do ciclo terminar) gastam do mesmo `max_llm_calls`,
  chaveado pelo id do job do ciclo. Também é o "chamadas de LLM por papel" que
  o diário da Fase 4 vai ler.
- **D-b. Esgotar o orçamento não é exceção para o job.** Cada caso de uso que
  gasta orçamento captura `BudgetExhausted`, para o próprio laço e devolve as
  contagens com `"budget_exhausted": true`; o ciclo vê a bandeira, anota
  `budget exhausted`, não roda as etapas seguintes e ainda enfileira o
  `growth_mind`.
- **D-c. "Sem candidato" gasta uma tentativa de livro.** Sem isso uma lacuna
  para a qual o Gutendex não tem nada giraria para sempre (anti-objetivo do
  spec). Fica uma linha `growth_attempt` com `state = 'no_candidate'`.
- **D-d. Origens de busca novas:** `invented` (R6), `request` (a descrição de
  `POST /growth/requests`, buscada uma vez como linha de base) e `rerun` (as
  re-execuções da conferência, gravadas com o veredito para a Fase 3 usar).
  Só `api` e `backlog` alimentam a amostra do juiz e o agrupamento
  (`TRAFFIC_ORIGINS`).
- **D-e. Reabrir zera `book_attempts`** (manual ou por pergunta nova): sem
  isso a lacuna reaberta viraria `stuck` de novo na primeira conferência. Os
  livros já tentados continuam excluídos.
- **D-f. Um candidato só é escolhido sem chamar o modelo** (`reason = "only
  candidate"`), em qualquer caminho.
- **D-g. Livro cujo ingest falhou fica excluído para todas as lacunas**
  (`GrowthBooks.failed_books`): a recusa de cobertura se repetiria.
- **D-h. Conferência adiada.** Orçamento esgotado no meio da conferência deixa
  a tentativa `completed` com `checked = false`; a etapa `5/5 grow` do próximo
  ciclo confere de novo antes de escolher livros.
- **D-i. Cadência do inventor** por `growth_state(cycles, last_invented)`.
- **D-j. `ingest` pulado** (livro que entrou por outro caminho entre a escolha
  e o ingest) termina a tentativa `completed` sem linha em `growth_book`: não
  conta no limite e não é livro de crescimento.

## Global Constraints

- D1: `GET /search` nunca chama LLM; juiz, bibliotecário e inventor rodam só
  dentro de jobs.
- `domain/growth` importa só stdlib (e `domain.*`); `application/growth` só
  `domain` + `shared` (`tests/test_dependency_rule.py`).
- Toda tabela nova é aditiva em `schema.sql`, no bloco da Fase 2 depois do da
  Fase 1 e antes de `schema_version`; coluna nova em tabela existente por
  `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`; `schema_version` continua
  `'5.0'`; toda coluna de vocabulário referencia a sua tabela por FK, semeada
  com `INSERT ... ON CONFLICT DO NOTHING`.
- LLM: `LLMAuthError`/`LLMUsageLimitError` ⇒ `AnnotatorUnavailable` (para o
  job, progresso gravado); outra falha conta e segue; 3 seguidas ⇒
  `AnnotatorUnavailable`. Sem retry.
- Prompts versionados `PROMPT_VERSION = "l1"` (bibliotecário) e `"q1"`
  (inventor), exemplos inventados, nunca copiados do gabarito nem do acervo.
- Valores padrão novos: `daily_limit=1`, `max_book_attempts=3`,
  `invent_every=3`, `invent_count=5`, `diagnose_questions=3`,
  `librarian_provider=""`, `librarian_model=""`, `inventor_provider=""`,
  `inventor_model=""`. `enabled` continua `false`.
- Constantes: `WIDE_FUSED_TOP=50`, `WIDE_PER_BOOK_TOP=8`, `ORIGINAL_TOP=8`,
  `MAX_JUDGED_PASSAGES=24`, `MAX_TERMS=6`, `MAX_CANDIDATES=10`,
  `MAX_AUTHORS_PER_CYCLE=5`, `MAX_FOLLOWUP_WAITS=3`, `MAX_CHAIN=3`.
- Livro nunca é apagado pelo crescimento.
- Teste nenhum chama gutendex.com/gutenberg.org (fixture `no_external_calls`).
- Testes live que escrevem usam `isolated_instance` (`ACERVO_VERSION=0.0.98`).
- Numeração de etapa: só quem abre a etapa a conhece (`RunGrowthCycle`,
  `GrowthFollowup`, `GrowMind`); os casos de uso de dentro só fazem
  `set_total`/`advance`/`detail`.
- Identificadores, docstrings e comentários em inglês; prosa de docs em
  português.
- Todo commit termina com a linha
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Restart da API entre o ingest e o followup** — o followup encontra o
   ingest `queued`/`running` (re-enfileirado), se re-enfileira e no fim confere
   a lacuna uma vez só; depois de 3 esperas desiste e marca a tentativa
   `failed`. Teste: Task 10
   `test_an_unfinished_ingest_requeues_the_followup_at_most_three_times`.
2. **Lacuna para a qual o Gutendex não tem nada** — cada ciclo sem candidato
   gasta uma tentativa e a lacuna termina `stuck`, em vez de voltar todo dia.
   Teste: Task 11 `test_a_gap_without_candidates_spends_an_attempt_and_ends_stuck`.
3. **`POST /growth/run` e o ciclo do relógio no mesmo dia** — o segundo ciclo
   vê o ingest pendente do primeiro e não passa do `daily_limit`. Teste:
   Task 11 `test_pending_growth_ingests_count_against_the_daily_limit`.
4. **O modelo escolhe um `book_id` fora da lista** — `ValueError`, a lacuna é
   pulada no ciclo, nada é ingerido. Teste: Task 7
   `test_choose_refuses_a_book_outside_the_candidates`; Task 11
   `test_a_librarian_error_skips_the_gap_and_ingests_nothing`.
5. **O livro entrou por outro caminho antes do ingest de crescimento** — o
   ingest termina `skipped`; nada conta no limite, nenhum `growth_book`.
   Teste: Task 10 `test_a_skipped_ingest_is_not_counted_as_growth`.

---

## File Structure

```
src/domain/growth/records.py        (+ origens, papéis, vocabulários da Fase 2)
src/domain/growth/settings.py       (+ 9 campos e validação)
src/domain/growth/gaps.py           (+ GapSummary, GapQuestion, gap_priority, closure_outcome, wide_pool)
src/domain/growth/books.py          Candidate, Attempt, candidate_from_row, rank_candidates, by_author, cited_authors
src/domain/growth/budget.py         BudgetExhausted
src/domain/growth/ports.py          (+ GapStore ampliado, GrowthBooks, GrowthLedger, CitationSource, Librarian, QuestionInventor, BookFinder)
src/domain/jobs/job.py              (+ GROWTH_FOLLOWUP, GROWTH_MIND)
src/application/growth/budget.py           LlmBudget
src/application/growth/judge_sample.py     (+ budget, judge_one público)
src/application/growth/group_gaps.py       (+ place, origin)
src/application/growth/diagnose_gaps.py    DiagnoseGaps
src/application/growth/choose_book.py      ChooseBook, Choice
src/application/growth/launch_ingest.py    LaunchIngest
src/application/growth/check_gap.py        CheckGap
src/application/growth/followup.py         GrowthFollowup
src/application/growth/invent_questions.py InventQuestions
src/application/growth/grow_books.py       GrowBooks
src/application/growth/grow_mind.py        GrowMind
src/application/growth/request_book.py     RequestBook
src/application/growth/run_cycle.py        (5 etapas, orçamento, growth_mind)
src/application/ingestion/ingest_book.py   (+ annotate)
src/infrastructure/growth/llm_librarian.py          l1
src/infrastructure/growth/llm_question_inventor.py  q1
src/infrastructure/persistence/postgres/repositories/gap_repository.py            (ampliado)
src/infrastructure/persistence/postgres/repositories/search_log_repository.py     (bad_unassigned por origem)
src/infrastructure/persistence/postgres/repositories/growth_book_repository.py    GrowthBookRepository
src/infrastructure/persistence/postgres/repositories/growth_ledger_repository.py  GrowthLedgerRepository
src/infrastructure/persistence/postgres/repositories/citation_repository.py       CitationRepository
src/infrastructure/persistence/postgres/schema.sql                                (bloco Fase 2)
src/presentation/api/handlers.py           (+ ingest annotate, growth_followup, growth_mind, growth_cycle com job.id)
src/presentation/api/routers/growth.py     (+ requests, reopen; gaps e settings ampliados)
src/presentation/api/schemas/growth.py
src/presentation/container.py              (+ growth_books, growth_followup, request_book, papéis)
tools/growth_rehearsal.py                  ensaio ponta a ponta com papéis roteirizados (Task 15)
```

---

### Task 1: Domínio — vocabulário, ajustes, candidatos, citações, prioridade, fechamento

**Files:**
- Create: `src/domain/growth/books.py`, `src/domain/growth/budget.py`
- Modify: `src/domain/growth/records.py`, `settings.py`, `gaps.py`, `ports.py`; `src/domain/jobs/job.py`
- Test: `tests/test_growth_book_domain.py` (novo); `tests/test_growth_domain.py` continua verde sem edição

**Interfaces:**
- Produces (`records.py`):
  - `SEARCH_ORIGINS = ("api", "backlog", "invented", "request", "rerun")`
  - `TRAFFIC_ORIGINS = ("api", "backlog")` — as únicas que alimentam amostra do juiz e agrupamento.
  - `LLM_ROLES = ("judge", "librarian", "inventor")`
  - `GAP_ORIGINS = ("demand", "invented", "user")`
  - `GAP_DIAGNOSES = ("missing", "misranked")`
  - `BOOK_ORIGINS = ("demand", "citation", "invented", "user")`
  - `ATTEMPT_STATES = ("pending", "completed", "failed", "no_candidate")`
  - `MIND_PHASES = ("pending", "annotated", "related", "projected")`
  - `book_origin_of(gap_origin: str) -> str` — `demand→demand`, `invented→invented`, `user→user`.
- Produces (`settings.py`), campos novos de `GrowthSettings`, nesta ordem depois de `judge_model`:
  `daily_limit: int = 1`, `max_book_attempts: int = 3`, `invent_every: int = 3`,
  `invent_count: int = 5`, `diagnose_questions: int = 3`,
  `librarian_provider: str = ""`, `librarian_model: str = ""`,
  `inventor_provider: str = ""`, `inventor_model: str = ""`.
  `validate` acrescenta, uma mensagem por campo: `daily_limit` fora de 0..20;
  `max_book_attempts` fora de 1..20; `invent_every` fora de 1..365;
  `invent_count` fora de 0..20; `diagnose_questions` fora de 1..10; cada
  `<role>_provider` não vazio fora de `providers` (mesmo texto do `judge_provider`,
  com o nome do campo).
- Produces (`gaps.py`):
  - `@dataclass(frozen=True) GapSummary(id: int, origin: str, state: str, diagnosis: str | None, label: str, distinct_questions: int, has_feedback: bool, created_at: datetime, book_attempts: int)`
  - `@dataclass(frozen=True) GapQuestion(record: SearchRecord, feedback: str | None)` — a busca mais recente de uma pergunta normalizada da lacuna, com o aviso mais recente entre as buscas dela.
  - `gap_priority(g: GapSummary) -> tuple` = `(g.origin != "user", -g.distinct_questions, not g.has_feedback, g.created_at, g.id)`.
  - `closure_outcome(served: int, unserved: int, total: int) -> str | None` — `"closed"` se `served * 2 > total`; `"open"` se `(total - unserved) * 2 <= total`; senão `None` (ainda indecidido).
  - `wide_pool(original, fused, per_book, cap=24) -> list[tuple[int, str]]` — algoritmo abaixo.
- Produces (`books.py`):
  - `@dataclass(frozen=True) Candidate(book_id: int, title: str, authors: tuple[str, ...], subjects: tuple[str, ...], languages: tuple[str, ...], summary: str, download_count: int, terms: int = 0)` — `authors` na forma do catálogo ("Kant, Immanuel"); `summary` = primeiro de `summaries`, cortado em 600 caracteres.
  - `candidate_from_row(row: dict) -> Candidate | None` — `None` sem alguma chave de `formats` que comece por `"text/html"`.
  - `rank_candidates(found: dict[str, list[dict]], exclude: set[int], limit: int = 10) -> list[Candidate]` — `terms` = quantos termos devolveram o livro; ordem `(-terms, -download_count, book_id)`.
  - `by_author(rows: list[dict], author: str) -> list[dict]` — linhas com algum autor `a` tal que `same_thinker(author_name(a["name"]), author)` (`domain.thoughts.mind`).
  - `cited_authors(quoted: dict[str, int], catalogue: set[str], skipped: set[str]) -> list[tuple[str, int]]` — algoritmo abaixo.
  - `@dataclass Attempt(gap_id: int | None, book_id: int | None, origin: str, state: str = "pending", reason: str = "", shortlist: tuple[Candidate, ...] = (), questions: tuple[str, ...] = (), cycle_id: str = "", id: int | None = None, ingest_job_id: str = "", followup_job_id: str = "", error: str = "")`
- Produces (`budget.py`): `class BudgetExhausted(Exception)`.
- Produces (`ports.py`, `Protocol`s; os da Fase 1 ficam):
  - `GapStore` passa a ser: `open_centroids() -> list[GapCentroid]` (estados `open`, `diagnosed`, `stuck`); `create(search_id: int, label: str, centroid: list[float], origin: str = "demand", state: str = "open", diagnosis: str | None = None) -> int`; `attach(gap_id, search_id, centroid, size) -> None` (reabre uma `stuck`); `to_diagnose() -> list[GapSummary]` (estado `open`, por `gap_priority`); `queue() -> list[GapSummary]` (`diagnosed` + `missing`, por `gap_priority`); `questions(gap_id: int) -> list[GapQuestion]` (com aviso primeiro, depois as mais novas); `set_diagnosis(gap_id: int, diagnosis: str, evidence: dict) -> None`; `set_state(gap_id: int, state: str) -> None`; `add_book_attempt(gap_id: int) -> int` (o novo total); `reopen(gap_id: int) -> bool`.
  - `GrowthBooks`: `start_attempt(a: Attempt) -> int`; `attach_jobs(attempt_id: int, ingest_job_id: str = "", followup_job_id: str = "") -> None`; `finish_attempt(attempt_id: int, state: str, error: str = "") -> None`; `check_attempt(attempt_id: int, outcome: str, served: int, total: int) -> None`; `attempt(attempt_id: int) -> Attempt | None`; `unchecked() -> list[Attempt]`; `has_pending(gap_id: int) -> bool`; `tried_for_gap(gap_id: int) -> set[int]`; `failed_books() -> set[int]`; `pending_counted() -> int`; `counted_on(day: date) -> int`; `record_book(book_id: int, origin: str, gap_id: int | None, attempt_id: int | None, completed_day: date, mind_phase: str) -> None`; `mind_pending() -> list[tuple[int, str]]`; `set_mind_phase(book_id: int, phase: str) -> None`.
  - `GrowthLedger`: `next_cycle() -> int`; `last_invented() -> int`; `set_last_invented(cycle: int) -> None`; `llm_used(cycle_id: str) -> int`; `add_llm_call(cycle_id: str, role: str) -> None`.
  - `CitationSource`: `quoted_counts() -> dict[str, int]` (forma de leitura); `catalogue_authors() -> set[str]` (forma de leitura); `quotes_of(name: str, limit: int) -> list[str]`; `skipped_authors() -> set[str]` (chaves `concept_key`); `skip_author(key: str, name: str, reason: str) -> None`.
  - `Librarian`: atributos `prompt_version`, `provider`, `model`; `terms(questions: list[str]) -> list[str]`; `choose(questions: list[str], candidates: list[Candidate]) -> tuple[int, str]`.
  - `QuestionInventor`: atributos `prompt_version`, `provider`, `model`; `invent(catalogue: list[str], count: int) -> list[str]`.
  - `BookFinder`: `find(term: str) -> list[dict]` (linhas cruas do Gutendex).
- Produces (`job.py`): `JobKind.GROWTH_FOLLOWUP = "growth_followup"`, `JobKind.GROWTH_MIND = "growth_mind"`.

`wide_pool` (a ordem é decisão R4, não determinada pela assinatura):

```python
def wide_pool(original, fused, per_book, cap=24):
    """Passages outside the original top, fused rank first, then per-book rank
    (rank 1 of every book in book order, then rank 2, ...), no repeats."""
    seen = set(original)
    out = []

    def take(key):
        if key not in seen and len(out) < cap:
            seen.add(key)
            out.append(key)

    for key in fused:
        take(key)
    depth = max((len(ranking) for ranking in per_book), default=0)
    for rank in range(depth):
        for ranking in per_book:
            if rank < len(ranking):
                take(ranking[rank])
    return out
```

`cited_authors`:

```python
def cited_authors(quoted, catalogue, skipped):
    """Authors the acervo quotes and does not hold, most quoted first."""
    aliases = unify_names(quoted, catalogue)
    totals: dict[str, int] = {}
    for name, n in quoted.items():
        canonical = aliases.get(name, name)
        totals[canonical] = totals.get(canonical, 0) + n
    held = {aliases.get(a, a) for a in catalogue}
    out = [(name, n) for name, n in totals.items()
           if name not in held
           and not any(same_thinker(name, a) for a in catalogue)
           and concept_key(name) not in skipped]
    return sorted(out, key=lambda item: (-item[1], item[0]))
```

- [ ] **Step 1: Write the failing tests** (`tests/test_growth_book_domain.py`):

```python
def ROW(book_id, *, html=True, downloads=0, author="Kant, Immanuel", title="T"):
    formats = {"text/html": "u"} if html else {"text/plain; charset=utf-8": "u"}
    return {"id": book_id, "title": title, "authors": [{"name": author}], "subjects": ["S"],
            "languages": ["en"], "summaries": ["x" * 900], "formats": formats,
            "download_count": downloads}

def test_the_vocabulary_of_phase_two():
    assert SEARCH_ORIGINS == ("api", "backlog", "invented", "request", "rerun")
    assert TRAFFIC_ORIGINS == ("api", "backlog")
    assert LLM_ROLES == ("judge", "librarian", "inventor")
    assert BOOK_ORIGINS == ("demand", "citation", "invented", "user")
    assert [book_origin_of(o) for o in GAP_ORIGINS] == ["demand", "invented", "user"]
    assert (JobKind.GROWTH_FOLLOWUP, JobKind.GROWTH_MIND) == ("growth_followup", "growth_mind")

def test_a_row_without_html_is_no_candidate():
    assert candidate_from_row(ROW(1, html=False)) is None
    c = candidate_from_row(ROW(7, downloads=10))
    assert (c.book_id, c.authors, c.download_count, len(c.summary)) == (7, ("Kant, Immanuel",), 10, 600)

def test_candidates_rank_by_terms_then_downloads_and_skip_the_excluded():
    found = {"kant": [ROW(1, downloads=5), ROW(2, downloads=900)],
             "critique": [ROW(1, downloads=5)], "x": [ROW(3, downloads=99999), ROW(4, html=False)]}
    assert [(c.book_id, c.terms) for c in rank_candidates(found, exclude={3})] == [(1, 2), (2, 1)]

def test_rank_candidates_keeps_the_limit():
    found = {"t": [ROW(i, downloads=i) for i in range(30)]}
    assert len(rank_candidates(found, exclude=set(), limit=10)) == 10

def test_by_author_keeps_the_rows_of_that_thinker():
    rows = [ROW(1, author="Hume, David"), ROW(2, author="Smith, Adam")]
    assert [r["id"] for r in by_author(rows, "David Hume")] == [1]

def test_cited_authors_unify_names_and_drop_the_catalogue_and_the_skipped():
    quoted = {"G. T. Fechner": 3, "Gustav Theodor Fechner": 5, "Immanuel Kant": 9,
              "Wundt": 2, "Wilhelm Wundt": 4, "Nobody Here": 7}
    assert cited_authors(quoted, {"Immanuel Kant"}, {"nobody here"}) == [
        ("Gustav Theodor Fechner", 8), ("Wilhelm Wundt", 6)]

def test_gap_priority_puts_user_first_then_size_then_feedback_then_age():
    t0, t1 = datetime(2026, 11, 1), datetime(2026, 11, 2)
    g = lambda i, origin="demand", n=1, fb=False, t=t0: GapSummary(i, origin, "diagnosed", "missing", "", n, fb, t, 0)
    ordered = sorted([g(1), g(2, n=3), g(3, fb=True), g(4, origin="user"), g(5, t=t1, fb=True)], key=gap_priority)
    assert [x.id for x in ordered] == [4, 2, 3, 5, 1]

@pytest.mark.parametrize("served,unserved,total,outcome", [
    (2, 0, 3, "closed"), (0, 2, 3, "open"), (1, 1, 3, None),
    (2, 2, 4, "open"), (3, 0, 4, "closed"), (0, 0, 0, "open")])
def test_a_gap_closes_on_a_majority_of_its_questions(served, unserved, total, outcome):
    assert closure_outcome(served, unserved, total) == outcome

def test_the_wide_pool_leaves_out_the_original_and_orders_fused_first():
    original = [(1, "a"), (1, "b")]
    fused = [(1, "a"), (2, "x"), (1, "c")]
    per_book = [[(1, "b"), (1, "d")], [(2, "x"), (2, "y")]]
    assert wide_pool(original, fused, per_book) == [(2, "x"), (1, "c"), (1, "d"), (2, "y")]
    assert len(wide_pool([], [(9, str(i)) for i in range(50)], [])) == 24

def test_phase_two_settings_defaults_and_validation():
    gs = GrowthSettings()
    assert (gs.daily_limit, gs.max_book_attempts, gs.invent_every,
            gs.invent_count, gs.diagnose_questions) == (1, 3, 3, 5, 3)
    bad = GrowthSettings(daily_limit=-1, max_book_attempts=0, invent_every=0, invent_count=21,
                         diagnose_questions=11, librarian_provider="gpt", inventor_provider="x")
    assert len(bad.validate(("codex", "lm-studio", "claude"))) == 7
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_book_domain.py` — Expected: FAIL (`ImportError`).
- [ ] **Step 3: Implement** the modules above. `books.py` imports `author_name`, `same_thinker`, `unify_names` from `domain.thoughts.mind` and `concept_key` from `domain.annotation.anchor`. Because `tests/test_growth_schema.py` checks `SEARCH_ORIGINS` against the first `INSERT INTO search_origin` of `schema.sql`, edit that one seed line in the Fase 1 block now (`('api'), ('backlog'), ('invented'), ('request'), ('rerun')`); the rest of the schema is Task 2.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_growth_book_domain.py tests/test_growth_domain.py tests/test_growth_schema.py tests/test_dependency_rule.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/domain/growth src/domain/jobs/job.py src/infrastructure/persistence/postgres/schema.sql tests/test_growth_book_domain.py
git commit -m "feat(growth): phase-two vocabulary, settings, candidates, citations and closure rules" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Schema

**Files:**
- Modify: `src/infrastructure/persistence/postgres/schema.sql`
- Test: `tests/test_growth_schema.py` (acrescentar), `tests/test_growth_settings_repository_live.py` (acrescentar)

**Interfaces:**
- Consumes: os vocabulários da Task 1.
- Produces (nomes usados pelas Tasks 4, 5):
  - **No bloco da Fase 1, editado no lugar** (o teste existente pega o *primeiro* `INSERT INTO <tabela>`): o `INSERT INTO search_origin` já lista os cinco valores (Task 1); o `INSERT INTO job_kind (kind) VALUES ('growth_cycle')` passa a `('growth_cycle'), ('growth_followup'), ('growth_mind')`.
  - Bloco novo `-- Growth loop (Fase 2: the book)`, antes de `schema_version`:
    - vocabulário: `gap_origin(origin)`, `gap_diagnosis(diagnosis)`, `book_origin(origin)`, `attempt_state(state)`, `mind_phase(phase)`, `llm_role(role)`, semeadas com `GAP_ORIGINS`, `GAP_DIAGNOSES`, `BOOK_ORIGINS`, `ATTEMPT_STATES`, `MIND_PHASES`, `LLM_ROLES`.
    - `ALTER TABLE gap ADD COLUMN IF NOT EXISTS`: `origin TEXT NOT NULL DEFAULT 'demand' REFERENCES gap_origin(origin)`, `diagnosis TEXT REFERENCES gap_diagnosis(diagnosis)`, `evidence JSONB NOT NULL DEFAULT '{}'`, `book_attempts INTEGER NOT NULL DEFAULT 0`, `diagnosed_at TIMESTAMPTZ`, `closed_at TIMESTAMPTZ`.
    - `ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS` um por campo novo de `GrowthSettings`, com o mesmo padrão (`daily_limit INTEGER NOT NULL DEFAULT 1`, …, `inventor_model TEXT NOT NULL DEFAULT ''`).
    - `growth_attempt(id BIGSERIAL PK, gap_id BIGINT REFERENCES gap(id) ON DELETE SET NULL, book_id INTEGER, origin TEXT NOT NULL REFERENCES book_origin(origin), state TEXT NOT NULL DEFAULT 'pending' REFERENCES attempt_state(state), reason TEXT NOT NULL DEFAULT '', shortlist JSONB NOT NULL DEFAULT '[]', questions JSONB NOT NULL DEFAULT '[]', cycle_id TEXT NOT NULL DEFAULT '', ingest_job_id TEXT NOT NULL DEFAULT '', followup_job_id TEXT NOT NULL DEFAULT '', checked BOOLEAN NOT NULL DEFAULT false, outcome TEXT NOT NULL DEFAULT '', served INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now(), finished_at TIMESTAMPTZ)`; índices `(gap_id)`, `(state)`. Sem FK para `book` nem `job` (comentário: o histórico sobrevive a remoção manual e à limpeza da fila).
    - `growth_book(book_id INTEGER PRIMARY KEY, origin TEXT NOT NULL REFERENCES book_origin(origin), gap_id BIGINT REFERENCES gap(id) ON DELETE SET NULL, attempt_id BIGINT REFERENCES growth_attempt(id) ON DELETE SET NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), completed_day DATE NOT NULL, mind_phase TEXT NOT NULL DEFAULT 'pending' REFERENCES mind_phase(phase))`; índice `(completed_day)`.
    - `growth_author_skip(key TEXT PRIMARY KEY, name TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now())`.
    - `growth_state(id INTEGER PRIMARY KEY CHECK (id = 1), cycles INTEGER NOT NULL DEFAULT 0, last_invented INTEGER NOT NULL DEFAULT 0)` + `INSERT INTO growth_state (id) VALUES (1) ON CONFLICT DO NOTHING`.
    - `growth_llm_call(cycle_id TEXT NOT NULL, role TEXT NOT NULL REFERENCES llm_role(role), calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (cycle_id, role))`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_growth_schema.py
def test_phase_two_vocabularies_are_seeded_with_the_domain_values():
    sql = SCHEMA.read_text(encoding="utf-8")
    for table, values in [("gap_origin", GAP_ORIGINS), ("gap_diagnosis", GAP_DIAGNOSES),
                          ("book_origin", BOOK_ORIGINS), ("attempt_state", ATTEMPT_STATES),
                          ("mind_phase", MIND_PHASES), ("llm_role", LLM_ROLES),
                          ("search_origin", SEARCH_ORIGINS)]:
        insert = re.search(rf"INSERT INTO {table} .*?;", sql, re.S).group(0)
        assert all(f"'{v}'" in insert for v in values), table
    assert "'growth_followup'" in sql and "'growth_mind'" in sql

def test_every_growth_setting_has_a_column():
    sql = SCHEMA.read_text(encoding="utf-8")
    for f in dataclasses.fields(GrowthSettings):
        assert re.search(rf"\b{f.name}\b\s+(TEXT|INTEGER|REAL|BOOLEAN)", sql), f.name

# tests/test_growth_settings_repository_live.py
def test_phase_two_settings_round_trip(isolated_instance):
    repo = GrowthSettingsRepository()
    before = repo.get()
    try:
        assert repo.update(daily_limit=2, librarian_provider="lm-studio").daily_limit == 2
        assert repo.get().librarian_provider == "lm-studio"
    finally:
        repo.update(daily_limit=before.daily_limit, librarian_provider=before.librarian_provider)
```

(`SCHEMA` = `Path("src/infrastructure/persistence/postgres/schema.sql")`, como no arquivo existente.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_schema.py` — Expected: FAIL.
- [ ] **Step 3: Edit the schema** as above.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_growth_schema.py`, then `$env:ACERVO_VERSION='0.0.98'; python tools/test_instance.py up; python -m pytest -q -m live tests/test_growth_settings_repository_live.py` — Expected: PASS, `up` exits 0 (applied twice in a row also exits 0: every statement is idempotent).
- [ ] **Step 5: Commit**

```powershell
git add src/infrastructure/persistence/postgres/schema.sql tests/test_growth_schema.py tests/test_growth_settings_repository_live.py
git commit -m "feat(growth): schema for attempts, growth books, author skips, cycle ledger" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: `IngestBook(annotate=False)` e o handler do ingest

**Files:**
- Modify: `src/application/ingestion/ingest_book.py`, `src/presentation/api/handlers.py` (só `ingest`)
- Test: `tests/test_ingest_annotation_stage.py`, `tests/test_job_handlers.py` (acrescentar)

**Interfaces:**
- Produces: `IngestBook.__call__(book_id: int, reingest: bool = False, allow_low_coverage: bool = False, annotate: bool = True) -> dict`. Com `annotate=False` a etapa `7/7 annotate` ainda abre e fecha, `annotate_book` não é chamado, a nota é `annotation: deferred to growth_mind` e `result["annotation"] == "deferred"`.
- Produces: handler `ingest` passa `annotate=False` **só** quando `job.params.get("annotate") is False` (o dict de kwargs dos testes existentes não muda).

- [ ] **Step 1: Write the failing tests**

```python
def test_stage_seven_is_deferred_when_annotate_is_false() -> None:
    calls, progress = [], SpyProgress()
    result = _build(lambda b: calls.append(b) or {}, progress)(book_id=1342, annotate=False)
    assert calls == [] and result["annotation"] == "deferred"
    assert progress.names().count("end_stage") == 7
    assert ("note", "annotation: deferred to growth_mind") in progress.calls

def test_ingest_handler_defers_annotation_for_growth_books() -> None:
    container = FakeContainer()
    build_handlers(container)[JobKind.INGEST](
        _job(JobKind.INGEST, {"origin": "growth", "annotate": False, "gap_id": 4}), Progress())
    assert container.ingest_book.calls[0][1] == {"reingest": False, "annotate": False}
```

(Confira a forma de `SpyProgress.calls` em `tests/test_progress.py` e ajuste a asserção da nota a ela.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_ingest_annotation_stage.py tests/test_job_handlers.py` — Expected: the two new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same plus `tests/test_ingest_book_stages.py tests/test_progress.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/ingestion/ingest_book.py src/presentation/api/handlers.py tests/test_ingest_annotation_stage.py tests/test_job_handlers.py
git commit -m "feat(ingest): a growth ingest defers stage 7 to growth_mind" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: `GapRepository` ampliado; `bad_unassigned` só com tráfego

**Files:**
- Modify: `src/infrastructure/persistence/postgres/repositories/gap_repository.py`, `search_log_repository.py`
- Test: `tests/test_gap_repository_live.py`, `tests/test_search_log_repository_live.py` (acrescentar)

**Interfaces:**
- Consumes: `GapStore` (Task 1), tabelas da Task 2, `gap_priority`.
- Produces: `GapRepository` implementa o `GapStore` da Task 1 inteiro. Semântica:
  - `create(..., origin, state, diagnosis)` grava os três; `diagnosed_at = now()` quando `diagnosis` vem.
  - `attach`: se a lacuna está `stuck`, a reabre na mesma instrução (mesmo SQL de `reopen`).
  - `reopen(gap_id) -> bool`: só de `stuck` ou `closed`; `state = CASE origin WHEN 'user' THEN 'diagnosed' ELSE 'open' END`, `diagnosis = CASE origin WHEN 'user' THEN 'missing' END`, `book_attempts = 0`, `closed_at = NULL`, `updated_at = now()`; `False` para lacuna ausente ou em outro estado.
  - `to_diagnose()`/`queue()` montam `GapSummary` (perguntas distintas = `count(DISTINCT l.question_norm)`, `has_feedback` = existe `search_feedback` de alguma busca da lacuna) e ordenam em Python com `gap_priority`.
  - `questions(gap_id)`: por `question_norm`, a busca de maior id com os seus hits; `feedback` = o aviso de maior id entre as buscas da lacuna com aquela pergunta; ordem: com aviso primeiro, depois `ts` decrescente.
  - `set_diagnosis` grava `state='diagnosed'`, `diagnosis`, `evidence`, `diagnosed_at`; `set_state('closed')` grava `closed_at`; `add_book_attempt` é `UPDATE ... RETURNING book_attempts`.
  - `list`/`get` devolvem também `origin`, `diagnosis`, `book_attempts`, `evidence`; `get` acrescenta `attempts: [{id, book_id, origin, state, reason, outcome, served, total, error, created_at}]` de `growth_attempt`, mais novas primeiro.
- Produces: `SearchLogRepository.bad_unassigned()` acrescenta `AND l.origin = ANY(%s)` com `list(TRAFFIC_ORIGINS)`.

- [ ] **Step 1: Write the failing tests** (live; prefixo `test-growth `, limpeza como nos arquivos existentes, mais `DELETE FROM growth_attempt WHERE gap_id IS NULL OR gap_id IN (...)` no `_clean`):

```python
def test_a_user_gap_is_created_diagnosed_and_heads_the_queue(repos):
    # two api gaps (one with 2 distinct questions) and one user gap created state="diagnosed",
    # diagnosis="missing", origin="user"; the two api gaps set_diagnosis(..., "missing", {})
    # → [g.id for g in gaps.queue()][0] == user gap; to_diagnose() holds none of the three

def test_questions_are_one_per_question_with_the_latest_feedback(repos):
    # "one" searched twice (feedback useless on the first, useful on the second), "two" once
    # → len(questions) == 2; questions[0].feedback == "useful"; questions[0].record.hits present

def test_a_stuck_gap_reopens_when_a_bad_question_lands_on_it(repos):
    # create, add_book_attempt twice, set_state("stuck") → attach(...) → get(): state "open",
    # book_attempts 0, diagnosis None

def test_reopen_works_from_stuck_or_closed_only(repos):
    # open gap → reopen False; closed → True and state "open"; user gap closed → reopen → "diagnosed"/"missing"

def test_get_lists_the_attempts(repos):
    # insert one growth_attempt row by SQL for the gap → get(gap_id)["attempts"][0]["state"] == "pending"

# tests/test_search_log_repository_live.py
def test_bad_unassigned_ignores_rerun_request_and_invented_searches(repo):
    # one search per origin in ("rerun", "request", "invented", "api"), each judged unserved
    # → bad_unassigned() questions == [P + "api"]
```

- [ ] **Step 2: Run** `$env:ACERVO_VERSION='0.0.98'; python -m pytest -q -m live tests/test_gap_repository_live.py tests/test_search_log_repository_live.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command and `python -m pytest -q tests/test_group_gaps.py tests/test_api_growth.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/infrastructure/persistence/postgres/repositories/gap_repository.py src/infrastructure/persistence/postgres/repositories/search_log_repository.py tests/test_gap_repository_live.py tests/test_search_log_repository_live.py
git commit -m "feat(growth): gaps carry origin, diagnosis and attempts; only traffic makes gaps" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: `GrowthBookRepository`, `GrowthLedgerRepository`, `CitationRepository`

**Files:**
- Create: `src/infrastructure/persistence/postgres/repositories/growth_book_repository.py`, `growth_ledger_repository.py`, `citation_repository.py`
- Test: `tests/test_growth_book_repository_live.py` (`pytestmark = pytest.mark.live`, toda fixture toma `isolated_instance`)

**Interfaces:**
- Consumes: `GrowthBooks`, `GrowthLedger`, `CitationSource` (Task 1), tabelas da Task 2, `author_name`, `same_thinker`, `concept_key`.
- Produces:
  - `GrowthBookRepository` implementa `GrowthBooks`:
    - `start_attempt` grava `shortlist` como lista de `dataclasses.asdict(Candidate)` e `questions` como lista; `attempt()` os reconstrói (`Candidate(**d)` com tuplas).
    - `finish_attempt` grava `state`, `error`, `finished_at = now()`.
    - `check_attempt` grava `outcome`, `served`, `total`, `checked = (outcome != 'deferred')`.
    - `unchecked()`: `state = 'completed' AND NOT checked AND gap_id IS NOT NULL` e a lacuna fora de `closed`; mais antigas primeiro.
    - `has_pending(gap_id)` e `pending_counted()`: tentativas `pending` cujo `ingest_job_id` ainda está `queued`/`running` na tabela `job` (JOIN) — um ingest cancelado à mão não segura vaga para sempre; `pending_counted` só `origin <> 'user'`.
    - `tried_for_gap(gap_id)`: `book_id` não nulos de toda tentativa da lacuna; `failed_books()`: `book_id` das tentativas `failed`.
    - `counted_on(day)`: `count(*) FROM growth_book WHERE origin <> 'user' AND completed_day = %s`.
    - `record_book`: `ON CONFLICT (book_id) DO NOTHING`.
    - `mind_pending()`: `(book_id, mind_phase)` com fase `<> 'projected'`, por `created_at`.
  - `GrowthLedgerRepository` implementa `GrowthLedger`: `next_cycle` é `UPDATE growth_state SET cycles = cycles + 1 WHERE id = 1 RETURNING cycles`; `add_llm_call` é `INSERT ... ON CONFLICT (cycle_id, role) DO UPDATE SET calls = growth_llm_call.calls + 1`; `llm_used` soma os papéis do ciclo (0 sem linha).
  - `CitationRepository` implementa `CitationSource`: `quoted_counts` como `ConceptReader._speaker_names`, mas só `speaker = 'quoted'` (nome por `author_name`, contagens somadas); `catalogue_authors` = autores `contribution = 'author'` em forma de leitura; `quotes_of(name, limit)` lê `quote` das afirmações `quoted` cujo `speaker_name` contém a última palavra de `name` (`ILIKE`) e filtra em Python com `same_thinker(author_name(raw), name)`, as mais longas primeiro, até `limit`; `skip_author` com `ON CONFLICT DO NOTHING`.

- [ ] **Step 1: Write the failing tests** (limpeza: `growth_attempt`/`growth_book` com `book_id >= 990000`, `growth_llm_call` com `cycle_id LIKE 'test-%'`, `growth_author_skip` com `key LIKE 'test %'`; jobs criados pelo teste com kind `'test'`, apagados no fim):

```python
def test_an_attempt_round_trips_with_its_shortlist(repos):
    # start_attempt(Attempt(None, 990001, "citation", shortlist=(Candidate(990001, "T", ("A",), (), ("en",), "", 3),),
    #               questions=("q",), cycle_id="test-c")) → attempt(id).shortlist[0].book_id == 990001

def test_pending_counts_only_live_ingests_and_never_user_ones(repos):
    # attempt A (demand) attached to a queued 'test' job → pending_counted() == 1 and has_pending(gap) True
    # the job finished 'cancelled' → pending_counted() == 0; a user attempt never counts

def test_the_daily_count_reads_completed_day_and_skips_user_books(repos):
    # record_book(990001, "demand", ..., today, "pending"), record_book(990002, "user", ..., today, "annotated"),
    # record_book(990003, "citation", ..., yesterday, ...) → counted_on(today) == 1

def test_failed_and_tried_books(repos):
    # two attempts for one gap (one failed) → tried_for_gap == {both}; failed_books ⊇ {the failed one}

def test_mind_pending_skips_projected_books(repos):

def test_unchecked_lists_completed_attempts_not_yet_checked(repos):
    # finish_attempt(completed) → in unchecked(); check_attempt(id, "deferred", 0, 3) → still in;
    # check_attempt(id, "open", 1, 3) → gone

def test_the_ledger_counts_cycles_and_calls_per_role(repos):
    # n = next_cycle(); next_cycle() == n + 1; add_llm_call("test-c", "judge") twice and ("test-c", "librarian")
    # once → llm_used("test-c") == 3; llm_used("test-none") == 0

def test_author_skips_round_trip(repos):
    # skip_author("test nobody", "Test Nobody", "no gutendex book") twice → skipped_authors() ∋ "test nobody"
```

- [ ] **Step 2: Run** `$env:ACERVO_VERSION='0.0.98'; python -m pytest -q -m live tests/test_growth_book_repository_live.py` — Expected: FAIL (import).
- [ ] **Step 3: Implement** with `connect()`.
- [ ] **Step 4: Run** the same — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/infrastructure/persistence/postgres/repositories/growth_book_repository.py src/infrastructure/persistence/postgres/repositories/growth_ledger_repository.py src/infrastructure/persistence/postgres/repositories/citation_repository.py tests/test_growth_book_repository_live.py
git commit -m "feat(growth): repositories for attempts, growth books, the cycle ledger and citations" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: `LlmBudget`; o juiz da amostra gasta dele; `GroupGaps.place`

**Files:**
- Create: `src/application/growth/budget.py`
- Modify: `src/application/growth/judge_sample.py`, `src/application/growth/group_gaps.py`
- Test: `tests/test_llm_budget.py` (novo), `tests/test_judge_sample.py`, `tests/test_group_gaps.py` (acrescentar; o `FakeGaps.create` existente ganha `origin="demand", state="open", diagnosis=None`)

**Interfaces:**
- Consumes: `GrowthLedger`, `BudgetExhausted`, `LLM_ROLES`.
- Produces:
  - `@dataclass LlmBudget(ledger: GrowthLedger, cycle_id: str, limit: int)`: `used() -> int`; `remaining() -> int` (≥ 0); `spend(role: str) -> None` — `ValueError` para papel fora de `LLM_ROLES`; `BudgetExhausted(f"budget exhausted: {limit} LLM calls")` se `used() >= limit`, **antes** de gravar; senão `ledger.add_llm_call(cycle_id, role)`.
  - `JudgeSample.__call__(judge, limit, since, budget: LlmBudget | None = None) -> dict` — `budget.spend("judge")` imediatamente antes de cada `judge.judge(...)` (a regra `unserved` sem passagem não gasta); `BudgetExhausted` para o laço e o resultado ganha `"budget_exhausted": True`.
  - `JudgeSample.judge_one(judge, record, budget=None) -> Judgement` — o atual `_judge_one`, público, com o `spend` acima; `BudgetExhausted` sobe dele.
  - `GroupGaps.place(record: SearchRecord, min_score: float, origin: str = "demand") -> str` — `"created"` ou `"assigned"`; lê `open_centroids()` na hora. `__call__` continua com os centroides em memória e passa a criar com `origin="demand"`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_llm_budget.py — FakeLedger with a dict of calls
def test_spend_records_the_role_until_the_limit():
    budget = LlmBudget(FakeLedger(), "c", 2)
    budget.spend("judge"); budget.spend("librarian")
    with pytest.raises(BudgetExhausted):
        budget.spend("judge")
    assert budget.ledger.calls == {("c", "judge"): 1, ("c", "librarian"): 1}

def test_a_zero_budget_spends_nothing():
    with pytest.raises(BudgetExhausted):
        LlmBudget(FakeLedger(), "c", 0).spend("judge")

def test_an_unknown_role_is_refused():
    with pytest.raises(ValueError):
        LlmBudget(FakeLedger(), "c", 9).spend("writer")

# tests/test_judge_sample.py
def test_the_budget_stops_the_sample_and_says_so():
    # 3 records with hits, budget limit 2 → judged == 2, result["budget_exhausted"] is True, judge called twice

def test_a_rule_judgement_spends_no_budget():
    # one record without hits, budget limit 0 → judged == 1, unserved == 1, no budget_exhausted

# tests/test_group_gaps.py
def test_place_opens_a_gap_with_its_origin():
    # FakeGaps empty → place(rec, 0.8, origin="invented") == "created"; created[0] origin "invented"
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_llm_budget.py tests/test_judge_sample.py tests/test_group_gaps.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same plus `tests/test_run_cycle.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/budget.py src/application/growth/judge_sample.py src/application/growth/group_gaps.py tests/test_llm_budget.py tests/test_judge_sample.py tests/test_group_gaps.py
git commit -m "feat(growth): one LLM budget per cycle, spent first by the judge" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: `LLMLibrarian` (`l1`) e `LLMQuestionInventor` (`q1`)

**Files:**
- Create: `src/infrastructure/growth/llm_librarian.py`, `src/infrastructure/growth/llm_question_inventor.py`
- Test: `tests/test_llm_librarian.py`, `tests/test_llm_question_inventor.py`

**Interfaces:**
- Consumes: `ChatModel`, `Message`, `LLMAuthError`, `LLMUsageLimitError`, `LLMError` (`infrastructure/llm/base.py`); `Candidate`; `normalise_question`.
- Produces: as duas classes com o construtor de `LLMRelevanceJudge` — `(chat=None, *, factory=None, provider="", model="")`, modelo resolvido na primeira chamada, falha da fábrica ⇒ `AnnotatorUnavailable`, `LLMAuthError`/`LLMUsageLimitError` ⇒ `AnnotatorUnavailable`, JSON malformado ⇒ `ValueError`.
  - `LLMLibrarian.prompt_version = "l1"`.
    - `terms(questions) -> list[str]`, schema `{"terms": [str]}`. Limpeza: `strip`, vazios fora, repetidos (casefold) fora, cada um ≤ 80 caracteres, no máximo `MAX_TERMS = 6`, na ordem do modelo. Lista vazia é resposta válida.
    - `choose(questions, candidates) -> (book_id, reason)`, schema `{"book_id": int, "reason": str}`. Mensagem do usuário: as perguntas numeradas, depois um bloco por candidato `=== book=<id> title=<t> authors=<a; b> languages=<en> downloads=<n>\nsubjects: <s; s>\nsummary: <summary>`. `book_id` fora dos candidatos ⇒ `ValueError`; `reason` = primeira linha, cortada em 300 caracteres.
    - `SYSTEM_PROMPT_TERMS` diz: o catálogo é o Project Gutenberg (domínio público, quase tudo anterior a 1930); termos são sobrenomes de autor, títulos ou assuntos, de 1 a 5 palavras, em inglês e, quando o livro provável é de outra língua, também nela; **quando uma pergunta nomeia uma obra ou um autor com a obra, o título dessa obra é o primeiro termo**; nada de aspas nem operadores. Exemplos inventados (um autor e uma obra fictícios).
    - `SYSTEM_PROMPT_CHOOSE` diz: escolha o livro com mais chance de conter passagens que respondam às perguntas; a obra nomeada vence; quando as "perguntas" são citações atribuídas a um autor, escolha a obra de onde vêm, e se nada permitir dizer, a mais baixada; prefira a língua das perguntas ou o inglês; justifique em uma linha. Exemplos inventados.
  - `LLMQuestionInventor.prompt_version = "q1"`. `invent(catalogue, count) -> list[str]`, schema `{"questions": [str]}`; mensagem: o catálogo, um livro por linha, e o número pedido. Prompt: perguntas que um leitor curioso faria a uma biblioteca de domínio público e que **este catálogo provavelmente não cobre**; respondíveis por algum livro de domínio público; em português ou inglês; nenhuma sobre um livro que já está no catálogo; uma pergunta por item, sem numeração. Limpeza: `strip`, vazias fora, repetidas por `normalise_question` fora, ≤ 300 caracteres, no máximo `count`.

- [ ] **Step 1: Write the failing tests** (`FakeChat` como em `tests/test_llm_relevance_judge.py`; `C = [Candidate(11, "Alpha", ("Doe, Jane",), ("Tides",), ("en",), "", 50), Candidate(12, "Beta", ...)]`):

```python
def test_terms_are_cleaned_deduplicated_and_capped():
    chat = FakeChat(reply={"terms": [" The Book of Tides ", "the book of tides", "", "Doe", *"abcdefg"]})
    assert LLMLibrarian(chat).terms(["What moves the tides?"]) == ["The Book of Tides", "Doe", "a", "b", "c", "d"]

def test_choose_returns_a_listed_book_and_one_line():
    chat = FakeChat(reply={"book_id": 12, "reason": "names the work\nmore"})
    assert LLMLibrarian(chat).choose(["q"], C) == (12, "names the work")

def test_choose_refuses_a_book_outside_the_candidates():
    with pytest.raises(ValueError):
        LLMLibrarian(FakeChat(reply={"book_id": 99, "reason": "x"})).choose(["q"], C)

def test_the_choose_prompt_carries_every_candidate():
    chat = FakeChat(reply={"book_id": 11, "reason": "x"})
    LLMLibrarian(chat).choose(["q"], C)
    assert "=== book=11" in chat.messages[1].content and "=== book=12" in chat.messages[1].content

def test_quota_stops_the_librarian_as_unavailable():
    with pytest.raises(AnnotatorUnavailable):
        LLMLibrarian(FakeChat(error=LLMUsageLimitError("q"))).terms(["q"])

def test_the_prompts_name_a_named_work_first():
    assert "first" in SYSTEM_PROMPT_TERMS and "Project Gutenberg" in SYSTEM_PROMPT_TERMS

# tests/test_llm_question_inventor.py
def test_invented_questions_are_deduplicated_and_capped():
    chat = FakeChat(reply={"questions": ["Why do tides turn?", "why do tides turn", "", "What is thrift?", "x?"]})
    assert LLMQuestionInventor(chat).invent(["Alpha — Doe, Jane — Tides"], 2) == ["Why do tides turn?", "What is thrift?"]

def test_the_catalogue_reaches_the_prompt():
def test_a_malformed_reply_is_an_error():
def test_a_bad_provider_setting_is_unavailable():   # factory raises LLMError → AnnotatorUnavailable
```

(Confira o nome do atributo de texto de `Message` em `infrastructure/llm/base.py` e use-o.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_llm_librarian.py tests/test_llm_question_inventor.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/infrastructure/growth/llm_librarian.py src/infrastructure/growth/llm_question_inventor.py tests/test_llm_librarian.py tests/test_llm_question_inventor.py
git commit -m "feat(growth): librarian (l1) and question inventor (q1) over the selectable chat model" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: `DiagnoseGaps` (etapa `4/5 diagnose`)

**Files:**
- Create: `src/application/growth/diagnose_gaps.py`
- Test: `tests/test_diagnose_gaps.py`

**Interfaces:**
- Consumes: `GapStore.to_diagnose/questions/set_diagnosis`, `wide_pool`, `PassageToJudge`, `RelevanceJudge`, `LlmBudget`, `BudgetExhausted`, `Filters`; um `search` com a assinatura do `SearchAcervo` `(question, filters, top=None) -> (passages, candidates, warnings)`.
- Produces: `@dataclass DiagnoseGaps(gaps: GapStore, search: Callable, book_ids: Callable[[], list[int]], progress: ProgressReporter = NullProgress())`, `__call__(judge: RelevanceJudge, budget: LlmBudget, max_questions: int) -> dict` com `diagnosed`, `missing`, `misranked`, `failed` (e `budget_exhausted` quando for o caso). Constantes no módulo: `ORIGINAL_TOP = 8`, `WIDE_FUSED_TOP = 50`, `WIDE_PER_BOOK_TOP = 8`, `MAX_JUDGED_PASSAGES = 24`.
  Por lacuna de `to_diagnose()` (`set_total`, `advance` por lacuna, `detail(label[:60])`):
  1. Até `max_questions` de `gaps.questions(gap_id)`, na ordem devolvida.
  2. Por pergunta: `original` = chaves `(book_id, path)` dos primeiros `ORIGINAL_TOP` hits gravados; `fused` = `search(q, Filters(), top=WIDE_FUSED_TOP)`; `per_book` = `search(q, Filters(books=[b]), top=WIDE_PER_BOOK_TOP)` para cada `b` de `book_ids()`; `pool = wide_pool(original, fused_keys, per_book_keys, MAX_JUDGED_PASSAGES)`; o texto e o título vêm das próprias `Passage` (`fragment.text`, `book_title`) — nenhuma leitura extra. Pool vazio: nenhuma chamada.
  3. `budget.spend("judge")`, `judge.judge(q, passages)`; chaves `relevant` ⇒ `misranked`, para de perguntar nessa lacuna.
  4. `gaps.set_diagnosis(gap_id, diagnosis, {"relevant": [keys], "questions": [search_ids julgados]})`.
  - **Não grava** nada em `search_log` (R4).
  - Falha do juiz (não cota) numa pergunta: a lacuna fica `open` para o próximo ciclo e conta `failed`; 3 lacunas seguidas falhando ⇒ `AnnotatorUnavailable`; `AnnotatorUnavailable`/`JobCancelled` sobem; `BudgetExhausted` para o laço (a lacuna em curso fica `open`).
  - Lacuna `misranked` fica `diagnosed` e fora da fila do livro: a Fase 3 a consome (comentário no módulo).

- [ ] **Step 1: Write the failing tests** (FakeGaps com `to_diagnose`, `questions`, `set_diagnosis`; FakeSearch que devolve `Passage`s por `(question, tuple(filters.books), top)`; FakeJudge que grava as chaves recebidas):

```python
def test_a_relevant_passage_outside_the_original_top_is_misranked():
    # original hits (1,"a"); fused returns (1,"a"),(2,"x"); judge says {"2:x": "relevant"} → set_diagnosis(g, "misranked", {"relevant": ["2:x"], ...})

def test_no_relevant_passage_is_missing_after_every_question():
    # 3 questions, judge all irrelevant, max_questions 2 → judge called twice, diagnosis "missing"

def test_the_judge_never_sees_the_original_top_and_at_most_24():
    # 60 fused passages, original = first 8 → the judged keys exclude those 8 and len == 24

def test_each_book_is_searched_with_its_filter():
    # book_ids [11, 12] → FakeSearch saw Filters(books=[11]) and Filters(books=[12]) with top 8, and one top-50 unfiltered

def test_an_empty_pool_costs_no_call_and_is_missing():

def test_the_budget_stops_the_stage_and_leaves_the_gap_open():
    # budget limit 0 → set_diagnosis never called, result["budget_exhausted"] is True

def test_diagnosis_writes_nothing_to_the_search_log():
    # DiagnoseGaps has no log/recorder field: assert not hasattr(diagnose, "record")
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_diagnose_gaps.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/diagnose_gaps.py tests/test_diagnose_gaps.py
git commit -m "feat(growth): diagnose gaps as missing or misranked over a wide pool" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: `ChooseBook` e `LaunchIngest`

**Files:**
- Create: `src/application/growth/choose_book.py`, `src/application/growth/launch_ingest.py`
- Test: `tests/test_choose_book.py`, `tests/test_launch_ingest.py`

**Interfaces:**
- Consumes: `BookFinder`, `GrowthBooks`, `Librarian`, `LlmBudget`, `rank_candidates`, `by_author`, `Attempt`, `JobStore` (`domain/jobs/ports.py`), `JobKind`.
- Produces:
  - `@dataclass(frozen=True) Choice(candidate: Candidate, reason: str, shortlist: tuple[Candidate, ...])`.
  - `@dataclass ChooseBook(finder: BookFinder, ingested: Callable[[], list[int]], books: GrowthBooks, max_terms: int = 6, max_candidates: int = 10)`:
    - `shortlist(terms: list[str], exclude: set[int], author: str | None = None) -> tuple[list[Candidate], int]` — `finder.find` por termo (até `max_terms`; exceção num termo ⇒ log e o termo fica de fora); com `author`, cada lista passa por `by_author`; o segundo valor é quantas linhas casaram **antes** da exclusão (0 ⇒ "esse autor não tem livro no Gutendex"); exclusão = `exclude ∪ ingested() ∪ books.failed_books()`.
    - `terms(librarian, budget, questions) -> list[str]` — `budget.spend("librarian")`, `librarian.terms(questions)`.
    - `pick(librarian, budget, questions, shortlist) -> Choice | None` — vazia ⇒ `None` sem chamada; um candidato ⇒ `Choice(c, "only candidate", ...)` sem chamada (D-f); senão `budget.spend("librarian")` e `librarian.choose(questions, shortlist)`.
    - `remaining(shortlist: Iterable[Candidate], exclude: set[int]) -> list[Candidate]` — a lista guardada numa tentativa, menos `exclude ∪ ingested() ∪ books.failed_books()`, na ordem original (o followup escolhe o próximo dela).
  - `@dataclass LaunchIngest(jobs: JobStore, books: GrowthBooks)`, `__call__(choice: Choice, origin: str, gap_id: int | None, cycle_id: str, questions: list[str], chain: int = 0) -> int` (o id da tentativa), nesta ordem:
    1. `attempt_id = books.start_attempt(Attempt(gap_id, choice.candidate.book_id, origin, "pending", choice.reason, choice.shortlist, tuple(questions), cycle_id))`
    2. `ingest_id = jobs.enqueue(JobKind.INGEST, book_id, {"origin": "user" if origin == "user" else "growth", "annotate": origin == "user", "gap_id": gap_id, "attempt_id": attempt_id})`
    3. `followup_id = jobs.enqueue(JobKind.GROWTH_FOLLOWUP, book_id, {"ingest_job_id": ingest_id, "attempt_id": attempt_id, "cycle_id": cycle_id, "waits": 0, "chain": chain})`
    4. `books.attach_jobs(attempt_id, ingest_id, followup_id)`

- [ ] **Step 1: Write the failing tests**

```python
def test_the_shortlist_excludes_ingested_failed_and_tried_books():
    # finder returns rows 1,2,3,4 for "t"; ingested [1]; failed_books {2}; exclude {3} → [4]

def test_a_term_that_fails_is_skipped():
    # finder raises for "bad", returns row 5 for "good" → shortlist ids [5]

def test_an_author_shortlist_keeps_only_that_author_and_counts_matches():
    # rows by "Hume, David" (ingested) and "Smith, Adam" → shortlist([..], set(), author="David Hume") == ([], 1)

def test_one_candidate_is_chosen_without_calling_the_librarian():
    # pick with 1 candidate, budget limit 0 → Choice(..., "only candidate"); librarian.choose never called

def test_pick_spends_one_librarian_call():
    # 2 candidates → ledger has one ("c", "librarian")

def test_remaining_keeps_the_stored_order_minus_the_excluded():
    # shortlist (11, 12, 13), failed_books {11}, exclude {13} → [12]

def test_launch_enqueues_the_ingest_before_its_followup():
    # FakeJobs records order → [("ingest", 11, {"origin": "growth", "annotate": False, "gap_id": 4, "attempt_id": 1}),
    #  ("growth_followup", 11, {"ingest_job_id": "j1", "attempt_id": 1, "cycle_id": "c", "waits": 0, "chain": 0})]
    # books.attach_jobs called with (1, "j1", "j2")

def test_a_user_launch_annotates_on_ingest():
    # origin "user" → ingest params origin "user", annotate True
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_choose_book.py tests/test_launch_ingest.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/choose_book.py src/application/growth/launch_ingest.py tests/test_choose_book.py tests/test_launch_ingest.py
git commit -m "feat(growth): shortlist and choose a book, launch its ingest and follow-up" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: `CheckGap` (fechamento) e `GrowthFollowup`

**Files:**
- Create: `src/application/growth/check_gap.py`, `src/application/growth/followup.py`
- Test: `tests/test_check_gap.py`, `tests/test_growth_followup.py`

**Interfaces:**
- Consumes: `GapStore`, `GrowthBooks`, `SearchLog`, `RecordSearch`, `JudgeSample.judge_one`, `closure_outcome`, `LlmBudget`, `ChooseBook`, `LaunchIngest`, `JobStore`, `GrowthSettingsStore`, `GrowthLedger`, `JobState`, `TERMINAL_STATES`.
- Produces:
  - `@dataclass CheckGap(gaps: GapStore, books: GrowthBooks, search: Callable, record: RecordSearch, log: SearchLog, judge_sample: JudgeSample)`:
    - `__call__(gap_id: int, judge: RelevanceJudge, budget: LlmBudget, attempt_id: int) -> dict` com `outcome` (`closed`|`open`|`deferred`), `served`, `total`, `judged`. Algoritmo: `questions = gaps.questions(gap_id)`, `total = len`; as de aviso `useful` contam `served` sem re-execução; cada outra é buscada (`search(q, Filters(), top=None)`), gravada por `record(q, {"top": None, "gap_id": gap_id, "attempt_id": attempt_id, "of": record.id}, passages, took_ms, 200, origin="rerun")`, lida de volta (`log.get`), julgada por `judge_sample.judge_one(judge, rerun, budget)` e o veredito gravado (`log.add_judgement`); para assim que `closure_outcome` decide. Re-execução sem id gravado, ou falha do juiz que não é cota, deixa a pergunta sem veredito; `BudgetExhausted` interrompe; indecidido no fim ⇒ `deferred`. `closed` ⇒ `gaps.set_state(gap_id, "closed")`. Sempre `books.check_attempt(attempt_id, outcome, served, total)`.
    - `settle(gap_id: int, book_attempts: int, max_book_attempts: int) -> str` — `"stuck"` (e `set_state`) quando `book_attempts >= max_book_attempts`, senão `"open"`. **Costura da Fase 3** (docstring): o ajuste sem código entra aqui, antes do `stuck`.
  - `@dataclass GrowthFollowup(jobs: JobStore, books: GrowthBooks, gaps: GapStore, check_gap: CheckGap, choose_book: ChooseBook, launch: LaunchIngest, settings: GrowthSettingsStore, ledger: GrowthLedger, judge_factory: Callable[[GrowthSettings], RelevanceJudge], librarian_factory: Callable[[GrowthSettings], Librarian], today: Callable[[], date], progress: ProgressReporter = NullProgress())`. `STAGES = ("1/1 follow up",)`; constantes `MAX_FOLLOWUP_WAITS = 3`, `MAX_CHAIN = 3`. `__call__(params: dict) -> dict`, dentro da sua etapa:
    1. `attempt = books.attempt(params["attempt_id"])`; ausente ⇒ `{"attempt": None}`.
    2. `job = jobs.get(params["ingest_job_id"])`. Ausente ou não terminal: com `waits < MAX_FOLLOWUP_WAITS`, enfileira outro `growth_followup` com `waits + 1`, `attach_jobs(attempt_id, followup_job_id=novo)`, devolve `{"waiting": True, "followup_job_id": novo}`; senão `finish_attempt(..., "failed", "ingest did not finish")`.
    3. `completed`: `finish_attempt(..., "completed")`. Com `job.result["skipped"]` verdadeiro: erro `"already in the acervo"`, **sem** `record_book` (D-j). Senão `record_book(book_id, attempt.origin, attempt.gap_id, attempt.id, today(), fase)` com `fase = "annotated"` se `origin == "user"` e `job.result.get("annotation")` é dict, senão `"pending"`. Com `gap_id`: `n = gaps.add_book_attempt(gap_id)`; `gs = settings.get()`; `budget = LlmBudget(ledger, params["cycle_id"], gs.max_llm_calls)`; `check = check_gap(gap_id, judge_factory(gs), budget, attempt.id)`; `outcome == "open"` ⇒ `check_gap.settle(gap_id, n, gs.max_book_attempts)`.
    4. `failed`: `finish_attempt(..., "failed", job.error)`; com `chain < MAX_CHAIN`: restantes = `choose_book.remaining(attempt.shortlist, books.tried_for_gap(gap_id) if gap_id else {attempt.book_id})`; `pick` com `librarian_factory(gs)` e o orçamento do ciclo sobre `list(attempt.questions)`; havendo escolha, `launch(choice, attempt.origin, attempt.gap_id, cycle_id, questions, chain + 1)`. `BudgetExhausted` ⇒ resultado `{"next": "budget exhausted"}` (a lacuna espera o próximo ciclo).
    5. `cancelled`: `finish_attempt(..., "failed", "ingest cancelled")`, nenhum próximo — quem cancelou decidiu.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_check_gap.py
def test_a_majority_served_closes_the_gap():
    # 3 questions, judge served, served → stops after 2 judgements; set_state(g, "closed"); check_attempt(a, "closed", 2, 3)

def test_a_client_useful_counts_as_served_without_a_search():
    # questions [useful, other, other]; judge served once → closed, search called once

def test_reruns_are_recorded_as_rerun_with_the_gap_and_judged():
    # RecordSearch spy: origin "rerun", params {"top": None, "gap_id": g, "attempt_id": a, "of": <search id>}; add_judgement called

def test_the_budget_running_out_defers_the_check():
    # budget 0, 3 questions with no feedback → outcome "deferred", check_attempt(a, "deferred", 0, 3), no set_state

def test_settle_is_stuck_only_at_the_limit():
    # settle(g, 2, 3) == "open"; settle(g, 3, 3) == "stuck" and set_state(g, "stuck")

# tests/test_growth_followup.py — FakeJobs.get returns scripted Job states
def test_a_completed_ingest_records_the_book_and_checks_the_gap():
    # job completed {"annotation": "deferred"} → record_book(11, "demand", 4, 1, TODAY, "pending"); add_book_attempt(4); check_gap called

def test_a_user_book_annotated_on_ingest_starts_annotated():

def test_a_skipped_ingest_is_not_counted_as_growth():
    # result {"skipped": True} → finish_attempt(1, "completed", "already in the acervo"); record_book never called

def test_a_failed_ingest_launches_the_next_candidate():
    # shortlist (11, 12, 13); 11 failed; librarian picks 12 → launch(choice 12, "demand", 4, "c", questions, chain=1)

def test_a_failed_chain_stops_after_three():
    # params chain 3 → no launch

def test_a_cancelled_ingest_launches_nothing():

def test_an_unfinished_ingest_requeues_the_followup_at_most_three_times():
    # job "queued", waits 0..2 → enqueue growth_followup with waits+1; waits 3 → finish_attempt(1, "failed", "ingest did not finish"), no enqueue

def test_the_followup_never_checks_a_book_whose_ingest_did_not_complete():
    # job "failed" → check_gap never called, record_book never called

def test_the_followup_owns_one_stage():
    # RecordingProgress: plan(("1/1 follow up",)), begin_stage, end_stage
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_check_gap.py tests/test_growth_followup.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/check_gap.py src/application/growth/followup.py tests/test_check_gap.py tests/test_growth_followup.py
git commit -m "feat(growth): follow a growth ingest, check whether its gap closed" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: `InventQuestions` e `GrowBooks` (etapa `5/5 grow`)

**Files:**
- Create: `src/application/growth/invent_questions.py`, `src/application/growth/grow_books.py`
- Test: `tests/test_invent_questions.py`, `tests/test_grow_books.py`

**Interfaces:**
- Consumes: Tasks 6, 9, 10; `CitationSource`, `cited_authors`, `concept_key`, `GrowthLedger`, `book_origin_of`, `QuestionInventor`.
- Produces:
  - `@dataclass InventQuestions(search: Callable, record: RecordSearch, log: SearchLog, judge_sample: JudgeSample, group_gaps: GroupGaps, catalogue: Callable[[], list[str]])`, `__call__(inventor, judge, budget, count: int, min_score: float) -> dict` com `invented`, `unserved`, `created`, `assigned`: `budget.spend("inventor")`; `inventor.invent(catalogue(), count)`; por pergunta: busca, grava com `origin="invented"` (busca quebrada — toda estratégia avisou e nada voltou — é pulada), lê de volta, `judge_one`, grava o veredito; só `unserved` ⇒ `group_gaps.place(rec, min_score, origin="invented")`. `BudgetExhausted` sobe (o `GrowBooks` o trata).
  - `@dataclass GrowBooks(gaps: GapStore, books: GrowthBooks, choose_book: ChooseBook, launch: LaunchIngest, check_gap: CheckGap, citations: CitationSource, invent: InventQuestions, ledger: GrowthLedger, today: Callable[[], date], progress: ProgressReporter = NullProgress())`, `__call__(gs: GrowthSettings, librarian: Librarian, inventor: QuestionInventor, judge: RelevanceJudge, budget: LlmBudget, cycle_number: int) -> dict` com `rechecked`, `launched` (book ids), `no_candidate` (gap ids), `stuck` (gap ids), `failed`, `citation`, `invented` (e `budget_exhausted`). Constante `MAX_AUTHORS_PER_CYCLE = 5`. Em ordem:
    0. **Conferências adiadas** (D-h): cada `books.unchecked()` passa de novo por `check_gap(a.gap_id, judge, budget, a.id)`; `open` ⇒ `check_gap.settle(a.gap_id, g.book_attempts, gs.max_book_attempts)` com `g` = o `GapSummary` da lacuna em `gaps.queue()` (o incremento já foi feito pelo followup); lacuna fora da fila (fechada ou `stuck` entretanto) não passa por `settle`.
    1. `slots = max(0, gs.daily_limit - books.counted_on(today()) - books.pending_counted())`.
    2. **Demanda**, para cada lacuna de `gaps.queue()`: pula se `books.has_pending(id)`; pula se `origin != "user"` e `slots == 0`; `questions` = as perguntas de `gaps.questions(id)`, até 5; `terms = choose_book.terms(...)`; `shortlist, _ = choose_book.shortlist(terms, books.tried_for_gap(id))`; `choice = choose_book.pick(...)`.
       - Sem escolha: `start_attempt(Attempt(id, None, book_origin_of(origin), "no_candidate", f"no candidate for terms: {', '.join(terms)}"))`, `n = gaps.add_book_attempt(id)`, `check_gap.settle(id, n, gs.max_book_attempts)` (D-c).
       - Com escolha: `launch(choice, book_origin_of(origin), id, budget.cycle_id, questions)`; `slots -= 1` só fora de `user`.
       - Erro do bibliotecário que não é cota (`ValueError` etc.): log, `failed += 1`, a lacuna espera o próximo ciclo; 3 lacunas seguidas assim ⇒ `AnnotatorUnavailable`.
    3. **Citação** (6.7.1), só se `slots > 0` e nenhum lançamento fora de `user` neste ciclo: `cited_authors(citations.quoted_counts(), citations.catalogue_authors(), citations.skipped_authors())[:MAX_AUTHORS_PER_CYCLE]`; por autor: `shortlist, matched = choose_book.shortlist([name], set(), author=name)`; `matched == 0` ⇒ `citations.skip_author(concept_key(name), name, "no gutendex book")`; shortlist vazia ⇒ próximo autor; senão `questions = [f"Quoted as {name}: {q}" for q in citations.quotes_of(name, 5)] or [f"A work by {name}"]`, `pick`, `launch(choice, "citation", None, budget.cycle_id, questions)`, para. Resultado `{"author": name, "book_id": id}` ou `{"authors_tried": k, "book_id": None}`.
    4. **Inventor** (6.7.2), quando `gs.invent_count > 0` e (o passo 3 rodou e não lançou nada, ou `cycle_number - ledger.last_invented() >= gs.invent_every`): `invent(inventor, judge, budget, gs.invent_count, gs.gap_merge_score)`; `ledger.set_last_invented(cycle_number)`.
    - `BudgetExhausted` em qualquer passo: para e devolve o que fez com `budget_exhausted: True`. `AnnotatorUnavailable`/`JobCancelled` sobem.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_invent_questions.py
def test_only_unserved_invented_questions_become_invented_gaps():
    # inventor gives ["a?", "b?"]; judge: a unserved, b served → place called once with origin "invented"; records origin "invented"

def test_inventing_spends_one_inventor_call():

# tests/test_grow_books.py — fakes for every port; TODAY fixed
def test_a_missing_gap_gets_a_book_within_the_daily_limit():
    # one demand gap, daily_limit 1 → launched == [11]; launch origin "demand", gap 4

def test_pending_growth_ingests_count_against_the_daily_limit():
    # pending_counted() == 1, daily_limit 1 → nothing launched for a demand gap

def test_a_user_gap_ignores_the_daily_limit():
    # counted_on(today) == 1, daily_limit 1, user gap → launched with origin "user"; slots unchanged

def test_a_gap_without_candidates_spends_an_attempt_and_ends_stuck():
    # finder returns nothing; book_attempts reaches 3 (max 3) → no_candidate attempt, settle → "stuck" in result["stuck"]

def test_a_gap_with_a_live_ingest_is_not_chosen_again():

def test_a_librarian_error_skips_the_gap_and_ingests_nothing():
    # librarian.choose raises ValueError → failed 1, launch never called

def test_without_demand_the_most_quoted_missing_author_gives_the_book():
    # queue empty; cited_authors → [("Jonathan Edwards", 236), ...]; finder rows by Edwards → launch(..., "citation", None, ...)

def test_an_author_gutendex_does_not_know_is_skipped_for_good():
    # finder returns rows of other authors only → skip_author("jonathan edwards", "Jonathan Edwards", "no gutendex book")

def test_the_inventor_runs_when_citations_give_nothing():

def test_the_inventor_runs_every_invent_every_cycles():
    # demand launched (citation step skipped); cycle_number 7, last_invented 4, invent_every 3 → invent called; set_last_invented(7)

def test_a_deferred_check_is_redone_by_the_next_cycle():
    # unchecked() → [attempt] → check_gap called before any terms() call

def test_the_budget_running_out_ends_the_stage_with_what_was_done():
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_invent_questions.py tests/test_grow_books.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/invent_questions.py src/application/growth/grow_books.py tests/test_invent_questions.py tests/test_grow_books.py
git commit -m "feat(growth): grow the acervo by demand, by citation, or by invented questions" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: `GrowMind` (job `growth_mind`)

**Files:**
- Create: `src/application/growth/grow_mind.py`
- Test: `tests/test_grow_mind.py`

**Interfaces:**
- Consumes: `GrowthBooks.mind_pending/set_mind_phase`, `AnnotatorUnavailable`, `JobCancelled`.
- Produces: `STAGES = ("1/4 annotate", "2/4 resolve concepts", "3/4 relate", "4/4 project mind")`; `@dataclass GrowMind(books: GrowthBooks, annotate: Callable[[int], dict], resolve: Callable[[], dict], relate: Callable[[int], dict], project: Callable[[], dict], progress: ProgressReporter = NullProgress())`, `__call__() -> dict` com `books`, `annotated`, `related`, `projected` (listas de ids), `failed` (`{book_id: erro}`) e, quando falham, `resolve`/`project` como `"failed: ..."`. Abre as 4 etapas (sempre as 4, mesmo vazias):
  1. cada livro em `pending`: `annotate(id)`; `failed == 0` no resultado ⇒ fase `annotated`; senão fica `pending` (retoma amanhã pela identidade da anotação).
  2. havendo algum `annotated`: `resolve()` uma vez.
  3. cada `annotated`: `relate(id)`; `failed == 0` ⇒ `related`.
  4. havendo algum `related`: `project()` uma vez; sucesso ⇒ todos os `related` viram `projected`.
  - `AnnotatorUnavailable`/`JobCancelled` sobem (fases já gravadas ficam); outra exceção por livro vai para `failed`; em `resolve`/`project`, para o resultado e o laço segue.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_mind_runs_in_order_and_advances_each_phase():
    # mind_pending [(11, "pending"), (12, "annotated")] → calls: annotate(11), resolve(), relate(11), relate(12), project()
    # phases set: 11 annotated, 11 related, 12 related, 11 projected, 12 projected

def test_resolve_and_project_run_once_per_batch():

def test_a_book_with_failed_fragments_stays_pending():

def test_quota_stops_the_job_and_keeps_what_was_done():
    # annotate(11) ok, annotate(12) raises AnnotatorUnavailable → raises; set_mind_phase(11, "annotated") already called

def test_a_graph_outage_leaves_books_related():
    # project raises RuntimeError → result["project"] startswith "failed:", no "projected" phase set

def test_four_stages_always_open_and_close():
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_grow_mind.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/grow_mind.py tests/test_grow_mind.py
git commit -m "feat(growth): growth_mind annotates, resolves, relates and projects growth books" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 13: O ciclo de cinco etapas, os handlers e o container

**Files:**
- Modify: `src/application/growth/run_cycle.py`, `src/presentation/api/handlers.py`, `src/presentation/container.py`
- Test: `tests/test_run_cycle.py` (atualizar o existente), `tests/test_growth_handlers.py` (novo)

**Interfaces:**
- Consumes: Tasks 6, 8, 11, 12, 10; `JobStore.list_jobs(limit, *, state, kind)`.
- Produces:
  - `run_cycle.STAGES = ("1/5 import backlog", "2/5 judge sample", "3/5 group gaps", "4/5 diagnose", "5/5 grow")`.
  - `RunGrowthCycle` ganha, **antes** de `progress`: `diagnose_gaps: DiagnoseGaps`, `grow_books: GrowBooks`, `ledger: GrowthLedger`, `librarian_factory: Callable[[GrowthSettings], Librarian]`, `inventor_factory: Callable[[GrowthSettings], QuestionInventor]`, `jobs: JobStore`. `__call__(cycle_id: str = "") -> dict`:
    1. `gs = settings.get()`; `n = ledger.next_cycle()`; `budget = LlmBudget(ledger, cycle_id or f"cycle-{n}", gs.max_llm_calls)`; o juiz é construído uma vez (`judge_factory(gs)`) e serve as etapas 2, 4, 5.
    2. Etapa 2: `judge_sample(judge, min(gs.judge_sample, gs.max_llm_calls), since, budget=budget)`; etapa 4: `diagnose_gaps(judge, budget, gs.diagnose_questions)`; etapa 5: `grow_books(gs, librarian_factory(gs), inventor_factory(gs), judge, budget, n)`. Todos rebindados ao `progress` do ciclo com `replace`, como hoje.
    3. Depois de cada etapa, `result[<chave>].get("budget_exhausted")` ⇒ `progress.note("budget exhausted")`, `result["note"] = "budget exhausted"`, nenhuma etapa seguinte (D-b).
    4. Último ato, também depois de `budget exhausted` (não depois de exceção): se `jobs.list_jobs(1, state="queued", kind=JobKind.GROWTH_MIND)` está vazia, `result["mind_job_id"] = jobs.enqueue(JobKind.GROWTH_MIND, None, {"cycle_id": budget.cycle_id})`.
    - Chaves do resultado: `backlog`, `judge`, `gaps`, `diagnose`, `grow`, `cycle`, `budget` (`{"limit", "used"}`), `mind_job_id`.
  - Handlers:
    - `growth_cycle(job, progress)` → `_with_progress(container.run_growth_cycle, progress)(cycle_id=job.id)`.
    - `growth_followup(job, progress)` → `_with_progress(container.growth_followup, progress)(job.params)`.
    - `growth_mind(job, progress)` → `GrowMind(books=container.growth_books, annotate=_with_progress(container.annotate_book_inline, _DetailOnly(progress)), resolve=_with_progress(container.resolve_concepts, _DetailOnly(progress)), relate=_with_progress(container.relate_book_inline, _DetailOnly(progress)), project=_with_progress(container.project_mind_inline, _DetailOnly(progress)), progress=progress)()`. `_DetailOnly` impede que o `ResolveConcepts` (dono de duas etapas próprias) e os outros desenhem no painel do job.
    - Registrados em `JobKind.GROWTH_FOLLOWUP` e `JobKind.GROWTH_MIND`.
  - Container (campos novos): `growth_books: GrowthBookRepository`, `growth_followup: GrowthFollowup`, `choose_book: ChooseBook` (o ensaio da Task 15 troca o `finder` dele). `request_book` é da Task 14. Ligação:
    - `role_chat(provider, model) = lambda: chat_model(provider=provider or None, model=model or None)`; `librarian_factory(gs) = LLMLibrarian(factory=role_chat(gs.librarian_provider, gs.librarian_model), provider=gs.librarian_provider or s.llm_provider, model=gs.librarian_model)`; `inventor_factory` igual com `inventor_*`; o `judge_factory` existente passa a usar `role_chat`.
    - Um `ChooseBook` só, compartilhado por ciclo e followup: `finder` = classe de uma linha `GutendexFinder` no container sobre `discover_books(term)["results"]`; `ingested=books.all_ids`.
    - `jobs`: o mesmo `JobRepository` que o lifespan põe em `app.state.jobs` — o container cria um `JobRepository()` próprio (sem estado, só `connect()`), suficiente.
    - `catalogue` para o inventor: `lambda: [f"{m.title} — {'; '.join(m.authors)} — {'; '.join(m.subjects[:5])}" for i in books.all_ids() if (m := books.metadata_for(i))]`.
    - `today=date.today` (data local) no followup e no `GrowBooks`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_run_cycle.py — update _cycle with FakeDiagnose, FakeGrow, FakeLedger, FakeJobs and the two factories;
# replace the 3-stage assertions by:
def test_the_cycle_runs_five_stages_in_order():
    # progress.calls == [("plan", STAGES)] + begin/end for each of the five labels; STAGES[3] == "4/5 diagnose"

def test_budget_exhausted_in_the_judge_skips_the_rest_and_still_enqueues_the_mind():
    # FakeJudgeSample returns {"judged": 2, "budget_exhausted": True} → diagnose and grow never called,
    # result["note"] == "budget exhausted", FakeJobs saw ("growth_mind", None, {"cycle_id": "j9"})

def test_the_budget_is_keyed_by_the_cycle_job():
    # cycle(cycle_id="j9") → FakeDiagnose received a budget with cycle_id "j9" and limit gs.max_llm_calls

def test_a_queued_growth_mind_is_not_enqueued_twice():

def test_an_unavailable_judge_fails_the_cycle_without_enqueuing_the_mind():

# tests/test_growth_handlers.py
def test_the_followup_handler_passes_the_job_params():
def test_the_mind_handler_hides_the_inner_stages():
    # container.resolve_concepts is a Recorder that calls progress.plan([...]) → the job's Progress.stages
    # equals grow_mind.STAGES, not the resolver's
def test_the_cycle_handler_passes_its_job_id():
```

(Os testes existentes de `tests/test_run_cycle.py` que asseguram três etapas mudam para as cinco; o `FakeJudgeSample.__call__` passa a aceitar `budget=None`.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_run_cycle.py tests/test_growth_handlers.py` — Expected: FAIL.
- [ ] **Step 3: Implement** cycle, then handlers, then container.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_run_cycle.py tests/test_growth_handlers.py tests/test_job_handlers.py` and `python -c "import presentation.container"` — Expected: PASS, import ok.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/run_cycle.py src/presentation/api/handlers.py src/presentation/container.py tests/test_run_cycle.py tests/test_growth_handlers.py
git commit -m "feat(growth): five-stage cycle with diagnose and grow; follow-up and mind jobs" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 14: Rotas — pedidos, reabertura, lacunas e ajustes ampliados

**Files:**
- Create: `src/application/growth/request_book.py`
- Modify: `src/presentation/api/routers/growth.py`, `src/presentation/api/schemas/growth.py`, `src/presentation/container.py` (campo `request_book`)
- Test: `tests/test_request_book.py`, `tests/test_api_growth.py` (acrescentar)

**Interfaces:**
- Consumes: `GapStore.create/reopen/get`, `RecordSearch`, `QuestionEncoder`, `Filters`.
- Produces:
  - `@dataclass RequestBook(search: Callable, record: RecordSearch, gaps: GapStore, encoder: QuestionEncoder)`, `__call__(description: str) -> int` (gap id): busca a descrição (`top=None`), grava com `origin="request"` e `params={"top": None}`; `search_id None` ⇒ `RuntimeError("request not recorded")`; `gaps.create(search_id, description, encoder.dense(description), origin="user", state="diagnosed", diagnosis="missing")`.
  - `POST /growth/requests`, corpo `GrowthRequestIn(description: str = Field(min_length=3, max_length=2000), run_now: bool = False)`; descrição sem letra nem dígito ⇒ 422; `RuntimeError` ⇒ 503 `{"detail": "request not recorded"}`; sucesso ⇒ **201** `GrowthRequestOut(gap_id: int, job_id: str | None)` (`job_id` = `enqueue(GROWTH_CYCLE, None, {"manual": True, "request": gap_id})` quando `run_now`).
  - `POST /growth/gaps/{gap_id}/reopen` → 404 se a lacuna não existe; 409 `gap <id> is <state>, only stuck or closed gaps reopen` se `reopen` devolve `False`; senão 200 `GapDetailOut`.
  - `GapOut` ganha `origin: str`, `diagnosis: str | None`, `book_attempts: int`; `GapDetailOut` ganha `evidence: dict` e `attempts: list[GapAttemptOut]` (`id, book_id: int | None, origin, state, reason, outcome, served, total, error, created_at`).
  - `GrowthSettingsOut`/`GrowthSettingsIn` ganham os 9 campos da Task 1 (no `In`, todos opcionais); o `PATCH` existente já valida o conjunto mesclado.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_request_book.py
def test_a_request_becomes_a_user_gap_already_missing():
    # FakeGaps.create got (41, "livros sobre marés", [..], origin="user", state="diagnosed", diagnosis="missing")
def test_a_request_that_could_not_be_recorded_fails():

# tests/test_api_growth.py — FakeContainer gains request_book and gaps.reopen
def test_a_request_is_201_with_its_gap():
def test_run_now_enqueues_a_cycle():               # FakeJobs saw ("growth_cycle", None, {"manual": True, "request": 7})
def test_a_request_without_letters_is_422():       # {"description": "???"}
def test_reopen_an_open_gap_is_409():
def test_reopen_a_missing_gap_is_404():
def test_reopen_a_stuck_gap_returns_it():
def test_patch_rejects_an_unknown_librarian_provider():   # {"librarian_provider": "gpt"} → 422
def test_settings_carry_the_daily_limit():                # GET → "daily_limit": 1
```

(O dict `GAP` do arquivo ganha `origin`, `diagnosis`, `book_attempts`.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_request_book.py tests/test_api_growth.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/request_book.py src/presentation/api/routers/growth.py src/presentation/api/schemas/growth.py src/presentation/container.py tests/test_request_book.py tests/test_api_growth.py
git commit -m "feat(growth): user book requests, gap reopening, wider gap and settings routes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 15: Contrato, documentação e ensaio ponta a ponta na 0.0.98

**Files:**
- Create: `tools/growth_rehearsal.py`, `docs/medicoes/2026-11-28-crescimento-fase-2.txt`
- Modify: `openapi.json`, `tests/test_openapi_contract.py`, `CLAUDE.md`, `docs/COMANDOS.md`, `docs/COMO_USAR.md`

**Interfaces:**
- `tools/growth_rehearsal.py`: recusa (saída 2, sem abrir conexão) `ACERVO_VERSION` que não comece por `0.0.`; pega o `WorkerLock` da versão e recusa (saída 2) se outro processo o tem; `container = build()`; troca, nos objetos já montados, os papéis LLM por roteirizados — `run_growth_cycle.judge_factory`/`librarian_factory`/`inventor_factory` e os do `growth_followup` — e `choose_book.finder` por um `CachedFinder` que só devolve as linhas de `.cache_gutendex/<id>.json` com `<id>-h.html` ao lado (nenhuma rede); troca `annotate_book_inline`, `resolve_concepts`, `relate_book_inline`, `project_mind_inline` **e** `ingest_book.annotate_book` (a etapa 7 do pedido do usuário foi ligada ao anotador real no `build()`) por gravadores que devolvem `{"annotated": 1, "failed": 0}`. O `CachedFinder` devolve as linhas em cache cujo título contém o termo (casefold), ou todas quando nenhuma contém. Papéis roteirizados: juiz `unserved` na primeira passada e `served` para toda passagem de um livro ingerido pelo crescimento; bibliotecário devolve o título do candidato em cache como termo e escolhe o primeiro candidato; inventor devolve uma pergunta fixa. Roda `JobWorker(JobRepository(), JobRegistry(), build_handlers(container)).run_once()` em laço até a fila esvaziar e imprime cada job (kind, estado, resultado). Nenhuma chamada de LLM real, nenhuma rede.

- [ ] **Step 1: Contract test** — acrescente a `tests/test_openapi_contract.py`:

```python
def test_growth_phase_two_contract() -> None:
    schemas, paths = _schemas(), app.openapi()["paths"]
    assert "/growth/requests" in paths and "/growth/gaps/{gap_id}/reopen" in paths
    assert {"origin", "diagnosis", "book_attempts"} <= set(schemas["GapOut"]["properties"])
    assert {"daily_limit", "max_book_attempts", "invent_every", "invent_count",
            "diagnose_questions", "librarian_provider", "inventor_provider"} <= set(
        schemas["GrowthSettingsOut"]["properties"])
```

- [ ] **Step 2: Regenerate** `openapi.json`:

```powershell
python -c "import json; from presentation.api.main import app; open('openapi.json','w',encoding='utf-8',newline='\n').write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n')"
```

- [ ] **Step 3: Run** `python -m pytest -q` — Expected: PASS (suite offline inteira, contrato incluído).
- [ ] **Step 4: Ensaio ponta a ponta.** Sem tocar 8000/8001 nem as versões 1.0.1/1.1.0:

```powershell
$env:ACERVO_VERSION='0.0.98'; $env:API_PORT='8098'; $env:PYTHONPATH='src;tools'
python tools/test_instance.py up
python tools/growth_rehearsal.py --request "Alice e a toca do coelho" --daily-limit 1
```

  Esperado no relatório: `growth_cycle completed` com as cinco etapas; `diagnose` (lacunas da fila herdada julgadas pelo juiz roteirizado); um `ingest` com `params.annotate=true` para o pedido do usuário e um com `annotate=false` para a lacuna `missing` de maior prioridade; dois `growth_followup completed`, a lacuna do pedido `closed`; `growth_mind completed` com o livro de crescimento `projected` e o do usuário saindo de `annotated`; `growth_book` com uma linha `demand` contada hoje e uma `user` não contada; `growth_llm_call` somando as chamadas roteirizadas por papel. Em seguida, um segundo `--daily-limit 1` no mesmo dia: nenhum ingest fora do pedido. Grave comandos, saída e contagens em `docs/medicoes/2026-11-28-crescimento-fase-2.txt`, dizendo explicitamente que **os prompts `l1`, `q1` e `j1` não foram exercitados** (papéis roteirizados) e por quê (sem cota).
- [ ] **Step 5: Docs.** `CLAUDE.md`: a seção "O crescimento (Fase 1: a medida)" vira "O crescimento (Fases 1 e 2)", com: as cinco etapas; diagnóstico (pool largo, buscas não gravadas); bibliotecário `l1` e as regras de candidato; o par `ingest` + `growth_followup` e por que FIFO basta, as esperas limitadas; fechamento, `stuck`, reabertura, prioridade; citações e inventor `q1`; `growth_mind` e as fases; orçamento por ciclo persistido em `growth_llm_call`; `daily_limit` e o que conta; `POST /growth/requests`; as decisões D-a…D-j. Na lista de "Persisted data", as tabelas novas e a contagem total atualizada; em "Jobs", os kinds novos. `docs/COMANDOS.md` e `docs/COMO_USAR.md`: um `curl` por rota nova e os campos novos de `PATCH /growth/settings`.
- [ ] **Step 6: Run** `python -m pytest -q` again — Expected: PASS.
- [ ] **Step 7: Commit**

```powershell
git add openapi.json tests/test_openapi_contract.py tools/growth_rehearsal.py CLAUDE.md docs/COMANDOS.md docs/COMO_USAR.md docs/medicoes/2026-11-28-crescimento-fase-2.txt
git commit -m "docs(growth): Fase 2 — book growth routes, jobs and rehearsal; openapi.json regenerated" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
