"""Group bad searches into gaps by the embedding of the question."""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.growth.gaps import GapCentroid, merged_centroid, nearest_gap
from domain.growth.ports import GapStore, QuestionEncoder, SearchLog
from shared.contracts.progress import NullProgress, ProgressReporter


@dataclass
class GroupGaps:
    """Never opens a stage: the cycle that calls it owns the numbering."""

    log: SearchLog
    gaps: GapStore
    encoder: QuestionEncoder
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, min_score: float) -> dict:
        records = self.log.bad_unassigned()
        # Kept in memory: a gap opened in this run is a candidate for the next record.
        centroids = {g.id: g for g in self.gaps.open_centroids()}
        self.progress.set_total(len(records))
        assigned = created = 0
        for record in records:
            self.progress.detail(record.question[:60])
            vector = self.encoder.dense(record.question)
            gap_id = nearest_gap(vector, list(centroids.values()), min_score)
            if gap_id is None:
                new_id = self.gaps.create(record.id, record.question, vector)
                centroids[new_id] = GapCentroid(new_id, list(vector), 1)
                created += 1
            else:
                gap = centroids[gap_id]
                moved = merged_centroid(gap.centroid, gap.size, vector)
                self.gaps.attach(gap_id, record.id, moved, gap.size + 1)
                centroids[gap_id] = GapCentroid(gap_id, moved, gap.size + 1)
                assigned += 1
            self.progress.advance()
        return {"assigned": assigned, "created": created}
