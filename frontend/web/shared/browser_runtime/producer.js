import {createBrowserPort} from './port.js';
import {mountBrowser} from './preview.js';
import {translator} from '../i18n.js';

const copy={connecting:['正在连接当前聊天浏览器…','Connecting to the current chat browser…'],unavailable:['当前聊天浏览器不可用','Browser unavailable for the current chat']};

// The selected native chat is a routing choice, never an authorization grant.
export function startBrowserProducer(ctx) {
 const doc=ctx.root.ownerDocument, status=doc.createElement('p');
 status.setAttribute('role','status'); (ctx.slots?.enterprise || ctx.root).append(status);
 let disposed=false, epoch=0, selected=null, statusKey='', activePresentationOff=null;
 const t=translator(copy,doc);
 const drawStatus=()=>{status.textContent=statusKey?t(statusKey):'';if(status.dataset)status.dataset.browserProducerStatus=statusKey||'ready';status.setAttribute?.('data-browser-producer-status',statusKey||'ready');};
 const setStatus=key=>{statusKey=key;drawStatus();};
 const onLanguage=()=>drawStatus();
 doc.addEventListener?.('mimi:language',onLanguage);
 const subject={principal:ctx.auth?.principal,profile:ctx.auth?.profile};
 const emit=config=>ctx.emit('enterprise:configure',{id:'browser_runtime',config});
 const validAuth=sid=>ctx.auth?.authenticated===true && ctx.auth.principal===subject.principal && ctx.auth.profile===subject.profile && Array.isArray(ctx.auth.allowed_sessions) && ctx.auth.allowed_sessions.includes(sid);
 const capture=async()=>{
  const value=await ctx.dispatch('chat:draft-capture');
  const sid=value?.session_id;
  if(typeof sid!=='string'||!sid.trim()||sid!==sid.trim()||!validAuth(sid))throw Error('current_chat_unavailable');
  return sid;
 };
 function retire() {
  epoch++;selected=null;activePresentationOff?.();activePresentationOff=null;emit({});setStatus('unavailable');
 }
 async function refresh(){
  const token=++epoch;selected=null;emit({});setStatus('connecting');
  try {
   const sid=await capture();if(disposed||token!==epoch)return;
   const port=createBrowserPort(ctx.http,sid), context=await port.context();
   if(disposed||token!==epoch)return;
   if(await capture()!==sid || disposed || token!==epoch)return;
   if(context.availability!=='available')throw Error('browser_unavailable');
   selected=sid;
   const guarded={};
   for(const name of ['open','status','takeover','release','renew','input','frame','pointer','pointerEvents','streamStatus','streamOffer','streamIce','streamMode','handoffRequest','handoffStatus','handoffResume','handoffCancel','downloads']) if(typeof port[name]==='function') guarded[name]=async(...args)=>{
    try {
     if(disposed||token!==epoch||selected!==sid||await capture()!==sid||disposed||token!==epoch)throw Error('browser_session_changed');
    } catch(error) { if(!disposed&&token===epoch)retire(); throw error; }
    try {
     const result=await port[name](...args);
     // A retired preview must receive late successful leases so it can disconnect them.
     if(!disposed&&token===epoch) {
      try {if(await capture()!==sid)retire();} catch {if(token===epoch)retire();}
     }
     return result;
    } catch(error){
     if(!disposed && token===epoch && (error?.status===401||error?.status===403||error?.status===410))retire();
     throw error;
    }
   };
   if(typeof port.subscribePointer==='function'){
    guarded.subscribePointer=(handle,generation,options={})=>{
     if(disposed||token!==epoch||selected!==sid)return ()=>{};
     return port.subscribePointer(handle,generation,{
      ...options,
      onError:error=>{
       if(!disposed&&token===epoch&&(error?.status===401||error?.status===403||error?.status===410))retire();
       options?.onError?.(error);
      },
     });
    };
   }
   if(typeof port.streamClose==='function') guarded.streamClose=(...args)=>port.streamClose(...args);
   guarded.disconnect=(...args)=>port.disconnect(...args);
   if(disposed||token!==epoch)return;
   let mountedPreview=null;
   const mountWithSync=(root,opts={})=>{
    const initialMode=doc?.documentElement?.dataset?.presentationMode==='performance'?'performance':'normal';
    const d=mountBrowser(root,{
     ...opts,
     pointerOptions:{streamMode:initialMode,...(opts.pointerOptions||{})},
     onControlChange:ctrl=>{
      opts.onControlChange?.(ctrl);
      if(!disposed && selected===sid){
       ctx.emit('browser:control-state',{
        session_id:sid,
        control_owner:ctrl?.human_takeover_active?'human':'agent',
        human_takeover_active:Boolean(ctrl?.human_takeover_active),
        generation:ctrl?.generation ?? null,
       });
      }
     },
    });
    mountedPreview=d;
    const wrapped=()=>{if(mountedPreview===d)mountedPreview=null;return d();};
    wrapped.open=d.open;
    wrapped.setStreamMode=d.setStreamMode;
    return wrapped;
   };
   const offPres=ctx.on?.('shell:presentation-mode',detail=>{
    if(disposed||token!==epoch||selected!==sid)return;
    const next=detail?.presentationMode==='performance'?'performance':'normal';
    void mountedPreview?.setStreamMode?.(next);
   });
   const prevRetireCleanup=activePresentationOff;
   prevRetireCleanup?.();
   activePresentationOff=offPres||null;
   setStatus('');emit({browser:guarded,mountBrowser:mountWithSync});
  } catch {if(!disposed&&token===epoch){selected=null;setStatus('unavailable');}}
 }
 const change=p=>{
  if(disposed || (p?.view && p.view!==ctx.prototype.get('view')))return;
  if(selected && p?.session_id===selected && validAuth(selected))return;
  retire();void refresh();
 };
 const onHandoffSettled=p=>{
  if(disposed)return;
  if(!selected || (p?.session_id && p.session_id===selected))void refresh();
 };
 const offs=[
  ctx.on('chat:session',change),
  ctx.on('chat:projection',change),
  ctx.on('shell:view',()=>{retire();void refresh();}),
  ctx.on('auth:stale',()=>retire()),
  ctx.on('auth:retired',()=>retire()),
  ctx.on('auth:restored',()=>{retire();void refresh();}),
  ctx.on('browser:handoff-resumed',onHandoffSettled),
  ctx.on('browser:handoff-cancelled',onHandoffSettled),
 ];
 void refresh();
 return ()=>{if(disposed)return;retire();disposed=true;offs.forEach(off=>off?.());doc.removeEventListener?.('mimi:language',onLanguage);status.remove();};
}
