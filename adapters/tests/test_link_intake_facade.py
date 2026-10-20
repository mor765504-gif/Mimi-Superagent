import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from datetime import datetime, timezone

from adapters.share_intake.service import ShareIntake
from adapters.share_intake.cache import SnapshotStore
from adapters.share_intake.download_server import download_response
from adapters.share_intake.mcp_server import handle_message
from adapters.tests.share_authority_fakes import StoreShareAuthority, FakeReceipts


class FacadeTests(unittest.TestCase):
    def test_derived_text_download_keeps_text_mime_and_separate_representation(self):
        from adapters.share_intake import signer
        with tempfile.TemporaryDirectory() as root:
            store=SnapshotStore(root);now=datetime.now(timezone.utc)
            meta=store.create('原件提取的文本'.encode(),dict(display_filename='document.txt',
                content_type='text/plain',representation='derived_document'),now)
            link,_=signer.download_url('https://example.org',b'x'*32,meta['snapshot_id'],now)
            parts=urlsplit(link)
            status,headers,body=download_response(store,b'x'*32,parts.path+'?'+parts.query,now)
            self.assertEqual((status,headers['Content-Type'],body),(200,'text/plain','原件提取的文本'.encode()))
            self.assertIn('filename="document.txt"',headers['Content-Disposition'])

    def test_invalid_derivation_request_never_calls_a_provider(self):
        with tempfile.TemporaryDirectory() as root:
            service=ShareIntake(SnapshotStore(root),b'x'*32,'https://example.org',None)
            for outputs in (['document','document'],['arbitrary'],{'owner':'secret'},'document'):
                self.assertEqual(service.create('https://v.douyin.com/test/',requested_outputs=outputs)['reason'],'outputs_invalid')

    def test_discovery_routes_chinese_share_text_to_existing_daemon(self):
        class Client:
            def call(self, op, args):
                self.seen = (op, args)
                return {'status': 'unavailable', 'reason': 'link_host_unconfigured'}
        client = Client()
        tools = handle_message({'id': 1, 'method': 'tools/list'}, client)['result']['tools']
        self.assertIn('link_intake_create', [t['name'] for t in tools])
        text = '复制此链接，打开抖音 https://v.douyin.com/abc123/ 看视频。'
        result = handle_message({'id': 2, 'method': 'tools/call', 'params': {
            'name': 'link_intake_create', 'arguments': {'text': text}}}, client, 'link')
        self.assertEqual(client.seen, ('link_create', {'text': text, 'channel': 'link'}))
        self.assertFalse(result['result']['isError'])

    def test_share_entry_returns_specific_unconfigured_receipt_for_douyin(self):
        with tempfile.TemporaryDirectory() as root:
            service = ShareIntake(SnapshotStore(root), b'x'*32, 'https://example.org', None)
            result = service.create('复制 https://v.douyin.com/abc123/ 打开抖音')
            self.assertEqual(result['reason'], 'link_host_unconfigured')
            self.assertIn('未配置', result['message'])
            self.assertFalse(service.store.root.exists())

    def test_binary_snapshot_download_uses_real_type_and_filename(self):
        with tempfile.TemporaryDirectory() as root:
            store = SnapshotStore(root)
            self.assertTrue(hasattr(store, 'create_file'), 'binary snapshot streaming missing')
            now = datetime.now(timezone.utc)
            src = Path(root) / 'input.mp4'
            data = b'\x00\x00\x00\x18ftypmp42' + b'\x00'*128
            src.write_bytes(data)
            from adapters.share_intake import signer
            meta = store.create_file(src, {'display_filename': '视频.mp4', 'content_type': 'video/mp4'}, now)
            link, _ = signer.download_url('https://example.org', b'x'*32, meta['snapshot_id'], now)
            status, headers, body = download_response(store, b'x'*32, urlsplit(link).path+'?'+urlsplit(link).query, now)
            self.assertEqual((status, headers['Content-Type'], body), (200, 'video/mp4', data))
            self.assertIn('filename="download"', headers['Content-Disposition'])
            self.assertEqual(download_response(store, b'y'*32, urlsplit(link).path+'?'+urlsplit(link).query, now)[0], 403)

    def test_extractor_keeps_signed_query_and_rejects_ambiguous_input(self):
        from adapters.share_intake.link_host import extract_url
        url = 'https://xhslink.com/a/ABC?xsec_token=abc_123&foo=1'
        self.assertEqual(extract_url('分享：'+url+'。打开小红书'), url)
        with self.assertRaisesRegex(ValueError, 'multiple_urls'):
            extract_url('https://v.douyin.com/a/ https://youtu.be/b')
        self.assertEqual(extract_url('链接 https://youtu.be/a).'), 'https://youtu.be/a')

    def test_download_expiry_and_tampering_are_refused(self):
        from adapters.share_intake import signer
        from datetime import timedelta
        with tempfile.TemporaryDirectory() as root:
            store = SnapshotStore(root); now = datetime.now(timezone.utc)
            src=Path(root)/'source'; src.write_bytes(b'file content')
            meta=store.create_file(src, dict(content_type='text/plain', display_filename='note.txt'), now)
            link,_=signer.download_url('https://example.org', b'x'*32, meta['snapshot_id'], now)
            parts=urlsplit(link); target=parts.path+'?'+parts.query
            self.assertEqual(download_response(store,b'x'*32,target,now+timedelta(hours=2))[0],410)
            (store.root/meta['snapshot_id']/'original').write_bytes(b'bad content!')
            self.assertEqual(download_response(store,b'x'*32,target,now)[0],404)

    def test_streamed_copy_rejects_symlink_and_wrong_original_hash(self):
        with tempfile.TemporaryDirectory() as root:
            store=SnapshotStore(root); now=datetime.now(timezone.utc)
            src=Path(root)/'source'; src.write_bytes(b'file')
            link=Path(root)/'symlink'; link.symlink_to(src)
            with self.assertRaises(OSError):
                store.create_file(link,{},now)
            with self.assertRaises(Exception):
                store.create_file(src,{},now,expected_sha256='0'*64)
            self.assertFalse(list(store.root.iterdir()))


