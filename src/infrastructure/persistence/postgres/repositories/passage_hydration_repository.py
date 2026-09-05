"""Passage hydration: fused Result keys -> Fragment + book title/URL + author names.

One round-trip to Postgres for every candidate coming out of RRF fusion.
"""
from __future__ import annotations

from domain.chunking.fragment import Fragment
from domain.retrieval.passage import HydratedFragment
from infrastructure.persistence.postgres.connection import connect


class PassageHydrationRepository:
    """Implements domain.retrieval.ports.PassageHydrator."""

    def hydrate(self, keys: list[str]) -> dict[str, HydratedFragment]:
        if not keys:
            return {}
        pairs = [(int(key.split(":", 1)[0]), key.split(":", 1)[1]) for key in keys]
        with connect() as connection:
            rows = connection.execute(
                f"""
                SELECT f.book_id, f.path, f.division_path,
                       f.work_key, f.global_order, f.breadcrumb,
                       f.division_title, f.text, f.type,
                       f.role, f.voice, f.language,
                       f.fts_config, f.authors, f.year,
                       f.word_count, f.page, f.anchor, f.structure,
                       l.title, l.gutenberg_url,
                       array_agg(DISTINCT a.name) FILTER (WHERE a.name IS NOT NULL) AS names,
                       coalesce(
                         (SELECT jsonb_agg(jsonb_build_object(
                                   'word_offset', m.word_offset,
                                   'type', m.type, 'value', m.value)
                                 ORDER BY m.word_offset)
                            FROM fragment_mark m
                           WHERE m.book_id = f.book_id AND m.path = f.path),
                         '[]'::jsonb) AS marks
                  FROM fragment f
                  JOIN book l ON l.id = f.book_id
                  LEFT JOIN book_author la
                         ON la.book_id = f.book_id AND la.contribution='author'
                  LEFT JOIN author a ON a.slug = la.slug
                 WHERE (f.book_id, f.path) IN (SELECT * FROM unnest(%s::int[], %s::text[]))
                 GROUP BY f.book_id, f.path, l.title, l.gutenberg_url
                """,
                ([p[0] for p in pairs], [p[1] for p in pairs]),
            ).fetchall()

        hydrated: dict[str, HydratedFragment] = {}
        for row in rows:
            fragment = Fragment(
                book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
                global_order=row[4], breadcrumb=row[5], division_title=row[6],
                text=row[7], type=row[8], role=row[9], voice=row[10],
                language=row[11], fts_config=row[12], authors=row[13] or [], year=row[14],
                word_count=row[15], page=row[16], anchor=row[17],
                structure=row[18] or {}, marks=row[22] or [],
            )
            hydrated[fragment.key] = HydratedFragment(
                fragment=fragment, book_title=row[19],
                author_names=list(row[21] or []), url=row[20],
            )
        return hydrated
