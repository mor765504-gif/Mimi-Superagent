"""Synthetic host-only tests against actual native Core authorities and writer."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
import sqlite3

from assisthub_core import core_protocol as p
from assisthub_core.material_derivations import MaterialDerivations
from adapters.multimodal.service import arguments_sha256
from assisthub_core.server import CoreServer
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from core.tests.test_material_authority import event, material, KEY
from core.tests.test_processing_authority import ProcessingInputs


class DerivedAuthorityTests(ProcessingInputs, unittest.TestCase):
    def setUp(self):
        self.inputs()
        self.tmp = tempfile.TemporaryDirectory(prefix='der-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.server = CoreServer(self.root/'db', self.root/'blobs', self.root/'w',
            host_socket_path=self.root/'h', material_turn_verifier=TurnVerifier(
                KEY, owner='owner', chat='chat', clock=lambda: self.now[0]))
        sql = Path('core/assisthub_core/derived_materials.pending.sql').read_text()
        with self.server.store._lock:
            actual = self.server.store.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='derived_materials'"
            ).fetchone()
            if actual is None:
                self.server.store.conn.executescript(sql)
            else:
                # The fixed producer baseline may already carry the fragment.
                # Compare the full table declaration before using that schema.
                with sqlite3.connect(':memory:') as fixture:
                    fixture.executescript(sql)
                    expected = fixture.execute(
                        "SELECT sql FROM sqlite_master WHERE type='table' AND name='derived_materials'"
                    ).fetchone()[0]
                self.assertEqual(' '.join(actual[0].split()), ' '.join(expected.split()))
        self.server.start()
        self.addCleanup(self.server.stop)
        self.source = p.CoreSession(self.root/'h').connect()
        self.addCleanup(self.source.close)
        self.host = p.CoreClient(self.root/'h')
        challenge = self.source.material_authority('challenge', {})
        self.native = self.source.material_authority('issue', self.signed(
            dict(challenge=challenge, materials=[material()], actions=['read']),
            'material_issue', event()))
        payload = dict(binding=self.native, material=material(), action='read',
                       tool='inspect_media', arguments={'material_ref': material()})
        read = self.host.material_authority('begin', self.signed(payload, 'material_read', event()))
        self.read = dict(ticket=read['ticket'], binding=self.native, material=material(), action='read')
        self.arguments = dict(material_ref=material(), options={'language': '中文'})
        self.bound = self.binding(self.native)
        self.bound['arguments_sha256'] = arguments_sha256(self.arguments)
        grant = self.host.material_authority('processing_begin', self.begin_args())
        self.processing = dict(ticket=grant['ticket'], binding=self.bound)
        child = dict(material(), sha256='b'*64, blob_ref='blob:child', mime='audio/wav')
        self.relation = dict(parent=material(), child=child, track=3, operation='extract_audio',
                             task=self.native['task'], attempt=self.bound['attempt_id'],
                             processing_binding=self.bound, arguments=self.arguments)
        self.derived = MaterialDerivations(self.server.services.material_authority, self.server.store)

    def check(self, relation=None, action='release', read=None, processing=None):
        self.derived.check(read or self.read, processing or self.processing,
                           relation or self.relation, action=action)

    def test_native_transcription_opens_current_original_read(self):
        # The actual MCP caller requests a read for transcribe_audio, not the
        # inspect_media ticket used by the older hand-assembled extraction test.
        payload = dict(binding=self.native, material=material(), action='read',
                       tool='transcribe_audio', arguments=self.arguments)
        read = self.host.material_authority('begin', self.signed(payload, 'material_read', event()))
        query = dict(ticket=read['ticket'], binding=self.native, material=material(), action='read')
        self.assertEqual(self.host.material_authority('check', query), {'allowed': True})

    def test_school_source_remains_usable_with_ui26_delegate_registered(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from assisthub_core.ui26_material_authority import ASRMaterialAuthority
        authority = self.server.services.material_authority
        ui26 = ASRMaterialAuthority(authority, self.server.store,
            SimpleNamespace(store=self.server.store), identity_for=lambda _: None,
            native_context=lambda *_: None)
        authority.register_ui26_asr(ui26)
        payload = dict(binding=self.native, material=material(), action='read',
                       tool='transcribe_audio', arguments=self.arguments)
        with patch.object(ui26, 'begin', wraps=ui26.begin) as begin:
            read = self.host.material_authority('begin', self.signed(payload, 'material_read', event()))
            begin.assert_not_called()
        query = dict(ticket=read['ticket'], binding=self.native, material=material(), action='read')
        self.assertEqual(self.host.material_authority('check', query), {'allowed': True})
        changed = dict(self.native, task='spoofed')
        payload['binding'] = changed
        with self.assertRaises(p.CoreError):
            self.host.material_authority('begin', self.signed(payload, 'material_read', event()))

    def test_exact_relation_and_current_real_authorities(self):
        with self.assertRaises(PermissionError): self.check()
        self.derived.record(self.read, self.processing, self.relation)
        self.derived.record(self.read, self.processing, self.relation)
        for action in ('dispatch', 'resume', 'release'): self.check(action=action)
        conflict = deepcopy(self.relation); conflict['child']['sha256'] = 'd'*64
        with self.assertRaises(PermissionError):
            self.derived.record(self.read, self.processing, conflict)
        self.check()
        stale = deepcopy(self.read); stale['binding']['epoch'] = 'stale'
        with self.assertRaises(PermissionError): self.check(read=stale)
        for key, value in [('track', 4), ('operation', 'frame'), ('task', 'other'), ('attempt', 'other')]:
            changed = deepcopy(self.relation); changed[key] = value
            with self.subTest(key=key), self.assertRaises(PermissionError): self.check(changed)
        for key, value in [('sha256', 'c'*64), ('blob_ref', 'other'), ('source_ref', {'fake': 1})]:
            changed = deepcopy(self.relation); changed['child'][key] = value
            with self.subTest(key=key), self.assertRaises(PermissionError): self.check(changed)
        changed = deepcopy(self.relation); changed['arguments']['options']['language'] = 'fr'
        with self.assertRaises(PermissionError): self.check(changed)
        changed = deepcopy(self.relation); changed['arguments']['options']['track_id'] = 4
        with self.assertRaises(PermissionError): self.check(changed)
        with self.assertRaises(PermissionError):
            self.check(processing=dict(self.processing, ticket=self.read['ticket']))
        revoked = self.signed({'binding':self.native}, 'material_revoke', event('stop','/stop'))
        self.source.material_authority('revoke', revoked)
        with self.assertRaises(PermissionError): self.check()

    def test_processing_revocation_and_expiry_deny_release(self):
        self.derived.record(self.read, self.processing, self.relation)
        payload = {'ticket': self.processing['ticket'], 'binding': self.bound}
        self.host.material_authority('processing_revoke', self.signed(
            payload, 'processing_revoke', event('stop-processing', '/stop')))
        with self.assertRaises(PermissionError): self.check()

    def test_read_ticket_cannot_issue_relation_without_processing(self):
        forged = dict(self.processing, ticket=self.read['ticket'])
        with self.assertRaises(PermissionError):
            self.derived.record(self.read, forged, self.relation)
        with self.server.store._lock:
            self.assertEqual(self.server.store.conn.execute(
                'SELECT count(*) FROM derived_materials').fetchone()[0], 0)

    def test_processing_expiration_denies_release(self):
        self.derived.record(self.read, self.processing, self.relation)
        self.now[0] += 301
        with self.assertRaises(PermissionError): self.check()

    def test_new_mm_epoch_requires_fresh_grant_for_persisted_relation(self):
        self.derived.record(self.read, self.processing, self.relation)
        self.host.material_authority('processing_revoke', self.signed(
            dict(ticket=self.processing['ticket'], binding=self.bound),
            'processing_revoke', event('stop-processing', '/stop')))
        current = deepcopy(self.bound)
        current['store_epoch'] = 'new-mm-epoch'
        resume_args = dict(self.arguments, options=dict(self.arguments['options'], job_ref=self.bound['attempt_id']))
        current['arguments_sha256'] = arguments_sha256(resume_args)
        grant = self.host.material_authority('processing_begin', self.begin_args(binding=current))
        fresh = dict(ticket=grant['ticket'], binding=current)
        self.check(action='resume', processing=fresh)
        self.check(action='release', processing=fresh)
        with self.assertRaises(PermissionError): self.check(action='dispatch', processing=fresh)
        with self.assertRaises(PermissionError): self.check(processing=self.processing)
        forged = dict(ticket=self.processing['ticket'], binding=current)
        with self.assertRaises(PermissionError): self.check(processing=forged)
        changed = deepcopy(current); changed['arguments_sha256'] = 'c'*64
        other = self.host.material_authority('processing_begin', self.begin_args(binding=changed))
        with self.assertRaises(PermissionError):
            self.check(processing=dict(ticket=other['ticket'], binding=changed))
        for options in ({'language': '中文', 'job_ref': 'another-attempt'},
                        {'job_ref': self.bound['attempt_id'], 'language': 'fr'}):
            changed = deepcopy(current)
            changed['arguments_sha256'] = arguments_sha256(dict(self.arguments, options=options))
            other = self.host.material_authority('processing_begin', self.begin_args(binding=changed))
            with self.subTest(options=options), self.assertRaises(PermissionError):
                self.check(action='resume', processing=dict(ticket=other['ticket'], binding=changed))

    def test_reopen_row_does_not_reanimate_old_epoch(self):
        self.derived.record(self.read, self.processing, self.relation)
        old_epoch = self.native['epoch']
        self.source.close(); self.server.stop()
        self.server = CoreServer(self.root/'db', self.root/'blobs', self.root/'w',
            host_socket_path=self.root/'h', material_turn_verifier=TurnVerifier(
                KEY, owner='owner', chat='chat', clock=lambda: self.now[0]))
        self.server.start()
        self.derived = MaterialDerivations(self.server.services.material_authority, self.server.store)
        with self.server.store._lock:
            self.assertIsNotNone(self.server.store.conn.execute('SELECT relation FROM derived_materials').fetchone())
        self.assertNotEqual(old_epoch, self.server.services.material_authority.epoch)
        with self.assertRaises(PermissionError): self.check()

    def test_normal_extraction_persists_before_real_child_read_and_reopens(self):
        import asyncio
        import hashlib
        import io
        import os
        import wave
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.media import ExtractionCapabilities
        from adapters.multimodal.production import (MaterialReadGuard, MaterialRegistry,
            MMJobStore, ProcessingBrokerAuthority)
        from adapters.multimodal.job_store import ProcessingJobStore
        from adapters.multimodal.service import processing_binding
        from adapters.multimodal.intake import _load_material
        from adapters.link_intake.host import read_mm_original
        from adapters.secretary_school.broker import BrokerClient, BrokerServer
        from adapters.secretary_school.runtime import SchoolBroker

        parent = MaterialRef.from_dict(material())
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
            wav.writeframes(b'\0\0' * 160)
        child_bytes = buffer.getvalue()
        child_ref = dict(self.relation['child'], sha256=hashlib.sha256(child_bytes).hexdigest())
        child = MaterialRef.from_dict(child_ref)
        root, control = (self.root/'mm').resolve(), (self.root/'control').resolve()
        root.mkdir(mode=0o700); control.mkdir(mode=0o700)
        raw = MMJobStore(root, control_root=control)
        epoch = raw.guard.initialize_live()['store_epoch']
        raw.guard.authorize_attempt(self.bound['attempt_id'])
        registry = MaterialRegistry(root, 'owner', recovery_guard=raw.guard)
        registry.register(parent, b'synthetic', category='video')
        registry.register(child, child_bytes, category='audio')
        class Extractor:
            calls = 0
            def extract_audio(extractor, ref, track):
                extractor.calls += 1
                if ref != parent or track != 3: raise PermissionError('wrong_input')
                return child
        extractor = Extractor()
        caps = ExtractionCapabilities(extractor, self.signer, event())
        self.server.services.material_authority.register_extraction_capability(caps)
        broker = SchoolBroker(self.server.store, self.server.services.material_authority.verifier,
            provider_env={}, spool_dir=str(self.root), material_host_socket=self.root/'h', extraction_capability=caps)
        server = BrokerServer(self.root/'school', broker, school_uid=os.getuid())
        server.start(); self.addCleanup(server.stop)
        read_payload = dict(binding=self.native, material=material(), action='read',
                            tool='inspect_media', arguments={'material_ref':material()})
        guard = MaterialReadGuard(str(self.root/'school'), self.signed(read_payload, 'material_read', event()),
            tool='inspect_media', arguments={'material_ref':material()}, owner='owner', chat='chat')
        ctx = dict(job_store=raw, owner_ref='owner', chat_id='chat', profile_ref=self.native['profile'],
            host_ref='synthetic-native-host', task_ref=self.native['task'], attempt_id=self.bound['attempt_id'],
            processing_authority=ProcessingBrokerAuthority(str(self.root/'school')), material_read_guard=guard,
            material_authority_required=True, material_registry=registry, blob_root=root, resolve_blob=registry.resolve)
        binding = processing_binding(ctx, parent, 'transcribe_audio', self.arguments, ctx['attempt_id'], epoch)
        envelope = self.begin_args(binding=binding)['envelope']
        store = ProcessingJobStore(ctx, parent, 'transcribe_audio', self.arguments, envelope)
        ctx['processing_job_store'] = store
        with store.invocation():
            self.assertIsNone(store.load(store.attempt_id))
            with caps.extract(parent, 3, guard, store) as (token, payload, actual):
                self.assertEqual(actual, child)
                job, meta = store.load(store.attempt_id)
                self.assertEqual(job.state, 'unknown')
                self.assertEqual(meta['derived_relation'], payload['relation'])
                self.assertEqual(meta['material_ref'], child_ref)
                self.assertEqual(meta['source_material_ref'], parent.to_dict())
                self.assertEqual(meta['derived_relation']['parent']['sha256'], parent.sha256)
                self.assertEqual(read_mm_original(child, lambda ref: child_bytes, host_ctx=ctx), child_bytes)
                self.assertEqual(_load_material(child, host_ctx=ctx)[0], child_bytes)
                self.assertEqual(store.release_final('synthetic'), 'synthetic')
                with self.assertRaises(PermissionError):
                    with caps.extract(parent, 3, guard, store): pass
                changed = deepcopy(meta); changed['derived_relation']['child']['sha256'] = 'c'*64
                with self.assertRaises(PermissionError): store.save(job, changed)
                altered = MaterialRef.from_dict(dict(child_ref, sha256='c'*64))
                with self.assertRaises(PermissionError): store.check_derived_read(altered, guard, action='resume')
                bad = deepcopy(payload); bad['relation']['child']['sha256'] = 'c'*64
                response = asyncio.run(broker.call('material_derived_register', dict(capability=token, **bad), {}))
                self.assertEqual(response['status'], 'needs_authorization')
        self.assertEqual(extractor.calls, 1)
        self.assertEqual(asyncio.run(broker.call('material_derived_register', dict(capability=token, **payload), {}))['status'], 'needs_authorization')
        # Reopen using a newly issued exact resume grant, not the previous ticket.
        reopened = MMJobStore(root, control_root=control)
        resume_args = dict(self.arguments, options=dict(self.arguments['options'], job_ref=ctx['attempt_id']))
        resume_ctx = dict(ctx, job_store=reopened)
        wrong_args = dict(self.arguments, options={'language':'fr', 'job_ref':ctx['attempt_id']})
        wrong_binding = processing_binding(resume_ctx, parent, 'transcribe_audio', wrong_args, ctx['attempt_id'], epoch)
        wrong_envelope = self.begin_args(binding=wrong_binding, who=event('wrong-approval', 'Approve changed options'))['envelope']
        wrong = ProcessingJobStore(resume_ctx, parent, 'transcribe_audio', wrong_args, wrong_envelope)
        with self.assertRaises(PermissionError):
            with wrong.invocation(): pass
        resume_binding = processing_binding(resume_ctx, parent, 'transcribe_audio', resume_args, ctx['attempt_id'], epoch)
        resume_envelope = self.begin_args(binding=resume_binding, who=event('resume-approval', 'Approve exact resume'))['envelope']
        resumed = ProcessingJobStore(resume_ctx, parent, 'transcribe_audio', resume_args, resume_envelope)
        resume_ctx['processing_job_store'] = resumed
        with resumed.invocation():
            self.assertEqual(resumed.load(resumed.attempt_id)[1]['derived_relation'], payload['relation'])
            self.assertEqual(read_mm_original(child, lambda ref: child_bytes, host_ctx=resume_ctx), child_bytes)
            self.assertEqual(resumed.release_final('again'), 'again')
            job, saved = resumed.load(resumed.attempt_id)
            tampered = deepcopy(saved); tampered['derived_relation']['child']['sha256'] = 'c'*64
            reopened.save(job, tampered)
            with self.assertRaises(PermissionError): resumed.load(resumed.attempt_id)
            with self.assertRaises(PermissionError): resumed.release_final('forbidden')
            reopened.save(job, saved)
            valid_query = guard.query
            stale_query = deepcopy(valid_query); stale_query['binding']['epoch'] = 'stale'
            guard.query = stale_query
            with self.assertRaises(PermissionError):
                read_mm_original(child, lambda ref: child_bytes, host_ctx=resume_ctx)
            guard.query = valid_query
            self.host.material_authority('processing_revoke', self.signed(
                dict(ticket=resumed._authority._ticket, binding=resume_binding),
                'processing_revoke', event('stop-processing-child', '/stop')))
            with self.assertRaises(PermissionError):
                read_mm_original(child, lambda ref: child_bytes, host_ctx=resume_ctx)
            with self.assertRaises(PermissionError): resumed.release_final('forbidden')
        third_envelope = self.begin_args(binding=resume_binding, who=event('third-approval', 'Approve exact resume again'))['envelope']
        third = ProcessingJobStore(resume_ctx, parent, 'transcribe_audio', resume_args, third_envelope)
        resume_ctx['processing_job_store'] = third
        with third.invocation():
            self.source.material_authority('revoke', self.signed(
                {'binding':self.native}, 'material_revoke', event('stop-original', '/stop')))
            with self.assertRaises(PermissionError):
                read_mm_original(child, lambda ref: child_bytes, host_ctx=resume_ctx)
            with self.assertRaises(PermissionError): third.release_final('forbidden')


class DerivedASRCallTests(ProcessingInputs, unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        import hashlib
        import core.tests.test_processing_authority as inputs
        original = material
        self.video_bytes = b'\x00\x00\x00\x18ftypmp42synthetic'
        def video():
            return dict(original(), sha256=hashlib.sha256(self.video_bytes).hexdigest(),
                        mime='video/mp4', original_name='synthetic.mp4')
        for target in (__name__ + '.material', inputs.__name__ + '.material'):
            p = patch(target, video); p.start(); self.addCleanup(p.stop)
        DerivedAuthorityTests.setUp(self)

    def test_real_extraction_to_bailian_and_restart_same_job(self):
        self.exercise_call()

    def test_claim_committed_before_crash_never_resubmits(self):
        self.exercise_call(crash_after_claim=True)

    def exercise_call(self, crash_after_claim=False):
        import hashlib, io, os, wave
        from unittest.mock import patch
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.asr import transcribe_audio
        from adapters.multimodal.media import ExtractionCapabilities
        from adapters.multimodal.job_store import ProcessingJobStore, ProcessingClient
        from adapters.multimodal.production import MaterialReadGuard, MaterialRegistry, MMJobStore, ProcessingBrokerAuthority, MonthlyBudget, BUDGET_REF
        from adapters.multimodal.providers.bailian import BailianBinding, BailianClient
        from adapters.multimodal.service import processing_binding
        from adapters.multimodal.tests.bailian_fakes import FakeHTTP, binding_values, secret_reader, accepted, reply, completed, transcript
        from adapters.secretary_school.broker import BrokerServer
        from adapters.secretary_school.runtime import SchoolBroker

        parent = MaterialRef.from_dict(material())
        buf = io.BytesIO()
        with wave.open(buf, 'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(8000); wav.writeframes(b'\0\0' * 80)
        child_bytes = buf.getvalue()
        child = MaterialRef.from_dict(dict(self.relation['child'], sha256=hashlib.sha256(child_bytes).hexdigest(), original_name='track.wav'))
        root, control = (self.root/'mm').resolve(), (self.root/'control').resolve()
        root.mkdir(mode=0o700); control.mkdir(mode=0o700)
        raw = MMJobStore(root, control_root=control)
        epoch = raw.guard.initialize_live()['store_epoch']
        raw.guard.authorize_attempt(self.bound['attempt_id'])
        registry = MaterialRegistry(root, 'owner', recovery_guard=raw.guard)
        registry.register(parent, self.video_bytes, category='video')
        class Extractor:
            calls = 0
            def probe(self, ref): return {'audio_tracks': [{'track_id': 3}]}
            def extract_audio(self, ref, track):
                assert ref == parent and track == 3
                self.calls += 1
                return registry.register(child, child_bytes, category='audio')
        tools = Extractor()
        caps = ExtractionCapabilities(tools, self.signer, event())
        self.server.services.material_authority.register_extraction_capability(caps)
        broker = SchoolBroker(self.server.store, self.server.services.material_authority.verifier,
            provider_env={}, spool_dir=str(self.root), material_host_socket=self.root/'h', extraction_capability=caps)
        server = BrokerServer(self.root/'school', broker, school_uid=os.getuid()); server.start(); self.addCleanup(server.stop)
        read_payload = dict(binding=self.native, material=material(), action='read', tool='inspect_media', arguments={'material_ref': material()})
        guard = MaterialReadGuard(str(self.root/'school'), self.signed(read_payload, 'material_read', event()),
            tool='inspect_media', arguments={'material_ref': material()}, owner='owner', chat='chat')
        binding = BailianBinding(**binding_values(data_policy=('video',), budget_ref=BUDGET_REF))
        http = FakeHTTP(accepted(), reply({'output': {'task_id':'synthetic-job', 'task_status':'UNKNOWN'}}), completed(), reply(transcript('synthetic result')))
        def check_before_send(request):
            if request.method == 'POST':
                job, meta = raw.load(self.bound['attempt_id'])
                self.assertTrue(raw.guard._head()['attempts'][job.attempt_id]['claimed'])
                self.assertEqual(meta['phase'], 'submitting')
                self.assertEqual(meta['derived_relation']['child'], child.to_dict())
        http.before_send = check_before_send
        client = BailianClient(binding, http.transport, secret_reader, MonthlyBudget(root, recovery_guard=raw.guard)); self.addCleanup(client.close)
        ctx = dict(job_store=raw, owner_ref='owner', chat_id='chat', profile_ref=self.native['profile'],
            host_ref='synthetic-native-host', task_ref=self.native['task'], attempt_id=self.bound['attempt_id'],
            processing_authority=ProcessingBrokerAuthority(str(self.root/'school')), material_read_guard=guard,
            material_authority_required=True, material_registry=registry, blob_root=root, resolve_blob=registry.resolve,
            data_category='video', binding=binding, artifact_sink=raw.artifact_sink, media_tools=tools, extraction_capabilities=caps,
            audio_profile=lambda ref: {'duration_s':120, 'track_ids':[0]},
            audio_source=lambda ref, track, asynchronous: 'https://audio.example.org/synthetic.wav',
            asr_sync_max_duration_s=60, asr_sync_max_bytes=100000, asr_wait_seconds=0)
        def make_store(context, args, who):
            b = processing_binding(context, parent, 'transcribe_audio', args, context['attempt_id'], epoch)
            return ProcessingJobStore(context, parent, 'transcribe_audio', args, self.begin_args(binding=b, who=who)['envelope'])
        store = make_store(ctx, self.arguments, event('asr-first', 'Approve exact ASR'))
        with store.invocation():
            runctx = dict(ctx, job_store=store, processing_job_store=store)
            if crash_after_claim:
                with patch.object(store, 'start_extracted', side_effect=OSError('synthetic crash')):
                    result = transcribe_audio(parent, self.arguments['options'], host_ctx=runctx, client=ProcessingClient(client, store))
                self.assertEqual(result.status, 'unknown')
                self.assertEqual(store.load(store.attempt_id)[1]['phase'], 'extracted')
                self.assertTrue(raw.guard._head()['attempts'][store.attempt_id]['claimed'])
            else:
                result = transcribe_audio(parent, self.arguments['options'], host_ctx=runctx, client=ProcessingClient(client, store))
            if crash_after_claim:
                self.assertEqual(len(http.requests), 0)
            else:
                self.assertEqual(result.status, 'running', result.gaps)
                self.assertEqual(store.load(store.attempt_id)[0].provider_job_id, 'synthetic-job')
                self.assertEqual(store.release_final(result).status, 'running')
        resume_args = dict(self.arguments, options=dict(self.arguments['options'], job_ref=ctx['attempt_id']))
        if crash_after_claim:
            reopened = MMJobStore(root, control_root=control)
            fresh = dict(ctx, job_store=reopened)
            resumed = make_store(fresh, resume_args, event('resume-crash', 'Approve exact ASR resume'))
            with resumed.invocation():
                runctx = dict(fresh, job_store=resumed, processing_job_store=resumed)
                result = transcribe_audio(parent, resume_args['options'], host_ctx=runctx, client=ProcessingClient(client, resumed))
                self.assertEqual(result.status, 'unknown', result.gaps)
                self.assertEqual(resumed.release_final(result).status, 'unknown')
            self.assertEqual(len(http.requests), 0)
            self.assertEqual(tools.calls, 1)
            return
        for expected in ('unknown', 'partial'):
            reopened = MMJobStore(root, control_root=control)
            fresh = dict(ctx, job_store=reopened)
            resumed = make_store(fresh, resume_args, event('resume-'+expected, 'Approve exact ASR resume'))
            with resumed.invocation():
                runctx = dict(fresh, job_store=resumed, processing_job_store=resumed)
                if expected == 'unknown':
                    from dataclasses import replace
                    changed = replace(binding, workspace_id='other-workspace')
                    changed_client = BailianClient(changed, http.transport, secret_reader, client.usage_sink)
                    denied = transcribe_audio(parent, resume_args['options'],
                        host_ctx=dict(runctx, binding=changed), client=ProcessingClient(changed_client, resumed))
                    self.assertEqual(denied.status, 'needs_authorization')
                    self.assertEqual(len(http.requests), 1)
                result = transcribe_audio(parent, resume_args['options'], host_ctx=runctx, client=ProcessingClient(client, resumed))
                self.assertEqual(result.status, expected, result.gaps)
                self.assertEqual(resumed.release_final(result).status, expected)
        self.assertEqual(result.data['transcript_clean'], 'synthetic result')
        self.assertEqual(tools.calls, 1)
        self.assertEqual([r.method for r in http.requests].count('POST'), 1)
        self.assertEqual([r.url.path for r in http.requests if r.method == 'GET'][:2], ['/api/v1/tasks/synthetic-job'] * 2)
        self.assertTrue(reopened.load(ctx['attempt_id'])[0].artifact_refs)
