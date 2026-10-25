import {escapeHTML as e, artifactKey, renderArtifacts, renderRuns, renderGithub, createArtifactPreview} from '../../shared/workshop/artifacts.js';

const PREFIX = '/api/features/workshop_deliver';
const contexts = new WeakMap();
const labels = {READY:'已验收，待交付', NOT_READY:'尚未验收', NOT_STARTED:'尚未执行',
  ACCEPTED:'已受理', RUNNING:'执行中', UNKNOWN:'结果未知，请查询同一操作', SUCCEEDED:'交付成功',
  FAILED:'交付失败', STALE:'目标版本已变化', DENIED:'权限或绑定拒绝', BLOCKED:'交付条件未满足'};

export function verifiedDelivery(view) {
  return view?.state === 'SUCCEEDED' && !!view.desired_version &&
    view.observed_version === view.desired_version && Array.isArray(view.result_refs) && view.result_refs.length > 0;
}

function requestFor(view) {
  return {task_id:view.task_id, session_id:view.session_id, run_id:view.run_id,
    request_key:view.request_key, op_id:view.op_id, target_ref:view.target_ref,
    action_ref:view.action_ref, expected_target_version:view.expected_version};
}

export function renderDelivery(view, task, ctx) {
  const success = verifiedDelivery(view);
  const state = view.state === 'SUCCEEDED' && !success ? 'UNKNOWN' : view.state;
  // The fixed prototype has six stages; chainHTML completes at STEPS.length.
  const nativeTask = {...task, at:success ? 6 : Math.min(task?.at ?? 4, 4)};
  const chain = ctx.prototype.call('chainHTML', nativeTask);
  return `<div class="task" data-delivery-task="${e(view.task_id)}"><div class="top"><b>交付</b>${success?'<span class="tdone">已交付</span>':''}</div>${chain}<p role="status">${e(labels[state] || state)}</p><div class="d-meta">目标 ${e(view.target_ref)} · 动作 ${e(view.action_ref)}</div><div class="code">预期旧版本 ${e(view.expected_version)}\n交付版本 ${e(view.desired_version)}\n权威回读 ${e(view.observed_version ?? 'UNKNOWN')}\n操作 ${e(view.op_id)}</div>${view.reason?`<p class="ro">${e(view.reason)}</p>`:''}<div class="three two"><button data-act="task" data-v="deliver" data-id="${e(view.task_id)}">${state==='READY'?'执行交付':'交付 / 恢复查询'}</button><button data-act="delivery-query" data-id="${e(view.task_id)}">查询同一操作</button></div><div class="d-h">结果引用</div><div class="code">${e((view.result_refs || []).join('\n'))}</div><div class="three two"><button data-act="delivery-artifacts" data-id="${e(view.task_id)}">产物与运行结果</button><button data-act="delivery-github" data-id="${e(view.task_id)}">刷新 GitHub</button></div><div data-delivery-artifacts></div><div data-delivery-runs></div><div data-delivery-github></div><div data-delivery-preview></div></div>`;
}

