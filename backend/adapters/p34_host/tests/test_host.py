import asyncio
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from assisthub_core.store import Store
from assisthub_core.core_protocol import CoreError, encode
from assisthub_core.server import _RequestHandler
from assisthub_core.service_host import CoreServiceHost

# Only the native fixture tests restore this method inside their trusted local
# connection seam. The ordinary host tests keep their network prohibition.
_NATIVE_SOCKET_CONNECT = socket.socket.connect


class HostTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = Store(self.root/'core.db', self.root/'blobs'); self.addCleanup(self.store.close)
        self.services = CoreServiceHost(self.store, scopes={'default': {'owner': 'owner', 'profile': 'default', 'chat': 'chat'}},p34_key=b'x'*32)
        def framed(client, op, args=None):
            h = object.__new__(_RequestHandler)
            h.server = SimpleNamespace(store=self.store, privileged=False,
                                       owner_server=SimpleNamespace(services=self.services))
            replies=[]; h._respond=replies.append
            h._dispatch(encode({'v':'1','id':'fixture','op':op,'args':args or {}}))
            r=json.loads(json.dumps(replies[0]))
            if not r['ok']: raise CoreError(r['error']['code'],r['error']['message'])
            return r['result']
        for p in (patch('assisthub_core.core_protocol.CoreClient.call',framed),
                  patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')),
                  patch.object(socket,'getaddrinfo',side_effect=AssertionError('DNS forbidden'))):
            p.start(); self.addCleanup(p.stop)
        # Import after test setup: the missing implementation is an explicit assertion.
        import importlib.util
        self.assertIsNotNone(importlib.util.find_spec('adapters.p34_host.ingress'), 'host ingress module is missing')
        from adapters.p34_host.ingress import IngressBridge
        from assisthub_core.core_protocol import CoreClient
        self.bridge = IngressBridge(CoreClient('/unused'), identity={'owner':'owner','chat':'chat','profile':'default','scope':'default'},
                                    key=b'x'*32, state_dir=self.root/'ingress', scope_verifier=lambda scope:dict(self.services.scopes[scope]))
        self.who = {'sender_id':'owner','chat_id':'chat','message_id':'event-1','profile':'default','platform':'lark','chat_type':'dm'}

    def envelope(self, tool, args, who=None):
        who=who or self.who
        self.bridge.register_turn(who, 'authenticated message')
        return self.bridge.issue(who,tool,args)

    def native_fixture(self, *, body=None, status=200):
        from contextlib import ExitStack
        from urllib.parse import parse_qs, urlsplit
        from adapters.search_evidence.tests.test_native_http import LocalServer, LocalWire, FIXTURES, native
        def pages(path):
            params=parse_qs(urlsplit(path).query)
            provider='openalex' if 'search' in params else 'crossref'
            payload=json.loads((FIXTURES/(provider+'.json')).read_text())
            if provider=='openalex':
                cursor=params['cursor'][0]
                payload['meta']['next_cursor']='page-2' if cursor=='*' else None
                if cursor!='*':payload['results'].insert(0, {'id':'invalid'})
            return json.dumps(payload).encode()
        server=LocalServer(body=pages if body is None else body,status=status)
        self.addCleanup(server.close)
        stack=ExitStack(); self.addCleanup(stack.close)
        stack.enter_context(patch.object(socket.socket,'connect',_NATIVE_SOCKET_CONNECT))
        stack.enter_context(patch.object(native(),'PinnedTransport',side_effect=lambda:LocalWire(server)))
        stack.enter_context(patch.object(native(),'resolve',return_value=['8.8.8.8']))
        return server

    def native_handler(self, model, *, mode='lookup', host_cap=None, domains=()):
        from adapters.p34_host import assisthub_p34_host as host
        from adapters.public_research.tests.test_research import FakeHTTP, repo
        original=host.EventExecution
        # Trusted construction policy, never a model tool argument or endpoint.
        constructor=patch.object(host,'EventExecution',side_effect=lambda **kwargs:original(
            **kwargs,native_mode=mode,native_host_cap=host_cap,native_domains=domains))
        constructor.start(); self.addCleanup(constructor.stop)
        return host.build_research('/unused',self.bridge,
            env={'LUNA_MODEL':'fixture/model','OPENROUTER_API_KEY':'synthetic'},
            state_dir=self.root,github_transport=FakeHTTP(repo()),model_transport=model).handler

    async def native_call(self, handler, args, *, name='research_public', seal=None):
        seal=self.envelope(name,args) if seal is None else seal
        result=await handler.handle({'id':1,'method':'tools/call','params':{'name':name,
            'arguments':dict(args,_host_ingress=seal)}})
        self.assertNotIn('error',result)
        return json.loads(result['result']['content'][0]['text'])

    async def test_signed_native_discovery_saved_read_replay_occurrences_and_usage(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        from adapters.search_evidence.occurrence import query_digest
        server=self.native_fixture()
        query='  synthetic exact query  '
        model=Transport(tool_reply('search_web',{'query':query}),reply({'claims':[],'conflicts':[]}))
        handler=self.native_handler(model,mode='coverage')
        args={'question':'synthetic discovery'};seal=self.envelope('research_public',args)
        result=await self.native_call(handler,args,seal=seal)
        export=result['discovery_exports'][0]
        self.assertEqual(export['schema'],'discovery-export/v1')
        self.assertEqual(export['execution_id'],result['execution_id'])
        self.assertEqual((export['query'],export['query_digest'],export['mode']),(query,query_digest(query),'coverage'))
        self.assertFalse(export['body_read']);self.assertEqual(export['evidence_refs'],[])
        self.assertEqual(export['material_refs'],[]);self.assertEqual(result['sources'],[])
        rows=export['capability_result']['data']['occurrences']
        self.assertEqual([(r['provider'],r['page_or_cursor'],r['rank']) for r in rows],
                         [('openalex','*',1),('openalex','page-2',2),('crossref','*',1)])
        self.assertEqual(len({r['url'] for r in rows}),1)
        self.assertTrue(all(r['observed_at'] and r['query_digest']==query_digest(query) for r in rows))
        self.assertEqual(export['native_calls'],{'used':4,'limit':4})
        self.assertEqual(result['status'],'unknown');self.assertFalse(result['coverage']['exhaustive'])
        self.assertIn('discovery_body_unread',result['coverage']['gaps'])
        self.assertEqual(len(server.calls),3)
        self.assertEqual(result,await self.native_call(handler,args,seal=seal))
        self.assertEqual(result,await self.native_call(handler,{'execution_id':result['execution_id']},name='get_research_result'))
        self.assertEqual((len(server.calls),len(model.calls)),(3,2))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],2)
        self.assertEqual(len(result['usage_refs']),2)
        with self.assertRaises(ValueError):self.bridge.issue(self.who,'research_public',{'question':'changed'})
        # A returned snapshot cannot mutate the persisted capture/replay.
        result['discovery_exports'][0]['capability_result']['data']['occurrences'].clear()
        saved=await self.native_call(handler,args,seal=seal)
        self.assertEqual(len(saved['discovery_exports'][0]['capability_result']['data']['occurrences']),3)
        read_args={'execution_id':saved['execution_id']}
        read_seal=self.bridge.issue(self.who,'get_research_result',read_args)
        self.services.scopes['default']['owner']='different'
        rejected=await handler.handle({'id':1,'method':'tools/call','params':{'name':'get_research_result',
            'arguments':dict(read_args,_host_ingress=read_seal)}})
        self.assertIn('error',rejected);self.assertEqual(len(server.calls),3)

    async def test_signed_native_lookup_cumulative_attempt_budget_across_search_calls(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        server=self.native_fixture()
        model=Transport(tool_reply('search_web',{'query':'lookup'},count=3),reply({'claims':[],'conflicts':[]}))
        handler=self.native_handler(model)
        result=await self.native_call(handler,{'question':'lookup'})
        exports=result['discovery_exports']
        self.assertEqual([e['mode'] for e in exports],['lookup']*3)
        self.assertEqual([e['native_calls']['used'] for e in exports],[2,4,4])
        self.assertEqual(len(server.calls),2)  # each failed DDG attempt also debited
        self.assertEqual(exports[-1]['capability_result']['gaps'][0]['code'],'budget_exhausted')
        self.assertEqual(len(model.calls),2);self.assertEqual(len(result['usage_refs']),2)

    async def test_signed_native_cancel_during_http_retains_usage_and_stops_next_page(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply
        from adapters.search_evidence.tests.test_native_http import FIXTURES
        from threading import Event
        loop=asyncio.get_running_loop();completed=Event()
        def cancel():
            try:self.bridge.cancel(self.who)
            finally:completed.set()
        def body(path):
            loop.call_soon_threadsafe(cancel)
            if not completed.wait(2):raise AssertionError('fixture cancellation did not execute')
            return (FIXTURES/'openalex.json').read_bytes()
        server=self.native_fixture(body=body)
        model=Transport(tool_reply('search_web',{'query':'cancel me'}))
        handler=self.native_handler(model,mode='coverage')
        result=await self.native_call(handler,{'question':'cancel me'})
        self.assertIn('cancelled',result['coverage']['gaps'])
        self.assertNotIn('discovery_exports',result)  # inactive attempt cannot publish late data
        self.assertEqual((len(server.calls),len(model.calls)),(1,1))
        # Cancelled readbacks deliberately return the existing safe state-only
        # shape. Attempt accounting is retained separately, including its refs.
        refs=self.store.conn.execute('SELECT usage_refs_json FROM research_attempt_usage WHERE execution_id=?',
                                     (result['execution_id'],)).fetchone()[0]
        self.assertEqual(len(json.loads(refs)),1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM research_results').fetchone()[0],0)

    async def test_signed_native_authorization_outcome_stays_unread_and_safe(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        server=self.native_fixture(body=b'private error body',status=401)
        model=Transport(tool_reply('search_web',{'query':'unauthorized'}),reply({'claims':[],'conflicts':[]}))
        handler=self.native_handler(model,mode='coverage')
        result=await self.native_call(handler,{'question':'unauthorized'})
        self.assertEqual(result['discovery_exports'][0]['capability_result']['status'],'needs_authorization')
        self.assertEqual(len(server.calls),2)
        self.assertEqual(result['status'],'unknown');self.assertEqual(result['sources'],[])
        self.assertNotIn('private error body',str(result))

    async def test_signed_native_domain_disjoint_and_stricter_cap_fail_closed(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        server=self.native_fixture()
        model=Transport(tool_reply('search_web',{'query':'restricted'}),reply({'claims':[],'conflicts':[]}))
        handler=self.native_handler(model,domains=('example.org',),host_cap=1)
        result=await self.native_call(handler,{'question':'restricted','allowed_domains':['doi.org']})
        self.assertEqual(result['discovery_exports'][0]['capability_result']['gaps'][0]['code'],'domains_disjoint')
        self.assertEqual(result['sources'],[]);self.assertEqual(server.calls,[])

    async def test_signed_native_research_budget_is_same_twelve_call_execution_allowance(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        server=self.native_fixture()
        model=Transport(tool_reply('search_web',{'query':'coverage'},count=4),reply({'claims':[],'conflicts':[]}))
        handler=self.native_handler(model,mode='coverage')
        result=await self.native_call(handler,{'question':'coverage','mode':'research'})
        exports=result['discovery_exports']
        self.assertEqual([e['native_calls'] for e in exports],
                         [{'used':n,'limit':12} for n in (4,8,12,12)])
        self.assertEqual(len(server.calls),9);self.assertEqual(len(result['usage_refs']),2)

    async def test_signed_native_default_factory_lookup_and_stricter_cap(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        from adapters.p34_host.assisthub_p34_host import build_research
        from adapters.public_research.tests.test_research import FakeHTTP, repo
        server=self.native_fixture()
        model=Transport(tool_reply('search_web',{'query':'default'}),reply({'claims':[],'conflicts':[]}))
        handler=build_research('/unused',self.bridge,
            env={'LUNA_MODEL':'fixture/model','OPENROUTER_API_KEY':'synthetic'},
            state_dir=self.root,github_transport=FakeHTTP(repo()),model_transport=model).handler
        result=await self.native_call(handler,{'question':'default','mode':'research'})
        self.assertEqual(result['discovery_exports'][0]['mode'],'lookup')
        self.assertEqual(result['discovery_exports'][0]['native_calls'],{'used':2,'limit':12})
        self.assertEqual(len(server.calls),1)
        # A stricter trusted host cap can only reduce the original allowance.
        who=dict(self.who,message_id='event-capped')
        seal=self.envelope('research_public',{'question':'capped'},who)
        capped=self.native_handler(Transport(tool_reply('search_web',{'query':'capped'}),
                                   reply({'claims':[],'conflicts':[]})),host_cap=1)
        result=await self.native_call(capped,{'question':'capped'},seal=seal)
        self.assertEqual(result['discovery_exports'][0]['native_calls'],{'used':1,'limit':1})
        self.assertEqual(len(server.calls),1)  # failed first DDG attempt exhausts stricter cap

    async def test_signed_native_discovery_never_upgrades_separate_body_evidence(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        from adapters.p34_host.assisthub_p34_host import build_research
        from adapters.public_research.evidence import source
        from adapters.public_research.tests.test_research import FakeHTTP, repo
        server=self.native_fixture();fetches=[]
        url='https://doi.org/10.1234/synthetic'
        class Text:
            async def fetch_public_text(self,url,**kwargs):
                fetches.append((url,kwargs))
                return {'url':url,'text':'explicit synthetic body read'}
        observed=source(url,'fetched_page','body',excerpt='explicit synthetic body read')
        tools=tool_reply('search_web',{'query':'discover'})
        body=tools.body['choices'][0]['message']
        body['tool_calls'].append({'id':'explicit-fetch','type':'function','function':{
            'name':'fetch_public_text','arguments':json.dumps({'url':url})}})
        model=Transport(tools,reply({'claims':[{'claim':'synthetic body claim',
            'source_ids':[observed['source_id']],'qualification':'reported'}],'conflicts':[]}))
        handler=build_research('/unused',self.bridge,
            env={'LUNA_MODEL':'fixture/model','OPENROUTER_API_KEY':'synthetic'},state_dir=self.root,
            github_transport=FakeHTTP(repo()),model_transport=model,public_text=Text()).handler
        result=await self.native_call(handler,{'question':'discover then explicit fetch'})
        self.assertEqual(len(fetches),1);self.assertEqual(len(server.calls),1)
        self.assertEqual(len(result['sources']),1);self.assertEqual(result['status'],'partial')
        export=result['discovery_exports'][0]
        self.assertFalse(export['body_read']);self.assertEqual(export['material_refs'],[])
        self.assertEqual(export['evidence_refs'],[])
        self.assertEqual(result['sources'][0]['source_id'],observed['source_id'])
        self.assertIn('discovery_body_unread',result['coverage']['gaps'])

    async def test_signed_native_tool_policy_and_existing_read_budget_reject_before_http(self):
        from adapters.intelligence.tests.test_ports import Transport, tool_reply
        server=self.native_fixture();model=Transport();handler=self.native_handler(model)
        for index, response in enumerate((
                tool_reply('search_web',{'query':'query','mode':'coverage'}),
                tool_reply('search_web',{'query':'query','endpoint':'http://127.0.0.1'}),
                tool_reply('search_web',{'query':'query'},count=5))):
            with self.subTest(index=index):
                model.steps.append(response)
                args={'question':'denied '+str(index)}
                seal=self.envelope('research_public',args,dict(self.who,message_id='policy-'+str(index)))
                result=await self.native_call(handler,args,seal=seal)
                self.assertEqual(result['status'],'unknown')
                self.assertNotIn('discovery_exports',result)
                self.assertEqual(len(result['usage_refs']),1)
        self.assertEqual(len(model.calls),3);self.assertEqual(server.calls,[])

    async def test_forged_cross_chat_and_changed_payload_rejected(self):
        seal=self.envelope('inspect_github', {'repo':'org/project'})
        trusted=self.bridge.verify(seal,'inspect_github',{'repo':'org/project'})
        self.assertEqual(trusted.owner,'owner'); self.assertEqual(trusted.chat,'chat')
        for value in ('made-up',dict(seal,chat='other')):
            with self.assertRaises(ValueError): self.bridge.verify(value,'inspect_github',{'repo':'org/project'})
        with self.assertRaises(ValueError): self.bridge.verify(seal,'inspect_github',{'repo':'org/other'})
        with self.assertRaises(ValueError): self.bridge.issue(dict(self.who,chat_id='other'),'inspect_github',{})
        another=self.bridge.issue(self.who,'inspect_github',{'repo':'different'})
        self.assertNotEqual(another['operation'],seal['operation'])
        with self.assertRaises(ValueError): self.bridge.verify(seal,'inspect_github',{'repo':'different'})
        with self.assertRaises(ValueError): self.bridge.issue(dict(self.who,message_id='unregistered'),'inspect_github',{})

    async def test_stdio_signed_ingress_core_saved_result_and_untrusted_reads(self):
        from adapters.p34_host.assisthub_p34_host import build_research
        from adapters.resources.mcp_stdio import serve
        from adapters.public_research.tests.test_research import FakeHTTP, repo
        mcp=build_research('/unused',self.bridge,env={},state_dir=self.root,github_transport=FakeHTTP(repo())).handler
        args={'repo':'org/project'}; seal=self.envelope('inspect_github',args)
        async def call(arguments,name='inspect_github'):
            out=io.StringIO()
            await serve(mcp,input_stream=io.StringIO(json.dumps({'id':9,'method':'tools/call','params':{'name':name,'arguments':arguments}})+'\n'),output_stream=out)
            return json.loads(out.getvalue())
        self.assertIn('error', await call(args))
        reply=await call(dict(args,_host_ingress=seal)); self.assertNotIn('error',reply)
        result=json.loads(reply['result']['content'][0]['text']); self.assertEqual(result['status'],'ok')
        self.assertIn('error',await call({'execution_id':result['execution_id']},'get_research_result'))
        self.assertEqual(reply,await call(dict(args,_host_ingress=seal)))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM research_requests').fetchone()[0],1)

    async def test_p2_usage_spooled_replayed_and_cancelled(self):
        from adapters.p34_host.assisthub_p34_host import build_research
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        from adapters.public_research.tests.test_research import FakeHTTP, repo
        args={'question':'release'}; seal=self.envelope('research_public',args)
        transport=Transport(tool_reply('search_repositories',{'query':'project'}),reply({'claims':[],'conflicts':[]}))
        mcp=build_research('/unused',self.bridge,env={'LUNA_MODEL':'fixture/model','OPENROUTER_API_KEY':'synthetic'},
            state_dir=self.root,github_transport=FakeHTTP(repo()),model_transport=transport).handler
        msg={'id':1,'method':'tools/call','params':{'name':'research_public','arguments':dict(args,_host_ingress=seal)}}
        result=await mcp.handle(msg); self.assertNotIn('error',result)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],2)
        from adapters.intelligence import UsageSink
        from adapters.intelligence.usage import map_usage
        row=map_usage({},attempt_id='retained',started_at='2026-09-30T00:00:00+00:00',requested_model='fixture/model',outcome='uncertain')
        sink=UsageSink(lambda _: (_ for _ in ()).throw(OSError()),self.root/'recovery')
        sink.record(row); self.assertEqual(len(list((self.root/'recovery').glob('*.json'))),1)
        from assisthub_core.core_protocol import CoreClient
        sink.submit=CoreClient('/unused').record_usage; self.assertEqual(sink.replay(),1)
        who=dict(self.who,message_id='event-cancel'); self.bridge.register_turn(who,'cancel')
        cancelled=self.bridge.issue(who,'research_public',args); self.bridge.cancel(who)
        with self.assertRaises(ValueError): self.bridge.verify(cancelled,'research_public',args)

    async def test_same_event_metadata_readme_license_and_replays(self):
        from assisthub_core.p34 import digest
        from adapters.p34_host.assisthub_p34_host import build_research
        from adapters.public_research.tests.test_research import FakeHTTP, repo, file_data
        http=FakeHTTP(repo(),repo(),file_data(path='README.md'),repo(),file_data(path='LICENSE'))
        handler=build_research('/unused',self.bridge,env={},state_dir=self.root,github_transport=http).handler
        metadata={'repo':'org/project','scope':'public'}
        payloads=[metadata]+[dict(metadata,path=path,ref='a'*40) for path in ('README.md','LICENSE')]
        seals=[];results=[]
        self.bridge.register_turn(self.who,'P3复验1919')
        for args in payloads:
            seal=self.bridge.issue(self.who,'inspect_github',args);seals.append(seal)
            self.assertEqual(seal['operation'],digest(
                [seal['event'],'inspect_github',seal['arguments_hash']]))
            reply=await handler.handle({'id':1,'method':'tools/call','params':{'name':'inspect_github',
                'arguments':dict(args,_host_ingress=seal)}})
            self.assertNotIn('error',reply)
            result=json.loads(reply['result']['content'][0]['text'])
            self.assertEqual(result['status'],'partial' if 'path' in args else 'ok')
            self.assertEqual(result['coverage']['gaps'],['only_requested_file_read'] if 'path' in args else [])
            self.assertEqual(result['usage_refs'],[])
            if 'path' in args:
                self.assertEqual(result['files'][0]['path'],args['path'])
                self.assertEqual(result['files'][0]['ref'],args['ref'])
            results.append(result)
        self.assertEqual(len({r['execution_id'] for r in results}),3)
        for args,seal,result in zip(payloads,seals,results):
            fresh=self.bridge.issue(self.who,'inspect_github',args)
            self.assertEqual(fresh['operation'],seal['operation'])
            self.bridge.verify(seal,'inspect_github',args)
            reply=await handler.handle({'id':1,'method':'tools/call','params':{'name':'inspect_github',
                'arguments':dict(args,_host_ingress=fresh)}})
            self.assertEqual(json.loads(reply['result']['content'][0]['text']),result)
            with self.assertRaises(ValueError):self.bridge.verify(seal,'inspect_github',dict(args,repo='org/other'))
            with self.assertRaises(ValueError):self.bridge.verify(dict(seal,operation='0'*64),'inspect_github',args)
        self.assertEqual(len(http.calls),5)
        for table in ('p34_operations','research_requests','research_results','research_attempt_usage'):
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0],3)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],0)
        from adapters.public_research.service import github_arguments
        with self.assertRaisesRegex(ValueError,'exact_ref_required'):github_arguments(dict(metadata,path='README.md'))
        self.bridge.cancel(self.who)
        for args,seal in zip(payloads,seals):
            with self.assertRaises(ValueError):self.bridge.verify(seal,'inspect_github',args)

    async def test_legacy_metadata_result_reused_without_provider_or_new_write(self):
        from assisthub_core.p34 import digest
        from adapters.p34_host.private import load_json, write_json
        from adapters.p34_host.assisthub_p34_host import build_research
        from adapters.public_research.tests.test_research import FakeHTTP
        args={'repo':'org/project','scope':'public'}
        event=self.bridge.register_turn(self.who,'legacy message');legacy=digest([event,'inspect_github'])
        with self.store.conn:
            self.store.conn.execute('INSERT INTO p34_operations VALUES(?,?,?,?)',(legacy,event,'inspect_github',digest(args)))
        path=self.root/'ingress'/(event+'.json');state=load_json(path)
        state['operations']['inspect_github']=digest(args);write_json(path,state)
        service=self.services.research['default']
        eid=service.create_research_request('inspect_github',legacy,args)['execution_id']
        attempt=service.begin_attempt(eid);saved={'execution_id':eid,'status':'ok','usage_refs':[]}
        service.record_research_result(eid,**attempt,result=saved)
        seal=self.bridge.issue(self.who,'inspect_github',args)
        self.assertEqual(seal['operation'],legacy);self.bridge.verify(seal,'inspect_github',args)
        http=FakeHTTP()
        handler=build_research('/unused',self.bridge,env={},state_dir=self.root,github_transport=http).handler
        reply=await handler.handle({'id':1,'method':'tools/call','params':{'name':'inspect_github',
            'arguments':dict(args,_host_ingress=seal)}})
        self.assertEqual(json.loads(reply['result']['content'][0]['text']),saved)
        with self.assertRaisesRegex(ValueError,'message_operation_payload_conflict'):
            self.bridge.issue(self.who,'inspect_github',dict(args,path='README.md',ref='a'*40))
        self.assertEqual(http.calls,[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM p34_operations').fetchone()[0],1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM research_requests').fetchone()[0],1)

    async def test_other_tools_still_reject_changed_parameters(self):
        self.bridge.register_turn(self.who,'authenticated message')
        for tool in ('research_public','get_research_result','find_ebooks','get_ebook_request','acquire_ebook','deliver_ebook'):
            args={'value':'first'};seal=self.bridge.issue(self.who,tool,args)
            self.assertEqual(self.bridge.issue(self.who,tool,args)['operation'],seal['operation'])
            with self.assertRaisesRegex(ValueError,'message_operation_payload_conflict'):
                self.bridge.issue(self.who,tool,{'value':'changed'})
            with self.assertRaises(ValueError):self.bridge.verify(seal,tool,{'value':'changed'})

    async def test_host_ebook_find_acquire_deliver_core_receipt_and_no_resend(self):
        from adapters.p34_host.assisthub_p34_host import build_ebooks
        from adapters.p34_host.sources import LegalArchive
        from adapters.resources.tests.test_resources import FakeTransport, FakeResponse, epub_fixture, PUBLIC_IP
        content=epub_fixture(); calls=[]
        class Metadata:
            def get(self,url,params):
                if 'advancedsearch' in url:return {'response':{'numFound':1,'docs':[{'identifier':'book'}]}}
                return {'metadata':{'title':'合成测试书','creator':['测试作者'],
                        'licenseurl':'https://creativecommons.org/publicdomain/zero/1.0/'},'files':[{'name':'book.epub'}]}
        class Lark:
            def request(self,method,path,**kwargs):
                calls.append((method,path,kwargs))
                if 'auth/' in path:return {'code':0,'tenant_access_token':'synthetic'}
                if path.endswith('/files'):
                    self.assertion=kwargs['file'][0]==content
                    return {'code':0,'data':{'file_key':'file'}}
                if method=='POST':return {'code':0,'data':{'message_id':'message'}}
                return {'code':0,'data':{'items':[{'message_id':'message','chat_id':'chat','msg_type':'file',
                    'body':{'content':json.dumps({'file_key':'file'})}}]}}
        creds=self.root/'docs.env'; creds.write_text('P34_LARK_APP_ID=s\nP34_LARK_APP_SECRET=s\n'); creds.chmod(0o600)
        downloads=FakeTransport(FakeResponse(content,headers={'Content-Type':'application/epub+zip','Content-Length':str(len(content))}))
        lark=Lark()
        mcp=build_ebooks('/unused',self.bridge,state_dir=self.root,document_env=creds,document_transport=lark,
            sources=[LegalArchive(Metadata())],download_transport=downloads,resolver=lambda *a,**kw:[PUBLIC_IP]).handler
        async def call(name,args,who=None):
            seal=self.envelope(name,args,who)
            result=await mcp.handle({'id':1,'method':'tools/call','params':{'name':name,'arguments':dict(args,_host_ingress=seal)}})
            self.assertNotIn('error',result)
            return json.loads(result['result']['content'][0]['text'])
        found=await call('find_ebooks',{'query':{'title':'合成测试书'}})
        self.assertEqual(found['status'],'ok'); cid=found['candidates'][0]['candidate_id']
        artifact=await call('acquire_ebook',{'request_id':found['request_id'],'candidate_id':cid,'expected_candidate_version':found['version']})
        self.assertEqual(artifact['verification']['format_integrity'],'valid')
        args={'artifact_id':artifact['artifact_id']}
        result=await call('deliver_ebook',args)
        self.assertEqual(result['status'],'sent')
        self.assertEqual((await call('deliver_ebook',args,dict(self.who,message_id='retry-new-turn')))['status'],'sent')
        self.assertEqual(len([c for c in calls if c[0]=='POST' and c[1].startswith('/im/v1/messages')]),1)
        self.assertTrue(lark.assertion); self.assertEqual(len(downloads.calls),1)
        self.assertEqual(list((self.root/'downloads').iterdir()),[])
        row=self.store.conn.execute('SELECT status,evidence_json FROM resource_deliveries').fetchone()
        self.assertEqual(row['status'],'sent'); self.assertIn('message_chat_file_matched',row['evidence_json'])

    async def test_event_cancel_during_download_stops_next_read_cleans_temp_and_core_request(self):
        from adapters.p34_host.assisthub_p34_host import build_ebooks
        from adapters.resources.tests.test_resources import FakeTransport, FakeResponse, epub_fixture, PUBLIC_IP
        from adapters.ebook_acquire.sources.base import Page
        class Source:
            source_id='fixture'
            def search(self,*a):return Page([{'candidate_id':'book','source_id':'fixture','title':'合成测试书',
                'authors':['测试作者'],'format':'epub','filename':'book.epub','access_kind':'direct_download',
                'source_refs':['fixture:explicit-rights'],'download_url':'https://public.example/book.epub'}])
        content=epub_fixture(); reads=[]
        class Chunks(FakeResponse):
            def read(peer,n,*,deadline):
                reads.append(1)
                if len(reads)==1:
                    self.bridge.cancel(self.who)
                    return peer.body.read(min(32,n))
                return peer.body.read(n)
        response=Chunks(content,headers={'Content-Type':'application/epub+zip','Content-Length':str(len(content))})
        mcp=build_ebooks('/unused',self.bridge,state_dir=self.root,sources=[Source()],
            download_transport=FakeTransport(response),resolver=lambda *a,**kw:[PUBLIC_IP]).handler
        async def call(name,args):
            seal=self.envelope(name,args)
            result=await mcp.handle({'id':1,'method':'tools/call','params':{'name':name,'arguments':dict(args,_host_ingress=seal)}})
            if name=='acquire_ebook':self.assertEqual(len(reads),1,'event cancellation must stop subsequent download reads')
            self.assertNotIn('error',result)
            return json.loads(result['result']['content'][0]['text'])
        found=await call('find_ebooks',{'query':{'title':'合成测试书'}})
        acquired=await call('acquire_ebook',{'request_id':found['request_id'],'candidate_id':'book','expected_candidate_version':found['version']})
        self.assertEqual(len(reads),1)
        self.assertEqual(acquired['reason'],'cancelled')
        self.assertTrue(response.closed); self.assertEqual(list((self.root/'downloads').iterdir()),[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM resource_artifacts').fetchone()[0],0)
        self.assertEqual(self.services.resources['default'].call('read_ebook_request',{'request_id':found['request_id']})['status'],'cancelled')

    async def test_tools_call_notifications_have_no_response_or_core_side_effect(self):
        from adapters.p34_host.assisthub_p34_host import build_research,build_ebooks
        for binding in (build_research('/unused',self.bridge,env={},state_dir=self.root),
                        build_ebooks('/unused',self.bridge,state_dir=self.root)):
            self.assertIsNone(await binding.handler.handle({'method':'tools/call','params':{'name':'inspect_github','arguments':{}}}))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM research_requests').fetchone()[0],0)

    async def test_mapping_missing_mismatch_expiry_and_no_rpc_authority(self):
        args={'repo':'org/project'}; seal=self.envelope('inspect_github',args)
        self.services.scopes['default']['owner']='other-owner'
        with self.assertRaisesRegex(ValueError,'core_scope_mapping_mismatch'):
            self.bridge.verify(seal,'inspect_github',args)
        self.services.scopes['default']['owner']='owner'
        self.bridge.scope_verifier=None
        with self.assertRaisesRegex(ValueError,'core_scope_mapping_unverifiable'):
            self.bridge.verify(seal,'inspect_github',args)
        self.bridge.scope_verifier=lambda scope:dict(self.services.scopes[scope])
        self.bridge.clock=lambda:seal['expires']+1
        with self.assertRaises(ValueError):self.bridge.verify(seal,'inspect_github',args)

    async def test_cancellation_during_model_call_accounts_but_prevents_second_call(self):
        from adapters.p34_host.assisthub_p34_host import build_research
        from adapters.intelligence.tests.test_ports import Transport, tool_reply
        from adapters.public_research.tests.test_research import FakeHTTP, repo
        args={'question':'cancel now'}; seal=self.envelope('research_public',args)
        def cancel(body):
            self.bridge.cancel(self.who)
            return tool_reply('search_repositories',{'query':'project'})
        transport=Transport(cancel)
        http=FakeHTTP(repo())
        mcp=build_research('/unused',self.bridge,env={'LUNA_MODEL':'fixture/model','OPENROUTER_API_KEY':'synthetic'},
            state_dir=self.root,github_transport=http,model_transport=transport).handler
        r=await mcp.handle({'id':1,'method':'tools/call','params':{'name':'research_public','arguments':dict(args,_host_ingress=seal)}})
        self.assertNotIn('error',r)
        data=json.loads(r['result']['content'][0]['text'])
        self.assertIn('cancelled',data['coverage']['gaps'])
        self.assertEqual(len(transport.calls),1); self.assertEqual(http.calls,[])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM research_results').fetchone()[0],0)

    async def test_optional_search_injection_is_preserved(self):
        from adapters.p34_host.assisthub_p34_host import build_research
        from adapters.intelligence.tests.test_ports import Transport, tool_reply, reply
        from adapters.public_research.evidence import source
        from adapters.public_research.tests.test_research import FakeHTTP, repo
        class Search:
            async def search_public(self,query,*,allowed_domains):
                return {'status':'ok','sources':[source('https://public.example/page','fetched_page','body',excerpt='evidence')], 'coverage_gaps':[]}
        args={'question':'lookup'}; seal=self.envelope('research_public',args)
        model=Transport(tool_reply('search_web',{'query':'lookup'}),reply({'claims':[],'conflicts':[]}))
        mcp=build_research('/unused',self.bridge,env={'LUNA_MODEL':'fixture/model','OPENROUTER_API_KEY':'synthetic'},
            state_dir=self.root,github_transport=FakeHTTP(repo()),model_transport=model,web_search=Search()).handler
        r=await mcp.handle({'id':1,'method':'tools/call','params':{'name':'research_public','arguments':dict(args,_host_ingress=seal)}})
        data=json.loads(r['result']['content'][0]['text'])
        self.assertEqual(data['capabilities']['web_search']['availability'],'available')
        self.assertEqual(data['capabilities']['web_search']['reason'],'host_public_search_injected')
        self.assertEqual(len(data['sources']),1)
        self.assertNotIn('discovery_exports',data)

    async def test_signed_ingress_verified_in_separate_process_without_session_env(self):
        seal=self.envelope('inspect_github',{'repo':'org/project'})
        script="""
import json,sys,socket
from pathlib import Path
from adapters.p34_host.ingress import IngressBridge
socket.socket.connect=lambda *a: (_ for _ in ()).throw(AssertionError('network forbidden'))
socket.getaddrinfo=lambda *a: (_ for _ in ()).throw(AssertionError('DNS forbidden'))
class Core:
 def call(self,op,a):
  if a['operation']=='authorize':return {'request_key':__import__('assisthub_core.p34',fromlist=['operation_key']).operation_key(a['args']['event_key'],a['args']['tool'],a['args']['arguments_hash'])}
  raise AssertionError('unexpected operation')
 def ingest(self,e): return {'status':'duplicate','content_hash':e['content_hash'],'idempotency_key':e['idempotency_key'],'receipt_id':'fixture'}
b=IngressBridge(Core(),identity={'owner':'owner','chat':'chat','profile':'default','scope':'default'},key=b'x'*32,state_dir=Path(sys.argv[1]),scope_verifier=lambda scope:{'owner':'owner','profile':'default','chat':'chat'})
t=b.verify(json.loads(sys.stdin.read()),'inspect_github',{'repo':'org/project'})
print(json.dumps({'event':t.event_key,'owner':t.owner,'chat':t.chat}))
"""
        p=subprocess.run([sys.executable,'-c',script,str(self.root/'ingress')],input=json.dumps(seal),text=True,capture_output=True,
                         env={'PYTHONPATH':os.pathsep.join((str(Path.cwd()/'core'),str(Path.cwd()))),'PYTHONDONTWRITEBYTECODE':'1'},timeout=10)
        self.assertEqual(p.returncode,0,p.stderr); self.assertEqual(json.loads(p.stdout)['chat'],'chat')
        self.bridge.cancel(self.who)
        denied=subprocess.run([sys.executable,'-c',script,str(self.root/'ingress')],input=json.dumps(seal),text=True,capture_output=True,
                         env={'PYTHONPATH':os.pathsep.join((str(Path.cwd()/'core'),str(Path.cwd()))),'PYTHONDONTWRITEBYTECODE':'1'},timeout=10)
        self.assertNotEqual(denied.returncode,0); self.assertIn('trusted_ingress_rejected',denied.stderr)


if __name__=='__main__': unittest.main()
