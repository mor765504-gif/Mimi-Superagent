import {language,updateCopy} from '../../shared/i18n.js';
import {escapeHTML as e, artifactKey, renderArtifacts, renderRuns, renderGithub, createArtifactPreview} from '../../shared/workshop/artifacts.js';

const PREFIX = '/api/features/workshop_deliver';
const contexts = new WeakMap();
const text=(doc,zh,en)=>language(doc)==='en'?en:zh;
const labels={READY:['已验收，待交付','Accepted; ready to deliver'],NOT_READY:['尚未验收','Not accepted'],NOT_STARTED:['尚未执行','Not started'],ACCEPTED:['已受理','Accepted for processing'],RUNNING:['执行中','Running'],UNKNOWN:['结果未知，请查询同一操作','Outcome unknown; check the same operation'],SUCCEEDED:['交付成功','Delivery succeeded'],FAILED:['交付失败','Delivery failed'],STALE:['目标版本已变化','Target version changed'],DENIED:['权限或绑定拒绝','Permission or binding denied'],BLOCKED:['交付条件未满足','Delivery requirements not met']};

const LOCAL_ERROR=Symbol();
const known=(ctx,zh,en)=>Object.assign(new Error(text(ctx.root?.ownerDocument,zh,en)),{[LOCAL_ERROR]:[zh,en]});
export function verifiedDelivery(view) {
  return view?.state === 'SUCCEEDED' && !!view.desired_version &&
    view.observed_version === view.desired_version && Array.isArray(view.result_refs) && view.result_refs.length > 0;
}

function settledReceipt(view) {
  return verifiedDelivery(view) || ['FAILED','STALE','DENIED','BLOCKED','NOT_STARTED'].includes(view?.state);
}

function requestFor(view) {
  return {task_id:view.task_id, session_id:view.session_id, run_id:view.run_id,
    request_key:view.request_key, op_id:view.op_id, target_ref:view.target_ref,
    action_ref:view.action_ref, expected_target_version:view.expected_version};
}

