"""Google Calendar projection against a fake Google: idempotent create, content-keyed
blocks, drift protection, readback, history, and the client's outcome classes."""
import copy
import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from adapters.gcal_projection import cli, google as google_api, projection
from adapters.gcal_projection.google import (CalendarClient, GoogleConflict, GoogleNotFound, GoogleRejected,
                                             GoogleUnknown)
from assisthub_core import contracts as c

NOW = datetime(2026, 9, 23, 1, 0, tzinfo=timezone.utc)


def iso(hours):
    return (NOW + timedelta(hours=hours)).isoformat()


def schedule(commitments=(), blocks=()):
    groups = {}
    for b in blocks:
        day = b['plan_date']
        groups.setdefault(day, []).append(b)
    return {"commitments": list(commitments), "day_plans": groups, "unplaced": []}


def commitment(event_id="e1", title="MGW3681 Tutorial", start=1, hours=2, source="timetable"):
    return {"event_id": event_id, "title": title, "starts_at": iso(start), "ends_at": iso(start + hours),
            "kind": "SEMI_FIXED", "status": "confirmed", "source": source, "notes": "按过去 8/9 周推断"}


def block(task_id="t1", title="写论文", start=5, hours=1, status="planned"):
    return {'plan_id': 'p1', 'task_id': task_id, 'title': title,
            'plan_date': (NOW + timedelta(days=start-5)).date().isoformat(),
            'minutes': int(hours*60), 'status': status}


class FakeGoogle:
    def __init__(self):
        self.events, self.calls, self.n = {}, [], 0
        self.fail = {}  # op -> exception to raise once

    def _maybe_fail(self, op):
        if op in self.fail:
            raise self.fail.pop(op)

    def _etag(self):
        self.n += 1
        return '"%d"' % self.n

    def insert(self, body):
        self.calls.append(("insert", body["id"]))
        self._maybe_fail("insert")
        if body["id"] in self.events:
            raise GoogleConflict(409, "exists")
        self.events[body["id"]] = dict(body, etag=self._etag())
        return dict(self.events[body["id"]])

    def get(self, event_id):
        self.calls.append(("get", event_id))
        if event_id not in self.events:
            raise GoogleNotFound(404, "gone")
        return dict(self.events[event_id])

    def update(self, event_id, body, etag=None):
        self.calls.append(("update", event_id))
        self._maybe_fail("update")
        self.events[event_id] = dict(body, etag=self._etag())
        return dict(self.events[event_id])

    def delete(self, event_id, etag=None):
        self.calls.append(("delete", event_id))
        self.events.pop(event_id)

    def user_edits(self, event_id, **changes):
        self.events[event_id].update(changes, etag=self._etag())


class CalendarHttp:
    """HTTP boundary with server-side revisions, including edits after a GET snapshot."""
    def __init__(self):
        self.google = FakeGoogle()
        self.requests = []
        self.edit_after_get = False
        self.write_status = None

    def __call__(self, method, url, headers, body, timeout_s):
        if url == google_api.TOKEN_URL:
            return 200, b'{"access_token": "synthetic", "expires_in": 3600}'
        self.requests.append((method, url, dict(headers), body))
        event_id = url.rsplit('/', 1)[-1]
        try:
            if method == 'POST':
                got = self.google.insert(json.loads(body))
            elif method == 'GET':
                got = self.google.get(event_id)
                if self.edit_after_get:
                    self.edit_after_get = False
                    self.google.user_edits(event_id, summary='User changed this after GET')
            else:
                if self.write_status is not None:
                    return self.write_status, b'{"error": {"message": "synthetic failure"}}'
                expected = headers.get('If-Match')
                if expected is not None and expected != self.google.events[event_id]['etag']:
                    return 412, b'{"error": {"message": "revision changed"}}'
                if method == 'PUT':
                    got = self.google.update(event_id, json.loads(body))
                elif method == 'DELETE':
                    self.google.delete(event_id)
                    return 204, b''
                else:
                    raise AssertionError('unexpected method: ' + method)
        except GoogleConflict:
            return 409, b'{}'
        except GoogleNotFound:
            return 404, b'{}'
        return 200, json.dumps(got).encode()

    def client(self):
        return CalendarClient({'client_id': 'synthetic', 'client_secret': 'synthetic',
                               'refresh_token': 'synthetic'}, 'synthetic-calendar',
                              http=self, clock=lambda: 0.0)


class ConditionalReconcileTest(unittest.TestCase):
    def test_concurrent_edit_protects_update_delete_and_insert_retry(self):
        for op in ('update', 'delete', 'insert_retry'):
            with self.subTest(op=op):
                http, state = CalendarHttp(), {}
                client = http.client()
                original = projection.desired_events(schedule([commitment()]))
                projection.reconcile(state, original, client, NOW)
                record = dict(state['events']['event:e1'])
                if op == 'insert_retry':
                    state['events'].clear()  # applied insert whose local receipt was lost
                wanted = {} if op == 'delete' else projection.desired_events(
                    schedule([commitment(title='Core changed title')]))
                http.edit_after_get = True
                result = projection.reconcile(state, wanted, client, NOW)
                gid = projection.google_id('event:e1')
                self.assertIn(gid, http.google.events)
                self.assertEqual(http.google.events[gid]['summary'], 'User changed this after GET')
                self.assertEqual(result['drift'], [{'key': 'event:e1', 'kind': 'etag_changed_during_write'}])
                self.assertEqual((result['created'], result['updated'], result['deleted']), (0, 0, 0))
                self.assertEqual((result['unknown'], result['rejected']), ([], []))
                self.assertEqual(state['events'].get('event:e1'), None if op == 'insert_retry' else record)
                writes = [r for r in http.requests if r[0] in ('PUT', 'DELETE')]
                self.assertEqual(len(writes), 1)
                self.assertEqual(writes[0][2]['If-Match'], record['etag'])
                before = len(http.requests)
                projection.reconcile(state, wanted, client, NOW)
                self.assertEqual(len(http.requests), before)  # drift never rereads and retries

    def test_unchanged_revision_update_and_delete_succeed(self):
        http, state = CalendarHttp(), {}
        client = http.client()
        original = projection.desired_events(schedule([commitment()]))
        self.assertEqual(projection.reconcile(state, original, client, NOW)['created'], 1)
        first_etag = state['events']['event:e1']['etag']
        changed = projection.desired_events(schedule([commitment(title='New title')]))
        result = projection.reconcile(state, changed, client, NOW)
        self.assertEqual(result['updated'], 1)
        self.assertEqual(result['readback_mismatch'], [])
        self.assertEqual(http.requests[-1][2]['If-Match'], first_etag)
        second_etag = state['events']['event:e1']['etag']
        self.assertNotEqual(first_etag, second_etag)
        before = len(http.requests)
        self.assertEqual(projection.reconcile(state, changed, client, NOW)['unchanged'], 1)
        self.assertEqual(len(http.requests), before)
        self.assertEqual(projection.reconcile(state, {}, client, NOW)['deleted'], 1)
        self.assertEqual(http.requests[-1][2]['If-Match'], second_etag)
        self.assertEqual((state['events'], state['drift'], http.google.events), ({}, {}, {}))

    def test_insert_retry_repairs_own_event_with_current_revision(self):
        http, state = CalendarHttp(), {}
        client = http.client()
        projection.reconcile(state, projection.desired_events(schedule([commitment()])), client, NOW)
        expected = state['events']['event:e1']['etag']
        state['events'].clear()
        wanted = projection.desired_events(schedule([commitment(title='Changed before retry')]))
        result = projection.reconcile(state, wanted, client, NOW)
        self.assertEqual(result['created'], 1)
        self.assertEqual(result['drift'], [])
        self.assertEqual(http.requests[-1][2]['If-Match'], expected)
        self.assertEqual(len(http.google.events), 1)

    def test_insert_retry_does_not_adopt_another_owners_event(self):
        http = CalendarHttp()
        wanted = projection.desired_events(schedule([commitment()]))
        body = wanted['event:e1']
        http.google.insert(dict(body, extendedProperties={'private': {'assisthub_key': 'other'}}))
        state = {}
        result = projection.reconcile(state, wanted, http.client(), NOW)
        self.assertEqual(result['drift'], [{'key': 'event:e1', 'kind': 'id_taken_by_other_event'}])
        self.assertEqual(state['events'], {})
        self.assertEqual([r[0] for r in http.requests], ['POST', 'GET'])

    def test_unknown_and_rejected_writes_keep_receipt_without_drift(self):
        for op in ('update', 'delete'):
            for status, bucket in ((503, 'unknown'), (429, 'unknown'), (403, 'rejected')):
                with self.subTest(op=op, status=status):
                    http, state = CalendarHttp(), {}
                    client = http.client()
                    projection.reconcile(state, projection.desired_events(schedule([commitment()])), client, NOW)
                    record = dict(state['events']['event:e1'])
                    wanted = {} if op == 'delete' else projection.desired_events(
                        schedule([commitment(title='New title')]))
                    http.write_status = status
                    result = projection.reconcile(state, wanted, client, NOW)
                    self.assertEqual(len(result[bucket]), 1)
                    self.assertEqual(result[bucket][0]['op'], op)
                    self.assertEqual(state['events']['event:e1'], record)
                    self.assertEqual(state['drift'], {})
                    self.assertEqual(http.requests[-1][2]['If-Match'], record['etag'])


