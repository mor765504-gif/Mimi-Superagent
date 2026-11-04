import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
import pytest
from deploy.mimi_cli.ui26_profile_transport import ProfileTransport, HEADER, decode_envelope


def test_final_wire_actual_http():
    observed=[]; mode=['normal']
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            observed.append((self.path,self.rfile.read(int(self.headers['Content-Length'])),decode_envelope(self.headers[HEADER]),self.headers['Authorization']))
            if mode[0]=='disconnect':
                self.connection.close();return
            if mode[0]=='redirect':
                self.send_response(302);self.send_header('Location','/elsewhere');self.end_headers();return
            self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(b'{"data":"native"}')
    server=HTTPServer(('127.0.0.1',0),Handler)
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    try:
        client=SimpleNamespace(base_url='http://127.0.0.1:'+str(server.server_port),headers={'Authorization':'Bearer synthetic'},timeout=2)
        transport=ProfileTransport({'default':client});body=b'{ "message" : "unaltered bytes" }';envelope={'claims':{'fixture':'only'},'signature':'synthetic'}
        assert transport(profile='default',method='POST',path='/api/sessions/test/chat',body=body,stream=False,envelope=envelope)=={'data':'native'}
        assert observed==[('/p/default/api/sessions/test/chat',body,envelope,'Bearer synthetic')]
        assert client.headers=={'Authorization':'Bearer synthetic'}
        from deploy.mimi_cli.ui26_profile_transport import NativeTransportError
        mode[0]='redirect'
        with pytest.raises(NativeTransportError,match='NATIVE_REQUEST_REJECTED'):
            transport(profile='default',method='POST',path='/api/sessions/test/chat',body=body,stream=False,envelope=envelope)
        assert len(observed)==2
        mode[0]='disconnect'
        with pytest.raises(NativeTransportError,match='NATIVE_OUTCOME_UNKNOWN'):
            transport(profile='default',method='POST',path='/api/sessions/test/chat',body=body,stream=False,envelope=envelope)
        assert len(observed)==3  # exactly one attempt for an ambiguous HTTP outcome
    finally:
        server.shutdown();server.server_close();worker.join()
