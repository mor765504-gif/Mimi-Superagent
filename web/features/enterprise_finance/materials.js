import {createReview, unwrap} from './review.js';

// Host supplies a mode and a port. No fixture is installed implicitly.
export function mountMaterials(root, {mode, api} = {}) {
  if (!['fixture', 'live'].includes(mode)) throw new Error('必须指定 fixture 或 live 模式');
  if (!api || !['list','read','revise'].every(k => typeof api[k] === 'function')) throw new Error('资料 API 未配置');
  const review = createReview(api);
  let selected = null, generation = 0, destroyed = false, requestKey = null;
  const el = (tag, text, parent = root) => { const n = document.createElement(tag); if (text != null) n.textContent = text; parent.appendChild(n); return n; };
  root.replaceChildren(); root.classList.add('finance-materials');
  el('h2', '财务资料'); el('p', mode === 'fixture' ? '测试数据（fixture）' : '实时模式');
  const status = el('p', '', root); status.setAttribute('role', 'status');
  const refresh = el('button', '刷新资料'); const list = el('div'); const detail = el('section');
  const error = e => { status.textContent = e?.message || '请求失败'; };
  async function load() {
    const token = ++generation; status.textContent = '加载中…'; list.replaceChildren(); detail.replaceChildren(); selected = null;
    try {
      const items = unwrap(await api.list());
      if (!Array.isArray(items) || !items.every(x => x && typeof x.document_id === 'string' && x.document_id && typeof x.revision === 'string' && x.revision && typeof x.title === 'string')) throw new Error('资料列表格式无效');
      if (destroyed || token !== generation) return;
      status.textContent = items.length ? '' : '暂无资料';
      for (const item of items) { const b = el('button', `${item.title} · ${item.revision}`, list); b.addEventListener('click', () => open(item)); }
    } catch (e) { if (!destroyed && token === generation) error(e); }
  }
  async function open(item) {
    const token = ++generation; selected = null; requestKey = null; detail.replaceChildren(); status.textContent = '加载原文…';
    try {
      const data = await review.read(item.document_id, item.revision);
      if (destroyed || token !== generation) return;
      selected = item; status.textContent = ''; el('h3', `${item.title} · ${item.revision}`, detail);
      if (!data.cells.length) el('p', '没有可核对的单元格', detail);
      for (const cell of data.cells) {
        const row = el('div', null, detail); row.className = 'finance-cell';
        el('p', `第 ${cell.page} 页 / 表 ${cell.table} / 行 ${cell.row} / 列 ${cell.column} · 待核对`, row);
        el('p', `原文：${cell.text}`, row);
        const input = el('textarea', null, row); input.value = cell.text; input.setAttribute('aria-label', '修订内容');
        const save = el('button', '提交修订', row);
        let key = null, value = null;
        save.addEventListener('click', async () => {
          if (!selected || selected !== item) return;
          if (value !== input.value) { value = input.value; key = globalThis.crypto.randomUUID(); }
          requestKey = key; save.disabled = true; status.textContent = '提交中…';
          try {
            const result = await review.revise({document_id: item.document_id, revision: item.revision, cell, text: value, request_key: requestKey});
            if (destroyed || token !== generation) return;
            if (!result || result.document_id !== item.document_id || typeof result.revision !== 'string' || !result.revision) throw new Error('修订回执无效');
            status.textContent = `已提交修订 ${result.revision}；请刷新读取`; selected = null; save.disabled = true;
          } catch (e) { if (!destroyed && token === generation) { error(e); save.disabled = false; } }
        });
      }
    } catch (e) { if (!destroyed && token === generation) error(e); }
  }
  refresh.addEventListener('click', load); load();
  return () => { destroyed = true; generation++; root.replaceChildren(); };
}
