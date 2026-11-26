"""`unify_names`: one name per person among the speakers of the claims.

Derived from what Postgres already holds, so it is a pure function, not a
table of aliases: a new name the annotation brings is unified on the next
read. What no rule of form can join ("Plato" and "Platão") stays apart, and
so does anything ambiguous.
"""
from __future__ import annotations

from domain.thoughts.mind import unify_names


def test_middle_names_join_and_the_catalogue_wins() -> None:
    counts = {"Friedrich Nietzsche": 607, "Friedrich Wilhelm Nietzsche": 168}
    preferred = unify_names(counts, preferred={"Friedrich Wilhelm Nietzsche"})
    assert preferred == {"Friedrich Nietzsche": "Friedrich Wilhelm Nietzsche",
                         "Friedrich Wilhelm Nietzsche": "Friedrich Wilhelm Nietzsche"}
    plain = unify_names(counts)
    assert set(plain.values()) == {"Friedrich Nietzsche"}


def test_fechner_forms_become_one() -> None:
    counts = {"Fechner": 21, "Gustav Theodor Fechner": 8, "Gustav Fechner": 7,
              "G. T. Fechner": 2}
    assert unify_names(counts) == dict.fromkeys(counts, "Gustav Fechner")


def test_surname_joins_the_only_full_name() -> None:
    aliases = unify_names({"Jonathan Edwards": 236, "Edwards": 20, "Wilhelm Wundt": 36,
                           "Wundt": 50, "Helmholtz": 4})
    assert aliases["Edwards"] == "Jonathan Edwards"
    assert aliases["Wundt"] == "Wilhelm Wundt"
    assert aliases["Wilhelm Wundt"] == "Wilhelm Wundt"
    assert aliases["Helmholtz"] == "Helmholtz"


def test_surname_joins_a_name_known_only_from_the_catalogue() -> None:
    aliases = unify_names({"Edwards": 20}, preferred={"Jonathan Edwards"})
    assert aliases["Edwards"] == "Jonathan Edwards"
    assert aliases["Jonathan Edwards"] == "Jonathan Edwards"


def test_accents_and_case_are_one_name() -> None:
    assert unify_names({"Sócrates": 2023, "Socrates": 3}) == {
        "Sócrates": "Sócrates", "Socrates": "Sócrates"}


def test_compound_and_ambiguous_names_stay_apart() -> None:
    aliases = unify_names({"Volkmann e Fechner": 3, "Gustav Fechner": 7, "Mill": 5,
                           "John Stuart Mill": 40, "James Mill": 6, "J. Mill": 2,
                           "Kant & Hume": 1, "Kant; Hume": 1})
    assert aliases["Volkmann e Fechner"] == "Volkmann e Fechner"
    assert aliases["Gustav Fechner"] == "Gustav Fechner"
    assert aliases["Mill"] == "Mill"
    assert aliases["J. Mill"] == "J. Mill"
    assert aliases["John Stuart Mill"] == "John Stuart Mill"
    assert aliases["James Mill"] == "James Mill"
    assert aliases["Kant & Hume"] == "Kant & Hume"
    assert aliases["Kant; Hume"] == "Kant; Hume"


def test_an_initial_e_is_not_a_conjunction() -> None:
    aliases = unify_names({"E. Mach": 2, "Ernst Mach": 9})
    assert aliases["E. Mach"] == "Ernst Mach"


def test_a_description_does_not_absorb_the_name_it_mentions() -> None:
    # Live 1.1.0 names (whole-branch review): a one-word name must not be
    # swallowed by a descriptive group that ends in it.
    aliases = unify_names({"Platão": 32, "Primeiros discípulos de Platão": 1,
                           "Homero": 7, "Elogiadores de Homero": 1})
    assert aliases["Platão"] == "Platão"
    assert aliases["Homero"] == "Homero"
    assert aliases["Primeiros discípulos de Platão"] == "Primeiros discípulos de Platão"
    assert aliases["Elogiadores de Homero"] == "Elogiadores de Homero"


def test_a_short_name_does_not_bridge_two_people() -> None:
    aliases = unify_names({"Johann Sebastian Bach": 5, "Johann Christian Bach": 4,
                           "Johann Bach": 1, "Bach": 2})
    assert len(set(aliases.values())) == 4
    assert aliases == {n: n for n in aliases}
