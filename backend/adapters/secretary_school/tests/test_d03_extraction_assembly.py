"""Real held School and Core sockets; synthetic signed events only."""
from copy import deepcopy
from contextlib import closing
import os
import json
import multiprocessing
from pathlib import Path
import tempfile
import unittest

from adapters.secretary_school.broker import BrokerClient, BrokerServer, MaterialSourceClient
from adapters.secretary_school.runtime import SchoolBroker
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from assisthub_core.core_protocol import CoreClient
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import KEY, event, material
from core.tests.test_processing_authority import ProcessingInputs


def _core_process(root, pipe):
    verifier = TurnVerifier(KEY, owner='owner', chat='chat', clock=lambda: 1800000000)
    core = CoreServer(Path(root)/'db', Path(root)/'blobs', Path(root)/'w',
        host_socket_path=Path(root)/'h', material_turn_verifier=verifier,
        extraction_registry_socket=str(Path(root)/'b'))
    core.start()
    try:
        pipe.send(os.getpid()); pipe.recv()
    finally:
        core.stop(); pipe.close()


def _broker_process(root, pipe):
    verifier = TurnVerifier(KEY, owner='owner', chat='chat', clock=lambda: 1800000000)
    # This isolated transport test does not invoke SchoolStore operations.
    signer = TurnSigner(KEY, owner='owner', chat='chat', clock=lambda: 1800000000)
    broker = SchoolBroker(None, verifier, provider_env={}, spool_dir=root, material_host_socket=Path(root)/'h', native_signer=signer)
    server = BrokerServer(Path(root)/'b', broker, school_uid=os.geteuid())
    server.start()
    try:
        pipe.send(os.getpid()); pipe.recv()
    finally:
        server.stop(); pipe.close()


def _factory_process(config, identity, invocation, envelope, read_envelope, pipe):
    import hashlib, wave
    from adapters.capability_contracts import MaterialRef
    from adapters.multimodal.production import ProcessingHostContext, load_host_context, MaterialReadGuard
    from adapters.multimodal.job_store import ProcessingJobStore
    os.environ['ASSISTHUB_MULTIMODAL_HOST'] = config
    try:
        ctx = load_host_context(processing_context=ProcessingHostContext(**identity),
                                extraction_invocation=invocation)
        prepared = ctx.get('extraction_preparation')
        if prepared is not None: prepared.check()
        caps = ctx['extraction_capabilities']
        parent = MaterialRef.from_dict(invocation['preparation']['material'])
        args = dict(material_ref=parent.to_dict(), options={})
        guard = MaterialReadGuard(ctx['material_authority_broker'], read_envelope,
            tool='transcribe_audio', arguments=args, owner='owner', chat='chat')
        ctx['material_read_guard'] = guard
        store = ProcessingJobStore(ctx, parent, 'transcribe_audio', args, envelope)
        with store.invocation():
            track = caps.tools.probe(parent)['audio_tracks'][0]['track_id']
            with caps.extract(parent, track, guard, store) as (token, payload, child):
                altered = deepcopy(payload)
                altered['relation']['attempt'] = 'spoofed-attempt'
                if not caps.matches(token, payload) or caps.matches('wrong', payload) or caps.matches(token, altered):
                    raise AssertionError('active token matching failed')
                raw = ctx['material_registry'].content(child)
                with wave.open(str(ctx['material_registry'].resolve(child)), 'rb') as wav:
                    frames = wav.getnframes()
                result = dict(child=child.to_dict(), digest=hashlib.sha256(raw).hexdigest(), frames=frames,
                              relation=payload['relation'], token=token)
            if caps.matches(token, payload):
                raise AssertionError('released token still active')
        guard.release()
        pipe.send((os.getpid(), result, None))
    except Exception as exc:
        pipe.send((os.getpid(), None, '%s: %s' % (type(exc).__name__, exc)))
    finally:
        pipe.close()


