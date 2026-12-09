"""Core wire contract via real handler/client, with an in-memory socket double."""
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.server import _RequestHandler
from assisthub_core.store import Store
from assisthub_core.travel.service import TravelService
from core.tests.test_travel_contracts import NOW, query

GENERIC = '可信frugal入口验证失败；未执行写入。请在专门窗口重新发起。'
CONFLICT = '本条消息已按原条件发起过一次比价，不会用改动后的条件再查；如需改条件，请让用户发一条新消息。可用 get_flight_comparison 读取已有结果。'


class WireIngress(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = Path(self.tmp.name)
        self.store = Store(p/'db', p/'blobs')
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.store.close)
        service = TravelService(self.store, 'owner', 'chat', clock=lambda: NOW)
        handler = object.__new__(_RequestHandler)
        handler.server = SimpleNamespace(store=self.store, owner_server=SimpleNamespace(travel_service=service))

        class WireSocket:
            def __enter__(sock): return sock
            def __exit__(sock, *args): pass
            def settimeout(sock, timeout): pass
            def connect(sock, path): pass
            def sendall(sock, payload):
                handler.wfile = io.BytesIO()
                handler._dispatch(payload)
                sock.response = handler.wfile.getvalue()
            def recv(sock, size):
                chunk, sock.response = sock.response[:size], sock.response[size:]
                return chunk

        # Factory accepts the real AF_UNIX/SOCK_STREAM arguments; no socket is opened.
        self.socket_patch = patch('assisthub_core.core_protocol.socket.socket', lambda *a: WireSocket())
        self.socket_patch.start(); self.addCleanup(self.socket_patch.stop)
        self.client = CoreClient('/unused')
        root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location('frugal_wire', root/'deploy/hermes/plugins/frugal_ingress/__init__.py')
        self.plugin = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.plugin)
        self.who = {'sender_id':'owner', 'chat_id':'chat', 'message_id':'message'}
        self.plugin.identity = lambda: dict(self.who)
        self.plugin.session_value = lambda name: 'frugal'
        self.plugin.client = lambda: self.client
        self.plugin.pre_llm_call(user_message='查机票')

    def gate(self, args):
        return self.plugin.pre_tool_call(tool_name='compare_flights', args=args)

    def test_same_arguments_reuse_key_and_changed_arguments_fail_closed_over_wire(self):
        args = {'query':query()}
        first = self.gate(args)
        self.assertEqual(first['action'], 'modify')
        self.assertEqual(self.gate(dict(args, request_key='model-invented')), first)
        changed = {'query':dict(query(), adults=2)}
        rejected = self.gate(changed)
        self.assertEqual(rejected, {'action':'block', 'message':CONFLICT})
        receipt = self.client.travel('register_ingress', dict(self.who, tool='compare_flights', arguments=changed))
        self.assertEqual(receipt, {'error':{'code':'message_operation_payload_conflict'}})
        self.assertNotIn('request_key', receipt)
        # Legacy callers indexing the receipt cannot dispatch; merging it cannot authorize.
        with self.assertRaises(KeyError): _ = receipt['request_key']
        for arguments in (dict(changed, **receipt), dict(changed, **receipt, request_key=first['args']['request_key'])):
            with self.assertRaises(CoreError):
                self.client.travel('authorize_tool', {'tool':'compare_flights', 'arguments':arguments})
        rows = self.store.conn.execute("SELECT payload_json FROM travel_ingress WHERE operation='compare_flights'").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0][0]), args)
        self.assertEqual(self.gate(args), first)

    def test_identity_binding_and_missing_turn_keep_generic_message(self):
        for changes in ({'sender_id':'stranger'}, {'chat_id':'wrong'}, {'message_id':'unregistered'}, {'message_id':''}):
            with self.subTest(changes=changes):
                original = self.who
                self.who = dict(original, **changes)
                try: self.assertEqual(self.gate({'query':query()}), {'action':'block','message':GENERIC})
                finally: self.who = original

    def test_remote_error_text_is_not_classified_as_conflict(self):
        with patch.object(self.client, 'travel', side_effect=CoreError('BAD_REQUEST', 'message_operation_payload_conflict')):
            self.assertEqual(self.gate({'query':query()}), {'action':'block','message':GENERIC})

    def test_plugin_turn_ingress_mcp_compare_core_replay(self):
        from adapters.flight_compare.mcp_server import FlightTools, dispatch
        gate = self.gate({'query': query()})
        tools = FlightTools(self.client, run_workers=False)
        request = {'id':1,'method':'tools/call','params':{'name':'compare_flights','arguments':gate['args']}}
        first = json.loads(dispatch(request,tools)['result']['content'][0]['text'])
        second = json.loads(dispatch(request,tools)['result']['content'][0]['text'])
        self.assertEqual(first['data']['comparison_id'], second['data']['comparison_id'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM travel_ingress WHERE operation='turn'").fetchone()[0],1)

    def test_plugin_derived_url_import_is_bound_to_turn(self):
        self.who['message_id'] = 'url-event'
        self.plugin.pre_llm_call(user_message='请查看 https://example.invalid/promotion')
        gate=self.plugin.pre_tool_call(tool_name='import_travel_offer', args={'material_type':'url','material_ref':'model-forgery'})
        self.assertEqual(gate['action'],'modify')
        # Authorization/material persistence only; never fetch the URL.
        self.assertTrue(self.client.travel('authorize_tool',dict(tool='import_travel_offer',arguments=gate['args']))['authorized'])
        material=self.client.travel('resolve_material',{'material_ref':gate['args']['material_ref']})
        self.assertEqual(material['content'],'https://example.invalid/promotion')
        result=self.client.travel('import_promotion',dict(gate['args'],candidate={'extracted_rules':[]}))
        self.assertTrue(result['stored'])

    def test_changed_card_payload_cannot_reuse_previous_turn(self):
        from core.tests.travel_fixture import travel_write
        from core.tests.test_travel_contracts import offer
        import sys
        snapshot=travel_write(self.client.travel,'start_comparison',{'query':query(),'request_key':'card-seed'})
        lease=self.client.travel('lease_job',snapshot)
        receipt=self.client.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[dict(offer(),synthetic=False,evidence_ref='fixture:evidence')]))
        self.client.travel('finish_job',dict(lease,expected_revision=receipt['revision']))
        snapshot=self.client.travel('read_comparison',snapshot)
        actions=self.client.travel('create_actions',snapshot)
        aid=next(iter(actions.values()))[0]['action_ref']
        self.who['message_id']='card-turn'
        self.plugin.pre_llm_call(user_message='/card button '+json.dumps({'frugal_action_ref':aid}))
        calls=[]
        ctx=SimpleNamespace(dispatch_tool=lambda name,args:calls.append((name,args)) or 'dispatched')
        # Only the Hermes tool-name formatter is stubbed; plugin and Core are real.
        schema=SimpleNamespace(mcp_prefixed_tool_name=lambda server,tool:server+'_'+tool)
        with patch.dict(sys.modules,{'tools.mcp_tool_schema':schema}):
            result=self.plugin.card_command('button '+json.dumps({'frugal_action_ref':'invented'}),ctx)
        self.assertEqual(calls,[])
        self.assertIn('失败',result)
