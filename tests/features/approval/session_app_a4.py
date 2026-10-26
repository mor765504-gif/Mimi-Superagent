"""Loopback-only actual Session method source + real Core/U11 routes + native shell.
Uses the a3 explicit ancillary doubles and fake external model conversation.
"""
import asyncio,importlib.util,json,mimetypes,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];I0=ROOT.parent/'I0';U01=ROOT.parent/'U01';BACK=ROOT/'.local/backend'
sys.path[:0]=[str(BACK/'tests/ui26/approval'),str(I0)]
from test_native_session import SessionHarness, web
from server.app import App,Request
from server.shared.transport import ApiError

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

class BrowserHost(SessionHarness):
 async def configure_app(self,app):
  self.config['approvals']['timeout']=120
  self.identity['allowed_sessions'].append('other-session')
  self.phase='before';self.entered,self.release=self.hold_effect()
  self.native_tasks=[];self.decisions=[]
  lab=App(services={'approval':self.authority});lab.set_auth_provider(lambda request:self.identity)
  load('u11_host_routes_a4',ROOT/'server/features/approval/feature.py').register(lab)
  async def routes(request):
   try:
    body=await request.json() if request.method=='POST' else None
    if request.path=='/api/context':data={'auth':self.identity};status=200
    elif request.path=='/api/test/start':
     if not self.native_tasks:
      task=self.start();self.native_tasks.append(task)
      a,event=await self.pending();self.first_id=a['approval_id'];self.first_run=a['run_id']
     status,data=200,{'approval_id':self.first_id,'run_id':self.first_run}
    elif request.path=='/api/test/release':
     self.release.set();await self.native_tasks[0];self.phase='after'
     status,data=200,self.authority.read(self.first_id,self.identity)
    elif request.path=='/api/test/evidence':
     status,data=200,{'phase':self.phase,'effects':len(self.effects),'effect_readback':self.file.read_text(),'approvals':self.authority.list(self.identity,'native-session')['items'],'native_events':self.native_events,'decisions':self.decisions,'run_statuses':self.adapter._run_statuses}
    elif request.path=='/api/features/target_role/sessions':status,data=200,{'data':[{'id':'native-session'},{'id':'other-session'}]}
    elif request.path.endswith('/messages'):status,data=200,{'session_id':request.match_info.get('session_id','native-session'),'data':[]}
    elif request.path.endswith('/targets'):status,data=200,{'seats':[],'version':1}
    elif '/runs/' in request.path:status,data=200,self.adapter._run_statuses.get(request.match_info['run_id'],{})
    else:
     if request.method=='POST':self.decisions.append({'path':request.path,'body':body})
     status,data=await asyncio.to_thread(lab.handle,Request(request.method,request.path,{k:request.query.getall(k) for k in request.query},dict(request.headers),body))
    return web.json_response(data,status=status)
   except ApiError as e:return web.json_response(e.payload(),status=e.status)
  # Real U01 sends its existing stream through this alias to the original native handler.
  async def stream(request):
   self.call_id='after-projection-tool';self.release.set()
   return await self.api._handle_session_chat_stream(self.adapter,request)
  app.router.add_post('/api/features/target_role/sessions/{session_id}/chat/stream',stream)
  app.router.add_get('/api/features/target_role/sessions/{session_id}/messages',routes)
  app.router.add_get('/api/features/target_role/sessions/{session_id}/runs/{run_id}',routes)
  app.router.add_route('*','/api/{tail:.*}',routes)
  async def static(request):
   path=request.path
   if path=='/':
    html=(I0/'index.html').read_text().replace('/web/shell/main.js','/tests/features/approval/session_browser_a4.js')
    return web.Response(text=html,content_type='text/html')
   relative=path.lstrip('/')
   if relative.startswith(('web/features/approval/','tests/features/approval/')):target=ROOT/relative
   elif relative.startswith(('web/features/target_role/','web/shared/chat/')):target=U01/relative
   else:target=I0/relative
   allowed=any(target.resolve().is_relative_to(base.resolve()) for base in (ROOT/'web/features/approval',ROOT/'tests/features/approval',U01/'web/features/target_role',U01/'web/shared/chat',I0/'web'))
   if not allowed or not target.is_file():raise web.HTTPNotFound()
   return web.Response(body=target.read_bytes(),content_type=mimetypes.guess_type(target)[0] or 'application/octet-stream')
  app.router.add_get('/{tail:.*}',static)

async def main():
 h=BrowserHost();await h.asyncSetUp()
 print(json.dumps({'url':h.url,'evidence_level':'native Session method source + Core + actual U01 normal shell, ancillary harness leaves explicit doubles'}),flush=True)
 try:await asyncio.Event().wait()
 finally:await h.asyncTearDown()
if __name__=='__main__':asyncio.run(main())
