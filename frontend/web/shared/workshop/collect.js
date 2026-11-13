// Retain exactly one request per unresolved intent, including after reload/lost ack.
// This storage holds UI send receipts only; the host journal is authoritative.
export function createWorkshopActions(ctx, { storage = globalThis.sessionStorage,
                                             keygen = () => globalThis.crypto.randomUUID() } = {}) {
  const inFlight = new Map(), receipts = new Map();
  const scope = `ui26.u18.${ctx.auth.principal}.${ctx.auth.profile ?? ''}`;
  let tasks = [];
  function save() {
    try { storage?.setItem(scope, JSON.stringify([...receipts])); } catch { /* host still deduplicates retained memory */ }
  }
  try {
    const saved = JSON.parse(storage?.getItem(scope) ?? '[]');
    if (Array.isArray(saved)) saved.forEach(([k,v]) => receipts.set(k,v));
  } catch { /* corrupt local UI receipts never authorize a host operation */ }
  return {
    setTasks(value) { tasks = value; },
    pendingRedo(id) { const value=receipts.get(`redo:${id}`); return value?.body || value; },
    async run(kind, payload = {}) {
      if (!ctx.auth.authenticated || !ctx.auth.principal) throw new Error('可信工坊身份尚未连接');
      const id = payload.task_id ?? payload.dataset?.taskId ?? payload.id ?? payload.args?.[0];
      const workerAction = payload.dataset?.act === 'wredo' || payload.dataset?.act === 'wcollect';
      let task = tasks.find(t => t.id === id);
      if (!task && workerAction) {
        const workers = ctx.prototype.get('WORKERS') ?? [];
        const worker = workers.find(w => w.id === id);
        // Only actual task_id/attempt_id; never package display names or UI indices.
        task = tasks.find(t => t.id === worker?.task_id || t.attempt_id === worker?.attempt_id ||
                               t.attempt_id === id);
      }
      if (!task) throw new Error('找不到对应的权威 task_id，请刷新任务记录');
      const slot = `${kind}:${task.id}`;
      const saved = receipts.get(slot), retained=saved?.body || saved;
      if (payload.task_spec && retained && JSON.stringify(payload.task_spec) !== JSON.stringify(retained.task_spec)) {
        throw new Error('上一次重派尚未确认，请先继续查询该次重派');
      }
      if (inFlight.has(slot)) return inFlight.get(slot);
      const promise=(async()=>{
      const stored=receipts.get(slot);let body=stored?.body || stored;
      if(body && !stored?.knownPending){
        const query=new URLSearchParams({operation:kind,task_id:body.task_id,request_key:body.request_key});
        const status=await ctx.http(`/api/features/workshop_redo/request-status?${query}`);
        if(['started','collected'].includes(status.status)){receipts.delete(slot);save();ctx.emit('workshop:changed',status);return status;}
        if(status.status==='pending'){receipts.set(slot,{body,knownPending:true});save();}
        return {...status,status:status.status==='pending'?'pending':'unknown'};
      }
      if (!body) {
        const fresh=await ctx.http('/api/features/workshop_redo/tasks');
        const current=fresh.tasks.find(t=>t.spec.task_id===task.id);
        if(!current || current.current_attempt_id!==task.attempt_id || current.state!==task.state) {
          throw Object.assign(new Error('任务已变化，请刷新后重试'),{code:'STALE_STATE',status:409});
        }
        body = {task_id:task.id, attempt_id:task.attempt_id, expected_version:fresh.revision,
                request_key:keygen()};
        if (payload.task_spec) body.task_spec = payload.task_spec;
        if (payload.runner_ref) body.runner_ref = payload.runner_ref;
        receipts.set(slot, {body,knownPending:false}); save();
      }
      return ctx.http(`/api/features/workshop_redo/${kind}`, {method:'POST', body})
        .then(result => {
          if (!['pending','unknown','started','collected'].includes(result.status)) throw new Error('无效的控制回执');
          if (result.status === 'started' || result.status === 'collected') {
            receipts.delete(slot); save();
          } else {receipts.set(slot,{body,knownPending:result.status==='pending'});save();}
          ctx.emit('workshop:changed', result);
          return result;
        }).catch(error => {
          // These responses prove no intent was accepted; refresh before a new intent.
          if (['STALE_STATE','STALE_ATTEMPT','REQUEST_CONFLICT'].includes(error.code)) {
            receipts.delete(slot); save();
          } else {receipts.set(slot,{body,knownPending:false});save();}
          throw error;
        });
      })().finally(() => inFlight.delete(slot));
      inFlight.set(slot, promise);
      return promise;
    }
  };
}
