"""ProjectMind with a fake source and writer: who a claim is spoken by, and a
Neo4j outage surfacing as the job's failure."""
from __future__ import annotations

import pytest
from neo4j.exceptions import ServiceUnavailable

from application.thoughts.project_mind import ProjectMind
from domain.thoughts.mind import author_name


def _claim(id: int, speaker: str, name: str = "", book_id: int = 11) -> dict:
    return {"id": id, "book_id": book_id, "path": "1.p1",
            "fragment_key": f"{book_id}:1.p1", "text_pt": "t", "stance": "asserts",
            "speaker": speaker, "speaker_name": name, "quote": "q"}


class Source:
    def __init__(self, claims):
        self.claims = claims
        self.calls = []

    def snapshot(self):
        self.calls.append("snapshot")
        return {"concepts": [], "concept_links": [],
                "authors": [{"key": "immanuel kant", "name": "Immanuel Kant"},
                            {"key": "jane roe", "name": "Jane Roe"}],
                "wrote": [{"author_key": "immanuel kant", "book_id": 11},
                          {"author_key": "jane roe", "book_id": 11}],
                "claims": self.claims, "discusses": [], "about": [],
                "relations": []}


class Writer:
    def __init__(self, error=None):
        self.error = error
        self.snapshot = None

    def replace_mind(self, snapshot):
        if self.error:
            raise self.error
        self.snapshot = snapshot
        return {"claims": len(snapshot["claims"])}


def test_spoken_by_rules() -> None:
    claims = [_claim(1, "author", "Kant"), _claim(2, "quoted", "Zeno"),
              _claim(3, "character", "Socrates"), _claim(4, "editor", ""),
              _claim(5, "translator", "J. Doe")]
    writer = Writer()
    out = ProjectMind(source=Source(claims), writer=writer)()
    spoken = sorted((s["claim_id"], s["author_key"])
                    for s in writer.snapshot["spoken_by"])
    assert spoken == [(1, "immanuel kant"), (1, "jane roe"), (2, "zeno"),
                      (5, "j doe")]
    keys = {a["key"]: a["name"] for a in writer.snapshot["authors"]}
    assert keys["zeno"] == "Zeno" and keys["j doe"] == "J. Doe"
    assert len(keys) == 4 and out["claims"] == 5


def test_a_quoted_book_author_is_one_node() -> None:
    writer = Writer()
    ProjectMind(source=Source([_claim(1, "quoted", "Immanuel Kant")]), writer=writer)()
    assert [a["key"] for a in writer.snapshot["authors"]].count("immanuel kant") == 1
    assert writer.snapshot["spoken_by"] == [{"claim_id": 1, "author_key": "immanuel kant"}]


def test_project_fails_cleanly_without_neo4j() -> None:
    source = Source([_claim(1, "author")])
    with pytest.raises(ServiceUnavailable):
        ProjectMind(source=source, writer=Writer(ServiceUnavailable("down")))()
    assert source.calls == ["snapshot"]


@pytest.mark.parametrize("raw, shown", [
    ("Kant, Immanuel", "Immanuel Kant"),
    ("Meiklejohn, J. M. D. (John Miller Dow)", "J. M. D. Meiklejohn"),
    ("Plato", "Plato"),
    ("  Zeno ", "Zeno"),
])
def test_author_name_reads_the_catalogue_form(raw, shown) -> None:
    assert author_name(raw) == shown


def test_holder_groups_like_spoken_by() -> None:
    from domain.thoughts.mind import holder
    authors = ["Henri Bergson"]
    assert holder("author", "Bergson", authors) == "Henri Bergson"
    assert holder("character", "Socrates", authors) == "Henri Bergson"
    assert holder("quoted", "Zeno", authors) == "Zeno"
    assert holder("editor", "", authors) == "unnamed editor"
    assert holder("author", "", []) == "unknown author"


def test_same_thinker_matches_a_surname_but_not_the_unnamed() -> None:
    from domain.thoughts.mind import same_thinker
    assert same_thinker("Jonathan Edwards", "Edwards")
    assert same_thinker("William James", "William James")
    assert not same_thinker("William James", "Chapman Cohen")
    assert not same_thinker("unnamed quoted", "unnamed quoted")
    assert not same_thinker("unknown author", "unknown author")


class NamedSource(Source):
    def __init__(self, claims, authors, wrote):
        super().__init__(claims)
        self.authors, self.wrote = authors, wrote

    def snapshot(self):
        snapshot = super().snapshot()
        snapshot["authors"], snapshot["wrote"] = self.authors, self.wrote
        return snapshot


def test_spoken_by_unifies_name_variants() -> None:
    claims = [_claim(1, "quoted", "Friedrich Nietzsche", book_id=56852),
              _claim(2, "quoted", "Friedrich Wilhelm Nietzsche", book_id=56852),
              _claim(3, "author", "", book_id=4363)]
    authors = [{"key": "friedrich wilhelm nietzsche",
                "name": author_name("Nietzsche, Friedrich Wilhelm")}]
    wrote = [{"author_key": "friedrich wilhelm nietzsche", "book_id": 4363}]
    writer = Writer()
    ProjectMind(source=NamedSource(claims, authors, wrote), writer=writer)()
    assert writer.snapshot["spoken_by"] == [
        {"claim_id": 1, "author_key": "friedrich wilhelm nietzsche"},
        {"claim_id": 2, "author_key": "friedrich wilhelm nietzsche"},
        {"claim_id": 3, "author_key": "friedrich wilhelm nietzsche"}]
    keys = [a["key"] for a in writer.snapshot["authors"]]
    assert "friedrich nietzsche" not in keys
    assert keys.count("friedrich wilhelm nietzsche") == 1


def test_ambiguous_and_compound_speakers_stay_separate_nodes() -> None:
    names = ["Mill", "John Stuart Mill", "James Mill", "Volkmann e Fechner",
             "Gustav Fechner"]
    claims = [_claim(i, "quoted", name) for i, name in enumerate(names, 1)]
    writer = Writer()
    ProjectMind(source=NamedSource(claims, [], []), writer=writer)()
    keys = {a["key"] for a in writer.snapshot["authors"]}
    assert {"mill", "john stuart mill", "james mill", "volkmann e fechner",
            "gustav fechner"} <= keys
    assert len({s["author_key"] for s in writer.snapshot["spoken_by"]}) == 5
