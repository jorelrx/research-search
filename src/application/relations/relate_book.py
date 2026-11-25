"""Use case: relate the claims of one book to those of books it echoes.

Candidates are the book's echo edges with `score >= min_echo`, between books
with no author in common, whose fragments carry claims sharing a concept.
They go to the `RelationJudge` in batches, and every relation it returns is
checked by code before it is written: the relation must be in `RELATIONS`,
its two claims must belong to the pair, one on each side (either order: the
direction of `refines`/`answers` is the judge's call), they must share a
concept, they must not be held by the same thinker (a book quoting the
other's author), and each quote must be anchored in the text of its own
claim's fragment. Everything else is dropped and counted in `relations_rejected`.

A pair the judge answers with no relation is `ok` with zero relations: "they
do not relate" is an answer. Resumable: a pair already judged `ok` under the
same prompt with the same claims (fingerprint) is skipped; a reannotation
changes the claim ids, so the pair is judged again.
"""
from __future__ import annotations

from domain.annotation.anchor import anchored
from domain.relations.drafts import (
    RELATIONS, PairInput, RelationDraft, claims_fingerprint, pair_key,
    shared_concepts,
)
from domain.relations.ports import RelationJudge, RelationStore
from domain.thoughts.echo import book_of
from domain.thoughts.mind import author_name, holder, same_thinker
from domain.thoughts.ports import EchoReader
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

_STAGE_LABEL = "1/1 relate"
_MAX_FAILED_BATCHES_IN_A_ROW = 3