class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.google = FakeGoogle()
        self.state = {}

    def run_pass(self, sched, hours=0):
        return projection.reconcile(self.state, projection.desired_events(sched), self.google,
                                    NOW + timedelta(hours=hours))

    def test_create_then_nothing_to_do(self):
        s = schedule([commitment()], [block()])
        self.assertEqual(self.run_pass(s)["created"], 2)
        again = self.run_pass(s)
        self.assertEqual((again["created"], again["updated"], again["unchanged"]), (0, 0, 2))
        titles = sorted(e["summary"] for e in self.google.events.values())
        self.assertEqual(titles, ["MGW3681 Tutorial（推断）", "□ 写论文（约 1.0 小时）"])
        for event in self.google.events.values():
            self.assertTrue(event["extendedProperties"]["private"]["assisthub_key"])
            self.assertIn("不会覆盖你的改动", event["description"])

    def test_unknown_insert_is_read_back_without_replaying(self):
        s = schedule([commitment()])
        self.google.fail["insert"] = GoogleUnknown("timeout after apply")
        # simulate: Google applied it but the answer was lost
        body = projection.desired_events(s)["event:e1"]
        self.google.events[body["id"]] = dict(body, etag='"x"')
        first = self.run_pass(s)
        self.assertEqual(len(first["unknown"]), 1)
        self.google.calls.clear()
        second = self.run_pass(s)
        self.assertEqual(second["created"], 0)
        self.assertEqual(second['recovery']['status'], 'quarantined')
        self.assertEqual(self.google.calls, [('get', body['id'])])
        self.assertIn('event:e1', self.state['unknown'])
        self.assertEqual(len(self.google.events), 1)  # no duplicate

    def test_replanning_with_the_same_blocks_causes_no_churn(self):
        self.run_pass(schedule(blocks=[block()]))
        replanned = block()
        replanned["plan_id"] = "a-new-id-from-the-next-planning-run"
        summary = self.run_pass(schedule(blocks=[replanned]))
        self.assertEqual((summary["created"], summary["deleted"], summary["updated"]), (0, 0, 0))

    def test_moved_day_is_replaced_and_locking_causes_no_churn(self):
        self.run_pass(schedule(blocks=[block()]))
        moved = self.run_pass(schedule(blocks=[block(start=7)]))
        self.assertEqual((moved["created"], moved["deleted"]), (1, 1))
        confirmed = self.run_pass(schedule(blocks=[block(start=7, status="locked")]))
        self.assertEqual(confirmed["updated"], 0)
        self.assertEqual([e["summary"] for e in self.google.events.values()], ["□ 写论文（约 1.0 小时）"])

    def test_all_day_readback_and_removed_today_cleanup(self):
        s = schedule(blocks=[block(hours=0.5)])
        wanted = projection.desired_events(s)
        body = next(iter(wanted.values()))
        self.assertEqual(body['summary'], '□ 写论文（约 30 分钟）')
        self.assertEqual(body['start'], {'date': '2026-09-23'})
        self.assertEqual(body['end'], {'date': '2026-09-24'})
        self.assertTrue(projection.readback_ok(body, body))
        self.assertFalse(projection.readback_ok(body, dict(body, end={'date': '2026-09-25'})))
        self.run_pass(s)
        self.assertEqual(self.run_pass(schedule(), hours=3)['deleted'], 1)

    def test_work_blocks_are_ignored_and_legacy_future_blocks_cleaned(self):
        key = 'block:t1:' + iso(5) + ':' + iso(6)
        body = projection._body(key, 'old block', iso(5), iso(6), projection.MANAGED_NOTE)
        projection.reconcile(self.state, {key: body}, self.google, NOW)
        wanted = projection.desired_events({'work_blocks': [{'title': 'old block'}]})
        self.assertEqual(wanted, {})
        self.assertEqual(projection.reconcile(self.state, wanted, self.google, NOW)['deleted'], 1)

    def test_multiple_pieces_aggregate_and_closed_pieces_are_ignored(self):
        data = schedule(blocks=[block(hours=1), block(hours=0.5), block(hours=2,status='moved'),
                                block(hours=1,status='done')])
        wanted = projection.desired_events(data)
        self.assertEqual(len(wanted),1)
        body = next(iter(wanted.values()))
        self.assertEqual(body['summary'],'□ 写论文（约 1.5 小时）')
        self.assertNotIn('minutes',body)

    def test_all_day_past_history_is_not_removed(self):
        self.run_pass(schedule(blocks=[block()]))
        self.assertEqual(self.run_pass(schedule(),hours=30)['deleted'],0)
        self.assertEqual(len(self.google.events),1)

    def test_core_day_plan_move_and_completion_reconcile_across_boundary(self):
        from assisthub_core import store
        from assisthub_core.tools import registry
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            core = store.Store(Path(tmp)/'core.db',Path(tmp)/'blobs')
            try:
                task_id = core.command('record_task',{'title':'Synthetic day work'},NOW)['task']['task_id']
                core.command('plan_schedule',{},NOW)
                ctx = registry.ToolContext(lambda:store.open_reader(core.db_path),{},now=lambda:NOW,command=core.command)
                def read_schedule():
                    response = registry.call_tool('get_schedule',{'days':14},ctx)
                    c.validate_tool_response(response)
                    return response['data']
                self.assertEqual(self.run_pass(read_schedule())['created'],1)
                with patch.dict(c.NAMED_TOOLS,{'move_day_plan':'P0'}):
                    moved = registry.call_tool('move_day_plan',{'task_id':task_id,'from_date':'2026-09-23',
                                                             'to_date':'2026-09-25'},ctx)
                    c.validate_tool_response(moved)
                    self.assertTrue(moved['data']['applied'])
                result = self.run_pass(read_schedule())
                self.assertEqual((result['created'],result['deleted']),(1,1))
                core.command('plan_schedule',{},NOW+timedelta(minutes=30))
                self.assertEqual(self.run_pass(read_schedule())['unchanged'],1)
                core.command('complete_task',{'task_id':task_id},NOW)
                self.assertEqual(self.run_pass(read_schedule())['deleted'],1)
            finally:
                core.close()

    def test_phone_edits_are_never_overwritten(self):
        self.run_pass(schedule([commitment()]))
        gid = projection.google_id("event:e1")
        self.google.user_edits(gid, summary="改成线上课")
        changed = commitment(title="MGW3681 Tutorial 改地点")
        summary = self.run_pass(schedule([changed]))
        self.assertEqual(summary["drift"], [{"key": "event:e1", "kind": "edited_on_google"}])
        self.assertEqual(self.google.events[gid]["summary"], "改成线上课")
        # later passes leave it alone too, and so does a delete
        self.assertEqual(self.run_pass(schedule([]))["deleted"], 0)
        self.assertIn(gid, self.google.events)

    def test_a_phone_delete_is_reported_not_recreated(self):
        self.run_pass(schedule([commitment()]))
        gid = projection.google_id("event:e1")
        self.google.user_edits(gid, status="cancelled")
        summary = self.run_pass(schedule([commitment(title="新标题")]))
        self.assertEqual(summary["drift"][0]["kind"], "deleted_on_google")
        self.assertEqual(self.google.events[gid]["status"], "cancelled")

    def test_past_events_are_history(self):
        self.run_pass(schedule([commitment(start=1)]))
        summary = self.run_pass(schedule([]), hours=5)  # the class is over and out of Core's window
        self.assertEqual(summary["deleted"], 0)
        self.assertEqual(len(self.google.events), 1)

    def test_readback_mismatch_is_not_success(self):
        class Lossy(FakeGoogle):
            def insert(self, body):
                got = super().insert(body)
                got["summary"] = "something else"
                return got
        self.google = Lossy()
        summary = self.run_pass(schedule([commitment()]))
        self.assertEqual(summary["readback_mismatch"], ["event:e1"])


