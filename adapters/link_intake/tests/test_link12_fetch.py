"""Capture ownership and bounded POST preserve original bytes and policy ports."""
import io
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from datetime import datetime, timedelta, timezone
from adapters.link_intake.contracts import Candidate
from adapters.link_intake.fetch import SecureFetcher, FetchError, PinnedHTTPTransport, VerifiedStage


class WireResponse:
    def __init__(self,raw,status=200,headers=None):
        self.status=status;self.headers=headers or {'content-length':str(len(raw)),'content-type':'text/plain'}
        self.raw=io.BytesIO(raw);self.closed=False
    def read(self,size):return self.raw.read(size)
    def close(self):self.closed=True


class WireTransport:
    def __init__(self,response):self.response=response;self.calls=[]
    def open(self,*args):self.calls.append(('GET',args));return self.response
    def open_post(self,url,addresses,*,body,content_type,deadline):
        self.calls.append(('POST',url,addresses,body,content_type,deadline));return self.response


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/tmp');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.now=datetime(2026,10,13,tzinfo=timezone.utc)
        self.candidate=Candidate('wire','text','text/plain','wire.txt','locator:wire',
            (self.now+timedelta(minutes=10)).isoformat())
        self.url='https://gemini.google.com/_/BardChatUi/data/batchexecute'
    def fetcher(self,raw=b")]}'\n\n17\n[[\"wire\"]]\n",**kwargs):
        self.transport=WireTransport(WireResponse(raw))
        return SecureFetcher(self.root,resolver=lambda *a:('93.184.216.34',),
            transport=self.transport,clock=lambda:self.now,**kwargs)

    def test_exact_capture_is_consumed_without_a_second_request(self):
        f=self.fetcher();stage=f.fetch(self.candidate,self.url)
        f.bind_capture(self.candidate,self.url,stage)
        self.assertEqual(f.fetch(self.candidate,self.url),stage)
        self.assertEqual(len(self.transport.calls),1)
        f.discard_captures()
        self.assertTrue((self.root/stage.name).exists())  # service owns claimed stage

    def test_native_http_adapter_eof_does_not_touch_a_closed_socket(self):
        import time,errno
        from unittest.mock import patch,MagicMock
        from adapters.link_intake.tests.test_fetch import _PinnedSocket
        class Sock(_PinnedSocket):
            fd_closed=False
            def makefile(inner,mode):
                class Held(io.BytesIO):
                    def close(stream):inner.fd_closed=True;super().close()
                return Held(inner.raw)
            def settimeout(inner,timeout):
                if inner.fd_closed:raise OSError(errno.EBADF,'closed descriptor')
        sock=Sock(content=b'actual body');context=MagicMock();context.wrap_socket.return_value=sock
        f=SecureFetcher(self.root,resolver=lambda *a:('93.184.216.34',),clock=lambda:self.now,deadline=time.monotonic()+10)
        with patch('adapters.link_intake.fetch.socket.create_connection',return_value=sock),\
             patch('adapters.link_intake.fetch.ssl.create_default_context',return_value=context):
            try:stage=f.fetch(self.candidate,'https://example.org/wire')
            except FetchError as exc:self.fail('response EOF must not become download failure: '+str(exc))
        self.assertEqual((self.root/stage.name).read_bytes(),b'actual body')

    def test_capture_cannot_change_url_candidate_or_expiry(self):
        f=self.fetcher();stage=f.fetch(self.candidate,self.url);f.bind_capture(self.candidate,self.url,stage)
        for candidate,url in ((replace(self.candidate,original_name='changed.txt'),self.url),
                              (self.candidate,self.url+'?changed=1')):
            with self.assertRaisesRegex(FetchError,'capture_binding_mismatch'):f.fetch(candidate,url)
        self.now+=timedelta(minutes=11)
        with self.assertRaisesRegex(FetchError,'candidate_expired'):f.fetch(self.candidate,self.url)
        f.discard_captures();self.assertFalse((self.root/stage.name).exists())

    def test_tampered_capture_never_returns_original_or_unlinks_unknown_path(self):
        f=self.fetcher();stage=f.fetch(self.candidate,self.url);f.bind_capture(self.candidate,self.url,stage)
        (self.root/stage.name).write_bytes(b'tampered')
        with self.assertRaises(FetchError):f.fetch(self.candidate,self.url)
        f.discard_captures();self.assertTrue((self.root/stage.name).exists())

    def test_public_post_retains_exact_xssi_wire_bytes(self):
        raw=b")]}'\n\n17\n[[\"wire\"]]\n"
        f=self.fetcher(raw)
        self.assertTrue(callable(getattr(f,'post',None)),'guarded POST missing')
        stage=f.post(self.candidate,self.url,b'f.req=%5B%5D')
        self.assertEqual((self.root/stage.name).read_bytes(),raw)
        self.assertEqual(self.transport.calls[0][0],'POST')
        f.bind_capture(self.candidate,self.url,stage)
        self.assertEqual(f.fetch(self.candidate,self.url),stage)
        self.assertEqual(len(self.transport.calls),1)

    def test_post_redirect_refuses_replay_and_cleans_staging(self):
        f=self.fetcher();self.transport.response=WireResponse(b'',302,{'location':'https://127.0.0.1/secret'})
        self.assertTrue(callable(getattr(f,'post',None)),'guarded POST missing')
        with self.assertRaisesRegex(FetchError,'post_redirect_refused'):
            f.post(self.candidate,self.url,b'f.req=%5B%5D')
        self.assertEqual(list(self.root.iterdir()),[])
        self.assertEqual(len(self.transport.calls),1)

    def test_custom_get_policy_cannot_inherit_native_post_to_bypass_it(self):
        class Guarded(PinnedHTTPTransport):
            def open(self,*a,**kw):raise AssertionError('GET-only policy')
        f=self.fetcher();f.transport=Guarded()
        self.assertTrue(callable(getattr(f,'post',None)),'guarded POST missing')
        with self.assertRaisesRegex(FetchError,'post_transport_required'):
            f.post(self.candidate,self.url,b'f.req=%5B%5D')

