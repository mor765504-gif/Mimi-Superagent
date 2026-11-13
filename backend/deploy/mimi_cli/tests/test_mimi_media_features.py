import json
import unittest

from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from deploy.mimi_cli.mimi_enterprise_source import MimiTurnVerifier
from deploy.mimi_cli.mimi_media_features import MimiMediaVerifier
from deploy.mimi_cli.ui26_asr_authority import NativeASRScopeVerifier


class MediaVerifierTests(unittest.TestCase):
    def setUp(self):
        self.clock = lambda: 1800000000
        self.enterprise = MimiTurnVerifier(b'e' * 32, owner='person', profile='profile')
        self.enterprise.clock = self.clock
        self.owner = json.dumps(['person', 'profile'], separators=(',', ':'))
        self.asr = TurnVerifier(b'a' * 32, owner=self.owner, chat='session',
                                profile='profile', clock=self.clock)
        self.signer = TurnSigner(b'a' * 32, owner=self.owner, chat='session',
                                 profile='profile', clock=self.clock)
        self.current = True
        self.router = MimiMediaVerifier(self.enterprise, clock=self.clock,
            identity_for=lambda selector: dict(authenticated=True, principal='person',
                profile='profile', allowed_sessions=['session'] if self.current else []),
            verifier_for=lambda owner, chat, profile: self.asr if self.current else None,
            is_asr_material=lambda binding: binding['kind'] == 'asr')

    def test_asr_scope_and_nonce_and_revocation(self):
        self.assertIsInstance(self.router, NativeASRScopeVerifier)
        payload = {'selection': {'selector': 'selected', 'session_id': 'session'}}
        event = dict(sender=self.owner, chat='session', profile='profile', event_id='a', text='audio')
        signed = self.signer.issue(event, 'ui26_asr_source_issue', payload)
        self.assertEqual(self.router.verify(signed, 'ui26_asr_source_issue', payload), event)
        with self.assertRaises(ValueError):
            self.router.verify(signed, 'ui26_asr_source_issue', payload)
        signed = self.signer.issue(event, 'ui26_asr_source_issue', payload)
        self.current = False
        with self.assertRaises(ValueError):
            self.router.verify(signed, 'ui26_asr_source_issue', payload)

    def test_processing_and_material_routes_keep_purpose_binding(self):
        event = dict(sender=self.owner, chat='session', profile='profile', event_id='a', text='audio')
        binding = dict(principal=dict(owner=self.owner, chat='session', profile='profile'),
                       operation='transcribe_audio')
        for tool, payload in (
                ('processing_issue', {'binding': binding}),
                ('processing_revoke', {'binding': binding}),
                ('material_read', {'binding': dict(owner=self.owner, chat='session', profile='profile'),
                                   'tool': 'transcribe_audio'}),
                ('material_revoke', {'binding': dict(owner=self.owner, chat='session', profile='profile', kind='asr')})):
            signed = self.signer.issue(event, tool, payload)
            self.assertEqual(self.router.verify(signed, tool, payload), event)
            with self.assertRaises(ValueError):
                self.router.verify(signed, tool, payload)
        payload = {'binding': binding}
        signed = self.signer.issue(event, 'processing_issue', payload)
        changed = {'binding': dict(binding, operation='other')}
        with self.assertRaises(ValueError):
            self.router.verify(signed, 'processing_issue', changed)

    def test_enterprise_exact_instance_and_nonce_retained(self):
        self.assertIs(self.router.enterprise_verifier, self.enterprise)
        event = dict(sender='person', chat='session', profile='profile', event_id='f', text='finance')
        payload = {'item': 'selected'}
        signed = self.enterprise.signer('session').issue(event, 'ui26_source_issue', payload)
        self.assertEqual(self.router.verify(signed, 'ui26_source_issue', payload), event)
        with self.assertRaises(ValueError):
            self.enterprise.verify(signed, 'ui26_source_issue', payload)
        with self.assertRaises(ValueError):
            self.router.verify(signed, 'material_revoke', {})


if __name__ == '__main__':
    unittest.main()