class CliTest(unittest.TestCase):
    class Core:
        def __init__(self, data):
            self.data = data

        def tool(self, name, args=None):
            return c.make_tool_response(name, "ok", NOW.isoformat(), data=self.data)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = {"ASSISTHUB_CORE_SOCKET": "x", "ASSISTHUB_GCAL_CALENDAR_ID": "cal@group.calendar.google.com",
                    "ASSISTHUB_GCAL_CREDENTIALS": str(self.tmp / "creds.json"),
                    "ASSISTHUB_GCAL_STATE": str(self.tmp / "state.json")}

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_dry_run_touches_nothing(self):
        google = FakeGoogle()
        with redirect_stdout(io.StringIO()) as out:
            code = cli.main([], env=self.env, core=self.Core(schedule([commitment()])), client=google, now=NOW)
        self.assertEqual(code, 0)
        self.assertEqual(google.calls, [])
        self.assertFalse((self.tmp / "state.json").exists())
        self.assertEqual(json.loads(out.getvalue())["ops"][0]["op"], "create")

    def test_apply_persists_state_and_adopt_takes_ownership_back(self):
        google = FakeGoogle()
        core = self.Core(schedule([commitment()]))
        with redirect_stdout(io.StringIO()):
            cli.main(["--apply"], env=self.env, core=core, client=google, now=NOW)
        gid = projection.google_id("event:e1")
        google.user_edits(gid, summary="手机上改的")
        core.data = schedule([commitment(title="秘书的新版本")])
        with redirect_stdout(io.StringIO()):
            cli.main(["--apply"], env=self.env, core=core, client=google, now=NOW)
        self.assertEqual(google.events[gid]["summary"], "手机上改的")
        with redirect_stdout(io.StringIO()):
            cli.main(["--apply", "--adopt", "event:e1"], env=self.env, core=core, client=google, now=NOW)
        self.assertEqual(google.events[gid]["summary"], "秘书的新版本（推断）")
        state = json.loads((self.tmp / "state.json").read_text())
        self.assertEqual(state["drift"], {})

    def test_apply_needs_settings(self):
        env = {"ASSISTHUB_CORE_SOCKET": "x"}
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--apply"], env=env, core=self.Core(schedule()), now=NOW), 2)

    def test_conditional_conflict_is_persisted_and_blocks_later_passes(self):
        for op in ('update', 'delete', 'mapped_adopt'):
            with self.subTest(op=op):
                path = self.tmp / ('state-' + op + '.json')
                env = dict(self.env, ASSISTHUB_GCAL_STATE=str(path))
                http = CalendarHttp()
                core = self.Core(schedule([commitment()]))

                def apply(*args):
                    with redirect_stdout(io.StringIO()) as out:
                        code = cli.main(['--apply', *args], env=env, core=core, client=http.client(), now=NOW)
                    self.assertEqual(code, 0)
                    return json.loads(out.getvalue())

                apply()
                original = json.loads(path.read_text())
                if op == 'mapped_adopt':
                    # Explicit adoption of a mapped event may repair a conflict;
                    # edits after that conflict GET still must fail If-Match.
                    client = http.client()
                    original_get = client.get
                    gets = 0

                    def raced_get(gid):
                        nonlocal gets
                        gets += 1
                        http.edit_after_get = gets == 2
                        return original_get(gid)

                    client.get = raced_get
                    http.client = lambda: client
                core.data = schedule() if op == 'delete' else schedule([commitment(title='New title')])
                http.edit_after_get = op != 'mapped_adopt'
                result = apply(*(['--adopt', 'event:e1'] if op == 'mapped_adopt' else []))
                self.assertEqual(result['drift'], [{'key': 'event:e1', 'kind': 'etag_changed_during_write'}])
                saved = json.loads(path.read_text())
                self.assertEqual(saved['events'], original['events'])
                self.assertEqual(saved['drift']['event:e1'],
                                 {'kind': 'etag_changed_during_write', 'at': NOW.isoformat()})
                before = len(http.requests)
                core.data = schedule()  # restart/reload must also block later deletion
                self.assertEqual(apply()['deleted'], 0)
                self.assertEqual(len(http.requests), before)
                self.assertEqual(http.google.events[projection.google_id('event:e1')]['summary'],
                                 'User changed this after GET')
                if op == 'mapped_adopt':
                    # A definite rejection preserves trust, allowing a later
                    # explicit takeover once the concurrent editor has stopped.
                    core.data = schedule([commitment(title='New title')])
                    http.edit_after_get = False
                    http.client = lambda: client
                    client.get = original_get
                    before = len(http.requests)
                    result = apply('--adopt', 'event:e1')
                    self.assertEqual(result['created'], 1)
                    self.assertEqual([r[0] for r in http.requests[before:]], ['GET', 'POST', 'GET', 'PUT'])
                    saved = json.loads(path.read_text())
                    remote = http.google.events[projection.google_id('event:e1')]
                    self.assertEqual(saved['drift'], {})
                    self.assertEqual(saved.get('unknown', {}), {})
                    self.assertEqual(saved['events']['event:e1']['etag'], remote['etag'])
                    self.assertEqual(saved['events']['event:e1']['hash'], projection.content_hash(remote))
                    self.assertEqual(remote['summary'], 'New title（推断）')


