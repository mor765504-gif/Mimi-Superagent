"""Real private Core wire; removing current state/epoch/ref checks must fail."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from assisthub_core import core_protocol as p
from assisthub_core.server import CoreServer
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier

BUILD = Path('/private/tmp')
KEY = b'x' * 32


def event(message='request-1', text='Read this attached image locally'):
    return dict(sender='owner', chat='chat', profile='secretary-school', event_id=message, text=text)


def material(message='request-1'):
    return dict(source_ref={'surface':'school-lark','event_id':message}, revision=message,
                sha256=hashlib.sha256(b'synthetic').hexdigest(), mime='image/png',
                original_name=None, blob_ref='blob:school-media/'+('a'*64),
                fetched_at='2026-10-09T00:00:00Z', locators=[], kind='original')


class AuthorityWireTests(unittest.TestCase):
    def setUp(self):
        BUILD.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix='c-', dir=BUILD)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.signer = TurnSigner(KEY, owner='owner', chat='chat')

    def start(self):
        self.assertIn('material_authority', p.OPS, 'missing actual private host authority endpoint')
        server = CoreServer(self.root/'core.db', self.root/'blobs', self.root/'w.sock',
            host_socket_path=self.root/'h.sock',
            material_turn_verifier=TurnVerifier(KEY, owner='owner', chat='chat'))
        server.start()
        return server

    def issue(self, source, ref=None):
        challenge = source.material_authority('challenge', {})
        payload = dict(challenge=challenge, materials=[ref or material()], actions=['read'])
        signed = self.signer.issue(event(), 'material_issue', payload)
        binding = source.material_authority('issue', dict(payload=payload, credential=signed))
        return binding, payload, signed

    def begin(self, binding, ref=None, who=None, **changes):
        ref = ref or material()
        payload = dict(binding=binding, material=ref, action='read', tool='inspect_media',
                       arguments={'material_ref':ref})
        payload.update(changes)
        credential = self.signer.issue(who or event(), 'material_read', payload)
        return dict(payload=payload, credential=credential)

    def test_actual_private_source_repeated_reads_revoke_and_public_socket_deny(self):
        server = self.start()
        self.addCleanup(server.stop)
        with p.CoreSession(self.root/'h.sock') as source:
            binding, _, _ = self.issue(source)
            host = p.CoreClient(self.root/'h.sock')
            for _ in range(2):
                ticket = host.material_authority('begin', self.begin(binding))
                check = dict(ticket=ticket['ticket'], binding=binding, material=material(), action='read')
                self.assertTrue(host.material_authority('check', check)['allowed'])
                self.assertTrue(host.material_authority('release', check)['allowed'])
                self.assertFalse(host.material_authority('check', check)['allowed'])
            with self.assertRaises(p.CoreError) as denied:
                p.CoreClient(self.root/'w.sock').material_authority('check', check)
            self.assertEqual(denied.exception.code, 'SERVICE_REJECTED')
            pending = host.material_authority('begin', self.begin(binding))
            stop = event('stop-1', '/stop')
            payload = {'binding':binding}
            source.material_authority('revoke', dict(payload=payload,
                credential=self.signer.issue(stop, 'material_revoke', payload)))
            check['ticket'] = pending['ticket']
            self.assertFalse(host.material_authority('release', check)['allowed'])

    def test_exact_task_actor_ref_action_and_core_restart_are_not_reissued(self):
        server = self.start()
        source = p.CoreSession(self.root/'h.sock').connect()
        binding, payload, signed = self.issue(source)
        host = p.CoreClient(self.root/'h.sock')
        wrong = dict(material(), revision='different')
        for packet in (self.begin(dict(binding, task='other')), self.begin(binding, wrong),
                       self.begin(binding, action='export'),
                       self.begin(dict(binding, generation=True)),
                       self.begin(dict(binding, selector=[]))):
            with self.assertRaises(p.CoreError): host.material_authority('begin', packet)
        packet = self.begin(binding)
        packet['credential']['claims']['event']['sender'] = 'other'
        with self.assertRaises(p.CoreError): host.material_authority('begin', packet)
        source.close(); server.stop()
        server = self.start(); self.addCleanup(server.stop)
        with p.CoreSession(self.root/'h.sock') as fresh:
            with self.assertRaises(p.CoreError):
                fresh.material_authority('issue', dict(payload=payload, credential=signed))
            with self.assertRaises(p.CoreError):
                p.CoreClient(self.root/'h.sock').material_authority('begin', self.begin(binding))
            new, _, _ = self.issue(fresh)
            self.assertNotEqual(new['epoch'], binding['epoch'])
            self.assertIn('ticket', p.CoreClient(self.root/'h.sock').material_authority('begin', self.begin(new)))
