"""UI26 native issuer over real Core UDS; all identities/events are synthetic.

No UI repository, external assets, service credentials, or network are needed.
The ownership database and signer represent explicitly configured host fixtures.
"""
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from adapters.multimodal.ui26_materials import AttachmentMaterials
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from assisthub_core.core_protocol import CoreClient, CoreError, CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, FencedAuthorityPort, Grant
from assisthub_core.server import CoreServer
from deploy.mimi_cli.ui26_host import NativeSessionOwnership
from deploy.mimi_cli.ui26_native_material import UI26NativeSource

TEST_KEY = b'x' * 32
TINY_PDF = b'%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n%%EOF\n'


class NativeSessionDB:
    """Temporary SQLite backing for the actual native-session ownership adapter."""
    def __init__(self):
        self.db = sqlite3.connect(':memory:', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute('CREATE TABLE sessions (id TEXT, source TEXT, user_id TEXT, profile_name TEXT)')
        self.db.execute('INSERT INTO sessions VALUES (?, ?, ?, ?)', ('chat', 'api_server', 'alice', 'work'))
    def _read_all(self, sql, args):
        return self.db.execute(sql, args).fetchall()
    def close(self):
        self.db.close()


class UI26NativeWireTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ui26-')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / 'stage').mkdir(mode=0o700)
        self.server = CoreServer(root/'db', root/'blobs', root/'s', host_socket_path=root/'h',
            service_scopes={}, material_turn_verifier=TurnVerifier(TEST_KEY, owner='alice', chat='chat', profile='work'))
        self.addCleanup(self.server.stop)
        self.bindings = self.server.install_native_enterprise_bindings()
        self.server.services.material_staging_dir = str(root/'stage')
        self.materials = AttachmentMaterials(self.server.services, registry_root=root/'registry', allowed_mimes=['application/pdf'])
        self.db = NativeSessionDB()
        self.addCleanup(self.db.close)
        self.ownership = NativeSessionOwnership({('alice','work'):self.db})
        self.identity = dict(authenticated=True, principal='alice', profile='work', allowed_sessions=['chat'])
        self.generation = 1
        self.history = {k:dict(id=k,role='user',session_id='chat',content=text) for k,text in (
            ('source','Open session'),('read','Approve reading'),('process','Approve processing'))}
        self.signer = TurnSigner(TEST_KEY, owner='alice', chat='chat', profile='work')
        self.host = root/'h'
        self.public = root/'s'

    def configure(self):
        authority = UI26NativeSource(self.server.services, self.materials,
            identity_for=lambda s: self.identity if s == 'native' else None,
            ownership=self.ownership, generation_for=lambda s,c: self.generation,
            message_for=lambda i,s,e: self.history.get(e))
        self.server.services.material_authority.register_ui26_native_source(authority)

    def selection(self, event):
        return dict(selector='native',session_id='chat',generation=1,event_id=event)

    def signed(self, event, purpose, payload):
        turn = dict(sender='alice',chat='chat',profile='work',event_id=event,
                    text=self.history[event]['content'])
        return dict(payload=payload,credential=self.signer.issue(turn,purpose,payload))

    def open_source(self):
        source = CoreSession(self.host).connect()
        self.addCleanup(source.close)
        challenge = source.material_authority('challenge',{})
        payload = dict(challenge=challenge,selection=self.selection('source'))
        native = source.material_authority('ui26_source_issue',self.signed('source','ui26_source_issue',payload))
        expires = datetime.now(timezone.utc) + timedelta(minutes=5)
        snapshot = AuthoritySnapshot('alice',True,(Grant('customer','alice','reader',
            'enterprise','context','read',expires,False),))
        authority = FencedAuthorityPort(snapshot,self.server.notification_fence)
        self.bindings.register(native,customer='customer',principal='alice',session='chat',
                               generation=1,role='reader',authority=authority)
        return source,native,authority,snapshot

    def upload(self):
        self.materials.call('upload',dict(session_id='chat',request_key='upload1',original_name='test.pdf',
            declared_mime='application/pdf',content_base64=base64.b64encode(TINY_PDF).decode()),self.identity)
        return json.loads(self.materials._row(('alice','work','chat'),'upload1')['material_ref'])

    def issue_read(self, source, native, ref):
        request = dict(binding=native,material=ref,selection=self.selection('read'))
        source.material_authority('ui26_original_issue',self.signed('read','material_issue',request))
        payload = dict(binding=native,material=ref,action='read',tool='parse_document',arguments={'material_ref':ref})
        return source.material_authority('begin',self.signed('read','material_read',payload))['ticket']

    def processing(self, source, native, ref, event='process'):
        binding = dict(contract='MM-PROCESS/1',principal=dict(owner='alice',chat='chat',profile='work',
            host='host',task=native['task']),material_ref=ref,operation='parse_document',
            arguments_sha256='0'*64,attempt_id='attempt',store_epoch='epoch')
        consent = dict(kind='explicit_processing_approval',event_id=event,action='parse_document')
        payload = dict(binding=binding,allowed_actions=['release'],consent=consent)
        return binding,source.material_authority('processing_begin',dict(
            envelope=self.signed(event,'processing_issue',payload),binding=binding))['ticket']

    @staticmethod
    def query(ticket,native,ref):
        return dict(ticket=ticket,binding=native,material=ref,action='read')

    def test_separate_approvals_and_current_history_at_release(self):
        self.configure(); self.server.start()
        source,native,_,_ = self.open_source(); ref = self.upload()
        ticket = self.issue_read(source,native,ref)
        pb,pt = self.processing(source,native,ref)
        self.assertTrue(source.material_authority('check',self.query(ticket,native,ref))['allowed'])
        self.assertTrue(source.material_authority('processing_check',dict(ticket=pt,binding=pb,action='release'))['allowed'])
        self.history['read']['role']='assistant'
        self.assertFalse(source.material_authority('check',self.query(ticket,native,ref))['allowed'])
        self.assertFalse(source.material_authority('release',self.query(ticket,native,ref))['allowed'])
        self.history['read']['role']='user'
        ticket=self.issue_read(source,native,ref)
        self.history['read']['content']='changed approval'
        self.assertFalse(source.material_authority('check',self.query(ticket,native,ref))['allowed'])
        self.assertFalse(source.material_authority('release',self.query(ticket,native,ref))['allowed'])
        self.history['read']['content']='Approve reading'
        ticket=self.issue_read(source,native,ref)
        self.assertTrue(source.material_authority('release',self.query(ticket,native,ref))['allowed'])
        self.history['process']['role']='assistant'
        self.assertFalse(source.material_authority('processing_check',dict(ticket=pt,binding=pb,action='release'))['allowed'])
        self.history['process']['role']='user'
        pb,pt=self.processing(source,native,ref)
        self.history['process']['role']='assistant'
        self.assertFalse(source.material_authority('processing_release',dict(ticket=pt,binding=pb,action='release'))['allowed'])
        self.history['process']['role']='user'
        pb,pt=self.processing(source,native,ref)
        self.assertTrue(source.material_authority('processing_release',dict(ticket=pt,binding=pb,action='release'))['allowed'])

    def test_signed_phantom_processing_event_denied(self):
        self.configure(); self.server.start()
        source,native,_,_=self.open_source(); ref=self.upload(); self.issue_read(source,native,ref)
        binding=dict(contract='MM-PROCESS/1',principal=dict(owner='alice',chat='chat',profile='work',
            host='host',task=native['task']),material_ref=ref,operation='parse_document',
            arguments_sha256='0'*64,attempt_id='attempt',store_epoch='epoch')
        payload=dict(binding=binding,allowed_actions=['release'],consent=dict(
            kind='explicit_processing_approval',event_id='phantom',action='parse_document'))
        event=dict(sender='alice',chat='chat',profile='work',event_id='phantom',text='Approve')
        packet=dict(payload=payload,credential=self.signer.issue(event,'processing_issue',payload))
        with self.assertRaises(CoreError) as denied:
            source.material_authority('processing_begin',dict(envelope=packet,binding=binding))
        self.assertEqual(denied.exception.code,'SERVICE_REJECTED')
        self.assertEqual(len(self.server.services.material_authority.processing.tickets),0)

    def test_cancel_and_revoked_context_deny(self):
        self.configure(); self.server.start()
        source,native,authority,snapshot=self.open_source(); ref=self.upload(); ticket=self.issue_read(source,native,ref)
        authority.replace(AuthoritySnapshot('alice',False,snapshot.grants))
        self.assertFalse(source.material_authority('check',self.query(ticket,native,ref))['allowed'])
        authority.replace(snapshot)
        self.materials.call('cancel',dict(session_id='chat',request_key='upload1'),self.identity)
        self.assertFalse(source.material_authority('check',self.query(ticket,native,ref))['allowed'])

    def test_wrong_scope_and_public_socket_deny(self):
        self.configure(); self.server.start()
        source=CoreSession(self.host).connect(); self.addCleanup(source.close)
        challenge=source.material_authority('challenge',{})
        for bad in (dict(self.selection('source'),selector='other'),dict(self.selection('source'),generation=2),
                    dict(self.selection('source'),session_id='other')):
            with self.subTest(selection=bad),self.assertRaises(CoreError):
                payload=dict(challenge=challenge,selection=bad)
                source.material_authority('ui26_source_issue',self.signed('source','ui26_source_issue',payload))
        self.assertEqual(len(self.server.services.material_authority.grants),0)
        for owner,profile in (('mallory','work'),('alice','other')):
            event=dict(sender=owner,chat='chat',profile=profile,event_id='source',text='Open session')
            signer=TurnSigner(TEST_KEY,owner=owner,chat='chat',profile=profile)
            payload=dict(challenge=challenge,selection=self.selection('source'))
            with self.subTest(owner=owner,profile=profile),self.assertRaises(CoreError):
                source.material_authority('ui26_source_issue',dict(payload=payload,
                    credential=signer.issue(event,'ui26_source_issue',payload)))
        self.assertEqual(len(self.server.services.material_authority.grants),0)
        payload=dict(challenge=challenge,selection=self.selection('source'))
        with self.assertRaises(CoreError) as denied:
            CoreClient(self.public).material_authority('ui26_source_issue',self.signed('source','ui26_source_issue',payload))
        self.assertEqual(denied.exception.code,'SERVICE_REJECTED')
        self.assertEqual(len(self.server.services.material_authority.grants),0)

    def test_default_unconfigured_deny(self):
        self.server.start()
        with CoreSession(self.host) as source:
            challenge=source.material_authority('challenge',{})
            payload=dict(challenge=challenge,selection=self.selection('source'))
            with self.assertRaises(CoreError) as denied:
                source.material_authority('ui26_source_issue',self.signed('source','ui26_source_issue',payload))
            self.assertEqual(denied.exception.code,'SERVICE_UNAVAILABLE')
            self.assertEqual(len(self.server.services.material_authority.grants),0)

    def test_source_eof_denies_tickets(self):
        self.configure(); self.server.start()
        source,native,_,_=self.open_source(); ref=self.upload(); ticket=self.issue_read(source,native,ref)
        pb,pt=self.processing(source,native,ref)
        source.close()
        host=CoreClient(self.host)
        self.assertFalse(host.material_authority('check',self.query(ticket,native,ref))['allowed'])
        self.assertFalse(host.material_authority('processing_check',dict(ticket=pt,binding=pb,action='release'))['allowed'])

if __name__ == '__main__': unittest.main()
