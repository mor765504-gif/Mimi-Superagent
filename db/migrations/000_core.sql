-- 000_core.sql — RECONSTRUCTED SCHEMA. NOT A RECOVERED SCHEMA.
--
-- ============================ READ THIS FIRST ============================
-- These nine tables were created by hand directly against Neon and never had
-- a migration file. Seven were found by inventorying consumer code; task_evidence
-- surfaced only when migration 008 failed with undefined_table, and sync_runs only
-- when the Moodle full sync failed at runtime after that. Code inventory alone is
-- not a complete discovery method; running the system is. On 2026-09-16 the Neon account exceeded its compute quota,
-- the source became unreadable, and a filesystem-wide search found no dump,
-- export, or backup of any kind (see docs/architecture/DATA_BASELINE.json).
--
-- This file is therefore DERIVED FROM CONSUMER SOURCE CODE, not recovered from
-- the original database. It is authorised by ADR-001, which also binds six
-- constraints on its use. Two of them apply directly here:
--
--   * This migration must never be described as a recovered schema, and the
--     migration it belongs to must never be reported as lossless.
--   * Every column below is annotated PROVEN or INFERRED. Nothing may be
--     silently defaulted to a plausible value and then treated as known.
--
-- No historical data is being migrated, so this DDL does not need to match the
-- original byte for byte. It needs to satisfy every live consumer, and that is
-- verified by executing the real consumer statements in
-- db/tests/test_core_schema.py — never by reading this file.
--
-- Evidence used: only version-controlled source code. No chat history, no
-- recollection, no prior documents. Each table lists the files it was derived
-- from, with line numbers as of the releases current on 2026-09-16
-- (attendance af34bcd5f8112916, intelligence-production 59b4a96bda207155).
-- =========================================================================

BEGIN;

-- ---------------------------------------------------------------- sources
-- Derived from:
--   moodle/collector.mjs:59        INSERT ... ON CONFLICT(kind, account_label)
--   collector/collector.mjs:43     same upsert, kind='whatsapp'
--   app/assisthub_api.py:54        same upsert, account_label='integration-test'
--   worker.py:116,121,128          WHERE s.enabled AND s.kind='moodle'
--   worker.py:121                  s.account_label <> 'integration-test'
--   admin.py:32                    SELECT 1 FROM public.sources ORDER BY id FOR SHARE
--
-- id type is PROVEN uuid: 005_shadow_results.sql declares
--   evidence_source_ids uuid[] NOT NULL
-- and worker.py:252 populates it from the source_id of fact rows
--   source_ids = sorted({f['source_id'] for f in live['facts']})
CREATE TABLE IF NOT EXISTS sources (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),  -- PROVEN uuid
  kind                 text NOT NULL,                               -- PROVEN: 'moodle' | 'whatsapp' compared as text
  account_label        text NOT NULL,                               -- PROVEN: compared with <> 'integration-test'
  external_account_id  text,                                        -- PROVEN: written on insert, never read back; nullability INFERRED
  enabled              boolean NOT NULL DEFAULT true,               -- PROVEN: `WHERE s.enabled` and `SET enabled = true`
  created_at           timestamptz NOT NULL DEFAULT now(),          -- INFERRED: not referenced by any consumer
  updated_at           timestamptz NOT NULL DEFAULT now(),          -- INFERRED: not referenced by any consumer
  CONSTRAINT sources_kind_account_label_key UNIQUE (kind, account_label)  -- PROVEN: ON CONFLICT target
);

-- ---------------------------------------------------------------- courses
-- Derived from:
--   moodle/collector.mjs:72        INSERT ... ON CONFLICT(source_id,external_course_id)
--   moodle/collector.mjs:126       SELECT c.name, c.url, c.external_course_id AS "externalId"
--   app/assisthub_api.py:115       SELECT c.external_course_id, c.name, c.url, c.term, c.updated_at
--   collector/collector.mjs:58     SELECT name FROM courses JOIN sources WHERE s.kind='moodle'
--   strategy_sources.py:14         SELECT c.id,c.source_id,c.name ... ORDER BY c.id
--
-- id type INFERRED uuid. No consumer constrains it and no migration references
-- courses(id). uuid is chosen for consistency with sources, assignments and
-- tasks, whose uuid types ARE proven. If the original used bigint, no consumer
-- would notice, because every consumer treats the value opaquely.
CREATE TABLE IF NOT EXISTS courses (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),   -- INFERRED uuid
  source_id           uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,  -- PROVEN: JOIN sources ON s.id=c.source_id
  external_course_id  text NOT NULL,                                -- PROVEN: ON CONFLICT target, selected as "externalId"
  name                text NOT NULL,                                -- PROVEN: selected, and course codes parsed from it
  url                 text,                                         -- PROVEN: written and selected
  term                text,                                         -- PROVEN: selected by app/assisthub_api.py:115
  created_at          timestamptz NOT NULL DEFAULT now(),           -- INFERRED
  updated_at          timestamptz NOT NULL DEFAULT now(),           -- PROVEN: written as now(), ordered by
  CONSTRAINT courses_source_external_key UNIQUE (source_id, external_course_id),  -- PROVEN: ON CONFLICT target
  -- PROVEN necessary: app/assisthub_api.py:122 joins assignments to courses on
  -- BOTH id and source_id, so the composite foreign key below needs this key.
  CONSTRAINT courses_id_source_key UNIQUE (id, source_id)
);

