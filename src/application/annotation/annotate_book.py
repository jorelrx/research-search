"""Use case: annotate one book's fragments with concepts and claims.

Fragments are selected by a global rule, sent to the `Annotator` in batches,
and every quote the model returns is checked literally against the fragment
text before anything is written: a draft whose quote is not anchored (or whose
stance/speaker is outside the vocabularies, or whose label or claim text is
blank, or whose paraphrase far outgrows its quote) is dropped and counted
in `quotes_rejected`. Three failed batches in a
row stop the book as `AnnotatorUnavailable`; a batch whose answer names none
of its fragments counts as failed. Resumable: a fragment whose `(path, text_sha)` is already
annotated under the same prompt version is skipped, and rows for paths or
texts that no longer exist are pruned first (except when the run is limited
to a list of paths).
"""
from __future__ import annotations

from domain.annotation.anchor import anchored, concept_key, supported, text_sha
from domain.annotation.drafts import (
    ANNOTATED_ROLES, SPEAKERS, STANCES, AnnotationInput, claim_limit,
)
from domain.annotation.ports import Annotator, AnnotationStore
from domain.documents.ports import FragmentReader
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

_STAGE_LABEL = "1/1 annotate"
_MAX_FAILED_BATCHES_IN_A_ROW = 3


class AnnotateBook:
    def __init__(self, fragments: FragmentReader, annotator: Annotator,
                 store: AnnotationStore, min_words: int = 40,
                 batch_words: int = 1800, batch_max: int = 6,
                 progress: ProgressReporter | None = None,
                 own_stages: bool = True) -> None:
        self.fragments = fragments
        self.annotator = annotator
        self.store = store
        self.min_words = min_words
        self.batch_words = batch_words
        self.batch_max = batch_max
        self.progress = progress if progress is not None else NullProgress()
        # False when a caller (the ingest) already opened a stage around this
        # call: then only set_total/advance/detail are reported.
        self.own_stages = own_stages

    def __call__(self, book_id: int, force: bool = False,
                 paths: list[str] | None = None) -> dict:
        """Returns the run's counters.

        `quotes_rejected` counts drafts rejected at the gate (quote not a
        string or not anchored, stance/speaker outside the vocabularies, a
        blank label or claim text, a claim text that outgrows its quote, or
        a concept label with no usable key), and
        `anchor_rate` is accepted / (accepted + rejected), None without drafts.

        `paths` restricts the run to those eligible fragments (the counters
        then speak for the selection). Nothing is pruned, since a partial
        selection says nothing about the other fragments, and the paths that
        name no eligible fragment are ignored and listed in `unknown_paths`.
        """
        eligible = [f for f in self.fragments.for_book(book_id)
                    if f.indexable and f.word_count >= self.min_words
                    and f.role in ANNOTATED_ROLES]
        eligible.sort(key=lambda f: f.global_order)
        unknown: list[str] | None = None
        if paths is not None:
            wanted = set(paths)
            unknown = sorted(wanted - {f.path for f in eligible})
            eligible = [f for f in eligible if f.path in wanted]
        shas = {f.path: text_sha(f.text) for f in eligible}

        pruned = 0 if paths is not None else self.store.prune(book_id, dict(shas))
        done = {} if force else self.store.done(book_id, self.annotator.prompt_version)
        pending = [f for f in eligible if done.get(f.path) != shas[f.path]]

        counters = {"book_id": book_id, "eligible": len(eligible),
                    "annotated": 0, "skipped": len(eligible) - len(pending),
                    "failed": 0, "concepts": 0, "claims": 0,
                    "quotes_rejected": 0, "anchor_rate": None, "pruned": pruned}
        if unknown is not None:
            counters["unknown_paths"] = unknown
        if not pending:
            return counters

        accepted = 0
        run_id = self.store.start_run(
            book_id, self.annotator.provider, self.annotator.model,
            self.annotator.prompt_version, len(pending))

        status, error = "completed", None
        try:
            # Inside the try: a reporter that raises here must still close the
            # run, or it stays `running` forever.
            if self.own_stages:
                self.progress.plan([_STAGE_LABEL])
                self.progress.begin_stage(_STAGE_LABEL, total=len(pending))
            else:
                self.progress.set_total(len(pending))
            failed_in_a_row = 0
            for batch in self._batches(pending):
                self.progress.detail(f"{batch[0].path} .. {batch[-1].path}")
                try:
                    drafts = self.annotator.annotate([_input(f) for f in batch])
                except (AnnotatorUnavailable, JobCancelled):
                    raise
                except Exception as exc:  # noqa: BLE001 - one bad batch must not stop the book
                    for f in batch:
                        self.store.mark_failed(run_id, book_id, f.path,
                                               shas[f.path], str(exc))
                    counters["failed"] += len(batch)
                    failure = exc
                else:
                    batch_accepted, matched = self._store_batch(
                        run_id, book_id, batch, shas, drafts, counters)
                    accepted += batch_accepted
                    # An answer that names no fragment of the batch is a
                    # failed batch too: otherwise a model that always answers
                    # with the wrong keys never trips the stop below.
                    failure = None if matched else "no annotation returned"
                # Per batch, so a process killed mid-book keeps its numbers.
                self.store.update_run(run_id, _run_counters(counters))
                if failure is None:
                    failed_in_a_row = 0
                else:
                    failed_in_a_row += 1
                    if failed_in_a_row >= _MAX_FAILED_BATCHES_IN_A_ROW:
                        message = (f"{failed_in_a_row} batches failed in a row; "
                                   f"last error: {failure}")
                        if isinstance(failure, Exception):
                            raise AnnotatorUnavailable(message) from failure
                        raise AnnotatorUnavailable(message)
                self.progress.advance(len(batch))
            if counters["failed"]:
                status = "partial"
        except JobCancelled as exc:
            status, error = "cancelled", str(exc)
            raise
        except BaseException as exc:
            status, error = "failed", str(exc)
            raise
        finally:
            total = accepted + counters["quotes_rejected"]
            counters["anchor_rate"] = accepted / total if total else None
            self.store.finish_run(run_id, status, _run_counters(counters), error)
            if self.own_stages:
                self.progress.end_stage()
        return counters

    def _store_batch(self, run_id, book_id, batch, shas, drafts,
                     counters) -> tuple[int, int]:
        """Gate and write one batch.

        Returns (accepted quotes, fragments of the batch the answer named)."""
        by_path = {f.path: f for f in batch}
        seen: set[str] = set()
        accepted = 0
        for draft in drafts:
            key = draft.key.strip() if isinstance(draft.key, str) else None
            fragment = by_path.get(key)
            if fragment is None or key in seen:
                continue  # a key the batch never contained (or a repeat)
            seen.add(key)
            concepts = [c for c in draft.concepts if _concept_ok(c, fragment.text)]
            claims = [c for c in draft.claims if _claim_ok(c, fragment.text)]
            kept = len(concepts) + len(claims)
            accepted += kept
            counters["quotes_rejected"] += (
                len(draft.concepts) + len(draft.claims) - kept)
            self.store.save_fragment(run_id, book_id, fragment.path,
                                     shas[fragment.path], concepts, claims)
            counters["annotated"] += 1
            counters["concepts"] += len(concepts)
            counters["claims"] += len(claims)
        for f in batch:
            if f.path not in seen:
                self.store.mark_failed(run_id, book_id, f.path, shas[f.path],
                                       "no annotation returned")
                counters["failed"] += 1
        return accepted, len(seen)

    def _batches(self, pending):
        """Consecutive fragments, closed before the word or count limit is passed.
        A fragment larger than the word limit goes alone."""
        batch, words = [], 0
        for f in pending:
            if batch and (words + f.word_count > self.batch_words
                          or len(batch) >= self.batch_max):
                yield batch
                batch, words = [], 0
            batch.append(f)
            words += f.word_count
        if batch:
            yield batch


def _quote_ok(quote, text: str) -> bool:
    return isinstance(quote, str) and anchored(quote, text)


def _filled(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _concept_ok(draft, text: str) -> bool:
    # An empty key (a label with no Latin letter or digit) would be counted as
    # kept here and then silently skipped by the store.
    return (_filled(draft.label_en) and _filled(draft.label_pt)
            and bool(concept_key(draft.label_en))
            and _quote_ok(draft.quote, text))


def _claim_ok(draft, text: str) -> bool:
    return (_filled(draft.text_pt) and draft.stance in STANCES
            and draft.speaker in SPEAKERS and _quote_ok(draft.quote, text)
            and supported(draft.text_pt, draft.quote))


def _run_counters(counters: dict) -> dict:
    """The run row names its counters after its columns."""
    return {**counters,
            "fragments_done": counters["annotated"],
            "fragments_failed": counters["failed"],
            "concepts_kept": counters["concepts"],
            "claims_kept": counters["claims"]}


def _input(f) -> AnnotationInput:
    return AnnotationInput(key=f.path, text=f.text, breadcrumb=f.breadcrumb,
                           role=f.role, voice=f.voice, language=f.language,
                           authors=tuple(f.authors),
                           max_claims=claim_limit(f.word_count))
