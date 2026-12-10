import {installManagedProgress} from './progress.js';
// I0 optional extension: Core routes; U01 still owns history, drafts and sends.
const states=new WeakMap();
const words={zh:{history_error:'历史暂不可用',history_retry:'重试回读',connect:'连接席位',retry:'重试连接',new:'新会话',ready:'在线',active:'已连接',mimi:'秘秘',a3:'维修',admission_unconfigured:'消息入口未配置',issuer_unconfigured:'消息授权未配置',configured:'在线',pending_native:'等待创建',unknown_native_outcome:'创建结果未知，请重试回读',conflict:'会话冲突',revoked:'已撤权',disabled:'未配置',unavailable:'不可用',error:'连接失败，请重试'},en:{history_error:'History unavailable',history_retry:'Retry history',connect:'Connect seats',retry:'Retry connection',new:'New session',ready:'Ready',active:'Connected',mimi:'Mimi',a3:'Repair',admission_unconfigured:'Message entry is not configured',issuer_unconfigured:'Message authorization is not configured',configured:'Ready',pending_native:'Pending creation',unknown_native_outcome:'Creation outcome unknown; retry readback',conflict:'Session conflict',revoked:'Access revoked',disabled:'Not configured',unavailable:'Unavailable',error:'Connection failed; retry'}};
const text=k=>words[document.documentElement.lang.toLowerCase().startsWith('en')?'en':'zh'][k] || k;
const base='/api/features/mimi_profiles';
const current=ctx=>['mimi','a3'].includes(ctx.prototype.get('view'))?ctx.prototype.get('view'):'mimi';
function key(s,slot){let k=s.storage.getItem(s.prefix+slot);if(!k){k=crypto.randomUUID();s.storage.setItem(s.prefix+slot,k);}return k;}
const ACTIVE_RUN_STATUSES=new Set(['submitting','running','stopping']);
function hasActiveRun(s,bot,sid){
 const live=s.liveRuns?.get(bot);
 return Boolean(live && live.session_id===sid && ACTIVE_RUN_STATUSES.has(live.status));
}
async function refresh(ctx,bootstrap=false){
 const s=states.get(ctx);
 if(bootstrap)await ctx.http(base+'/bootstrap',{method:'POST',body:{request_key:key(s,'bootstrap')}});
 const result=await ctx.http(base+'/bindings');s.routes=result.routes;s.bindings=result.bindings;s.chatEntry=result.chat_entry;
 for(const bot of ['mimi','a3']){
  const rows=s.routes.filter(r=>r.bot_id===bot&&r.state==='active'&&r.available);
  const selected=s.storage.getItem(s.prefix+'selected:'+bot);
  const route=rows.find(r=>r.native_sid===selected)||rows[0];
  if(route){
   if(hasActiveRun(s,bot,route.native_sid)){delete s.errors[bot];continue;}
   try{const opened=await ctx.dispatch('chat:open',{view:bot,session_id:route.native_sid,background:true});if(!opened)throw Error('HISTORY_UNAVAILABLE');delete s.errors[bot];}
   catch(error){s.errors[bot]=error.code||'HISTORY_UNAVAILABLE';}
  }
 }
 s.render();return {errors:{...s.errors}};
}
export default {id:'mimi_profiles',async mount(ctx){
 const style=document.createElement('link');style.rel='stylesheet';style.href='/web/features/mimi_profiles/style.css';document.head.append(style);
 const storage=ctx.root.ownerDocument.defaultView.sessionStorage;
 const s={storage,prefix:'ui26-profiles:'+JSON.stringify([ctx.auth.principal,ctx.auth.profile])+':',routes:[],bindings:{},errors:{},liveRuns:new Map(),lastSig:null};states.set(ctx,s);
 const panel=document.createElement('span');panel.dataset.profileStatus='';panel.setAttribute('role','status');
 s.render=()=>{
  const bot=ctx.prototype.get('view');
  if(!['mimi','a3'].includes(bot)){s.lastSig=null;panel.remove();return;}
  const small=ctx.slots.ident?.querySelector('small');if(!small)return;
  const rows=s.routes.filter(r=>r.bot_id===bot);
  const route=rows.find(r=>r.native_sid===storage.getItem(s.prefix+'selected:'+bot))||rows[0];
  const status=route?.available===false?'disabled':route?.state||(s.bindings[bot]?'pending_native':'disabled');
  const lang=document.documentElement.lang.toLowerCase().startsWith('en')?'en':'zh';
  const sig=JSON.stringify([bot,status,Boolean(route),Boolean(s.chatEntry?.configured),s.chatEntry?.reason||'',s.errors[bot]||'',lang]);
  if(s.lastSig===sig && panel.parentElement===small)return;
  s.lastSig=sig;
  const restoreFocus=panel.contains(document.activeElement);
  panel.replaceChildren();panel.dataset.profileBot=bot;panel.dataset.routeState=status;
  const label=document.createElement('span');
  if(s.errors[bot]){
   label.textContent=`${text(bot)} · ${text('history_error')}`;
  }else if(status==='active' && s.chatEntry?.configured){
   label.textContent=text('ready');
  }else{
   label.textContent=`${text(bot)} · ${text(status)}`;
   if(status==='active')label.textContent+=` · ${text(s.chatEntry?.reason||'admission_unconfigured')}`;
  }
  panel.dataset.historyError=s.errors[bot]||'';
  panel.append(label);
  if(s.errors[bot]){const retry=document.createElement('button');retry.type='button';retry.textContent=text('history_retry');retry.onclick=()=>refresh(ctx).catch(()=>ctx.ui.toast(text('error')));panel.append(retry);}
  if(!route || ['pending_native','unknown_native_outcome','unavailable','failed'].includes(status)){
   const retry=document.createElement('button');retry.type='button';retry.textContent=text(route?'retry':'connect');
   retry.onclick=()=>refresh(ctx,true).catch(()=>ctx.ui.toast(text('error')));panel.append(retry);
  }
  small.replaceChildren(panel);
  if(restoreFocus)panel.querySelector('button')?.focus({preventScroll:true});
 };
 const off=[
  ctx.on('chat:session',p=>{if(['mimi','a3'].includes(p?.view)){storage.setItem(s.prefix+'selected:'+p.view,p.session_id);const prev=s.liveRuns.get(p.view);if(prev&&prev.session_id!==p.session_id)s.liveRuns.delete(p.view);s.render();}}),
  ctx.on('chat:projection',p=>{if(['mimi','a3'].includes(p?.view)&&p.session_id){s.liveRuns.set(p.view,{session_id:p.session_id,status:p.status||'idle'});}queueMicrotask(s.render);}),
  ctx.on('chat:recovered',p=>{if(p?.session_id){for(const [bot,live] of s.liveRuns){if(live.session_id===p.session_id)live.status=p.status||'idle';}}}),
  ...['shell:view','shell:render-thread'].map(name=>ctx.on(name,()=>queueMicrotask(s.render))),
 ];
 document.addEventListener('mimi:language',s.render);
 const disposeProgress=installManagedProgress(ctx);
 try{await refresh(ctx,true);}catch{try{ctx.ui.toast(text('error'));s.render();}catch(error){disposeProgress();throw error;}}
 return()=>{disposeProgress();off.forEach(fn=>fn());document.removeEventListener('mimi:language',s.render);panel.remove();style.remove();states.delete(ctx);};
},actions:{'profiles:refresh':(_,ctx)=>refresh(ctx),'profiles:new':async(p,ctx)=>{
 const s=states.get(ctx),bot=current(ctx),slot='new:'+bot;
 const result=await ctx.http(`${base}/${bot}/sessions`,{method:'POST',body:{request_key:key(s,slot),...(p?.title?{title:p.title}:{})}});
 if(result.route?.state!=='active'||!result.session)throw Object.assign(new Error(text(result.route?.state||'unavailable')),{code:'SESSION_INACTIVE'});
 s.storage.removeItem(s.prefix+slot);
 await ctx.dispatch('chat:open',{view:bot,session_id:result.session.id});
 await refresh(ctx);return result;
}}};

export async function fetchProfileModelRouting(ctx) {
  return ctx.http(`${base}/model-routing`);
}
