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
    def test_V01_V02_V04_no_search_promotion_old_version_login(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as s:
                s.travel_service=TravelService(s.store,'u','chat',clock=lambda:NOW,allow_synthetic=True);c=CoreClient(p/'sock')
                snap=c.travel('start_comparison',{'query':query(),'request_key':'c'});lease=c.travel('lease_job',snap)
                r=c.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                c.travel('finish_job',dict(lease,expected_revision=r['revision']))
                snap=c.travel('read_comparison',snap);o=snap['offers'][0]
                args={'comparison_id':snap['comparison_id'],'offer_id':o['offer_id'],'expected_offer_version':2,'request_key':'v'}
                with self.assertRaises(CoreError):c.travel('prepare_verify',args)
                args['expected_offer_version']=1
                identity=dict(sender_id='u',chat_id='chat',message_id='verify1',tool='verify_flight_offer',arguments={k:v for k,v in args.items() if k!='request_key'})
                args.update(c.travel('register_ingress',identity))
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
                snapshot=client.travel('start_comparison',{'query':query(),'request_key':'recover'});lease=client.travel('lease_job',snapshot)
                receipt=client.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                client.travel('finish_job',dict(lease,expected_revision=receipt['revision']));o=client.travel('read_comparison',snapshot)['offers'][0]
                providers={'synthetic_ota_a':FakeQuote({'access_mode':'public_http'})}
                for mode in ('due','comparison'):
                    args=dict(comparison_id=snapshot['comparison_id'],offer_id=o['offer_id'],expected_offer_version=1,request_key=mode)
                    client.travel('prepare_verify',args);client.travel('lease_job',snapshot);now[0]+=timedelta(seconds=240)
                    if mode=='due':asyncio.run(run_due(client=client,providers=providers))
                    else:asyncio.run(run_comparison(snapshot,WorkerDeps(client,providers)))
                    result=asyncio.run(FlightTools(client,providers).verify(args))
                    self.assertEqual(result['status'],'login_required');self.assertEqual(result['new_offer_version'],1)
                    self.assertEqual(asyncio.run(run_due(client=client,providers=providers)),[])
