"""Deadline contracts use deterministic fake model replies and a local drip server."""
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from adapters.share_intake import analyzer

def reply(content='{"proposals": []}'):
    return json.dumps({'id':'local-test','model':'test-model','choices':[{'message':{'content':content}}],
        'usage':{'prompt_tokens':1,'completion_tokens':1}}).encode()

class AnalysisDeadlineTests(unittest.TestCase):
    def analyze(self,chat,deadline,usage=lambda v:None):
        try:return analyzer.analyze(chat,b'# local test','si_0123456789abcdef','0'*64,'2026-10-13',usage,deadline=deadline)
        except TypeError as exc:self.fail('absolute analysis deadline not implemented: '+str(exc))

    def test_first_call_consumes_budget_and_repair_gets_only_remaining_time(self):
        now=[1000.];calls=[];usage=[]
        def post(url,headers,body,timeout):
            calls.append(timeout)
            now[0]+=6 if len(calls)==1 else 1
            return 200,reply('not json' if len(calls)==1 else '{"proposals": []}')
        chat=analyzer.DeepSeekChat('test-key','test-model',post=post)
        with patch('time.monotonic',side_effect=lambda:now[0]):self.analyze(chat,1010,usage.append)
        self.assertEqual(calls,[10,4])
        self.assertEqual(len(usage),2)
        self.assertEqual(chat._timeout_s,90)

    def test_exhausted_budget_never_calls_model(self):
        calls=[]
        chat=analyzer.DeepSeekChat('test-key','test-model',post=lambda *a:calls.append(a))
        with patch('time.monotonic',return_value=1000),self.assertRaises(analyzer.AnalyzerError):
            self.analyze(chat,999)
        self.assertEqual(calls,[])

    def test_concurrent_requests_do_not_mutate_shared_timeout(self):
        calls=[];errors=[];barrier=threading.Barrier(2)
        def post(url,headers,body,timeout):
            calls.append(timeout);barrier.wait(5);return 200,reply()
        chat=analyzer.DeepSeekChat('test-key','test-model',post=post)
        def run(deadline):
            try:self.analyze(chat,deadline)
            except BaseException as exc:errors.append(exc)
        with patch('time.monotonic',return_value=1000):
            threads=[threading.Thread(target=run,args=(value,)) for value in (1002,1007)]
            for t in threads:t.start()
            for t in threads:t.join(6)
        self.assertEqual(errors,[])
        self.assertEqual(sorted(calls),[2,7])
        self.assertEqual(chat._timeout_s,90)

    def test_late_complete_response_records_usage_once_without_repair(self):
        for content in ('{"proposals": []}','not proposal JSON'):
            now=[1000.];calls=[];usage=[]
            def post(*args):calls.append(args);now[0]=1006;return 200,reply(content)
            chat=analyzer.DeepSeekChat('test-key','test-model',post=post)
            with patch('time.monotonic',side_effect=lambda:now[0]),self.assertRaises(analyzer.AnalyzerError):
                self.analyze(chat,1005,usage.append)
            self.assertEqual(len(calls),1)
            self.assertEqual(len(usage),1,'a received provider usage record was lost')
            self.assertEqual(usage[0]['input_tokens'],1)

    def test_invalid_envelope_with_available_usage_still_records_once_and_redacts_body(self):
        usage=[]
        raw=json.dumps({'id':'local-test','model':'test-model','usage':{'prompt_tokens':7,'completion_tokens':2},
            'private':'RESPONSE-SECRET','choices':[]}).encode()
        chat=analyzer.DeepSeekChat('test-key','test-model',post=lambda *a:(200,raw))
        with self.assertRaises(analyzer.AnalyzerError) as got:
            self.analyze(chat,time.monotonic()+10,usage.append)
        self.assertEqual(len(usage),1)
        self.assertEqual(usage[0]['input_tokens'],7)
        self.assertNotIn('RESPONSE-SECRET',str(got.exception))

    def test_late_injected_chat_usage_is_recorded_before_deadline_refusal(self):
        now=[1000.];usage=[]
        class Chat:
            def complete(self,messages):now[0]=1006;return '{"proposals": []}',{'attempt_id':'local-late'}
        with patch('time.monotonic',side_effect=lambda:now[0]),self.assertRaises(analyzer.AnalyzerError):
            self.analyze(Chat(),1005,usage.append)
        self.assertEqual(usage,[{'attempt_id':'local-late'}])

    def test_native_post_reader_late_json_retains_private_usage_for_accounting(self):
        now=[1000.];usage=[]
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read1(self,n):now[0]=1006;return reply()
        chat=analyzer.DeepSeekChat('test-key','test-model')
        with patch('time.monotonic',side_effect=lambda:now[0]),\
             patch.object(analyzer,'_deadline_open',return_value=Response()),\
             self.assertRaises(analyzer.AnalyzerError) as got:
            self.analyze(chat,1005,usage.append)
        self.assertEqual(len(usage),1)
        self.assertEqual(usage[0]['input_tokens'],1)
        self.assertEqual(str(got.exception),'analysis_deadline')

    def test_loop_top_deadline_after_complete_json_keeps_usage_once(self):
        phase=[0];usage=[]
        def clock():
            if phase[0]==0:return 1000
            if phase[0]==1:phase[0]=2;return 1004
            return 1006
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read1(self,n):phase[0]=1;return reply()
        chat=analyzer.DeepSeekChat('test-key','test-model')
        with patch('time.monotonic',side_effect=clock),patch.object(analyzer,'_deadline_open',return_value=Response()),\
             self.assertRaises(analyzer.AnalyzerError):self.analyze(chat,1005,usage.append)
        self.assertEqual(len(usage),1)

    def test_reader_failure_after_json_preserves_only_complete_parseable_usage(self):
        for complete in (True,False):
            usage=[]
            class Response:
                status=200;reads=0
                def __enter__(self):return self
                def __exit__(self,*a):pass
                def read1(self,n):
                    self.reads+=1
                    if self.reads==1:return reply() if complete else reply()[:20]
                    raise OSError('RESPONSE-SECRET')
            chat=analyzer.DeepSeekChat('test-key','test-model')
            with patch.object(analyzer,'_deadline_open',return_value=Response()),\
                 self.assertRaises(analyzer.AnalyzerError) as got:self.analyze(chat,time.monotonic()+10,usage.append)
            self.assertEqual(len(usage),1 if complete else 0)
            self.assertNotIn('RESPONSE-SECRET',str(got.exception))

    def test_socket_body_drips_cannot_extend_absolute_deadline(self):
        self.drip('body')

    def test_socket_header_drips_cannot_extend_absolute_deadline(self):
        self.drip('headers')

    def drip(self,mode):
        stopped=threading.Event()
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length','0')))
                if mode=='headers':
                    try:
                        for byte in b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n':
                            if stopped.wait(.03):break
                            self.connection.sendall(bytes([byte]))
                    except OSError:pass
                    return
                self.send_response(200);self.send_header('Content-Length','100');self.end_headers()
                try:
                    for _ in range(100):
                        if stopped.wait(.03):break
                        self.wfile.write(b'x');self.wfile.flush()
                except OSError:pass
            def log_message(self,*a):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        start=time.monotonic()
        try:
            try:
                with self.assertRaises(analyzer.AnalyzerError):
                    analyzer.urllib_post('http://127.0.0.1:%d/'%server.server_port,{},b'test',1,deadline=start+.2)
            except TypeError as exc:self.fail('bounded production post reader missing: '+str(exc))
            self.assertLess(time.monotonic()-start,1)
        finally:stopped.set();server.shutdown();server.server_close();thread.join(2)

