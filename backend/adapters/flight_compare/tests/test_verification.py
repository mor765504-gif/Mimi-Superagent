from core.tests.travel_fixture import authorized_args, ingress, travel_write
import tempfile,unittest
from pathlib import Path
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient,CoreError
from assisthub_core.travel.service import TravelService
from core.tests.test_travel_contracts import query,offer,NOW
from adapters.flight_compare.mcp_server import FlightTools
from adapters.flight_compare.providers.base import FlightProvider

class FakeQuote(FlightProvider):
    async def quote(self,off,ctx):return {'status':'login_required','required_user_action':'normal_login_needed'}

class Verification(unittest.TestCase):
    def test_supplier_enriches_unknown_terms_and_keeps_search_history(self):
        import asyncio,copy
        from adapters.flight_compare.tests.test_agoda import AgodaQuote
        from adapters.flight_compare.providers.agoda import normalize_quote
        from adapters.flight_compare.tests.test_agoda import query as agoda_query
        raw,old=AgodaQuote().sample()
        quote=normalize_quote(raw,old,NOW.isoformat(),'Agoda International (Hong Kong) Limited')
        class Provider(FlightProvider):
            async def quote(self,off,ctx):return copy.deepcopy(quote)
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as s:
                s.travel_service=TravelService(s.store,'u','chat',clock=lambda:NOW,allow_synthetic=True);c=CoreClient(p/'sock')
                q=agoda_query();q['provider_scope']=['agoda']
                snap=travel_write(c.travel, 'start_comparison', {'query':q,'request_key':'agoda'}, owner='u');lease=c.travel('lease_job',snap)
                r=c.travel('record_provider_result',dict(lease,provider_id='agoda',status='success',offers=[old]))
                c.travel('finish_job',dict(lease,expected_revision=r['revision']))
                stored=c.travel('read_comparison',snap)['offers'][0]
                args=dict(comparison_id=snap['comparison_id'],offer_id=stored['offer_id'],expected_offer_version=1,request_key='quote')
                args=authorized_args(c.travel,'prepare_verify',args,owner='u')
                result=asyncio.run(FlightTools(c,{'agoda':Provider({'access_mode':'public_browser'})}).verify(args))
                self.assertEqual(result['status'],'success');self.assertEqual(result['new_offer_version'],2)
                latest=c.travel('read_comparison',snap)['offers'][0]
                self.assertEqual(latest['fare_brand'],'Economy Light');self.assertEqual(latest['observation_stage'],'supplier_quote')
                self.assertEqual(latest['display_price'],367609);self.assertIsNone(latest['cash_due_now_estimate'])
                self.assertEqual(s.store.conn.execute('SELECT count(*) FROM travel_offers').fetchone()[0],2)
                # A known product change is still forbidden, even after enrichment is supported.
                quote['offer']['fare_brand']='Economy Flex'
                args.update(expected_offer_version=2,request_key='wrong-product')
                args=authorized_args(c.travel,'prepare_verify',args,owner='u')
                with self.assertRaises(CoreError):asyncio.run(FlightTools(c,{'agoda':Provider({'access_mode':'public_browser'})}).verify(args))
    def test_V01_V02_V04_no_search_promotion_old_version_login(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as s:
                s.travel_service=TravelService(s.store,'u','chat',clock=lambda:NOW,allow_synthetic=True);c=CoreClient(p/'sock')
                snap=travel_write(c.travel, 'start_comparison', {'query':query(),'request_key':'c'}, owner='u');lease=c.travel('lease_job',snap)
                r=c.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                c.travel('finish_job',dict(lease,expected_revision=r['revision']))
                snap=c.travel('read_comparison',snap);o=snap['offers'][0]
                args={'comparison_id':snap['comparison_id'],'offer_id':o['offer_id'],'expected_offer_version':2,'request_key':'v'}
                with self.assertRaises(CoreError):travel_write(c.travel, 'prepare_verify', args, owner='u')
                args['expected_offer_version']=1
                identity=dict(sender_id='u',chat_id='chat',message_id='verify1',tool='verify_flight_offer',arguments={k:v for k,v in args.items() if k!='request_key'})
                args.update(ingress(c.travel, identity))
                tools=FlightTools(c,{'synthetic_ota_a':FakeQuote({'access_mode':'public_http'})})
                result=tools.call('verify_flight_offer',args)
                self.assertEqual(result['data']['status'],'login_required');self.assertEqual(result['data']['observation_stage'],'supplier_quote')
                self.assertEqual(result['data']['new_offer_version'],1)
                self.assertEqual(tools.call('verify_flight_offer',args)['data'],result['data'])
                read=c.travel('read_comparison',snap);self.assertEqual(len(read['offers']),1)
    def test_real_socket_recovers_original_verify_binding(self):
        import asyncio
        from datetime import timedelta
        from adapters.flight_compare.worker import run_due
        from adapters.flight_compare.orchestrator import run_comparison,WorkerDeps
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td);now=[NOW]
            with CoreServer(p/'db',p/'blobs',p/'sock') as server:
                server.travel_service=TravelService(server.store,'u','chat',clock=lambda:now[0],allow_synthetic=True);client=CoreClient(p/'sock')
                snapshot=travel_write(client.travel, 'start_comparison', {'query':query(),'request_key':'recover'}, owner='u');lease=client.travel('lease_job',snapshot)
                receipt=client.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                client.travel('finish_job',dict(lease,expected_revision=receipt['revision']));o=client.travel('read_comparison',snapshot)['offers'][0]
                providers={'synthetic_ota_a':FakeQuote({'access_mode':'public_http'})}
                for mode in ('due','comparison'):
                    args=dict(comparison_id=snapshot['comparison_id'],offer_id=o['offer_id'],expected_offer_version=1,request_key=mode)
                    args=authorized_args(client.travel, 'prepare_verify', args, owner='u');client.travel('prepare_verify',args);client.travel('lease_job',snapshot);now[0]+=timedelta(seconds=240)
                    if mode=='due':asyncio.run(run_due(client=client,providers=providers))
                    else:asyncio.run(run_comparison(snapshot,WorkerDeps(client,providers)))
                    result=asyncio.run(FlightTools(client,providers).verify(args))
                    self.assertEqual(result['status'],'login_required');self.assertEqual(result['new_offer_version'],1)
                    self.assertEqual(asyncio.run(run_due(client=client,providers=providers)),[])
