"""Synthetic SSR grammar, local wire HTTP and actual Core; no platform login."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from adapters.link_intake.providers.xiaohongshu import XiaohongshuProvider
from adapters.link_intake.contracts import Candidate, LinkResolution
from adapters.link_intake.errors import ProviderResolutionError
from adapters.link_intake.fetch import SecureFetcher, FetchError, _Response
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import ProviderRegistry, LinkIntakeService
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient

FIXTURES = Path(__file__).parent / 'fixtures' / 'xiaohongshu'
ID = '6411cf99000000001300b6d9'
OTHER = '674051740000000007027a15'
URL = 'https://www.xiaohongshu.com/explore/' + ID
PUBLIC_IP = '93.184.216.34'


def fixture(name):
    return (FIXTURES / name).read_bytes()


def state_page(note=None, key=ID, extra=None):
    note = {'title': 'Changed content', 'desc': 'Readable note', 'type': 'normal'} if note is None else note
    state = {'note': {'noteDetailMap': {key: {'note': note}}}}
    if extra: state.update(extra)
    return ('<!doctype html><html><head></head><body><script>window.__INITIAL_STATE__='
            + json.dumps(state, ensure_ascii=False) + ';</script></body></html>').encode()


class WireTransport:
    """Trusted TEST ONLY mapping, downstream of real SecureFetcher public checks."""
    def __init__(self, wire):
        self.wire = wire
        self.calls = []
    def open(self, url, addresses):
        if addresses != (PUBLIC_IP,): raise AssertionError('unchecked address')
        self.calls.append((url, addresses))
        connection = http.client.HTTPConnection('127.0.0.1', self.wire.server_port, timeout=3)
        connection.request('GET', '/fixture', headers={'Connection': 'close'})
        return _Response(connection.getresponse(), connection)


class XiaohongshuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=tempfile.gettempdir())
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / 's'
        self.stage.mkdir(mode=0o700)
        self.now = datetime(2026, 10, 9, tzinfo=timezone.utc)
        self.clock = lambda: self.now
        self.binding = HostBinding('synthetic-owner', 'synthetic-task', 'synthetic-selector')
        self.locators = EphemeralLocators(self.binding, clock=self.clock)
        self.queue_rows = []
        self.headers = []
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(inner):
                owner.headers.append(dict(inner.headers))
                if not owner.queue_rows:
                    inner.send_error(500)
                    return
                body, status, media, headers = owner.queue_rows.pop(0)
                inner.send_response(status)
                inner.send_header('Content-Length', str(len(body)))
                if media is not None: inner.send_header('Content-Type', media)
                for key, value in headers.items(): inner.send_header(key, value)
                inner.end_headers()
                inner.wfile.write(body)
            def log_message(inner, *args): pass
        self.wire = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=self.wire.serve_forever, daemon=True)
        thread.start()
        def stop_wire():
            self.wire.shutdown(); self.wire.server_close(); thread.join(3)
        self.addCleanup(stop_wire)
        self.transport = WireTransport(self.wire)
        self.fetcher = SecureFetcher(self.stage, resolver=lambda h,p: (PUBLIC_IP,),
                                     transport=self.transport, clock=self.clock)
        self.provider = XiaohongshuProvider(fetcher=self.fetcher, locators=self.locators, clock=self.clock)
        self.grant = True
        self.actions = []
        self.revoke_on = None
        class Authority:
            def authorize(inner, selector, **kw):
                owner.actions.append(kw['action'])
                if owner.revoke_on == (kw['action'], owner.actions.count(kw['action'])):
                    owner.grant = False
                return owner.grant
        class Records:
            def find(inner, *args): return None
            def resolve(inner, *args): return None
        env = patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage)})
        env.start(); self.addCleanup(env.stop)
        # Short relative AF_UNIX names stay physically in the private task root.
        previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        self.core = CoreServer(self.root/'db', self.root/'blobs', './p',
                               host_socket_path='./h', service_scopes={})
        self.core.start(); self.addCleanup(self.core.stop)
        self.client = CoreClient('./h')
        self.retention = Retention(self.root/'retained', Authority(), existing_records=Records())
        self.registry = ProviderRegistry({'xiaohongshu': self.provider})
        self.service = LinkIntakeService(self.registry, self.fetcher, self.client, self.retention,
                                        self.binding, self.locators, clock=self.clock)

    def queue(self, body=None, status=200, media='text/html; charset=utf-8', headers=None):
        self.queue_rows.append((fixture('public.html') if body is None else body, status, media, headers or {}))

    def resolution(self, body=None, url=URL):
        self.queue(body)
        receipt = self.service.resolve(url)
        self.assertEqual(receipt.status, 'ok', receipt.reason)
        self.assertIsNone(receipt.original)
        self.assertFalse(list(self.stage.iterdir()))
        return receipt.result

    def failed(self, receipt, status, reason):
        self.assertEqual((receipt.status, receipt.reason), (status, reason))
        self.assertIsNone(receipt.result); self.assertIsNone(receipt.original)
        self.assertFalse(list(self.stage.iterdir()))
        self.assertFalse(self.service._staged)
        self.assertNotIn('RAW-SECRET', json.dumps(receipt.to_dict()))

    def inject(self, r, body, media='text/html'):
        # Accepted fixture seam: isolate pre-adopt from fetch gate, real wire bytes.
        c = r.candidates[0]
        self.queue(body, media=media)
        stage = self.fetcher.fetch(c, self.locators.resolve(c.locator, binding=self.binding))
        token = 'stage:synthetic'
        self.service._staged[token] = dict(stage=stage, resolution=r, candidate=c,
                                          state='fetched', material=None, receipt=None)
        return token, stage

    def test_canonical_supported_urls_literal_bool(self):
        for row in json.loads(fixture('canonical.json')):
            with self.subTest(url=row['input']):
                self.assertIs(self.provider.can_handle(row['input']), True)
                self.assertEqual(self.resolution(url=row['input']).canonical_url, URL)
                self.assertEqual(self.transport.calls[-1][0], row['fetch'])

    def test_invalid_urls_never_fetch(self):
        for value in (None, 7, '', URL.replace('xiaohongshu.com','xiaohongshu.com.evil.test'),
                      URL.replace('/explore/', '/user/profile/'), URL+'%2fsecret', URL+'?token=x',
                      URL.replace('https://','https://u:p@'), URL.replace('.com/', '.com:444/'),
                      URL+'?xsec_token=synthetic-public&token=forbidden', URL+'#view', URL+'?x=%0aheader'):
            with self.subTest(value=value):
                self.assertIs(self.provider.can_handle(value), False)
        self.assertFalse(self.transport.calls)

    def test_native_default_context_dependencies_and_missing_host(self):
        self.queue()
        r = XiaohongshuProvider().resolve(URL, {'fetcher': self.fetcher, 'locators': self.locators})
        self.assertEqual(r.source_id, ID)
        with self.assertRaises(ValueError): XiaohongshuProvider().resolve(URL, {})
        self.assertFalse(list(self.stage.iterdir()))

    def test_short_redirect_checked_identity_and_opaque_locators(self):
        self.queue(b'redirect', status=302, headers={'Location': URL+'?xsec_token=RAW-SECRET'})
        self.queue()
        r = self.provider.resolve('https://xhslink.com/a/abc123', {})
        self.assertEqual(r.canonical_url, URL)
        self.assertEqual(self.locators.resolve(r.candidates[0].locator, binding=self.binding),
                         URL+'?xsec_token=RAW-SECRET')
        self.assertNotIn('RAW-SECRET', json.dumps(r.to_dict()))
        self.assertEqual(len(self.transport.calls), 2)

    def test_redirect_private_ip_and_wrong_note_refused(self):
        self.queue(b'redirect', status=302, headers={'Location': 'https://127.0.0.1/x'})
        self.failed(self.service.resolve(URL), 'unavailable', 'unavailable')
        self.assertEqual(len(self.transport.calls), 1)
        self.queue(b'redirect', status=302, headers={'Location': URL.replace(ID,OTHER)})
        self.queue(state_page(key=OTHER))
        self.failed(self.service.resolve(URL), 'unavailable', 'unavailable')

    def test_metadata_and_ttls_no_material_identity(self):
        r = self.resolution()
        self.assertEqual((r.source_id,r.kind,r.access,r.title), (ID,'web','public','Synthetic note'))
        self.assertEqual(datetime.fromisoformat(r.expires_at)-self.now, timedelta(hours=24))
        for c in r.candidates:
            self.assertEqual(datetime.fromisoformat(c.expires_at)-self.now, timedelta(minutes=60))
            self.assertTrue(c.locator.startswith('locator:'))
            self.assertEqual(set(c.to_dict()), set(Candidate.__dataclass_fields__))
        self.assertEqual(set(r.to_dict()), set(LinkResolution.__dataclass_fields__))
        self.assertIsNone(r.author); self.assertIsNone(r.published_at)

    def test_provider_and_signed_media_expiry_caps(self):
        self.queue()
        end = self.now+timedelta(seconds=90)
        r = self.provider.resolve(URL, {'provider_expires_at': end.isoformat()})
        self.assertEqual(r.expires_at,end.isoformat())
        self.assertTrue(all(c.expires_at==end.isoformat() for c in r.candidates))
        epoch = int((self.now+timedelta(seconds=40)).timestamp())
        r = self.resolution(state_page({'title':'Expiry', 'imageList':[{'urlDefault':
                          'https://sns-webpic-qc.xhscdn.com/a.jpg?expires='+str(epoch)}]}))
        self.assertEqual(datetime.fromisoformat(r.candidates[1].expires_at), self.now+timedelta(seconds=40))

    def test_title_only_shell_never_promotes_public_at_either_gate(self):
        body = state_page({'title': 'Restricted preview'})
        self.queue(body)
        self.failed(self.service.resolve(URL), 'unavailable', 'unavailable')
        for phase in ('fetch', 'adopt'):
            r = self.resolution()
            with patch.object(self.client, 'service', wraps=self.client.service) as call:
                if phase == 'fetch':
                    self.queue(body); receipt = self.service.fetch(r, ['original_page'])[0]
                else:
                    token, _ = self.inject(r, body); receipt = self.service.adopt(token)
                self.failed(receipt, 'unavailable', 'unavailable'); call.assert_not_called()

    def test_source_content_changes_not_fixture_output(self):
        self.assertEqual(self.resolution(state_page()).title, 'Changed content')
        self.assertEqual(self.resolution(state_page({'desc':'Only text'})).title, None)

    def test_undefined_is_lexical_strings_unchanged_other_js_refused(self):
        body = state_page({'title':'undefined', 'desc':'Note'}).replace(b'"note": {', b'"unused":undefined,"note": {')
        self.assertEqual(self.resolution(body).title, 'undefined')
        self.assertEqual(self.resolution(body.replace(b'undefined,"note"', b'new Map([]),"note"')).title, 'undefined')
        self.queue(body.replace(b'undefined,"note"', b'new Map([[1,2]]),"note"'))
        self.failed(self.service.resolve(URL), 'unavailable', 'unsupported')

    def test_200_ambiguous_private_deleted_rate_login_fixtures(self):
        for name in ('private.html','deleted.html','rate_limit.html','login.html','unknown.html'):
            with self.subTest(name=name):
                self.queue(fixture(name))
                self.failed(self.service.resolve(URL), 'unavailable', 'unavailable')
                self.queue(fixture(name))
                with self.assertRaises(ProviderResolutionError) as cm: self.provider.resolve(URL,{})
                self.assertIs(type(cm.exception), ProviderResolutionError)
                self.assertEqual(cm.exception.reason,'unavailable')
                self.assertFalse(hasattr(cm.exception,'http_status'))
                self.assertEqual(str(cm.exception),'provider_resolution_failed')

    def test_observed_http_status_passthrough_and_service_mapping(self):
        for status in (401,403,404,410,429,500,503):
            with self.subTest(status=status):
                self.queue(b'RAW-SECRET',status=status)
                with self.assertRaises(FetchError) as cm: self.provider.resolve(URL,{})
                self.assertEqual(cm.exception.http_status,status)
                self.queue(b'RAW-SECRET',status=status)
                reason = 'http_access_denied' if status in (401,403) else 'not_found' if status in (404,410) else 'rate_limited' if status==429 else 'http_unavailable'
                self.failed(self.service.resolve(URL), 'needs_authorization' if status in (401,403) else 'unavailable', reason)

    def test_identity_missing_empty_wrong_duplicate_and_malformed(self):
        bodies = (state_page(key=OTHER),state_page({}),state_page({'title':'x','noteId':OTHER}),
                  fixture('public.html').replace(b'"title":',b'"title":"duplicate","title":'))
        for body in bodies:
            self.queue(body)
            self.failed(self.service.resolve(URL),'unavailable','unavailable')
        self.queue(state_page().replace(b'</body></html>',b''))
        self.failed(self.service.resolve(URL),'unavailable','unsupported')

    def test_optional_unknown_media_preserves_real_html(self):
        r = self.resolution(state_page({'desc':'Real note', 'imageList':[{'urlDefault':'https://example.org/no-extension'}],
                      'video':{'media':{'stream':{'h264':[{'masterUrl':'https://example.org/a.m3u8'}]}}}}))
        self.assertEqual([c.mime for c in r.candidates], ['text/html'])

    def test_actual_core_html_fetch_adopt_readback_changed_content(self):
        r = self.resolution()
        body = state_page()
        self.queue(body)
        fetched = self.service.fetch(r,['original_page'])[0]
        self.assertEqual(fetched.status,'ok',fetched.reason)
        with patch.object(self.client,'service',wraps=self.client.service) as call:
            adopted = self.service.adopt(fetched.result)
            self.assertEqual(adopted.status,'ok',adopted.reason)
            self.assertEqual(self.service.adopt(fetched.result),adopted)
            call.assert_called_once()
        self.assertEqual(adopted.original.sha256,hashlib.sha256(body).hexdigest())
        self.assertEqual(adopted.original.source_ref['access'],'public')
        self.assertEqual(self.service.read(adopted.result,lambda m:(self.root/'blobs'/m.blob_ref).read_bytes()),body)
        self.assertFalse(list(self.stage.iterdir()))
        self.assertEqual(len(self.transport.calls),2)
        self.assertIn('validate_original',XiaohongshuProvider.__dict__)

    def test_supported_media_actual_bytes_adopt_and_optional_failure(self):
        r = self.resolution()
        bodies = {'image/jpeg': b'\xff\xd8\xff'+b'synthetic-jpeg',
                  'image/png': b'\x89PNG\r\n\x1a\n'+b'synthetic-png',
                  'image/webp': b'RIFF\x10\0\0\0WEBP'+b'synthetic-webp',
                  'video/mp4': b'\0\0\0\x18ftypisom'+b'\0'*12}
        self.assertEqual(set(c.mime for c in r.candidates), {'text/html',*bodies})
        for c in r.candidates[1:]:
            body = bodies[c.mime]
            self.queue(body,media=c.mime)
            fetched=self.service.fetch(r,[c.candidate_id])[0]
            self.assertEqual(fetched.status,'ok',fetched.reason)
            adopted=self.service.adopt(fetched.result)
            self.assertEqual(adopted.status,'ok',adopted.reason)
            self.assertEqual(self.service.read(adopted.result,lambda m:(self.root/'blobs'/m.blob_ref).read_bytes()),body)
        self.queue(b'fail',status=503)
        failed=self.service.fetch(r,[r.candidates[1].candidate_id])[0]
        self.assertEqual((failed.status,failed.reason),('unavailable','http_unavailable')); self.assertIsNone(failed.original)
        self.queue()
        fetched=self.service.fetch(r,['original_page'])[0]
        self.assertEqual(fetched.status,'ok')
        self.assertEqual(self.service.adopt(fetched.result).status,'ok')
        # Same grounded imageList grammar, remaining advertised GIF MIME.
        r=self.resolution(state_page({'desc':'GIF note','imageList':[
            {'urlDefault':'https://sns-webpic-qc.xhscdn.com/a.gif'}]}))
        body=b'GIF89a'+b'synthetic-gif'
        c=r.candidates[1]
        self.assertEqual(c.mime,'image/gif')
        self.queue(body,media='image/gif')
        fetched=self.service.fetch(r,[c.candidate_id])[0]
        self.assertEqual(fetched.status,'ok')
        adopted=self.service.adopt(fetched.result)
        self.assertEqual(adopted.status,'ok',adopted.reason)
        self.assertEqual(self.service.read(adopted.result,lambda m:(self.root/'blobs'/m.blob_ref).read_bytes()),body)
        self.assertFalse(list(self.stage.iterdir()))

    def test_semantic_refetch_and_preadopt_fail_closed_without_network(self):
        for body in (state_page(key=OTHER),state_page({}),fixture('login.html'),fixture('public.html').replace(ID.encode(),OTHER.encode())):
            for phase in ('fetch','adopt'):
                r=self.resolution()
                with patch.object(self.client,'service',wraps=self.client.service) as call:
                    if phase=='fetch':
                        self.queue(body); receipt=self.service.fetch(r,['original_page'])[0]
                    else:
                        token,_=self.inject(r,body)
                        before=len(self.transport.calls)
                        receipt=self.service.adopt(token)
                        self.assertEqual(len(self.transport.calls),before)
                    self.failed(receipt,'unavailable','unavailable'); call.assert_not_called()

    def test_nonhtml_refetch_both_host_gates_and_no_core_effect(self):
        for phase in ('fetch','adopt'):
            for body,media in ((b'{"title":"RAW-SECRET"}','application/json'),(fixture('public.html'),'application/json')):
                r=self.resolution()
                with patch.object(self.client,'service',wraps=self.client.service) as call:
                    if phase=='fetch':
                        self.queue(body,media=media); receipt=self.service.fetch(r,['original_page'])[0]
                    else:
                        token,_=self.inject(r,body,media); receipt=self.service.adopt(token)
                    self.failed(receipt,'failed','representation_mismatch' if phase=='fetch' else 'representation_verification_failed')
                    call.assert_not_called()

    def test_changed_staging_preserved_never_adopted(self):
        r=self.resolution(); token,stage=self.inject(r,fixture('public.html'))
        (self.stage/stage.name).write_bytes(state_page(key=OTHER))
        with patch.object(self.client,'service',wraps=self.client.service) as call:
            receipt=self.service.adopt(token)
            self.assertEqual((receipt.status,receipt.reason),('failed','staging_cleanup_failed'))
            call.assert_not_called()
        self.assertTrue((self.stage/stage.name).exists())
        self.assertIsNone(receipt.original)

    def test_current_synthetic_authority_pre_post_and_adopt(self):
        self.grant=False
        self.failed(self.service.resolve(URL),'needs_authorization','current_authority_required')
        self.assertFalse(self.transport.calls)
        self.grant=True; r=self.resolution()
        self.revoke_on=('fetch',2); self.queue()
        self.failed(self.service.fetch(r,['original_page'])[0],'needs_authorization','current_authority_required')
        self.grant=True; self.revoke_on=None
        self.queue(); token=self.service.fetch(r,['original_page'])[0].result
        self.revoke_on=('adopt',2)
        with patch.object(self.client,'service',wraps=self.client.service) as call:
            receipt=self.service.adopt(token)
            self.assertEqual(receipt.status,'needs_authorization'); call.assert_not_called()
        self.assertTrue(list(self.stage.iterdir()))
        self.grant=True; self.revoke_on=None
        self.assertEqual(self.service.adopt(token).status,'ok')

    def test_matching_fallback_success_and_unknown_isolation_both_orders(self):
        provider=self.provider
        class Fallback:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): return replace(provider.resolve(url,ctx),source='fallback')
        class Unknown:
            def can_handle(inner,url): return True
            def resolve(inner,url,ctx): raise ValueError('RAW-SECRET')
        for reverse in (False,True):
            entries=[('xiaohongshu',provider),('fallback',Fallback())]
            self.queue(fixture('login.html') if not reverse else fixture('public.html'))
            if not reverse: self.queue()
            result=ProviderRegistry(dict(reversed(entries) if reverse else entries)).resolve(URL,{})
            self.assertEqual(result.source,'fallback')
            entries=[('xiaohongshu',provider),('unknown',Unknown())]
            self.queue()
            result=ProviderRegistry(dict(reversed(entries) if reverse else entries)).resolve(URL,{})
            self.assertEqual(result.source,'xiaohongshu')

    def test_validator_exact_bindings_readonly(self):
        r=self.resolution(); token,stage=self.inject(r,fixture('public.html'))
        before=(r.to_dict(),r.candidates[0].to_dict(),stage,(self.stage/stage.name).read_bytes(),len(self.transport.calls))
        self.assertIsNone(self.provider.validate_original(r,r.candidates[0],stage))
        self.assertEqual(before,(r.to_dict(),r.candidates[0].to_dict(),stage,(self.stage/stage.name).read_bytes(),len(self.transport.calls)))
        for changed in (replace(r,source='wrong'),replace(r,source_id=OTHER),replace(r,access='private')):
            with self.assertRaises(ProviderResolutionError): self.provider.validate_original(changed,r.candidates[0],stage)


if __name__=='__main__': unittest.main()
