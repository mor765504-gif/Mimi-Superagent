import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createTranscriptController} from '../../../../web/features/enterprise_meetings/transcripts.js';
const version='c-m/test';
const data={transcript_id:'t',revision:1,segments:[{text:'one',start_ms:12345,end_ms:15000}]};
const ok=payload=>({version,outcome:'success',payload,reason:null});
test('fixture seek, edit, revision conflict and explicit reload',async()=>{
  const audio={currentTime:0}; let request;
  const port={load:async()=>ok(data),save:async r=>{request=r;return {version,outcome:'conflict',payload:null,reason:'changed'};}};
  const c=createTranscriptController({port,audio,version,mode:'fixture'});
  await c.load('t'); c.seek(0); assert.equal(audio.currentTime,12.345); c.edit(0,'changed'); await c.save();
  assert.equal(c.state().status,'conflict'); assert.equal(c.state().draft[0].text,'changed');
  assert.deepEqual(request,{transcript_id:'t',expected_revision:1,segments:[{...data.segments[0],text:'changed'}]});
  await c.load('t'); assert.equal(c.state().draft[0].text,'one');
});
test('waiting, failure and disposal suppress late results',async()=>{
  let resolve; const seen=[]; const port={load:()=>new Promise(r=>resolve=r),save:async()=>{throw Error('offline');}};
  const c=createTranscriptController({port,audio:{currentTime:0},version,mode:'fixture',onChange:s=>seen.push(s.status)});
  const pending=c.load('t'); assert.equal(c.state().status,'waiting'); resolve(ok(data)); await pending;
  await c.save(); assert.equal(c.state().status,'failure'); assert.equal(c.state().error,'offline');
  const late=c.load('t'); c.dispose(); resolve(ok(data)); await late; assert.deepEqual(seen,['waiting','ready','waiting','failure','waiting']);
});
test('disposed controller and retained methods have no effects, including pending results',async()=>{
  const calls=[], changes=[], audio={currentTime:7}; let resolveSave;
  const port={load:async r=>{calls.push(['load',r]);return ok(data);},save:r=>{calls.push(['save',r]);return new Promise(resolve=>resolveSave=resolve);}};
  const c=createTranscriptController({port,audio,version,mode:'fixture',onChange:s=>changes.push(s)});
  await c.load('t'); c.edit(0,'draft');
  const {load,save,seek,edit}=c; const pending=save();
  c.dispose(); const snapshot=c.state(), changesAtDispose=changes.length, callsAtDispose=calls.length;
  await load('other'); await save(); seek(0); edit(0,'after disposal');
  resolveSave(ok({...data,revision:2})); await pending;
  assert.equal(calls.length,callsAtDispose); assert.equal(audio.currentTime,7);
  assert.deepEqual(c.state(),snapshot); assert.equal(changes.length,changesAtDispose);
});
test('retained methods cannot change a ready controller after disposal',async()=>{
  const calls=[], changes=[], audio={currentTime:9};
  const port={load:async r=>{calls.push(['load',r]);return ok(data);},save:async r=>{calls.push(['save',r]);return ok({...data,revision:2});}};
  const c=createTranscriptController({port,audio,version,mode:'fixture',onChange:s=>changes.push(s)});
  await c.load('t'); c.edit(0,'draft'); const {load,save,seek,edit}=c;
  c.dispose(); const snapshot=c.state(), changesAtDispose=changes.length;
  await save(); await load('other'); seek(0); edit(0,'after disposal');
  assert.equal(calls.length,1); assert.equal(audio.currentTime,9);
  assert.deepEqual(c.state(),snapshot); assert.equal(changes.length,changesAtDispose);
});
test('disposal from waiting notification prevents the upcoming port effect',async()=>{
  for(const operation of ['load','save']) {
    let c, calls=0, armed=false;
    const port={load:async()=>{calls++;return ok(data);},save:async()=>{calls++;return ok({...data,revision:2});}};
    c=createTranscriptController({port,audio:{currentTime:0},version,mode:'fixture',onChange:s=>{if(armed && s.status==='waiting') c.dispose();}});
    if(operation==='save') await c.load('t');
    const before=calls; armed=true; await c[operation]('t');
    assert.equal(calls,before,operation);
  }
});
test('requires explicit mode and rejects malformed results',async()=>{
  const port={load:async()=>ok({...data,segments:[{text:'x',start_ms:-1,end_ms:0}]}),save:async()=>{}};
  assert.throws(()=>createTranscriptController({port,audio:{currentTime:0},version}));
  const c=createTranscriptController({port,audio:{currentTime:0},version,mode:'fixture'}); await c.load('t'); assert.equal(c.state().status,'failure');
});
test('identity switch clears old data immediately and failed or stale loads cannot restore it',async()=>{
  let resolveB, resolveC; const saves=[];
  const port={load:({transcript_id:id})=>id==='t'?Promise.resolve(ok(data)):new Promise(r=>{if(id==='b') resolveB=r; else resolveC=r;}),save:async r=>{saves.push(r); return ok(data);}};
  const c=createTranscriptController({port,audio:{currentTime:0},version,mode:'fixture'});
  await c.load('t'); c.edit(0,'private draft'); const b=c.load('b');
  assert.equal(c.state().transcriptId,'b'); assert.equal(c.state().draft,null); assert.equal(c.state().transcript,null);
  assert.throws(()=>c.edit(0,'wrong')); await assert.rejects(c.save(),/not_editable/);
  const next=c.load('c'); resolveB(ok({...data,transcript_id:'b'})); await b;
  resolveC({version,outcome:'denial',payload:null,reason:'forbidden'}); await next;
  assert.equal(c.state().status,'denial'); assert.equal(c.state().transcriptId,'c'); assert.equal(c.state().draft,null);
  await assert.rejects(c.save(),/not_editable/); assert.deepEqual(saves,[]);
  await c.load('t'); const failed=c.load('b'); resolveB({version,outcome:'failure',payload:null,reason:'offline'}); await failed;
  assert.equal(c.state().status,'failure'); assert.equal(c.state().transcript,null); assert.equal(c.state().draft,null);
  await assert.rejects(c.save(),/not_editable/); assert.deepEqual(saves,[]);
});
test('save unknown and denial preserve draft and prohibit blind retry until reload',async()=>{
  for(const outcome of ['unknown','denial']) {
    let saves=0; const port={load:async()=>ok(data),save:async()=>{saves++;return {version,outcome,payload:null,reason:'cannot confirm'};}};
    const c=createTranscriptController({port,audio:{currentTime:0},version,mode:'fixture'});
    await c.load('t'); c.edit(0,'unsaved'); await c.save();
    assert.equal(c.state().draft[0].text,'unsaved'); assert.equal(c.state().status,outcome);
    await assert.rejects(c.save(),/not_editable/); assert.equal(saves,1);
    await c.load('t'); assert.equal(c.state().status,'ready'); assert.equal(c.state().draft[0].text,'one');
  }
});

