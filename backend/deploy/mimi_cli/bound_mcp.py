"""Bound stdio MCP client/relay with correlated bounded RPC and pagination."""
import json
import os
import subprocess
import sys
import queue
import threading
import uuid
import time
import selectors
from assisthub_core.tools.authority import CoreAuthorityProxy

class StdioClient:
    def __init__(self,command,env,timeout=30):
        self.child=subprocess.Popen(command,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        self.timeout=timeout
        os.set_blocking(self.child.stdin.fileno(),False)
        self.messages=queue.Queue(maxsize=512)
        def read():
            try:
                for line in self.child.stdout:
                    if len(line)>4*1024*1024:raise ValueError('oversized_mcp_message')
                    self.messages.put(json.loads(line))
            finally:self.messages.put(None)
        self.reader=threading.Thread(target=read,daemon=True);self.reader.start()
    def send(self,message,deadline=None):
        deadline=deadline if deadline is not None else time.monotonic()+self.timeout
        frame=(json.dumps(message)+'\n').encode()
        if len(frame)>4*1024*1024:raise ValueError('oversized_mcp_frame')
        view=memoryview(frame)
        with selectors.DefaultSelector() as selector:
            selector.register(self.child.stdin.fileno(),selectors.EVENT_WRITE)
            while view:
                remaining=deadline-time.monotonic()
                if remaining<=0 or not selector.select(remaining):raise TimeoutError('upstream_mcp_write_timeout')
                try: written=os.write(self.child.stdin.fileno(),view)
                except BlockingIOError:continue
                view=view[written:]
    def rpc(self,method,params=None):
        deadline=time.monotonic()+self.timeout
        try:
            return self._rpc(method,params,deadline)
        except TimeoutError:
            self.close()
            raise
    def _rpc(self,method,params,deadline):
        request_id=uuid.uuid4().hex
        self.send(dict(jsonrpc='2.0',id=request_id,method=method,params=params or {}),deadline)
        for _ in range(512):
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('upstream_mcp_timeout')
            try: message=self.messages.get(timeout=remaining)
            except queue.Empty: raise TimeoutError('upstream_mcp_timeout')
            if message is None:raise EOFError('upstream_closed')
            if 'method' in message:
                if 'id' in message:
                    # No sampling/elicitation/roots capabilities were advertised.
                    response=dict(jsonrpc='2.0',id=message['id'])
                    if message['method']=='ping':response['result']={}
                    else:response['error']={'code':-32601,'message':'unsupported_client_capability'}
                    self.send(response,deadline)
                # Notifications are consumed, never mistaken for a response.
                continue
            if message.get('id')!=request_id:continue
            if 'error' in message:raise RuntimeError('upstream_mcp_error')
            return message['result']
        raise ValueError('mcp_message_limit')
    def paginate(self,method,key):
        rows=[];cursor=None;seen=set()
        for _ in range(64):
            response=self.rpc(method,{'cursor':cursor} if cursor else {})
            rows.extend(response[key])
            if len(rows)>10000:raise ValueError('mcp_inventory_limit')
            cursor=response.get('nextCursor')
            if not cursor:return rows
            if not isinstance(cursor,str) or cursor in seen:raise ValueError('mcp_cursor_cycle')
            seen.add(cursor)
        raise ValueError('mcp_page_limit')
    def close(self):
        if self.child.poll() is None:
            self.child.terminate()
            try:self.child.wait(timeout=.25)
            except subprocess.TimeoutExpired:self.child.kill();self.child.wait(timeout=.25)
        for stream in (self.child.stdin,self.child.stdout):
            if not stream.closed:stream.close()
        self.reader.join(timeout=.2)

UTILITIES={'resources/list':('resources','resources'), 'resources/read':None,
           'prompts/list':('prompts','prompts'),'prompts/get':None}

def serve(command,catalog,reference,socket_path,source=None,sink=None,upstream_env=None):
    source=source or sys.stdin;sink=sink or sys.stdout
    authority=CoreAuthorityProxy(socket_path)
    environment={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TMPDIR','SYSTEMROOT') if k in os.environ}
    if upstream_env:
        if any(k.startswith('ASSISTHUB_') for k in upstream_env):raise ValueError('private_host_transport_not_for_upstream')
        environment.update(upstream_env)
    client=StdioClient(command,environment)
    try:
        initialized=client.rpc('initialize',{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'bound-host','version':'1'}})
        client.send({'jsonrpc':'2.0','method':'notifications/initialized'})
        def tools():
            inventory={row['name']:row for row in client.paginate('tools/list','tools')}
            if not (set(catalog)-set(UTILITIES))<=set(inventory):raise ValueError('registered_catalog_mismatch')
            return inventory
        inventory=tools() if set(catalog)-set(UTILITIES) else {}
        for line in source:
            request=json.loads(line);rid=request.get('id');method=request.get('method');params=request.get('params',{})
            if rid is None:continue
            try:
                if method=='initialize':
                    result={'protocolVersion':'2025-03-26','capabilities':initialized.get('capabilities',{}),
                            'serverInfo':{'name':'bound-host','version':'1'}}
                elif method=='ping':result={}
                elif method=='tools/list':
                    inventory=tools();allowed=[]
                    for name in set(catalog)-set(UTILITIES):
                        try:authority.require(reference,tuple(catalog[name]));allowed.append(inventory[name])
                        except Exception:pass
                    result={'tools':allowed}
                elif method=='tools/call' and params.get('name')=='__host_binding_proof':
                    result={'content':[{'type':'text','text':json.dumps({'proof':authority.proof(reference,params['arguments']['nonce'])})}]}
                elif method=='tools/call' or method in UTILITIES:
                    name=params['name'] if method=='tools/call' else method
                    capability=tuple(catalog[name]);authority.require(reference,capability)
                    if method in UTILITIES and UTILITIES[method]:
                        _,key=UTILITIES[method];result={key:client.paginate(method,key)}
                    else:result=client.rpc(method,params)
                    authority.require(reference,capability)
                else:raise ValueError('unmapped_method')
                response=dict(jsonrpc='2.0',id=rid,result=result)
            except Exception:response=dict(jsonrpc='2.0',id=rid,error={'code':-32602,'message':'current_host_authority_required'})
            sink.write(json.dumps(response)+'\n');sink.flush()
    finally:client.close()

def main():
    import signal
    def stop(*_):raise SystemExit(0)
    signal.signal(signal.SIGTERM,stop)
    config=json.loads(os.environ['ASSISTHUB_BOUND_MCP'])
    serve(config['command'],config['catalog'],os.environ['ASSISTHUB_MCP_BINDING_REF'],os.environ['ASSISTHUB_CORE_SOCKET'],upstream_env=config.get('upstream_env'))
if __name__=='__main__':main()
