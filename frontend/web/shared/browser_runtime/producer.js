import {createBrowserPort} from './port.js';
import {mountBrowser} from './preview.js';
import {translator} from '../i18n.js';

const copy={connecting:['正在连接当前聊天浏览器…','Connecting to the current chat browser…'],unavailable:['当前聊天浏览器不可用','Browser unavailable for the current chat']};

// The selected native chat is a routing choice, never an authorization grant.
export function startBrowserProducer(ctx) {
 const doc=ctx.root.ownerDocument, status=doc.createElement('p');
 status.setAttribute('role','status'); (ctx.slots?.enterprise || ctx.root).append(status);
 let disposed=false, epoch=0, selected=null, statusKey='';
 const t=translator(copy,doc);
 const drawStatus=()=>{status.textContent=statusKey ? t(statusKey) : '';};
 const setStatus=key=>{statusKey=key;drawStatus();};
 const onLanguage=()=>drawStatus();
 doc.addEventListener?.('mimi:language',onLanguage);
 const safeError=(error,code)=>{
  // Keep the original error and status for callers; the preview renders only this copy key.
  if(error && typeof error==='object')try{error.browserCopyKey='浏览器状态未确认';if(error.browserCopyKey==='浏览器状态未确认')return error;}catch{}
  return Object.assign(Error(code),{browserCopyKey:'浏览器状态未确认'},Number.isInteger(error?.status)?{status:error.status}:{});
 };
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
  epoch++;selected=null;emit({});setStatus('unavailable');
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
   for(const name of ['open','status','takeover','release','renew','input','frame']) guarded[name]=async(...args)=>{
    try {
     if(disposed||token!==epoch||selected!==sid||await capture()!==sid||disposed||token!==epoch)throw Error('browser_session_changed');
    } catch(error) { if(!disposed&&token===epoch)retire(); throw safeError(error,'browser_session_changed'); }
    try {
     const result=await port[name](...args);
     // A retired preview must receive late successful leases so it can disconnect them.
     if(!disposed&&token===epoch) {
      try {if(await capture()!==sid)retire();} catch {if(token===epoch)retire();}
     }
     return result;
    } catch(error){
     if(!disposed && token===epoch && (error?.status===401||error?.status===403||error?.status===410))retire();
     throw safeError(error,'browser_operation_unavailable');
    }
   };
   guarded.disconnect=(...args)=>port.disconnect(...args);
   if(disposed||token!==epoch)return;
   setStatus('');emit({browser:guarded,mountBrowser});
  } catch {if(!disposed&&token===epoch){selected=null;setStatus('unavailable');}}
 }
 const change=p=>{
  if(disposed || (p?.view && p.view!==ctx.prototype.get('view')))return;
  if(selected && p?.session_id===selected && validAuth(selected))return;
  retire();void refresh();
 };
 const offs=[ctx.on('chat:session',change),ctx.on('chat:projection',change),ctx.on('shell:view',()=>{retire();void refresh();}),ctx.on('auth:stale',()=>retire()),ctx.on('auth:retired',()=>retire()),ctx.on('auth:restored',()=>{retire();void refresh();})];
 void refresh();
 return ()=>{if(disposed)return;retire();disposed=true;offs.forEach(off=>off?.());doc.removeEventListener?.('mimi:language',onLanguage);status.remove();};
}