class EffectiveUrlTests(CaptureTests):
    allowed=frozenset(('share.gemini.google','g.co','gemini.google.com'))
    def redirect_fetcher(self,steps,**kw):
        class Steps:
            def __init__(self):self.calls=[];self.responses=list(steps)
            def open(self,url,addresses):
                self.calls.append(url);return self.responses.pop(0)
        transport=Steps();self.dns=[]
        def resolve(host,port):self.dns.append(host);return ('93.184.216.34',)
        f=SecureFetcher(self.root,resolver=resolve,transport=transport,clock=lambda:self.now,**kw)
        return f,transport
    def supported(self):
        self.assertIn('effective_url',VerifiedStage.__dataclass_fields__,'private effective URL port missing')

    def test_private_effective_url_follows_allowed_hosts_and_old_call_still_works(self):
        self.supported()
        f,t=self.redirect_fetcher([WireResponse(b'',302,{'location':'https://gemini.google.com/share/public123'}),WireResponse(b'public wire')])
        stage=f.fetch(self.candidate,'https://share.gemini.google/short123',allowed_hosts=self.allowed)
        self.assertEqual(stage.effective_url,'https://gemini.google.com/share/public123')
        self.assertEqual(self.dns,['share.gemini.google','gemini.google.com'])
        f.discard(stage)
        f,t=self.redirect_fetcher([WireResponse(b'legacy')])
        self.assertEqual(f.fetch(self.candidate,self.url).bytes,6)

    def test_first_hop_outside_exact_allowlist_never_resolves_or_opens(self):
        self.supported()
        for url in ('https://evil.example/short','https://share.gemini.google.evil.example/short','https://127.0.0.1/short'):
            f,t=self.redirect_fetcher([])
            with self.subTest(url=url),self.assertRaisesRegex(FetchError,'redirect_host_refused'):
                f.fetch(self.candidate,url,allowed_hosts=self.allowed)
            self.assertEqual((self.dns,t.calls),([],[]))

    def test_later_outside_host_is_closed_and_never_resolved_or_opened(self):
        self.supported()
        for url in ('https://evil.example/share/x','https://gemini.google.com.evil.example/share/x','https://10.0.0.1/x'):
            redirect=WireResponse(b'',302,{'location':url})
            f,t=self.redirect_fetcher([redirect])
            with self.subTest(url=url),self.assertRaisesRegex(FetchError,'redirect_host_refused'):
                f.fetch(self.candidate,'https://share.gemini.google/short',allowed_hosts=self.allowed)
            self.assertTrue(redirect.closed)
            self.assertEqual(self.dns,['share.gemini.google'])
            self.assertEqual(len(t.calls),1)

    def test_allowed_host_private_dns_loop_deadline_and_downgrade_are_rejected(self):
        import time
        self.supported()
        f,t=self.redirect_fetcher([]);f.resolver=lambda *a:('127.0.0.1',)
        with self.assertRaisesRegex(FetchError,'unsafe_address'):
            f.fetch(self.candidate,'https://share.gemini.google/short',allowed_hosts=self.allowed)
        self.assertEqual(t.calls,[])
        f,t=self.redirect_fetcher([WireResponse(b'',302,{'location':'https://share.gemini.google/short'}) for _ in range(3)],max_redirects=2)
        with self.assertRaisesRegex(FetchError,'redirect_limit'):
            f.fetch(self.candidate,'https://share.gemini.google/short',allowed_hosts=self.allowed)
        self.assertEqual(len(t.calls),3)
        f,t=self.redirect_fetcher([],deadline=time.monotonic()-1)
        with self.assertRaisesRegex(FetchError,'request_deadline'):
            f.fetch(self.candidate,'https://share.gemini.google/short',allowed_hosts=self.allowed)
        self.assertEqual((self.dns,t.calls),([],[]))
        f,t=self.redirect_fetcher([WireResponse(b'',302,{'location':'http://gemini.google.com/share/public123'})])
        with self.assertRaisesRegex(FetchError,'redirect_downgrade'):
            f.fetch(self.candidate,'https://share.gemini.google/short',allowed_hosts=self.allowed)

