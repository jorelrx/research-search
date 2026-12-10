# Crescimento autônomo — Fase 1: a medida (registro, aviso, juiz, lacunas) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** O acervo passa a registrar toda busca, receber o aviso do cliente,
julgar uma amostra diária com LLM e agrupar as buscas ruins em lacunas —
a medida sobre a qual as fases 2–4 (livro, ajuste, propostas/versões) agem.

**Architecture:** Domínio novo `domain/growth` (dataclasses, vocabulário,
funções puras, `ports.py`), casos de uso em `application/growth`, repositórios
Postgres e o juiz LLM em `infrastructure`, rotas e o relógio diário em
`presentation/api`. Um job `growth_cycle` com três etapas (importar a fila
herdada, julgar a amostra, agrupar lacunas) roda no `JobWorker` existente,
enfileirado por um `GrowthClock` que só existe no processo dono do worker lock.

**Tech Stack:** Python 3, FastAPI, psycopg (pool de `connect()`), BGE-M3
(`encode_query`), `chat_model()` (codex / lm-studio / claude), pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-crescimento-autonomo-design.md`
(seções 6.1 relógio, 6.2, 6.3, 6.4 agrupamento, 6.10 só o papel `judge`,
6.12 só os campos usados aqui). Fases seguintes, cada uma com plano próprio:
2 crescimento por livro (6.5–6.7, `growth_mind`); 3 ajuste da busca (6.8);
4 propostas, diário, herança e troca de versões (6.9, 6.11, 6.13).

## Global Constraints

- D1: `GET /search` nunca chama LLM; o juiz roda só dentro do job.
- `domain/growth` importa só stdlib; `application/growth` só `domain` + `shared`
  (`tests/test_dependency_rule.py`).
- Toda tabela nova é aditiva em `schema.sql`; `schema_version` continua `'5.0'`;
  toda coluna de vocabulário referencia a sua tabela de vocabulário por FK,
  semeada por `INSERT ... ON CONFLICT DO NOTHING`.
- Registro de busca nunca atrasa nem derruba `/search`: falha vira log, `search_id: null`.
- Juiz: `LLMAuthError`/`LLMUsageLimitError` ⇒ `AnnotatorUnavailable` (para o
  job, progresso gravado); outra falha conta e segue; 3 falhas seguidas ⇒
  `AnnotatorUnavailable`. Sem retry.
- Prompt do juiz versionado `PROMPT_VERSION = "j1"`, exemplos inventados,
  nunca copiados do gabarito nem do acervo.
- `growth_settings.enabled` vem `false`: nenhum ciclo agenda sozinho até alguém ligar.
- Valores padrão: `daily_at="03:00"`, `judge_sample=20`, `gap_merge_score=0.80`,
  `max_llm_calls=80`, `judge_provider=""`, `judge_model=""` (vazio herda
  `RESEARCH_LLM_PROVIDER`/`RESEARCH_LLM_MODEL`).
- Aviso do cliente vence o juiz para a mesma busca.
- Testes live que escrevem usam a fixture `isolated_instance` (`ACERVO_VERSION=0.0.98`).
- Identificadores, docstrings e comentários em inglês; prosa de docs em português.

## Review Focus

1. **Postgres fora durante `/search`** — a busca responde normal, `search_id: null`, sem 500.
   Teste: Task 4 `test_search_still_answers_when_the_log_fails`.
2. **A mesma pergunta repetida 50 vezes no dia** — o juiz gasta uma chamada,
   não 50 (uma por `question_norm`). Teste: Task 3 `test_to_judge_takes_one_search_per_question`.
3. **Busca com zero passagens** — vira `unserved` sem chamar LLM (não gasta cota).
   Teste: Task 7 `test_an_empty_search_is_unserved_without_calling_the_judge`.
4. **Resposta do juiz com `path` que não foi enviado ou veredito fora do vocabulário** —
   descartado; veredito de busca inválido conta como falha. Teste: Task 6
   `test_unknown_paths_and_verdicts_are_dropped`, `test_a_bad_search_verdict_is_an_error`.
5. **Restart do processo depois das 03:00** — o relógio não enfileira um segundo
   ciclo no mesmo dia. Teste: Task 10 `test_a_day_already_claimed_is_not_enqueued_again`.

---

## File Structure

```
src/domain/growth/__init__.py
src/domain/growth/records.py        vocabulário + Hit, SearchRecord, Feedback, PassageToJudge, Judgement
src/domain/growth/gaps.py           normalise_question, cosine, nearest_gap, merged_centroid, search_is_bad, GapCentroid
src/domain/growth/backlog.py        unanswered_questions, bad_answer_queries, dedupe
src/domain/growth/settings.py       GrowthSettings + validate
src/domain/growth/ports.py          SearchLog, PassageReader, RelevanceJudge, GapStore, GrowthSettingsStore, QuestionEncoder
src/application/growth/__init__.py
src/application/growth/record_search.py
src/application/growth/judge_sample.py
src/application/growth/group_gaps.py
src/application/growth/import_backlog.py
src/application/growth/run_cycle.py
src/infrastructure/growth/__init__.py
src/infrastructure/growth/llm_relevance_judge.py
src/infrastructure/persistence/postgres/repositories/search_log_repository.py
src/infrastructure/persistence/postgres/repositories/gap_repository.py
src/infrastructure/persistence/postgres/repositories/growth_settings_repository.py
src/infrastructure/persistence/postgres/schema.sql          (+ tabelas, vocabulário, job_kind)
src/infrastructure/llm/factory.py                           (+ provider/model override)
src/domain/jobs/job.py                                      (+ JobKind.GROWTH_CYCLE)
src/presentation/api/routers/search.py                      (+ registro, search_id, feedback)
src/presentation/api/routers/growth.py                      settings, run, gaps
src/presentation/api/schemas/growth.py
src/presentation/api/growth_clock.py
src/presentation/api/handlers.py                            (+ growth_cycle)
src/presentation/api/main.py                                (+ router, clock no lifespan)
src/presentation/container.py                               (+ campos de growth)
```

---

### Task 1: Domínio — vocabulário, registros e funções puras

**Files:**
- Create: `src/domain/growth/__init__.py`, `records.py`, `gaps.py`, `backlog.py`, `settings.py`, `ports.py`
- Modify: `src/domain/jobs/job.py` (add `GROWTH_CYCLE = "growth_cycle"`)
- Test: `tests/test_growth_domain.py`

**Interfaces:**
- Produces (`records.py`):
  - `FEEDBACK_VERDICTS = ("useless", "partial", "useful")`
  - `SEARCH_VERDICTS = ("served", "partial", "unserved")`
  - `PASSAGE_VERDICTS = ("relevant", "partial", "irrelevant")`
  - `SEARCH_ORIGINS = ("api", "backlog")`
  - `GAP_STATES = ("open", "diagnosed", "closed", "stuck")`
  - `LLM_ROLES = ("judge",)`
  - `@dataclass(frozen=True) Hit(rank: int, book_id: int, path: str, score: float, book_title: str = "")`
  - `@dataclass SearchRecord(question: str, params: dict, hits: list[Hit], took_ms: int, status: int, origin: str = "api", id: int | None = None, question_norm: str = "", ts: datetime | None = None)`
  - `@dataclass(frozen=True) Feedback(search_id: int, verdict: str, reason: str = "", paths: tuple[str, ...] = ())`
  - `@dataclass(frozen=True) PassageToJudge(path: str, book_title: str, text: str)`
  - `@dataclass(frozen=True) Judgement(search_id: int, verdict: str, passages: dict[str, str], prompt_version: str, provider: str, model: str)`
- Produces (`gaps.py`):
  - `normalise_question(text: str) -> str` — NFKC, casefold, espaços colapsados, strip.
  - `cosine(a: list[float], b: list[float]) -> float` — 0.0 se alguma norma é zero.
  - `@dataclass(frozen=True) GapCentroid(id: int, centroid: list[float], size: int)`
  - `nearest_gap(vector: list[float], gaps: list[GapCentroid], min_score: float) -> int | None` — maior cosseno ≥ `min_score`; empate: menor id.
  - `merged_centroid(centroid: list[float], size: int, vector: list[float]) -> list[float]` — média corrida.
  - `search_is_bad(feedback: str | None, judgement: str | None) -> bool` — com aviso: `feedback in ("useless","partial")`; sem aviso: `judgement in ("unserved","partial")`.
- Produces (`backlog.py`):
  - `unanswered_questions(lines: Iterable[str]) -> list[str]` — strip, ignora vazias.
  - `bad_answer_queries(lines: Iterable[str]) -> list[str]` — JSON por linha, campo `query` str não vazio; linha malformada ignorada.
  - `dedupe(questions: Iterable[str]) -> list[str]` — por `normalise_question`, mantém a primeira, preserva ordem.
- Produces (`settings.py`):
  - `@dataclass GrowthSettings(enabled: bool = False, daily_at: str = "03:00", judge_sample: int = 20, gap_merge_score: float = 0.80, max_llm_calls: int = 80, judge_provider: str = "", judge_model: str = "")`
  - `GrowthSettings.validate(self, providers: tuple[str, ...]) -> list[str]` — erros legíveis: `daily_at` não `HH:MM` 00–23/00–59; `judge_sample` fora de 0..500; `gap_merge_score` fora de (0, 1]; `max_llm_calls < 0`; `judge_provider` não vazio e fora de `providers`.
- Produces (`ports.py`, `Protocol`s):
  - `SearchLog`: `record(r: SearchRecord) -> int`; `get(search_id: int) -> SearchRecord | None`; `add_feedback(f: Feedback) -> None`; `add_judgement(j: Judgement) -> None`; `to_judge(limit: int, prompt_version: str, since: datetime) -> list[SearchRecord]`; `bad_unassigned() -> list[SearchRecord]`; `has_question(question_norm: str, origin: str) -> bool`
  - `PassageReader`: `text_of(book_id: int, path: str) -> str | None`
  - `RelevanceJudge`: atributos `prompt_version`, `provider`, `model`; `judge(question: str, passages: list[PassageToJudge]) -> tuple[str, dict[str, str]]`
  - `GapStore`: `open_centroids() -> list[GapCentroid]`; `create(search_id: int, label: str, centroid: list[float]) -> int`; `attach(gap_id: int, search_id: int, centroid: list[float], size: int) -> None`
  - `GrowthSettingsStore`: `get() -> GrowthSettings`; `update(**fields) -> GrowthSettings`; `claim_day(day: date) -> bool`; `set_day_job(day: date, job_id: str) -> None`
  - `QuestionEncoder`: `dense(text: str) -> list[float]`

- [ ] **Step 1: Write the failing tests**

```python
def test_normalise_question_ignores_case_width_and_spacing():
    assert normalise_question("  O que é a   ÉTICA? ") == normalise_question("o que é a ética?")

