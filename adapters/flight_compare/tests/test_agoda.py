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