-- ------------------------------------------------------------ assignments
-- Derived from:
--   moodle/collector.mjs:84        INSERT ... ON CONFLICT(source_id,external_assignment_id)
--   app/assisthub_api.py:122       JOIN courses ON c.id=a.course_id AND c.source_id=a.source_id
--   worker.py:116                  selects instructions and created_at
--   moodle/assignment_titles.mjs   title maintenance
--
-- id type is PROVEN uuid: 011_personal_feedback.sql declares
--   assignment_id uuid REFERENCES assignments(id)
CREATE TABLE IF NOT EXISTS assignments (
  id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),  -- PROVEN uuid
  source_id               uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,  -- PROVEN
  course_id               uuid,                                     -- PROVEN: joined to courses.id
  external_assignment_id  text NOT NULL,                            -- PROVEN: ON CONFLICT target
  title                   text,                                     -- PROVEN: written and selected
  due_at                  timestamptz,                              -- PROVEN: ORDER BY a.due_at NULLS LAST
  submission_status       text,                                     -- PROVEN: written and selected
  instructions            text,                                     -- PROVEN: selected by worker.py:116
  content_hash            text,                                     -- PROVEN: written by collector
  raw_json                jsonb,                                    -- PROVEN: raw_json->>'url' is read
  created_at              timestamptz NOT NULL DEFAULT now(),       -- PROVEN: selected by worker.py:116
  updated_at              timestamptz NOT NULL DEFAULT now(),       -- PROVEN: SET updated_at=now()
  CONSTRAINT assignments_source_external_key UNIQUE (source_id, external_assignment_id),  -- PROVEN
  CONSTRAINT assignments_course_fk FOREIGN KEY (course_id, source_id)
    REFERENCES courses (id, source_id) ON DELETE SET NULL  -- PROVEN by the composite join
);

-- ---------------------------------------------------------- announcements
-- Derived from:
--   worker.py:128   SELECT a.id,a.source_id,a.course_id,a.external_announcement_id,
--                          a.title,a.body,a.published_at,a.created_at,a.content_hash
--   admin.py:32     included in intelligence_lock_sources()
--
-- NO WRITER EXISTS anywhere in the current codebase. An exhaustive search for
-- "INSERT INTO announcements" over every .py and .mjs file returned nothing.
-- The table is created so that the reader above returns zero rows instead of
-- raising undefined_table. Column types beyond those named by the SELECT are
-- INFERRED, and will stay unexercised until a writer is built.
CREATE TABLE IF NOT EXISTS announcements (
  id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),  -- INFERRED uuid
  source_id                 uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,  -- PROVEN: JOIN sources
  course_id                 uuid,                                   -- PROVEN: selected
  external_announcement_id  text,                                   -- PROVEN: selected
  title                     text,                                   -- PROVEN: selected
  body                      text,                                   -- PROVEN: selected
  published_at              timestamptz,                            -- PROVEN: selected
  content_hash              text,                                   -- PROVEN: selected
  created_at                timestamptz NOT NULL DEFAULT now(),     -- PROVEN: selected
  CONSTRAINT announcements_source_external_key UNIQUE (source_id, external_announcement_id),  -- INFERRED
  CONSTRAINT announcements_course_fk FOREIGN KEY (course_id, source_id)
    REFERENCES courses (id, source_id) ON DELETE SET NULL  -- INFERRED, mirrors assignments
);