class ThreeProcessExtractionFactoryTests(ProcessingInputs, unittest.TestCase):
    def test_actual_prepared_source_reaches_configured_mm_factory(self):
        import hashlib, sqlite3, subprocess
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.production import MMJobStore, MaterialRegistry
        from adapters.multimodal.service import processing_binding
        self.inputs()
        with tempfile.TemporaryDirectory(prefix='ep3-', dir='/tmp') as directory:
            root = Path(directory).resolve()
            ctx = multiprocessing.get_context('spawn')
            processes = []
            def launch(target):
                parent, child = ctx.Pipe()
                process = ctx.Process(target=target, args=(str(root), child))
                process.start(); child.close(); processes.append((process, parent))
                self.assertTrue(parent.poll(10), 'host startup timeout')
                return parent.recv()
            try:
                core_pid = launch(_core_process)
                broker_pid = launch(_broker_process)
                signer = TurnSigner(KEY, owner='owner', chat='chat', clock=lambda: 1800000000)
                input_path = root/'input.mp4'
                subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
                    'sine=frequency=440:duration=0.25','-c:a','aac',str(input_path)], check=True, timeout=30)
                raw = input_path.read_bytes()
                parent = dict(material(),sha256=hashlib.sha256(raw).hexdigest(),mime='video/mp4',original_name='input.mp4')
                data, control = root/'media', root/'control'
                data.mkdir(mode=0o700); control.mkdir(mode=0o700)
                jobs = MMJobStore(data, control_root=control)
                epoch = jobs.guard.initialize_live()['store_epoch']
                with closing(MaterialSourceClient(root/'b', signer, event(), [parent])) as source:
                    identity = dict(owner_ref='owner', chat_id='chat', profile_ref='secretary-school',
                        host_ref='synthetic-native-host', task_ref=source.binding['task'], attempt_id='synthetic-issued-attempt')
                    args = dict(material_ref=parent, options={})
                    self.bound = processing_binding(identity, MaterialRef.from_dict(parent), 'transcribe_audio', args,
                        identity['attempt_id'], epoch)
                    jobs.guard.authorize_attempt(identity['attempt_id'])
                    registry = MaterialRegistry(data, 'owner', recovery_guard=jobs.guard)
                    registry.register(MaterialRef.from_dict(parent), raw, category='video')
                    grant = CoreClient(root/'h').material_authority('processing_begin', self.begin_args())
                    handle = source.prepare_extraction(parent, grant['ticket'], self.bound)
                    config = root/'host.json'
                    config.write_text(json.dumps(dict(owner='owner', chat='chat', blob_root=str(data),
                        mm_control_root=str(control), profile_ref='secretary-school', host_ref='synthetic-native-host',
                        processing_authority_broker=str(root/'b'), material_authority_required=True,
                        material_authority_broker=str(root/'b'), free_quota_only_confirmed=False)))
                    config.chmod(0o640)
                    invocation = dict(handle=handle, preparation=dict(source_binding=source.binding, material=parent,
                        processing_ticket=grant['ticket'], processing_binding=self.bound))
                    processing = self.begin_args(who=event('mm-approval', 'Approve MM processing'))['envelope']
                    read = dict(binding=source.binding, material=parent, action='read', tool='transcribe_audio', arguments=args)
                    read_envelope = dict(payload=read, credential=signer.issue(event(), 'material_read', read))
                    parent, child = ctx.Pipe(False)
                    worker = ctx.Process(target=_factory_process, args=(str(config), identity, invocation, processing, read_envelope, child))
                    worker.start(); child.close()
                    self.assertTrue(parent.poll(10), 'MM factory timeout')
                    mm_pid, result, error = parent.recv(); worker.join(10)
                    self.assertEqual(len({core_pid, broker_pid, mm_pid, os.getpid()}), 4)
                    self.assertEqual(worker.exitcode, 0)
                    self.assertIsNotNone(result, error)
                    self.assertGreater(result['frames'], 0)
                    self.assertEqual(result['child']['mime'], 'audio/wav')
                    self.assertEqual(result['digest'], result['child']['sha256'])
                    with sqlite3.connect(root/'db') as db:
                        row = db.execute('SELECT relation FROM derived_materials WHERE task=? AND attempt=?',
                            (identity['task_ref'], identity['attempt_id'])).fetchone()
                    self.assertIsNotNone(row)
                    self.assertEqual(json.loads(row[0]), result['relation'])
            finally:
                for process, parent in reversed(processes):
                    if process.is_alive(): parent.send('stop')
                    process.join(10)
                    if process.is_alive(): process.terminate(); process.join()
                    parent.close()


