const uiError=key=>Object.assign(Error(key),{browserCopyKey:key});
const base='/api/features/browser_runtime/';
const exact=(v,keys)=>v && typeof v==='object' && !Array.isArray(v) && Object.keys(v).sort().join()===keys.slice().sort().join();
const str=x=>typeof x==='string' && !!x && x.trim()===x && x.length<=256 && !x.includes('\0');
const finite=x=>typeof x==='number' && Number.isFinite(x);
const POINTER_STATES=['idle','move','click','drag_start','drag_move','drag_end','stationary','paused','disconnected'];
export function validState(s) {
 return exact(s,['version','handle','generation','control','status','viewport']) && s.version==='browser-ui/1' && str(s.handle) && Number.isSafeInteger(s.generation) && s.generation>0 && ['agent','self','other'].includes(s.control) && ['confirmed','unknown','closed'].includes(s.status) && exact(s.viewport,['width','height']) && Number.isInteger(s.viewport.width) && s.viewport.width>0 && s.viewport.width<=2048 && Number.isInteger(s.viewport.height) && s.viewport.height>0 && s.viewport.height<=1536;
}
function validPointerSample(ptr) {
 if (!exact(ptr,['x','y','state','button_down','drag_origin','action_id','confirmed'])) return false;
 if (!finite(ptr.x) || !finite(ptr.y) || !POINTER_STATES.includes(ptr.state) || typeof ptr.button_down!=='boolean' || typeof ptr.confirmed!=='boolean') return false;
 if (ptr.drag_origin!==null && (!exact(ptr.drag_origin,['x','y']) || !finite(ptr.drag_origin.x) || !finite(ptr.drag_origin.y))) return false;
 if (ptr.action_id!==null && !str(ptr.action_id)) return false;
 return true;
}
export function validPointer(p) {
 if (!exact(p,['version','handle','generation','scene_generation','window_generation','owner','connected','mode','viewport','guest_cursor_suppressed','event_seq','timestamp_ms','pointer'])) return false;
 if (p.version!=='browser-pointer/1' || !str(p.handle)) return false;
 if (!Number.isSafeInteger(p.generation) || p.generation<=0) return false;
 if (!Number.isSafeInteger(p.scene_generation) || p.scene_generation<0) return false;
 if (!Number.isSafeInteger(p.window_generation) || p.window_generation<0) return false;
 if (!['agent','human','none'].includes(p.owner) || typeof p.connected!=='boolean') return false;
 if (!['normal','performance'].includes(p.mode) || typeof p.guest_cursor_suppressed!=='boolean') return false;
 if (p.guest_cursor_suppressed && (p.owner!=='agent' || !p.connected)) return false;
 if (!Number.isSafeInteger(p.event_seq) || p.event_seq<0 || !Number.isSafeInteger(p.timestamp_ms) || p.timestamp_ms<0) return false;
 if (!exact(p.viewport,['width','height']) || !Number.isInteger(p.viewport.width) || p.viewport.width<=0 || p.viewport.width>2048 || !Number.isInteger(p.viewport.height) || p.viewport.height<=0 || p.viewport.height>1536) return false;
 return validPointerSample(p.pointer);
}
const unsigned=value=>Number.isSafeInteger(value)&&value>=0;
const eventFields=['seq','monotonic_ms','timestamp_ms','scene_generation','window_generation','source_kind'];
const terminalBatch=batch=>!batch.connected||batch.owner!=='agent'||['paused','disconnected'].includes(batch.pointer.state);
const terminalHTTP=error=>[401,403,409,410].includes(error?.status);

export function validPointerBatch(batch) {
 if (!batch || batch.version!=='browser-pointer-batch/1') return false;
 const {monotonic_ms, dropped_move_count, events, ...latest}=batch;
 if (!validPointer({...latest,version:'browser-pointer/1'}) || !finite(monotonic_ms) || monotonic_ms<0
     || !unsigned(dropped_move_count) || !Array.isArray(events) || events.length>256) return false;
 let seq=0,time=0;
 for (const event of events) {
  if (!event || !eventFields.every(field=>Object.hasOwn(event,field))) return false;
  const {seq:next,monotonic_ms:when,timestamp_ms,scene_generation,window_generation,source_kind,...sample}=event;
  if (!unsigned(next) || next<=seq || next>batch.event_seq || !finite(when) || when<time || when>monotonic_ms
      || ![timestamp_ms,scene_generation,window_generation].every(unsigned) || !validPointerSample(sample)
      || !['observed_execution','lifecycle','unconfirmed_execution'].includes(source_kind)) return false;
  seq=next;
  time=when;
 }
 return !events.length || seq===batch.event_seq;
}