class LinkHostIntegrationTests(unittest.TestCase):
    def test_actual_douyin_leaf_core_adoption_and_signed_download(self):
        import importlib.util
        self.assertIsNotNone(importlib.util.find_spec('adapters.share_intake.link_host'))
        from adapters.share_intake.link_host import LinkHost
        from adapters.link_intake.tests.test_provider_douyin import FixtureHTTP, TrustedFixtureTransport, FIXTURES, URL, PUBLIC_IP
        from adapters.link_intake.fetch import SecureFetcher
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        with tempfile.TemporaryDirectory(dir='/tmp') as raw:
            root = Path(raw).resolve()
            stage = root/'stage'; stage.mkdir(mode=0o700)
            core_stage=root/'core-stage';core_stage.mkdir(mode=0o700)
            with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(core_stage)}):
                server = CoreServer(root/'db', root/'blobs', root/'p.sock', host_socket_path=root/'h.sock', service_scopes={})
            server.start(); self.addCleanup(server.stop)
            http = FixtureHTTP(); self.addCleanup(http.close)
            transport = TrustedFixtureTransport(http)
            transport.map(URL, '/page'); http.put('/page', (FIXTURES/'public.html').read_bytes())
            payload = json.loads((FIXTURES/'public.json').read_bytes())
            for url, path, file in [(payload['aweme_detail']['video']['play_addr']['url_list'][0], '/play', 'video.mp4'),
                ('https://media.example.org/download.mp4', '/download', 'video.mp4'),
                ('https://media.example.org/cover.png', '/cover', 'cover.png')]:
                transport.map(url, path); http.put(path, (FIXTURES/file).read_bytes())
            fetcher = SecureFetcher(stage, resolver=lambda h,p: (PUBLIC_IP,), transport=transport)
            from adapters.share_intake.original_adopter import AdoptionBroker, AdoptionServer, AdoptionClient
            import threading
            core_client=CoreClient(root/'h.sock');core_call=core_client.service
            def adopt_unreadable_blob(*args):
                result=core_call(*args)
                # Simulate the real UID995/UID994 read boundary: Core originals
                # are 0600. Export must use exact verified worker bytes instead.
                (root/'blobs'/result['blob_ref']).chmod(0)
                return result
            core_client.service=adopt_unreadable_blob
            adopter=AdoptionServer(str(root/'adopt.sock'),AdoptionBroker(
                core_client,core_stage,allowed_uid=os.getuid()))
            threading.Thread(target=adopter.serve_forever,daemon=True).start()
            self.addCleanup(adopter.server_close);self.addCleanup(adopter.shutdown)
            snapshots = SnapshotStore(root/'cache')
            host = LinkHost(fetcher, AdoptionClient(root/'adopt.sock',stage), root/'blobs', root/'retained',
                            release_authority=StoreShareAuthority(snapshots), receipt_journal=FakeReceipts())
            class Delivery:
                calls = []
                def send_card(self, target, card, key):
                    self.calls.append((target, card, key)); return 'isolated-' + str(len(self.calls))
            sink = Delivery()
            svc = ShareIntake(snapshots, b'x'*32, 'https://example.org', None,
                              channels={'secretary': (sink, 'isolated-chat')}, link_host=host)
            out = svc.create('复制 '+URL+' 打开抖音')
            # A 60-byte signature fixture proves acquisition/adoption, not a
            # decodable complete video. Keep it usable without inventing that gate.
            self.assertEqual(out['status'], 'partial', out)
            self.assertEqual(out['completeness']['media']['status'],'unknown')
            self.assertEqual(out['source'], 'douyin')
            self.assertTrue(out['cards_delivered'])
            self.assertEqual(len(out['files']), 2)
            first = out['files'][0]
            for file in out['files']:
                (root/'blobs'/file['material_ref']['blob_ref']).chmod(0o600)
            parts = urlsplit(first['download_url'])
            status, headers, body = download_response(svc.store, b'x'*32, parts.path+'?'+parts.query, datetime.now(timezone.utc))
            self.assertEqual(status, 200)
            self.assertEqual(body, (FIXTURES/'video.mp4').read_bytes())
            self.assertEqual(headers['Content-Type'], 'video/mp4')
            self.assertEqual((root/'blobs'/first['material_ref']['blob_ref']).read_bytes(), body)
            self.assertEqual(len(sink.calls), 2)
            self.assertFalse(list(stage.iterdir()))
            self.assertFalse(list(core_stage.iterdir()))

    def test_production_builder_requires_narrow_socket_and_keeps_worker_stage(self):
        from adapters.share_intake.link_host import build_link_host
        with tempfile.TemporaryDirectory(dir='/tmp') as raw:
            root=Path(raw).resolve();blobs=root/'blobs';blobs.mkdir()
            store=SnapshotStore(root/'cache')
            self.assertIsNone(build_link_host({'ASSISTHUB_CORE_HOST_SOCKET':'/private/core.sock',
                'ASSISTHUB_MATERIAL_STAGING_DIR':str(root/'core-stage'),'ASSISTHUB_BLOB_DIR':str(blobs)},store))
            host=build_link_host({'SHARE_INTAKE_ADOPTER_SOCKET':str(root/'adopt.sock'),
                'ASSISTHUB_BLOB_DIR':str(blobs)},store)
            self.assertFalse(hasattr(host.core,'service'))
            self.assertEqual(host.fetcher.root,store.root.parent/'staging')
            self.assertEqual(host.fetcher.root.stat().st_mode&0o777,0o700)

