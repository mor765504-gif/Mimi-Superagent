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
