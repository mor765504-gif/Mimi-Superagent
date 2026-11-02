import os,json,urllib.request,urllib.error,urllib.parse
base=os.environ.get('OPENAI_BASE_URL','https://api.openai.com').rstrip('/')
print(json.dumps({'provider_host':urllib.parse.urlparse(base).hostname,'key_configured':bool(os.environ.get('OPENAI_API_KEY')),'primary':os.environ.get('OPENAI_MODEL')}))
req=urllib.request.Request(base+'/v1/responses',data=json.dumps({'model':'gpt-5.6-terra','store':False,'input':'Reply OK.'}).encode(),headers={'Authorization':'Bearer '+os.environ['OPENAI_API_KEY'],'Content-Type':'application/json'},method='POST')
try:
 with urllib.request.urlopen(req,timeout=30) as r: print(json.dumps({'http':r.status,'status':json.load(r).get('status')}))
except urllib.error.HTTPError as e:
 raw=e.read(3000).decode(errors='replace')
 try:
  data=json.loads(raw);err=data.get('error',{})
  print(json.dumps({'http':e.code,'error_type':err.get('type'),'error_code':err.get('code'),'message':err.get('message','')[:250]}))
 except Exception:
  print(json.dumps({'http':e.code,'content_type':e.headers.get('Content-Type'),'html':raw.startswith('<')}))
