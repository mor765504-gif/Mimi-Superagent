import copy,json,unittest
from adapters.flight_compare.mcp_server import FlightTools,validate_arguments
from adapters.flight_compare.presentation import MAX_CHARS
from core.tests.test_travel_contracts import offer,query

HERMES_MCP_SPILL=50000  # Hermes writes larger MCP results to a file the profile cannot read

class Paging(unittest.TestCase):
    def setUp(self):
        offers=[]
        for n in range(92):
            o=offer()
            # Real 2026-09-28 shape: cash due unknown for every offer, some fares missing, so
            # Core's tier order degenerates to offer_id and says nothing about price.
            fare=None if n%7==0 else 100000+((n*37)%92)*1000
            o.update(offer_id=f'o{n:03}',display_price=fare,cash_due_now_estimate=None,currency='CNY',currency_minor_unit=2,
                     evidence_ref='blob:'+('x'*6000),raw_payload={'secret':'not-for-model'},
                     pricing={'cash_best':{'cash_due_now_estimate':None},'conditional_scenarios':[]})
            offers.append(o)
        self.snapshot={'comparison_id':'c','revision':7,'status':'complete','parsed_query':query(),'offers':offers,
                       'ranked':{'conditional':offers,'eligible':[],'alternatives':[],'currencies':['CNY']},'history':[{'revision':r,'offers':offers} for r in range(3)],
                       'coverage':{'sources':[{'provider_id':'google_flights','status':'success','searched_at':'now'}]},'promotion_coverage':{'status':'success'},'promotions':[]}
        snapshot=self.snapshot
        class Client:
            def travel(self,op,args):
                if op=='authorize_tool':return {'authorized':True}
                return copy.deepcopy(snapshot)
        self.tools=FlightTools(Client(),run_workers=False)
    def size(self,response):
        n=len(json.dumps(response,ensure_ascii=False));self.assertLess(n,MAX_CHARS+1000);self.assertLess(n,HERMES_MCP_SPILL);return n
    def test_compare_and_summary_show_cheapest_fares_first(self):
        for name,args in [('compare_flights',{'query':query(),'request_key':'trusted'}),('get_flight_comparison',{'view':'summary'})]:
            response=self.tools.call(name,args);self.size(response);d=response['data']
            self.assertEqual(d['total_offers'],92);self.assertEqual(len(d['offers']),10)
            fares=[float(r['fare'].split()[1]) for r in d['offers']]
            cheapest=min(o['display_price'] for o in self.snapshot['offers'] if o['display_price'] is not None)/100
            self.assertEqual(fares,sorted(fares));self.assertEqual(fares[0],cheapest)
            self.assertEqual(d['offers'][0]['rank'],1);self.assertIsNone(d['offers'][0]['cash_due_now'])
            self.assertIn('display price',d['price_note'])
            self.assertNotIn('ranked',d);self.assertNotIn('history',d);self.assertNotIn('raw_payload',json.dumps(d));self.assertNotIn('blob:',json.dumps(d))
            self.assertEqual(d['coverage']['sources'][0]['status'],'success')
            self.assertEqual(d['next_page']['offset'],10)
        self.assertEqual(len(self.snapshot['offers']),92)
    def test_pages_exhaust_all_92_once_in_fare_order_with_missing_fares_last(self):
        for limit in (15,20):
            rows=[];offset=0
            while True:
                args={'comparison_id':'c','view':'offers','offset':offset,'limit':limit,'expected_revision':7};validate_arguments('get_flight_comparison',args)
                response=self.tools.call('get_flight_comparison',args);self.size(response);d=response['data']
                rows.extend(d['offers']);page=d['page']
                if page['next_offset'] is None:break
                self.assertEqual(page['returned'],limit);offset=page['next_offset']
            ids=[r['offer_id'] for r in rows];self.assertEqual(len(ids),92);self.assertEqual(len(set(ids)),92)
            self.assertEqual([r['rank'] for r in rows],list(range(1,93)))
            missing=[r['fare'] is None for r in rows];self.assertEqual(missing,sorted(missing))
        self.assertEqual(self.tools.call('get_flight_comparison',{'view':'offers','expected_revision':6})['status'],'unavailable')
        for args in ({'limit':21},{'offset':-1},{'view':'everything'}):
            with self.assertRaises(ValueError):validate_arguments('get_flight_comparison',args)
    def test_offer_view_is_one_full_offer(self):
        response=self.tools.call('get_flight_comparison',{'view':'offer','offer_id':'o005'});self.size(response);d=response['data']
        self.assertEqual(d['offer']['offer_id'],'o005');self.assertIn('segments',d['offer']);self.assertNotIn('not-for-model',json.dumps(d))
        self.assertEqual(self.tools.call('get_flight_comparison',{'view':'offer','offer_id':'nope'})['status'],'unavailable')
    def test_history_pages_stay_bounded(self):
        response=self.tools.call('get_flight_comparison',{'view':'history'});self.size(response)
        self.assertGreaterEqual(response['data']['page']['returned'],1)