class RestoreGuardTest(unittest.TestCase):
    """Copied real sidecar -> CLI -> real CalendarClient -> synthetic HTTP."""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / 'restored.json'
        self.env = {'ASSISTHUB_GCAL_CALENDAR_ID': 'synthetic-calendar',
                    'ASSISTHUB_GCAL_CREDENTIALS': str(self.tmp / 'creds.json'),
                    'ASSISTHUB_GCAL_STATE': str(self.path)}
        self.http = CalendarHttp()
        self.core = CliTest.Core(schedule([commitment()]))
        self.state = {'version': 1}
        projection.reconcile(self.state, projection.desired_events(self.core.data), self.http.client(), NOW)
        self.record = dict(self.state['events']['event:e1'])
        self.gid = self.record['google_id']
        self.http.requests.clear()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def restore(self):
        source = self.tmp / 'backup.json'
        source.write_text(json.dumps(self.state))
        shutil.copy2(source, self.path)

    def apply(self, *args):
        with redirect_stdout(io.StringIO()) as out:
            code = cli.main(['--apply', *args], env=self.env, core=self.core,
                            client=self.http.client(), now=NOW)
        return code, json.loads(out.getvalue())

    def saved(self):
        return json.loads(self.path.read_text())

    def test_restored_unknown_never_puts_even_with_adopt_or_restart(self):
        self.state['unknown'] = {'event:e1': {'op': 'update', 'detail': 'lost response'}}
        self.state['drift']['event:e1'] = {'kind': 'edited_on_google', 'at': NOW.isoformat()}
        self.restore()
        self.core.data = schedule([commitment(title='New current title')])
        for _ in range(2):
            code, result = self.apply('--adopt', 'event:e1')
            self.assertEqual(code, 0)
            self.assertEqual([r[0] for r in self.http.requests], ['GET'])
            self.assertEqual(self.saved()['events']['event:e1'], self.record)
            self.assertEqual(self.saved()['unknown'], self.state['unknown'])
            self.assertEqual(self.saved()['drift'], self.state['drift'])
            self.assertEqual(result['recovery']['status'], 'quarantined')
            self.assertEqual((result['created'], result['updated'], result['deleted']), (0, 0, 0))
            self.http.requests.clear()

    def test_missing_unknown_create_is_not_replayed(self):
        self.state['events'].clear()
        self.state['unknown'] = {'event:e1': {'op': 'create', 'google_id': self.gid}}
        self.http.google.events.clear()
        self.restore()
        code, result = self.apply('--adopt', 'event:e1')
        self.assertEqual(code, 0)
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertEqual(result['recovery']['outcomes']['event:e1'], 'not_found')
        self.assertIn('event:e1', self.saved()['unknown'])
        self.assertEqual(result['created'], 0)

    def test_unknown_delete_is_not_replayed(self):
        self.state['unknown'] = {'event:e1': {'op': 'delete'}}
        self.restore()
        self.core.data = schedule()
        self.apply('--adopt', 'event:e1')
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertIn(self.gid, self.http.google.events)
        self.assertEqual(self.saved()['events']['event:e1'], self.record)

    def test_restore_checks_unchanged_mapping_for_phone_drift(self):
        self.restore()
        self.http.google.user_edits(self.gid, summary='Phone version')
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertEqual(result['drift'], [{'key': 'event:e1', 'kind': 'edited_on_google'}])
        self.assertEqual(self.saved()['events']['event:e1'], self.record)

    def test_complete_get_phase_precedes_legitimate_projection_writes(self):
        self.core.data = schedule([commitment(), commitment('e2')])
        projection.reconcile(self.state, projection.desired_events(self.core.data), self.http.client(), NOW)
        self.http.requests.clear()
        self.restore()
        self.core.data = schedule([commitment(title='New title'), commitment('e2', title='Second title')])
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual([r[0] for r in self.http.requests[:2]], ['GET', 'GET'])
        self.assertEqual(result['updated'], 2)
        puts = [r for r in self.http.requests if r[0] == 'PUT']
        self.assertEqual(len(puts), 2)
        self.assertEqual(puts[0][2]['If-Match'], self.record['etag'])
        self.assertEqual(result['recovery']['coverage'], {'expected': 2, 'checked': 2, 'complete': True})

    def test_incomplete_get_coverage_blocks_all_writes_and_retries_readonly(self):
        self.restore()
        self.core.data = schedule([commitment(title='New title'), commitment('e2')])
        original_http = self.http
        def failed_get(method, url, headers, body, timeout_s):
            if method == 'GET' and url.endswith(projection.google_id('event:e2')):
                original_http.requests.append((method, url, headers, body))
                return 503, b'{}'
            return original_http(method, url, headers, body, timeout_s)
        self.http.client = lambda: CalendarClient(
            {'client_id': 'synthetic', 'client_secret': 'synthetic', 'refresh_token': 'synthetic'},
            'synthetic-calendar', http=failed_get, clock=lambda: 0.0)
        for _ in range(2):
            code, result = self.apply('--adopt', 'event:e1')
            self.assertEqual(code, 2)
            self.assertEqual(result['recovery']['status'], 'partial')
            self.assertFalse(result['recovery']['coverage']['complete'])
            self.assertTrue(all(r[0] == 'GET' for r in self.http.requests))
            self.assertEqual(self.saved()['events']['event:e1'], self.record)

    def test_applied_unmapped_current_event_is_confirmed_without_post_or_put(self):
        self.state['events'].clear()
        self.restore()
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertEqual(self.saved()['events']['event:e1'], self.record)
        self.assertEqual(result['recovery']['outcomes']['event:e1'], 'confirmed_current')

    def test_equivalent_time_representation_confirms_without_hash_migration(self):
        for representation in ('z', 'offset', 'timeZone'):
            for after_get in (False, True):
                with self.subTest(representation=representation, after_get=after_get):
                    self.state['events'].clear()
                    self.restore()
                    body = projection.desired_events(schedule([commitment()]))['event:e1']
                    current = json.loads(json.dumps(dict(body, etag=self.record['etag'])))
                    for boundary in ('start', 'end'):
                        if representation == 'z':
                            current[boundary]['dateTime'] = current[boundary]['dateTime'].replace('+00:00', 'Z')
                        elif representation == 'offset':
                            current[boundary]['dateTime'] = ('2026-09-23T10:00:00+08:00' if boundary == 'start'
                                                             else '2026-09-23T12:00:00+08:00')
                        else:
                            current[boundary]['timeZone'] = 'UTC'
                    self.http.google.events[self.gid] = current
                    client = CalendarHttp.client(self.http)
                    if after_get:
                        self.http.google.events.pop(self.gid)
                        insert = client.insert

                        def raced_insert(body):
                            self.http.google.events[self.gid] = current
                            return insert(body)

                        client.insert = raced_insert
                    self.http.client = lambda: client
                    self.http.requests.clear()
                    code, result = self.apply()
                    self.assertEqual(code, 0)
                    self.assertEqual(result['recovery']['outcomes']['event:e1'], 'confirmed_current')
                    self.assertEqual(self.saved()['events']['event:e1'], self.record)
                    self.assertNotIn('event:e1', self.saved().get('unknown', {}))
                    self.assertEqual([r[0] for r in self.http.requests],
                                     ['GET', 'POST', 'GET'] if after_get else ['GET'])

    def test_matching_time_but_changed_description_stays_quarantined(self):
        for description in ('different description', None):
            with self.subTest(description=description):
                self.state['events'].clear()
                self.restore()
                body = projection.desired_events(schedule([commitment()]))['event:e1']
                current = dict(body, etag=self.record['etag'])
                if description is None:
                    current.pop('description')
                else:
                    current['description'] = description
                self.http.google.events[self.gid] = current
                self.http.requests.clear()
                code, result = self.apply('--adopt', 'event:e1')
                self.assertEqual(code, 0)
                self.assertEqual(result['recovery']['status'], 'quarantined')
                self.assertIn('event:e1', self.saved()['unknown'])
                self.assertEqual(self.saved()['events'], {})
                self.assertEqual([r[0] for r in self.http.requests], ['GET'])

    def test_unmapped_old_effect_is_quarantined_instead_of_repaired(self):
        self.state['events'].clear()
        self.restore()
        self.core.data = schedule([commitment(title='New title')])
        code, result = self.apply('--adopt', 'event:e1')
        self.assertEqual(code, 0)
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertEqual(result['recovery']['status'], 'quarantined')
        self.assertEqual(self.http.google.events[self.gid]['summary'], 'MGW3681 Tutorial（推断）')
        self.assertIn('event:e1', self.saved()['unknown'])

    def test_unmapped_effect_appearing_after_recovery_get_never_puts(self):
        original_body = dict(self.http.google.events[self.gid])
        for adopt in (False, True):
            with self.subTest(adopt=adopt):
                self.state['events'].clear()
                self.restore()
                self.http.requests.clear()
                self.http.google.events.pop(self.gid)
                old_body = dict(original_body)
                client = CalendarHttp.client(self.http)
                insert = client.insert

                def raced_insert(body):
                    self.http.google.events[self.gid] = old_body
                    return insert(body)

                client.insert = raced_insert
                self.http.client = lambda: client
                self.core.data = schedule([commitment(title='New title')])
                code, result = self.apply(*(['--adopt', 'event:e1'] if adopt else []))
                self.assertEqual(code, 0)
                self.assertEqual([r[0] for r in self.http.requests], ['GET', 'POST', 'GET'])
                self.assertEqual(result['recovery']['status'], 'quarantined')
                self.assertIn('event:e1', self.saved()['unknown'])
                self.assertEqual(self.http.google.events[self.gid], old_body)
                self.http.requests.clear()
                self.apply('--adopt', 'event:e1')
                self.assertEqual([r[0] for r in self.http.requests], ['GET'])

    def test_unmapped_conflict_requires_owned_current_content_and_revision(self):
        original = copy.deepcopy(self.http.google.events[self.gid])
        changes = ({'extendedProperties': {'private': {'assisthub_key': 'other'}}},
                   {'etag': 7}, {'id': 'other'}, {'description': 'old note'}, {'status': 'cancelled'})
        for change in changes:
            with self.subTest(change=change):
                self.state['events'].clear()
                self.restore()
                self.http.google.events.clear()
                current = dict(copy.deepcopy(original), **change)
                client = CalendarHttp.client(self.http)
                insert = client.insert

                def raced_insert(body):
                    self.http.google.events[self.gid] = current
                    return insert(body)

                client.insert = raced_insert
                self.http.client = lambda: client
                self.http.requests.clear()
                code, result = self.apply('--adopt', 'event:e1')
                self.assertEqual(code, 0)
                self.assertEqual(result['recovery']['status'], 'quarantined')
                self.assertIn('event:e1', self.saved()['unknown'])
                self.assertEqual(self.saved()['events'], {})
                self.assertEqual([r[0] for r in self.http.requests], ['GET', 'POST', 'GET'])

    def test_unknown_write_receipt_survives_copy_and_blocks_replay(self):
        self.restore()
        self.core.data = schedule([commitment(title='New title')])
        self.http.write_status = 503
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual(len(result['unknown']), 1)
        self.assertEqual(self.saved().get('unknown', {}).get('event:e1', {}).get('op'), 'update')
        self.state = self.saved()
        self.restore()
        self.http.requests.clear()
        self.http.write_status = None
        self.apply('--adopt', 'event:e1')
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertEqual(self.http.google.events[self.gid]['summary'], 'MGW3681 Tutorial（推断）')

    def test_interrupted_write_intent_survives_and_blocks_restart(self):
        for op in ('create', 'update', 'delete'):
            for phase in ('before', 'after'):
                with self.subTest(op=op, phase=phase):
                    self.http = CalendarHttp()
                    self.core.data = schedule([commitment()])
                    self.state = {'version': 1}
                    projection.reconcile(self.state, projection.desired_events(self.core.data), self.http.client(), NOW)
                    self.record = dict(self.state['events']['event:e1'])
                    if op == 'create':
                        self.state['events'].clear()
                        self.http.google.events.clear()
                    self.restore()
                    self.core.data = schedule() if op == 'delete' else schedule([commitment(title='New title')])
                    method = {'create': 'POST', 'update': 'PUT', 'delete': 'DELETE'}[op]
                    durable_at_request = []

                    def interrupted_http(verb, url, headers, body, timeout_s):
                        if verb == method and url != google_api.TOKEN_URL:
                            durable_at_request.append(self.saved().get('pending', {}))
                            if phase == 'after':
                                self.http(verb, url, headers, body, timeout_s)
                            raise KeyboardInterrupt('synthetic crash')
                        return self.http(verb, url, headers, body, timeout_s)

                    client = CalendarClient({'client_id': 'synthetic', 'client_secret': 'synthetic',
                                             'refresh_token': 'synthetic'}, 'synthetic-calendar',
                                            http=interrupted_http, clock=lambda: 0.0)
                    with self.assertRaises(KeyboardInterrupt), redirect_stdout(io.StringIO()):
                        cli.main(['--apply'], env=self.env, core=self.core, client=client, now=NOW)
                    self.assertEqual(durable_at_request[0].get('event:e1', {}).get('op'), op)
                    self.assertEqual(self.saved()['pending']['event:e1']['op'], op)
                    self.http.requests.clear()
                    code, result = self.apply('--adopt', 'event:e1')
                    self.assertEqual(code, 0)
                    self.assertEqual([r[0] for r in self.http.requests], ['GET'])
                    self.assertEqual(result['recovery']['status'], 'quarantined')
                    self.assertEqual(self.saved()['unknown']['event:e1']['op'], op)
                    self.assertEqual(self.saved().get('pending', {}), {})

    def test_unknown_is_saved_before_a_later_event_crashes(self):
        self.restore()
        self.core.data = schedule([commitment(title='New title'), commitment('e2')])
        self.http.write_status = 503

        def interrupted_http(method, url, headers, body, timeout_s):
            if method == 'POST' and url != google_api.TOKEN_URL:
                raise RuntimeError('second event crashed')
            return self.http(method, url, headers, body, timeout_s)

        client = CalendarClient({'client_id': 'synthetic', 'client_secret': 'synthetic',
                                 'refresh_token': 'synthetic'}, 'synthetic-calendar',
                                http=interrupted_http, clock=lambda: 0.0)
        with self.assertRaises(RuntimeError), redirect_stdout(io.StringIO()):
            cli.main(['--apply'], env=self.env, core=self.core, client=client, now=NOW)
        self.assertEqual(self.saved().get('unknown', {}).get('event:e1', {}).get('op'), 'update')
        self.http.requests.clear()
        self.http.write_status = None
        self.core.data = schedule([commitment(title='New title')])
        self.apply('--adopt', 'event:e1')
        self.assertTrue(all(r[0] == 'GET' for r in self.http.requests))
        self.assertEqual(self.http.google.events[self.gid]['summary'], 'MGW3681 Tutorial（推断）')

    def test_atomic_intent_checkpoint_fsyncs_file_and_directory_before_request(self):
        from unittest.mock import patch
        self.restore()
        self.core.data = schedule([commitment(title='New title')])
        events = []
        fsync, replace = os.fsync, os.replace

        def synced(fd):
            events.append('directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
            return fsync(fd)

        def replaced(source, target):
            events.append('replace')
            return replace(source, target)

        def observed_http(method, url, headers, body, timeout_s):
            if method == 'PUT':
                self.assertEqual(events, ['file', 'replace', 'directory'])
                self.assertEqual(self.saved()['pending']['event:e1'], {
                    'op': 'update', 'google_id': self.gid, 'etag': '"1"',
                    'hash': projection.content_hash(projection.desired_events(self.core.data)['event:e1']),
                    'at': NOW.isoformat()})
            return self.http(method, url, headers, body, timeout_s)

        client = CalendarClient({'client_id': 'synthetic', 'client_secret': 'synthetic',
                                 'refresh_token': 'synthetic'}, 'synthetic-calendar',
                                http=observed_http, clock=lambda: 0.0)
        with patch.object(cli.os, 'fsync', synced), patch.object(cli.os, 'replace', replaced):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(['--apply'], env=self.env, core=self.core, client=client, now=NOW), 0)
        self.assertEqual(events[-3:], ['file', 'replace', 'directory'])
        self.assertEqual(self.saved().get('pending', {}), {})
        self.assertEqual(self.saved()['events']['event:e1']['etag'], '"2"')
        self.assertEqual(list(self.tmp.glob('*.tmp')), [])

    def test_failed_intent_checkpoint_prevents_external_write(self):
        from unittest.mock import patch
        original = dict(self.http.google.events[self.gid])
        for failure in ('file_fsync', 'replace', 'directory_fsync'):
            with self.subTest(failure=failure):
                self.http.google.events[self.gid] = dict(original)
                self.restore()
                self.core.data = schedule([commitment(title='New title')])
                self.http.requests.clear()
                before = self.path.read_bytes()
                fsync = os.fsync

                def failed_fsync(fd):
                    directory = stat.S_ISDIR(os.fstat(fd).st_mode)
                    if directory == (failure == 'directory_fsync'):
                        raise OSError('synthetic fsync failure')
                    return fsync(fd)

                target = 'replace' if failure == 'replace' else 'fsync'

                def failed_replace(*args):
                    raise OSError('synthetic rename failure')

                replacement = failed_replace if failure == 'replace' else failed_fsync
                with patch.object(cli.os, target, replacement), self.assertRaises(OSError):
                    self.apply()
                self.assertEqual([r[0] for r in self.http.requests], ['GET'])
                self.assertEqual(self.http.google.events[self.gid]['etag'], '"1"')
                if failure != 'directory_fsync':
                    self.assertEqual(self.path.read_bytes(), before)
                else:
                    self.assertEqual(self.saved()['pending']['event:e1']['op'], 'update')
                self.assertEqual(list(self.tmp.glob('*.tmp')), [])

    def test_interrupted_result_checkpoint_retains_durable_pending(self):
        from unittest.mock import patch
        self.restore()
        self.core.data = schedule([commitment(title='New title')])
        replace = os.replace
        writes = 0

        def interrupted_replace(source, target):
            nonlocal writes
            writes += 1
            if writes == 2:
                raise KeyboardInterrupt('crash saving result')
            return replace(source, target)

        with patch.object(cli.os, 'replace', interrupted_replace), self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.assertEqual(self.saved()['events']['event:e1'], self.record)
        self.assertEqual(self.saved()['pending']['event:e1']['op'], 'update')
        self.assertEqual(self.http.google.events[self.gid]['summary'], 'New title（推断）')
        self.http.requests.clear()
        self.apply('--adopt', 'event:e1')
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertEqual(self.saved()['unknown']['event:e1']['detail'], 'interrupted_pending')

    def test_incompatible_state_is_preserved_and_blocks_adopt(self):
        valid = copy.deepcopy(self.state)
        for change, reason in (({'version': 99}, 'unsupported state version'),
                               ({'unknown': ['event:e1']}, 'invalid unknown'),
                               ({'events': {'event:e1': {}}}, 'invalid mapping'),
                               ({'pending': ['event:e1']}, 'invalid pending'),
                               ({'pending': {'event:e1': {'op': 'update'}}}, 'invalid pending')):
            with self.subTest(change=change):
                self.state = copy.deepcopy(valid)
                self.state.update(change)
                self.restore()
                before = self.path.read_bytes()
                with self.assertRaisesRegex(projection.IncompatibleState, '^' + reason + '$'):
                    projection.validate_state(self.saved())
                code, result = self.apply('--adopt', 'event:e1')
                self.assertEqual(code, 2)
                self.assertEqual(result['recovery']['status'], 'incompatible')
                self.assertEqual(self.http.requests, [])
                self.assertEqual(self.path.read_bytes(), before)


    def test_ordinary_projection_entry_cannot_replay_restored_unknown(self):
        self.state['unknown'] = {'event:e1': {'op': 'update'}}
        self.restore()
        loaded = self.saved()
        wanted = projection.desired_events(schedule([commitment(title='New title')]))
        result = projection.reconcile(loaded, wanted, self.http.client(), NOW, adopt=['event:e1'])
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertEqual(result['updated'], 0)
        self.assertEqual(loaded['events']['event:e1'], self.record)

    def test_partial_core_schedule_cannot_mean_no_events(self):
        self.restore()
        before = self.path.read_bytes()
        self.core.tool = lambda name, args: c.make_tool_response(name, 'unknown', NOW.isoformat(), data=schedule())
        with redirect_stdout(io.StringIO()):
            code = cli.main(['--apply'], env=self.env, core=self.core, client=self.http.client(), now=NOW)
        self.assertEqual(code, 2)
        self.assertEqual(self.http.requests, [])
        self.assertEqual(self.path.read_bytes(), before)

    def test_sparse_get_cannot_be_complete_coverage(self):
        self.state['events'].clear()
        self.restore()
        self.http.google.events[self.gid] = {'id': self.gid}
        code, result = self.apply()
        self.assertEqual(code, 2)
        self.assertEqual(result['recovery']['status'], 'partial')
        self.assertFalse(result['recovery']['coverage']['complete'])
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])

    def test_missing_optional_description_is_local_drift_not_partial(self):
        self.core.data = schedule([commitment(), commitment('e2')])
        projection.reconcile(self.state, projection.desired_events(self.core.data), self.http.client(), NOW)
        self.restore()
        self.http.google.user_edits(self.gid)
        self.http.google.events[self.gid].pop('description')
        self.core.data = schedule([commitment(title='New e1'), commitment('e2', title='New e2')])
        self.http.requests.clear()
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertTrue(result['recovery']['coverage']['complete'])
        self.assertEqual(result['drift'], [{'key': 'event:e1', 'kind': 'edited_on_google'}])
        self.assertEqual(result['updated'], 1)
        writes = [r for r in self.http.requests if r[0] == 'PUT']
        self.assertEqual(len(writes), 1)
        self.assertTrue(writes[0][1].endswith(projection.google_id('event:e2')))
        self.assertNotIn('description', self.http.google.events[self.gid])
        self.http.requests.clear()
        code, result = self.apply('--adopt', 'event:e1')
        self.assertEqual(code, 0)
        self.assertEqual(result['created'], 1)
        writes = [r for r in self.http.requests if r[0] == 'PUT']
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][2]['If-Match'], '"3"')
        self.assertIn('description', self.http.google.events[self.gid])

    def _assert_description_only_adopt(self, description):
        self.restore()
        self.http.google.user_edits(self.gid, description=description)
        if description is None:
            self.http.google.events[self.gid].pop('description')
        expected = projection.desired_events(self.core.data)['event:e1']
        code, result = self.apply('--adopt', 'event:e1')
        self.assertEqual(code, 0)
        self.assertEqual(result['created'], 1)
        self.assertEqual(result['readback_mismatch'], [])
        self.assertEqual([r[0] for r in self.http.requests], ['GET', 'POST', 'GET', 'PUT'])
        remote = self.http.google.events[self.gid]
        self.assertEqual(remote['description'], expected['description'])
        self.assertEqual(remote['summary'], expected['summary'])
        self.assertEqual(remote['start'], expected['start'])
        self.assertEqual(remote['end'], expected['end'])
        self.assertEqual(self.saved()['events']['event:e1']['hash'], projection.content_hash(remote))
        self.assertEqual(self.saved()['events']['event:e1']['etag'], remote['etag'])
        self.assertEqual(self.saved()['drift'], {})
        self.http.requests.clear()
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual(result['unchanged'], 1)
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])

    def test_mapped_adopt_restores_deleted_description_only(self):
        self._assert_description_only_adopt(None)

    def test_mapped_adopt_restores_modified_description_only(self):
        self._assert_description_only_adopt('Phone note')

    def test_mapped_adopt_write_checkpoints_preserve_mapping_and_drift(self):
        self.restore()
        self.http.google.user_edits(self.gid, description='Phone note')
        self.apply()
        drift = self.saved()['drift']['event:e1']
        self.http.requests.clear()
        checkpoints = []

        def observed_http(method, url, headers, body, timeout_s):
            if method in ('POST', 'PUT') and url != google_api.TOKEN_URL:
                saved = self.saved()
                self.assertEqual(saved['events']['event:e1'], self.record)
                self.assertEqual(saved['drift']['event:e1'], drift)
                self.assertEqual(saved['pending']['event:e1']['op'],
                                 'create' if method == 'POST' else 'update')
                checkpoints.append(method)
            return self.http(method, url, headers, body, timeout_s)

        client = CalendarClient({'client_id': 'synthetic', 'client_secret': 'synthetic',
                                 'refresh_token': 'synthetic'}, 'synthetic-calendar',
                                http=observed_http, clock=lambda: 0.0)
        self.http.client = lambda: client
        code, result = self.apply('--adopt', 'event:e1')
        self.assertEqual(code, 0)
        self.assertEqual(result['created'], 1)
        self.assertEqual(checkpoints, ['POST', 'PUT'])
        self.assertEqual(self.saved()['drift'], {})
        self.assertEqual(self.saved().get('pending', {}), {})
        self.assertEqual(self.saved()['events']['event:e1']['etag'], self.http.google.events[self.gid]['etag'])

    def test_mapped_adopt_description_readback_mismatch_preserves_trust(self):
        self.restore()
        self.http.google.user_edits(self.gid, description='Phone note')
        update = self.http.google.update

        def lossy_update(gid, body, etag=None):
            got = update(gid, body, etag)
            self.http.google.events[gid]['description'] = 'Description was not restored'
            return dict(got, description='Description was not restored')

        self.http.google.update = lossy_update
        code, result = self.apply('--adopt', 'event:e1')
        self.assertEqual(code, 0)
        self.assertEqual(result['readback_mismatch'], ['event:e1'])
        self.assertEqual(result['created'], 0)
        self.assertEqual(self.saved()['events']['event:e1'], self.record)
        self.assertEqual(self.saved()['drift']['event:e1']['kind'], 'edited_on_google')
        self.assertEqual(self.saved().get('pending', {}), {})
        self.http.requests.clear()
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual(result['unchanged'], 0)
        self.assertEqual(self.http.requests, [])

    def _assert_missing_optional_field_is_local(self, field, null=False):
        self.core.data = schedule([commitment(), commitment('e2')])
        projection.reconcile(self.state, projection.desired_events(self.core.data), self.http.client(), NOW)
        self.restore()
        self.http.google.user_edits(self.gid)
        remote = self.http.google.events[self.gid]
        if field == 'private':
            remote['extendedProperties'] = {'shared': {'unrelated': 'preserved'}}
            if null:
                remote['extendedProperties']['private'] = None
        elif null:
            remote[field] = None
        else:
            remote.pop(field)
        edited = copy.deepcopy(remote)
        self.core.data = schedule([commitment(), commitment('e2', title='New e2')])
        self.http.requests.clear()
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertTrue(result['recovery']['coverage']['complete'])
        kind = 'edited_on_google' if field == 'summary' else 'id_taken_by_other_event'
        self.assertEqual(result['drift'], [{'key': 'event:e1', 'kind': kind}])
        self.assertEqual(result['updated'], 1)
        writes = [r for r in self.http.requests if r[0] == 'PUT']
        self.assertEqual(len(writes), 1)
        self.assertTrue(writes[0][1].endswith(projection.google_id('event:e2')))
        self.assertEqual(self.http.google.events[self.gid], edited)
        self.assertEqual(self.saved()['events']['event:e1'], self.record)
        self.assertEqual(self.saved().get('unknown', {}), {})
        self.http.requests.clear()
        code, result = self.apply('--adopt', 'event:e1')
        self.assertEqual(code, 0)
        self.assertTrue(result['recovery']['coverage']['complete'])
        if field == 'summary':
            self.assertEqual(result['created'], 1)
            self.assertEqual(self.http.google.events[self.gid]['summary'],
                             projection.desired_events(self.core.data)['event:e1']['summary'])
            self.assertEqual(self.saved()['drift'], {})
        else:
            self.assertEqual(result['created'], 0)
            self.assertTrue(all(r[0] in ('GET', 'POST') for r in self.http.requests))
            self.assertEqual(self.http.google.events[self.gid], edited)
            self.assertEqual(self.saved()['drift']['event:e1']['kind'], kind)
            self.assertEqual(self.saved()['events']['event:e1'], self.record)

    def test_missing_extended_properties_is_local_ownership_drift(self):
        state, events = copy.deepcopy(self.state), copy.deepcopy(self.http.google.events)
        for null in (False, True):
            with self.subTest(null=null):
                self.state, self.http.google.events = copy.deepcopy(state), copy.deepcopy(events)
                self._assert_missing_optional_field_is_local('extendedProperties', null)

    def test_missing_private_properties_is_local_ownership_drift(self):
        state, events = copy.deepcopy(self.state), copy.deepcopy(self.http.google.events)
        for null in (False, True):
            with self.subTest(null=null):
                self.state, self.http.google.events = copy.deepcopy(state), copy.deepcopy(events)
                self._assert_missing_optional_field_is_local('private', null)

    def test_missing_summary_is_local_drift(self):
        self._assert_missing_optional_field_is_local('summary')

    def test_missing_required_recovery_fields_blocks_all_writes(self):
        original = copy.deepcopy(self.http.google.events[self.gid])
        for field in ('id', 'etag', 'start', 'end'):
            with self.subTest(field=field):
                self.restore()
                remote = copy.deepcopy(original)
                remote.pop(field)
                self.http.google.events[self.gid] = remote
                self.core.data = schedule([commitment(), commitment('e2')])
                self.http.requests.clear()
                code, result = self.apply('--adopt', 'event:e1')
                self.assertEqual(code, 2)
                self.assertEqual(result['recovery']['status'], 'partial')
                self.assertFalse(result['recovery']['coverage']['complete'])
                self.assertEqual(result['recovery']['outcomes']['event:e1'], 'unavailable')
                self.assertTrue(all(r[0] == 'GET' for r in self.http.requests))
                self.assertEqual(self.saved()['events']['event:e1'], self.record)

    def test_new_unknown_is_immediately_reported_as_quarantined(self):
        self.restore()
        self.core.data = schedule([commitment(title='New title')])
        self.http.write_status = 503
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual(result['recovery']['status'], 'quarantined')
        self.assertEqual(self.saved()['recovery']['quarantined'], ['event:e1'])

    def test_valid_key_continues_while_old_unknown_mapping_and_history_survive(self):
        self.state['unknown'] = {'event:e1': {'op': 'update'}}
        self.restore()
        self.core.data = schedule([commitment('e2')])
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual(result['created'], 1)
        self.assertEqual(self.saved()['events']['event:e1'], self.record)
        # History retention must not erase a quarantined key's mapping or ETag.
        loaded = self.saved()
        projection.reconcile(loaded, {}, self.http.client(), NOW + timedelta(days=40))
        self.assertEqual(loaded['events']['event:e1'], self.record)
        self.assertEqual(loaded['unknown'], self.state['unknown'])

    def test_confirmed_current_projection_can_change_on_next_pass(self):
        self.state['events'].clear()
        self.restore()
        self.apply()
        self.http.requests.clear()
        self.core.data = schedule([commitment(title='New title')])
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual(result['updated'], 1)
        self.assertEqual([r[0] for r in self.http.requests], ['GET', 'PUT'])
        self.assertEqual(self.http.requests[-1][2]['If-Match'], self.record['etag'])

    def test_copied_ready_observation_does_not_authorize_skipping_get(self):
        self.restore()
        self.apply()
        self.state = self.saved()
        self.assertEqual(self.state['recovery']['status'], 'ready')
        self.restore()
        self.http.google.user_edits(self.gid, summary='Phone title')
        self.http.requests.clear()
        code, result = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual([r[0] for r in self.http.requests], ['GET'])
        self.assertEqual(result['drift'][0]['kind'], 'edited_on_google')

    def test_unreadable_sidecar_remains_intact(self):
        self.path.write_bytes(b'{broken-json')
        before = self.path.read_bytes()
        code, result = self.apply('--adopt', 'event:e1')
        self.assertEqual(code, 2)
        self.assertEqual(result['recovery']['status'], 'incompatible')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.http.requests, [])


