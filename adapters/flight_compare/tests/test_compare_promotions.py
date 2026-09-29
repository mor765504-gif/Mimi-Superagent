from core.tests.travel_fixture import travel_write
import asyncio,tempfile,unittest
from pathlib import Path
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient
from assisthub_core.travel.service import TravelService
from core.tests.test_travel_contracts import query,offer,NOW
from adapters.flight_compare.orchestrator import WorkerDeps,run_comparison
from adapters.flight_compare.providers.base import FlightProvider

class Provider(FlightProvider):
    def __init__(self):super().__init__({'provider_id':'synthetic_ota_a','source_group':'test','access_mode':'public_http'})
    async def search(self,q,ctx):return {'status':'success','offers':[offer()]}
async def public_source(timeout):
    return {'status':'success','text':'TRIPFLIGHT26 New Users up to USD$15 Discount on First Order Until 2026-12-31','observed_at':NOW.isoformat()}

class ComparePromotions(unittest.TestCase):
    def test_automatic_fetch_persist_rank_get_card(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as s:
                s.travel_service=TravelService(s.store,'u','chat',clock=lambda:NOW,allow_synthetic=True);c=CoreClient(p/'sock')
                q=query();q['provider_scope']=['synthetic_ota_a']
                snapshot=travel_write(c.travel, 'start_comparison', {'query':q,'request_key':'auto'}, owner='u')
                result=asyncio.run(run_comparison(snapshot,WorkerDeps(c,{'synthetic_ota_a':Provider()},promotion_fetcher=public_source)))
                self.assertEqual(result['promotion_coverage']['status'],'success')
                self.assertEqual(result['promotions'][0]['campaign_id'],'TRIPFLIGHT26')
                self.assertTrue(result['offers'][0]['pricing']['baseline'])
                self.assertEqual(result['ranked']['eligible'][0]['cash_due_now_estimate'],129000)
                read=c.travel('read_comparison',{'comparison_id':result['comparison_id'],'view':'promotions'})
                self.assertEqual(read['promotions'][0]['eligibility_status'],'conditional')
                from adapters.flight_compare.card import render_comparison
                self.assertIn('TRIPFLIGHT26',str(render_comparison(read)))
                self.assertTrue(s.store.conn.execute('SELECT count(*) FROM blobs').fetchone()[0])
    def test_conditional_watch_real_socket_fake_delivery(self):
        from core.tests.test_travel_pricing import rule
        from adapters.flight_compare.delivery import deliver
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as server:
                server.travel_service=TravelService(server.store,'u','chat',clock=lambda:NOW,allow_synthetic=True);c=CoreClient(p/'sock')
                snap=travel_write(c.travel, 'start_comparison', {'query':query(),'request_key':'conditional'}, owner='u')
                material=c.travel('register_material',{'sender_id':'u','chat_id':'chat','message_id':'terms','kind':'text','content':'测试活动规则：金额与期限明确，本人名额未知'})
                coupon=rule('conditional-coupon',quota_status='unknown',eligibility_status='conditional',evidence_ref=material['material_ref'])
                travel_write(c.travel, 'import_promotion', dict(material,comparison_id=snap['comparison_id'],request_key='import',candidate={'extracted_rules':[coupon]}), owner='u')
                lease=c.travel('lease_job',snap);receipt=c.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
                c.travel('finish_job',dict(lease,expected_revision=receipt['revision']));snap=c.travel('read_comparison',snap)
                self.assertEqual(snap['offers'][0]['pricing']['cash_best']['cash_due_now_estimate'],129000)
                watch=travel_write(c.travel, 'manage_watch', dict(operation='create',comparison_id=snap['comparison_id'],condition={'currency':'CNY','below_minor':125000,'allow_conditional':True},schedule={'interval_hours':6},expires_at='2026-10-15T00:00:00+08:00',request_key='watch'), owner='u')
                args=dict(watch,comparison_id=snap['comparison_id'],offer=snap['offers'][0]);candidate=c.travel('watch_candidate',args)
                class Lark:
                    cards=[]
                    def send_card(self,chat,card,uuid):self.cards.append(card);return 'fake-conditional-message'
                lark=Lark();self.assertEqual(deliver(c,lark,snap,candidate)['status'],'sent')
                self.assertIn('待确认机会',str(lark.cards[0]));self.assertIn('1210',str(lark.cards[0]))
                self.assertFalse(c.travel('watch_candidate',args)['notify']);deliver(c,lark,snap,candidate);self.assertEqual(len(lark.cards),1)
