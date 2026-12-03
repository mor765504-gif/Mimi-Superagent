import {translator} from '../i18n.js';
import {drainPointerEvents} from './port.js';
import {mountPointerOverlay} from './pointer-beam.js';
const uiError=key=>Object.assign(Error(key),{browserCopyKey:key});
const NAMED_KEYS=new Set(['Enter','Return','Tab','Backspace','Escape','Delete','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End','PageUp','PageDown','Space','Plus']);
const MODIFIER_KEYS=new Set(['Control','Ctrl','Shift','Alt','Option','Meta','Command','Cmd']);
const isKeyChord=value=>{
 if(NAMED_KEYS.has(value)||MODIFIER_KEYS.has(value)||[...value].length===1)return true;
 if(!value.includes('+'))return false;
 const parts=value.split('+');
 if(parts.length<2)return false;
 const last=parts[parts.length-1];
 return parts.slice(0,-1).every(p=>MODIFIER_KEYS.has(p))&&(NAMED_KEYS.has(last)||MODIFIER_KEYS.has(last)||[...last].length===1);
};
const copy={detail:['错误详情（原文）','Error detail (original)'],'浏览器帧无效':['浏览器帧无效','Invalid browser frame'],'浏览器状态无效':['浏览器状态无效','Invalid browser state'],'浏览器上下文无效':['浏览器上下文无效','Invalid browser context'],'浏览器断开回执无效':['浏览器断开回执无效','Invalid browser disconnect receipt'],open:['打开预览','Open preview'],close:['关闭预览','Close preview'],refresh:['刷新画面','Refresh frame'],take:['接管控制','Take control'],release:['释放控制','Release control'],check:['检查状态','Check status'],key:['发送按键','Send key'],input:['浏览器按键','Browser key'],image:['浏览器预览','Browser preview'],more:['更多浏览器操作','More browser controls'],closed:['预览已关闭','Preview closed'],confirmed:['已确认','Confirmed'],unknown:['未确认','Unknown'],agent:['由助手控制','Controlled by agent'],stateClosed:['已关闭','Closed'],self:['由我控制','Controlled by you'],other:['由其他人控制','Controlled by another'],none:['无人控制','No controller'],opening:['正在打开预览','Opening preview'],browser:['浏览器','Browser'],generation:['代际','Generation'],'浏览器帧已失效':['浏览器帧已失效','Browser frame expired'],'浏览器状态已失效':['浏览器状态已失效','Browser state expired'],'浏览器视口已改变':['浏览器视口已改变','Browser viewport changed'],'浏览器状态未确认':['浏览器状态未确认','Browser status unconfirmed'],'浏览器不可用':['浏览器不可用','Browser unavailable']};
export function openBrowserPreview(container) {
 if(!container)return false;
 const root=container.classList?.contains('brw-preview-root')?container:container.querySelector?.('.brw-preview-root')||container;
 if(typeof root?.__mimiBrowserOpen==='function'){void root.__mimiBrowserOpen();return true;}
 const btn=root?.querySelector?.('.brw-btn-open:not(:disabled)')||container.querySelector?.('.brw-btn-open:not(:disabled)');
 if(btn&&!btn.disabled){btn.click();return true;}
 return false;
}
export function mountBrowser(root,{port,onControlChange=null,pointerOptions={}}) {
 const doc=root.ownerDocument,win=doc.defaultView;let disposed=false,epoch=0,state=null,viewport=null,url=null,timer=null,autoRefreshTimer=null,frameInFlight=false,busy=false,moreOpen=false;
 const settleTimers=new Set();
 const autoRefreshMs=pointerOptions.autoRefreshMs===0?0:(Number(pointerOptions.autoRefreshMs)>0?Number(pointerOptions.autoRefreshMs):2000);
 const heading=doc.createElement('p'),open=doc.createElement('button'),close=doc.createElement('button'),refresh=doc.createElement('button'),take=doc.createElement('button'),release=doc.createElement('button'),check=doc.createElement('button'),input=doc.createElement('input'),key=doc.createElement('button'),img=doc.createElement('img'),more=doc.createElement('button');
 const t=translator(copy,doc);let currentMessage='',currentDetail='';
 heading.className='brw-heading';
 open.type='button';open.className='brw-btn-open';
 close.type='button';close.className='brw-btn-close';
 refresh.type='button';refresh.className='brw-btn-refresh';
 take.type='button';take.className='brw-btn-take';
 release.type='button';release.className='brw-btn-release';
 check.type='button';check.className='brw-btn-check';
 input.className='brw-key-input';
 key.type='button';key.className='brw-btn-key';
 img.className='brw-canvas';img.style.maxWidth='100%';
 more.type='button';more.className='brw-btn-more';more.textContent='···';more.setAttribute('aria-expanded','false');
 root.classList?.add('brw-preview-root');
 const setRootData=(k,v)=>{if(root.dataset)root.dataset[k]=v;else root.setAttribute?.(`data-${k.replace(/[A-Z]/g,m=>'-'+m.toLowerCase())}`,v);};
 setRootData('brwMore','false');
 root.append(heading,open,close,refresh,take,release,check,input,key,img);
 const pointerOverlay=mountPointerOverlay({root,img,win,doc,...pointerOptions});
 root.append(more);
 root.__mimiPointerOverlay=pointerOverlay;
 const onImgLoad=()=>pointerOverlay.syncBounds();
 img.addEventListener?.('load',onImgLoad);
 const notifyControl=next=>{if(typeof onControlChange==='function'){try{onControlChange(next?{control:next.control,status:next.status,generation:next.generation,human_takeover_active:next.control!=='agent'}:{control:'agent',status:'closed',generation:null,human_takeover_active:false})}catch{}}};
 let pointerFrameFence=null,pointerFeed=null;
 function stopPointerFeed(reason){
  const feed=pointerFeed;
  pointerFeed=null;
  pointerFrameFence=null;
  feed?.controller.abort();
  feed?.stop?.();
  if(reason)pointerOverlay.clear(reason);
 }
 function samePointerSource(feed) {
  return !disposed && pointerFeed===feed && feed.token===epoch && state?.handle===feed.handle &&
    state.generation===feed.generation && state.status==='confirmed' && state.control==='agent';
 }
 function flushPointerFrame() {
  const feed=pointerFeed;
  if(!feed||!samePointerSource(feed)||!pointerFrameFence?.pending||busy||frameInFlight)return;
  pointerFrameFence.pending=false;
  void frame(feed.token,state,()=>samePointerSource(feed)&&!busy).catch(()=>{
   if(samePointerSource(feed))pointerOverlay.clear('paused');
  });
 }
 function acceptPointer(batch,feed) {
  if(!samePointerSource(feed))return;
  if(batch.handle!==state.handle||batch.generation!==state.generation||batch.owner!=='agent'||!batch.connected
     ||['paused','disconnected'].includes(batch.pointer?.state)){
   stopPointerFeed(batch.connected?'paused':'disconnected');
   return;
  }
  const fence={expectedHandle:state.handle,expectedGeneration:state.generation};
  if(Array.isArray(batch.events)&&typeof pointerOverlay.ingestEvents==='function')pointerOverlay.ingestEvents(batch,fence);
  else pointerOverlay.update(batch,fence);
  const events=batch.events??[{
   ...batch.pointer,seq:batch.event_seq,scene_generation:batch.scene_generation,
  }];
  if(!pointerFrameFence){
   // The initial latest-only snapshot may include a historical click.
   pointerFrameFence={seq:batch.events?0:batch.event_seq,
     scene:events[0]?.scene_generation??batch.scene_generation,pending:false};
  }
  for(const event of events){
   if(event.seq<=pointerFrameFence.seq)continue;
   if(event.scene_generation>pointerFrameFence.scene||
      (event.state==='click'&&event.confirmed===true))pointerFrameFence.pending=true;
   pointerFrameFence.seq=event.seq;
   pointerFrameFence.scene=event.scene_generation;
  }
  // An empty baseline has no action to replay, but establishes the scene fence.
  if(!events.length && batch.event_seq>pointerFrameFence.seq){
   pointerFrameFence.seq=batch.event_seq;
   pointerFrameFence.scene=batch.scene_generation;
  }
  flushPointerFrame();
 }
 function syncPointer(token,next) {
  if(!next||next.status!=='confirmed'||next.control!=='agent'){
   stopPointerFeed(next?.status==='closed'?'disconnected':'paused');
   return;
  }
  if(pointerFeed?.handle===next.handle&&pointerFeed.generation===next.generation)return;
  stopPointerFeed();
  const feed={token,handle:next.handle,generation:next.generation,controller:new AbortController(),stop:null};
  pointerFeed=feed;
  const onBatch=batch=>acceptPointer(batch,feed);
  const onError=error=>{if(samePointerSource(feed)){
   stopPointerFeed(error?.status===410?'disconnected':'paused');
  }};
  const options={sinceSeq:0,onBatch,onError,signal:feed.controller.signal};
  if(typeof port.subscribePointer==='function'){
   const stop=port.subscribePointer(feed.handle,feed.generation,options);
   if(typeof stop==='function'){
    if(feed.controller.signal.aborted)stop();
    else feed.stop=stop;
   }
  }else if(typeof port.pointerEvents==='function'){
   void drainPointerEvents((seq,signal)=>port.pointerEvents(feed.handle,feed.generation,seq,signal),
     {...options,pollMs:Number(pointerOptions.pollMs)||100});
  }else if(typeof port.pointer==='function'){
   // Older test ports only implement the legacy snapshot.
   let inFlight=false;
   const poll=async()=>{
    if(inFlight||!samePointerSource(feed))return;
    inFlight=true;
    try{onBatch(await port.pointer(feed.handle,feed.generation));}
    catch(error){onError(error);}
    finally{inFlight=false;}
   };
   const id=win.setInterval(poll,Number(pointerOptions.pollMs)||66);
   feed.stop=()=>win.clearInterval(id);
   void poll();
  }
 }
 function draw(message,detail=''){currentMessage=message||'';currentDetail=detail;heading.textContent=currentMessage ? (state?.status==='unknown'?t('unknown')+' · ':'')+t(currentMessage)+(currentDetail?' · '+t('detail')+': '+currentDetail:'') : (state?`${t('browser')} ${t(state.status==='closed'?'stateClosed':state.status)} · ${t(state.control)} · ${t('generation')} ${state.generation}`:t('closed'));const active=!!state;setRootData('brwState',!state?'closed':(state.control==='self'?'self':'agent'));open.disabled=active||busy;close.disabled=!active;refresh.disabled=!active||busy||state.status!=='confirmed';take.disabled=!active||busy||state.status!=='confirmed'||state.control==='self';release.disabled=!active||busy||state.status!=='confirmed'||state.control!=='self';check.disabled=!active||busy;input.disabled=key.disabled=!active||busy||state.status!=='confirmed'||state.control!=='self';}
 function onLanguage(){for(const [el,k] of [[open,'open'],[close,'close'],[refresh,'refresh'],[take,'take'],[release,'release'],[check,'check'],[key,'key']])el.textContent=t(k);input.setAttribute('aria-label',t('input'));more.setAttribute('aria-label',t('more'));img.alt=t('image');draw(currentMessage,currentDetail);}
 doc.addEventListener?.('mimi:language',onLanguage);
 function clearImage(){if(url){win.URL.revokeObjectURL(url);url=null}img.removeAttribute('src')}
 const sameViewport=v=>!!viewport && v?.width===viewport.width && v?.height===viewport.height;
 const clearSettleTimers=()=>{if(typeof win.clearTimeout==='function'){for(const id of settleTimers)win.clearTimeout(id);}settleTimers.clear();};
 const stopAutoRefreshTimer=()=>{if(autoRefreshTimer!==null){win.clearTimeout?.(autoRefreshTimer);autoRefreshTimer=null;}};
 function stop(){epoch++;pointerFrameFence=null;if(timer!==null){win.clearInterval(timer);timer=null}stopPointerFeed();stopAutoRefreshTimer();clearSettleTimers();pointerOverlay.clear('disconnected');const old=state;state=null;viewport=null;busy=false;clearImage();draw();notifyControl(null);if(old)void port.disconnect(old.handle,old.generation).catch(()=>{});}
 async function frame(token,s,canPresent=()=>true){frameInFlight=true;try{const r=await port.frame(s.handle,s.generation);if(disposed||token!==epoch||!state||state.handle!==s.handle||state.generation!==s.generation||!canPresent())return;if(r.state.handle!==s.handle||r.state.generation!==s.generation||r.state.control!==s.control||r.state.status!=='confirmed'||!sameViewport(s.viewport)||!sameViewport(r.state.viewport))throw uiError('浏览器帧已失效');clearImage();url=win.URL.createObjectURL(new win.Blob([r.bytes],{type:'image/png'}));img.src=url;pointerOverlay.syncBounds();}finally{frameInFlight=false;queueMicrotask(flushPointerFrame);}}
 async function pullFrameSafe(token,s){if(disposed||token!==epoch||!state||state.handle!==s.handle||state.generation!==s.generation||state.status!=='confirmed'||busy||frameInFlight)return;try{await frame(token,s,()=>!busy&&state?.status==='confirmed');}catch(e){if(e?.browserCopyKey&&!disposed&&token===epoch&&state?.handle===s.handle&&state?.generation===s.generation){clearImage();stopPointerFeed('paused');state={...state,status:'unknown'};draw(e.browserCopyKey,'');}}}
 function scheduleSettlePulls(token,s){clearSettleTimers();if(typeof win.setTimeout!=='function'||disposed||token!==epoch||!s||s.status!=='confirmed')return;for(const delay of [650,1600]){const id=win.setTimeout(()=>{settleTimers.delete(id);void pullFrameSafe(token,s);},delay);settleTimers.add(id);}}
 function scheduleAutoRefresh(token){stopAutoRefreshTimer();if(autoRefreshMs<=0||typeof win.setTimeout!=='function'||disposed||token!==epoch||!state)return;autoRefreshTimer=win.setTimeout(async()=>{autoRefreshTimer=null;if(disposed||token!==epoch||!state)return;if(state.status==='confirmed'&&!busy){await pullFrameSafe(token,state);}if(!disposed&&token===epoch&&state){scheduleAutoRefresh(token);}},autoRefreshMs);}
 async function action(fn,confirm=false,{settle=false}={}){if(!state||busy||disposed)return;const old=state,token=epoch;busy=true;draw();try{const next=await fn(old);if(disposed||token!==epoch||!state||state.handle!==old.handle||state.generation!==old.generation){if(next?.handle===old.handle && Number.isSafeInteger(next.generation) && next.generation>=old.generation)void port.disconnect(next.handle,next.generation).catch(()=>{});return}if(next.handle!==old.handle||next.generation<old.generation)throw uiError('浏览器状态已失效');if(!sameViewport(next.viewport)){if(next.generation>old.generation)void port.disconnect(next.handle,next.generation).catch(()=>{});throw uiError('浏览器视口已改变')}if(next.generation!==old.generation){clearImage();clearSettleTimers();stopPointerFeed('paused');}state=next;syncPointer(token,next);if(confirm && next.status==='confirmed')await frame(token,next);if(settle && next.status==='confirmed')scheduleSettlePulls(token,next);draw();notifyControl(next);}catch(e){if(!disposed&&token===epoch){stopAutoRefreshTimer();clearSettleTimers();clearImage();stopPointerFeed('paused');state={...old,status:'unknown'};draw(e.browserCopyKey||'浏览器状态未确认',e.browserCopyKey?'':(e.message||''))}}finally{if(!disposed&&token===epoch){busy=false;draw(currentMessage,currentDetail);flushPointerFrame()}}}
 async function triggerOpen(){if(disposed||busy||state)return false;busy=true;const token=++epoch;draw('opening');let next;try{next=await port.open();if(disposed||token!==epoch){void port.disconnect(next.handle,next.generation).catch(()=>{});return false;}state=next;viewport={...next.viewport};timer=win.setInterval(()=>{if(state&&state.status==='confirmed'&&!busy&&!disposed)void action(s=>port.renew(s.handle,s.generation))},10500);syncPointer(token,next);if(next.status==='confirmed')await frame(token,next);scheduleAutoRefresh(token);draw();notifyControl(next);return true;}catch(e){if(!disposed&&token===epoch){if(next)void port.disconnect(next.handle,next.generation).catch(()=>{});if(timer!==null){win.clearInterval(timer);timer=null}stopPointerFeed();stopAutoRefreshTimer();clearSettleTimers();pointerOverlay.clear('disconnected');state=null;viewport=null;clearImage();draw(e.browserCopyKey||'浏览器不可用',e.browserCopyKey?'':(e.message||''))}return false;}finally{if(!disposed&&token===epoch){busy=false;draw(currentMessage,currentDetail);flushPointerFrame()}}}
 open.addEventListener('click',()=>{void triggerOpen();});
 root.__mimiBrowserOpen=triggerOpen;
 more.addEventListener('click',()=>{if(disposed)return;moreOpen=!moreOpen;setRootData('brwMore',moreOpen?'true':'false');more.setAttribute('aria-expanded',moreOpen?'true':'false');});
 close.addEventListener('click',stop);refresh.addEventListener('click',()=>action(async s=>{await frame(epoch,s);return s}));take.addEventListener('click',()=>action(s=>port.takeover(s.handle,s.generation),true));release.addEventListener('click',()=>action(s=>port.release(s.handle,s.generation),true));check.addEventListener('click',()=>action(s=>port.status(s.handle)));
 key.addEventListener('click',()=>{const value=input.value;if(state?.control==='self'&&state.status==='confirmed'&&typeof value==='string'&&value.length&&!value.includes('\0')){const event=isKeyChord(value)?{kind:'key',key:value}:([...value].length<=4096?{kind:'type_text',text:value}:null);if(event)void action(s=>port.input(s.handle,s.generation,event),true,{settle:true});}});
 img.addEventListener('click',event=>{if(!state||state.control!=='self'||state.status!=='confirmed')return;const r=img.getBoundingClientRect(),x=(event.clientX-r.left)*state.viewport.width/r.width,y=(event.clientY-r.top)*state.viewport.height/r.height;if(r.width>0&&r.height>0&&x>=0&&x<state.viewport.width&&y>=0&&y<state.viewport.height)void action(s=>port.input(s.handle,s.generation,{kind:'click',x,y}),true,{settle:true})});
 img.addEventListener('wheel',event=>{if(!state||state.control!=='self'||state.status!=='confirmed')return;const dx=Math.max(-10000,Math.min(10000,Math.trunc(Number(event.deltaX)||0)));const dy=Math.max(-10000,Math.min(10000,Math.trunc(Number(event.deltaY)||0)));if(dx===0&&dy===0)return;event.preventDefault?.();void action(s=>port.input(s.handle,s.generation,{kind:'scroll',dx,dy}),true,{settle:true});},{passive:false});
 onLanguage();const dispose=()=>{if(disposed)return;doc.removeEventListener?.('mimi:language',onLanguage);img.removeEventListener?.('load',onImgLoad);stop();pointerOverlay.destroy();delete root.__mimiPointerOverlay;delete root.__mimiBrowserOpen;disposed=true;root.replaceChildren()};dispose.open=triggerOpen;return dispose;
}
