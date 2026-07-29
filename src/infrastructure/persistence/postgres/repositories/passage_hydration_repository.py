"""Passage hydration: fused Result keys -> Fragment + book title/URL + author names.

One round-trip to Postgres for every candidate coming out of RRF fusion.
"""
from __future__ import annotations

from domain.chunking.fragment import Fragment
from domain.retrieval.passage import HydratedFragment
from infrastructure.persistence.legacy_names import column as c
from infrastructure.persistence.legacy_names import table as t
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
                SELECT f.{c('book_id')}, f.{c('path')}, f.{c('division_path')},
                       f.{c('work_key')}, f.{c('global_order')}, f.{c('breadcrumb')},
                       f.{c('division_title')}, f.{c('text')}, f.{c('type')},
                       f.{c('role')}, f.{c('voice')}, f.{c('language')},
                       f.{c('fts_config')}, f.{c('authors')}, f.{c('year')},
                       f.{c('word_count')}, f.{c('page')}, f.{c('anchor')},
                       f.{c('confidence')}, f.{c('synthetic_division')},
                       f.{c('structure')}, f.{c('marks')},
                       l.{c('title')}, l.{c('gutenberg_url')},
                       array_agg(a.{c('name')}) FILTER (WHERE a.{c('name')} IS NOT NULL) AS names
                  FROM {t('fragment')} f
                  JOIN {t('book')} l ON l.id = f.{c('book_id')}
                  LEFT JOIN {t('book_author')} la
                         ON la.{c('book_id')} = f.{c('book_id')} AND la.{c('contribution')}='autor'
                  LEFT JOIN {t('author')} a ON a.{c('slug')} = la.{c('slug')}
                 WHERE (f.{c('book_id')}, f.{c('path')}) IN (SELECT * FROM unnest(%s::int[], %s::text[]))
                 GROUP BY f.{c('book_id')}, f.{c('path')}, l.{c('title')}, l.{c('gutenberg_url')}
                """,
                ([p[0] for p in pairs], [p[1] for p in pairs]),
            ).fetchall()

        hydrated: dict[str, HydratedFragment] = {}
        for row in rows:
            fragment = Fragment(
                book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
                global_order=row[4], breadcrumb=row[5], division_title=row[6],
                text=row[7], indexed_text="", type=row[8], role=row[9], voice=row[10],
                language=row[11], fts_config=row[12], authors=row[13] or [], year=row[14],
                word_count=row[15], page=row[16], anchor=row[17], confidence=row[18] or 0.0,
                synthetic_division=row[19], structure=row[20] or {}, marks=row[21] or [],
            )
            hydrated[fragment.key] = HydratedFragment(
                fragment=fragment, book_title=row[22], author_names=list(row[24] or []),
                url=row[23],
            )
        return hydrated
