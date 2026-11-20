"""A slicing configuration change invalidates a completed ingestion too."""
from dataclasses import replace

from infrastructure.config.settings import Settings


def test_window_settings_participate_in_the_ingestion_version():
    base = Settings()
    assert replace(base, window_target=base.window_target + 1).chunker_version != base.chunker_version
    assert replace(base, window_overlap_sentences=2).chunker_version != base.chunker_version


def test_fragment_settings_participate_in_the_ingestion_version():
    base = Settings()
    assert replace(base, fragment_target=base.fragment_target + 1).chunker_version != base.chunker_version
