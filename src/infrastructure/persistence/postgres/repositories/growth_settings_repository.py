"""The growth settings row and the day lock of the daily cycle.

Implements `domain.growth.ports.GrowthSettingsStore`. `growth_settings` has a
single row (`id = 1`, seeded by `schema.sql`); `growth_run` has one row per day
whose cycle the clock already enqueued.
"""
from __future__ import annotations

from dataclasses import fields
from datetime import date

from domain.growth.settings import GrowthSettings
from infrastructure.persistence.postgres.connection import connect

_FIELDS = tuple(f.name for f in fields(GrowthSettings))


def _settings(row) -> GrowthSettings:
    values = dict(zip(_FIELDS, row))
    # REAL comes back as the nearest float4: 0.80 reads 0.800000011920929.
    values["gap_merge_score"] = round(float(values["gap_merge_score"]), 6)
    return GrowthSettings(**values)


class GrowthSettingsRepository:
    def get(self) -> GrowthSettings:
        with connect() as connection:
            row = connection.execute(
                f"SELECT {', '.join(_FIELDS)} FROM growth_settings WHERE id = 1").fetchone()
        return _settings(row)

    def update(self, **changes) -> GrowthSettings:
        unknown = set(changes) - set(_FIELDS)
        if unknown:
            raise ValueError(f"not a growth setting: {', '.join(sorted(unknown))}")
        if not changes:
            return self.get()
        # Column names come from the dataclass, never from the caller.
        assignments = ", ".join(f"{name} = %({name})s" for name in changes)
        with connect() as connection:
            row = connection.execute(
                f"UPDATE growth_settings SET {assignments} WHERE id = 1 "
                f"RETURNING {', '.join(_FIELDS)}", changes).fetchone()
        return _settings(row)

    def claim_day(self, day: date) -> bool:
        """True for the one caller that inserts the day's row. The job id is
        not known yet (the claim comes before the enqueue): `set_day_job`."""
        with connect() as connection:
            row = connection.execute(
                "INSERT INTO growth_run (day, job_id) VALUES (%s, '') "
                "ON CONFLICT DO NOTHING RETURNING day", (day,)).fetchone()
        return row is not None

    def set_day_job(self, day: date, job_id: str) -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE growth_run SET job_id = %s WHERE day = %s", (job_id, day))
