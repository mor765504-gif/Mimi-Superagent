"""Focused reproductions from the single concentrated review."""
from core.tests.travel_fixture import authorized_args, travel_write
import asyncio
import unittest
from datetime import timedelta
from .test_travel_contracts import offer,query,NOW
from .test_travel_pricing import rule,allow,price
from . import test_travel_state as state
from assisthub_core.travel.pricing import price_offer
from assisthub_core.travel.ranking import rank_offers
from assisthub_core.travel.repository import dumps
from assisthub_core.travel.contracts import TravelError

class PricingReview(unittest.TestCase):
    def test_unknown_remaining_uses_is_conditional(self):
        p=price(rules=[rule('imported',remaining_uses=None)])
        self.assertEqual(p['cash_due_now_estimate'],129000)
        self.assertIn('uses_unknown',str(p['conditional']))
    def test_percent_partial_travelers_needs_allocation(self):
        o=offer();o['traveler_count']=2;o['passengers']['adults']=2;o['charges'].update(base_fare_minor=200000,tax_minor=0)
        p=price(o,[rule('p',benefit_type='instant_percent',percent='10',rounding='floor',application_scope='traveler',remaining_uses=1,eligible_travelers=1)])
        self.assertEqual(p['cash_due_now_estimate'],200000);self.assertIn('allocation',str(p['conditional']))
    def test_scoped_threshold_and_cap_need_allocation(self):
        for scope,count_key in [('traveler','eligible_travelers'),('segment','eligible_segments')]:
            for kw in ({'minimum_spend_minor':100000},{'max_discount_minor':5000}):
                p=price(rules=[rule('s',application_scope=scope,**{count_key:1},**kw)])
                self.assertEqual(p['cash_due_now_estimate'],129000);self.assertIn('allocation',str(p['conditional']))
    def test_disjoint_components_read_post_discount_order_total(self):
        o=offer();o['charges'].update(base_fare_minor=100000,tax_minor=10000)
        rules=allow(rule('a-tax',10000,eligible_charge_components=['tax'],threshold_basis='order_total_after_discounts',minimum_spend_minor=110000),rule('b-base',20000))
        p=price(o,rules);self.assertEqual(p['cash_due_now_estimate'],90000)
        self.assertIn('application_order_unknown',str(p['conditional']))
    def test_cached_discount_expiry_current_read(self):
        o=offer();rules=[rule('soon',expires_at=(NOW+timedelta(seconds=30)).isoformat())];o['pricing']=price(o,rules)
        ranked=rank_offers([o],query(),{'now':NOW+timedelta(seconds=60),'promotions':rules})
        self.assertEqual(ranked['eligible'][0]['cash_due_now_estimate'],129000)
        self.assertEqual(o['pricing']['cash_due_now_estimate'],121000)
    def test_effective_sort_selects_matching_plan(self):
        q=query();q['sort_mode']='effective_cost';rules=[rule('member',incremental_cost_minor=9900)]
        ranked=rank_offers([offer()],q,{'now':NOW,'promotions':rules});o=ranked['eligible'][0]
        self.assertEqual(o['effective_cost_estimate'],129000);self.assertEqual(o['cash_due_now_estimate'],129000)
        self.assertEqual(o['pricing']['selected_rule_versions'],[])
    def test_app_channel_is_hard_constraint(self):
        q=query();q['sales_channel']='app';o=offer();o['channel']='web'
        self.assertEqual(rank_offers([o],q,{'now':NOW})['eligible'],[])
        o['channel']='unknown';self.assertEqual(rank_offers([o],q,{'now':NOW})['eligible'],[])