// Storage updates are synchronous compare/readback operations. The newest mount
// owns this namespace, including continuations that resume after an RPC.
const recoveryOwners = new Map();
function recoveryStorage(ctx, prefix, validate, empty) {
  const subject = [ctx.auth?.principal, ctx.auth?.profile ?? null];
  const key = `${prefix}.v2.${JSON.stringify(subject)}`;
  const legacyKey = `${prefix}.${subject[0]}.${ctx.auth?.profile}`;
  const owner = {};
  recoveryOwners.set(key, owner);
  let expected, legacy, legacyExpected, retainedRaw;
  const owns = () => recoveryOwners.get(key) === owner;
  const access = () => {
    if (typeof subject[0] !== 'string' || !subject[0] ||
        !(subject[1] === null || typeof subject[1] === 'string')) throw new Error('Recovery storage identity required');
    if (JSON.stringify([ctx.auth?.principal, ctx.auth?.profile ?? null]) !== JSON.stringify(subject)) {
      throw new Error('Recovery storage identity changed');
    }
    const storage = globalThis.sessionStorage;
    if (!storage || typeof storage.getItem !== 'function' || typeof storage.setItem !== 'function') {
      throw new Error('Recovery storage unavailable');
    }
    return storage;
  };
  const read = () => {
    const storage = access(), raw = storage.getItem(key) ?? null;
    const old = storage.getItem(legacyKey) ?? null;
    let data = empty;
    if (raw !== null) {
      const envelope = JSON.parse(raw);
      if (envelope?.version !== 2 || JSON.stringify(envelope.subject) !== JSON.stringify(subject)) {
        throw new Error('Recovery storage envelope or identity invalid');
      }
      data = envelope.data;
      legacy = envelope.legacy;
      retainedRaw = envelope.retained_raw;
      if (retainedRaw !== undefined && typeof retainedRaw !== 'string') throw new Error('Recovery raw evidence invalid');
      if (old !== null && old !== JSON.stringify(empty) && legacy?.raw !== old) {
        throw new Error('Legacy recovery state requires identity reconciliation');
      }
    } else if (old !== null && old !== JSON.stringify(empty)) {
      // Only a two-component, non-reserved legacy suffix has unique provenance.
      if (!subject.every(v => typeof v === 'string' && v && !v.includes('.') &&
          !['undefined','null'].includes(v))) throw new Error('Ambiguous legacy recovery identity');
      data = JSON.parse(old);
      legacy = {key:legacyKey, raw:old};
    }
    if (legacy) {
      if (legacy.key !== legacyKey || typeof legacy.raw !== 'string' ||
          !subject.every(v => typeof v === 'string' && v && !v.includes('.') &&
            !['undefined','null'].includes(v))) throw new Error('Legacy recovery provenance invalid');
      validate(JSON.parse(legacy.raw));
    }
    const decoded = validate(data);
    if (decoded?.blocked?.size && retainedRaw === undefined) retainedRaw = raw ?? old;
    legacyExpected = old;
    expected = raw;
    return data;
  };
  const save = data => {
    if (!owns()) throw new Error('Recovery storage owner changed');
    validate(data);
    const storage = access();
    const next = JSON.stringify({version:2, subject, data, ...(legacy ? {legacy} : {}), ...(retainedRaw === undefined ? {} : {retained_raw:retainedRaw})});
    if ((storage.getItem(legacyKey) ?? null) !== legacyExpected) throw new Error('Legacy recovery intent changed');
    const current = storage.getItem(key) ?? null;
    if (current !== expected && current !== next) throw new Error('Recovery storage intent changed');
    if (current !== next) storage.setItem(key, next);
    if (storage.getItem(key) !== next) throw new Error('Recovery storage write unconfirmed');
    expected = next;
  };
  const prepareReplay = (data, matchesLegacy) => {
    try { save(data); } catch (error) {
      // A quota failure can defer migration of an already durable command.
      // Completion updates and new commands still require a confirmed save.
      if (error.name !== 'QuotaExceededError' || expected !== null || !legacy ||
          !matchesLegacy(JSON.parse(legacy.raw))) throw error;
      if (!owns()) throw new Error('Recovery storage owner changed');
      const storage = access();
      if ((storage.getItem(key) ?? null) !== null || storage.getItem(legacyKey) !== legacyExpected) {
        throw new Error('Recovery storage intent changed');
      }
    }
  };
  return {read, save, prepareReplay, owns, close:() => { if (owns()) recoveryOwners.delete(key); }};
}
function validReceipt(record, id) {
  if (!record || !record.view || !record.request || !Array.isArray(record.history ?? [])) return false;
  const view = record.view;
  const fields = ['task_id','session_id','run_id','op_id','request_key','target_ref','action_ref','expected_version','desired_version'];
  if (view.task_id !== id || !fields.every(k => typeof view[k] === 'string' && view[k]) ||
      view.op_id !== view.run_id || view.request_key !== view.run_id || !Object.hasOwn(labels,view.state) ||
      JSON.stringify(Object.entries(record.request).sort()) !== JSON.stringify(Object.entries(requestFor(view)).sort())) return false;
  const matches = response => response && fields.every(k => response[k] === view[k]) && Object.hasOwn(labels,response.state);
  if ((record.response && !matches(record.response)) ||
      (record.terminal && (!matches(record.terminal) || !settledReceipt(record.terminal)))) return false;
  return (record.history || []).every(entry => validReceipt({...entry, history:[]}, id) &&
    (!entry.last_response || (Object.hasOwn(labels,entry.last_response.state) && fields.every(k => entry.last_response[k] === entry.view[k]))));
}
function decodeReceipts(entries) {
  if (!Array.isArray(entries)) throw new Error('Stored delivery recovery list invalid; original retained');
  const receipts = new Map(), blocked = new Set(), retained = [];
  for (const entry of entries) {
    if (!Array.isArray(entry) || entry.length !== 2 || typeof entry[0] !== 'string' || !entry[0]) {
      throw new Error('Stored delivery recovery identity invalid; original retained');
    }
    const [id, record] = entry;
    if (receipts.has(id) || blocked.has(id) || !validReceipt(record,id)) {
      if (receipts.has(id)) retained.push([id,receipts.get(id)]);
      receipts.delete(id); blocked.add(id); retained.push(entry);
    } else receipts.set(id,record);
  }
  return {receipts, blocked, retained};
}
export function renderDelivery(view, task, ctx) {
  const doc=ctx.root?.ownerDocument || ctx.slots?.['p-body']?.ownerDocument,t=(zh,en)=>text(doc,zh,en);
  const success = verifiedDelivery(view);
  const state = view.state === 'SUCCEEDED' && !success ? 'UNKNOWN' : view.state;
  // The fixed prototype has six stages; chainHTML completes at STEPS.length.
  const nativeTask = {...task, at:success ? 6 : Math.min(task?.at ?? 4, 4)};
  const chain = ctx.prototype.call('chainHTML', nativeTask);
  const issue=contexts.get(ctx)?.issues.get(view.task_id);const reason=issue && issue.raw===view.reason ? (issue.code || t('连接中断','Connection interrupted'))+(issue.query?t('；查询同一操作','; check the same operation'):'') : view.reason;
  return `<div class="task" data-delivery-task="${e(view.task_id)}"><div class="top"><b>${t('交付','Delivery')}</b>${success?`<span class="tdone">${t('已交付','Delivered')}</span>`:''}</div>${chain}<p role="status">${e(labels[state]?t(...labels[state]):state)}</p><div class="d-meta">${t('目标','Target')} ${e(view.target_ref)} · ${t('动作','Action')} ${e(view.action_ref)}</div><div class="code">${t('预期旧版本','Expected previous version')} ${e(view.expected_version)}\n${t('交付版本','Delivery version')} ${e(view.desired_version)}\n${t('权威回读','Authoritative readback')} ${e(view.observed_version ?? t('未知','Unknown'))}\n${t('操作','Operation')} ${e(view.op_id)}</div>${reason?`<p class="ro">${issue && issue.raw===view.reason?'':t('原因（原文）','Reason (original)')+': '}${e(reason)}</p>`:''}<div class="three two"><button data-act="delivery-preview" data-id="${e(view.task_id)}">${t('预览候选与目标','Preview candidate and target')}</button><button data-act="task" data-v="deliver" data-id="${e(view.task_id)}">${state==='READY'?t('执行交付','Execute delivery'):t('交付 / 恢复查询','Delivery / recover status')}</button><button data-act="delivery-query" data-id="${e(view.task_id)}">${t('查询同一操作','Check same operation')}</button></div><div data-delivery-plan></div><div class="d-h">${t('结果引用','Result references')}</div><div class="code">${e((view.result_refs || []).join('\n'))}</div><div class="three two"><button data-act="delivery-artifacts" data-id="${e(view.task_id)}">${t('产物与运行结果','Artifacts and run results')}</button><button data-act="delivery-github" data-v="status" data-id="${e(view.task_id)}">${t('GitHub 状态','GitHub status')}</button><button data-act="delivery-github" data-id="${e(view.task_id)}">${t('刷新 GitHub','Refresh GitHub')}</button></div><div data-delivery-artifacts></div><div data-delivery-runs></div><div data-delivery-github></div><div data-delivery-preview></div></div>`;
}

