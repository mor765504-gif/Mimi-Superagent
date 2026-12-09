import asyncio
import importlib.util
import socket
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class Response:
    def __init__(self,body=b'hello',status=200,headers=None,peer='8.8.8.8'):
        self.body=body; self.status=status; self.headers=headers or {'content-length':str(len(body))}; self.peer_ip=peer; self.closed=False
    def read(self,n,*,deadline):
        b=self.body[:n]; self.body=self.body[n:]; return b
    def close(self): self.closed=True


class Transport:
    def __init__(self,response): self.response=response; self.calls=[]
    def open(self,url,**kwargs): self.calls.append((url,kwargs)); return self.response


class HTTPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.p34_host.http'), 'bounded host HTTP is missing')
        for p in (patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')),
                  patch.object(socket,'getaddrinfo',side_effect=AssertionError('DNS forbidden'))):
            p.start(); self.addCleanup(p.stop)
    def make(self,response=None,resolver=None):
        from adapters.p34_host.http import PublicHTTP
        transport=Transport(response or Response())
        return PublicHTTP(transport=transport,resolver=resolver or (lambda *a,**kw:['8.8.8.8'])),transport
    async def test_private_mixed_dns_and_redirect_block_before_follow(self):
        for ips in (['127.0.0.1'],['8.8.8.8','10.0.0.2'],['::ffff:8.8.8.8']):
            http,t=self.make(resolver=lambda *a,**kw:ips)
            with self.assertRaises(ValueError): http.bytes('https://public.example/x')
            self.assertEqual(t.calls,[])
        http,t=self.make(Response(status=302,headers={'location':'https://127.0.0.1/x'}))
        with self.assertRaises(ValueError): http.bytes('https://public.example/x')
        self.assertEqual(len(t.calls),1); self.assertTrue(t.response.closed)
    async def test_peer_byte_time_encoding_and_framing_bounds(self):
        for response in (Response(b'toolong'),Response(peer='1.1.1.1'),Response(b'x',headers={'content-length':'8'}),
                         Response(headers={'content-encoding':'gzip'})):
            http,t=self.make(response)
            with self.assertRaises(ValueError): http.bytes('https://public.example/x',max_bytes=4)
            self.assertTrue(t.response.closed)
        http,t=self.make(resolver=lambda *a,**kw: (time.sleep(.02) or ['8.8.8.8']))
        with self.assertRaises((ValueError,TimeoutError)): http.bytes('https://public.example/x',timeout_s=.001)
        self.assertEqual(t.calls,[])
    async def test_public_text_and_github_metadata_get_only(self):
        from adapters.p34_host.http import PublicTextPort, GitHubHTTP, MetadataHTTP
        h,t=self.make(Response(b'<h1>Title</h1><script>secret</script><p>Body</p>',headers={'content-type':'text/html'}))
        r=await PublicTextPort(h).fetch_public_text('https://public.example/x',max_bytes=200,timeout_s=1)
        self.assertIn('Body',r['text']); self.assertNotIn('secret',r['text'])
        h,t=self.make(Response(b'{"private": false}'))
        g=GitHubHTTP(h).get('https://api.github.com/repos/a/b',headers={'Accept':'application/json'},timeout_s=1,max_bytes=100)
        self.assertEqual(g.body,{'private':False})
        with self.assertRaises(ValueError): GitHubHTTP(h).get('https://other.example/x',headers={},timeout_s=1,max_bytes=100)
        with self.assertRaises(ValueError): GitHubHTTP(h).get('https://api.github.com/x',headers={'Authorization':'secret'},timeout_s=1,max_bytes=100)
        self.assertFalse(hasattr(h,'post'))
