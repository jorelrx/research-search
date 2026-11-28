import pytest

from domain.growth.backlog import bad_answer_queries, dedupe, unanswered_questions
from domain.growth.gaps import (GapCentroid, cosine, merged_centroid, nearest_gap,
                                normalise_question, search_is_bad)
from domain.growth.settings import GrowthSettings
from domain.jobs.job import JobKind


def test_normalise_question_ignores_case_width_and_spacing():
    assert normalise_question("  O que é a   ÉTICA? ") == normalise_question("o que é a ética?")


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


def test_growth_cycle_is_a_job_kind():
    assert JobKind.GROWTH_CYCLE == "growth_cycle"