class HostLifecycleTests(unittest.TestCase):
    def run_failure(self, error):
        from adapters.share_intake.link_host import LinkHost
        from adapters.link_intake.tests.test_provider_douyin import FixtureHTTP, TrustedFixtureTransport, FIXTURES, URL, PUBLIC_IP
        from adapters.link_intake.fetch import SecureFetcher
        with tempfile.TemporaryDirectory(dir='/tmp') as raw:
            root=Path(raw).resolve();stage=root/'stage';stage.mkdir(mode=0o700)
            blobs=root/'blobs';blobs.mkdir()
            http=FixtureHTTP()
            try:
                transport=TrustedFixtureTransport(http)
                for url,path,file in [(URL,'/page','public.html'),
                    ('https://media.example.org/download.mp4','/download','video.mp4'),
                    ('https://media.example.org/cover.png','/cover','cover.png')]:
                    transport.map(url,path);http.put(path,(FIXTURES/file).read_bytes())
                class Core:
                    def service(self,*args):raise error
                class Sink:
                    def send_card(self,*args):raise AssertionError('must not deliver failure')
                host=LinkHost(SecureFetcher(stage,resolver=lambda h,p:(PUBLIC_IP,),transport=transport),Core(),blobs,root/'retained')
                svc=ShareIntake(SnapshotStore(root/'cache'),b'x'*32,'https://example.org',None,
                    channels={'secretary':(Sink(),'isolated')},link_host=host)
                out=svc.create(URL)
                return out,len(list(stage.iterdir()))
            finally:http.close()

    def test_known_core_rejection_discards_unadopted_files(self):
        from assisthub_core.core_protocol import CoreError
        out,count=self.run_failure(CoreError('FORBIDDEN','isolated refusal'))
        self.assertEqual(out['status'],'failed')
        self.assertEqual(count,0)
        self.assertFalse(out['cards_delivered'])

    def test_unknown_core_outcome_preserves_files_for_reconciliation(self):
        from assisthub_core.core_protocol import CoreUnavailable
        out,count=self.run_failure(CoreUnavailable('isolated uncertainty'))
        self.assertEqual(out['status'],'failed')
        self.assertEqual(count,2)
        self.assertEqual([p['status'] for p in out['phases'] if p['phase']=='adopt'],['unknown','unknown'])

    def test_unconfigured_target_never_calls_provider(self):
        from adapters.share_intake.link_host import LinkHost
        from adapters.link_intake.fetch import SecureFetcher
        with tempfile.TemporaryDirectory(dir='/tmp') as raw:
            root=Path(raw).resolve();root.chmod(0o700)
            host=LinkHost(SecureFetcher(root,resolver=lambda *a:self.fail('must not network')),None,root,root/'refs')
            svc=ShareIntake(SnapshotStore(root/'cache'),b'x'*32,'https://example.org',None,link_host=host)
            self.assertEqual(svc.create('https://v.douyin.com/abc/')['reason'],'channel_unconfigured')

