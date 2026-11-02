from core.tests.travel_fixture import travel_write
import asyncio
import tempfile
import unittest
from pathlib import Path
from assisthub_core import contracts
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient
from assisthub_core.travel.service import TravelService
from core.tests.test_travel_contracts import query,offer,NOW
from adapters.flight_compare.orchestrator import run_comparison,WorkerDeps
from adapters.flight_compare.providers.base import FlightProvider

class Fake(FlightProvider):
    def __init__(self,name,state,group=None):super().__init__({'provider_id':name,'source_group':group or name,'access_mode':'public_http'});self.state=state
    async def search(self,q,ctx):
        if self.state=='timeout':await asyncio.sleep(.1)
        if self.state=='parse_error':raise ValueError('do not disclose private error')
        offers=[]
        if self.state=='success':
            o=offer();o['provider_id']=self._capabilities['provider_id'];offers=[o]
        return {'status':self.state,'offers':offers,'source_group':self._capabilities['source_group']}

async def unavailable_promotions(timeout):return {'status':'access_unavailable','reason':'test_no_network'}

class Orchestration(unittest.TestCase):
    def test_partial_distinct_states_and_shared_google(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            p=Path(td)
            with CoreServer(p/'db',p/'blobs',p/'sock') as server:
                server.travel_service=TravelService(server.store,'u','chat',clock=lambda:NOW,allow_synthetic=True)
                client=CoreClient(p/'sock');providers={n:Fake(n,s,'google' if n in ('a','b') else n) for n,s in [('a','success'),('b','success'),('c','timeout'),('d','parse_error'),('e','no_inventory')]}
                q=query();q['provider_scope']=list(providers)
                c=travel_write(client.travel, 'start_comparison', {'query':q,'request_key':'test'}, owner='u')
                r=asyncio.run(run_comparison(c,WorkerDeps(client,providers,provider_timeout=.02,promotion_fetcher=unavailable_promotions)))
                states={s['provider_id']:s['status'] for s in r['coverage']['sources']}
                self.assertEqual(states,dict(a='success',b='success',c='timeout',d='parse_error',e='no_inventory'))
                self.assertEqual(r['coverage']['independent_source_groups_succeeded'],1);self.assertEqual(r['status'],'partial')
                self.assertEqual(client.ping()['schema_version'],contracts.SCHEMA_VERSION)
    def test_expansion_not_silently_complete(self):
        from assisthub_core.travel.contracts import normalize_query,QueryContext
        q=query();q['outbound_dates']={'start':'2026-10-01','end':'2026-10-30'}
        result=normalize_query(q,QueryContext(NOW));self.assertEqual(len(result['combinations']),24);self.assertEqual(len(result['unsearched_combinations']),6)
