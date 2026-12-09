import copy
import importlib
import inspect
import json
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from assisthub_core import contracts
from adapters.moodle_gateway.tests.fakes import (NOW, REF, result, bundle, evidence,
    FakeCore, FakeNode, FakePublisher, FakePackager, host_context, clock, cli_argv)

NAMES = ('search_moodle', 'read_moodle', 'get_moodle_assignment_bundle', 'get_moodle_changes', 'export_moodle_materials')


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('adapters.moodle_gateway.service')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.core = FakeCore(self.tmp.name)
        self.addCleanup(self.core.store.close)
        self.host = host_context(self.tmp.name)
        self.node, self.pub, self.pkg = FakeNode(), FakePublisher(), FakePackager()
        # 待 I0 注册；仅测试临时注册，产品 contracts.py 不变。
        self.reg = patch.dict(contracts.NAMED_TOOLS, {n: 'P1' if n.startswith('export') else 'P0' for n in NAMES})
        self.reg.start()
        self.addCleanup(self.reg.stop)
        self.service = self.build()

    def build(self, node=None):
        return self.module.MoodleGatewayService(node or self.node, self.core, host_ctx=self.host,
                            publisher=self.pub, packager=self.pkg, clock=clock)

    def assert_response(self, r, status):
        contracts.validate_tool_response(r)
        self.assertEqual(r['status'], status)
        return r

    def test_all_five_happy_paths_with_subprocess_cli(self):
        from adapters.moodle_gateway.node_client import NodeGatewayClient
        service = self.build(NodeGatewayClient(cli_argv()))
        responses = [service.search_moodle(query='Synthetic A2', freshness='current'),
            service.read_moodle(object_ref=REF, freshness='current'),
            service.get_moodle_assignment_bundle(object_ref=REF, freshness='current'),
            service.get_moodle_changes(freshness='current'),
            service.export_moodle_materials(bundle_ref='bundle:synthetic')]
        for name, r in zip(NAMES, responses):
            self.assert_response(r, 'ok')
            self.assertEqual(r['tool'], name)
        self.assertTrue(any(n == 'ingest' for n, _ in self.core.calls))

    def test_forbidden_top_level_and_nested(self):
        for key in ('cookie', 'host', 'chat_id', 'staging_dir', 'owner_ref', 'destination'):
            with self.subTest(key=key):
                self.assert_response(self.service.search_moodle(query='A2', **{key: 'x'}), 'unavailable')
                self.assert_response(self.service.search_moodle(query='A2', scope={'course': {key: 'x'}}), 'unavailable')
        for value in ('/synthetic/private', '~/synthetic'):
            self.assert_response(self.service.search_moodle(query=value), 'unavailable')
            self.assert_response(self.service.search_moodle(query='A2', scope={'course': value}), 'unavailable')
        self.assertEqual(self.node.calls, [])

    def test_extra_keys_rejected_on_all_tools(self):
        for name in NAMES:
            r = getattr(self.service, name)(unexpected=True)
            self.assert_response(r, 'unavailable')
            self.assertEqual(r['error']['code'], 'invalid_arguments')
        self.assertEqual(self.node.calls, [])

    def test_cross_account_and_host_injection(self):
        self.assert_response(self.service.read_moodle(object_ref=dict(REF, account_ref='other')), 'unavailable')
        self.assertEqual(self.node.calls, [])
        ref = {k: v for k, v in REF.items() if k not in ('site_ref', 'account_ref')}
        self.assert_response(self.service.read_moodle(object_ref=ref, freshness='current'), 'ok')
        self.assertEqual(self.node.calls[0][1]['object_ref'], REF)

    def test_unknown_bundle(self):
        r = self.assert_response(self.service.export_moodle_materials(bundle_ref='bundle:missing'), 'unavailable')
        self.assertEqual(r['error']['code'], 'unknown_bundle')
        self.assertEqual(self.pub.calls, [])

    def test_export_checks_account_and_site(self):
        for key in ('account_ref', 'site_ref'):
            self.core.bundles['bundle:synthetic'][key] = 'other'
            self.assert_response(self.service.export_moodle_materials(bundle_ref='bundle:synthetic'), 'unavailable')
            self.core.bundles['bundle:synthetic'][key] = REF[key]
        self.assertEqual(self.pub.calls, [])

    def test_export_no_destination(self):
        self.host['delivery_binding'] = None
        r = self.assert_response(self.build().export_moodle_materials(bundle_ref='bundle:synthetic'), 'unavailable')
        self.assertEqual(r['error']['code'], 'destination_not_authorized')
        self.assertEqual(self.pub.calls, [])

    def test_export_accepted_unknown_and_hash_mismatch(self):
        for state in ('accepted', 'unknown'):
            self.pub.status = state
            self.pub.calls.clear()
            r = self.assert_response(self.service.export_moodle_materials(bundle_ref='bundle:synthetic'), 'unknown')
            self.assertEqual(r['data']['delivery']['status'], state)
            self.assertEqual(r['data']['delivery']['parts'][0]['status'], state)
            self.assertEqual(r['data']['delivery']['confirmed_parts'], [])
            self.assertEqual(r['pending_count'], int(state == 'accepted'))
            self.assertIn('delivery_'+state, r['coverage_gaps'])
            self.assertEqual(len(self.pub.calls), 1)
        self.pub.status = 'accepted'
        self.pub.bad_hash = True
        r = self.assert_response(self.service.export_moodle_materials(bundle_ref='bundle:synthetic'), 'unknown')
        self.assertEqual(r['data']['delivery']['status'], 'unknown')
        self.assertEqual(r['pending_count'], 0)
        self.assertNotIn('delivery_accepted', r['coverage_gaps'])
        self.assertIn('part_1:delivery_integrity_unverified', r['coverage_gaps'])

    def test_multipart_acceptance_and_delivery_stages(self):
        package = self.pkg.build(bundle(), self.host['staging_dir'])
        parts = [dict(package, package_ref='package:synthetic-'+str(i)) for i in range(1, 4)]
        package['parts'] = parts
        cases = (
            (('accepted', 'accepted', 'accepted'), 'accepted', [], 3),
            (('delivered', 'delivered', 'delivered'), 'delivered', [1, 2, 3], 0),
            (('delivered', 'accepted', 'delivered'), 'unknown', [1, 3], 1),
            (('accepted', 'unknown', 'accepted'), 'unknown', [], 2),
            (('delivered', 'unknown', 'delivered'), 'unknown', [1, 3], 0),
            (('accepted', 'unavailable', 'accepted'), 'unknown', [], 2),
        )
        for states, expected, confirmed, pending in cases:
            with self.subTest(states=states):
                receipts = [dict(status=state, sha256=part['sha256'], bytes=part['bytes'],
                                 delivery_ref='delivery:synthetic-'+str(i))
                            for i, (part, state) in enumerate(zip(parts, states), 1)]
                with patch.object(self.pkg, 'build', return_value=package), \
                        patch.object(self.pub, 'publish', side_effect=receipts) as publish:
                    r = self.assert_response(self.service.export_moodle_materials('bundle:synthetic'),
                                             'ok' if expected == 'delivered' else 'unknown')
                self.assertEqual(publish.call_count, 3)
                self.assertEqual(r['data']['delivery']['status'], expected)
                self.assertEqual(r['data']['delivery']['confirmed_parts'], confirmed)
                self.assertEqual(r['pending_count'], pending)
                if expected != 'delivered':
                    self.assertIn('delivery_'+expected, r['coverage_gaps'])

    def test_large_original_private_adoption(self):
        data = b's'* (6*1024*1024)
        sha = hashlib.sha256(data).hexdigest()
        root = Path(self.host['staging_dir']); root.mkdir()
        p = root / 'synthetic.pdf'; p.write_bytes(data)
        self.core.staged['staging:synthetic'] = p
        r = result({'object_ref': REF, 'originals': [{'staging_ref': 'staging:synthetic', 'sha256': sha, 'size': len(data)}]})
        r['evidence'] = [evidence(sha)]
        self.node.response = r
        response = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'ok')
        calls = [x for n, x in self.core.calls if n == 'adopt_original']
        self.assertEqual(calls[0]['staging_ref'], 'staging:synthetic')
        self.assertEqual(calls[0]['size'], len(data))
        self.assertEqual(response['evidence'][0]['blob_ref'], 'blob:'+sha)
        self.assertNotIn(str(root), json.dumps(response))
        self.assertNotIn('staging:synthetic', json.dumps(response))
        self.assertEqual(hashlib.sha256((Path(self.core.store.blob_dir)/sha).read_bytes()).hexdigest(), sha)

    def test_partial_bundle_explicit_incomplete(self):
        self.node.response = result({'bundle': bundle(False)}, 'partial')
        r = self.assert_response(self.service.get_moodle_assignment_bundle(object_ref=REF, freshness='current'), 'unknown')
        self.assertFalse(r['data']['complete'])
        self.assertTrue(r['coverage_gaps'])

    def n1_snapshot_read(self):
        raw = b'<div><time datetime="2026-10-15T04:00:00Z">Due</time></div>'
        sha = hashlib.sha256(raw).hexdigest()
        root = Path(self.host['staging_dir']); root.mkdir()
        staged = root / 'date.html'; staged.write_bytes(raw)
        ev = dict(evidence(sha, 'staging:date.html'), kind='web_snapshot', mime='text/html', original_name=None)
        self.core.staged[ev['blob_ref']] = staged
        content = bundle()
        content['components'].append(dict(name='dates', status='fetched', data={'due': None}, evidence_refs=[ev]))
        content['coverage']['items'].append(dict(name='dates', status='fetched'))
        content['evidence_refs'] = [ev]
        value = result(dict(object_ref=REF, content=content, originals=[dict(staging_ref=ev['blob_ref'], sha256=sha, size=len(raw))]))
        value['evidence'] = [ev]
        self.node.response = value
        return sha, raw

    def test_n1_snapshot_adoption_keeps_kind_source_and_public_date_evidence(self):
        sha, raw = self.n1_snapshot_read()
        r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'ok')
        dates = next(c for c in r['data']['content']['components'] if c['name'] == 'dates')
        self.assertTrue(r['data']['complete'])
        self.assertEqual(dates['evidence_refs'][0]['blob_ref'], 'blob:'+sha)
        self.assertEqual(dates['evidence_refs'][0]['kind'], 'web_snapshot')
        self.assertEqual(dates['evidence_refs'][0]['source_ref'], REF)
        self.assertEqual((Path(self.core.store.blob_dir)/sha).read_bytes(), raw)
        self.assertNotIn('staging:', json.dumps(r)); self.assertNotIn(str(self.tmp.name), json.dumps(r))

    def test_n1_snapshot_adoption_outage_marks_read_content_incomplete_and_sanitizes(self):
        self.n1_snapshot_read(); self.core.offline = True
        r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'unknown')
        self.assertEqual(r['pending_count'], 1)
        self.assertFalse(r['data']['complete'])
        self.assertFalse(r['data']['content']['coverage']['complete_within_scope'])
        self.assertTrue(any('adoption_pending' in gap for gap in r['coverage_gaps']))
        dates = next(c for c in r['data']['content']['components'] if c['name'] == 'dates')
        self.assertEqual(dates['evidence_refs'], [])
        self.assertNotIn('staging:', json.dumps(r)); self.assertNotIn(str(self.tmp.name), json.dumps(r))

    def test_cached_age(self):
        for age, expected in ((30, 'ok'), (90, 'unknown')):
            from datetime import timedelta
            self.core.cached = {'result': result({'object_ref': REF}), 'as_of': (clock()-timedelta(seconds=age)).isoformat()}
            r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='cached'), expected)
            self.assertEqual(r['freshness_s'], age)
            if age > 60:
                self.assertTrue(any(g.startswith('cached_as_of:') for g in r['coverage_gaps']))
        self.assertEqual(self.node.calls, [])

    def test_empty_unknown_unavailable_and_authorization(self):
        for outcome, status in (('empty', 'empty'), ('partial', 'unknown'), ('login_required', 'unavailable'), ('denied', 'unavailable')):
            self.node.response = result(None, outcome)
            r = self.assert_response(self.service.search_moodle(query='A2', freshness='current'), status)
            if outcome == 'login_required':
                self.assertEqual(r['error']['code'], 'needs_authorization')
            if outcome == 'denied':
                self.assertEqual(r['error']['code'], 'synthetic_failure')
            if status == 'empty':
                self.assertEqual(r['coverage_gaps'], [])

    def test_explicit_missing_object_is_unknown(self):
        self.node.response = result(None, 'empty')
        r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'unknown')
        self.assertTrue(any(g.startswith('not_found:') for g in r['coverage_gaps']))

    def test_core_down_spools_after_remote_io(self):
        self.core.offline = True
        r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'unknown')
        self.assertEqual(r['pending_count'], 1)
        self.assertIn('not_persisted:spooled', r['coverage_gaps'])
        files = list((Path(self.host['spool_dir'])/'moodle').glob('*.json'))
        self.assertEqual(len(files), 1)
        contracts.validate_envelope(json.loads(files[0].read_text()))
        self.assertEqual(len(self.node.calls), 1)

    def test_long_bundle_jobs_and_dedupe(self):
        self.host['limits']['bundle_estimate_s'] = 20
        r = self.assert_response(self.build().get_moodle_assignment_bundle(object_ref=REF, freshness='force'), 'unknown')
        self.assertEqual(r['data']['job_ref'], 'job:synthetic')
        self.assertEqual(r['pending_count'], 1)
        self.assertEqual(self.node.calls, [])
        self.assertEqual(self.core.calls[0][1]['kind'], 'moodle_bundle')

    def test_ambiguous_query_never_guesses(self):
        self.node.response = result({'candidates': [REF, dict(REF, object_id=3002)]})
        r = self.assert_response(self.service.get_moodle_assignment_bundle(query='A2', freshness='current'), 'unknown')
        self.assertEqual(len(r['data']['candidates']), 2)
        self.assertEqual([c[0] for c in self.node.calls], ['catalog'])

    def test_core_calls_only_allowlist_no_db_access(self):
        self.service.search_moodle(query='A2', freshness='current')
        self.service.export_moodle_materials(bundle_ref='bundle:synthetic')
        self.assertLessEqual({n for n, _ in self.core.calls}, {'ingest', 'adopt_original', 'read_cached', 'resolve_bundle', 'enqueue_job'})
        source = inspect.getsource(self.module)
        for forbidden in ('import sqlite3', 'ASSISTHUB_DB_PATH', 'ASSISTHUB_BLOB_DIR'):
            self.assertNotIn(forbidden, source)

    def test_failure_strings_are_redacted(self):
        self.node.response = result(None, 'unavailable')
        self.node.response['error']['message'] = 'cookie=FAKE_SECRET /private/synthetic'
        r = self.assert_response(self.service.search_moodle(query='A2', freshness='current'), 'unavailable')
        self.assertNotIn('FAKE_SECRET', json.dumps(r))
        self.assertNotIn('/private/synthetic', json.dumps(r))

    def test_freshness_scope_types_and_bundle_xor(self):
        for params in ({'query': 'A2', 'freshness': 'newest'}, {'query': 'A2', 'scope': {'other': 'x'}},
                       {'query': 'A2', 'scope': {'course': 3}}):
            self.assert_response(self.service.search_moodle(**params), 'unavailable')
        for params in ({}, {'object_ref': REF, 'query': 'A2'}, {'object_ref': REF, 'include_personal': 'yes'}):
            self.assert_response(self.service.get_moodle_assignment_bundle(**params), 'unavailable')
        self.assertEqual(self.node.calls, [])

    def test_gateway_cross_account_is_rejected_before_write(self):
        self.node.response = result({'object_ref': dict(REF, account_ref='other')})
        self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'unavailable')
        self.assertEqual(self.core.calls, [])

    def test_cache_cross_account_and_missing(self):
        r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='cached'), 'unknown')
        self.assertIn('cache_miss', r['coverage_gaps'])
        self.core.cached = {'result': result({'object_ref': dict(REF, account_ref='other')}), 'as_of': NOW}
        self.assert_response(self.service.read_moodle(object_ref=REF, freshness='cached'), 'unavailable')
        self.assertEqual(self.node.calls, [])

    def test_spool_full_is_unavailable(self):
        self.core.offline = True
        self.host['limits']['spool_max_files'] = 0
        self.assert_response(self.build().read_moodle(object_ref=REF, freshness='current'), 'unavailable')

    def test_ingest_rejected_is_not_spooled_or_ok(self):
        def reject(env):
            return dict(receipt_id=None, idempotency_key=env['idempotency_key'], status='rejected',
                        content_hash=env['content_hash'], recorded_at=NOW, detail='synthetic reject')
        self.core.ingest = reject
        self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'unavailable')
        self.assertFalse(list((Path(self.host['spool_dir'])/'moodle').glob('*.json')))

    def test_export_exception_never_retries(self):
        calls = []
        def publish(*args):
            calls.append(args)
            raise TimeoutError('FAKE_SECRET /private/synthetic')
        self.pub.publish = publish
        r = self.assert_response(self.service.export_moodle_materials(bundle_ref='bundle:synthetic'), 'unknown')
        self.assertEqual(len(calls), 1)
        self.assertNotIn('FAKE_SECRET', json.dumps(r))

    def test_embedded_staging_path_not_returned(self):
        self.node.response = result({'object_ref': REF, 'note': 'Saved at '+self.host['staging_dir']+'/synthetic.pdf'})
        r = self.service.read_moodle(object_ref=REF, freshness='current')
        self.assertNotIn(self.host['staging_dir'], json.dumps(r))

    def test_adopt_outage_preserves_spooled_metadata(self):
        data = b'synthetic original'
        sha = hashlib.sha256(data).hexdigest()
        root = Path(self.host['staging_dir']); root.mkdir()
        p = root/'synthetic.pdf'; p.write_bytes(data)
        self.core.staged['staging:synthetic'] = p
        self.core.offline = True
        self.node.response = result({'object_ref': REF, 'originals': [
            {'staging_ref': 'staging:synthetic', 'sha256': sha, 'size': len(data)}]})
        self.node.response['evidence'] = [evidence(sha)]
        r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'unknown')
        self.assertEqual(r['pending_count'], 1)
        self.assertIn('not_persisted:spooled', r['coverage_gaps'])
        self.assertNotIn('staging:synthetic', json.dumps(r))
        files = list((Path(self.host['spool_dir'])/'moodle').glob('*.json'))
        self.assertEqual(len(files), 1)
        e = json.loads(files[0].read_text())
        self.assertEqual(e['payload']['content']['originals'][0]['staging_ref'], 'staging:synthetic')

    def test_remote_io_before_core_writes(self):
        events = []
        node_call, ingest = self.node.call, self.core.ingest
        def remote(*args, **kw):
            events.append('remote'); return node_call(*args, **kw)
        def persist(*args, **kw):
            events.append('ingest'); return ingest(*args, **kw)
        self.node.call, self.core.ingest = remote, persist
        self.assert_response(self.service.read_moodle(object_ref=REF, freshness='force'), 'ok')
        self.assertEqual(events, ['remote', 'ingest'])

    def test_core_protocol_unavailable_is_spooled(self):
        from assisthub_core.core_protocol import CoreUnavailable
        def unavailable(env):
            raise CoreUnavailable('synthetic unavailable')
        self.core.ingest = unavailable
        r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'unknown')
        self.assertIn('not_persisted:spooled', r['coverage_gaps'])

    def test_output_locator_preserves_shared_evidence_shape(self):
        from adapters.moodle_gateway.contract import validate_evidence_ref
        ev = evidence('a'*64, 'snapshot:synthetic')
        ev.update(kind='web_snapshot', locators=[{'kind': 'dom_path', 'path': '#synthetic'}])
        self.node.response = result({'object_ref': REF})
        self.node.response['evidence'] = [ev]
        r = self.assert_response(self.service.read_moodle(object_ref=REF, freshness='current'), 'ok')
        validate_evidence_ref(r['evidence'][0])


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('adapters.moodle_gateway.mcp_server')

    def test_schema_five_closed_tools(self):
        tools = self.module.handle({'id': 1, 'method': 'tools/list'})['result']['tools']
        self.assertEqual({t['name'] for t in tools}, set(NAMES))
        for tool in tools:
            self.assertIs(tool['inputSchema']['additionalProperties'], False)
            for field in ('cookie', 'host', 'chat_id', 'path'):
                self.assertNotIn(field, tool['inputSchema']['properties'])

    def test_no_config_process_survives_multiple_calls(self):
        requests = [{'jsonrpc': '2.0', 'id': i, 'method': 'tools/call', 'params': {'name': n, 'arguments': {}}} for i, n in enumerate(NAMES, 1)]
        requests.append({'id': 10, 'method': 'ping'})
        with patch.dict(os.environ, {}, clear=True):
            env = dict(PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='core:.')
            proc = subprocess.run([sys.executable, '-m', 'adapters.moodle_gateway.mcp_server'],
                input=''.join(json.dumps(r)+'\n' for r in requests), text=True, capture_output=True, env=env, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(replies), 6)
        for reply in replies[:5]:
            r = json.loads(reply['result']['content'][0]['text'])
            self.assertEqual(r['status'], 'unavailable')
            self.assertEqual(r['error']['code'], 'not_configured')

    def test_private_config_factory_and_malformed_config(self):
        config = dict(host_context('/tmp/synthetic'), node_argv=['node', 'synthetic-cli'], core_socket='/tmp/synthetic/core.sock')
        calls = []
        sentinel = object()
        def factory(c):
            calls.append(c); return sentinel
        with patch.object(self.module, 'load_json', return_value=config) as loader:
            self.assertIs(self.module.load_service(factory, environ={'MOODLE_GATEWAY_CONFIG': '/tmp/synthetic/config.json'}), sentinel)
            loader.assert_called_once_with('/tmp/synthetic/config.json')
        self.assertEqual(calls[0]['node_argv'], config['node_argv'])
        with patch.object(self.module, 'load_json', side_effect=ValueError('unsafe_host_file')):
            self.assertIsNone(self.module.load_service(factory, environ={'MOODLE_GATEWAY_CONFIG': '/tmp/synthetic/config.json'}))

    def test_malformed_stdio_does_not_end_process(self):
        from io import StringIO
        out = StringIO()
        self.module.main(stdin=StringIO('bad json\n'+json.dumps({'id': 2, 'method': 'ping'})+'\n'), stdout=out)
        responses = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(responses[0]['error']['code'], -32700)
        self.assertEqual(responses[1]['id'], 2)

    def test_config_builds_real_subprocess_client_with_injected_ports(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        core = FakeCore(tmp.name); self.addCleanup(core.store.close)
        cfg = dict(host_context(tmp.name), node_argv=cli_argv(), core_socket=str(Path(tmp.name)/'core.sock'))
        service = self.module.service_from_config(cfg, core_port=core,
            publisher=FakePublisher(), packager=FakePackager(), clock=clock)
        with patch.dict(contracts.NAMED_TOOLS, {n: 'P1' if n.startswith('export') else 'P0' for n in NAMES}):
            reply = self.module.handle({'id': 1, 'method': 'tools/call', 'params': {
                'name': 'read_moodle', 'arguments': {'object_ref': REF, 'freshness': 'current'}}}, service)
            r = json.loads(reply['result']['content'][0]['text'])
            contracts.validate_tool_response(r)
            self.assertEqual(r['status'], 'ok')
