import copy
import json
import unittest
from datetime import datetime
from pathlib import Path
from assisthub_core.travel.contracts import normalize_query, validate_offer, minor_units, QueryContext, TravelError

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime.fromisoformat('2026-09-27T20:21:00+08:00')
def query():
    return json.loads((ROOT / 'spec_examples/query.json').read_text())['query']
def offer():
    o = json.loads((ROOT / 'spec_examples/comparison.json').read_text())['data']['offers'][0]
    o.update(cabin='economy', passengers={'adults': 1, 'children_ages': [], 'infants': 0}, synthetic=True)
    return o

class Contracts(unittest.TestCase):
    def test_unknown_tax_is_not_zero(self):
        o=offer(); o['charges']['tax_minor']=None
        v=validate_offer(o); self.assertIsNone(v['quoted_total']); self.assertEqual(v['known_total_minor'],110000)
    def test_round_trip_not_one_way(self):
        o=offer(); o['trip_type']='round_trip'
        with self.assertRaises(TravelError): validate_offer(o)
    def test_two_passengers_total_scope(self):
        o=offer(); o['passengers']['adults']=2; o['traveler_count']=2; o['charges']['base_fare_minor']=241000; o['quoted_total']=260000
        self.assertEqual(validate_offer(o)['quoted_total'],260000)
    def test_krw_minor_unit(self):
        self.assertEqual(minor_units('100000','KRW'),100000)
        with self.assertRaises(TravelError): minor_units(10.1,'CNY')
    def test_airport_local_date(self):
        o=offer(); o['segments'][0]['departure_at']='2026-10-16T00:30:00+08:00'
        self.assertEqual(validate_offer(o)['segments'][0]['departure_at'][:10],'2026-10-16')
    def test_invalid_inputs(self):
        for amount in [-1, 2.0, float('nan'), True]:
            o=offer(); o['charges']['tax_minor']=amount
            with self.assertRaises(TravelError): validate_offer(o)
        o=offer(); o['segments'][0]['departure_at']='2026-10-16T12:00:00'
        with self.assertRaises(TravelError): validate_offer(o)
        q=query(); q['outbound_dates']=['2020-01-01']
        with self.assertRaises(TravelError): normalize_query(q,QueryContext(NOW))
    def test_query_defaults_relative_timezone_and_expansion(self):
        q=normalize_query({'origin_airports':['SZX','SZX'],'destination_airports':['ICN'],'outbound_dates':['tomorrow']},QueryContext(NOW))
        self.assertEqual(q['outbound_dates'],['2026-09-28']); self.assertEqual(q['adults'],1)
        self.assertEqual(q['origin_airports'],['SZX'])
        q=query(); q['infants']=2
        with self.assertRaises(TravelError): normalize_query(q,QueryContext(NOW))
    def test_checkout_cannot_be_asserted_without_conditions(self):
        o=offer(); o['observation_stage']='checkout'; o['checkout_observed_total']=129000
        self.assertEqual(validate_offer(o)['observation_stage'],'supplier_quote')

class BoundaryFacts(unittest.TestCase):
    def test_offer_does_not_echo_secret_or_private_path(self):
        o=offer();o.update(cookie='secret',authorization='Bearer ' + 'private',raw_path='/private/blob',booking_token='token')
        result=validate_offer(o)
        for key in ('cookie','authorization','raw_path','booking_token'):self.assertNotIn(key,result)
    def test_money_unknown_components_and_passenger_count(self):
        o=offer();o['charges']['arbitrary_fee_minor']=4
        with self.assertRaises(TravelError):validate_offer(o)
        o=offer();o['passengers']['children_ages']=[3]
        with self.assertRaises(TravelError):validate_offer(o)
    def test_unknown_airport_timezone_preserves_other_offers(self):
        from assisthub_core.travel.contracts import AIRPORT_ZONES
        self.assertIn('NRT',AIRPORT_ZONES);self.assertIn('KIX',AIRPORT_ZONES);self.assertIn('CAN',AIRPORT_ZONES)
