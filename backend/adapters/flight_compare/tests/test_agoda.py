import copy,json,unittest
from pathlib import Path
from core.tests.test_travel_contracts import NOW
from assisthub_core.travel.contracts import QueryContext,normalize_query
from adapters.flight_compare.providers.agoda import normalize_response,url_for,supported

def query():return normalize_query({'origin_airports':['HKG'],'destination_airports':['ICN'],'outbound_dates':['2026-10-16'],'max_stops':2},QueryContext(NOW))
def fixture():return json.loads((Path(__file__).parent/'fixtures/agoda_public_rows.json').read_text())

class Agoda(unittest.TestCase):
    def test_actual_shape_exact_airport_and_conditional_price(self):
        r=normalize_response(fixture(),query(),NOW.isoformat())
        self.assertEqual(r['status'],'success');self.assertEqual(len(r['offers']),2)
        first=r['offers'][0];self.assertEqual(first['display_price'],359300);self.assertEqual(first['currency'],'HKD')
        self.assertIsNone(first['quoted_total']);self.assertIsNone(first['cash_due_now_estimate'])
        self.assertEqual(first['market'],'unknown');self.assertEqual(first['eligibility'],'unknown')
        self.assertEqual(first['segments'][0]['departure_at'],'2026-10-16T19:45:00+08:00')
        self.assertTrue(all(o['segments'][-1]['destination']=='ICN' for o in r['offers']))
        self.assertIn('payment_discount',first['required_user_action']);self.assertIn('first_page',r['reason'])
        self.assertNotIn('token',json.dumps(r));self.assertNotIn('itineraryId',json.dumps(r))
    def test_empty_incomplete_and_service_errors_not_no_inventory(self):
        for raw in ({},dict(fixture(),error={'code':'denied'})):
            self.assertNotEqual(normalize_response(raw,query(),NOW.isoformat())['status'],'success')
        x=fixture();x['data']['response']['content']['items']=[];x['data']['response']['content']['hasResults']=False
        self.assertEqual(normalize_response(x,query(),NOW.isoformat())['status'],'parse_error')
    def test_bad_offer_does_not_erase_others_and_query_bounds(self):
        x=fixture();x['data']['response']['content']['items'][1]['slice']['segments'][0]['departure']['rawDate']='2026-10-16Tinvalid'
        r=normalize_response(x,query(),NOW.isoformat());self.assertEqual(len(r['offers']),1)
        self.assertIn('unparsed_offers:1',r['reason'])
        q=query();q['adults']=2;self.assertFalse(supported(q))
        q=query();q['return_dates']=['2026-10-23'];self.assertFalse(supported(q))
        q=query();q['max_stops']=0;self.assertEqual(len(normalize_response(fixture(),q,NOW.isoformat())['offers']),1)
        self.assertIn('arrivalTo=ICN',url_for(query()));self.assertIn('departDate=2026-10-16',url_for(query()))
    def test_search_error_is_not_login_from_navigation_sign_in(self):
        import asyncio
        from unittest.mock import AsyncMock,patch
        from adapters.flight_compare.providers.agoda import search
        page={'http_status':200,'url':'https://www.agoda.com/flights/results','text':'Sign in. Loading...','captures':[]}
        with patch('adapters.flight_compare.providers.agoda.browser_capture',AsyncMock(return_value=page)):
            self.assertEqual(asyncio.run(search(query()))['status'],'parse_error')
        page['captures']=[dict(fixture(),error={'code':'denied'})]
        with patch('adapters.flight_compare.providers.agoda.browser_capture',AsyncMock(return_value=page)):
            self.assertEqual(asyncio.run(search(query()))['status'],'access_unavailable')

class AgodaQuote(unittest.TestCase):
    def sample(self):
        body=json.loads((Path(__file__).parent/'fixtures/agoda_supplier_quote.json').read_text())
        old=normalize_response(fixture(),query(),NOW.isoformat())['offers'][0]
        old['fare_basis']=['LR21WKAO']
        return body,old
    def test_reselection_uses_bound_flight_and_fare_not_first_row(self):
        from adapters.flight_compare.providers.agoda import matching_quote_rows
        _,old=self.sample();rows=fixture()['data']['response']['content']['items']
        rows[0]['slice']['segments'][0]['fareBasisCode']='LR21WKAO'
        rows=list(reversed(rows))
        self.assertEqual(matching_quote_rows(rows,query(),old),[2])
        rows[2]['slice']['segments'][0]['fareBasisCode']='WR21WKAO'
        self.assertEqual(matching_quote_rows(rows,query(),old),[])
    def test_supplier_terms_not_checkout_or_confirmed_payment(self):
        from adapters.flight_compare.providers.agoda import normalize_quote
        body,old=self.sample();r=normalize_quote(body,old,NOW.isoformat(),'Agoda International (Hong Kong) Limited')
        self.assertEqual(r['status'],'success');o=r['offer']
        self.assertEqual(o['observation_stage'],'supplier_quote');self.assertEqual(o['market'],'unknown')
        self.assertEqual(o['eligibility'],'unknown');self.assertIsNone(o['cash_due_now_estimate'])
        self.assertEqual(o['charges']['base_fare_minor'],300418);self.assertEqual(o['charges']['tax_minor'],84357)
        self.assertEqual(o['quoted_total'],384775);self.assertEqual(o['display_price'],367609)
        self.assertEqual(o['baggage']['checked_weight_kg_per_adult'],23)
        self.assertEqual(o['fare_brand'],'Economy Light');self.assertIn('change',o['fare_rules'])
        self.assertIsNone(o['booking_url']);self.assertFalse(r['order_created'])
        self.assertNotIn('token',json.dumps(r).lower())
    def test_pending_mismatch_and_inconsistent_money_not_success(self):
        from adapters.flight_compare.providers.agoda import normalize_quote
        for change in ('pending','flight','date','passenger','original_passenger','currency','sum','brand'):
            with self.subTest(change=change):
                body,old=self.sample();f=body['products']['flights'][0];i=f['itinerary']
                if change=='pending':f['isComplete']=False
                elif change=='flight':i['slices'][0]['segments'][0]['flightNumber']='999'
                elif change=='date':i['slices'][0]['segments'][0]['departureTime']='2026-10-17T19:45:00'
                elif change=='passenger':f['passengers'][0]['number']=2
                elif change=='original_passenger':old['passengers']={'adults':0,'children_ages':[12],'infants':0}
                elif change=='currency':i['pricing']['baseFare']['currency']['code']='cny'
                elif change=='sum':i['pricing']['baseFare']['value']=1
                elif change=='brand':old['fare_brand']='Economy Flex'
                self.assertNotEqual(normalize_quote(body,old,NOW.isoformat(),'Agoda International (Hong Kong) Limited')['status'],'success')
