"""Fixed captured public payload through the actual local consumers; no live send."""
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from http.client import HTTPConnection
from unittest.mock import patch
from urllib.parse import urlsplit

from assisthub_core.core_protocol import CoreClient, CoreUnavailable
from assisthub_core.server import CoreServer
from core.tests.authority_fixture import client_for
from adapters.link_intake.fetch import SecureFetcher,system_resolver
from adapters.link_intake.tests.test_provider_chatgpt import Response, Transport, FIXTURES
from adapters.share_intake import download_server, mcp_server
from adapters.share_intake.cache import SnapshotStore
from adapters.share_intake.link_host import LinkHost
from adapters.share_intake.service import ShareIntake
from adapters.share_intake.release_authority import (
    ShareAuthorityState, ShareReleaseAuthority, ShareReceiptJournal, make_download_context)

SECRET = b'x' * 32
SHARE_ID = '680b42e5-09b0-8007-b1ba-9425db0caed8'
URL = 'https://chatgpt.com/share/' + SHARE_ID


class LocalSink:
    def send_card(self, chat, card, key):
        return 'local-only:' + key

def fixture_resolver(*args):
    return ('93.184.216.34',)


class _IntakeHarness(unittest.TestCase):
    def setUp(self):
        # Keep every fixture under caller-owned scratch while AF_UNIX names
        # stay below macOS's limit. Cleanup runs after all local servers stop.
        previous = Path.cwd()
        os.chdir(os.environ.get('TMPDIR', previous))
        self.addCleanup(os.chdir, previous)

    def exercise(self, body, tool='link_intake_create', transport=None, chat=None, url=URL,
                 resolver=fixture_resolver,live=False,media_backend_factory=None,douyin_backend_factory=None,social_context=None,article_node=None):
        if live:
            self.assertIsNot(resolver,fixture_resolver,'live must use an explicit real DNS resolver')
            self.assertTrue(callable(resolver))
            # Runtime dependencies must load before a real request is attempted.
            from adapters.share_intake.document_deriver import NativeDocumentDeriver
        temp = tempfile.TemporaryDirectory(prefix='l12-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        socket_root = Path(os.path.relpath(root))
        stage = root / 'stage'; stage.mkdir(mode=0o700)
        transport = transport or Transport()
        transport.responses.append(Response(body))
        with patch.dict(os.environ, {'ASSISTHUB_MATERIAL_STAGING_DIR': str(stage)}):
            server = CoreServer(root/'db', root/'blobs', socket_root/'p.sock', host_socket_path=socket_root/'h.sock')
        server.start(); self.addCleanup(server.stop)
        fetcher = SecureFetcher(stage, resolver=resolver, transport=transport)
        snapshots = SnapshotStore(root/'cache')
        state = ShareAuthorityState(root/'authority', principal='local-test-owner')
        authority = ShareReleaseAuthority(state, store=snapshots, channels={'link': 'local-test'})
        journal = ShareReceiptJournal(root/'receipts')
        host = LinkHost(fetcher, client_for(server, socket_root/'h.sock'), root/'blobs', root/'refs',
                        media_backend=media_backend_factory(stage) if media_backend_factory else None,
                        douyin_backend_factory=douyin_backend_factory,social_context=social_context,article_node=article_node,
                        release_authority=authority,receipt_journal=journal)
        share = ShareIntake(snapshots, SECRET, 'http://127.0.0.1',
            client_for(server), channels={'link': (LocalSink(), 'local-test')}, link_host=host, chat=chat, revocation_query=state.revocation, authority=authority)
        self.share=share
        # A configured canonical path must not call the legacy fetcher.
        share._fetch = lambda *args: (_ for _ in ()).throw(AssertionError('legacy path bypass'))
        listener = socket.socket(); listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]; listener.close()
        stop = threading.Event(); sock = socket_root/'si.sock'
        runner = threading.Thread(target=download_server.serve, args=(share, str(sock), port, stop),
            kwargs={'download_context': make_download_context(snapshots, authority)}, daemon=True)
        runner.start()
        self.addCleanup(lambda: (stop.set(), runner.join(5)))
        for _ in range(100):
            try:
                if CoreClient(sock,timeout=2).call('ping',{}).get('ok'):break
            except CoreUnavailable:pass
            time.sleep(.01)
        else:self.fail('local daemon never became ready')
        response = mcp_server.handle_message({'id': 1, 'method': 'tools/call', 'params': {
            'name': tool, 'arguments': {'text' if tool=='link_intake_create' else 'url': url}}},
            CoreClient(sock, timeout=mcp_server.CREATE_TIMEOUT_S), channel='link')
        result = json.loads(response['result']['content'][0]['text'])
        if live:
            self.assertFalse(response['result'].get('isError'),
                             'live MCP daemon failed before a usable platform receipt')
        payloads = {}
        self.payload_by_filename={}
        for file in result.get('files', []):
            parts = urlsplit(file['download_url'])
            for attempt in range(3):
                conn = HTTPConnection('127.0.0.1', port, timeout=5)
                conn.request('GET', parts.path+'?'+parts.query)
                reply = conn.getresponse(); payload = reply.read(); conn.close()
                if reply.status!=503 or reply.getheader('Retry-After')!='1' or attempt==2:break
                # The receiver can finish reading before the previous handler
                # releases its single-download slot. Honor its explicit bound.
                time.sleep(1)
            self.assertEqual(reply.status, 200)
            self.assertEqual(hashlib.sha256(payload).hexdigest(), file['sha256'])
            self.assertEqual(len(payload), file['size_bytes'])
            payloads[file['mime']] = payload
            self.payload_by_filename[file['filename']]=payload
        return result, payloads, transport, root