def test_cosine_of_a_zero_vector_is_zero():
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0

def test_nearest_gap_needs_the_floor_and_breaks_ties_by_id():
    gaps = [GapCentroid(7, [1.0, 0.0], 3), GapCentroid(2, [1.0, 0.0], 1), GapCentroid(9, [0.0, 1.0], 1)]
    assert nearest_gap([1.0, 0.0], gaps, 0.8) == 2
    assert nearest_gap([0.6, 0.8], gaps, 0.9) is None

def test_merged_centroid_is_the_running_mean():
    assert merged_centroid([1.0, 0.0], 1, [0.0, 1.0]) == [0.5, 0.5]

@pytest.mark.parametrize("feedback,judgement,bad", [
    ("useful", "unserved", False), ("useless", "served", True), ("partial", None, True),
    (None, "unserved", True), (None, "partial", True), (None, "served", False), (None, None, False)])
def test_the_client_wins_over_the_judge(feedback, judgement, bad):
    assert search_is_bad(feedback, judgement) is bad

def test_backlog_sources_are_read_and_deduplicated():
    lines = ['{"query": "Q1", "tema": "t"}', "not json", '{"tema": "no query"}', '{"query": "q1 "}']
    assert dedupe(unanswered_questions(["Q1", "", " Q2 "]) + bad_answer_queries(lines)) == ["Q1", "Q2"]

