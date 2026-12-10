# Análise de lacunas, mente completa e parada por cota — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the spec: quota stops as their own job state, the mind for
every book, two mind-backed retrieval strategies, a daily `gap_analysis` job,
and the painel views that follow all of it.

**Architecture:** Clean architecture as in CLAUDE.md. Pure rules in
`domain/growth/analysis.py`; the use cases `AnalyseGaps` and `SyncClaimVectors`
in `application/growth`; Postgres and Qdrant adapters in `infrastructure`;
wiring in `presentation/container.py`, handlers and routers. Schema additive.

**Tech Stack:** Python 3.12, FastAPI, psycopg 3, qdrant-client 1.19, BGE-M3,
vanilla JS painel.

**Spec:** `docs/superpowers/specs/2026-12-10-analise-de-lacunas-e-mente-completa-design.md`

## Global Constraints

- `domain` stdlib only; `application` imports `domain` + `shared` only.
- Schema additive: `CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`, vocab seeded with `ON CONFLICT DO NOTHING`.
- `QuotaExhausted` only where an `LLMUsageLimitError` is converted; streak stops stay `AnnotatorUnavailable`.
- `concept` and `claim` stay out of `KNOWN_STRATEGIES`.
- Analysis searches recorded with origin `analysis`, never in `TRAFFIC_ORIGINS`; never change `gap.state`.
- Defaults: `analysis_llm_calls` 40 (0–1000), `mind_max_minutes` 240 (0 = no limit, 0–1440).
- Fingerprint expiry 7 days; at most 2 judge calls × 24 passages per question.
- Live tests only on `ACERVO_VERSION=0.0.98`; regenerate `openapi.json`.
- Identifiers in English, prose docs in Portuguese.

## Review Focus

- A `growth_followup` stopped by quota and then clicked Retomar by hand: the cycle's sweep must not run a second one (resume is conditional on state; the sweep skips a non-`quota_exhausted` followup).
- A gap with no questions left (all searches deleted) or a question with no passages from any path: analysis records it, spends nothing, never crashes.
- The claim collection missing (fresh instance) or Qdrant down: `claim` path returns empty with a warning, analysis still completes.
- A book removed by hand while in `book_mind`: cascade deletes the row; `GrowMind` never sees it.
- `mind_max_minutes = 0`: no time box at all.

---

### Task 1: Quota stop

**Files:** `src/shared/exceptions/__init__.py`, `src/infrastructure/llm/base.py`,
the seven `llm_*` adapters, `src/domain/jobs/job.py`, `schema.sql`,
`job_repository.py`, `presentation/api/worker.py`, `routers/jobs.py`,
`application/growth/{run_cycle,close_and_propose,grow_books,launch_ingest,followup}.py`,
`tools/agent/toolbox.py`, `tools/growth_report.py`, `tools/painel/static/jobs.js`.

**Interfaces (produces):**
- `class QuotaExhausted(AnnotatorUnavailable)` with `role: str`.
- `infrastructure.llm.base.unavailable(exc: LLMError, role: str) -> AnnotatorUnavailable` (QuotaExhausted for `LLMUsageLimitError`).
- `JobState.QUOTA_EXHAUSTED = "quota_exhausted"`, in `TERMINAL_STATES`.
- `JobStore.resume` accepts `failed|cancelled|quota_exhausted`; note `resumed after quota`.
- `LaunchIngest.resume_followup(attempt) -> bool`.

- [ ] Tests: worker maps `QuotaExhausted` to `quota_exhausted` with `result=partial`, other exceptions keep `partial`; adapter conversion; resume route accepts it; cycle stopped by quota queues `gap_analysis` then `growth_mind` and raises `QuotaExhausted`; sweep resumes a quota-stopped followup without `add_sweep`.
- [ ] Implement, run `pytest -q`.

### Task 2: The mind for every book

**Files:** `schema.sql` (`book_mind`), `growth_book_repository.py`,
`domain/growth/ports.py`, `application/growth/grow_mind.py`,
`application/ingestion/ingest_book.py`, `infrastructure/provisioning`,
`domain/growth/settings.py` + schema + API schema (`mind_max_minutes`),
`presentation/api/handlers.py`.

**Interfaces:**
- `GrowthBooks.mind_pending() -> list[tuple[int, str]]` over `book_mind`, ordered growth books first, then eligible fragments ascending.
- `GrowthBooks.set_mind_phase(book_id, phase)` writes `book_mind`.
- `GrowthBooks.seed_minds() -> int`, called by `provision()`.
- `IngestBook(..., on_completed: Callable[[int, bool], None] | None)` — `(book_id, annotated_clean)`.
- `GrowMind(..., deadline: Callable[[], bool] = lambda: False)`; stages `1/4 resolve concepts`, `2/4 relate`, `3/4 project mind`, `4/4 annotate`; result gains `time_box`.

- [ ] Tests: order (finish annotated/related before annotating), time box stops between books, `mind_max_minutes` validation.
- [ ] Implement, run tests.

### Task 3: The mind paths

**Files:** `infrastructure/persistence/qdrant/repositories/claim_vector_repository.py`,
`infrastructure/retrieval/mind_strategies.py`, `application/growth/sync_claim_vectors.py`,
settings `claims_collection`, `collections.py`, `tools/test_instance.py`,
`presentation/strategies.py` (`build_mind_strategies`), `tools/evaluate.py`.

**Interfaces:**
- `ConceptStrategy(find_concepts, positions)`, `name = "concept"`.
- `ClaimStrategy(index)`, `name = "claim"`; `index.nearest(dense, limit, book_ids) -> list[(book_id, path, score)]`.
- `SyncClaimVectors(claims: ClaimSource, index: ClaimIndex, embedder)() -> {"added", "removed", "total"}`.

- [ ] Tests with fakes: score formula, filters, sync diff.
- [ ] Implement, run tests.

### Task 4: `gap_analysis`

**Files:** `domain/growth/analysis.py`, `application/growth/analyse_gaps.py`,
`infrastructure/.../gap_analysis_repository.py`, schema (tables, vocab, origin
`analysis`, kind `gap_analysis`, event `gap_analysed`), `domain/growth/diary.py`,
handler, container, `routers/growth.py` + schemas, `run_cycle.py`, `openapi.json`.

**Interfaces:**
- `analysis_stage(attempts) -> str` (`baseline|after_ingest|after_mind`).
- `fingerprint(config_version, questions, books) -> str`.
- `path_rank(top, verdicts) -> int | None | "unknown"`.
- `to_judge(paths, verdicts, per_call=24, calls=2) -> list[list[key]]`.
- `summarise(rows) -> dict`; `causes(question, paths) -> list[str]`.
- `AnalyseGaps(...)(judge, budget) -> dict`.

- [ ] Domain tests first, then use case with fakes, then wiring.

### Task 5: Painel

Routes `#/lacunas`, `#/lacunas/:id`, book tab `processo`, catalogue column
`Mente`, job state `quota_exhausted`. File `tools/painel/static/gaps.js`.

- [ ] Check in the browser against 0.0.98.

### Task 6: Rehearsal, live run, docs

`tools/growth_rehearsal.py --analyse`, run on 0.0.98, `docs/medicoes/2026-12-10-analise-lacunas.txt`, CLAUDE.md, `docs/COMANDOS.md`.
