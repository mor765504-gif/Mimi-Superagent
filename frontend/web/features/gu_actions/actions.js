// U14 action semantics. U13 alone validates markup and owns state/expressions.
const clone=value=>structuredClone(value);
const keyOf=e=>JSON.stringify([e.session_id,e.message_id,e.block_id,e.action_key]);
export function enabled(b) {
 return b?.action_ready!==false && b?.actions_enabled===true && b.valid===true && b.closed===true && b.status==='complete';
}
export function actionKind(action) {
 const kinds=['turn','copy'].filter(k=>action?.[k]!=null);
 if(kinds.length!==1 || typeof action[kinds[0]]!=='string') throw new Error('按钮须明确声明一个 turn 或 copy 动作');
 return kinds[0];
}
export function turnText(turn,state) {
 return `${turn}\n\n当前控件状态：${JSON.stringify(state)}`;
}
export function plainBlock(b) {
 const body=(b?.plain_text||b?.raw_markup||'').split('\n').filter(line=>!line.startsWith('可以回我：')&&line!=='（在面板里打开可以直接点）').join('\n').trim();
 if(!enabled(b)) return `${body}\n（本块未成功完成，动作不可用）`;
 const lines=[body];
 for(const [key,action] of Object.entries(b.actions||{})) {
  try {
   const kind=actionKind(action);
   lines.push(kind==='turn'?`可以回复以下完整文字（动作 ${key}）：\n${turnText(action.turn,b.state)}`:`可复制内容（动作 ${key}，不会发送消息）：\n${action.copy}`);
  } catch {lines.push(`动作 ${key} 声明冲突或缺失，不可执行`)}
 }
 return lines.join('\n\n');
}
export function createActionController({getBlock,authorize,submit,lookup,writeText,notify=()=>{}}) {
 const entries=new Map();
 async function reconcile(entry) {
  try { const receipt=await lookup(entry.envelope);entry.receipt=receipt;return receipt; }
  catch(error) {entry.receipt={status:'unknown',error:error.message};return entry.receipt}
 }
 async function execute(envelope) {
  const entry={envelope};entries.set(keyOf(envelope),entry);
  entry.promise=(async()=>{
   try {entry.receipt=await submit(envelope);return entry.receipt}
   catch(error){
    if(error.status>=400&&error.status<500){entries.delete(keyOf(envelope));throw error}
    entry.error=error;return reconcile(entry)
   }
  })();
  try {return await entry.promise} finally {delete entry.promise}
 }
 return {
  async click(payload) {
   const d=payload.dataset||payload.element?.dataset||{};
   if(!d.sessionId||!d.messageId||!d.blockId||!d.k||d.stateRevision==null) throw new Error('缺少原始 UI 动作身份');
   if(!authorize(d.sessionId)) throw new Error('当前身份无权操作此会话');
   const b=getBlock(d.sessionId,d.messageId,d.blockId);
   if(!enabled(b)) throw new Error('生成尚未成功完成或 UI 校验失败');
   if(!Number.isSafeInteger(Number(d.stateRevision))||Number(d.stateRevision)!==b.state_revision) throw new Error('控件状态已更新，请使用当前按钮');
   const action=b.actions?.[d.k],kind=actionKind(action);
   const envelope={kind,session_id:b.session_id,message_id:b.message_id,block_id:b.block_id,state_revision:b.state_revision,action_key:d.k,
    request_key:JSON.stringify([b.session_id,b.message_id,b.block_id,b.state_revision,d.k,kind])};
   if(kind==='copy') {
    try{await writeText(action.copy);notify('已复制');return {...envelope,status:'copied'}}
    catch(error){notify('复制失败：'+error.message);throw error}
   }
   const prior=entries.get(keyOf(envelope));
   if(prior?.promise) return prior.promise;
   if(prior && ['unknown','sending','pending'].includes(prior.receipt?.status)) return reconcile(prior);
   if(prior?.envelope.state_revision===b.state_revision) return prior.receipt;
   return execute(clone(envelope));
  },
 };
}
// App can only resize its own opaque sandbox. No message is dispatched as a tool/action.
export function resizeApp(event,root) {
 if(event.data?.gu!=='h'||typeof event.data.h!=='number'||!Number.isFinite(event.data.h)||!event.source) return false;
 const frame=[...root.querySelectorAll('iframe.gu-app')].find(f=>f.contentWindow===event.source);
 if(!frame || frame.getAttribute('sandbox')!=='allow-scripts') return false;
 const height=Math.min(640,Math.max(48,Math.ceil(event.data.h)));
 frame.style.height=height+'px';return true;
}

// Scheduling metadata only. Draft values remain owned by the U13 store.
export function createControlQueue({write}) {
 const pending=new Map(), idle=[];
 let active=null, timer=null, paused=null, disposed=false;
 function settleIdle() {
  if(active||pending.size)return;
  for(const waiter of idle.splice(0))waiter.resolve();
 }
 function stop(error) {
  paused=error;
  for(const item of pending.values())for(const w of item.waiters)w.reject(error);
  pending.clear();
  for(const waiter of idle.splice(0))waiter.reject(error);
 }
 function pump() {
  clearTimeout(timer);timer=null;
  if(active||paused||disposed)return;
  const now=Date.now();
  const ready=[...pending].find(([,item])=>item.at<=now);
  if(!ready) {
   if(pending.size)timer=setTimeout(pump,Math.max(0,Math.min(...[...pending.values()].map(x=>x.at))-now));
   else settleIdle();
   return;
  }
  const [name,item]=ready;pending.delete(name);active=item;
  Promise.resolve().then(()=>{
   if(disposed)throw paused;
   return write(item.value);
  }).then(result=>{
   for(const w of item.waiters)w.resolve(result);
   active=null;pump();
  },error=>{
   for(const w of item.waiters)w.reject(error);
   active=null;if(!disposed)stop(error);
  });
 }
 return {
  get paused(){return paused},
  enqueue(name,value,delay=0) {
   if(disposed||paused)return Promise.reject(paused||Error('UI queue unmounted'));
   const previous=pending.get(name);
   const promise=new Promise((resolve,reject)=>{
    pending.set(name,{value,at:Date.now()+delay,waiters:[...(previous?.waiters||[]),{resolve,reject}]});
   });
   pump();return promise;
  },
  flush() {
   if(paused||disposed)return Promise.reject(paused||Error('UI queue unmounted'));
   for(const item of pending.values())item.at=0;
   const promise=new Promise((resolve,reject)=>idle.push({resolve,reject}));pump();return promise;
  },
  resume(){if(!disposed)paused=null},
  dispose(){
   if(disposed)return;
   disposed=true;clearTimeout(timer);timer=null;
   // Retire only unsent work and barriers. The issued write keeps its own result.
   stop(Object.assign(Error('UI queue unmounted'),{code:'AUTH_RETIRED'}));
  },
 };
}

export function recordText(record) {
 if(Array.isArray(record.segments)) {
  return record.segments.map(segment=>segment.kind==='ui'
   ? plainBlock(record.blocks.find(b=>b.block_id===segment.block_id))+(record.content.slice(segment.start,segment.end).endsWith('\n')?'\n':'')
   : record.content.slice(segment.start,segment.end)).join('');
 }
 return [record.text||'',...(record.blocks||[]).map(plainBlock)].filter(Boolean).join('\n\n');
}
