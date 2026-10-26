const BASE = '/api/features/mimi_memory';
const instances = new WeakMap();
const escapeHTML = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const key = () => globalThis.crypto.randomUUID();

export function createMemoryController(ctx) {
  let scopes = [], snapshots = new Map(), status = '', loaded = false, busy = false;
  let selected = '', pending = null, composing = false, generation = 0;
  const prototype = ctx.prototype;
  const originalRender = prototype.get('renderPanel');
  const settingsPanel = prototype.get('settingsPanel');
  const body = () => ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  const facts = () => [...snapshots.values()].flatMap(s => s.facts);

  function paint() {
    if (prototype.get('panelSub') !== 'memory') return;
    const element = body();
    if (!element) return;
    // Reuse the fixed native memory renderer and its .mem/.t/.ghost controls.
    prototype.set('MEMORY', facts().map(f => ({id: f.context_id, text: f.summary,
      when: `${f.updated_at} · ${f.scope} · ${f.context_id} · v${f.version}`})));
    settingsPanel(element);
    const writable = scopes.filter(s => s.write);
    element.insertAdjacentHTML('afterbegin', `<p class="d-p" role="status">${escapeHTML(status || (loaded ? '记忆已从当前权威刷新' : '正在读取记忆…'))}</p>` +
      `<p class="d-p">${[...snapshots.values()].map(s => `${escapeHTML(s.scope)} · scope_revision ${escapeHTML(s.scope_revision)}`).join('<br>')}</p>` +
      (writable.length ? `<label class="d-p">记入范围 <select data-memory-scope>${writable.map(s => `<option value="${escapeHTML(s.scope)}"${selected === s.scope ? ' selected' : ''}>${escapeHTML(s.scope)}</option>`).join('')}</select></label>` : '<p class="d-p">当前范围不可写</p>') +
      '<button class="ghost" data-act="memory:refresh">刷新记忆</button>');
    // Controls stay present; permission errors remain real action responses.
  }

  function render() { originalRender(); paint(); }
  function show(text) { status = text; paint(); ctx.ui.toast(text); }

  async function refresh() {
    if (busy) throw new Error('上一条记忆操作仍在处理中');
    const token = ++generation;
    try {
      const result = await ctx.http(`${BASE}/scopes`);
      const next = await Promise.all(result.scopes.map(async scope => [scope.scope,
        await ctx.http(`${BASE}/snapshot?scope=${encodeURIComponent(scope.scope)}`)]));
      if (token !== generation) return;
      scopes = result.scopes;
      selected = scopes.some(s => s.scope === selected && s.write) ? selected : (scopes.find(s => s.write)?.scope || '');
      snapshots = new Map(next);
      loaded = true;
      status = '';
      prototype.set('MEMORY', facts().map(f => ({id:f.context_id, text:f.summary, when:f.updated_at})));
      paint();
    } catch (error) {
      if (token !== generation) return;
      // No authoritative read: do not show old facts as currently readable.
      snapshots.clear(); prototype.set('MEMORY', []); loaded = false;
      status = `当前记忆不可读取：${error.message}`; paint();
      throw error;
    }
  }

  async function mutate(action, intent) {
    if (busy) throw new Error('上一条记忆操作仍在处理中');
    busy = true;
    ++generation; // A prior refresh must not replace the post-write snapshot.
    const signature = JSON.stringify([action, intent]);
    if (!pending || pending.signature !== signature) {
      const snapshot = snapshots.get(intent.scope);
      if (!snapshot) { busy = false; throw new Error('请先刷新可读记忆范围'); }
      pending = {signature, action, body: {...intent, request_key: `ui26-memory:${key()}`,
        expected_scope_revision: snapshot.scope_revision}};
    }
    try {
      const result = await ctx.http(`${BASE}/${action}`, {method:'POST', body:pending.body});
      const receipt = result.receipt;
      if (result.snapshot) {
        snapshots.set(intent.scope, result.snapshot); loaded = true;
      } else {
        snapshots.clear(); prototype.set('MEMORY', []); loaded = false;
      }
      const accepted = receipt.applied === true || ['already_recorded','unchanged'].includes(receipt.reason);
      if (accepted) {
        pending = null;
        show(result.readback === 'current' ? (action === 'forget' ? '已删除，当前范围已刷新' : '已记住，当前范围已刷新') : '操作已提交；当前读回不可用，请刷新确认');
      } else if (receipt.applied === null) {
        show('操作结果未知，保留原请求；请刷新确认后重试');
      } else {
        pending = null;
        show(`操作未应用：${receipt.reason}；已保留输入，请核对当前记忆后重试`);
      }
      ctx.emit('memory:receipt', result);
      return result;
    } catch (error) {
      // Keep exactly the same request key/payload after a lost response.
      snapshots.clear(); prototype.set('MEMORY', []); loaded = false;
      if ([400, 401, 403].includes(error.status)) {
        pending = null;
        show(`操作未应用：${error.message}；保留输入，请刷新确认`);
      } else {
        show(`操作结果未知：${error.message}；保留输入，请刷新确认`);
      }
      throw error;
    } finally { busy = false; paint(); }
  }

  async function remember(summary, scope = selected) {
    summary = summary.trim();
    if (!summary || [...summary].length > 500) throw new Error('记忆内容需为 1–500 个字符');
    // A retry keeps both the subject and request key, including unknown writes.
    const subject = pending?.action === 'remember' && pending.body.summary === summary && pending.body.scope === scope
      ? pending.body.subject_key : `explicit:${key()}`;
    return mutate('remember', {scope, subject_key:subject, summary, expected_version:0});
  }

  async function forget(id) {
    const fact = facts().find(f => f.context_id === id);
    if (!fact) {
      if (pending?.action === 'forget' && pending.context_id === id) {
        const {request_key, expected_scope_revision, ...intent} = pending.body;
        return mutate('forget', intent);
      }
      throw new Error('该记忆已变化，请刷新后再删除');
    }
    try {
      return await mutate('forget', {scope:fact.scope, subject_key:fact.subject_key,
        expected_version:fact.version});
    } finally {
      if (pending?.action === 'forget') pending.context_id = id;
    }
  }

  async function open() {
    prototype.set('panelSub', 'memory'); render();
    return refresh();
  }

  async function add(payload = {}) {
    if (typeof payload.value === 'string' && payload.value.trim()) return remember(payload.value, payload.scope || selected);
    if (!loaded) await refresh();
    if (!selected) throw new Error('当前身份没有可写记忆范围');
    composing = true;
    const input = prototype.get('input');
    if (!globalThis.matchMedia?.('(min-width:1181px)').matches) prototype.call('closePanel');
    input.value = '记住：'; prototype.call('grow'); input.focus(); input.setSelectionRange(3,3);
  }

  function submit(event) {
    if (!composing || event.target.id !== 'composer') return;
    const input = prototype.get('input'), draft = input.value;
    if (!/^记住[：:]/.test(draft)) { composing = false; return; }
    event.preventDefault(); event.stopImmediatePropagation();
    void remember(draft.replace(/^记住[：:]\s*/, '')).then(result => {
      if (result.receipt.applied === true || ['already_recorded','unchanged'].includes(result.receipt.reason)) {
        composing = false;
        if (input.value === draft) { input.value = ''; prototype.call('grow'); }
      }
    }).catch(error => ctx.ui.toast(error.message));
  }
  function change(event) { if (event.target.matches?.('[data-memory-scope]')) selected = event.target.value; }
  prototype.set('MEMORY', []);
  prototype.set('renderPanel', render);
  ctx.root.addEventListener('submit', submit, true);
  ctx.root.addEventListener('change', change);
  return {open, add, remember, forget, refresh,
    dispose() {
      ++generation;
      ctx.root.removeEventListener('submit', submit, true); ctx.root.removeEventListener('change', change);
      if (prototype.get('renderPanel') === render) prototype.set('renderPanel', originalRender);
    }};
}

export default {
  id:'mimi_memory',
  mount(ctx) { const controller = createMemoryController(ctx); instances.set(ctx, controller); return () => { controller.dispose(); instances.delete(ctx); }; },
  actions: {
    memory: (_, ctx) => instances.get(ctx).open(),
    'add-mem': (payload, ctx) => instances.get(ctx).add(payload),
    'del-mem': (payload, ctx) => instances.get(ctx).forget(payload.id ?? payload.args?.[0]),
    'memory:refresh': (_, ctx) => instances.get(ctx).refresh(),
    'memory:remember': (payload, ctx) => instances.get(ctx).remember(payload.summary, payload.scope),
  },
};