function waitForPointerPoll(signal, ms) {
 if (signal.aborted) return Promise.resolve();
 return new Promise(resolve=>{
  const finish=()=>{
   clearTimeout(timer);
   signal.removeEventListener('abort',finish);
   resolve();
  };
  const timer=setTimeout(finish,ms);
  signal.addEventListener('abort',finish,{once:true});
 });
}

export function drainPointerEvents(read,{sinceSeq=0,onBatch,onError,signal,pollMs=100}) {
 return (async()=>{
  let cursor=sinceSeq;
  try {
   while (!signal.aborted) {
    const batch=await read(cursor,signal);
    if (signal.aborted) return;
    onBatch(batch);
    if (terminalBatch(batch)) return;
    cursor=batch.event_seq;
    if (batch.events.length<256) await waitForPointerPoll(signal,pollMs);
   }
  } catch (error) {
   if (!signal.aborted) onError?.(error);
  }
 })();
}

async function consumePointerStream(path, signal, onBatch) {
 const response=await fetch(path,{headers:{Accept:'text/event-stream'},credentials:'same-origin',signal});
 if (!response.ok || !response.headers.get('content-type')?.startsWith('text/event-stream') || !response.body) {
  throw Object.assign(uiError('浏览器状态无效'),{status:response.status});
 }
 const reader=response.body.getReader(), decoder=new TextDecoder();
 let pending='';
 try {
  while (!signal.aborted) {
   const {done,value}=await reader.read();
   if (done) return false;
   pending+=decoder.decode(value,{stream:true});
   let boundary;
   while ((boundary=pending.indexOf('\n\n'))!==-1) {
    const block=pending.slice(0,boundary);
    pending=pending.slice(boundary+2);
    if (block===': end') return true;
    if (block.startsWith('event: pointer\ndata: ') &&
        !onBatch(JSON.parse(block.slice('event: pointer\ndata: '.length)))) return false;
    if (signal.aborted) return false;
   }
   if (pending.length>2_000_000) throw uiError('浏览器状态无效');
  }
  return false;
 } finally {
  await reader.cancel().catch(()=>{});
  reader.releaseLock();
 }
}

