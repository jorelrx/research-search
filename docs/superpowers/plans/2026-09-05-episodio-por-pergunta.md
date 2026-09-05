# Episódio por pergunta — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An episode becomes one question carried to the end — answered, or given up on after ten ingestion cycles — instead of ending whenever the model decides it is done.

**Architecture:** Every rule is enforced in `Toolbox`, in Python, never asked for in the prompt. The episode's question is assigned by `run_episode` from the oldest open question (or, on an empty curriculum, by the first `record` the model makes). `Toolbox` counts cycles in memory and refuses `end_episode` until the question is answered or exhausted. Two smaller guards ride along: `ingest` refuses a book the acervo already has, and `discover` annotates candidates whose HTML is already on disk.

**Tech Stack:** Python 3.11+, stdlib only inside `tools/agent/` (plus `requests` in `acervo.py`, already there). Tests with pytest.

**Spec:** `docs/superpowers/specs/2026-09-05-episodio-por-pergunta-design.md`

## Global Constraints

- **Nothing in `src/` changes.** The 2026-09-01 spec declares that as a non-objective of the agent, and this plan honours it.
- **`tools/agent/` imports nothing from `src/`.** Values shared with the API (job states, the unanswered-log format) are kept in step by hand, with a comment saying so.
- **No `state.db` schema change.** No migration, no new column, no new table.
- **English identifiers, docstrings and comments.** Portuguese only in `docs/` prose.
- **Every guard is a returned dict, never a raised exception.** `Toolbox.call` has a "never re-raises" contract; a guard that raises breaks it.
- **Every test names the damage it prevents**, in a docstring — the convention `tests/test_agent_toolbox.py` already follows.
- **Run tests with the project venv:** `.venv/Scripts/python.exe -m pytest ...`. The bare `python` on this machine is a different interpreter and cannot import the project.
- **Ten cycles** is the give-up threshold: `MAX_CYCLES = 10`.

---

## File Structure

- `tools/agent/toolbox.py` — every guard. Gains: the episode-question fields, the cycle counter, the completed-ingestion counter, `assign_question`, `_log_unanswered`, and changes to `_record`, `_end_episode`, `_ingest`, `_discover`, `_job_status`, `_blocking_job`.
- `tools/agent/state.py` — one new read, `already_in_acervo`.
- `tools/agent/episode.py` — `run_episode` assigns the question; `build_digest` names it; `SYSTEM_PROMPT` describes the new rules.
- `tools/agent/__main__.py` — `--max-calls` default 40 → 200.
- `tests/test_agent_toolbox.py` — guards.
- `tests/test_agent_state.py` — `already_in_acervo`.
- `tests/test_agent_episode.py` — assignment and digest.
- `docs/superpowers/specs/2026-09-01-agente-autonomo-acervo-design.md` — the tool table.

---

### Task 1: `already_in_acervo` — one read that covers both kinds of ownership

**Files:**
- Modify: `tools/agent/state.py` (add a method next to `agent_ingested`, around line 229)
- Test: `tests/test_agent_state.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `State.already_in_acervo(book_id: int) -> bool` — True when the acervo currently holds the book, whether the agent brought it in (`ingested_at` set, `removed_at` null) or it was already there (`preexisting = 1`). Task 5 consumes it.

**Why both:** `mark_ingested` sets `ingested_at` and leaves `preexisting = 0`; `mark_preexisting` sets `preexisting = 1` and leaves `ingested_at` NULL. Neither flag alone answers "is this book in the acervo right now". `agent_ingested` deliberately answers a narrower question (provenance, for `delete_book`/`reindex`) and must not be reused here.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_agent_state.py`:

```python
def test_a_book_the_agent_ingested_is_in_the_acervo(tmp_path):
    """Prevents: the agent queueing a second ingest job for a book it brought
    in itself an hour ago."""
    state = State(tmp_path / "state.db")
    state.mark_ingested(2680)

    assert state.already_in_acervo(2680) is True


def test_a_book_the_acervo_already_had_is_in_the_acervo(tmp_path):
    """Prevents: the same waste for a book a human ingested — `preexisting`
    books never get `ingested_at`, so a check on that column alone misses
    them."""
    state = State(tmp_path / "state.db")
    state.mark_preexisting(1656)

    assert state.already_in_acervo(1656) is True


def test_a_book_the_agent_removed_is_not_in_the_acervo(tmp_path):
    """A book removed for bad coverage must be ingestable again — otherwise a
    bad parse would lock the acervo out of that book forever."""
    state = State(tmp_path / "state.db")
    state.mark_ingested(2680)
    state.mark_removed(2680)

    assert state.already_in_acervo(2680) is False


def test_a_merely_discovered_book_is_not_in_the_acervo(tmp_path):
    """`discover` writes a row per candidate. A row is not an ingestion."""
    state = State(tmp_path / "state.db")
    state.allow(11, "alice")
    state.note_book(11, "Alice", "alice")

    assert state.already_in_acervo(11) is False
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_state.py -k already_in_acervo -v`
Expected: 4 FAIL with `AttributeError: 'State' object has no attribute 'already_in_acervo'`

- [ ] **Step 3: Write the implementation**

In `tools/agent/state.py`, immediately after `agent_ingested`:

