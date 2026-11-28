"""GrowthSettingsRepository against the throwaway instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

from datetime import date

import pytest

from domain.growth.settings import GrowthSettings
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.growth_settings_repository import (
    GrowthSettingsRepository,
)

pytestmark = pytest.mark.live

DAY = date(1999, 1, 1)


def _reset():
    with connect() as c:
        c.execute("DELETE FROM growth_settings")
        c.execute("INSERT INTO growth_settings (id) VALUES (1)")
        c.execute("DELETE FROM growth_run WHERE day = %s", (DAY,))


@pytest.fixture
def repo(isolated_instance):
    _reset()
    yield GrowthSettingsRepository()
    _reset()


def test_settings_default_and_update_round_trip(repo):
    assert repo.get() == GrowthSettings()
    updated = repo.update(enabled=True, daily_at="04:15", gap_merge_score=0.75,
                          judge_provider="lm-studio")
    assert updated == GrowthSettings(enabled=True, daily_at="04:15", gap_merge_score=0.75,
                                     judge_provider="lm-studio")
    assert repo.get() == updated


def test_update_refuses_an_unknown_field(repo):
    with pytest.raises(ValueError):
        repo.update(colour="red")
    assert repo.get() == GrowthSettings()


def test_claim_day_is_true_once(repo):
    assert repo.claim_day(DAY) is True
    assert repo.claim_day(DAY) is False
    repo.set_day_job(DAY, "job42")
    with connect() as c:
        assert c.execute("SELECT job_id FROM growth_run WHERE day = %s",
                         (DAY,)).fetchone()[0] == "job42"


def test_phase_two_settings_round_trip(repo):
    before = repo.get()
    try:
        assert repo.update(daily_limit=2, librarian_provider="lm-studio").daily_limit == 2
        assert repo.get().librarian_provider == "lm-studio"
    finally:
        repo.update(daily_limit=before.daily_limit, librarian_provider=before.librarian_provider)


def test_phase_three_settings_round_trip(repo):
    updated = repo.update(tune_min_net_wins=4, tune_judge_calls=0)
    assert (updated.tune_min_net_wins, updated.tune_judge_calls) == (4, 0)
    got = repo.get()
    assert (got.tune_min_net_wins, got.tune_judge_calls) == (4, 0)


def test_phase_four_settings_round_trip(repo):
    before = repo.get()
    try:
        updated = repo.update(writer_provider="claude", writer_model="m")
        assert (updated.writer_provider, updated.writer_model) == ("claude", "m")
        got = repo.get()
        assert (got.writer_provider, got.writer_model) == ("claude", "m")
    finally:
        repo.update(writer_provider=before.writer_provider, writer_model=before.writer_model)
    assert repo.get().writer_provider == before.writer_provider
