// Bounded, content-free observer sink. Missing samples remain visible in the summary.
export function createMetrics({limit=100000}={}) {
  const events=new Map(),spans=new Map(),waits=[],scripts=[],active=[],cancelled=[],commits=[],counts={};
  let dropped=0;
  const errors=[];
  function observe(sample) {
    if (!sample || !Number.isFinite(sample.at)) throw new TypeError('monotonic at required');
    counts[sample.phase]=(counts[sample.phase]||0)+1;
    if (Object.values(counts).reduce((a,b)=>a+b,0)>limit) { dropped++; return; }
    const key=JSON.stringify([sample.presentation_key,sample.job_id]);
    if (sample.phase==='event_received') {
      if (sample.event_id==null || events.has(sample.event_id)) errors.push('missing or duplicate event_id');
      else events.set(sample.event_id,{at:sample.at,presentation_key:sample.presentation_key});
    }
    if((sample.phase==='active_slice'||sample.phase==='work_slice')){
      const duration=sample.duration_ms??sample.active_js_ms;
      if(!Number.isFinite(duration)||duration<0)errors.push('invalid active duration');
      else active.push({job:key,ms:duration});
    }
    if(['job_cancelled','parse_cancel','patch_cancel'].includes(sample.phase)){
      if(!sample.reason)errors.push('cancellation reason required');
      cancelled.push({...sample});
      if(sample.phase!=='patch_cancel')spans.delete(key+'parse_start');
      if(sample.phase!=='parse_cancel')spans.delete(key+'patch_start');
    }
    if (sample.phase==='parse_start'||sample.phase==='patch_start') spans.set(key+sample.phase,sample.at);
    if (sample.phase==='parse_end'||sample.phase==='patch_end') {
      const startKey=key+sample.phase.replace('_end','_start');
      if (!spans.has(startKey)) errors.push('unpaired '+sample.phase);
      else { scripts.push({phase:sample.phase,job:key,ms:sample.at-spans.get(startKey)}); spans.delete(startKey); }
    }
    if (sample.phase==='patch_end') for (const id of sample.event_ids||[]) {
      if (!events.has(id)) errors.push('unknown committed event');
      else {
        const event=events.get(id);
        const cursor=sample.render_event_cursor??sample.through_event_id;
        if(cursor!==undefined&&id>cursor)errors.push('commit exceeds prefix cursor');
        if(event.presentation_key!==undefined&&event.presentation_key!==sample.presentation_key)errors.push('commit message mismatch');
        const ms=sample.at-event.at;waits.push(ms);commits.push({event_id:id,job:key,wait_ms:ms,render_event_cursor:cursor});events.delete(id);
      }
    }
  }
  function summary() {
    const p95=values=>values.length?[...values].sort((a,b)=>a-b)[Math.ceil(values.length*.95)-1]:null;
    const activeByJob=new Map();for(const slice of active)activeByJob.set(slice.job,(activeByJob.get(slice.job)||0)+slice.ms);
    const byJob=new Map();
    for (const span of scripts) byJob.set(span.job,(byJob.get(span.job)||0)+span.ms);
    return {counts,dropped,errors:[...errors],uncommittedEvents:events.size,unclosedSpans:spans.size,
      eventSamples:waits.length,eventWaitMs:[...waits],eventToDOMp95:p95(waits),
      commits:[...commits],cancelledJobs:[...cancelled],activeSliceP95:p95(active.map(s=>s.ms)),activeJobSumP95:p95([...activeByJob.values()]),
      spanSemantics:'parse/patch elapsed wall spans may cross frames; never active JS',
      parsePlusPatchP95:p95([...byJob.values()]),
      coverageComplete:counts.event_received>0&&waits.length===counts.event_received&&!events.size&&!spans.size&&!dropped&&!errors.length};
  }
  return {observe,summary};
}
