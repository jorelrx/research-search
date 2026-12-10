"""Only a spent quota becomes `QuotaExhausted`; an expired login stays a plain stop."""
from __future__ import annotations

from infrastructure.llm.base import LLMAuthError, LLMUsageLimitError, unavailable
from infrastructure.llm.codex import _resets_at
from shared.exceptions import AnnotatorUnavailable, QuotaExhausted


def test_a_usage_limit_becomes_quota_exhausted_naming_the_role() -> None:
    exc = unavailable(LLMUsageLimitError("Codex HTTP 429", resets_at="2026-12-11T03:00:00+00:00"),
                      "judge")
    assert isinstance(exc, QuotaExhausted)
    assert exc.role == "judge"
    assert exc.resets_at == "2026-12-11T03:00:00+00:00"
    assert "quota exhausted during judge" in str(exc)


def test_an_auth_failure_stays_a_plain_unavailable() -> None:
    exc = unavailable(LLMAuthError("Codex HTTP 401"), "annotate")
    assert isinstance(exc, AnnotatorUnavailable)
    assert not isinstance(exc, QuotaExhausted)


def test_reset_time_from_the_error_body() -> None:
    assert _resets_at({"error": {"resets_in_seconds": 60}}, {}, 0.0) == "1970-01-01T00:01:00+00:00"
    assert _resets_at({"error": {"resets_at": 120}}, {}, 0.0) == "1970-01-01T00:02:00+00:00"


def test_reset_time_from_the_headers_of_a_full_window() -> None:
    headers = {"x-codex-primary-used-percent": "100", "x-codex-primary-reset-after-seconds": "30",
               "x-codex-secondary-used-percent": "40", "x-codex-secondary-reset-after-seconds": "9000"}
    assert _resets_at({}, headers, 0.0) == "1970-01-01T00:00:30+00:00"


def test_no_reset_time_when_nothing_says() -> None:
    assert _resets_at({"error": {"message": "slow down"}}, {}, 0.0) == ""
