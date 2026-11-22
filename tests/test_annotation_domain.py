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


def test_claim_limit_grows_with_the_fragment():
    from domain.annotation.drafts import claim_limit
    assert claim_limit(40) == 3
    assert claim_limit(250) == 5
    assert claim_limit(450) == 7
    assert claim_limit(700) == claim_limit(5000) == 8


def test_paraphrase_must_not_outgrow_its_quote():
    from domain.annotation.anchor import supported
    quote = "It keeps the ranks of society apart."  # 7 words
    assert supported("Ele mantém separadas as camadas da sociedade.", quote)
    # 19 words: the quote words + 12 is the floor for a short quote
    assert supported(" ".join(["palavra"] * 19), quote)
    assert not supported(" ".join(["palavra"] * 20), quote)
    long_quote = " ".join(["word"] * 20)
    assert supported(" ".join(["palavra"] * 50), long_quote)  # 2.5x
    assert not supported(" ".join(["palavra"] * 51), long_quote)
