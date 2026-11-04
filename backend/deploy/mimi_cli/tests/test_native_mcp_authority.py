import ast
import asyncio
from contextlib import asynccontextmanager
import contextvars
import json
from functools import partial
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from deploy.mimi_cli import native_mcp_authority as native
from assisthub_core.tools.authority import HostAuthority, HostIdentity, AuthorityDenied

from deploy.mimi_cli.tests.native_source import required_source

class NativeHandlerTests(unittest.TestCase):
    def setUp(self):
        source=required_source()
        self.tmp=tempfile.TemporaryDirectory(prefix='native-gate-');self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);(root/'tools').mkdir();(root/'.mcp-authority-disposable').touch()
        shutil.copyfile(source/'tools/mcp_tool_handlers.py',root/'tools/mcp_tool_handlers.py')
        patched=native.patch_disposable(root)
        tree=ast.parse(patched.read_text())
        function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_make_tool_handler')
        self.authority=HostAuthority();self.allowed={'get_tasks'}
        identity=HostIdentity('a','default','a','shared',1)
        self.ref=self.authority.register(current=lambda:identity,permits=lambda i,d,o:o in self.allowed)
        self.calls=[];self.revoke=False
        async def proof_tool(name,args):
            return {'content':[{'text':json.dumps({'proof':self.authority.proof(self.ref,args['nonce'])})}]}
        server=SimpleNamespace(_rpc_lock=asyncio.Lock(),session=SimpleNamespace(call_tool=proof_tool))
        @asynccontextmanager
        async def inflight(*args,**kwargs):yield
        async def rpc(server,sn,tn,args):
            self.calls.append((sn,tn,args))
            if self.revoke:self.authority.revoke(self.ref)
            return 'protected-result'
        def dispatch(sn,s,op,call,*args,**kwargs):return asyncio.run(call())
        noop=lambda *a,**k:None
        namespace=dict(contextvars=contextvars,partial=partial,
            _trust_gate_check=noop,_check_circuit_breaker=noop,_acquire_call_server=lambda *_:(server,None),
            _tool_is_read_only=lambda *_:True,_track_inflight_rpc=inflight,
            _call_tool_racing_stdio_death=rpc,_render_call_tool_result=lambda result,_:result,
            _dispatch=dispatch,_handle_session_expired_and_retry=noop,
            _handle_stdio_child_exited_and_retry=noop,_handle_auth_error_and_retry=noop)
        exec(compile(ast.Module(body=[function],type_ignores=[]),str(patched),'exec'),namespace)
        self.factory=namespace['_make_tool_handler']
        native._current.set(None);self.addCleanup(native._current.set,None)

    def test_raw_collision_cached_closures_and_unbound(self):
        first=self.factory('a-b','read',10);second=self.factory('a_b','read',10)
        with self.assertRaises(AuthorityDenied):first({})
        native.install(self.authority,lambda:self.ref,{('a-b','read'):('assistant','get_tasks'),('a_b','read'):('system','get_ai_cost')})
        self.assertEqual(first({}),'protected-result')
        with self.assertRaises(AuthorityDenied):second({'role':'owner','binding_ref':self.ref})
        self.allowed.clear()
        with self.assertRaises(AuthorityDenied):first({})
        self.assertEqual(len(self.calls),1)

    def test_async_release_after_revoke(self):
        native.install(self.authority,lambda:self.ref,{('a-b','read'):('assistant','get_tasks')})
        self.revoke=True
        with self.assertRaises(AuthorityDenied):self.factory('a-b','read',10)({})
        self.assertEqual(len(self.calls),1)

    def test_patcher_refuses_unmarked_and_unknown_source(self):
        with self.assertRaises(ValueError):native.patch_disposable(Path(self.tmp.name)/'missing')
        with self.assertRaises(ValueError):native.patch_disposable(self.tmp.name)

if __name__=='__main__':unittest.main()
