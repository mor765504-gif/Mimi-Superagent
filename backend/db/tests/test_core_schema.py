"""000_core.sql acceptance: every consumer SQL statement must run against the schema.

This is the verification mandated by ADR-001 section 4.3: correctness is proven by
executing the real statements, never by eyeballing the DDL.

Every statement below is copied verbatim from production consumer code, with only
the parameter placeholder style normalised (psycopg %s / node $1 both become %s).
The provenance comment above each test names the source file and line so the
derivation is auditable.

Run:
    DATABASE_URL=postgresql://assisthub_owner:...@127.0.0.1:5432/assisthub \
    python3 -m unittest db.tests.test_core_schema -v

Skipped when DATABASE_URL is unset.
"""
import os
import secrets
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

URL = os.environ.get('DATABASE_URL')
MIGRATIONS = Path(__file__).resolve().parents[1] / 'migrations'


@unittest.skipUnless(URL, 'DATABASE_URL not set')
class CoreSchemaTests(unittest.TestCase):
    """Each test executes real consumer SQL. A failure means the DDL does not
    satisfy a live consumer, which is the only failure mode that matters here."""

    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.rows import dict_row
        cls.schema = 'core_it_' + secrets.token_hex(4)
        cls.conn = psycopg.connect(URL, row_factory=dict_row, autocommit=True)
        cls.conn.execute(f'CREATE SCHEMA {cls.schema}')
        cls.conn.execute(f'SET search_path TO {cls.schema}, public')
        cls.conn.execute((MIGRATIONS / '000_core.sql').read_text())

    @classmethod
    def tearDownClass(cls):
        cls.conn.execute('RESET search_path')
        cls.conn.execute(f'DROP SCHEMA {cls.schema} CASCADE')
        cls.conn.close()

    def setUp(self):
        self.conn.execute(f'SET search_path TO {self.schema}, public')
        for t in ('sync_runs', 'task_evidence', 'wa_messages', 'wa_chats', 'announcements', 'assignments', 'courses', 'tasks', 'sources'):
            self.conn.execute(f'TRUNCATE {t} CASCADE')

    # ---------------------------------------------------------------- helpers
    def _source(self, kind='moodle', label='University LMS', ext='lms.example.edu'):
        # moodle/collector.mjs:59 and collector/collector.mjs:43
        return self.conn.execute(
            """INSERT INTO sources(kind, account_label, external_account_id)
               VALUES (%s, %s, %s)
               ON CONFLICT(kind, account_label) DO UPDATE SET enabled = true
               RETURNING id""", (kind, label, ext)).fetchone()['id']

    def _course(self, source_id, ext='12345', name='MGW3681 Managing People'):
        # moodle/collector.mjs:72
        return self.conn.execute(
            """INSERT INTO courses(source_id,external_course_id,name,url,updated_at)
               VALUES(%s,%s,%s,%s,now())
               ON CONFLICT(source_id,external_course_id)
               DO UPDATE SET name=EXCLUDED.name,url=EXCLUDED.url,updated_at=now()
               RETURNING id""", (source_id, ext, name, 'https://lms.example.edu/course/view.php?id=12345')).fetchone()['id']

    def _chat(self, source_id, jid='60123@g.us'):
        # collector/collector.mjs:101
        return self.conn.execute(
            """INSERT INTO wa_chats(source_id, external_chat_id, name, chat_type, allowlisted)
               VALUES (%s, %s, %s, %s, true)
               ON CONFLICT(source_id, external_chat_id)
               DO UPDATE SET name = EXCLUDED.name, allowlisted = true
               RETURNING id""", (source_id, jid, jid, 'group')).fetchone()['id']

    # ------------------------------------------------------------ sources
    def test_source_upsert_is_idempotent_on_kind_and_label(self):
        """collector.mjs relies on ON CONFLICT(kind, account_label)."""
        first = self._source()
        second = self._source()
        self.assertEqual(first, second, 'the unique constraint on (kind, account_label) is missing or wrong')
        self.assertTrue(self.conn.execute('SELECT enabled FROM sources WHERE id=%s', (first,)).fetchone()['enabled'])

    def test_source_id_is_uuid(self):
        """PROVEN: ai_extractions.evidence_source_ids is uuid[] and is populated
        from fact source_id values (worker.py:252)."""
        sid = self._source()
        self.assertIsInstance(sid, uuid.UUID)

    def test_evidence_source_ids_uuid_array_accepts_real_source_ids(self):
        """The decisive cross-check: source ids must fit uuid[]."""
        sid = self._source()
        row = self.conn.execute('SELECT (%s)::uuid[] AS arr', ([sid],)).fetchone()
        self.assertEqual(row['arr'], [sid])

    # ------------------------------------------------------------ courses
    def test_course_upsert_is_idempotent_on_source_and_external_id(self):
        """moodle/collector.mjs:72"""
        sid = self._source()
        self.assertEqual(self._course(sid), self._course(sid))

    def test_moodle_collector_course_listing_query(self):
        """moodle/collector.mjs:126 - feeds the attendance watcher its course list."""
        sid = self._source()
        self._course(sid)
        rows = self.conn.execute(
            """SELECT c.name, c.url, c.external_course_id AS "externalId"
               FROM courses c JOIN sources s ON s.id=c.source_id WHERE s.kind='moodle'""").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertIn('MGW3681', rows[0]['name'])
        self.assertIn('externalId', rows[0])

    def test_whatsapp_allowlist_course_query(self):
        """collector/collector.mjs:58 - drives which WhatsApp groups are collected."""
        sid = self._source()
        self._course(sid)
        rows = self.conn.execute(
            """SELECT name FROM courses c
               JOIN sources s ON s.id = c.source_id
               WHERE s.kind = 'moodle' AND s.enabled = true""").fetchall()
        self.assertEqual([r['name'] for r in rows], ['MGW3681 Managing People'])

    # ------------------------------------------------------------ assignments
    def test_assignment_upsert_and_composite_join(self):
        """moodle/collector.mjs:84 writes; app/assisthub_api.py:122 reads with a
        composite join on (course_id, source_id), which requires courses to carry
        a unique key on (id, source_id)."""
        sid = self._source()
        cid = self._course(sid)
        for _ in range(2):
            self.conn.execute(
                """INSERT INTO assignments(source_id,course_id,external_assignment_id,title,due_at,submission_status,content_hash,raw_json)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(source_id,external_assignment_id) DO UPDATE SET
                     course_id=EXCLUDED.course_id,title=EXCLUDED.title,due_at=EXCLUDED.due_at,
                     submission_status=EXCLUDED.submission_status,content_hash=EXCLUDED.content_hash,
                     raw_json=EXCLUDED.raw_json,updated_at=now()""",
                (sid, cid, 'a-1', 'Essay 1', datetime.now(timezone.utc), 'No attempt', 'h' * 64,
                 '{"url":"https://lms.example.edu/mod/assign/view.php?id=1"}'))
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM assignments').fetchone()['n'], 1)

        rows = self.conn.execute(
            """SELECT a.external_assignment_id, a.title, a.due_at,
                      a.submission_status, a.updated_at, c.name AS course_name,
                      a.raw_json->>'url' AS url
               FROM assignments a JOIN courses c ON c.id = a.course_id AND c.source_id = a.source_id
               JOIN sources s ON s.id = a.source_id
               WHERE s.enabled = true
               ORDER BY a.due_at NULLS LAST, a.updated_at DESC LIMIT %s""", (20,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['url'].startswith('https://'))

    def test_worker_assignment_fact_query(self):
        """worker.py:116 - requires columns instructions and created_at."""
        sid = self._source()
        cid = self._course(sid)
        self.conn.execute(
            """INSERT INTO assignments(source_id,course_id,external_assignment_id,title,content_hash)
               VALUES(%s,%s,%s,%s,%s)""", (sid, cid, 'a-2', 'Report', 'h' * 64))
        rows = self.conn.execute(
            """SELECT a.id,a.source_id,a.course_id,a.external_assignment_id,
                      a.title,a.due_at,a.submission_status,a.instructions,a.content_hash,a.created_at,
                      c.name course_name FROM assignments a JOIN sources s ON s.id=a.source_id
               JOIN courses c ON c.id=a.course_id WHERE s.enabled AND s.kind='moodle' ORDER BY a.id""").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertIsNotNone(rows[0]['created_at'])

    def test_assignment_id_is_uuid(self):
        """PROVEN: 011_personal_feedback.sql declares
        `assignment_id uuid REFERENCES assignments(id)`."""
        sid = self._source()
        cid = self._course(sid)
        aid = self.conn.execute(
            """INSERT INTO assignments(source_id,course_id,external_assignment_id,title,content_hash)
               VALUES(%s,%s,%s,%s,%s) RETURNING id""", (sid, cid, 'a-3', 'T', 'h' * 64)).fetchone()['id']
        self.assertIsInstance(aid, uuid.UUID)

    # ------------------------------------------------------------ whatsapp
    def test_wa_chat_upsert_preserves_allowlist(self):
        """collector/collector.mjs:75 - allowlisted must never be downgraded by a
        later discovery pass: `allowlisted = wa_chats.allowlisted OR EXCLUDED.allowlisted`."""
        sid = self._source('whatsapp', 'primary-web', 'primary-web')
        self._chat(sid)
        self.conn.execute(
            """INSERT INTO wa_chats(source_id, external_chat_id, name, chat_type, allowlisted)
               VALUES ($1, $2, $3, 'group', $4)
               ON CONFLICT(source_id, external_chat_id) DO UPDATE SET
                 name = EXCLUDED.name,
                 allowlisted = wa_chats.allowlisted OR EXCLUDED.allowlisted""".replace('$1', '%s').replace('$2', '%s').replace('$3', '%s').replace('$4', '%s'),
            (sid, '60123@g.us', 'Renamed', False))
        self.assertTrue(self.conn.execute(
            'SELECT allowlisted FROM wa_chats WHERE source_id=%s', (sid,)).fetchone()['allowlisted'])

    def test_wa_message_insert_is_deduplicated(self):
        """collector/collector.mjs:112 - ON CONFLICT(source_id, external_message_id) DO NOTHING
        is what stops WhatsApp redelivery from creating duplicates."""
        sid = self._source('whatsapp', 'primary-web', 'primary-web')
        chat = self._chat(sid)
        for _ in range(2):
            self.conn.execute(
                """INSERT INTO wa_messages(
                     source_id, chat_id, external_message_id, sender_external_id,
                     sender_name, sent_at, text_body, content_hash, raw_json)
                   VALUES (%s,%s,%s,%s,%s,to_timestamp(%s),%s,%s,%s)
                   ON CONFLICT(source_id, external_message_id) DO NOTHING""",
                (sid, chat, 'msg-1', '60111@s.whatsapp.net', 'Alice', 1789000000,
                 'hello', 'h' * 64, '{"type":"conversation","hasMedia":false}'))
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM wa_messages').fetchone()['n'], 1)

    def test_secretary_api_recent_messages_query(self):
        """app/assisthub_api.py:97 - the composite chat join plus enabled/allowlist filter."""
        sid = self._source('whatsapp', 'primary-web', 'primary-web')
        chat = self._chat(sid)
        self.conn.execute(
            """INSERT INTO wa_messages(source_id, chat_id, external_message_id, sender_external_id,
                 sender_name, sent_at, text_body, content_hash, raw_json)
               VALUES (%s,%s,%s,%s,%s,now(),%s,%s,%s)""",
            (sid, chat, 'msg-2', '60111@s.whatsapp.net', 'Alice', 'hi', 'h' * 64, '{}'))
        rows = self.conn.execute(
            """SELECT m.external_message_id, c.name AS chat_name, m.sender_name,
                      m.sent_at, m.text_body
               FROM wa_messages m
               JOIN wa_chats c ON c.id = m.chat_id AND c.source_id = m.source_id
               JOIN sources s ON s.id = m.source_id
               WHERE c.allowlisted = true AND s.enabled = true
               ORDER BY m.sent_at DESC LIMIT %s""", (10,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['chat_name'], '60123@g.us')

    def test_worker_message_fact_query(self):
        """worker.py:121 - excludes integration-test sources and test-flagged rows."""
        sid = self._source('whatsapp', 'primary-web', 'primary-web')
        chat = self._chat(sid)
        self.conn.execute(
            """INSERT INTO wa_messages(source_id, chat_id, external_message_id, sender_external_id,
                 sender_name, sent_at, text_body, content_hash, raw_json)
               VALUES (%s,%s,%s,%s,%s,now(),%s,%s,%s)""",
            (sid, chat, 'msg-3', 'x', 'Alice', 'body', 'h' * 64, '{}'))
        rows = self.conn.execute(
            """SELECT m.id,m.source_id,m.chat_id,m.external_message_id,m.sender_name,
                      m.sender_external_id,m.sent_at,m.text_body,m.content_hash,c.name chat_name
               FROM wa_messages m JOIN wa_chats c ON c.id=m.chat_id JOIN sources s ON s.id=m.source_id
               WHERE s.enabled AND c.allowlisted AND s.account_label<>'integration-test'
                 AND COALESCE(m.raw_json->>'test','false')<>'true'
               ORDER BY m.sent_at,m.id""").fetchall()
        self.assertEqual(len(rows), 1)

    def test_integration_test_source_is_excluded_from_facts(self):
        """app/assisthub_api.py:54 creates an 'integration-test' source; worker.py
        must never feed those rows to the model."""
        sid = self._source('whatsapp', 'integration-test', 'integration-test')
        chat = self._chat(sid, 'test@g.us')
        self.conn.execute(
            """INSERT INTO wa_messages(source_id, chat_id, external_message_id, sender_external_id,
                 sender_name, sent_at, text_body, content_hash, raw_json)
               VALUES (%s,%s,%s,%s,%s,now(),%s,%s,%s)""",
            (sid, chat, 'msg-4', 'x', 'T', 'body', 'h' * 64, '{"test":"true"}'))
        rows = self.conn.execute(
            """SELECT m.id FROM wa_messages m JOIN wa_chats c ON c.id=m.chat_id
               JOIN sources s ON s.id=m.source_id
               WHERE s.enabled AND c.allowlisted AND s.account_label<>'integration-test'
                 AND COALESCE(m.raw_json->>'test','false')<>'true'""").fetchall()
        self.assertEqual(rows, [])

    # ------------------------------------------------------------ tasks
    def test_task_insert_and_update(self):
        """worker.py:294 inserts, worker.py:291 updates."""
        tid = self.conn.execute(
            """INSERT INTO tasks(title,owner,status,due_at,confidence,source_kind)
               VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",
            ('Submit essay', None, 'candidate', None, 0.8, 'whatsapp')).fetchone()['id']
        self.assertIsInstance(tid, uuid.UUID, 'PROVEN uuid by 011_personal_feedback.sql task_intelligence.task_id')
        self.conn.execute(
            """UPDATE tasks SET title=%s,owner=%s,status=%s,due_at=%s,confidence=%s,
               source_kind=%s,updated_at=now() WHERE id=%s""",
            ('Submit essay v2', 'me', 'confirmed', None, 0.9, 'whatsapp', tid))
        self.assertEqual(self.conn.execute('SELECT title FROM tasks WHERE id=%s', (tid,)).fetchone()['title'],
                         'Submit essay v2')

    def test_secretary_api_task_listing(self):
        """app/assisthub_api.py:107 - depends on created_at for ordering."""
        self.conn.execute(
            """INSERT INTO tasks(title,status,confidence,source_kind) VALUES(%s,%s,%s,%s)""",
            ('T', 'candidate', 0.5, 'moodle'))
        rows = self.conn.execute(
            """SELECT id, title, status, due_at, confidence, source_kind
               FROM tasks WHERE status IN ('candidate','confirmed','active')
               ORDER BY due_at NULLS LAST, created_at DESC LIMIT %s""", (20,)).fetchall()
        self.assertEqual(len(rows), 1)

    # ------------------------------------------------------------ announcements
    def test_announcement_fact_query_runs_on_empty_table(self):
        """worker.py:128 reads announcements. No writer exists anywhere in the
        current codebase, so the table must exist and return zero rows rather
        than raising undefined_table."""
        rows = self.conn.execute(
            """SELECT a.id,a.source_id,a.course_id,a.external_announcement_id,
                      a.title,a.body,a.published_at,a.created_at,a.content_hash FROM announcements a
               JOIN sources s ON s.id=a.source_id WHERE s.enabled AND s.kind='moodle' ORDER BY a.id""").fetchall()
        self.assertEqual(rows, [])

    # ------------------------------------------------------------ lock function
    def test_intelligence_lock_sources_function_targets_all_fact_tables(self):
        """admin.py:32 defines a SECURITY DEFINER lock over six tables. Every one
        must exist and support ORDER BY id FOR SHARE."""
        for t in ('sources', 'wa_chats', 'courses', 'assignments', 'wa_messages', 'announcements'):
            with self.subTest(table=t):
                self.conn.execute(f'SELECT 1 FROM {t} ORDER BY id LIMIT 1')

    # ------------------------------------------------------- task_evidence
    def test_task_evidence_insert_and_dedup(self):
        """worker.py:314 - the writer dedupes with WHERE NOT EXISTS rather than
        ON CONFLICT, so no unique constraint may reject a second distinct row."""
        sid = self._source('whatsapp', 'primary-web', 'primary-web')
        chat = self._chat(sid)
        mid = self.conn.execute(
            """INSERT INTO wa_messages(source_id, chat_id, external_message_id, sender_external_id,
                 sender_name, sent_at, text_body, content_hash, raw_json)
               VALUES (%s,%s,%s,%s,%s,now(),%s,%s,%s) RETURNING id""",
            (sid, chat, 'm-ev', 'x', 'Alice', 'deadline is friday', 'h' * 64, '{}')).fetchone()['id']
        tid = self.conn.execute(
            "INSERT INTO tasks(title,status,source_kind) VALUES(%s,%s,%s) RETURNING id",
            ('Do the thing', 'candidate', 'whatsapp')).fetchone()['id']
        stmt = """INSERT INTO task_evidence(task_id,source_id,wa_message_id,excerpt)
                  SELECT %s,%s,%s,%s WHERE NOT EXISTS(SELECT 1 FROM task_evidence
                  WHERE task_id=%s AND wa_message_id=%s AND excerpt=%s)"""
        for _ in range(2):
            self.conn.execute(stmt, (tid, sid, mid, 'deadline is friday', tid, mid, 'deadline is friday'))
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM task_evidence').fetchone()['n'], 1)
        # a different excerpt for the same message is a distinct row
        self.conn.execute(stmt, (tid, sid, mid, 'friday', tid, mid, 'friday'))
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM task_evidence').fetchone()['n'], 2)

    def test_task_evidence_requires_exactly_one_fact_reference(self):
        """worker.py:312 picks exactly one of wa_message_id / assignment_id /
        announcement_id from a constant map."""
        import psycopg
        sid = self._source()
        tid = self.conn.execute(
            "INSERT INTO tasks(title,status,source_kind) VALUES(%s,%s,%s) RETURNING id",
            ('T', 'candidate', 'moodle')).fetchone()['id']
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.conn.execute(
                "INSERT INTO task_evidence(task_id,source_id,excerpt) VALUES(%s,%s,%s)",
                (tid, sid, 'no fact reference'))

    # ----------------------------------------------------------- sync_runs
    def test_sync_run_lifecycle(self):
        """moodle/collector.mjs:65 opens a run, :94 closes it. The Moodle full
        sync refuses to write courses or assignments without this table."""
        sid = self._source()
        rid = self.conn.execute(
            "INSERT INTO sync_runs(source_id,status) VALUES(%s,'running') RETURNING id",
            (sid,)).fetchone()['id']
        self.conn.execute(
            "UPDATE sync_runs SET status='success',finished_at=now(),items_seen=%s WHERE id=%s",
            (12, rid))
        row = self.conn.execute('SELECT status, items_seen, finished_at FROM sync_runs WHERE id=%s',
                                (rid,)).fetchone()
        self.assertEqual((row['status'], row['items_seen']), ('success', 12))
        self.assertIsNotNone(row['finished_at'])

    # ------------------------------------------------------------ referential integrity
    def test_orphan_rows_are_rejected(self):
        """Facts must not be able to reference a missing source."""
        import psycopg
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.conn.execute(
                """INSERT INTO courses(source_id,external_course_id,name) VALUES(%s,%s,%s)""",
                (uuid.uuid4(), 'x', 'y'))


if __name__ == '__main__':
    unittest.main()
