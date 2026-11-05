import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createMeetingActions, mountMeetingActions} from '../../../../web/features/enterprise_meetings/actions.js';
const transcript = {transcript_id:'t', revision:1, segments:[{text:'Discuss plan',start_ms:0,end_ms:100}]};
const minutes = [{text:'Follow up',segmentIndexes:[0]}];
const input = {minuteIndex:0,assignee:'Alex',deadline:'2026-11-30'};
const store = () => { const values = new Map(); return {getItem:k=>values.get(k) ?? null, compareAndSet:(k,expected,next)=>{if ((values.get(k) ?? null) !== expected) return false; if (next === null) values.delete(k); else values.set(k,next); return true;}}; };
const options = (port, recoveryStore = store()) => ({transcript,minutes,port,recoveryStore,scope:{session:'session',domain:'meeting',proposal:'proposal'},newId:()=> 'key'});
const readback = () => ({receipt_id:'r',idempotency_key:'key',status:'created'});

test('source validation, immutable exposure and explicit confirmation', async () => {
 let calls=0;
 const port={createTask:async r=>{calls++; assert.deepEqual(r.minute.sources[0],{transcript_id:'t',revision:1,text:'Discuss plan',start_ms:0,end_ms:100}); return {receipt_id:'r'}},readReceipt:async()=>readback()};
 const a=createMeetingActions(options(port));
 a.minutes[0].sources[0].transcript_id='forged';
 assert.throws(()=>a.prepare({...input,deadline:'2026-02-30'}));
 await assert.rejects(a.confirm());
 const draft=a.prepare(input); draft.minute.sources[0].revision=99; assert.equal(calls,0);
 assert.equal((await a.confirm()).receipt_id,'r'); await a.confirm(); assert.equal(calls,1);
 assert.throws(()=>createMeetingActions({...options(port),minutes:[{text:'x',segmentIndexes:[3]}]}));
 for (const extra of [{transcript_id:'forged'},{revision:99},{unexpected:'x'}]) {
   assert.throws(()=>createMeetingActions({...options(port),transcript:{...transcript,segments:[{...transcript.segments[0],...extra}]}}),/Invalid segment/);
 }
 assert.throws(()=>createMeetingActions({...options(port),transcript:{...transcript,extra:true}}),/Invalid transcript/);
});

test('readback failure and mismatch survive controller replacement without another create', async () => {
 const journal=store(); let creates=0, reads=0;
 const port={createTask:async()=>{creates++; return {receipt_id:'r'}},readReceipt:async()=>{reads++; if(reads===1) throw Error('offline'); if(reads===2) return {...readback(),receipt_id:'other'}; return readback();}};
 let a=createMeetingActions(options(port,journal)); a.prepare(input);
 await assert.rejects(a.confirm(),/Result unknown/);
 assert.throws(()=>a.startAnother(),/Verify/);
 a=createMeetingActions({...options(port,journal),newId:()=> 'new-key'});
 assert.throws(()=>a.prepare(input),/Resolve/);
 await assert.rejects(a.confirm(),/Result unknown/);
 assert.equal((await a.confirm()).receipt_id,'r'); assert.equal(creates,1);
 const again=createMeetingActions(options(port,journal)); assert.equal((await again.confirm()).receipt_id,'r'); assert.equal(creates,1);
 again.startAnother(); assert.equal(again.recovery(),null); again.prepare(input);
});

test('lost create response is reconciled by original key, never blindly resent', async () => {
 const journal=store(); let creates=0, lookup=0;
 const port={createTask:async()=>{creates++; throw Error('response lost')},findReceiptByKey:async key=>{lookup++; assert.equal(key,'key'); return {receipt_id:'r'}},readReceipt:async()=>readback()};
 let a=createMeetingActions(options(port,journal)); a.prepare(input); await assert.rejects(a.confirm(),/Result unknown/);
 a=createMeetingActions(options(port,journal)); assert.equal((await a.confirm()).receipt_id,'r'); assert.equal(creates,1); assert.equal(lookup,1);
});

