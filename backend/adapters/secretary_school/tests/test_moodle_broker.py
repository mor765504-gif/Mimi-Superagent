from core.tests.authority_fixture import school_binding
"""Synthetic signed school -> real broker socket -> Core registry boundary."""
import asyncio
import copy
import json
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from assisthub_core import contracts
from assisthub_core.store import Store
from assisthub_core.tools.moodle_gateway import TOOL_SPECS
from adapters.secretary_school import core_port, mcp_server, preflight
from adapters.secretary_school.broker import BrokerClient, BrokerServer
from adapters.secretary_school.runtime import SchoolBroker, AuthenticatedBridge
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.capability_contracts import CapabilityResult

P0 = ('search_moodle', 'read_moodle', 'get_moodle_assignment_bundle', 'get_moodle_changes')
LEARNING = {'enroll_learning_book', 'study_book', 'get_learning_progress',
            'query_learned_material', 'manage_learning'}
REF = {'course_id': 1, 'kind': 'assignment', 'object_id': '2'}
ARGS = ({'query': 'synthetic'}, {'object_ref': REF}, {'query': 'synthetic A2'}, {})
ROOT = Path(__file__).resolve().parents[3]


class MoodleBrokerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp', prefix='mg-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(self.store.close)
        self.signer = TurnSigner(b'x'*32, owner='owner', chat='chat')
        self.verifier = TurnVerifier(b'x'*32, owner='owner', chat='chat')
        self.event = dict(sender='owner', chat='chat', profile='secretary-school',
                          event_id='synthetic-turn', text='Read the synthetic course')
        self.port = Mock()
        self.broker = SchoolBroker(self.store, self.verifier, provider_env={},
                                  spool_dir=self.root/'usage')
        self.broker.moodle = self.port

    def call(self, name, args, credential=None):
        credential = credential or self.signer.issue(self.event, name, args)
        return asyncio.run(self.broker.call(name, args, credential))

    def response(self, name, status='unknown'):
        sample = json.loads((ROOT/'adapters/capability_contracts/fixtures/valid.json').read_text())['samples']['CapabilityResult']
        capability = CapabilityResult.from_dict(sample).to_dict()
        return contracts.make_tool_response(name, status, '2026-10-04T00:00:00Z',
            data=None if status == 'unavailable' else {'catalog': [], 'capability_result': capability},
            coverage_gaps=[] if status == 'empty' else ['rubric:not_checked'], error='synthetic' if status == 'unavailable' else None)

    def test_exact_four_core_schemas_and_signed_results_pass_through(self):
        self.assertEqual(set(mcp_server.TOOLS), LEARNING | set(P0))
        for spec in TOOL_SPECS:
            if spec['name'] in P0:
                self.assertEqual(mcp_server.TOOLS[spec['name']], spec['inputSchema'])
        for name, args in zip(P0, ARGS):
            result = self.response(name)
            self.port.call.return_value = result
            self.assertIs(self.call(name, args), result)
            self.port.call.assert_called_with(name, args)

    def test_unauthenticated_tampered_expired_replayed_and_wrong_owner_rejected(self):
        name, args = P0[0], ARGS[0]
        cred = self.signer.issue(self.event, name, args)
        tampered = copy.deepcopy(cred); tampered['mac'] = '0'*64
        foreign = TurnSigner(b'x'*32, owner='other', chat='chat').issue(
            dict(self.event, sender='other'), name, args)
        expired = TurnSigner(b'x'*32, owner='owner', chat='chat', clock=lambda: 1).issue(self.event, name, args)
        for value in (None, {}, tampered, foreign, expired):
            result = asyncio.run(self.broker.call(name, args, value))
            self.assertEqual(result['status'], 'failed')
        self.assertEqual(asyncio.run(self.broker.call(name, dict(args, query='changed'), cred))['status'], 'failed')
        self.port.call.assert_not_called()
        self.port.call.return_value = self.response(name)
        self.assertEqual(self.call(name, args, cred)['status'], 'unknown')
        self.assertEqual(self.call(name, args, cred)['status'], 'failed')
        self.port.call.assert_called_once()

    def test_fifth_export_and_arbitrary_core_tools_rejected(self):
        for name in ('export_moodle_materials', 'get_moodle_assignments', 'get_system_overview', 'record_task'):
            self.assertEqual(self.call(name, {})['status'], 'failed')
        self.port.call.assert_not_called()

    def test_schema_unions_null_xor_and_injected_binding_rejection(self):
        self.port.call.return_value = self.response(P0[0])
        self.assertEqual(self.call(P0[0], {'query': '', 'scope': None, 'freshness': 'cached'})['status'], 'unknown')
        self.assertEqual(self.call(P0[0], {'query':'x'*3000})['status'], 'unknown')
        self.assertEqual(self.call(P0[1], {'object_ref': REF})['status'], 'unknown')
        for name, args in ((P0[0], {'query':'x','owner_ref':'other'}),
                           (P0[0], {'query':'x','scope':{'host':'private'}}),
                           (P0[1], {'object_ref':dict(REF, object_id=True)}),
                           (P0[2], {}), (P0[2], {'query':'x','object_ref':REF}),
                           (P0[0], {'query':'x','freshness':'invented'})):
            self.assertEqual(self.call(name, args)['status'], 'failed')

    def assert_status_passthrough(self, bridge):
        for status in contracts.TOOL_STATUSES:
            response = self.response(P0[0], status)
            self.port.call.return_value = response
            args = dict(ARGS[0], _school_turn=self.signer.issue(self.event, P0[0], ARGS[0]))
            wire = asyncio.run(bridge.handle({'id':1,'method':'tools/call',
                'params':{'name':P0[0],'arguments':args}}))
            self.assertEqual(json.loads(wire['result']['content'][0]['text']), response)
            self.assertEqual(wire['result']['isError'], status == 'unavailable')
        self.assertEqual(asyncio.run(bridge.call_tool(P0[0], ARGS[0]))['status'], 'failed')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_enrollments').fetchone()[0], 0)

    def test_mcp_signed_broker_preserves_all_statuses_without_learning_or_provider(self):
        self.assert_status_passthrough(AuthenticatedBridge(self.verifier, self.broker))

    def test_client_core_status_validation_on_synthetic_wire(self):
        for status in contracts.TOOL_STATUSES:
            result = self.response(P0[0], status)
            connection = Mock()
            connection.__enter__ = Mock(return_value=connection)
            connection.__exit__ = Mock(return_value=False)
            connection.makefile.return_value = io.BytesIO(json.dumps(result).encode()+b'\n')
            with patch('adapters.secretary_school.broker.socket.socket', return_value=connection):
                self.assertEqual(BrokerClient('/synthetic/broker').call_sync(P0[0],ARGS[0],{}),result)
        for wrong in (dict(result, tool='read_moodle'), dict(result, data={}),
                      {'status':'unavailable','error':'incomplete'}):
            connection.makefile.return_value = io.BytesIO(json.dumps(wrong).encode()+b'\n')
            with patch('adapters.secretary_school.broker.socket.socket', return_value=connection), self.assertRaises(ValueError):
                BrokerClient('/synthetic/broker').call_sync(P0[0],ARGS[0],{})

    def test_legacy_unsigned_bridge_fails_closed_for_moodle(self):
        core = Mock()
        service = SimpleNamespace(core=core)
        self.assertEqual(asyncio.run(mcp_server.Bridge(service).call_tool(P0[3], {}))['status'], 'failed')
        core.call.assert_not_called()

    def test_unconfigured_or_exceptional_moodle_never_claims_success(self):
        self.broker.moodle = None
        self.assertEqual(self.call(P0[0], ARGS[0])['status'], 'unavailable')
        self.broker.moodle = self.port
        self.port.call.side_effect = TimeoutError('synthetic')
        self.assertEqual(self.call(P0[0], ARGS[0])['status'], 'unknown')

    def test_core_runtime_injects_the_owner_bound_internal_port(self):
        from adapters.secretary_school import core_runtime
        config = {'source_root':str(ROOT),'school_user':'synthetic-school',
            'core_turn_key_file':'synthetic-key','owner':'owner','chat':'chat','usage_spool':'synthetic-spool',
            'broker_socket':'synthetic-broker','core':{'db':'synthetic-db','blobs':'synthetic-blobs',
            'socket':'synthetic-core','host_socket':'synthetic-host'},
            'moodle_gateway':{'owner_ref':'owner'},'release':{'root':'synthetic-release','targets':{},
            'hermes_python':'synthetic-python','hermes_source':'synthetic-hermes','tools':[],
            'scenario_command':['synthetic-probe']}}
        core = SimpleNamespace(store=self.store, services=SimpleNamespace(release=Mock()),
            moodle_gateway_owner_ref='owner', tool_scope='shared', moodle_gateway=Mock())
        with patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+1)), \
             patch.object(core_runtime,'load_key',return_value=b'x'*32), \
             patch.object(core_runtime,'HermesDiscovery'), patch.object(core_runtime,'release_factory'), \
             patch.object(core_runtime,'TrustedScenarioCommand'), \
             patch('adapters.moodle_gateway.runtime.runtime_factory'), \
             patch('assisthub_core.skills_release.runtime.refresh_visibility'), \
             patch('assisthub_core.server.CoreServer',return_value=core), \
             patch.object(core_runtime,'BrokerServer') as ipc:
            actual, _ = core_runtime.build_runtime(config, provider_env={})
        self.assertIs(actual, core)
        broker = ipc.call_args.args[1]
        self.assertIsInstance(broker.moodle, core_port.MoodleCorePort)
        self.assertIs(broker.moodle.core, core)
        self.assertEqual(broker.moodle.owner, 'owner')

    def test_internal_port_uses_registry_with_bound_owner_no_socket_or_command(self):
        core = SimpleNamespace(store=self.store, moodle_gateway_owner_ref='owner',
            tool_owner_ref='legacy', tool_scope='shared', moodle_gateway=Mock())
        core.moodle_gateway.host = {'owner_ref':'owner','scope':'shared','account_ref':'test-account'}
        response = self.response(P0[0]); core.moodle_gateway.search_moodle.return_value = response
        port = core_port.MoodleCorePort(core,owner='owner',binding_ref=school_binding(core,'owner'))
        with patch('assisthub_core.core_protocol.CoreClient', side_effect=AssertionError('no socket')):
            self.assertIs(port.call(P0[0], ARGS[0]), response)
        with self.assertRaises(ValueError): port.call('export_moodle_materials', {'bundle_ref':'x'})
        with self.assertRaises(ValueError): core_port.MoodleCorePort(core,owner='other',binding_ref=school_binding(core,'other'))

    def test_preflight_exact_include_and_explicit_optional_core_route(self):
        config = json.loads((ROOT/'deploy/hermes/secretary-school/config.sample.yaml').read_text())
        self.assertTrue(preflight.school_mcp_allowlist(config))
        entry = config['mcp_servers']['secretary-school']
        self.assertEqual(set(entry['tools']['include']), LEARNING | set(P0))
        for name in ('export_moodle_materials', 'get_moodle_assignments', P0[0]):
            altered = copy.deepcopy(config)
            altered['mcp_servers']['secretary-school']['tools']['include'].append(name)
            self.assertFalse(preflight.school_mcp_allowlist(altered))
        config['mcp_servers']['moodle-core']['enabled'] = True
        for surface in ('cli','feishu'): config['platform_toolsets'][surface].append('mcp-moodle-core')
        # MG2 preserves the original explicitly enabled, strictly configured
        # optional route; the nine-tool broker include does not disable it.
        self.assertTrue(preflight.school_mcp_allowlist(config))
        config['mcp_servers']['moodle-core']['env']['ASSISTHUB_CORE_SOCKET'] = '/synthetic/unapproved.sock'
        self.assertFalse(preflight.school_mcp_allowlist(config))


class RealSocketTests(unittest.TestCase):
    """Required real transport check; EPERM is FAIL, never a skip/fallback."""
    setUp = MoodleBrokerTests.setUp
    response = MoodleBrokerTests.response
    assert_status_passthrough = MoodleBrokerTests.assert_status_passthrough

    def test_real_socket_status_passthrough(self):
        server = BrokerServer(self.root/'b.sock', self.broker, school_uid=os.geteuid())
        server.start(); self.addCleanup(server.stop)
        self.assert_status_passthrough(AuthenticatedBridge(self.verifier, BrokerClient(self.root/'b.sock')))
