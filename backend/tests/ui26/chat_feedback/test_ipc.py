"""Actual CoreClient serialization + U25 host dispatcher, temporary UNIX socket.
Shared Core daemon registration is NOT supplied or accepted by this test.
"""
import importlib.util
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[5]
I0 = ROOT.parent / 'I0'
sys.dont_write_bytecode = True
sys.path.insert(0,str(ROOT / '.local/backend/core'))
sys.path.insert(0,str(I0))
from assisthub_core.core_protocol import CoreClient, make_response, encode
from assisthub_core.chat_feedback import ChatFeedbackService, ChatFeedbackHost, HermesMessageAuthorizer
from assisthub_core.store import Store
from server.shared.transport import ApiError
spec = importlib.util.spec_from_file_location('u25_ipc_client',ROOT / 'server/features/chat_feedback/core_client.py')
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
AUTH=dict(authenticated=True,principal='alice',profile='default',allowed_sessions=['s-a'],allowed_seats=[])


class History:
    def request(self, service, path):
        return {'session_id':'s-a','data':[{'id':71,'session_id':'s-a','role':'assistant'}]}


class IPCTests(unittest.TestCase):
    def test_real_client_host_dispatch_persistence_and_trusted_selector(self):
        with tempfile.TemporaryDirectory(prefix='u25-') as directory:
            root=Path(directory)
            with Store(root/'core.db',root/'blobs') as store:
                store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_chat_feedback.sql').read_text())
                identities={'trusted-alice':AUTH}
                host=ChatFeedbackHost(ChatFeedbackService(store,HermesMessageAuthorizer(History())),identities.get)
                path=str(root/'core.sock')
                listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
                listener.bind(path);listener.listen(4);listener.settimeout(2)
                seen=[]; failures=[]
                def serve():
                    try:
                        for _ in range(5):
                            conn,_=listener.accept()
                            with conn:
                                stream=conn.makefile('rb')
                                request=json.loads(stream.readline());seen.append(request)
                                self.assertEqual(request['op'],'ui26_chat_feedback')
                                conn.sendall(encode(make_response(request['id'],result=host.call(request['args']))))
                    except BaseException as exc: failures.append(exc)
                thread=threading.Thread(target=serve,daemon=True);thread.start()
                try:
                    proxy=module.CoreChatFeedback(CoreClient(path),{('alice','default'):'trusted-alice'})
                    first=proxy.set_chat_feedback(AUTH,'s-a','71','up','retry',0)
                    self.assertTrue(first['applied'])
                    self.assertTrue(proxy.set_chat_feedback(AUTH,'s-a','71','up','retry',0)['replayed'])
                    self.assertEqual(proxy.get_chat_feedback(AUTH,'s-a',['71'])['feedback'][0]['rating'],'up')
                    self.assertTrue(proxy.get_chat_feedback_request(AUTH,'s-a','71','retry')['known'])
                    # Core re-resolves revoked grants despite stale lab host facts.
                    identities['trusted-alice']=dict(AUTH,allowed_sessions=[])
                    with self.assertRaises(ApiError) as error:
                        proxy.set_chat_feedback(AUTH,'s-a','71','up','retry',0)
                    self.assertEqual(error.exception.status,403)
                    thread.join(3)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(failures,[])
                    self.assertNotIn('principal',json.dumps(seen))
                    self.assertNotIn('allowed_sessions',json.dumps(seen))
                    invalid=host.call({'selector':'trusted-alice','operation':'set_chat_feedback','args':dict(identity=AUTH)})
                    self.assertEqual(invalid['feedback_error']['code'],'invalid_feedback_arguments')
                finally:
                    listener.close()


if __name__=='__main__': unittest.main()
