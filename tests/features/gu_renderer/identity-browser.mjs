import feature,{getRenderer,blockHTML,restoreNativeHistory} from '/web/features/gu_renderer/feature.js';
import {ChatSender} from '/producer/U01/send.js';
const result=document.querySelector('#result'),checks=[];
const check=(ok,name)=>{checks.push({name,status:ok?'PASS':'FAIL'});if(!ok)throw Error(name)};
try {
 const thread=document.querySelector('#thread'),root=document.querySelector('#root'),listeners=new Map();
 const threads={mimi:[]},values={THREADS:threads,view:'mimi',thread,
  guHTML:()=>'',guSrcHTML:()=>'',
  renderThread:()=>{thread.innerHTML=threads.mimi.map(m=>`<article data-k="${m.id}">${values.guHTML(m)}</article>`).join('')},
 };
 let writes=0;
 const ctx={root,http:async()=>{writes++;return {records:[]}},ui:{toast:m=>{throw Error(m)}},
  prototype:{get:k=>values[k],set:(k,v)=>values[k]=v,call:(k,...args)=>values[k](...args)},
  on:(name,fn)=>{if(!listeners.has(name))listeners.set(name,new Set());listeners.get(name).add(fn);return()=>listeners.get(name).delete(fn)},
  emit:(name,p)=>{for(const fn of listeners.get(name)||[])fn(p)}};
 const unmount=feature.mount(ctx),store=getRenderer(ctx);
 let starts=0;addEventListener('message',e=>{if(e.data?.u13identity==='started')starts++});
 const content='```mimi-ui\n<Card><Slider name="h" value="2"/><Button turn="Use {h}">go</Button><App><p>native sandbox</p><script>parent.postMessage({u13identity:"started"},"*")</script></App></Card>\n```';
 const link={origin_session_id:'origin',session_id:'rotated',run_id:'run',stream_message_id:'wire',message_id:'native-42',native_identity:'verified',role:'assistant'};
 const sender=new ChatSender({http:async()=>({}),emit:(name,p)=>{
  project();ctx.emit(name,p);project();values.renderThread();
 }});
 const session=sender.get('origin');
 function project() {
  threads.mimi=session.messages.map(m=>{const old=threads.mimi.find(o=>o.presentation_key===m.presentation_key);return {...old,...m,id:m.presentation_key,who:'mimi'}});
 }
 function deliver(name,seq,p={}) {
  const event={name,payload:{session_id:'rotated',message_id:'wire',run_id:'run',seq,...p}};
  session.apply(event);project();sender.publishIdentities(session);ctx.emit('chat:event',sender.normalized(event,session,'origin'));project();values.renderThread();
 }
 deliver('message.started',0);deliver('assistant.completed',1,{content});deliver('run.completed',2);
 check(!!thread.querySelector('button[disabled]')&&!thread.querySelector('iframe'),'wire-only completion is inert in actual DOM');
 const preview=thread.querySelector('[data-gu-block]'),article=thread.querySelector('article');
 await store.persistControl({dataset:{sessionId:'rotated',messageId:'wire',blockId:'ui_0',name:'h',stateRevision:'0'},value:4}).then(()=>{throw Error('pending write accepted')},()=>{});
 check(writes===0,'pending mounted control makes no HTTP state call');
 session.identity(link);project();sender.publishIdentities(session);values.renderThread();
 const wait=()=>new Promise(r=>setTimeout(r,20));
 for(let i=0;i<100&&!starts;i++)await wait();
 const frame=thread.querySelector('iframe'),win=frame?.contentWindow;
 check(frame&&starts===1,'verified canonical completion starts App exactly once');
 check(thread.querySelector('[data-gu-block]')===preview&&thread.querySelector('article')===article,'binding retains actual block and message DOM nodes');
 check(thread.querySelector('[data-act="gu-btn"]').dataset.messageId==='native-42'&&!thread.querySelector('[data-act="gu-btn"]').disabled,'enabled DOM action carries canonical ID');
 const record=store.snapshot('rotated','native-42');
 store.setControl('rotated','native-42','ui_0','h',4,0);
 session.restore({session_id:'rotated',data:[{id:'native-42',session_id:'rotated',role:'assistant',content,native_message_identity:link}]},{run_id:'run',status:'completed'});
 project();restoreNativeHistory(store,{session_id:'rotated',origin_session_id:'origin',messages:session.messages});
 const saved=store.snapshot('rotated','native-42');
 store.restore({...saved,presentation_key:'Core-key-differs'},{provenance:'core'});
 store.bindIdentity(link);values.renderThread();values.renderThread();
 await wait();
 check(thread.querySelector('iframe')===frame&&frame.contentWindow===win&&starts===1,'U01 history, Core reconciliation, duplicate identity and unrelated repaint retain iframe node/context');
 check(store.all().length===1&&thread.querySelectorAll('[data-gu-block]').length===1&&threads.mimi.length===1,'no duplicate message or block after reconciliation');
 check(saved.blocks[0].state.h===4&&saved.blocks[0].state_revision===1&&saved.blocks[0].raw_markup===record.blocks[0].raw_markup,'raw markup and control state/revision survive binding/history');
 check(blockHTML(saved.blocks[0]).includes('native-42'),'actual renderer exposes canonical action identity');
 unmount();result.dataset.status='PASS';
 result.textContent=JSON.stringify({level:'actual Chrome DOM + actual U01 normalization/U13 mount/store; fixture host and native inputs',checks},null,2);
}catch(error){result.dataset.status='FAIL';result.textContent=JSON.stringify({error:error.stack,checks},null,2)}
