"""Current-authority admission/release on real Core + newline MCP transport."""
import io
import json
import tempfile
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.tools import registry, mcp_server
from assisthub_core.tools.authority import HostAuthority, HostIdentity, bind_local_client, CAPABILITIES


class InvocationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='authority-')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.server = CoreServer(root/'db', root/'blobs', root/'s', service_scopes={}, memory_authority_path=root/'memory')
        self.server.start()
        self.addCleanup(self.server.stop)
        self.identity = HostIdentity('alice', 'default', 'account-a', 'shared', 1)
        self.allowed = {'get_tasks', 'record_task'}
        self.client = bind_local_client(self.server, current=lambda:self.identity,
                                       permits=lambda i,d,o:o in self.allowed)
        self.dispatcher = mcp_server.CoreDispatcher(root/'s', binding_ref=self.client.binding_ref)

    def wire(self, method, params=None):
        source = io.StringIO(json.dumps(dict(jsonrpc='2.0', id=1, method=method, params=params or {}))+'\n')
        out = io.StringIO()
        mcp_server.serve(self.dispatcher, source, out)
        return json.loads(out.getvalue())

    def test_inventory_mapping_and_real_call(self):
        self.assertEqual(set(registry.IMPLEMENTED_TOOLS), set(CAPABILITIES))
        names = [t['name'] for t in self.wire('tools/list')['result']['tools']]
        self.assertEqual(set(names), self.allowed)
        response = self.wire('tools/call', dict(name='get_tasks', arguments={}))
        self.assertFalse(response['result']['isError'])
        receipt = self.client.tool('record_task', {'title':'authorized task', 'request_key':'authority-test'})
        self.assertTrue(receipt['data']['applied'])
        self.assertTrue(self.client.tool('get_tasks')['data']['undated'])

    def test_revoke_cached_direct_and_forgery_before_reader(self):
        self.wire('tools/list')
        self.client.tool('record_task', {'title':'retained','request_key':'retain-on-revoke'})
        self.allowed.clear()
        with patch.object(registry, '_dispatch_get_tasks', side_effect=AssertionError('protected read')):
            # _DISPATCH is the actual registered callable, so count at its boundary.
            with patch.dict(registry._DISPATCH, get_tasks=lambda *_:self.fail('protected dispatch')):
                for ref in (None, 'forged', self.client.binding_ref):
                    with self.assertRaises(CoreError):
                        CoreClient(self.server.socket_path, binding_ref=ref).tool('get_tasks', {'binding_ref':self.client.binding_ref})
                self.assertEqual(self.client.tool_discovery(), [])
                self.assertTrue(self.wire('tools/call', dict(name='get_tasks', arguments={}))['result']['isError'])
        # Accepted history is retained after revocation.
        with self.server.store._lock:
            self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
        self.allowed.add('get_tasks')
        self.server.tool_authority.revoke(self.client.binding_ref)
        with self.assertRaises(CoreError):self.client.tool('get_tasks')

    def test_identity_change_and_expiry(self):
        self.identity = HostIdentity('bob','default','account-a','shared',2)
        self.assertEqual(self.client.tool_discovery(), [])
        with self.assertRaises(CoreError):self.client.tool('get_tasks')
        a=HostAuthority()
        ref=a.register(current=lambda:self.identity, permits=lambda *_:True, ttl=.00001)
        with patch('assisthub_core.tools.authority.time.monotonic', return_value=1e30):
            self.assertEqual(a.tool_names(ref, ['get_tasks']), [])

    def test_registry_release_and_brief_zero_read(self):
        count=[]
        ctx=registry.ToolContext(lambda:count.append('read'), {}, owner_ref='alice', authority=self.server.tool_authority, binding_ref=self.client.binding_ref)
        result=registry.call_tool('get_brief', {}, ctx)
        self.assertEqual(result['status'], 'unavailable');self.assertEqual(count, [])
        def handler(*_):
            count.append('effect');self.allowed.clear()
            return {'secret':'internal-result'}
        with patch.dict(registry._DISPATCH, get_tasks=handler):
            result=registry.call_tool('get_tasks', {}, ctx)
        self.assertEqual(count,['effect']);self.assertIsNone(result['data'])
        self.assertEqual(registry.call_tool('get_tasks',{},registry.ToolContext(lambda:self.fail('reader'),{}))['status'],'unavailable')

    def test_real_mcp_process_explicit_config(self):
        backend = Path(__file__).resolve().parents[2]
        env = dict(os.environ, PYTHONPATH=str(backend/'core')+os.pathsep+str(backend),
                   ASSISTHUB_CORE_SOCKET=self.server.socket_path,
                   ASSISTHUB_MCP_BINDING_REF=self.client.binding_ref)
        messages = [dict(jsonrpc='2.0',id=1,method='tools/list'),
                    dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name='get_tasks',arguments={}))]
        process = subprocess.run([sys.executable,'-m','assisthub_core.tools.mcp_server'],
            input=''.join(json.dumps(m)+'\n' for m in messages),text=True,capture_output=True,
            cwd=self.tmp.name,env=env,timeout=10)
        self.assertEqual(process.returncode,0,process.stderr)
        responses=[json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual({t['name'] for t in responses[0]['result']['tools']},self.allowed)
        self.assertFalse(responses[1]['result']['isError'])
        self.assertNotIn(self.client.binding_ref, process.stdout+process.stderr)

    def test_business_claims_never_grant(self):
        for key in ('binding_ref','role','profile','_meta'):
            response=self.client.tool('get_tasks', {key:'owner'})
            self.assertEqual(response['status'],'unavailable')

if __name__=='__main__':unittest.main()
