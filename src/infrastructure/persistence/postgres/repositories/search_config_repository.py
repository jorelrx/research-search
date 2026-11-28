"""The versioned search configurations. Implements `SearchConfigStore`.

Every write runs in one transaction under `LOCK TABLE search_config IN
EXCLUSIVE MODE`, so two writers never pick the same version and the partial
unique index (one active row) is never raced.
"""
from __future__ import annotations

from psycopg.types.json import Jsonb

from domain.retrieval.search_config import SearchConfig, SearchParams, superseded
from infrastructure.persistence.postgres.connection import connect

_COLUMNS = "version, params, created_at, origin, active, measures, activated_at"
_LOCK = "LOCK TABLE search_config IN EXCLUSIVE MODE"


def _config(row) -> SearchConfig:
    return SearchConfig(version=row[0], params=SearchParams.from_dict(row[1]),
                        created_at=row[2], origin=row[3], active=row[4],
                        measures=row[5] or {}, activated_at=row[6])


def _active(connection) -> SearchConfig | None:
    row = connection.execute(
        f"SELECT {_COLUMNS} FROM search_config WHERE active").fetchone()
    return _config(row) if row else None


# The search reads the active configuration on its own path (`ActiveSearchConfig`):
# waiting the pool's default for a connection would hold that search and every
# one queued behind the refresh. A read that cannot get one within this falls
# back to the settings instead.
READ_TIMEOUT = 1.0


class SearchConfigRepository:
    def active(self) -> SearchConfig | None:
        with connect(timeout=READ_TIMEOUT) as connection:
            return _active(connection)

    def ensure_initial(self, params: SearchParams) -> SearchConfig:
        with connect(timeout=READ_TIMEOUT) as connection:
            connection.execute(_LOCK)
            connection.execute(
                "INSERT INTO search_config (version, params, origin, active, activated_at) "
                "SELECT 1, %s, 'env', true, now() "
                "WHERE NOT EXISTS (SELECT 1 FROM search_config) ON CONFLICT DO NOTHING",
                (Jsonb(params.to_dict()),))
            return _active(connection)

    def add(self, params: SearchParams, origin: str, active: bool,
            measures: dict, expected_active: int | None = None) -> SearchConfig:
        with connect() as connection:
            connection.execute(_LOCK)
            if active and expected_active is not None:
                current = _active(connection)
                if current is None or current.version != expected_active:
                    active, measures = False, superseded(measures)
            if active:
                connection.execute(
                    "UPDATE search_config SET active = false WHERE active")
            row = connection.execute(
                "INSERT INTO search_config (version, params, origin, active, measures, "
                "activated_at) VALUES ((SELECT coalesce(max(version), 0) + 1 FROM "
                "search_config), %s, %s, %s, %s, CASE WHEN %s THEN now() END) "
                f"RETURNING {_COLUMNS}",
                (Jsonb(params.to_dict()), origin, active, Jsonb(measures), active)).fetchone()
        return _config(row)

    def activate(self, version: int) -> SearchConfig | None:
        with connect() as connection:
            connection.execute(_LOCK)
            if connection.execute("SELECT 1 FROM search_config WHERE version = %s",
                                  (version,)).fetchone() is None:
                return None
            connection.execute("UPDATE search_config SET active = false WHERE active")
            row = connection.execute(
                "UPDATE search_config SET active = true, activated_at = now() "
                f"WHERE version = %s RETURNING {_COLUMNS}", (version,)).fetchone()
        return _config(row)

    def get(self, version: int) -> SearchConfig | None:
        with connect() as connection:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM search_config WHERE version = %s",
                (version,)).fetchone()
        return _config(row) if row else None

    def list(self, limit: int) -> list[SearchConfig]:
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM search_config ORDER BY version DESC LIMIT %s",
                (limit,)).fetchall()
        return [_config(r) for r in rows]
