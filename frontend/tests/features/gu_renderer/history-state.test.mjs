import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createBlockStore} from '../../../web/shared/genui-state.js';
import feature,{getRenderer,restoreNativeHistory} from '../../../web/features/gu_renderer/feature.js';
import {ChatSession} from '../../../web/shared/chat/session.js';
import {guMorph,guMorphWork} from '../../../web/shared/genui/renderer.js';

const fixture=JSON.parse(readFileSync(new URL('./history-state.fixture.json',import.meta.url)));
const saved=fixture.record;
function history() {
 const session=new ChatSession(saved.session_id);
 session.restore({session_id:saved.session_id,data:[{id:saved.message_id,role:'assistant',content:saved.content,
  session_id:saved.session_id,native_message_identity:{...saved,role:'assistant',run_status:'completed'}}]});
 return {session_id:saved.session_id,messages:session.messages};
}
function restored(value) {
 const record=structuredClone(saved);
 record.blocks[0].state.hours=value;record.blocks[0].committed_state.hours=value;
 const store=createBlockStore({authoritative:false,localInteraction:true});
 restoreNativeHistory(store,history());
 return store.restore(record,{provenance:'core'});
}

// A synchronous DOM port for the real cooperative morph. Native browser acceptance
// remains Root's responsibility. Values model dirty native input properties.
class Element {
 constructor(tag,attributes={},children=[]) {
  this.tagName=tag;this.nodeType=1;this.attrs=new Map(Object.entries(attributes));
  this.childNodes=children;this.ownerDocument={};this.value=attributes.value;
  for(const child of children)child.parent=this;
 }
 get dataset() {return Object.fromEntries([...this.attrs].filter(([k])=>k.startsWith('data-')).map(([k,v])=>[k.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase()),v]));}
 get attributes() {return [...this.attrs].map(([name,value])=>({name,value}));}
 getAttribute(name) {return this.attrs.get(name)??null;}
 hasAttribute(name) {return this.attrs.has(name);}
 setAttribute(name,value) {this.attrs.set(name,value);}
 removeAttribute(name) {this.attrs.delete(name);}
 querySelector(selector) {
  for(const child of this.childNodes)if(child.tagName===selector.toUpperCase())return child;
  for(const child of this.childNodes){const found=child.querySelector?.(selector);if(found)return found;}
  return null;
 }
}
class TextNode {
 constructor(data) {this.nodeType=3;this.data=data;}
}
const decode=value=>value.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&');
function attributes(html,tag) {
 const source=html.match(new RegExp(`<${tag}\\b[^>]*>`))[0];
 return Object.fromEntries([...source.matchAll(/([\w-]+)="([^"]*)"/g)].map(([,name,value])=>[name,decode(value)]));
}
function tree(record) {
 const html=record.blocks[0].html;
 const input=new Element('INPUT',attributes(html,'input'));
 const selectionText=new TextNode('小时');
 const outputText=new TextNode(record.blocks[0].state.hours+' 小时');
 const label=new Element('LABEL',attributes(html,'label'),[new Element('SPAN',{},[selectionText]),input,new Element('OUTPUT',{},[outputText])]);
 const frame=new Element('IFRAME',attributes(html,'iframe'));
 const card=new Element('SECTION',attributes(html,'section'),[label]);
 const root=new Element('DIV',{},[card,frame]);
 return {root,card,label,input,frame,selectionText,outputText};
}

test('preserved native history composes with Core 30 and its canonical identity',()=>{
 const record=restored(30),block=record.blocks[0];
 assert.equal(fixture.observed_reload_value,'25','original reload counterexample is retained');
 assert.equal(block.state.hours,30);assert.equal(block.committed_state.hours,30);
 assert.equal(block.state_revision,1);assert.match(block.html,/value="30" data-gu-slider/);
 for(const field of ['session_id','message_id','stream_message_id','run_id','native_identity'])assert.equal(record[field],saved[field]);
 assert.equal(record.presentation_key,`history:${saved.session_id}:${saved.message_id}`,'U01 presentation stays immutable');
 assert.equal(block.raw_markup,saved.blocks[0].raw_markup);assert.equal(record.content,saved.content);
 assert.equal(block.actions_enabled,true);
});

test('fresh mounted incremental history reads Core without writes or action sends',async()=>{
 const messages=history().messages.map(m=>({...m,id:m.presentation_key}));
 const callbacks=new Map(),calls=[],toasts=[],frames=[];
 const win={requestAnimationFrame:f=>{frames.push(f);return frames.length;},cancelAnimationFrame(){},setTimeout:()=>1,clearTimeout(){}};
 const doc={defaultView:win,addEventListener(){},removeEventListener(){}};
 const values={THREADS:{mimi:messages},guHTML:()=>'',guSrcHTML:()=>'',guPlainText:()=>''};
 const ctx={root:{ownerDocument:doc,querySelectorAll:()=>[]},genuiFlags:{incremental_rendering:true,local_streaming_interaction:true},
  http:async(url,options)=>{calls.push({url,options});return {records:[structuredClone(saved)]};},ui:{toast:m=>toasts.push(m)},
  prototype:{get:k=>values[k],set:(k,v)=>values[k]=v,call:(k,...args)=>values[k]?.(...args)},
  on:(name,fn)=>{callbacks.set(name,fn);return()=>callbacks.delete(name);},emit:(name,p)=>callbacks.get(name)?.(p)};
 const unmount=feature.mount(ctx);
 try {
  await new Promise(resolve=>setImmediate(resolve));
  for(let i=0;frames.length&&i<100;i++)frames.shift()(i*16);
  assert.equal(frames.length,0);
  assert.equal(getRenderer(ctx).snapshot(saved.session_id,saved.message_id).blocks[0].state.hours,30);
  assert.match(messages[0].ui.record.blocks[0].html,/value="30" data-gu-slider/);
  assert.deepEqual(calls,[{url:'/api/features/gu_renderer/blocks?session_id='+saved.session_id,options:undefined}]);
  assert.deepEqual(toasts,[]);
 } finally {unmount();}
});

for(const targetValue of [30,25])test(`interrupted nested Card converges to ${targetValue} with original iframe and selection nodes`,()=>{
 const before=restored(25),after=restored(30),target=targetValue===30?after:before;
 const measuring=guMorphWork(tree(before).root,tree(after).root,{});let steps=0;
 while(!measuring.next().done)steps++;
 for(let cut=1;cut<=steps;cut++) {
  const actual=tree(before),desired=tree(after),iframe=actual.frame,selectedText=actual.selectionText;
  const srcdoc=iframe.getAttribute('srcdoc');
  const patch=guMorphWork(actual.root,desired.root,{});
  for(let i=0;i<cut;i++)patch.next();
  patch.return();
  guMorph(actual.root,tree(target).root,{});
  assert.equal(actual.input.value,String(targetValue),`interrupted at yield ${cut}`);
  assert.equal(actual.input.getAttribute('data-state-revision'),'1');
  assert.equal(actual.input.getAttribute('data-message-id'),saved.message_id);
  assert.equal(actual.card.dataset.renderStamp,tree(target).card.dataset.renderStamp);
  assert.equal(actual.frame,iframe);assert.equal(actual.root.childNodes[1],iframe);
  assert.equal(actual.selectionText,selectedText);assert.equal(actual.label.childNodes[0].childNodes[0],selectedText);
  assert.equal(actual.outputText.data,targetValue+' 小时');
  assert.equal(iframe.getAttribute('srcdoc'),srcdoc);
  const repeated={};guMorph(actual.root,tree(target).root,repeated);assert.deepEqual(repeated,{});
 }
});
