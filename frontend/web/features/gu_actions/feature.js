import { createActionController, createControlQueue, buildControlRequestKey, enabled, recordText, plainBlock, resizeApp } from './actions.js';
import {esc} from '../../shared/genui/renderer.js';
import {getRenderer} from '../gu_renderer/feature.js';
import {
 buildTurnContext,
 classifyTurnContextError,
 isTurnContextError,
 resolveControlPort,
 snapshotTurnContext,
} from '../../shared/chat/turn-context.js';

const instances=new WeakMap();
function message(ctx,payload) {
 const d=payload.dataset||payload.element?.dataset||{},id=d.messageId||d.mid||payload.id;
 const threads=ctx.prototype.get('THREADS')||{};
 const messages=d.sessionId?Object.values(threads).flat():(threads[ctx.prototype.get('view')]||[]);
 const list=messages.filter(m=>(m.message_id||m.id)===id && (!d.sessionId||m.session_id===d.sessionId));
 if(list.length!==1) throw new Error('原始消息不存在或身份不明确');
 return list[0];
}
function currentRecord(ctx,sid,mid) {
 const m=Object.values(ctx.prototype.get('THREADS')||{}).flat().find(m=>m.session_id===sid&&(m.message_id||m.id)===mid);
 return m?.ui?.blocks?{...m.ui.record,text:m.text||'',blocks:m.ui.blocks}:null;
}
function state(ctx){const value=instances.get(ctx);if(!value)throw new Error('UI 动作尚未挂载');return value}
export default {
 id:'gu_actions',
 mount(ctx) {
  const store=getRenderer(ctx);
  const getRecord=(sid,mid)=>store?store.snapshot(sid,mid):currentRecord(ctx,sid,mid);
  const getBlock=(sid,mid,bid)=>getRecord(sid,mid)?.blocks.find(b=>b.block_id===bid);
  const value={controller:null,store,getRecord,queues:new Map(),ready:new Set(),intents:new Map(),cancellers:new Map(),controlReceipts:new Map(),feedbackNotesSent:new Set(),turnContexts:new Map(),actionReceipts:new Map(),statusLookups:new Map(),restoredSessions:new Set(),epoch:0,disposed:false};
  const enrichTurnEnvelope=body=>{
   if(!body||typeof body!=='object')return body;
   const cached=body.request_key?value.turnContexts.get(body.request_key):null;
   if(cached)return {...body,turn_context:structuredClone(cached)};
   const port=resolveControlPort(ctx,value.store);
   const bs=port?.getBlockState?.(body.message_id,body.block_id,{session_id:body.session_id});
   const b=getBlock(body.session_id,body.message_id,body.block_id);
   const confirmed=bs?.confirmed_state??b?.committed_state??b?.state??{};
   const record=getRecord(body.session_id,body.message_id);
   const tc=snapshotTurnContext({
    schema_version:'v17m-turn-context/1',
    mode:'normal',
    origin:{
     session_id:body.session_id,
     message_id:String(body.message_id),
     block_id:String(body.block_id),
     expected_state_revision:Number(body.state_revision??bs?.state_revision??0),
     ...(Number.isInteger(record?.content_generation)?{content_generation:record.content_generation}:{}),
     request_key:String(body.request_key),
    },
    objects:[{kind:'control_state',ref_id:`${body.message_id}:${body.block_id}`,version:String(body.state_revision??bs?.state_revision??0)}],
    confirmed_state:structuredClone(confirmed),
    draft_state:null,
   });
   if(body.request_key)value.turnContexts.set(body.request_key,tc);
   return {...body,turn_context:structuredClone(tc)};
  };
  const controller=createActionController({getBlock,
   authorize:sid=>ctx.auth.authenticated===true && !!ctx.auth.principal && (ctx.auth.allowed_sessions||[]).includes(sid),
   submit:body=>ctx.http('/api/features/gu_actions/turns',{method:'POST',body:enrichTurnEnvelope(body)}).then(receipt=>{
    ctx.emit('genui:action-receipt',receipt);
    if(receipt.status==='accepted') ctx.emit('chat:refresh',{session_id:body.session_id,receipt});
    return receipt;
   },error=>{
    if(isTurnContextError(error)||error?.status===403||error?.status===409){
     const classified=classifyTurnContextError(error,ctx.root?.ownerDocument);
     ctx.ui?.toast?.(classified.message);
     ctx.emit?.('chat:turn-context-error',{session_id:body?.session_id||null,error:classified});
    }
    throw error;
   }),
   lookup:body=>ctx.http('/api/features/gu_actions/status',{method:'POST',body:enrichTurnEnvelope(body)}),
   writeText:text=>navigator.clipboard.writeText(text),notify:text=>ctx.ui.toast(text),
  });
  value.controller=controller;
  instances.set(ctx,value);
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
   try{const html=originalSrc(m),record=getRecord(m.session_id,m.message_id||m.id);return record?html.replace(/<pre>[\s\S]*?<\/pre>/,()=>`<pre>${esc(recordText(record))}</pre>`):html}finally{m.ui.blocks=blocks}
  });
  // U13's DOM morph preserves iframe browsing contexts. Cache accepted measured
  // heights on nodes and restore after thread/control patches; no srcdoc rewrites.
  const heights=new WeakMap();
  const isEnglish=()=>ctx.root?.ownerDocument?.documentElement?.lang?.startsWith('en');
  const receiptKey=(sid,mid,bid,k,rev)=>JSON.stringify([String(sid||''),String(mid||''),String(bid||''),String(k||''),Number(rev??0)]);
  const badgeMeta=status=>{
   const en=isEnglish();
   if(status==='accepted')return {tone:'ok',label:en?'Completed':'已执行'};
   if(status==='copied')return {tone:'ok',label:en?'Copied':'已复制'};
   if(status==='sending'||status==='unknown')return {tone:'unverified',label:en?'Pending check':'待核实'};
   return null;
  };
  const recordActionReceipt=receipt=>{
   if(!receipt||typeof receipt!=='object'||!receipt.status||receipt.status==='not_found')return;
   if(receipt.session_id&&receipt.message_id!=null&&receipt.block_id&&receipt.action_key!=null){
    value.actionReceipts.set(receiptKey(receipt.session_id,receipt.message_id,receipt.block_id,receipt.action_key,receipt.state_revision),receipt);
   }
  };
  const applyActionBadges=()=>{
   const buttons=ctx.root?.querySelectorAll?.('[data-act="gu-btn"]');
   if(!buttons)return;
   const doc=ctx.root?.ownerDocument||globalThis.document;
   for(const btn of buttons){
    const d=btn.dataset||{};
    const key=receiptKey(d.sessionId,d.messageId||d.mid,d.blockId,d.k,d.stateRevision);
    const receipt=value.actionReceipts.get(key);
    const meta=receipt?badgeMeta(receipt.status):null;
    if(!meta)continue;
    btn.dataset.actionStatus=receipt.status;
    const parent=btn.parentElement;
    if(!parent||!doc?.createElement)continue;
    let badge=[...(parent.children||[])].find(el=>el?.getAttribute?.('data-gu-action-badge')==='true'&&el?.getAttribute?.('data-for-action-key')===String(d.k||''));
    if(!badge){
     badge=doc.createElement('span');
     badge.className='gu-badge gu-action-badge';
     badge.setAttribute('data-gu-action-badge','true');
     badge.setAttribute('data-for-action-key',String(d.k||''));
     if(typeof parent.insertBefore==='function')parent.insertBefore(badge,btn.nextSibling||null);
     else parent.append?.(badge);
    }
    badge.setAttribute('data-action-status',receipt.status);
    badge.setAttribute('data-tone',meta.tone);
    badge.textContent=meta.label;
   }
  };
  const preloadBlockAction=(sid,mid,bid,rev,actionKey)=>{
   if(value.disposed||!sid||mid==null||!bid||!actionKey||!allowed(ctx,sid))return;
   const stateRev=Number(rev??0);
   if(!Number.isSafeInteger(stateRev)||stateRev<0)return;
   const lookupKey=receiptKey(sid,mid,bid,actionKey,stateRev);
   if(value.actionReceipts.has(lookupKey)||value.statusLookups.has(lookupKey))return;
   const epoch=value.epoch;
   value.statusLookups.set(lookupKey,epoch);
   const reqKey=JSON.stringify([sid,String(mid),bid,stateRev,actionKey,'turn']);
   void Promise.resolve(ctx.http('/api/features/gu_actions/status',{
    method:'POST',
    body:{kind:'turn',session_id:sid,message_id:String(mid),block_id:bid,state_revision:stateRev,action_key:actionKey,request_key:reqKey},
   })).then(receipt=>{
    if(value.disposed||value.epoch!==epoch)return;
    if(receipt&&typeof receipt==='object'&&receipt.status&&receipt.status!=='not_found'){
     const full={kind:'turn',session_id:sid,message_id:String(mid),block_id:bid,state_revision:stateRev,action_key:actionKey,request_key:reqKey,...receipt};
     recordActionReceipt(full);
     ctx.emit?.('genui:action-receipt',full);
     applyActionBadges();
    }
   }).catch(()=>{});
  };
  const preloadRecordStatuses=record=>{
   if(!record||value.disposed)return;
   for(const b of record.blocks||[]){
    if(!enabled(b)||!b.message_id||!b.session_id)continue;
    for(const [actionKey,action] of Object.entries(b.actions||{})){
     if(!action||action.turn==null||action.copy!=null)continue;
     preloadBlockAction(b.session_id,b.message_id,b.block_id,b.state_revision,actionKey);
    }
   }
  };
  const onHistoryRestore=history=>{
   const sid=history?.session_id||history?.messages?.[0]?.session_id;
   if(!sid||!allowed(ctx,sid))return;
   value.restoredSessions.add(sid);
   if(typeof store?.all==='function'){
    for(const rec of store.all())if(rec?.session_id===sid)preloadRecordStatuses(rec);
   }
   for(const m of history?.messages||[]){
    const blocks=m?.ui?.blocks||m?.blocks||m?.ui?.record?.blocks;
    if(Array.isArray(blocks))preloadRecordStatuses({session_id:m.session_id||sid,blocks});
   }
   for(const btn of ctx.root?.querySelectorAll?.('[data-act="gu-btn"]')||[]){
    const d=btn.dataset||{};
    if((d.sessionId||sid)===sid&&(d.messageId||d.mid)&&d.blockId&&d.k)preloadBlockAction(sid,d.messageId||d.mid,d.blockId,d.stateRevision??0,d.k);
   }
   applyActionBadges();
  };
  const resize=event=>{if(resizeApp(event,ctx.root)){const f=[...ctx.root.querySelectorAll('iframe.gu-app')].find(f=>f.contentWindow===event.source);heights.set(f,f.style.height)}};
  const restore=()=>{for(const f of ctx.root.querySelectorAll('iframe.gu-app'))if(heights.has(f))f.style.height=heights.get(f);applyActionBadges();};
  const retire=()=>{value.epoch++;for(const cancel of value.cancellers.values())cancel(Object.assign(Error('UI 身份已变化'),{code:'AUTH_RETIRED'}));value.cancellers.clear();for(const q of value.queues.values())q.queue.dispose();value.queues.clear();value.ready.clear();value.controlReceipts.clear();value.feedbackNotesSent.clear();value.turnContexts.clear();value.actionReceipts.clear();value.statusLookups.clear();value.restoredSessions.clear();};
  const migrate=record=>{
   if(record?.session_id&&value.restoredSessions.has(record.session_id))preloadRecordStatuses(record);
   if(!draftEnabled(ctx,store))return;
   for(const b of record.blocks||[]){
    const d={sessionId:record.session_id,messageId:record.message_id,blockId:b.block_id},key=queueKey(d);
    if(!enabled(b)){value.ready.delete(key);continue}
    if(value.ready.has(key))continue;value.ready.add(key);
    const capture=store.captureDraft(d.sessionId,d.messageId,d.blockId);
    try{persistDrafts(value,ctx,d,capture)}catch(error){ctx.ui.toast(error.message)}
   }
  };
  const onActionReceipt=receipt=>{recordActionReceipt(receipt);applyActionBadges();};
  const off=[ctx.on('chat:history',onHistoryRestore),ctx.on('genui:action-receipt',onActionReceipt),ctx.on('genui:message',restore),ctx.on('genui:message',migrate),ctx.on('shell:render-thread',restore),ctx.on('auth:stale',retire),ctx.on('auth:retired',retire)];
  const finishSlider=event=>{const element=event.target?.closest?.('[data-gu-slider]');if(!element)return;const d=element.dataset;const q=value.queues.get(queueKey(d));if(q)void q.queue.flush().catch(error=>ctx.ui.toast(error.message))};
  ctx.root.addEventListener?.('change',finishSlider);ctx.root.addEventListener?.('pointerup',finishSlider);
  globalThis.addEventListener?.('message',resize);
  return ()=>{value.disposed=true;retire();ctx.root.removeEventListener?.('change',finishSlider);ctx.root.removeEventListener?.('pointerup',finishSlider);off.forEach(fn=>fn());globalThis.removeEventListener?.('message',resize);ctx.prototype.set('guPlainText',originalPlain);ctx.prototype.set('guSrcHTML',originalSrc);instances.delete(ctx)};
 },
 actions:{
  'gu-btn':(payload,ctx)=>click(payload,ctx),
  'gu-pick':(p,c)=>control(p,c,'gu-pick'),
  'gu-tick':(p,c)=>control(p,c,'gu-tick'),
  'gu:slider':(p,c)=>control(p,c,'gu:slider'),
  'm-copy':async(payload,ctx)=>{
   const d=payload.dataset||payload.element?.dataset||{};
   if(d.sessionId&&!allowed(ctx,d.sessionId))throw Error('当前身份无权操作此会话');
   const m=message(ctx,payload);
   if(!allowed(ctx,m.session_id))throw Error('当前身份无权操作此会话');
   const record=state(ctx).getRecord(m.session_id,m.message_id||m.id);
   try{await navigator.clipboard.writeText(record?recordText(record):m.text||'');ctx.ui.toast('已复制');return {status:'copied',session_id:m.session_id,message_id:m.message_id||m.id}}
   catch(error){ctx.ui.toast('复制失败：'+error.message);throw error}
  },
 },
};
const queueKey=d=>JSON.stringify([d.sessionId,d.messageId,d.blockId]);
const allowed=(ctx,sid)=>ctx.auth.authenticated===true && !!ctx.auth.principal && (ctx.auth.allowed_sessions||[]).includes(sid);
function block(value,d) {return value.getRecord(d.sessionId,d.messageId)?.blocks.find(b=>b.block_id===d.blockId)}
function ensureLive(value,ctx,d,epoch) {
 if(value.disposed||value.epoch!==epoch||!allowed(ctx,d.sessionId))throw Error('UI 身份已变化，请重新操作');
}
function draftEnabled(ctx,store) {
 return ctx.genuiFlags?.incremental_rendering===true && ctx.genuiFlags?.local_streaming_interaction===true && typeof store?.editControl==='function';
}
function lane(value,ctx,d) {
 const key=queueKey(d);
 if(value.queues.has(key))return value.queues.get(key);
 const entry={revision:block(value,d)?.state_revision,edit:0,scheduled:new Map()};
 entry.queue=createControlQueue({write:async target=>{
  const epoch=value.epoch;ensureLive(value,ctx,d,epoch);
  const b=block(value,d);
  if(!enabled(b)||!b.message_id)throw Error('Core 尚未确认此 UI 块');
  if(b.state_revision!==entry.revision)throw Error('控件版本已变化，请先核对 Core 状态');
  if(target.capture && !value.store.draftBarrierValid(d.sessionId,d.messageId,d.blockId,target.capture)) {
   // A newer field edit is valid for the queue, but a changed semantic descriptor is not.
   const view=value.store.controlView(d.sessionId,d.messageId,d.blockId);
   if(view.content_generation!==target.capture.content_generation)throw Error('正文已变化，请重新编辑');
   const current=value.store.captureDraft(d.sessionId,d.messageId,d.blockId);
   const old=target.capture.edits.find(e=>e.name===target.name),now=current.edits.find(e=>e.name===target.name);
   if(!old||!now||JSON.stringify(old.descriptor)!==JSON.stringify(now.descriptor))throw Error('控件语义已变化');
  }
  const baseRevision=entry.revision;
  let targets;
  if(target.checklist) {
   targets=target.checklist.map((checked,index)=>({index,checked})).filter(t=>b.committed_state?.__cl?.[target.name]?.[t.index]!==t.checked);
  } else if(target.act==='gu-pick'||target.act==='gu:slider') {
   const cmpVal=target.act==='gu:slider'?Number(target.value):target.value;
   const already=b.committed_state && Object.prototype.hasOwnProperty.call(b.committed_state,target.name) && b.committed_state[target.name]===cmpVal;
   targets=already?[]:[target.value];
  } else {
   targets=[target.value];
  }
  const reqKey=target.requestKey||buildControlRequestKey({
   session_id:b.session_id,
   message_id:b.message_id,
   block_id:b.block_id,
   state_revision:baseRevision,
   act:target.act||'',
   name:target.name,
   value:target.checklist??(target.act==='gu:slider'?Number(target.value):target.value),
  });
  let saved={record:value.getRecord(d.sessionId,d.messageId)};
  if(targets.length===0) {
   if(target.capture) {
    const record=value.getRecord(d.sessionId,b.message_id);
    const committed={...record,blocks:record.blocks.map(item=>({...item,state:item.committed_state||item.state}))};
    value.store.ackDraft(d.sessionId,b.message_id,d.blockId,{...target.capture,edits:target.capture.edits.filter(edit=>edit.name===target.name)},committed);
   }
   const unchangedReceipt={...saved,status:'unchanged',idempotent:true,session_id:b.session_id,message_id:String(b.message_id),block_id:b.block_id,state_revision:entry.revision,name:target.name,act:target.act||'',request_key:reqKey};
   if(target.targetSig) value.controlReceipts.set(reqKey,{sig:target.targetSig,receipt:unchangedReceipt});
   return unchangedReceipt;
  }
  for(const wireValue of targets) {
   const expected=entry.revision;
   try {
    saved=await ctx.http('/api/features/gu_renderer/state',{method:'PUT',body:{session_id:b.session_id,message_id:b.message_id,block_id:b.block_id,name:target.name,value:wireValue,expected_version:expected}});
    ensureLive(value,ctx,d,epoch);
    if(!saved.record)throw Error('Core 未返回控件状态记录');
   } catch(error) {
    // A read establishes current state only, never a receipt for an unknown PUT.
    if(!error.status||error.status===409||error.status>=500) {
     try {await ctx.dispatch('genui:restore',{session_id:b.session_id,message_id:b.message_id})}catch{}
    }
    ctx.ui.toast(error.status===409?'控件写入冲突，请核对后重新编辑':'控件写入未确认，请核对后重新编辑');
    throw error;
   }
   await ctx.dispatch('genui:restore',{session_id:b.session_id,message_id:b.message_id});
   ensureLive(value,ctx,d,epoch);
   const confirmed=block(value,d);
   if(!enabled(confirmed)||confirmed.state_revision!==expected+1)throw Error('Core 状态版本发生外部变化');
   const written=saved.record.blocks?.find(item=>item.block_id===b.block_id);
   if(written?.state_revision!==expected+1 || JSON.stringify(written.state)!==JSON.stringify(confirmed.committed_state||confirmed.state))throw Error('Core 读回与已知写入不一致');
   entry.revision=confirmed.state_revision;
  }
  if(target.capture) {
   const record=value.getRecord(d.sessionId,b.message_id);
   const committed={...record,blocks:record.blocks.map(item=>({...item,state:item.committed_state||item.state}))};
   value.store.ackDraft(d.sessionId,b.message_id,d.blockId,{...target.capture,edits:target.capture.edits.filter(edit=>edit.name===target.name)},committed);
  }
  const finalVal=target.checklist??(target.act==='gu:slider'?Number(target.value):target.value);
  const enriched={...saved,session_id:b.session_id,message_id:String(b.message_id),block_id:b.block_id,state_revision:entry.revision,name:target.name,act:target.act||'',request_key:reqKey};
  if(target.targetSig) value.controlReceipts.set(reqKey,{sig:target.targetSig,receipt:enriched});
  ctx.emit?.('genui:control-receipt',{session_id:b.session_id,message_id:String(b.message_id),block_id:b.block_id,state_revision:entry.revision,name:target.name,act:target.act||'',value:finalVal,request_key:reqKey});
  const fbKey=JSON.stringify([b.session_id,reqKey]);
  if(!value.feedbackNotesSent.has(fbKey)) {
   value.feedbackNotesSent.add(fbKey);
   ctx.emit?.('chat:feedback-note',{
    session_id:b.session_id,
    message_id:String(b.message_id),
    block_id:b.block_id,
    request_key:reqKey,
    summary:`${target.name}=${JSON.stringify(finalVal)} (rev ${entry.revision})`,
   });
  }
  return enriched;
 }});
 value.queues.set(key,entry);return entry;
}
async function control(payload,ctx,action) {
 const value=state(ctx),d={...(payload.dataset||payload.element?.dataset||{}),act:action};
 if(!allowed(ctx,d.sessionId))throw Error('当前身份无权修改此会话');
 const store=value.store,local=draftEnabled(ctx,store);
 const locator=d.messageId||d.presentationKey||d.streamMessageId||d.mid;d.messageId=locator;
 const epoch=value.epoch,record=value.getRecord(d.sessionId,locator);
 if(record&&record.session_id&&record.session_id!==d.sessionId)throw Error('当前身份无权修改此会话');
 const generation=record?.content_generation;
 if(d.contentGeneration!=null && (d.contentGeneration===''||!Number.isSafeInteger(Number(d.contentGeneration))||Number(d.contentGeneration)!==generation))throw Error('控件内容代次已变化，请重新操作');
 let target=payload.value??d.v;
 if(d.act==='gu-tick') {
  if(local) {
   const view=store.controlView(d.sessionId,locator,d.blockId);
   const current=view.draft_state?.[d.name]??view.committed_state?.__cl?.[d.name];
   target={index:Number(d.i),checked:!current?.[Number(d.i)]};
  } else target=Number(d.i);
 }
 const explicitReqKey=typeof payload.request_key==='string'&&payload.request_key.trim()?payload.request_key.trim():(typeof d.requestKey==='string'&&d.requestKey.trim()?d.requestKey.trim():null);
 const normTarget=d.act==='gu:slider'?Number(target):target;
 const targetSig=JSON.stringify([d.sessionId,String(record?.message_id??locator??''),d.blockId,d.act,d.name,normTarget]);
 if(explicitReqKey && value.controlReceipts.has(explicitReqKey)) {
  const cached=value.controlReceipts.get(explicitReqKey);
  if(cached.sig!==targetSig) throw Object.assign(Error('控件请求幂等键冲突'),{status:409,code:'REQUEST_KEY_CONFLICT'});
  return {...cached.receipt,idempotent:true};
 }
 if(local)store.editControl(d.sessionId,locator,d.blockId,d.name,target);
 for(const [key,cancel]of value.cancellers)if(key.startsWith(queueKey(d)+'|'))cancel();
 const b=block(value,d);
 if(!enabled(b)||!b.message_id) {
  if(local)return {status:'draft',session_id:d.sessionId,message_id:locator,block_id:d.blockId,request_key:explicitReqKey};
  throw Error('Core 尚未确认此 UI 块');
 }
 if(local&&d.act==='gu-tick'&&store.capabilities?.(d.sessionId)?.absoluteChecklist!==true) return {status:'draft',reason:'capability_required'};
 const entry=lane(value,ctx,d);entry.edit++;
 if(entry.queue.paused) {
  if(b.state_revision===entry.revision)await ctx.dispatch('genui:restore',{session_id:b.session_id,message_id:b.message_id});
  ensureLive(value,ctx,d,epoch);
  if(value.getRecord(d.sessionId,locator)?.content_generation!==generation)throw Error('控件内容代次已变化，请重新操作');
  entry.revision=block(value,d)?.state_revision;entry.queue.resume();
 }
 const capture=local?store.captureDraft(d.sessionId,locator,d.blockId):null;
 if(capture)entry.scheduled.set(d.name,capture.edits.find(e=>e.name===d.name)?.edit_seq);
 const canonicalSig=JSON.stringify([b.session_id,String(b.message_id),b.block_id,d.act,d.name,normTarget]);
 return entry.queue.enqueue(d.name,{name:d.name,act:d.act,value:target,requestKey:explicitReqKey,targetSig:canonicalSig,capture,checklist:local&&d.act==='gu-tick'?capture.edits.find(e=>e.name===d.name)?.value:null},local&&d.act==='gu:slider'&&payload.event?.type!=='change'&&payload.event?.type!=='pointerup'?150:0);
}
function persistDrafts(value,ctx,d,capture) {
 let entry=value.queues.get(queueKey(d));
 for(const edit of capture?.edits||[]) {
  const checklist=Array.isArray(edit.value);
  if(checklist&&value.store.capabilities?.(d.sessionId)?.absoluteChecklist!==true)throw Error('后端尚未确认绝对清单能力，请先核对状态');
  entry ||= lane(value,ctx,d);
  if(entry.scheduled.get(edit.name)===edit.edit_seq)continue;
  entry.scheduled.set(edit.name,edit.edit_seq);
  const inferredAct=checklist?'gu-tick':(typeof edit.value==='number'?'gu:slider':'gu-pick');
  void entry.queue.enqueue(edit.name,{name:edit.name,act:inferredAct,value:edit.value,checklist:checklist?edit.value:null,capture}).catch(error=>ctx.ui.toast(error.message));
 }
 return entry;
}
function click(payload,ctx) {
 const value=state(ctx),d={...(payload.dataset||payload.element?.dataset||{})};
 const explicitReq=typeof payload.request_key==='string'&&payload.request_key.trim()?payload.request_key.trim():(typeof d.requestKey==='string'&&d.requestKey.trim()?d.requestKey.trim():'');
 const key=JSON.stringify([queueKey(d),d.k,explicitReq]);
 if(value.intents.has(key))return value.intents.get(key);
 const promise=clickIntent(payload,ctx,value,d);
 value.intents.set(key,promise);
 promise.finally(()=>{if(value.intents.get(key)===promise)value.intents.delete(key)}).catch(()=>{});
 return promise;
}
async function clickIntent(payload,ctx,value,d) {
 if(!allowed(ctx,d.sessionId))throw Error('当前身份无权操作此会话');
 const epoch=value.epoch;
 ensureLive(value,ctx,d,epoch);
 const initial=block(value,d);
 if(initial?.session_id && initial.session_id!==d.sessionId)throw Error('当前身份无权操作此会话');
 if(!enabled(initial))throw Error('生成尚未成功完成或 UI 校验失败');
 if(Number(d.stateRevision)!==initial.state_revision)throw Error('控件状态已更新，请使用当前按钮');
 const capture=value.store?.captureDraft?.(d.sessionId,d.messageId,d.blockId);
 const entry=persistDrafts(value,ctx,d,capture),edit=entry?.edit;
 const fingerprint=JSON.stringify([initial.raw_markup,d.k]);
 const valid=()=>{
  ensureLive(value,ctx,d,epoch);
  const current=block(value,d);
  if(!enabled(current)||fingerprint!==JSON.stringify([current.raw_markup,d.k])||entry?.edit!==edit ||
   (capture&&!value.store.draftBarrierValid(d.sessionId,d.messageId,d.blockId,capture)))throw Error('点击后内容或编辑已变化，请重新点击');
  return current;
 };
 if(entry) {
  const cancelKey=queueKey(d)+'|'+d.k;
  const cancelled=new Promise((resolve,reject)=>value.cancellers.set(cancelKey,error=>reject(error||Error('点击后内容或编辑已变化，请重新点击'))));
  try{await Promise.race([entry.queue.flush(),cancelled]);valid()}finally{value.cancellers.delete(cancelKey)}
 }
 // Flush any remaining W07 local interactive control drafts (e.g. TextInput/NumberInput/Tabs/Fold)
 // via W07's read-only flushPendingControlState port before submitting Button.turn.
 const controlPort=resolveControlPort(ctx,value.store);
 let flushedPortDrafts=false;
 if(controlPort) {
  const preState=controlPort.getBlockState(d.messageId,d.blockId,{session_id:d.sessionId});
  if(preState?.pending && preState?.draft_state!=null) {
   try {
    await controlPort.flushPendingControlState(d.messageId,d.blockId,{session_id:d.sessionId,throwOnError:true});
    flushedPortDrafts=true;
   } catch(error) {
    const classified=classifyTurnContextError(error,ctx.root?.ownerDocument);
    ctx.ui?.toast?.(classified.message);
    ctx.emit?.('chat:turn-context-error',{session_id:d.sessionId,error:classified});
    throw error;
   }
   ensureLive(value,ctx,d,epoch);
  }
 }
 const current=flushedPortDrafts?block(value,d):valid();
 if(!enabled(current)||fingerprint!==JSON.stringify([current.raw_markup,d.k]))throw Error('点击后内容或编辑已变化，请重新点击');
 const expected=flushedPortDrafts?current.state_revision:(entry?entry.revision:initial.state_revision);
 if(current.state_revision!==expected)throw Error('控件版本发生外部变化，请重新点击');
 const action=current.actions?.[d.k];
 const isTurn=action && action.turn!=null && action.copy==null;
 if(isTurn) {
  const explicitReq=typeof payload.request_key==='string'&&payload.request_key.trim()?payload.request_key.trim():(typeof d.requestKey==='string'&&d.requestKey.trim()?d.requestKey.trim():null);
  const reqKey=explicitReq||JSON.stringify([current.session_id,current.message_id,current.block_id,expected,d.k,'turn']);
  const record=value.getRecord(d.sessionId,d.messageId);
  const branchPath=payload.branch_path||d.branchPath||null;
  const turnMode=payload.turn_mode||payload.mode||d.turnMode||'normal';
  const built=await buildTurnContext({
   ctx,
   session_id:current.session_id,
   branch_path:branchPath,
   mode:turnMode,
   request_key:reqKey,
   objects:Array.isArray(payload.objects)?payload.objects:[],
   origin:{
    session_id:current.session_id,
    ...(branchPath?{branch_path:branchPath}:{}),
    message_id:String(current.message_id),
    block_id:String(current.block_id),
    expected_state_revision:expected,
    ...(Number.isInteger(record?.content_generation)?{content_generation:record.content_generation}:{}),
    request_key:reqKey,
   },
   port:controlPort,
   flushControls:false,
   strictObjects:true,
  });
  value.turnContexts.set(reqKey,snapshotTurnContext(built));
 }
 const receipt=await value.controller.click({...payload,dataset:{...d,stateRevision:String(expected)}});
 if(receipt?.status==='copied')ctx.emit('genui:action-receipt',receipt);
 if(['unknown','sending','pending','not_found'].includes(receipt?.status))ctx.ui.toast('发送结果尚未确认，请核对原会话历史；不会自动重发');
 return receipt;
}