-- ---------------------------------------------------------------- wa_chats
-- Derived from:
--   collector/collector.mjs:75     INSERT ... allowlisted = wa_chats.allowlisted OR EXCLUDED.allowlisted
--   collector/collector.mjs:101    INSERT ... DO UPDATE SET allowlisted = true RETURNING id
--   app/assisthub_api.py:97        JOIN wa_chats c ON c.id=m.chat_id AND c.source_id=m.source_id
--   worker.py:121                  WHERE c.allowlisted
--
-- id type INFERRED uuid, same reasoning as courses.
CREATE TABLE IF NOT EXISTS wa_chats (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),     -- INFERRED uuid
  source_id         uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,  -- PROVEN
  external_chat_id  text NOT NULL,                                  -- PROVEN: ON CONFLICT target
  name              text,                                           -- PROVEN: selected AS chat_name
  chat_type         text,                                           -- PROVEN: 'group' | 'direct' | 'test' written as text
  allowlisted       boolean NOT NULL DEFAULT false,                 -- PROVEN: OR-merged on upsert, filtered on
  created_at        timestamptz NOT NULL DEFAULT now(),             -- INFERRED
  updated_at        timestamptz NOT NULL DEFAULT now(),             -- INFERRED
  CONSTRAINT wa_chats_source_external_key UNIQUE (source_id, external_chat_id),  -- PROVEN
  CONSTRAINT wa_chats_id_source_key UNIQUE (id, source_id)          -- PROVEN by the composite join
);

-- ------------------------------------------------------------- wa_messages
-- Derived from:
--   collector/collector.mjs:112    INSERT ... ON CONFLICT(source_id, external_message_id) DO NOTHING
--   app/assisthub_api.py:97        recent message listing
--   worker.py:121                  fact query, reads raw_json->>'test'
--
-- id type INFERRED uuid. worker.py:121 orders by (sent_at, id), which any
-- sortable type satisfies.
CREATE TABLE IF NOT EXISTS wa_messages (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),  -- INFERRED uuid
  source_id            uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,  -- PROVEN
  chat_id              uuid NOT NULL,                               -- PROVEN: joined to wa_chats.id
  external_message_id  text NOT NULL,                               -- PROVEN: ON CONFLICT target
  sender_external_id   text,                                        -- PROVEN: written and selected
  sender_name          text,                                        -- PROVEN: written and selected
  sent_at              timestamptz,                                 -- PROVEN: written via to_timestamp(), ordered by
  text_body            text,                                        -- PROVEN: written and selected
  content_hash         text,                                        -- PROVEN: sha256 hex written by collector
  raw_json             jsonb,                                       -- PROVEN: raw_json->>'test' is read
  created_at           timestamptz NOT NULL DEFAULT now(),          -- INFERRED
  CONSTRAINT wa_messages_source_external_key UNIQUE (source_id, external_message_id),  -- PROVEN: dedup depends on it
  CONSTRAINT wa_messages_chat_fk FOREIGN KEY (chat_id, source_id)
    REFERENCES wa_chats (id, source_id) ON DELETE CASCADE           -- PROVEN by the composite join
);

-- ------------------------------------------------------------------ tasks
-- Derived from:
--   worker.py:294              INSERT INTO tasks(title,owner,status,due_at,confidence,source_kind)
--   worker.py:291              UPDATE tasks SET ... updated_at=now() WHERE id=%s
--   app/assisthub_api.py:107   WHERE status IN ('candidate','confirmed','active')
--                              ORDER BY due_at NULLS LAST, created_at DESC
--
-- id type is PROVEN uuid: 011_personal_feedback.sql declares
--   task_id uuid PRIMARY KEY REFERENCES tasks(id)
--
-- status values are PROVEN to include candidate/confirmed/active. Other values
-- may exist in the original, so NO CHECK constraint is added — an invented
-- CHECK would be exactly the kind of plausible-looking guess ADR-001 forbids.
CREATE TABLE IF NOT EXISTS tasks (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),          -- PROVEN uuid
  title        text NOT NULL,                                       -- PROVEN: written and selected
  owner        text,                                                -- PROVEN: written, nullable (identity often unknown)
  status       text NOT NULL,                                       -- PROVEN: filtered by IN (...)
  due_at       timestamptz,                                         -- PROVEN: ORDER BY due_at NULLS LAST
  confidence   double precision,                                    -- PROVEN numeric; worker.py:253 computes min() of floats
  source_kind  text,                                                -- PROVEN: written and selected
  created_at   timestamptz NOT NULL DEFAULT now(),                  -- PROVEN: ORDER BY created_at DESC
  updated_at   timestamptz NOT NULL DEFAULT now()                   -- PROVEN: SET updated_at=now()
);

