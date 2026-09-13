import os,unittest,urllib.request,urllib.error
from unittest.mock import patch,Mock
from ai_transport import ModelOpener,NoRedirect,ExplicitConnectProxy

class AIEgress(unittest.TestCase):
 def test_required_proxy_missing_fails_closed(self):
  with patch.dict(os.environ,{'ASSISTHUB_AI_PROXY_REQUIRED':'true'},clear=True):
   with self.assertRaisesRegex(RuntimeError,'required_ai_proxy_missing'):ModelOpener()
 def test_explicit_proxy_used(self):
  with patch.dict(os.environ,{'ASSISTHUB_AI_PROXY_URL':'http://u:p@proxy.test:8080','ASSISTHUB_AI_PROXY_REQUIRED':'true'},clear=True):
   with patch('urllib.request.build_opener') as build:
    opener=ModelOpener()
    self.assertEqual(build.call_args.args[0].proxies,{'https':'http://u:p@proxy.test:8080'})
    opener.open('https://api.openai.com/v1/responses')
    build.return_value.open.assert_called_once()
 def test_proxy_error_never_direct_fallback(self):
  with patch.dict(os.environ,{'ASSISTHUB_AI_PROXY_URL':'http://proxy.test:8080'},clear=True):
   with patch('urllib.request.build_opener') as build:
    build.return_value.open.side_effect=urllib.error.URLError('proxy unavailable')
    with self.assertRaises(urllib.error.URLError):ModelOpener().open('https://api.openai.com/v1/responses')
    build.assert_called_once();build.return_value.open.assert_called_once()
 def test_rejects_other_hosts_http_and_nonstandard_ports(self):
  with patch.dict(os.environ,{},clear=True):
   opener=ModelOpener()
   for url in ('http://api.openai.com/v1/responses','https://other.test/','https://api.openai.com:444/'):
    with self.assertRaisesRegex(RuntimeError,'ai_destination_not_allowed'):opener.open(url)
 def test_ambient_proxy_not_used(self):
  with patch.dict(os.environ,{'HTTPS_PROXY':'http://unexpected.test:8080'},clear=True):
   with patch('urllib.request.build_opener') as build:
    ModelOpener();self.assertEqual(build.call_args.args[0].proxies,{})
 def test_no_proxy_cannot_bypass_selected_egress(self):
  with patch.dict(os.environ,{'NO_PROXY':'*'},clear=True):
   req=urllib.request.Request('https://api.openai.com/v1/models')
   handler=ExplicitConnectProxy({'https':'http://user:password@proxy.test:8080'})
   handler.proxy_open(req,'http://user:password@proxy.test:8080','https')
   self.assertEqual(req.host,'proxy.test:8080')
   self.assertEqual(req._tunnel_host,'api.openai.com')
   self.assertTrue(req.has_header('Proxy-authorization'))
 def test_redirects_disabled(self):
  self.assertIsNone(NoRedirect().redirect_request(None,None,None,None,None,None,None))

if __name__=='__main__':unittest.main()
