"""Local App routing against the integration candidate's real Core writer.

Run with PYTHONPATH containing this UI root and the backend integration root
and its core directory. Socket tests use a local Core socket and temporary state;
no production state or external effect is used.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import sys
import subprocess
import tempfile
import unittest

from server.app import App, Request
from server.features.enterprise_meetings.feature import BASE, register
from server.shared.transport import ApiError
from server.shared.ui26_host import PrivilegedClient
ROOT = Path(__file__).resolve().parents[4]
BACKEND = Path(os.environ.get('D03_BACKEND_ROOT', ROOT / '.local/backend')).resolve()
if not (BACKEND / 'core/assisthub_core/store.py').is_file():
    raise RuntimeError(f'D03 backend input missing: {BACKEND}; set D03_BACKEND_ROOT to the paired backend root')
sys.path[:0] = [str(BACKEND), str(BACKEND / 'core')]

from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
from deploy.mimi_cli.enterprise_binding import HostBinding, TrustedProjection
from deploy.mimi_cli.enterprise_service import bind_enterprise

NOW = datetime(2026, 10, 28, tzinfo=timezone.utc)


class MeetingRoutes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'core.db', Path(self.tmp.name) / 'blobs')
        self.addCleanup(self.store.close)
        binding = HostBinding('tenant-a', 'alice', 'session', 1)
        grants = tuple(Grant('tenant-a', 'alice', 'owner', 'transcript', 't', action,
                             NOW + timedelta(days=1), False) for action in ('read', 'write'))
        from deploy.mimi_cli.enterprise_service import MEETINGS
        grants += tuple(Grant('tenant-a', 'alice', 'owner', 'enterprise_meetings', op, 'execute',
                              NOW + timedelta(days=1), False) for op in MEETINGS)
        self.source = type('Source', (), {})()
        self.source.current = lambda: TrustedProjection(binding, 'owner', AuthoritySnapshot('alice', True, grants))
        @contextmanager
        def context(selector):
            yield (self.source, binding) if selector == 'scope-a' else None
        host = CoreServiceHost(self.store, scopes={})
        bind_enterprise(host, context, clock=lambda: NOW)
        self.app = App(services={'enterprise_meetings': {'client': PrivilegedClient(host),
                       'selectors': {('alice', 'p'): 'scope-a'}}})
        self.app.set_auth_provider(lambda _: {'authenticated': True, 'principal': 'alice', 'profile': 'p'})
        register(self.app)

    def call(self, name, body):
        return self.app.handle(Request('POST', BASE + '/' + name, {}, {}, body))[1]

    def error(self, name, body, code):
        with self.assertRaises(ApiError) as e:
            self.call(name, body)
        self.assertEqual(e.exception.code, code)

    def test_real_routing_transcripts_scope_and_unavailable_actions(self):
        save = {'transcript_id':'t', 'expected_revision':0,
                'segments':[{'text':'source', 'start_ms':0, 'end_ms':12}]}
        first = self.call('save', save)
        self.assertEqual(first['payload']['revision'], 1)
        self.assertEqual(self.call('load', {'transcript_id':'t'}), first)
        self.assertEqual(self.call('save', save)['outcome'], 'conflict')
        self.error('load', {'transcript_id':'t', 'customer':'tenant-b'}, 'INVALID_FIELDS')
        self.error('minutes', {'transcript_id':'t', 'revision':1}, 'MEETINGS_ACTION_UNAVAILABLE')
        self.error('confirm', {'idempotency_key':'k', 'minute':{}, 'assignee':'a', 'deadline':'2026-11-30'}, 'MEETINGS_DENIED')
        self.error('receipt', {'receipt_id':'r'}, 'MEETINGS_DENIED')
        self.error('receipt-by-key', {'idempotency_key':'k'}, 'MEETINGS_DENIED')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 0)
        self.source.current = lambda: None
        self.error('load', {'transcript_id':'t'}, 'MEETINGS_DENIED')

    def test_auth_missing_service_and_selector(self):
        self.app.auth_provider = lambda _: None
        self.error('load', {'transcript_id':'t'}, 'AUTH_REQUIRED')
        self.app.auth_provider = lambda _: {'authenticated':True, 'principal':'mallory', 'profile':'p'}
        self.error('load', {'transcript_id':'t'}, 'MEETINGS_SCOPE_UNAVAILABLE')
        self.app.services.clear()
        self.error('load', {'transcript_id':'t'}, 'MEETINGS_UNAVAILABLE')

    def test_actual_m03_source_ports_against_local_app(self):
        # A line-based child process connects the original JS controllers to
        # App.handle and the real Core host without opening a network socket.
        bridge = """