function state(ctx) {
  const value = contexts.get(ctx);
  if (!value) throw known(ctx,'交付模块尚未挂载','Delivery module not mounted');
  return value;
}
function task(ctx, id) { return (ctx.prototype.get('TASKS') || []).find(t => t.id === id) || {id, at:4}; }
function publish(ctx, view) {
  const s = contexts.get(ctx);
  // The browser also gates the presentation, even on an inconsistent upstream.
  const next = view.state === 'SUCCEEDED' && !verifiedDelivery(view) ? {...view, state:'UNKNOWN', delivered:false} : view;
  if (!s) return next;
  s.errors.delete(next.task_id);s.views.set(next.task_id, next);
  ctx.emit('workshop:delivery', next);
  paint(ctx, next.task_id);
  return next;
}
function errorHTML(ctx,id,error){const doc=ctx.root?.ownerDocument || ctx.slots?.['p-body']?.ownerDocument,t=(zh,en)=>text(doc,zh,en);return `<div class="task"><div class="top"><b>${t('交付','Delivery')}</b></div><p role="alert">${e(error[LOCAL_ERROR]?t(...error[LOCAL_ERROR]):t('错误详情（原文）','Error detail (original)')+': '+error.message)}</p><button data-act="delivery-load" data-id="${e(id)}">${t('重新读取交付目标','Reload delivery target')}</button><div class="three two"><button data-act="delivery-github" data-v="status" data-id="${e(id)}">${t('GitHub 状态','GitHub status')}</button><button data-act="delivery-github" data-id="${e(id)}">${t('刷新 GitHub','Refresh GitHub')}</button></div><div data-delivery-github></div></div>`;}
function paintError(ctx,id,error) {
  if (!contexts.has(ctx) || ctx.prototype.get('panelSub')!==`tk:${id}`) return;
  const parent=ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  if (!parent) return;
  contexts.get(ctx).errors.set(id,error);
  let slot=parent.querySelector('[data-u20-delivery]');
  if (!slot) {slot=parent.ownerDocument.createElement('section');slot.dataset.u20Delivery=id;parent.append(slot);}
  slot.innerHTML=errorHTML(ctx,id,error);
  if (contexts.get(ctx).github.has(id)) slot.querySelector('[data-delivery-github]').innerHTML=renderGithub(contexts.get(ctx).github.get(id));
}
function paint(ctx, id) {
  const s = state(ctx), view = s.views.get(id);
  if (!view) return;
  const parent = ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  if (!parent || ctx.prototype.get('panelSub') !== `tk:${id}`) return;
  let slot = parent.querySelector('[data-u20-delivery]');
  if (!slot) { slot = parent.ownerDocument.createElement('section'); slot.dataset.u20Delivery = id; parent.append(slot); }
  slot.innerHTML = renderDelivery(view, task(ctx,id), ctx);
  if (s.artifacts.has(id)) slot.querySelector('[data-delivery-artifacts]').innerHTML = renderArtifacts(s.artifacts.get(id), id,parent.ownerDocument);
  if (s.runs.has(id)) slot.querySelector('[data-delivery-runs]').innerHTML = renderRuns(s.runs.get(id));
  if (s.github.has(id)) slot.querySelector('[data-delivery-github]').innerHTML = renderGithub(s.github.get(id));
  if (s.previews.has(id)) slot.querySelector('[data-delivery-preview]').innerHTML = s.previews.get(id).html;
}
async function load(ctx, id) {
  const s=state(ctx);
  if (s.loading.has(id)) return s.loading.get(id);
  const request=(async()=>{
    const view = await ctx.http(`${PREFIX}/binding?task_id=${encodeURIComponent(id)}`);
    if (view.task_id !== id) throw known(ctx,'交付目标返回不一致','Delivery target mismatch');
    return publish(ctx, view);
  })().catch(error=>{paintError(ctx,id,error);throw error;});
  s.loading.set(id,request);
  try { return await request; } finally {s.loading.delete(id);}
}
async function deliver(payload, ctx, queryOnly=false) {
  const id = payload.id || payload.args?.[0];
  if (!id) throw known(ctx,'任务标识缺失','Task ID missing');
  const s = state(ctx);
  if (s.pending.has(id)) return s.pending.get(id);
  const work = (async () => {
    // Unresolved operations retain their original binding across reloads.
    // Settled receipts can yield to a fresh host binding on an explicit action.
    s.loadReceipts();
    if (s.blocked.has(id)) throw new Error('Stored delivery recovery command invalid; original retained');
    let saved=s.receipts.get(id);
    let fresh, resume=!!saved;
    const terminal = saved?.terminal || saved?.response;
    const settled = settledReceipt(terminal);
    if (settled && !queryOnly) {
      fresh = await load(ctx, id);
      // A host-issued READY binding is required for the next explicit delivery.
      // Unknown receipts remain pinned even if the host advertises another run.
      if (fresh.state === 'READY' &&
          ((fresh.op_id !== saved.view.op_id && fresh.run_id !== saved.view.run_id) ||
           terminal.state === 'NOT_STARTED')) {
        saved = {view:fresh, request:requestFor(fresh), history:[...(saved.history || []),
          {view:saved.view, request:saved.request, response:terminal, last_response:saved.response}]};
        resume=false;
        s.receipts.set(id,saved);
      }
    }
    const view = saved?.view || fresh || await load(ctx, id);
    const query = resume || queryOnly || !['READY','NOT_READY','NOT_STARTED'].includes(view.state);
    const request=saved?.request || requestFor(view);
    if (!saved) { saved={view,request,history:[]};s.receipts.set(id,saved); }
    if (query) {
      s.storage.prepareReplay([...s.retained,...s.receipts], entries => {
        const original = decodeReceipts(entries).receipts.get(id);
        return original && original.view.desired_version === view.desired_version &&
          JSON.stringify(original.request) === JSON.stringify(request);
      });
    } else s.saveReceipts();
    publish(ctx, {...view, state:query ? view.state : 'RUNNING', delivered:false});
    try {
      const response=await ctx.http(`${PREFIX}/${query?'reconcile':'execute'}`, {method:'POST', body:request});
      if (s.disposed || !s.storage.owns()) return response;
      if (['task_id','session_id','op_id','run_id','request_key','target_ref','action_ref','expected_version','desired_version'].some(key=>response[key]!==view[key])) {
        throw Object.assign(known(ctx,'交付回执绑定不一致','Delivery receipt binding mismatch'),{code:'RECEIPT_BINDING_MISMATCH'});
      }
      if (!saved.terminal && settledReceipt(response)) saved.terminal = response;
      saved.response = response;
      s.saveReceipts();
      return publish(ctx,response);
    } catch (error) {
      if (s.disposed || !s.storage.owns()) throw error;
      const rejected=[400,401,403,404,409].includes(error.status);
      const failure=error.code==='candidate_not_accepted' ? 'NOT_READY' : error.status===409 ? 'STALE' : rejected ? 'DENIED' : 'UNKNOWN';
      const raw=`${error.code || '连接中断'}${rejected?'':'；查询同一操作'}`;s.issues.set(id,{raw,code:error.code||null,query:!rejected});publish(ctx, {...view, state:failure, delivered:false, reason:raw});
      throw error;
    }
  })().catch(error=>{if (!s.disposed && s.storage.owns()) { paintError(ctx,id,error);ctx.ui.toast(error.message); }throw error;});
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
async function planPreview(payload,ctx){
  const result=await ctx.http(`${PREFIX}/preview`,{method:'POST',body:{task_id:payload.id}});
  const slot=(ctx.slots['p-body'] || ctx.root.querySelector('#p-body'))?.querySelector('[data-delivery-plan]');
  if(slot)slot.textContent=JSON.stringify(result,null,2);
  return result;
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
  try {
    if (typeof ctx.prototype.get?.('showPanelWide')==='function') ctx.prototype.call('showPanelWide');
    else ctx.prototype.call('openPanel');
  } catch {
    ctx.prototype.call('openPanel');
  }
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
  if (!item) throw known(ctx,'产物引用未授权或已失效','Artifact reference is unauthorized or expired');
  const data=await ctx.http(`${PREFIX}/preview`, {method:'POST', body:{task_id:id, material_ref:item.material_ref}});
  s.previews.get(id)?.dispose?.();
  const content=createArtifactPreview(data,ctx.root?.ownerDocument);
  s.previews.set(id,content);showArtifact(ctx,id,item,content);return data;
}
async function github(payload, ctx) {
  const id=payload.id;
  const result=payload.dataset?.v === 'status' ? null : await ctx.http(`${PREFIX}/github/refresh`, {method:'POST',body:{task_id:id}});
  const current=await ctx.http(`${PREFIX}/github?task_id=${encodeURIComponent(id)}`);
  const s=state(ctx); s.github.set(id,current);
  if (s.errors.has(id)) paintError(ctx,id,s.errors.get(id)); else paint(ctx,id);
  return result || current;
}

export default {
  id:'workshop_deliver',
  async mount(ctx) {
    const storage = recoveryStorage(ctx, 'ui26.u20', decodeReceipts, []);
    const s={views:new Map(), loading:new Map(), pending:new Map(), artifacts:new Map(), runs:new Map(), github:new Map(), previews:new Map(),errors:new Map(),issues:new Map(),receipts:new Map(),storage,disposed:false,loaded:false};
    s.loadReceipts=()=>{
      if (!s.loaded) {
        Object.assign(s,decodeReceipts(storage.read()));s.loaded=true;s.recoveryError=null;
      }
    };
    s.saveReceipts=()=>storage.save([...s.retained,...s.receipts]);
    try { s.loadReceipts(); } catch(error) { s.recoveryError=error;ctx.ui.toast(error.message); }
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
    const doc=ctx.root?.ownerDocument || ctx.slots?.['p-body']?.ownerDocument;const onLanguage=()=>{const body=ctx.slots['p-body'] || ctx.root?.querySelector('#p-body'),sub=ctx.prototype.get('panelSub');for(const n of body?.querySelectorAll('[data-delivery-source-link]')||[])n.textContent=text(doc,'打开授权原件','Open authorized original');for(const n of body?.querySelectorAll('[data-delivery-empty]')||[])n.textContent=text(doc,'暂无授权产物。','No authorized artifacts.');for(const n of body?.querySelectorAll('[data-delivery-artifact-fallback]')||[])n.textContent=text(doc,'产物','Artifact');if(!sub?.startsWith('tk:'))return;const id=sub.slice(3),slot=body?.querySelector('[data-u20-delivery]'),view=s.views.get(id);if(!slot)return;if(s.errors.has(id)){paintError(ctx,id,s.errors.get(id));return;}if(!view)return;const template=doc.createElement('template');template.innerHTML=renderDelivery(view,task(ctx,id),ctx);const next=template.content.firstElementChild;const old=slot.firstElementChild;if(!next||!old)return;for(const selector of ['[data-delivery-artifacts]','[data-delivery-runs]','[data-delivery-github]','[data-delivery-preview]']){const n=next.querySelector(selector),o=old.querySelector(selector);if(n&&o)n.innerHTML=o.innerHTML;}updateCopy(slot,template.innerHTML);};doc?.addEventListener?.('mimi:language',onLanguage);
    const off=ctx.on('shell:render-panel',render);
    const ready=ctx.on('shell:ready',()=>render());
    const accepted=ctx.on('workshop:acceptance',v=>{if(v?.accepted===true && v.task_id)void load(ctx,v.task_id).catch(()=>{});});
    // The imported fixture renderer predates shell events. Observe its panel
    // replacement without replacing a renderer owned by U18 or I0.
    const body=ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
    const observer=body && typeof MutationObserver!=='undefined' ? new MutationObserver(()=>{
      if (!body.querySelector('[data-u20-delivery], [data-u20-artifact]')) render();
    }) : null;
    observer?.observe(body,{childList:true});
    render();
    return () => {disposed=true;s.disposed=true;storage.close();doc?.removeEventListener?.('mimi:language',onLanguage);off();ready();accepted();observer?.disconnect();for (const preview of s.previews.values()) preview.dispose?.();contexts.delete(ctx);};
  },
  actions:{'task:deliver':deliver, 'delivery-load':(p,c)=>load(c,p.id), 'delivery-query':(p,c)=>deliver(p,c,true), 'delivery-preview':planPreview,
    'delivery-artifacts':artifacts, 'delivery-github':github, art:preview}
};
