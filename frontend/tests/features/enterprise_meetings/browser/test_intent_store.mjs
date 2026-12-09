import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createMeetingIntentStore} from '../../../../web/features/enterprise_meetings/intent_store.js';

// A deliberately small transaction fake for failure and interface tests; it is
// not evidence of browser transaction isolation.
function fakeIDB({abortWrites = false} = {}) {
  const values = new Map(); let tail = Promise.resolve();
  const db = {objectStoreNames:{contains:()=>true}, close(){}, transaction(_name, mode) {
    const tx={error:null};
    let begin; const previous=tail; tail=new Promise(resolve=>begin=resolve);
    let operation;
    tx.objectStore=()=>({get(key) { const req={}; operation=()=>{req.result=values.get(key); req.onsuccess();}; return req; },
      put(value,key) { if (!abortWrites) values.set(key,value); }, delete(key) { if (!abortWrites) values.delete(key); }});
    tx.abort=()=>{};
    previous.then(()=>setImmediate(()=>{
      operation();
      if (abortWrites && mode==='readwrite') { tx.error=Error('aborted'); tx.onabort(); } else tx.oncomplete();
      begin();
    }));
    return tx;
  }};
  return {open(){const request={result:db}; queueMicrotask(()=>request.onsuccess()); return request;}};
}

test('transaction store uses exact CAS and persists across factory instances', async () => {
 const idb=fakeIDB(), a=createMeetingIntentStore({indexedDB:idb}), b=createMeetingIntentStore({indexedDB:idb});
 assert.equal(await a.getItem('k'),null);
 assert.deepEqual((await Promise.all([a.compareAndSet('k',null,'one'),b.compareAndSet('k',null,'two')])).sort(),[false,true]);
 assert.equal(await b.getItem('k'),'one'); assert.equal(await b.compareAndSet('k','wrong',null),false);
 assert.equal(await b.compareAndSet('k','one',null),true); assert.equal(await a.getItem('k'),null);
});

test('aborted write is rejected rather than reported committed', async () => {
 const journal=createMeetingIntentStore({indexedDB:fakeIDB({abortWrites:true})});
 await assert.rejects(journal.compareAndSet('k',null,'value'),/aborted/); assert.equal(await journal.getItem('k'),null);
});

test('unavailable and failing database are surfaced', async () => {
 assert.throws(()=>createMeetingIntentStore({indexedDB:null}),/IndexedDB required/);
 const journal=createMeetingIntentStore({indexedDB:{open(){throw Error('unavailable')}}});
 await assert.rejects(journal.getItem('k'),/unavailable/); await assert.rejects(journal.getItem('k'),/unavailable/);
});

