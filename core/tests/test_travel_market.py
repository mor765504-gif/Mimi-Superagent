import copy,json,unittest
from .test_travel_contracts import offer,query,NOW
from . import test_travel_watch as watch_tests
from assisthub_core.travel.ranking import rank_offers
from assisthub_core.travel.contracts import TravelError

class Markets(unittest.TestCase):
    def test_known_market_mismatch_alternative_unknown_conditional(self):
        for market,tier,field in [('HK','alternatives','constraint_failures'),('unknown','conditional','missing_constraints')]:
            with self.subTest(market=market):
                o=offer();o.update(market=market,eligibility='confirmed');q=query();q['market']='CN'
                r=rank_offers([o],q,{'now':NOW})
                self.assertEqual(r['eligible'],[])
                self.assertIn('sales_market',r[tier][0][field])

class MarketWatch(unittest.TestCase):
    setUp=watch_tests.Watch.setUp
    tearDown=watch_tests.Watch.tearDown
    start=watch_tests.Watch.start
    create_watch=watch_tests.Watch.create_watch
    def test_wrong_or_unknown_market_never_claimed_even_conditional_opt_in(self):
        w=self.create_watch()
        for market in ('HK','unknown'):
            with self.subTest(market=market):
                o=offer();o['market']=market
                self.assertFalse(self.service.call('watch_candidate',dict(w,offer=o))['notify'])
                candidate=self.service.call('watch_candidate',dict(w,offer=offer()))
                candidate['offer']=o
                with self.assertRaises(TravelError):self.service.call('claim_delivery',candidate)
        row=self.service.watch(w['watch_id']);snapshot=json.loads(row['snapshot_json']);snapshot['condition']['allow_conditional']=True
        self.store.conn.execute('UPDATE travel_watches SET snapshot_json=? WHERE id=?',(json.dumps(snapshot),w['watch_id']))
        o=offer();o['market']='unknown'
        self.assertFalse(self.service.call('watch_candidate',dict(w,offer=o))['notify'])
    def test_legacy_pending_delivery_rechecked_before_send(self):
        w=self.create_watch();candidate=self.service.call('watch_candidate',dict(w,offer=offer()))
        claimed=self.service.call('claim_delivery',candidate)
        row=self.store.conn.execute('SELECT snapshot_json FROM travel_deliveries WHERE id=?',(claimed['delivery_id'],)).fetchone()
        original=json.loads(row[0])
        for market in ('HK','unknown'):
            with self.subTest(market=market):
                saved=copy.deepcopy(original);saved['offer']['market']=market
                self.store.conn.execute('UPDATE travel_deliveries SET snapshot_json=? WHERE id=?',(json.dumps(saved),claimed['delivery_id']))
                with self.assertRaises(TravelError):self.service.call('check_delivery',claimed)
