"""Execution-bound unread exports; no scholarly state or material adoption."""
import asyncio
from dataclasses import replace
from threading import Event
import unittest

from adapters.public_research.contracts import ExecutionRequest
from adapters.search_evidence.host_web import NativeSearchPublicPort
from adapters.search_evidence.occurrence import query_digest
from adapters.search_evidence.tests.fakes import FakeProvider, result


class HostWebTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cancel=Event();self.authorized=True
        self.request=ExecutionRequest('execution','execution','public_research','public_research',
                                      {'allowed_domains':[]},budget={'web_calls':4})

    def port(self, providers, **kwargs):
        return NativeSearchPublicPort(kwargs.pop('request',self.request),owner_ref='owner',
            task_ref='trusted-turn',cancel=self.cancel,current_authority=lambda:self.authorized,
            providers=providers,**kwargs)

    async def test_detached_unread_export_exact_query_and_no_source_promotion(self):
        provider=FakeProvider('one')
        port=self.port([provider])
        query='  Exact query  '
        response=await port.search_public(query,allowed_domains=())
        export=response['discovery']
        self.assertEqual(response['status'],'partial');self.assertEqual(response['sources'],[])
        self.assertEqual(export['schema'],'discovery-export/v1')
        self.assertEqual(export['query_digest'],query_digest(query))
        self.assertEqual(export['query'],query);self.assertFalse(export['body_read'])
        self.assertEqual((export['material_refs'],export['evidence_refs']),([],[]))
        actual=export['capability_result']['data']['occurrences'][0]
        self.assertEqual(actual['provider'],'one');self.assertTrue(actual['observed_at'])
        response['discovery']['capability_result']['data']['occurrences'].clear()
        first=port.discovery_exports('execution')
        self.assertEqual(len(first[0]['capability_result']['data']['occurrences']),1)
        first.clear();self.assertEqual(len(port.discovery_exports('execution')),1)
        with self.assertRaises(ValueError):port.discovery_exports('another-execution')

    async def test_shared_counter_failed_attempts_and_concurrent_search_calls(self):
        failed=FakeProvider('failed',error=OSError('private exception'))
        good=FakeProvider('good')
        port=self.port([failed,good])
        responses=await asyncio.gather(*(port.search_public('query '+str(i),allowed_domains=()) for i in range(3)))
        self.assertEqual([r['discovery']['native_calls']['used'] for r in responses],[2,4,4])
        self.assertEqual((len(failed.calls),len(good.calls)),(2,2))
        self.assertEqual(responses[-1]['discovery']['capability_result']['gaps'][0]['code'],'budget_exhausted')
        self.assertNotIn('private exception',str(responses))

    async def test_missing_invalid_budget_and_policy_stop_before_provider(self):
        for budget in ({},{'web_calls':True},{'web_calls':-1},{'web_calls':17},{'web_calls':'4'}):
            with self.subTest(budget=budget):
                provider=FakeProvider('one');port=self.port([provider],request=replace(self.request,budget=budget))
                response=await port.search_public('query',allowed_domains=())
                self.assertEqual(response['status'],'unknown');self.assertEqual(provider.calls,[])
                self.assertEqual(response['discovery']['capability_result']['gaps'][0]['code'],'invalid_web_budget')
        for options in ({'mode':'research'},{'host_cap':True},{'host_cap':-1}):
            provider=FakeProvider('one');port=self.port([provider],**options)
            response=await port.search_public('query',allowed_domains=())
            self.assertEqual(response['status'],'unknown');self.assertEqual(provider.calls,[])

    async def test_stricter_host_cap_and_zero_web_budget(self):
        providers=[FakeProvider('one',error=OSError()),FakeProvider('two')]
        port=self.port(providers,host_cap=1,mode='coverage')
        response=await port.search_public('query',allowed_domains=())
        self.assertEqual(response['discovery']['native_calls'],{'used':1,'limit':1})
        self.assertEqual([len(p.calls) for p in providers],[1,0])
        zero=self.port([FakeProvider('zero')],request=replace(self.request,budget={'web_calls':0}))
        response=await zero.search_public('query',allowed_domains=())
        self.assertEqual(response['discovery']['native_calls'],{'used':0,'limit':0})

    async def test_domain_intersection_narrows_and_disjoint_never_unrestricts(self):
        provider=FakeProvider('one')
        request=replace(self.request,input_payload={'allowed_domains':['sub.example.org']})
        port=self.port([provider],request=request,allowed_domains=('example.org',))
        await port.search_public('query',allowed_domains=())
        self.assertEqual(provider.calls[0]['scope']['allowed_domains'],['sub.example.org'])
        provider=FakeProvider('one');port=self.port([provider],allowed_domains=('example.org',))
        response=await port.search_public('query',allowed_domains=('doi.org',))
        self.assertEqual(provider.calls,[])
        self.assertEqual(response['discovery']['capability_result']['gaps'][0]['code'],'domains_disjoint')

    async def test_current_authority_revoked_between_pages_stops_new_attempt_and_export(self):
        page=result(); data=dict(page.data,cursor='page-2')
        from adapters.capability_contracts import CapabilityResult
        provider=FakeProvider('one',CapabilityResult('ok',data,(),(),(),None),after=lambda:setattr(self,'authorized',False))
        port=self.port([provider],mode='coverage')
        response=await port.search_public('query',allowed_domains=())
        self.assertEqual(len(provider.calls),1)
        self.assertEqual(response['status'],'unknown')
        self.assertIsNone(response['discovery']['capability_result']['data'])
        with self.assertRaises(ValueError):port.discovery_exports('execution')

    async def test_cancel_after_page_preserves_partial_inflight_but_stops_next_provider(self):
        first=FakeProvider('first',after=self.cancel.set);second=FakeProvider('second')
        port=self.port([first,second],mode='coverage')
        response=await port.search_public('query',allowed_domains=())
        self.assertEqual([len(first.calls),len(second.calls)],[1,0])
        self.assertEqual(len(response['discovery']['capability_result']['data']['occurrences']),1)
        self.assertEqual(response['status'],'partial')
        with self.assertRaises(ValueError):port.discovery_exports('execution')
        response=await port.search_public('another query',allowed_domains=())
        self.assertEqual(response['discovery']['native_calls']['used'],1)

    async def test_continuation_mismatch_rejected_before_meter_or_provider(self):
        from adapters.search_evidence.occurrence import continuation_for
        provider=FakeProvider('one');port=self.port([provider])
        token=continuation_for(query_digest('query'),'lookup',0,'one','next')
        for changes in ({'query_digest':query_digest('different')},{'mode':'coverage'},
                        {'provider':'other'},{'cursor':{'url':'http://127.0.0.1'}}):
            response=await port.search_public('query',allowed_domains=(),continuation=dict(token,**changes))
            self.assertEqual(response['discovery']['capability_result']['gaps'][0]['code'],'invalid_continuation')
        self.assertEqual(provider.calls,[])
        response=await port.search_public('query',allowed_domains=(),continuation=token)
        self.assertEqual(provider.calls[0]['budget']['cursor'],'next')
        self.assertEqual(response['discovery']['native_calls']['used'],1)
