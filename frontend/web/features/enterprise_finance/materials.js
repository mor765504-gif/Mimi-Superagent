import {translator} from '../../shared/i18n.js';
import {createReview, unwrap, validCell, validateReceipt, validateRecovery} from './review.js';

// Session storage retains the exact request across navigation/reload in this tab.
// It contains the edited text; hosts must supply an appropriately scoped store.
const storageKey = 'finance-materials-operation-v1';
const coordinators = new WeakMap();
function coordinator(store, scope, key = storageKey, binding = null) {
  let scopes=coordinators.get(scope); if (!scopes) { scopes=new Map(); coordinators.set(scope,scopes); }
  if (scopes.has(key)) return scopes.get(key);
  const state = {record: null, busy: false, problem: '', listeners: new Set()};
  try {
    const raw = store.getItem(key);
    if (raw) {
      const record = JSON.parse(raw);
      const r = record?.request;
      if (!record || !['fixture','live'].includes(record.mode) || !['pending', 'resolved'].includes(record.state) || !r || typeof r.request_key !== 'string' || !r.request_key || typeof r.document_id !== 'string' || !r.document_id || typeof r.revision !== 'string' || !r.revision || typeof r.text !== 'string' || !validCell(r.cell, r.document_id, r.revision)) throw new Error();
      if (binding && JSON.stringify(record.binding)!==JSON.stringify(binding)) throw new Error();
      if (binding) record.recovery=null; // Reload requires an explicit fresh status check.
      if (record.state === 'resolved') validateReceipt({version:'c-f/1.0', outcome:'success', reason:null, payload:record.receipt}, r);
      state.record = record;
    }
  } catch { state.problem = '无法读取未确认修订记录；请恢复会话存储'; }
  state.notify = () => { for (const listener of state.listeners) listener(); };
  state.write = record => { store.setItem(key, JSON.stringify(record)); state.record = record; state.notify(); };
  state.clear = () => { store.removeItem(key); state.record = null; state.notify(); };
  scopes.set(key, state);
  return state;
}

