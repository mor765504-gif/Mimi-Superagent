import {readAcceptance, dispatchAcceptance, requestFrom} from './adapter.js';
import {language} from '../../shared/i18n.js';

// Send receipts only. The backend owns durable identity across tabs/reloads.
export function createAcceptanceActions(ctx, update) {
  const inFlight = new Map();
  const intents = new Map();
  async function read(taskId) {
    const view = await readAcceptance(ctx, taskId);
    update(taskId, view);
    return view;
  }
  function run(payload) {
    const id = payload.id ?? payload.dataset?.id ?? payload.args?.[0];
    if (!id) return Promise.reject(new Error(language(ctx.root?.ownerDocument)==='en'?'Native task_id required':'需要原生 task_id'));
    if (inFlight.has(id)) return inFlight.get(id);
    const pending = (async () => {
      try {
        const view = await read(id);
        if (view.accepted === true && view.state === 'ACCEPTED') return view;
        if (view.request_key && !['created','prepared','verified','recording','accepting'].includes(view.stage)) {
          // A running or ambiguous check must be observed, never redispatched.
          return view;
        }
        let body = intents.get(id);
        if (view.request_key) body = requestFrom(view, view.request_key);
        if (!body || body.attempt_id !== view.attempt_id || body.candidate_sha !== view.candidate_sha) {
          body = requestFrom(view, globalThis.crypto.randomUUID());
        }
        intents.set(id, body);
        update(id, {...view,state:'RUNNING',status:'running',accepted:false,reason:null});
        let result;
        try { result = await dispatchAcceptance(ctx, body); }
        catch (error) {
          // A lost response can follow a committed Store transition.
          const observed = await read(id);
          if (observed.request_key !== body.request_key) {
            if ([400,403,409].includes(error.status)) intents.delete(id);
            throw error;
          }
          return observed;
        }
        update(id, result);
        // Display only a fresh authoritative read, including after success.
        return await read(id);
      } catch (error) {
        const rejected = [400,401,403,409].includes(error.status);
        update(id, {state:rejected ? 'REJECTED' : 'UNKNOWN',status:rejected ? 'denied' : 'unknown',accepted:false,reason:error.message,error});
        throw error;
      }
    })();
    inFlight.set(id, pending);
    pending.finally(() => inFlight.delete(id)).catch(() => {});
    return pending;
  }
  return {run, read};
}
