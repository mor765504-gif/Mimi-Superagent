import { createActionController, plainBlock, resizeApp } from './actions.js';

const instances=new WeakMap();
function message(ctx,payload) {
 const d=payload.dataset||payload.element?.dataset||{},id=d.messageId||d.mid||payload.id;
 const threads=ctx.prototype.get('THREADS')||{};
 const messages=d.sessionId?Object.values(threads).flat():(threads[ctx.prototype.get('view')]||[]);
 const list=messages.filter(m=>(m.message_id||m.id)===id && (!d.sessionId||m.session_id===d.sessionId));
 if(list.length!==1) throw new Error('原始消息不存在或身份不明确');
 return list[0];
}
function recordText(record) {return [record.text||'',...record.blocks.map(plainBlock)].filter(Boolean).join('\n\n')}
function currentRecord(ctx,sid,mid) {
 const m=Object.values(ctx.prototype.get('THREADS')||{}).flat().find(m=>m.session_id===sid&&(m.message_id||m.id)===mid);
 return m?.ui?.blocks?{...m.ui.record,text:m.text||'',blocks:m.ui.blocks}:null;
}
function state(ctx){const value=instances.get(ctx);if(!value)throw new Error('UI 动作尚未挂载');return value}
export default {
 id:'gu_actions',
 mount(ctx) {
  const getRecord=(sid,mid)=>currentRecord(ctx,sid,mid);
  const getBlock=(sid,mid,bid)=>getRecord(sid,mid)?.blocks.find(b=>b.block_id===bid);
  const controller=createActionController({getBlock,
   authorize:sid=>ctx.auth.authenticated===true && !!ctx.auth.principal && (ctx.auth.allowed_sessions||[]).includes(sid),
   submit:body=>ctx.http('/api/features/gu_actions/turns',{method:'POST',body}).then(receipt=>{
    ctx.emit('genui:action-receipt',receipt);
    if(receipt.status==='accepted') ctx.emit('chat:refresh',{session_id:body.session_id,receipt});
    return receipt;
   }),
   lookup:body=>ctx.http('/api/features/gu_actions/status',{method:'POST',body}),
   writeText:text=>navigator.clipboard.writeText(text),notify:text=>ctx.ui.toast(text),
  });
  instances.set(ctx,{controller,getRecord,queues:new Map()});
  // Keep the existing plain-text/source tabs, but project actual commands and values.
  const originalPlain=ctx.prototype.get('guPlainText'), originalSrc=ctx.prototype.get('guSrcHTML');
  ctx.prototype.set('guPlainText',m=>{
   const record=getRecord(m.session_id,m.message_id||m.id);
   return record?recordText(record):originalPlain(m);
  });
  // U13 builds its source tab from block.plain_text; avoid changing its state authority.
  ctx.prototype.set('guSrcHTML',m=>{
   if(!m.ui?.blocks||m.ui.tab!=='plain') return originalSrc(m);
   const blocks=m.ui.blocks;m.ui.blocks=blocks.map(b=>({...b,plain_text:plainBlock(b)}));
   try{return originalSrc(m)}finally{m.ui.blocks=blocks}
  });
  // U13's DOM morph preserves iframe browsing contexts. Cache accepted measured
  // heights on nodes and restore after thread/control patches; no srcdoc rewrites.
  const heights=new WeakMap();
  const resize=event=>{if(resizeApp(event,ctx.root)){const f=[...ctx.root.querySelectorAll('iframe.gu-app')].find(f=>f.contentWindow===event.source);heights.set(f,f.style.height)}};
  const restore=()=>{for(const f of ctx.root.querySelectorAll('iframe.gu-app'))if(heights.has(f))f.style.height=heights.get(f)};
  const off=[ctx.on('genui:message',restore),ctx.on('shell:render-thread',restore)];
  globalThis.addEventListener?.('message',resize);
  return ()=>{off.forEach(fn=>fn());globalThis.removeEventListener?.('message',resize);ctx.prototype.set('guPlainText',originalPlain);ctx.prototype.set('guSrcHTML',originalSrc);instances.delete(ctx)};
 },
 actions:{
  'gu-btn':async(payload,ctx)=>{
   const value=state(ctx),d=payload.dataset||payload.element?.dataset||{};
   const q=value.queues.get(JSON.stringify([d.sessionId,d.messageId,d.blockId]));
   if(q){await q;const b=value.getRecord(d.sessionId,d.messageId)?.blocks.find(b=>b.block_id===d.blockId);payload={...payload,dataset:{...d,stateRevision:String(b?.state_revision)}}}
   const receipt=await value.controller.click(payload);
   if(receipt?.status==='copied')ctx.emit('genui:action-receipt',receipt);
   if(['unknown','sending','pending','not_found'].includes(receipt?.status))ctx.ui.toast('发送结果尚未确认，请核对原会话历史；不会自动重发');
   return receipt;
  },
  'gu-pick':(p,c)=>control(p,c),
  'gu-tick':(p,c)=>control(p,c),
  'gu:slider':(p,c)=>control(p,c),
  'm-copy':async(payload,ctx)=>{
   const m=message(ctx,payload),record=state(ctx).getRecord(m.session_id,m.message_id||m.id);
   try{await navigator.clipboard.writeText(record?recordText(record):m.text||'');ctx.ui.toast('已复制');return {status:'copied'}}
   catch(error){ctx.ui.toast('复制失败：'+error.message);throw error}
  },
 },
};
function control(payload,ctx) {
 const value=state(ctx),d={...(payload.dataset||payload.element?.dataset||{})},key=JSON.stringify([d.sessionId,d.messageId,d.blockId]);
 if(!ctx.auth.authenticated || !(ctx.auth.allowed_sessions||[]).includes(d.sessionId))return Promise.reject(new Error('当前身份无权修改此会话'));
 const previous=value.queues.get(key);
 // Each input event persists its captured value, using the latest acknowledged revision.
 const pending=(previous||Promise.resolve()).then(()=>{
  const b=value.getRecord(d.sessionId,d.messageId)?.blocks.find(b=>b.block_id===d.blockId);
  if(!b)throw new Error('原始 UI 块不存在');
  const controlValue=d.act==='gu-tick'?Number(d.i):payload.value??d.v;
  return ctx.http('/api/features/gu_renderer/state',{method:'PUT',body:{session_id:b.session_id,message_id:b.message_id,block_id:b.block_id,name:d.name,value:controlValue,expected_version:b.state_revision}}).then(async saved=>{
   if(!saved.record)throw new Error('Core 未返回控件状态记录');
   await ctx.dispatch('genui:restore',saved.record);return saved;
  });
 });
 value.queues.set(key,pending);
 pending.finally(()=>{if(value.queues.get(key)===pending)value.queues.delete(key)}).catch(()=>{});
 return pending;
}
