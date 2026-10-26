import base64
import json
import threading
import unittest
import urllib.request
from isolated_host import IsolatedHost, Request, AUTH

class ActualMountTests(unittest.TestCase):
    def setUp(self):
        self.host=IsolatedHost(18399)
        self.thread=threading.Thread(target=self.host.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.host.close);self.addCleanup(self.host.server.shutdown)

    def request(self,operation,payload):
        request=urllib.request.Request('http://127.0.0.1:18399/api/features/attachments/'+operation,
            data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(request) as response:return json.load(response)

    def test_actual_http_mount_uploads_original_and_errors_are_truthful(self):
        raw=b'%PDF-1.4\nreal original via I0 HTTP\n%%EOF\n'
        receipt=self.request('upload',dict(session_id='session-a',request_key='mount',
            original_name='mount.pdf',declared_mime='application/pdf',content_base64=base64.b64encode(raw).decode()))
        self.assertEqual(receipt['status'],'registered')
        with urllib.request.urlopen('http://127.0.0.1:18399/api/features/attachments/original?session_id=session-a&request_key=mount') as response:
            self.assertEqual(base64.b64decode(json.load(response)['content_base64']),raw)
        status,error=self.host.app.handle(Request('GET','/api/features/attachments/original',
            {'session_id':['other'],'request_key':['mount']},{}))
        self.assertEqual(status,403);self.assertEqual(error['error']['code'],'session_forbidden')
        status,error=self.host.app.handle(Request('GET','/api/features/attachments/lookup',
            {'session_id':['session-a','session-b'],'request_key':['mount']},{}))
        self.assertEqual(status,400)
        self.host.app.services.clear()
        status,error=self.host.app.handle(Request('GET','/api/features/attachments/policy',{'session_id':['session-a']},{}))
        self.assertEqual(status,503);self.assertEqual(error['error']['code'],'materials_host_unconfigured')

    def test_fixture_mode_does_not_invent_principal_or_authorize_anonymous(self):
        self.host.app.auth_provider=None
        status,error=self.host.app.handle(Request('GET','/api/features/attachments/policy',{'session_id':['session-a']},{}))
        self.assertEqual(status,401)

if __name__=='__main__':unittest.main()