class ClientTest(unittest.TestCase):
    CREDS = {"client_id": "cid", "client_secret": "s3cret", "refresh_token": "r3fresh"}

    def client(self, replies):
        self.requests = []

        def http(method, url, headers, body, timeout_s):
            self.requests.append((method, url, headers, body))
            reply = replies.pop(0)
            return reply[0], json.dumps(reply[1]).encode()
        return CalendarClient(self.CREDS, "cal@group.calendar.google.com", http=http, clock=lambda: 0.0)

    TOKEN = (200, {"access_token": "at", "expires_in": 3600})

    def test_refresh_once_and_calendar_path(self):
        cl = self.client([self.TOKEN, (200, {"id": "ah1", "etag": '"1"'}), (200, {"id": "ah1"})])
        cl.insert({"id": "ah1"})
        cl.get("ah1")
        self.assertEqual(len(self.requests), 3)
        self.assertIn("calendars/cal%40group.calendar.google.com/events", self.requests[1][1])
        self.assertEqual(self.requests[1][2]["Authorization"], "Bearer at")

    def test_outcome_classes(self):
        for status, exc in ((404, GoogleNotFound), (410, GoogleNotFound), (409, GoogleConflict),
                            (400, GoogleRejected), (403, GoogleRejected), (429, GoogleUnknown),
                            (503, GoogleUnknown)):
            cl = self.client([self.TOKEN, (status, {"error": {"message": "x"}})])
            with self.assertRaises(exc):
                cl.get("ah1")

    def test_failed_refresh_never_echoes_secrets(self):
        cl = self.client([(400, {"error": "invalid_grant", "error_description": "r3fresh expired"})])
        with self.assertRaises(GoogleRejected) as cm:
            cl.get("ah1")
        for secret in ("s3cret", "r3fresh"):
            self.assertNotIn(secret, str(cm.exception))

    def test_missing_credentials_are_refused(self):
        with self.assertRaises(ValueError):
            CalendarClient({"client_id": "x"}, "cal")

    def test_update_and_delete_send_exact_if_match(self):
        cl = self.client([self.TOKEN, (200, {'etag': '"8"'}), (204, {})])
        body = {'summary': 'Synthetic title'}
        self.assertEqual(cl.update('ah1', body, etag='"7"')['etag'], '"8"')
        cl.delete('ah1', etag='"8"')
        self.assertEqual([r[0] for r in self.requests], ['POST', 'PUT', 'DELETE'])
        self.assertEqual(self.requests[1][2]['If-Match'], '"7"')
        self.assertEqual(self.requests[2][2]['If-Match'], '"8"')
        self.assertEqual(json.loads(self.requests[1][3]), body)
        self.assertIsNone(self.requests[2][3])
        self.assertNotIn('If-Match', self.requests[0][2])

    def test_conditional_parameters_remain_optional(self):
        cl = self.client([self.TOKEN, (200, {}), (204, {})])
        cl.update('ah1', {})
        cl.delete('ah1')
        for request in self.requests:
            self.assertNotIn('If-Match', request[2])

    def test_412_has_distinct_precondition_outcome(self):
        self.assertTrue(hasattr(google_api, 'GooglePreconditionFailed'))
        for method in ('update', 'delete'):
            with self.subTest(method=method):
                cl = self.client([self.TOKEN, (412, {'error': {'message': 'changed'}})])
                with self.assertRaises(google_api.GooglePreconditionFailed) as cm:
                    if method == 'update':
                        cl.update('ah1', {}, etag='"7"')
                    else:
                        cl.delete('ah1', etag='"7"')
                self.assertEqual(cm.exception.status, 412)
                self.assertNotIsInstance(cm.exception, (GoogleRejected, GoogleUnknown, GoogleConflict))





class AuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "client.json").write_text(json.dumps({"installed": {
            "client_id": "cid.apps.googleusercontent.com", "client_secret": "s3cret"}}))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_start_then_finish(self):
        from urllib.parse import parse_qs, urlparse
        from adapters.gcal_projection import auth
        url = auth.start(self.tmp / "client.json", self.tmp / "pending.json")
        q = parse_qs(urlparse(url).query)
        self.assertEqual(q["scope"][0].split(), list(auth.SCOPES))  # calendar, gmail, drive
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(oct((self.tmp / "pending.json").stat().st_mode & 0o777), "0o600")
        requests = []

        def http(method, url_, headers, body, timeout_s):
            requests.append((method, url_, body))
            if "oauth2" in url_ and b"authorization_code" in body:
                return 200, json.dumps({"refresh_token": "r3fresh", "access_token": "a",
                                        "scope": " ".join(auth.SCOPES)}).encode()
            if "oauth2" in url_:
                return 200, json.dumps({"access_token": "a", "expires_in": 3600}).encode()
            return 200, json.dumps({"id": "abc@group.calendar.google.com"}).encode()
        pasted = "http://localhost:1/?state=%s&code=4/xyz&scope=%s" % (q["state"][0], auth.SCOPE)
        cal = auth.finish(self.tmp / "pending.json", self.tmp / "creds.json", pasted, http=http)
        self.assertEqual(cal, "abc@group.calendar.google.com")
        creds = json.loads((self.tmp / "creds.json").read_text())
        self.assertEqual(creds["refresh_token"], "r3fresh")
        self.assertEqual(creds["scopes"], sorted(auth.SCOPES))
        self.assertEqual(oct((self.tmp / "creds.json").stat().st_mode & 0o777), "0o600")
        self.assertFalse((self.tmp / "pending.json").exists())
        self.assertIn(b"code_verifier", requests[0][2])

    def test_a_url_from_another_consent_is_refused(self):
        from adapters.gcal_projection import auth
        auth.start(self.tmp / "client.json", self.tmp / "pending.json")
        with self.assertRaises(ValueError):
            auth.finish(self.tmp / "pending.json", self.tmp / "creds.json",
                        "http://localhost:1/?state=forged&code=x", http=None)
        self.assertFalse((self.tmp / "creds.json").exists())

    def test_a_consent_without_the_calendar_permission_is_refused(self):
        from urllib.parse import parse_qs, urlparse
        from adapters.gcal_projection import auth
        q = parse_qs(urlparse(auth.start(self.tmp / "client.json", self.tmp / "pending.json")).query)

        def http(method, url_, headers, body, timeout_s):
            return 200, json.dumps({"refresh_token": "r", "scope": "openid"}).encode()
        with self.assertRaises(GoogleRejected):
            auth.finish(self.tmp / "pending.json", self.tmp / "creds.json",
                        "http://localhost:1/?state=%s&code=x" % q["state"][0], http=http)
        self.assertFalse((self.tmp / "creds.json").exists())

