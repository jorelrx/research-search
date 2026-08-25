CREATE EXTENSION IF NOT EXISTS unaccent;
-- Trigram index support, so the literal ILIKE behind the `lexical` strategy
-- stays usable as the acervo grows.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS book (
  id                INTEGER PRIMARY KEY,
  work_key          TEXT NOT NULL,
  title             TEXT NOT NULL,
  subtitle          TEXT NOT NULL DEFAULT '',
  languages         TEXT[] NOT NULL,
  publication_year  INTEGER,
  publisher         TEXT,
  subjects          TEXT[],
  gutenberg_url     TEXT,
  html_url          TEXT,
  strategy          TEXT,
  confidence        REAL,
  coverage          REAL,
  warnings          JSONB,
  ingested_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS book_work ON book (work_key);

CREATE TABLE IF NOT EXISTS author (
  slug        TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  birth_year  INTEGER,
  death_year  INTEGER
);

CREATE TABLE IF NOT EXISTS book_author (
  book_id      INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  slug         TEXT    NOT NULL REFERENCES author(slug),
  contribution TEXT    NOT NULL DEFAULT 'author',
  PRIMARY KEY (book_id, slug, contribution)
);

CREATE TABLE IF NOT EXISTS division (
  book_id             INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path                TEXT NOT NULL,
  parent_path         TEXT,
  "order"             INTEGER NOT NULL,
  depth               INTEGER NOT NULL,
  type                TEXT NOT NULL,
  role                TEXT NOT NULL,
  voice               TEXT NOT NULL,
  title               TEXT NOT NULL DEFAULT '',
  label               TEXT NOT NULL DEFAULT '',
  detected_number     INTEGER,
  anchor              TEXT NOT NULL DEFAULT '',
  origin              TEXT,
  synthetic           BOOLEAN NOT NULL DEFAULT false,
  confidence          REAL,
  summary             TEXT,
  summary_level       REAL,
  global_order_start  INTEGER,
  global_order_end    INTEGER,
  fragment_count      INTEGER NOT NULL DEFAULT 0,
  word_count          INTEGER NOT NULL DEFAULT 0,
  title_tsv           TSVECTOR,
  PRIMARY KEY (book_id, path)
);
CREATE INDEX IF NOT EXISTS division_tsv ON division USING GIN (title_tsv);
CREATE INDEX IF NOT EXISTS division_parent ON division (book_id, parent_path);

CREATE TABLE IF NOT EXISTS fragment (
  book_id            INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path               TEXT NOT NULL,
  division_path      TEXT NOT NULL,
  work_key           TEXT NOT NULL,
  global_order       INTEGER NOT NULL,
  breadcrumb         TEXT NOT NULL,
  division_title     TEXT NOT NULL DEFAULT '',
  text               TEXT NOT NULL,
  type               TEXT NOT NULL,
  role               TEXT NOT NULL,
  voice              TEXT NOT NULL,
  language           TEXT NOT NULL,
  fts_config         TEXT NOT NULL,
  authors            TEXT[] NOT NULL DEFAULT '{}',
  year               INTEGER,
  word_count         INTEGER NOT NULL,
  page               TEXT,
  anchor             TEXT NOT NULL DEFAULT '',
  confidence         REAL,
  synthetic_division BOOLEAN NOT NULL DEFAULT false,
  indexable          BOOLEAN NOT NULL DEFAULT true,
  structure          JSONB,
  marks              JSONB,
  tsv                TSVECTOR NOT NULL,
  PRIMARY KEY (book_id, path)
);
CREATE INDEX IF NOT EXISTS fragment_tsv      ON fragment USING GIN (tsv);
CREATE INDEX IF NOT EXISTS fragment_text_trgm ON fragment USING GIN (text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS fragment_order    ON fragment (book_id, global_order);
CREATE INDEX IF NOT EXISTS fragment_role     ON fragment (role);
CREATE INDEX IF NOT EXISTS fragment_language ON fragment (language);
CREATE INDEX IF NOT EXISTS fragment_voice    ON fragment (voice);
CREATE INDEX IF NOT EXISTS fragment_work     ON fragment (work_key);

CREATE TABLE IF NOT EXISTS note (
  book_id     INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  note_id     TEXT NOT NULL,
  label       TEXT NOT NULL DEFAULT '',
  text        TEXT NOT NULL,
  "references" TEXT[] NOT NULL DEFAULT '{}',
  PRIMARY KEY (book_id, note_id)
);

CREATE TABLE IF NOT EXISTS ingestion (
  book_id         INTEGER PRIMARY KEY REFERENCES book(id) ON DELETE CASCADE,
  stage           TEXT NOT NULL,
  status          TEXT NOT NULL,
  error           TEXT,
  chunker_version TEXT NOT NULL,
  model_version   TEXT NOT NULL,
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Long work the API cannot answer inside a request: ingest and reindex take
-- minutes. `book_id` carries no foreign key because a job for a book never
-- seen is enqueued before any row in `book` exists, and is nullable because a
-- backfill job is not about one book.
CREATE TABLE IF NOT EXISTS job (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,
  book_id       INTEGER,
  params        JSONB NOT NULL DEFAULT '{}',
  state         TEXT NOT NULL,
  stages        JSONB,
  stage         TEXT,
  stage_index   INTEGER,
  done          INTEGER NOT NULL DEFAULT 0,
  total         INTEGER,
  detail        TEXT,
  notes         JSONB NOT NULL DEFAULT '[]',
  result        JSONB,
  error         TEXT,
  cancel_requested BOOLEAN NOT NULL DEFAULT false,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  started_at    TIMESTAMPTZ,
  finished_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS job_queue ON job (state, created_at);

CREATE TABLE IF NOT EXISTS schema_version (
  version     TEXT PRIMARY KEY,
  applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO schema_version (version) VALUES ('4.0') ON CONFLICT DO NOTHING;
