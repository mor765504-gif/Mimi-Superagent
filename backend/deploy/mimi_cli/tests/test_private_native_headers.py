import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace as S

FRONTEND=Path(__file__).resolve().parents[4]/'frontend'
sys.path.insert(0,str(FRONTEND))
from server.features.target_role.hermes import HermesClient
from server.shared.ui26_host import create_application
from server.shared.transport import ApiError
from assisthub_core.server import CoreServer
from assisthub_core.tools.authority import HostIdentity

class HeaderTests(unittest.TestCase):
 def test_host_revalidates_identity_and_copies_private_headers_per_request(self):
  with tempfile.TemporaryDirectory(prefix='private-header-',dir='/private/tmp' if sys.platform=='darwin' else None) as d:
   root=Path(d)
   with CoreServer(root/'db',root/'blobs',root/'s',service_scopes={},memory_authority_path=root/'memory') as core:
    identity=HostIdentity('alice','default','account','shared',1)
    ref=core.tool_authority.register(current=lambda:identity,permits=lambda *_:True)
    facts={'authenticated':True,'principal':'alice','profile':'default'}
    client=HermesClient('http://localhost:9999',{'Authorization':'native-token'})
    app=create_application(core.services,root=FRONTEND,identity_for=lambda _:dict(facts),verify_session=lambda _:'sel',
       native_for=lambda _:client,selectors={('alice','default'):'sel'},
       target_role={'native_invocation_audience':'ui26-native'},
       tool_bindings={('alice','default'):(core.tool_authority,ref)})
    factory=app.services['target_role']['hermes_for']
    first=factory(dict(facts));second=factory(dict(facts))
    self.assertIsNot(first,second);self.assertIsNot(first,client)
    self.assertEqual(client.headers,{'Authorization':'native-token'})
    self.assertEqual(first.headers['X-AssistHub-Invocation'],ref)
    first.headers['X-AssistHub-Invocation']='local-mutation'
    self.assertEqual(second.headers['X-AssistHub-Invocation'],ref)
    facts['principal']='bob'
    with self.assertRaises(ApiError):factory({'authenticated':True,'principal':'alice','profile':'default'})
    self.assertEqual(client.headers,{'Authorization':'native-token'})
 def test_header_injection_rejects_newlines_and_does_not_change_model_body(self):
  client=HermesClient('http://localhost:9999')
  with self.assertRaises(ValueError):client.with_invocation('ref\r\nInjected: yes','audience')
  captured=[]
  class Response:
   def read(self,*_):return b'{}'
   def close(self):pass
  client.opener=S(open=lambda request,**kwargs:captured.append(request) or Response())
  bound=client.with_invocation('private-ref','private-audience')
  body={'message':'hello','author':{'id':'user'}}
  bound.open('POST','/api/sessions/s/chat',body)
  self.assertEqual(json.loads(captured[0].data),body)
  self.assertNotIn('private-ref',captured[0].data.decode())
  self.assertEqual(client.headers,{})
if __name__=='__main__':unittest.main()
