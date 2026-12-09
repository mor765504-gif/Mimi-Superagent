// Actual I0/U10 UI, U09/Core on loopback. Fake microphone/provider/auth/draft.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:net';
import {mkdtemp,writeFile,open} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';

const output=new URL('./evidence/attempt2/',import.meta.url),base='http://127.0.0.1:18400';
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),checks=[],errors=[],pending=new Map();
let chrome,host,ws,id=0,profile;
async function until(fn,label,timeout=12000) {
  const end=Date.now()+timeout;let last;
  while(Date.now()<end){try{last=await fn();if(last)return last;}catch(error){last=error.message;}await sleep(100);}
  throw Error(label+' timed out: '+JSON.stringify(last));
}
async function free(port){await new Promise((resolve,reject)=>{const s=createServer();s.once('error',reject);s.listen(port,'127.0.0.1',()=>s.close(resolve));});}
async function api(path,body){const response=await fetch(base+path,{method:body?'POST':'GET',headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});const data=await response.json();assert.ok(response.ok,JSON.stringify(data));return data;}
async function cdp(method,params={}){return new Promise((resolve,reject)=>{
  const call=++id,timer=setTimeout(()=>{pending.delete(call);reject(Error('CDP timeout '+method));},15000);
  pending.set(call,{resolve:value=>{clearTimeout(timer);resolve(value);},reject:error=>{clearTimeout(timer);reject(error);}});
  ws.send(JSON.stringify({id:call,method,params}));
});}
async function evaluate(expression){const r=await cdp('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;}
const selector=(key,act)=>'#asr-status [data-key='+JSON.stringify(key)+'][data-act='+JSON.stringify(act)+']';
async function click(key,act){await evaluate('(()=>{const el=document.querySelector('+JSON.stringify(selector(key,act))+');if(!el||!el.getClientRects().length)throw Error("control not visible");const css=getComputedStyle(el);if(css.whiteSpace!=="nowrap"||el.scrollWidth>el.clientWidth||el.scrollHeight>el.clientHeight)throw Error("control label clipped");el.click();return true;})()');}
async function state(key,s){const sel='#asr-status [data-asr-state="'+s+'"] [data-key="'+key+'"]';return until(()=>evaluate('!!document.querySelector('+JSON.stringify(sel)+')'),key+' '+s);}
async function reload(){await cdp('Page.reload',{ignoreCache:true});await until(()=>evaluate('window.ui26?.ready===true'),'shell ready');assert.deepEqual(await evaluate('window.ui26.failed'),[]);}
async function record(mode){
  await api('/api/test/u10/fault',{mode});await evaluate("window.ui26.ctx.dispatch('mic',{})");await sleep(550);
  await evaluate("document.querySelector('[data-act=\"stop-rec\"]').click()");
  const key=await until(()=>evaluate("document.querySelector('#asr-status [data-asr-state=unknown] [data-act=\"asr:recover\"]')?.dataset.key"),'unknown recovery control');
  assert.ok((await evaluate('window.u10Tracks.map(t=>t.readyState)')).every(s=>s==='ended'));return key;
}
async function screenshot(name){const png=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(new URL(name,output),Buffer.from(png.data,'base64'));}
try {
  await free(18400);await free(18409);
  const hostLog=await open(new URL('browser-host.log',output),'w'),chromeLog=await open(new URL('browser-chrome.log',output),'w');
  host=spawn('/private/tmp/ui26-u09-runtime/bin/python',['tests/features/asr/recovery_host.py'],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:'.local/backend:.local/backend/core'},stdio:['ignore',hostLog.fd,hostLog.fd]});
  await until(()=>api('/api/context'),'isolated host');
  profile=await mkdtemp(join(tmpdir(),'ui26-u10-attempt2-chrome-'));
  chrome=spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
    '--headless=new','--remote-debugging-address=127.0.0.1','--remote-debugging-port=18409','--user-data-dir='+profile,
    '--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync',
    '--disable-extensions','--disable-default-apps','--disable-domain-reliability','--no-pings','--disable-client-side-phishing-detection',
    '--disable-features=OptimizationHints,MediaRouter,AutofillServerCommunication','--metrics-recording-only',
    '--password-store=basic','--use-mock-keychain','--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream',
    '--autoplay-policy=no-user-gesture-required','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
    '--no-proxy-server','about:blank'],{stdio:['ignore',chromeLog.fd,chromeLog.fd]});
  const target=await until(async()=>{const r=await fetch('http://127.0.0.1:18409/json/list');return (await r.json()).find(t=>t.type==='page');},'isolated CDP');
  ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
  ws.onmessage=event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(m.error)p?.reject(Error(JSON.stringify(m.error)));else p?.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails);};
  await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});
  ws.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.method==='Fetch.requestPaused'){
    const {requestId,request}=m.params,allow=request.url.startsWith(base+'/');
    void cdp(allow?'Fetch.continueRequest':'Fetch.failRequest',allow?{requestId}:{requestId,errorReason:'BlockedByClient'}).catch(e=>errors.push(e.message));
  }});
  await cdp('Page.addScriptToEvaluateOnNewDocument',{source:"window.u10Tracks=[];const original=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);navigator.mediaDevices.getUserMedia=async(...args)=>{const stream=await original(...args);window.u10Tracks.push(...stream.getTracks());return stream;};"});
  await cdp('Page.navigate',{url:base+'/'});await until(()=>evaluate('window.ui26?.ready===true'),'first shell ready');
  assert.deepEqual(await evaluate('window.ui26.failed'),[]);

  const key=await record('prepare-before');let server=await api('/api/test/u10/state');
  assert.equal(server.jobs.some(j=>j.request_key===key),false);assert.equal(server.provider_calls,0);
  const saved=await evaluate('Object.fromEntries(Object.entries(sessionStorage))');
  const binding=JSON.parse(Object.values(saved).find(v=>v.includes(key)))[0];
  assert.equal(binding.draft_id,(await evaluate('window.u10FixtureDraft.capture()')).draft_id);assert.ok(binding.material_ref);
  assert.ok(!JSON.stringify(binding).includes('content_base64'));assert.ok(!JSON.stringify(binding).includes('blob:http'));
  const original=await api('/api/features/attachments/original?'+new URLSearchParams({session_id:'s1',request_key:key}));
  const bytes=Buffer.from(original.content_base64,'base64');assert.equal(bytes.toString('ascii',0,4),'RIFF');
  assert.equal(createHash('sha256').update(bytes).digest('hex'),binding.material_ref.sha256);
  await reload();await state(key,'unknown');await screenshot('browser-unknown.png');
  await click(key,'asr:recover');await state(key,'prepared');await screenshot('browser-prepared.png');
  server=await api('/api/test/u10/state');const first=server.jobs.find(j=>j.request_key===key);
  assert.equal(first.draft_id,binding.draft_id);assert.equal(first.draft_revision,binding.draft_revision);assert.deepEqual(first.material_ref,binding.material_ref);
  assert.equal(server.provider_calls,0);assert.equal(server.calls.filter(c=>c.path.endsWith('/asr/submit')).length,0);
  const prepares=server.calls.filter(c=>c.path.endsWith('/asr/prepare')&&c.body.request_key===key);
  assert.equal(prepares.length,2);assert.deepEqual(prepares[0].body,prepares[1].body);
  assert.equal((await evaluate('Object.keys(sessionStorage).filter(k=>k.startsWith("mimi:asr:pending:"))')).length,0);
  checks.push({case:'no-job-prepare-loss-reload-visible-recover',status:'PASS',key,attempt_id:first.attempt_id,provider_calls:0,source_sha256:binding.material_ref.sha256});
  await click(key,'asr:submit');await state(key,'completed');server=await api('/api/test/u10/state');assert.equal(server.provider_calls,1);
  await reload();await state(key,'completed');await click(key,'asr:resume');await sleep(200);
  server=await api('/api/test/u10/state');assert.equal(server.provider_calls,1);assert.equal(server.jobs.find(j=>j.request_key===key).attempt_id,first.attempt_id);
  checks.push({case:'explicit-submit-then-refresh-resume-no-duplicate-dispatch',status:'PASS',provider_calls:1,attempt_id:first.attempt_id});

  const persisted=await record('prepare-after');server=await api('/api/test/u10/state');
  const storedJob=server.jobs.find(j=>j.request_key===persisted);assert.ok(storedJob);
  await click(persisted,'asr:recover');await state(persisted,'prepared');server=await api('/api/test/u10/state');assert.equal(server.provider_calls,1);
  assert.equal(server.calls.filter(c=>c.path.endsWith('/asr/prepare')&&c.body.request_key===persisted).length,1);
  checks.push({case:'persisted-prepare-response-loss-visible-recover',status:'PASS',attempt_id:storedJob.attempt_id,provider_calls:1});

  const upload=await record('upload-after');await api('/api/test/u10/fault',{mode:'none'});
  await reload();await state(upload,'unknown');await click(upload,'asr:recover');await state(upload,'prepared');server=await api('/api/test/u10/state');
  assert.equal(server.provider_calls,1);assert.equal(server.calls.filter(c=>c.path.endsWith('/attachments/upload')&&c.body.request_key===upload).length,1);
  checks.push({case:'upload-response-loss-no-job-reload-visible-recover',status:'PASS',provider_calls:1});

  const absent=await record('upload-none');await api('/api/test/u10/fault',{mode:'none'});
  await reload();await state(absent,'unknown');await click(absent,'asr:recover');
  await until(()=>evaluate('document.querySelector("#asr-status").textContent.includes("audio_source_not_registered")'),'missing audio error');
  server=await api('/api/test/u10/state');assert.equal(server.jobs.some(j=>j.request_key===absent),false);assert.equal(server.provider_calls,1);
  assert.equal(server.calls.filter(c=>c.path.endsWith('/asr/prepare')&&c.body.request_key===absent).length,0);
  checks.push({case:'no-authoritative-bytes-after-reload-no-fabricated-registration',status:'PASS',provider_calls:1});
  assert.deepEqual(errors,[]);
  await writeFile(new URL('browser-result.json',output),JSON.stringify({status:'PASS',level:'isolated_chrome_fake_microphone_actual_UI_U09_Core_synthetic_provider_auth_draft',profile,ports:{http:18400,cdp:18409},checks,errors},null,2)+'\n');
  console.log(JSON.stringify({status:'PASS',checks,profile,external_provider_calls:0}));
} catch(error) {
  await writeFile(new URL('browser-result.json',output),JSON.stringify({status:'FAIL',error:error.stack,profile,checks,errors},null,2)+'\n');
  console.error(error);process.exitCode=1;
} finally {
  ws?.close();chrome?.kill('SIGTERM');host?.kill('SIGINT');
  for(const child of [chrome,host])if(child)await Promise.race([new Promise(r=>child.exitCode!==null?r():child.once('exit',r)),sleep(3000)]);
  for(const child of [chrome,host])if(child&&child.exitCode===null)child.kill('SIGKILL');
}
