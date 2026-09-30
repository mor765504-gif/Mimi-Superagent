from core.tests.travel_fixture import ingress
import tempfile
import unittest
from pathlib import Path
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient,CoreError
from assisthub_core.travel.service import TravelService
from assisthub_core.contracts import validate_tool_response
from core.tests.test_travel_contracts import query,NOW
from adapters.flight_compare.mcp_server import FlightTools,TOOL_SPECS,validate_arguments

class MCP(unittest.TestCase):
    def test_precise_five_and_branches(self):
        self.assertEqual({t['name'] for t in TOOL_SPECS},{'compare_flights','verify_flight_offer','import_travel_offer','manage_flight_watch','get_flight_comparison'})
        for args in ({'operation':'create'},{'operation':'pause','watch_id':'w'},{'operation':'update','watch_id':'w','expected_version':1,'request_key':'k'}):
            with self.assertRaises(ValueError):validate_arguments('manage_flight_watch',args)
        with self.assertRaises(ValueError):validate_arguments('get_flight_comparison',{'owner':'other'})
    def test_trusted_request_material_and_owner(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as server:
                server.travel_service=TravelService(server.store,'u','chat',clock=lambda:NOW,allow_synthetic=True)
                client=CoreClient(p/'sock');tools=FlightTools(client,run_workers=False)
                args={'query':query(),'request_key':'invented'}
                r=tools.call('compare_flights',args);self.assertEqual(r['status'],'unavailable')
                trusted=ingress(client.travel, {'sender_id':'u','chat_id':'chat','message_id':'m1','tool':'compare_flights','arguments':{'query':query()}})
                args['request_key']=trusted['request_key'];r=tools.call('compare_flights',args);validate_tool_response(r)
                self.assertEqual(r['data']['comparison_id'],tools.call('compare_flights',args)['data']['comparison_id'])
                args['query']['adults']=2;self.assertEqual(tools.call('compare_flights',args)['status'],'unavailable')
                with self.assertRaises(CoreError):ingress(client.travel, {'sender_id':'other','chat_id':'chat','message_id':'m2','tool':'compare_flights','arguments':{}})
                for material in ('/etc/passwd','file:///tmp/a','unknown'):
                    with self.assertRaises(CoreError):client.travel('resolve_material',{'material_ref':material})
                material=client.travel('register_material',{'sender_id':'u','chat_id':'chat','message_id':'m3','kind':'text','content':'满1000减80'})
                self.assertEqual(client.travel('resolve_material',material)['content'],'满1000减80')
    def test_sources_view_catalog_without_query_and_two_current_successes(self):
        from adapters.flight_compare.providers.registry import registry
        class Client:
            snapshot={'status':'missing','offers':[]}
            def travel(self,op,args):return dict(self.snapshot)
        client=Client();tools=FlightTools(client,run_workers=False)
        def read_sources():
            import json
            args={'view':'sources'};sources=[]
            while args is not None:
                validate_arguments('get_flight_comparison',args)
                response=tools.call('get_flight_comparison',args)
                self.assertNotEqual(response['status'],'unavailable',response)
                self.assertLess(len(json.dumps(response,ensure_ascii=False)),16000)
                sources.extend(response['data']['sources']);args=response['data']['next_page']
            return {'sources':sources}
        result=read_sources()
        self.assertEqual(len(result['sources']),18)
        self.assertTrue(all(s['current_query']['status']=='not_requested' and s['current_query']['reason']=='no_comparison' for s in result['sources']))
        client.snapshot={'status':'complete','comparison_id':'c','coverage':{'sources':[{'provider_id':pid,'status':'success','searched_at':NOW.isoformat()} for pid in ('google_flights','tongcheng')]}}
        result=read_sources();items={s['provider_id']:s for s in result['sources']}
        self.assertEqual(len(items),18)
        for pid in ('google_flights','tongcheng'):self.assertEqual(items[pid]['current_query']['status'],'success')
        self.assertEqual(items['ctrip']['current_query']['status'],'not_requested')
        self.assertEqual(items['ctrip']['current_query']['reason'],'outside_query_scope')
        self.assertEqual(items['ctrip']['capabilities'],registry()['ctrip'].capabilities())
        self.assertNotIn('searched_at',items['ctrip']['current_query'])
    def test_material_identity_includes_kind_and_reuses_blob(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as server:
                server.travel_service=TravelService(server.store,'u','chat',clock=lambda:NOW)
                client=CoreClient(p/'sock');args={'sender_id':'u','chat_id':'chat','message_id':'same-event','content':'满1000减80'}
                text=client.travel('register_material',dict(args,kind='text'))
                forwarded=client.travel('register_material',dict(args,kind='forwarded_message'))
                self.assertNotEqual(text,forwarded)
                for kind,handle in [('text',text),('forwarded_message',forwarded)]:
                    self.assertEqual(client.travel('register_material',dict(args,kind=kind)),handle)
                    self.assertEqual(client.travel('resolve_material',handle)['kind'],kind)
                self.assertEqual(server.store.conn.execute('SELECT count(DISTINCT blob_sha) FROM travel_materials').fetchone()[0],1)