test('unavailable lookup, invalid recovery and storage failures cannot trigger create', async () => {
 const journal=store(); let calls=0;
 const port={createTask:async()=>{calls++; throw Error('lost')},readReceipt:async()=>readback()};
 const a=createMeetingActions(options(port,journal)); a.prepare(input); await assert.rejects(a.confirm(),/unknown/);
 await assert.rejects(createMeetingActions(options(port,journal)).confirm(),/unknown/); assert.equal(calls,1);
 const broken={getItem:()=>null,compareAndSet:()=>{throw Error('quota')}};
 const b=createMeetingActions(options(port,broken)); b.prepare(input); await assert.rejects(b.confirm(),/quota/); assert.equal(calls,1);
 const bad={getItem:()=>'{',compareAndSet:()=>false};
 assert.throws(()=>createMeetingActions(options(port,bad)).prepare(input),/Invalid recovery/); assert.equal(calls,1);
});

test('concurrent confirmation is rejected', async () => {
 let release; const gate=new Promise(r=>release=r); let calls=0;
 const port={createTask:async()=>{calls++; await gate; return {receipt_id:'r'}},readReceipt:async()=>readback()};
 const a=createMeetingActions(options(port)); a.prepare(input); const first=a.confirm(); await assert.rejects(a.confirm(),/progress/); release(); await first; assert.equal(calls,1);
});

test('a replacement controller cannot create while the first call is in flight', async () => {
 const journal=store(); let release, calls=0;
 const gate=new Promise(resolve=>release=resolve);
 const port={createTask:async()=>{calls++; await gate; return {receipt_id:'r'}},findReceiptByKey:async()=>null,readReceipt:async()=>readback()};
 const first=createMeetingActions(options(port,journal)); first.prepare(input); const pending=first.confirm();
 const replacement=createMeetingActions(options(port,journal));
 await assert.rejects(replacement.confirm(),/Result unknown/); assert.equal(calls,1);
 release(); await pending; assert.equal((await replacement.confirm()).receipt_id,'r'); assert.equal(calls,1);
});

test('lost journal update after creation recovers via the original key', async () => {
 const journal=store(); let writes=0, calls=0;
 const wrapped={...journal,compareAndSet:(key,expected,value)=>{ if (++writes===2) throw Error('quota'); return journal.compareAndSet(key,expected,value); }};
 const port={createTask:async()=>{calls++; return {receipt_id:'r'}},findReceiptByKey:async key=>{assert.equal(key,'key'); return {receipt_id:'r'}},readReceipt:async()=>readback()};
 const first=createMeetingActions(options(port,wrapped)); first.prepare(input); await assert.rejects(first.confirm(),/unknown/);
 assert.equal((await createMeetingActions(options(port,journal)).confirm()).receipt_id,'r'); assert.equal(calls,1);
});

class Element {
 constructor(tag, doc) { this.tag=tag; this.ownerDocument=doc; this.children=[]; this.listeners={}; this.value=''; this.disabled=false; this.textContent=''; }
 append(...nodes) { this.children.push(...nodes); }
 replaceChildren() { this.children=[]; }
 setAttribute() {}
 addEventListener(name,fn) { this.listeners[name]=fn; }
 async fire(name) { if (!this.disabled) await this.listeners[name]?.(); }
}
const root = () => { const doc={documentElement:{lang:'en'},listeners:{},addEventListener(k,f){this.listeners[k]=f},removeEventListener(k){delete this.listeners[k]},createElement:tag=>new Element(tag,doc)}; return new Element('root',doc); };
test('mounted UI reports unknown and remount offers receipt reconciliation', async () => {
 const journal=store(); let calls=0, reads=0;
 const port={createTask:async()=>{calls++; return {receipt_id:'r'}},readReceipt:async()=>{if(++reads===1) throw Error('offline'); return readback();}};
 let r=root(), mounted=mountMeetingActions(r,options(port,journal));
 const [select,assignee,deadline,prepare,confirm,another,status]=r.children.slice(-7);
 select.value='0'; assignee.value='Alex'; deadline.value='2026-11-30';
 await prepare.fire('click'); assert.match(status.textContent,/Review/); assert.equal(calls,0);
 await confirm.fire('click'); assert.match(status.textContent,/Result unknown/); assert.equal(confirm.disabled,false);
 mounted.dispose(); r=root(); mountMeetingActions(r,options(port,journal));
 const newConfirm=r.children.at(-3), newAnother=r.children.at(-2), newStatus=r.children.at(-1);
 assert.match(newStatus.textContent,/Result unknown/); assert.equal(newConfirm.textContent,'Check receipt');
 await newConfirm.fire('click'); assert.match(newStatus.textContent,/Task created/); assert.equal(calls,1);
 await newAnother.fire('click'); assert.match(newStatus.textContent,/Review a new task/); assert.equal(r.children.at(-4).disabled,false);
});

