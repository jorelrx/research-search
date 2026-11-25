"""The mind projected into the graph: who a claim is spoken by. Stdlib only.

`Author.key` is `concept_key` of the author's name as people write it
("Immanuel Kant"), so a book author and the same person quoted in another
book land on one node.
"""
from __future__ import annotations

import re

from domain.annotation.anchor import concept_key

# Speakers whose `speaker_name` names a person worth a node. `author` goes to
# the book's own authors; `character` stays a property of the claim.
NAMED_SPEAKERS = ("editor", "translator", "quoted")


def author_name(raw: str) -> str:
    """Catalogue form to reading form: "Kant, Immanuel" -> "Immanuel Kant".
    A parenthetical expansion ("J. M. D. (John Miller Dow)") is dropped."""
    name = re.sub(r"\([^)]*\)", "", raw).strip()
    if name.count(",") == 1:
        last, first = (part.strip() for part in name.split(","))
        name = f"{first} {last}" if first else last
    return " ".join(name.split())


def spoken_by(claims: list[dict], wrote: list[dict],
              authors: list[dict]) -> tuple[list[dict], list[dict]]:
    """Returns (authors, spoken_by edges).

    `author` claims link to every author of their book; `editor`,
    `translator` and `quoted` link to `speaker_name` when it is not blank
    (adding an Author node for it if none exists); `character` links to
    nobody. Both lists are sorted, so two runs over one database agree."""
    by_key = {a["key"]: a for a in authors}
    book_authors: dict[int, list[str]] = {}
    for row in wrote:
        book_authors.setdefault(row["book_id"], []).append(row["author_key"])
    edges: set[tuple[int, str]] = set()
    for claim in claims:
        if claim["speaker"] == "author":
            for key in book_authors.get(claim["book_id"], ()):
                edges.add((claim["id"], key))
        elif claim["speaker"] in NAMED_SPEAKERS and (claim["speaker_name"] or "").strip():
            name = author_name(claim["speaker_name"])
            key = concept_key(name)
            if not key:
                continue
            by_key.setdefault(key, {"key": key, "name": name})
            edges.add((claim["id"], key))
    return (sorted(by_key.values(), key=lambda a: a["key"]),
            [{"claim_id": c, "author_key": k} for c, k in sorted(edges)])


def holder(speaker: str, speaker_name: str, book_authors: list[str]) -> str:
    """Who a claim's position belongs to, for reading by position.

    The `SPOKEN_BY` rule with one addition: a `character` is grouped under
    the book's author (the speaker stays on the claim), and a named speaker
    with no name under "unnamed <speaker>" rather than under the author."""
    if speaker in NAMED_SPEAKERS:
        name = author_name(speaker_name or "")
        return name if concept_key(name) else f"unnamed {speaker}"
    return "; ".join(book_authors) or "unknown author"


def same_thinker(a: str, b: str) -> bool:
    """True when two holders (from `holder`) name the same person: equal
    names, or one name's words inside the other's ("Edwards" and "Jonathan
    Edwards"). "unnamed ..." and "unknown ..." name nobody, so never match."""
    keys = []
    for name in (a, b):
        if name.startswith(("unnamed ", "unknown ")):
            return False
        words = set(concept_key(name).split())
        if not words:
            return False
        keys.append(words)
    return keys[0] <= keys[1] or keys[1] <= keys[0]
