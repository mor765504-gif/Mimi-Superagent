from core.tests.travel_fixture import travel_write
import json
import unittest
from datetime import timedelta
from .test_travel_contracts import offer,query,NOW
from .test_travel_pricing import rule,allow,price
from . import test_travel_state as state
from assisthub_core.travel.contracts import TravelError
from assisthub_core.travel.repository import dumps
from adapters.flight_compare.card import render_comparison
from adapters.flight_compare.delivery import deliver

class Scenarios(unittest.TestCase):
    def test_single_fixed_and_percent_keep_confirmed_price(self):
        for r,amount in [(rule('coupon',eligibility_status='unknown'),121000),(rule('rate',benefit_type='instant_percent',percent='10',rounding='floor',quota_status='unknown'),118000)]:
            p=price(rules=[r]);self.assertEqual(p['cash_best']['cash_due_now_estimate'],129000)
            scenario=p['conditional_scenarios'][0];self.assertEqual(scenario['cash_due_now_estimate'],amount)
            self.assertTrue(scenario['assumptions']);self.assertEqual(scenario['label'],'待确认条件估算')
    def test_only_proven_stack_and_order_combine(self):
        a,b=rule('a',eligibility_status='unknown'),rule('b',2000)
        p=price(rules=[a,b]);self.assertFalse(any(len(s['selected_rule_versions'])>1 for s in p['conditional_scenarios']))
        p=price(rules=allow(a,b));self.assertEqual(p['conditional_scenarios'][0]['cash_due_now_estimate'],119000)
        a=rule('p',benefit_type='instant_percent',percent='10',rounding='floor',eligibility_status='unknown')
        p=price(rules=allow(a,b));self.assertFalse(any(len(s['selected_rule_versions'])>1 for s in p['conditional_scenarios']))
    def test_unknown_arithmetic_never_yields_scenario(self):
        for change in ({'application_scope':'traveler','eligible_travelers':1},{'amount_minor':None},{'benefit_type':'instant_percent','percent':'10','rounding':None},{'application_scope':'traveler','eligible_travelers':1,'benefit_type':'instant_percent','percent':'10','rounding':'floor'},{'threshold_basis':'unknown'}):
            self.assertEqual(price(rules=[rule('bad',eligibility_status='unknown',**change)])['conditional_scenarios'],[])
        o=offer();o['charges']['tax_minor']=None
        self.assertEqual(price(o,[rule('q',quota_status='unknown')])['conditional_scenarios'],[])
    def test_channel_assumption_and_bounded_search(self):
        p=price(rules=[rule('app',channel='app')]);self.assertEqual(p['cash_best']['cash_due_now_estimate'],129000)
        self.assertIn('channel',str(p['conditional_scenarios'][0]['assumptions']))
        p=price(rules=allow(*[rule(str(i),quota_status='unknown') for i in range(8)]),max_conditional_combinations=3)
        self.assertEqual(p['conditional_checked_combinations'],3);self.assertTrue(p['conditional_search_truncated'])

class ConditionalWatch(unittest.TestCase):
    setUp=state.State.setUp
    tearDown=state.State.tearDown
    start=state.State.start
    def setup_watch(self,optin=None,partial=False):
        c=self.start();self.cid=c['comparison_id'];self.r=rule('coupon',quota_status='unknown')
        self.store.conn.execute('INSERT INTO travel_promotions VALUES (?,?,?,?,?,?)',('owner','coupon',1,self.cid,None,dumps(self.r)))
        o=offer()
        if partial:o['charges']['tax_minor']=None
        lease=self.service.call('lease_job',c);r=self.service.call('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[o]))
        self.service.call('finish_job',dict(lease,expected_revision=r['revision']))
        self.snapshot=self.service.call('read_comparison',c);self.o=self.snapshot['offers'][0]
        condition={'currency':'CNY','below_minor':125000}
        if optin is not None:condition['allow_conditional']=optin
        self.w=travel_write(self.service.call, 'manage_watch', dict(operation='create',comparison_id=self.cid,condition=condition,schedule={'interval_hours':6},expires_at='2026-10-15T00:00:00+08:00',request_key='w'), owner='owner')
    def candidate(self):return self.service.call('watch_candidate',dict(self.w,comparison_id=self.cid,offer=self.o))
    def test_default_rejects_conditional(self):
        self.setup_watch();self.assertFalse(self.candidate()['notify'])
    def test_explicit_opt_in_labels_and_dedupes_delivery(self):
        self.setup_watch(True);candidate=self.candidate()
        self.assertTrue(candidate['notify']);self.assertEqual(candidate['notification_kind'],'conditional_opportunity')
        self.assertEqual(candidate['price'],121000);self.assertTrue(candidate['assumptions'])
        service=self.service
        class Client:
            def travel(self,op,a):return service.call(op,a)
        class Lark:
            cards=[]
            def send_card(self,chat,card,key):self.cards.append(card);return 'fake-id'
        lark=Lark();receipt=deliver(Client(),lark,self.snapshot,candidate)
        self.assertEqual(receipt['status'],'sent');text=json.dumps(lark.cards[0],ensure_ascii=False)
        self.assertIn('待确认机会',text);self.assertIn('名额仍可用',text);self.assertIn('1210',text)
        self.assertIn('待确认条件估算',str(render_comparison(self.snapshot)))
        self.assertFalse(self.candidate()['notify']);deliver(Client(),lark,self.snapshot,candidate)
        self.assertEqual(len(lark.cards),1)
        baseline=json.loads(self.store.conn.execute('SELECT baseline_json FROM travel_watches').fetchone()[0]);self.assertEqual(baseline['notification_kind'],'conditional_opportunity')
    def test_unknown_total_and_stale_base_rejected_even_opt_in(self):
        self.setup_watch(True,partial=True);self.assertFalse(self.candidate()['notify'])
    def test_stale_complete_base_rejected_and_boolean_optin_required(self):
        self.setup_watch(True);self.now+=timedelta(hours=1);self.assertFalse(self.candidate()['notify'])
        with self.assertRaises(TravelError):travel_write(self.service.call, 'manage_watch', dict(operation='update',watch_id=self.w['watch_id'],expected_version=self.w['version'],condition={'currency':'CNY','below_minor':125000,'allow_conditional':'true'},request_key='invalid-optin'), owner='owner')
    def test_assumptions_cannot_be_relabelled_or_sent_after_change(self):
        self.setup_watch(True);candidate=self.candidate()
        with self.assertRaises(TravelError):self.service.call('claim_delivery',dict(candidate,notification_kind='confirmed_price',assumptions=[]))
        claim=self.service.call('claim_delivery',candidate)
        self.now+=timedelta(days=2)
        with self.assertRaises(TravelError):self.service.call('check_delivery',{'delivery_id':claim['delivery_id']})
    def test_cancel_preserves_no_send(self):
        self.setup_watch(True);candidate=self.candidate()
        travel_write(self.service.call, 'manage_watch', dict(operation='cancel',watch_id=self.w['watch_id'],expected_version=self.w['version'],request_key='cancel'), owner='owner')
        with self.assertRaises(TravelError):self.service.call('claim_delivery',candidate)
