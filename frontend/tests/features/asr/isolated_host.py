"""Actual I0 shell + U09 + U10 + native MM. AUTH/ASR/DRAFT FIXTURES, NOT LIVE.

C0: run only on U10 allocated loopback ports. All stores/static copies temporary.
Browser getUserMedia uses the real capture implementation (permission required).
"""
import argparse
from pathlib import Path
import shutil
import sys
from test_mount import MountTests,ROOT,I0,U09
from server.app import create_server

DRAFT_FIXTURE=r'''
// Test-only U01 port fixture. Never included in production feature output.
export default {id:'u10_draft_fixture',mount(ctx){
 const input=ctx.root.querySelector('#input');
 let draft=JSON.parse(sessionStorage.getItem('u10-draft')||'null')||{session_id:'s1',draft_id:crypto.randomUUID(),revision:0,text:'',inserted:[]};
 input.value=draft.text;
 const save=()=>sessionStorage.setItem('u10-draft',JSON.stringify(draft));
 input.addEventListener('input',()=>{draft.text=input.value;draft.revision++;save();});
 globalThis.u10FixtureDraft={capture:()=>({...draft}),insert(p){
  if(p.session_id!==draft.session_id||p.draft_id!==draft.draft_id||p.expected_revision!==draft.revision)return {inserted:false};
  if(!draft.inserted.includes(p.request_key)){draft.text+=(draft.text?'\n':'')+p.text;draft.revision++;draft.inserted.push(p.request_key);input.value=draft.text;save();ctx.prototype.call('grow');}
  return {inserted:true};}};
 ctx.emit('chat:session',{session_id:'s1'});
},actions:{'chat:draft-capture':()=>globalThis.u10FixtureDraft.capture(),'chat:draft-insert':p=>globalThis.u10FixtureDraft.insert(p)}};
'''

class IsolatedHost:
    def __init__(self,port):
        self.test=MountTests('test_mount_full_upload_prepare_submit_resume_and_boundaries');self.test.setUp()
        static=self.test.root/'static';static.mkdir()
        for relative in ['index.html','web/styles','web/shell','web/shared/ui','web/shared/http.js']:
            source=I0/relative;target=static/relative;target.parent.mkdir(parents=True,exist_ok=True)
            if source.is_dir():shutil.copytree(source,target)
            else:shutil.copy2(source,target)
        target=static/'web/features/asr';target.parent.mkdir(parents=True,exist_ok=True);shutil.copytree(ROOT/'web/features/asr',target)
        (target/'draft-fixture.js').write_text(DRAFT_FIXTURE)
        (static/'web/shell/feature-registry.generated.js').write_text(
          "export const featureEntries=[{id:'u10_draft_fixture',owner:'TEST',load:()=>import('../features/asr/draft-fixture.js')},"
          "{id:'asr',owner:'U10',load:()=>import('../features/asr/feature.js')}];\n")
        self.test.app.root=static;self.test.app.fixture=True;self.test.app.features=['asr','attachments']
        self.server=create_server(self.test.app,port)
    def close(self):self.server.server_close();self.test.doCleanups()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=18400);args=parser.parse_args()
    if args.port not in (18400,18409):parser.error('U10 ports only')
    host=IsolatedHost(args.port)
    print(f'FIXTURE auth/provider/draft; REAL isolated Core/U09/U10/native MM on http://127.0.0.1:{args.port}',flush=True)
    try:host.server.serve_forever()
    except KeyboardInterrupt:pass
    finally:host.close()
