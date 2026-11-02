import asyncio
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from assisthub_core import contracts
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
from assisthub_core.learning.contracts import digest
from assisthub_core.server import CoreServer
from adapters.intelligence import ExecutionContext
from adapters.intelligence.openrouter_client import HTTPResponse
from adapters.secretary_school import make_execution_port
from adapters.secretary_school.mcp_server import Bridge, TOOLS, build_bridge, serve
from adapters.secretary_school.notes import BOOK_NOTE_SCHEMA
from adapters.secretary_school.service import SchoolService
from adapters.secretary_school.tests.test_ingress import module as ingress_module


class BoundaryUnitTests(unittest.TestCase):
    def test_error_classification_and_no_retry(self):
        for error, status in [(CoreError(code, 'private diagnostic'), expected) for code, expected in
                              [('BAD_REQUEST', 'failed'), ('SERVICE_REJECTED', 'failed'),
                               ('SERVICE_UNAVAILABLE', 'unknown'), ('INTERNAL', 'unknown')]] + [
                                   (CoreUnavailable('private path'), 'unknown')]:
            with self.subTest(error=type(error).__name__, status=status):
                core = Mock(); core.call.side_effect = error
                result = asyncio.run(Bridge(SchoolService(core, None)).call_tool(
                    'get_learning_progress', {'enrollment_id': 'e'}))
                self.assertEqual(result['status'], status)
                self.assertNotIn('private', str(result))
                core.call.assert_called_once()

    def test_missing_runner_unknown_before_claim_and_missing_grant_failed(self):
        core = Mock()
        for runner in (None, Mock(unavailable='model_configuration_unavailable')):
            bridge = Bridge(SchoolService(core, runner))
            result = asyncio.run(bridge.call_tool('study_book', {'enrollment_id': 'e'}))
            self.assertEqual(result['status'], 'unknown')
            self.assertEqual(result['error'], 'SERVICE_UNAVAILABLE')
            self.assertEqual(asyncio.run(bridge.call_tool('enroll_learning_book', {}))['status'], 'failed')
        core.call.assert_not_called()

    def test_host_port_missing_configuration_fails_closed(self):
        with self.assertRaises(CoreError) as caught:
            ingress_module.PrivilegedSchoolCore()
        self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')

    def test_cli_stdio_ignores_host_and_static_grant_environment(self):
        env = dict(os.environ, ASSISTHUB_CORE_SOCKET='/tmp/nonexistent-school-worker.sock',
                   ASSISTHUB_CORE_HOST_SOCKET='/tmp/forbidden-school-host.sock',
                   SCHOOL_REQUEST_KEY='must-not-be-consumed', SCHOOL_OWNER_ID='must-not-be-consumed')
        requests = [dict(jsonrpc='2.0', id=1, method='tools/list'),
                    dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name='enroll_learning_book', arguments={})),
                    dict(jsonrpc='2.0', id=3, method='tools/call', params=dict(name='study_book', arguments={'enrollment_id':'e'}))]
        run = subprocess.run([sys.executable, '-m', 'adapters.secretary_school.mcp_server'], env=env,
                             input=''.join(json.dumps(r)+'\n' for r in requests), text=True, capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        replies = [json.loads(line)['result'] for line in run.stdout.splitlines()]
        self.assertEqual({t['name'] for t in replies[0]['tools']}, set(TOOLS))
        self.assertEqual(json.loads(replies[1]['content'][0]['text'])['status'], 'failed')
        self.assertEqual(json.loads(replies[2]['content'][0]['text'])['error'], 'SERVICE_UNAVAILABLE')


class SocketBoundaryTests(unittest.TestCase):
    """No skip/fallback: sandbox bind EPERM is reported by the test runner."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='school-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.worker, self.host = root/'w.sock', root/'h.sock'
        self.server = CoreServer(root/'core.db', root/'blobs', self.worker, host_socket_path=self.host,
                                service_scopes={'secretary-school': {'owner':'owner', 'profile':'secretary-school', 'chat':'chat'}})
        self.server.start(); self.addCleanup(self.server.stop)
        self.privileged = ingress_module.PrivilegedSchoolCore(self.host)
        self.privileged.register_artifact(artifact_ref='book', revision='r1', title='Guide', author='Alice',
            units=[{'unit_ref':'u0', 'locator':{'format':'pdf', 'page_index':0,'content_format':'markdown',
                'converter':'fixture-converter','text_hash':digest('Meeting decisions need records.')},
                'text':'Meeting decisions need records.'}])
        self.ingress = ingress_module.TrustedSchoolIngress(self.privileged, owner='owner', chat='chat')
        self.external_calls = []
        async def transport(url, headers, body, timeout):
            self.assertFalse(self.server.store.conn.in_transaction)
            self.external_calls.append(body)
            source = json.loads(body['messages'][1]['content'])['input']
            note = {key:None for key in BOOK_NOTE_SCHEMA['properties']}
            note.update(source_ref=source['source_ref'], locator=source['locator'],
                        supporting_excerpt=source['text'], author_claim='Keep records',
                        disagreements=[], unknowns=[])
            return HTTPResponse(200, {'choices':[{'finish_reason':'stop', 'message':{'content':json.dumps(note)}}]})
        runner = make_execution_port(context=ExecutionContext('owner', 'secretary-school', 'learning', frozenset()),
            env={'LUNA_MODEL':'fixture/semantic','OPENROUTER_API_KEY':'synthetic-key'}, transport=transport,
            submit_usage=CoreClient(self.worker).record_usage, spool_dir=root/'usage')
        self.bridge = build_bridge(self.worker, runner=runner, enrollment_key=self.ingress.enrollment_key)

    def call(self, name, args):
        request = {'jsonrpc':'2.0', 'id':1, 'method':'tools/call', 'params':{'name':name, 'arguments':args}}
        out = io.StringIO()
        asyncio.run(serve(self.bridge, io.StringIO(json.dumps(request)+'\n'), out))
        return json.loads(json.loads(out.getvalue())['result']['content'][0]['text'])

    def enroll(self):
        event = ingress_module.GatewayEvent('owner','chat','secretary-school','event','/school enroll meeting','book')
        with self.ingress.turn(event):
            result = self.call('enroll_learning_book', {})
        self.assertEqual(result['status'], 'ok', result)
        return result['data']['enrollment_id']

    def test_enroll_learning_book(self):
        eid = self.enroll()
        self.assertEqual(self.enroll(), eid)
        self.assertEqual(CoreClient(self.worker).ping()['schema_version'], contracts.SCHEMA_VERSION)
        self.assertEqual(self.call('enroll_learning_book', {})['status'], 'failed')

    def test_study_book(self):
        eid = self.enroll()
        result = self.call('study_book', {'enrollment_id':eid})
        self.assertEqual(result['status'], 'ok', result)
        self.assertTrue(result['data']['progress']['book_complete'])
        self.assertEqual(self.call('study_book', {'enrollment_id':eid})['data']['committed_units'], 0)
        self.assertEqual(len(self.external_calls), 1)
        usage = self.server.store.conn.execute('SELECT COUNT(*) FROM usage_ledger').fetchone()[0]
        self.assertEqual(usage, 1)

    def test_converted_pdf_cache_crosses_real_unix_boundary_text_only(self):
        from adapters.secretary_school.reader import read_book
        from adapters.secretary_school.tests.test_reader import pdf_bytes
        path=Path(self.tmp.name)/'book.pdf';path.write_bytes(pdf_bytes())
        doc=read_book(path)
        self.privileged.register_artifact(artifact_ref='converted-pdf',revision=doc.revision,
            title='Converted PDF',author='',units=doc.units)
        event=ingress_module.GatewayEvent('owner','chat','secretary-school','pdf-event',
            '/school enroll meeting','converted-pdf')
        with self.ingress.turn(event):
            eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        with patch('markitdown.converters.PdfConverter.convert',side_effect=AssertionError('read cache only')):
            result=self.call('study_book',{'enrollment_id':eid,'unit_ref':doc.units[1]['unit_ref'],'batch_limit':1})
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['committed_units'],1)
        source=json.loads(self.external_calls[0]['messages'][1]['content'])['input']
        self.assertEqual(source['text'],doc.units[1]['text'])
        self.assertEqual(source['locator']['content_format'],'markdown')
        self.assertEqual(source['locator']['page_index'],1)
        self.assertNotIn('Meeting agenda.',source['text'])
        self.assertTrue(all(isinstance(m['content'],str) for m in self.external_calls[0]['messages']))

    def test_get_learning_progress(self):
        eid = self.enroll()
        result = self.call('get_learning_progress', {'enrollment_id':eid})
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(result['data']['read_units'], [])
        self.assertNotIn('usage_refs', result['data'])
        self.assertEqual(self.call('get_learning_progress', {'enrollment_id':'foreign'})['status'], 'failed')

    def test_query_learned_material(self):
        eid = self.enroll()
        self.assertEqual(self.call('study_book', {'enrollment_id':eid})['status'], 'ok')
        result = self.call('query_learned_material', {'query':'Meeting', 'enrollment_ids':[eid]})
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(len(result['data']['records']), 1)

    def test_manage_learning(self):
        eid = self.enroll()
        for operation in ('pause', 'resume', 'revoke'):
            result = self.call('manage_learning', {'enrollment_id':eid,'operation':operation})
            self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(self.call('manage_learning', {'enrollment_id':eid,'operation':'resume'})['status'], 'failed')
        self.assertEqual(self.call('study_book', {'enrollment_id':eid})['status'], 'failed')
        self.assertEqual(self.external_calls, [])

    def test_host_ops_never_worker_or_model_authority(self):
        client = CoreClient(self.worker)
        for operation in (lambda: client.learning_host('trusted_enrollment', {}),
                          lambda: client.skills_release('discovery_status', {})):
            with self.assertRaises(CoreError) as caught: operation()
            self.assertEqual(caught.exception.code, 'SERVICE_REJECTED')
            self.assertIn('host_channel_required', str(caught.exception))
        with self.assertRaises(CoreError) as caught:
            self.privileged.skills_release('discovery_status', {'profile':'secretary', 'skill':'example'})
        self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')
        for tool in ('learning_host', 'skills_release', 'register_artifact'):
            self.assertEqual(self.call(tool, {})['status'], 'failed')
        for field in ('owner', 'profile', 'scope', 'request_key', 'sender', 'confirmation'):
            self.assertEqual(self.call('enroll_learning_book', {field:'forged'})['status'], 'failed')
        self.assertEqual(self.host.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.worker.stat().st_mode & 0o777, 0o660)

    def test_unconfigured_scope_unknown(self):
        self.server.services.learning.clear()
        result = self.call('get_learning_progress', {'enrollment_id':'e'})
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['error'], 'SERVICE_UNAVAILABLE')
