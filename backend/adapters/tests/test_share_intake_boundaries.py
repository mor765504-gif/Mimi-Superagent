"""Offline counterexamples for AP6/AP7, with disposable Core and loopback sockets."""
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from assisthub_core.core_protocol import CoreClient

from adapters.share_intake import contracts, download_server, mcp_server, service, signer
from adapters.share_intake.cache import SnapshotStore, SNAPSHOT_TTL
from adapters.tests.test_share_intake_apply import LocalCore, NOW, SECRET
from adapters.tests.test_share_intake_analyzer import p


class ProposalBoundaries(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.core = LocalCore(self.root)
        self.addCleanup(self.core.store.close)
        self.store = SnapshotStore(self.root / 'share')
        self.meta = self.store.create(b'# fixture', {}, NOW)
        self.sid = self.meta['snapshot_id']
        self.pset = contracts.normalize({'proposals': [p('task', 'fixture task')]},
                                        self.sid, self.meta['content_sha256'])
        self.store.write_json(self.sid, 'proposals.json', self.pset)
        self.hash = self.pset['proposal_set_hash']
        self.svc = service.ShareIntake(self.store, SECRET, 'https://fixture.invalid', self.core,
                                       now=lambda: NOW)

    def test_explicit_empty_through_mcp_socket_dispatch_has_no_effect(self):
        svc = self.svc
        class Client:
            def call(self, op, args):
                return download_server.handle_op(svc, op, args)
        before = self.store.read_json(self.sid, 'meta.json')
        reply = mcp_server.handle_message({'jsonrpc': '2.0', 'id': 'original-id',
            'method': 'tools/call', 'params': {'name': 'share_intake_apply', 'arguments': {
                'snapshot_id': self.sid, 'proposal_set_hash': self.hash, 'proposal_ids': []}}}, Client())
        self.assertEqual(reply['id'], 'original-id')
        self.assertEqual(json.loads(reply['result']['content'][0]['text'])['results'], [])
        self.assertEqual(self.core.count('tasks'), 0)
        self.assertEqual(self.store.read_json(self.sid, 'meta.json'), before)
        self.assertFalse((self.store._dir(self.sid) / 'applied.json').exists())

    def test_direct_empty_keeps_existing_unknown_receipt(self):
        unknown = {'p1': {'outcome': 'UNKNOWN', 'original_key': contracts.request_key(self.sid, 'p1')}}
        self.store.write_json(self.sid, 'applied.json', unknown)
        self.assertEqual(self.svc.apply(self.sid, self.hash, [])['results'], [])
        self.assertEqual(self.core.count('tasks'), 0)
        self.assertEqual(self.store.read_json(self.sid, 'applied.json'), unknown)

    def test_empty_selection_over_actual_unix_socket(self):
        path = str(self.root / 'intake.sock')
        server = download_server._UnixServer(path, download_server.make_socket_handler(self.svc))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = CoreClient(path, timeout=2).call('apply', {
                'snapshot_id': self.sid, 'proposal_set_hash': self.hash, 'proposal_ids': []})
            self.assertEqual(result['results'], [])
            self.assertEqual(self.core.count('tasks'), 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_valid_offset_event_reaches_real_core(self):
        pset = contracts.normalize({'proposals': [p('event', 'fixture event',
            starts_at='2026-11-11T10:00:00+08:00', ends_at='2026-11-11T09:00:00+00:00')]},
            self.sid, self.meta['content_sha256'])
        self.store.write_json(self.sid, 'proposals.json', pset)
        result = self.svc.apply(self.sid, pset['proposal_set_hash'], ['p1'])
        self.assertEqual(result['results'][0]['outcome'], 'created')
        self.assertEqual(self.core.count('events'), 1)

    def test_dismiss_does_not_invent_terminal_cancellation(self):
        self.svc.dismiss(self.sid, self.hash)
        meta = self.store.read_json(self.sid, 'meta.json')
        result = self.svc.apply(self.sid, self.hash, ['p1'])
        self.assertEqual(result['results'][0]['outcome'], 'created')
        self.assertEqual(self.store.read_json(self.sid, 'meta.json'), meta)
        self.assertEqual(self.core.count('tasks'), 1)

    def test_omitted_null_and_explicit_selection_reuse_original_core_key(self):
        first = download_server.handle_op(self.svc, 'apply', {
            'snapshot_id': self.sid, 'proposal_set_hash': self.hash})
        self.assertEqual(first['results'][0]['outcome'], 'created')
        receipt = self.store.read_json(self.sid, 'applied.json')
        for selection in (None, ['p1']):
            result = download_server.handle_op(self.svc, 'apply', {
                'snapshot_id': self.sid, 'proposal_set_hash': self.hash, 'proposal_ids': selection})
            self.assertEqual(result['results'][0]['outcome'], 'duplicate')
        self.assertEqual(self.core.count('tasks'), 1)
        self.assertEqual(self.store.read_json(self.sid, 'applied.json'), receipt)
        self.assertEqual(receipt['p1']['request']['args']['request_key'], contracts.request_key(self.sid, 'p1'))

    def test_dismiss_contract_records_no_core_effect_and_retains_set(self):
        # Existing contract requires confirmation for every apply. It defines no
        # irreversible cancellation or new authorization token on dismissal.
        self.assertEqual(self.svc.dismiss(self.sid, self.hash)['status'], 'ok')
        self.assertEqual(self.core.count('tasks'), 0)
        self.assertEqual(self.store.read_json(self.sid, 'proposals.json'), self.pset)
        self.assertEqual(self.store.read_json(self.sid, 'meta.json')['expires_at'], self.meta['expires_at'])
        self.assertEqual(self.svc.apply(self.sid, self.hash, [])['results'], [])
        self.assertEqual(self.core.count('tasks'), 0)

    def test_naive_gc_metadata_uses_existing_mtime_recovery(self):
        self.store.update_meta(self.sid, created_at='2026-11-11T00:00:00')
        path = self.store._dir(self.sid)
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
        calls = []
        result = self.store.gc(NOW, revocation_query=lambda *args: calls.append(args) or None)
        self.assertEqual(result.deleted, 0)
        self.assertEqual(result.coverage_gap_counts['unknown'], 1)
        self.assertEqual(len(calls), 1)
        self.assertTrue(self.store.exists(self.sid))
        self.assertEqual(self.store.read_json(self.sid, 'meta.json')['expires_at'], self.meta['expires_at'])
        self.assertEqual(self.store.gc(NOW + SNAPSHOT_TTL, revocation_query=None).deleted, 1)

    def test_gc_naive_metadata_does_not_exit_upkeep(self):
        self.store.update_meta(self.sid, created_at='2026-11-11T00:00:00')
        path = self.store._dir(self.sid)
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
        class Stop:
            stopped = False
            def is_set(self):
                return self.stopped
            def wait(self, seconds):
                self.stopped = True
        download_server.upkeep_loop(self.svc, Stop())
        self.assertTrue(self.store.exists(self.sid))


class EventBoundaries(unittest.TestCase):
    def test_compare_instants_across_offsets(self):
        for start, end, applicable in (
            ('2026-11-11T10:00:00+08:00', '2026-11-11T09:00:00+00:00', True),
            ('2026-11-11T09:00:00+00:00', '2026-11-11T10:00:00+08:00', False),
            ('2026-11-11T10:00:00+08:00', '2026-11-11T02:00:00+00:00', False)):
            with self.subTest(start=start):
                proposal = contracts.normalize({'proposals': [p('event', 'fixture', starts_at=start,
                    ends_at=end)]}, 'fixture', '0'*64)['proposals'][0]
                self.assertEqual(proposal['applicable'], applicable)
                self.assertEqual(proposal['recommended'], applicable)
                self.assertEqual(proposal['starts_at'], start)
                self.assertEqual(proposal['ends_at'], end)


class MCPBoundaries(unittest.TestCase):
    def test_decoder_depth_error_preserves_next_request(self):
        # 20,001 synthetic bytes exercise the decoder's own recursion bound.
        nested = '[' * 10000 + '0' + ']' * 10000
        output = io.StringIO()
        class Client:
            def call(self, *args):
                raise AssertionError('malformed JSON caused an effect')
        next_request = {'jsonrpc': '2.0', 'id': 'after-depth', 'method': 'tools/list'}
        mcp_server.serve(Client(), io.StringIO(nested + '\n' + json.dumps(next_request) + '\n'), output)
        rejected, later = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(rejected['error']['code'], -32700)
        self.assertIsNone(rejected['id'])
        self.assertEqual(later['id'], 'after-depth')
        self.assertIn('tools', later['result'])

    def test_parse_error_preserves_service_for_later_request(self):
        output = io.StringIO()
        mcp_server.serve(None, io.StringIO('{\n' + json.dumps({
            'jsonrpc': '2.0', 'id': 'later', 'method': 'tools/list'}) + '\n'), output)
        bad, good = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(bad['error']['code'], -32700)
        self.assertIsNone(bad['id'])
        self.assertEqual(good['id'], 'later')

    def test_bad_envelopes_continue_without_calling_service(self):
        class Client:
            def call(self, *args):
                raise AssertionError('malformed request caused an effect')
        malformed = [None, [], 1, {'jsonrpc': '1.0', 'method': 'tools/list', 'id': 'bad-version'},
            {'jsonrpc': '2.0', 'id': 'params-id', 'method': 'tools/call', 'params': 1},
            {'jsonrpc': '2.0', 'id': 'name-id', 'method': 'tools/call', 'params': {'name': []}},
            {'jsonrpc': '2.0', 'id': 'args-id', 'method': 'tools/call',
             'params': {'name': 'share_intake_apply', 'arguments': [['proposal_ids', []]]}}]
        for arguments in (None, [], 1, 'bad'):
            malformed.append({'jsonrpc': '2.0', 'id': 'bad-arguments', 'method': 'tools/call',
                'params': {'name': 'share_intake_apply', 'arguments': arguments}})
        for bad in malformed:
            with self.subTest(bad=bad):
                output = io.StringIO()
                good = {'jsonrpc': '2.0', 'id': 'later-id', 'method': 'tools/list'}
                mcp_server.serve(Client(), io.StringIO(json.dumps(bad)+'\n'+json.dumps(good)+'\n'), output)
                replies = [json.loads(line) for line in output.getvalue().splitlines()]
                self.assertIn(replies[0]['error']['code'], (-32600, -32602))
                self.assertEqual(replies[0]['id'], bad.get('id') if isinstance(bad, dict) else None)
                self.assertEqual(replies[1]['id'], 'later-id')


class GCDepthBoundaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = SnapshotStore(temp.name)
        self.bad = self.store.create(b'bad fixture', {}, NOW)
        self.good = self.store.create(b'good fixture', {}, NOW)
        self.path = self.store._dir(self.bad['snapshot_id'])
        self.nested = '[' * 10000 + '0' + ']' * 10000
        (self.path / 'meta.json').write_text(self.nested)
        os.utime(self.path, (NOW.timestamp(), NOW.timestamp()))

    def test_decoder_depth_recovery_retains_unknown_and_continues_gc(self):
        calls = []
        def query(sid, material):
            calls.append(sid)
            return None if sid == self.bad['snapshot_id'] else False
        result = self.store.gc(NOW, revocation_query=query)
        self.assertEqual(result.deleted, 0)
        self.assertEqual(result.failed, [])
        self.assertEqual(result.coverage_gap_counts, {'unknown': 1, 'query_error': 0})
        self.assertCountEqual(calls, [self.bad['snapshot_id'], self.good['snapshot_id']])
        self.assertEqual((self.path / 'meta.json').read_text(), self.nested)
        self.assertEqual(self.path.stat().st_mtime, NOW.timestamp())
        self.assertEqual(self.store.read_json(self.good['snapshot_id'], 'meta.json'), self.good)
        expired = self.store.gc(NOW + SNAPSHOT_TTL, revocation_query=query)
        self.assertEqual(expired.deleted, 2)
        self.assertEqual(expired.failed, [])

    def test_decoder_depth_recovery_allows_upkeep_heartbeat_and_explicit_revocation(self):
        observations = []
        class Core:
            def report_health(self, rows):
                observations.extend(rows)
        class Stop:
            waits = 0
            def is_set(self):
                return self.waits == 2
            def wait(self, seconds):
                self.waits += 1
        stop = Stop()
        svc = service.ShareIntake(self.store, SECRET, 'https://fixture.invalid', Core(),
                                  now=lambda: NOW, revocation_query=lambda sid, material: None)
        download_server.upkeep_loop(svc, stop, monotonic=lambda: 0)
        self.assertEqual(stop.waits, 2)
        self.assertEqual(len(observations), 2)
        self.assertTrue(self.path.is_dir())
        revoked = self.store.gc(NOW, revocation_query=lambda sid, material: sid == self.bad['snapshot_id'])
        self.assertEqual(revoked.deleted, 1)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.store.read_json(self.good['snapshot_id'], 'meta.json'), self.good)


class DownloadBoundaries(unittest.TestCase):
    def test_nonreading_peer_releases_sole_permit(self):
        with tempfile.TemporaryDirectory() as temp:
            store = SnapshotStore(temp)
            big = store.create(b'x' * (16 * 1024 * 1024), {}, NOW)
            small = store.create(b'ok', {}, NOW)
            def path(meta):
                url, _ = signer.download_url('http://fixture.invalid', SECRET, meta['snapshot_id'], NOW)
                return url.removeprefix('http://fixture.invalid')
            with patch.object(download_server, 'DOWNLOAD_WRITE_TIMEOUT_S', .25, create=True):
                handler = download_server.make_http_handler(store, SECRET, now=lambda: NOW)
                http = ThreadingHTTPServer(('127.0.0.1', 0), handler)
                thread = threading.Thread(target=http.serve_forever, daemon=True)
                thread.start()
                stalled = socket.socket()
                stalled.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
                stalled.settimeout(2)
                try:
                    stalled.connect(http.server_address)
                    stalled.sendall(('GET ' + path(big) + ' HTTP/1.0\r\nHost: fixture\r\n\r\n').encode())
                    # Headers prove the permit is held. Then leave the body unread.
                    self.assertIn(b'200', stalled.recv(512))
                    deadline = time.monotonic() + 2
                    statuses = []
                    while time.monotonic() < deadline:
                        conn = HTTPConnection(*http.server_address, timeout=1)
                        try:
                            conn.request('GET', path(small))
                            response = conn.getresponse()
                            statuses.append(response.status)
                            response.read()
                        finally:
                            conn.close()
                        if statuses[-1] == 200:
                            break
                        threading.Event().wait(.05)
                    self.assertIn(503, statuses)
                    self.assertEqual(statuses[-1], 200, statuses)
                finally:
                    stalled.close()
                    http.shutdown()
                    http.server_close()
                    thread.join(2)