function state(ctx) {
  const value = contexts.get(ctx);
  if (!value) throw new Error('交付模块尚未挂载');
  return value;
}
function task(ctx, id) { return (ctx.prototype.get('TASKS') || []).find(t => t.id === id) || {id, at:4}; }
function publish(ctx, view) {
  const s = contexts.get(ctx);
  // The browser also gates the presentation, even on an inconsistent upstream.
  const next = view.state === 'SUCCEEDED' && !verifiedDelivery(view) ? {...view, state:'UNKNOWN', delivered:false} : view;
  if (!s) return next;
  s.views.set(next.task_id, next);
  ctx.emit('workshop:delivery', next);
  paint(ctx, next.task_id);
  return next;
}
function paintError(ctx,id,error) {
  if (!contexts.has(ctx) || ctx.prototype.get('panelSub')!==`tk:${id}`) return;
  const parent=ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  if (!parent) return;
  let slot=parent.querySelector('[data-u20-delivery]');
  if (!slot) {slot=parent.ownerDocument.createElement('section');slot.dataset.u20Delivery=id;parent.append(slot);}
  slot.innerHTML=`<div class="task"><div class="top"><b>交付</b></div><p role="alert">${e(error.message)}</p><button data-act="delivery-load" data-id="${e(id)}">重新读取交付目标</button></div>`;
}
function paint(ctx, id) {
  const s = state(ctx), view = s.views.get(id);
  if (!view) return;
  const parent = ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  if (!parent || ctx.prototype.get('panelSub') !== `tk:${id}`) return;
  let slot = parent.querySelector('[data-u20-delivery]');
  if (!slot) { slot = parent.ownerDocument.createElement('section'); slot.dataset.u20Delivery = id; parent.append(slot); }
  slot.innerHTML = renderDelivery(view, task(ctx,id), ctx);
  if (s.artifacts.has(id)) slot.querySelector('[data-delivery-artifacts]').innerHTML = renderArtifacts(s.artifacts.get(id), id);
  if (s.runs.has(id)) slot.querySelector('[data-delivery-runs]').innerHTML = renderRuns(s.runs.get(id));
  if (s.github.has(id)) slot.querySelector('[data-delivery-github]').innerHTML = renderGithub(s.github.get(id));
  if (s.previews.has(id)) slot.querySelector('[data-delivery-preview]').innerHTML = s.previews.get(id).html;
}
async function load(ctx, id) {
  const s=state(ctx);
  if (s.loading.has(id)) return s.loading.get(id);
  const request=(async()=>{
    const view = await ctx.http(`${PREFIX}/binding?task_id=${encodeURIComponent(id)}`);
    if (view.task_id !== id) throw new Error('交付目标返回不一致');
    return publish(ctx, view);
  })().catch(error=>{paintError(ctx,id,error);throw error;});
  s.loading.set(id,request);
  try { return await request; } finally {s.loading.delete(id);}
}
async function deliver(payload, ctx, queryOnly=false) {
  const id = payload.id || payload.args?.[0];
  if (!id) throw new Error('任务标识缺失');
  const s = state(ctx);
  if (s.pending.has(id)) return s.pending.get(id);
  const work = (async () => {
    // Always reread the host binding. Even after a lost HTTP response or reload,
    // canonical ACCEPTED/RUNNING/UNKNOWN follows reconcile with this same ID.
    const view = await load(ctx, id);
    const query = queryOnly || !['READY','NOT_READY','NOT_STARTED'].includes(view.state);
    publish(ctx, {...view, state:query ? view.state : 'RUNNING', delivered:false});
    try {
      const response=await ctx.http(`${PREFIX}/${query?'reconcile':'execute'}`, {method:'POST', body:requestFor(view)});
      if (['task_id','session_id','op_id','run_id','request_key','target_ref','action_ref','expected_version','desired_version'].some(key=>response[key]!==view[key])) {
        throw Object.assign(new Error('交付回执绑定不一致'),{code:'RECEIPT_BINDING_MISMATCH'});
      }
      return publish(ctx,response);
    } catch (error) {
      const rejected=[400,401,403,404,409].includes(error.status);
      const failure=error.code==='candidate_not_accepted' ? 'NOT_READY' : error.status===409 ? 'STALE' : rejected ? 'DENIED' : 'UNKNOWN';
      publish(ctx, {...view, state:failure, delivered:false, reason:`${error.code || '连接中断'}${rejected?'':'；查询同一操作'}`});
      throw error;
    }
  })();
  s.pending.set(id, work);
  try { return await work; } finally { s.pending.delete(id); }
}
async function artifacts(payload, ctx) {
  const id = payload.id, s = state(ctx);
  const [items, runs] = await Promise.all([
    ctx.http(`${PREFIX}/artifacts?task_id=${encodeURIComponent(id)}`),
    ctx.http(`${PREFIX}/runs?task_id=${encodeURIComponent(id)}`)]);
  renderArtifacts(items.items, id); // validate before exposing a malformed result
  s.artifacts.set(id, items.items); s.runs.set(id, runs); paint(ctx,id);
  return {artifacts:items, runs};
}
function showArtifact(ctx,id,item,preview) {
  const body=ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  if (!body) return;
  const s=state(ctx), key=artifactKey(item);
  const sub=ctx.prototype.get('panelSub');
  if (!sub?.startsWith('art:')) ctx.prototype.set('panelPrev',sub);
  ctx.prototype.set('panelSub',`art:${key}`);
  s.activePreview={id,item,preview,key};
  if (ctx.slots['p-title']) ctx.slots['p-title'].textContent=item.name || item.material_ref.original_name;
  body.innerHTML=`<section data-u20-artifact>${preview.html}</section>`;
  if (ctx.slots['sub-back']) ctx.slots['sub-back'].hidden=false;
  ctx.prototype.call('openPanel');
}
async function preview(payload, ctx) {
  const s=state(ctx), sub=ctx.prototype.get('panelSub');
  let id=payload.dataset?.taskId || (sub?.startsWith('tk:')?sub.slice(3):null);
  let item;
  if (!id) {
    for (const [taskId,items] of s.artifacts) {
      const found=items.find(x=>artifactKey(x)===payload.id || x.output_ref===payload.id);
      if (found) {id=taskId;item=found;break;}
    }
    if (!item) {
      const resolved=await ctx.http(`${PREFIX}/artifact?output_ref=${encodeURIComponent(payload.id)}`);
      id=resolved.task_id;item=resolved.item;
    }
  }
  if (!item) {
    if (!s.artifacts.has(id)) await artifacts({id},ctx);
    item=s.artifacts.get(id).find(x => artifactKey(x)===payload.id || x.output_ref===payload.id);
  }
  if (!item) throw new Error('产物引用未授权或已失效');
  const data=await ctx.http(`${PREFIX}/preview`, {method:'POST', body:{task_id:id, material_ref:item.material_ref}});
  s.previews.get(id)?.dispose?.();
  const content=createArtifactPreview(data);
  s.previews.set(id,content);showArtifact(ctx,id,item,content);return data;
}
async function github(payload, ctx) {
  const id=payload.id;
  const result=await ctx.http(`${PREFIX}/github/refresh`, {method:'POST',body:{task_id:id}});
  const current=await ctx.http(`${PREFIX}/github?task_id=${encodeURIComponent(id)}`);
  state(ctx).github.set(id,current); paint(ctx,id); return result;
}

