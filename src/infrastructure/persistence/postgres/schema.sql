CREATE EXTENSION IF NOT EXISTS unaccent;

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
  indexed_text       TEXT NOT NULL,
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

-- ---------- enrichment: created now, used from Plano 3 ----------

CREATE TABLE IF NOT EXISTS enrichment (
  id             SERIAL PRIMARY KEY,
  book_id        INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  provider       TEXT NOT NULL,
  model          TEXT NOT NULL,
  tier           REAL NOT NULL,
  tier_label     TEXT NOT NULL,
  started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at    TIMESTAMPTZ,
  batches_ok     INTEGER NOT NULL DEFAULT 0,
  batches_failed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS enrichment_book ON enrichment (book_id, model);

CREATE TABLE IF NOT EXISTS enrichment_batch (
  enrichment_id INTEGER NOT NULL REFERENCES enrichment(id) ON DELETE CASCADE,
  batch         INTEGER NOT NULL,
  start_path    TEXT NOT NULL,
  end_path      TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'pending',
  error         TEXT,
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (enrichment_id, batch)
);

CREATE TABLE IF NOT EXISTS assertion (
  id            BIGSERIAL PRIMARY KEY,
  enrichment_id INTEGER NOT NULL REFERENCES enrichment(id) ON DELETE CASCADE,
  book_id       INTEGER NOT NULL,
  batch         INTEGER NOT NULL,
  type          TEXT NOT NULL,
  subject       TEXT NOT NULL,
  predicate     TEXT,
  object        TEXT,
  source_path   TEXT NOT NULL,
  content       JSONB NOT NULL,
  confidence    REAL NOT NULL,
  weight        REAL NOT NULL,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS assertion_book   ON assertion (book_id, type);
CREATE INDEX IF NOT EXISTS assertion_triple ON assertion (subject, predicate, object);
CREATE INDEX IF NOT EXISTS assertion_pass   ON assertion (enrichment_id);

CREATE TABLE IF NOT EXISTS schema_version (
  version     TEXT PRIMARY KEY,
  applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO schema_version (version) VALUES ('2.0') ON CONFLICT DO NOTHING;
