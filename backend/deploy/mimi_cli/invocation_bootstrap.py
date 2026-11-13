"""Private trusted startup, renewable leases and MCP child ownership.

Real hosts supply local current identity/permission ports. No config discovery,
registration RPC, browser permission input, or production activation.
"""
import os
import subprocess
import sys
import threading
from pathlib import Path
import assisthub_core
from assisthub_core.tools.authority import CAPABILITIES, CoreAuthorityProxy
from deploy.mimi_cli import native_mcp_authority

class InvocationHost:
    def __init__(self, core, *, current, permits, raw_pairs, ttl=300):
        self.core, self.current, self.permits, self.pairs, self.ttl = core, current, permits, dict(raw_pairs), ttl
        self.children=[]; self.stopped=threading.Event(); self._upstreams=[]
        def effective_current():
            identity=current()
            return identity if all(port()==identity for port in tuple(self._upstreams)) else None
        self.effective_current=effective_current
        self.reference=core.tool_authority.register(current=effective_current, permits=permits, ttl=ttl,
            catalog=set(CAPABILITIES.values()) | set(self.pairs.values()))
        self.proxy=CoreAuthorityProxy(core.socket_path)
        self.native_handle=native_mcp_authority.install(self.proxy, lambda:self.reference, self.pairs)
        self.thread=threading.Thread(target=self._maintain,daemon=True)
        self.thread.start()

    def _maintain(self):
        while not self.stopped.wait(min(self.ttl/3,60)):
            try: self.core.tool_authority.renew(self.reference,self.ttl)
            except Exception:
                # Revoked/expired/changed identity is terminal. Explicit new
                # trusted startup is required; no re-registration loop.
                self.stopped.set()

    def spawn_mcp(self):
        self.core.tool_authority.identity(self.reference)
        necessities={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TMPDIR','SYSTEMROOT') if k in os.environ}
        env=dict(necessities, PYTHONPATH=os.pathsep.join((str(Path(assisthub_core.__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2]))), ASSISTHUB_CORE_SOCKET=self.core.socket_path,
                 ASSISTHUB_MCP_BINDING_REF=self.reference)
        child=subprocess.Popen([sys.executable,'-m','assisthub_core.tools.mcp_server'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env)
        self.children.append(child)
        return child

    def spawn_external_mcp(self, *, command, catalog, connection_identity, upstream_env=None):
        # Required actual upstream identity projection supplied by the existing
        # trusted account/session owner, not requested config or model claims.
        import json
        if connection_identity() != self.core.tool_authority.identity(self.reference):
            raise PermissionError('upstream_identity_mismatch')
        if not set(map(tuple,catalog.values())) <= set(self.pairs.values()):
            raise ValueError('unregistered_external_catalog')
        self._upstreams.append(connection_identity)
        necessities={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TMPDIR','SYSTEMROOT') if k in os.environ}
        env=dict(necessities, PYTHONPATH=os.pathsep.join((str(Path(assisthub_core.__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2]))), ASSISTHUB_CORE_SOCKET=self.core.socket_path,
            ASSISTHUB_MCP_BINDING_REF=self.reference,
            ASSISTHUB_BOUND_MCP=json.dumps(dict(command=command,catalog=catalog,upstream_env=upstream_env or {})))
        child=subprocess.Popen([sys.executable,'-m','deploy.mimi_cli.bound_mcp'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env)
        self.children.append(child)
        return child

    def caller_context(self):
        return native_mcp_authority.activate(self.native_handle)

    def native_attachment(self):
        return dict(socket=self.core.socket_path,reference=self.reference,
            catalog=[[server,operation,list(cap)] for (server,operation),cap in self.pairs.items()])

    def close(self):
        native_mcp_authority.uninstall(self.native_handle)
        self.stopped.set(); self.core.tool_authority.revoke(self.reference)
        for child in self.children:
            if child.poll() is None:
                if child.stdin is not None: child.stdin.close()
                try: child.wait(timeout=1)
                except subprocess.TimeoutExpired: child.terminate()
            child.wait(timeout=5)
            for stream in (child.stdin,child.stdout,child.stderr):
                if stream is not None: stream.close()
        self.thread.join(timeout=2)


def main():
    # Explicit isolated runnable fixture, not a production default identity.
    import argparse, tempfile
    from pathlib import Path
    from assisthub_core.server import CoreServer
    from assisthub_core.tools.authority import HostIdentity
    parser=argparse.ArgumentParser();parser.add_argument('--fixture',action='store_true',required=True)
    parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='invocation-host-',dir='/private/tmp' if sys.platform=='darwin' else None) as directory:
        root=Path(directory)
        with CoreServer(root/'db',root/'blobs',root/'s',service_scopes={},memory_authority_path=root/'memory') as core:
            identity=HostIdentity('fixture-a','default','fixture-account','shared',1)
            host=InvocationHost(core,current=lambda:identity,permits=lambda i,d,o:o=='get_tasks',
                raw_pairs={('assisthub-core','get_tasks'):CAPABILITIES['get_tasks']})
            try:
                child=host.spawn_mcp()
                child.stdin.write('{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n');child.stdin.flush()
                print(child.stdout.readline().strip())
            finally:host.close()

if __name__=='__main__':main()
