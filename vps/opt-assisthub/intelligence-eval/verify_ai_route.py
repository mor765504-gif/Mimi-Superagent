import json,os,sys,urllib.request,urllib.error,time
sys.path.insert(0,'/opt/assisthub/app')
from ai_transport import open_model_request
for model in ('gpt-5.6-luna','gpt-6-astra'):
 body={'model':model,'store':False,'input':'Reply with exactly OK.','reasoning':{'effort':'low'},'max_output_tokens':256}
 req=urllib.request.Request('https://api.openai.com/v1/responses',data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+os.environ['OPENAI_API_KEY'],'Content-Type':'application/json'})
 start=time.monotonic()
 try:
  with open_model_request(req,timeout=60) as r:
   d=json.load(r)
   print(json.dumps({'requested_model':model,'http':r.status,'status':d.get('status'),'reported_model':d.get('model'),'usage':d.get('usage'),'duration_seconds':round(time.monotonic()-start,2)}),flush=True)
 except urllib.error.HTTPError as e:
  try:d=json.loads(e.read(4000));err=d.get('error',d);code=err.get('code')
  except Exception:code=None
  print(json.dumps({'requested_model':model,'http':e.code,'error_code':code}),flush=True)
# Actual service request. Only counts and model metadata are emitted.
req=urllib.request.Request('http://127.0.0.1:8787/v1/secretary/brief?limit=1&llm=true',headers={'Authorization':'Bearer '+os.environ['ASSISTHUB_QUERY_TOKEN']})
try:
 with urllib.request.urlopen(req,timeout=150) as r:
  d=json.load(r);assistant=d.get('assistant',{})
  print(json.dumps({'production_api_http':r.status,'model':assistant.get('model'),'summary_present':bool(assistant.get('summary')),'raw_brief_present':all(k in d for k in ['messages','assignments','tasks'])}),flush=True)
except urllib.error.HTTPError as e:print(json.dumps({'production_api_http':e.code}),flush=True)
with urllib.request.urlopen('http://127.0.0.1:8787/health',timeout=20) as r:print(json.dumps({'health':json.load(r)}),flush=True)