// Wrappers for the same storage backend/key in this JS realm must share one
// stable operationScope object. Different backends must use different scopes.
// The first wrapper remains the store for that scope and must remain usable.
// Without an explicit scope, the Storage object itself is the scope. This does
// not coordinate separate JS realms or provide cross-tab/process locking.
export function mountMaterials(root, {mode, api, operationStore = globalThis.sessionStorage, operationScope = operationStore, recoveryScope = null, intentScope = null, onSelection = () => {}} = {}) {
  if (!['fixture', 'live'].includes(mode)) throw new Error('必须指定 fixture 或 live 模式');
  if (!api || !['list','read','revise'].every(k => typeof api[k] === 'function')) throw new Error('资料 API 未配置');
  if (!operationStore || !['getItem','setItem','removeItem'].every(k => typeof operationStore[k] === 'function')) throw new Error('修订会话存储未配置');
  if (!operationScope || (typeof operationScope !== 'object' && typeof operationScope !== 'function')) throw new Error('修订协调 scope 必须是稳定对象');
  const trustedScope = intentScope || recoveryScope;
  const trusted = trustedScope && ['customer','principal','session'].every(k=>typeof trustedScope[k]==='string' && trustedScope[k].trim()===trustedScope[k] && trustedScope[k]) && Number.isSafeInteger(trustedScope.generation) && trustedScope.generation>0;
  const recovery = trusted && recoveryScope && ['customer','principal','session','generation'].every(k=>trustedScope[k]===recoveryScope[k]) && typeof api.revisionStatus==='function' && typeof api.revisionResume==='function';
  const owner = trusted ? {customer:trustedScope.customer,principal:trustedScope.principal,session:trustedScope.session,generation:trustedScope.generation,mode} : null;
  const scopedKey = owner ? 'finance-materials-operation-v2:'+JSON.stringify([owner.customer,owner.principal,owner.session,owner.generation,mode]) : null;
  const legacy = coordinator(operationStore,operationScope,storageKey);
  const scoped = owner ? coordinator(operationStore,operationScope,scopedKey,owner) : null;
  const binding = recovery ? owner : null;
  const review = createReview(api), ops = recovery ? scoped : legacy, other = owner ? (recovery ? legacy : scoped) : null;
  let selected = null, generation = 0, destroyed = false, reading = false;
  const blocked = () => Boolean(ops.problem || ops.record || ops.busy || (other && (other.problem || other.record || other.busy)));
  const el = (tag, text, parent = root) => { const n = document.createElement(tag); if (text != null) n.textContent = text; parent.appendChild(n); return n; };
  const doc=root.ownerDocument || globalThis.document, t=translator({"财务资料":["财务资料","Financial materials"],"原文服务未配置":["原文服务未配置","Source service not configured"],"未确认的修订及其内容保存在本标签页的会话存储中，用于恢复提交。":["未确认的修订及其内容保存在本标签页的会话存储中，用于恢复提交。","Unconfirmed revisions and their content are stored in this tab for recovery."],"刷新资料":["刷新资料","Refresh materials"],"确认并继续":["确认并继续","Confirm and continue"],"检查修订状态":["检查修订状态","Check revision status"],"继续此处理":["继续此处理","Continue this operation"],"恢复未确认修订":["恢复未确认修订","Recover unconfirmed revision"],"没有可核对的单元格":["没有可核对的单元格","No cells to review"],"打开原文位置":["打开原文位置","Open source location"],"提交修订":["提交修订","Submit revision"],"旧版修订记录未绑定当前身份，不能用于新恢复":["旧版修订记录未绑定当前身份，不能用于新恢复","Legacy revision is not bound to this identity and cannot be recovered here"],"如需恢复旧修订，请使用原请求键并重新取得当前授权":["如需恢复旧修订，请使用原请求键并重新取得当前授权","To recover an old revision, use its original request key and obtain current authorization"],"无法读取旧版修订记录":["无法读取旧版修订记录","Cannot read legacy revision"],"存在另一模式的未完成修订，请回到原模式处理":["存在另一模式的未完成修订，请回到原模式处理","An unfinished revision belongs to another mode; return to that mode"],"已确认该修订未应用；可以重新编辑":["已确认该修订未应用；可以重新编辑","Revision confirmed not applied; you can edit again"]},doc), labels=new Map();
  const ui=(tag,key,parent=root)=>{const node=el(tag,t(key),parent);labels.set(node,key);return node;};
  const onLanguage=()=>{for(const [node,key] of labels){if(node.isConnected===false){labels.delete(node);continue;}node.textContent=t(key);}};doc?.addEventListener?.('mimi:language',onLanguage);
  root.replaceChildren(); root.classList.add('finance-materials');
  ui('h2', '财务资料'); el('p', mode === 'fixture' ? '测试数据（fixture）' : '实时模式');
  if (typeof api.openSource !== 'function') ui('p', '原文服务未配置').setAttribute('data-finance-source-unavailable','');
  ui('p', '未确认的修订及其内容保存在本标签页的会话存储中，用于恢复提交。');
  const status = el('p', '', root); status.setAttribute('role', 'status');
  const operation = el('section'); operation.setAttribute('aria-label', '修订状态');
  const refresh = ui('button', '刷新资料'); const list = el('div'); const detail = el('section');
  const error = e => { status.textContent = e?.message || '请求失败'; };
  function renderOperation() {
    if (destroyed) return;
    operation.replaceChildren();
    if (ops.problem) { el('p', ops.problem, operation); return; }
    if (other && (other.problem || other.record || other.busy)) { el('p', recovery ? '旧版修订记录未绑定当前身份，不能用于新恢复' : '已有本身份的未完成修订，恢复服务不可用', operation); return; }
    const rec = ops.record;
    if (!rec) { if (binding) { try { if (operationStore.getItem(storageKey)) ui('p', '旧版修订记录未绑定当前身份，不能用于新恢复',operation); else ui('p', '如需恢复旧修订，请使用原请求键并重新取得当前授权',operation); } catch { ui('p', '无法读取旧版修订记录',operation); } } return; }
    if (rec.mode !== mode) { ui('p', '存在另一模式的未完成修订，请回到原模式处理', operation); return; }
    const c = rec.request.cell;
    el('p', `修订 ${rec.request.document_id} · ${rec.request.revision} / 第 ${c.page} 页 / 表 ${c.table} / 行 ${c.row} / 列 ${c.column}`, operation);
    el('p', `提交内容：${rec.request.text}`, operation);
    if (binding && !(rec.state==='resolved' && rec.receipt.applied===false)) {
      if (rec.recovery?.state==='COMPLETE') {
        el('p',`修订处理已完成 ${rec.recovery.revision}；请刷新读取`,operation);
        const acknowledge=ui('button', '确认并继续',operation); acknowledge.disabled=ops.busy;
        acknowledge.addEventListener('click',()=>{try{ops.clear();}catch{status.textContent='无法清除会话记录，请重试';}});
      } else {
        el('p', rec.recovery?.state==='UNKNOWN' ? '处理结果未知，等待明确操作' : '修订状态未确认；请检查当前状态', operation);
        const check=ui('button', '检查修订状态',operation);check.disabled=ops.busy;check.addEventListener('click',()=>recover('status'));
        if (rec.recovery?.state==='UNKNOWN') { const resume=ui('button', '继续此处理',operation);resume.disabled=ops.busy;resume.addEventListener('click',()=>recover('resume')); }
      }
      return;
    }
    if (rec.state === 'resolved') {
      el('p', rec.receipt.applied ? `已提交修订 ${rec.receipt.revision}；请刷新读取` : '已确认该修订未应用；可以重新编辑', operation);
      const acknowledge = ui('button', '确认并继续', operation);
      acknowledge.addEventListener('click', () => { try { ops.clear(); } catch { status.textContent = '无法清除会话记录，请重试'; } });
    } else {
      el('p', ops.busy ? '修订提交中…' : `修订结果未确认：${rec.message || '请使用原请求重试'}`, operation);
      const retry = ui('button', '恢复未确认修订', operation); retry.disabled = ops.busy;
      retry.addEventListener('click', () => submitPending());
    }
  }
  const changed = () => {
    if (owner && blocked() && (selected || reading)) { selected=null; reading=false; generation++; detail.replaceChildren(); onSelection(null); }
    renderOperation();
  };
  ops.listeners.add(changed); other?.listeners.add(changed); changed();
  async function recover(action) {
    if (!binding || !ops.record || ops.busy || (other && (other.record || other.problem || other.busy))) return;
    const token=generation, rec=ops.record; ops.busy=true;ops.notify();onSelection(null);
    try {
      let revision=rec.receipt?.applied ? rec.receipt.revision : rec.recovery?.revision;
      if (!revision && action==='status') {
        const items=unwrap(await api.list());
        if (!Array.isArray(items)) throw new Error('无法读取当前资料');
        const found=items.filter(x=>x?.document_id===rec.request.document_id);
        if (found.length!==1 || typeof found[0].revision!=='string' || !found[0].revision || found[0].revision!==found[0].revision.trim() || Array.from(found[0].revision).length>256) throw new Error('当前版本不明确');
        revision=found[0].revision;
      }
      if (destroyed || token!==generation || ops.record!==rec) return;
      if (!revision || (action==='resume' && rec.recovery?.state!=='UNKNOWN')) throw new Error('请先检查状态');
      const request={document_id:rec.request.document_id,revision,request_key:rec.request.request_key};
      const response=await (action==='status' ? api.revisionStatus(request) : api.revisionResume(request));
      const value=validateRecovery(response,request);
      if (destroyed || token!==generation || ops.record!==rec) return;
      ops.write({...rec,recovery:value});
    } catch (e) {
      if (!destroyed && token===generation && ops.record===rec) {
        try { ops.write({...rec,recovery:null}); } catch { ops.problem='无法保存修订状态；请恢复会话存储'; }
        status.textContent=e?.message || '状态未确认';
      }
    } finally { ops.busy=false;ops.notify(); }
  }
  async function submitPending() {
    if (ops.busy || !ops.record || ops.record.mode !== mode || ops.record.state !== 'pending' || ops.problem) return;
    ops.busy = true; ops.notify();
    const current=ops.record, request = current.request, token=generation;
    try {
      const receipt = await review.revise(request);
      if (binding && (destroyed || token!==generation || ops.record!==current)) return;
      ops.write({state:'resolved', mode, request, receipt, ...(binding ? {binding,recovery:null}:{})});
      if (receipt.applied && !destroyed) onSelection(null);
    } catch (e) {
      // A transport error, non-success, malformed receipt or storage failure
      // does not prove that the effect did not happen.
      if (binding && (destroyed || token!==generation || ops.record!==current)) return;
      try { ops.write({state:'pending', mode, request, message:e?.message || '状态未确认', ...(binding ? {binding,recovery:null}:{})}); }
      catch { ops.problem = '无法保存修订状态；请恢复会话存储'; }
    } finally { ops.busy = false; ops.notify(); }
  }
  async function load() {
    if (destroyed) return;
    const token = ++generation; status.textContent = '加载中…'; list.replaceChildren(); detail.replaceChildren(); selected = null; onSelection(null);
    try {
      const items = unwrap(await api.list());
      if (!Array.isArray(items) || !items.every(x => x && typeof x.document_id === 'string' && x.document_id && typeof x.revision === 'string' && x.revision && typeof x.title === 'string')) throw new Error('资料列表格式无效');
      if (destroyed || token !== generation) return;
      status.textContent = items.length ? '' : '暂无资料';
      for (const item of items) { const b = el('button', `${item.title} · ${item.revision}`, list); b.addEventListener('click', () => open(item)); }
      return items;
    } catch (e) { if (!destroyed && token === generation) error(e); }
  }
  async function open(item) {
    const token = ++generation; selected = null; onSelection(null); detail.replaceChildren();
    if (owner && blocked()) { status.textContent='请先确认修订状态'; return; }
    status.textContent = '加载原文…';
    reading=true;
    try {
      const data = await review.read(item.document_id, item.revision);
      if (destroyed || token !== generation || (owner && blocked())) return;
      reading=false;
      selected = item; onSelection({...item}); status.textContent = ''; el('h3', `${item.title} · ${item.revision}`, detail);
      if (!data.cells.length) ui('p', '没有可核对的单元格', detail);
      for (const cell of data.cells) {
        const row = el('div', null, detail); row.className = 'finance-cell';
        el('p', `第 ${cell.page} 页 / 表 ${cell.table} / 行 ${cell.row} / 列 ${cell.column} · 待核对`, row);
        el('p', `原文：${cell.text}`, row);
        const source = ui('button', '打开原文位置', row);
        source.setAttribute('data-finance-operation','original_open');
        source.disabled = typeof api.openSource !== 'function'; if (source.disabled) source.title = '原文服务未配置';
        source.addEventListener('click', async () => { if (owner && blocked()) { status.textContent='请先确认修订状态'; return; } try { await review.openSource(cell); if (!destroyed && token === generation) status.textContent = '已打开原文位置'; } catch (e) { if (!destroyed && token === generation) error(e); } });
        const input = el('textarea', null, row); input.value = cell.text; input.setAttribute('aria-label', '修订内容');
        const save = ui('button', '提交修订', row);
        save.setAttribute('data-finance-operation','revise');
        save.addEventListener('click', async () => {
          if (!selected || selected !== item) return;
          if (blocked()) { status.textContent = '请先解决并确认已有修订'; return; }
          const request = {document_id:item.document_id, revision:item.revision, cell:{...cell}, text:input.value, request_key:globalThis.crypto.randomUUID()};
          try { ops.write({state:'pending', mode, request, ...(binding ? {binding,recovery:null}:{})}); if (binding) onSelection(null); } catch { status.textContent = '无法保存修订记录，未提交'; return; }
          await submitPending();
        });
      }
    } catch (e) { if (!destroyed && token === generation) error(e); } finally { if (token===generation) reading=false; }
  }
  refresh.addEventListener('click', load); load();
  const dispose = () => { destroyed = true; generation++; doc?.removeEventListener?.('mimi:language',onLanguage);labels.clear(); ops.listeners.delete(changed); other?.listeners.delete(changed); root.replaceChildren(); };
  dispose.refresh = load;
  return dispose;
}
