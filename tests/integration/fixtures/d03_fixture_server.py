"""Synthetic identity and content for the D03 local Core/App browser test."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import threading

from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
from deploy.mimi_cli.enterprise_binding import HostBinding, TrustedProjection
from deploy.mimi_cli.enterprise_service import bind_enterprise
from server.app import App, create_server
from server.features.enterprise_finance.feature import HostFinance, register as finance_register
from server.features.enterprise_meetings.feature import register as meeting_register
from server.features.enterprise_access.feature import HostAccess, register as access_register

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 10, 28, tzinfo=timezone.utc)

# The test page mounts the actual registered feature and actual domain modules.
# The normal index and main.js boot; fixture code drives only visible UI controls.
PAGE = (ROOT / 'index.html').read_text().replace('</body>', r'''<p>FIXTURE · synthetic identity and data; actual Core access context</p><pre id="u21-result"></pre><script type="module">
const report=(status,error)=>document.querySelector('#u21-result').textContent=JSON.stringify({status,error,financeRevision:sessionStorage.getItem('d03-finance-revision'),scope:'normal main.js; local App HTTP and Core socket/SQLite; synthetic identity and data; actual Core HostAccess; customer NOT_RUN'});
const check=(x,m)=>{if(!x)throw Error(m)};
const wait=async(fn)=>{for(let i=0;i<600;i++){if(fn())return;await new Promise(r=>setTimeout(r,50))}throw Error('timeout: '+fn)};
try {
 await wait(()=>window.ui26?.ready && document.querySelector('[aria-label="转录 ID"]'));
 check(window.ui26.mounted.includes('enterprise_meetings'),'feature not registered');
 check(document.body.innerText.includes('会议任务确认未配置'),'missing action unconfigured');
 check(document.querySelector('#composer'),'chat shell unavailable');
 const producer=document.querySelector('[data-enterprise-producer]').innerText;
 check(producer.includes('问答 unconfigured') && producer.includes('导出 unconfigured') && producer.includes('任务确认 unconfigured'),'operation statuses not visible');
 await wait(()=>[...document.querySelectorAll('.finance-materials button')].some(b=>b.textContent.includes('Synthetic statement')));
 const expected=sessionStorage.getItem('d03-finance-revision') || 'r1';
 const item=[...document.querySelectorAll('.finance-materials button')].find(b=>b.textContent.includes('Synthetic statement'));
 check(item.textContent.includes(expected),'listing did not return Core current revision'); item.click();
 await wait(()=>document.querySelector('.finance-answers')?.textContent.includes('Current revision: '+expected));
 check(document.querySelector('.finance-materials').textContent.includes(expected==='r1'?'synthetic cell':'synthetic corrected'),'actual finance revision not displayed');
 document.querySelector('[aria-label="转录 ID"]').value='t';
 document.querySelector('[data-enterprise-producer] form').requestSubmit();
 await wait(()=>document.querySelector('.meeting-transcripts textarea'));
 const input=document.querySelector('.meeting-transcripts textarea');
 if(!sessionStorage.getItem('d03-reloaded')) {
  const question=document.querySelector('[data-finance-question]'); question.querySelector('[name=question]').value='synthetic question'; question.requestSubmit();
  await wait(()=>document.querySelector('.finance-answers [role=status]')?.textContent.includes('answer: unconfigured'));
  const fin=document.querySelector('[aria-label=修订内容]'); fin.value='synthetic corrected';
  [...document.querySelectorAll('.finance-materials button')].find(b=>b.textContent==='提交修订').click();
  await wait(()=>document.querySelector('[aria-label=修订状态]')?.textContent.includes('已提交修订'));
  const receipt=JSON.parse(sessionStorage.getItem('enterprise-finance:'+JSON.stringify(['synthetic-domain','synthetic-user','synthetic-session'])+':finance-materials-operation-v1')).receipt;
  check(receipt.applied && receipt.revision !== 'r1','new finance revision missing'); sessionStorage.setItem('d03-finance-revision',receipt.revision);
  check(input.value==='synthetic source','initial source'); input.value='synthetic edited'; input.dispatchEvent(new Event('input',{bubbles:true}));
  [...document.querySelectorAll('.meeting-transcripts button')].find(b=>b.textContent==='保存修订').click();
  await wait(()=>document.querySelector('.meeting-transcripts [role=status]')?.textContent==='ready' && document.querySelector('.meeting-transcripts textarea')?.value==='synthetic edited');
  const response=await fetch('/api/features/enterprise_meetings/load',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({transcript_id:'t'})}); const data=await response.json(); check(data.payload?.revision===2,'save revision');
  sessionStorage.setItem('d03-reloaded','1'); location.reload();
 } else { check(expected!=='r1' && input.value==='synthetic edited','reload content'); report('PASS'); }
} catch(e){report('FAIL',e.stack)}
</script></body>''')

class Fixture:
    def __init__(self, state):
        state = Path(state)
        self.core = CoreServer(state/'core.db', state/'blobs', state/'public.sock', host_socket_path=state/'host.sock')
        binding = HostBinding('synthetic-domain', 'synthetic-user', 'synthetic-session', 1)
        grants = tuple(Grant('synthetic-domain','synthetic-user','owner',kind,obj,a,NOW+timedelta(days=1),False) for kind,obj in [('transcript','t'),('financial_document','d'),('enterprise','context')] for a in ('read','write'))
        source = type('Source', (), {})()
        source.current = lambda: TrustedProjection(binding,'owner',AuthoritySnapshot('synthetic-user',True,grants))
        @contextmanager
        def context(selector):
            yield (source,binding) if selector == 'synthetic-selector' else None
        cell = dict(document_id='synthetic-domain:d',revision='r1',page=1,table=1,row=1,column=1,text='synthetic cell',verification_status='unverified')
        SQLiteRepository(self.core.store).create_revision('synthetic-domain:d',None,'r1',[cell])
        def list_materials(customer):
            with self.core.store._lock:
                row = self.core.store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?', (customer+':d',)).fetchone()
            return [dict(document_id='d', revision=row[0], title='Synthetic statement')] if row else []
        bind_enterprise(self.core.services, context, clock=lambda: NOW, material_listing=list_materials, finance_key=lambda customer, document: customer+':'+document)
        self.core.start()
        client = CoreClient(state/'host.sock')
        self.app = App(root=ROOT, services={'enterprise_access':HostAccess(client.call,lambda _: 'synthetic-selector'), 'enterprise_meetings':{'client':client,'selectors':{('synthetic-user','synthetic-profile'):'synthetic-selector'}},'enterprise_finance':HostFinance(client.call,lambda _: 'synthetic-selector')})
        self.app.set_auth_provider(lambda _: {'authenticated':True,'principal':'synthetic-user','profile':'synthetic-profile'})
        finance_register(self.app); meeting_register(self.app); access_register(self.app)
        self.http = create_server(self.app,0)
        base = self.http.RequestHandlerClass
        class Handler(base):
            def do_GET(self):
                if self.path == '/':
                    self.send_bytes(200, PAGE.encode(), 'text/html; charset=utf-8')
                else: super().do_GET()
        self.http.RequestHandlerClass = Handler
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True); self.thread.start()
    def close(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join(); self.core.stop()
