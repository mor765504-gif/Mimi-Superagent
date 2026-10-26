// Real frozen U09 controller/runtime plus tested U01 helper; no product monkeypatch.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRuntime} from '../../../.local/u01-material-final-v2/web/shell/runtime.js';
import feature,{getAttachments} from '../../../.local/u01-material-final-v2/web/features/attachments/feature.js';
import {materialPrefix,createMaterialPresentation} from '../../../.local/u01-material-final-v2/web/features/target_role/material-presentation.js';
import {readFileSync} from 'node:fs';
const red=JSON.parse(readFileSync(new URL('./evidence/material-presentation/red/browser-report.json',import.meta.url)));
const content=red.nativeHistory.data.find(x=>x.role==='user').content;
const bound=red.bound,mid=String(bound.message_id),sid=bound.session_id;
const human='U09 a6 synthetic attachment history check. Do not call tools.';
const tick=()=>new Promise(r=>setImmediate(r));
const settle=async()=>{for(let i=0;i<10;i++)await tick();};
const clone=x=>structuredClone(x);
function deferred(){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};}
function element(dataset={}) {
 const node={dataset,children:[],isConnected:true,textContent:'',ownerDocument:{createElement:()=>element()},
  append(child){child.parentElement=this;this.children.push(child);},
  remove(){this.isConnected=false;this.parentElement.children.splice(this.parentElement.children.indexOf(this),1);},
  querySelector(selector){return this.children.find(x=>selector==='[data-chat-text]'?x.dataset.chatText!=null:x.dataset.materialHistory!=null)||null;}};
 return node;
}
async function setup(history=()=>bound) {
 const calls=[],errors=[],toasts=[];
 const node=element({sessionId:sid,messageId:mid,presentationKey:'p1'}),text=element({chatText:''});node.append(text);text.textContent=content;
 const root={id:'app',querySelector:()=>null,querySelectorAll:s=>s==='[id]'?[]:[node]};
 let active=sid,live=true,source=content,record=false;
 const runtime=createRuntime({root,auth:{authenticated:true,allowed_sessions:[sid,'session-b']},
  ui:{toast:e=>toasts.push(e)},http:async(route,options={})=>{
   calls.push(route);const body=route.includes('?')?Object.fromEntries(new URLSearchParams(route.split('?')[1])):options.body;
   if(route.includes('/history?'))return history(body);
   if(route.includes('/policy?'))return {allowed_mimes:['text/plain'],max_bytes:1024};
   if(route.endsWith('/upload'))return {...body,status:'registered',material_ref:bound.attachments[0].material_ref};
   if(route.endsWith('/bind'))return {...body,attachments:body.request_keys.map(request_key=>({request_key,status:'bound'}))};
   throw Error('unexpected '+route);
  }});
 const proto={view:sid,attached:[]};runtime.attachPrototype({get:k=>proto[k],set:(k,v)=>proto[k]=v,call(){}});
 await runtime.mount(feature,'attachments');runtime.ctx.emit('chat:session',{session_id:sid});
 runtime.ctx.on('shell:error',e=>errors.push(e));runtime.ctx.on('chat:error',e=>errors.push(e));
 const present=createMaterialPresentation(runtime.ctx);
 const message={message_id:mid,session_id:sid,role:'user',native_identity:'verified',presentation_key:'p1'};
 const current=()=>live&&active===sid&&source===content&&!record;
 function emit(status='running') {
  runtime.ctx.emit('chat:projection',{session_id:sid,status,messages:[message]});
  return present({node,text,message,content,session_id:sid,current});
 }
 return {runtime,node,text,message,present,current,emit,calls,errors,toasts,requests:()=>calls.filter(x=>x.includes('/history?')).length,
  switchTo(value){active=value;runtime.ctx.emit('chat:session',{session_id:value});},
  changeContent(){source='changed';text.textContent=source;},addRecord(){record=true;},dispose(){live=false;runtime.dispose();}};
}
test('canonical bound exact native suffix hides once; reversed receipt order and arbitrary prefix preserved',()=>{
 assert.equal(materialPrefix(content,bound,sid,mid),human);
 const reverse=clone(bound);reverse.attachments.reverse();assert.equal(materialPrefix(content,reverse,sid,mid),human);
 const manual='  用户正文\n```js\nconsole.log("```mimi-materials")\n```\n\n```mimi-materials\n["user-authored fake"]\n```\n  ';
 assert.equal(materialPrefix(manual+content,bound,sid,mid),manual+human);
 assert.equal(materialPrefix(content+content,bound,sid,mid),content+human);
});
test('unbound, fake, mismatched, nontrailing and non-exact manual fences remain byte-for-byte visible',()=>{
 for(const receipt of [undefined,{...bound,attachments:[]},{...bound,session_id:'session-b'},{...bound,message_id:'other'},
  {...bound,attachments:bound.attachments.slice(0,1)},
  {...bound,attachments:bound.attachments.map(a=>({...a,status:'registered'}))},
  {...bound,attachments:bound.attachments.map(a=>({...a,session_id:'session-b'}))},
  {...bound,attachments:bound.attachments.map(a=>({...a,message_id:'other'}))},
  {...bound,attachments:bound.attachments.map(a=>({...a,material_ref:{...a.material_ref,sha256:'b'.repeat(64)}}))}]) {
  assert.equal(materialPrefix(content,receipt,sid,mid),content);
 }
 for(const value of ['```mimi-materials\n[]\n```',content+'\nmanual continuation',content+'\n',content.replace('"blob_ref": ','"blob_ref":'),content.replace('synthetic.txt','manual.txt')])
  assert.equal(materialPrefix(value,bound,sid,mid),value);
});
test('actual U09 projection and U01 public action share one request across 100 repeats',async()=>{
 const pending=deferred(),s=await setup(()=>pending.promise);
 s.emit();for(let i=0;i<100;i++)s.emit();await tick();assert.equal(s.requests(),1);
 pending.resolve(bound);await settle();assert.equal(s.text.textContent,human);
 for(let i=0;i<100;i++){s.text.textContent=content;s.emit();}await settle();assert.equal(s.requests(),1);
 assert.equal(s.text.textContent,human);assert.equal(s.node.children.filter(x=>x.dataset.materialHistory!=null).length,1);
 assert.equal(s.node.children.find(x=>x.dataset.materialHistory!=null).children.length,2);s.dispose();
});
test('empty precommit refresh and actual U09 binding commit allow eventual presentation',async()=>{
 let committed=false;
 const s=await setup(()=>committed?bound:{...bound,attachments:[]});
 s.emit();await settle();assert.equal(s.text.textContent,content);assert.equal(s.requests(),1);
 s.emit('completed');await settle();assert.equal(s.text.textContent,content);assert.equal(s.requests(),2);
 const api=getAttachments(s.runtime.ctx);
 await api.select([new File(['authored'],'synthetic.txt',{type:'text/plain'})]);const prepared=api.prepareSend();
 committed=true;await api.commitSend(prepared.token,mid);s.emit('completed');await settle();
 assert.equal(s.requests(),3);assert.equal(s.text.textContent,human);s.dispose();
});
test('late A cannot rewrite B, a reopened A generation, disconnected/replaced nodes or changed content/record',async()=>{
 for(const change of ['B','ABA','detached','message','session','key','span','content','record','dispose']) {
  const pending=deferred(),s=await setup(()=>pending.promise);s.emit();await tick();
  if(change==='B'||change==='ABA'){s.switchTo('session-b');s.node.dataset.sessionId='session-b';s.text.textContent='B visible';}
  if(change==='ABA'){s.switchTo(sid);s.node.dataset.sessionId=sid;s.text.textContent=content;s.emit('idle');}
  if(change==='detached')s.node.isConnected=false;
  if(change==='message')s.node.dataset.messageId='other';
  if(change==='session')s.node.dataset.sessionId='other';
  if(change==='key')s.node.dataset.presentationKey='other';
  if(change==='span'){s.text.remove();const replacement=element({chatText:''});replacement.textContent='replacement';s.node.append(replacement);}
  if(change==='content')s.changeContent();if(change==='record')s.addRecord();if(change==='dispose')s.dispose();
  const before=s.text.textContent;pending.resolve(bound);await settle();
  if(change==='ABA')assert.equal(s.text.textContent,human);else assert.equal(s.text.textContent,before,change);
  s.dispose();
 }
});
test('current errors use U09 deduplication without retries; old A failure is silent in B',async()=>{
 for(const mode of ['current','mismatch','late']) {
  const pending=deferred(),s=await setup(()=>pending.promise);s.emit();await tick();
  if(mode==='late')s.switchTo('session-b');
  if(mode==='mismatch')pending.resolve({...bound,session_id:'session-b'});else pending.reject(Error('history unavailable'));
  await settle();
  if(mode!=='late'){for(let i=0;i<50;i++)s.emit();await settle();}
  assert.equal(s.requests(),1);assert.equal(s.text.textContent,content);assert.equal(s.errors.length,mode==='late'?0:1);assert.equal(s.toasts.length,mode==='late'?0:1);s.dispose();
 }
});
test('only canonical USER fallback text can request presentation; assistant and pending stay intact',async()=>{
 for(const changed of [{role:'assistant'},{native_identity:'pending'},{message_id:null},{session_id:'session-b'},{ui:{record:{text:content}}}]) {
  const s=await setup();Object.assign(s.message,changed);
  await s.present({node:s.node,text:s.text,message:s.message,content,session_id:sid,current:s.current});
  assert.equal(s.requests(),0);assert.equal(s.text.textContent,content);s.dispose();
 }
});