-- ----------------------------------------------------------- task_evidence
-- Derived from:
--   worker.py:314   INSERT INTO task_evidence(task_id,source_id,<field>,excerpt)
--                   SELECT ... WHERE NOT EXISTS(SELECT 1 FROM task_evidence
--                   WHERE task_id=%s AND <field>=%s AND excerpt=%s)
--   worker.py:312   field is chosen from a constant map:
--                     message      -> wa_message_id
--                     assignment   -> assignment_id
--                     announcement -> announcement_id
--   admin.py:45     GRANT SELECT,INSERT ON ... task_evidence TO assisthub_intelligence
--   008_production_runtime_roles.sql revokes on it, which is how its absence
--   was discovered: migration 008 failed with undefined_table.
--
-- Exactly one of the three fact columns is set per row, matching the fact kind.
-- No unique constraint is declared: the writer dedupes with WHERE NOT EXISTS on
-- (task_id, <field>, excerpt), and inventing a unique key here could reject
-- rows the original accepted.
CREATE TABLE IF NOT EXISTS task_evidence (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),   -- INFERRED uuid
  task_id           uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,          -- PROVEN uuid via tasks(id)
  source_id         uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,        -- PROVEN uuid
  wa_message_id     uuid REFERENCES wa_messages(id) ON DELETE CASCADE,             -- PROVEN column name
  assignment_id     uuid REFERENCES assignments(id) ON DELETE CASCADE,             -- PROVEN column name and uuid
  announcement_id   uuid REFERENCES announcements(id) ON DELETE CASCADE,           -- PROVEN column name
  excerpt           text NOT NULL,                                                 -- PROVEN: written and compared
  created_at        timestamptz NOT NULL DEFAULT now(),                            -- INFERRED
  CONSTRAINT task_evidence_exactly_one_fact CHECK (
    (wa_message_id IS NOT NULL)::int
  + (assignment_id IS NOT NULL)::int
  + (announcement_id IS NOT NULL)::int = 1)   -- PROVEN by the constant map in worker.py:312
);
CREATE INDEX IF NOT EXISTS task_evidence_task_idx ON task_evidence (task_id);

-- --------------------------------------------------------------- sync_runs
-- Derived from:
--   moodle/collector.mjs:65   INSERT INTO sync_runs(source_id,status)
--                             VALUES($1,'running') RETURNING id
--   moodle/collector.mjs:94   UPDATE sync_runs SET status='success',
--                             finished_at=now(),items_seen=$2 WHERE id=$1
--
-- Found only by running the system: the Moodle full sync failed at runtime with
-- relation "sync_runs" does not exist, after both the code inventory and the
-- migration run had already completed. Recorded here because it is the second
-- table (after task_evidence) that static inspection missed.
--
-- There is no failure branch: collector.mjs rolls the whole transaction back on
-- error, so a failed run leaves no row at all. No 'failed' status value and no
-- error column are invented here.
CREATE TABLE IF NOT EXISTS sync_runs (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),   -- INFERRED uuid
  source_id    uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,  -- PROVEN uuid
  status       text NOT NULL,                                -- PROVEN values: 'running', 'success'
  items_seen   integer,                                      -- PROVEN: set to courses.length + assignments.length
  started_at   timestamptz NOT NULL DEFAULT now(),           -- INFERRED
  finished_at  timestamptz                                   -- PROVEN: set to now() on success
);
CREATE INDEX IF NOT EXISTS sync_runs_source_started_idx ON sync_runs (source_id, started_at DESC);

-- ------------------------------------------------------------------ indexes
-- Supporting the ORDER BY clauses the consumers actually issue.
CREATE INDEX IF NOT EXISTS wa_messages_sent_at_idx   ON wa_messages (sent_at, id);
CREATE INDEX IF NOT EXISTS wa_messages_chat_idx      ON wa_messages (chat_id);
CREATE INDEX IF NOT EXISTS assignments_due_at_idx    ON assignments (due_at NULLS LAST, updated_at DESC);
CREATE INDEX IF NOT EXISTS assignments_course_idx    ON assignments (course_id);
CREATE INDEX IF NOT EXISTS tasks_status_idx          ON tasks (status);
CREATE INDEX IF NOT EXISTS tasks_due_created_idx     ON tasks (due_at NULLS LAST, created_at DESC);
CREATE INDEX IF NOT EXISTS courses_source_idx        ON courses (source_id);
CREATE INDEX IF NOT EXISTS announcements_source_idx  ON announcements (source_id);

-- ------------------------------------------------------------------ comments
COMMENT ON TABLE sources IS
  'Reconstructed 2026-09-16 from consumer source code per ADR-001. Not recovered from the original database.';
COMMENT ON TABLE announcements IS
  'Reconstructed per ADR-001. Read by worker.py but has no writer anywhere in the current codebase; expected to stay empty until one is built.';

COMMIT;
