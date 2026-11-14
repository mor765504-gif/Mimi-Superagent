"""Pipeline tests against real PostgreSQL in a throwaway schema.

Skipped unless ATTENDANCE_TEST_DATABASE_URL is set. Creates schema
attendance_it_<random>, runs the migration there, and drops it afterwards.
"""
import hashlib
import json
import os
import secrets
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixtures_builder import MGW3681_ORDER, build_docx, tiny_png  # noqa: E402
from test_attendance import MGW_WEEK7_ROWS, vision_payload  # noqa: E402

URL = os.environ.get('ATTENDANCE_TEST_DATABASE_URL')


def direct_url(url):
    # Neon's pooler reuses server sessions across clients, so a session-level
    # SET search_path would leak into other connections of the same role.
    # Tests always use the direct endpoint of the same host.
    return url.replace('-pooler.', '.', 1) if url else url
MIGRATIONS = sorted((Path(__file__).resolve().parents[2] / 'migrations').glob('*.sql'))


class FakeVision:
    def __init__(self, responses):
        self.responses = responses  # sha256 -> payload (or callable)
        self.calls = []

    def extract(self, image, mime, context):
        sha = hashlib.sha256(image).hexdigest()
        self.calls.append(sha)
        return self.responses[sha], {'model': 'fake-vision', 'response_id': f'r{len(self.calls)}', 'usage': {}}