test('isolated Chrome: same-origin tabs serialize CAS and retain data after reload', {skip: !process.env.MEETING_TEST_CHROME, timeout:30000}, async () => {
 const {spawn}=await import('node:child_process');
 const {mkdtemp,rm}=await import('node:fs/promises');
 const {tmpdir}=await import('node:os'); const {join}=await import('node:path'); const {pathToFileURL}=await import('node:url');
 const profile=await mkdtemp(join(tmpdir(),'meeting-idb-test-'));
 const chrome=spawn(process.env.MEETING_TEST_CHROME,['--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-sync','--allow-file-access-from-files',`--user-data-dir=${profile}`,'--remote-debugging-pipe','about:blank'],{stdio:['ignore','ignore','ignore','pipe','pipe']});
 let seq=0, buffer=''; const pending=new Map(), listeners=new Map();
 chrome.stdio[4].on('data',chunk=>{buffer+=chunk.toString(); let end; while((end=buffer.indexOf('\0'))!==-1) {const message=JSON.parse(buffer.slice(0,end)); buffer=buffer.slice(end+1); if(message.method) {const key=message.sessionId+':'+message.method; const handler=listeners.get(key); if(handler) {listeners.delete(key); handler();}} const waiter=pending.get(message.id); if(waiter){pending.delete(message.id); message.error?waiter.reject(Error(message.error.message)):waiter.resolve(message.result);}}});
 chrome.on('exit',()=>{for(const waiter of pending.values()) waiter.reject(Error('Chrome exited')); pending.clear();});
 const send=(method,params={},sessionId)=>new Promise((resolve,reject)=>{const id=++seq; pending.set(id,{resolve,reject}); chrome.stdio[3].write(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})})+'\0');});
 const url=pathToFileURL(new URL('../../../../web/features/enterprise_meetings/intent_store.js',import.meta.url).pathname).href;
 const evaluate=async (sessionId,expression)=>{const result=await send('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true},sessionId); if(result.exceptionDetails) throw Error(result.exceptionDetails.text+': '+result.exceptionDetails.exception?.description); return result.result.value;};
 try {
   const sessions=[];
   for(let i=0;i<2;i++) {const target=await send('Target.createTarget',{url}); const attached=await send('Target.attachToTarget',{targetId:target.targetId,flatten:true}); sessions.push({session:attached.sessionId,target:target.targetId});}
   for(const {session} of sessions) await evaluate(session,`(async()=>{while(document.readyState !== 'complete') await new Promise(r=>setTimeout(r,10)); globalThis.intent = (await import(${JSON.stringify(url)})).createMeetingIntentStore(); return true})()`);
   const results=await Promise.all(sessions.map(({session},i)=>evaluate(session,`intent.compareAndSet('real-test',null,${JSON.stringify('value-'+i)})`)));
   assert.deepEqual(results.slice().sort(),[false,true]); const winner='value-'+results.indexOf(true);
   assert.equal(await evaluate(sessions[1].session,"intent.getItem('real-test')"),winner);
   const actionsUrl=pathToFileURL(new URL('../../../../web/features/enterprise_meetings/actions.js',import.meta.url).pathname).href;
   const setup = `(async()=>{const {createMeetingActions}=await import(${JSON.stringify(actionsUrl)}); globalThis.created=0; globalThis.seen=[]; globalThis.actions=createMeetingActions({transcript:{transcript_id:'t',revision:1,segments:[{text:'source',start_ms:0,end_ms:1}]},minutes:[{text:'task',segmentIndexes:[0]}],scope:{session:'s',domain:'d',proposal:'p'},recoveryStore:intent,newId:()=>${JSON.stringify('key-')}+${'INDEX'},port:{createTask:async()=>{created++;throw Error('lost')},findReceiptByKey:async key=>{seen.push(key);return {receipt_id:'r'}},readReceipt:async()=>({receipt_id:'r',idempotency_key:'key-0',status:'created'})}}); await actions.prepare({minuteIndex:0,assignee:'A',deadline:'2026-11-30'});return created})()`;
   for(let i=0;i<2;i++) assert.equal(await evaluate(sessions[i].session,setup.replace('INDEX',String(i))),0);
   const attempts=await Promise.all(sessions.map(({session})=>evaluate(session,"actions.confirm().then(()=> 'ok', e => e.message)")));
   assert.equal(attempts.length,2); assert.equal((await Promise.all(sessions.map(({session})=>evaluate(session,'created')))).reduce((a,b)=>a+b,0),1);
   const winnerKey=await evaluate(sessions[0].session,"intent.getItem('meeting-action:v2:[\"s\",\"d\",\"p\"]')").then(raw=>JSON.parse(raw).draft.idempotency_key);
   await send('Page.enable',{},sessions[0].session);
   const loaded=new Promise(resolve=>listeners.set(sessions[0].session+':Page.loadEventFired',resolve));
   await send('Page.reload',{},sessions[0].session); await loaded;
   const recovered=await evaluate(sessions[0].session,`(async()=>{const {createMeetingActions}=await import(${JSON.stringify(actionsUrl)}); const {createMeetingIntentStore}=await import(${JSON.stringify(url)}); let lookup; const a=createMeetingActions({transcript:{transcript_id:'t',revision:2,segments:[{text:'source',start_ms:0,end_ms:1}]},minutes:[{text:'task',segmentIndexes:[0]}],scope:{session:'s',domain:'d',proposal:'p'},recoveryStore:createMeetingIntentStore(),port:{createTask:async()=>{throw Error('unexpected create')},findReceiptByKey:async k=>{lookup=k;return {receipt_id:'r'}},readReceipt:async()=>({receipt_id:'r',idempotency_key:lookup,status:'created'})}}); const before=await a.recovery(); const receipt=await a.confirm(); return {key:before.draft.idempotency_key,lookup,receipt:receipt.receipt_id}})()`);
   assert.deepEqual(recovered,{key:winnerKey,lookup:winnerKey,receipt:'r'});
   assert.equal(await evaluate(sessions[0].session,`(async()=>{const m=await import(${JSON.stringify(url)}); return m.createMeetingIntentStore().getItem('real-test')})()`),winner);
 } finally { chrome.kill('SIGTERM'); await new Promise(resolve=>chrome.exitCode!==null?resolve():chrome.once('exit',resolve)); await rm(profile,{recursive:true,force:true}); }
});