import importlib.util,json,sys
spec=importlib.util.spec_from_file_location('meeting_test',sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
t=m.MeetingRoutes(); t.setUp()
try:
 for line in sys.stdin:
  request=json.loads(line)
  try: print(json.dumps({'result':t.call(request['route'],request['body'])}),flush=True)
  except m.ApiError as e: print(json.dumps({'error':e.code}),flush=True)
finally: t.doCleanups()
"""
        script = r"""
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
const {createTranscriptController} = await import(process.env.TRANSCRIPTS);
const {createMeetingActions} = await import(process.env.ACTIONS);
const child=spawn(process.env.PYTHON,['-u','-c',process.env.BRIDGE,process.env.TEST_FILE],{stdio:['pipe','pipe','inherit'],env:process.env});
const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
async function route(route,body){child.stdin.write(JSON.stringify({route,body})+'\n');const {value,done}=await lines.next();if(done)throw Error('bridge exited');const response=JSON.parse(value);if(response.error)throw Error(response.error);return response.result;}
try {
 await route('save',{transcript_id:'t',expected_revision:0,segments:[{text:'source',start_ms:0,end_ms:12}]});
 const port={load:r=>route('load',r),save:r=>route('save',r)};
 const c=createTranscriptController({port,audio:{currentTime:0},version:'c-m/1.0',mode:'live'});
 await c.load('t'); const transcript=c.state().transcript; c.edit(0,'edited'); await c.save();
 if(c.state().transcript.revision!==2)throw Error('M03-T failed');
 let creates=0,lookups=0; const mem=new Map();
 const a=createMeetingActions({transcript,minutes:[{text:'follow',segmentIndexes:[0]}],scope:{session:'s',domain:'d',proposal:'p'},newId:()=> 'k',recoveryStore:{getItem:k=>mem.get(k)??null,compareAndSet:(k,old,v)=>{if((mem.get(k)??null)!==old)return false;v===null?mem.delete(k):mem.set(k,v);return true}},port:{createTask:r=>{creates++;return route('confirm',r)},readReceipt:id=>route('receipt',{receipt_id:id}),findReceiptByKey:key=>{lookups++;return route('receipt-by-key',{idempotency_key:key})}}});
 a.prepare({minuteIndex:0,assignee:'a',deadline:'2026-11-30'});
 for(let i=0;i<2;i++){try{await a.confirm();throw Error('unexpected success')}catch(e){if(!e.message.startsWith('Result unknown'))throw e;}}
 if(creates!==1||lookups!==1)throw Error('unknown resend');
} finally {child.stdin.end();await new Promise(resolve=>child.on('exit',resolve));}
"""
        import os, sys
        env = dict(os.environ, TRANSCRIPTS=(ROOT/'web/features/enterprise_meetings/transcripts.js').as_uri(),
                   ACTIONS=(ROOT/'web/features/enterprise_meetings/actions.js').as_uri(),
                   PYTHON=sys.executable, BRIDGE=bridge, TEST_FILE=__file__)
        result = subprocess.run(['node', '--input-type=module', '-e', script], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


class ConfirmationSocketRoutes(unittest.TestCase):
    """Controlled host binding over the actual owner socket and Core task store.

    This is a test host using the frozen confirmation port; it is not I-B's
    production host registration or evidence of real-customer authorization.
    """
    def setUp(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        from assisthub_core.enterprise_meetings.actions import ConfirmationService
        from assisthub_core.service_host import ServiceRejected
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.server = CoreServer(root/'db', root/'blobs', root/'s', host_socket_path=root/'h',
                                 service_scopes={}, memory_authority_path=root/'authority')
        self.addCleanup(self.server.stop)
        self.server.start()
        store = self.server.store
        tables = {r[0] for r in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'meeting_action_intents' not in tables:
            sql = Path(__import__('assisthub_core.enterprise_meetings.actions', fromlist=['x']).__file__).with_name('actions.pending.sql')
            store.conn.executescript(sql.read_text())
        self.allowed = True
        def resolve(conn, identity, minute, assignee, deadline):
            if minute != {'text':'work', 'sources':[{'transcript_id':'t', 'revision':1, 'text':'source', 'start_ms':0, 'end_ms':12}]}:
                raise ValueError('invalid proposal')
            return {'tenant':identity, 'proposal':'controlled', 'revision':1, 'assignee':assignee,
                    'task':{'title':'work', 'due':deadline}}
        self.svc = ConfirmationService(store, lambda who: who, resolve,
            lambda who, binding, op: self.allowed, lambda: NOW)
        def dispatch(request):
            if request['selector'] != 'scope-a' or not self.allowed:
                raise ServiceRejected('denied')
            op, args = request['operation'], request['args']
            if op == 'confirm_action': result = self.svc.confirm('tenant-a', args)
            elif op == 'receipt': result = self.svc.receipt('tenant-a', args['receipt_id'])
            elif op == 'receipt_by_key': result = self.svc.receipt_by_key('tenant-a', args['idempotency_key'])
            else: raise ServiceRejected('unsupported')
            return {'version':'c-m/1.0', 'outcome':'success', 'payload':result, 'reason':None}
        self.server.services.bind_enterprise('enterprise_meetings', dispatch)
        self.app = App(services={'enterprise_meetings':{'client':CoreClient(root/'h'),
                     'selectors':{('alice','p'):'scope-a'}}})
        self.app.set_auth_provider(lambda _: {'authenticated':True, 'principal':'alice', 'profile':'p'})
        register(self.app)

    def call(self, route, body):
        return self.app.handle(Request('POST', BASE+'/'+route, {}, {}, body))[1]

    def test_created_readback_absence_unknown_and_no_resend(self):
        from assisthub_core.enterprise_meetings.action_repository import ActionRepository
        from assisthub_core.enterprise_meetings.actions import prepare
        request = {'idempotency_key':'k', 'minute':{'text':'work','sources':[{'transcript_id':'t','revision':1,'text':'source','start_ms':0,'end_ms':12}]},
                   'assignee':'a', 'deadline':'2026-11-30'}
        self.assertIsNone(self.call('receipt-by-key', {'idempotency_key':'missing'}))
        receipt = self.call('confirm', request)
        self.assertEqual(receipt['status'], 'created')
        self.assertEqual(self.call('receipt', {'receipt_id':receipt['receipt_id']}), receipt)
        self.assertEqual(self.call('receipt-by-key', {'idempotency_key':'k'}), receipt)
        self.assertEqual(self.call('confirm', request), receipt)
        store = self.server.store
        binding = {'tenant':'tenant-a','proposal':'controlled','revision':1,'assignee':'a',
                   'task':{'title':'work','due':'2026-11-30'}}
        with store._lock:
            store.conn.execute('BEGIN IMMEDIATE')
            repo = ActionRepository(store.conn)
            key = self.svc._id('tenant-a', 'unknown')
            prepare(repo, key, binding, lambda _: True)
            repo.unknown(key)
            store.conn.commit()
        unknown = self.call('receipt-by-key', {'idempotency_key':'unknown'})
        self.assertEqual(unknown['status'], 'unknown')
        self.assertEqual(self.call('receipt', {'receipt_id':unknown['receipt_id']}), unknown)
        self.assertEqual(self.call('confirm', {**request, 'idempotency_key':'unknown'}), unknown)
        self.assertEqual(store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)
        self.allowed = False
        with self.assertRaises(ApiError) as denied:
            self.call('receipt', {'receipt_id':receipt['receipt_id']})
        self.assertEqual(denied.exception.code, 'MEETINGS_DENIED')
        with self.assertRaises(ApiError) as invalid:
            self.call('receipt-by-key', {'idempotency_key':'k','principal':'alice'})
        self.assertEqual(invalid.exception.code, 'INVALID_FIELDS')

    def test_m03a_reconciles_lost_response_against_socket(self):
        import os, sys
        bridge = """
import importlib.util,json,sys
spec=importlib.util.spec_from_file_location('meeting_test',sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
t=m.ConfirmationSocketRoutes(); t.setUp()
try:
 for line in sys.stdin:
  req=json.loads(line)
  try: print(json.dumps({'result':t.call(req['route'],req['body'])}),flush=True)
  except Exception as e: print(json.dumps({'error':str(e)}),flush=True)
finally: t.doCleanups()
"""
        script = r"""
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
const {createMeetingActions} = await import(process.env.ACTIONS);
const child=spawn(process.env.PYTHON,['-u','-c',process.env.BRIDGE,process.env.TEST_FILE],{stdio:['pipe','pipe','inherit'],env:process.env});
const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
async function route(route,body){child.stdin.write(JSON.stringify({route,body})+'\n');const {value,done}=await lines.next();if(done)throw Error('bridge exited');const r=JSON.parse(value);if(r.error)throw Error(r.error);return r.result;}
try {
 const mem=new Map(); let creates=0;
 const a=createMeetingActions({transcript:{transcript_id:'t',revision:1,segments:[{text:'source',start_ms:0,end_ms:12}]}, minutes:[{text:'work',segmentIndexes:[0]}],scope:{session:'s',domain:'d',proposal:'p'},newId:()=> 'lost',recoveryStore:{getItem:k=>mem.get(k)??null,compareAndSet:(k,old,v)=>{if((mem.get(k)??null)!==old)return false;v===null?mem.delete(k):mem.set(k,v);return true}},port:{createTask:async r=>{creates++; await route('confirm',r); throw Error('response lost')},readReceipt:id=>route('receipt',{receipt_id:id}),findReceiptByKey:key=>route('receipt-by-key',{idempotency_key:key})}});
 a.prepare({minuteIndex:0,assignee:'a',deadline:'2026-11-30'});
 try { await a.confirm(); throw Error('unexpected success'); } catch(e) { if(!e.message.startsWith('Result unknown')) throw e; }
 const receipt=await a.confirm(); if(receipt.status!=='created'||creates!==1) throw Error('reconciliation failed');
} finally {child.stdin.end();await new Promise(resolve=>child.on('exit',resolve));}
"""
        env = dict(os.environ, ACTIONS=(ROOT/'web/features/enterprise_meetings/actions.js').as_uri(),
                   PYTHON=sys.executable, BRIDGE=bridge, TEST_FILE=__file__)
        result = subprocess.run(['node', '--input-type=module', '-e', script], env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_integrated_enterprise_host_over_socket(self):
        # I-B's currently available host implementation, with explicit test grants.
        import hashlib
        from assisthub_core.core_protocol import CoreClient
        from assisthub_core.enterprise_meetings.action_repository import encode
        from assisthub_core.server import CoreServer
        root = Path(self.tmp.name) / 'integrated'
        root.mkdir()
        server = CoreServer(root/'db', root/'blobs', root/'s', host_socket_path=root/'h',
                            service_scopes={}, memory_authority_path=root/'authority')
        self.addCleanup(server.stop)
        server.start()
        item = {'text':'follow', 'segmentIndexes':[0]}
        proposal = hashlib.sha256(encode(['t', 1, item]).encode('utf-8')).hexdigest()
        binding = HostBinding('tenant-a', 'alice', 'session', 1)
        grants = tuple(Grant('tenant-a', 'alice', 'owner', kind, obj, action,
                             NOW + timedelta(days=1), False)
                       for kind, obj, action in [('enterprise','context','read'),
                            ('transcript','t','read'), ('transcript','t','write'),
                            ('meeting_action',proposal,'read'), ('meeting_action',proposal,'write')])
        from deploy.mimi_cli.enterprise_service import MEETINGS
        grants += tuple(Grant('tenant-a','alice','owner','enterprise_meetings',op,'execute',
                              NOW + timedelta(days=1),False) for op in MEETINGS)
        source = type('Source', (), {'current': lambda _: TrustedProjection(
            binding, 'owner', AuthoritySnapshot('alice', True, grants))})()
        @contextmanager
        def context(selector):
            yield (source, binding) if selector == 'scope-a' else None
        def generator(snapshot):
            return {'decisions':[], 'disagreements':[], 'unresolved':[],
                    'actions':[{'text':'follow', 'segment_indices':[0]}]}
        bind_enterprise(server.services, context, clock=lambda: NOW, minutes_generator=generator)
        app = App(services={'enterprise_meetings':{'client':CoreClient(root/'h'),
                    'selectors':{('alice','p'):'scope-a'}}})
        app.set_auth_provider(lambda _: {'authenticated':True,'principal':'alice','profile':'p'})
        register(app)
        def call(route, body):
            return app.handle(Request('POST', BASE+'/'+route, {}, {}, body))[1]
        segment = {'text':'source','start_ms':0,'end_ms':12}
        call('save', {'transcript_id':'t','expected_revision':0,'segments':[segment]})
        view = call('minutes', {'transcript_id':'t','revision':1})
        self.assertEqual(view['payload']['sections']['actions'], [item])
        minute = {'text':'follow','sources':[{'transcript_id':'t','revision':1, **segment}]}
        receipt = call('confirm', {'idempotency_key':'real-host-key','minute':minute,
                                   'assignee':'a','deadline':'2026-11-30'})
        self.assertEqual(receipt['status'], 'created')
        self.assertEqual(call('receipt', {'receipt_id':receipt['receipt_id']}), receipt)
        self.assertEqual(call('receipt-by-key', {'idempotency_key':'real-host-key'}), receipt)
        self.assertEqual(server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)

    def test_malformed_receipt_rejected(self):
        from server.features.enterprise_meetings.feature import receipt_payload
        for payload in ({'receipt_id':'r','idempotency_key':'k','status':'created','task_id':None},
                        {'receipt_id':'r','idempotency_key':'other','status':'created','task_id':'t'},
                        {'receipt_id':'r','idempotency_key':'k','status':'unknown','task_id':'t'}):
            with self.assertRaises(ApiError):
                receipt_payload({'version':'c-m/1.0','outcome':'success','payload':payload,'reason':None},
                                'receipt_by_key', {'idempotency_key':'k'})


if __name__ == '__main__':
    unittest.main()