class DeadlineTests(unittest.TestCase):
    def test_provider_policy_wrappers_propagate_deadline(self):
        from adapters.link_intake.fetch import open_transport
        from adapters.link_intake.providers.bilibili import _ResolutionTransport
        from adapters.link_intake.providers.chatgpt import _PageTransport as ChatGPTTransport
        from adapters.link_intake.providers.xiaohongshu import _PageTransport as XiaohongshuTransport
        from types import SimpleNamespace
        class Bounded:
            def open(self,*a):raise AssertionError('deadline lost')
            def open_with_deadline(self,url,addresses,*,deadline):
                self.seen=deadline;return SimpleNamespace(status=200,headers={})
        for wrapper,url in ((_ResolutionTransport,'https://www.bilibili.com/video/BV1GJ411x7h7'),
                (ChatGPTTransport,'https://chatgpt.com/share/680b42e5-09b0-8007-b1ba-9425db0caed8'),
                (XiaohongshuTransport,'https://www.xiaohongshu.com/explore/661037a0000000001b0123ef')):
            with self.subTest(wrapper=wrapper):
                inner=Bounded();open_transport(wrapper(inner),url,('93.184.216.34',),123)
                self.assertEqual(inner.seen,123)
        calls=[]
        legacy=SimpleNamespace(open=lambda url,addresses:calls.append((url,addresses)))
        open_transport(legacy,'https://example.org/a',('93.184.216.34',),123)
        self.assertEqual(len(calls),1)

    def test_real_trickle_body_and_headers_obey_transport_deadline(self):
        import socket,threading,time
        from http.client import HTTPException
        from adapters.link_intake.fetch import PinnedHTTPTransport,FetchError
        for mode in ('body','headers'):
            with self.subTest(mode=mode):
                listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(1)
                stopped=threading.Event()
                def serve():
                    try:
                        conn,_=listener.accept()
                        with conn:
                            conn.recv(4096)
                            head=b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\nConnection: close\r\n\r\n'
                            if mode=='body':conn.sendall(head)
                            for byte in b'x'*100 if mode=='body' else head:
                                if stopped.wait(.02):break
                                conn.sendall(bytes([byte]))
                    except OSError:pass
                worker=threading.Thread(target=serve,daemon=True);worker.start()
                start=time.monotonic();deadline=start+.12;response=None
                try:
                    # Privileged test-only loopback mapping; production URL/DNS
                    # policies remain covered independently and unchanged.
                    with patch('adapters.link_intake.fetch.safe_url',side_effect=lambda url,**kw:urlsplit(url)):
                        response=PinnedHTTPTransport(timeout=.5).open(
                            'http://example.org:%s/a'%listener.getsockname()[1],('127.0.0.1',),deadline=deadline)
                    response.set_deadline(deadline)
                    while response.read(65536):pass
                except (OSError,FetchError,HTTPException):pass
                finally:
                    if response:response.close()
                    stopped.set();listener.close();worker.join(1)
                self.assertLess(time.monotonic()-start,.5,'trickle bypassed absolute deadline')

    def test_dns_return_after_deadline_never_opens_transport(self):
        from adapters.link_intake.fetch import SecureFetcher,FetchError
        from adapters.link_intake.tests.test_fetch import Transport
        from adapters.link_intake.tests.test_contracts import resolution
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            ticks=[0]
            def resolve(*args):ticks[0]=2;return ['93.184.216.34']
            transport=Transport([])
            fetcher=SecureFetcher(root,deadline=1,resolver=resolve,transport=transport,
                clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc))
            with patch('adapters.link_intake.fetch.time.monotonic',side_effect=lambda:ticks[0]):
                with self.assertRaisesRegex(FetchError,'request_deadline'):
                    fetcher.fetch(resolution().candidates[0],'https://example.org/a')
            self.assertFalse(transport.calls)

    def test_expired_request_never_opens_network(self):
        from adapters.link_intake.fetch import SecureFetcher, FetchError
        from adapters.link_intake.tests.test_contracts import resolution
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            self.assertIn('deadline', __import__('inspect').signature(SecureFetcher).parameters)
            fetcher=SecureFetcher(root,deadline=0,resolver=lambda *args:self.fail('must not resolve'))
            with self.assertRaisesRegex(FetchError,'request_deadline'):
                fetcher.fetch(resolution().candidates[0],'https://example.org/file')

    def test_deadline_during_stream_cleans_partial_original(self):
        from adapters.link_intake.fetch import SecureFetcher, FetchError
        from adapters.link_intake.tests.test_fetch import Response, Transport
        from adapters.link_intake.tests.test_contracts import resolution
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
            ticks=[0];response=Response();read=response.read
            def advance(size):
                body=read(size);ticks[0]=2;return body
            response.read=advance
            fetcher=SecureFetcher(root,deadline=1,clock=clock,
                resolver=lambda *args:['93.184.216.34'],transport=Transport([response]))
            with patch('adapters.link_intake.fetch.time.monotonic',side_effect=lambda:ticks[0]):
                with self.assertRaisesRegex(FetchError,'request_deadline'):
                    fetcher.fetch(resolution().candidates[0],'https://example.org/file')
            self.assertFalse(list(Path(root).iterdir()))
            self.assertTrue(response.closed)

