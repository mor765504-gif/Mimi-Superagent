"""Isolated real ProductRuntime and model tool loop, deterministic local provider."""
import json, os, pathlib, threading, urllib.request
from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
from server.app import create_server
root=pathlib.Path(os.environ['MIMI_PROBE_ROOT'])
key=root/'provider-key';key.write_text('fixture-key');key.chmod(0o600)
real = os.environ.get('MIMI_REAL_BROWSER_PROVIDER') == '1'
provider_config=json.loads(pathlib.Path('/tmp/mimi-real-provider-20261105/config.json').read_text()) if real else dict(model='test-model',provider='openai',provider_key_file=str(key))
config=root/'config.json';config.write_text(json.dumps(dict(version=1,model=provider_config['model'],provider=provider_config['provider'],provider_key_file=provider_config['provider_key_file'],workspace=str(root),kernel_commit='c07501ec411b5364e5b12b7258c25a6a4c758545',ai_daily_feed='network')));config.chmod(0o600)
page=root/'synthetic.html';page.write_text('<h1>browser bridge fixture</h1>')
r=ProductRuntime(root,pathlib.Path(os.getcwd())/'frontend',config)
bridge=None
try:
    app=r.start()
    from deploy.mimi_cli.native_browser_bridge import mount
    bridge=mount(app,r.kernel)
    server=create_server(app,port=0); thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        url='http://127.0.0.1:'+str(server.server_port)
        password=(root/'authority/local-password').read_text().strip()
        req=urllib.request.Request(url+'/api/local-login',data=json.dumps({'password':password}).encode(),headers={'Content-Type':'application/json','Origin':url})
        with urllib.request.urlopen(req) as res: cookie=res.headers['Set-Cookie'].split(';')[0]
        headers={'Content-Type':'application/json','Cookie':cookie,'Origin':url}
        def post(path,data):
            req=urllib.request.Request(url+path,data=json.dumps(data).encode(),headers=headers)
            with urllib.request.urlopen(req,timeout=90) as res: return res.read()
        sid=json.loads(post('/api/features/mimi_profiles/mimi/sessions',{'request_key':'browser-fixture','title':'Fixture'}))['session']['id']
        from run_agent import AIAgent
        from gateway import run as native_run
        from openai.types.responses import Response
        from mimi_orchestration.gateway import _TURN
        import httpx
        if not real: native_run._resolve_runtime_agent_kwargs=lambda:dict(model='test-model',provider='openai-codex',api_mode='codex_responses',api_key='fixture',base_url='https://fixture.invalid')
        calls=[]
        def provider(agent,kwargs,**extra):
            assert _TURN.get() is not None
            names=[t.get('name') or t.get('function',{}).get('name') for t in kwargs.get('tools',[])]
            if len(calls)%2 == 0:
                name='mimi_browser_navigate';args={'url':page.as_uri()}
                if name not in names:
                    assert 'tool_call' in names, ('TOOL_NOT_EXPOSED',names)
                    name,args='tool_call',{'calls':[{'name':name,'arguments':args}]}
                out=[{'id':'fc','type':'function_call','call_id':'browser-call','name':name,'arguments':json.dumps(args),'status':'completed'}]
            else:
                content=json.dumps(kwargs.get('input',kwargs.get('messages')),default=str)
                calls.append(content)
                out=[{'id':'done','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':'done','annotations':[]}]}]
                return Response(id='fixture',created_at=1,model='test-model',object='response',output=out,status='completed',parallel_tool_calls=True,tool_choice='auto',tools=[])
            calls.append('requested')
            return Response(id='fixture',created_at=1,model='test-model',object='response',output=out,status='completed',parallel_tool_calls=True,tool_choice='auto',tools=[])
        if not real:
            AIAgent._interruptible_api_call=provider;AIAgent._interruptible_streaming_api_call=provider
            httpx.Client.send=lambda *a,**k:(_ for _ in ()).throw(AssertionError('external network forbidden'))
        else:
            from tools.registry import registry
            entry=registry.get_entry('mimi_browser_navigate'); actual_handler=entry.handler
            def record(args,**kwargs):
                result=actual_handler(args,**kwargs);calls.append(result);return result
            entry.handler=record
        def chat():
            response=post('/api/features/target_role/sessions/'+sid+'/chat/stream',{'message':'Use mimi_browser_navigate now to open this local synthetic page: '+page.as_uri()})
            assert b'run.completed' in response, response[-1000:]
        chat()
        assert (json.loads(calls[0])['status']=='ok' if real and calls else r'\"status\": \"ok\"' in calls[1]), 'model tool did not report success'
        browser=app.services['browser_runtime']
        async def read():
            return await browser.service._bindings[('owner','default',sid)]['bound'].engine._page.locator('h1').inner_text()
        assert browser._run(read()) == 'browser bridge fixture'
        if real:
            print('REAL_PROVIDER_GATEWAY_BROWSER_PASS',flush=True)
            raise SystemExit(0)
        state=json.loads(post('/api/features/browser_runtime/open',{'session_id':sid}))
        state=json.loads(post('/api/features/browser_runtime/takeover',{'handle':state['handle'],'generation':state['generation']}))
        assert state['control']=='self'
        chat()
        assert 'denied_or_unavailable' in calls[3], calls[3][-2000:]
        state=json.loads(post('/api/features/browser_runtime/release',{'handle':state['handle'],'generation':state['generation']}))
        assert state['control']=='agent'
        chat()
        assert r'\"status\": \"ok\"' in calls[5], calls[5][-2000:]
        print('PRODUCT_GATEWAY_MODEL_UI_TAKEOVER_PASS',flush=True)
    finally: server.shutdown();server.server_close();thread.join()
finally:
    if bridge:bridge.close()
    r.close()