def test_settings_validation_names_each_bad_field():
    errors = GrowthSettings(daily_at="25:00", judge_sample=-1, gap_merge_score=0.0,
                            judge_provider="gpt").validate(("codex", "lm-studio", "claude"))
    assert len(errors) == 4
    assert GrowthSettings().validate(("codex",)) == []

def test_growth_cycle_is_a_job_kind():
    assert JobKind.GROWTH_CYCLE == "growth_cycle"
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_domain.py` — Expected: FAIL (`ModuleNotFoundError: domain.growth`).
- [ ] **Step 3: Implement the modules above.** Stdlib only (`unicodedata`, `math`, `json`, `re`, `dataclasses`, `datetime`, `typing.Protocol`).
- [ ] **Step 4: Run** `python -m pytest -q tests/test_growth_domain.py tests/test_dependency_rule.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(growth): domain vocabulary, records and gap arithmetic`

---

### Task 2: Schema

**Files:**
- Modify: `src/infrastructure/persistence/postgres/schema.sql` (append, before `schema_version`)
- Test: `tests/test_growth_schema.py`

**Interfaces:**
- Produces tabelas (nomes e colunas usados pelas Tasks 3, 8, 10):
  - vocabulário: `feedback_verdict(verdict)`, `search_verdict(verdict)`, `passage_verdict(verdict)`, `search_origin(origin)`, `gap_state(state)`, semeadas com os valores de `domain/growth/records.py`; `job_kind` ganha `'growth_cycle'`.
  - `search_log(id BIGSERIAL PK, ts TIMESTAMPTZ DEFAULT now(), question TEXT, question_norm TEXT, params JSONB DEFAULT '{}', took_ms INTEGER, status INTEGER, origin TEXT FK search_origin)`; índices `(question_norm)`, `(ts)`.
  - `search_hit(search_id FK search_log ON DELETE CASCADE, rank INTEGER, book_id INTEGER, path TEXT, score REAL, book_title TEXT DEFAULT '', PK (search_id, rank))` — sem FK para `fragment` nem `book` (reingest e remoção não apagam o histórico).
  - `search_feedback(id BIGSERIAL PK, search_id FK CASCADE, ts, verdict FK feedback_verdict, reason TEXT DEFAULT '')`, `search_feedback_path(feedback_id FK CASCADE, path TEXT, PK(feedback_id, path))`.
  - `search_judgement(id BIGSERIAL PK, search_id FK CASCADE, ts, prompt_version TEXT, provider TEXT, model TEXT, verdict FK search_verdict, UNIQUE (search_id, prompt_version))`, `search_judgement_passage(judgement_id FK CASCADE, path TEXT, verdict FK passage_verdict, PK(judgement_id, path))`.
  - `gap(id BIGSERIAL PK, state FK gap_state DEFAULT 'open', label TEXT, centroid REAL[] NOT NULL, size INTEGER, created_at, updated_at)`, `gap_question(gap_id FK gap CASCADE, search_id FK search_log CASCADE UNIQUE, PK(gap_id, search_id))`.
  - `growth_settings(id INTEGER PK CHECK (id = 1), enabled BOOLEAN DEFAULT false, daily_at TEXT DEFAULT '03:00', judge_sample INTEGER DEFAULT 20, gap_merge_score REAL DEFAULT 0.80, max_llm_calls INTEGER DEFAULT 80, judge_provider TEXT DEFAULT '', judge_model TEXT DEFAULT '')` + `INSERT ... VALUES (1) ON CONFLICT DO NOTHING`.
  - `growth_run(day DATE PK, job_id TEXT, created_at TIMESTAMPTZ DEFAULT now())`.

- [ ] **Step 1: Write the failing test** — offline, lendo o texto do schema:

```python
def test_growth_vocabularies_are_seeded_with_the_domain_values():
    sql = Path("src/infrastructure/persistence/postgres/schema.sql").read_text(encoding="utf-8")
    for table, values in [("feedback_verdict", FEEDBACK_VERDICTS), ("search_verdict", SEARCH_VERDICTS),
                          ("passage_verdict", PASSAGE_VERDICTS), ("search_origin", SEARCH_ORIGINS),
                          ("gap_state", GAP_STATES)]:
        insert = re.search(rf"INSERT INTO {table} .*?;", sql, re.S).group(0)
        assert all(f"'{v}'" in insert for v in values)
    assert "'growth_cycle'" in sql
    assert "INSERT INTO schema_version (version) VALUES ('5.0')" in sql
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_schema.py` — Expected: FAIL (no match).
- [ ] **Step 3: Append the tables** in the order above (vocabulary first).
- [ ] **Step 4: Run** the test, then apply to the test instance: `$env:ACERVO_VERSION='0.0.98'; python tools/test_instance.py up` — Expected: PASS, and `up` exits 0.
- [ ] **Step 5: Commit** `feat(growth): schema for search log, feedback, judgements, gaps and settings`

---

### Task 3: `SearchLogRepository`

**Files:**
- Create: `src/infrastructure/persistence/postgres/repositories/search_log_repository.py`
- Test: `tests/test_search_log_repository_live.py` (`pytestmark = pytest.mark.live`, every test takes `isolated_instance`)

**Interfaces:**
- Consumes: Task 1 records, `SearchLog` port; Task 2 tables.
- Produces: `class SearchLogRepository` implementing `SearchLog` exactly. Semantics:
  - `record` computes `question_norm` with `normalise_question` when empty; writes `search_log` + `search_hit` in one connection; returns id.
  - `get` returns hits ordered by rank.
  - `add_feedback` writes feedback + paths.
  - `add_judgement` is `ON CONFLICT (search_id, prompt_version) DO NOTHING` (a search is never judged twice in one prompt version).
  - `to_judge(limit, prompt_version, since)`: status 200, no feedback, no judgement in `prompt_version`, `question_norm` not judged in `prompt_version` through any other search, **one per `question_norm`** (the latest), `origin='backlog'` of any age first (oldest first), then `origin='api'` with `ts >= since` (newest first); `LIMIT limit`.
  - `bad_unassigned()`: searches not in `gap_question` whose latest feedback / judgement make `search_is_bad` true — read both verdicts in SQL, decide in Python with `search_is_bad`; ordered by `ts` ascending (oldest first).
  - `has_question(question_norm, origin)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_record_round_trips_with_its_hits(isolated_instance): ...
    # record(SearchRecord("O que é ética?", {"top": 8}, [Hit(1, 2680, "2.1.p3", 0.03, "Meditations")], 120, 200))
    # get(id).hits[0].path == "2.1.p3"; get(id).question_norm == "o que é ética?"

