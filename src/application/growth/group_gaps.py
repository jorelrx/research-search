"""Group bad searches into gaps by the embedding of the question."""
from __future__ import annotations

from dataclasses import dataclass, field

from application.growth.partial import keeps_partial
from domain.growth.gaps import GapCentroid, merged_centroid, nearest_gap
from domain.growth.ports import GapStore, QuestionEncoder, SearchLog
from domain.growth.records import SearchRecord
from shared.contracts.progress import NullProgress, ProgressReporter


@dataclass
class GroupGaps:
    """Never opens a stage: the cycle that calls it owns the numbering."""

    log: SearchLog
    gaps: GapStore
    encoder: QuestionEncoder
    progress: ProgressReporter = field(default_factory=NullProgress)

    def place(self, record: SearchRecord, min_score: float, origin: str = "demand") -> str:
        """Put one search in the nearest gap or open one; reads the centroids now.

        Only traffic reopens a `stuck` gap (spec 6.4): an invented question
        never lands on one, so the inventor's guesses cannot reset its book
        attempts."""
        vector = self.encoder.dense(record.question)
        centroids = self.gaps.open_centroids()
        if origin == "invented":
            centroids = [g for g in centroids if g.state != "stuck"]
        gap_id = nearest_gap(vector, centroids, min_score)
        if gap_id is None:
            self.gaps.create(record.id, record.question, vector, origin=origin)
            return "created"
        gap = next(g for g in centroids if g.id == gap_id)
        moved = merged_centroid(gap.centroid, gap.size, vector)
        self.gaps.attach(gap_id, record.id, moved, gap.size + 1)
        return "assigned"

    def __call__(self, min_score: float) -> dict:
        records = self.log.bad_unassigned()
        # Kept in memory: a gap opened in this run is a candidate for the next record.
        centroids = {g.id: g for g in self.gaps.open_centroids()}
        self.progress.set_total(len(records))
        # `opened`/`reopened`, the ids the diary reads: gaps this run opened,
        # and stuck gaps it reopened.
        out: dict = {"assigned": 0, "created": 0, "opened": [], "reopened": []}
        # A cancellation carries the gaps already written.
        with keeps_partial(out):
            for record in records:
                self.progress.detail(record.question[:60])
                vector = self.encoder.dense(record.question)
                gap_id = nearest_gap(vector, list(centroids.values()), min_score)
                if gap_id is None:
                    new_id = self.gaps.create(record.id, record.question, vector,
                                              origin="demand")
                    centroids[new_id] = GapCentroid(new_id, list(vector), 1)
                    out["created"] += 1
                    out["opened"].append(new_id)
                else:
                    gap = centroids[gap_id]
                    moved = merged_centroid(gap.centroid, gap.size, vector)
                    if self.gaps.attach(gap_id, record.id, moved, gap.size + 1) \
                            and gap_id not in out["reopened"]:
                        out["reopened"].append(gap_id)
                    centroids[gap_id] = GapCentroid(gap_id, moved, gap.size + 1)
                    out["assigned"] += 1
                self.progress.advance()
        return out
