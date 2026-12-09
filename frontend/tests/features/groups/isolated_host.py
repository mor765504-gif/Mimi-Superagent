"""Disposable actual I0 host + actual U02/Core + U15 parser.
Hermes endpoints, seat records, identity and dispatch admission are explicit
fixtures. This is NOT real Hermes/seat dispatch or independent acceptance.
"""
import argparse
import importlib.util
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(Path(__file__).parent))
from test_adapter import App, ApiError, Store, GroupsService, HermesFixture, AUTH, I0, register, dispatch_group
from server.app import create_server
from server.shared.transport import Transport
import server.features
seat_root = Path(os.environ.get('UI26_U15_ROOT', str(ROOT if (ROOT / 'server/features/org_formal/feature.py').is_file() else ROOT.parent / 'U15'))).expanduser().resolve()
server.features.__path__.append(str(seat_root / 'server/features'))
from server.features.org_formal.feature import register as register_seats


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--apply-i0-bot-patch',action='store_true');args=parser.parse_args()
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
    with tempfile.TemporaryDirectory(prefix='u02-isolated-') as directory:
        work=Path(directory)
        shutil.copy(I0/'index.html',work/'index.html')
        for source in ('web/shell','web/shared','web/styles','web/assets'):
            shutil.copytree(I0/source,work/source)
        shutil.copytree(ROOT/'web/features/groups',work/'web/features/groups')
        shutil.copytree(ROOT/'web/shared/chat',work/'web/shared/chat',dirs_exist_ok=True)
        (work/'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'groups',owner:'U02',load:()=>import('../features/groups/feature.js')}];\n")
        if args.apply_i0_bot_patch:
            proto=work/'web/shell/prototype.js'
            text=proto.read_text()
            before="const bot=id=>BOTS.find(b=>b.id===id), grp=id=>GROUPS.find(g=>g.id===id);"
            after="const bot=id=>BOTS.find(b=>b.id===id)||(()=>{const s=SEATS.find(x=>x.seat_id===id||x.id===id);return {...(s||{}),id,seat_id:id,kind:'seat',name:s?.name||id,face:'idle',st:s?.status==='active'?'ok':'rest',act:s?.purpose||'',t:''}})(), grp=id=>GROUPS.find(g=>g.id===id);"
            if before not in text: raise RuntimeError('I0 source changed; review patch request')
            proto.write_text(text.replace(before,after,1))
        registry=work/'registry.json'
        registry.write_text(json.dumps({'seats':[{'id':sid,'name':name,'layer':'core','status':'active','parent':None} for sid,name in [('seat.a','Research A'),('seat.b','Research B')]]}))
        store=Store(work/'core.db',work/'blobs')
        store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_groups.sql').read_text())
        native=HermesFixture()
        class NativeHandler(BaseHTTPRequestHandler):
            def serve(self):
                try:
                    size=int(self.headers.get('Content-Length',0));body=json.loads(self.rfile.read(size)) if size else None
                    result=native.request('hermes',self.path,self.command,body)
                    status=200
                except ApiError as error: status,result=error.status,error.payload()
                raw=json.dumps(result).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            do_GET=do_POST=do_PATCH=do_DELETE=serve
        upstream=ThreadingHTTPServer(('127.0.0.1',18329),NativeHandler)
        threading.Thread(target=upstream.serve_forever,daemon=True).start()
        app=App(root=work,services={'groups':{'core':GroupsService(store)},'org_formal':{'registry_path':str(registry),'source_kind':'registry','source_id':'u02-isolated-seat-fixture'}},transport=Transport({'hermes':'http://127.0.0.1:18329'}))
        app.set_auth_provider(lambda request:AUTH)
        register(app);register_seats(app);app.features=['groups','org_formal']
        @app.route('POST','/api/features/groups-test/seed-history')
        def seed(request):
            sid=request.json['session_id']
            if sid not in native.sessions: raise ApiError(404,'NO_FIXTURE_SESSION','not found')
            native.history[sid]=request.json['messages']
            return {'fixture':True,'session_id':sid}
        @app.route('POST','/api/features/groups-test/dispatch')
        def gate(request):
            return dispatch_group(app,request.json,request.auth,lambda route:{'fixture_admission':True,**route})
        server=create_server(app,18320)
        print(json.dumps({'ready':True,'port':18320,'hermes_fixture':18329,'bot_patch_in_test_overlay':args.apply_i0_bot_patch,'work':str(work)}),flush=True)
        try: server.serve_forever()
        finally:
            server.server_close();upstream.shutdown();upstream.server_close();store.close()

if __name__=='__main__':main()
