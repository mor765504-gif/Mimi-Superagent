import copy,json,unittest
from adapters.flight_compare.mcp_server import FlightTools,validate_arguments
from core.tests.test_travel_contracts import offer,query

class Paging(unittest.TestCase):
    def setUp(self):
        offers=[]
        for n in range(92):
            o=offer();o.update(offer_id=f'o{n:03}',evidence_ref='blob:'+('x'*6000),raw_payload={'secret':'not-for-model'},pricing={'cash_best':{'cash_due_now_estimate':None},'conditional_scenarios':[]});offers.append(o)
        self.snapshot={'comparison_id':'c','revision':7,'status':'complete','parsed_query':query(),'offers':offers,'ranked':{'conditional':offers,'eligible':[]},'coverage':{'sources':[{'provider_id':'google_flights','status':'success','searched_at':'now'}]},'promotion_coverage':{'status':'success'},'promotions':[]}
        snapshot=self.snapshot
        class Client:
            def travel(self,op,args):
                if op=='authorize_tool':return {'authorized':True}
                return copy.deepcopy(snapshot)
        self.tools=FlightTools(Client(),run_workers=False)
    def test_compare_and_summary_are_bounded_without_losing_saved_rows(self):
        for name,args in [('compare_flights',{'query':query(),'request_key':'trusted'}),('get_flight_comparison',{'view':'summary'})]:
            response=self.tools.call(name,args);d=response['data']
            self.assertEqual(d['total_offers'],92);self.assertLessEqual(len(d['offers']),3)
            self.assertNotIn('ranked',d);self.assertNotIn('raw_payload',json.dumps(d));self.assertNotIn('blob:',json.dumps(d));self.assertLess(len(json.dumps(response,ensure_ascii=False)),16000)
            self.assertEqual(d['coverage']['sources'][0]['status'],'success')
        self.assertEqual(len(self.snapshot['offers']),92)
    def test_pages_exhaust_all_92_once_and_validate_contract(self):
        ids=[];offset=0
        while True:
            args={'comparison_id':'c','view':'offers','offset':offset,'limit':5,'expected_revision':7};validate_arguments('get_flight_comparison',args)
            response=self.tools.call('get_flight_comparison',args);d=response['data'];self.assertLess(len(json.dumps(response,ensure_ascii=False)),16000)
            ids.extend(o['offer_id'] for o in d['offers']);page=d['page']
            if page['next_offset'] is None:break
            self.assertGreater(page['next_offset'],offset);offset=page['next_offset']
        self.assertEqual(len(ids),92);self.assertEqual(len(set(ids)),92)
        self.assertEqual(self.tools.call('get_flight_comparison',{'view':'offers','expected_revision':6})['status'],'unavailable')
        for args in ({'limit':11},{'offset':-1}):
            with self.assertRaises(ValueError):validate_arguments('get_flight_comparison',args)
    def test_next_page_object_reads_every_offer_from_summary(self):
        data=self.tools.call('get_flight_comparison',{'view':'summary'})['data']
        ids=[o['offer_id'] for o in data['offers']]
        while data['next_page'] is not None:
            args=data['next_page'];validate_arguments('get_flight_comparison',args)
            data=self.tools.call('get_flight_comparison',args)['data']
            ids.extend(o['offer_id'] for o in data['offers'])
        self.assertEqual(ids,[o['offer_id'] for o in self.snapshot['offers']])
    def test_history_retains_snapshot_fields_without_current_pricing(self):
        self.snapshot['history']=[{'offer_id':'o001','version':1,'source_group':'fixture','verification_status':'search','observed_at':'old','raw_payload':{'private':'raw'}}]
        data=self.tools.call('get_flight_comparison',{'view':'history'})['data']
        self.assertEqual(data['history'],[{'offer_id':'o001','version':1,'source_group':'fixture','verification_status':'search','observed_at':'old'}])
