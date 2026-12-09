"""Private synthetic staging -> host protocol -> immutable blob readback."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from assisthub_core import contracts
from assisthub_core.server import _RequestHandler
from assisthub_core.service_host import CoreServiceHost, ServiceRejected
from assisthub_core.store import Store

PDF = b'%PDF-1.4\nsynthetic original\n%%EOF\n'
ENV_ROOT = 'ASSISTHUB_MATERIAL_STAGING_DIR'
ENV_LIMIT = 'ASSISTHUB_MATERIAL_MAX_BYTES'


class MaterialAdoptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.staging = self.root/'staging'
        self.staging.mkdir(mode=0o700)
        self.store = Store(self.root/'db', self.root/'blobs')
        self.addCleanup(self.store.close)
        self.env = patch.dict(os.environ, {ENV_ROOT:str(self.staging), ENV_LIMIT:str(100*1024*1024)})
        self.env.start(); self.addCleanup(self.env.stop)
        self.host = CoreServiceHost(self.store, scopes={})

    def stage(self, data=PDF, name='fixture'):
        path = self.staging/name
        path.write_bytes(data)
        return path

    def adopt(self, name='fixture', mime='application/pdf', privileged=True):
        return self.host.call('materials', {'operation':'adopt_original', 'args':{
            'staged_name':name, 'declared_mime':mime, 'original_name':'synthetic',
            'source_ref':{'fixture':'synthetic'}}}, privileged=privileged)

    def reject(self, code, **kw):
        with self.assertRaisesRegex((ServiceRejected, contracts.ContractError), code):
            self.adopt(**kw)

    def test_host_only_and_not_model_tool(self):
        self.stage()
        self.reject('host_channel_required', privileged=False)
        self.assertNotIn('adopt_original', contracts.NAMED_TOOLS)
        self.assertTrue((self.staging/'fixture').exists())

    def test_paths_dotdot_and_symlink_rejected(self):
        target = self.stage()
        (self.staging/'link').symlink_to(target)
        for name in ('../fixture', './fixture', 'a/b', 'a\\b', '..', 'file..pdf', str(target)):
            with self.subTest(name=name):
                self.reject('invalid_staged_name', name=name)
        self.reject('staged_file_not_regular', name='link')
        self.assertTrue(target.exists())

    def test_directory_and_fifo_rejected_without_blocking(self):
        (self.staging/'directory').mkdir()
        os.mkfifo(self.staging/'fifo')
        for name in ('directory', 'fifo'):
            self.reject('staged_file_not_regular', name=name)

    def test_oversize_leaves_no_blob_and_keeps_staging(self):
        os.environ[ENV_LIMIT] = '20'
        self.host = CoreServiceHost(self.store, scopes={})
        path = self.stage()
        self.reject('material_size_limit')
        self.assertTrue(path.exists())
        self.assertEqual(list(Path(self.store.blob_dir).iterdir()), [])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0], 0)

    def test_html_claiming_pdf_rejected_and_retained(self):
        path = self.stage(b'<!doctype html><html>Login</html>')
        self.reject('material_mime_mismatch')
        self.assertTrue(path.exists())
        self.assertEqual(list(Path(self.store.blob_dir).iterdir()), [])

    def test_hash_readback_and_staging_removed(self):
        path = self.stage()
        result = self.adopt()
        digest = hashlib.sha256(PDF).hexdigest()
        self.assertEqual(result, {'sha256':digest, 'media_type':'application/pdf', 'bytes':len(PDF), 'blob_ref':digest})
        self.assertEqual((Path(self.store.blob_dir)/digest).read_bytes(), PDF)
        self.assertFalse(path.exists())

    def test_prepared_capability_rejects_path_reassignment_and_changed_bytes(self):
        from dataclasses import FrozenInstanceError
        from assisthub_core.store import MaterialAdoptError
        self.stage()
        prepared = self.store.prepare_original(self.staging, staged_name='fixture',
            declared_mime='application/pdf', original_name='synthetic', source_ref={'fixture':'synthetic'})
        self.addCleanup(prepared.close)
        alternate = Path(self.store.blob_dir)/'replacement'
        alternate.write_bytes(b'X'*len(PDF))
        with self.assertRaises(FrozenInstanceError): prepared.path = str(alternate)
        Path(prepared.path).write_bytes(b'X'*len(PDF))
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            try:
                with self.assertRaisesRegex(MaterialAdoptError,'prepared_original_changed'):
                    self.store._publish_prepared_locked(prepared)
            finally: self.store.conn.execute('ROLLBACK')
        self.assertEqual(0,self.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0])
        self.assertFalse((Path(self.store.blob_dir)/hashlib.sha256(PDF).hexdigest()).exists())

    def test_large_file_reads_are_bounded_and_no_put_blob(self):
        data = PDF + b'x' * (9*1024*1024)
        self.stage(data)
        original_read = os.read
        sizes = []
        def bounded_read(fd, count):
            self.assertGreater(count, 0)
            self.assertLessEqual(count, 1024*1024)
            sizes.append(count)
            return original_read(fd, count)
        with patch('assisthub_core.store.os.read', side_effect=bounded_read), \
             patch.object(self.store, 'put_blob', side_effect=AssertionError('whole bytes adoption forbidden')):
            result = self.adopt()
        self.assertGreater(len(sizes), 8)
        self.assertEqual(result['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual((Path(self.store.blob_dir)/result['sha256']).read_bytes(), data)

    def test_duplicate_is_idempotent_and_does_not_rewrite_blob(self):
        self.stage(); first = self.adopt()
        blob = Path(self.store.blob_dir)/first['sha256']
        stamp = blob.stat().st_mtime_ns
        self.stage()
        with patch('assisthub_core.store.os.rename', side_effect=AssertionError('duplicate rewrite')):
            second = self.adopt()
        self.assertEqual(first, second)
        self.assertEqual(blob.stat().st_mtime_ns, stamp)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0], 1)

    def test_io_failure_retains_staging_and_cleans_temp(self):
        path = self.stage()
        with patch('assisthub_core.store.os.fsync', side_effect=OSError('fixture')):
            self.reject('material_io_error')
        self.assertTrue(path.exists())
        self.assertEqual(list(Path(self.store.blob_dir).iterdir()), [])

    def test_missing_stage_clear_error(self):
        self.reject('staged_file_missing')

    def test_startup_rejects_public_missing_or_symlink_root(self):
        self.staging.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'material_staging_not_private'):
            CoreServiceHost(self.store, scopes={})
        self.staging.chmod(0o700)
        for root in (self.root/'missing', self.root/'link'):
            if root.name == 'link':root.symlink_to(self.staging)
            with patch.dict(os.environ, {ENV_ROOT:str(root)}):
                with self.assertRaisesRegex(ValueError, 'material_staging'):
                    CoreServiceHost(self.store, scopes={})

    def test_startup_rejects_wrong_owner_and_invalid_limit(self):
        with patch('assisthub_core.store.os.getuid', return_value=os.getuid()+1):
            with self.assertRaisesRegex(ValueError, 'material_staging_not_private'):
                CoreServiceHost(self.store, scopes={})
        with patch.dict(os.environ, {ENV_LIMIT:'0'}):
            with self.assertRaisesRegex(ValueError, 'material_size_limit_config'):
                CoreServiceHost(self.store, scopes={})

    def test_signatures_allow_whitelist(self):
        samples = [
            ('image/png', b'\x89PNG\r\n\x1a\nfixture'), ('image/jpeg', b'\xff\xd8\xfffixture'),
            ('image/gif', b'GIF89afixture'), ('image/webp', b'RIFF'+b'\x00'*4+b'WEBPfixture'),
            ('text/plain', b'hello\n'), ('text/markdown', b'# fixture\n'),
            ('text/csv', b'a,b\n1,2\n'), ('text/html', b'<html>fixture</html>'),
            ('audio/mpeg', b'ID3\x04\x00\x00'+b'\x00'*4+b'fixture'),
            ('audio/wav', b'RIFF'+b'\x00'*4+b'WAVEfixture'),
            ('audio/mp4', b'\x00\x00\x00\x18ftypM4A '+b'\x00'*12),
            ('video/mp4', b'\x00\x00\x00\x18ftypisom'+b'\x00'*12)]
        for mime, data in samples:
            with self.subTest(mime=mime):
                self.stage(data)
                self.assertEqual(self.adopt(mime=mime)['media_type'], mime)

    def test_office_zip_signature_and_generic_zip_rejection(self):
        for app, mime in (('word','application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
                          ('xl','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
                          ('ppt','application/vnd.openxmlformats-officedocument.presentationml.presentation')):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as archive:
                archive.writestr('[Content_Types].xml', '<Types/>')
                main = {'word':'document.xml', 'xl':'workbook.xml', 'ppt':'presentation.xml'}[app]
                archive.writestr(app+'/'+main, '<fixture/>')
            self.stage(buf.getvalue())
            self.assertEqual(self.adopt(mime=mime)['media_type'], mime)
        self.stage(b'PK\x03\x04garbage')
        self.reject('material_signature_unsupported', mime='application/zip')

    def test_invalid_utf8_or_binary_not_accepted_as_text(self):
        for data in (b'\xff\xff', b'hello\x00world', b'hello'+b'a'*8192+b'\x00'):
            self.stage(data)
            self.reject('material_signature_unsupported', mime='text/plain')

    def test_json_original_has_strict_syntax_and_exact_byte_readback(self):
        for data in (b'{"title":"A post","data":[1,true,null]}',
                     '[{"body":"中文\\n[braces]"}]'.encode(), b'\xef\xbb\xbf{"key":1}'):
            with self.subTest(data=data):
                path = self.stage(data)
                result = self.adopt(mime='application/json')
                self.assertEqual(result['media_type'], 'application/json')
                self.assertEqual(result['sha256'], hashlib.sha256(data).hexdigest())
                self.assertEqual((Path(self.store.blob_dir)/result['blob_ref']).read_bytes(), data)
                self.assertFalse(path.exists())

    def test_json_malformed_binary_nonfinite_and_excessive_depth_refused(self):
        for data in (b'{broken', b'{"key":1} trailing', b'{"key":"\xff"}',
                     b'{"key":"\x00"}', b'{"key":NaN}', b'[Infinity]', b'[1e999]',
                     b'['*65 + b'0' + b']'*65, b'[' + b'9'*4097 + b']'):
            with self.subTest(data=data[:50]):
                path = self.stage(data)
                self.reject('material_signature_unsupported', mime='application/json')
                self.assertTrue(path.exists())
                self.assertFalse(list(Path(self.store.blob_dir).iterdir()))
                self.assertEqual(self.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0], 0)

    def test_json_parser_has_independent_two_mib_budget(self):
        from assisthub_core.store import ORIGINAL_JSON_MAX_BYTES
        path = self.stage(b'{"text":"' + b'x'*ORIGINAL_JSON_MAX_BYTES + b'"}')
        with patch('assisthub_core.store.json.loads', side_effect=AssertionError('oversize must not parse')):
            self.reject('material_signature_unsupported', mime='application/json')
        self.assertTrue(path.exists())
        self.assertFalse(list(Path(self.store.blob_dir).iterdir()))

    def test_wire_dispatch_requires_host_and_preserves_error_code(self):
        self.stage()
        handler = object.__new__(_RequestHandler)
        handler.server = SimpleNamespace(store=self.store, privileged=False,
                                        owner_server=SimpleNamespace(services=self.host))
        request = {'v':'1', 'id':'fixture', 'op':'materials', 'args':{'operation':'adopt_original', 'args':{
            'staged_name':'fixture', 'declared_mime':'application/pdf', 'original_name':'fixture', 'source_ref':{'fixture':'wire'}}}}
        handler.wfile = io.BytesIO(); handler._dispatch(json.dumps(request).encode()+b'\n')
        denied = json.loads(handler.wfile.getvalue())
        self.assertEqual(denied['error']['code'], 'SERVICE_REJECTED')
        handler.server.privileged = True
        handler.wfile = io.BytesIO(); handler._dispatch(json.dumps(request).encode()+b'\n')
        adopted = json.loads(handler.wfile.getvalue())
        self.assertTrue(adopted['ok'], adopted)
        self.assertEqual(adopted['result']['sha256'], hashlib.sha256(PDF).hexdigest())

    def test_database_failure_retains_source_and_removes_published_blob(self):
        path = self.stage()
        self.store.conn.execute("CREATE TRIGGER fixture_failure BEFORE INSERT ON blobs BEGIN SELECT RAISE(ABORT, 'fixture'); END")
        self.reject('material_persistence_error')
        self.assertTrue(path.exists())
        self.assertEqual(list(Path(self.store.blob_dir).iterdir()), [])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0], 0)
        self.assertFalse(self.store.conn.in_transaction)

    def test_source_changed_during_read_is_retained(self):
        path = self.stage()
        original_read = os.read
        changed = False
        def read_and_change(fd, count):
            nonlocal changed
            chunk = original_read(fd, count)
            if chunk and not changed:
                path.write_bytes(PDF + b'changed')
                changed = True
            return chunk
        with patch('assisthub_core.store.os.read', side_effect=read_and_change):
            self.reject('staged_file_changed')
        self.assertTrue(path.exists())
        self.assertEqual(list(Path(self.store.blob_dir).iterdir()), [])

    def test_stream_growth_over_limit_is_rejected(self):
        os.environ[ENV_LIMIT] = str(len(PDF) + 10)
        self.host = CoreServiceHost(self.store, scopes={})
        path = self.stage()
        original_read = os.read
        grown = False
        def read_and_grow(fd, count):
            nonlocal grown
            if not grown:
                with path.open('ab') as stream:stream.write(b'x'*100)
                grown = True
            return original_read(fd, count)
        with patch('assisthub_core.store.os.read', side_effect=read_and_grow):
            self.reject('material_size_limit')
        self.assertTrue(path.exists())
        self.assertEqual(list(Path(self.store.blob_dir).iterdir()), [])

    def test_unknown_operation_and_path_arguments_rejected(self):
        for request in ({'operation':'read', 'args':{}},
                        {'operation':'adopt_original', 'args':{'path':'/arbitrary'}},
                        {'scope':'model', 'operation':'adopt_original', 'args':{}}):
            with self.assertRaises(contracts.ContractError):
                self.host.call('materials', request, privileged=True)

    def test_unconfigured_staging_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            host = CoreServiceHost(self.store, scopes={})
        from assisthub_core.service_host import ServiceUnavailable
        with self.assertRaisesRegex(ServiceUnavailable, 'material_staging_unconfigured'):
            host.call('materials', {'operation':'adopt_original', 'args':{}}, privileged=True)

    def test_begin_failure_cleans_new_blob(self):
        import sqlite3
        self.stage()
        connection = self.store.conn
        class FailingBegin:
            def execute(self, sql, *args):
                if sql == 'BEGIN IMMEDIATE':
                    raise sqlite3.OperationalError('fixture_locked')
                return connection.execute(sql, *args)
        with patch.object(self.store, 'conn', FailingBegin()):
            self.reject('material_persistence_error')
        self.assertTrue((self.staging/'fixture').exists())
        self.assertEqual(list(Path(self.store.blob_dir).iterdir()), [])

    def test_invalid_material_reference_retains_source(self):
        self.stage()
        with self.assertRaisesRegex(ServiceRejected, 'invalid_material_metadata'):
            self.host.call('materials', {'operation':'adopt_original', 'args':{
                'staged_name':'fixture', 'declared_mime':'application/pdf',
                'original_name':'fixture', 'source_ref':{}}}, privileged=True)
        self.assertTrue((self.staging/'fixture').exists())
        self.assertEqual(list(Path(self.store.blob_dir).iterdir()), [])