test('delayed old create response cannot overwrite a newer confirmed intent', async () => {
 const journal=store(); let release; const gate=new Promise(r=>release=r); let calls=0;
 const port={createTask:async req=>{calls++; if(req.idempotency_key==='old') { await gate; return {receipt_id:'old-r'}; } return {receipt_id:'new-r'};},findReceiptByKey:async()=>({receipt_id:'old-r'}),readReceipt:async id=>({receipt_id:id,idempotency_key:id==='old-r'?'old':'new',status:'created'})};
 const first=createMeetingActions({...options(port,journal),newId:()=> 'old'}); first.prepare(input); const delayed=first.confirm();
 const replacement=createMeetingActions({...options(port,journal),newId:()=> 'new'}); await replacement.confirm(); replacement.startAnother(); replacement.prepare({...input,assignee:'Blair'}); await replacement.confirm();
 release(); await assert.rejects(delayed); assert.equal(replacement.recovery().draft.idempotency_key,'new'); assert.equal(calls,2);
});

test('unknown intent remains recoverable across transcript revisions', async () => {
 const journal=store(); let calls=0;
 const port={createTask:async()=>{calls++; throw Error('lost')},findReceiptByKey:async()=>({receipt_id:'r'}),readReceipt:async()=>readback()};
 const first=createMeetingActions(options(port,journal)); first.prepare(input); await assert.rejects(first.confirm(),/unknown/);
 const revised=createMeetingActions({...options(port,journal),transcript:{...transcript,revision:2},newId:()=> 'next'});
 assert.equal(revised.recovery().draft.idempotency_key,'key'); assert.throws(()=>revised.prepare(input),/Resolve/);
 assert.equal((await revised.confirm()).idempotency_key,'key'); revised.startAnother(); revised.prepare(input); assert.equal(calls,1);
});

test('a stale prepared draft cannot be sent after another controller resolves an intent', async () => {
 const journal=store(); let calls=0;
 const port={createTask:async req=>{calls++; return {receipt_id:req.idempotency_key+'-r'}},readReceipt:async id=>({receipt_id:id,idempotency_key:id.slice(0,-2),status:'created'})};
 const stale=createMeetingActions({...options(port,journal),newId:()=> 'stale'}); stale.prepare(input);
 const current=createMeetingActions({...options(port,journal),newId:()=> 'current'}); current.prepare(input); await current.confirm(); current.startAnother();
 await assert.rejects(stale.confirm(),/changed/); assert.equal(calls,1);
 const fresh=createMeetingActions({...options(port,journal),newId:()=> 'fresh'}); fresh.prepare({...input,assignee:'Blair'}); await fresh.confirm(); assert.equal(calls,2);
});

test('scope and atomic shared storage are explicit host requirements', () => {
 const port={createTask:async()=>{},readReceipt:async()=>{}};
 assert.throws(()=>createMeetingActions({...options(port),scope:undefined}),/scope required/);
 assert.throws(()=>createMeetingActions({...options(port),recoveryStore:{getItem:()=>null,setItem:()=>{}}}),/Atomic recovery storage required/);
 const journal=store(), a=createMeetingActions({...options(port,journal),scope:{session:'s',domain:'d',proposal:'a'}}), b=createMeetingActions({...options(port,journal),scope:{session:'s',domain:'d',proposal:'b'}});
 a.prepare(input); b.prepare(input);
});

test('a delayed receipt read cannot validate a replaced recovery record', async () => {
 const journal=store(); let release, started; const gate=new Promise(r=>release=r), readStarted=new Promise(r=>started=r);
 const port={createTask:async()=>({receipt_id:'r'}),readReceipt:async()=>{started(); await gate; return readback();}};
 const first=createMeetingActions(options(port,journal)); first.prepare(input); const pending=first.confirm(); await readStarted;
 const second=createMeetingActions(options({...port,readReceipt:async()=>readback()},journal)); await second.confirm(); second.startAnother();
 release(); await assert.rejects(pending,/Result unknown/); assert.throws(()=>first.startAnother(),/Verify/);
});

