"""What the model can do, and what it cannot.

Every guard in this module is enforced here, in Python — never asked for in
the prompt. A 9B model that drifts produces a tool error it reads and
corrects; it does not produce a write to the acervo. That difference is the
whole reason this file exists rather than a longer system prompt.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from .acervo import Acervo, AcervoError, AcervoUnavailable
from .state import State
from .terms import probes

#: Below this parsed coverage a book is bad enough to remove. Matches the
#: API's own `MIN_COVERAGE` default, so the agent and the ingestion gate agree
#: on what "too little text captured" means.
MIN_COVERAGE = 0.90

_VERDICTS = ("answered", "weak", "empty")

#: Job states past which nothing more will happen. Mirrors
#: `domain.jobs.job.TERMINAL_STATES` — the agent imports nothing from
#: `src/`, so the two lists are kept in step by hand.
_TERMINAL_JOB_STATES = ("completed", "failed", "cancelled", "quota_exhausted")

#: Ingestion cycles the agent spends on one question before writing it off.
#: A cycle is one round of "ingest something, then ask again"; the first
#: verdict, the one that finds the gap, is not a cycle.
MAX_CYCLES = 10

#: Where a question written off after `MAX_CYCLES` is recorded. Same file and
#: same format as `src/infrastructure/logging/unanswered_log.py`, which the
#: API writes on an empty 200 from `GET /search`: one bare question per line,
#: no timestamp, deduplicated. Kept in step by hand — `tools/agent/` imports
#: nothing from `src/`.
UNANSWERED_FILE = Path("dados/unanswered_questions.txt")

#: Where `GutendexSource` keeps the HTML it has already downloaded. Read
#: straight off disk rather than asked of the API: the 2026-09-01 spec forbids
#: the agent changing anything in `src/`, and `GET /discover` would need a new
#: field otherwise. The cost is an assumption that the agent runs on the same
#: machine as `acervo-api` — true of the whole design, which talks to
#: `127.0.0.1`. If the API ever moves hosts, this annotation starts lying and
#: the field has to migrate into `/discover`.
CACHE_DIR = Path(".cache_gutendex")


def _normalised(text: str) -> str:
    """Collapsed whitespace, casefolded — for *comparing* two renderings of
    the same question, never for storage or for `State.find_question`'s SQL
    (unchanged, still an exact match; widening that lookup is a `state.py`
    concern out of scope here). A 9B model that retypes its own assigned
    question with a different case must still be recognised as answering the
    SAME question: `text == self.question_text` failing on case alone left
    `question_answered` stuck False and the ingestion gate silently
    unenforced for a paraphrased re-verdict.
    """
    return " ".join(text.split()).casefold()


def _schema(name: str, description: str, properties: dict,
            required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": required}}}


TOOLS: list[dict] = [
    _schema("search", "Search the acervo's passages. Returns passages with "
                      "book title, citable path and text. An empty list means "
                      "the acervo does not cover the question.",
            {"q": {"type": "string", "description": "The question."},
             "top": {"type": "integer", "description": "How many passages, default 8."},
             "excerpt": {"type": "integer", "description": "Words per passage, default 120."},
             "language": {"type": "string", "description": "Restrict to a language code."},
             "rerank": {"type": "boolean", "description": "Slower, better ordering."}},
            ["q"]),
    _schema("search_books", "Search the catalogue — title, authors and "
                            "subjects, never the book's contents.",
            {"q": {"type": "string"}, "top": {"type": "integer"}}, ["q"]),
    _schema("search_divisions", "Search chapter and section titles.",
            {"q": {"type": "string"}, "book": {"type": "integer"}}, ["q"]),
    _schema("list_books", "Every book in the acervo, with ingestion stage and "
                          "dense-index health.", {}, []),
    _schema("get_book", "One book's detail: title, authors, dense index health.",
            {"book_id": {"type": "integer"}}, ["book_id"]),
    _schema("get_fragment", "Read one passage in full, with its neighbours.",
            {"book_id": {"type": "integer"}, "path": {"type": "string"},
             "radius": {"type": "integer"}}, ["book_id", "path"]),
    _schema("discover", "Search Project Gutenberg for books NOT yet in the "
                        "acervo. You must call this before you can parse or "
                        "ingest a book. Returns everything Gutendex answered "
                        "for the term.",
            {"q": {"type": "string",
                   "description": "TERMS, never a question: an author, a "
                                  "title or a subject — 'Kant', "
                                  "'stoicism', 'Marcus Aurelius'. Gutendex "
                                  "matches every word literally against "
                                  "author, title and subject, so a whole "
                                  "sentence matches nothing."}}, ["q"]),
    _schema("parse_book", "Parse a candidate WITHOUT writing anything, to see "
                          "its text coverage before committing to ingest it.",
            {"book_id": {"type": "integer"}}, ["book_id"]),
    _schema("ingest", "Ingest a book. Returns a job_id immediately — the work "
                      "takes minutes. Poll it with job_status.",
            {"book_id": {"type": "integer"},
             "reingest": {"type": "boolean",
                          "description": "Ingest even below the coverage gate."}},
            ["book_id"]),
    _schema("reindex", "Rebuild a book's vectors from the stored text. Returns "
                       "a job_id.", {"book_id": {"type": "integer"}}, ["book_id"]),
    _schema("delete_book", "Remove a book you ingested that came in bad — low "
                           "coverage or a dead dense index.",
            {"book_id": {"type": "integer"}}, ["book_id"]),
    _schema("job_status", "How an ingest or reindex job is going.",
            {"job_id": {"type": "string"}}, ["job_id"]),
    _schema("record", "Record a curriculum question and your verdict on "
                      "whether the acervo answers it. Call this after every "
                      "search you make to judge coverage.",
            {"question": {"type": "string"},
             "language": {"type": "string", "description": "Language you asked in, e.g. en, pt."},
             "kind": {"type": "string", "description": "Your own label for this kind of question."},
             "verdict": {"type": "string", "enum": list(_VERDICTS)},
             "top1_book": {"type": "integer",
                           "description": "Book id of the best passage, if any."},
             "top1_path": {"type": "string",
                           "description": "Path of the best passage, if any."},
             "note": {"type": "string"}},
            ["question", "language", "kind", "verdict"]),
    _schema("end_episode", "Finish this episode. Write what you did and what "
                           "you intend to do next — you will read this note at "
                           "the start of the next episode.",
            {"note": {"type": "string"}}, ["note"]),
]


class Toolbox:
    def __init__(self, acervo: Acervo, state: State, episode_id: int,
                 unanswered_file: Path = UNANSWERED_FILE,
                 cache_dir: Path = CACHE_DIR) -> None:
        self.acervo = acervo
        self.state = state
        self.episode_id = episode_id
        self.unanswered_file = unanswered_file
        self.cache_dir = cache_dir
        self.finished = False
        self.closing_note = ""
        self.unavailable_streak = 0
        # The episode's question, and how far it has got. In memory on
        # purpose: a crash mid-episode restarts the count rather than
        # resuming a tally the next episode has no way to interpret — it
        # would not know which books had already been tried.
        self.question_text = ""
        self.question_answered = False
        self.cycles = 0
        self.ingestions_since_verdict = 0
        self._ingest_jobs: dict[str, int] = {}
        self._counted_jobs: set[str] = set()
        #: Book ids whose most recently observed ingest job died without
        #: bringing in any text (`failed` or `cancelled`). `mark_ingested` is
        #: written on the 202, before any outcome is known, so
        #: `already_in_acervo` alone cannot tell "genuinely in the acervo"
        #: from "the agent tried and the job died" — this set is what lets
        #: `_ingest` retell the two apart and allow a retry for the second.
        self._failed_ingests: set[int] = set()
        #: Job ids this toolbox has itself observed reach a terminal state,
        #: through either `job_status` or `_blocking_job`'s own poll. Distinct
        #: from `_counted_jobs` (which means "already counted towards a
        #: verdict", true only for `completed`) because a `failed` or
        #: `cancelled` job is just as done being tracked but must never be
        #: counted — conflating the two would make `_blocking_job` re-poll a
        #: dead job forever.
        self._terminal_jobs: set[str] = set()
        self.handlers: dict[str, Callable[[dict], dict]] = {
            "search": self._search,
            "search_books": lambda a: self.acervo.search_books(**a),
            "search_divisions": lambda a: self.acervo.search_divisions(**a),
            "list_books": lambda a: self.acervo.list_books(),
            "get_book": lambda a: self.acervo.get_book(int(a["book_id"])),
            "get_fragment": lambda a: self.acervo.get_fragment(
                int(a["book_id"]), str(a["path"]), int(a.get("radius", 1))),
            "discover": self._discover,
            "parse_book": self._parse_book,
            "ingest": self._ingest,
            "reindex": self._reindex,
            "delete_book": self._delete_book,
            "job_status": self._job_status,
            "record": self._record,
            "end_episode": self._end_episode,
        }

    def call(self, name: str, args: dict) -> dict:
        handler = self.handlers.get(name)
        if handler is None:
            result = {"error": f"no such tool: {name}. "
                               f"Available: {', '.join(sorted(self.handlers))}"}
        else:
            try:
                result = handler(args)
            except AcervoUnavailable as error:
                # Raised for a 503 (every search strategy warned) and for a
                # connection failure alike (see `Acervo._send`) — both are the
                # store being broken, not the acervo lacking coverage.
                self.unavailable_streak += 1
                result = {"error": f"the acervo is unavailable ({error.detail}). "
                                   f"This is a broken store, not a gap in "
                                   f"coverage — do not conclude anything about "
                                   f"the subject."}
            except AcervoError as error:
                result = {"error": f"{error.status}: {error.detail}"}
            except Exception as error:
                # The containment boundary: model-controlled arguments can be
                # any JSON shape (a dict where an int is expected raises
                # TypeError deep inside sqlite3, for instance), and a timed
                # out request raises straight past `acervo.py`'s own
                # HTTPError/URLError handling. `call` never re-raises — every
                # expected failure becomes a dict the model reads and corrects.
                result = {"error": f"{name} failed: {error}"}
        self.state.log_decision(self.episode_id, name, args, _summarise(result))
        return result

    def assign_question(self, text: str) -> None:
        """Name the one question this episode has to resolve.

        First caller wins. `run_episode` assigns the oldest open question
        before the model sees anything; on an empty curriculum there is
        nothing to assign, and the first question the model records takes
        the slot instead. Either way the episode ends up with exactly one.
        """
        if not self.question_text:
            self.question_text = text

    # -- handlers ----------------------------------------------------------

    def _search(self, args: dict) -> dict:
        result = self.acervo.search(**args)
        # Deliberately the only place the streak resets: `search` is the tool
        # the model calls constantly, so a good one is real evidence the
        # store recovered. Other tools succeeding proves less.
        self.unavailable_streak = 0
        return result

    def _discover(self, args: dict) -> dict:
        asked = str(args["q"])
        print(f"[toolbox] discover(q={asked!r})", flush=True)
        result = self.acervo.discover(asked)
        query, note, tried = asked, "", []
        if not result.get("candidates"):
            # Gutendex ANDs every word of the query against author and title
            # (`search=`) and against subject and shelf (`topic=`), so a whole
            # question matches zero rows — which the model reads as "Project
            # Gutenberg has nothing on this". Climb down to terms before
            # believing that. First rung that answers wins: merging them all
            # would mix subjects and pay for requests nobody needed.
            for term in probes(asked):
                tried.append(term)
                print(f"[toolbox] discover fallback(q={term!r})", flush=True)
                attempt = self.acervo.discover(term)
                if attempt.get("candidates"):
                    result, query = attempt, term
                    result["searched_as"] = term
                    break
            note = _term_note(asked, query, tried)
            result["query"] = asked
            result["note"] = note
        for candidate in result.get("candidates", []):
            book_id = int(candidate["id"])
            self.state.allow(book_id, query)
            self.state.note_book(book_id, candidate.get("title", ""), query)
            if candidate.get("ingested"):
                # The acervo already had this book — but `mark_preexisting`
                # itself decides whether that means a human's book or the
                # agent's own from an earlier episode; unconditional here on
                # purpose. Still allowlisted for parse_book/ingest below.
                self.state.mark_preexisting(book_id)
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
        found = len(result.get("candidates", []))
        print(f"[toolbox] discover -> {found} candidates"
              + (f" via {query!r}" if query != asked else ""), flush=True)
        return result

    def _parse_book(self, args: dict) -> dict:
        book_id = int(args["book_id"])
        if not self.state.is_allowed(book_id):
            return {"error": _not_discovered(book_id)}
        result = self.acervo.parse_book(book_id)
        self.state.note_book(book_id, result.get("title", ""), "",
                             result.get("coverage"))
        return result

    def _ingest(self, args: dict) -> dict:
        book_id = int(args["book_id"])
        print(f"[toolbox] ingest(book_id={book_id}, reingest={bool(args.get('reingest', False))})",
              flush=True)
        if not self.state.is_allowed(book_id):
            print(f"[toolbox] ingest refused: {book_id} not allowlisted", flush=True)
            return {"error": _not_discovered(book_id)}
        if self.state.already_in_acervo(book_id) and \
                book_id not in self._failed_ingests:
            print(f"[toolbox] ingest refused: {book_id} already in the acervo",
                  flush=True)
            return {"error": f"the acervo already has book {book_id}. Ingest "
                             f"another candidate from your discover results "
                             f"instead — one whose `ingested` is false."}
        result = self.acervo.ingest(book_id, bool(args.get("reingest", False)))
        self.state.mark_ingested(book_id)
        if result.get("job_id"):
            job_id = str(result["job_id"])
            self.state.set_pending_job(self.episode_id, job_id)
            self._ingest_jobs[job_id] = book_id
        print(f"[toolbox] ingest -> {result}", flush=True)
        return result

    def _reindex(self, args: dict) -> dict:
        book_id = int(args["book_id"])
        if not self.state.agent_ingested(book_id):
            return {"error": f"you did not ingest book {book_id}, so you "
                             f"cannot reindex it."}
        result = self.acervo.reindex(book_id)
        if result.get("job_id"):
            self.state.set_pending_job(self.episode_id, str(result["job_id"]))
        return result

    def _delete_book(self, args: dict) -> dict:
        book_id = int(args["book_id"])
        if not self.state.agent_ingested(book_id):
            return {"error": f"you did not ingest book {book_id}, so you "
                             f"cannot remove it."}
        detail = self.acervo.get_book(book_id)
        dense = str(detail.get("dense", ""))
        # `GET /books/{id}` no longer carries `coverage` (it stopped being
        # persisted state) — re-parse to get a fresh reading, the same way
        # `_parse_book` does. A live fetch+parse, but this tool is a rarely
        # invoked admin action, not a hot path.
        parsed = self.acervo.parse_book(book_id)
        coverage = parsed.get("coverage")
        dead = _dense_is_dead(dense)
        thin = coverage is not None and float(coverage) < MIN_COVERAGE
        if not (dead or thin):
            return {"error": f"book {book_id} is {_dense_description(dense)} "
                             f"(dense={dense!r}, coverage={coverage}). Only "
                             f"remove a book with a confirmed-dead dense "
                             f"index or coverage below {MIN_COVERAGE}."}
        result = self.acervo.delete_book(book_id)
        self.state.mark_removed(book_id)
        return result

    def _job_status(self, args: dict) -> dict:
        job_id = str(args["job_id"])
        result = self.acervo.job_status(job_id)
        job_state = str(result.get("state", ""))
        self._observe_job(job_id, job_state)
        return result

    def _observe_job(self, job_id: str, job_state: str) -> None:
        """Apply one freshly observed job state to every piece of toolbox
        bookkeeping that cares: the completion tally (`_count_completion`),
        the stored `pending_job` column, and — a job this toolbox itself
        enqueued only — the set of jobs done being tracked. Shared by
        `_job_status` (the model's own poll) and `_blocking_job` (the poll it
        does on its own) so a job observed terminal through either path is
        never polled again by the other.
        """
        self._count_completion(job_id, job_state)
        if job_state in _TERMINAL_JOB_STATES:
            self.state.clear_pending_job(job_id)
            if job_id in self._ingest_jobs:
                self._terminal_jobs.add(job_id)

    def _blocking_job(self) -> tuple[str, str]:
        """Id and state of an ingestion still writing to the acervo, or two
        empty strings.

        Considers every job this toolbox itself enqueued through `ingest`
        (`self._ingest_jobs`), not only `state.pending_job()` — a single
        column that a second `ingest` in the same cycle silently overwrites,
        dropping the first job's id the moment a second is enqueued. A cycle
        ingesting more than one book is explicitly sanctioned by the design,
        so trusting that column alone would let a re-verdict through while an
        earlier book was still being written.

        Each candidate job is polled, not trusted from stored state — a job
        the model started and never polled would otherwise refuse every later
        re-verification, and so would a `pending_job` left behind by a run
        that crashed. A poll that cannot be answered — the store is down, the
        job id is gone — is not evidence the job is still running, so it does
        not block, and checking moves on to the next candidate. A job already
        observed terminal (by this method or by `job_status`) is skipped
        rather than polled again. Returns the first job still found running.
        """
        for job_id in self._ingest_jobs:
            if job_id in self._terminal_jobs:
                continue
            try:
                state = str(self.acervo.job_status(job_id).get("state", ""))
            except Exception:
                continue
            self._observe_job(job_id, state)
            if job_id not in self._terminal_jobs:
                return job_id, state
        return "", ""

    def _count_completion(self, job_id: str, job_state: str) -> None:
        """Count one finished ingestion towards the next verdict, and track
        whether the book it was for is still safe to retry.

        Only `completed`, only a job this toolbox enqueued through `ingest`,
        and only once however many times it is polled. `failed` and
        `cancelled` are excluded from the verdict count on purpose: a job
        that died brought no text into the acervo, and letting it buy a
        verdict would spend a cycle — and eventually make the agent write the
        question off — on a network blip rather than on a real attempt. Those
        two states instead mark the book as safe to retry (see
        `_failed_ingests`); a later `completed` for the same book clears that
        mark, since the book is genuinely in the acervo again by then.
        """
        book_id = self._ingest_jobs.get(job_id)
        if book_id is None:
            return
        if job_state in ("failed", "cancelled", "quota_exhausted"):
            self._failed_ingests.add(book_id)
            return
        if job_state != "completed":
            return
        self._failed_ingests.discard(book_id)
        if job_id in self._counted_jobs:
            return
        self._counted_jobs.add(job_id)
        self.ingestions_since_verdict += 1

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

    def _record(self, args: dict) -> dict:
        verdict = str(args["verdict"])
        if verdict not in _VERDICTS:
            return {"error": f"verdict must be one of {', '.join(_VERDICTS)}"}
        # Normalised the same way `_log_unanswered` already normalises its own
        # input, and checked before anything below reads `text`: an empty or
        # whitespace-only question would otherwise create a curriculum row
        # that stays open forever (never answerable) and, once `run_episode`
        # bootstraps onto it, permanently disables the `end_episode` gate —
        # `assign_question("")` is a no-op since `question_text` starts
        # falsy, and `if self.question_text and ...` is falsy for "".
        text = " ".join(str(args["question"]).split())
        if not text:
            return {"error": "the question needs actual text — an empty or "
                             "whitespace-only string cannot be recorded or "
                             "assigned as the episode's question."}
        already_probed = self.state.find_question(text)
        # Case-insensitive on purpose: a paraphrase that only differs in case
        # (whitespace is already collapsed above, for both this text and
        # whatever produced `self.question_text`) must still be recognised as
        # the SAME question — see `_normalised`.
        is_episode_question = bool(self.question_text) and \
            _normalised(text) == _normalised(self.question_text)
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
        if _normalised(text) == _normalised(self.question_text):
            if verdict == "answered":
                self.question_answered = True
            elif is_episode_question and already_probed is not None:
                self.cycles += 1
                if self.cycles >= MAX_CYCLES:
                    self._log_unanswered(text)
            self.ingestions_since_verdict = 0
        return {"question_id": question_id, "verdict": verdict}

    def _question_id(self, text: str, language: str, kind: str) -> int:
        existing = self.state.find_question(text)
        if existing is not None:
            return existing
        return self.state.add_question(text, language, kind)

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


def _term_note(asked: str, winner: str, tried: list[str]) -> str:
    """What to tell the model after its question found nothing.

    An empty result on its own teaches it nothing, so it asks the next
    question the same way. This is the only place the rule is stated to the
    model as prose — everywhere else it is a guard.
    """
    rule = ("Gutendex matches author, title and subject words literally, "
            "not questions.")
    if winner != asked:
        return (f"{asked!r} matched nothing. {rule} These candidates came "
                f"from the term {winner!r} — search with terms, not sentences.")
    if tried:
        terms = ", ".join(repr(term) for term in tried)
        return (f"nothing matched {asked!r}, nor {terms}. {rule} Try a single "
                f"author name or a subject.")
    return (f"nothing matched {asked!r}. {rule} Try a single author name or "
            f"a subject.")


def _not_discovered(book_id: int) -> str:
    return (f"book {book_id} did not come from a discover call in this "
            f"session. Call discover first and use an id it returned.")


def _dense_is_dead(dense: str) -> bool:
    """True only for a `dense` value the API itself calls dead.

    `_dense_of` in `presentation/api/routers/books.py` can return `"ok"`,
    `"DEAD"`, the sample shape `"N/M"` (N zero vectors found among M
    sampled), `"unknown"` (the sample itself failed, e.g. Qdrant
    unreachable) or `"empty"` (nothing sampled yet, e.g. mid-ingest). Only
    `"DEAD"` and an `N/M` reading with N > 0 are evidence of corruption —
    `"unknown"` and `"empty"` are explicitly documented there as
    inconclusive, not corrupt. Everything this function does not recognize
    is treated the same way: not dead, so an unrecognized reading refuses a
    delete rather than licensing one.
    """
    if dense == "DEAD":
        return True
    zero_count, sep, sampled = dense.partition("/")
    if sep and zero_count.isdigit() and sampled.isdigit():
        return int(zero_count) > 0
    return False


def _dense_description(dense: str) -> str:
    """The word used in `delete_book`'s refusal message.

    "healthy" only for a reading that positively confirms no corruption —
    `"ok"`, or an `"N/M"` sample with `N == 0`. `"unknown"` and `"empty"` are
    not dead (see `_dense_is_dead`) but they are not evidence of health
    either — the check itself was inconclusive, so calling that "healthy"
    would overstate what was actually confirmed.
    """
    if dense == "ok":
        return "healthy"
    zero_count, sep, sampled = dense.partition("/")
    if sep and zero_count.isdigit() and sampled.isdigit() and int(zero_count) == 0:
        return "healthy"
    return "not confirmed dead"


def _coerce_int(value: object) -> int | None:
    """Best-effort int for a model-supplied argument. `None` for anything
    that is not one, rather than raising — a 9B model may hand back a whole
    object (`{"id": 2680, "title": ...}`) where a bare id was asked for."""
    if value is None:
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _coerce_str(value: object) -> str | None:
    """As `_coerce_int`, but for the path argument — a dict or list is not a
    path, so it becomes `None` rather than a stringified blob."""
    if value is None or isinstance(value, (dict, list)):
        return None
    return str(value)


def _summarise(result: dict, limit: int = 160) -> str:
    """One line per decision — the audit trail stays readable after two days."""
    if "error" in result:
        return f"error: {result['error']}"[:limit]
    for key in ("passages", "candidates", "books"):
        if key in result:
            return f"{len(result[key])} {key}"
    text = json.dumps(result, ensure_ascii=False)
    return text[:limit]
