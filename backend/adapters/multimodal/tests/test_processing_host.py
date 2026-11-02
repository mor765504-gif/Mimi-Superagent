"""Production host injection and frozen D-MM1 wire, mocked transport only."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from adapters.multimodal import production as p
from adapters.multimodal.service import processing_binding, ProcessingAuthority


class ProcessingHostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='processing-host-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root, self.control = self.base/'data', self.base/'control'
        self.root.mkdir(mode=0o700); self.control.mkdir(mode=0o700)
        self.config = dict(owner='owner', chat='chat', blob_root=str(self.root),
            free_quota_only_confirmed=False, mm_control_root=str(self.control), profile_ref='profile', host_ref='host',
            processing_authority_broker='/synthetic/processing.sock')
        self.cfg = self.base/'host.json'
        self.cfg.write_text(json.dumps(self.config)); self.cfg.chmod(0o640)
        from .bailian_fakes import AudioFixture
        self.audio = AudioFixture(); self.addCleanup(self.audio.temp.cleanup)
        self.identity = dict(owner_ref='owner', chat_id='chat', profile_ref='profile',
            host_ref='host', task_ref='native-task', attempt_id='native-attempt')
        self.binding = processing_binding(self.identity, self.audio.material, 'transcribe_audio',
            dict(material_ref=self.audio.material.to_dict(), options={}), 'native-attempt', 'live-epoch')
        self.envelope = dict(payload=dict(binding=deepcopy(self.binding),
            allowed_actions=['dispatch', 'resume', 'release'],
            consent=dict(kind='explicit_processing_approval', event_id='native-event-1',
                         action='transcribe_audio')), credential={'synthetic-signature': 'NOT_A_REAL_SIGNATURE'})
        self.calls = []

    def identity_object(self, **overrides):
        cls = getattr(p, 'ProcessingHostContext', None)
        self.assertIsNotNone(cls, 'trusted invocation identity factory contract missing')
        return cls(**dict(self.identity, **overrides))

    def host(self, identity=None):
        with patch.dict('os.environ', {'ASSISTHUB_MULTIMODAL_HOST': str(self.cfg)}):
            return p.load_host_context(processing_context=identity)

    def test_configured_factory_without_current_source_fails_closed(self):
        self.config.update(material_authority_required=True,
                           material_authority_broker='/synthetic/school.sock')
        self.cfg.write_text(json.dumps(self.config))
        ctx = self.host(self.identity_object())
        # Identity and broker configuration alone do not establish a held source.
        self.assertIsNone(ctx.get('extraction_capabilities'))

    def broker(self):
        cls = getattr(p, 'ProcessingBrokerAuthority', None)
        self.assertIsNotNone(cls, 'frozen processing broker client missing')
        return cls('/synthetic/processing.sock')

    def reply(self, name, args, credential):
        self.calls.append((name, deepcopy(args), credential))
        if name == 'processing_begin':
            return dict(status='ok', data=dict(ticket='ticket', binding=args['binding'],
                allowed_actions=args['envelope']['payload']['allowed_actions']))
        return dict(status='ok', data={'allowed': True})

    def test_factory_requires_trusted_context_and_preserves_explicit_native_identity(self):
        ctx = self.host(self.identity_object())
        for key, value in self.identity.items(): self.assertEqual(ctx[key], value)
        self.assertIsInstance(ctx['processing_authority'], p.ProcessingBrokerAuthority)
        again = self.host(self.identity_object())
        self.assertEqual((ctx['task_ref'], ctx['attempt_id']), (again['task_ref'], again['attempt_id']))
        denied = self.host()
        self.assertIsNone(denied.get('processing_authority'))
        self.assertNotEqual(denied.get('task_ref'), self.identity['task_ref'])

    def test_missing_or_mismatched_trusted_context_and_host_fields_fail_closed(self):
        for key in self.identity:
            with self.subTest(key=key), self.assertRaises((ValueError, PermissionError)):
                self.host(self.identity_object(**{key: ''}))
        for key in ('owner_ref', 'chat_id', 'profile_ref', 'host_ref'):
            with self.subTest(key=key), self.assertRaises((ValueError, PermissionError)):
                self.host(self.identity_object(**{key: 'other'}))
        with self.assertRaises((TypeError, ValueError, PermissionError)):
            self.host(dict(self.identity))
        for key in ('profile_ref', 'host_ref', 'processing_authority_broker'):
            for value in (None, '', 'relative/socket' if key == 'processing_authority_broker' else None):
                self.cfg.write_text(json.dumps(dict(self.config, **{key: value})))
                with self.subTest(key=key, value=value), self.assertRaises((ValueError, PermissionError)):
                    self.host(self.identity_object())
        self.cfg.write_text(json.dumps(self.config))

    def test_frozen_broker_routes_shapes_and_empty_outer_credential(self):
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply):
            guard = ProcessingAuthority(self.broker(), self.envelope, self.binding)
            guard.check('dispatch'); guard.check('resume'); guard.release()
        self.assertEqual([name for name, _, _ in self.calls],
            ['processing_begin', 'processing_check', 'processing_check', 'processing_check', 'processing_release'])
        self.assertEqual(self.calls[0][1], dict(envelope=self.envelope, binding=self.binding))
        for _, args, credential in self.calls:
            self.assertEqual(credential, {})
            if 'ticket' in args:
                self.assertEqual(set(args), {'ticket', 'binding', 'action'})
                self.assertEqual(args['binding'], self.binding)
        self.assertEqual(self.calls[-1][1]['action'], 'release')

    def test_malformed_unsigned_read_and_wrong_consent_envelopes_never_issue(self):
        variants = [None, {}, {'binding': self.binding}, dict(self.envelope, credential={})]
        for mutate in (
            lambda e: e['payload'].update(binding=dict(self.binding, store_epoch='old')),
            lambda e: e['payload'].update(allowed_actions=['read']),
            lambda e: e['payload'].update(allowed_actions=['dispatch', 'dispatch']),
            lambda e: e['payload']['consent'].update(kind='read_approval'),
            lambda e: e['payload']['consent'].update(event_id=''),
            lambda e: e['payload']['consent'].update(action='inspect_visual')):
            value = deepcopy(self.envelope); mutate(value); variants.append(value)
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply):
            for envelope in variants:
                with self.subTest(envelope=envelope), self.assertRaises((ValueError, PermissionError)):
                    self.broker().begin(envelope, binding=self.binding)
        self.assertEqual(self.calls, [])

    def test_broker_denial_malformed_and_errors_fail_closed(self):
        for response, error in ((dict(status='needs_authorization', data=None), PermissionError),
                (dict(status='unavailable', data=None), p.MaterialAuthorityUnavailable),
                (dict(status='ok', data=None), p.MaterialAuthorityUnavailable),
                ({}, p.MaterialAuthorityUnavailable)):
            with patch('adapters.secretary_school.broker.BrokerClient.call_sync', return_value=response):
                with self.assertRaises(error): self.broker().begin(self.envelope, binding=self.binding)
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=OSError('ENV')):
            with self.assertRaises(p.MaterialAuthorityUnavailable):
                self.broker().begin(self.envelope, binding=self.binding)

    def test_trusted_factory_actual_mcp_asr_caller_and_cached_resume(self):
        from adapters.multimodal.mcp_server import call_tool
        from .test_processing_authority import Provider
        ctx = self.host(self.identity_object())
        store = ctx['job_store']; store.guard.initialize_live()
        ctx['material_registry'].register(self.audio.material, self.audio.content, category='audio')
        store.guard.authorize_attempt(self.identity['attempt_id'])
        provider = Provider(ctx['usage_sink'])
        ctx.update(client=provider, binding=provider.binding, asr_wait_seconds=0)
        args = dict(material_ref=self.audio.material.to_dict(), options={})
        binding = processing_binding(ctx, self.audio.material, 'transcribe_audio', args,
            self.identity['attempt_id'], store.guard.status()['store_epoch'])
        envelope = deepcopy(self.envelope); envelope['payload']['binding'] = binding
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply):
            result = call_tool('transcribe_audio', dict(args, _processing_turn=envelope), host_ctx=ctx)
            self.assertEqual(result['status'], 'ok', result)
            # A second production factory call must not randomize native identity.
            again = self.host(self.identity_object())
            second = Provider(again['usage_sink'])
            again.update(client=second, binding=second.binding, asr_wait_seconds=0)
            resume = dict(args, options={'job_ref': self.identity['attempt_id']})
            envelope['payload']['binding'] = processing_binding(again, self.audio.material,
                'transcribe_audio', resume, self.identity['attempt_id'], store.guard.status()['store_epoch'])
            cached = call_tool('transcribe_audio', dict(resume, _processing_turn=envelope), host_ctx=again)
        self.assertEqual(cached['status'], 'ok', cached)
        self.assertEqual((provider.calls, second.calls, second.polls), (1, 0, 0))
        self.assertEqual(len(again['usage_sink'].snapshot()['usage']), 1)
        begins = [args for name, args, _ in self.calls if name == 'processing_begin']
        self.assertEqual(len(begins), 2)
        for called in begins:
            self.assertEqual(called['binding']['principal']['task'], 'native-task')
            self.assertEqual(called['binding']['attempt_id'], 'native-attempt')
            self.assertEqual(called['binding']['operation'], 'transcribe_audio')

    def test_current_grant_may_narrow_but_never_widen_native_consent(self):
        envelope = deepcopy(self.envelope)
        envelope['payload']['allowed_actions'] = ['resume', 'release']
        for actions, denied in ((['release'], False), (['resume', 'release'], False),
                               (['dispatch', 'resume', 'release'], True), (None, True)):
            response = dict(status='ok', data=dict(ticket='t', binding=self.binding, allowed_actions=actions))
            with patch('adapters.secretary_school.broker.BrokerClient.call_sync', return_value=response):
                if denied:
                    with self.assertRaises(PermissionError): self.broker().begin(envelope, binding=self.binding)
                else:
                    self.assertEqual(self.broker().begin(envelope, binding=self.binding)['allowed_actions'], actions)

    def test_non_asr_operation_wrong_material_key_and_actions_never_route(self):
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply):
            for binding in (dict(self.binding, operation='inspect_visual'),
                            {('material' if key == 'material_ref' else key): value
                             for key, value in self.binding.items()}):
                with self.assertRaises(PermissionError): self.broker().begin(self.envelope, binding=binding)
            for action in ('read', 'upload', 'resume:*', ''):
                with self.assertRaises(PermissionError):
                    self.broker().check(ticket='t', binding=self.binding, action=action)
            with self.assertRaises(PermissionError):
                self.broker().release(ticket='t', binding=self.binding, action='resume')
        self.assertEqual(self.calls, [])

    def test_no_model_or_unsigned_envelope_identity_fallback(self):
        unsigned = deepcopy(self.envelope)
        unsigned['payload']['binding']['principal']['task'] = 'model-task'
        unsigned['payload']['binding']['attempt_id'] = 'model-attempt'
        ctx = self.host()
        self.assertIsNone(ctx.get('processing_authority'))
        self.assertNotEqual(ctx['task_ref'], 'model-task')
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply):
            with self.assertRaises(PermissionError): self.broker().begin(unsigned, binding=self.binding)
        self.assertEqual(self.calls, [])

    def test_egress_old_attempt_and_expired_or_revoked_ticket_refuse(self):
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply):
            with patch.object(p.time, 'monotonic', return_value=1000):
                broker = self.broker()
                guard = ProcessingAuthority(broker, self.envelope, self.binding)
            changed = dict(self.binding, attempt_id='changed-attempt')
            with self.assertRaises(PermissionError): broker.begin(self.envelope, binding=changed)
            before = len(self.calls)
            with patch.object(p.time, 'monotonic', return_value=1600):
                for use in (lambda: broker.begin(self.envelope, binding=self.binding),
                            lambda: guard.check('dispatch'), lambda: guard.check('resume'), guard.release):
                    with self.assertRaisesRegex(PermissionError, 'expired'): use()
            self.assertEqual(len(self.calls), before)
            # Fresh invocation still asks the independent issuer; revocation is
            # never replaced by the local deadline check.
            fresh = ProcessingAuthority(self.broker(), self.envelope, self.binding)
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync',
                   return_value=dict(status='needs_authorization', data=None)):
            for action in ('dispatch', 'resume', 'release'):
                with self.assertRaises(PermissionError): fresh.check(action)
            with self.assertRaises(PermissionError): fresh.release()

    def test_egress_forked_process_and_invalid_claims_fail_closed(self):
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply):
            broker = self.broker()
            guard = ProcessingAuthority(broker, self.envelope, self.binding)
            before = len(self.calls)
            with patch.object(p.os, 'getpid', return_value=-1):
                for use in (lambda: broker.begin(self.envelope, binding=self.binding),
                            lambda: broker.check(ticket='t', binding=self.binding, action='resume'),
                            lambda: broker.release(ticket='t', binding=self.binding),
                            lambda: guard.check('dispatch'), guard.release):
                    with self.assertRaisesRegex(PermissionError, 'process_changed'): use()
            self.assertEqual(len(self.calls), before)
            for bad in (dict(self.binding, operation='read'), dict(self.binding, extra='x'),
                        dict(self.binding, principal={'owner': 'owner'})):
                with self.assertRaises(PermissionError):
                    ProcessingAuthority(broker, self.envelope, bad)
            self.assertEqual(len(self.calls), before)

    def test_operation_specific_consent_and_frozen_actions(self):
        with patch('adapters.secretary_school.broker.BrokerClient.call_sync', side_effect=self.reply):
            for operation in ('transcribe_audio', 'inspect_visual', 'parse_document'):
                binding = dict(self.binding, operation=operation)
                envelope = deepcopy(self.envelope)
                envelope['payload'].update(binding=binding, allowed_actions=['dispatch', 'release'])
                envelope['payload']['consent']['action'] = operation
                guard = ProcessingAuthority(self.broker(), envelope, binding)
                guard.check('dispatch'); guard.release()
                for other in {'transcribe_audio', 'inspect_visual', 'parse_document', 'read'} - {operation}:
                    envelope['payload']['consent']['action'] = other
                    before = len(self.calls)
                    with self.assertRaises(PermissionError): self.broker().begin(envelope, binding=binding)
                    self.assertEqual(len(self.calls), before)

    def test_host_config_deadline_and_invalid_ttl_fail_closed(self):
        for ttl in (None, True, 0, -1, float('inf'), float('nan'), '600', 3601):
            self.cfg.write_text(json.dumps(dict(self.config, processing_grant_ttl_s=ttl)))
            with self.subTest(ttl=ttl), self.assertRaises(ValueError): self.host(self.identity_object())
        self.cfg.write_text(json.dumps(dict(self.config, processing_grant_ttl_s=2)))
        with patch.object(p.time, 'monotonic', return_value=10): ctx = self.host(self.identity_object())
        self.assertEqual(ctx['processing_grant_ttl_s'], 2)
        with patch.object(p.time, 'monotonic', return_value=12), \
             patch('adapters.secretary_school.broker.BrokerClient.call_sync') as rpc:
            with self.assertRaisesRegex(PermissionError, 'expired'):
                ctx['processing_authority'].begin(self.envelope, binding=self.binding)
            rpc.assert_not_called()

    def test_invocation_adapter_lifetime_applies_to_injected_ports(self):
        from .test_processing_authority import Authority
        port = Authority()
        with patch.object(p.time, 'monotonic', return_value=10):
            guard = ProcessingAuthority(port, {'synthetic': True}, self.binding, grant_ttl_s=2)
        before = len(port.events)
        with patch.object(p.time, 'monotonic', return_value=12):
            for use in (lambda: guard.check('dispatch'), guard.release):
                with self.assertRaisesRegex(PermissionError, 'expired'): use()
        with patch.object(p.os, 'getpid', return_value=-1):
            with self.assertRaisesRegex(PermissionError, 'process_changed'): guard.check('resume')
        self.assertEqual(len(port.events), before)


if __name__ == '__main__':
    unittest.main()
