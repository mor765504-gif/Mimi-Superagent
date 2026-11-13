import asyncio
import ast
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import sys
import unittest
from assisthub_core.server import CoreServer
from assisthub_core.tools.authority import HostIdentity, GuardedWriter, CAPABILITIES, AuthorityDenied
from assisthub_core.tools import registry
from assisthub_core import store
from deploy.mimi_cli.invocation_bootstrap import InvocationHost
from deploy.mimi_cli import native_mcp_authority as native

class ProcessSession:
    def __init__(self,child):self.child=child;self.calls=[]
    async def call_tool(self,name,args):
        if name!='__host_binding_proof':self.calls.append(name)
        def invoke():
            self.child.stdin.write(json.dumps(dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=name,arguments=args)))+'\n');self.child.stdin.flush()
            response=json.loads(self.child.stdout.readline())
            if 'error' in response:raise AuthorityDenied('child_binding_unavailable')
            return response['result']
        try:return await asyncio.wait_for(asyncio.to_thread(invoke),10)
        except asyncio.TimeoutError:
            self.child.terminate();self.child.wait(timeout=3)
            raise

class ClosureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/private/tmp' if os.sys.platform=='darwin' else None)
        self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.servers=[]
    def host(self,label,ttl=300):
        root=self.root/label;root.mkdir()
        core=CoreServer(root/'db',root/'blobs',root/'s',service_scopes={},memory_authority_path=root/'memory')
        core.start();self.addCleanup(core.stop)
        identity=HostIdentity(label,'default',label,'shared',1)
        host=InvocationHost(core,current=lambda:identity,permits=lambda *_:True,ttl=ttl,
            raw_pairs={('core','get_tasks'):CAPABILITIES['get_tasks'],('external','lookup'):('external-domain','lookup')})
        self.addCleanup(host.close)
        writer=GuardedWriter(core.store,core.tool_authority,host.reference)
        from datetime import datetime,timezone
        writer('record_task',dict(title=label,request_key=label),datetime.now(timezone.utc))
        return host
    def test_real_connections_a_b_and_external(self):
        from deploy.mimi_cli.tests.native_source import required_source
        required_source()
        from deploy.mimi_cli.tests import test_native_mcp_authority as native_fixture
        a=self.host('A');sa=ProcessSession(a.spawn_mcp())
        b=self.host('B');sb=ProcessSession(b.spawn_mcp())
        # Execute the exact patched c075 function with real subprocess sessions.
        harness=native_fixture.NativeHandlerTests();harness.setUp();self.addCleanup(harness.doCleanups)
        native.install(b.proxy,lambda:b.reference,b.pairs)
        connection=SimpleNamespace(session=sa,_rpc_lock=asyncio.Lock())
        ns=harness.factory.__globals__
        ns['_acquire_call_server']=lambda *_:(connection,None)
        async def rpc(server,sn,tn,args):return await server.session.call_tool(tn,args)
        ns['_call_tool_racing_stdio_death']=rpc
        cached=harness.factory('core','get_tasks',10)
        with self.assertRaises(AuthorityDenied):cached({})
        self.assertEqual(sa.calls,[])
        connection.session=sb
        result=cached({})
        self.assertEqual(json.loads(result['content'][0]['text'])['data']['undated'][0]['title'],'B')
        self.assertEqual(sb.calls,['get_tasks'])
        current=[b.reference]
        native.install(b.proxy,lambda:current[0],b.pairs)
        async def switching_rpc(server,sn,tn,args):
            result=await server.session.call_tool(tn,args)
            current[0]=a.reference
            return result
        ns['_call_tool_racing_stdio_death']=switching_rpc
        with self.assertRaises(AuthorityDenied):cached({})
        current[0]=b.reference
        ns['_call_tool_racing_stdio_death']=rpc
        # Real synthetic upstream process, exact external catalog, bound relay.
        upstream=self.root/'external.py'
        upstream.write_text("import sys,json\nfor line in sys.stdin:\n r=json.loads(line)\n if 'id' not in r:continue\n m=r['method']\n result={'tools':[{'name':'lookup','inputSchema':{'type':'object'}}]} if m=='tools/list' else {'content':[{'type':'text','text':'external-ok'}]} if m=='tools/call' else {}\n print(json.dumps({'jsonrpc':'2.0','id':r['id'],'result':result}),flush=True)\n")
        external=ProcessSession(b.spawn_external_mcp(command=[sys.executable,str(upstream)],
            catalog={'lookup':('external-domain','lookup')},connection_identity=lambda:b.current()))
        connection.session=external
        self.assertIn('external-ok',str(harness.factory('external','lookup',10)({})))
        self.assertEqual(external.calls,['lookup'])
        b.core.tool_authority.revoke(b.reference)
        with self.assertRaises(Exception):cached({})
    def test_four_school_tools_real_mcp_and_socket_current_account(self):
        from adapters.moodle_gateway.runtime import runtime_factory
        from adapters.moodle_gateway.tests.fakes import FakeNode, host_context, REF
        root=self.root/'School';root.mkdir();config=host_context(root)
        config.update(core_socket=str(root/'s'),core_host_socket=str(root/'h'))
        Path(config['staging_dir']).mkdir(mode=0o700)
        node=FakeNode()
        factory=runtime_factory(config,environ={'PATH':os.environ['PATH'],
            'ASSISTHUB_MATERIAL_STAGING_DIR':config['staging_dir'],
            'MOODLE_GATEWAY_AUTH_STATE_REF':str(root/'synthetic-auth'),
            'MOODLE_GATEWAY_BASE_URL':'https://example.invalid'},node=node)
        core=CoreServer(root/'db',root/'blobs',root/'s',host_socket_path=root/'h',service_scopes={},memory_authority_path=root/'memory',
            moodle_gateway_factory=factory,moodle_gateway_owner_ref=config['owner_ref'])
        core.start();self.addCleanup(core.stop)
        identity=HostIdentity(config['owner_ref'],'secretary-school',config['account_ref'],'shared',1)
        names=('search_moodle','read_moodle','get_moodle_assignment_bundle','get_moodle_changes')
        host=InvocationHost(core,current=lambda:identity,permits=lambda i,d,o:o in names,
            raw_pairs={('core',n):CAPABILITIES[n] for n in names});self.addCleanup(host.close)
        session=ProcessSession(host.spawn_mcp())
        for name,args in zip(names,({'query':'Synthetic','freshness':'current'},
                {'object_ref':REF,'freshness':'current'}, {'object_ref':REF,'freshness':'current'},{})):
            response=asyncio.run(session.call_tool(name,args))
            self.assertFalse(response.get('isError'),response)
            self.assertNotEqual(json.loads(response['content'][0]['text'])['status'],'unavailable')
        before=len(node.calls);core.tool_authority.revoke(host.reference)
        denied=asyncio.run(session.call_tool('read_moodle',{'object_ref':REF}))
        self.assertTrue(denied['isError'])
        self.assertEqual(json.loads(denied['content'][0]['text'])['status'],'unavailable')
        self.assertEqual(len(node.calls),before)

    def test_queued_direct_writer_revoke_zero_mutation(self):
        host=self.host('W');core=host.core
        ctx=registry.ToolContext(lambda:store.open_reader(core.store.db_path),{},owner_ref='W',
            authority=core.tool_authority,binding_ref=host.reference,
            command=GuardedWriter(core.store,core.tool_authority,host.reference))
        result=[];started=threading.Event();waiting=threading.Event()
        acquire=ctx.command.fence.acquire
        def observed_acquire(*args,**kwargs):
            if threading.current_thread() is not threading.main_thread():waiting.set()
            return acquire(*args,**kwargs)
        ctx.command.fence.acquire=observed_acquire
        before=list(core.store.conn.iterdump())
        core.store._lock.acquire()
        def run():
            started.set();result.append(registry.call_tool('record_task',dict(title='forbidden',request_key='queued'),ctx))
        worker=threading.Thread(target=run);worker.start();started.wait(2)
        # Wait until admission completed and writer waits on the real mutex.
        self.assertTrue(waiting.wait(2))
        core.tool_authority.revoke(host.reference);core.store._lock.release();worker.join(3)
        self.assertFalse(worker.is_alive());self.assertEqual(result[0]['status'],'unavailable')
        self.assertEqual(core.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
        self.assertEqual(list(core.store.conn.iterdump()),before)
    def test_queued_memory_revoke_preserves_existing_fence_and_zero_effect(self):
        host=self.host('Memory');core=host.core
        ctx=registry.ToolContext(lambda:store.open_reader(core.store.db_path),{},owner_ref='Memory',
            authority=core.tool_authority,binding_ref=host.reference,
            memory=core.services.memory.bound_port(owner_ref='Memory',scope='shared'))
        waiting=threading.Event();result=[]
        acquire=core.store._lock.acquire
        def observed(*args,**kwargs):
            if threading.current_thread() is not threading.main_thread():waiting.set()
            return acquire(*args,**kwargs)
        core.store._lock.acquire=observed
        before=list(core.store.conn.iterdump());core.store._lock.acquire()
        worker=threading.Thread(target=lambda:result.append(registry.call_tool('upsert_context',dict(subject_key='queued',summary='forbidden'),ctx)))
        worker.start();self.assertTrue(waiting.wait(2))
        core.tool_authority.revoke(host.reference);core.store._lock.release();worker.join(3)
        self.assertFalse(worker.is_alive());self.assertEqual(result[0]['status'],'unavailable')
        self.assertEqual(list(core.store.conn.iterdump()),before)

    def test_lease_maintenance_never_resurrects_revoke_or_subject_switch(self):
        import time
        host=self.host('L',ttl=.3)
        # The maintenance thread keeps the original reference alive past TTL.
        threading.Event().wait(.65)
        host.proxy.require(host.reference,('assistant','get_tasks'))
        host.core.tool_authority.revoke(host.reference)
        self.assertTrue(host.stopped.wait(.5))
        with self.assertRaises(AuthorityDenied):host.core.tool_authority.renew(host.reference,.3)
        before=len(host.core.tool_authority._bindings)
        with self.assertRaises(Exception):host.proxy.require(host.reference,('assistant','get_tasks'))
        self.assertEqual(len(host.core.tool_authority._bindings),before)

    def test_partial_brief_before_forbidden_sql_and_unguarded_write(self):
        host=self.host('P');core=host.core
        host.core.tool_authority.revoke(host.reference)
        identity=HostIdentity('P','default','P','shared',1)
        ref=core.tool_authority.register(current=lambda:identity,permits=lambda i,d,o:o in {'get_brief','get_tasks','get_schedule'})
        reads=[]
        def reader():
            conn=store.open_reader(core.store.db_path)
            def check(action,table,*args):
                if action==20:
                    reads.append(table)
                    if table in {'usage_ledger','source_events','source_event_latest','interpretation_receipts','component_health'}:raise AssertionError(table)
                return 0
            conn.set_authorizer(check);return conn
        ctx=registry.ToolContext(reader,{},owner_ref='P',authority=core.tool_authority,binding_ref=ref)
        response=registry.call_tool('get_brief',{},ctx)
        self.assertNotEqual(response['status'],'unavailable',response)
        self.assertTrue(response['coverage_gaps']);self.assertIn('tasks',str(response['data']))
        self.assertNotIn('usage_ledger',reads);self.assertNotIn('source_events',reads)
        ctx.command=core.store.command
        self.assertEqual(registry.call_tool('record_task',{},ctx)['status'],'unavailable')

if __name__=='__main__':unittest.main()
