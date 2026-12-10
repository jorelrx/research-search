import pytest

from domain.growth.backlog import bad_answer_queries, dedupe, unanswered_questions
from domain.growth.gaps import (GapCentroid, cosine, merged_centroid, nearest_gap,
                                normalise_question, search_is_bad)
from domain.growth.records import PassageToJudge, passage_key, split_passage_key
from domain.growth.settings import GrowthSettings
from domain.jobs.job import JobKind


def test_normalise_question_ignores_case_width_and_spacing():
    assert normalise_question("  O que é a   ÉTICA? ") == normalise_question("o que é a ética?")


@pytest.mark.parametrize("text", [
    "O que é a ética?", "O que é a ética", "O que é a ética ?", "o que é a ética?!",
    "O que é a ética...", "O que é a ética…", "O que é a ética？ "])
def test_normalise_question_drops_trailing_sentence_punctuation(text):
    assert normalise_question(text) == "o que é a ética"


def test_normalise_question_keeps_punctuation_inside():
    assert normalise_question("Kant? Hume.") == "kant? hume"


def test_cosine_of_a_zero_vector_is_zero():
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_nearest_gap_needs_the_floor_and_breaks_ties_by_id():
    gaps = [GapCentroid(7, [1.0, 0.0], 3), GapCentroid(2, [1.0, 0.0], 1), GapCentroid(9, [0.0, 1.0], 1)]
    assert nearest_gap([1.0, 0.0], gaps, 0.8) == 2
    assert nearest_gap([0.6, 0.8], gaps, 0.9) is None


def test_merged_centroid_is_the_running_mean():
    assert merged_centroid([1.0, 0.0], 1, [0.0, 1.0]) == [0.5, 0.5]


@pytest.mark.parametrize("feedback,judgement,bad", [
    ("useful", "unserved", False), ("useless", "served", True), ("partial", None, True),
    (None, "unserved", True), (None, "partial", True), (None, "served", False), (None, None, False)])
def test_the_client_wins_over_the_judge(feedback, judgement, bad):
    assert search_is_bad(feedback, judgement) is bad


def test_backlog_sources_are_read_and_deduplicated():
    lines = ['{"query": "Q1", "tema": "t"}', "not json", '{"tema": "no query"}', '{"query": "q1 "}']
    assert dedupe(unanswered_questions(["Q1", "", " Q2 "]) + bad_answer_queries(lines)) == ["Q1", "Q2"]


def test_settings_validation_names_each_bad_field():
    errors = GrowthSettings(daily_at="25:00", judge_sample=-1, gap_merge_score=0.0,
                            judge_provider="gpt").validate(("codex", "lm-studio", "claude"))
    assert len(errors) == 4
    assert GrowthSettings().validate(("codex",)) == []


def test_settings_cap_the_llm_budget_and_the_sample():
    assert GrowthSettings(max_llm_calls=10000, judge_sample=500).validate(("codex",)) == []
    errors = GrowthSettings(max_llm_calls=10001, judge_sample=501).validate(("codex",))
    assert len(errors) == 2
    assert any("max_llm_calls" in e for e in errors) and any("judge_sample" in e for e in errors)


def test_growth_cycle_is_a_job_kind():
    assert JobKind.GROWTH_CYCLE == "growth_cycle"


def test_a_passage_is_named_by_book_and_path_like_a_fragment():
    from domain.chunking.fragment import Fragment
    fragment = Fragment(book_id=2680, path="2.1.p3", division_path="2.1", work_key="w",
                        global_order=1, breadcrumb="b", text="t", type="prose",
                        role="content", voice="author", language="en", word_count=1)
    assert passage_key(2680, "2.1.p3") == fragment.key == "2680:2.1.p3"
    assert PassageToJudge(2680, "2.1.p3", "T", "x").key == "2680:2.1.p3"
    assert split_passage_key("2680:2.1.p3") == (2680, "2.1.p3")


def test_mind_max_minutes_defaults_to_four_hours_and_zero_means_no_limit():
    assert GrowthSettings().mind_max_minutes == 240
    assert GrowthSettings(mind_max_minutes=0).validate(("codex",)) == []
    assert GrowthSettings(mind_max_minutes=1440).validate(("codex",)) == []


@pytest.mark.parametrize("minutes", [-1, 1441])
def test_mind_max_minutes_outside_its_range_is_an_error(minutes):
    errors = GrowthSettings(mind_max_minutes=minutes).validate(("codex",))
    assert errors == [f"mind_max_minutes must be between 0 and 1440, got {minutes}"]