class StateReview(unittest.TestCase):
    setUp=state.State.setUp
    tearDown=state.State.tearDown
    start=state.State.start
    def store_offer(self):
        c=self.start();lease=self.service.call('lease_job',c)
        r=self.service.call('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
        self.service.call('finish_job',dict(lease,expected_revision=r['revision']))
        return self.service.call('read_comparison',c)
    def add_rule(self,c,r):
        self.store.conn.execute('INSERT INTO travel_promotions VALUES (?,?,?,?,?,?)',('owner',r['rule_id'],r['version'],c['comparison_id'],None,dumps(r)))
    def watch(self,c):
        return travel_write(self.service.call, 'manage_watch', dict(operation='create',comparison_id=c['comparison_id'],condition={'currency':'CNY','below_minor':130000},schedule={'interval_hours':6},expires_at='2026-10-15T00:00:00+08:00',request_key='w'), owner='owner')
    def test_watch_uses_current_promotions_and_version(self):
        c=self.store_offer();w=self.watch(c);r=rule('coupon');self.add_rule(c,r)
        w=travel_write(self.service.call, 'manage_watch', dict(operation='update',watch_id=w['watch_id'],expected_version=w['version'],condition={'currency':'CNY','below_minor':125000},request_key='u'), owner='owner')
        args=dict(w,comparison_id=c['comparison_id'],offer=c['offers'][0])
        candidate=self.service.call('watch_candidate',args)
        self.assertTrue(candidate['notify']);self.assertEqual(candidate['price'],121000)
        r.update(version=2,eligibility_status='ineligible');self.add_rule(c,r)
        self.assertFalse(self.service.call('watch_candidate',args)['notify'])
    def test_read_reprices_without_rewriting_history(self):
        c=self.start();self.add_rule(c,rule('soon',expires_at=(NOW+timedelta(seconds=30)).isoformat()))
        lease=self.service.call('lease_job',c);r=self.service.call('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
        self.service.call('finish_job',dict(lease,expected_revision=r['revision']));self.now+=timedelta(seconds=60)
        read=self.service.call('read_comparison',dict(c,view='history'))
        self.assertEqual(read['offers'][0]['pricing']['cash_due_now_estimate'],129000)
        self.assertEqual(read['history'][0]['pricing']['cash_due_now_estimate'],121000)
    def test_unknown_receipt_reconciles_only_with_evidence(self):
        c=self.store_offer();w=self.watch(c);candidate=self.service.call('watch_candidate',dict(w,offer=c['offers'][0],comparison_id=c['comparison_id']))
        d=self.service.call('claim_delivery',candidate);a={'delivery_id':d['delivery_id']}
        self.service.call('record_delivery',dict(a,status='unknown'))
        with self.assertRaises(TravelError):self.service.call('record_delivery',dict(a,status='sent',message_id='confirmed'))
        result=self.service.call('record_delivery',dict(a,status='sent',message_id='confirmed',reconciliation={'delivery_id':d['delivery_id'],'chat_id':'chat','message_id':'confirmed','evidence_ref':'lark:readback:confirmed'}))
        self.assertTrue(result['applied'])
        self.assertEqual(self.service.call('watch_candidate',dict(w,offer=c['offers'][0]))['reason'],'no_material_drop')
    def test_expired_verify_job_recovers_as_verify(self):
        from adapters.flight_compare.worker import run_due
        from adapters.flight_compare.mcp_server import FlightTools
        service=self.service
        class Client:
            def travel(self,op,a):return service.call(op,a)
        c=self.store_offer();o=c['offers'][0];a=dict(comparison_id=c['comparison_id'],offer_id=o['offer_id'],expected_offer_version=1,request_key='verify')
        a=authorized_args(self.service.call, 'prepare_verify', a);self.service.call('prepare_verify',a);self.service.call('lease_job',c);self.now+=timedelta(seconds=240)
        asyncio.run(run_due(client=Client(),providers={}))
        result=asyncio.run(FlightTools(Client(),{}).verify(a))
        self.assertEqual(result['status'],'unsupported');self.assertEqual(result['new_offer_version'],1)
        self.assertEqual(asyncio.run(run_due(client=Client(),providers={})),[])
    def test_imported_material_does_not_break_provider_persistence(self):
        from adapters.flight_compare.promotions import extract_promotion,Material,ImportContext
        c=self.start();m=self.service.call('register_material',{'sender_id':'owner','chat_id':'chat','message_id':'material','kind':'text','content':'满1000减80'})
        candidate=extract_promotion(Material(m['material_ref'],'text','满1000减80'),ImportContext(NOW))
        travel_write(self.service.call, 'import_promotion', dict(m,candidate=candidate,comparison_id=c['comparison_id'],request_key='import'), owner='owner')
        lease=self.service.call('lease_job',c)
        self.service.call('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
        read=self.service.call('read_comparison',c)
        self.assertEqual(len(read['offers']),1);self.assertIn('uses_unknown',str(read['offers'][0]['pricing']['conditional']))
    def test_rule_versions_are_scoped_to_current_comparison(self):
        a=self.store_offer();b=self.start('comparison-b');c=self.start('comparison-c')
        self.add_rule(a,rule('shared',amount=8000,version=1))
        self.add_rule(b,rule('shared',amount=10000,version=2))
        self.assertEqual(self.service.call('read_comparison',a)['offers'][0]['pricing']['cash_due_now_estimate'],121000)
        self.add_rule({'comparison_id':None},rule('shared',amount=20000,version=3))
        ar=self.service.call('read_comparison',a);br=self.service.call('read_comparison',b);cr=self.service.call('read_comparison',c)
        self.assertEqual(ar['promotions'][0]['version'],1)
        self.assertEqual(br['promotions'][0]['version'],2)
        self.assertEqual(cr['promotions'][0]['version'],3)
        self.assertEqual(ar['offers'][0]['pricing']['cash_due_now_estimate'],121000)
    def test_unknown_to_failed_requires_definite_not_delivered_evidence(self):
        c=self.store_offer();w=self.watch(c);args=dict(w,offer=c['offers'][0],comparison_id=c['comparison_id'])
        candidate=self.service.call('watch_candidate',args);d=self.service.call('claim_delivery',candidate);a={'delivery_id':d['delivery_id']}
        self.service.call('record_delivery',dict(a,status='unknown'))
        with self.assertRaises(TravelError):self.service.call('record_delivery',dict(a,status='failed'))
        self.assertEqual(self.service.call('watch_candidate',args)['reason'],'delivery_needs_reconciliation')
        proof=dict(delivery_id=d['delivery_id'],chat_id='chat',outcome='not_delivered',evidence_ref='lark:negative-final-receipt')
        receipt=self.service.call('record_delivery',dict(a,status='failed',reconciliation=proof))
        self.assertTrue(receipt['applied']);self.assertEqual(receipt['status'],'failed')
        self.assertTrue(self.service.call('watch_candidate',args)['notify'])
        self.assertFalse(self.service.call('claim_delivery',candidate)['claimed'])
        self.assertIsNone(self.store.conn.execute('SELECT baseline_json FROM travel_watches WHERE id=?',(w['watch_id'],)).fetchone()[0])
