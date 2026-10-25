"""Native message-reader contract and real ShareIntake service through U09 bridge.

All fetched pages, senders and model analysis are controlled existing fixtures.
No external source, model or chat is contacted.
"""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from adapters.multimodal.ui26_materials import HermesMessageReader,ShareIntakeMaterials,MaterialsError

class HermesReaderTests(unittest.TestCase):
    def test_native_messages_pagination_and_session_identity(self):
        calls=[]
        def request(method,path):
            calls.append((method,path))
            data=[{'id':str(i)} for i in range(500)] if len(calls)==1 else [dict(id='native-user-501',session_id='s',role='user')]
            return dict(session_id='s',data=data)
        result=HermesMessageReader(request)('s','native-user-501')
        self.assertEqual(result['id'],'native-user-501');self.assertIn('offset=500',calls[1][1])
        self.assertIn('/api/sessions/s/messages?',calls[0][1])
        with self.assertRaisesRegex(MaterialsError,'native_session_identity_changed'):
            HermesMessageReader(lambda *args:dict(session_id='rotated',data=[]))('s','m')

class ExistingLinksTests(unittest.TestCase):
    def setUp(self):
        from adapters.tests.test_share_intake_apply import (LocalCore, FakeLark, FakeChat,
            FIXTURE_REPLY, share_intake, NOW, SECRET, PAGE)
        from adapters.share_intake.cache import SnapshotStore
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.core=LocalCore(self.root);self.addCleanup(self.core.store.close)
        self.sender=FakeLark();self.clock=[NOW]
        self.service=share_intake(SnapshotStore(self.root/'snapshots'),SECRET,'https://test.invalid',self.core,
            chat=FakeChat(FIXTURE_REPLY),channels={'secretary':(self.sender,'test-chat')},
            fetch=lambda *args:PAGE,now=lambda:self.clock[0])
        self.bridge=ShareIntakeMaterials(self.service,bindings={('owner','test','native-session'):'secretary'})
        self.auth=dict(authenticated=True,principal='owner',profile='test',allowed_sessions=['native-session'])

    def create(self):
        from adapters.tests.test_share_intake_apply import URL
        return self.bridge.call('create',dict(session_id='native-session',text=URL,requested_outputs=[]),self.auth)

    def test_existing_create_signed_download_apply_dismiss_and_expiry(self):
        from datetime import timedelta
        from urllib.parse import urlsplit,parse_qs
        from types import SimpleNamespace
        from adapters.share_intake.download_server import download_response_guarded
        from adapters.share_intake.release_authority import make_download_context
        from adapters.tests.test_share_intake_apply import SECRET
        result=self.create();self.assertEqual(result['status'],'ok');self.assertTrue(result['cards_delivered'])
        self.assertEqual(len(self.sender.sent),2)
        snapshot=result['snapshot'];sid=snapshot['snapshot_id'];hash_=result['analysis']['proposal_set_hash']
        # Native service's read route enforces its actual signature, release binding and TTL.
        path=urlsplit(snapshot['download_url']);path=path.path+'?'+path.query
        context=make_download_context(self.service.store,self.service.authority)
        binding,authority=context(SimpleNamespace(snapshot_id=sid,snapshot_exp=parse_qs(urlsplit(snapshot['download_url']).query)['exp'][0]))
        status,_,body=download_response_guarded(self.service.store,SECRET,path,self.clock[0],binding=binding,authority=authority)
        self.assertEqual(status,200);self.assertTrue(body)
        bad=self.bridge.call('apply',dict(session_id='native-session',snapshot_id=sid,
            proposal_set_hash='wrong',proposal_ids=None),self.auth)
        self.assertEqual(bad['reason'],'hash_mismatch')
        applied=self.bridge.call('apply',dict(session_id='native-session',snapshot_id=sid,
            proposal_set_hash=hash_,proposal_ids=None),self.auth)
        self.assertIn(applied['status'],('ok','partial'))
        dismissed=self.bridge.call('dismiss',dict(session_id='native-session',snapshot_id=sid,
            proposal_set_hash=hash_),self.auth)
        self.assertEqual(dismissed['status'],'ok')
        self.clock[0]+=timedelta(hours=2)
        status,_,_=download_response_guarded(self.service.store,SECRET,path,self.clock[0],binding=binding,authority=authority)
        self.assertNotEqual(status,200)
        self.assertEqual(len(self.sender.sent),2) # no duplicate card send by U09

    def test_channel_owner_and_pathlike_snapshots_are_refused(self):
        result=self.create();sid=result['snapshot']['snapshot_id'];hash_=result['analysis']['proposal_set_hash']
        self.service.store.update_meta(sid,channel='link')
        with self.assertRaisesRegex(MaterialsError,'snapshot_forbidden'):
            self.bridge.call('dismiss',dict(session_id='native-session',snapshot_id=sid,proposal_set_hash=hash_),self.auth)
        with self.assertRaisesRegex(MaterialsError,'invalid_snapshot_id'):
            self.bridge.call('dismiss',dict(session_id='native-session',snapshot_id='../x',proposal_set_hash=hash_),self.auth)
        with self.assertRaisesRegex(MaterialsError,'link_ingress_unconfigured'):
            self.bridge.call('create',dict(session_id='native-session',text='x',requested_outputs=[]),dict(self.auth,principal='other'))

if __name__=='__main__':unittest.main()