class ActualMediaLeafTests(unittest.TestCase):
    def test_registered_mp4_extracts_readable_wav(self):
        import hashlib
        import subprocess
        import wave
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.production import MaterialRegistry
        from adapters.multimodal.media import MediaTools
        with tempfile.TemporaryDirectory(prefix='ep-media-', dir='/tmp') as directory:
            root = Path(directory).resolve()
            raw_path = root/'input.mp4'
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi',
                '-i', 'sine=frequency=440:duration=0.25', '-c:a', 'aac', str(raw_path)],
                check=True, timeout=30)
            raw = raw_path.read_bytes()
            ref = MaterialRef.from_dict(dict(material(), sha256=hashlib.sha256(raw).hexdigest(),
                mime='video/mp4', original_name='input.mp4'))
            registry = MaterialRegistry(root, 'owner')
            registry.register(ref, raw, category='video')
            tools = MediaTools(registry)
            track = tools.probe(ref)['audio_tracks'][0]['track_id']
            child = tools.extract_audio(ref, track)
            result = registry.content(child)
            self.assertEqual(child.mime, 'audio/wav')
            self.assertEqual(hashlib.sha256(result).hexdigest(), child.sha256)
            with wave.open(str(registry.resolve(child)), 'rb') as stream:
                self.assertGreater(stream.getnframes(), 0)
                self.assertEqual((stream.getnchannels(), stream.getsampwidth()), (1, 2))


