import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createMeetingActions} from '../../../../web/features/enterprise_meetings/actions.js';
const transcript = {transcript_id:'t', revision:1, segments:[{text:'Discuss plan',start_ms:0,end_ms:100}]};
const minutes = [{text:'Follow up',segmentIndexes:[0]}];
const input = {minuteIndex:0,assignee:'Alex',deadline:'2026-11-30'};
test('source validation and explicit confirmation', async () => {
 let calls=0;
 const port={createTask:async r=>{calls++; assert.equal(r.minute.sources[0].text,'Discuss plan'); return {receipt_id:'r'}},readReceipt:async()=>({receipt_id:'r',idempotency_key:'key',status:'created'})};
 const a=createMeetingActions({transcript,minutes,port,newId:()=> 'key'});
 assert.throws(()=>a.prepare({...input,deadline:'2026-02-30'}));
 assert.rejects(a.confirm());
 a.prepare(input); assert.equal(calls,0);
 assert.equal((await a.confirm()).receipt_id,'r'); await a.confirm(); assert.equal(calls,1);
 assert.throws(()=>createMeetingActions({transcript,minutes:[{text:'x',segmentIndexes:[3]}],port}));
});
test('ambiguous failure retries same key and requires matching readback', async () => {
 const keys=[]; let read=0;
 const port={createTask:async r=>{keys.push(r.idempotency_key); return {receipt_id:'r'}},readReceipt:async()=>{read++; if(read===1) throw Error('offline'); if(read===2) return {receipt_id:'other',idempotency_key:'key',status:'created'}; return {receipt_id:'r',idempotency_key:'key',status:'created'};}};
 const a=createMeetingActions({transcript,minutes,port,newId:()=> 'key'}); a.prepare(input);
 await assert.rejects(a.confirm(),/offline/); assert.throws(()=>a.prepare(input));
 await assert.rejects(a.confirm(),/mismatch/); await a.confirm(); assert.deepEqual(keys,['key','key','key']);
});
test('concurrent confirmation is rejected', async () => {
 let release; const gate=new Promise(r=>release=r); let calls=0;
 const a=createMeetingActions({transcript,minutes,newId:()=> 'key',port:{createTask:async()=>{calls++; await gate; return {receipt_id:'r'}},readReceipt:async()=>({receipt_id:'r',idempotency_key:'key',status:'created'})}});
 a.prepare(input); const first=a.confirm(); await assert.rejects(a.confirm(),/progress/); release(); await first; assert.equal(calls,1);
});
