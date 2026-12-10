CREATE EXTENSION IF NOT EXISTS unaccent;
-- Trigram index support, so the literal ILIKE behind the `lexical` strategy
-- stays usable as the acervo grows.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------------------
-- Vocabulary. Postgres owns it: every TEXT column that carries one of these
-- values references the table below it. Python reads the lists from here
-- (VocabularyRepository) rather than keeping a second copy.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS division_role (
  role      TEXT PRIMARY KEY,
  editorial BOOLEAN NOT NULL DEFAULT false      -- drives `voice`
);
INSERT INTO division_role (role, editorial) VALUES
  ('content', false), ('title_page', false), ('colophon', false),
  ('preface', true), ('introduction', true), ('prologue', true),
  ('epilogue', true), ('afterword', true), ('appendix', true),
  ('notes', true), ('glossary', true), ('index', true),
  ('bibliography', true), ('dedication', true), ('epigraph', true),
  ('acknowledgements', true), ('errata', true), ('biography', true),
  ('table_of_contents', true), ('list_of_illustrations', true),
  ('transcriber_note', true)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS division_type (type TEXT PRIMARY KEY);
INSERT INTO division_type (type) VALUES
  ('division'), ('part'), ('book'), ('tome'), ('volume'), ('canto'),
  ('chapter'), ('letter'), ('act'), ('scene'), ('section'), ('episode')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS voice (voice TEXT PRIMARY KEY);
INSERT INTO voice (voice) VALUES
  ('author'), ('translator'), ('editor'), ('unknown')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS fragment_type (type TEXT PRIMARY KEY);
INSERT INTO fragment_type (type) VALUES
  ('paragraph'), ('text'), ('quote'), ('verse'), ('pre'), ('list'), ('table')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS mark_type (type TEXT PRIMARY KEY);
INSERT INTO mark_type (type) VALUES ('note'), ('page'), ('sidenote')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS contribution (contribution TEXT PRIMARY KEY);
INSERT INTO contribution (contribution) VALUES ('author'), ('translator'), ('editor')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS shelf_kind (kind TEXT PRIMARY KEY);
INSERT INTO shelf_kind (kind) VALUES ('category'), ('named')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS job_kind (kind TEXT PRIMARY KEY);
INSERT INTO job_kind (kind) VALUES ('ingest'), ('reindex'), ('backfill'),
  ('link'), ('graph_rebuild'),
  ('test')   -- tests/test_job_repository.py's live-DB isolation sentinel; not a real pipeline kind, do not remove
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS job_state (
  state    TEXT PRIMARY KEY,
  terminal BOOLEAN NOT NULL
);
INSERT INTO job_state (state, terminal) VALUES
  ('queued', false), ('running', false),
  ('completed', true), ('failed', true), ('cancelled', true),
  ('quota_exhausted', true)   -- the LLM quota ran out: resumable, not a failure
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS ingestion_stage (stage TEXT PRIMARY KEY);
INSERT INTO ingestion_stage (stage) VALUES ('text'), ('vectors'), ('completed')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS ingestion_status (status TEXT PRIMARY KEY);
INSERT INTO ingestion_status (status) VALUES ('ok'), ('error')
ON CONFLICT DO NOTHING;

-- The only open vocabulary here: Gutendex returns any ISO code, and a book in
-- an unseeded language would fail a foreign key. The six with a real FTS
-- dictionary are seeded; the writer inserts the rest on demand with 'simple',
-- which is the fallback the code already applied.
CREATE TABLE IF NOT EXISTS language (
  code       TEXT PRIMARY KEY,
  fts_config TEXT NOT NULL
);
INSERT INTO language (code, fts_config) VALUES
  ('pt', 'portuguese'), ('en', 'english'), ('es', 'spanish'),
  ('fr', 'french'), ('de', 'german'), ('it', 'italian')
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------------------
-- Catalogue
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS book (
  id                   INTEGER PRIMARY KEY,
  work_key             TEXT NOT NULL,
  title                TEXT NOT NULL,
  subtitle             TEXT NOT NULL DEFAULT '',
  raw_title            TEXT NOT NULL DEFAULT '',
  publication_year     INTEGER,
  publisher            TEXT,
  publication_place    TEXT,
  original_publication TEXT,
  release_date         TEXT,
  credits              TEXT,
  rights               TEXT,
  copyright            BOOLEAN,
  media_type           TEXT,
  download_count       INTEGER,
  gutenberg_url        TEXT,
  html_url             TEXT,
  source_metadata      JSONB,
  source_fetched_at    TIMESTAMPTZ,
  ingested_at          TIMESTAMPTZ NOT NULL DEFAULT now()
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
  contribution TEXT    NOT NULL REFERENCES contribution(contribution),
  PRIMARY KEY (book_id, slug, contribution)
);

CREATE TABLE IF NOT EXISTS book_language (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  code     TEXT    NOT NULL REFERENCES language(code),
  position INTEGER NOT NULL,          -- Gutendex order; the first is the main one
  PRIMARY KEY (book_id, code)
);

CREATE TABLE IF NOT EXISTS shelf (
  label TEXT PRIMARY KEY,
  kind  TEXT NOT NULL REFERENCES shelf_kind(kind)
);
CREATE TABLE IF NOT EXISTS book_shelf (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  shelf   TEXT    NOT NULL REFERENCES shelf(label) ON UPDATE CASCADE,
  PRIMARY KEY (book_id, shelf)
);
CREATE INDEX IF NOT EXISTS book_shelf_shelf ON book_shelf (shelf);