class RelateBook:
    def __init__(self, echoes: EchoReader, store: RelationStore,
                 judge: RelationJudge, min_echo: float = 0.65,
                 batch_max: int = 4, batch_words: int = 2400,
                 progress: ProgressReporter | None = None,
                 own_stages: bool = True) -> None:
        self.echoes = echoes
        self.store = store
        self.judge = judge
        self.min_echo = min_echo
        self.batch_max = batch_max
        self.batch_words = batch_words
        self.progress = progress if progress is not None else NullProgress()
        # False inside the backfill, whose handler opened the stage.
        self.own_stages = own_stages

    def candidates(self, book_id: int, min_echo: float) -> list[PairInput]:
        """The pairs worth judging, without calling the judge: echo edges at
        or above `min_echo`, books with no author in common, and claims on
        the two sides that share a concept. Sorted best echo first."""
        overlap: dict[int, bool] = {}
        seen: set[str] = set()
        pairs: list[PairInput] = []
        for edge in self.echoes.pairs_for_book(book_id, min_echo):
            if edge.score < min_echo:
                continue
            src, dst = edge.src_key, edge.dst_key
            if book_of(src) > book_of(dst):
                src, dst = dst, src
            a_book, b_book = book_of(src), book_of(dst)
            if a_book == b_book:
                continue
            other = b_book if a_book == book_id else a_book
            if other not in overlap:
                overlap[other] = self.store.authors_overlap(a_book, b_book)
            if overlap[other]:
                continue
            a = self.store.sides(a_book, src.split(":", 1)[1])
            b = self.store.sides(b_book, dst.split(":", 1)[1])
            if a is None or b is None:
                continue
            shared = shared_concepts(a, b)
            if not shared:
                continue
            key = pair_key(a, b)
            if key in seen:
                continue
            seen.add(key)
            pairs.append(PairInput(key=key, a=a, b=b, echo_score=edge.score,
                                   shared_concepts=shared))
        pairs.sort(key=lambda p: (-p.echo_score, p.key))
        return pairs

    def __call__(self, book_id: int, force: bool = False) -> dict:
        """Returns the run's counters. `anchor_rate` is accepted / (accepted +
        rejected) relations, None when the judge proposed none."""
        candidates = self.candidates(book_id, self.min_echo)
        prints = {p.key: claims_fingerprint(p.a, p.b) for p in candidates}
        done = {} if force else self.store.done(self.judge.prompt_version)
        pending = [p for p in candidates if done.get(p.key) != prints[p.key]]

        counters = {"book_id": book_id, "candidates": len(candidates),
                    "skipped": len(candidates) - len(pending), "judged": 0,
                    "failed": 0, "relations": 0, "relations_rejected": 0,
                    "anchor_rate": None}
        if not pending:
            return counters

        run_id = self.store.start_run(
            book_id, self.judge.provider, self.judge.model,
            self.judge.prompt_version, len(pending))
        status, error = "completed", None
        try:
            if self.own_stages:
                self.progress.plan([_STAGE_LABEL])
                self.progress.begin_stage(_STAGE_LABEL, total=len(pending))
            else:
                self.progress.set_total(len(pending))
            failed_in_a_row = 0
            for batch in self._batches(pending):
                self.progress.detail(f"{batch[0].key} .. {batch[-1].key}")
                try:
                    judgements = self.judge.judge(batch)
                except (AnnotatorUnavailable, JobCancelled):
                    raise
                except Exception as exc:  # noqa: BLE001 - one bad batch must not stop the book
                    for pair in batch:
                        self.store.mark_failed(run_id, pair.key, prints[pair.key],
                                               str(exc))
                    counters["failed"] += len(batch)
                    failure = exc
                else:
                    matched = self._store_batch(run_id, batch, prints,
                                                judgements, counters)
                    failure = None if matched else "no judgement returned"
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
            total = counters["relations"] + counters["relations_rejected"]
            counters["anchor_rate"] = counters["relations"] / total if total else None
            self.store.finish_run(run_id, status, _run_counters(counters), error)
            if self.own_stages:
                self.progress.end_stage()
        return counters

    def _store_batch(self, run_id, batch, prints, judgements, counters) -> int:
        """Gate and write one batch. Returns how many of its pairs the answer
        named."""
        by_key = {p.key: p for p in batch}
        seen: set[str] = set()
        for judgement in judgements:
            pair = by_key.get(judgement.pair_key)
            if pair is None or judgement.pair_key in seen:
                continue
            seen.add(judgement.pair_key)
            kept: list[RelationDraft] = []
            keys: set[tuple[int, int, str]] = set()
            for draft in judgement.relations:
                ident = (draft.claim_a, draft.claim_b, draft.relation)
                if _accepted(draft, pair) and ident not in keys:
                    keys.add(ident)
                    kept.append(draft)
                else:
                    counters["relations_rejected"] += 1
            self.store.save_pair(run_id, pair, prints[pair.key], kept)
            counters["judged"] += 1
            counters["relations"] += len(kept)
        for pair in batch:
            if pair.key not in seen:
                self.store.mark_failed(run_id, pair.key, prints[pair.key],
                                       "no judgement returned")
                counters["failed"] += 1
        return len(seen)

    def _batches(self, pending):
        """At most `batch_max` pairs or `batch_words` words of text (both
        sides); a pair larger than the word limit goes alone."""
        batch, words = [], 0
        for pair in pending:
            size = len(pair.a.text.split()) + len(pair.b.text.split())
            if batch and (words + size > self.batch_words
                          or len(batch) >= self.batch_max):
                yield batch
                batch, words = [], 0
            batch.append(pair)
            words += size
        if batch:
            yield batch


def _accepted(draft: RelationDraft, pair: PairInput) -> bool:
    if draft.relation not in RELATIONS:
        return False
    sides = {c.id: (pair.a, c) for c in pair.a.claims}
    sides.update({c.id: (pair.b, c) for c in pair.b.claims})
    first, second = sides.get(draft.claim_a), sides.get(draft.claim_b)
    if first is None or second is None or first[0] is second[0]:
        return False
    (side_a, claim_a), (side_b, claim_b) = first, second
    if not claim_a.concept_ids & claim_b.concept_ids:
        return False
    # A book quoting the other book's author: the same thinker on both
    # sides is not a debate between authors.
    if same_thinker(_holder(claim_a, side_a), _holder(claim_b, side_b)):
        return False
    return (isinstance(draft.quote_a, str) and isinstance(draft.quote_b, str)
            and anchored(draft.quote_a, side_a.text)
            and anchored(draft.quote_b, side_b.text))


def _holder(claim, side) -> str:
    return holder(claim.speaker, claim.speaker_name,
                  [author_name(a) for a in side.authors])


def _run_counters(counters: dict) -> dict:
    """The run row names its counters after its columns."""
    return {**counters,
            "pairs_done": counters["judged"],
            "pairs_failed": counters["failed"],
            "relations_kept": counters["relations"]}
