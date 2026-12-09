import json
import unittest
from pathlib import Path
from core.tests.test_travel_contracts import query,NOW
from assisthub_core.travel.contracts import normalize_query,QueryContext
from adapters.flight_compare.providers.google_flights import normalize_bundle
from adapters.flight_compare.providers.tongcheng import normalize_response
from adapters.flight_compare.providers.registry import registry
from adapters.flight_compare.providers.browser_common import classify_page

class Providers(unittest.TestCase):
    def test_fli_roundtrip_total_mismatch_never_sum(self):
        q=query();q.update(origin_airports=['HKG'],return_dates=['2026-10-23'],adults=2)
        legs=[{'legs':[{'origin':'HKG','destination':'ICN','departure':'2026-10-16T07:15:00','arrival':'2026-10-16T11:50:00','airline':'UO','flight':'618'}],'price':'3291','currency':'CNY'},
              {'legs':[{'origin':'ICN','destination':'HKG','departure':'2026-10-23T12:45:00','arrival':'2026-10-23T15:35:00','airline':'UO','flight':'619'}],'price':'3651','currency':'CNY'}]
        o=normalize_bundle(legs,q,NOW.isoformat());self.assertIsNone(o['quoted_total']);self.assertIsNone(o['display_price'])
        self.assertEqual(o['source_bundle_prices_minor'],[329100,365100]);self.assertEqual(o['traveler_count'],2)
        legs[1]['price']='3291';o=normalize_bundle(legs,q,NOW.isoformat());self.assertEqual(o['display_price'],329100)
        self.assertEqual(o['segments'][0]['departure_at'],'2026-10-16T07:15:00+08:00')
    def test_tongcheng_exact_airport_and_unknown_tax(self):
        q=query();q['destination_airports']=['PEK']
        rows=[dict(dac='SZX',aac=a,fn='ZH9103',ac='ZH',dt='2026-10-16 07:30',at='2026-10-16 10:30',lps=[dict(atp=1100,ccid=1)]) for a in ('PKX','PEK')]
        r=normalize_response({'success':True,'data':{'ec':0,'fl':rows}},q,NOW.isoformat())
        self.assertEqual(len(r['offers']),1);self.assertEqual(r['offers'][0]['segments'][0]['destination'],'PEK')
        self.assertIsNone(r['offers'][0]['quoted_total']);self.assertIsNone(r['offers'][0]['cash_due_now_estimate'])
    def test_empty_parse_and_access_different(self):
        self.assertEqual(normalize_response({'success':True,'data':{'ec':0,'fl':[]}},query(),NOW.isoformat())['status'],'no_inventory')
        self.assertEqual(normalize_response({'success':False},query(),NOW.isoformat())['status'],'access_unavailable')
        self.assertEqual(classify_page(200,'','',{'ret':False,'code':-1,'bstatus':{'code':1999}}),'access_unavailable')
        self.assertEqual(classify_page(200,'https://login.taobao.com','登录'),'login_required')
        self.assertEqual(classify_page(200,'','Are you a person or a robot?'),'challenge_required')
    def test_catalog_preserves_all_targets(self):
        items=registry(); self.assertTrue({'ctrip','fliggy','qunar','tongcheng','tuniu','trip_com','expedia','booking','agoda','traveloka','kiwi','edreams','opodo','google_flights','skyscanner','kayak','airline_direct','duffel'}<=set(items))
        self.assertFalse(items['ctrip'].capabilities()['supports_search'])

class RuntimeErrors(unittest.TestCase):
    def test_timeout_is_not_parse_error(self):
        from adapters.flight_compare.providers.runtime import classify_exception
        self.assertEqual(classify_exception(TimeoutError()),'timeout')
        self.assertEqual(classify_exception(ValueError()),'parse_error')

class ProviderRuntimeSelection(unittest.TestCase):
    def test_blank_python_uses_current_runtime(self):
        import asyncio,os,sys
        from unittest.mock import patch,AsyncMock
        from adapters.flight_compare.providers.base import ProcessProvider,ProviderContext
        class Process:
            pid=123456789;returncode=0
            communicate=AsyncMock(return_value=(b'{"status":"unsupported"}',b''))
            wait=AsyncMock(return_value=0)
        spawn=AsyncMock(return_value=Process())
        with patch.dict(os.environ,{'FRUGAL_PROVIDER_PYTHON':''}),patch('asyncio.create_subprocess_exec',spawn),patch('os.killpg'):
            asyncio.run(ProcessProvider({'provider_id':'google_flights'})._run('search',{},ProviderContext(probe=True)))
        self.assertEqual(spawn.call_args.args[0],sys.executable)