CREATE TABLE IF NOT EXISTS subject (label TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS book_subject (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  subject TEXT    NOT NULL REFERENCES subject(label) ON UPDATE CASCADE,
  PRIMARY KEY (book_id, subject)
);
CREATE INDEX IF NOT EXISTS book_subject_subject ON book_subject (subject);

CREATE TABLE IF NOT EXISTS book_format (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  mime    TEXT    NOT NULL,
  url     TEXT    NOT NULL,
  PRIMARY KEY (book_id, mime)
);

CREATE TABLE IF NOT EXISTS book_summary (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  text     TEXT    NOT NULL,
  PRIMARY KEY (book_id, position)
);

CREATE TABLE IF NOT EXISTS book_toc_entry (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  title    TEXT NOT NULL,
  anchor   TEXT NOT NULL DEFAULT '',
  level    INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (book_id, position)
);

-- ---------------------------------------------------------------------------
-- Structure and text
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS division (
  book_id             INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path                TEXT NOT NULL,
  parent_path         TEXT,
  "order"             INTEGER NOT NULL CHECK ("order" > 0),
  depth               INTEGER NOT NULL CHECK (depth >= 0),
  type                TEXT REFERENCES division_type(type),
  role                TEXT NOT NULL REFERENCES division_role(role),
  voice               TEXT NOT NULL REFERENCES voice(voice),
  title               TEXT NOT NULL DEFAULT '',
  label               TEXT NOT NULL DEFAULT '',
  detected_number     INTEGER,
  anchor              TEXT NOT NULL DEFAULT '',
  summary             TEXT,
  summary_level       REAL,
  global_order_start  INTEGER,
  global_order_end    INTEGER,
  fragment_count      INTEGER NOT NULL DEFAULT 0,
  paragraph_count     INTEGER NOT NULL DEFAULT 0,
  word_count          INTEGER NOT NULL DEFAULT 0,
  title_tsv           TSVECTOR,
  PRIMARY KEY (book_id, path),
  FOREIGN KEY (book_id, parent_path) REFERENCES division(book_id, path) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS division_tsv ON division USING GIN (title_tsv);
CREATE INDEX IF NOT EXISTS division_parent ON division (book_id, parent_path);

CREATE TABLE IF NOT EXISTS illustration (
  book_id       INTEGER NOT NULL,
  division_path TEXT    NOT NULL,
  position      INTEGER NOT NULL,
  src           TEXT    NOT NULL,
  alt           TEXT    NOT NULL DEFAULT '',
  FOREIGN KEY (book_id, division_path) REFERENCES division(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, division_path, position)
);

CREATE TABLE IF NOT EXISTS fragment (
  book_id            INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path               TEXT NOT NULL,
  division_path      TEXT NOT NULL,
  work_key           TEXT NOT NULL,
  global_order       INTEGER NOT NULL CHECK (global_order >= 0),
  breadcrumb         TEXT NOT NULL,
  division_title     TEXT NOT NULL DEFAULT '',
  text               TEXT NOT NULL,
  type               TEXT NOT NULL REFERENCES fragment_type(type),
  role               TEXT NOT NULL REFERENCES division_role(role),
  voice              TEXT NOT NULL REFERENCES voice(voice),
  language           TEXT NOT NULL REFERENCES language(code),
  fts_config         TEXT NOT NULL,
  authors            TEXT[] NOT NULL DEFAULT '{}',
  year               INTEGER,
  word_count         INTEGER NOT NULL CHECK (word_count >= 0),
  page               TEXT,
  anchor             TEXT NOT NULL DEFAULT '',
  indexable          BOOLEAN NOT NULL DEFAULT true,
  structure          JSONB,
  tsv                TSVECTOR NOT NULL,
  PRIMARY KEY (book_id, path),
  FOREIGN KEY (book_id, division_path) REFERENCES division(book_id, path) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS fragment_tsv      ON fragment USING GIN (tsv);
CREATE INDEX IF NOT EXISTS fragment_text_trgm ON fragment USING GIN (text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS fragment_order    ON fragment (book_id, global_order);
CREATE INDEX IF NOT EXISTS fragment_role     ON fragment (role);
CREATE INDEX IF NOT EXISTS fragment_language ON fragment (language);
CREATE INDEX IF NOT EXISTS fragment_voice    ON fragment (voice);
CREATE INDEX IF NOT EXISTS fragment_work     ON fragment (work_key);

CREATE TABLE IF NOT EXISTS fragment_mark (
  book_id     INTEGER NOT NULL,
  path        TEXT    NOT NULL,
  word_offset INTEGER NOT NULL CHECK (word_offset >= 0),
  type        TEXT    NOT NULL REFERENCES mark_type(type),
  value       TEXT    NOT NULL,
  FOREIGN KEY (book_id, path) REFERENCES fragment(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, path, word_offset, type)
);
CREATE INDEX IF NOT EXISTS fragment_mark_type ON fragment_mark (type, value);

CREATE TABLE IF NOT EXISTS note (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  note_id  TEXT NOT NULL,
  label    TEXT NOT NULL DEFAULT '',
  text     TEXT NOT NULL,
  anchor   TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (book_id, note_id)
);

CREATE TABLE IF NOT EXISTS note_reference (
  book_id       INTEGER NOT NULL,
  note_id       TEXT    NOT NULL,
  fragment_path TEXT    NOT NULL,
  FOREIGN KEY (book_id, note_id)       REFERENCES note(book_id, note_id) ON DELETE CASCADE,
  FOREIGN KEY (book_id, fragment_path) REFERENCES fragment(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, note_id, fragment_path)
);

-- ---------------------------------------------------------------------------
-- Operational
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS ingestion (
  book_id         INTEGER PRIMARY KEY REFERENCES book(id) ON DELETE CASCADE,
  stage           TEXT NOT NULL REFERENCES ingestion_stage(stage),
  status          TEXT NOT NULL REFERENCES ingestion_status(status),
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
  kind          TEXT NOT NULL REFERENCES job_kind(kind),
  book_id       INTEGER,
  params        JSONB NOT NULL DEFAULT '{}',
  state         TEXT NOT NULL REFERENCES job_state(state),
  stages        JSONB,
  stage         TEXT,
  stage_index   INTEGER,
  done          INTEGER NOT NULL DEFAULT 0 CHECK (done >= 0),
  total         INTEGER CHECK (total IS NULL OR total >= 0),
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

-- LLM annotation (Phase 2). Additive: nothing above changes shape, so
-- schema_version stays '5.0'. Rows reference book(id), NOT fragment: a reingest
-- deletes and reinserts the book's fragments, and an FK to them would throw the
-- model's work away. Resume identity is (book_id, path, text_sha, prompt_version).
INSERT INTO job_kind (kind) VALUES ('annotate'), ('annotate_backfill'),
  ('resolve_concepts')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS claim_stance (stance TEXT PRIMARY KEY);
INSERT INTO claim_stance (stance) VALUES ('asserts'), ('rejects'), ('reports'),
  ('hypothesis'), ('reductio'), ('example')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS claim_speaker (speaker TEXT PRIMARY KEY);
INSERT INTO claim_speaker (speaker) VALUES ('author'), ('editor'),
  ('translator'), ('quoted'), ('character')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS annotation_status (status TEXT PRIMARY KEY);
INSERT INTO annotation_status (status) VALUES ('running'), ('completed'),
  ('partial'), ('failed'), ('cancelled')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS annotation_run (
  id               BIGSERIAL PRIMARY KEY,
  book_id          INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  provider         TEXT NOT NULL,
  model            TEXT NOT NULL,
  prompt_version   TEXT NOT NULL,
  status           TEXT NOT NULL REFERENCES annotation_status(status),
  started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at      TIMESTAMPTZ,
  fragments_total  INTEGER NOT NULL DEFAULT 0,
  fragments_done   INTEGER NOT NULL DEFAULT 0,
  fragments_failed INTEGER NOT NULL DEFAULT 0,
  concepts_kept    INTEGER NOT NULL DEFAULT 0,
  claims_kept      INTEGER NOT NULL DEFAULT 0,
  quotes_rejected  INTEGER NOT NULL DEFAULT 0,
  error            TEXT
);
CREATE INDEX IF NOT EXISTS annotation_run_book ON annotation_run (book_id, id DESC);

CREATE TABLE IF NOT EXISTS fragment_annotation (
  book_id         INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path            TEXT NOT NULL,
  text_sha        TEXT NOT NULL,
  prompt_version  TEXT NOT NULL,
  model           TEXT NOT NULL,
  run_id          BIGINT REFERENCES annotation_run(id) ON DELETE SET NULL,
  status          TEXT NOT NULL CHECK (status IN ('ok', 'error')),
  error           TEXT,
  annotated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (book_id, path)
);

CREATE TABLE IF NOT EXISTS concept (
  id        BIGSERIAL PRIMARY KEY,
  key       TEXT UNIQUE NOT NULL,
  label_en  TEXT NOT NULL,
  label_pt  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS concept_alias (
  concept_id  BIGINT NOT NULL REFERENCES concept(id) ON DELETE CASCADE,
  alias       TEXT NOT NULL,
  key         TEXT NOT NULL,
  PRIMARY KEY (concept_id, key)
);
CREATE INDEX IF NOT EXISTS concept_alias_key ON concept_alias (key);
-- `/concepts/search` (Fase 4a). `label_pt_key` is `concept_key(label_pt)`,
-- computed in Python and stored: Postgres' lower(unaccent(...)) disagrees with
-- it on ligatures (æ, œ) and ß. NULL = not computed yet (`provision()` runs
-- `backfill_label_pt_keys`). The prefix indexes serve `LIKE 'x%'` under any
-- collation; the two `concept_id` indexes serve the counts of search,
-- positions, debate and `claims_for` (the primary keys start elsewhere).
ALTER TABLE concept ADD COLUMN IF NOT EXISTS label_pt_key TEXT;
CREATE INDEX IF NOT EXISTS concept_label_pt_key ON concept (label_pt_key text_pattern_ops);
CREATE INDEX IF NOT EXISTS concept_key_prefix ON concept (key text_pattern_ops);
CREATE INDEX IF NOT EXISTS concept_alias_key_prefix ON concept_alias (key text_pattern_ops);

CREATE TABLE IF NOT EXISTS fragment_concept (
  book_id     INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path        TEXT NOT NULL,
  concept_id  BIGINT NOT NULL REFERENCES concept(id) ON DELETE CASCADE,
  quote       TEXT NOT NULL,
  PRIMARY KEY (book_id, path, concept_id)
);

CREATE TABLE IF NOT EXISTS claim (
  id            BIGSERIAL PRIMARY KEY,
  book_id       INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  path          TEXT NOT NULL,
  text_pt       TEXT NOT NULL,
  stance        TEXT NOT NULL REFERENCES claim_stance(stance),
  speaker       TEXT NOT NULL REFERENCES claim_speaker(speaker),
  speaker_name  TEXT NOT NULL DEFAULT '',
  quote         TEXT NOT NULL,
  run_id        BIGINT REFERENCES annotation_run(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS claim_fragment ON claim (book_id, path);

CREATE TABLE IF NOT EXISTS claim_concept (
  claim_id    BIGINT NOT NULL REFERENCES claim(id) ON DELETE CASCADE,
  concept_id  BIGINT NOT NULL REFERENCES concept(id) ON DELETE CASCADE,
  PRIMARY KEY (claim_id, concept_id)
);
CREATE INDEX IF NOT EXISTS claim_concept_concept ON claim_concept (concept_id);
CREATE INDEX IF NOT EXISTS fragment_concept_concept ON fragment_concept (concept_id, book_id);

-- Concept resolution (Fase 3, Task 1). A merged concept is deleted, but its
-- key stays here: `save_fragment` reads this table first, so a later
-- annotation with the old label lands on the surviving concept.
CREATE TABLE IF NOT EXISTS concept_merge (
  key             TEXT PRIMARY KEY,
  into_id         BIGINT NOT NULL REFERENCES concept(id) ON DELETE CASCADE,
  method          TEXT NOT NULL CHECK (method IN ('vector', 'judge')),
  score           REAL NOT NULL,
  prompt_version  TEXT NOT NULL DEFAULT '',
  merged_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  from_id         BIGINT
);
CREATE INDEX IF NOT EXISTS concept_merge_into ON concept_merge (into_id);
-- The id of the concept merged away (Task 6): `GET /concepts/{id}/...` on a
-- merged id redirects to the survivor. Added in place for databases created
-- before it; rows merged earlier have none and answer 404.
ALTER TABLE concept_merge ADD COLUMN IF NOT EXISTS from_id BIGINT;
CREATE INDEX IF NOT EXISTS concept_merge_from ON concept_merge (from_id);
CREATE INDEX IF NOT EXISTS concept_merge_key_prefix ON concept_merge (key text_pattern_ops);

-- Concepts that stay apart but are related; `broader`: a is the more general.
CREATE TABLE IF NOT EXISTS concept_link (
  a_id  BIGINT NOT NULL REFERENCES concept(id) ON DELETE CASCADE,
  b_id  BIGINT NOT NULL REFERENCES concept(id) ON DELETE CASCADE,
  kind  TEXT NOT NULL CHECK (kind IN ('broader', 'related')),
  PRIMARY KEY (a_id, b_id, kind),
  CHECK (a_id <> b_id)
);

-- Every judged pair, `distinct` included, so it is never asked twice under
-- the same prompt. Keys, not ids: a merge deletes ids.
CREATE TABLE IF NOT EXISTS concept_judgement (
  a_key           TEXT NOT NULL,
  b_key           TEXT NOT NULL,
  verdict         TEXT NOT NULL,
  prompt_version  TEXT NOT NULL,
  judged_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (a_key, b_key, prompt_version),
  CONSTRAINT concept_judgement_check CHECK (a_key COLLATE "C" < b_key COLLATE "C")
);
-- Byte order, as Python's `sorted` writes the keys: the database's linguistic
-- collation ignores spaces ("music and" sorts after "musical and") and made
-- the first check refuse pairs. Replaced in place on databases created before.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_constraint
              WHERE conname = 'concept_judgement_check'
                AND pg_get_constraintdef(oid) NOT LIKE '%COLLATE "C"%') THEN
    ALTER TABLE concept_judgement DROP CONSTRAINT concept_judgement_check;
    ALTER TABLE concept_judgement ADD CONSTRAINT concept_judgement_check
      CHECK (a_key COLLATE "C" < b_key COLLATE "C");
  END IF;
END $$;

-- Relations between claims of different authors (Fase 3, Task 4). Additive.
-- `claim_relation` cascades with its claims: a reannotation drops the
-- relations of the old claims, and `relation_pair.fingerprint` (the sorted
-- claim ids of both sides) no longer matches, so the pair is judged again.
INSERT INTO job_kind (kind) VALUES ('relate'), ('relate_backfill'),
  ('project_mind')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS relation_kind (relation TEXT PRIMARY KEY);
INSERT INTO relation_kind (relation) VALUES ('agrees'), ('opposes'),
  ('refines'), ('answers')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS relation_run (
  id                  BIGSERIAL PRIMARY KEY,
  book_id             INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  provider            TEXT NOT NULL,
  model               TEXT NOT NULL,
  prompt_version      TEXT NOT NULL,
  status              TEXT NOT NULL REFERENCES annotation_status(status),
  started_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at         TIMESTAMPTZ,
  pairs_total         INTEGER NOT NULL DEFAULT 0,
  pairs_done          INTEGER NOT NULL DEFAULT 0,
  pairs_failed        INTEGER NOT NULL DEFAULT 0,
  relations_kept      INTEGER NOT NULL DEFAULT 0,
  relations_rejected  INTEGER NOT NULL DEFAULT 0,
  error               TEXT
);
CREATE INDEX IF NOT EXISTS relation_run_book ON relation_run (book_id, id DESC);

CREATE TABLE IF NOT EXISTS relation_pair (
  book_a          INTEGER NOT NULL,
  path_a          TEXT NOT NULL,
  book_b          INTEGER NOT NULL,
  path_b          TEXT NOT NULL,
  fingerprint     TEXT NOT NULL,
  prompt_version  TEXT NOT NULL,
  status          TEXT NOT NULL CHECK (status IN ('ok', 'error')),
  error           TEXT,
  run_id          BIGINT REFERENCES relation_run(id) ON DELETE SET NULL,
  judged_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (book_a, path_a, book_b, path_b),
  FOREIGN KEY (book_a) REFERENCES book(id) ON DELETE CASCADE,
  FOREIGN KEY (book_b) REFERENCES book(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS relation_pair_book_b ON relation_pair (book_b);

CREATE TABLE IF NOT EXISTS claim_relation (
  id          BIGSERIAL PRIMARY KEY,
  claim_a     BIGINT NOT NULL REFERENCES claim(id) ON DELETE CASCADE,
  claim_b     BIGINT NOT NULL REFERENCES claim(id) ON DELETE CASCADE,
  relation    TEXT NOT NULL REFERENCES relation_kind(relation),
  quote_a     TEXT NOT NULL,
  quote_b     TEXT NOT NULL,
  note_pt     TEXT NOT NULL DEFAULT '',
  echo_score  REAL NOT NULL,
  run_id      BIGINT REFERENCES relation_run(id) ON DELETE SET NULL,
  UNIQUE (claim_a, claim_b, relation)
);
CREATE INDEX IF NOT EXISTS claim_relation_b ON claim_relation (claim_b);

-- Growth loop (Fase 1: measure). Additive; schema_version stays '5.0'.
-- Every search is logged; a client can say it did not serve; a judge rates a
-- daily sample; bad searches are grouped into gaps. The history must outlive
-- the acervo's churn, so `search_hit` references neither `fragment` (a reingest
-- deletes and reinserts them) nor `book` (a removal must not erase the log).
INSERT INTO job_kind (kind) VALUES ('growth_cycle'), ('growth_followup'), ('growth_mind'), ('tune_search'),
  ('inherit_books')
ON CONFLICT DO NOTHING;
-- The day's gap analysis, queued by the cycle (its handler comes later).
INSERT INTO job_kind (kind) VALUES ('gap_analysis') ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS feedback_verdict (verdict TEXT PRIMARY KEY);
INSERT INTO feedback_verdict (verdict) VALUES ('useless'), ('partial'), ('useful')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS search_verdict (verdict TEXT PRIMARY KEY);
INSERT INTO search_verdict (verdict) VALUES ('served'), ('partial'), ('unserved')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS passage_verdict (verdict TEXT PRIMARY KEY);
INSERT INTO passage_verdict (verdict) VALUES ('relevant'), ('partial'), ('irrelevant')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS search_origin (origin TEXT PRIMARY KEY);
INSERT INTO search_origin (origin) VALUES ('api'), ('backlog'), ('invented'), ('request'), ('rerun'), ('tune'),
  ('analysis')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS gap_state (state TEXT PRIMARY KEY);
INSERT INTO gap_state (state) VALUES ('open'), ('diagnosed'), ('closed'), ('stuck')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS search_log (
  id             BIGSERIAL PRIMARY KEY,
  ts             TIMESTAMPTZ NOT NULL DEFAULT now(),
  question       TEXT NOT NULL,
  question_norm  TEXT NOT NULL,
  params         JSONB NOT NULL DEFAULT '{}',
  took_ms        INTEGER NOT NULL DEFAULT 0,
  status         INTEGER NOT NULL DEFAULT 200,
  origin         TEXT NOT NULL DEFAULT 'api' REFERENCES search_origin(origin)
);
CREATE INDEX IF NOT EXISTS search_log_question_norm ON search_log (question_norm);
CREATE INDEX IF NOT EXISTS search_log_ts ON search_log (ts);

CREATE TABLE IF NOT EXISTS search_hit (
  search_id   BIGINT NOT NULL REFERENCES search_log(id) ON DELETE CASCADE,
  rank        INTEGER NOT NULL,
  book_id     INTEGER NOT NULL,
  path        TEXT NOT NULL,
  score       REAL NOT NULL DEFAULT 0,
  book_title  TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (search_id, rank)
);

CREATE TABLE IF NOT EXISTS search_feedback (
  id         BIGSERIAL PRIMARY KEY,
  search_id  BIGINT NOT NULL REFERENCES search_log(id) ON DELETE CASCADE,
  ts         TIMESTAMPTZ NOT NULL DEFAULT now(),
  verdict    TEXT NOT NULL REFERENCES feedback_verdict(verdict),
  reason     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS search_feedback_search ON search_feedback (search_id);

-- A passage is named by book and path, as `Fragment.key`: a path repeats
-- across books.
CREATE TABLE IF NOT EXISTS search_feedback_passage (
  feedback_id  BIGINT NOT NULL REFERENCES search_feedback(id) ON DELETE CASCADE,
  book_id      INTEGER NOT NULL,
  path         TEXT NOT NULL,
  PRIMARY KEY (feedback_id, book_id, path)
);

CREATE TABLE IF NOT EXISTS search_judgement (
  id              BIGSERIAL PRIMARY KEY,
  search_id       BIGINT NOT NULL REFERENCES search_log(id) ON DELETE CASCADE,
  ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
  prompt_version  TEXT NOT NULL,
  provider        TEXT NOT NULL,
  model           TEXT NOT NULL,
  verdict         TEXT NOT NULL REFERENCES search_verdict(verdict),
  UNIQUE (search_id, prompt_version)
);

CREATE TABLE IF NOT EXISTS search_judgement_passage (
  judgement_id  BIGINT NOT NULL REFERENCES search_judgement(id) ON DELETE CASCADE,
  book_id       INTEGER NOT NULL,
  path          TEXT NOT NULL,
  verdict       TEXT NOT NULL REFERENCES passage_verdict(verdict),
  PRIMARY KEY (judgement_id, book_id, path)
);

CREATE TABLE IF NOT EXISTS gap (
  id          BIGSERIAL PRIMARY KEY,
  state       TEXT NOT NULL DEFAULT 'open' REFERENCES gap_state(state),
  label       TEXT NOT NULL DEFAULT '',
  centroid    REAL[] NOT NULL,
  size        INTEGER NOT NULL DEFAULT 0,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A search belongs to at most one gap (UNIQUE on search_id).
CREATE TABLE IF NOT EXISTS gap_question (
  gap_id     BIGINT NOT NULL REFERENCES gap(id) ON DELETE CASCADE,
  search_id  BIGINT NOT NULL UNIQUE REFERENCES search_log(id) ON DELETE CASCADE,
  PRIMARY KEY (gap_id, search_id)
);

-- One row, id = 1. `enabled` defaults to false: the loop is opt-in. Empty
-- judge_provider/judge_model inherit RESEARCH_LLM_PROVIDER/RESEARCH_LLM_MODEL.
CREATE TABLE IF NOT EXISTS growth_settings (
  id              INTEGER PRIMARY KEY CHECK (id = 1),
  enabled         BOOLEAN NOT NULL DEFAULT false,
  daily_at        TEXT NOT NULL DEFAULT '03:00',
  judge_sample    INTEGER NOT NULL DEFAULT 20,
  gap_merge_score REAL NOT NULL DEFAULT 0.80,
  max_llm_calls   INTEGER NOT NULL DEFAULT 80,
  judge_provider  TEXT NOT NULL DEFAULT '',
  judge_model     TEXT NOT NULL DEFAULT ''
);
INSERT INTO growth_settings (id) VALUES (1) ON CONFLICT DO NOTHING;

-- Which job ran the cycle of a day, so the daily scheduler runs once per day.
CREATE TABLE IF NOT EXISTS growth_run (
  day         DATE PRIMARY KEY,
  job_id      TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Growth loop (Fase 2: the book). Additive; schema_version stays '5.0'.
-- A gap is diagnosed, a book is chosen and ingested, and the gap is rechecked.
-- `growth_attempt` and `growth_book` reference neither `book` nor `job`: the
-- history survives a manual book removal and the queue's cleanup.
CREATE TABLE IF NOT EXISTS gap_origin (origin TEXT PRIMARY KEY);
INSERT INTO gap_origin (origin) VALUES ('demand'), ('invented'), ('user')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS gap_diagnosis (diagnosis TEXT PRIMARY KEY);
INSERT INTO gap_diagnosis (diagnosis) VALUES ('missing'), ('misranked')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS book_origin (origin TEXT PRIMARY KEY);
INSERT INTO book_origin (origin) VALUES ('demand'), ('citation'), ('invented'), ('user')
ON CONFLICT DO NOTHING;

-- `failed`: the ingest failed because of the book (coverage, no indexable
-- fragment), excluded for good; `error`: a transient end (outage, hand
-- cancellation, an ingest that never finished), nothing excluded.
CREATE TABLE IF NOT EXISTS attempt_state (state TEXT PRIMARY KEY);
INSERT INTO attempt_state (state) VALUES ('pending'), ('completed'), ('failed'), ('no_candidate'),
  ('error')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS mind_phase (phase TEXT PRIMARY KEY);
INSERT INTO mind_phase (phase) VALUES ('pending'), ('annotated'), ('related'), ('projected')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS llm_role (role TEXT PRIMARY KEY);
INSERT INTO llm_role (role) VALUES ('judge'), ('librarian'), ('inventor'), ('writer')
ON CONFLICT DO NOTHING;

ALTER TABLE gap ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'demand' REFERENCES gap_origin(origin);
ALTER TABLE gap ADD COLUMN IF NOT EXISTS diagnosis TEXT REFERENCES gap_diagnosis(diagnosis);
ALTER TABLE gap ADD COLUMN IF NOT EXISTS evidence JSONB NOT NULL DEFAULT '{}';
ALTER TABLE gap ADD COLUMN IF NOT EXISTS book_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE gap ADD COLUMN IF NOT EXISTS diagnosed_at TIMESTAMPTZ;
ALTER TABLE gap ADD COLUMN IF NOT EXISTS closed_at TIMESTAMPTZ;

ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS daily_limit INTEGER NOT NULL DEFAULT 1;
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS max_book_attempts INTEGER NOT NULL DEFAULT 3;
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS invent_every INTEGER NOT NULL DEFAULT 3;
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS invent_count INTEGER NOT NULL DEFAULT 5;
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS diagnose_questions INTEGER NOT NULL DEFAULT 3;
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS librarian_provider TEXT NOT NULL DEFAULT '';
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS librarian_model TEXT NOT NULL DEFAULT '';
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS inventor_provider TEXT NOT NULL DEFAULT '';
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS inventor_model TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS growth_attempt (
  id               BIGSERIAL PRIMARY KEY,
  gap_id           BIGINT REFERENCES gap(id) ON DELETE SET NULL,
  book_id          INTEGER,
  origin           TEXT NOT NULL REFERENCES book_origin(origin),
  state            TEXT NOT NULL DEFAULT 'pending' REFERENCES attempt_state(state),
  reason           TEXT NOT NULL DEFAULT '',
  shortlist        JSONB NOT NULL DEFAULT '[]',
  questions        JSONB NOT NULL DEFAULT '[]',
  cycle_id         TEXT NOT NULL DEFAULT '',
  ingest_job_id    TEXT NOT NULL DEFAULT '',
  followup_job_id  TEXT NOT NULL DEFAULT '',
  checked          BOOLEAN NOT NULL DEFAULT false,
  outcome          TEXT NOT NULL DEFAULT '',
  served           INTEGER NOT NULL DEFAULT 0,
  total            INTEGER NOT NULL DEFAULT 0,
  error            TEXT NOT NULL DEFAULT '',
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at      TIMESTAMPTZ
);
-- Whether the book was already `completed` at launch: only then is an ingest
-- that ends `skipped` a book that came in another way (D-j).
ALTER TABLE growth_attempt ADD COLUMN IF NOT EXISTS preexisting BOOLEAN NOT NULL DEFAULT false;
-- Whether the gap's `book_attempts` already counts this attempt: a followup
-- run again after a restart does not count it twice.
ALTER TABLE growth_attempt ADD COLUMN IF NOT EXISTS counted BOOLEAN NOT NULL DEFAULT false;
-- Followups the cycle re-enqueued after this attempt's was lost (at most 3).
ALTER TABLE growth_attempt ADD COLUMN IF NOT EXISTS sweeps INTEGER NOT NULL DEFAULT 0;
-- Times the gap check came back `deferred` (3 ⇒ `deferred_out`).
ALTER TABLE growth_attempt ADD COLUMN IF NOT EXISTS deferrals INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS growth_attempt_gap ON growth_attempt (gap_id);
CREATE INDEX IF NOT EXISTS growth_attempt_state ON growth_attempt (state);

CREATE TABLE IF NOT EXISTS growth_book (
  book_id        INTEGER PRIMARY KEY,
  origin         TEXT NOT NULL REFERENCES book_origin(origin),
  gap_id         BIGINT REFERENCES gap(id) ON DELETE SET NULL,
  attempt_id     BIGINT REFERENCES growth_attempt(id) ON DELETE SET NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_day  DATE NOT NULL,
  mind_phase     TEXT NOT NULL DEFAULT 'pending' REFERENCES mind_phase(phase)
);
CREATE INDEX IF NOT EXISTS growth_book_completed_day ON growth_book (completed_day);

CREATE TABLE IF NOT EXISTS growth_author_skip (
  key         TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  reason      TEXT NOT NULL DEFAULT '',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS growth_state (
  id             INTEGER PRIMARY KEY CHECK (id = 1),
  cycles         INTEGER NOT NULL DEFAULT 0,
  last_invented  INTEGER NOT NULL DEFAULT 0
);
INSERT INTO growth_state (id) VALUES (1) ON CONFLICT DO NOTHING;

-- The number each growth_cycle job got, by job id: a job resumed after a
-- failure (POST /jobs/{id}/resume) runs the cycle again and must keep its
-- number, not take the next one (which would also move the inventor's
-- cadence). Cycles from before this table have no row and need none.
CREATE TABLE IF NOT EXISTS growth_cycle_number (
  cycle_id    TEXT PRIMARY KEY,
  number      INTEGER NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS growth_llm_call (
  cycle_id  TEXT NOT NULL,
  role      TEXT NOT NULL REFERENCES llm_role(role),
  calls     INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (cycle_id, role)
);

-- Growth loop (Fase 3: tuning). Additive; schema_version stays '5.0'.
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS tune_min_net_wins INTEGER NOT NULL DEFAULT 3;
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS tune_judge_calls INTEGER NOT NULL DEFAULT 15;

CREATE TABLE IF NOT EXISTS search_config_origin (origin TEXT PRIMARY KEY);
INSERT INTO search_config_origin (origin) VALUES ('env'), ('growth'), ('user') ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS search_config (
  version       INTEGER PRIMARY KEY,
  params        JSONB NOT NULL,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  origin        TEXT NOT NULL REFERENCES search_config_origin(origin),
  active        BOOLEAN NOT NULL DEFAULT false,
  measures      JSONB NOT NULL DEFAULT '{}',
  activated_at  TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS search_config_one_active ON search_config (active) WHERE active;

-- No FK: the history of a search does not depend on the configuration table.
ALTER TABLE search_log ADD COLUMN IF NOT EXISTS config_version INTEGER;
ALTER TABLE gap ADD COLUMN IF NOT EXISTS tune_attempts INTEGER NOT NULL DEFAULT 0;
-- The search_config version the tune stage last rechecked the gap under to a
-- decision (closed or open); NULL: never. No FK, like `config_version`.
ALTER TABLE gap ADD COLUMN IF NOT EXISTS rechecked_config INTEGER;
-- When the gap's last book attempt and last tune were counted: a missing gap
-- is stuck only after a tune that ran after its last book.
ALTER TABLE gap ADD COLUMN IF NOT EXISTS last_book_at TIMESTAMPTZ;
ALTER TABLE gap ADD COLUMN IF NOT EXISTS last_tune_at TIMESTAMPTZ;
-- The (active version, local day) of the last tune attempt counted: at most
-- one per gap per pair.
ALTER TABLE gap ADD COLUMN IF NOT EXISTS tune_counted_config INTEGER;
ALTER TABLE gap ADD COLUMN IF NOT EXISTS tune_counted_day DATE;

-- Growth loop (Fase 4: proposals, diary, inheritance). Additive; schema_version stays '5.0'.
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS writer_provider TEXT NOT NULL DEFAULT '';
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS writer_model TEXT NOT NULL DEFAULT '';

-- An inherited growth book never counts against a day's limit: no completed day.
ALTER TABLE growth_book ALTER COLUMN completed_day DROP NOT NULL;
ALTER TABLE growth_book ADD COLUMN IF NOT EXISTS inherited_from TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS growth_event_kind (kind TEXT PRIMARY KEY);
INSERT INTO growth_event_kind (kind) VALUES ('gap_opened'), ('gap_reopened'), ('gap_diagnosed'),
  ('book_chosen'), ('ingest_launched'), ('ingest_finished'), ('gap_closed'), ('gap_stuck'),
  ('tune_accepted'), ('tune_rejected'), ('concept_route'), ('improvement_written'),
  ('improvement_drafted'), ('budget_exhausted'), ('mind_phase'), ('gap_analysed')
ON CONFLICT DO NOTHING;

-- The diary outlives the gaps and books it names: no foreign keys there.
CREATE TABLE IF NOT EXISTS growth_event (
  id            BIGSERIAL PRIMARY KEY,
  cycle_job_id  TEXT NOT NULL DEFAULT '',
  ts            TIMESTAMPTZ NOT NULL DEFAULT now(),
  kind          TEXT NOT NULL REFERENCES growth_event_kind(kind),
  gap_id        BIGINT,
  book_id       INTEGER,
  data          JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS growth_event_cycle ON growth_event (cycle_job_id, id);
CREATE INDEX IF NOT EXISTS growth_event_gap ON growth_event (gap_id, id);

CREATE TABLE IF NOT EXISTS improvement_kind (kind TEXT PRIMARY KEY);
INSERT INTO improvement_kind (kind) VALUES ('parsing'), ('chunking'), ('retrieval'), ('annotation'), ('other')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS improvement_status (status TEXT PRIMARY KEY);
INSERT INTO improvement_status (status) VALUES ('open'), ('accepted'), ('dismissed'), ('done')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS improvement (
  id              BIGSERIAL PRIMARY KEY,
  gap_id          BIGINT REFERENCES gap(id) ON DELETE SET NULL,
  book_id         INTEGER,
  kind            TEXT NOT NULL REFERENCES improvement_kind(kind),
  title           TEXT NOT NULL,
  evidence        JSONB NOT NULL DEFAULT '{}',
  diagnosis       TEXT NOT NULL DEFAULT '',
  suggestion      TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL DEFAULT 'open' REFERENCES improvement_status(status),
  note            TEXT NOT NULL DEFAULT '',
  drafted         BOOLEAN NOT NULL DEFAULT false,
  prompt_version  TEXT NOT NULL DEFAULT '',
  provider        TEXT NOT NULL DEFAULT '',
  model           TEXT NOT NULL DEFAULT '',
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Drafts the writer refused (not quota): `undrafted` serves these rows last.
ALTER TABLE improvement ADD COLUMN IF NOT EXISTS draft_failures INTEGER NOT NULL DEFAULT 0;
-- One proposal per gap, one per (book, kind): the cycle writes them idempotently.
CREATE UNIQUE INDEX IF NOT EXISTS improvement_one_per_gap ON improvement (gap_id) WHERE gap_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS improvement_one_per_book_kind ON improvement (book_id, kind) WHERE book_id IS NOT NULL;

-- The mind of every book (not only the growth's). Additive; schema_version stays '5.0'.
-- `book_mind` is the one source of a book's mind phase: `growth_book.mind_phase`
-- stays as a column, no longer read or written. `acervo infra start` seeds a row
-- for every completed book; the ingest writes one when it completes a book.
CREATE TABLE IF NOT EXISTS book_mind (
  book_id     INTEGER PRIMARY KEY REFERENCES book(id) ON DELETE CASCADE,
  phase       TEXT NOT NULL REFERENCES mind_phase(phase),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- The time box of one growth_mind run, in minutes; 0 is no limit.
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS mind_max_minutes INTEGER NOT NULL DEFAULT 240;
-- The judge calls one gap_analysis run may spend.
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS analysis_llm_calls INTEGER NOT NULL DEFAULT 40;

-- The daily gap analysis (`gap_analysis` job): which search paths serve each
-- gap's questions, per stage of the gap's latest book. Additive. No foreign
-- key to `gap`: the analysis outlives the gap, like the diary.
CREATE TABLE IF NOT EXISTS analysis_stage (stage TEXT PRIMARY KEY);
INSERT INTO analysis_stage (stage) VALUES ('baseline'), ('after_ingest'), ('after_mind')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS gap_analysis (
  id              BIGSERIAL PRIMARY KEY,
  job_id          TEXT NOT NULL,
  gap_id          BIGINT NOT NULL,
  stage           TEXT NOT NULL REFERENCES analysis_stage(stage),
  fingerprint     TEXT NOT NULL,
  config_version  INTEGER,
  books           JSONB NOT NULL DEFAULT '[]',
  summary         JSONB NOT NULL DEFAULT '{}',
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS gap_analysis_gap ON gap_analysis (gap_id, id);

-- One row per (analysis, question, path). `rank` is the first relevant
-- passage in the path's top 8 (NULL: none); `unknown` says none was found
-- but some passage was still unjudged; `unavailable` (with `unknown`) that the
-- path could not be measured (its mind strategy failed); `deep_rank` (dense
-- only) is the first relevant passage in the 150-long capture.
CREATE TABLE IF NOT EXISTS gap_analysis_path (
  analysis_id     BIGINT NOT NULL REFERENCES gap_analysis(id) ON DELETE CASCADE,
  question        TEXT NOT NULL,
  question_norm   TEXT NOT NULL,
  path            TEXT NOT NULL,
  rank            INTEGER,
  unknown         BOOLEAN NOT NULL DEFAULT false,
  unavailable     BOOLEAN NOT NULL DEFAULT false,
  deep_rank       INTEGER,
  empty           BOOLEAN NOT NULL DEFAULT false,
  took_ms         INTEGER NOT NULL DEFAULT 0,
  top             JSONB NOT NULL DEFAULT '[]',
  causes          JSONB NOT NULL DEFAULT '[]',
  PRIMARY KEY (analysis_id, question_norm, path)
);

CREATE TABLE IF NOT EXISTS schema_version (
  version     TEXT PRIMARY KEY,
  applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO schema_version (version) VALUES ('5.0') ON CONFLICT DO NOTHING;

-- Derived, never stored: the source of truth is book<->subject and
-- book<->author; this is a join.
CREATE OR REPLACE VIEW author_subject AS
  SELECT ba.slug, bs.subject, count(DISTINCT ba.book_id) AS books
    FROM book_author ba
    JOIN book_subject bs USING (book_id)
   WHERE ba.contribution = 'author'
   GROUP BY ba.slug, bs.subject;
