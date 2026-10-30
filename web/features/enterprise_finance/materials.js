import {createReview, unwrap, validCell, validateReceipt} from './review.js';

// Session storage retains the exact request across navigation/reload in this tab.
// It contains the edited text; hosts must supply an appropriately scoped store.
const storageKey = 'finance-materials-operation-v1';
const coordinators = new WeakMap();
function coordinator(store, scope) {
  if (coordinators.has(scope)) return coordinators.get(scope);
  const state = {record: null, busy: false, problem: '', listeners: new Set()};
  try {
    const raw = store.getItem(storageKey);
    if (raw) {
      const record = JSON.parse(raw);
      const r = record?.request;
      if (!record || !['fixture','live'].includes(record.mode) || !['pending', 'resolved'].includes(record.state) || !r || typeof r.request_key !== 'string' || !r.request_key || typeof r.document_id !== 'string' || !r.document_id || typeof r.revision !== 'string' || !r.revision || typeof r.text !== 'string' || !validCell(r.cell, r.document_id, r.revision)) throw new Error();
      if (record.state === 'resolved') validateReceipt({version:'c-f/1.0', outcome:'success', reason:null, payload:record.receipt}, r);
      state.record = record;
    }
  } catch { state.problem = '无法读取未确认修订记录；请恢复会话存储'; }
  state.notify = () => { for (const listener of state.listeners) listener(); };
  state.write = record => { store.setItem(storageKey, JSON.stringify(record)); state.record = record; state.notify(); };
  state.clear = () => { store.removeItem(storageKey); state.record = null; state.notify(); };
  coordinators.set(scope, state);
  return state;
}

