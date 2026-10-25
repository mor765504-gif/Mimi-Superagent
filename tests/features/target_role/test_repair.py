"""Actual U01 + U02/Core, U26 injector and U14 sender; native HTTP is captured.

No overlay producer, real model, external socket or production data is used.
"""
import concurrent.futures
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[3]
U02, U14, U26 = (ROOT.parent / name for name in ('U02', 'U14', 'U26'))
sys.path[:0] = [str(ROOT), str(ROOT.parent/'I0'), str(ROOT/'.local/backend'), str(U02/'.local/backend/core'), str(U26/'.local/backend')]
import server.features
server.features.__path__.append(str(U02/'server/features'))
from server.app import App, Request
from server.shared.transport import ApiError
from server.features.target_role.feature import register
from server.features.target_role.hermes import HermesClient
from server.features.groups.feature import authorize_session


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


groups = load('u01_repair_groups_support', U02/'tests/features/groups/test_adapter.py')
u26 = load('u01_repair_u26', U26/'server/features/gu_injection/feature.py')
actions = load('u01_repair_u14', U14/'.local/backend/deploy/hermes/ui26_actions.py')


class NativeCapture:
    """urllib opener fixture: retains actual serialized HermesClient requests."""
    def __init__(self):
        self.calls = []
        self.before_post = None
        self.session = 'main'
        self.history = []

    def open(self, request, timeout=None):
        path = urlsplit(request.full_url).path
        body = json.loads(request.data) if request.data else None
        self.calls.append((request.method, path, body))
        sid = path.split('/')[3] if path.startswith('/api/sessions/') else self.session
        if request.method == 'POST':
            if self.before_post:self.before_post(body)
            self.session = sid
            self.history = [{'id':'native-user','role':'user','content':body['message']},
                            {'id':'native-answer','role':'assistant','content':'fixture reply'}]
            if path.endswith('/stream'):
                response = io.BytesIO(('event: run.started\ndata: '+json.dumps({'session_id':sid,'run_id':'run-fixture'})+
                                      '\n\nevent: run.completed\ndata: '+json.dumps({'session_id':sid,'run_id':'run-fixture'})+'\n\n').encode())
                response.headers = {'Content-Type':'text/event-stream'}
                return response
            result = {'object':'hermes.session.chat.completion','session_id':sid,'message':self.history[-1]}
        elif path.startswith('/v1/runs/'):
            result = {'run_id':'run-fixture','session_id':self.session,'status':'completed'}
        else:
            result = {'session_id':sid,'data':self.history}
        return io.BytesIO(json.dumps(result).encode())


