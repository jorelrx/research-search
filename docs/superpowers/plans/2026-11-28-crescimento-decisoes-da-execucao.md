# Crescimento autônomo — decisões tomadas durante a execução (Fases 2 a 4)

Decisões que o controlador tomou no lugar do usuário, cada uma com o custo se estiver errada.
Copiadas dos ledgers de execução (pasta `.superpowers/`, ignorada e apagada ao fim).

## Fase 2 — crescimento por livro

### Regras de pré-voo (sobre o texto do plano)

- P1 (F1, Tasks 1/2/4/14): Task 1 also adds the 9 new fields to `GrowthSettingsOut`/`GrowthSettingsIn` in src/presentation/api/schemas/growth.py, so tests/test_api_growth.py stays green from Task 1 on. Task 14 then only adds what is left (requests, reopen, wider gap schemas). Live settings tests belong to Task 2 (columns exist there).
- P2 (F2, Task 13): Task 13 also updates tests/test_job_handlers.py (exact handler key set + FakeContainer fields growth_followup / growth_books / whatever new container fields the handlers read).
- P3 (F3, Tasks 5/10): `attach_jobs(attempt_id, ingest_job_id="", followup_job_id="")`: an empty string means "leave the column unchanged" (SQL `COALESCE(NULLIF(%s,''), col)`). Task 5 adds a live test that attaching only the followup id keeps the ingest id.
- P4 (F4+F5, Tasks 8/10/11): one shared helper in application/growth (e.g. `search_and_judge.py`) owns the rule "every configured strategy warned and no passages came back = broken search" (same rule as the /search 503 contract). Diagnose: a broken search leaves the gap `open`, counts it in `failed`, spends no judge call. CheckGap: a broken rerun returns `deferred` (attempt stays unchecked, rechecked next cycle) and is not recorded as a 200. InventQuestions uses the same helper. The search -> record -> judge -> add_judgement sequence lives once in that helper (origin is an argument). Introduce the helper in Task 8 (first user) and reuse it in 10 and 11. Each gets a test for the broken-search case.
- P5 (F6): no test may assert nothing. Drop `assert not hasattr(diagnose, "record")`; replace with a behavioural assertion (diagnose writes no search_log row: the fake log's records stay empty). Every test the plan lists as a bare name must assert the behaviour its name states.
- P6 (F7, Task 10): an ingest that ends `skipped` -> `finish_attempt(state completed)`, no `record_book`, no `add_book_attempt`, and `check_gap` runs (the book is in the acervo anyway and may close the gap). Test `test_a_skipped_ingest_is_not_counted_as_growth` asserts all four.
- P7 (F8): commit trailer is `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` (the session's attribution line), whatever model writes the commit.
- P8 (F9, Tasks 10/13): when GrowthFollowup launches a chained ingest+followup, it also enqueues a `growth_mind` job after them if no `growth_mind` job is queued. Test in Task 10.
- P9 (F10, Task 10): in CheckGap's loop name the original search `original`; the rerun's params carry `"of": original.id`.

### Decisões nas tarefas e nas revisões finais

- Ruling: P1 settings API fields move to Task 1 — keeps suite green per task — cost if wrong: none.
- Ruling: P2 Task 13 owns test_job_handlers update — cost: none.
- Ruling: P3 attach_jobs empty = unchanged — protects daily limit — cost: cannot clear a job id (never needed).
- Ruling: P4 one SearchAndJudge helper owns broken-search rule; diagnose leaves gap open, CheckGap defers — outage never yields missing/stuck — cost: a real empty acervo with all strategies warning stays undiagnosed until healthy.
- Ruling: P5 no assertion-free tests — cost: none.
- Ruling: P6 skipped ingest: no attempt counted, check still runs — cost: gap may close by a book growth did not bring.
- Ruling: P7 trailer Opus 5.5 per session attribution — cost: trailer names writer model wrongly for sonnet commits.
- Ruling: P8 followup chain enqueues growth_mind if none queued — cost: extra job row.
- Ruling: P9 rename variable — cost: none.
- Ruling: P8 literal ("enqueue growth_mind only if none queued") kept — a queued cycle growth_mind sits ahead of the chained ingest, so that book's mind waits one day — cost: one day delay for a chained book's annotation.
- Ruling: Gutendex/finder outage never writes permanent state — shortlist reports failed terms; author search failure counts failed (no skip_author); empty shortlist with any failed term spends no no_candidate attempt; finder failures don't feed librarian streak — cost: a term that always errors (bad query) keeps an author/gap retried forever instead of being skipped.
- Ruling: rehearsal --seed ingests book 1656 from .cache_gutendex and a host guard refuses gutendex/LLM hosts — beyond brief, kept — cost: none.
- Ruling: only book-caused ingest failures (coverage, parse/no fragments) are permanent and chain; others -> attempt state `error`, transient — cost: a book that fails for an unrecognised book-specific reason is retried each cycle.
- Ruling: attempt records `preexisting`; skipped ingest with preexisting=false = this growth ingest after restart — cost: extra column.
- Ruling: followup returns early when attempt not pending — cost: none.
- Ruling: inventor non-quota failure recorded, cycle goes on, last_invented set anyway — cost: a broken inventor waits invent_every cycles before retry.
- Ruling: invented questions never attach to stuck gaps — cost: an invented question near a stuck gap opens a new gap instead.
- Ruling: diagnose stops at GROW_RESERVE=15 remaining calls so stage 5 runs — cost: fewer gaps diagnosed per cycle.
- Ruling: residual load-bearing — carried into Fase 3 as Task 0 (pre-task): liveness = ingest queued/running OR followup job queued/running; step-0 sweep re-enqueues a followup for pending attempts whose followup is terminal; record_book/add_book_attempt before finish_attempt; a book with 3 `error` attempts is promoted to failed; a gap whose check was deferred 3 cycles running stops being skipped — cost: one extra task before Fase 3.
- Ruling (parked): half-ingested book (transient failure after stage 3) counts as ingested in all_ids — predates wave; left for whole-branch review.

## Fase 3 — ajuste da busca

### Regras de pré-voo (sobre o texto do plano)

- Q1 (F1, Task 1): extend the golden-output proof: add goldens for `evaluate.main` (stub capture/settings so it runs offline; include the config/corpus lines and the by-book sections), the `capture` progress print, `generate_gold` non-dry-run write path (`wrote <path>`, into a tmp dir), and every other `verify_gold` output path. Record goldens from the CURRENT code before moving anything.
- Q2 (F2, Task 2): facades re-export explicitly what callers use; if a name with a leading underscore is imported anywhere (grep src/ tools/ tests/), re-export it explicitly; otherwise note in the report that nothing imports them.
- Q3 (F3, Tasks 6/12): `tune_attempts` is incremented only for gaps in `tune_targets()` at the time of that tune run (misranked, or missing with book_attempts >= 1 and still open) — never for gaps merely covered by the measurement set. Test: a missing gap with 0 book attempts covered by a tune run keeps tune_attempts == 0.
- Q4 (F4, Task 10): `metrics` (or the T10 caller) must not divide by zero when there are no gold questions; empty gold set ⇒ gold metrics reported as None/absent and the degradation condition counts as "not worse". Test.
- Q5 (F5, Tasks 10/12): early returns (no questions, no candidates) return `accepted: False` and `measured: False`; TuneGaps only bumps tune_attempts / settles to stuck when the run actually measured (`measured: True`). A run with nothing to measure changes no gap. Test.
- Q6 (F6): every task that changes a route or a response/request schema regenerates openapi.json in that same task (PYTHONPATH=src, CLAUDE.md command) so the full suite stays green after every task. Task 13 then only verifies.
- Q7 (F7, Task 12): do not edit FakeGaps in tests/test_growth_followup.py (it fakes settle); only test_check_gap.py and test_grow_books.py fakes gain tune_attempts.
- Q8 (F8, Task 10): CaptureFailed raised during the best-candidate family replays (after judge calls) is caught the same way: run not accepted, `measured: False`, no tune attempt counted, judge verdicts already stored stay stored. Test.
- Q9 (F9, Task 13): `tools/evaluate.py --config <version>` passes the stored params through the existing `ReplayDefaults` mechanism (main builds a ReplayDefaults from the stored params and hands it to build), keeping `build`'s signature and the T1 goldens unchanged.
- Q10 (F10): the two named stubs get a concrete scenario and assertion: `test_a_client_mark_is_never_downgraded_by_the_evidence` — a passage the client marked as used stays relevant for that question even if a later judge verdict says irrelevant; `test_judge_passages_records_the_given_passages_and_judges_them` — calling judge_passages with N passages produces one judge call, stores one judgement with those N (book_id, path) verdicts, spends one budget call.
- Q11 (F11): one local `strategy_factory` in container.py used by both sites.
- Q12 (F12): commit trailer is `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` (session attribution), whatever model writes the commit.
- Q13 (F13): the enqueued `resolve_concepts` job spends LLM outside the cycle budget, like growth_mind (spec 6.11: mind jobs have no own cap). Accepted; at most one per cycle; document it.

### Decisões nas tarefas e nas revisões finais

- Ruling: Q1 extend goldens to main/capture/write/all verify paths — cost: more test fixtures.
- Ruling: Q2 explicit re-exports where used — cost: none.
- Ruling: Q3 tune_attempts only for tune_targets — cost: none.
- Ruling: Q4 no-gold set => gold metrics None, degradation not-worse — cost: tune can accept on a version with no gold coverage (only gap/useful questions judge it).
- Ruling: Q5 unmeasured run changes no gap — cost: a gap with nothing measurable waits.
- Ruling: Q6 regenerate openapi per task — cost: none.
- Ruling: Q7 skip no-op fake edit — cost: none.
- Ruling: Q8 CaptureFailed in family replay = unmeasured, verdicts kept — cost: judge calls spent for nothing on that run.
- Ruling: Q9 --config through ReplayDefaults — cost: none.
- Ruling: Q10 concrete scenarios for two stubs — cost: none.
- Ruling: Q11 one strategy_factory — cost: none.
- Ruling: Q12 trailer Opus 5.5 — cost: as Fase 2.
- Ruling: Q13 resolve_concepts outside cycle budget, max one per cycle — cost: unbudgeted LLM use on concept-route gaps.
- Ruling: accept wider orphan sweep, growth_attempt.counted mark, deferred_out without settle — cost: none.
- Ruling: book -> failed only after ingest-failure `error` attempts on 3 distinct days (not cancel/not-finished/sweep) — cost: a book-caused failure misclassified as transient costs 3 days of retries.
- Ruling: _demand never launches a gap at max_book_attempts — cost: such a gap waits for a real check or tune.
- Ruling: quota/budget deferrals don't count toward deferred_out — cost: a gap can stay deferred through a long quota outage.
- Ruling: accept _search_for + RequestBook edits beyond brief and once-per-question resolve in diagnose — cost: none.
- Ruling: search_config read uses connect(timeout=1.0); readers with a stale cached value don't block on an in-flight refresh — cost: up to one TTL of stale config after an activation in another process (same process invalidates).
- Ruling: no-factory fallback keeps sparse_floor=None (Task 7 semantics) over brief's 0.0 — unreachable in production — cost: none.
- Ruling: concept_route evidence written only after resolve job queued — cost: a gap reached while the enqueue fails is rechecked next cycle.
- Ruling: accept CheckGap(attempt_id=None) and TuneGaps containing unexpected tune errors — cost: none.
- Ruling: gap.rechecked_config column; no stuck decision without a non-deferred recheck under the active config version — cost: one extra column and recheck LLM calls before stuck.
- Ruling: pairwise gold top-1 guard (lost1 <= gained1) + gold MRR within 0.01 added to acceptance — cost: fewer configs accepted.
- Ruling: judge union of active's and best's unjudged top-8 — cost: longer judge prompts.
- Ruling: settle never makes a missing gap stuck; stage 6 decides with a tune after the last book — cost: one extra day before stuck.
- Ruling: config read error keeps last good value (5 s back-off); settings only if never read — cost: a stale config may serve until Postgres recovers.
- Ruling: tune activates only if active unchanged; one tune attempt per gap per (version, day); grid weights capped at 10; unknown weight keys rejected; stage 6 runs with judging disabled when budget exhausted; degradation/gold guard before judging; gold before finish_attempt; --config applies rerank_candidates; measurement/diagnose use completed books — cost: small.
- Ruling (parked): wins with an unjudged active top-8 can still count when the judge cap stops early — narrower than before, within "same cap" — cost: an occasional inflated win.
- Ruling (parked): version None disables per-version tune-attempt dedupe and the activation race check — only when the store was never readable — cost: rare double count.
- Ruling (parked): a missing gap at max with tuned_after_book never rechecked if every cycle exhausts the budget before stage 6 — bounded, unreported — cost: gap stays open silently.
- Ruling (accepted): CheckGap.settle removed; TuneGaps alone decides stuck — cost: none.

## Fase 4 — propostas, diário, herança, versões

### Regras de pré-voo (sobre o texto do plano)

- V1 (F1, T11): the job_kind test asserts `"'inherit_books'" in sql` (same form as the tune_search test); no regex on the first INSERT.
- V2 (F2, T1): update tests/test_growth_book_domain.py:26 to the 4-tuple and tests/test_llm_budget.py's unknown-role case to `"nobody"`; run both in T1.
- V3 (F3, T1/T7): `GrowthDiary.write` takes the translator callable plus its input (or callers wrap translate+write in one try/except with the same log); a translator that raises on a partial result never fails the caller. Test.
- V4 (F4, T6/T7): CloseAndPropose catches AnnotatorUnavailable around `draft` only, returns the partial result with `"unavailable": "<msg>"`; the cycle writes the stage-7 diary and enqueues growth_mind, THEN re-raises AnnotatorUnavailable (job ends failed with progress kept). Test.
- V5 (F5, T6): CloseAndPropose rebinds its nested ProposeImprovements' progress (`replace(self.propose, progress=self.progress)`); drafts report with detail/advance only.
- V6 (F6, T9): GrowthRuns.get also answers `inherit_books` jobs (events + books via growth_book.inherited_from); `GET /growth/gaps/{id}` includes that gap's events (so ''-keyed gap_reopened events are reachable). Tests.
- V7 (F7, T7): the scripted writer swap in tools/growth_rehearsal.py and its GROWTH_IMPROVEMENTS_DIR default (a tmp/scratch dir, never docs/melhorias) land in T7, not T13; T13 keeps the new flags and report.
- V8 (F8, T13): `--inherit` runs without the default seed (or the expectation counts the seed) — make expected numbers match what the rehearsal really does; specify the finder's `[]` behaviour for `--unanswerable`.
- V9 (F9): every listed test asserts the behaviour its name states; no body-less stubs.
- V10 (F10, T13): edit the CLAUDE.md heading as it is now ("O crescimento (Fases 1 a 3)" → "(Fases 1 a 4)").
- V11 (F11, T12): live tests and tools that read the code's version will target the empty 1.2.0 after the switch — do not rewrite them; document in CLAUDE.md that the live suite and tools/evaluate*.py need 1.2.0 provisioned and inherited (`acervo infra start` + `POST /admin/inherit {"from":"1.1.0"}`) or `$env:ACERVO_VERSION='1.1.0'` for read-only measurement. Confirm by grep that no default path writes to 1.0.1/1.1.0.
- V12 (F12, T7): update every "/6" label, test and docstring to "/7".
- V13 (F13, T3/T7): GrowBooks' step-0 recheck reports the ids it closed (`closed`), and stage_events("grow") emits gap_closed for them. Test.
- V14 (F14, T1): mind_events emits an event only when a book's phase changed in that run.
- V15 (F15, T6): stage-7 reruns call set_rechecked with the active version when the recheck decides (closed/open), and skip gaps already rechecked under the active version this cycle (e.g. by TuneGaps).
- V16 (F16, T9): a job with result None is reported as such (no crash); list "diary keyed by the job table, not growth_run" as a plan deviation in the docs.
- V17 (F17, T4/T5): the mirror filename includes the acervo version: `<YYYY-MM-DD>-v<version>-<id>-<slug>.md`, so 1.1.0 and 1.2.0 never overwrite each other. Test.
- V18 (F18, T4): accept another `_resolve` copy (pattern of the three existing adapters).
- V20 (Fase 3 fix wave landed AFTER this plan was written — commits 7263a06..07393a4): `CheckGap.settle` no longer exists and the grow stage result has no `stuck` key; only `TuneGaps` (stage 6) makes a gap stuck (missing gaps need `tuned_after_book`: a tune after the last book; misranked after MAX_TUNE_ATTEMPTS). Gap columns added: last_book_at, last_tune_at, tune_counted_config, tune_counted_day; GapSummary gained tuned_after_book. Acceptance gained a pairwise gold guard (`gold_rejection`); TuneSearch judges the union of active+best unjudged passages and decides the gold before judging; ActiveSearchConfig keeps the last good value on read errors; SearchConfigRepository.add(..., expected_active) may store an accepted row inactive (ACTIVE_CHANGED); stage 6 always runs (judging disabled when budget exhausted); BookRepository.completed_ids feeds measurement/diagnose; grow result has `incomplete_books`. Where the plan text assumes the old shapes (settle, grow `stuck`), adapt to the code as it is: gap_stuck diary events come from the tune stage result (`stuck` ids of TuneGaps) and stage 7 (U1 b: improvements for stuck gaps).
- V19: commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

### Decisões nas tarefas e nas revisões finais

- Ruling: V1 substring job_kind test — cost: none.
- Ruling: V2 update role tests — cost: none.
- Ruling: V3 diary translation inside the guard — cost: none.
- Ruling: V4 draft quota failure: partial result, diary + growth_mind, then re-raise — cost: job ends failed but nothing lost.
- Ruling: V5 rebind nested progress — cost: none.
- Ruling: V6 runs/{id} answers inherit_books jobs; gap detail shows its events — cost: two extra read paths.
- Ruling: V7 scripted writer + scratch mirror dir in T7 — cost: none.
- Ruling: V8 rehearsal numbers match reality — cost: none.
- Ruling: V9 no stub tests — cost: none.
- Ruling: V10 heading as it is now — cost: none.
- Ruling: V11 live tests/tools left pointing at 1.2.0; documented — cost: live suite red until 1.2.0 provisioned+inherited.
- Ruling: V12 all /6 to /7 — cost: none.
- Ruling: V13 gap_closed for step-0 closes — cost: none.
- Ruling: V14 mind events only on change — cost: none.
- Ruling: V15 stage-7 rerun records rechecked_config, skips already-rechecked — cost: none.
- Ruling: V16 None result handled; deviation documented — cost: none.
- Ruling: V17 mirror filename includes version — cost: filenames longer than spec's.
- Ruling: V18 another _resolve copy — cost: duplication (4 copies).
- Ruling: accept extra `active` field on CloseAndPropose — cost: none.
- Ruling: growth_mind writes diary of moved phases before re-raising (V4 spirit) — cost: none.
- Ruling: inherited_from = source version; runs view for inherit jobs looks up by job.params["from"] — cost: two inherit jobs from the same version show the same books.
- Ruling: inherit always enqueues a fresh growth_mind when it queued growth books (overrides plan P-m dedupe) — cost: possibly an extra growth_mind job.
- Ruling: tools.agent default --api left at 8000, documented — cost: running the agent from dev without --api curates production 1.1.0.
- Ruling: .env untouched (U6); every 1.2.0 launch line explicit with API_PORT=8001; user told to set API_PORT=8001 in .env — cost: user action required.
- Ruling: rehearsal mirror default dados/melhorias/<versão> (gitignored); production default unchanged docs/melhorias; scripted judge finds nothing for the unanswerable question — cost: none.
- Ruling: inherit relaunch queues growth_mind while inherited growth books are queued or not projected — cost: an extra mind job.
- Ruling: quota in a stage-7 rerun follows V4 (collect, diary, mind, then raise) — cost: none.
- Ruling: `partial` pattern for every stage that writes before raising; run_stage/followup write diary from it — cost: none.
- Ruling: conftest skips all live tests under protected versions 1.0/1.0.1/1.1.0 (no read-only allowlist by default); docs say only read-only tools measure 1.1.0 — cost: no pytest against production at all.
- Ruling: draft_failures column, failing rows sink, malformed streak ends drafting quietly; only quota raises — cost: a broken writer is noticed only via counts.
- Ruling (parked): M6 failed cycle job's result not stored by the worker; M7 restarted cycle rewrites diary events — cost: diary duplicates after restarts; failed-job result missing from /growth/runs.