// Wrappers for the same storage backend/key in this JS realm must share one
// stable operationScope object. Different backends must use different scopes.
// The first wrapper remains the store for that scope and must remain usable.
// Without an explicit scope, the Storage object itself is the scope. This does
// not coordinate separate JS realms or provide cross-tab/process locking.
export function mountMaterials(root, {mode, api, operationStore = globalThis.sessionStorage, operationScope = operationStore, onSelection = () => {}} = {}) {
  if (!['fixture', 'live'].includes(mode)) throw new Error('必须指定 fixture 或 live 模式');
  if (!api || !['list','read','revise'].every(k => typeof api[k] === 'function')) throw new Error('资料 API 未配置');
  if (!operationStore || !['getItem','setItem','removeItem'].every(k => typeof operationStore[k] === 'function')) throw new Error('修订会话存储未配置');
  if (!operationScope || (typeof operationScope !== 'object' && typeof operationScope !== 'function')) throw new Error('修订协调 scope 必须是稳定对象');
  const review = createReview(api), ops = coordinator(operationStore, operationScope);
  let selected = null, generation = 0, destroyed = false;
  const el = (tag, text, parent = root) => { const n = document.createElement(tag); if (text != null) n.textContent = text; parent.appendChild(n); return n; };
  root.replaceChildren(); root.classList.add('finance-materials');
  el('h2', '财务资料'); el('p', mode === 'fixture' ? '测试数据（fixture）' : '实时模式');
  if (typeof api.openSource !== 'function') el('p', '原文服务未配置');
  el('p', '未确认的修订及其内容保存在本标签页的会话存储中，用于恢复提交。');
  const status = el('p', '', root); status.setAttribute('role', 'status');
  const operation = el('section'); operation.setAttribute('aria-label', '修订状态');
  const refresh = el('button', '刷新资料'); const list = el('div'); const detail = el('section');
  const error = e => { status.textContent = e?.message || '请求失败'; };
  function renderOperation() {
    if (destroyed) return;
    operation.replaceChildren();
    if (ops.problem) { el('p', ops.problem, operation); return; }
    const rec = ops.record;
    if (!rec) return;
    if (rec.mode !== mode) { el('p', '存在另一模式的未完成修订，请回到原模式处理', operation); return; }
    const c = rec.request.cell;
    el('p', `修订 ${rec.request.document_id} · ${rec.request.revision} / 第 ${c.page} 页 / 表 ${c.table} / 行 ${c.row} / 列 ${c.column}`, operation);
    el('p', `提交内容：${rec.request.text}`, operation);
    if (rec.state === 'resolved') {
      el('p', rec.receipt.applied ? `已提交修订 ${rec.receipt.revision}；请刷新读取` : '已确认该修订未应用；可以重新编辑', operation);
      const acknowledge = el('button', '确认并继续', operation);
      acknowledge.addEventListener('click', () => { try { ops.clear(); } catch { status.textContent = '无法清除会话记录，请重试'; } });
    } else {
      el('p', ops.busy ? '修订提交中…' : `修订结果未确认：${rec.message || '请使用原请求重试'}`, operation);
      const retry = el('button', '恢复未确认修订', operation); retry.disabled = ops.busy;
      retry.addEventListener('click', () => submitPending());
    }
  }
  ops.listeners.add(renderOperation); renderOperation();
  async function submitPending() {
    if (ops.busy || !ops.record || ops.record.mode !== mode || ops.record.state !== 'pending' || ops.problem) return;
    ops.busy = true; ops.notify();
    const request = ops.record.request;
    try {
      const receipt = await review.revise(request);
      ops.write({state:'resolved', mode, request, receipt});
      if (receipt.applied && !destroyed) onSelection(null);
    } catch (e) {
      // A transport error, non-success, malformed receipt or storage failure
      // does not prove that the effect did not happen.
      try { ops.write({state:'pending', mode, request, message:e?.message || '状态未确认'}); }
      catch { ops.problem = '无法保存修订状态；请恢复会话存储'; }
    } finally { ops.busy = false; ops.notify(); }
  }
  async function load() {
    const token = ++generation; status.textContent = '加载中…'; list.replaceChildren(); detail.replaceChildren(); selected = null; onSelection(null);
    try {
      const items = unwrap(await api.list());
      if (!Array.isArray(items) || !items.every(x => x && typeof x.document_id === 'string' && x.document_id && typeof x.revision === 'string' && x.revision && typeof x.title === 'string')) throw new Error('资料列表格式无效');
      if (destroyed || token !== generation) return;
      status.textContent = items.length ? '' : '暂无资料';
      for (const item of items) { const b = el('button', `${item.title} · ${item.revision}`, list); b.addEventListener('click', () => open(item)); }
    } catch (e) { if (!destroyed && token === generation) error(e); }
  }
  async function open(item) {
    const token = ++generation; selected = null; onSelection(null); detail.replaceChildren(); status.textContent = '加载原文…';
    try {
      const data = await review.read(item.document_id, item.revision);
      if (destroyed || token !== generation) return;
      selected = item; onSelection({...item}); status.textContent = ''; el('h3', `${item.title} · ${item.revision}`, detail);
      if (!data.cells.length) el('p', '没有可核对的单元格', detail);
      for (const cell of data.cells) {
        const row = el('div', null, detail); row.className = 'finance-cell';
        el('p', `第 ${cell.page} 页 / 表 ${cell.table} / 行 ${cell.row} / 列 ${cell.column} · 待核对`, row);
        el('p', `原文：${cell.text}`, row);
        const source = el('button', '打开原文位置', row);
        source.disabled = typeof api.openSource !== 'function'; if (source.disabled) source.title = '原文服务未配置';
        source.addEventListener('click', async () => { try { await review.openSource(cell); if (!destroyed && token === generation) status.textContent = '已打开原文位置'; } catch (e) { if (!destroyed && token === generation) error(e); } });
        const input = el('textarea', null, row); input.value = cell.text; input.setAttribute('aria-label', '修订内容');
        const save = el('button', '提交修订', row);
        save.addEventListener('click', async () => {
          if (!selected || selected !== item) return;
          if (ops.problem || ops.record || ops.busy) { status.textContent = '请先解决并确认已有修订'; return; }
          const request = {document_id:item.document_id, revision:item.revision, cell:{...cell}, text:input.value, request_key:globalThis.crypto.randomUUID()};
          try { ops.write({state:'pending', mode, request}); } catch { status.textContent = '无法保存修订记录，未提交'; return; }
          await submitPending();
        });
      }
    } catch (e) { if (!destroyed && token === generation) error(e); }
  }
  refresh.addEventListener('click', load); load();
  return () => { destroyed = true; generation++; ops.listeners.delete(renderOperation); root.replaceChildren(); };
}