test('different proposal scopes can create independent tasks while one is unresolved', async () => {
 const journal=store(); let calls=0;
 const port={createTask:async req=>{calls++; if(req.idempotency_key==='a') throw Error('lost'); return {receipt_id:'b-r'};},readReceipt:async()=>({receipt_id:'b-r',idempotency_key:'b',status:'created'})};
 const a=createMeetingActions({...options(port,journal),scope:{session:'s',domain:'d',proposal:'a'},newId:()=> 'a'}); a.prepare(input); await assert.rejects(a.confirm(),/unknown/);
 const b=createMeetingActions({...options(port,journal),scope:{session:'s',domain:'d',proposal:'b'},newId:()=> 'b'}); b.prepare(input); assert.equal((await b.confirm()).receipt_id,'b-r'); assert.equal(calls,2);
});

test('async durable port: first writer owns pending intent, recovery uses original key across revisions', async () => {
 const backing=store(); const journal={getItem:async k=>backing.getItem(k),compareAndSet:async (...args)=>backing.compareAndSet(...args)};
 let calls=0, lookup=[];
 const port={createTask:async request=>{calls++; assert.equal(JSON.parse(backing.getItem('meeting-action:v2:["session","meeting","proposal"]')).draft.idempotency_key,request.idempotency_key); throw Error('lost');},findReceiptByKey:async key=>{lookup.push(key);return {receipt_id:'r'}},readReceipt:async()=>readback()};
 const first=createMeetingActions(options(port,journal)), competitor=createMeetingActions({...options(port,journal),newId:()=> 'other'});
 await Promise.all([first.prepare(input),competitor.prepare(input)]); assert.equal(calls,0);
 const outcomes=await Promise.allSettled([first.confirm(),competitor.confirm()]);
 assert.equal(outcomes.filter(x=>x.status==='rejected').length,2); assert.equal(calls,1);
 const restored=createMeetingActions({...options(port,journal),transcript:{...transcript,revision:2}});
 assert.equal((await restored.recovery()).draft.idempotency_key,'key');
 assert.equal((await restored.confirm()).receipt_id,'r'); assert.deepEqual(lookup,['key']); await restored.startAnother(); assert.equal(await restored.recovery(),null);
});

test('async storage failure before commit prevents the side effect', async () => {
 let calls=0; const journal={getItem:async()=>null,compareAndSet:async()=>{throw Error('aborted')}};
 const a=createMeetingActions(options({createTask:async()=>{calls++},readReceipt:async()=>{}},journal));
 await a.prepare(input); await assert.rejects(a.confirm(),/aborted/); assert.equal(calls,0);
});

test('mount waits for asynchronous recovery before enabling review', async () => {
 let release; const ready=new Promise(r=>release=r); const journal={getItem:()=>ready,compareAndSet:async()=>true};
 const r=root(); mountMeetingActions(r,options({createTask:async()=>{},readReceipt:async()=>{}},journal));
 const prepare=r.children.at(-4); assert.equal(prepare.disabled,true); release(null);
 await new Promise(resolve=>setImmediate(resolve)); assert.equal(prepare.disabled,false);
});

test('language change during confirmation preserves draft and never resubmits',async()=>{let resolve,calls=0;const port={createTask:()=>{calls++;return new Promise(r=>resolve=r)},readReceipt:async()=>readback()},r=root(),m=mountMeetingActions(r,options(port,store()));const [select,assignee,deadline,prepare,confirm,another,status]=r.children.slice(-7);select.value='0';assignee.value='Alex';deadline.value='2026-11-30';await prepare.fire('click');const pending=confirm.fire('click');assert.equal(calls,1);assert.match(status.textContent,/not yet verified/);const doc=r.ownerDocument;doc.documentElement.lang='zh';doc.listeners['mimi:language']();assert.match(status.textContent,/尚未核实/);assert.equal(assignee.value,'Alex');assert.equal(deadline.value,'2026-11-30');assert.equal(r.children.at(-6),assignee);assert.equal(calls,1);resolve({receipt_id:'r'});await pending;assert.match(status.textContent,/任务已创建/);doc.documentElement.lang='en';doc.listeners['mimi:language']();assert.match(status.textContent,/Task created/);assert.equal(calls,1);m.dispose();assert.equal(doc.listeners['mimi:language'],undefined)});
