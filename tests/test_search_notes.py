"""Source footnotes survive the HTTP presentation boundary when requested."""
from domain.chunking.fragment import Fragment
from domain.retrieval.passage import Passage
from presentation.api.routers.search import _to_out


def test_requested_source_notes_are_delivered():
    passage = Passage(
        fragment=Fragment(book_id=11, path="1.f1", work_key="alice",
                          global_order=0, text="A passage"),
        score=1.0, notes=[{"label": "1", "text": "The source footnote"}])
    result = _to_out(passage, 120, False, False, notes=True)
    assert result.model_dump()["notes"] == passage.notes


def test_notes_are_optional_in_the_default_payload():
    passage = Passage(
        fragment=Fragment(book_id=11, path="1.f1", work_key="alice",
                          global_order=0, text="A passage"), score=1.0)
    assert _to_out(passage, 120, False, False).model_dump()["notes"] is None
