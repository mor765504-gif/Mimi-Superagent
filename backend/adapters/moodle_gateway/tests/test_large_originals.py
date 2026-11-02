"""Synthetic originals, fake Lark receipts and deployment bindings only."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import random
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from adapters.moodle_gateway.packager import OriginalPackager
from adapters.moodle_gateway.runtime import read_original_package
from adapters.moodle_gateway.ports import DocumentPublisher, MoodleLarkFiles
from adapters.moodle_gateway.deployment import patch_runtime, main
from adapters.moodle_gateway.service import MoodleGatewayService
from .fakes import bundle, evidence, FakeCore, FakeNode, host_context, clock

LIMIT = 29_000_000  # 30 MB upload ceiling less a 1 MB margin (decimal).


class LargeOriginals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve(); self.root.chmod(0o700)
        self.binding = {'chat_ref': 'synthetic-recipient'}
        self.data = {}; self.bundle = bundle()

    def add(self, data):
        sha = hashlib.sha256(data).hexdigest(); self.data[sha] = data
        ev = evidence(sha, 'blob:'+sha)
        ev.update(original_name='synthetic-'+str(len(self.data))+'.bin', mime='application/octet-stream')
        self.bundle['evidence_refs'].append(ev)
        return ev

    def build(self, limit=LIMIT):
        return OriginalPackager(lambda m: self.data[m.sha256], max_part_bytes=limit).build(self.bundle, self.root)

    def archives(self, package):
        for part in package['parts']:
            value = read_original_package(self.root, part['package_ref'])
            with zipfile.ZipFile(io.BytesIO(value['content'])) as z:
                manifest = json.loads(z.read('manifest.json'))
                self.assertEqual(part['sha256'], hashlib.sha256(value['content']).hexdigest())
                self.assertEqual(part['bytes'], len(value['content']))
                self.assertEqual(sorted(p['path'] for p in manifest['files']), sorted(n for n in z.namelist() if n.startswith('originals/')))
                for f in manifest['files']:
                    self.assertEqual(hashlib.sha256(z.read(f['path'])).hexdigest(), f['sha256'])
                yield part, value, manifest

    def service(self, packager, unconfirmed=None):
        core = FakeCore(self.root); self.addCleanup(core.store.close)
        core.bundles['bundle:synthetic']['bundle'] = self.bundle
        host = host_context(self.root); host.update(staging_dir=str(self.root), delivery_binding=self.binding)
        outer = self
        class Files:
            chat = 'synthetic-recipient'
            def upload_file(self, data, mime, name, did):
                outer.sent.append((name, data, did)); return 'key-'+str(len(outer.sent))
            def send_document(self, key, chat, did):
                number = int(key.split('-')[1])
                if number == unconfirmed: return {'status':'unknown', 'message_id':None}
                mid = 'message-'+str(number)
                return dict(status='sent', message_id=mid, evidence=dict(chat_id=chat, delivery_id=did,
                    message_id=mid, readback='message_chat_file_matched', match='file_key'))
        self.sent = []
        return MoodleGatewayService(FakeNode(), core, host_ctx=host,
            publisher=DocumentPublisher(Files(), lambda ref:read_original_package(self.root, ref), self.binding),
            packager=packager, clock=clock)

    def test_small_one_zip_and_actual_large_over_five_mib(self):
        self.add(random.Random(1).randbytes(6*1024*1024))
        package = self.build()
        self.assertEqual(len(package['parts']), 1)
        part, value, manifest = next(self.archives(package))
        self.assertGreater(part['bytes'], 5*1024*1024)
        self.assertLessEqual(part['bytes'], LIMIT)
        MoodleLarkFiles.validate_file(value['content'], 'application/zip', value['original_name'])
        self.assertEqual(manifest['part'], {'number':1, 'total':1})

    def test_multiple_zip_parts_with_numbers_and_submanifests(self):
        for seed in (1, 2, 3): self.add(random.Random(seed).randbytes(16_000_000))
        packager = OriginalPackager(lambda m:self.data[m.sha256])
        service = self.service(packager)
        response = service.export_moodle_materials('bundle:synthetic')
        self.assertEqual(response['status'], 'ok', response)
        package = packager.build(self.bundle, self.root)
        self.assertEqual(len(package['parts']), 3)
        for i, (part, value, manifest) in enumerate(self.archives(package), 1):
            self.assertLessEqual(part['bytes'], LIMIT)
            self.assertEqual(manifest['part'], {'number':i, 'total':3})
            self.assertEqual(len(manifest['files']), 1)
            self.assertIn(f'{i}-of-3', value['original_name'])
        delivery = response['data']['delivery']
        self.assertEqual(delivery['confirmed_parts'], [1,2,3])
        self.assertEqual([p['number'] for p in delivery['parts']], [1,2,3])
        self.assertEqual(len({s[2] for s in self.sent}), 3)

    def test_single_oversize_records_original_url_and_sends_no_original_bytes(self):
        ev = self.add(b'x'*(LIMIT+1))
        packager = OriginalPackager(lambda m:self.data[m.sha256])
        response = self.service(packager).export_moodle_materials('bundle:synthetic')
        self.assertEqual(response['status'], 'unknown', response)
        self.assertEqual(response['data']['delivery']['status'], 'delivered')
        gaps = response['data']['external_handoff']
        self.assertEqual(gaps[0]['status'], 'external_handoff')
        self.assertEqual(gaps[0]['url'], ev['url'])
        self.assertIn('external_handoff', ':'.join(response['coverage_gaps']))
        for _, _, manifest in self.archives(packager.build(self.bundle, self.root)):
            self.assertEqual(manifest['files'], [])
            self.assertEqual(manifest['external_handoff'], gaps)
            self.assertFalse(manifest['coverage']['complete_within_scope'])

    def test_one_unconfirmed_part_keeps_other_receipts_and_overall_unknown(self):
        for seed in (1,2,3): self.add(random.Random(seed).randbytes(16_000))
        response = self.service(OriginalPackager(lambda m:self.data[m.sha256], max_part_bytes=25_000),
            unconfirmed=2).export_moodle_materials('bundle:synthetic')
        self.assertEqual(response['status'], 'unknown', response)
        delivery = response['data']['delivery']
        self.assertEqual(delivery['status'], 'unknown')
        self.assertEqual(delivery['confirmed_parts'], [1,3])
        self.assertEqual([p['status'] for p in delivery['parts']], ['delivered','unknown','delivered'])
        self.assertEqual(len(self.sent), 3)

    def test_exact_single_zip_boundary_does_not_split_for_counter_reservation(self):
        for seed in range(10): self.add(random.Random(seed).randbytes(2_000))
        first = self.build(limit=100_000)
        self.assertEqual(len(first['parts']),1)
        boundary = self.build(limit=first['bytes'])
        self.assertEqual(len(boundary['parts']),1)
        self.assertEqual(boundary['bytes'],first['bytes'])

    def test_metadata_overhead_is_included_and_no_byte_splitting(self):
        self.add(random.Random(1).randbytes(10_000))
        package = self.build(limit=10_001)
        self.assertEqual(len(package['parts']), 1)
        self.assertLessEqual(package['parts'][0]['bytes'], 10_001)
        self.assertEqual(package['manifest']['external_handoff'][0]['status'], 'external_handoff')
        self.assertEqual(package['manifest']['files'], [])


class BindingPreservation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root/'runtime.json'; self.target = self.root/'candidate.json'
        self.auth = self.root/'synthetic-auth.json'; self.auth.write_text(json.dumps({'origin':'https://moodle.example.test','userid':42}))
        self.p34 = self.root/'p34.env'; self.lark = self.root/'lark.env'
        self.p34.write_text('DEFAULT_CHAT_ID=synthetic-main\n')
        self.lark.write_text('ASSISTHUB_LARK_STATUS_CHAT_ID=synthetic-main\n')
        self.config = {'owner':'synthetic-owner', 'chat':'synthetic-school', 'core':{'socket':'synthetic-core','host_socket':'synthetic-host'}}

    def run_patch(self):
        self.source.write_text(json.dumps(self.config))
        patch_runtime(self.source, self.target, '/synthetic/release', 'https://moodle.example.test',
            self.auth, '/synthetic/staging', self.p34, self.lark)
        return json.loads(self.target.read_text())['moodle_gateway']['delivery_binding']

    def test_existing_binding_preserved_entirely_and_no_env_read(self):
        existing = {'chat_ref':'synthetic-chosen', 'extra':{'keep':True}}
        self.config['moodle_gateway'] = {'delivery_binding':existing}
        self.p34.unlink(); self.lark.unlink()
        self.assertEqual(self.run_patch(), existing)

    def test_existing_empty_binding_remains_empty_fail_closed(self):
        self.config['moodle_gateway'] = {'delivery_binding':{'chat_ref':''}}
        self.assertEqual(self.run_patch(), {'chat_ref':''})

    def test_first_initialization_uses_matching_main_ids(self):
        self.assertEqual(self.run_patch(), {'chat_ref':'synthetic-main'})

    def test_no_ids_does_not_fall_back_to_school(self):
        self.p34.unlink(); self.lark.unlink()
        self.assertEqual(self.run_patch(), {'chat_ref':''})

    def test_mismatch_or_missing_peer_refuses_before_writing_target(self):
        for value in ('ASSISTHUB_LARK_STATUS_CHAT_ID=synthetic-other\n', ''):
            self.lark.write_text(value)
            with self.assertRaises(ValueError): self.run_patch()
            self.assertFalse(self.target.exists())


class ResourceReadback(unittest.TestCase):
    def test_large_resource_with_renamed_key_matches_sha_and_is_not_resent(self):
        from adapters.p34_host.documents import DOCUMENT_LIMIT
        self.assertEqual(DOCUMENT_LIMIT, 5*1024*1024)
        content = random.Random(17).randbytes(DOCUMENT_LIMIT+1)
        calls = []
        class Transport:
            def request(inner, method, path, **kw):
                calls.append((method, path))
                if path.startswith('/auth/'): return {'code':0, 'tenant_access_token':'synthetic-token'}
                if path == '/im/v1/files': return {'code':0, 'data':{'file_key':'original-key'}}
                if method == 'POST': return {'code':0, 'data':{'message_id':'synthetic-message'}}
                if '/resources/' in path: return content
                return {'code':0, 'data':{'items':[{'chat_id':'synthetic-chat', 'message_id':'synthetic-message',
                    'msg_type':'file', 'body':{'content':json.dumps({'file_key':'renamed-key'})}}]}}
        with tempfile.TemporaryDirectory() as root:
            files = MoodleLarkFiles.from_environment(chat='synthetic-chat', state_dir=Path(root).resolve()/'state',
                environ={'FEISHU_DOMAIN':'lark','FEISHU_APP_ID':'synthetic','FEISHU_APP_SECRET':'synthetic'}, transport=Transport())
            publisher = DocumentPublisher(files, lambda ref:dict(content=content, media_type='application/zip'), {'chat_ref':'synthetic-chat'})
            for _ in range(2):
                receipt = publisher.publish('package:synthetic', {'chat_ref':'synthetic-chat'})
                self.assertEqual(receipt['status'], 'delivered')
            self.assertEqual(sum(method=='POST' and '/messages?' in path for method,path in calls), 1)
            self.assertEqual(sum(method=='POST' and path=='/im/v1/files' for method,path in calls), 1)

    def test_gateway_http_reads_large_binary_and_rejects_oversize_or_truncation(self):
        from adapters.moodle_gateway import lark_transport as transport
        from unittest.mock import Mock
        data = b'x'*(6*1024*1024)
        response = Mock(status=200, chunked=False, length=len(data))
        response.getheaders.return_value = [('Content-Length',str(len(data)))]
        response.read.return_value = data
        connection = Mock(); connection.getresponse.return_value = response
        sock = Mock(); sock.getpeername.return_value = ('1.1.1.1',443)
        context = Mock(); context.wrap_socket.return_value = sock
        path = '/im/v1/messages/message/resources/key?type=file'
        with (patch.object(transport,'_target',return_value=['1.1.1.1']),
              patch.object(transport.http.client,'HTTPConnection',return_value=connection),
              patch.object(transport.socket,'socket',return_value=sock),
              patch.object(transport.ssl,'create_default_context',return_value=context),
              patch.object(transport.threading,'Timer')):
            self.assertEqual(transport.MoodleLarkHTTP().request('GET',path,token='synthetic'), data)
            response.read.assert_called_once_with(LIMIT+1)
            response.getheaders.return_value = [('Content-Length',str(LIMIT+1))]
            with self.assertRaisesRegex(ValueError,'lark_response_limit'):
                transport.MoodleLarkHTTP().request('GET',path)
            response.getheaders.return_value = [('Content-Length',str(len(data)))]
            response.length = len(data)+1
            with self.assertRaisesRegex(ValueError,'truncation'):
                transport.MoodleLarkHTTP().request('GET',path)

    def test_binding_compare_is_silent_and_detects_drift(self):
        from adapters.moodle_gateway.deployment import verify_delivery_binding
        import contextlib
        with tempfile.TemporaryDirectory() as root:
            before, after = Path(root)/'before.json', Path(root)/'after.json'
            original = {'moodle_gateway':{'delivery_binding':{'chat_ref':'synthetic-chosen','extra':True}}}
            before.write_text(json.dumps(original)); after.write_text(json.dumps(original))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                verify_delivery_binding(before, after)
                original['moodle_gateway']['delivery_binding']['chat_ref'] = 'synthetic-drift'
                after.write_text(json.dumps(original))
                with self.assertRaisesRegex(ValueError,'^delivery_binding_changed$'):
                    verify_delivery_binding(before, after)
            self.assertEqual(out.getvalue(), '')
