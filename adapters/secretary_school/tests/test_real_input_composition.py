"""Available real socket boundaries; missing issuers are NOT closure evidence.

No injected selection/consent/processing authority, mock transport or provider.
Current native material-read issuance is exercised with synthetic turns/bytes.
It cannot stand in for the absent B05 processing or B10 manual/import issuer.
Successful School composition, processing/manual revocation and uncertain-commit
recovery remain NOT_RUN until those real producers exist. These tests establish
only refusal with absent authority and native turn/read purpose separation.
"""
from contextlib import closing
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from adapters.capability_contracts import EvidenceItem, MaterialRef
from adapters.multimodal.documents import parse_document
from adapters.multimodal.production import MaterialReadGuard
from adapters.secretary_school.broker import BrokerClient, BrokerServer, MaterialSourceClient
from adapters.secretary_school.core_runtime import build_student_selection_handlers
from adapters.secretary_school.runtime import SchoolBroker, refused
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.share_intake.manual_selection import ManualSelection, select_manual_evidence
from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.server import CoreServer
from assisthub_core.store import open_reader


class RealInputCompositionAvailabilityTests(unittest.TestCase):
    def setUp(self):
        # Retain isolated DB/config/source state even on failure for C0 review.
        self.root = Path(tempfile.mkdtemp(prefix='school-real-', dir='/tmp')).resolve()
        self.root.chmod(0o700)
        print('isolated composition root: ' + str(self.root), file=sys.stderr)
        self.now = 1000
        key = b's'*32  # Fixed synthetic test key; never read installed credentials.
        self.signer = TurnSigner(key, owner='owner', chat='chat', clock=lambda: self.now)
        self.verifier = TurnVerifier(key, owner='owner', chat='chat', clock=lambda: self.now)
        material_verifier = TurnVerifier(key, owner='owner', chat='chat', clock=lambda: self.now)
        self.core = CoreServer(self.root/'core.db', self.root/'blobs', self.root/'w.sock',
            host_socket_path=self.root/'h.sock', p34_key=b'p'*32,
            material_turn_verifier=material_verifier)
        self.core.start()
        self.addCleanup(self.core.stop)
        self.host = CoreClient(self.root/'h.sock', timeout=2)
        self.assertIn('schema_version', self.host.call('ping'))
        self.config = dict(owner='owner', chat='chat',
            student_inputs_file=str(self.root/'inputs.json'),
            core=dict(socket=str(self.root/'w.sock'), host_socket=str(self.root/'h.sock')))
        entries = {kind: dict(kind=kind,
            principal=dict(sender='owner', chat='chat', profile='secretary-school'),
            school=dict(site_ref='synthetic-site', account_ref='synthetic-account',
                term_ref='synthetic-term', course_ref='synthetic-course', cohort_ref='synthetic-cohort'),
            checkpoint_dir=str(self.root/(kind+'-cp'))) for kind in ('manual', 'document')}
        config_path = Path(self.config['student_inputs_file'])
        config_path.write_text(json.dumps(dict(version=1, bindings=entries)))
        config_path.chmod(0o600)
        self.broker = SchoolBroker(self.core.store, self.verifier, provider_env={},
            spool_dir=self.root/'usage', material_host_socket=self.root/'h.sock')
        self.assemble()
        self.ipc = BrokerServer(self.root/'b.sock', self.broker, school_uid=os.geteuid())
        self.ipc.start()
        self.addCleanup(self.ipc.stop)
        self.client = BrokerClient(self.root/'b.sock', timeout=2)

    def assemble(self):
        # Actual finite runtime defaults. Absence is intentional, never replaced
        # by CurrentManualAuthority, ConsentBoundary, a lambda grant or a mock.
        self.broker.student_manual, self.broker.student_document = (
            build_student_selection_handlers(self.core.store, self.verifier, self.config))

    def event(self, kind):
        return dict(sender='owner', chat='chat', profile='secretary-school',
            event_id='composition-'+kind, text=f'student input {kind} {kind} selected')

    def call(self, kind, credential=None, args=None):
        name = 'import_student_'+kind
        args = dict(school_selector=kind, selector='selected') if args is None else args
        if credential is None:
            credential = self.signer.issue(self.event(kind), name, args)
        return self.client.call_sync(name, args, credential)

    def assert_no_school_effect(self):
        # Independent SQLite reader checks persisted state, not broker prose.
        with closing(open_reader(self.core.store.db_path)) as reader:
            for table in ('source_events', 'receipts', 'tasks', 'events', 'cases',
                          'waiting', 'action_requests'):
                self.assertEqual(reader.execute('SELECT count(*) FROM '+table).fetchone()[0], 0, table)
        for name in ('manual-cp', 'document-cp', 'usage'):
            self.assertFalse((self.root/name).exists(), name)

    def test_signed_import_without_native_issuers_refused_and_no_reassembly_replay(self):
        for kind in ('manual', 'document'):
            with self.subTest(kind=kind):
                args = dict(school_selector=kind, selector='selected')
                credential = self.signer.issue(self.event(kind), 'import_student_'+kind, args)
                self.assertEqual(self.call(kind, credential), refused())
                self.assert_no_school_effect()
                # Reusing a consumed native turn is refused, never resent.
                self.assertEqual(self.call(kind, credential), refused())
                self.assemble()
                self.assert_no_school_effect()
                # Explicit renewed user invocation also grants no authority.
                self.assertEqual(self.call(kind), refused())
                self.assert_no_school_effect()

    def test_wrong_signed_binding_and_stale_native_turn_refuse_before_import(self):
        for kind in ('manual', 'document'):
            with self.subTest(kind=kind):
                name = 'import_student_'+kind
                args = dict(school_selector=kind, selector='selected')
                credential = self.signer.issue(self.event(kind), name, args)
                self.assertEqual(self.call(kind, credential, dict(args, selector='other')), refused())
                self.assertEqual(self.call(kind, credential, dict(args, school_selector='other')), refused())
                self.now += 301
                self.assertEqual(self.call(kind, credential), refused())
                self.assert_no_school_effect()

    def test_processing_routes_have_no_approved_native_path_in_current_assembly(self):
        # Availability probes only, NOT signed processing begin/check/release.
        # There is no native processing_issue producer from which to obtain a
        # legitimate envelope/ticket; do not manufacture one in this test.
        with closing(open_reader(self.core.store.db_path)) as reader:
            before = tuple(reader.iterdump())
        closed = threading.Event()
        shutdown_request = self.ipc.server.shutdown_request

        def close_peer(request):
            shutdown_request(request)
            closed.set()

        with patch.object(self.ipc.server, 'shutdown_request', side_effect=close_peer), \
                patch.object(self.broker, 'call', wraps=self.broker.call) as broker_call, patch(
                'assisthub_core.core_protocol.CoreClient.material_authority', autospec=True,
                side_effect=CoreClient.material_authority) as core:
            for count, name in enumerate(('processing_begin', 'processing_check', 'processing_release'), 1):
                with self.subTest(route=name):
                    closed.clear()
                    # Malformed requests reach the real broker, which refuses
                    # before Core; generic refusal is not a typed processing reply.
                    with self.assertRaisesRegex(ValueError, '^invalid_processing_response$'):
                        self.client.call_sync(name, {}, {})
                    self.assertTrue(closed.wait(2), 'server did not close malformed processing peer')
                    self.assertEqual(broker_call.call_count, count)
                    self.assertEqual(broker_call.call_args.args, (name, {}, {}))
                    core.assert_not_called()
                    with self.assertRaises(CoreError) as error:
                        self.host.call(name, {})
                    self.assertEqual(error.exception.code, 'UNKNOWN_OP')
                    with closing(open_reader(self.core.store.db_path)) as reader:
                        self.assertEqual(tuple(reader.iterdump()), before)
                    self.assert_no_school_effect()
        self.assert_no_school_effect()

    def test_real_native_material_read_and_revocation_do_not_grant_manual_selection(self):
        raw = b'Synthetic source paragraph. No official deadline or outcome.\n'
        path = self.root/'original.txt'
        path.write_bytes(raw)
        event = dict(sender='owner', chat='chat', profile='secretary-school',
            event_id='native-original', text='Read this attached synthetic text locally')
        material = MaterialRef(dict(surface='school-lark', event_id=event['event_id']),
            event['event_id'], hashlib.sha256(raw).hexdigest(), 'text/plain', 'original.txt',
            'blob:synthetic-original', '2026-10-19T00:00:00Z', (), 'original')
        source = MaterialSourceClient(self.root/'b.sock', self.signer, event, [material.to_dict()])
        self.addCleanup(source.close)
        args = dict(material_ref=material.to_dict(), options={})
        payload = dict(binding=source.binding, material=material.to_dict(), action='read',
            tool='parse_document', arguments=args)
        envelope = dict(payload=payload, credential=self.signer.issue(event, 'material_read', payload))
        guard = MaterialReadGuard(self.root/'b.sock', envelope, tool='parse_document',
            arguments=args, owner='owner', chat='chat')

        def resolve(ref):
            guard.check(ref)
            return path

        parsed = parse_document(material, {}, host_ctx=dict(blob_root=self.root, resolve_blob=resolve))
        self.assertEqual(parsed.status, 'ok', parsed)
        items = tuple(EvidenceItem.from_dict(item) for item in parsed.data['items'])
        self.assertTrue(items)
        selection = ManualSelection('owner', source.binding['task'], 'selected',
            source.binding['epoch'], 'synthetic-selection-revision', 'select_manual', material, items, 'ok')
        for authority in (None, guard):
            selected = select_manual_evidence(selection, authority=authority)
            self.assertEqual(selected.status, 'needs_authorization')
            self.assertIsNone(selected.data)
            self.assertEqual(selected.evidence_refs, ())
        # Real read checks bind the entire material and scope independently.
        with self.assertRaises(PermissionError):
            guard.check(replace(material, revision='wrong-revision'))
        stop = dict(event, event_id='native-stop', text='/stop')
        self.assertIs(source.revoke(stop)['revoked'], True)
        with self.assertRaises(PermissionError):
            guard.check(material)
        self.assert_no_school_effect()


if __name__ == '__main__':
    unittest.main()