class DownloadConcurrencyTests(unittest.TestCase):
    def test_slow_download_holds_slot_until_body_is_sent(self):
        from adapters.share_intake.download_server import make_http_handler
        from adapters.share_intake import signer
        from http.server import ThreadingHTTPServer
        from urllib.request import urlopen
        from urllib.error import HTTPError
        import threading
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            entered,release=threading.Event(),threading.Event()
            class PausedStore(SnapshotStore):
                def payload(self,snapshot_id):
                    body=super().payload(snapshot_id)
                    entered.set();release.wait(5);return body
            store=PausedStore(root);now=datetime.now(timezone.utc)
            meta=store.create(b'# test\n',dict(display_filename='test.md'),now)
            server=ThreadingHTTPServer(('127.0.0.1',0),make_http_handler(store,b'x'*32))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            link,_=signer.download_url('http://127.0.0.1:'+str(server.server_port),b'x'*32,meta['snapshot_id'],now)
            result=[]
            def first():
                with urlopen(link,timeout=5) as response:result.append(response.read())
            download=threading.Thread(target=first,daemon=True);download.start()
            try:
                self.assertTrue(entered.wait(3))
                with self.assertRaises(HTTPError) as failure:urlopen(link,timeout=3)
                self.assertEqual(failure.exception.code,503)
                release.set();download.join(3)
                self.assertEqual(result,[b'# test\n'])
                with urlopen(link,timeout=3) as response:self.assertEqual(response.status,200)
            finally:
                release.set();server.shutdown();server.server_close();thread.join(3);download.join(3)
