import test, {beforeEach} from 'node:test';
beforeEach(()=>{const values=new Map();Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)}});});
import assert from 'node:assert/strict';
import feature from '../../../web/features/mimi_feed_state/feature.js';
import { createEvents } from '../../../web/shared/ui/events.js';
const A = 'feed:bilibili:BV1ednc6jE3j', B = 'feed:ai_daily:article-42', C = 'feed:ai_daily:article-43';
const value = (id, version=0, read_at=null, rating=null) => ({ content_id: id, version, read_at, rating, updated_at: null });
function context(initial, http) {
  const data = { FEED: initial.map(content_id => ({ content_id })) };
  const ctx = { ...createEvents(), auth:{principal:'owner',profile:'default'}, http, slots: {}, root: { ownerDocument: {} },
    prototype: { get: key => data[key], set: (key, v) => data[key] = v, call() {} }, ui: { toast() {} } };
  return ctx;
}
const response = (...states) => ({ applied: true, states });

test('all-read captures IDs before network waits and projects only after receipt', async () => {
  let finish, entered;
  const started = new Promise(resolve => entered = resolve), calls=[];
  const ctx = context([A,B], async (path, {body}) => {
    calls.push(body);
    if (path.endsWith('/get')) return response(...body.content_ids.map(id => value(id)));
    entered(); return new Promise(resolve => finish = resolve);
  });
  await feature.mount(ctx);
  const pending = feature.actions['mark-read']({}, ctx); await started;
  ctx.prototype.get('FEED').push({ content_id: C, unread: true });
  assert.equal(ctx.prototype.get('FEED')[0].unread, true);
  finish(response(value(A,1,'now'),value(B,1,'now'))); await pending;
  assert.deepEqual(calls[1].content_ids,[A,B]);
  assert.deepEqual(ctx.prototype.get('FEED').map(f=>f.unread), [false,false,undefined]);
});

test('rating same choice sends null; switch and refresh use server state', async () => {
  const calls=[], replies=[response(value(A)),response(value(A,1,null,'up')),
    response(value(A,2,null,'down')),response(value(A,3)),response(value(A,3))];
  const ctx = context([A], async (path, options) => { calls.push({path,...options}); return replies.shift(); });
  await feature.mount(ctx);
  await feature.actions.rate({id:A,value:'up'},ctx);
  await feature.actions.rate({id:A,dataset:{v:'down'}},ctx);
  await feature.actions.rate({id:A,value:'down'},ctx);
  await feature.actions['feed-state-refresh']({},ctx);
  assert.deepEqual(calls.filter(c=>c.path.endsWith('/rating')).map(c=>c.body.rating),['up','down',null]);
  assert.equal(ctx.prototype.get('FEED')[0].rate,null);
});

test('failed write retains unread; transport retry reuses key', async () => {
  const calls=[]; let fail=true;
  const ctx=context([A], async (path,{body})=>{
    if(path.endsWith('/get')) return response(value(A));
    calls.push(body); if(fail) { fail=false; throw new Error('transport lost'); }
    return response(value(A,1,'now'));
  });
  await feature.mount(ctx);
  await assert.rejects(feature.actions['mark-read']({id:A},ctx),/transport lost/);
  assert.equal(ctx.prototype.get('FEED')[0].unread,true);
  await feature.actions['mark-read']({id:A},ctx);
  assert.equal(calls[0].request_key,calls[1].request_key);
  assert.equal(ctx.prototype.get('FEED')[0].unread,false);
});

test('detail success event invokes write; conflict reads current state and stays retryable',async()=>{
  let readCalls=0, getCalls=0, event;
  const ctx=context([A],async(path)=>{
    if(path.endsWith('/get')) { getCalls++; return response(value(A,getCalls>1?1:0,null,getCalls>1?'up':null)); }
    readCalls++; throw Object.assign(new Error('conflict'),{status:409});
  });
  ctx.on('feed:state',v=>event=v);
  await feature.mount(ctx);
  ctx.emit('feed:opened',{content_id:A});
  await new Promise(resolve=>setTimeout(resolve,20));
  assert.equal(readCalls,1); assert.equal(getCalls,2);
  assert.equal(ctx.prototype.get('FEED')[0].unread,true);
  assert.equal(ctx.prototype.get('FEED')[0].rate,'up');
  assert.equal(event.unread_count,1);
});

