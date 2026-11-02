"""I0 attempt21: actual combined native scoring; loopback model/fake Bili only.
Run with isolated HOME/HERMES_HOME and the existing native source on PYTHONPATH.
Private producer source is an argument, never vendored. All synthetic state stays
in --output; output JSON contains counts only, not raw prompts/native sessions.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

HERE=Path(__file__).resolve().parent
BACKEND=HERE.parents[2]
sys.path[:0]=[str(BACKEND),str(BACKEND/'core'),str(BACKEND/'deploy/hermes'),str(BACKEND/'deploy/mimi-bili')]
import check as capture
from deploy.mimi_cli.ui26_host import bili_job_factory, bind_connection_sources
from assisthub_core.store import Store
from assisthub_core.preferences import CorePreferencesHost, PreferencesClient
from adapters.ui26_connections import ConnectionService
from bili_api import BiliAPI
from ui26_scoring import MimiBiliScoring
from ui26_rating import MimiRating, RatingInput, canonical
import bili_job
from gateway.platforms.api_server import APIServerAdapter
from hermes_state import SessionDB
from hermes_cli.profiles import get_profile_dir

OUTPUT=None
OBS=[]

class Combined(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests=[];cls.mode='valid'
        class Model(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                self.send_response(200);self.end_headers()
                self.wfile.write(json.dumps({'data':[{'id':'synthetic-selected-session','context_length':131072}]}).encode())
            def do_POST(self):
                request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                cls.requests.append(request)
                raw=next(m['content'] for m in reversed(request['messages']) if m['role']=='user')
                data=json.loads(raw[raw.index('{'):])
                def grade(records):
                    return {'score':8 if records else None,'reason':'Synthetic bounded evidence' if records else 'Author evidence unknown',
                            'evidence':[{'ref':records[0]['ref'],'quote':records[0]['text'][:40]}] if records else []}
                result={'schema':'mimi.bili.rating.v1','source':data['source'],
                        'video':grade(data['content_data']),'author':grade(data['author_data'])}
                if cls.mode=='extra-action':result['follow']=True
                content=json.dumps(result)
                reply={'id':'synthetic-http-reply','object':'chat.completion','created':0,'model':request['model'],
                    'choices':[{'index':0,'message':{'role':'assistant','content':content},'finish_reason':'stop'}],
                    'usage':{'prompt_tokens':10,'completion_tokens':10,'total_tokens':20}}
                self.send_response(200)
                if request.get('stream'):
                    self.send_header('Content-Type','text/event-stream');self.end_headers()
                    reply['object']='chat.completion.chunk';reply['choices']=[{'index':0,'delta':{'role':'assistant','content':content},'finish_reason':'stop'}]
                    self.wfile.write(('data: '+json.dumps(reply)+'\n\ndata: [DONE]\n\n').encode())
                else:
                    self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(reply).encode())
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),Model)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join()
    def setUp(self):
        if Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists():raise RuntimeError('STOP_REQUESTED')
        type(self).mode='valid';self.start=len(self.requests)
        self.root=Path(tempfile.mkdtemp(prefix='combined-',dir=OUTPUT)).resolve()
        self.h=capture.SourceHarness(self.root);self.h.batch=True
        capture.patch_stopped_copy(self.h.source)
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.identity=self.h.identity;self.scope=(self.identity['principal'],self.identity['profile_id'])
        host=CorePreferencesHost(self.store,{'selector':dict(principal=self.scope[0],profile=self.identity['profile'])},
                                 clock=lambda:datetime(2026,10,26,4,tzinfo=timezone.utc))
        class IPC:
            def call(_,op,args):
                if op!='ui26_preferences':raise AssertionError(op)
                return host.call(args,privileged=True)
        self.prefs=PreferencesClient(IPC(),{self.scope[0]:'selector'})
        self.wire=[];self.unknown=False
        def protocol(request,timeout):
            self.wire.append((request.method,urlsplit(request.full_url).path))
            if request.method=='GET':
                bvid=parse_qs(urlsplit(request.full_url).query)['bvid'][0];aid,mid=capture.BATCH_VIDEOS[bvid]
                data=dict(bvid=bvid,aid=aid,owner=dict(mid=mid))
            else:
                if self.unknown:raise TimeoutError('Synthetic POST outcome unknown')
                data=None
            return io.BytesIO(json.dumps(dict(code=0,data=data)).encode())
        self.api=BiliAPI(cookie='SYNTHETIC',csrf='SYNTHETIC',opener=protocol)
        class Lifecycle:
            def enabled(_):return True
        sources=bind_connection_sources({self.scope:{'bilibili':dict(cookie_reader=lambda:'SYNTHETIC',account_id=17,
            api=self.api,api_account_id=17,lifecycle=Lifecycle(),http=lambda *_:(200,dict(code=0,data=dict(isLogin=True,mid=17))))}})
        self.grants={self.scope:{'bilibili':{'read','collect','follow'}}}
        self.connections=ConnectionService(self.store,sources,self.grants)
        self.store.conn.execute('INSERT INTO ui26_source_bindings VALUES(?,?,?,?,?,?)',(*self.scope,'bilibili','17',1,1))
        self.home=get_profile_dir(self.scope[1]);self.home.mkdir(parents=True,exist_ok=True)
        self.home.joinpath('config.yaml').write_text(json.dumps({'model':{'default':'synthetic-selected-session','provider':'openai-compat'},
            'agent':{'max_turns':1},'compression':{'enabled':False},'memory':{'memory_enabled':False}}))
        self.db=SessionDB(self.root/'native.db')
        self.db.create_session('synthetic-analysis','api_server',user_id=self.scope[0],profile_name=self.scope[1],
            session_key='existing-native-session-key',model='synthetic-selected-session')
        self.native=object.__new__(APIServerAdapter);self.native._session_db=self.db
        self.native._model_name='synthetic-global';self.native._last_resolved_model={}
        self.runtime=dict(model='synthetic-loopback',provider='openai-compat',base_url=f'http://127.0.0.1:{self.server.server_port}/v1',
            api_key='synthetic-only',api_mode='chat_completions')
        self.after_wait=[];self.admissions=0
        @contextmanager
        def admitted():
            self.admissions+=1
            if self.after_wait:self.after_wait.pop(0)()
            yield
        self.kwargs=bili_job_factory({'connections':self.connections},preferences=self.prefs,
            identity_provider=lambda:deepcopy(self.identity),account_mid=17,round_path=self.h.source/'bili_round.py',
            scoring_setup=dict(api=self.api,interests_provider=lambda _:['learning evidence'],api_host=self.native,
                session_id='synthetic-analysis',gateway_session_key='existing-native-session-key',configured_profile_home=self.home,
                native_execution_scope=admitted,confirmed_runtime_lock=False,artifact_dir=self.h.artifacts,
                job_id='existing-job-42',capture_id='existing-attempt-7',threshold=7,author_threshold=7,folder_id=99,
                round_runner=self.h.run_process))
        self.assertIsInstance(self.kwargs['scoring'],MimiBiliScoring)
    def tearDown(self):
        self.db.close();self.store.close()
    @contextmanager
    def runtime_scope(self):
        with patch('gateway.run._resolve_runtime_agent_kwargs',side_effect=lambda:dict(self.runtime)), \
             patch.object(self.native,'_resolve_provider_runtime',return_value=dict(self.runtime)):
            yield
    def captured(self):
        port=self.kwargs['runner'].__self__;_,md,_=self.h.run(port)
        return list(self.kwargs['captured_sources'](md))
    def consume(self,source):
        with self.runtime_scope():return self.kwargs['scoring'].consume(source,expected_identity=deepcopy(self.identity))
    def preference(self,value):
        v=self.prefs.get(self.scope[0],self.identity['profile'])['version']
        return self.prefs.save(self.scope[0],self.identity['profile'],{'auto_collect_follow_enabled':value},expected_version=v,request_key=f'v{v}')
    def assert_native(self,result):
        native=result['native'];self.assertEqual(native['session_id'],'synthetic-analysis')
        self.assertEqual(native['model'],'synthetic-selected-session');self.assertEqual(native['tools'],[])
        self.assertTrue(native['message_row_ids']);self.assertEqual(result['rating']['source']['owner'],self.scope[0])
        self.assertEqual(result['rating']['source']['profile_id'],self.scope[1])
        self.assertEqual(self.db.get_session('synthetic-analysis')['user_id'],self.scope[0])
    def test_batch_job_actions_off_analysis_cache_author_grouping(self):
        self.preference(False)
        state=self.root/'job-state';state.mkdir();interests=self.root/'interests.yaml';interests.write_text('core: [learning]\n')
        with self.runtime_scope(),patch.multiple(bili_job,STATE=state,CURSOR=state/'cursor.json',REPORT=self.root/'job-report.md',INTERESTS=interests),redirect_stdout(io.StringIO()) as log:
            self.assertEqual(bili_job.main(**self.kwargs),0)
        (self.root/'job-output.txt').write_text(log.getvalue())
        results=[json.loads(line.split('=',1)[1]) for line in log.getvalue().splitlines() if line.startswith('ui26_rating=')]
        self.assertEqual(len(results),3);self.assertEqual(len(self.requests)-self.start,3)
        self.assertTrue((self.root/'job-report.md').exists())
        sources=list(self.kwargs['captured_sources'](next((self.h.runtime/'digests').glob('round-*.md'))))
        self.assertEqual([s['video']['bvid'] for s in sources if s['author_evidence']],[capture.BV])
        primary=next(s for s in sources if s['video']['bvid']==capture.BV)
        other=next(s for s in sources if s['video']['bvid']=='BV1yy411c7mD')
        self.assertEqual(primary['author_evidence'],[dict(ref=other['source_event_id']+':author-work:transcript',text=other['content'][0]['text'])])
        for result,source in zip(results,sources):
            self.assert_native(result)
            self.assertEqual(result['effects']['collect']['reason'],'disabled')
            self.assertFalse(result['effects']['collect']['allowed'])
            self.assertEqual(result['effects']['follow']['reason'],'disabled' if source['author_evidence'] else 'rating_source_pending')
            self.assertFalse(result['effects']['follow']['allowed'])
            if not source['author_evidence']:self.assertIsNone(result['rating']['author']['score'])
            self.assertEqual(self.consume(source)['reason'],'cached')
        self.assertFalse(any(m=='POST' for m,_ in self.wire));self.assertEqual(len(self.requests)-self.start,3)
        for request in self.requests[self.start:]:self.assertFalse(request.get('tools'));self.assertFalse(request.get('functions'))
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM ui26_preference_effects WHERE consumer='mimi_rating' AND status='succeeded'").fetchone()[0],3)
        OBS.append(dict(case='actual-job-off-batch',models=3,fake_posts=0,core_cached=3,author_known=1))
    def test_readonly_grant_analyzes_and_replay_has_no_writes(self):
        self.grants[self.scope]['bilibili']={'read'}
        for source in self.captured():
            result=self.consume(source);self.assert_native(result)
            self.assertEqual({v['reason'] for v in result['effects'].values()},{'source_permission_denied'})
            self.assertEqual(self.consume(source)['reason'],'cached')
        self.assertEqual(len(self.requests)-self.start,3);self.assertFalse(any(m=='POST' for m,_ in self.wire))
        OBS.append(dict(case='read-only',models=3,fake_posts=0))
    def test_single_work_unknown_author_and_effect_replay(self):
        self.h.batch=False;source=self.captured()[0];self.assertEqual(source['author_evidence'],[])
        first=self.consume(source);self.assert_native(first);self.assertIsNone(first['rating']['author']['score'])
        self.assertEqual(first['effects']['collect']['status'],'succeeded')
        self.assertEqual(first['effects']['follow']['reason'],'rating_source_pending')
        posts=[r for r in self.wire if r[0]=='POST'];self.assertEqual(posts,[('POST','/x/v3/fav/resource/deal')])
        self.assertEqual(self.consume(source)['reason'],'cached');self.assertEqual([r for r in self.wire if r[0]=='POST'],posts)
        self.assertEqual(len(self.requests)-self.start,1)
        OBS.append(dict(case='single-work-effect-replay',models=1,fake_posts=1,author_score=None))
    def test_strict_parser_unknown_analysis_never_retries(self):
        type(self).mode='extra-action';source=self.captured()[0]
        with self.assertRaises(ValueError):self.consume(source)
        result=self.consume(source);self.assertEqual(result['status'],'unknown');self.assertFalse(result['allowed'])
        self.assertEqual(len(self.requests)-self.start,1);self.assertFalse(any(m=='POST' for m,_ in self.wire))
        OBS.append(dict(case='strict-invalid-unknown',models=1,fake_posts=0,retry=False))
    def test_unknown_effect_never_resends(self):
        self.h.batch=False;source=self.captured()[0];self.unknown=True
        with self.assertRaises(TimeoutError):self.consume(source)
        self.unknown=False;result=self.consume(source)
        self.assertEqual(result['reason'],'cached');self.assertEqual(result['effects']['collect']['status'],'unknown')
        self.assertEqual(len(self.requests)-self.start,1);self.assertEqual(len([r for r in self.wire if r[0]=='POST']),1)
        OBS.append(dict(case='unknown-effect',models=1,fake_posts=1,retry=False))
    def test_authority_rechecked_after_admission(self):
        source=self.captured()[0]
        self.after_wait.append(lambda:self.identity.update(principal='foreign-owner'))
        with self.assertRaises(PermissionError):self.consume(source)
        self.identity['principal']=self.scope[0]
        result=self.consume(source);self.assertEqual(result['status'],'unknown')
        self.assertEqual(len(self.requests)-self.start,0);self.assertFalse(any(m=='POST' for m,_ in self.wire))
        OBS.append(dict(case='authority-after-admission',models=0,fake_posts=0,retry=False))

    def test_native_session_key_rotation_refuses_before_model(self):
        source=self.captured()[0]
        def rotate():
            self.db._execute_write(lambda conn:conn.execute("UPDATE sessions SET session_key='foreign-key' WHERE id='synthetic-analysis'"))
        self.after_wait.append(rotate)
        with self.assertRaises(PermissionError):self.consume(source)
        self.assertEqual(len(self.requests)-self.start,0)
        self.assertFalse(any(m=='POST' for m,_ in self.wire))
        self.assertEqual(self.store.conn.execute("SELECT status FROM ui26_preference_effects WHERE consumer='mimi_rating'").fetchone()[0],'unknown')
        OBS.append(dict(case='native-session-rotation',models=0,fake_posts=0))
    def test_native_model_missing_refuses_before_model(self):
        source=self.captured()[0]
        self.after_wait.append(lambda:self.db._execute_write(lambda conn:conn.execute("UPDATE sessions SET model=NULL WHERE id='synthetic-analysis'")))
        with self.assertRaises(ValueError):self.consume(source)
        self.assertEqual(len(self.requests)-self.start,0)
        self.assertFalse(any(m=='POST' for m,_ in self.wire))
        OBS.append(dict(case='native-model-missing',models=0,fake_posts=0))
    def test_current_read_grant_revoked_after_admission(self):
        from adapters.ui26_connections import ConnectionError
        source=self.captured()[0]
        self.after_wait.append(lambda:self.grants[self.scope]['bilibili'].clear())
        with self.assertRaises(ConnectionError):self.consume(source)
        self.assertEqual(len(self.requests)-self.start,0)
        self.assertFalse(any(m=='POST' for m,_ in self.wire))
        OBS.append(dict(case='current-read-grant-revoked',models=0,fake_posts=0))

def main():
    global OUTPUT
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--private-source',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--test',choices=unittest.defaultTestLoader.getTestCaseNames(Combined))
    args=parser.parse_args();OUTPUT=args.output.resolve();OUTPUT.mkdir(parents=True,exist_ok=True,mode=0o700)
    capture.PRIVATE_SOURCE=args.private_source.resolve()
    suite=unittest.TestSuite([Combined(args.test)]) if args.test else unittest.defaultTestLoader.loadTestsFromTestCase(Combined)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    report=dict(status='PASS' if result.wasSuccessful() else 'FAIL',tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),observations=OBS,
        boundary='Actual combined Core/U07/I0 factory/capture/native AIAgent/scorer/job. Synthetic local model and Bili wire; no real provider behavior evidence.')
    (OUTPUT/'summary.json').write_text(json.dumps(report,indent=2)+'\n');return 0 if result.wasSuccessful() else 1
if __name__=='__main__':raise SystemExit(main())