def test_to_judge_takes_one_search_per_question(isolated_instance):
    # three records "Por que procrastino?" (api) + one "outra" → to_judge(10, "j1", since) has 2 records

def test_to_judge_puts_the_backlog_first_and_skips_judged_and_answered(isolated_instance):
    # backlog record older than `since` comes first; a record with feedback and one judged in j1 are absent;
    # the one judged in j0 is present

def test_a_search_is_judged_once_per_prompt_version(isolated_instance):
    # add_judgement twice with j1 → one row

def test_bad_unassigned_lets_the_client_win(isolated_instance):
    # judged unserved + feedback useful → absent; judged served + feedback useless → present
```

Each test starts by deleting its own rows (`DELETE FROM search_log WHERE question LIKE 'test-growth %'`) and uses questions prefixed `test-growth `.
- [ ] **Step 2: Run** `$env:ACERVO_VERSION='0.0.98'; python -m pytest -q -m live tests/test_search_log_repository_live.py` — Expected: FAIL (import error).
- [ ] **Step 3: Implement** with `connect()` from `infrastructure.persistence.postgres.connection`.
- [ ] **Step 4: Run** the same command — Expected: PASS.
- [ ] **Step 5: Commit** `feat(growth): search log repository`

---

### Task 4: `/search` registra; `POST /search/{id}/feedback`

**Files:**
- Create: `src/application/growth/record_search.py`
- Modify: `src/presentation/api/routers/search.py`, `src/presentation/api/schemas/search.py` (`SearchOut.search_id: int | None = None`; new `FeedbackIn`), `src/presentation/container.py` (fields `search_log: SearchLogRepository`, `record_search: RecordSearch`)
- Test: `tests/test_record_search.py`, `tests/test_api_search_feedback.py`

**Interfaces:**
- Consumes: `SearchLog` port, `Passage` (`domain/retrieval/passage.py`).
- Produces: `@dataclass RecordSearch(log: SearchLog)`, `__call__(question: str, params: dict, passages: list[Passage], took_ms: int, status: int, origin: str = "api") -> int | None` — hits from `passages` in order (rank from 1, `score`, `fragment.book_id`, `fragment.path`, `book_title`); any exception ⇒ `logger.warning(...)` and `None`.
- Route: `/search` calls `container.record_search(q, params, passages, took_ms, status)` on both the 200 and the 503 path, only when `app.state` has a container (same `getattr` guard as `log_unanswered`); `params = {"strategy": names, "book": book, "author": author, "language": language, "role": role, "voice": voice, "top": top, "rerank": rerank}`.
- Route: `POST /search/{search_id}/feedback`, body `FeedbackIn(verdict: Literal["useless","partial","useful"], reason: str = "", paths: list[str] = [])` → 404 `search not found` if `search_log.get` is `None`; else `add_feedback`, 200 `{"search_id": id, "verdict": verdict}`.

- [ ] **Step 1: Write the failing tests**

```python
def test_record_search_ranks_hits_in_order(): ...      # FakeLog captures the SearchRecord; ranks [1, 2]
def test_record_search_swallows_a_failing_log():       # FakeLog.record raises → returns None
def test_search_returns_its_search_id(client, monkeypatch):            # fake container.record_search returns 41 → body["search_id"] == 41
def test_search_still_answers_when_the_log_fails(client, monkeypatch): # record_search returns None → 200, search_id None
def test_a_failed_search_is_recorded_with_503(client, monkeypatch):    # all strategies warn → record called with status 503
def test_feedback_on_an_unknown_search_is_404(client, monkeypatch):
def test_feedback_rejects_an_unknown_verdict(client, monkeypatch):     # verdict "meh" → 422
def test_feedback_is_stored_with_its_paths(client, monkeypatch):       # FakeLog.add_feedback got Feedback(41, "partial", "x", ("2.1.p3",))
```

Use `FakeSearch` and the `_install` helper pattern from `tests/test_api_search.py`; set `app.state.container` to a `SimpleNamespace(record_search=..., search_log=..., log_unanswered=lambda q: None)` and remove it in teardown.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_record_search.py tests/test_api_search_feedback.py tests/test_api_search.py` — Expected: new tests FAIL, old ones PASS.
- [ ] **Step 3: Implement** use case, route changes, container wiring.
- [ ] **Step 4: Run** the same command — Expected: all PASS.
- [ ] **Step 5: Commit** `feat(growth): every search is logged and clients can say it did not serve`

