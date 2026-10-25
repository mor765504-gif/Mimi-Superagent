import {createRuntime} from '/web/shell/runtime.js';
import {mountPrototype} from '/web/shell/prototype.js';
import producer from '/web/features/target_role/feature.js';
import renderer,{getRenderer} from '/web/features/gu_renderer/feature.js';
const result=document.createElement('pre');result.id='result';document.body.append(result);
const checks=[],check=(v,n)=>{checks.push({name:n,status:v?'PASS':'FAIL'});if(!v)throw Error(n)};
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const originalFetch=globalThis.fetch;
try{
 const native=await(await originalFetch('/native-app.json')).json();
 let submitted=false,release,posts=0,starts=0;
 addEventListener('message',e=>{if(e.data?.u01identity==='started')starts++});
 globalThis.fetch=async(path,options)=>{
  if(!String(path).endsWith('/chat/stream'))return originalFetch(path,options);
  posts++;submitted=true;
  const frames=native.wire.split('\n\n').filter(Boolean).map(x=>x+'\n\n');
  let index=frames.findIndex(x=>x.startsWith('event: assistant.completed'));
  return new Response(new ReadableStream({start(c){
   c.enqueue(new TextEncoder().encode(frames.slice(0,index).join('')));
   release=()=>{c.enqueue(new TextEncoder().encode(frames.slice(index).join('')));c.close()};
  }}),{headers:{'Content-Type':'text/event-stream'}});
 };
 const http=async path=>{
  if(path.endsWith('/sessions'))return {data:[{id:'original',title:'native identity'}]};
  if(path.endsWith('/targets'))return {version:'native-test',seats:[]};
  if(path.includes('/messages'))return submitted?native.history:native.before_history;
  if(path.includes('/runs/'))return native.run;
  if(path.startsWith('/api/features/gu_renderer/blocks'))return {records:[]};
  throw Error('Unexpected '+path);
 };
 const runtime=createRuntime({root:document.querySelector('#app'),http,auth:{authenticated:true,principal:'alice',profile:'default',allowed_sessions:['original']},fixture:false,ui:{toast(){},refresh(){}}});
 runtime.attachPrototype(mountPrototype(runtime.ctx));
 await runtime.mount(producer,'target_role');await runtime.mount(renderer,'gu_renderer');
 const ctx=runtime.ctx,thread=ctx.slots.thread;
 const pending=ctx.dispatch('chat:send',{value:'same'});
 for(let i=0;i<100&&!thread.querySelector('[data-native-identity="pending"]');i++)await sleep(20);
 const row=thread.querySelector('.bub[data-native-identity="pending"]');
 check(row&&!row.dataset.messageId,'actual U01 pending bubble has no canonical ID');
 const key=row.dataset.presentationKey;
 release();await pending;
 for(let i=0;i<100&&!starts;i++)await sleep(20);
 const after=thread.querySelector('[data-presentation-key="'+CSS.escape(key)+'"]');
 const frame=after?.querySelector('iframe'),windowRef=frame?.contentWindow;
 check(after===row&&after.dataset.messageId===String(native.link.message_id),'native saved identity keeps actual U01 visible row/key');
 check(after.querySelector('[data-act="m-quote"]').dataset.id===String(native.link.message_id),'U09 quote selector carries canonical identity alongside stable row key');
 check(frame&&starts===1,'native canonical completion starts actual U13 App once');
 await ctx.dispatch('chat:recover',{});ctx.prototype.call('renderThread');await sleep(100);
 check(thread.querySelector('[data-presentation-key="'+CSS.escape(key)+'"]')===row,'history recovery keeps visible row');
 check(row.querySelector('iframe')===frame&&frame.contentWindow===windowRef&&starts===1,'history recovery and repaint retain App DOM/context');
 check(getRenderer(ctx).snapshot('original',String(native.link.message_id)).native_identity==='verified','actual U13 consumes producer canonical binding');
 check(posts===1,'identity recovery makes no second POST');
 result.dataset.status='PASS';result.textContent=JSON.stringify({level:'actual I0 shell + U01 mount/projection + U13 renderer; replay of actual pinned-native SQLite/SSE evidence',checks},null,2);
}catch(e){result.dataset.status='FAIL';result.textContent=JSON.stringify({checks,error:e.stack},null,2)}
