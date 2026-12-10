"""Authors the acervo quotes, from the annotations. Implements
`domain.growth.ports.CitationSource`."""
from __future__ import annotations

from domain.thoughts.mind import author_name, same_thinker
from infrastructure.persistence.postgres.connection import connect


class CitationRepository:
    def quoted_counts(self) -> dict[str, int]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT speaker_name, count(*) FROM claim"
                " WHERE speaker = 'quoted' AND speaker_name <> '' GROUP BY speaker_name"
            ).fetchall()
        counts: dict[str, int] = {}
        for raw, n in rows:
            name = author_name(raw)
            if name:
                counts[name] = counts.get(name, 0) + int(n)
        return counts

    def catalogue_authors(self) -> set[str]:
        with connect() as connection:
            rows = connection.execute(
                "SELECT DISTINCT a.name FROM book_author ba"
                " JOIN author a ON a.slug = ba.slug WHERE ba.contribution = 'author'"
            ).fetchall()
        return {author_name(r[0]) for r in rows if author_name(r[0])}

    def quotes_of(self, name: str, limit: int) -> list[str]:
        words = name.split()
        if not words or limit <= 0:
            return []
        last = words[-1].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with connect() as connection:
            rows = connection.execute(
                "SELECT speaker_name, quote FROM claim"
                " WHERE speaker = 'quoted' AND speaker_name ILIKE %s",
                (f"%{last}%",)).fetchall()
        quotes = {quote for raw, quote in rows if same_thinker(author_name(raw), name)}
        return sorted(quotes, key=lambda q: (-len(q), q))[:limit]

    def skipped_authors(self) -> set[str]:
        with connect() as connection:
            return {r[0] for r in connection.execute(
                "SELECT key FROM growth_author_skip").fetchall()}

    def skip_author(self, key: str, name: str, reason: str) -> None:
        with connect() as connection:
            connection.execute(
                "INSERT INTO growth_author_skip (key, name, reason) VALUES (%s, %s, %s)"
                " ON CONFLICT DO NOTHING", (key, name, reason))
