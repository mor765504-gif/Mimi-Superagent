import copy,json,unittest
from decimal import Decimal
from adapters.flight_compare.fx import BocRates,describe,parse_boc,to_cny_minor
from adapters.flight_compare.mcp_server import FlightTools
from core.tests.test_travel_contracts import offer,query

# Shape of https://www.boc.cn/sourcedb/whpj/ as fetched 2026-10-02 (values per 100 units).
BOC_PAGE='''<table><tr><th>货币名称</th><th>现汇买入价</th><th>现钞买入价</th><th>现汇卖出价</th><th>现钞卖出价</th><th>中行折算价</th><th>发布日期</th><th>发布时间</th></tr>
<tr><td>港币</td><td>85.35</td><td>85.35</td><td>85.69</td><td>85.69</td><td>85.84</td><td>2026/10/02 11:21:17</td><td>11:21:17</td></tr>
<tr><td>美元</td><td>710.1</td><td>710.1</td><td>713.1</td><td>713.1</td><td>711.5</td><td>2026/10/02 11:21:17</td><td>11:21:17</td></tr>
<tr><td>文莱元</td><td></td><td>482.02</td><td></td><td>565.86</td><td>524.85</td><td>2026/10/02 11:21:17</td><td>11:21:17</td></tr>
<tr><td>火星币</td><td>1</td><td>1</td><td>1</td><td>1</td><td>1</td><td>2026/10/02 11:21:17</td><td>11:21:17</td></tr></table>'''

class Fx(unittest.TestCase):
    def test_parse_spot_selling_with_cash_fallback(self):
        r=parse_boc(BOC_PAGE)
        self.assertEqual(set(r),{'HKD','USD','BND'})
        self.assertEqual(r['HKD']['per_unit'],Decimal('0.8569'));self.assertEqual(r['HKD']['kind'],'spot_selling')
        self.assertEqual(r['BND']['kind'],'cash_selling');self.assertEqual(r['BND']['published_at'],'2026-10-02T11:21:17+08:00')
        self.assertEqual(describe('HKD',r['HKD']),'HKD 1 = CNY 0.8569（中行现汇卖出价 2026-10-02 11:21）')
    def test_conversion_is_decimal_and_rounded_to_fen(self):
        r=parse_boc(BOC_PAGE)
        self.assertEqual(to_cny_minor(203700,2,r['HKD']),174551)  # HKD 2037 * 0.8569 = 1745.5053
        self.assertEqual(to_cny_minor(1500,2,r['USD']),10697)      # USD 15 * 7.131 = 106.965
    def test_cache_and_failure_keep_original_currency(self):
        calls=[]
        def fetch():
            calls.append(1)
            if len(calls)==1:raise OSError('down')
            return BOC_PAGE
        fx=BocRates(fetch=fetch)
        self.assertEqual(fx.rates({'HKD'}),{})                 # failure: no conversion, no crash
        self.assertIn('HKD',fx.rates({'HKD','CNY'}));self.assertIn('HKD',fx.rates({'HKD'}))
        self.assertEqual(len(calls),2)                           # second success is cached
        self.assertEqual(fx.rates({'CNY'}),{});self.assertEqual(len(calls),2)

class MixedCurrencies(unittest.TestCase):
    def tools(self,rates_page):
        offers=[]
        for oid,cur,price in (('cny-high','CNY',190000),('hkd-mid','HKD',203700),('cny-low','CNY',138000),('myr-x','MYR',50000)):
            o=offer();o.update(offer_id=oid,currency=cur,currency_minor_unit=2,display_price=price,cash_due_now_estimate=None);offers.append(o)
        snapshot={'comparison_id':'c','revision':1,'status':'complete','parsed_query':query(),'offers':offers,
                  'ranked':{'conditional':offers,'eligible':[],'alternatives':[],'currencies':['CNY','HKD','MYR']},'coverage':{'sources':[]},'promotions':[]}
        class Client:
            def travel(self,op,args):return {'authorized':True} if op=='authorize_tool' else copy.deepcopy(snapshot)
        return FlightTools(Client(),run_workers=False,fx=BocRates(fetch=lambda:rates_page))
    def test_foreign_fares_ranked_in_cny_and_unrated_currency_last(self):
        d=self.tools(BOC_PAGE).call('get_flight_comparison',{'view':'summary'})['data']
        self.assertEqual([r['offer_id'] for r in d['offers']],['cny-low','hkd-mid','cny-high','myr-x'])
        hkd=d['offers'][1];self.assertEqual(hkd['fare'],'CNY 1745.51');self.assertEqual(hkd['fare_original'],'HKD 2037')
        self.assertNotIn('fare_original',d['offers'][0])
        self.assertEqual(d['offers'][3]['fare'],'MYR 500')
        self.assertEqual(d['fx'],['HKD 1 = CNY 0.8569（中行现汇卖出价 2026-10-02 11:21）'])
        self.assertEqual(d['fx_missing']['currencies'],['MYR'])
    def test_without_rates_nothing_is_converted(self):
        d=self.tools('<html>maintenance</html>').call('get_flight_comparison',{'view':'summary'})['data']
        self.assertEqual([r['offer_id'] for r in d['offers']][:2],['cny-low','cny-high'])
        self.assertTrue(all('fare_original' not in r for r in d['offers']))
        self.assertEqual(d['fx'],[]);self.assertEqual(d['fx_missing']['currencies'],['HKD','MYR'])