class GroupBindingTests(unittest.TestCase):
    setUp = groups.AdapterTests.setUp
    tearDown = groups.AdapterTests.tearDown
    api = groups.AdapterTests.api
    group = groups.AdapterTests.group

    def bind(self):
        client = HermesClient('http://127.0.0.1:18329')
        self.capture = NativeCapture()
        client.opener = self.capture
        self.app.services['target_role'] = {'hermes':client, 'authorize_session':lambda auth,sid:authorize_session(self.app,auth,sid)}
        register(self.app)
        return self.app.services['target_role_adapter']

    def send(self, item, **fields):
        return self.app.handle(Request('POST','/api/features/target_role/sessions/'+item['session_id']+'/chat/stream',{}, {},
                                       {'message':'permission test', **fields}))[1]

    def test_omission_substitution_and_removed_member_never_reach_native(self):
        group = self.group()
        other = self.group('other')
        item = self.api('PATCH','items/'+group['group_id'],dict(members=['seat.b'],expected_version=1,request_key='remove'))[1]['item']
        self.bind()
        for extra in ({}, {'group_id':None}, {'group_id':''}, {'group_id':other['group_id']}):
            with self.subTest(extra=extra), self.assertRaises(ApiError) as denied:
                self.send(item, seat_id='seat.a', **extra)
            self.assertEqual(denied.exception.code,'GROUP_BINDING_REQUIRED')
        with self.assertRaises(ApiError) as denied:
            self.send(item, seat_id='seat.a', group_id=item['group_id'], group_expected_version=item['version'])
        self.assertEqual(denied.exception.code,'MEMBER_REMOVED')
        self.assertEqual(self.capture.calls,[])

    def test_normal_side_unknown_and_unconfigured_authority(self):
        side = self.api('POST','sides',dict(name='Side',request_key='side'))[1]['item']
        self.bind()
        for item in ({'session_id':'main'}, side):
            self.send(item).body.close()
        self.assertEqual(len([c for c in self.capture.calls if c[0]=='POST']),2)
        self.capture.calls.clear()
        with self.assertRaises(ApiError) as denied:self.send({'session_id':'unknown'})
        self.assertEqual(denied.exception.code,'SESSION_FORBIDDEN')
        self.app.services['target_role']['authorize_session'] = lambda auth,sid:sid=='main'
        for config in (None, {}, {'core':object()}):
            self.app.services['groups'] = config
            with self.subTest(config=config), self.assertRaises(ApiError) as denied:self.send({'session_id':'main'})
            self.assertEqual(denied.exception.code,'GROUPS_CORE_UNAVAILABLE')
        self.assertEqual(self.capture.calls,[])
        del self.app.services['groups']
        self.send({'session_id':'main'}).body.close()  # legitimate standalone host
        self.app.features.append('groups')
        with self.assertRaises(ApiError) as denied:self.send({'session_id':'main'})
        self.assertEqual(denied.exception.code,'GROUPS_CORE_UNAVAILABLE')

    def test_real_p1_physical_admission_stays_inside_core_lock(self):
        from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding, Grant
        from engineering.parallel_control.contracts import ResourceClaim, HostClockSample
        from engineering.parallel_control.store import Store
        from engineering.parallel_control.service import ControlClient, ControlService
        from engineering.parallel_control.effects import P1EffectAdapter
        from engineering.parallel_control.ui26_dispatch import ControlDispatch
        from adapters.capability_contracts.models import EngineeringRole
        item = self.group()
        service = self.bind()
        resources = (ResourceClaim(resource_id='seat:seat.a',mode='exclusive',scope='host/ui26'),)
        authority = Authority(repos=(RepoBinding(repo_id='test',root=self.path,resources=resources),),
            principals=(PrincipalBinding(principal_ref='c0',role='C0',repo_id='test'),
                        PrincipalBinding(principal_ref='sink',role='EXECUTOR',repo_id='test',grant_ref='sink')),
            grants=(Grant(grant_ref='sink',principal_ref='sink',repo_id='test',actions=('settle_operation','release_resources'),resource_ids=('seat:seat.a',)),),
            clock=lambda:HostClockSample(wall_time=1000.,monotonic_time=100.,boot_id='fixture'))
        authority.bootstrap('c0')
        store = Store(self.path/'p1',authority);self.addCleanup(store.close)
        control = ControlService(store,store.root/'control.sock',authority).start();self.addCleanup(control.close)
        dispatcher = ControlDispatch(P1EffectAdapter(authority,ControlClient(control.socket_path,authority.bind_channel('sink')),'test','sink'),
                                     {'alice':'c0'},{'seat.a':{'target_ref':'seat:seat.a'}})
        service.config.update(dispatcher=dispatcher, registry=lambda:{**groups.REGISTRY,'version':'v1'},
                              roles=lambda:[EngineeringRole('role-a','model-a','high',True,'2026-10-26T00:00:00Z')],
                              seat_bindings={'seat.a':{'role_id':'role-a'}})
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1);self.addCleanup(pool.shutdown)
        started = threading.Event()
        removal = []
        def remove():
            started.set()
            return self.api('PATCH','items/'+item['group_id'],dict(members=['seat.b'],expected_version=1,request_key='racing-remove'))[1]['item']
        def admission(body):
            self.assertTrue(self.store._lock.locked(),'physical native POST must be inside Core admission')
            removal.append(pool.submit(remove))
            self.assertTrue(started.wait(2))
            with self.assertRaises(concurrent.futures.TimeoutError):removal[0].result(timeout=0.05)
        self.capture.before_post = admission
        response = self.send(item, seat_id='seat.a', expected_version='v1',group_id=item['group_id'],group_expected_version=1)
        changed = removal[0].result(timeout=5)
        list(response.body)
        self.assertEqual(store.snapshot('test').operations[0].state,'SUCCEEDED')
        self.assertEqual(len([c for c in self.capture.calls if c[0]=='POST']),1)
        self.capture.calls.clear()
        with self.assertRaises(ApiError) as denied:
            self.send(changed,seat_id='seat.a',expected_version='v1',group_id=item['group_id'],group_expected_version=2)
        self.assertEqual(denied.exception.code,'MEMBER_REMOVED')
        self.assertEqual(self.capture.calls,[])


