"""The `live` guard: no live test runs against a protected acervo version.

`tests/conftest.py` skips every `live` test when the effective
`ACERVO_VERSION` is `1.0`, `1.0.1`, `1.1.0` or `1.1.1` (the legacy acervo,
the forge's earlier ones and production), unless it is also `live_readonly`.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from conftest import PROTECTED_REASON, PROTECTED_VERSIONS, live_guard

pytest_plugins = ["pytester"]

_FAKE_LIVE = """
import pytest

@pytest.mark.live
def test_writes():
    pass

@pytest.mark.live
@pytest.mark.live_readonly
def test_only_reads():
    pass

def test_offline():
    pass
"""


def test_the_protected_versions_are_the_ones_that_serve_someone():
    assert PROTECTED_VERSIONS == ("1.0", "1.0.1", "1.1.0", "1.1.1")
    assert PROTECTED_REASON == "protected acervo version; live tests never run against production"


@pytest.mark.parametrize("version", ["1.0", "1.0.1", "1.1.0", "1.1.1", None])
def test_a_live_test_is_skipped_under_a_protected_version(version):
    assert live_guard({"live"}, version) == PROTECTED_REASON


@pytest.mark.parametrize("version", ["0.0.98", "1.2.0"])
def test_a_live_test_runs_under_another_version(version):
    assert live_guard({"live"}, version) is None


def test_a_read_only_live_test_and_an_offline_test_are_never_skipped():
    assert live_guard({"live", "live_readonly"}, "1.1.0") is None
    assert live_guard(set(), "1.1.0") is None


def _run(pytester, monkeypatch, version):
    pytester.makeconftest((Path(__file__).parent / "conftest.py").read_text(encoding="utf-8"))
    pytester.makepyfile(test_fake=_FAKE_LIVE)
    monkeypatch.setenv("ACERVO_VERSION", version)
    return pytester.runpytest("-p", "no:cacheprovider", "-rs")


def test_a_fake_live_test_is_skipped_under_1_1_0(pytester, monkeypatch):
    result = _run(pytester, monkeypatch, "1.1.0")
    result.assert_outcomes(passed=2, skipped=1)
    result.stdout.fnmatch_lines([f"*test_fake.py*{PROTECTED_REASON}*"])


def test_a_fake_live_test_runs_under_0_0_98(pytester, monkeypatch):
    result = _run(pytester, monkeypatch, "0.0.98")
    result.assert_outcomes(passed=3)