---

### Task 5: `chat_model` com provider/model por chamada

**Files:**
- Modify: `src/infrastructure/llm/factory.py`
- Test: `tests/test_llm_factory.py` (create if absent; else add)

**Interfaces:**
- Produces: `chat_model(config: Settings | None = None, *, provider: str | None = None, model: str | None = None) -> ChatModel` — `provider` vazio/`None` usa `s.llm_provider`; `model` vazio/`None` usa `s.llm_model` quando o provider é o das settings, senão `LLM_DEFAULT_MODELS[provider]`. Provider desconhecido ⇒ `LLMError` (mensagem atual).

- [ ] **Step 1: Write the failing tests**

```python
def test_an_override_picks_the_adapter_and_its_default_model():
    chat = chat_model(provider="lm-studio")
    assert chat.provider == "lm-studio" and chat.model == "qwen3.8-9b-distill"

def test_an_explicit_model_wins():
    assert chat_model(provider="claude", model="claude-sonnet-5-5").model == "claude-sonnet-5-5"

def test_no_override_keeps_the_settings(monkeypatch):
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "lm-studio")  # plus settings cache reset used elsewhere in tests
    assert chat_model().provider == "lm-studio"

def test_an_unknown_override_is_an_llm_error():
    with pytest.raises(LLMError): chat_model(provider="gpt")
```

