import {createMetrics} from './metrics.mjs';
export const requiredCases=Object.freeze([10000,50000,100000].flatMap(size=>[50,200].map(rate=>[size,rate])));
const p95=a=>a.length?[...a].sort((a,b)=>a-b)[Math.ceil(a.length*.95)-1]:null;
// Arrival is captured before native SSE decoding / ChatSession.apply / U01 projection.
// Raw renderer timestamps remain available; only this derived view rebases receipt.
export function collectFinal({observations,inputs,active,u01Samples=[]}){
 const errors=[],byID=new Map(),wire=new Set(),metric=createMetrics();
 for(const i of inputs){
  if(wire.has(i.wire_seq))errors.push('duplicate wire seq');wire.add(i.wire_seq);
  if(i.event_ids.length!==1)errors.push('wire event requires exactly one renderer event');
  for(const id of i.event_ids){if(byID.has(id))errors.push('duplicate renderer binding');byID.set(id,i);}
 }
 for(const o of observations){
  if(o.phase==='event_received'){
   const input=byID.get(o.event_id);
   if(!input||input.arrival_at>o.at||input.presentation_key!==o.presentation_key)errors.push('missing/invalid pre-U01 arrival');
   metric.observe({...o,at:input?.arrival_at??o.at});
  }else metric.observe(o);
 }
 for(const i of inputs)for(const phase of ['session_apply','u01_emit_and_projection']){
  const slices=u01Samples.filter(s=>s.wire_seq===i.wire_seq&&s.phase===phase);
  if(slices.length!==1||!Number.isFinite(slices[0]?.duration_ms)||slices[0]?.duration_ms<0)errors.push('missing/invalid U01 active coverage');
 }
 const summary=metric.summary(),frames=new Map();
 for(const o of observations.filter(o=>o.phase==='patch_end')){
  if(!Number.isFinite(o.raf_timestamp)||o.frame_id!==o.raf_timestamp)errors.push('non-native patch frame');
  const key=JSON.stringify([o.raf_timestamp,o.presentation_key]);frames.set(key,(frames.get(key)||0)+1);
  for(const id of o.event_ids||[]){
   const i=byID.get(id),cursor=o.render_event_cursor??o.through_event_id;
   const atCursor=byID.get(cursor);
   if(!i||!Number.isInteger(cursor)||id>cursor||!atCursor||o.prefix_end_utf16!==atCursor.prefix_utf16)errors.push('exact prefix cursor mismatch');
  }
 }
 const waits=summary.commits.map(c=>({...c,...byID.get(c.event_id)}));
 // Full native callback elapsed includes shell beforeChange/changed and forced layout,
 // which renderer work_slice deliberately does not cover. Charge callbacks without
 // renderer observations (including shell follow-scroll) to the most recent jobs.
 // This is conservative: shared callbacks are charged in full to each affected job.
 const activeJobs=new Map();let lastJobs=[];
 for(const o of observations.filter(o=>o.phase==='work_slice'&&o.stage==='compile')){
  const key=JSON.stringify([o.presentation_key,o.scheduler_job_id??o.job_id]);
  activeJobs.set(key,(activeJobs.get(key)||0)+(o.active_js_ms??o.duration_ms??0));
 }
 for(const sample of active.samples){
  const segment=observations.slice(sample.observationIndex??0,sample.after?.observationIndex??0);
  const jobs=[...new Set(segment.filter(o=>o.presentation_key&&(o.scheduler_job_id??o.job_id)!=null).map(o=>JSON.stringify([o.presentation_key,o.scheduler_job_id??o.job_id])))];
  if(jobs.length)lastJobs=jobs;
  for(const key of jobs.length?jobs:lastJobs)activeJobs.set(key,(activeJobs.get(key)||0)+sample.activeCallbackMs);
 }
 // Attribute measured Session.apply + the entire U01 sender emission/projection
 // to the exact first patch that acknowledges each input. Never use wall idle time.
 const commitBySeq=new Map(summary.commits.map(c=>[byID.get(c.event_id)?.wire_seq,c]));
 for(const slice of u01Samples){
  const c=commitBySeq.get(slice.wire_seq);if(!c)continue;
  // metrics uses the renderer job key; inclusive jobs use the scheduler when supplied.
  const patch=observations.find(o=>o.phase==='patch_end'&&o.event_ids?.includes(c.event_id));
  const key=JSON.stringify([patch.presentation_key,patch.scheduler_job_id??patch.job_id]);
  activeJobs.set(key,(activeJobs.get(key)||0)+slice.duration_ms);
 }
 const inclusiveActiveJobP95=p95([...activeJobs.values()]);
 const nativeCallbackP95=p95(active.samples.map(s=>s.activeCallbackMs));
 const maxPatchesPerMessageFrame=Math.max(0,...frames.values());
 const complete=inputs.length===102&&summary.eventSamples===102&&summary.coverageComplete&&!errors.length&&
  inputs.filter(i=>i.name==='assistant.delta').length===100&&inputs.filter(i=>i.name==='assistant.completed').length===1&&inputs.filter(i=>i.name==='run.completed').length===1;
 return {metrics:summary,errors,waits,nativeCallbackP95,inclusiveActiveJobP95,inclusiveActiveJobs:[...activeJobs],maxPatchesPerMessageFrame,coverageComplete:complete,
  thresholds:{eventToDOMp95:50,activeJobSumP95:8,nativeCallbackP95:8,maxPatchesPerMessageFrame:1},
  passed:complete&&summary.eventToDOMp95<=50&&summary.activeJobSumP95!==null&&summary.activeJobSumP95<=8&&inclusiveActiveJobP95!==null&&inclusiveActiveJobP95<=8&&nativeCallbackP95!==null&&nativeCallbackP95<=8&&maxPatchesPerMessageFrame<=1&&!active.dropped};
}
