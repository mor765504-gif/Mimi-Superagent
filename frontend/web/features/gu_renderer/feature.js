import { createBlockStore } from '../../shared/genui-state.js';
import { guMorph, esc } from '../../shared/genui/renderer.js';
import {translator} from '../../shared/i18n.js';

const copy={src:['秘秘写的','Mimi’s source'],plain:['企业微信里','Plain text'],diag:['诊断','Diagnostics']};

const instances=new WeakMap();
const same=(b,d)=>b.session_id===d.sessionId && b.message_id===d.messageId && b.block_id===d.blockId;
export function blockHTML(b) {
 return `<div data-k="${encodeURIComponent(JSON.stringify([b.presentation_key||[b.session_id,b.message_id],b.block_id]))}" data-gu-block="${encodeURIComponent(JSON.stringify([b.presentation_key||[b.session_id,b.message_id],b.block_id]))}" data-status="${esc(b.status)}">${b.html}</div>`;
}
export function getRenderer(ctx) { return instances.get(ctx.root); }
export function restoreNativeHistory(store,history) {
 for(const m of history.messages||[]) {
  const sid=m.session_id||history.session_id,mid=m.message_id??m.stream_message_id;
  if(m.role!=='assistant'||typeof m.content!=='string'||mid==null)continue;
  store.restore({session_id:sid,message_id:m.message_id??null,stream_message_id:m.stream_message_id,
   origin_session_id:history.origin_session_id||m.origin_session_id||sid,run_id:m.run_id||null,
   native_identity:m.native_identity,presentation_key:m.presentation_key||m.local_key,
   content:m.content,blocks:[],final_received:true,terminal:null,failure:null},{provenance:'native-history'});
 }
}
export default {
 id:'gu_renderer',
 mount(ctx) {
  const doc=ctx.root.ownerDocument, t=translator(copy,doc);
  const originals={};
  let disposed=false;
  const store=createBlockStore({onChange:record=>{
    project(record);
    ctx.emit('genui:message',record);
  }});
  instances.set(ctx.root,store);
  store.persistControl=payload=>persistControl(payload,ctx);
  store.reconcileControl=restoreControl;
  async function restoreControl(record) {
    // Browser events are locators, never proof of Core identity or run success.
    const sid=record?.session_id,mid=record?.message_id;
    if(typeof sid!=='string'||mid==null||mid==='')throw new Error('UI state identity required');
    const prior=store.snapshot(sid,mid);
    if(prior?.native_identity!=='verified'||prior.message_id!==String(mid))throw new Error('Canonical UI state identity required');
    const {record:canonical}=await ctx.http('/api/features/gu_renderer/blocks?session_id='+encodeURIComponent(sid)+'&message_id='+encodeURIComponent(mid));
    if(disposed)throw new Error('UI renderer unmounted');
    if(!canonical||canonical.session_id!==sid||String(canonical.message_id)!==prior.message_id||canonical.run_id!==prior.run_id)
      throw new Error('Core UI state identity mismatch');
    return store.restore(canonical,{provenance:'core'});
  }
  let projecting=false;
  function project(record,redraw=true) {
    const threads=ctx.prototype.get('THREADS');
    // U01 owns message insertion and session/view mapping; never create a parallel chat store.
    const messages=Object.values(threads).flat();
    const m=messages.find(m=>m.session_id===record.session_id && ((record.message_id!=null&&m.message_id!=null&&String(m.message_id)===record.message_id) || (record.stream_message_id!=null&&m.stream_message_id===record.stream_message_id) || m.local_key===record.presentation_key || m.presentation_key===record.presentation_key));
    if(!m) return;
    m.text=record.text; m.ui={...(m.ui||{}),record,blocks:record.blocks,src:record.blocks.map(b=>b.raw_markup).join('\n'),
      S:record.blocks[0]?.state||{__cl:{}},done:record.blocks.length>0&&record.blocks.every(b=>b.actions_enabled),
      diag:record.blocks.flatMap(b=>b.diagnostics),acts:record.blocks[0]?.actions||{}};
    const current=threads[ctx.prototype.get('view')]||[];
    if(redraw&&current.includes(m)&&!projecting) {projecting=true;try{ctx.prototype.call('renderThread')}finally{projecting=false}}
  }
  originals.guHTML=ctx.prototype.get('guHTML');
  ctx.prototype.set('guHTML',m=>m.ui?.blocks?m.ui.blocks.map(blockHTML).join(''):originals.guHTML(m));
  // Existing source/diagnostic tabs stay native; show a selected block's exact raw data.
  originals.guSrcHTML=ctx.prototype.get('guSrcHTML');
  ctx.prototype.set('guSrcHTML',m=>{
    if(!m.ui?.blocks) return originals.guSrcHTML(m);
    const tab=m.ui.tab||'src';
    const body=m.ui.blocks.map(b=>tab==='plain'?b.plain_text:tab==='diag'?b.diagnostics.join('\n'):b.raw_markup).join('\n');
    return `<div class="gu-src"><div class="gu-tabs" role="tablist">${['src','plain','diag'].map(v=>`<button type="button" role="tab" data-act="gu-tab" data-mid="${esc(m.id)}" data-session-id="${esc(m.session_id)}" data-message-id="${esc(m.message_id||m.id)}" data-v="${v}" aria-selected="${tab===v}">${t(v)}</button>`).join('')}</div><pre>${esc(body)}</pre></div>`;
  });
  // Keep the native HTML producer; intercept its thread assignment and use its native DOM patch.
  // Ordinary message/control redraws retain existing iframe nodes and browsing contexts.
  originals.renderThread=ctx.prototype.get('renderThread');
  ctx.prototype.set('renderThread',(...args)=>{
    const thread=ctx.prototype.get('thread');
    const descriptor=Object.getOwnPropertyDescriptor(Element.prototype,'innerHTML');
    const ownDescriptor=Object.getOwnPropertyDescriptor(thread,'innerHTML');
    Object.defineProperty(thread,'innerHTML',{configurable:true,get(){return descriptor.get.call(this)},set(html){
      const tmp=this.cloneNode(false);descriptor.set.call(tmp,html);
      guMorph(this,tmp,{create:0,set:0,place:0,remove:0});
    }});
    try{return originals.renderThread(...args)}finally{if(ownDescriptor)Object.defineProperty(thread,'innerHTML',ownDescriptor);else delete thread.innerHTML}
  });
  const off=[ctx.on('chat:event',e=>store.consume(e)),ctx.on('chat:identity',p=>store.bindIdentity(p)),ctx.on('chat:projection',()=>{for(const r of store.all())project(r,false)}),ctx.on('chat:history',history=>{
    // Historical native text proves no run outcome. Restore trusted persisted blocks separately.
    restoreNativeHistory(store,history);
    if(history.session_id) void ctx.http('/api/features/gu_renderer/blocks?session_id='+encodeURIComponent(history.session_id))
      .then(({records})=>{for(const record of records||[])store.restore(record,{provenance:'core'})})
      .catch(error=>ctx.ui.toast('UI 历史恢复失败：'+error.message));
  }),ctx.on('genui:restore',record=>restoreControl(record).catch(error=>{if(!disposed)ctx.ui.toast('UI 状态恢复失败：'+error.message)})),ctx.on('shell:view',()=>{for(const r of store.all())project(r)})];
  // U01 mounts first and may have loaded history before this subscriber existed.
  const initial=Object.values(ctx.prototype.get('THREADS')).flat();
  const sessions=new Set();
  for(const m of initial) {
    if(!m.session_id||m.role!=='assistant')continue;
    restoreNativeHistory(store,{session_id:m.session_id,messages:[{...m,content:m.content??m.text}]});
    sessions.add(m.session_id);
  }
  for(const sid of sessions) void ctx.http('/api/features/gu_renderer/blocks?session_id='+encodeURIComponent(sid))
    .then(({records})=>{for(const record of records||[])store.restore(record,{provenance:'core'})})
    .catch(error=>ctx.ui.toast('UI 历史恢复失败：'+error.message));
  // U14 consumes this exact store and its revision-bound actions; no second catalog/state copy.
  ctx.emit('genui:ready',{store});
  const onLanguage=()=>{for(const button of ctx.root.querySelectorAll('.gu-tabs [data-act="gu-tab"]')) if(copy[button.dataset.v])button.textContent=t(button.dataset.v)};
  doc?.addEventListener?.('mimi:language',onLanguage);
  return ()=>{disposed=true;doc?.removeEventListener?.('mimi:language',onLanguage);off.forEach(fn=>fn());for(const [name,fn]of Object.entries(originals))ctx.prototype.set(name,fn);instances.delete(ctx.root)};
 },
 actions:{
  // Await this dispatch before a producer releases its control/action queue.
  'genui:restore':(record,ctx)=>{
    const store=instances.get(ctx.root);
    if(!store)throw new Error('UI renderer not mounted');
    return store.reconcileControl(record);
  },
  'gu-tab':(payload,ctx)=>{
    const d=payload.dataset||payload.element?.dataset||{}, mid=d.messageId||d.mid;
    const m=Object.values(ctx.prototype.get('THREADS')).flat().find(m=>(m.message_id||m.id)===mid&&(!d.sessionId||m.session_id===d.sessionId));
    if(!m?.ui)throw new Error('UI message not found');
    m.ui.tab=d.v||payload.value;ctx.prototype.call('renderThread');
  },
 }
};
export async function persistControl(payload,ctx) {
 const store=instances.get(ctx.root),d=payload.dataset||payload.element?.dataset||{};
 const b=store?.snapshot(d.sessionId,d.messageId)?.blocks.find(b=>same(b,d));
 if(!b)throw new Error('UI block not found');
 if(b.native_identity!=='verified'||!b.actions_enabled||!b.message_id)throw new Error('Canonical native identity and complete UI block required');
 const value=d.act==='gu-tick'?Number(d.i):payload.value??d.v;
 // State is persisted by Core first; local success is never invented on a failed adapter call.
 const saved=await ctx.http('/api/features/gu_renderer/state',{method:'PUT',body:{session_id:b.session_id,message_id:b.message_id,block_id:b.block_id,
   name:d.name,value,expected_version:Number(d.stateRevision)}});
 if(!saved.record)throw new Error('Core returned no UI state record');
 store.restore(saved.record,{provenance:'core'});
 return saved;
}
