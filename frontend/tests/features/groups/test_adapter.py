"""Actual I0 App + U02 routes/NativeSessions + Core Store; Hermes is a fixture.
No private stores or external services. Run from U02 with PYTHONPATH=.local/backend/core.
"""
import copy
import importlib
import sys
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# Explicit separate-worktree selection wins; the paired checkout is the default.
_i0_override = os.environ.get('UI26_I0_ROOT')
I0 = (Path(_i0_override).expanduser() if _i0_override else
      ROOT if (ROOT / 'index.html').is_file() and (ROOT / 'server/app.py').is_file()
      else ROOT.parent / 'I0').resolve()
if not (I0 / 'index.html').is_file() or not (I0 / 'server/app.py').is_file():
    raise FileNotFoundError(f'Fixture frontend root is incomplete: {I0}; set UI26_I0_ROOT explicitly')
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(I0))
sys.path.insert(0, str(ROOT / '.local/backend/core'))
import server.features
server.features.__path__.append(str(ROOT / 'server/features'))
from server.app import App, Request
from server.shared.transport import ApiError
from server.features.groups.feature import register, dispatch_group
from assisthub_core.store import Store
from assisthub_core.groups import GroupsService

AUTH = dict(authenticated=True,principal='alice',profile='work',allowed_sessions=['main'],allowed_seats=['seat.a','seat.b'])
REGISTRY = {'contract_version':'seats.v1','seats':[{'seat_id':x,'name':x,'status':'active'} for x in AUTH['allowed_seats']]}

class HermesFixture:
    """Native endpoint fixture, not Hermes acceptance; actual adapter is tested."""
    def __init__(self):
        self.sessions={'main':{'id':'main','title':'Main'}}
        self.history={'main':[{'id':'m0','role':'user','content':'original'}]}
        self.calls=[]
        self.fail_after_create=False
        self.fail_rename=False
        self.fail_delete=False
    def request(self, service, path, method='GET', body=None, headers=None):
        self.calls.append((service,path,method,copy.deepcopy(body)))
        assert service=='hermes'
        parts=path.strip('/').split('/')
        assert parts[:2]==['api','sessions']
        sid=parts[2] if len(parts)>2 else None
        suffix=parts[3] if len(parts)>3 else None
        if method=='POST':
            target=body['id']
            if target in self.sessions: raise ApiError(409,'session_exists','exists')
            native={'id':target,'title':body['title']}
            if suffix=='fork':
                if sid not in self.sessions: raise ApiError(404,'session_not_found','not found')
                self.sessions[sid]['end_reason']='branched'
                native['parent_session_id']=sid
            else: assert sid is None
            self.sessions[target]=native
            self.history[target]=copy.deepcopy(self.history[sid]) if suffix=='fork' else []
            if self.fail_after_create:
                self.fail_after_create=False
                raise ApiError(503,'lost_response','response lost after create')
            return {'session':copy.deepcopy(native)}
        if sid not in self.sessions: raise ApiError(404,'session_not_found','not found')
        if suffix=='messages': return {'object':'list','session_id':sid,'data':copy.deepcopy(self.history[sid]),'pagination':{'returned':len(self.history[sid])}}
        if method=='GET': return {'session':copy.deepcopy(self.sessions[sid])}
        if method=='PATCH':
            if self.fail_rename: raise ApiError(503,'unavailable','rename unavailable')
            assert set(body)=={'title'}
            self.sessions[sid]['title']=body['title']
            return {'session':copy.deepcopy(self.sessions[sid])}
        if method=='DELETE':
            if self.fail_delete: raise ApiError(503,'unavailable','delete unavailable')
            del self.sessions[sid]
            del self.history[sid]
            return {'id':sid,'deleted':True}
        raise AssertionError((path,method))