class ReaderEOFBoundaryTests(unittest.TestCase):
    def test_deadline_crossing_inside_eof_or_closed_is_refused(self):
        for mode in ('eof','closed'):
            now=[1000.]
            class Response:
                status=200
                def isclosed(self):
                    if mode=='closed':now[0]=1006;return True
                    return False
                def read1(self,n):now[0]=1006;return b''
            with self.subTest(mode=mode),patch('time.monotonic',side_effect=lambda:now[0]),\
                 self.assertRaisesRegex(analyzer.AnalyzerError,'analysis_deadline'):
                analyzer._read_response(Response(),1005)
    def test_premature_content_length_eof_is_not_a_successful_partial_200(self):
        class Response:
            status=200;length=3
            def read1(self,n):return b''
        with self.assertRaisesRegex(analyzer.AnalyzerError,'analysis_response_incomplete'):
            analyzer._read_response(Response(),time.monotonic()+10)
    def test_complete_json_before_late_eof_keeps_usage_exactly_once(self):
        for full in (True,False):
            now=[1000.];usage=[]
            class Response:
                status=200;reads=0
                def __enter__(self):return self
                def __exit__(self,*a):pass
                def read1(self,n):
                    self.reads+=1
                    if self.reads==1:return reply() if full else reply()[:20]
                    now[0]=1006;return b''
            chat=analyzer.DeepSeekChat('test-key','test-model')
            with patch('time.monotonic',side_effect=lambda:now[0]),patch.object(analyzer,'_deadline_open',return_value=Response()),\
                 self.assertRaises(analyzer.AnalyzerError):
                analyzer.analyze(chat,b'# local test','si_0123456789abcdef','0'*64,'2026-10-13',usage.append,deadline=1005)
            self.assertEqual(len(usage),1 if full else 0)
