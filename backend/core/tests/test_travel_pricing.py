import unittest
from .test_travel_contracts import offer,query,NOW
from assisthub_core.travel.pricing import price_offer
from assisthub_core.travel.ranking import rank_offers,itinerary_key

def rule(rid,amount=8000,**kw):
    r=dict(rule_id=rid,version=1,provider='synthetic_ota_a',currency='CNY',benefit_type='instant_fixed',amount_minor=amount,
      application_scope='order',eligible_charge_components=['base_fare'],threshold_basis='base_fare_before_discounts',minimum_spend_minor=0,
      eligibility_status='confirmed',unresolved_conditions=[],claimed=True,remaining_uses=1,quota_status='available',
      evidence_ref='synthetic:terms',expires_at='2026-10-01T00:00:00+08:00',stack_relations=[],apply_before=[],apply_after=[])
    r.update(kw);return r

def allow(*rules):
    for r in rules:
        r['stack_relations']=[dict(other_rule_id=o['rule_id'],relation='allow',evidence_ref='synthetic:terms') for o in rules if o is not r]
    return list(rules)

def price(o=None,rules=None,**policy): return price_offer(o or offer(),rules or [],{},dict(now=NOW,**policy))

class Pricing(unittest.TestCase):
    def test_M01_baseline(self): self.assertEqual(price()['cash_due_now_estimate'],129000)
    def test_M02_exclusion(self):
        a,b=rule('a'),rule('b',5000); a['stack_relations']=[dict(other_rule_id='b',relation='deny',evidence_ref='e')]
        self.assertEqual(price(rules=[a,b])['cash_due_now_estimate'],121000)
    def test_M03_M04_stack_cashback(self):
        r=price(rules=allow(rule('a'),rule('b',2000),rule('c',3000,benefit_type='cashback')))
        self.assertEqual(r['cash_due_now_estimate'],119000); self.assertEqual(r['effective_cost_estimate'],116000)
    def test_M05_unknown_quota(self):
        r=price(rules=[rule('a',5000,quota_status='unknown')]); self.assertEqual(r['cash_due_now_estimate'],129000); self.assertTrue(r['conditional'])
    def test_M06_threshold_base(self):
        o=offer();o['charges'].update(base_fare_minor=95000,tax_minor=15000)
        self.assertEqual(price(o,[rule('a',minimum_spend_minor=100000)])['cash_due_now_estimate'],110000)
    def test_M07_explicit_order(self):
        o=offer();o['charges'].update(base_fare_minor=100000,tax_minor=0)
        a=rule('a',10000,apply_before=['b']); b=rule('b',benefit_type='instant_percent',percent='10',rounding='floor',apply_after=['a'])
        self.assertEqual(price(o,allow(a,b))['cash_due_now_estimate'],81000)
    def test_M08_M09_passenger_scope(self):
        o=offer();o['charges'].update(base_fare_minor=260000,tax_minor=0);o['traveler_count']=2;o['passengers']['adults']=2
        self.assertEqual(price(o,[rule('a',10000)])['cash_due_now_estimate'],250000)
        r=price(o,[rule('a',10000,application_scope='traveler',remaining_uses=2,eligible_travelers=2)])
        self.assertEqual(r['cash_due_now_estimate'],240000);self.assertEqual(r['uses']['a'],2)
    def test_M10_M11_M12_unknown_and_baggage(self):
        o=offer();o['charges'].update(base_fare_minor=100000,tax_minor=None)
        self.assertIsNone(price(o)['cash_due_now_estimate']);self.assertEqual(price(o)['known_total_minor'],100000)
        o['charges'].update(tax_minor=0,baggage_minor=None);self.assertIsNone(price(o)['cash_due_now_estimate'])
        o['charges']['baggage_minor']=20000;self.assertEqual(price(o)['cash_due_now_estimate'],120000)
    def test_M13_already_applied(self):
        o=offer();o['charges'].update(base_fare_minor=118000,tax_minor=0);o['already_applied_rule_ids']=['a']
        self.assertEqual(price(o,[rule('a')])['cash_due_now_estimate'],118000)
    def test_M14_new_membership(self):
        r=price(rules=[rule('a',incremental_cost_minor=9900)])
        self.assertEqual(r['effective_best']['effective_cost_estimate'],129000)
        self.assertEqual(r['cash_best']['incremental_eligibility_cost'],9900)
    def test_M16_separate_currencies(self):
        a,b=offer(),offer(); b.update(currency='KRW',offer_id='b')
        r=rank_offers([a,b],query(),{'now':NOW});self.assertEqual(set(r['currencies']),{'CNY','KRW'})
    def test_M17_unknown_stacking(self):
        r=price(rules=[rule('a'),rule('b',2000)]);self.assertEqual(r['cash_due_now_estimate'],121000);self.assertTrue(r['conditional'])
    def test_M18_expired(self):
        self.assertEqual(price(rules=[rule('a',expires_at='2026-09-01T00:00:00+08:00')])['cash_due_now_estimate'],129000)
    def test_M19_budget(self):
        r=price(rules=allow(*[rule(str(i),100) for i in range(19)]),max_combinations=10)
        self.assertEqual(r['optimality'],'not_proven');self.assertEqual(r['checked_combinations'],10)
    def test_M20_rounding_order(self):
        r=price(rules=[rule('p',benefit_type='instant_percent',percent='10')]);self.assertEqual(r['cash_due_now_estimate'],129000);self.assertTrue(r['conditional'])
        r=price(rules=allow(rule('a'),rule('p',benefit_type='instant_percent',percent='10',rounding='floor')))
        self.assertTrue(any('order' in str(c) for c in r['conditional']))
    def test_F01_F02_different_products_same_itinerary(self):
        a,b=offer(),offer(); b['offer_id']='b';b['baggage']['checked_weight_kg_per_adult']=30
        b['segments'][0]['marketing_flight_id']='codeshare'
        self.assertEqual(itinerary_key(a),itinerary_key(b)); self.assertEqual(len(rank_offers([a,b],query(),{'now':NOW})['eligible']),2)
    def test_F03_F04_hard_constraints(self):
        o=offer();o['stops']=1
        self.assertEqual(len(rank_offers([o],query(),{'now':NOW})['alternatives']),1)
        o=offer();o['trip_type']='round_trip'; self.assertEqual(len(rank_offers([o],query(),{'now':NOW})['alternatives']),1)
    def test_W03_baggage_unknown_not_price_drop(self):
        o=offer();o['baggage']={}
        self.assertFalse(rank_offers([o],query(),{'now':NOW})['eligible'])

class MembershipCost(unittest.TestCase):
    def test_M14_current_cash_and_new_cost_not_hidden(self):
        result=price(rules=[rule('member',incremental_cost_minor=9900)])
        self.assertEqual(result['cash_due_now_estimate'],121000)
        self.assertEqual(result['effective_cost_estimate'],130900)
        self.assertEqual(result['incremental_eligibility_cost'],9900)
        self.assertEqual(result['effective_best']['effective_cost_estimate'],129000)
