"""The mind projected into the graph: who a claim is spoken by. Stdlib only.

`Author.key` is `concept_key` of the author's name as people write it
("Immanuel Kant"), so a book author and the same person quoted in another
book land on one node.
"""
from __future__ import annotations

import re
from typing import Iterable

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


_CONJUNCTIONS = {"e", "and", "und"}


def _is_compound(name: str, words: list[str]) -> bool:
    """Two people in one name ("Volkmann e Fechner", "Kant & Hume"). A
    conjunction counts only between two words: "E. Mach" is an initial."""
    return "&" in name or ";" in name or any(w in _CONJUNCTIONS for w in words[1:-1])


# Lower-case words that belong inside a person's name ("Leonardo da Vinci").
_PARTICLES = {"de", "da", "do", "dos", "das", "di", "del", "della", "von", "van",
              "der", "den", "du", "la", "le", "y", "e", "and", "und"}


def _is_description(name: str) -> bool:
    """"Primeiros discípulos de Platão": a lower-case word that is not a name
    particle marks a description of people, not a person's name."""
    for word in name.split():
        bare = word.strip(".,;:'\"()")
        if bare and bare[0].isalpha() and bare[0].islower() and bare.lower() not in _PARTICLES:
            return True
    return False


def _is_initials(words: list[str]) -> bool:
    return len(words) >= 2 and all(len(w) == 1 for w in words[:-1])


def unify_names(counts: dict[str, int],
                preferred: Iterable[str] = ()) -> dict[str, str]:
    """Name -> canonical name, for every name of the universe: the names in
    `counts` (reading form -> how many claims) plus `preferred` (the
    catalogue's authors, count 0 when no claim uses them).

    1. a name of two people points to itself and joins nothing;
    2. the same `concept_key` is one group ("Sócrates", "Socrates");
    3. names of 2+ words with the same first and last word, one's words
       inside the other's, are one group (middle names);
    4. initials ("G. T. Fechner") join the only group with the same last
       word and a member whose first word starts with the first initial;
    5. a one-word name joins the only group whose last word it is, when that
       group holds a catalogue author or at least half as many claims;
    6. the canonical name is a `preferred` one (the most frequent of them),
       else the 2+-word name of fewest words (then most claims, then
       alphabetical), else the most frequent.

    A description of people ("Primeiros discípulos de Platão": a lower-case
    word that is not a name particle) joins nothing in rules 3-5, and a short
    name inside two names that are not inside each other joins neither.
    Anything ambiguous (two candidate groups) stays itself."""
    preferred = set(preferred)
    universe = dict(counts)
    for name in preferred:
        universe.setdefault(name, 0)
    words = {n: concept_key(n).split() for n in universe}
    parent = {n: n for n in universe}

    def find(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    def join(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    names = sorted(n for n in universe if words[n] and not _is_compound(n, words[n]))
    described = {n for n in names if _is_description(n)}
    by_key: dict[str, str] = {}
    for n in names:                                           # 2. same key
        key = " ".join(words[n])
        if key in by_key:
            join(n, by_key[key])
        else:
            by_key[key] = n
    full = [n for n in names if len(words[n]) >= 2 and not _is_initials(words[n])
            and n not in described]

    def contains(small: str, big: str) -> bool:
        ws, wb = words[small], words[big]
        return ws[0] == wb[0] and ws[-1] == wb[-1] and set(ws) < set(wb)

    for a in full:                                            # 3. middle names
        wider = [b for b in full if contains(a, b)]
        # A short name inside two names that are not inside each other
        # ("Johann Bach": Johann Sebastian, Johann Christian) bridges two
        # people: it joins neither.
        if any(not (set(words[x]) <= set(words[y]) or set(words[y]) <= set(words[x]))
               for i, x in enumerate(wider) for y in wider[i + 1:]):
            continue
        for b in wider:
            join(a, b)

    def groups_where(test, exclude: str) -> set[str]:
        return {find(m) for m in names
                if len(words[m]) >= 2 and m not in described
                and find(m) != find(exclude) and test(m)}

    def weight(root: str) -> tuple[bool, int]:
        group = [m for m in names if find(m) == root]
        return any(m in preferred for m in group), sum(universe[m] for m in group)

    for n in names:                                           # 4. initials
        if not _is_initials(words[n]):
            continue
        last, initial = words[n][-1], words[n][0]
        found = groups_where(lambda m: not _is_initials(words[m])
                             and words[m][-1] == last
                             and words[m][0].startswith(initial), n)
        if len(found) == 1:
            join(n, found.pop())
    for n in names:                                           # 5. a surname
        if len(words[n]) != 1:
            continue
        found = groups_where(lambda m: words[m][-1] == words[n][0], n)
        if len(found) == 1:
            root = found.pop()
            catalogued, claims = weight(root)
            # A surname joins a full name the catalogue knows, or one carrying
            # at least half as many claims: a stray rare variant does not
            # absorb a well-attested name.
            if catalogued or 2 * claims >= universe[n]:
                join(n, root)

    members: dict[str, list[str]] = {}
    for n in names:
        members.setdefault(find(n), []).append(n)
    out = {n: n for n in universe}
    for group in members.values():
        chosen = [n for n in group if n in preferred]
        if chosen:
            canonical = min(chosen, key=lambda n: (-universe[n], n))
        else:
            multi = [n for n in group if len(words[n]) >= 2 and not _is_initials(words[n])]
            if multi:
                canonical = min(multi, key=lambda n: (len(words[n]), -universe[n], n))
            else:
                canonical = min(group, key=lambda n: (-universe[n], n))
        for n in group:
            out[n] = canonical
    return out


def spoken_by(claims: list[dict], wrote: list[dict], authors: list[dict],
              aliases: dict[str, str] | None = None) -> tuple[list[dict], list[dict]]:
    """Returns (authors, spoken_by edges).

    `author` claims link to every author of their book; `editor`,
    `translator` and `quoted` link to `speaker_name` when it is not blank
    (adding an Author node for it if none exists), after `aliases`
    (`unify_names`) maps the name to its canonical form; `character` links
    to nobody. Both lists are sorted, so two runs over one database agree."""
    aliases = aliases or {}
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
            name = aliases.get(name, name)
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