export function frameBytes(result) {
 if (!exact(result,['state','frame']) || !validState(result.state)) throw uiError('浏览器帧无效');
 const f=result.frame,v=result.state.viewport;
 if (!exact(f,['mime','data_base64','width','height']) || f.mime!=='image/png' || typeof f.data_base64!=='string' || f.data_base64.length>5592408 || f.width!==v.width || f.height!==v.height) throw uiError('浏览器帧无效');
 let raw;try { raw=atob(f.data_base64); } catch { throw uiError('浏览器帧无效'); }
 if (btoa(raw)!==f.data_base64 || raw.length<24 || raw.length>4194304) throw uiError('浏览器帧无效');
 const bytes=Uint8Array.from(raw,c=>c.charCodeAt(0)),view=new DataView(bytes.buffer);
 if ([137,80,78,71,13,10,26,10,0,0,0,13,73,72,68,82].some((n,i)=>bytes[i]!==n) || view.getUint32(16)!==v.width || view.getUint32(20)!==v.height) throw uiError('浏览器帧无效');
 return bytes;
}
export function createBrowserPort(http, sessionId) {
 const post=(name,body,extra={})=>http(base+name,{method:'POST',body,...extra});
 const call=async(name,body)=>{const r=await post(name,body);if(!validState(r) || (body.handle && r.handle!==body.handle) || (['input','renew'].includes(name) && r.generation!==body.generation) || (['takeover','release'].includes(name) && r.status==='confirmed' && r.generation!==body.generation+1))throw uiError('浏览器状态无效');return r};
 const checkBatch=(batch,handle,generation,cursor)=>{
  if (!validPointerBatch(batch) || batch.handle!==handle || batch.generation!==generation ||
      batch.event_seq<cursor || batch.events.some(event=>event.seq<=cursor)) throw uiError('浏览器状态无效');
  return batch;
 };
 const pointerEvents=async(handle,generation,sinceSeq=0,signal)=>{
  const result=await post('pointer/events',{handle,generation,since_seq:sinceSeq},{signal});
  return checkBatch(result,handle,generation,sinceSeq);
 };
 function subscribePointer(handle,generation,{sinceSeq=0,onBatch,onError,signal}={}) {
  const controller=new AbortController();
  const stop=()=>controller.abort();
  if (signal?.aborted) stop();
  else signal?.addEventListener('abort',stop,{once:true});
  const active=controller.signal;
  let cursor=sinceSeq;
  const run=async()=>{
   try {
    while (!active.aborted) {
     const query=new URLSearchParams({handle,generation,since_seq:cursor});
     let terminal=false;
     const continued=await consumePointerStream(base+'pointer/stream?'+query,active,batch=>{
      if (active.aborted) return false;
      checkBatch(batch,handle,generation,cursor);
      cursor=batch.event_seq;
      onBatch(batch);
      terminal=terminalBatch(batch);
      return !terminal;
     });
     if (terminal || active.aborted) return;
     if (!continued) break;
    }
   } catch (error) {
    if (active.aborted) return;
    if (terminalHTTP(error)) {onError?.(error);return;}
   }
   await drainPointerEvents((seq,abort)=>pointerEvents(handle,generation,seq,abort),
     {sinceSeq:cursor,onBatch,onError,signal:active});
  };
  void run().finally(()=>signal?.removeEventListener('abort',stop));
  return stop;
 }
 return {
  context:async()=>{const r=await post('context',{session_id:sessionId});if(!exact(r,['version','session_id','availability'])||r.version!=='browser-ui/1'||r.session_id!==sessionId||!['available','unconfigured','paused'].includes(r.availability))throw uiError('浏览器上下文无效');return r},
  open:()=>call('open',{session_id:sessionId}),
  status:handle=>call('status',{handle}),
  takeover:(handle,generation)=>call('takeover',{handle,generation}),
  release:(handle,generation)=>call('release',{handle,generation}),
  renew:(handle,generation)=>call('renew',{handle,generation}),
  pointerEvents,
  subscribePointer,
  pointer:async(handle,generation)=>{const r=await post('pointer',{handle,generation});if(!validPointer(r)||r.handle!==handle)throw uiError('浏览器状态无效');return r},
  input:(handle,generation,event)=>call('input',{handle,generation,...event}),
  navigate:url=>post('navigate',{session_id:sessionId,url}),
  frame:async(handle,generation)=>{const r=await post('frame',{handle,generation});const bytes=frameBytes(r);if(r.state.handle!==handle || r.state.generation!==generation || r.state.status!=='confirmed')throw uiError('浏览器帧已失效');return {state:r.state,bytes}},
  streamStatus:(handle,generation)=>post('stream/status',{handle,generation}),
  streamOffer:(handle,generation,{sdp,type='offer',mode=null}={})=>post('stream/offer',mode?{handle,generation,type,sdp,mode}:{handle,generation,type,sdp}),
  streamIce:(handle,peerId,candidate)=>post('stream/ice',{handle,peer_id:peerId,candidate}),
  streamMode:(handle,generation,mode)=>post('stream/mode',{handle,generation,mode}),
  streamClose:(handle,peerId)=>post('stream/close',{handle,peer_id:peerId},{keepalive:true}),
  disconnect:async(handle,generation)=>{const r=await post('disconnect',{handle,generation},{keepalive:true});if(!exact(r,['released'])||typeof r.released!=='boolean')throw uiError('浏览器断开回执无效');return r},
  handoffRequest:(opts={})=>post('handoff/request',{session_id:sessionId,...opts}),
  handoffStatus:()=>post('handoff/status',{session_id:sessionId}),
  handoffResume:(handoffId,extra={})=>post('handoff/resume',{session_id:sessionId,handoff_id:handoffId,...extra}),
  handoffCancel:(handoffId,extra={})=>post('handoff/cancel',{session_id:sessionId,handoff_id:handoffId,...extra}),
  downloads:(environmentId=null)=>post('downloads',environmentId?{session_id:sessionId,environment_id:environmentId}:{session_id:sessionId}),
 };
}
