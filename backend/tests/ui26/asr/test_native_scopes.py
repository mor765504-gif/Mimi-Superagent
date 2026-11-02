"""a4: actual mounted native ASR in a normal profile and two owned sessions.

Only the provider is a fake I/O leaf. Signatures use the original native crypto
with a fixed in-memory test key; no installed keys/configuration are accessed.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import unittest

import test_native_authority as a3
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier, canonical
from deploy.mimi_cli.ui26_asr_authority import NativeASRAuthority, NativeASRScopeVerifier


class NativeScopeTests(unittest.TestCase):
    # The real a3 fixture is kept byte-identical. Its mounted producers are reused.
    tearDownClass = classmethod(a3.NativeAuthorityTests.tearDownClass.__func__)
    assert_denied = a3.NativeAuthorityTests.assert_denied

    def setUp(self):
        self.tmp = a3.tempfile.TemporaryDirectory(prefix='u10-a4-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.scope = ('native-user', 'daily')
        self.owner = json.dumps(list(self.scope), separators=(',', ':'))
        self.selected = 'native-one'
        self.now = 1800000000
        self.clock = lambda: self.now
        self.native_db = a3.SessionDB(self.root/'native.db')
        self.addCleanup(lambda: self.native_db.close())
        self.ownership = a3.i0_host.NativeSessionOwnership({self.scope: self.native_db})
        # This registry is trusted host configuration, never populated from a
        # credential/profile in request JSON. Each entry has its own nonce cache.
        self.configured = {}
        for chat in ('native-one', 'native-two'):
            self.native_db.create_session(chat, source='api_server', profile_name=self.scope[1])
            self.ownership.grant_session(self.facts(), chat)
            self.configured[self.owner, chat, self.scope[1]] = (
                TurnSigner(b't'*32, owner=self.owner, chat=chat, profile=self.scope[1], clock=self.clock),
                TurnVerifier(b't'*32, owner=self.owner, chat=chat, profile=self.scope[1], clock=self.clock))
        self.store = a3.Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(lambda: self.store.close())
        for schema in (a3.U09/'.local/backend/core/assisthub_core/ui26_schema_attachments.sql',
                       a3.BACK/'core/assisthub_core/ui26_schema_asr.sql'):
            self.store.conn.executescript(schema.read_text())
        root = self.root/'materials'/hashlib.sha256(self.owner.encode()).hexdigest()/'media'
        root.mkdir(mode=0o700, parents=True)
        for node in (root.parent, root.parent.parent): node.chmod(0o700)
        control = self.root/'mm-control'; control.mkdir(mode=0o700)
        self.mm = a3.p.MMJobStore(root, control_root=control)
        self.mm.guard.initialize_live()  # new empty isolated domain only
        self.budget = a3.p.MonthlyBudget(root, recovery_guard=self.mm.guard)
        self.prepared = {}
        self.raw = a3.io.BytesIO()
        with a3.wave.open(self.raw, 'wb') as wav:
            wav.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
            wav.writeframes(b'\x00\x01'*480)
        self.raw = self.raw.getvalue()
        case = self
        class ExactProvider(a3.Provider):
            def request(provider, task, binding):
                original = a3.base64.b64decode(task['payload']['messages'][-1]['content'][0]['input_audio']['data'].split(',', 1)[1])
                case.assertEqual(original, case.raw)
                rows = [case.row(chat) for chat in ('native-one', 'native-two')]
                expected = next(row for row in rows if row['attempt_id'] == task['attempt_id'])
                case.assertEqual(task['attempt_id'], expected['attempt_id'])
                case.assertEqual(task['task_ref'], expected['task_ref'])
                return super().request(task, binding)
        self.provider = ExactProvider(self.budget)
        self.mount()
        self.addCleanup(lambda: self.authorized.close())
        self.addCleanup(lambda: self.core.material_authority.close())
        self.addCleanup(lambda: self.ipc.stop())
        for chat in ('native-one', 'native-two'):
            self.selected = chat
            upload = self.ok('attachments/upload', dict(session_id=chat, request_key='audio',
                original_name='recording.wav', declared_mime='audio/wav',
                content_base64=a3.base64.b64encode(self.raw).decode()))
            self.assertEqual(upload['status'], 'registered')
            self.prepared[chat] = self.ok('asr/prepare', dict(session_id=chat, request_key='asr',
                upload_request_key='audio', draft_id='draft-'+chat, draft_revision=1,
                material_ref=upload['material_ref'], options={}))
            self.assertEqual(self.prepared[chat]['state'], 'prepared')
        self.selected = 'native-one'
        self.assertEqual(self.provider.calls, 0)

    def facts(self):
        return dict(authenticated=True, principal=self.scope[0], profile=self.scope[1])

    def identity(self, selector='selected-daily'):
        if selector != 'selected-daily': return None
        return dict(self.facts(), allowed_sessions=self.ownership.sessions(self.facts()))

    def resolve(self, owner, chat, profile, index):
        # Exact configured scope AND current native ownership; credential data
        # can request a lookup but cannot create or broaden its result.
        pair = self.configured.get((owner, chat, profile))
        current = self.identity()
        if (pair is None or owner != self.owner or profile != current['profile'] or
                chat not in current['allowed_sessions']):
            return None
        return pair[index]

    def context(self, identity, row):
        return dict(a3.p.ProcessingHostContext(self.owner, row['session_id'], row['profile'],
            'isolated-native-host', row['task_ref'], row['attempt_id']).to_dict(),
            blob_root=self.mm.guard.root, job_store=self.mm, artifact_sink=self.mm.artifact_sink,
            client=self.provider, binding=self.provider.binding, asr_sync_max_duration_s=60,
            asr_sync_max_bytes=10**7)

    def mount(self):
        router = NativeASRScopeVerifier(identity_for=self.identity,
            verifier_for=lambda owner, chat, profile: self.resolve(owner, chat, profile, 1), clock=self.clock)
        self.core = a3.CoreServiceHost(self.store, scopes={}, material_turn_verifier=router)
        stage = self.root/'stage'; stage.mkdir(mode=0o700, exist_ok=True)
        self.core.material_staging_dir = str(stage)
        self.materials = a3.materials.AttachmentMaterials(self.core, registry_root=self.root/'materials',
                                                        allowed_mimes=['audio/wav'])
        self.materials._registry_type = a3.recovery_registry_factory(lambda root: self.mm)
        self.authorized = NativeASRAuthority(self.core, self.materials,
            selector_for=lambda identity: 'selected-daily', identity_for=self.identity,
            native_context=self.context, signer_for_scope=lambda owner, chat, profile: self.resolve(owner, chat, profile, 0),
            material_broker=self.root/'b.sock')
        self.ipc = a3.BrokerServer(self.root/'b.sock', self.authorized, school_uid=os.geteuid()); self.ipc.start()
        self.mm_host = a3.i0_host.NativeMMHost(self.root/'materials', {self.scope: dict(store=self.mm,
            context_factory=self.authorized.context, grants=self.authorized.grants)})
        self.service = a3.ASRService(self.store, self.materials, self.mm_host.executor,
                                    request_authority=self.authorized.request)
        self.app = a3.App(root=a3.I0, services={'asr': self.service, 'attachments': self.materials})
        self.app.set_auth_provider(lambda request: self.identity())
        a3.attachment_feature.register(self.app); a3.asr_feature.register(self.app)

    def row(self, chat=None):
        return self.service._row((*self.scope, chat or self.selected), 'asr')

    def source(self):
        return self.authorized._sources[self.prepared[self.selected]['attempt_id']]

    def request(self, suffix, body=None, **kw):
        return self.app.handle(a3.Request(kw.get('method', 'POST'), '/api/features/'+suffix,
                                          kw.get('query', {}), {}, body))

    def ok(self, suffix, body=None, **kw):
        status, result = self.request(suffix, body, **kw)
        self.assertLess(status, 300, result)
        return result

    def run_asr(self, operation):
        return self.ok('asr/'+operation, dict(session_id=self.selected, request_key='asr'))

    def signer(self):
        return self.configured[self.owner, self.selected, self.scope[1]][0]

    def processing_args(self):
        row = self.row()
        with self.authorized.request('resume', row, self.identity()):
            ctx = self.authorized.context(self.identity(), row)
            args = dict(material_ref=json.loads(row['material_ref']), options=dict(job_ref=row['attempt_id']))
            envelope = self.authorized.grants(ctx, args)['_processing_turn']
        return dict(envelope=envelope, binding=deepcopy(envelope['payload']['binding']))

    def test_two_current_native_sessions_explicit_submit_recovery_and_no_replay(self):
        records = []
        for chat in ('native-one', 'native-two'):
            self.selected = chat
            before = self.row()
            self.assert_denied(self.run_asr('resume'))
            done = self.run_asr('submit')
            self.assertEqual(done['state'], 'completed', done)
            self.assertEqual(done['attempt_id'], before['attempt_id'])
            self.assertEqual(done['material_ref'], json.loads(before['material_ref']))
            job, meta = self.mm.load(before['attempt_id'])
            self.assertEqual(job.task_ref, before['task_ref'])
            self.assertEqual(meta['processing_binding']['principal'], dict(owner=self.owner, chat=chat,
                profile='daily', host='isolated-native-host', task=before['task_ref']))
            for operation in ('resume', 'submit'):
                self.assertEqual(self.run_asr(operation)['state'], 'completed')
            listed = self.ok('asr/jobs', method='GET', query={'session_id': [chat]})['jobs']
            self.assertEqual([r['attempt_id'] for r in listed], [before['attempt_id']])
            self.assertNotIn('capability_result', listed[0])
            records.append(dict(profile='daily', chat=chat, task=before['task_ref'], attempt=before['attempt_id'],
                                material_ref=done['material_ref']))
        self.assertNotEqual(records[0]['attempt'], records[1]['attempt'])
        self.assertEqual(self.provider.calls, 2)
        # Real native recovery fence, same guard/store, new epoch; no auto consent.
        import time
        before = self.mm.guard.status()
        with self.mm.guard.snapshot_fence(recovery_id='a4-two-scope-fence', expected_epoch=before['store_epoch'],
                mode='reject', deadline=time.monotonic()+5): pass
        for chat in ('native-one', 'native-two'):
            self.selected = chat
            self.assert_denied(self.run_asr('resume'))
            self.assertEqual(self.run_asr('submit')['state'], 'completed')
            self.assertEqual(self.row()['attempt_id'], self.prepared[chat]['attempt_id'])
        self.assertEqual(self.provider.calls, 2)
        self.ipc.stop(); self.authorized.close(); self.core.material_authority.close()
        self.store.close(); self.store = a3.Store(self.root/'core.db', self.root/'blobs')
        self.native_db.close(); self.native_db = a3.SessionDB(self.root/'native.db')
        self.ownership = a3.i0_host.NativeSessionOwnership({self.scope: self.native_db})
        self.mount()
        for chat in ('native-one', 'native-two'):
            self.selected = chat
            self.assert_denied(self.run_asr('resume'))
            self.assertEqual(self.run_asr('submit')['state'], 'completed')
            self.assertEqual(self.row()['attempt_id'], self.prepared[chat]['attempt_id'])
        self.assertEqual(self.provider.calls, 2)
        if os.environ.get('UI26_U10_A4_EVIDENCE'):
            Path(os.environ['UI26_U10_A4_EVIDENCE'], 'normal-scopes-positive.json').write_text(json.dumps(dict(
                scopes=records, provider_calls=self.provider.calls, bytes=len(self.raw),
                sha256=hashlib.sha256(self.raw).hexdigest(), profile_relabelled=False,
                evidence_level='mounted U09/U10/native MM/Core verifier; synthetic identities/audio; fake provider'), indent=2)+'\n')

    def test_current_mapping_unregister_and_native_revoke_deny_cached_release(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        key = (self.owner, self.selected, self.scope[1])
        pair = self.configured.pop(key)
        for operation in ('resume', 'submit'): self.assert_denied(self.run_asr(operation))
        self.configured[key] = pair
        self.native_db._execute_write(lambda conn: conn.execute("UPDATE sessions SET user_id='revoked' WHERE id=?", (self.selected,)))
        self.assertEqual(self.request('asr/resume', dict(session_id=self.selected, request_key='asr'))[0], 403)
        with self.assertRaises(PermissionError):
            with self.core.material_authority.lock: self.core.material_authority._grant(self.source()['binding'])
        self.assertEqual(self.provider.calls, 1)

    def test_mapping_revoked_at_provider_return_blocks_transcript(self):
        self.provider.after_request = lambda: self.configured.pop((self.owner, self.selected, self.scope[1]))
        self.assert_denied(self.run_asr('submit'))
        self.assert_denied(self.run_asr('resume'))
        self.assertEqual(self.provider.calls, 1)

    def test_both_normal_session_revoke_purposes_are_terminal(self):
        for chat, purpose in (('native-one', 'material_revoke'), ('native-two', 'processing_revoke')):
            self.selected = chat
            self.assertEqual(self.run_asr('submit')['state'], 'completed')
            source = self.source(); authority = self.core.material_authority
            event = dict(source['consent'], event_id='stop-'+chat, text='/stop')
            if purpose == 'material_revoke':
                payload = dict(binding=source['binding'])
                operation = 'revoke'
            else:
                args = self.processing_args()
                grant = authority.call('processing_begin', args, source['connection'])
                payload = dict(ticket=grant['ticket'], binding=args['binding'])
                operation = 'processing_revoke'
            packet = dict(payload=payload, credential=self.signer().issue(event, purpose, payload))
            self.assertTrue(authority.call(operation, packet, source['connection'])['revoked'])
            for operation in ('resume', 'submit'): self.assert_denied(self.run_asr(operation))
        self.assertEqual(self.provider.calls, 2)

    def test_cross_scope_signed_forgery_signature_purpose_payload_and_nonce(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        authority = self.core.material_authority
        source = self.source()
        for field, value in (('owner', '["other","daily"]'), ('profile', 'other-profile'), ('chat', 'native-two')):
            args = self.processing_args()
            args['binding']['principal'][field] = value
            args['envelope']['payload']['binding'] = args['binding']
            payload = args['envelope']['payload']
            # Valid MAC with real original signer, but a forged requested scope.
            args['envelope']['credential'] = self.signer().issue(source['consent'], 'processing_issue', payload)
            with self.assertRaises(PermissionError): authority.call('processing_begin', args, source['connection'])
        # A fully signed other-session consent cannot authorize this task either.
        args = self.processing_args(); payload = args['envelope']['payload']
        other = self.configured[self.owner, 'native-two', 'daily'][0]
        event = dict(source['consent'], chat='native-two')
        args['envelope']['credential'] = other.issue(event, 'processing_issue', payload)
        with self.assertRaises(PermissionError): authority.call('processing_begin', args, source['connection'])
        router = authority.verifier
        for sender, profile in (('["other","daily"]', 'daily'), (self.owner, 'other-profile')):
            packet = self.processing_args()['envelope']
            foreign = TurnSigner(b't'*32, owner=sender, chat=self.selected, profile=profile, clock=self.clock)
            event = dict(source['consent'], sender=sender, profile=profile)
            credential = foreign.issue(event, 'processing_issue', packet['payload'])
            # The MAC is genuine; the unverified event cannot select a verifier
            # or override the configured scope derived from the exact payload.
            with self.assertRaises(ValueError): router.verify(credential, 'processing_issue', packet['payload'])
        for mutation in ('mac', 'purpose', 'payload', 'expiry'):
            args = self.processing_args(); packet = args['envelope']; payload = packet['payload']
            if mutation == 'mac': packet['credential']['mac'] = '0'*64
            elif mutation == 'purpose': packet['credential'] = self.signer().issue(source['consent'], 'material_read', payload)
            elif mutation == 'payload': payload['allowed_actions'] = ['dispatch']
            else: self.now += 301
            with self.assertRaises(ValueError): router.verify(packet['credential'], 'processing_issue', payload)
            if mutation == 'expiry': self.now -= 301
        args = self.processing_args(); packet = args['envelope']
        router.verify(packet['credential'], 'processing_issue', packet['payload'])
        with self.assertRaises(ValueError): router.verify(packet['credential'], 'processing_issue', packet['payload'])
        # Adapter never routes the school issuer, arbitrary tools or other MM operations.
        for purpose in ('material_issue', 'manual_issue', 'other'):
            with self.assertRaises(ValueError): router.verify({}, purpose, {})
        args = self.processing_args(); args['envelope']['payload']['binding']['operation'] = 'parse_document'
        with self.assertRaises(ValueError): router.verify({}, 'processing_issue', args['envelope']['payload'])
        self.assertEqual(self.provider.calls, 1)

    def test_default_school_binding_and_explicit_exact_profile(self):
        event = dict(sender=self.owner, chat=self.selected, profile='daily', event_id='ordinary', text='Transcribe')
        legacy = TurnSigner(b't'*32, owner=self.owner, chat=self.selected, clock=self.clock)
        with self.assertRaisesRegex(ValueError, 'untrusted_school_turn'): legacy.issue(event, 'processing_issue', {})
        school = dict(event, profile='secretary-school')
        credential = legacy.issue(school, 'processing_issue', {})
        legacy_verifier = TurnVerifier(b't'*32, owner=self.owner, chat=self.selected, clock=self.clock)
        self.assertEqual(legacy_verifier.verify(credential, 'processing_issue', {}), school)
        ordinary = self.signer().issue(event, 'processing_issue', {})
        with self.assertRaises(ValueError): legacy_verifier.verify(ordinary, 'processing_issue', {})
        with self.assertRaises(ValueError): self.signer().issue(school, 'processing_issue', {})
        for profile in ('', ' ', None, '*'):
            if profile == '*':
                exact = TurnSigner(b't'*32, owner=self.owner, chat=self.selected, profile=profile)
                with self.assertRaises(ValueError): exact.issue(event, 'processing_issue', {})
            else:
                with self.assertRaises(ValueError): TurnSigner(b't'*32, owner=self.owner, chat=self.selected, profile=profile)

    def test_wrong_host_mapping_and_clock_rejected(self):
        key = (self.owner, self.selected, 'daily')
        signer, verifier = self.configured[key]
        for invalid in (TurnVerifier(b't'*32, owner=self.owner, chat='native-two', profile='daily', clock=self.clock),
                        TurnVerifier(b't'*32, owner=self.owner, chat=self.selected, profile='other', clock=self.clock),
                        TurnVerifier(b't'*32, owner=self.owner, chat=self.selected, profile='daily', clock=lambda: self.now)):
            self.configured[key] = signer, invalid
            self.assert_denied(self.run_asr('submit'))
        self.configured[key] = signer, verifier
        self.assertEqual(self.provider.calls, 0)

    def test_unregistered_session_cannot_issue_even_when_natively_owned(self):
        del self.configured[self.owner, self.selected, 'daily']
        self.assertIn(self.selected, self.identity()['allowed_sessions'])
        self.assert_denied(self.run_asr('submit'))
        self.assertEqual(self.row()['dispatched'], 0)
        self.assertEqual(self.provider.calls, 0)

    def test_signer_selection_uses_exact_stored_session_not_ambient_selection(self):
        # Authenticated request selects a second actually owned session while
        # an unrelated host/UI variable still names the first one.
        self.assertEqual(self.selected, 'native-one')
        result = self.ok('asr/submit', dict(session_id='native-two', request_key='asr'))
        self.assertEqual(result['state'], 'completed', result)
        self.assertEqual(result['attempt_id'], self.prepared['native-two']['attempt_id'])
        self.assertEqual(self.row('native-one')['dispatched'], 0)
        self.assertEqual(self.provider.calls, 1)


if __name__ == '__main__': unittest.main()