export default {
  id:'workshop_deliver',
  async mount(ctx) {
    const s={views:new Map(), loading:new Map(), pending:new Map(), artifacts:new Map(), runs:new Map(), github:new Map(), previews:new Map()};
    contexts.set(ctx,s);
    let disposed=false;
    const render=({panelSub}={})=>{
      if (disposed) return;
      const sub=panelSub ?? ctx.prototype.get('panelSub');
      if (sub===`art:${s.activePreview?.key}`) {
        const p=s.activePreview;
        showArtifact(ctx,p.id,p.item,p.preview);
        return;
      }
      if (!sub?.startsWith('tk:')) return;
      const id=sub.slice(3);
      if (s.views.has(id)) paint(ctx,id);
      else void load(ctx,id).catch(error => ctx.ui.toast(error.message));
    };
    const off=ctx.on('shell:render-panel',render);
    const ready=ctx.on('shell:ready',()=>render());
    // The imported fixture renderer predates shell events. Observe its panel
    // replacement without replacing a renderer owned by U18 or I0.
    const body=ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
    const observer=body && typeof MutationObserver!=='undefined' ? new MutationObserver(()=>{
      if (!body.querySelector('[data-u20-delivery], [data-u20-artifact]')) render();
    }) : null;
    observer?.observe(body,{childList:true});
    render();
    return () => {disposed=true;off();ready();observer?.disconnect();for (const preview of s.previews.values()) preview.dispose?.();contexts.delete(ctx);};
  },
  actions:{'task:deliver':deliver, 'delivery-load':(p,c)=>load(c,p.id), 'delivery-query':(p,c)=>deliver(p,c,true),
    'delivery-artifacts':artifacts, 'delivery-github':github, art:preview}
};