class ChatGPTIntakeTests(_IntakeHarness):
    def test_live_mode_rejects_fixture_dns_before_core_or_network(self):
        with self.assertRaisesRegex(AssertionError,'real DNS resolver'):
            self.exercise(b'not fetched',live=True)
    def test_both_mcp_tools_use_one_captured_snapshot_for_original_and_markdown(self):
        body = (FIXTURES/'captured'/(SHARE_ID+'.html')).read_bytes()
        for tool in ('link_intake_create', 'share_intake_create'):
            with self.subTest(tool=tool):
                result, payloads, transport, root = self.exercise(body, tool)
                self.assertEqual(result['status'], 'partial')  # exposed images remain missing
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(payloads['text/html'], body)
                md = payloads['text/markdown'].decode()
                self.assertEqual(md.count('\n### User\n'), 10)
                self.assertEqual(md.count('\n### ChatGPT\n'), 10)
                canonical = json.loads(payloads['application/json'])
                self.assertEqual(len(canonical['turns']), 20)
                self.assertIn(canonical['turns'][0]['text'], md)
                self.assertIn(canonical['turns'][-1]['text'], md)
                complete = result['completeness']
                self.assertEqual(complete['source_snapshot_sha256'], hashlib.sha256(body).hexdigest())
                self.assertEqual(complete['text'], {'status':'complete', 'expected':20, 'observed':20})
                self.assertEqual(complete['media']['status'], 'partial')
                self.assertIsNone(complete['attachments']['expected'])
                self.assertNotIn(canonical['turns'][0]['text'], json.dumps(result, ensure_ascii=False))
                self.assertEqual(list((root/'stage').iterdir()), [])

    def test_html_shell_never_produces_a_complete_download(self):
        result, payloads, transport, root = self.exercise(b'<!doctype html><html><head></head><body>Loading</body></html>')
        self.assertNotEqual(result['status'], 'ok')
        self.assertEqual(payloads, {})
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(list((root/'stage').iterdir()), [])

    def test_later_network_version_cannot_replace_discovered_snapshot(self):
        first = (FIXTURES/'captured'/(SHARE_ID+'.html')).read_bytes()
        class Changing(Transport):
            def open(self, url, addresses):
                if self.calls:
                    return Response(b'<!doctype html><html><body>Changed</body></html>')
                return super().open(url, addresses)
        result, payloads, transport, _ = self.exercise(first, transport=Changing())
        self.assertEqual(payloads.get('text/html'), first)
        self.assertEqual(result['completeness']['text']['observed'], 20)

    def test_confirmed_proposals_keep_idempotency_when_same_capture_is_sent_again(self):
        from adapters.tests.test_share_intake_analyzer import FakeChat, p
        body=(FIXTURES/'captured'/(SHARE_ID+'.html')).read_bytes()
        # Synthetic model response; tests the existing approval contract only.
        reply={'proposals':[p('task','Review the shared note',explicitness='explicit_commitment')]}
        chat=FakeChat(reply,reply)
        first,_,transport,_=self.exercise(body,chat=chat)
        sid=first['snapshot']['snapshot_id'];ph=first['analysis']['proposal_set_hash']
        self.assertFalse(any(self.share.core.tool('get_tasks',{})['data'].values()))
        created=self.share.apply(sid,ph)
        self.assertEqual(created['results'][0]['outcome'],'created')
        transport.responses.append(Response(body))
        second=self.share.create(URL,'link')
        self.assertEqual(second['snapshot']['snapshot_id'],sid)
        self.assertEqual(second['analysis']['proposal_set_hash'],ph)
        again=self.share.apply(sid,ph)
        self.assertEqual(again['results'][0]['outcome'],'duplicate')

    def test_analysis_deadline_preserves_actual_downloaded_files(self):
        from adapters.share_intake.analyzer import AnalyzerError
        class ExpiredChat:
            def complete(self,messages):raise AnalyzerError('analysis_deadline')
        body=(FIXTURES/'captured'/(SHARE_ID+'.html')).read_bytes()
        out,payloads,_,_=self.exercise(body,chat=ExpiredChat())
        self.assertEqual(out['analysis']['status'],'failed')
        self.assertEqual(payloads['text/html'],body)
        self.assertIn('text/markdown',payloads)
        self.assertEqual(out['completeness']['text']['observed'],20)

class GeminiIntakeTests(_IntakeHarness):
    def test_gemini_raw_xssi_core_adoption_and_derived_final_files(self):
        from adapters.link_intake.providers import gemini
        self.assertTrue(callable(getattr(gemini,'parse_batchexecute',None)),'Gemini public parser not integrated')
        from adapters.link_intake.tests.test_provider_gemini import RAW,SID
        class PostTransport(Transport):
            def open_post(self,url,addresses,*,body,content_type,deadline):
                self.calls.append((url,addresses))
                return Response(RAW,headers={'content-type':'application/json','content-length':str(len(RAW))})
        out,payloads,transport,_=self.exercise(RAW,transport=PostTransport(),url='https://gemini.google.com/share/'+SID)
        self.assertEqual(out['status'],'partial')
        self.assertEqual(payloads['text/plain'],RAW)
        self.assertIn('application/json',payloads)
        self.assertIn('text/markdown',payloads)
        canonical=json.loads(payloads['application/json'])
        self.assertEqual([m['role'] for m in canonical['messages']],['user','model','user','model'])
        self.assertIn('请解释表格。',payloads['text/markdown'].decode())
        self.assertEqual(out['completeness']['text'],{'status':'complete','expected':4,'observed':4})
        self.assertEqual(out['completeness']['source_snapshot_sha256'],hashlib.sha256(RAW).hexdigest())
        self.assertEqual(len(transport.calls),1)