@unittest.skipUnless(URL, 'ATTENDANCE_TEST_DATABASE_URL not set')
class PipelineDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.schema = 'attendance_it_' + secrets.token_hex(4)
        self.conn = psycopg.connect(direct_url(URL), row_factory=dict_row, autocommit=True)
        self.conn.execute(f'CREATE SCHEMA {self.schema}')
        self.conn.execute(f'SET search_path TO {self.schema}')
        for migration in MIGRATIONS:
            self.conn.execute(migration.read_text())

    def tearDown(self):
        self.conn.execute('RESET search_path')
        self.conn.execute(f'DROP SCHEMA {self.schema} CASCADE')
        self.conn.close()

    def post(self, course, post_id, title, week):
        return self.conn.execute(
            '''INSERT INTO attendance_posts(teaching_period,course_code,discussion_id,post_id,post_url,title,posted_at,body_text,week_hint,content_sha256)
               VALUES('S2 2026',%s,%s,%s,%s,%s,%s,'Enclosed attendance code.',%s,%s) RETURNING id''',
            (course, 'd' + post_id, post_id, f'https://learning.monash.edu/mod/forum/discuss.php?d=d{post_id}#p{post_id}', title,
             datetime(2026, 9, 12, tzinfo=timezone.utc), week, 'h' + post_id)).fetchone()['id']

    def image(self, post_id, course, png, week, locator='post:1/image.png', fetch='fetched'):
        sha = hashlib.sha256(png).hexdigest() if png else ''
        return self.conn.execute(
            '''INSERT INTO attendance_assets(post_id,teaching_period,course_code,source_kind,source_url,locator,week_hint,week_hint_source,mime,bytes,sha256,fetch_status,extraction_status,fetch_error)
               VALUES(%s,'S2 2026',%s,'moodle_image','https://learning.monash.edu/tokenpluginfile.php/<token>/1/mod_forum/post/1/image.png',%s,%s,'post_title','image/png',%s,%s,%s,%s,%s)
               RETURNING id''',
            (post_id, course, locator, week, png, sha, fetch, 'pending' if fetch == 'fetched' else 'resource_unreadable',
             None if fetch == 'fetched' else 'image_fetch_failed:403')).fetchone()['id']

    def extracted_source(self, course, key, week, png):
        """Synthetic prior extraction with the same provenance as real facts."""
        pid = self.post(course, key, f'Week {week} fixture attendance', week)
        aid = self.image(pid, course, png, week, locator=f'fixture:{key}')
        self.conn.execute("UPDATE attendance_assets SET extraction_status='extracted', attempts=1, extracted_at=now() WHERE id=%s", (aid,))
        self.conn.execute("""INSERT INTO attendance_extraction_runs(asset_id,attempt,model,outcome,raw_output)
                             VALUES(%s,1,NULL,'fixture_prior_extraction','{"synthetic":true}')""", (aid,))
        return self.conn.execute("""SELECT a.id, a.source_url, a.sha256, p.post_url
                                    FROM attendance_assets a JOIN attendance_posts p ON p.id=a.post_id
                                    WHERE a.id=%s""", (aid,)).fetchone()

    def codes(self, course):
        return self.conn.execute('SELECT * FROM attendance_codes WHERE course_code=%s ORDER BY tutorial_group', (course,)).fetchall()

    def test_I_repeated_announcement_no_duplicate_and_J_edit_reextracts(self):
        from attendance.pipeline import run_once
        from attendance.query import get_my_attendance_codes
        png1 = tiny_png(81)
        rows_v1 = [('Tutorial', 'Tuesday, 15 Sep', '03', '2:00PM', 'MGM3A'), ('Tutorial', 'Tuesday, 15 Sep', '04', '4:00PM', 'MGM4B')]
        vision = FakeVision({hashlib.sha256(png1).hexdigest(): vision_payload(rows_v1)})
        pid = self.post('MGM3782', '900', 'Week 8 International Students Attendance Codes', 8)
        self.image(pid, 'MGM3782', png1, 8)
        now = datetime(2026, 9, 14, 3, tzinfo=timezone.utc)
        run_once(self.conn, vision, fetcher=lambda url: None, now=now)
        run_once(self.conn, vision, fetcher=lambda url: None, now=now)
        # the collector sees the same image again (ON CONFLICT path)
        self.conn.execute('''INSERT INTO attendance_assets(post_id,teaching_period,course_code,source_kind,source_url,locator,week_hint,mime,bytes,sha256,fetch_status)
                             SELECT post_id,teaching_period,course_code,source_kind,source_url,locator,week_hint,mime,bytes,sha256,fetch_status FROM attendance_assets WHERE post_id=%s
                             ON CONFLICT(source_url,locator,sha256) DO UPDATE SET last_seen_at=now()''', (pid,))
        run_once(self.conn, vision, fetcher=lambda url: None, now=now)
        self.assertEqual(len(vision.calls), 1, 'same asset must be extracted exactly once')
        self.assertEqual([(c['tutorial_group'], c['attendance_code']) for c in self.codes('MGM3782')], [('3', 'MGM3A'), ('4', 'MGM4B')])
        result = get_my_attendance_codes(self.conn, 8, now=now)
        mgm = next(c for c in result['courses'] if c['course_code'] == 'MGM3782')
        self.assertEqual((mgm['state'], mgm['attendance_code']), ('code_verified', 'MGM3A'))
        notes1 = self.conn.execute("SELECT count(*) AS n FROM attendance_notifications WHERE course_code='MGM3782'").fetchone()['n']

        # J: lecturer replaces the image -> new sha -> re-extraction, old version superseded
        png2 = tiny_png(82)
        rows_v2 = [('Tutorial', 'Tuesday, 15 Sep', '03', '2:00PM', 'MGM3Z'), ('Tutorial', 'Tuesday, 15 Sep', '04', '4:00PM', 'MGM4B')]
        vision.responses[hashlib.sha256(png2).hexdigest()] = vision_payload(rows_v2)
        new_id = self.image(pid, 'MGM3782', png2, 8)
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE post_id=%s AND id<>%s", (pid, new_id))
        run_once(self.conn, vision, fetcher=lambda url: None, now=now)
        self.assertEqual(len(vision.calls), 2)
        mine = next(c for c in self.codes('MGM3782') if c['tutorial_group'] == '3')
        self.assertEqual((mine['attendance_code'], mine['previous_code'], mine['source_asset_id']), ('MGM3Z', 'MGM3A', new_id))
        self.assertEqual(len(self.codes('MGM3782')), 2)
        kinds = [r['kind'] for r in self.conn.execute("SELECT kind FROM attendance_notifications WHERE course_code='MGM3782' ORDER BY id").fetchall()]
        self.assertIn('code_changed', kinds)
        self.assertEqual(len(kinds), notes1 + 1, 'polling again must not re-notify')

    def test_MGW3681_docx_week7_by_position_end_to_end(self):
        from attendance.pipeline import run_once
        from attendance.query import get_my_attendance_codes
        media = {name: tiny_png(week) for week, name in MGW3681_ORDER.items()}
        docx = build_docx(MGW3681_ORDER, media_bytes=media)
        pid = self.post('MGW3681', '700', 'Reminder on MGW3681 Attendance Codes', None)
        self.conn.execute('''INSERT INTO attendance_assets(post_id,teaching_period,course_code,source_kind,source_url,locator,fetch_status)
                             VALUES(%s,'S2 2026','MGW3681','linked_document','https://docs.google.com/document/d/1F__t9gNxBo_HLkO_ljfGnXxThXfZIYnS/edit','google_document:1F__',%s)''',
                          (pid, 'fetched'))
        week7_sha = hashlib.sha256(tiny_png(7)).hexdigest()
        image7_sha = hashlib.sha256(media['image7.png']).hexdigest()  # belongs to Week 2
        responses = {hashlib.sha256(tiny_png(w)).hexdigest(): {'is_attendance_table': True, 'notes': '', 'rows': []} for w in MGW3681_ORDER}
        responses[week7_sha] = vision_payload(MGW_WEEK7_ROWS)
        responses[image7_sha] = vision_payload([('Tutorial', 'Tuesday, 4 Aug', '03', '10:00AM', 'WRONG')])
        vision = FakeVision(responses)
        week7 = datetime(2026, 9, 8, tzinfo=timezone.utc)
        run_once(self.conn, vision, fetcher=lambda url: docx, limit=50, now=week7)
        asset = self.conn.execute("SELECT * FROM attendance_assets WHERE source_kind='docx_image' AND week_hint=7").fetchone()
        self.assertEqual((asset['sha256'], asset['doc_position'], asset['locator']), (week7_sha, 6, 'week:7:n:0'))
        result = get_my_attendance_codes(self.conn, 7, now=datetime(2026, 9, 8, tzinfo=timezone.utc))
        mgw = next(c for c in result['courses'] if c['course_code'] == 'MGW3681')
        self.assertEqual((mgw['state'], mgw['attendance_code']), ('code_verified', 'VXRJF'))
        self.assertEqual(result['model_calls'], 0)
        # Week 8 is not in the document yet -> not_published (doc was fetched)
        w8 = next(c for c in get_my_attendance_codes(self.conn, 8)['courses'] if c['course_code'] == 'MGW3681')
        self.assertEqual(w8['state'], 'not_published')
        # the docx is fetched again unchanged -> no new assets, no new vision calls
        calls = len(vision.calls)
        run_once(self.conn, vision, fetcher=lambda url: docx, limit=50, now=week7)
        self.assertEqual(len(vision.calls), calls)

    def test_unreadable_document_is_rechecked_on_the_same_cadence(self):
        from attendance.documents import DocumentUnreadable
        from attendance.pipeline import process_linked_documents
        pid = self.post('MGW3681', '701', 'Reminder on MGW3681 Attendance Codes', None)
        self.conn.execute('''INSERT INTO attendance_assets(post_id,teaching_period,course_code,source_kind,source_url,locator,fetch_status)
                             VALUES(%s,'S2 2026','MGW3681','linked_document','https://docs.google.com/document/d/1F__x/edit','google_document:1F__x','fetched')''',
                          (pid,))
        calls = []

        def blocked(url):
            calls.append(url)
            raise DocumentUnreadable('http_401;http_404')
        first = process_linked_documents(self.conn, 'S2 2026', blocked)
        second = process_linked_documents(self.conn, 'S2 2026', blocked)
        self.assertEqual((len(calls), first['unreadable'], second.get('skipped_recent')), (1, 1, 1))

    def test_H_unreadable_image_state(self):
        from attendance.pipeline import run_once
        from attendance.query import get_my_attendance_codes
        pid = self.post('BTW3201', '800', 'WEEK 8 - ATTENDANCE CODE', 8)
        self.image(pid, 'BTW3201', None, 8, fetch='unreadable')
        run_once(self.conn, FakeVision({}), fetcher=lambda url: None)
        btw = next(c for c in get_my_attendance_codes(self.conn, 8)['courses'] if c['course_code'] == 'BTW3201')
        self.assertEqual(btw['state'], 'resource_unreadable')
        self.assertIsNone(btw['attendance_code'])

    def test_vision_gate_skips_reads_that_a_program_rule_settles(self):
        from attendance.pipeline import run_once
        now = datetime(2026, 9, 14, 3, tzinfo=timezone.utc)  # week 8
        png = tiny_png(91)
        vision = FakeVision({hashlib.sha256(png).hexdigest(): vision_payload([('Tutorial', 'Tuesday, 15 Sep', '03', '2:00PM', 'MGM3A')])})
        # past week: never read
        old = self.post('MGM3782', '910', 'Week 7 Attendance Codes', 7)
        past_id = self.image(old, 'MGM3782', tiny_png(92), 7)
        # same bytes in two posts of the same week: read once
        a = self.post('MGM3782', '911', 'Week 8 Attendance Codes', 8)
        self.image(a, 'MGM3782', png, 8, locator='post:911/a.png')
        b = self.post('MGM3782', '912', 'Week 8 Attendance Codes (repost)', 8)
        dup_id = self.image(b, 'MGM3782', png, 8, locator='post:912/a.png')
        # post text already gives my group's code: its image is not read
        c = self.post('MGW3681', '913', 'Week 8 Attendance Codes', 8)
        text = json.dumps({'text': 'Tutorial 3 code: MGW8A', 'tables': []}).encode()
        self.conn.execute(
            """INSERT INTO attendance_assets(post_id,teaching_period,course_code,source_kind,source_url,locator,week_hint,mime,bytes,sha256,fetch_status)
               VALUES(%s,'S2 2026','MGW3681','moodle_text',%s,'body',8,'application/json',%s,%s,'fetched')""",
            (c, 'https://learning.monash.edu/mod/forum/discuss.php?d=d913#p913', text, hashlib.sha256(text).hexdigest()))
        covered_id = self.image(c, 'MGW3681', tiny_png(93), 8, locator='post:913/a.png')
        summary = run_once(self.conn, vision, fetcher=lambda url: None, now=now)
        self.assertEqual(vision.calls, [hashlib.sha256(png).hexdigest()])
        self.assertEqual(summary['assets'].get('skipped:past_week'), 1)
        status = {r['id']: r['extraction_error'] for r in self.conn.execute(
            "SELECT id, extraction_error FROM attendance_assets WHERE extraction_status='superseded'").fetchall()}
        self.assertEqual(status, {past_id: 'skipped:past_week', dup_id: 'skipped:same_image_already_read',
                                  covered_id: 'skipped:post_text_has_my_code'})

    def test_past_week_skip_is_requeued_when_the_calendar_moves_back(self):
        # 2026-10-03: the seed calendar ran one week ahead over the mid-semester
        # break, so Week 9 images posted on 26-29 Sep were skipped as past_week.
        # Correcting the calendar must bring them back to the vision queue.
        from attendance.pipeline import run_once
        now = datetime(2026, 9, 29, 3, tzinfo=timezone.utc)
        self.conn.execute("""UPDATE teaching_weeks SET starts_on = DATE '2026-09-21' + (week - 9) * 7,
                               ends_on = DATE '2026-09-21' + (week - 9) * 7 + 6
                             WHERE teaching_period='S2 2026' AND week >= 9""")  # pre-014 calendar: 29 Sep = week 10
        png = tiny_png(94)
        vision = FakeVision({hashlib.sha256(png).hexdigest(): vision_payload([('Tutorial', 'Wednesday, 30 Sep', '03', '2:00PM', 'MGM9A')])})
        pid = self.post('MGM3782', '920', 'Week 9 Attendance Codes', 9)
        asset_id = self.image(pid, 'MGM3782', png, 9)
        first = run_once(self.conn, vision, fetcher=lambda url: None, now=now)
        self.assertEqual((first['assets'].get('skipped:past_week'), vision.calls), (1, []))
        self.conn.execute("""UPDATE teaching_weeks SET starts_on = DATE '2026-09-28' + (week - 9) * 7,
                               ends_on = DATE '2026-09-28' + (week - 9) * 7 + 6
                             WHERE teaching_period='S2 2026' AND week >= 9""")  # 014: 29 Sep = week 9
        second = run_once(self.conn, vision, fetcher=lambda url: None, now=now)
        self.assertEqual(second['assets'].get('requeued:no_longer_past_week'), 1)
        self.assertEqual(vision.calls, [hashlib.sha256(png).hexdigest()])
        row = self.conn.execute('SELECT extraction_status, extraction_error FROM attendance_assets WHERE id=%s', (asset_id,)).fetchone()
        self.assertEqual((row['extraction_status'], row['extraction_error']), ('extracted', None))

    def test_past_week_requeue_is_idempotent_and_does_not_duplicate_audit(self):
        from attendance.pipeline import requeue_no_longer_past_week
        pid = self.post('MGM3782', 'gc-idempotent', 'Week 9 Attendance Codes', 9)
        aid = self.image(pid, 'MGM3782', tiny_png(101), 9)
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded', extraction_error='skipped:past_week' WHERE id=%s", (aid,))
        self.assertEqual(requeue_no_longer_past_week(self.conn, 'S2 2026', 9), 1)
        self.assertEqual(requeue_no_longer_past_week(self.conn, 'S2 2026', 9), 0)
        row = self.conn.execute('SELECT extraction_status, extraction_error FROM attendance_assets WHERE id=%s', (aid,)).fetchone()
        self.assertEqual((row['extraction_status'], row['extraction_error']), ('pending', None))
        audit = self.conn.execute("SELECT count(*) AS n FROM attendance_extraction_runs WHERE asset_id=%s AND outcome='requeued:no_longer_past_week'", (aid,)).fetchone()
        self.assertEqual(audit['n'], 1)

    def test_past_week_requeue_does_not_restore_still_past_or_unknown_calendar(self):
        from attendance.pipeline import requeue_no_longer_past_week
        pid = self.post('MGM3782', 'gc-still-past', 'Week 8 Attendance Codes', 8)
        aid = self.image(pid, 'MGM3782', tiny_png(102), 8)
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded', extraction_error='skipped:past_week' WHERE id=%s", (aid,))
        for current in (9, 10, None):
            self.assertEqual(requeue_no_longer_past_week(self.conn, 'S2 2026', current), 0)
        row = self.conn.execute('SELECT extraction_status, extraction_error FROM attendance_assets WHERE id=%s', (aid,)).fetchone()
        self.assertEqual((row['extraction_status'], row['extraction_error']), ('superseded', 'skipped:past_week'))
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM attendance_extraction_runs WHERE asset_id=%s', (aid,)).fetchone()['n'], 0)

    def test_past_week_requeue_does_not_resurrect_an_asset_replaced_by_new_bytes(self):
        from attendance.pipeline import requeue_no_longer_past_week
        pid = self.post('MGM3782', 'gc-replaced', 'Week 9 Attendance Codes', 9)
        old = self.image(pid, 'MGM3782', tiny_png(103), 9, locator='post:gc-replaced/image.png')
        # First skipped for being past, then replaced at the same locator. The
        # collector's supersede UPDATE preserves extraction_error on old rows.
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded', extraction_error='skipped:past_week' WHERE id=%s", (old,))
        new = self.image(pid, 'MGM3782', tiny_png(104), 9, locator='post:gc-replaced/image.png')
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE post_id=%s AND locator=%s AND id<>%s AND extraction_status<>'superseded'", (pid, 'post:gc-replaced/image.png', new))
        self.assertEqual(requeue_no_longer_past_week(self.conn, 'S2 2026', 9), 0)
        states = {r['id']:r['extraction_status'] for r in self.conn.execute('SELECT id, extraction_status FROM attendance_assets WHERE post_id=%s', (pid,)).fetchall()}
        self.assertEqual(states, {old:'superseded', new:'pending'})
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM attendance_extraction_runs WHERE asset_id=%s', (old,)).fetchone()['n'], 0)

    def test_explicit_historical_read_returns_verified_code_despite_past_week_gate(self):
        from attendance.pipeline import run_once
        from attendance.query import get_my_attendance_codes
        pid = self.post('MGM3782', 'gc-historical', 'Week 7 Attendance Codes', 7)
        aid = self.image(pid, 'MGM3782', tiny_png(105), 7)
        vision = FakeVision({})
        now = datetime(2026, 10, 3, tzinfo=timezone.utc)  # week 9
        summary = run_once(self.conn, vision, fetcher=lambda url: None, now=now)
        self.assertEqual(summary['assets'].get('skipped:past_week'), 1)
        # The skipped asset remains skipped. The historical fact was verified
        # earlier from separate, still-current evidence for that historical week.
        source = self.extracted_source('MGM3782', 'gc-prior-extraction', 7, tiny_png(106))
        self.conn.execute("""INSERT INTO attendance_codes(teaching_period,course_code,week,activity_type,tutorial_group,class_date,attendance_code,
                             confidence,status,source_kind,raw_extraction_json,source_post_url,source_asset_url,source_asset_id,source_asset_sha256)
                             VALUES('S2 2026','MGM3782',7,'Tutorial','3','2026-09-08','HIST7',1,'verified','moodle_image','{}',%s,%s,%s,%s)""",
                          (source['post_url'], source['source_url'], source['id'], source['sha256']))
        result = get_my_attendance_codes(self.conn, 7, now=now)
        mine = next(c for c in result['courses'] if c['course_code']=='MGM3782')
        self.assertEqual((result['week'], result['current_week'], result['model_calls']), (7, 9, 0))
        self.assertEqual((mine['state'], mine['attendance_code']), ('code_verified', 'HIST7'))
        self.assertEqual(vision.calls, [])
        row = self.conn.execute('SELECT extraction_status, extraction_error FROM attendance_assets WHERE id=%s', (aid,)).fetchone()
        self.assertEqual((row['extraction_status'], row['extraction_error']), ('superseded', 'skipped:past_week'))
        # A historical-week read still requires live support. Retiring that
        # support must preserve the fact and receipts while removing verification.
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE id=%s", (source['id'],))
        stale = get_my_attendance_codes(self.conn, 7, now=now)
        stale_mine = next(c for c in stale['courses'] if c['course_code']=='MGM3782')
        self.assertEqual((stale['week'], stale['current_week'], stale['model_calls']), (7, 9, 0))
        self.assertEqual((stale_mine['state'], stale_mine['attendance_code']), ('extraction_ambiguous', None))
        self.assertEqual(self.codes('MGM3782')[0]['attendance_code'], 'HIST7')
        self.assertEqual(vision.calls, [])

    def test_open_moodle_login_alert_is_surfaced_until_resolved(self):
        from attendance.query import get_my_attendance_codes, render_table
        self.assertIsNone(get_my_attendance_codes(self.conn, 8)['moodle_login_alert'])
        # Same row shape login_monitor.mjs writes.
        self.conn.execute(
            """INSERT INTO attendance_notifications(dedupe_key,kind,teaching_period,course_code,week,message,payload)
               VALUES('moodle_login_required:2026-09-14T01:00:00.000Z','action_required','S2 2026','MOODLE',NULL,
                      'Moodle 登录已失效，请重新登录。','{"reason":"moodle_login_required","down_since":"2026-09-14T01:00:00.000Z"}')""")
        result = get_my_attendance_codes(self.conn, 8)
        alert = result['moodle_login_alert']
        self.assertEqual(alert['status'], 'login_required')
        self.assertEqual(alert['down_since'], '2026-09-14T01:00:00.000Z')
        self.assertIn('重新登录', alert['message'])
        self.assertIn('重新登录', render_table(result).splitlines()[0])
        self.assertEqual(result['model_calls'], 0)
        self.conn.execute("""UPDATE attendance_notifications SET payload = payload || jsonb_build_object('resolved_at', now())
                             WHERE dedupe_key LIKE 'moodle_login_required:%%' AND NOT (payload ? 'resolved_at')""".replace('%%', '%'))
        self.assertIsNone(get_my_attendance_codes(self.conn, 8)['moodle_login_alert'])

    def test_my_attendance_codes_view_only_returns_my_verified_groups(self):
        sources = {}
        def code(course, group, value, status='verified', week=7):
            source = self.extracted_source(course, f'view-{course}-{group}', week, tiny_png(120 + len(sources)))
            sources[(course, group)] = source
            self.conn.execute(
                """INSERT INTO attendance_codes(teaching_period,course_code,week,activity_type,tutorial_group,class_date,attendance_code,
                     confidence,status,source_kind,raw_extraction_json,source_post_url,source_asset_url,source_asset_id,source_asset_sha256)
                   VALUES('S2 2026',%s,%s,'Tutorial',%s,'2026-09-10',%s,1,%s,'moodle_image','{}',%s,%s,%s,%s)""",
                (course, week, group, value, status, source['post_url'], source['source_url'], source['id'], source['sha256']))
        code('MKW1120', '10', '77REK')
        code('MKW1120', '12', 'Z3M2F')
        code('MKW1120', '20', 'YZ2M2')
        code('MGM3782', '3', 'UZ4Z4')
        code('MGM3782', '4', 'AAAAA')
        code('BTW3201', '5', 'BBBBB', status='ambiguous')
        rows = self.conn.execute('SELECT course_code, tutorial_group, attendance_code FROM my_attendance_codes WHERE week=7 ORDER BY course_code').fetchall()
        self.assertEqual([(r['course_code'], r['tutorial_group'], r['attendance_code']) for r in rows],
                         [('MGM3782', '3', 'UZ4Z4'), ('MKW1120', '10', '77REK')])
        comment = self.conn.execute("SELECT obj_description('attendance_codes'::regclass) AS c").fetchone()['c']
        self.assertIn('my_attendance_codes', comment)
        self.conn.execute("UPDATE attendance_assets SET extraction_status='superseded' WHERE id=%s", (sources[('MKW1120', '10')]['id'],))
        current = self.conn.execute('SELECT course_code, tutorial_group, attendance_code FROM my_attendance_codes WHERE week=7 ORDER BY course_code').fetchall()
        self.assertEqual([(r['course_code'], r['tutorial_group'], r['attendance_code']) for r in current], [('MGM3782', '3', 'UZ4Z4')])
        self.conn.execute("UPDATE attendance_codes SET source_asset_sha256='fixture-mismatched-hash' WHERE course_code='MGM3782' AND tutorial_group='3'")
        self.assertEqual(self.conn.execute('SELECT * FROM my_attendance_codes WHERE week=7').fetchall(), [])
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM attendance_codes').fetchone()['n'], 6)



class DirectUrlTests(unittest.TestCase):
    def test_pooler_host_is_rewritten_to_direct_endpoint(self):
        self.assertEqual(direct_url('postgresql://u:p@ep-x-123-pooler.ap-southeast-1.aws.neon.tech/db?sslmode=require'),
                         'postgresql://u:p@ep-x-123.ap-southeast-1.aws.neon.tech/db?sslmode=require')
        self.assertEqual(direct_url('postgresql://u:p@ep-x-123.aws.neon.tech/db'), 'postgresql://u:p@ep-x-123.aws.neon.tech/db')


if __name__ == '__main__':
    unittest.main()