```python
    def already_in_acervo(self, book_id: int) -> bool:
        """True when the acervo holds this book right now, however it got there.

        Deliberately wider than `agent_ingested`, which answers a question
        about *provenance* (may the agent reindex or remove this?). Here the
        question is about *presence*, and the two flags that carry it are
        disjoint: `mark_ingested` sets `ingested_at` and leaves `preexisting`
        at 0, `mark_preexisting` sets `preexisting` and never sets
        `ingested_at`. Checking either column alone misses half the books.
        """
        return self.db.execute(
            "SELECT 1 FROM book WHERE id = ? AND ("
            "  preexisting = 1"
            "  OR (ingested_at IS NOT NULL AND removed_at IS NULL))",
            (book_id,)).fetchone() is not None
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_state.py -v`
Expected: PASS, all of them.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/state.py tests/test_agent_state.py
git commit -m "feat: State.already_in_acervo answers presence, not provenance"
```

---

### Task 2: The episode's question, and the `end_episode` gate

**Files:**
- Modify: `tools/agent/toolbox.py` (`Toolbox.__init__`, `_end_episode`)
- Test: `tests/test_agent_toolbox.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `MAX_CYCLES = 10` — a module-level constant in `tools/agent/toolbox.py`, not an attribute on the class. Task 4's tests import it: `from agent.toolbox import MAX_CYCLES, TOOLS, Toolbox`.
  - `Toolbox.question_text: str` — the episode's question, `""` when none assigned.
  - `Toolbox.question_answered: bool`
  - `Toolbox.cycles: int`
  - `Toolbox.assign_question(text: str) -> None` — assigns if nothing is assigned yet; a second call with the question already set is a no-op.
  - Tasks 3, 4 and 6 consume all of these.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_agent_toolbox.py`, in a new section before `# -- schema hygiene`:

```python
# -- the episode's question ----------------------------------------------


def test_end_episode_is_refused_while_the_episode_question_is_open(state):
    """Prevents: the failure this whole change exists for — the model ingesting
    a book and closing the episode without ever checking whether that book
    answered the question it was brought in for."""
    toolbox = box(FakeAcervo(), state)
    toolbox.assign_question("What is amor fati?")

    result = toolbox.call("end_episode", {"note": "done for now"})

    assert "error" in result
    assert "What is amor fati?" in result["error"]
    assert toolbox.finished is False


def test_end_episode_is_free_when_no_question_was_assigned(state):
    """An episode against an empty curriculum, or one where the model never
    recorded anything, must still be able to end — otherwise a broken LM
    Studio turns every episode into a run to the call ceiling."""
    toolbox = box(FakeAcervo(), state)

    result = toolbox.call("end_episode", {"note": "nothing to do"})

    assert "error" not in result
    assert toolbox.finished is True


def test_assigning_a_second_question_does_not_replace_the_first(state):
    """The assignment is the episode's contract. A later `record` of some other
    question must not quietly move the goalposts."""
    toolbox = box(FakeAcervo(), state)
    toolbox.assign_question("What is amor fati?")
    toolbox.assign_question("O que e ataraxia?")

    assert toolbox.question_text == "What is amor fati?"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -k "episode_question or assigning_a_second" -v`
Expected: FAIL with `AttributeError: 'Toolbox' object has no attribute 'assign_question'`

- [ ] **Step 3: Write the implementation**

In `tools/agent/toolbox.py`, add the constant next to `_TERMINAL_JOB_STATES`:

```python
#: Ingestion cycles the agent spends on one question before writing it off.
#: A cycle is one round of "ingest something, then ask again"; the first
#: verdict, the one that finds the gap, is not a cycle.
MAX_CYCLES = 10
```

In `Toolbox.__init__`, after `self.unavailable_streak = 0`:

```python
        # The episode's question, and how far it has got. In memory on
        # purpose: a crash mid-episode restarts the count rather than
        # resuming a tally the next episode has no way to interpret — it
        # would not know which books had already been tried.
        self.question_text = ""
        self.question_answered = False
        self.cycles = 0
```

Add the method just above `# -- handlers`:

```python
    def assign_question(self, text: str) -> None:
        """Name the one question this episode has to resolve.

        First caller wins. `run_episode` assigns the oldest open question
        before the model sees anything; on an empty curriculum there is
        nothing to assign, and the first question the model records takes
        the slot instead. Either way the episode ends up with exactly one.
        """
        if not self.question_text:
            self.question_text = text
```

Replace `_end_episode`:

```python
    def _end_episode(self, args: dict) -> dict:
        if self.question_text and not self.question_answered \
                and self.cycles < MAX_CYCLES:
            return {"error": f"you cannot end this episode yet. Its question "
                             f"is {self.question_text!r} and it is still "
                             f"unanswered after {self.cycles} of {MAX_CYCLES} "
                             f"ingestion cycles. Discover and ingest a book "
                             f"that could answer it, wait for the job, search "
                             f"again, and record the new verdict."}
        self.finished = True
        self.closing_note = str(args.get("note", ""))
        return {"ok": True}
```

- [ ] **Step 4: Run the whole toolbox suite**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -v`
Expected: PASS. `test_end_episode_sets_the_closing_note_and_finishes` still passes — it never assigns a question, so the gate does not apply.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/toolbox.py tests/test_agent_toolbox.py
git commit -m "feat: an episode cannot end with its question unanswered"
```

---

### Task 3: The cycle counter, and a re-verdict that requires an ingestion

