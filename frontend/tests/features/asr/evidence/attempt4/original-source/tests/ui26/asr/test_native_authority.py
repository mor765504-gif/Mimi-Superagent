"""Real mounted U09/U10 + native sessions/Core/MM. Only provider I/O is fake.

Synthetic account, 10ms WAV and in-memory test signing key; no installed state,
real microphone, secret file, network request or paid provider is accessed.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
import wave

BACK = Path(__file__).resolve().parents[3]
LAB = Path(os.environ.get('UI26_U10_ROOT', BACK.parents[1])).resolve()
I0 = Path(os.environ.get('UI26_I0_ROOT', LAB.parent/'I0')).resolve()
U09 = Path(os.environ.get('UI26_U09_ROOT', LAB.parent/'U09')).resolve()
NATIVE = Path(os.environ.get('UI26_NATIVE_ROOT', I0/'.local/i0-attempt6/native-original')).resolve()
sys.path[:0] = [str(LAB), str(I0), str(BACK), str(BACK/'core'), str(NATIVE)]
LOADED_PRODUCERS = {}


def load(name, path):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if name == 'u10_actual_i0_native_host' and os.environ.get('UI26_I0_HOST_SHA256'):
        if digest != os.environ['UI26_I0_HOST_SHA256']:
            raise AssertionError('I0 host changed from explicitly selected test input')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    exec(compile(raw, str(path), 'exec'), module.__dict__)  # execute exactly the bytes fingerprinted above
    LOADED_PRODUCERS[str(path)] = digest
    return module


materials = load('adapters.multimodal.ui26_materials', U09/'.local/backend/adapters/multimodal/ui26_materials.py')
load('server.shared.materials', U09/'server/shared/materials.py')
attachment_feature = load('u10_actual_u09_feature', U09/'server/features/attachments/feature.py')
asr_feature = load('u10_actual_asr_feature', LAB/'server/features/asr/feature.py')
i0_host = load('u10_actual_i0_native_host', I0/'.local/backend/deploy/mimi_cli/ui26_host.py')

# Native imports must resolve only this newly empty home, never installed config.
_native_home = tempfile.TemporaryDirectory(prefix='u10-a3-native-home-', dir='/tmp')
os.environ['HERMES_HOME'] = _native_home.name
from hermes_state import SessionDB
from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost
from adapters.capability_contracts import MaterialRef
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.secretary_school.broker import BrokerServer
from adapters.multimodal import production as p
from adapters.multimodal.service import processing_binding
from adapters.multimodal.ui26_asr import ASRService, NativeASRExecutor, recovery_registry_factory
from adapters.multimodal.tests.test_processing_authority import Provider
from deploy.mimi_cli.ui26_asr_authority import NativeASRAuthority
from server.app import App, Request


class CoreProcessingPort:
    """Direct legacy consumer of the actual Core gate for the preserved negative."""
    def __init__(self, authority, connection):
        self.authority, self.connection = authority, connection
    def begin(self, envelope, *, binding):
        return self.authority.call('processing_begin', dict(envelope=envelope, binding=binding), self.connection)
    def check(self, **args):
        return self.authority.call('processing_check', args, self.connection)
    def release(self, **args):
        return self.authority.call('processing_release', args, self.connection)


class NativeAuthorityTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        for path, digest in LOADED_PRODUCERS.items():
            if hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
                raise AssertionError('direct producer changed during this focused test: '+path)
        if os.environ.get('UI26_U10_A3_EVIDENCE'):
            Path(os.environ['UI26_U10_A3_EVIDENCE'], 'loaded-producers.json').write_text(
                json.dumps(LOADED_PRODUCERS, indent=2)+'\n')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u10-a3-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.scope = ('p', 'secretary-school')
        self.owner = json.dumps(list(self.scope), separators=(',', ':'))
        self.now = 1800000000
        self.signer = TurnSigner(b't'*32, owner=self.owner, chat='s', clock=lambda: self.now)
        self.native_db = SessionDB(self.root/'native.db')
        self.addCleanup(lambda: self.native_db.close())
        self.ownership = i0_host.NativeSessionOwnership({self.scope: self.native_db})
        self.native_db.create_session('s', source='api_server', profile_name=self.scope[1])
        self.ownership.grant_session(self.facts(), 's')
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(lambda: self.store.close())
        for schema in (U09/'.local/backend/core/assisthub_core/ui26_schema_attachments.sql',
                       BACK/'core/assisthub_core/ui26_schema_asr.sql'):
            self.store.conn.executescript(schema.read_text())
        root = self.root/'materials'/hashlib.sha256(self.owner.encode()).hexdigest()/'media'
        root.mkdir(mode=0o700, parents=True)
        # Native private_root checks all ancestors: isolate newly created directories.
        for node in (root.parent, root.parent.parent): node.chmod(0o700)
        control = self.root/'mm-control'; control.mkdir(mode=0o700)
        self.mm = p.MMJobStore(root, control_root=control)
        self.mm.guard.initialize_live()  # ONLY this new empty test domain, before upload
        self.budget = p.MonthlyBudget(root, recovery_guard=self.mm.guard)
        case = self
        class ExactProvider(Provider):
            def request(provider, task, binding):
                inline = task['payload']['messages'][-1]['content'][0]['input_audio']['data']
                case.assertEqual(base64.b64decode(inline.split(',', 1)[1]), case.raw)
                case.assertEqual(task['attempt_id'], case.prepared['attempt_id'])
                case.assertEqual(task['task_ref'], case.row()['task_ref'])
                return super().request(task, binding)
        self.provider = ExactProvider(self.budget)
        raw = io.BytesIO()
        with wave.open(raw, 'wb') as wav:
            wav.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
            wav.writeframes(b'\x00\x01'*480)
        self.raw = raw.getvalue()
        self.mount()
        self.addCleanup(lambda: self.authorized.close())
        self.addCleanup(lambda: self.core.material_authority.close())
        self.addCleanup(lambda: self.ipc.stop())
        upload = self.ok('attachments/upload', dict(session_id='s', request_key='audio',
            original_name='recording.wav', declared_mime='audio/wav',
            content_base64=base64.b64encode(self.raw).decode()))
        self.assertEqual(upload['status'], 'registered', upload)
        self.ref = MaterialRef.from_dict(upload['material_ref'])
        self.prepared = self.ok('asr/prepare', dict(session_id='s', request_key='asr', upload_request_key='audio',
            draft_id='original-draft', draft_revision=1, material_ref=upload['material_ref'], options={}))
        self.assertEqual(self.prepared['state'], 'prepared')
        self.assertEqual(self.provider.calls, 0)

    def facts(self):
        return dict(authenticated=True, principal=self.scope[0], profile=self.scope[1], allowed_sessions=[])

    def identity(self, selector='selected'):
        if selector != 'selected': return None
        facts = self.facts()
        return dict(facts, allowed_sessions=self.ownership.sessions(facts))

    def context(self, identity, row):
        return dict(p.ProcessingHostContext(self.owner, row['session_id'], row['profile'], 'isolated-native-host',
                                           row['task_ref'], row['attempt_id']).to_dict(),
            blob_root=self.mm.guard.root, job_store=self.mm, artifact_sink=self.mm.artifact_sink,
            client=self.provider, binding=self.provider.binding,
            asr_sync_max_duration_s=60, asr_sync_max_bytes=10**7)

    def mount(self):
        self.core = CoreServiceHost(self.store, scopes={}, material_turn_verifier=TurnVerifier(
            b't'*32, owner=self.owner, chat='s', clock=lambda: self.now))
        stage = self.root/'stage'; stage.mkdir(mode=0o700, exist_ok=True)
        self.core.material_staging_dir = str(stage)
        self.materials = materials.AttachmentMaterials(self.core, registry_root=self.root/'materials',
                                                       allowed_mimes=['audio/wav'])
        self.materials._registry_type = recovery_registry_factory(lambda root: self.mm)
        self.authorized = NativeASRAuthority(self.core, self.materials, selector_for=lambda identity: 'selected',
            identity_for=self.identity, native_context=self.context, signer_for=lambda identity: self.signer,
            material_broker=self.root/'b.sock')
        self.ipc = BrokerServer(self.root/'b.sock', self.authorized, school_uid=os.geteuid())
        self.ipc.start()
        self.mm_host = i0_host.NativeMMHost(self.root/'materials', {self.scope: dict(store=self.mm,
                    context_factory=self.authorized.context, grants=self.authorized.grants)})
        self.service = ASRService(self.store, self.materials, self.mm_host.executor,
                                  request_authority=self.authorized.request)
        self.app = App(root=I0, services={'asr': self.service, 'attachments': self.materials})
        self.app.set_auth_provider(lambda request: self.identity())
        attachment_feature.register(self.app); asr_feature.register(self.app)

    def row(self):
        return self.service._row((*self.scope, 's'), 'asr')

    def request(self, suffix, body=None, *, method='POST', query=None):
        return self.app.handle(Request(method, '/api/features/'+suffix, query or {}, {}, body))

    def ok(self, suffix, body=None, **kw):
        status, result = self.request(suffix, body, **kw)
        self.assertLess(status, 300, result)
        return result

    def run_asr(self, operation):
        return self.ok('asr/'+operation, dict(session_id='s', request_key='asr'))

    def assert_denied(self, result):
        self.assertEqual(result['state'], 'needs_authorization', result)
        self.assertIsNone(result['capability_result']['data'])
        self.assertEqual(result['capability_result']['evidence_refs'], [])

    def source(self):
        return self.authorized._sources[self.prepared['attempt_id']]

    def event(self, event_id, text):
        return dict(sender=self.owner, chat='s', profile=self.scope[1], event_id=event_id, text=text)

    def test_original_native_issuer_rejection_and_processing_gate_preserved(self):
        connection, peer = socket.socketpair()
        try:
            authority = self.core.material_authority
            challenge = authority.call('challenge', {}, connection)
            event = self.event('original-upload', 'Read exact original')
            payload = dict(challenge=challenge, materials=[self.ref.to_dict()], actions=['read'])
            # Original I0 red assertion stays unchanged: this is NOT transcription success.
            with self.assertRaisesRegex(PermissionError, 'exact_current_original_required'):
                authority.call('issue', dict(payload=payload,
                    credential=self.signer.issue(event, 'material_issue', payload)), connection)
            ctx = dict(self.context(self.identity(), self.row()), processing_authority=CoreProcessingPort(authority, connection))
            ctx.update(material_registry=self.materials._registry(*self.scope, 'audio/wav'))
            ctx['resolve_blob'] = ctx['material_registry'].resolve
            ctx['audio_profile'] = ctx['material_registry'].audio_profile
            ctx['audio_source'] = ctx['material_registry'].audio_source
            def grants(ctx, args):
                binding = processing_binding(ctx, self.ref, 'transcribe_audio', args,
                                             ctx['attempt_id'], self.mm.guard.status()['store_epoch'])
                event = self.event('old-explicit-processing', 'Process isolated original')
                payload = dict(binding=binding, allowed_actions=['dispatch', 'resume', 'release'],
                    consent=dict(kind='explicit_processing_approval', event_id=event['event_id'], action='transcribe_audio'))
                return {'_processing_turn': dict(payload=payload,
                    credential=self.signer.issue(event, 'processing_issue', payload))}
            result = NativeASRExecutor(grants, lambda identity, row: ctx)(self.row(), self.identity(), resume=False)
            self.assertEqual(result['status'], 'needs_authorization', result)
            self.assertEqual(self.provider.calls, 0)
        finally:
            self.core.material_authority.disconnect(connection); connection.close(); peer.close()

    def test_exact_mounted_positive_refresh_reopen_same_attempt_once(self):
        before = self.row()
        self.assertEqual(self.ref.source_ref, dict(surface='ui26-attachments', session_id='s', request_key='audio'))
        registry = self.materials._registry(*self.scope, 'audio/wav')
        self.assertIs(registry.state.guard, self.mm.guard)
        self.assertEqual(registry.content(self.ref), self.raw)
        # Upload/prepare and automatic resume do not create processing consent.
        self.assert_denied(self.run_asr('resume'))
        self.assertEqual(self.row()['dispatched'], 0)
        result = self.run_asr('submit')
        self.assertEqual(result['state'], 'completed', result)
        self.assertEqual(result['capability_result']['data']['transcript_raw'], 'SYNTHETIC PRIVATE TRANSCRIPT')
        source = self.source()
        self.assertEqual(source['binding']['task'], before['task_ref'])
        self.assertNotEqual(source['event']['event_id'], source['consent']['event_id'])
        self.assertEqual(result['material_ref'], self.ref.to_dict())
        self.assertEqual(result['attempt_id'], before['attempt_id'])
        self.assertEqual(self.provider.calls, 1)
        for operation in ('resume', 'submit', 'resume'):
            refreshed = self.run_asr(operation)
            self.assertEqual(refreshed['state'], 'completed', refreshed)
            self.assertEqual(refreshed['job_ref'], before['attempt_id'])
        listed = self.ok('asr/jobs', method='GET', query={'session_id': ['s']})['jobs'][0]
        self.assertNotIn('capability_result', listed)
        native_job, meta = self.mm.load(before['attempt_id'])
        self.assertEqual(native_job.task_ref, before['task_ref'])
        self.assertEqual(meta['processing_binding']['principal'], dict(owner=self.owner, chat='s',
            profile=self.scope[1], host='isolated-native-host', task=before['task_ref']))
        self.assertEqual(meta['material_ref'], self.ref.to_dict())
        self.ipc.stop(); self.core.material_authority.close()
        self.store.close(); self.store = Store(self.root/'core.db', self.root/'blobs')
        self.native_db.close(); self.native_db = SessionDB(self.root/'native.db')
        self.ownership = i0_host.NativeSessionOwnership({self.scope: self.native_db})
        self.mount()  # same existing MM owner/guard; no bootstrap/recovery reopen
        self.assert_denied(self.run_asr('resume'))  # bearer grants were NOT restored
        recovered = self.run_asr('submit')  # new explicit consent; durable claim selects resume only
        self.assertEqual(recovered['state'], 'completed', recovered)
        self.assertEqual(recovered['attempt_id'], before['attempt_id'])
        self.assertEqual(self.row()['task_ref'], before['task_ref'])
        self.assertEqual(self.provider.calls, 1)
        all_json = '\n'.join(path.read_text() for path in registry.root.glob('*.json'))
        for forbidden in ('"mac"', '"credential"', '"_processing_turn"', '"_material_turn"'):
            self.assertNotIn(forbidden, all_json)
        if os.environ.get('UI26_U10_A3_EVIDENCE'):
            Path(os.environ['UI26_U10_A3_EVIDENCE'], 'native-positive.json').write_text(json.dumps(dict(
                evidence_level='isolated actual app/Core/native sessions/MM; synthetic identity and fake provider',
                material_ref=self.ref.to_dict(), bytes=len(self.raw), sha256=hashlib.sha256(self.raw).hexdigest(),
                task_ref=before['task_ref'], attempt_id=before['attempt_id'], provider_calls=self.provider.calls,
                reopened_state=recovered['state'], same_guard=registry.state.guard is self.mm.guard), indent=2)+'\n')

    def test_current_session_owner_profile_and_job_binding_rechecked(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        original = self.row()
        authority = self.core.material_authority
        source = self.source()
        for field, value in (('task_ref', 'wrong-task'), ('attempt_id', 'wrong-attempt'),
                             ('options', '{"language":"zh"}'), ('upload_request_key', 'other-audio')):
            with self.subTest(field=field):
                with self.store._lock, self.store.conn:
                    self.store.conn.execute('UPDATE ui26_asr_jobs SET '+field+'=?', (value,))
                with self.assertRaises(PermissionError):
                    with authority.lock: authority._grant(source['binding'])
                with self.store._lock, self.store.conn:
                    self.store.conn.execute('UPDATE ui26_asr_jobs SET '+field+'=?', (original[field],))
        for column, value in (('user_id', 'foreign'), ('profile_name', 'foreign')):
            self.native_db._execute_write(lambda conn: conn.execute('UPDATE sessions SET '+column+'=? WHERE id=?', (value, 's')))
            self.assertEqual(self.request('asr/resume', dict(session_id='s', request_key='asr'))[0], 403)
            with self.assertRaisesRegex(PermissionError, 'current_asr_session_required'):
                with authority.lock: authority._grant(source['binding'])
            correct = self.scope[0] if column == 'user_id' else self.scope[1]
            self.native_db._execute_write(lambda conn: conn.execute('UPDATE sessions SET '+column+'=? WHERE id=?', (correct, 's')))
        self.assertEqual(self.provider.calls, 1)

    def test_browser_grants_identity_and_ref_injection_rejected(self):
        for extra in ({'_processing_turn': {}}, {'credential': {}}, {'attempt_id': 'forged'}, {'principal': 'foreign'}):
            self.assertEqual(self.request('asr/submit', dict(session_id='s', request_key='asr', **extra))[0], 400)
        before = self.row()
        with self.assertRaises(PermissionError):
            with self.authorized.request('submit', dict(before, task_ref='forged'), self.identity()): pass
        self.assertEqual(self.provider.calls, 0)

    def test_original_bytes_and_upload_cancellation_deny_release(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        registry = self.materials._registry(*self.scope, 'audio/wav')
        path = registry.resolve(self.ref)
        path.write_bytes(self.raw[:-2]+b'xx')
        self.assert_denied(self.run_asr('resume'))
        path.write_bytes(self.raw)
        self.ok('attachments/cancel', dict(session_id='s', request_key='audio'))
        self.assert_denied(self.run_asr('resume'))
        self.assertEqual(self.provider.calls, 1)

    def test_expiry_requires_explicit_consent_renewal_without_resubmit(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        old_binding = deepcopy(self.source()['binding'])
        self.now += 301
        self.assert_denied(self.run_asr('resume'))
        self.assertEqual(self.provider.calls, 1)
        self.now -= 301
        self.assert_denied(self.run_asr('resume'))  # observed expiry cannot revive on clock rollback
        self.now += 301
        renewed = self.run_asr('submit')
        self.assertEqual(renewed['state'], 'completed', renewed)
        self.assertEqual(self.provider.calls, 1)
        with self.assertRaises(PermissionError):
            with self.core.material_authority.lock: self.core.material_authority._grant(old_binding)

    def test_material_revoke_and_disconnect_are_terminal_for_held_source(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        source = self.source(); authority = self.core.material_authority
        event = self.event('stop-current', '/stop'); payload = dict(binding=source['binding'])
        self.assertTrue(authority.call('revoke', dict(payload=payload,
            credential=self.signer.issue(event, 'material_revoke', payload)), source['connection'])['revoked'])
        for operation in ('resume', 'submit'):
            self.assert_denied(self.run_asr(operation))
        source['peer'].close()
        self.assert_denied(self.run_asr('resume'))
        self.assertEqual(self.provider.calls, 1)

    def test_revoke_at_provider_completion_discards_transcript_and_never_replays(self):
        def revoke():
            source = self.source(); event = self.event('stop-at-provider', '/stop')
            payload = dict(binding=source['binding'])
            self.core.material_authority.call('revoke', dict(payload=payload,
                credential=self.signer.issue(event, 'material_revoke', payload)), source['connection'])
        self.provider.after_request = revoke
        self.assert_denied(self.run_asr('submit'))
        self.assert_denied(self.run_asr('resume'))
        self.assertEqual(self.provider.calls, 1)

    def test_ambiguous_outcome_same_attempt_guard_and_single_provider_call(self):
        self.provider.ambiguous = True
        initial = self.row()
        result = self.run_asr('submit')
        self.assertEqual(result['state'], 'unknown', result)
        for operation in ('resume', 'submit', 'resume'):
            result = self.run_asr(operation)
            self.assertEqual(result['state'], 'unknown', result)
            self.assertEqual(result['attempt_id'], initial['attempt_id'])
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self.row()['task_ref'], initial['task_ref'])
        self.assertIs(self.materials._registry(*self.scope, 'audio/wav').state.guard, self.mm.guard)

    def processing_args(self):
        row = self.row()
        with self.authorized.request('resume', row, self.identity()):
            ctx = self.authorized.context(self.identity(), row)
            args = dict(material_ref=self.ref.to_dict(), options=dict(job_ref=row['attempt_id']))
            envelope = self.authorized.grants(ctx, args)['_processing_turn']
        return dict(envelope=envelope, binding=deepcopy(envelope['payload']['binding']))

    def test_native_processing_exact_binding_signature_and_separate_consent(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        authority = self.core.material_authority; source = self.source()
        base = self.processing_args()
        mutations = [('principal.'+key, 'foreign') for key in ('owner', 'chat', 'profile', 'host', 'task')]
        mutations += [('attempt_id', 'foreign'), ('store_epoch', 'foreign'), ('arguments_sha256', 'a'*64),
                      ('material_ref.sha256', 'a'*64)]
        for field, value in mutations:
            with self.subTest(field=field):
                args = deepcopy(base); binding = args['binding']
                if '.' in field:
                    first, last = field.split('.'); binding[first][last] = value
                else: binding[field] = value
                payload = args['envelope']['payload']; payload['binding'] = binding
                args['envelope']['credential'] = self.signer.issue(source['consent'], 'processing_issue', payload)
                with self.assertRaises(PermissionError):
                    authority.call('processing_begin', args, source['connection'])
        args = self.processing_args()
        args['envelope']['credential']['mac'] = '0'*64
        with self.assertRaisesRegex(PermissionError, 'material_native_signature_required'):
            authority.call('processing_begin', args, source['connection'])
        args = self.processing_args(); payload = args['envelope']['payload']
        payload['consent']['event_id'] = source['event']['event_id']
        args['envelope']['credential'] = self.signer.issue(source['event'], 'processing_issue', payload)
        with self.assertRaisesRegex(PermissionError, 'native_processing_consent_mismatch'):
            authority.call('processing_begin', args, source['connection'])
        self.assertEqual(self.provider.calls, 1)

    def test_processing_revocation_cannot_be_renewed_by_resume_or_submit(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        authority = self.core.material_authority; source = self.source()
        args = self.processing_args()
        grant = authority.call('processing_begin', args, source['connection'])
        event = self.event('processing-stop', '/stop')
        payload = dict(ticket=grant['ticket'], binding=args['binding'])
        self.assertTrue(authority.call('processing_revoke', dict(payload=payload,
            credential=self.signer.issue(event, 'processing_revoke', payload)), source['connection'])['revoked'])
        for operation in ('resume', 'submit'):
            self.assert_denied(self.run_asr(operation))
        self.assertEqual(self.provider.calls, 1)

    def test_current_host_and_shared_recovery_owner_cannot_change(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        original = self.authorized.delegate.native_context
        for key, value in (('owner_ref', 'foreign'), ('profile_ref', 'foreign'), ('chat_id', 'foreign'),
                           ('task_ref', 'foreign'), ('attempt_id', 'foreign'), ('host_ref', 'foreign'),
                           ('blob_root', self.root/'foreign')):
            with self.subTest(key=key):
                self.authorized.delegate.native_context = lambda identity, row, key=key, value=value: dict(
                    original(identity, row), **{key: value})
                self.assert_denied(self.run_asr('resume'))
        self.authorized.delegate.native_context = original
        control = self.root/'foreign-control'; control.mkdir(mode=0o700)
        data = self.root/'foreign-mm'; data.mkdir(mode=0o700)
        foreign = p.MMJobStore(data, control_root=control)
        foreign.guard.initialize_live()  # separate EMPTY negative-check domain
        self.authorized.delegate.native_context = lambda identity, row: dict(original(identity, row), job_store=foreign)
        self.assert_denied(self.run_asr('resume'))
        self.assertEqual(self.provider.calls, 1)

    def test_real_native_recovery_fence_reconsent_same_attempt_no_replay(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        original = self.row(); before = self.mm.guard.status()
        with self.mm.guard.snapshot_fence(recovery_id='u10-local-fence', expected_epoch=before['store_epoch'],
                mode='reject', deadline=time.monotonic()+5) as ticket:
            manifest = self.mm.guard.snapshot_manifest(ticket)
            self.assertIn(original['attempt_id'], manifest['dispatch_claimed_attempts'])
        after = self.mm.guard.status()
        self.assertNotEqual(before['store_epoch'], after['store_epoch'])
        self.assertEqual(before['store_id'], after['store_id'])
        self.assert_denied(self.run_asr('resume'))  # stale epoch is not current consent
        renewed = self.run_asr('submit')
        self.assertEqual(renewed['state'], 'completed', renewed)
        self.assertEqual(renewed['attempt_id'], original['attempt_id'])
        self.assertEqual(self.row()['task_ref'], original['task_ref'])
        self.assertEqual(self.provider.calls, 1)
        self.assertIs(self.materials._registry(*self.scope, 'audio/wav').state.guard, self.mm.guard)

    def test_held_source_peer_eof_denies_cached_release_and_resubmit(self):
        self.assertEqual(self.run_asr('submit')['state'], 'completed')
        self.source()['peer'].close()
        for operation in ('resume', 'submit'):
            self.assert_denied(self.run_asr(operation))
        self.assertEqual(self.provider.calls, 1)

    def test_concurrent_explicit_submit_reuses_single_native_attempt(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.run_asr('submit'), range(2)))
        for result in results:
            self.assertEqual(result['state'], 'completed', result)
            self.assertEqual(result['attempt_id'], self.prepared['attempt_id'])
        self.assertEqual(self.provider.calls, 1)


if __name__ == '__main__': unittest.main()