Construction must not touch the network (check the adapters' constructors; `CodexChat` reads the auth file lazily — if it does not, use `lm-studio`/`claude` in these tests only).
- [ ] **Step 2: Run** `python -m pytest -q tests/test_llm_factory.py` — Expected: FAIL (`unexpected keyword argument`).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** it plus `tests/test_annotation_jobs.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(llm): chat_model takes a provider and model per call`

---

### Task 6: `LLMRelevanceJudge` (prompt `j1`)

**Files:**
- Create: `src/infrastructure/growth/__init__.py`, `src/infrastructure/growth/llm_relevance_judge.py`
- Test: `tests/test_llm_relevance_judge.py`

**Interfaces:**
- Consumes: `ChatModel`, `Message`, `LLMAuthError`, `LLMUsageLimitError`, `LLMError` (`infrastructure/llm/base.py`); `PassageToJudge`, `SEARCH_VERDICTS`, `PASSAGE_VERDICTS`.
- Produces: `class LLMRelevanceJudge` implementing `RelevanceJudge`, same constructor shape as `LLMConceptJudge`: `(chat: ChatModel | None = None, *, factory: Callable[[], ChatModel] | None = None, provider: str = "", model: str = "")`; `prompt_version = "j1"`. `judge(question, passages) -> (verdict, {path: verdict})`.
  - Schema: `{"verdict": enum SEARCH_VERDICTS, "passages": [{"path": str, "verdict": enum PASSAGE_VERDICTS}]}`.
  - User message: the question, then one block per passage `=== path=<path> book=<book_title>\n<text>`.
  - System prompt states the criterion of spec 6.3 verbatim in substance: a passage is `relevant` when it helps answer **what was asked**; for a claim check ("X afirma que …") only a passage that supports or refutes the claim is `relevant`, same-topic passages that decide nothing are `partial`; the search is `served` when at least one passage is `relevant`, `partial` when the best is `partial`, else `unserved`. Examples invented.
  - Factory failure (`LLMError`) and `LLMAuthError`/`LLMUsageLimitError` ⇒ `AnnotatorUnavailable`.
  - Malformed JSON or `verdict` outside `SEARCH_VERDICTS` ⇒ `ValueError`; passage entries with a path not sent or a verdict outside `PASSAGE_VERDICTS` are dropped.

- [ ] **Step 1: Write the failing tests** with a `FakeChat(provider="fake", model="m", reply=...)` returning `Completion(text=reply, model="m", provider="fake")`:

```python
def test_a_verdict_and_its_passages_come_back(): ...
def test_unknown_paths_and_verdicts_are_dropped():
    # reply passages: [{"path": "a", "verdict": "relevant"}, {"path": "zz", "verdict": "relevant"}, {"path": "b", "verdict": "great"}]
    # → ("served", {"a": "relevant"})
def test_a_bad_search_verdict_is_an_error():           # verdict "fine" → ValueError
def test_quota_and_login_failures_stop_as_unavailable(): # FakeChat raises LLMUsageLimitError → AnnotatorUnavailable
def test_the_prompt_carries_question_and_every_passage(): # FakeChat records messages; each path and text present
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_llm_relevance_judge.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(growth): relevance judge over the selectable chat model (j1)`

---

### Task 7: `JudgeSample`

**Files:**
- Create: `src/application/growth/judge_sample.py`
- Test: `tests/test_judge_sample.py`

**Interfaces:**
- Consumes: `SearchLog`, `PassageReader`, `RelevanceJudge`, `Judgement`, `ProgressReporter` (`shared/contracts/progress.py`), `AnnotatorUnavailable`, `JobCancelled` (`shared/exceptions.py`).
- Produces: `@dataclass JudgeSample(log: SearchLog, passages: PassageReader, progress: ProgressReporter = NullProgress())`, `__call__(judge: RelevanceJudge, limit: int, since: datetime) -> dict` with keys `judged`, `failed`, `served`, `partial`, `unserved`.
  - Never opens a stage (the cycle owns it): `set_total(len(records))`, `advance()` per record, `detail(question[:60])`.
  - Record without hits ⇒ `Judgement(verdict="unserved", passages={}, prompt_version=judge.prompt_version, provider="rule", model="")`, no judge call.
  - Passage whose `text_of` is `None` (book removed or re-chunked) is left out; if none is left, same as no hits.
  - `AnnotatorUnavailable`/`JobCancelled` propagate; any other exception from `judge` counts `failed`; 3 in a row ⇒ `raise AnnotatorUnavailable("3 searches in a row failed to judge (last: search <id>)")`; a success resets the streak.

- [ ] **Step 1: Write the failing tests** with fakes for the three ports:

```python
def test_each_record_is_judged_and_stored(): ...                 # 2 records → 2 add_judgement, counts by verdict
def test_an_empty_search_is_unserved_without_calling_the_judge():
def test_a_vanished_passage_is_left_out_of_the_prompt():
def test_three_failures_in_a_row_stop_as_unavailable():
def test_a_success_resets_the_failure_streak():                  # fail, fail, ok, fail, fail → completes, failed == 4
def test_quota_failure_propagates():
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_judge_sample.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(growth): judge a daily sample of searches`

---

### Task 8: Lacunas — `GapRepository`, `GroupGaps`

**Files:**
- Create: `src/infrastructure/persistence/postgres/repositories/gap_repository.py`, `src/application/growth/group_gaps.py`
- Test: `tests/test_group_gaps.py`, `tests/test_gap_repository_live.py`

**Interfaces:**
- Consumes: `GapStore`, `SearchLog.bad_unassigned`, `QuestionEncoder`, `nearest_gap`, `merged_centroid`.
- Produces:
  - `class GapRepository` implementing `GapStore`, plus reads for the API: `list(state: str | None, limit: int) -> list[dict]` (`id, state, label, size, created_at, updated_at`, newest `updated_at` first) and `get(gap_id: int) -> dict | None` (the same plus `questions: [{search_id, question, origin, ts, feedback, judgement}]`). `open_centroids` returns states `open` and `diagnosed`.
  - `@dataclass GroupGaps(log: SearchLog, gaps: GapStore, encoder: QuestionEncoder, progress: ProgressReporter = NullProgress())`, `__call__(min_score: float) -> dict` with `assigned`, `created`. Records processed oldest first; centroids kept in memory across the loop, so two similar bad searches in one run land in one gap. New gap: `label = record.question`.
  - Container: `QuestionEncoder` adapter is a one-line class in `presentation/container.py` wrapping `embedding_model.encode_query(text)[0]` (no new infrastructure module).

- [ ] **Step 1: Write the failing tests**

```python
def test_similar_bad_searches_share_a_gap():          # FakeEncoder maps both questions to [1,0] → created 1, assigned 1
def test_a_distant_search_opens_its_own_gap():        # [1,0] then [0,1] with min 0.8 → created 2
def test_an_existing_gap_absorbs_and_moves_its_centroid():  # attach called with merged centroid and size+1
# live, isolated_instance:
def test_gap_round_trip_lists_questions_with_their_verdicts(isolated_instance):
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_group_gaps.py` and the live file with `ACERVO_VERSION=0.0.98 -m live` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** both — Expected: PASS.
- [ ] **Step 5: Commit** `feat(growth): group bad searches into gaps`

---

### Task 9: `ImportBacklog`

**Files:**
- Create: `src/application/growth/import_backlog.py`
- Test: `tests/test_import_backlog.py`

**Interfaces:**
- Consumes: `dedupe`, `unanswered_questions`, `bad_answer_queries`, `normalise_question`, `SearchLog.has_question`, `RecordSearch`; a `search` callable with the `SearchAcervo` signature `(question, filters, top=None) -> (passages, candidates, warnings)`; `Filters()` from `domain/retrieval/filters.py`.
- Produces: `@dataclass ImportBacklog(search: Callable, record: RecordSearch, log: SearchLog, progress: ProgressReporter = NullProgress())`, `__call__(unanswered_lines: list[str], bad_answer_lines: list[str]) -> dict` with `imported`, `skipped`. For each deduplicated question: skip if `log.has_question(norm, "backlog")`; else run `search`, time it, `record(question, {"top": None}, passages, took_ms, status, origin="backlog")` with `status = 503` when every strategy warned and nothing came back (same rule as the router), else 200. Idempotent by construction.

- [ ] **Step 1: Write the failing tests**

```python
def test_each_new_question_is_searched_and_recorded_as_backlog():
def test_a_second_import_skips_everything():          # FakeLog.has_question True → imported 0, search never called
def test_a_broken_acervo_records_503():
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_import_backlog.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(growth): import the old unanswered questions as backlog searches`

---

### Task 10: Configurações, ciclo, relógio e rotas

**Files:**
- Create: `src/infrastructure/persistence/postgres/repositories/growth_settings_repository.py`, `src/application/growth/run_cycle.py`, `src/presentation/api/growth_clock.py`, `src/presentation/api/routers/growth.py`, `src/presentation/api/schemas/growth.py`
- Modify: `src/presentation/api/handlers.py`, `src/presentation/api/main.py`, `src/presentation/container.py`
- Test: `tests/test_run_cycle.py`, `tests/test_growth_clock.py`, `tests/test_api_growth.py`, `tests/test_growth_settings_repository_live.py`

**Interfaces:**
- Consumes: everything above; `JobRepository.enqueue(kind, book_id, params) -> str`; `settings().gaps_file` and `settings().data_dir / "respostas_ruins.jsonl"`.
- Produces:
  - `class GrowthSettingsRepository` implementing `GrowthSettingsStore`; `update` only accepts `GrowthSettings` field names; `claim_day` is `INSERT INTO growth_run (day) ... ON CONFLICT DO NOTHING RETURNING day`.
  - `run_cycle.py`: `STAGES = ("1/3 import backlog", "2/3 judge sample", "3/3 group gaps")`; `@dataclass RunGrowthCycle(import_backlog: ImportBacklog, judge_sample: JudgeSample, group_gaps: GroupGaps, settings: GrowthSettingsStore, judge_factory: Callable[[GrowthSettings], RelevanceJudge], read_backlog: Callable[[], tuple[list[str], list[str]]], now: Callable[[], datetime], progress: ProgressReporter = NullProgress())`, `__call__() -> dict` → `{"backlog": {...}, "judge": {...}, "gaps": {...}}`. It calls `progress.plan(STAGES)`, opens/closes each stage, reads settings once at start, `limit = min(judge_sample, max_llm_calls)`, `since = now() - timedelta(hours=24)`. The use cases inside get the cycle's `progress` (rebind with `dataclasses.replace` in `__call__`).
  - Handler `growth_cycle(job, progress)` in `handlers.py` → `_with_progress(container.run_growth_cycle, progress)()`; registered under `JobKind.GROWTH_CYCLE`.
  - Container: `growth_settings`, `gaps`, `run_growth_cycle`; `judge_factory = lambda gs: LLMRelevanceJudge(factory=lambda: chat_model(provider=gs.judge_provider or None, model=gs.judge_model or None), provider=gs.judge_provider or s.llm_provider, model=gs.judge_model)`; `PassageReader` adapter = one-line class over `FragmentRepository().one(book_id, path)` returning `fragment.text`; `read_backlog` reads the two files if they exist (missing file ⇒ `[]`), UTF-8.
  - `class GrowthClock(store: GrowthSettingsStore, jobs, now: Callable[[], datetime] = datetime.now, interval: float = 60.0)`: `tick() -> str | None` (disabled ⇒ None; `now().strftime("%H:%M") < daily_at` ⇒ None; `claim_day(today)` False ⇒ None; else `job_id = jobs.enqueue("growth_cycle", None, {"day": today.isoformat()})`, `set_day_job`, return id); `start()` daemon thread calling `tick` every `interval`, logging and swallowing exceptions; `stop()`.
  - `main.py` lifespan: after `_start_worker`, if `app.state.worker is not None`, build and start `GrowthClock(container.growth_settings, app.state.jobs)`; stop it on shutdown before the worker.
  - Routes (`routers/growth.py`, included in `main.py`): `GET /growth/settings` → `GrowthSettingsOut`; `PATCH /growth/settings` (partial body, merged with current, `validate(PROVIDERS)` errors ⇒ 422 with the list); `POST /growth/run` → 202 `JobAccepted` (enqueue `growth_cycle`, params `{"manual": true}`, no `growth_run` row); `GET /growth/gaps?state=&limit=50` (state must be in `GAP_STATES` ⇒ else 422); `GET /growth/gaps/{id}` (404 when absent).

- [ ] **Step 1: Write the failing tests**

```python
# test_run_cycle.py — fakes for the three use cases and the settings store
def test_the_cycle_runs_three_stages_in_order():          # RecordingProgress sees plan(STAGES) and begin_stage for each
def test_the_judge_limit_is_capped_by_the_llm_budget():   # judge_sample 20, max_llm_calls 5 → JudgeSample called with limit 5
def test_the_judge_is_built_from_the_current_settings():  # judge_factory receives the GrowthSettings read at start

# test_growth_clock.py — FakeStore(enabled, daily_at, claimed=set()), FakeJobs
def test_a_disabled_clock_enqueues_nothing():
def test_nothing_before_the_hour():                       # now 02:59, daily_at 03:00 → None
def test_the_first_tick_after_the_hour_enqueues_and_claims_the_day():
def test_a_day_already_claimed_is_not_enqueued_again():   # second tick same day → None, one enqueue in total

# test_api_growth.py — fake container on app.state
def test_patch_rejects_an_unknown_provider():             # {"judge_provider": "gpt"} → 422
def test_patch_merges_with_the_current_settings():        # {"judge_sample": 40} keeps daily_at
def test_run_enqueues_a_manual_cycle():                   # 202, FakeJobs saw ("growth_cycle", None, {"manual": True})
def test_an_unknown_gap_state_is_422():
def test_a_missing_gap_is_404():

# live, isolated_instance
def test_settings_default_and_update_round_trip(isolated_instance):
def test_claim_day_is_true_once(isolated_instance):
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_run_cycle.py tests/test_growth_clock.py tests/test_api_growth.py` — Expected: FAIL.
- [ ] **Step 3: Implement** in the order: repository, `RunGrowthCycle`, handler + container, clock, routes, lifespan.
- [ ] **Step 4: Run** the three files, the live file under `0.0.98`, and `python -m pytest -q` (whole offline suite) — Expected: PASS.
- [ ] **Step 5: Commit** `feat(growth): daily growth cycle, its clock, settings and gap routes`

---

### Task 11: Contrato, documentação e verificação ponta a ponta

**Files:**
- Modify: `openapi.json`, `tests/test_openapi_contract.py` (if it enumerates routes/fields), `CLAUDE.md` (nova seção "O crescimento (Fase 1: a medida)" depois de "As relações (Fase 3)"; tabela de Persisted data com as 13 tabelas novas e a contagem total atualizada), `docs/COMANDOS.md`, `docs/COMO_USAR.md`

- [ ] **Step 1: Regenerate** `openapi.json`:

```powershell
python -c "import json; from presentation.api.main import app; open('openapi.json','w',encoding='utf-8',newline='\n').write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n')"
```

- [ ] **Step 2: Run** `python -m pytest -q` — Expected: PASS (contract test included).
- [ ] **Step 3: Write the docs.** CLAUDE.md section covers: o que é gravado por busca, a rota de aviso e quem vence, o juiz `j1` e o critério, a fila herdada, o agrupamento (BGE-M3, `gap_merge_score` 0,80 a calibrar), as três etapas do `growth_cycle`, o relógio só no dono do lock e `enabled=false` por padrão, as rotas. COMANDOS/COMO_USAR: um `curl` por rota nova.
- [ ] **Step 4: End-to-end on the test instance.** With `ACERVO_VERSION=0.0.98` and `API_PORT=8098`, start `acervo-api` (worker lock is per version, so it does not touch 1.1.0), then:
  1. `GET /search?q=teste` → body has `search_id`.
  2. `POST /search/<id>/feedback` `{"verdict":"useless"}` → 200.
  3. `PATCH /growth/settings` `{"judge_sample": 2, "judge_provider": "lm-studio"}` if LM Studio is up, else leave the provider (costs 2 calls) — Expected 200.
  4. `POST /growth/run` → 202; `GET /jobs/<id>` ends `completed` with `result.backlog.imported > 0`, `result.judge.judged <= 2`, `result.gaps.created >= 1`.
  5. `GET /growth/gaps` lists the gap from step 2.
  Stop the process. Record the run in `docs/medicoes/2026-11-28-crescimento-fase-1.txt` (commands, job result, gap count).
- [ ] **Step 5: Commit** `docs(growth): Fase 1 — routes, cycle and measurement; openapi.json regenerated`