class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)
        self.store=Store(self.path/'core.db',self.path/'blobs')
        self.store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_groups.sql').read_text())
        self.core=GroupsService(self.store)
        self.hermes=HermesFixture()
        self.app=App(root=ROOT,services={'groups':{'core':self.core,'seats':lambda identity:copy.deepcopy(REGISTRY)}},transport=self.hermes)
        self.identity=AUTH
        self.app.set_auth_provider(lambda request:self.identity)
        register(self.app)
    def tearDown(self):
        self.store.close(); self.tmp.cleanup()
    def api(self,method,path='',body=None):
        return self.app.handle(Request(method,'/api/features/groups/'+path,{}, {},body))
    def group(self,key='g'):
        return self.api('POST','items',dict(name='Group',members=['seat.a','seat.b'],request_key=key))[1]['item']
    def test_routes_persistence_history_members_and_delete_isolation(self):
        group=self.group()
        side=self.api('POST','sides',dict(name='Side',request_key='s'))[1]['item']
        sid=group['session_id']; self.hermes.history[sid]=[{'id':'native-1','role':'assistant','content':'group only','session_id':sid}]
        renamed=self.api('PATCH','items/'+group['resource_id'],dict(name='Renamed',expected_version=1,request_key='rename'))[1]['item']
        changed=self.api('PATCH','items/'+group['resource_id'],dict(members=['seat.b'],expected_version=2,request_key='remove'))[1]['item']
        self.assertEqual(changed['version'],3)
        self.assertEqual(self.hermes.sessions[sid]['title'],'Renamed')
        self.store.close()
        self.store=Store(self.path/'core.db',self.path/'blobs'); self.core=GroupsService(self.store)
        self.app.services['groups']['core']=self.core
        read=self.api('GET','items')[1]['items']
        self.assertEqual(next(x for x in read if x['resource_id']==group['resource_id'])['members'],['seat.b'])
        self.assertEqual(self.api('GET','items/'+group['resource_id']+'/messages')[1]['data'][0]['id'],'native-1')
        admitted=[]
        with self.assertRaises(ApiError) as denied:
            dispatch_group(self.app,dict(group_id=group['group_id'],session_id=sid,seat_id='seat.a',expected_version=3),AUTH,lambda route:admitted.append(route))
        self.assertEqual(denied.exception.code,'MEMBER_REMOVED'); self.assertEqual(admitted,[])
        dispatch_group(self.app,dict(group_id=group['group_id'],session_id=sid,seat_id='seat.b',expected_version=3),AUTH,lambda route:admitted.append(route))
        self.assertEqual(admitted[0]['session_id'],sid)
        self.api('DELETE','items/'+group['resource_id'],dict(expected_version=3,request_key='delete'))
        self.assertNotIn(sid,self.hermes.sessions)
        self.assertIn('main',self.hermes.sessions)
        self.assertIn(side['session_id'],self.hermes.sessions)
    def test_native_fork_and_rename_delete_failures_are_retryable(self):
        side=self.api('POST','sides',dict(name='Fork',parent_session_id='main',fork_basis='all_messages_at_fork',request_key='fork'))[1]['item']
        self.assertEqual(side['parent_session_id'],'main')
        self.assertEqual(self.hermes.history[side['session_id']],self.hermes.history['main'])
        body=dict(name='New',expected_version=1,request_key='rename')
        self.hermes.fail_rename=True
        with self.assertRaises(ApiError): self.api('PATCH','items/'+side['side_id'],body)
        self.hermes.fail_rename=False
        result=self.api('PATCH','items/'+side['side_id'],body)[1]['item']
        self.assertEqual(result['version'],2)
        self.hermes.fail_delete=True
        delete=dict(expected_version=2,request_key='delete')
        with self.assertRaises(ApiError): self.api('DELETE','items/'+side['side_id'],delete)
        self.assertEqual(self.api('GET','items')[1]['items'],[])
        self.hermes.fail_delete=False
        self.api('DELETE','items/'+side['side_id'],delete)
        self.assertIn('main',self.hermes.sessions)
        self.assertEqual(self.hermes.history['main'][0]['content'],'original')
    def test_lost_create_response_uses_reserved_readback_not_post_idempotency(self):
        self.hermes.fail_after_create=True
        with self.assertRaises(ApiError): self.group()
        self.assertEqual(self.api('GET','items')[1]['items'],[])
        first=self.group(); second=self.group()
        self.assertEqual(first['session_id'],second['session_id'])
        self.assertEqual(sum(method=='POST' for _,_,method,_ in self.hermes.calls),1)
    def test_owner_profile_seat_and_browser_identity_boundaries(self):
        group=self.group()
        for identity in ({**AUTH,'principal':'mallory'},{**AUTH,'profile':'private'}):
            self.identity=identity
            self.assertEqual(self.api('GET','items')[1]['items'],[])
            with self.assertRaises(ApiError): self.api('GET','items/'+group['resource_id']+'/messages')
        self.identity=AUTH
        with self.assertRaises(ApiError): self.api('POST','items',dict(name='bad',members=['w1'],request_key='bad'))
        with self.assertRaises(ApiError): self.api('POST','sides',dict(name='bad',owner='mallory',request_key='bad'))
        with self.assertRaises(ApiError): self.api('POST','sides',dict(name='bad',parent_session_id='secret',fork_basis='all_messages_at_fork',request_key='bad'))
        self.identity={**AUTH,'authenticated':False}
        with self.assertRaises(ApiError) as anonymous: self.api('GET','items')
        self.assertEqual(anonymous.exception.status,401)
    def test_conflict_replay_never_rolls_native_title_back(self):
        item=self.group()
        first=dict(name='First',expected_version=1,request_key='r1')
        self.api('PATCH','items/'+item['resource_id'],first)
        self.api('PATCH','items/'+item['resource_id'],dict(name='Latest',expected_version=2,request_key='r2'))
        result=self.api('PATCH','items/'+item['resource_id'],first)[1]['item']
        self.assertEqual(result['name'],'Latest')
        self.assertEqual(self.hermes.sessions[item['session_id']]['title'],'Latest')
        with self.assertRaises(ApiError) as conflict:
            self.api('PATCH','items/'+item['resource_id'],dict(members=[],expected_version=1,request_key='stale'))
        self.assertEqual(conflict.exception.status,409)
        self.assertEqual(conflict.exception.details['current']['version'],3)

if __name__=='__main__': unittest.main()
