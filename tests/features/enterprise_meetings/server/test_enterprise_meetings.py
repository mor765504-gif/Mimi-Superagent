"""Local App routing against the integration candidate's real Core writer.

Run with PYTHONPATH containing this UI root and the backend integration root
and its core directory. No socket, production state, or external effect is used.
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
        self.error('confirm', {'idempotency_key':'k', 'minute':{}, 'assignee':'a', 'deadline':'2026-11-30'}, 'MEETINGS_ACTION_UNAVAILABLE')
        self.error('receipt', {'receipt_id':'r'}, 'MEETINGS_RECEIPT_UNAVAILABLE')
        self.error('receipt-by-key', {'idempotency_key':'k'}, 'MEETINGS_RECEIPT_UNAVAILABLE')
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


if __name__ == '__main__':
    unittest.main()
