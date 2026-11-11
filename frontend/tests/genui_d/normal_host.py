"""Isolated actual ProductRuntime. Only model API response is a declared fixture."""
import argparse
import json
import os
from pathlib import Path
import sys
import threading

p=argparse.ArgumentParser()
p.add_argument('--root',type=Path,required=True)
p.add_argument('--state',type=Path,required=True)
p.add_argument('--port',type=int,required=True)
a=p.parse_args();root=a.root.resolve();state=a.state.resolve()
sys.path[:0]=[str(root),str(root/'core'),str(root/'frontend')]
from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
from server.app import create_server
r=ProductRuntime(state,root/'frontend',state/'config.json')
try:
    app=r.start()
    from run_agent import AIAgent
    from gateway import run as native_run
    from openai.types.responses import Response
    import httpx
    native_run._resolve_runtime_agent_kwargs=lambda:dict(model='test-model',provider='openai-codex',api_mode='codex_responses',api_key='test-only',base_url='https://fixture.invalid')
    content='before\n```mimi-ui\n<Card title="正常入口夹具"><Slider name="hours" label="时长" min="0" max="100" value="25"/><Choice name="mode" options="显示|隐藏" value="显示"/><If test={mode == "显示"}><App><button id="normal-app">App0</button><script>const nonce=crypto.randomUUID();let state=0;const report=()=>parent.postMessage({type:"d-normal-instance",nonce,state},"*");document.querySelector("button").onclick=()=>{state++;document.querySelector("button").textContent="App"+state;report()};addEventListener("message",e=>{if(e.source===parent&&e.data?.type==="d-ping")report()});report();</script></App></If></Card>\n```\nafter'
    def model_fixture(agent,kwargs,**extra):
        output=[dict(id='msg_fixture',type='message',role='assistant',status='completed',content=[dict(type='output_text',text=content,annotations=[])])]
        return Response(id='fixture-response',created_at=1,model='test-model',object='response',output=output,status='completed',parallel_tool_calls=True,tool_choice='auto',tools=[])
    AIAgent._interruptible_api_call=model_fixture
    AIAgent._interruptible_streaming_api_call=model_fixture
    original=httpx.Client.send
    def local_only(client,request,**kw):
        if request.url.host not in ('127.0.0.1','localhost'):raise AssertionError('external request forbidden in D fixture')
        return original(client,request,**kw)
    httpx.Client.send=local_only
    server=create_server(app,port=a.port)
    print(json.dumps({'status':'READY','port':server.server_port,'runtime_source':str(root/'deploy/mimi_cli/mimi_product_runtime.py'),'model':'fixture','provider_identity':'UNKNOWN'}),flush=True)
    server.serve_forever()
finally:
    r.close()