class StablePlannerCalendarTransportTest(unittest.TestCase):
    """Actual Store planner → schedule → projection → CalendarClient → HTTP boundary."""
    def setUp(self):
        from assisthub_core import store as st
        self.tmp=Path(tempfile.mkdtemp())
        self.store=st.Store(self.tmp/'core.db',self.tmp/'blobs')
        self.http=CalendarHttp()
        self.client=self.http.client()
        self.state={}
        self.work=self.store.command('record_task',{'title':'Synthetic long work'},NOW)['task']['task_id']
        self.store.conn.execute('UPDATE tasks SET estimate_minutes=1200 WHERE task_id=?',(self.work,))
        self.store.conn.commit()

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp)

    def project(self):
        from assisthub_core.events import get_schedule
        wanted=projection.desired_events(get_schedule(self.store.conn,NOW,14))
        return wanted,projection.reconcile(self.state,wanted,self.client,NOW)

    def test_actual_create_repeat_noop_and_minimal_update_readback(self):
        first=self.store.command('plan_schedule',{},NOW)
        wanted,receipt=self.project()
        self.assertGreater(receipt['created'],2)
        self.assertEqual(receipt['readback_mismatch'],[])
        for key,body in wanted.items():
            got=self.client.get(body['id'])
            self.assertTrue(projection.readback_ok(body,got))
            self.assertEqual(got['extendedProperties']['private']['assisthub_key'],key)
        before=[tuple(r) for r in self.store.conn.execute('SELECT * FROM day_plans ORDER BY plan_id')]
        calls=len(self.http.requests)
        repeat=self.store.command('plan_schedule',{},NOW+timedelta(seconds=1))
        again,receipt=self.project()
        self.assertFalse(repeat['applied'])
        self.assertEqual(repeat['plan_run_id'],first['plan_run_id'])
        self.assertEqual(len(self.http.requests),calls)
        self.assertEqual(again,wanted)
        self.assertEqual(before,[tuple(r) for r in self.store.conn.execute('SELECT * FROM day_plans ORDER BY plan_id')])
        # Increase effort: unchanged assignments keep IDs/content; only last day's
        # minutes update and any necessary new day is created.
        self.store.conn.execute('UPDATE tasks SET estimate_minutes=1260 WHERE task_id=?',(self.work,))
        self.store.conn.commit()
        self.store.command('plan_schedule',{},NOW)
        changed,receipt=self.project()
        self.assertEqual(receipt['updated'],1)
        self.assertEqual(receipt['deleted'],0)
        self.assertEqual(receipt['readback_mismatch'],[])
        puts=[req for req in self.http.requests[calls:] if req[0]=='PUT']
        self.assertEqual(len(puts),1)
        self.assertIn('If-Match',puts[0][2])
        for body in changed.values():
            self.assertTrue(projection.readback_ok(body,self.client.get(body['id'])))

    def test_manual_move_plus_new_due_changes_only_necessary_keys(self):
        self.store.command('plan_schedule',{},NOW)
        old,_=self.project()
        self.store.command('move_day_plan',{'task_id':self.work,'from_date':'2026-09-25','to_date':'2026-09-29'},NOW)
        urgent=self.store.command('record_task',{'title':'Synthetic urgent','due':'2026-09-25'},NOW)['task']['task_id']
        self.store.command('plan_schedule',{},NOW)
        new,result=self.project()
        moved='day:%s:2026-09-29'%self.work
        retired='day:%s:2026-09-25'%self.work
        self.assertIn(moved,new)
        self.assertNotIn(retired,new)
        self.assertEqual(result['deleted'],1)
        self.assertEqual(result['created'],2)  # manual target and new urgent task
        self.assertEqual(result['updated'],0)
        for key in old.keys()&new.keys():
            self.assertEqual(old[key],new[key])
        self.assertTrue(any(key.startswith('day:'+urgent+':') for key in new))
        self.assertEqual(self.store.conn.execute("SELECT SUM(minutes) FROM day_plans WHERE task_id=? AND status='locked' AND plan_date='2026-09-29'",(self.work,)).fetchone()[0],360)

    def test_phone_edit_during_conditional_update_is_drift_without_core_write(self):
        self.store.command('plan_schedule',{},NOW)
        wanted,_=self.project()
        self.store.conn.execute('UPDATE tasks SET estimate_minutes=1260 WHERE task_id=?',(self.work,))
        self.store.conn.commit()
        self.store.command('plan_schedule',{},NOW)
        before=list(self.store.conn.iterdump())
        self.http.edit_after_get=True
        changed,result=self.project()
        self.assertEqual(result['updated'],0)
        self.assertEqual(result['drift'][0]['kind'],'etag_changed_during_write')
        key=result['drift'][0]['key']
        self.assertEqual(self.http.google.events[changed[key]['id']]['summary'],'User changed this after GET')
        self.assertEqual(before,list(self.store.conn.iterdump()))
        self.assertEqual(projection.reconcile(self.state,changed,self.client,NOW)['updated'],0)


if __name__ == "__main__":
    unittest.main()