**Files:**
- Modify: `tools/agent/toolbox.py` (`__init__`, `_ingest`, `_job_status`, `_blocking_job`, `_record`)
- Test: `tests/test_agent_toolbox.py`

**Interfaces:**
- Consumes: `Toolbox.question_text`, `Toolbox.cycles`, `MAX_CYCLES` (Task 2).
- Produces:
  - `Toolbox.ingestions_since_verdict: int` — completed ingest jobs observed since the last verdict on the episode's question.
  - `Toolbox.cycles` incremented by `_record`. Task 4 consumes it.

**How "completed" is observed:** `_ingest` records the job id it enqueued in `self._ingest_jobs`. Both places that poll — `_job_status` (the model asking) and `_blocking_job` (the toolbox asking on its own, from Task's-predecessor guard) — call `self._count_completion(job_id, state)`, which bumps the counter only for a job in `_ingest_jobs`, only for state `completed`, and only once per job. `failed` and `cancelled` never count: a job that died brought no text, and letting it count would make the agent give up on a question because of a network blip.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_agent_toolbox.py`, in the section Task 2 opened:

```python
def _ingest_and_finish(toolbox, state, book_id=2680, job="job-1"):
    """Enqueue an ingest job and let the model see it complete."""
    state.allow(book_id, "stoicism")
    toolbox.call("ingest", {"book_id": book_id})
    toolbox.call("job_status", {"job_id": job})


def test_a_second_verdict_without_an_ingestion_is_refused(state):
    """Prevents: the model burning all ten cycles on re-runs of the same
    search. A cycle is supposed to cost a book, not a re-read."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)

    result = toolbox.call("record", {**args, "verdict": "weak"})

    assert "error" in result
    assert "ingest" in result["error"]
    assert toolbox.cycles == 0


def test_a_second_verdict_after_a_completed_ingestion_counts_a_cycle(state):
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    _ingest_and_finish(toolbox, state)

    result = toolbox.call("record", {**args, "verdict": "weak"})

    assert "error" not in result
    assert toolbox.cycles == 1


def test_a_failed_ingestion_does_not_buy_a_verdict(state):
    """Prevents: a network blip counting as an attempt, so the agent gives up
    on a question it never actually tried to answer."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "failed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    _ingest_and_finish(toolbox, state)

    assert "error" in toolbox.call("record", {**args, "verdict": "weak"})


def test_one_completed_job_buys_exactly_one_verdict(state):
    """Prevents: the model polling the same finished job ten times and
    spending ten cycles on one book."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    _ingest_and_finish(toolbox, state)
    toolbox.call("record", {**args, "verdict": "weak"})
    toolbox.call("job_status", {"job_id": "job-1"})

    result = toolbox.call("record", {**args, "verdict": "weak"})

    assert "error" in result
    assert toolbox.cycles == 1


def test_answering_the_question_does_not_count_a_cycle(state):
    """Cycles measure failure. An `answered` verdict ends the episode's work,
    so counting it would be nonsense."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    _ingest_and_finish(toolbox, state)

    toolbox.call("record", {**args, "verdict": "answered"})

    assert toolbox.cycles == 0
    assert toolbox.question_answered is True


def test_end_episode_is_allowed_once_the_question_is_answered(state):
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "answered"})

    result = toolbox.call("end_episode", {"note": "closed it"})

    assert "error" not in result
    assert toolbox.finished is True


def test_a_verdict_on_another_question_does_not_count_a_cycle(state):
    """The counter belongs to the episode's question. Probing a different one
    is ordinary work, not an attempt at this one."""
    toolbox = box(FakeAcervo(), state)
    toolbox.assign_question("What is amor fati?")

    toolbox.call("record", {"question": "O que e ataraxia?", "language": "pt",
                            "kind": "concept", "verdict": "empty"})

    assert toolbox.cycles == 0
    assert toolbox.question_answered is False


def test_the_first_question_recorded_becomes_the_episode_question(state):
    """Bootstrapping: an empty curriculum has nothing for `run_episode` to
    assign, so the model's own first question takes the slot — otherwise the
    first episode of a fresh acervo would have no obligation at all."""
    toolbox = box(FakeAcervo(), state)

    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "empty"})

    assert toolbox.question_text == "What is amor fati?"
    assert "error" in toolbox.call("end_episode", {"note": "bye"})
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -k "cycle or verdict or first_question_recorded" -v`
Expected: FAIL — `AttributeError: 'Toolbox' object has no attribute 'cycles'` is already gone after Task 2, so expect assertion failures instead: `assert toolbox.cycles == 1` fails with 0, and the refusal tests fail because `record` still returns a verdict.

- [ ] **Step 3: Write the implementation**

In `Toolbox.__init__`, alongside the Task 2 fields:

```python
        self.ingestions_since_verdict = 0
        self._ingest_jobs: set[str] = set()
        self._counted_jobs: set[str] = set()
```

Add the counting helper just below `_blocking_job`:

```python
    def _count_completion(self, job_id: str, job_state: str) -> None:
        """Count one finished ingestion towards the next verdict.

        Only `completed`, only a job this toolbox enqueued through `ingest`,
        and only once however many times it is polled. `failed` and
        `cancelled` are excluded on purpose: a job that died brought no text
        into the acervo, and letting it buy a verdict would spend a cycle —
        and eventually make the agent write the question off — on a network
        blip rather than on a real attempt.
        """
        if job_state != "completed":
            return
        if job_id not in self._ingest_jobs or job_id in self._counted_jobs:
            return
        self._counted_jobs.add(job_id)
        self.ingestions_since_verdict += 1
```

In `_ingest`, right after `self.state.set_pending_job(...)` inside the `if result.get("job_id"):` block, add:

```python
            self._ingest_jobs.add(str(result["job_id"]))
```

In `_job_status`, after computing the result:

```python
    def _job_status(self, args: dict) -> dict:
        job_id = str(args["job_id"])
        result = self.acervo.job_status(job_id)
        job_state = str(result.get("state", ""))
        self._count_completion(job_id, job_state)
        if job_state in _TERMINAL_JOB_STATES:
            self.state.clear_pending_job(job_id)
        return result
```

In `_blocking_job`, after the poll succeeds, before the terminal check:

```python
        self._count_completion(job_id, state)
```

Replace the body of `_record` from `already_probed` through `record_probe` with:

```python
        already_probed = self.state.find_question(text)
        is_episode_question = bool(self.question_text) and \
            text == self.question_text
        if already_probed is not None:
            # Only a re-verification waits. A first verdict on a new question
            # is the step that finds gaps, and stopping it would idle the
            # agent for the minutes an ingestion takes.
            job_id, job_state = self._blocking_job()
            if job_id:
                return {"error": f"job {job_id} is {job_state}. You asked this "
                                 f"question before, so this is a "
                                 f"re-verification: poll job_status("
                                 f"{job_id!r}) until it is done, search again, "
                                 f"and record that result instead."}
            if is_episode_question and self.ingestions_since_verdict == 0:
                return {"error": f"nothing has been ingested since your last "
                                 f"verdict on {text!r}, so this verdict would "
                                 f"be the same search twice. Discover and "
                                 f"ingest a book that could answer it, wait "
                                 f"for the job to finish, then record."}
        question_id = self._question_id(text, str(args["language"]),
                                        str(args["kind"]))
        self.state.record_probe(question_id, _coerce_int(args.get("top1_book")),
                                _coerce_str(args.get("top1_path")), verdict,
                                str(args.get("note", "")))
        self.assign_question(text)
        if text == self.question_text:
            if verdict == "answered":
                self.question_answered = True
            elif already_probed is not None:
                self.cycles += 1
            self.ingestions_since_verdict = 0
        return {"question_id": question_id, "verdict": verdict}
```

Note the ordering: `assign_question` runs *after* `is_episode_question` is computed, so a first record on an empty curriculum takes the slot without being treated as a re-verdict, and the `if text == self.question_text` below then applies to it.

- [ ] **Step 4: Run the whole toolbox suite**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -v`
Expected: PASS, all of them.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/toolbox.py tests/test_agent_toolbox.py
git commit -m "feat: a re-verdict costs an ingestion, and counts a cycle"
```

---

### Task 4: Giving up after ten cycles

**Files:**
- Modify: `tools/agent/toolbox.py` (module constant, `Toolbox.__init__` signature, `_record`)
- Test: `tests/test_agent_toolbox.py`

**Interfaces:**
- Consumes: `Toolbox.cycles`, `MAX_CYCLES` (Tasks 2 and 3).
- Produces: `Toolbox(..., unanswered_file: Path = UNANSWERED_FILE)` — a fourth, keyword-defaulted constructor argument so tests can point it at `tmp_path`. `presentation`-side callers (`tools/agent/__main__.py`) pass nothing and get the default.

**The file format is a contract.** `src/infrastructure/logging/unanswered_log.py` writes one bare question per line, no timestamp, deduplicated, and its docstring says "Holds ONLY the question". The agent writes by the same rule with its own nine lines rather than importing from `src/`.

- [ ] **Step 1: Write the failing tests**

```python
def _exhaust(toolbox, state, question="What is amor fati?"):
    """Drive the episode's question through MAX_CYCLES failed cycles."""
    args = {"question": question, "language": "en", "kind": "concept",
            "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    for n in range(MAX_CYCLES):
        state.allow(1000 + n, "stoicism")
        toolbox.call("ingest", {"book_id": 1000 + n})
        toolbox.call("job_status", {"job_id": f"job-{n}"})
        toolbox.call("record", {**args, "verdict": "weak"})


def _exhausting_acervo(job_ids):
    """An acervo whose `ingest` hands out a fresh job id each time."""
    class _Acervo(FakeAcervo):
        def ingest(self, book_id, reingest=False):
            self.calls.append(("ingest", (book_id,), {}))
            return {"job_id": job_ids.pop(0)}
    return _Acervo(job_status={"state": "completed", "kind": "ingest"})


def test_ten_failed_cycles_release_the_episode(state, tmp_path):
    """The escape hatch: a question the acervo cannot answer must not hold the
    agent forever."""
    acervo = _exhausting_acervo([f"job-{n}" for n in range(MAX_CYCLES)])
    toolbox = Toolbox(acervo=acervo, state=state,
                      episode_id=state.start_episode(),
                      unanswered_file=tmp_path / "unanswered.txt")
    toolbox.assign_question("What is amor fati?")
    _exhaust(toolbox, state)

    assert toolbox.cycles == MAX_CYCLES
    assert "error" not in toolbox.call("end_episode", {"note": "gave up"})


def test_a_question_written_off_lands_in_the_unanswered_file(state, tmp_path):
    """Prevents: the give-up being invisible. A `weak` verdict is never logged
    by the API — only an empty 200 is — so for those this write is the only
    record that the acervo was asked and could not answer."""
    path = tmp_path / "unanswered.txt"
    acervo = _exhausting_acervo([f"job-{n}" for n in range(MAX_CYCLES)])
    toolbox = Toolbox(acervo=acervo, state=state,
                      episode_id=state.start_episode(), unanswered_file=path)
    toolbox.assign_question("What is amor fati?")
    _exhaust(toolbox, state)

    assert path.read_text(encoding="utf-8") == "What is amor fati?\n"


def test_the_written_off_question_stays_open_in_the_curriculum(state, tmp_path):
    """The acervo grows. What cannot be answered today may be answerable in
    twenty books, so giving up is not a terminal verdict."""
    acervo = _exhausting_acervo([f"job-{n}" for n in range(MAX_CYCLES)])
    toolbox = Toolbox(acervo=acervo, state=state,
                      episode_id=state.start_episode(),
                      unanswered_file=tmp_path / "unanswered.txt")
    toolbox.assign_question("What is amor fati?")
    _exhaust(toolbox, state)

    assert [q.text for q in state.open_questions()] == ["What is amor fati?"]


def test_the_unanswered_file_does_not_repeat_a_question(state, tmp_path):
    """Same contract as `FileUnansweredLog`: one line per question, ever."""
    path = tmp_path / "unanswered.txt"
    path.write_text("What is amor fati?\n", encoding="utf-8")
    acervo = _exhausting_acervo([f"job-{n}" for n in range(MAX_CYCLES)])
    toolbox = Toolbox(acervo=acervo, state=state,
                      episode_id=state.start_episode(), unanswered_file=path)
    toolbox.assign_question("What is amor fati?")
    _exhaust(toolbox, state)

    assert path.read_text(encoding="utf-8") == "What is amor fati?\n"
```

Add `MAX_CYCLES` and `Toolbox` to the module's imports at the top of `tests/test_agent_toolbox.py`:

```python
from agent.toolbox import MAX_CYCLES, TOOLS, Toolbox
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -k "ten_failed or written_off or unanswered_file" -v`
Expected: FAIL with `TypeError: Toolbox.__init__() got an unexpected keyword argument 'unanswered_file'`

- [ ] **Step 3: Write the implementation**

At the top of `tools/agent/toolbox.py`, add `from pathlib import Path` to the imports and this constant next to `MAX_CYCLES`:

```python
#: Where a question written off after `MAX_CYCLES` is recorded. Same file and
#: same format as `src/infrastructure/logging/unanswered_log.py`, which the
#: API writes on an empty 200 from `GET /search`: one bare question per line,
#: no timestamp, deduplicated. Kept in step by hand — `tools/agent/` imports
#: nothing from `src/`.
UNANSWERED_FILE = Path("dados/unanswered_questions.txt")
```

Change the constructor signature and store the path:

```python
    def __init__(self, acervo: Acervo, state: State, episode_id: int,
                 unanswered_file: Path = UNANSWERED_FILE) -> None:
        self.acervo = acervo
        self.state = state
        self.episode_id = episode_id
        self.unanswered_file = unanswered_file
```

Add the writer just below `_count_completion`:

```python
    def _log_unanswered(self, question: str) -> None:
        """Record a question the agent could not answer in ten cycles.

        Deduplicating on read rather than tracking what was written: the API
        writes to this same file from its own process, so the only honest
        check is against the file as it stands right now.
        """
        clean = " ".join(question.split())
        if not clean:
            return
        path = self.unanswered_file
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = set()
        if path.exists():
            existing = {line.strip() for line
                        in path.read_text(encoding="utf-8").splitlines()
                        if line.strip()}
        if clean in existing:
            return
        with path.open("a", encoding="utf-8") as file:
            file.write(clean + "\n")
```

In `_record`, extend the cycle branch written in Task 3:

```python
            elif already_probed is not None:
                self.cycles += 1
                if self.cycles >= MAX_CYCLES:
                    self._log_unanswered(text)
```

- [ ] **Step 4: Run the whole toolbox suite**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/toolbox.py tests/test_agent_toolbox.py
git commit -m "feat: ten failed cycles write the question off and release the episode"
```

---

### Task 5: `ingest` refuses a book the acervo already has

**Files:**
- Modify: `tools/agent/toolbox.py` (`_ingest`)
- Test: `tests/test_agent_toolbox.py`

**Interfaces:**
- Consumes: `State.already_in_acervo` (Task 1).
- Produces: nothing new.

- [ ] **Step 1: Write the failing tests**

```python
def test_ingesting_a_book_the_acervo_already_has_is_refused(state):
    """Prevents: a wasted cycle. The API would no-op the job (`IngestBook`
    skips a `completed` book), but the agent would still spend a tool call, a
    job and a polling wait to find that out."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    state.mark_preexisting(2680)

    result = toolbox.call("ingest", {"book_id": 2680})

    assert "error" in result
    assert "another" in result["error"]
    assert acervo.calls == []


def test_ingesting_a_book_the_agent_itself_brought_in_is_refused(state):
    acervo = FakeAcervo(ingest={"job_id": "job-1"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)

    assert "error" in toolbox.call("ingest", {"book_id": 2680})


def test_a_removed_book_can_be_ingested_again(state):
    """A book removed for bad coverage must stay ingestable — a reparse may
    well succeed where the first one failed."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    state.mark_removed(2680)

    assert "error" not in toolbox.call("ingest", {"book_id": 2680})
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -k "already_has or itself_brought or removed_book_can" -v`
Expected: the first two FAIL (`assert "error" in result` — `ingest` still succeeds); the third passes already.

- [ ] **Step 3: Write the implementation**

In `_ingest`, immediately after the allowlist check:

```python
        if self.state.already_in_acervo(book_id):
            print(f"[toolbox] ingest refused: {book_id} already in the acervo",
                  flush=True)
            return {"error": f"the acervo already has book {book_id}. Ingest "
                             f"another candidate from your discover results "
                             f"instead — one whose `ingested` is false."}
```

- [ ] **Step 4: Run the whole toolbox suite**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -v`
Expected: PASS. Watch `test_every_call_is_logged_as_a_decision`, which calls `ingest` on book 1 — that book is not allowlisted, so it is refused before reaching the new check, and the decision is still logged.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/toolbox.py tests/test_agent_toolbox.py
git commit -m "feat: ingest refuses a book the acervo already holds"
```

---

### Task 6: `discover` shows what is already on disk

**Files:**
- Modify: `tools/agent/toolbox.py` (module constant, `Toolbox.__init__` signature, `_discover`)
- Test: `tests/test_agent_toolbox.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `Toolbox(..., cache_dir: Path = CACHE_DIR)` — a fifth keyword-defaulted argument, so tests can point it at `tmp_path`. Candidates in `_discover`'s result gain `"cached": bool`, and the list is reordered in place.

**Ordering:** not ingested and cached first, then not ingested by `download_count` descending, then everything already ingested. A cached book costs no download; an ingested one is refused by Task 5 anyway, so it belongs at the bottom.

- [ ] **Step 1: Write the failing tests**

```python
def _discover_box(state, tmp_path, candidates):
    acervo = FakeAcervo(discover={"query": "stoicism", "candidates": candidates})
    return Toolbox(acervo=acervo, state=state,
                   episode_id=state.start_episode(),
                   unanswered_file=tmp_path / "unanswered.txt",
                   cache_dir=tmp_path / "cache")


def test_discover_marks_the_candidates_already_on_disk(state, tmp_path):
    """Prevents: the agent picking a 3MB download over a book already sitting
    in `.cache_gutendex/`. 51 of the 61 cached books had never been surfaced."""
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "2680-h.html").write_text("<html>", encoding="utf-8")
    toolbox = _discover_box(state, tmp_path, [
        {"id": 2680, "title": "Meditations", "download_count": 10},
        {"id": 1656, "title": "Mother Night", "download_count": 99},
    ])

    result = toolbox.call("discover", {"q": "stoicism"})

    by_id = {c["id"]: c["cached"] for c in result["candidates"]}
    assert by_id == {2680: True, 1656: False}


def test_discover_puts_the_cached_candidates_first(state, tmp_path):
    """Even against a much more popular uncached book — popularity is not what
    the agent is optimising when a book is already paid for."""
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "2680-h.html").write_text("<html>", encoding="utf-8")
    toolbox = _discover_box(state, tmp_path, [
        {"id": 1656, "title": "Mother Night", "download_count": 99},
        {"id": 2680, "title": "Meditations", "download_count": 10},
    ])

    result = toolbox.call("discover", {"q": "stoicism"})

    assert [c["id"] for c in result["candidates"]] == [2680, 1656]


def test_discover_sinks_the_books_the_acervo_already_has(state, tmp_path):
    """An ingested book is refused by `ingest`, so it is the least useful thing
    the model can look at — cached or not."""
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "2680-h.html").write_text("<html>", encoding="utf-8")
    toolbox = _discover_box(state, tmp_path, [
        {"id": 2680, "title": "Meditations", "download_count": 10,
         "ingested": True},
        {"id": 1656, "title": "Mother Night", "download_count": 99},
    ])

    result = toolbox.call("discover", {"q": "stoicism"})

    assert [c["id"] for c in result["candidates"]] == [1656, 2680]


def test_a_missing_cache_directory_is_not_an_error(state, tmp_path):
    """The agent may run before anything has ever been fetched."""
    toolbox = _discover_box(state, tmp_path, [
        {"id": 2680, "title": "Meditations", "download_count": 10}])

    result = toolbox.call("discover", {"q": "stoicism"})

    assert result["candidates"][0]["cached"] is False
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -k "cached_candidates or already_on_disk or sinks_the_books or missing_cache" -v`
Expected: FAIL with `TypeError: Toolbox.__init__() got an unexpected keyword argument 'cache_dir'`

- [ ] **Step 3: Write the implementation**

Add the constant next to `UNANSWERED_FILE`:

```python
#: Where `GutendexSource` keeps the HTML it has already downloaded. Read
#: straight off disk rather than asked of the API: the 2026-09-01 spec forbids
#: the agent changing anything in `src/`, and `GET /discover` would need a new
#: field otherwise. The cost is an assumption that the agent runs on the same
#: machine as `acervo-api` — true of the whole design, which talks to
#: `127.0.0.1`. If the API ever moves hosts, this annotation starts lying and
#: the field has to migrate into `/discover`.
CACHE_DIR = Path(".cache_gutendex")
```

Extend the constructor:

```python
    def __init__(self, acervo: Acervo, state: State, episode_id: int,
                 unanswered_file: Path = UNANSWERED_FILE,
                 cache_dir: Path = CACHE_DIR) -> None:
        self.acervo = acervo
        self.state = state
        self.episode_id = episode_id
        self.unanswered_file = unanswered_file
        self.cache_dir = cache_dir
```

In `_discover`, after the existing loop that allowlists and notes each candidate, and before the `print` of the count:

```python
        candidates = result.get("candidates", [])
        for candidate in candidates:
            candidate["cached"] = (
                self.cache_dir / f"{int(candidate['id'])}-h.html").exists()
        # Cheapest useful book first: not in the acervo and already on disk,
        # then not in the acervo by popularity, then the ones `ingest` will
        # refuse anyway.
        candidates.sort(key=lambda c: (
            bool(c.get("ingested")),
            not c["cached"],
            -int(c.get("download_count") or 0),
        ))
```

- [ ] **Step 4: Run the whole toolbox suite**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/toolbox.py tests/test_agent_toolbox.py
git commit -m "feat: discover shows and prefers the books already on disk"
```

---

### Task 7: Wire it into the episode — assignment, digest, prompt, ceiling

**Files:**
- Modify: `tools/agent/episode.py` (`SYSTEM_PROMPT`, `build_digest`, `run_episode`)
- Modify: `tools/agent/__main__.py:125` (`--max-calls` default)
- Test: `tests/test_agent_episode.py`

**Interfaces:**
- Consumes: `Toolbox.assign_question` (Task 2), `Toolbox.question_text`.
- Produces: `build_digest(state, assignment: Question | None = None) -> str` — `assignment` is the question the episode must resolve; `None` means the curriculum has none.

`Question` is the dataclass `state.open_questions` already returns; it is defined in `tools/agent/state.py` and imported into `episode.py` for the type hint only.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_agent_episode.py`:

```python
def test_the_digest_names_the_question_this_episode_must_resolve(state):
    """The model has to be told which question it is being held to, or the
    `end_episode` refusal reads as arbitrary."""
    toolbox = Toolbox(acervo=FakeAcervo(), state=state,
                      episode_id=state.start_episode())
    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "empty"})

    digest = build_digest(state, state.open_questions(limit=1)[0])

    assert "This episode's question" in digest
    assert "What is amor fati?" in digest


def test_the_digest_of_an_empty_curriculum_asks_for_a_question(state):
    digest = build_digest(state, None)

    assert "write one" in digest


def test_running_an_episode_assigns_the_oldest_open_question(state):
    """Prevents: the episode holding the model to a question it never saw."""
    seed = Toolbox(acervo=FakeAcervo(), state=state,
                   episode_id=state.start_episode())
    seed.call("record", {"question": "What is amor fati?", "language": "en",
                         "kind": "concept", "verdict": "empty"})
    toolbox = Toolbox(acervo=FakeAcervo(), state=state,
                      episode_id=state.start_episode())

    run_episode(ScriptedLLM([tool_call("end_episode", {"note": "bye"})]),
                toolbox, state, max_calls=2)

    assert toolbox.question_text == "What is amor fati?"
```

Add `Toolbox` to the imports at the top of `tests/test_agent_episode.py` if it is not already there — it is, on line 10.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_episode.py -k "names_the_question or empty_curriculum or assigns_the_oldest" -v`
Expected: FAIL with `TypeError: build_digest() takes 1 positional argument but 2 were given`

- [ ] **Step 3: Write the implementation**

In `tools/agent/episode.py`, import the dataclass:

```python
from .state import Question, State
```

Replace the "Open questions" block of `build_digest` with an assignment-first shape:

```python
def build_digest(state: State, assignment: Question | None = None) -> str:
```

and, where the function currently builds the `## Open questions` section:

```python
    lines.append("")
    lines.append("## This episode's question")
    if assignment is None:
        lines.append("- none in the curriculum yet. The first question you "
                     "record becomes this episode's question, so write one "
                     "that matters and then answer it.")
    else:
        lines.append(f"- [{assignment.language}] {assignment.text}")
        lines.append(f"  (last verdict: {assignment.last_verdict or 'never probed'})")
        lines.append("  You cannot end this episode until this question is "
                     "answered, or until ten ingestion cycles have failed to "
                     "answer it.")

    others = [q for q in state.open_questions(limit=10)
              if assignment is None or q.id != assignment.id]
    lines.append("")
    lines.append("## Other open questions, for context only")
    if others:
        lines.extend(
            f"- [{question.language}] {question.text} "
            f"(last verdict: {question.last_verdict or 'never probed'})"
            for question in others)
    else:
        lines.append("- none")
```

In `run_episode`, before building `messages`:

```python
    opened = state.open_questions(limit=1)
    assignment = opened[0] if opened else None
    if assignment is not None:
        toolbox.assign_question(assignment.text)
```

and pass it through:

```python
        {"role": "user", "content": build_digest(state, assignment) +
                                    "\n\nContinue the work. Use your tools."},
```

Rewrite steps 1–6 of `SYSTEM_PROMPT` to describe the new loop:

```python
SYSTEM_PROMPT = """\
You curate a semantic library of public-domain books. Its niche is philosophy \
and personal development, in several languages.

You work alone, through tools. Every episode is ONE question, carried to the \
end. The digest names it. Your job:

1. If the digest has no question yet, write one a reader of this niche would \
actually ask. Ask in whichever language suits the material; the library is \
multilingual and you should not let one language dominate. The first question \
you record becomes this episode's question.
2. Search the library for it.
3. Judge the answer and call `record` with your verdict: `answered` if a \
returned passage really answers it, `weak` if the passages are related but do \
not answer, `empty` if nothing came back.
4. If it is not answered, `discover` books on Project Gutenberg, `parse_book` \
a candidate to see its text coverage, and `ingest` the ones worth having. \
Prefer a candidate marked `cached` — its text is already on this machine and \
ingesting it costs no download. Skip any candidate marked `ingested`: the \
library already has it and the tool will refuse it. Ingestion returns a job — \
poll it with `job_status` until it finishes.
5. Once the job is done, search the SAME question again and record the new \
verdict. You cannot record a second verdict on this episode's question \
without having ingested something since the last one — the tools enforce \
that, so do not try to record twice on one search.
6. Repeat 4 and 5 until the question is answered, or until ten cycles have \
failed. `end_episode` is refused until one of those happens.
7. Remove what came in bad: `delete_book` works only on books you ingested \
that have low coverage or a dead dense index.

Rules the tools enforce, so do not fight them: you cannot ingest a book id \
that did not come from your own `discover` call, you cannot ingest a book the \
library already has, and you cannot remove a book you did not ingest or one \
that is healthy.

An empty search result means the library lacks the material. A tool error \
saying the acervo is unavailable means the store is broken — it says nothing \
about coverage, so do not record a verdict from it.

When the question is settled, call `end_episode` with a note to your future \
self: what you did, and what to pick up next. You will read that note at the \
start of the next episode.
"""
```

In `tools/agent/__main__.py`, line 125:

```python
    parser.add_argument("--max-calls", type=int, default=200)
```

and in `run_forever`'s signature, `max_calls: int = 200`.

- [ ] **Step 4: Run the whole agent suite**

Run: `.venv/Scripts/python.exe -m pytest tests/test_agent_episode.py tests/test_agent_toolbox.py tests/test_agent_state.py tests/test_agent_daemon.py tests/test_agent_acervo.py tests/test_agent_llm.py -v`
Expected: PASS, with no edits to the two existing digest tests. Both call `build_digest(state)` with no assignment, and both assert on content (`"What is amor fati?"`, `"ingest Seneca next"`, `"empty"`) rather than on the section heading — verified before this plan was written. If one of them does break, adjust it to the new heading; do not restore the old one.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/episode.py tools/agent/__main__.py tests/test_agent_episode.py
git commit -m "feat: an episode is assigned one question and held to it"
```

---

### Task 8: Bring the 2026-09-01 spec up to date

**Files:**
- Modify: `docs/superpowers/specs/2026-09-01-agente-autonomo-acervo-design.md` (the tool table, around line 100)

**Interfaces:**
- Consumes: everything above.
- Produces: nothing.

The spec is the document a reader reaches for to learn what the agent may do. Its tool table now describes rules that no longer hold.

- [ ] **Step 1: Update the tool table rows**

Replace these three rows:

```markdown
| `discover(q)` | ids retornados entram na `allowlist` da sessão. Candidatos cujo HTML já está em `.cache_gutendex/` vêm marcados `cached` e ordenados na frente |
| `ingest(id, reingest)` | id **tem que** estar na `allowlist`, e o livro **não** pode já estar no acervo. Id alucinado vira erro de tool, não requisição |
| `end_episode(note)` | recusado enquanto a pergunta do episódio não for `answered` nem esgotar 10 ciclos de ingestão. Fecha o episódio e escreve a nota que semeia o próximo |
```

- [ ] **Step 2: Add a pointer to the new spec**

Under the tool table, add:

```markdown
O ciclo de vida do episódio mudou em 2026-09-05: um episódio é **uma pergunta
levada até o fim**. Ver
`docs/superpowers/specs/2026-09-05-episodio-por-pergunta-design.md`.
```

- [ ] **Step 3: Commit**

```bash
git add docs/superpowers/specs/2026-09-01-agente-autonomo-acervo-design.md
git commit -m "docs: the agent spec's tool table matches the guards again"
```

---

## Final verification

- [ ] Run the whole agent suite: `.venv/Scripts/python.exe -m pytest tests/test_agent_episode.py tests/test_agent_toolbox.py tests/test_agent_state.py tests/test_agent_daemon.py tests/test_agent_acervo.py tests/test_agent_llm.py -v` — all pass.
- [ ] Run the dependency rule: `.venv/Scripts/python.exe -m pytest tests/test_dependency_rule.py tests/test_stores.py -q` — all pass.
- [ ] Confirm nothing under `src/` changed: `git diff --stat main -- src/` prints nothing.
- [ ] Confirm no schema change: `git diff main -- tools/agent/state.py` shows no `CREATE TABLE` or `ALTER` line.

**Known pre-existing failures**, unrelated to this work and not to be fixed here: `tests/test_gold_migration.py`, `tests/test_job_repository.py`, `tests/test_verify_gold.py`, `tests/test_dense_integrity.py` — all need Postgres or Qdrant running.
