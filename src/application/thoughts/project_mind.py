"""Use case: project concepts, claims, authors and relations into the graph.

Postgres is the truth; the graph is derived. Every run reads one snapshot of
the annotation tables and replaces the version's Concept, Claim and Author
nodes with it, so projecting twice gives the same graph. Structure and
ECHOES are left as they are. A graph outage surfaces as the job's failure;
nothing is written to Postgres.
"""
from __future__ import annotations

from collections import Counter

from domain.thoughts.mind import NAMED_SPEAKERS, author_name, spoken_by, unify_names
from domain.thoughts.ports import MindSource, MindWriter
from shared.contracts.progress import NullProgress, ProgressReporter

_STAGE_LABEL = "1/1 project mind"


class ProjectMind:
    def __init__(self, source: MindSource, writer: MindWriter,
                 progress: ProgressReporter | None = None,
                 own_stages: bool = True) -> None:
        self.source = source
        self.writer = writer
        self.progress = progress if progress is not None else NullProgress()
        # False inside the graph rebuild, whose handler opened the stage.
        self.own_stages = own_stages

    def __call__(self) -> dict:
        if self.own_stages:
            self.progress.plan([_STAGE_LABEL])
            self.progress.begin_stage(_STAGE_LABEL)
        try:
            self.progress.detail("reading concepts, claims and relations")
            snapshot = dict(self.source.snapshot())
            # One name per person, from the snapshot already read: the
            # catalogue's authors win over the variants the claims carry.
            counts = Counter(author_name(c["speaker_name"]) for c in snapshot["claims"]
                             if c["speaker"] in NAMED_SPEAKERS
                             and (c["speaker_name"] or "").strip())
            aliases = unify_names(dict(counts),
                                  preferred={a["name"] for a in snapshot["authors"]})
            authors, edges = spoken_by(snapshot["claims"], snapshot["wrote"],
                                       snapshot["authors"], aliases)
            snapshot["authors"], snapshot["spoken_by"] = authors, edges
            self.progress.detail("writing the mind into the graph")
            return self.writer.replace_mind(snapshot)
        finally:
            if self.own_stages:
                self.progress.end_stage()
