import test from 'node:test';
import assert from 'node:assert/strict';
import { ChatSession } from '../../../web/shared/chat/session.js';
import { ChatSender } from '../../../web/shared/chat/send.js';
import { parseSSE } from '../../../web/shared/chat/stream.js';

const frame=(name,data)=>`event: ${name}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;
const response=events=>new Response(events.map(([n,p])=>frame(n,p)).join(''),{headers:{'Content-Type':'text/event-stream'}});
test('named Session events preserve IDs, authoritative full text and terminal status',async()=>{
 const session=new ChatSession('s1');
 for await(const e of parseSSE(response([
 ['run.started',{session_id:'s1',run_id:'r1',seq:1}],
 ['assistant.delta',{session_id:'s1',run_id:'r1',message_id:'m1',delta:'partial',seq:2}],
 ['assistant.completed',{session_id:'s2',run_id:'r1',message_id:'m1',content:'authoritative',seq:3}],
 ['done',{session_id:'s2',run_id:'r1',seq:4}]
 ])))session.apply(e);
 assert.equal(session.session_id,'s2');assert.equal(session.origin_session_id,'s1');
 assert.equal(session.messages[0].content,'authoritative');assert.notEqual(session.status,'completed');
 session.apply({name:'run.failed',data:{session_id:'s2',run_id:'r1',message_id:'m1',seq:5,error:'stopped'}});
 assert.equal(session.status,'failed');
});
test('busy rejection preserves draft, late events stay on captured session and never repost unknown',async()=>{
 let calls=0, release;const gate=new Promise(r=>release=r);
 const sender=new ChatSender({http:async path=>path.includes('/runs/')?{run_id:'r1',session_id:'s1',status:'cancelled'}:{session_id:'s1',data:[]},fetch:async()=>{calls++;await gate;return response([['run.started',{session_id:'s1',run_id:'r1'}],['done',{session_id:'s1',run_id:'r1'}]]);}});
 const first=sender.send({session_id:'s1',text:'hello',seat_id:'seat:2'});
 await assert.rejects(sender.send({session_id:'s1',text:'again'}),e=>e.code==='SESSION_BUSY');
 sender.get('other');release();await first;
 assert.equal(sender.get('s1').status,'cancelled');assert.equal(sender.get('other').messages.length,0);assert.equal(calls,1);
});
test('UTF8 and CRLF split across chunks, multiline data and comments',async()=>{
 const bytes=new TextEncoder().encode(': ping\r\nevent: assistant.delta\r\ndata: {"delta":\r\ndata: "中文"}\r\n\r\n');
 const r=new Response(new ReadableStream({start(c){for(const b of bytes)c.enqueue(Uint8Array.of(b));c.close();}}));
 const out=[];for await(const e of parseSSE(r))out.push(e);assert.equal(out[0].data.delta,'中文');
});

test('actual U13 block store consumes exported U01 payload and respects successful terminal',async()=>{
 const {createBlockStore}=await import('../../../../U13/web/shared/genui-state.js');
 const store=createBlockStore();
 const content='before\n```mimi-ui\n<Card><Text>hello</Text></Card>\n```\nafter';
 for await(const event of parseSSE(response([
 ['message.started',{session_id:'s1',run_id:'r1',seq:1,message:{id:'m1',role:'assistant'}}],
 ['assistant.completed',{session_id:'s1',run_id:'r1',seq:2,message_id:'m1',content}],
 ['run.completed',{session_id:'s1',run_id:'r1',seq:3,message_id:'m1'}]
 ])))store.consume(event);
 const record=store.snapshot('s1','m1');assert.equal(record.blocks[0].status,'complete');assert.equal(record.blocks[0].valid,true);
 assert.equal(record.blocks[0].raw_markup,'<Card><Text>hello</Text></Card>\n');
});
test('a second turn resets prior target; malformed/truncated stream remains unknown without repost',async()=>{
 let posts=0;
 const sender=new ChatSender({http:async()=>({session_id:'s1',data:[]}),fetch:async()=>{posts++;return response([['dispatch.accepted',{session_id:'s1',target:{seat_id:'a'}}],['run.started',{session_id:'s1',run_id:'r'+posts}],['run.completed',{session_id:'s1',run_id:'r'+posts}]]);}});
 await sender.send({session_id:'s1',text:'first',seat_id:'a'});assert.equal(sender.get('s1').target.seat_id,'a');
 sender.fetch=async()=>{posts++;return new Response('event: run.started\ndata: {"run_id":',{headers:{'Content-Type':'text/event-stream'}});};
 await sender.send({session_id:'s1',text:'second'});assert.equal(sender.get('s1').target,null);assert.equal(sender.get('s1').status,'unknown');
 await assert.rejects(sender.send({session_id:'s1',text:'retry'}),e=>e.code==='SESSION_BUSY');assert.equal(posts,2);
});
test('authoritative history replaces completed streaming IDs without text-based duplicates',()=>{
 const s=new ChatSession('s1');s.apply({name:'assistant.completed',payload:{session_id:'s1',run_id:'r1',message_id:'stream-m',content:'same'}});
 s.restore({session_id:'s2',data:[{id:44,session_id:'s2',role:'assistant',content:'same',native_message_identity:{origin_session_id:'s1',session_id:'s2',run_id:'r1',stream_message_id:'stream-m',message_id:44,native_identity:'verified',role:'assistant'}}]},{run_id:'r1',status:'completed'});
 assert.equal(s.messages.length,1);assert.equal(s.messages[0].message_id,'44');assert.equal(s.session_id,'s2');
});
test('late queued deltas cannot resurrect a terminal run read back during streaming',()=>{
 const s=new ChatSession('s1');s.apply({name:'assistant.delta',payload:{session_id:'s1',run_id:'r1',message_id:'m1',delta:'part'}});
 s.restore({session_id:'s1',data:[{id:9,session_id:'s1',role:'assistant',content:'final',native_message_identity:{origin_session_id:'s1',session_id:'s1',run_id:'r1',stream_message_id:'m1',message_id:9,native_identity:'verified',role:'assistant'}}]},{run_id:'r1',status:'cancelled',output:'final'});
 assert.equal(s.apply({name:'assistant.delta',payload:{session_id:'s1',run_id:'r1',message_id:'m1',delta:'late'}}),false);
 assert.equal(s.messages.length,1);assert.equal(s.messages[0].content,'final');assert.equal(s.status,'cancelled');
});