class InjectionTests(unittest.TestCase):
    def setUp(self):
        self.auth = dict(authenticated=True,principal='alice',profile='work',allowed_sessions=['main'])
        self.capture = NativeCapture()
        client = HermesClient('http://127.0.0.1:18329');client.opener = self.capture
        self.app = App(root=U26,services={'target_role':{'hermes':client,'instructions':lambda auth,sid:'Host persona and tool policy'}})
        self.app.set_auth_provider(lambda request:self.auth)
        register(self.app)
        # Deliberately mount U26 AFTER U01, as in the real feature order.
        self.app.services['genui_capability_provider'] = lambda auth,sid:{'supports_ui':True,'channel':'panel','locale':'zh-CN','supports_app':False}
        u26.register(self.app)
        self.service = self.app.services['target_role_adapter']

    def send_stream(self, body):
        return self.app.handle(Request('POST','/api/features/target_role/sessions/main/chat/stream',{}, {},body))[1]

    def test_real_u26_is_invoked_on_stream_normal_and_actual_u14_sender(self):
        response = self.send_stream({'message':'ordinary stream'})
        list(response.body)
        port = self.app.services['u01_authenticated_request']
        completion = port('POST','/api/sessions/main/chat',{'message':'ordinary normal'},identity=self.auth)
        self.assertEqual(completion['object'],'hermes.session.chat.completion')
        sender = actions.NativeSessionSender(port)
        reply = sender.send({'session_id':'main','text':actions.turn_text('Read current controls',{'h':4,'mode':'B'})},self.auth)
        self.assertEqual(reply['message']['id'],'native-answer')
        history = sender.history('main',self.auth)
        self.assertEqual(history['data'][-1]['id'],'native-answer')
        posts = [c for c in self.capture.calls if c[0]=='POST']
        self.assertEqual([c[1] for c in posts],['/api/sessions/main/chat/stream','/api/sessions/main/chat','/api/sessions/main/chat'])
        for _,_,body in posts:
            self.assertTrue(body['instructions'].startswith('Host persona and tool policy\n\n[mimi-ui capabilities]'))
            self.assertEqual(body['instructions'].count('[mimi-ui capabilities]'),1)
            self.assertIn('```mimi-ui',body['instructions'])
            self.assertNotIn('system_message',body)
            self.assertEqual(set(body),{'message','instructions'})
        self.assertIn('"h":4',posts[-1][2]['message'])
        dest = Path(os.environ.get('U01_EVIDENCE_DIR',str(ROOT/'tests/features/target_role/evidence/repair-attempt2')))
        dest.mkdir(parents=True,exist_ok=True)
        (dest/'native-outbound-fixture.json').write_text(json.dumps({'evidence_level':'actual U01/HermesClient + actual U26 injector + actual U14 NativeSessionSender; urllib opener fixture; no model',
            'catalog_digest':self.app.services['gu_injection'].bundle['catalog_digest'],'requests':self.capture.calls},ensure_ascii=False,indent=2))

    def test_auth_browser_instructions_and_invalid_capabilities_fail_before_native(self):
        for field in ('instructions','system_message','capabilities','genui','profile','auth'):
            with self.subTest(field=field), self.assertRaises(ApiError) as denied:
                self.send_stream({'message':'user','%s'%field:'forged'})
            self.assertEqual(denied.exception.code,'INVALID_CHAT')
        self.auth['authenticated'] = False
        with self.assertRaises(ApiError) as denied:self.send_stream({'message':'user'})
        self.assertEqual(denied.exception.status,401)
        self.auth['authenticated'] = True
        self.app.services['gu_injection'].capability_provider = lambda auth,sid:{'supports_ui':True,'catalog_version':'wrong'}
        with self.assertRaises(ApiError) as denied:self.send_stream({'message':'user'})
        self.assertEqual(denied.exception.code,'GENUI_CAPABILITY_INVALID')
        self.app.services['gu_injection'].capability_provider = None
        self.service.config['authorize_session'] = lambda auth,sid:True
        self.auth['allowed_sessions'] = []
        with self.assertRaises(ApiError) as denied:self.send_stream({'message':'user'})
        self.assertEqual(denied.exception.code,'GENUI_SESSION_FORBIDDEN')
        self.auth['allowed_sessions'] = ['main']
        self.assertEqual(self.capture.calls,[])
        self.app.features.append('gu_injection')
        del self.app.services['gu_injection']
        with self.assertRaises(ApiError) as denied:self.send_stream({'message':'user'})
        self.assertEqual(denied.exception.code,'GENUI_UNAVAILABLE')

    def test_actual_u14_core_next_turn_uses_saved_controls_and_u01_injection(self):
        u13 = ROOT.parent/'U13'
        blocks_module = load('u01_repair_u13',u13/'.local/backend/deploy/hermes/ui26_blocks.py')
        with tempfile.TemporaryDirectory(prefix='u01-u14-',dir='/tmp') as directory:
            path = Path(directory)
            store = groups.Store(path/'core.sqlite',path/'blobs')
            try:
                for schema in (u13/'.local/backend/core/assisthub_core/ui26_schema_gu_renderer.sql',
                               U14/'.local/backend/core/assisthub_core/ui26_schema_gu_actions.sql'):
                    store.conn.executescript(schema.read_text())
                # Replay actual pinned-native SQLite/SSE evidence, then retain the
                # original state/action/injection assertions. This is a captured
                # native-history boundary; the native test also runs this verifier
                # against the still-open real SessionDB.
                source=ROOT/'tests/features/target_role/evidence/repair-attempt3/native-app.json'
                evidence=json.loads(source.read_text())
                import assisthub_core
                assisthub_core.__path__.append(str(ROOT.parent/'U25/.local/backend/core/assisthub_core'))
                from assisthub_core.chat_feedback import HermesMessageAuthorizer
                class History:
                    def request(self,service,path):return evidence['history']
                self.auth['allowed_sessions'].append('original')
                blocks = blocks_module.CoreBlockRepository(store,blocks_module.NativeRenderer(u13/'web/shared/genui/validate.mjs'),HermesMessageAuthorizer(History()))
                notifications=json.loads(Path(str(source)+'.projection.json').read_text())['notifications']
                for notification in notifications:
                    if notification['name']=='chat:event':event=notification['p']
                    elif notification['name']=='chat:identity':event={'name':'chat:identity','payload':notification['p']}
                    else:continue
                    blocks.observe(event,self.auth)
                sid=evidence['link']['session_id'];mid=str(evidence['link']['message_id'])
                record = blocks.control({'session_id':sid,'message_id':mid,'block_id':'ui_0','name':'h','value':4,'expected_version':0},self.auth)
                block = record['blocks'][0]
                key = next(k for k,v in block['actions'].items() if 'turn' in v)
                service = actions.CoreActionService(store,blocks,actions.NativeSessionSender(self.app.services['u01_authenticated_request']))
                payload = dict(kind='turn',session_id=sid,message_id=mid,block_id='ui_0',state_revision=1,action_key=key,request_key='next-turn')
                receipt = service.submit(payload,self.auth)
                self.assertEqual(receipt['status'],'accepted')
                self.assertEqual(service.submit(payload,self.auth)['status'],'accepted')
                posts = [call for call in self.capture.calls if call[0]=='POST']
                self.assertEqual(len(posts),1)
                self.assertIn('Read 4 hours',posts[0][2]['message'])
                self.assertIn('"h":4',posts[0][2]['message'])
                self.assertIn('[mimi-ui capabilities]',posts[0][2]['instructions'])
                dest = Path(os.environ.get('U01_EVIDENCE_DIR',str(ROOT/'tests/features/target_role/evidence/repair-attempt2')))
                dest.mkdir(parents=True,exist_ok=True)
                (dest/'u14-core-outbound-fixture.json').write_text(json.dumps({'receipt':receipt,'requests':self.capture.calls,
                    'evidence_level':'actual U13/Core state + U14 CoreActionService/NativeSessionSender + U01 + U26; native opener fixture'},ensure_ascii=False,indent=2))
            finally:
                store.close()


if __name__ == '__main__':unittest.main()
