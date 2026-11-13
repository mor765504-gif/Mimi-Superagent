"""Durable onboarding recovery with synthetic credentials and denied network I/O."""
import copy
import io
import json
import os
import socket
import subprocess
import sys
import textwrap
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

from adapters.gcal_projection import auth
from adapters.gcal_projection.google import GoogleRejected, GoogleUnknown


class FakeGoogle:
    def __init__(self):
        self.exchanges = 0
        self.posts = 0
        self.reads = []
        self.mode = 'ok'
        self.refresh_failure = False
        self.calendars = {}

    def __call__(self, method, url, headers, body, timeout):
        if url == auth.TOKEN_URL:
            values = parse_qs(body.decode())
            if values['grant_type'] == ['authorization_code']:
                self.exchanges += 1
                return 200, json.dumps({'refresh_token': 'synthetic-refresh',
                                        'scope': ' '.join(auth.SCOPES)}).encode()
            if self.refresh_failure:
                raise GoogleUnknown('synthetic refresh failure')
            return 200, b'{"access_token":"synthetic-access","expires_in":3600}'
        if headers['Authorization'] != 'Bearer synthetic-access':
            raise AssertionError('unexpected authentication')
        path = unquote(urlparse(url).path.removeprefix('/calendar/v3'))
        if method == 'POST':
            self.posts += 1
            if self.mode == 'reject':
                return 403, b'{}'
            if self.mode == 'crash_before_effect':
                raise SystemExit('synthetic interruption')
            self.calendars['synthetic-calendar'] = dict(json.loads(body), id='synthetic-calendar')
            if self.mode == 'lost':
                raise GoogleUnknown('synthetic response lost after apply')
            if self.mode == 'crash_after_effect':
                raise SystemExit('synthetic interruption after apply')
            if self.mode == 'bad_response':
                return 200, b'{}'
            return 200, json.dumps(self.calendars['synthetic-calendar']).encode()
        self.reads.append(path)
        if path.endswith('/primary'):
            raise AssertionError('primary calendar outside accepted narrow scope')
        if path.startswith('/users/me/calendarList/'):
            key = path.rsplit('/', 1)[1]
            data = dict(self.calendars.get(key, {}), accessRole='owner')
        elif path.startswith('/calendars/'):
            data = self.calendars.get(path.rsplit('/', 1)[1], {})
        else:
            raise AssertionError(path)
        return 200, json.dumps(data).encode()


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pending = self.root / 'pending.json'
        self.out = self.root / 'credentials.json'
        self.client = self.root / 'client.json'
        self.client.write_text(json.dumps({'client_id': 'synthetic-client', 'client_secret': 'synthetic-key'}))
        self.now = 10000
        self.addCleanup(patch.stopall)
        patch.object(auth.time, 'time', side_effect=lambda: self.now).start()
        patch.object(socket.socket, 'connect', side_effect=AssertionError('IP/Unix network forbidden')).start()
        patch('socket.getaddrinfo', side_effect=AssertionError('DNS forbidden')).start()
        self.fake = FakeGoogle()
        auth.start(self.client, self.pending)
        self.pasted = 'http://localhost:1/?state=%s&code=synthetic-code' % self.state()['state']

    def state(self):
        return json.loads(self.pending.read_text())

    def save(self, data):
        auth._write_private(self.pending, data)

    def finish(self, **kwargs):
        return auth.finish(self.pending, self.out, self.pasted, http=self.fake, **kwargs)

    def unknown(self):
        self.fake.mode = 'lost'
        with self.assertRaises(GoogleUnknown):
            self.finish()
        return copy.deepcopy(self.state())

    def test_review_legacy_without_deadline_accepts_fresh_code(self):
        state = self.state()
        for key in ('phase', 'created_at', 'expires_at', 'attempts'):
            state.pop(key, None)
        self.save(state)
        os.utime(self.pending, (self.now - 7200, self.now - 7200))
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertNotIn('expires_at', self.state())

    def test_review_fourth_explicit_create_after_rejections(self):
        self.fake.mode = 'reject'
        for _ in range(3):
            with self.assertRaises(GoogleRejected):
                self.finish()
        self.fake.mode = 'ok'
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertEqual((self.fake.posts, self.fake.exchanges), (4, 1))
        self.assertEqual([a['status'] for a in self.state()['attempts']],
                         ['rejected', 'rejected', 'rejected', 'applied'])

    def test_review_expiry_after_intent_records_known_not_sent(self):
        pending = self.state()
        pending['expires_at'] = self.now + 100
        self.save(pending)
        original = auth._write_private
        def write(path, state):
            original(path, state)
            if state.get('phase') == 'calendar_unknown':
                self.now = state['expires_at']
        with patch.object(auth, '_write_private', side_effect=write):
            with self.assertRaisesRegex(ValueError, 'expired'):
                self.finish()
        self.assertEqual(self.fake.posts, 0)
        self.assertEqual(self.state()['attempts'][-1]['status'], 'not_sent')
        self.assertEqual(self.state()['phase'], 'token_exchanged')
        self.assertEqual(self.state()['expires_at'], pending['expires_at'])

    def test_review_cli_corrected_code_after_definite_oauth_rejection(self):
        real_finish = auth.finish
        codes = []
        def http(method, url, headers, body, timeout):
            if url == auth.TOKEN_URL and b'authorization_code' in body:
                codes.append(parse_qs(body.decode())['code'][0])
                if codes[-1] == 'wrong-code':
                    return 400, b'{"error":"invalid_grant"}'
            return self.fake(method, url, headers, body, timeout)
        def finish(*args, **kwargs):
            return real_finish(*args, http=http, **kwargs)
        args = ['finish', '--pending', str(self.pending), '--out', str(self.out)]
        with patch.object(auth, 'finish', side_effect=finish), patch.object(auth.getpass, 'getpass',
                side_effect=['wrong-code', 'corrected-code']) as prompt, \
                redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertEqual(auth.main(args), 1)
            self.assertEqual(auth.main(args), 0)
            self.assertEqual(prompt.call_count, 2)
        self.assertEqual(codes, ['wrong-code', 'corrected-code'])
        self.assertEqual([a['status'] for a in self.state()['exchange_attempts']], ['rejected', 'exchanged'])

    def test_review_narrow_grant_create_and_resolution_use_only_target_reads(self):
        def http(method, url, headers, body, timeout):
            if url == auth.TOKEN_URL and b'authorization_code' in body:
                self.fake.exchanges += 1
                return 200, json.dumps({'refresh_token': 'synthetic-refresh', 'scope': auth.SCOPE}).encode()
            if method == 'GET':
                self.assertIn(url.rsplit('/', 1)[1], ['synthetic-calendar'])
            return self.fake(method, url, headers, body, timeout)
        self.fake.mode = 'lost'
        with self.assertRaises(GoogleUnknown):
            auth.finish(self.pending, self.out, self.pasted, http=http)
        self.assertEqual(auth.finish(self.pending, self.out, http=http,
                                    existing_calendar_id='synthetic-calendar'), 'synthetic-calendar')
        self.assertEqual(self.fake.reads, ['/calendars/synthetic-calendar',
                                         '/users/me/calendarList/synthetic-calendar'])

    def test_rejected_then_restart_resumes_without_oauth(self):
        self.fake.mode = 'reject'
        with self.assertRaises(GoogleRejected):
            self.finish()
        before = self.state()
        self.assertEqual(before['phase'], 'calendar_rejected')
        self.assertEqual(before['attempts'][0]['status'], 'rejected')
        self.fake.mode = 'ok'
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertEqual((self.fake.exchanges, self.fake.posts), (1, 2))
        self.assertEqual(self.state().get('expires_at'), before.get('expires_at'))
        self.assertEqual(self.state()['attempts'][0], before['attempts'][0])

    def test_applied_lost_restart_explicit_resolution_preserves_unknown(self):
        before = self.unknown()
        with self.assertRaisesRegex(ValueError, 'unknown'):
            self.finish()
        self.assertEqual(self.finish(existing_calendar_id='synthetic-calendar'), 'synthetic-calendar')
        after = self.state()
        self.assertEqual(after['attempts'], before['attempts'])
        self.assertEqual(after['resolution']['original_effect'], 'unknown')
        self.assertEqual((after.get('created_at'), after.get('expires_at')),
                         (before.get('created_at'), before.get('expires_at')))
        calls = (self.fake.posts, self.fake.exchanges, len(self.fake.reads))
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertEqual((self.fake.posts, self.fake.exchanges, len(self.fake.reads)), calls)

    def test_pre_effect_refresh_failure_keeps_token_exchange(self):
        self.fake.refresh_failure = True
        with self.assertRaises(GoogleUnknown):
            self.finish()
        self.assertEqual(self.state()['phase'], 'token_exchanged')
        self.fake.refresh_failure = False
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertEqual((self.fake.exchanges, self.fake.posts), (1, 1))

    def test_output_write_failure_recovers_saved_exchange(self):
        original = auth._write_private
        def write(path, data):
            if Path(path) == self.out:
                raise OSError('synthetic disk failure')
            original(path, data)
        with patch.object(auth, '_write_private', side_effect=write):
            with self.assertRaises(OSError):
                self.finish()
        self.assertEqual(self.state()['phase'], 'token_exchanged')
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertEqual(self.fake.exchanges, 1)

    def test_process_interruption_fences_create_before_and_after_effect(self):
        for mode in ('crash_before_effect', 'crash_after_effect'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                pending = Path(temporary) / 'pending'
                out = Path(temporary) / 'creds'
                auth.start(self.client, pending)
                fake = FakeGoogle()
                fake.mode = mode
                with self.assertRaises(SystemExit):
                    auth.finish(pending, out, 'code', http=fake)
                with self.assertRaisesRegex(ValueError, 'unknown'):
                    auth.finish(pending, out, http=fake)
                self.assertEqual(fake.posts, 1)

    def test_credential_key_and_client_mismatch_stop_before_readback(self):
        self.unknown()
        original = self.out.read_bytes()
        for key in ('client_id', 'client_secret', 'refresh_token', 'token_uri', 'scopes'):
            with self.subTest(key=key):
                credentials = json.loads(original)
                credentials[key] = ['wrong'] if key == 'scopes' else 'wrong'
                self.out.write_text(json.dumps(credentials))
                reads = len(self.fake.reads)
                with self.assertRaisesRegex(ValueError, 'mismatch'):
                    self.finish(existing_calendar_id='synthetic-calendar')
                self.assertEqual(len(self.fake.reads), reads)
        self.out.write_bytes(original)
        state = self.state()
        state['client_id'] = 'different-client'
        self.save(state)
        with self.assertRaisesRegex(ValueError, 'binding mismatch'):
            self.finish(existing_calendar_id='synthetic-calendar')

    def test_bound_refresh_rejected_during_resolution_retains_unknown(self):
        before = self.unknown()
        def http(method, url, headers, body, timeout):
            self.assertEqual(url, auth.TOKEN_URL)
            self.assertIn(b'refresh_token=synthetic-refresh', body)
            return 400, b'{"error":"invalid_grant"}'
        with self.assertRaises(GoogleRejected):
            auth.finish(self.pending, self.out, http=http, existing_calendar_id='synthetic-calendar')
        self.assertEqual(self.state(), before)
        self.assertEqual(self.fake.posts, 1)

    def test_scope_validation_and_missing_calendar_preserve_unknown(self):
        before = self.unknown()
        calendar = copy.deepcopy(self.fake.calendars['synthetic-calendar'])
        for field in ('id', 'summary', 'timeZone'):
            with self.subTest(field=field):
                self.fake.calendars['synthetic-calendar'] = dict(calendar, **{field: 'wrong'})
                with self.assertRaisesRegex(ValueError, 'scope'):
                    self.finish(existing_calendar_id='synthetic-calendar')
                self.assertEqual(self.state(), before)
        with self.assertRaises(ValueError):
            self.finish(existing_calendar_id='missing-calendar')
        self.assertEqual(self.fake.posts, 1)

    def test_primary_or_nonowner_calendar_rejected(self):
        before = self.unknown()
        original = self.fake.__call__
        for change in ({'primary': True}, {'accessRole': 'writer'}, {'deleted': True}):
            def http(method, url, headers, body, timeout):
                status, raw = original(method, url, headers, body, timeout)
                if '/calendarList/synthetic-calendar' in url:
                    return status, json.dumps(dict(json.loads(raw), **change)).encode()
                return status, raw
            with self.subTest(change=change), self.assertRaises(ValueError):
                auth.finish(self.pending, self.out, http=http, existing_calendar_id='synthetic-calendar')
            self.assertEqual(self.state(), before)

    def test_explicit_expiry_never_renews_write_authority(self):
        pending = self.state()
        pending['expires_at'] = self.now + 100
        self.save(pending)
        self.fake.mode = 'reject'
        with self.assertRaises(GoogleRejected):
            self.finish()
        before = self.state()
        for now in (before['expires_at'], before['expires_at'] + 100):
            self.now = now
            with self.assertRaisesRegex(ValueError, 'authority'):
                self.finish()
            self.assertEqual(self.state(), before)
        self.assertEqual(self.fake.posts, 1)

    def test_expired_unknown_allows_read_only_resolution_without_renewal(self):
        state = self.state()
        state['expires_at'] = self.now + 100
        self.save(state)
        before = self.unknown()
        self.now = before['expires_at'] + 86400
        with self.assertRaisesRegex(ValueError, 'unknown'):
            self.finish()
        self.assertEqual(self.finish(existing_calendar_id='synthetic-calendar'), 'synthetic-calendar')
        after = self.state()
        self.assertEqual(after['expires_at'], before['expires_at'])
        self.assertEqual(after['created_at'], before['created_at'])
        self.assertEqual(after['attempts'], before['attempts'])
        self.assertEqual(self.fake.posts, 1)

    def test_repeated_explicit_definite_rejections_have_no_attempt_cap(self):
        self.fake.mode = 'reject'
        for _ in range(6):
            with self.assertRaises(GoogleRejected):
                self.finish()
        before = self.state()
        self.fake.mode = 'ok'
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertEqual(self.state()['attempts'][:6], before['attempts'])
        self.assertEqual((self.fake.exchanges, self.fake.posts), (1, 7))

    def test_start_cannot_overwrite_receipt(self):
        before = self.unknown()
        with self.assertRaisesRegex(ValueError, 'already exists'):
            auth.start(self.client, self.pending)
        self.assertEqual(self.state(), before)

    def test_different_output_path_and_pending_output_alias_rejected(self):
        self.unknown()
        with self.assertRaisesRegex(ValueError, 'path mismatch'):
            auth.finish(self.pending, self.root / 'other', http=self.fake)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            auth.finish(self.pending, self.pending, http=self.fake)

    def test_invalid_success_response_remains_unknown(self):
        self.fake.mode = 'bad_response'
        with self.assertRaises(GoogleUnknown):
            self.finish()
        with self.assertRaisesRegex(ValueError, 'unknown'):
            self.finish()
        self.assertEqual(self.fake.posts, 1)

    def test_cli_resumes_without_prompt_and_reports_unknown(self):
        self.unknown()
        args = ['finish', '--pending', str(self.pending), '--out', str(self.out)]
        # main's production default must remain unused in this fake-only test.
        real_finish = auth.finish
        def finish(*values, **kwargs):
            return real_finish(*values, http=self.fake, **kwargs)
        with patch.object(auth, 'finish', side_effect=finish), patch.object(auth.getpass, 'getpass',
                side_effect=AssertionError('recovery must not prompt for OAuth')), redirect_stderr(io.StringIO()):
            self.assertEqual(auth.main(args), 1)
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(auth.main(args + ['--existing-calendar-id', 'synthetic-calendar']), 0)
            self.assertEqual(output.getvalue(), 'ASSISTHUB_GCAL_CALENDAR_ID=synthetic-calendar\n')

    def test_atomic_files_private_and_directory_synced(self):
        seen = []
        fsync = os.fsync
        def sync(fd):
            import stat
            seen.append(stat.S_ISDIR(os.fstat(fd).st_mode))
            fsync(fd)
        with patch.object(auth.os, 'fsync', side_effect=sync):
            self.finish()
        self.assertIn(True, seen)
        self.assertIn(False, seen)
        for path in (self.pending, self.out):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_concurrent_finish_is_fenced(self):
        with auth._pending_lock(self.pending):
            with self.assertRaises(BlockingIOError):
                self.finish()
        self.assertEqual(self.fake.exchanges, 0)

    def test_new_pending_has_no_local_expiry(self):
        self.assertNotIn('expires_at', self.state())
        self.now += 86400
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertNotIn('expires_at', self.state())

    def test_fresh_process_resumes_unknown_with_get_only_resolution(self):
        before = self.unknown()
        script = textwrap.dedent("""
            import json, socket, sys
            from unittest.mock import patch
            from adapters.gcal_projection import auth
            def http(method, url, headers, body, timeout):
                if url == auth.TOKEN_URL:
                    assert b'grant_type=refresh_token' in body
                    return 200, b'{"access_token":"synthetic-access"}'
                assert method == 'GET', 'calendar create must never repeat'
                assert url.rsplit('/', 1)[1] == 'synthetic-calendar'
                data = {'id':'synthetic-calendar','summary':auth.CALENDAR_NAME,
                        'timeZone':auth.CALENDAR_ZONE,'accessRole':'owner'}
                return 200, json.dumps(data).encode()
            with patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')), \
                 patch.object(auth.time, 'time', return_value=10001):
                result = auth.finish(sys.argv[1], sys.argv[2], http=http,
                                     existing_calendar_id='synthetic-calendar')
                assert result == 'synthetic-calendar'
        """)
        result = subprocess.run([sys.executable, '-c', script, str(self.pending), str(self.out)],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state()['attempts'], before['attempts'])
        self.assertEqual(self.state()['phase'], 'complete')

    def test_final_receipt_write_failure_still_fences_applied_create(self):
        original = auth._write_private
        def write(path, data):
            if Path(path) == self.pending and data.get('phase') == 'complete':
                raise OSError('synthetic completion write failure')
            original(path, data)
        with patch.object(auth, '_write_private', side_effect=write):
            with self.assertRaises(OSError):
                self.finish()
        self.assertEqual(self.state()['phase'], 'calendar_unknown')
        with self.assertRaisesRegex(ValueError, 'unknown'):
            self.finish()
        self.assertEqual(self.finish(existing_calendar_id='synthetic-calendar'), 'synthetic-calendar')
        self.assertEqual(self.fake.posts, 1)

    def test_resolution_preserves_prior_rejection_and_unknown_history(self):
        self.fake.mode = 'reject'
        with self.assertRaises(GoogleRejected):
            self.finish()
        before = self.unknown()
        self.assertEqual(self.finish(existing_calendar_id='synthetic-calendar'), 'synthetic-calendar')
        self.assertEqual(self.state()['attempts'], before['attempts'])
        self.assertEqual([a['status'] for a in before['attempts']], ['rejected', 'unknown'])
        with self.assertRaisesRegex(ValueError, 'completed calendar id mismatch'):
            self.finish(existing_calendar_id='other')

    def test_existing_legacy_deadline_is_retained(self):
        pending = self.state()
        del pending['phase']
        pending['expires_at'] = self.now - 1
        self.save(pending)
        with self.assertRaisesRegex(ValueError, 'expired'):
            self.finish()
        self.assertEqual(self.state()['expires_at'], pending['expires_at'])

    def test_ambiguous_oauth_http_statuses_never_replay(self):
        for status in (408, 429, 500, 503):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temporary:
                pending, out = Path(temporary) / 'pending', Path(temporary) / 'creds'
                auth.start(self.client, pending)
                with self.assertRaises(GoogleUnknown):
                    auth.finish(pending, out, 'code', http=lambda *args: (status, b'{}'))
                before = json.loads(pending.read_text())
                self.assertEqual(before['phase'], 'exchange_unknown')
                with self.assertRaisesRegex(ValueError, 'exchange outcome unresolved'):
                    auth.finish(pending, out, 'corrected-code', http=self.fake)
                self.assertEqual(json.loads(pending.read_text()), before)
        self.assertEqual(self.fake.exchanges, 0)

    def test_unusable_oauth_success_is_distinct_and_never_replayed(self):
        responses = (b'not-json', b'[]', b'{}',
                     json.dumps({'refresh_token': 'synthetic-refresh', 'scope': 'openid'}).encode())
        for raw in responses:
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as temporary:
                pending, out = Path(temporary) / 'pending', Path(temporary) / 'creds'
                auth.start(self.client, pending)
                with self.assertRaises(GoogleRejected):
                    auth.finish(pending, out, 'code', http=lambda *args: (200, raw))
                before = json.loads(pending.read_text())
                self.assertEqual(before['phase'], 'exchange_invalid')
                self.assertEqual(before['exchange_attempts'][0]['status'], 'unusable')
                with self.assertRaisesRegex(ValueError, 'success response unusable'):
                    auth.finish(pending, out, 'corrected-code', http=self.fake)
                self.assertEqual(json.loads(pending.read_text()), before)
                self.assertFalse(out.exists())
        self.assertEqual(self.fake.exchanges, 0)

    def test_exchange_expiry_after_intent_is_known_not_sent(self):
        state = self.state()
        state['expires_at'] = self.now + 100
        self.save(state)
        original = auth._write_private
        def write(path, data):
            original(path, data)
            if data.get('phase') == 'exchange_unknown':
                self.now = data['expires_at']
        with patch.object(auth, '_write_private', side_effect=write), self.assertRaisesRegex(ValueError, 'expired'):
            self.finish()
        self.assertEqual(self.fake.exchanges, 0)
        self.assertEqual(self.state()['phase'], 'oauth_rejected')
        self.assertEqual(self.state()['exchange_attempts'][0]['status'], 'not_sent')
        self.assertEqual(self.state()['expires_at'], state['expires_at'])

    def test_refresh_failure_after_intent_remains_known_not_sent(self):
        access = auth.CalendarClient._access_token
        calls = []
        def token(client):
            calls.append(None)
            if len(calls) == 2:
                raise GoogleUnknown('synthetic second token refresh failure')
            return access(client)
        with patch.object(auth.CalendarClient, '_access_token', token), self.assertRaises(GoogleUnknown):
            self.finish()
        self.assertEqual(self.fake.posts, 0)
        self.assertEqual(self.state()['phase'], 'token_exchanged')
        self.assertEqual(self.state()['attempts'][0]['status'], 'not_sent')
        self.assertEqual(self.finish(), 'synthetic-calendar')
        self.assertEqual(self.fake.exchanges, 1)

    def test_primary_alias_is_rejected_before_readback(self):
        self.unknown()
        reads = list(self.fake.reads)
        with self.assertRaisesRegex(ValueError, 'secondary calendar'):
            self.finish(existing_calendar_id='primary')
        self.assertEqual(self.fake.reads, reads)

    def test_exchange_interruption_is_never_replayed(self):
        def lost(*args):
            raise GoogleUnknown('synthetic exchange lost')
        with self.assertRaises(GoogleUnknown):
            auth.finish(self.pending, self.out, 'code', http=lost)
        with self.assertRaisesRegex(ValueError, 'exchange outcome unresolved'):
            self.finish()
        self.assertEqual(self.fake.exchanges, 0)


if __name__ == '__main__':
    unittest.main()
