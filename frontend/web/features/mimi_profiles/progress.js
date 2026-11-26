// Read-only managed work panel. No lifecycle action changes accepted work.
export function installManagedProgress(ctx) {
 const doc=ctx.root.ownerDocument, panel=doc.createElement('section');
 panel.className='mimi-progress'; panel.setAttribute('aria-live','polite');
 const css=doc.createElement('link'); css.rel='stylesheet'; css.href='/web/features/mimi_profiles/progress.css'; doc.head.append(css);
 const title=doc.createElement('strong'), body=doc.createElement('div'), button=doc.createElement('button');
 button.type='button';button.onclick=()=>refresh();panel.append(title,body,button);
 let disposed=false, generation=0, selection=null, timer=null, cached=null, error=false, fingerprint=null;
 const expanded=new Map();
 const sessionCache=new Map();
 const cacheKey=sel=>sel?`${sel.view}:${sel.sid}`:null;
 function saveCurrentCache(){
  const key=cacheKey(selection);
  if(!key||!cached)return;
  sessionCache.set(key,{cached,fingerprint,expanded:new Map(expanded)});
 }
 const en=()=>doc.documentElement.lang.toLowerCase().startsWith('en');
 const say=(zh,english)=>en()?english:zh;
 function mount(){const thread=ctx.slots.thread;if(thread?.parentElement && panel.parentElement!==thread.parentElement)thread.parentElement.insertBefore(panel,thread);}
 function label(parent,text){const e=doc.createElement('div');e.textContent=text;parent.append(e);}
 function render(){
  mount();panel.hidden=!selection;if(!selection)return;
  let focusKey=null;
  for(const d of body.querySelectorAll('details[data-progress-key]')){
   expanded.set(d.dataset.progressKey,d.open);
   if(d.contains(doc.activeElement))focusKey=d.dataset.progressKey;
  }
  title.textContent=say('后台任务','Background tasks');button.textContent=say('刷新进度','Refresh progress');body.replaceChildren();
  if(error){label(body,say('最新进度暂不可用，请刷新重试。','Latest progress is unavailable. Refresh to retry.'));const details=doc.createElement('details'), summary=doc.createElement('summary');summary.textContent=say('任务说明','About this task');details.append(summary);label(details,say('离开此页面本身不会取消任务。','Leaving this view does not itself cancel work.'));body.append(details);return;}
  if(!cached?.tasks?.length){label(body,say('此会话暂无可读取的后台任务。','No background tasks available for this session.'));return;}
  for(const task of cached.tasks){
   const row=doc.createElement('div');row.className='mimi-progress-row';
   const goal=doc.createElement('strong');goal.textContent=task.goal ?? say('任务标题未知','Task title unknown');row.append(goal);
   const phases={RESERVED:['已接收，等待执行','Accepted, queued'],RUNNING:['正在执行','Running'],STOPPING:['正在停止','Stopping'],RECONCILING:['正在核对执行状态','Reconciling'],TERMINAL:['执行结束，结果未验证','Finished, result unverified']};
   const phase=Object.hasOwn(phases,task.phase)?phases[task.phase]:null;
   const status=task.state==='verified'?say('结果已验证','Result verified'):task.state==='OPEN'&&task.admission_held&&task.phase==='RUNNING'?say(...phase):task.waiting_reason?say('等待处理','Waiting for action'):task.state==='CANCELLED'?say('已取消','Cancelled'):task.state==='OPEN'&&phase?say(...phase):say('状态未确认','Status not confirmed');
   label(row,`${status} · ${task.task_id}`);
   if(task.admission_held)label(row,say('新尝试已暂停准入；正在运行的尝试继续运行。','New attempts are held; any running attempt continues.'));
   const messages={WAIT_INPUT:['需要输入或检查结果，请查看会话中的任务要求。','Input or result review required; check the task instructions in this conversation.'],WAIT_DEPENDENCY:['等待依赖任务。','Waiting for a dependency.'],WAIT_ENVIRONMENT:['等待执行环境可用。','Waiting for the execution environment.'],UNKNOWN:['等待原因未知，请稍后刷新。','Waiting reason unknown; refresh later.'],WAIT_PROVIDER:['等待服务恢复，请稍后刷新。','Waiting for the provider; refresh later.'],WAIT_CAPABILITY:['等待所需能力可用。','Waiting for the required capability.'],WAIT_RESOURCE:['等待资源可用。','Waiting for resources.'],RECONCILING:['正在核对执行状态，请稍后刷新。','Reconciling execution; refresh later.'],RECEIPT_CONFLICT:['结果记录冲突，请检查任务。','Result receipt conflict; inspect the task.']};
   messages.WAIT_HOLD=['等待解除新尝试准入暂停。','Waiting for the admission hold to be released.'];
   if(messages[task.waiting_reason])label(row,say(...messages[task.waiting_reason]));
   for(const result of task.results || []){
    const details=doc.createElement('details'), heading=doc.createElement('summary');
    const key=task.task_id+':'+result.result_id;
    const state=result.verification==='verified'?say('已验证','Verified'):result.verification==='invalid'?say('无效','Invalid'):result.verification==='unverified'?say('未验证','Unverified'):say('验证未知','Verification unknown');
    heading.textContent=`${result.current===true?say('当前结果','Current result'):result.current===false?say('历史结果','Historical result'):say('结果时序未知','Result timing unknown')} · ${state}`;
    details.dataset.progressKey=key;details.open=expanded.get(key) ?? true;details.ontoggle=()=>expanded.set(key,details.open);details.append(heading);
    if(result.receipt_state==='available' && Array.isArray(result.summaries))for(const text of result.summaries){const content=doc.createElement('pre');content.textContent=text;details.append(content);}
    else label(details,result.receipt_state==='conflict'?say('结果摘要记录冲突。','Result summaries conflict.'):say('结果摘要不可用。','Result summary unavailable.'));
    row.append(details);
   }
   body.append(row);
  }
  if(focusKey){for(const d of body.querySelectorAll('details[data-progress-key]'))if(d.dataset.progressKey===focusKey){d.querySelector('summary')?.focus({preventScroll:true});break;}}
 }
 async function refresh(){
  clearTimeout(timer);if(disposed||!selection)return;
  const token=++generation, chosen={...selection};
  try{const data=await ctx.http('/api/features/mimi_progress/sessions/'+encodeURIComponent(chosen.sid));
   if(disposed||token!==generation||!selection||selection.sid!==chosen.sid||selection.view!==chosen.view)return;
   const next=JSON.stringify(data);if(error||next!==fingerprint){cached=data;fingerprint=next;error=false;saveCurrentCache();render();}
  }catch{if(disposed||token!==generation)return;if(!error){error=true;render();}}
  if(!disposed&&token===generation)timer=setTimeout(refresh,5000);
 }
 function select(p){if(!p || !['mimi','a3'].includes(p.view)||p.view!==ctx.prototype.get('view')||!p.session_id)return;
  if(selection?.view===p.view&&selection?.sid===p.session_id)return;
  saveCurrentCache();
  generation++;selection={view:p.view,sid:p.session_id};error=false;
  const restored=sessionCache.get(cacheKey(selection));
  if(restored){
   cached=restored.cached;fingerprint=restored.fingerprint;
   expanded.clear();for(const [k,v] of restored.expanded)expanded.set(k,v);
   render();
  }else{
   cached=null;fingerprint=null;expanded.clear();body.replaceChildren();panel.hidden=true;
  }
  void refresh();
 }
 const off=[ctx.on('chat:session',select),ctx.on('chat:projection',select),ctx.on('shell:view',()=>{saveCurrentCache();generation++;selection=null;cached=null;fingerprint=null;expanded.clear();clearTimeout(timer);panel.hidden=true;body.replaceChildren();}),ctx.on('shell:render-thread',mount)];
 const language=()=>{if(selection)render();};doc.addEventListener('mimi:language',language);panel.hidden=true;
 return ()=>{disposed=true;generation++;clearTimeout(timer);sessionCache.clear();off.forEach(fn=>fn());doc.removeEventListener('mimi:language',language);panel.remove();css.remove();};
}