import {spawn} from 'node:child_process';
import {mkdtemp, writeFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

// Runs Chrome over its local pipe, with a file fixture and no service/network calls.
test('mounted UI supports real input, click, recovery and identity failure', {timeout:30000}, async()=>{
  const dir=await mkdtemp(join(tmpdir(),'transcript-ui-'));
  const chrome=process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
  const moduleUrl=pathToFileURL(resolve('web/features/enterprise_meetings/transcripts.js')).href;
  await writeFile(join(dir,'fixture.html'),`<!doctype html><html lang="en"><div id="root"></div><script type="module">
    import {mountTranscripts} from ${JSON.stringify(moduleUrl)};
    const version='v'; const data={transcript_id:'a',revision:1,segments:[{text:'one',start_ms:1000,end_ms:2000}]};
    window.calls=[]; window.loadCount=0; window.saveOutcome='unknown';
    const envelope=(outcome,payload=null)=>({version,outcome,payload,reason:outcome==='success'?null:'test failure'});
    const port={load:async r=>{calls.push(['load',r]); if(r.transcript_id==='b') return envelope('denial'); if(++loadCount===1) return envelope('failure'); return envelope('success',data);},save:async r=>{calls.push(['save',r]); return envelope(saveOutcome);}};
    window.mount=mountTranscripts({root:document.querySelector('#root'),audio:{currentTime:0},port,version,mode:'fixture',transcriptId:'a',permissions:{load_transcript:true,save_transcript:true}});
  </script>`);
  const child=spawn(chrome,['--headless=new','--no-first-run','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--host-resolver-rules=MAP * ~NOTFOUND','--allow-file-access-from-files',`--user-data-dir=${join(dir,'profile')}`,'--remote-debugging-pipe','about:blank'],{stdio:['ignore','ignore','pipe','pipe','pipe']});
  let buffer='', seq=0; const pending=new Map(); let stderr=''; child.stderr.on('data',x=>stderr+=x);
  const failAll=e=>{for(const p of pending.values()) p.reject(e);pending.clear();};
  child.on('error',failAll); child.on('exit',()=>failAll(Error('Chrome exited: '+stderr)));
  child.stdio[4].on('data',chunk=>{buffer+=chunk.toString(); let end; while((end=buffer.indexOf('\0'))>=0){const msg=JSON.parse(buffer.slice(0,end));buffer=buffer.slice(end+1);if(msg.id && pending.has(msg.id)){const p=pending.get(msg.id);pending.delete(msg.id);msg.error?p.reject(Error(JSON.stringify(msg.error))):p.resolve(msg.result);}}});
  const send=(method,params={},sessionId)=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject}); child.stdio[3].write(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})})+'\0');});
  try {
    const {targetId}=await send('Target.createTarget',{url:'about:blank'});
    const {sessionId}=await send('Target.attachToTarget',{targetId,flatten:true});
    const cmd=(method,params={})=>send(method,params,sessionId);
    const evalJS=async expression=>{const r=await cmd('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
    await cmd('Page.navigate',{url:pathToFileURL(join(dir,'fixture.html')).href});
    const wait=async expression=>{for(let i=0;i<100;i++){if(await evalJS(expression))return;await new Promise(r=>setTimeout(r,30));}throw Error('Timed out: '+expression);};
    const click=async selector=>{const rect=await evalJS(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e)return null;const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);assert.ok(rect,selector);await cmd('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...rect});await cmd('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...rect});};
    await wait("window.mount && document.querySelector('[role=status]')?.textContent.startsWith('Failed')");
    assert.equal(await evalJS("document.querySelector('.meeting-transcripts').textContent.includes('fixture')"),true);
    await click('button'); await wait("document.querySelector('textarea')?.value==='one'");
    await click('textarea'); await cmd('Input.insertText',{text:' edited'});
    assert.equal(await evalJS(`(()=>{const input=document.querySelector('textarea');window.beforeInput=input;window.beforeValue=input.value;window.beforeCount=calls.length;document.documentElement.lang='zh';document.dispatchEvent(new Event('mimi:language'));return document.querySelector('textarea')===input && input.value===window.beforeValue && document.activeElement===input && calls.length===window.beforeCount && input.getAttribute('aria-label')==='片段 1'})()`),true);
    assert.equal(await evalJS(`(()=>{document.documentElement.lang='en';document.dispatchEvent(new Event('mimi:language'));return document.querySelector('textarea')===window.beforeInput && document.querySelector('textarea').value===window.beforeValue && calls.length===window.beforeCount && document.querySelector('textarea').getAttribute('aria-label')==='Segment 1'})()`),true);
    await click('button:last-child'); await wait("document.querySelector('[role=status]')?.textContent.startsWith('Status unknown')");
    assert.equal(await evalJS("calls.filter(x=>x[0]==='save').length"),1);
    assert.match(await evalJS("calls.find(x=>x[0]==='save')[1].segments[0].text"),/ edited/);
    assert.equal(await evalJS("document.querySelector('textarea').readOnly && document.querySelector('button:last-child').disabled"),true);
    assert.match(await evalJS("document.querySelector('textarea').value"),/ edited/);
    await click('.meeting-transcripts > button:nth-last-child(2)'); await wait("document.querySelector('textarea')?.value==='one'");
    await evalJS("window.saveOutcome='denial'"); await click('.meeting-transcripts > button:last-child');
    await wait("document.querySelector('[role=status]')?.textContent.startsWith('Denied')");
    assert.equal(await evalJS("document.querySelector('textarea').readOnly && document.querySelector('.meeting-transcripts > button:last-child').disabled"),true);
    await click('.meeting-transcripts > button:nth-last-child(2)'); await wait("document.querySelector('textarea')?.value==='one'");
    await evalJS("mount.api.load('b')");
    assert.equal(await evalJS("document.querySelector('[role=status]').textContent.startsWith('Denied') && !document.querySelector('textarea')"),true);
    await click('button'); await wait("calls.filter(x=>x[0]==='load' && x[1].transcript_id==='b').length===2");
    assert.equal(await evalJS("calls.filter(x=>x[0]==='save').length"),2);
  } finally { if (child.exitCode === null && child.signalCode === null) { child.kill('SIGTERM'); await new Promise(r=>child.once('exit',r)); } await rm(dir,{recursive:true,force:true}); }
});