test('explicit null is accepted and disposed pending hydration does not touch removed mount',async()=>{
  let finish, calls=0;
  const ctx=context([A],async(path,{body})=>{
    calls++;
    if(calls===1) return response(value(A,1,null,'up'));
    if(path.endsWith('/rating')) { assert.equal(body.rating,null); return response(value(A,2)); }
    return new Promise(resolve=>finish=resolve);
  });
  const cleanup=await feature.mount(ctx);
  await feature.actions.rate({id:A,value:null},ctx);
  assert.equal(ctx.prototype.get('FEED')[0].rate,null);
  const pending=feature.actions['feed-state-refresh']({},ctx);
  await new Promise(resolve=>setTimeout(resolve,0));
  cleanup(); finish(response(value(A,3,null,'down'))); await pending;
  assert.equal(ctx.prototype.get('FEED')[0].rate,null);
});

test('a newly mounted page reads the same Core authority without local storage',async()=>{
  const authoritative=response(value(A,7,'persisted-read','down'));
  const first=context([A],async()=>authoritative), second=context([A],async()=>authoritative);
  await feature.mount(first); await feature.mount(second);
  assert.equal(second.prototype.get('FEED')[0].rate,'down');
  assert.equal(second.prototype.get('FEED')[0].unread,false);
});

test('lost rating ACK followed by hydrate retries the original command', async () => {
  const writes=[]; let committed=false;
  const ctx=context([A],async(path,{body})=>{
    if(path.endsWith('/get')) return response(value(A,committed?1:0,null,committed?'up':null));
    writes.push(body);
    if(!committed){committed=true;throw new Error('lost ACK');}
    return response(value(A,1,null,'up'));
  });
  await feature.mount(ctx);
  await assert.rejects(feature.actions.rate({id:A,value:'up'},ctx),/lost ACK/);
  await feature.actions['feed-state-refresh']({},ctx);
  await feature.actions.rate({id:A,value:'up'},ctx);
  assert.deepEqual(writes[1],writes[0]);
  assert.equal(ctx.prototype.get('FEED')[0].rate,'up');
});

test('confirmed version conflict permits a fresh explicit intent, key conflict preserves the old one',async()=>{
  for(const code of ['FEED_STATE_CONFLICT','REQUEST_KEY_CONFLICT']){
    const writes=[];let version=0;
    const ctx=context([A],async(path,{body})=>{
      if(path.endsWith('/get'))return response(value(A,version,null,version?'down':null));
      writes.push(body);
      if(writes.length===1){version=1;throw Object.assign(new Error('conflict'),{status:409,code});}
      return response(value(A,2,null,'up'));
    });
    await feature.mount(ctx);
    await assert.rejects(feature.actions.rate({id:A,value:'up'},ctx));
    await feature.actions.rate({id:A,value:'up'},ctx);
    if(code==='FEED_STATE_CONFLICT'){
      assert.notEqual(writes[1].request_key,writes[0].request_key);
      assert.equal(writes[1].expected_version,1);
    }else assert.deepEqual(writes[1],writes[0]);
  }
});

test('retry of all-read preserves captured IDs and versions when new content arrives',async()=>{
  const writes=[];
  const ctx=context([A],async(path,{body})=>{
    if(path.endsWith('/get'))return response(...body.content_ids.map(id=>value(id)));
    writes.push(body);
    if(writes.length===1)throw new Error('lost ACK');
    return response(value(A,1,'read'));
  });
  await feature.mount(ctx);
  await assert.rejects(feature.actions['mark-read']({},ctx));
  ctx.prototype.get('FEED').push({content_id:B});
  await feature.actions['feed-state-refresh']({},ctx);
  await feature.actions['mark-read']({},ctx);
  assert.deepEqual(writes[1],writes[0]);
  assert.equal(ctx.prototype.get('FEED')[1].unread,true);
});
