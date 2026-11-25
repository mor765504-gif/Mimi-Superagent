import { createBlockStore } from '../../shared/genui-state.js';
import { guMorph, guMorphWork, guWorkCounters, clearRenderStamps, trackControlInteraction, esc } from '../../shared/genui/renderer.js';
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
  const incremental=ctx.genuiFlags?.incremental_rendering===true;
  const nodesByKey=new Map(),indexed=new Map(),pending=new Map(),capabilityBySession=new Map(),materializing=new Map();
  const win=doc?.defaultView||globalThis;let frame=null,frameId=0,jobId=0,activeJob=null,authorityEpoch=0,renderingReason=null;
  const compileOwners=new Map(),received=new Map(),textCache=new Map(),patchJobs=new Map(),resizeJobs=new Map(),naturalHeights=new WeakMap(),sizeObservers=new Map();
  const frameBudget=4;
  const preparedJobs=new Map(),lastCommitFrames=new Map();
  let inAnimationFrame=false,currentRafTimestamp=null;
  function observe(detail){
    if(detail.phase==='event_received'){
      const list=received.get(detail.presentation_key)||[];list.push(detail.event_id);received.set(detail.presentation_key,list);
    }
    if(detail.phase==='patch_start'){const job=patchJobs.get(detail.presentation_key);if(job)job.started=true;}
    if(detail.phase==='parse_start'&&!activeJob)activeJob=++jobId;
    if(detail.phase==='parse_start')compileOwners.set(detail.job_id,activeJob);
    const scheduler_job_id=compileOwners.get(detail.job_id)??activeJob;
    ctx.emit('genui:observe',{...detail,job_id:detail.job_id??activeJob,scheduler_job_id,frame_id:frameId});
    if(detail.phase==='parse_end'||detail.phase==='parse_cancel')compileOwners.delete(detail.job_id);
  }
  function schedule(change){
    const prior=pending.get(change.presentation_key);if(change.reason==='assistant.delta'&&prior?.job_id)change.job_id=prior.job_id;
    pending.set(change.presentation_key,change);
    if(change.reason!=='assistant.delta'){
      const cancelled=patchJobs.get(change.presentation_key);
      if(cancelled?.started)observe({phase:'patch_cancel',at:performance.now(),job_id:cancelled.jobId,presentation_key:change.presentation_key,content_generation:cancelled.prepared.record.content_generation,through_event_id:cancelled.prepared.record.render_event_cursor,reason:change.reason});
      patchJobs.delete(change.presentation_key);preparedJobs.delete(change.presentation_key);
    }
    if(change.reason==='restore'||change.reason==='ack'){const record=store.snapshot(change.session_id,change.presentation_key);if(record)ctx.emit('genui:message',record);}
    requestFrame();
  }
  function requestFrame(){
    if(disposed||doc?.hidden)return;
    if(frame===null){
      const ticket={queued:performance.now(),raf:null,timer:null};frame=ticket;
      // Keep this native request alive until it runs. Tasks never cancel its slot.
      if(win.requestAnimationFrame)ticket.raf=win.requestAnimationFrame(timestamp=>{
        if(frame!==ticket)return;
        if(ticket.timer!==null)win.clearTimeout(ticket.timer);
        observe({phase:'scheduler_callback',at:performance.now(),queued_at:ticket.queued,wait_ms:performance.now()-ticket.queued,source:'raf',raf_timestamp:timestamp,hidden:doc?.hidden===true});
        currentRafTimestamp=timestamp;inAnimationFrame=true;
        try{flush();}finally{inAnimationFrame=false;currentRafTimestamp=null;}
      });
      observe({phase:'schedule_requested',at:ticket.queued,hidden:doc?.hidden===true});
    }
    requestPreparation(frame);
  }
  function requestPreparation(ticket){
    if(ticket.timer!==null||disposed||doc?.hidden)return;
    const needsWork=[...pending].some(([key,change])=>!patchJobs.has(key)&&preparedJobs.get(key)?.change!==change);
    if(!needsWork)return;
    ticket.timer=win.setTimeout(()=>{
      ticket.timer=null;if(frame!==ticket||disposed||doc?.hidden)return;
      const deadline=performance.now()+frameBudget;
      for(const [key,change]of pending){
        if(patchJobs.has(key)||preparedJobs.get(key)?.change===change)continue;
        activeJob=change.job_id||=++jobId;
        const prepared=workSlice('compile',key,()=>store.prepare(change.session_id,key,deadline));
        if(!prepared.ready){pending.delete(key);pending.set(key,change);break;}
        const old=preparedJobs.get(key);
        if(old)observe({phase:'prepared_superseded',at:performance.now(),presentation_key:key,through_event_id:old.prepared.record?.render_event_cursor,reason:'newer_unpainted_prefix'});
        preparedJobs.set(key,{prepared,change:prepared.more?null:change,jobId:activeJob});
        observe({phase:'render_prepared',at:performance.now(),presentation_key:key,through_event_id:prepared.record?.render_event_cursor,awaiting:'native_raf'});
        if(performance.now()>=deadline)break;
      }
      activeJob=null;requestPreparation(ticket);
    },0);
  }
  function workSlice(stage,key,fn){
    const started=performance.now();try{return fn();}finally{const ended=performance.now();observe({phase:'work_slice',at:ended,started_at:started,active_js_ms:ended-started,stage,presentation_key:key});}
  }
  function flush(){
    const scroll=ctx.prototype.get('threadScroll');
    scroll?.beforeChange();
    const sliceStarted=performance.now();try{flushWork();}finally{scroll?.changed();const end=performance.now();observe({phase:'render_slice',at:end,started_at:sliceStarted,active_js_ms:end-sliceStarted});}
  }
  function flushWork(){
    frame=null;if(disposed||doc?.hidden)return;frameId=currentRafTimestamp;
    const deadline=performance.now()+frameBudget;
    // ResizeObserver supplies natural card sizes. Never force whole-message layout
    // before advancing an event's compiler/DOM job.
    for(const [element,job]of resizeJobs){
      resizeJobs.delete(element);
      if(job.epoch!==authorityEpoch||!element.isConnected)continue;
      element.dataset.guResize='true';element.style.overflow='clip';
      if(job.freeze){element.style.height=job.from+'px';resizeJobs.set(element,{...job,freeze:false});continue;}
      element.style.height=job.target+'px';
      const finish=()=>{if(element.style.height===job.target+'px'){element.style.height='';element.style.overflow='';delete element.dataset.guResize;}};
      element.addEventListener('transitionend',finish,{once:true});win.setTimeout(finish,220);
    }
    for(const [key,change]of pending){
      renderingReason=change.reason;
      let job=patchJobs.get(key);const staged=preparedJobs.get(key);activeJob=job?.jobId||staged?.jobId||(change.job_id||=++jobId);
      if(lastCommitFrames.get(key)===currentRafTimestamp)continue;
      const prepared=job?.prepared||staged?.prepared||workSlice('compile',key,()=>store.prepare(change.session_id,key,deadline));
      if(!prepared.ready){observe({phase:'yield',at:performance.now(),presentation_key:key,stage:'compile',work:guWorkCounters()});pending.delete(key);pending.set(key,change);break;}
      const record=prepared.record;
      if(!record){pending.delete(key);continue;}
      if(!job){project(record,false);job={work:patchMessageWork(key,{record}),prepared,change:staged?.change||change,jobId:activeJob};patchJobs.set(key,job);}
      let step;
      workSlice('dom',key,()=>{do{step=job.work.next();}while(!step.done&&performance.now()<deadline);});
      if(!step.done){observe({phase:'yield',at:performance.now(),presentation_key:key,stage:'dom',work:guWorkCounters()});pending.delete(key);pending.set(key,change);break;}
      patchJobs.delete(key);preparedJobs.delete(key);lastCommitFrames.set(key,currentRafTimestamp);if(pending.get(key)===job.change&&!prepared.more)pending.delete(key);else {const latest=pending.get(key)||change;delete latest.job_id;pending.set(key,latest);}ctx.emit('genui:message',record);maybeMaterialize(record);
      activeJob=null;if(pending.has(key)||performance.now()>=deadline)break;
    }
    activeJob=null;renderingReason=null;
    if(pending.size||resizeJobs.size)requestFrame();
  }
  function maybeMaterialize(record){
    if(disposed||!record.final_received||record.terminal!=='completed'||record.failure||record.native_identity!=='verified'||!record.blocks.some(b=>!b.core_confirmed))return;
    const version=JSON.stringify([record.presentation_key,record.content_generation]);
    if(materializing.has(version))return;
    materializing.set(version,true);
    void restoreControl(record).catch(error=>{if(!disposed)ctx.ui.toast('UI 确认失败：'+error.message);});
  }
  const store=createBlockStore(incremental?{observe,onDirty:schedule,authoritative:false,localInteraction:ctx.genuiFlags?.local_streaming_interaction===true}:{observe,authoritative:false,onChange:record=>{project(record);ctx.emit('genui:message',record);queueMicrotask(()=>{if(!disposed){const current=store.snapshot(record.session_id,record.presentation_key);if(current)maybeMaterialize(current);}});}});
  store.capabilities=sid=>Object.freeze({...capabilityBySession.get(sid)||{absoluteChecklist:false}});
  const acceptCapabilities=(sid,response)=>capabilityBySession.set(sid,{absoluteChecklist:response.capabilities?.absoluteChecklist===true});
  instances.set(ctx.root,store);
  store.persistControl=payload=>persistControl(payload,ctx);
  store.reconcileControl=restoreControl;
  async function restoreControl(record) {
    // Browser events are locators, never proof of Core identity or run success.
    const sid=record?.session_id,mid=record?.message_id;
    if(typeof sid!=='string'||mid==null||mid==='')throw new Error('UI state identity required');
    const prior=store.snapshot(sid,mid);
    if(prior?.native_identity!=='verified'||prior.message_id!==String(mid))throw new Error('Canonical UI state identity required');
    const epoch=authorityEpoch;
    const response=await ctx.http('/api/features/gu_renderer/blocks?session_id='+encodeURIComponent(sid)+'&message_id='+encodeURIComponent(mid));
    if(disposed||epoch!==authorityEpoch)throw Object.assign(new Error('UI renderer unmounted'),{code:'AUTH_RETIRED'});
    const current=store.snapshot(sid,mid);
    if(!current||current.content_generation!==prior.content_generation||current.content!==prior.content||current.run_id!==prior.run_id)throw new Error('UI content changed during readback');
    const canonical=response.record;acceptCapabilities(sid,response);
    if(!canonical||canonical.session_id!==sid||String(canonical.message_id)!==prior.message_id||canonical.run_id!==prior.run_id)
      throw new Error('Core UI state identity mismatch');
    observe({phase:'readback',at:performance.now(),presentation_key:prior.presentation_key,content_generation:prior.content_generation});
    return store.restore(canonical,{provenance:'core'});
  }
  function remember(rows){for(const m of rows||[]){const key=m.presentation_key||m.local_key;if(key)indexed.set(key,m);else if(m.session_id&&m.message_id!=null)indexed.set(JSON.stringify([m.session_id,String(m.message_id)]),m);}}
  function project(record,redraw=true){
    let m=indexed.get(record.presentation_key);
    if(!m&&!incremental){
      for(const rows of Object.values(ctx.prototype.get('THREADS')||{}))remember(rows);
      m=indexed.get(record.presentation_key)||[...indexed.values()].find(m=>m.session_id===record.session_id&&String(m.message_id)===record.message_id);
    }
    if(!m)return;
    m.text='';m.content=record.content;
    m.ui={...(m.ui||{}),record,blocks:record.blocks,src:record.blocks.map(b=>b.raw_markup).join('\n'),S:record.blocks[0]?.state||{__cl:{}},done:record.blocks.every(b=>b.actions_enabled),diag:record.blocks.flatMap(b=>b.diagnostics),acts:record.blocks[0]?.actions||{}};
    if(redraw)patchMessage(record.presentation_key,{record});
  }
  function orderedHTML(record){
    const blocks=new Map(record.blocks.map(b=>[b.block_id,b]));
    const cache=textCache.get(record.presentation_key)||new Map();textCache.set(record.presentation_key,cache);
    return (record.segments||[]).map(segment=>{
      if(segment.kind==='ui')return blockHTML(blocks.get(segment.block_id));
      const text=record.content.slice(segment.start,segment.end),prior=cache.get(segment.start);
      if(prior?.text===text)return prior.html;
      const html=`<span data-render-key="text:${segment.start}" data-chat-text>${esc(text).replace(/@([一-龥A-Za-z]+)/g,'<span class="mention">@$1</span>')}</span>`;
      cache.set(segment.start,{text,html});return html;
    }).join('');
  }
  function patchMessage(key,change={}){
    if(change.native_delta){const m=indexed.get(key);return !!m&&!!findMessageNode(key,m);}
    if(incremental&&!inAnimationFrame){const m=indexed.get(key);if(!m)return false;schedule({session_id:m.session_id,presentation_key:key,reason:'explicit_patch',content_generation:m.ui?.record?.content_generation||0});return true;}
    const work=patchMessageWork(key,change);let step;do{step=work.next();}while(!step.done);return step.value;
  }
  function findMessageNode(key,m){
    const thread=ctx.prototype.get('thread')||ctx.slots?.thread;
    let node=nodesByKey.get(key);
    if(!node?.isConnected){
      const escape=value=>String(value).replace(/["\\]/g,'\\$&');
      node=thread?.querySelector?.(`[data-presentation-key="${escape(key)}"]`)||thread?.querySelector?.(`[data-mid="${escape(m.id)}"]`);
      if(node)nodesByKey.set(key,node);
    }
    return node;
  }
  function* patchMessageWork(key,change={}){
    if(incremental&&!inAnimationFrame)throw new Error('GenUI DOM patch requires a native animation frame');
    const m=indexed.get(key);if(!m)return false;
    if(change.native_delta)return true;
    const node=findMessageNode(key,m);
    if(!node||!m.ui?.record)return false;
    if(node.classList.contains('bub')&&!node.classList.contains('gu-bub'))node.classList.add('gu-bub');
    let slot=node.querySelector('[data-genui-slot]');
    if(!slot){slot=node.ownerDocument.createElement('div');slot.dataset.genuiSlot='';node.querySelector('[data-chat-text]')?.remove();node.prepend(slot);}
    const record=m.ui.record,event_ids=(received.get(key)||[]).filter(id=>record.render_event_cursor===undefined||id<=record.render_event_cursor);
    const correlation={presentation_key:key,content_generation:record.content_generation,event_ids,raf_timestamp:currentRafTimestamp,through_event_id:record.render_event_cursor??0,prefix_end_utf16:record.content.length};
    if(!activeJob)activeJob=++jobId;
    observe({phase:'patch_start',at:performance.now(),...correlation});
    yield;
    const target=slot.cloneNode(false);target.innerHTML=orderedHTML(record);
    yield;
    const motionFlag=ctx.genuiFlags?.motion===true?'true':'false';
    if(slot.dataset.genuiMotion!==motionFlag)slot.dataset.genuiMotion=motionFlag;
    const animate=incremental&&['assistant.delta','message.started'].includes(renderingReason)&&record.terminal===null;
    const before=new Set(slot.querySelectorAll('[data-render-key]'));
    const ops={create:0,set:0,place:0,remove:0};
    const reduced=win.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    yield* guMorphWork(slot,target,ops,detail=>observe({...detail,...correlation}));
    const source=node.querySelector?.('[data-act="m-src"]');
    if(source){
      const hidden=!m.ui.done;
      if('hidden' in source){if(source.hidden!==hidden)source.hidden=hidden;}
      else if(source.hasAttribute?.('hidden')!==hidden)source.toggleAttribute?.('hidden',hidden);
    }
    if(ctx.genuiFlags?.motion===true&&!reduced&&win.ResizeObserver){
      let observer=sizeObservers.get(slot);
      if(!observer){
        observer=new win.ResizeObserver(entries=>{
          for(const entry of entries){
            const wrapper=entry.target.closest('[data-gu-block]');if(!wrapper)continue;
            const box=entry.borderBoxSize?.[0]||entry.borderBoxSize;
            const target=Math.ceil(box?.blockSize??entry.contentRect.height);
            const previous=naturalHeights.get(wrapper);naturalHeights.set(wrapper,target);
            if(previous===undefined||previous===target)continue;
            // Animate the wrapper, while the observed card keeps its natural height.
            const inFlight=resizeJobs.get(wrapper);
            resizeJobs.set(wrapper,{from:inFlight?.from??previous,target,epoch:authorityEpoch,freeze:true});requestFrame();
          }
        });
        observer.targets=new Set();sizeObservers.set(slot,observer);
      }
      const targets=new Set(slot.querySelectorAll('[data-gu-block] > .gu > .gu-card'));
      for(const target of observer.targets)if(!targets.has(target))observer.unobserve(target);
      for(const target of targets)if(!observer.targets.has(target))observer.observe(target);
      observer.targets=targets;
    }
    if(animate&&ctx.genuiFlags?.motion===true)for(const node of slot.querySelectorAll('[data-render-key]')){
      if(before.has(node)||node.tagName==='IFRAME'||node.querySelector('iframe')||!node.matches('.gu-card,.gu-stat,.gu-choice,.gu-slider,.gu-check'))continue;
      node.dataset.guEnter='true';node.addEventListener('animationend',()=>delete node.dataset.guEnter,{once:true});
    }
    received.set(key,(received.get(key)||[]).filter(id=>!event_ids.includes(id)));
    observe({phase:'patch_end',at:performance.now(),...correlation,ops,clone_chars:0,thread_html_calls:0,work:guWorkCounters()});return true;
  }
  originals.patchMessage=ctx.prototype.get('patchMessage');originals.releaseMessage=ctx.prototype.get('releaseMessage');
  ctx.prototype.set('patchMessage',patchMessage);
  ctx.prototype.set('releaseMessage',key=>{retireRendering('release',key);const slot=nodesByKey.get(key)?.querySelector('[data-genui-slot]');if(slot){sizeObservers.get(slot)?.disconnect();sizeObservers.delete(slot);resizeJobs.delete(slot);}pending.delete(key);indexed.delete(key);nodesByKey.delete(key);textCache.delete(key);received.delete(key);patchJobs.delete(key);preparedJobs.delete(key);lastCommitFrames.delete(key);return true;});
  originals.guPlainText=ctx.prototype.get('guPlainText');
  ctx.prototype.set('guPlainText',m=>m.ui?.record?(m.ui.record.segments||[]).map(s=>s.kind==='text'?m.ui.record.content.slice(s.start,s.end):m.ui.record.blocks.find(b=>b.block_id===s.block_id)?.plain_text||'').join(''):originals.guPlainText?.(m));
  originals.guHTML=ctx.prototype.get('guHTML');
  ctx.prototype.set('guHTML',m=>m.ui?.record?`<div data-genui-slot>${orderedHTML(m.ui.record)}</div>`:originals.guHTML(m));
  // Existing source/diagnostic tabs stay native; show a selected block's exact raw data.
  originals.guSrcHTML=ctx.prototype.get('guSrcHTML');
  ctx.prototype.set('guSrcHTML',m=>{
    if(!m.ui?.blocks) return originals.guSrcHTML(m);
    const tab=m.ui.tab||'src';
    const body=m.ui.blocks.map(b=>tab==='plain'?b.plain_text:tab==='diag'?b.diagnostics.join('\n'):b.raw_markup).join('\n');
    return `<div class="gu-src"><div class="gu-tabs" role="tablist">${['src','plain','diag'].map(v=>`<button type="button" role="tab" data-act="gu-tab" data-mid="${esc(m.id)}" data-session-id="${esc(m.session_id)}" data-message-id="${esc(m.message_id||m.id)}" data-v="${v}" aria-selected="${tab===v}">${t(v)}</button>`).join('')}</div><pre>${esc(body)}</pre></div>`;
  });
  function retireRendering(reason,onlyKey){
    for(const [key,job]of patchJobs)if((!onlyKey||key===onlyKey)&&job.started)observe({phase:'patch_cancel',at:performance.now(),job_id:job.jobId,presentation_key:key,through_event_id:job.prepared.record.render_event_cursor,reason});
    for(const [key,ids]of received)if((!onlyKey||key===onlyKey)&&ids.length)observe({phase:'events_retired',at:performance.now(),presentation_key:key,event_ids:[...ids],reason});
  }
  const untrack=ctx.root.addEventListener?trackControlInteraction(ctx.root):()=>{};
  const visible=()=>{if(!doc?.hidden&&pending.size&&frame===null)schedule([...pending.values()][0]);};
  doc?.addEventListener?.('visibilitychange',visible);
  function loadHistory(sid){
    const epoch=authorityEpoch;
    return ctx.http('/api/features/gu_renderer/blocks?session_id='+encodeURIComponent(sid)).then(response=>{
      if(disposed||epoch!==authorityEpoch)return;
      acceptCapabilities(sid,response);for(const record of response.records||[])store.restore(record,{provenance:'core'});
    }).catch(error=>{if(!disposed&&epoch===authorityEpoch)ctx.ui.toast('UI 历史恢复失败：'+error.message);});
  }
  const off=[ctx.on('chat:event',e=>store.consume(e)),ctx.on('chat:identity',p=>store.bindIdentity(p)),ctx.on('chat:projection',p=>{remember(p?.messages);for(const m of p?.messages||[]){const record=store.snapshot(m.session_id,m.presentation_key);if(record)project(record,false);}}),ctx.on('chat:history',history=>{
    // Historical native text proves no run outcome. Restore trusted persisted blocks separately.
    restoreNativeHistory(store,history);
    if(history.session_id)void loadHistory(history.session_id);
  }),ctx.on('genui:restore',record=>restoreControl(record).catch(error=>{if(!disposed)ctx.ui.toast('UI 状态恢复失败：'+error.message)})),ctx.on('shell:view',()=>{for(const r of store.all())project(r)}),ctx.on('auth:stale',()=>{retireRendering('auth_stale');authorityEpoch++;for(const observer of sizeObservers.values())observer.disconnect();sizeObservers.clear();clearRenderStamps();store.invalidateAuthority();capabilityBySession.clear();pending.clear();indexed.clear();nodesByKey.clear();textCache.clear();received.clear();patchJobs.clear();preparedJobs.clear();lastCommitFrames.clear();resizeJobs.clear();}),ctx.on('auth:restored',()=>{authorityEpoch++;store.restoreAuthority();}),ctx.on('auth:retired',()=>{retireRendering('auth_retired');authorityEpoch++;for(const observer of sizeObservers.values())observer.disconnect();sizeObservers.clear();clearRenderStamps();store.invalidateAuthority();capabilityBySession.clear();pending.clear();indexed.clear();nodesByKey.clear();textCache.clear();received.clear();patchJobs.clear();preparedJobs.clear();lastCommitFrames.clear();resizeJobs.clear();})];
  // U01 mounts first and may have loaded history before this subscriber existed.
  const initial=Object.values(ctx.prototype.get('THREADS')).flat();
  remember(initial);
  const sessions=new Set();
  for(const m of initial) {
    if(!m.session_id||m.role!=='assistant')continue;
    restoreNativeHistory(store,{session_id:m.session_id,messages:[{...m,content:m.content??m.text}]});
    sessions.add(m.session_id);
  }
  for(const sid of sessions)void loadHistory(sid);
  // U14 consumes this exact store and its revision-bound actions; no second catalog/state copy.
  ctx.emit('genui:ready',{store});
  const onLanguage=()=>{for(const button of ctx.root.querySelectorAll('.gu-tabs [data-act="gu-tab"]')) if(copy[button.dataset.v])button.textContent=t(button.dataset.v)};
  doc?.addEventListener?.('mimi:language',onLanguage);
  return ()=>{retireRendering('unmount');disposed=true;for(const observer of sizeObservers.values())observer.disconnect();sizeObservers.clear();clearRenderStamps();untrack();doc?.removeEventListener?.('visibilitychange',visible);if(frame!==null){win.cancelAnimationFrame?.(frame.raf);win.clearTimeout(frame.timer);}pending.clear();indexed.clear();nodesByKey.clear();textCache.clear();received.clear();patchJobs.clear();preparedJobs.clear();lastCommitFrames.clear();resizeJobs.clear();doc?.removeEventListener?.('mimi:language',onLanguage);off.forEach(fn=>fn());for(const [name,fn]of Object.entries(originals))ctx.prototype.set(name,fn);instances.delete(ctx.root)};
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
 const record=await store.reconcileControl({session_id:b.session_id,message_id:b.message_id});
 return {...saved,record};
}
