const uiError=key=>Object.assign(Error(key),{browserCopyKey:key});
const base='/api/features/browser_runtime/';
const exact=(v,keys)=>v && typeof v==='object' && !Array.isArray(v) && Object.keys(v).sort().join()===keys.slice().sort().join();
const str=x=>typeof x==='string' && !!x && x.trim()===x && x.length<=256 && !x.includes('\0');
export function validState(s) {
 return exact(s,['version','handle','generation','control','status','viewport']) && s.version==='browser-ui/1' && str(s.handle) && Number.isSafeInteger(s.generation) && s.generation>0 && ['agent','self','other'].includes(s.control) && ['confirmed','unknown','closed'].includes(s.status) && exact(s.viewport,['width','height']) && Number.isInteger(s.viewport.width) && s.viewport.width>0 && s.viewport.width<=2048 && Number.isInteger(s.viewport.height) && s.viewport.height>0 && s.viewport.height<=1536;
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
 return {
  context:async()=>{const r=await post('context',{session_id:sessionId});if(!exact(r,['version','session_id','availability'])||r.version!=='browser-ui/1'||r.session_id!==sessionId||!['available','unconfigured','paused'].includes(r.availability))throw uiError('浏览器上下文无效');return r},
  open:()=>call('open',{session_id:sessionId}),
  status:handle=>call('status',{handle}),
  takeover:(handle,generation)=>call('takeover',{handle,generation}),
  release:(handle,generation)=>call('release',{handle,generation}),
  renew:(handle,generation)=>call('renew',{handle,generation}),
  input:(handle,generation,event)=>call('input',{handle,generation,...event}),
  frame:async(handle,generation)=>{const r=await post('frame',{handle,generation});const bytes=frameBytes(r);if(r.state.handle!==handle || r.state.generation!==generation || r.state.status!=='confirmed')throw uiError('浏览器帧已失效');return {state:r.state,bytes}},
  disconnect:async(handle,generation)=>{const r=await post('disconnect',{handle,generation},{keepalive:true});if(!exact(r,['released'])||typeof r.released!=='boolean')throw uiError('浏览器断开回执无效');return r},
  handoffRequest:(opts={})=>post('handoff/request',{session_id:sessionId,...opts}),
  handoffStatus:()=>post('handoff/status',{session_id:sessionId}),
  handoffResume:(handoffId,extra={})=>post('handoff/resume',{session_id:sessionId,handoff_id:handoffId,...extra}),
  handoffCancel:(handoffId,extra={})=>post('handoff/cancel',{session_id:sessionId,handoff_id:handoffId,...extra}),
  downloads:(environmentId=null)=>post('downloads',environmentId?{session_id:sessionId,environment_id:environmentId}:{session_id:sessionId}),
 };
}
