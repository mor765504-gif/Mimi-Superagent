"""Actual I0 mount-v1 application -> U22 adapter -> actual Core service/temp DB.

Hermes and monitor remote authorities are explicit fixtures; no live claim.
"""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[3]
I0=ROOT.parent/'I0'
sys.path.insert(0,str(I0))
sys.path.insert(0,str(ROOT/'.local/backend/core'))
spec=importlib.util.spec_from_file_location('routine_tests',ROOT/'.local/backend/core/tests/test_ui26_routines_guard.py')
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
from server.app import App, Request
from server.shared.transport import ApiError
spec=importlib.util.spec_from_file_location('u22_feature',ROOT/'server/features/routines_guard/feature.py')
feature=importlib.util.module_from_spec(spec)
spec.loader.exec_module(feature)


def load_client():
    spec=importlib.util.spec_from_file_location('u22_core_client',ROOT/'server/features/routines_guard/core_client.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class ApiTests(unittest.TestCase):
    # Reuse only setup helpers; the independent Core suite keeps all assertions.
    open_store=mod.RoutineTests.open_store
    tearDown=mod.RoutineTests.tearDown
    def setUp(self):
        mod.RoutineTests.setUp(self)
        self.app=App(root=ROOT, services={'routines_guard':self.service})
        self.app.set_auth_provider(lambda request:mod.AUTH)
        feature.register(self.app)

    def api(self, op, body=None, method='POST'):
        return self.app.handle(Request(method,'/api/features/routines_guard/'+op,{}, {},body))

    def test_actual_mount_pause_result_reload_and_auth_spoof(self):
        code,rows=self.api('items',method='GET')
        self.assertEqual(code,200)
        self.assertTrue(rows['items'][0]['enabled'])
        body={'provider':'hermes','job_id':'native-1','mode':'pause','expected_version':0,'request_key':'api-pause','principal':'mallory'}
        code,value=self.api('set_guard',body)
        self.assertEqual(code,200)
        self.assertFalse(value['enabled'])
        self.assertFalse(self.api('items',method='GET')[1]['items'][0]['enabled'])
        self.assertTrue(self.fixture.calls[-1][0].startswith('/api/jobs/'))
        self.app.auth_provider=lambda request:{**mod.AUTH,'principal':'mallory'}
        with self.assertRaises(ApiError) as caught:
            self.api('get',{'provider':'hermes','job_id':'native-1','principal':'alice'})
        self.assertEqual(caught.exception.status,403)

    def test_unbound_service_and_missing_identity_fail_visibly(self):
        self.app.services.clear()
        with self.assertRaises(ApiError) as caught:
            self.api('items',method='GET')
        self.assertEqual(caught.exception.code,'FEATURE_UNAVAILABLE')
        self.app.auth_provider=lambda request:None
        with self.assertRaises(ApiError) as caught:
            self.api('items',method='GET')
        self.assertEqual(caught.exception.status,401)

    def test_quota_exact_existing_monitor_read_and_usage_scope(self):
        calls=[]
        class Monitor:
            def request(self, service, path):
                calls.append((service,path))
                return {'sources':{'quotas':{'stale':True,'items':[{'provider':'codex','remaining_pct':18}]}}}
        self.app.transport=Monitor()
        result=self.api('quota',method='GET')[1]
        self.assertTrue(result['sources']['quotas']['stale'])
        self.assertEqual(calls,[('monitor','/api/status')])
        usage={'attempt_id':'mine','subsystem':'hermes','provider':'codex','requested_model':'sol',
            'response_model':'sol','billing_mode':'subscription','request_id':'r','started_at':self.now.isoformat(),
            'input_tokens':2,'cached_input_tokens':0,'output_tokens':3,'cost_usd':None,'cost_status':'unknown',
            'pricing_version':None,'raw_usage':None}
        self.store.record_usage(usage)
        self.store.record_usage({**usage,'attempt_id':'private-other-owner'})
        self.service.bindings[('hermes','native-1')]['usage_attempt_ids']=['mine']
        ledger=self.api('usage',method='GET')[1]
        self.assertEqual([r['attempt_id'] for r in ledger['items']],['mine'])
        self.assertIsNone(ledger['items'][0]['cost'])
        self.app.auth_provider=lambda request:{**mod.AUTH,'principal':'mallory'}
        with self.assertRaises(ApiError) as caught:
            self.api('quota',method='GET')
        self.assertEqual(caught.exception.status,403)
        self.assertEqual(calls,[('monitor','/api/status')])

    def test_native_jobs_adapter_through_actual_http_transport(self):
        import json
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from server.shared.transport import Transport
        seen=[]
        fixture=self.fixture
        class Handler(BaseHTTPRequestHandler):
            def reply(self):
                seen.append((self.command,self.path))
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(json.dumps(fixture.request(self.path,self.command,{})).encode())
            do_GET=do_POST=reply
            def log_message(self,*args):
                pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            transport=Transport({'hermes':'http://127.0.0.1:'+str(server.server_port)})
            adapter=mod.adapters.HermesJobs(lambda path,**kw:transport.request('hermes',path,**kw))
            self.assertEqual(adapter.list()[0]['id'],'native-1')
            self.assertTrue(adapter.read('native-1')['enabled'])
            adapter.set_enabled('native-1',False)
            self.assertFalse(adapter.read('native-1')['enabled'])
            self.assertIn(('GET','/api/jobs?include_disabled=true'),seen)
            self.assertIn(('POST','/api/jobs/native-1/pause'),seen)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_existing_coreclient_socket_bridge_and_host_identity(self):
        import json
        import socketserver
        from threading import Thread
        from assisthub_core.core_protocol import CoreClient, encode, make_response
        from assisthub_core.ui26_routines import dispatch_host
        module=load_client()
        service=self.service
        auth=mod.AUTH
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                request=json.loads(self.rfile.readline())
                if request['op']!='ui26_routines':
                    raise AssertionError('Unexpected domain')
                result=dispatch_host(service,{'alice-routines':auth},request['args'],privileged=True)
                self.wfile.write(encode(make_response(request['id'],result)))
        socket_path=str(Path(self.tmp.name)/'owner.sock')
        server=socketserver.ThreadingUnixStreamServer(socket_path,Handler)
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            bridge=module.CoreRoutines(CoreClient(socket_path),{'alice':{'selector':'alice-routines',
                **{k:auth[k] for k in ('profile','allowed_sessions','allowed_seats')}}})
            self.assertTrue(bridge.call('list',{},auth)['items'][0]['enabled'])
            result=bridge.call('set_guard',{'provider':'hermes','job_id':'native-1',
                'expected_version':0,'request_key':'ipc','mode':'pause'},auth)
            self.assertFalse(result['enabled'])
            with self.assertRaises(ApiError) as caught:
                bridge.call('list',{}, {**auth,'allowed_sessions':[]})
            self.assertEqual(caught.exception.status,403)
            with self.assertRaises(mod.RoutineError) as caught:
                dispatch_host(service,{'alice-routines':auth},{'selector':'alice-routines','operation':'list','args':{}})
            self.assertEqual(caught.exception.code,'HOST_CHANNEL_REQUIRED')
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

if __name__=='__main__':
    unittest.main()
