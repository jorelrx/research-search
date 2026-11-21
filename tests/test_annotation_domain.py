from domain.annotation.anchor import anchored, concept_key, text_sha
from domain.annotation.drafts import ANNOTATED_ROLES, SPEAKERS, STANCES


def test_anchor_normalisation_cases():
    assert anchored("the will is “obstructed”", '…when the will is "obstructed"…')
    assert anchored("a  long\nquote here", "a long quote here")
    assert anchored("Duration — real", "duration - real")
    assert not anchored("not in text at all", "some other text entirely")
    assert not anchored("two words", "two words")


def test_concept_key():
    assert concept_key("Free-Will") == concept_key(" free  will ") == "free will"
    assert concept_key("Liberdade é Ação") == "liberdade e acao"


def test_text_sha_is_stable():
    assert text_sha("abc") == text_sha("abc")
    assert text_sha("abc") != text_sha("abc ")


def test_vocabularies():
    assert STANCES == ("asserts", "rejects", "reports", "hypothesis", "reductio", "example")
    assert SPEAKERS == ("author", "editor", "translator", "quoted", "character")
    assert "title_page" not in ANNOTATED_ROLES
    assert "content" in ANNOTATED_ROLES