class ExtractionPreparationTests(ProcessingInputs, unittest.TestCase):
    def setUp(self):
        self.inputs()
        self.tmp = tempfile.TemporaryDirectory(prefix='ep-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        verifier = lambda: TurnVerifier(KEY, owner='owner', chat='chat', clock=lambda: self.now[0])
        self.core = CoreServer(self.root/'db', self.root/'blobs', self.root/'w',
            host_socket_path=self.root/'h', material_turn_verifier=verifier())
        self.core.start(); self.addCleanup(self.core.stop)
        self.broker = SchoolBroker(self.core.store, verifier(), provider_env={}, spool_dir=self.root,
                                   material_host_socket=self.root/'h', native_signer=self.signer)
        self.server = BrokerServer(self.root/'b', self.broker, school_uid=os.geteuid())
        self.server.start(); self.addCleanup(lambda: self.server and self.server.stop())
        self.source = MaterialSourceClient(self.root/'b', self.signer, event(), [material()])
        self.addCleanup(self.source.close)
        self.bound = self.binding(self.source.binding)
        self.host = CoreClient(self.root/'h')
        self.grant = self.host.material_authority('processing_begin', self.begin_args())
        self.client = BrokerClient(self.root/'b')

    def prepare(self, binding=None, ticket=None):
        return self.source.prepare_extraction(material(), ticket or self.grant['ticket'], binding or self.bound)

    def check(self, handle, preparation=None, client=None):
        if preparation is None:
            preparation = dict(source_binding=self.source.binding, material=material(),
                processing_ticket=self.grant['ticket'], processing_binding=self.bound)
        return (client or self.client).call_sync('native_extraction_check',
            {'handle':handle, 'preparation':preparation}, {})['data']['allowed']

    def prepared_port(self):
        from adapters.multimodal.production import PreparedExtractionInvocation, ProcessingHostContext
        handle = self.prepare()
        identity = ProcessingHostContext('owner', 'chat', 'secretary-school',
            'synthetic-native-host', self.source.binding['task'], self.bound['attempt_id'])
        invocation = dict(handle=handle, preparation=dict(source_binding=self.source.binding,
            material=material(), processing_ticket=self.grant['ticket'], processing_binding=self.bound))
        return PreparedExtractionInvocation(str(self.root/'b'), invocation, identity)

    def active_token(self):
        handle = self.prepare()
        payload = dict(original_query=dict(binding=self.source.binding),
            processing_query=dict(ticket=self.grant['ticket'], binding=self.bound),
            relation=dict(parent=material(), task=self.source.binding['task'],
                attempt=self.bound['attempt_id'], processing_binding=self.bound))
        token = self.client.call_sync('native_extraction_attest',
            dict(handle=handle, payload=payload), {})['data']['token']
        return handle, token, payload

    def test_mcp_admission_uses_current_preparation_and_signed_proofs(self):
        from adapters.multimodal.service import arguments_sha256
        args = dict(material_ref=material(), options={})
        self.bound['arguments_sha256'] = arguments_sha256(args)
        self.grant = self.host.material_authority('processing_begin', self.begin_args())
        handle = self.prepare()
        preparation = dict(source_binding=self.source.binding, material=material(),
            processing_ticket=self.grant['ticket'], processing_binding=self.bound)
        read = dict(binding=self.source.binding, material=material(), action='read',
                    tool='transcribe_audio', arguments=args)
        read_envelope = self.signed(read, 'material_read', event())
        processing = self.begin_args(who=event('mcp-approval', 'Approve MM processing'))['envelope']
        request = dict(handle=handle, preparation=preparation, arguments=args,
                       read_envelope=read_envelope, processing_envelope=processing)
        result = self.client.call_sync('native_extraction_admit', request, {})
        self.assertEqual(result, {'status':'ok', 'data':{'allowed':True}})
        from unittest.mock import patch
        from adapters.multimodal.production import load_native_mcp_context
        data, control = self.root/'media', self.root/'control'
        data.mkdir(mode=0o700); control.mkdir(mode=0o700)
        config = self.root/'host.json'
        config.write_text(json.dumps(dict(owner='owner',chat='chat',blob_root=str(data.resolve()),
            mm_control_root=str(control.resolve()),profile_ref='secretary-school',host_ref='synthetic-native-host',
            processing_authority_broker=str(self.root/'b'),material_authority_required=True,
            material_authority_broker=str(self.root/'b'),free_quota_only_confirmed=False)))
        config.chmod(0o640)
        proof = {k:v for k,v in request.items() if k != 'arguments'}
        with patch.dict(os.environ, {'ASSISTHUB_MULTIMODAL_HOST':str(config.resolve())}):
            context = load_native_mcp_context(proof, args)
            self.assertEqual(context['task_ref'], self.source.binding['task'])
            self.assertEqual(context['attempt_id'], self.bound['attempt_id'])
            self.assertIsNotNone(context['extraction_capabilities'])
        # Real stdio MCP process; provider deliberately unconfigured. This
        # checks admission and the next consumer gap, not extraction success.
        import subprocess, sys
        from adapters.capability_contracts import MaterialRef
        context['job_store'].guard.initialize_live()
        context['material_registry'].register(MaterialRef.from_dict(material()), b'synthetic', category='image')
        repo = Path(__file__).resolve().parents[3]
        request_mcp = dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(
            name='transcribe_audio',arguments=dict(args, _native_extraction=proof)))
        env = dict(PATH=os.defpath, PYTHONPATH=str(repo/'core')+':'+str(repo),
                   PYTHONDONTWRITEBYTECODE='1', ASSISTHUB_MULTIMODAL_HOST=str(config.resolve()))
        run = subprocess.run([sys.executable,'-B','-m','adapters.multimodal.mcp_server'],
            input=json.dumps(request_mcp)+'\n',text=True,capture_output=True,env=env,timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        result_mcp = json.loads(json.loads(run.stdout)['result']['content'][0]['text'])
        self.assertIn('bailian_host_binding_unconfigured', result_mcp['coverage_gaps'])
        changed = deepcopy(request); changed['arguments']['options'] = {'language':'fr'}
        with self.assertRaises(ValueError):
            self.client.call_sync('native_extraction_admit', changed, {})
        for field in ('read_envelope','processing_envelope'):
            changed = deepcopy(request)
            changed[field]['credential']['mac'] = '0'*64
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.client.call_sync('native_extraction_admit', changed, {})
        self.now[0] += 301
        with self.assertRaises(ValueError):
            self.client.call_sync('native_extraction_admit', request, {})
        self.source.close()
        with self.assertRaises(ValueError):
            self.client.call_sync('native_extraction_admit', request, {})

    def test_resume_admission_requires_current_independent_processing(self):
        from adapters.multimodal.service import arguments_sha256
        args=dict(material_ref=material(),options={'job_ref':self.bound['attempt_id']})
        self.bound['arguments_sha256']=arguments_sha256(args)
        grant=self.host.material_authority('processing_begin',self.begin_args(actions=['resume','release']))
        handle=self.source.prepare_extraction(material(),grant['ticket'],self.bound,action='resume')
        preparation=dict(source_binding=self.source.binding,material=material(),processing_ticket=grant['ticket'],
                         processing_binding=self.bound,action='resume')
        read=dict(binding=self.source.binding,material=material(),action='read',tool='transcribe_audio',arguments=args)
        processing=self.begin_args(actions=['resume','release'],who=event('resume-next','Approve exact resume'))['envelope']
        request=dict(handle=handle,preparation=preparation,arguments=args,
            read_envelope=self.signed(read,'material_read',event()),processing_envelope=processing)
        self.assertEqual(self.client.call_sync('native_extraction_admit',request,{}),
                         {'status':'ok','data':{'allowed':True}})
        wrong=deepcopy(request);wrong['arguments']['options']['job_ref']='native-asr:'+'0'*32
        with self.assertRaises(ValueError):self.client.call_sync('native_extraction_admit',wrong,{})
        self.host.material_authority('processing_revoke',self.signed(
            dict(ticket=grant['ticket'],binding=self.bound),'processing_revoke',event('stop-resume','/stop')))
        with self.assertRaises(ValueError):self.client.call_sync('native_extraction_admit',request,{})
        self.source.close()
        with self.assertRaises(ValueError):
            self.client.call_sync('native_extraction_admit', request, {})

    def test_active_token_refuses_revoked_processing_before_signing(self):
        handle, token, payload = self.active_token()
        self.host.material_authority('processing_revoke', self.signed(
            dict(ticket=self.grant['ticket'],binding=self.bound), 'processing_revoke', event('stop','/stop')))
        response = self.client.call_sync('material_derived_register', dict(capability=token, **payload), {})
        self.assertEqual(response['status'], 'needs_authorization')
        self.assertTrue(self.client.call_sync('native_extraction_release', dict(handle=handle,token=token), {})['data']['allowed'])

    def test_active_token_refuses_revoked_source_before_signing(self):
        _, token, payload = self.active_token()
        self.source.revoke(event('stop-source','/stop'))
        response = self.client.call_sync('material_derived_register', dict(capability=token, **payload), {})
        self.assertEqual(response['status'], 'needs_authorization')

    def test_active_token_fails_on_source_expiry(self):
        handle, token, payload = self.active_token()
        self.now[0] += 301
        self.assertFalse(self.client.call_sync('native_extraction_matches', dict(token=token,payload=payload), {})['data']['allowed'])

    def test_active_token_fails_on_source_eof(self):
        _, token, payload = self.active_token()
        self.source.close()
        self.assertFalse(self.client.call_sync('native_extraction_matches', dict(token=token,payload=payload), {})['data']['allowed'])

    def test_released_handle_does_not_create_second_active_attempt(self):
        handle, token, payload = self.active_token()
        self.assertTrue(self.client.call_sync('native_extraction_release', dict(handle=handle,token=token), {})['data']['allowed'])
        with self.assertRaises(ValueError):
            self.client.call_sync('native_extraction_attest', dict(handle=handle,payload=payload), {})

    def test_factory_port_rechecks_revoke_and_expiry(self):
        port = self.prepared_port()
        port.check()
        self.now[0] += 301
        with self.assertRaises(PermissionError): port.check()

    def test_factory_port_rechecks_source_eof(self):
        port = self.prepared_port()
        self.source.close()
        with self.assertRaises(PermissionError): port.check()

    def test_factory_port_rechecks_processing_revoke(self):
        port = self.prepared_port()
        payload = dict(ticket=self.grant['ticket'], binding=self.bound)
        self.host.material_authority('processing_revoke', self.signed(payload, 'processing_revoke', event('stop', '/stop')))
        with self.assertRaises(PermissionError): port.check()

    def test_prepare_idempotent_and_source_eof(self):
        handle = self.prepare()
        self.assertIsInstance(handle, str)
        self.assertEqual(handle, self.prepare())
        self.assertTrue(self.check(handle))
        self.assertFalse(self.check('forged'))
        altered = dict(source_binding=self.source.binding, material=material(),
            processing_ticket=self.grant['ticket'], processing_binding=dict(self.bound, attempt_id='other'))
        self.assertFalse(self.check(handle, altered))
        self.source.close()
        self.assertFalse(self.check(handle))

    def test_processing_revoke_invalidates_handle(self):
        handle = self.prepare()
        payload = dict(ticket=self.grant['ticket'], binding=self.bound)
        self.host.material_authority('processing_revoke', self.signed(payload, 'processing_revoke', event('stop', '/stop')))
        self.assertFalse(self.check(handle))

    def test_source_revoke_invalidates_handle(self):
        handle = self.prepare()
        self.source.revoke(event('stop', '/stop'))
        self.assertFalse(self.check(handle))

    def test_expiry_invalidates_handle(self):
        # Source expires while the independently issued processing ticket is
        # still live, so this is a source fence rather than a processing test.
        self.now[0] += 100
        self.grant = self.host.material_authority('processing_begin', self.begin_args(who=event('later', 'Approve later')))
        handle = self.prepare()
        self.now[0] += 201
        self.assertEqual(self.host.material_authority('processing_check',
            dict(ticket=self.grant['ticket'], binding=self.bound, action='dispatch')), {'allowed': True})
        self.assertFalse(self.check(handle))
        with self.assertRaises((ValueError, PermissionError, OSError)):
            self.prepare()

    def test_spoofed_binding_fails_prepare(self):
        binding = deepcopy(self.bound)
        binding['principal']['task'] = 'forged-task'
        with self.assertRaises((ValueError, PermissionError, OSError)):
            self.prepare(binding=binding)

    def test_same_attempt_conflicting_processing_ticket_refused(self):
        self.prepare()
        another = self.host.material_authority('processing_begin', self.begin_args(who=event('approval-2', 'Approve processing')))
        with self.assertRaises((ValueError, PermissionError, OSError)):
            self.prepare(ticket=another['ticket'])

    def test_read_ticket_is_not_processing_authority(self):
        payload = dict(binding=self.source.binding, material=material(), action='read',
                       tool='inspect_media', arguments={'material_ref':material()})
        read = self.host.material_authority('begin', self.signed(payload, 'material_read', event()))
        with self.assertRaises((ValueError, PermissionError, OSError)):
            self.prepare(ticket=read['ticket'])

    def test_original_event_cannot_be_spoofed(self):
        self.source.event = event('other-event', 'different source')
        with self.assertRaises((ValueError, PermissionError, OSError)):
            self.prepare()

    def test_new_broker_cannot_restore_old_handle(self):
        handle = self.prepare()
        self.source.close()
        self.server.stop(); self.server = None
        self.server = BrokerServer(self.root/'b', self.broker, school_uid=os.geteuid())
        self.server.start()
        client = BrokerClient(self.root/'b')
        self.assertFalse(self.check(handle, client=client))


if __name__ == '__main__': unittest.main()
