import {translator} from '../../shared/i18n.js';
import {mountPersonalMigrationView} from '../personal_migration/index.js';
const t=translator({
 refreshed:['已同步最新记忆','Memories synced'],loading:['正在读取记忆…','Loading memory…'],scope:['记入范围','Save to scope'],readonly:['当前范围不可写','Current scope is not writable'],refresh:['刷新记忆','Refresh memory'],importMemories:['导入现有记忆','Import existing memories'],closeImport:['收起导入','Close import'],title:['秘秘记得的事','What Mimi remembers'],hint:['不对的就删掉，她以后不会再用。','Delete anything incorrect so Mimi will no longer use it.'],empty:['暂时没有。','No memories yet.'],add:['让秘秘记一条','Add a memory'],remove:['删掉这条','Delete this memory'],saved:['记下','Saved'],prefix:['记住：','Remember: '],
 busy:['上一条记忆操作仍在处理中','A memory operation is still in progress'],needRead:['请先刷新可读记忆范围','Refresh readable memory scopes first'],badLength:['记忆内容需为 1–500 个字符','Memory must be 1–500 characters'],changed:['该记忆已变化，请刷新后再删除','This memory changed; refresh before deleting'],noScope:['当前身份没有可写记忆范围','This identity has no writable memory scope'],deleted:['已删除，当前范围已刷新','Deleted; the current scope has been refreshed'],remembered:['已记住，当前范围已刷新','Saved; the current scope has been refreshed'],submitted:['操作已提交；当前读回不可用，请刷新确认','Submitted; current readback is unavailable. Refresh to confirm'],unknown:['操作结果未知，保留原请求；请刷新确认后重试','Outcome unknown; original request retained. Refresh before retrying'],readError:['当前记忆不可读取：','Memory is unavailable: '],notApplied:['操作未应用：','Not applied: '],uncertain:['操作结果未知：','Outcome unknown: '],retained:['；已保留输入，请核对当前记忆后重试','; input retained. Check current memory and retry'],retainedRefresh:['；保留输入，请刷新确认','; input retained. Refresh to confirm']
});
function statusCopy(value) {
 const exact={'已删除，当前范围已刷新':'deleted','已记住，当前范围已刷新':'remembered','操作已提交；当前读回不可用，请刷新确认':'submitted','操作结果未知，保留原请求；请刷新确认后重试':'unknown'};
 if(exact[value])return t(exact[value]);
 const prefixes={'当前记忆不可读取：':'readError','操作未应用：':'notApplied','操作结果未知：':'uncertain'};
 for(const [prefix,k] of Object.entries(prefixes)) if(value.startsWith(prefix)) {
   let detail=value.slice(prefix.length), suffix='';
   for(const [end,key] of [['；已保留输入，请核对当前记忆后重试','retained'],['；保留输入，请刷新确认','retainedRefresh']]) if(detail.endsWith(end)){detail=detail.slice(0,-end.length);suffix=t(key);break;}
   return t(k)+detail+suffix;
 }
 return value;
}
const BASE = '/api/features/mimi_memory';
const instances = new WeakMap();
const escapeHTML = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const key = () => globalThis.crypto.randomUUID();

export function createMemoryController(ctx) {
  let scopes = [], snapshots = new Map(), status = '', loaded = false, busy = false;
  let selected = '', pending = null, composing = false, generation = 0;
  let importOpen = false, importHandle = null;
  const prototype = ctx.prototype;
  const originalRender = prototype.get('renderPanel');
  const settingsPanel = prototype.get('settingsPanel');
  const body = () => ctx.slots['p-body'] || ctx.root.querySelector('#p-body');
  const facts = () => [...snapshots.values()].flatMap(s => s.facts);

  function paintSettingsCount() {
    if (prototype.get('panelSub') !== 'settings') return;
    const el = body();
    const button = el?.querySelector?.('[data-act="memory"]');
    if (!button) return;
    const en = ctx.root.ownerDocument?.documentElement?.lang?.toLowerCase?.().startsWith('en');
    button.textContent = loaded
      ? (en ? `Mimi’s memories · ${facts().length}` : `秘秘记得的事 · ${facts().length}`)
      : (en ? 'Mimi’s memories · Unknown' : '秘秘记得的事 · 未知');
  }

  const SCOPE_LABELS = {
    shared: ['共享记忆', 'Shared'],
    private: ['私人记忆', 'Private'],
    user: ['个人记忆', 'Personal'],
    project: ['项目记忆', 'Project'],
    session: ['会话记忆', 'Session'],
    'shared:preferences': ['偏好记忆', 'Preferences'],
    'user:personal': ['个人记忆', 'Personal'],
    'private:user': ['私人记忆', 'Private'],
    'project:workspace': ['项目记忆', 'Project'],
    'session:context': ['会话记忆', 'Session'],
  };
  function friendlyScope(scope) {
    const en = ctx.root.ownerDocument?.documentElement?.lang?.toLowerCase?.().startsWith('en');
    if (SCOPE_LABELS[scope]) return SCOPE_LABELS[scope][en ? 1 : 0];
    return String(scope || '').replace(/^(shared|private|user|project):/, '');
  }

  function paint() {
    if (prototype.get('panelSub') === 'settings') { paintSettingsCount(); return; }
    if (prototype.get('panelSub') !== 'memory') return;
    const element = body();
    if (!element) return;
    // Reuse the fixed native memory renderer and its .mem/.t/.ghost controls.
    // Keep internal identifiers (context_id, version, scope_revision) in data-* attributes, not raw visible copy.
    prototype.set('MEMORY', facts().map(f => ({
      id: f.context_id,
      text: f.summary,
      when: `${f.updated_at} · ${friendlyScope(f.scope)}`,
      meta: { context_id: f.context_id, version: f.version, scope: f.scope },
    })));
    settingsPanel(element);
    const en = ctx.root.ownerDocument?.documentElement?.lang?.toLowerCase?.().startsWith('en');
    const writable = scopes.filter(s => s.write);
    const scopeSummary = [...snapshots.values()]
      .map(s => `<span data-memory-scope-item="${escapeHTML(s.scope)}" data-scope-revision="${escapeHTML(s.scope_revision)}">${escapeHTML(friendlyScope(s.scope))} · ${s.facts.length} ${en ? 'items' : '条'}</span>`)
      .join(' · ');
    element.insertAdjacentHTML('afterbegin', `<div class="mem-summary-card"><p class="d-meta" role="status" data-memory-status style="margin:0">${escapeHTML(status ? statusCopy(status) : t(loaded?'refreshed':'loading'))}</p>` +
      `<p class="d-p" data-memory-scopes-summary style="margin:4px 0 8px;font-weight:600;color:var(--ink)">${scopeSummary}</p>` +
      (writable.length ? `<label class="mem-scope-row"><span data-memory-label>${t('scope')}</span><select class="mem-scope-select" data-memory-scope>${writable.map(s => `<option value="${escapeHTML(s.scope)}"${selected === s.scope ? ' selected' : ''}>${escapeHTML(friendlyScope(s.scope))}</option>`).join('')}</select></label>` : `<p class="d-p" data-memory-readonly>${t('readonly')}</p>`) +
      `<div class="t-foot" style="display:flex;gap:8px;flex-wrap:wrap;padding:10px 0 0">` +
      `<button class="ghost" data-act="memory:refresh">${t('refresh')}</button>` +
      `<button type="button" class="ghost" data-act="memory:import" data-memory-import-trigger aria-expanded="${String(importOpen)}">${t(importOpen ? 'closeImport' : 'importMemories')}</button>` +
      `</div></div>`);
    if (importOpen) {
      element.insertAdjacentHTML('beforeend', `<div data-memory-import-host></div>`);
      const importHost = element.querySelector?.('[data-memory-import-host]');
      if (importHost) {
        importHandle?.dispose?.();
        importHandle = mountPersonalMigrationView(ctx, importHost, {
          embedded: true,
          entrySource: 'memory_management',
          defaultSourceType: 'quick-memory',
        });
      }
    } else if (importHandle) {
      importHandle.dispose?.();
      importHandle = null;
    }
    localize();
    // Controls stay present; permission errors remain real action responses.
  }

  function localize() {
    if (prototype.get('panelSub') === 'settings') { paintSettingsCount(); return; }
    if (prototype.get('panelSub') !== 'memory') return;
    const el=body(); if(!el) return;
    const set=(selector,text)=>{const node=el.querySelector?.(selector);if(node)node.textContent=text;};
    set('[data-memory-status]',status ? statusCopy(status) : t(loaded?'refreshed':'loading'));
    set('[data-memory-label]',t('scope'));set('[data-memory-readonly]',t('readonly'));set('[data-act="memory:refresh"]',t('refresh'));
    set('[data-memory-import-trigger]', t(importOpen ? 'closeImport' : 'importMemories'));
    set('[data-act="add-mem"]',t('add'));
    const title=ctx.slots?.['p-title']; if(title)title.textContent=t('title');
    for(const button of el.querySelectorAll?.('[data-act="del-mem"]')||[]) button.setAttribute('aria-label',t('remove'));
    for(const p of el.querySelectorAll?.('p.d-p')||[]) {
      if(p.textContent==='不对的就删掉，她以后不会再用。'||p.dataset?.memoryHint!==undefined){p.dataset.memoryHint='';p.textContent=t('hint');}
      if(p.textContent==='暂时没有。'||p.dataset?.memoryEmpty!==undefined){p.dataset.memoryEmpty='';p.textContent=t('empty');}
    }
    for(const small of el.querySelectorAll?.('.mem small')||[]) small.textContent=small.textContent.replace(/ (记下|Saved)$/, ' '+t('saved'));
  }
  function render() { originalRender(); paint(); }
  function show(text) { status = text; paint(); ctx.ui.toast(statusCopy(text)); }

  async function refresh() {
    if (busy) throw new Error(t('busy'));
    const token = ++generation;
    try {
      const result = await ctx.http(`${BASE}/scopes`);
      if (!Array.isArray(result?.scopes)) throw new Error(t('needRead'));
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
    if (busy) throw new Error(t('busy'));
    busy = true;
    ++generation; // A prior refresh must not replace the post-write snapshot.
    const signature = JSON.stringify([action, intent]);
    if (!pending || pending.signature !== signature) {
      const snapshot = snapshots.get(intent.scope);
      if (!snapshot) { busy = false; throw new Error(t('needRead')); }
      pending = {signature, action, body: {...intent, request_key: `ui26-memory:${key()}`,
        expected_scope_revision: snapshot.scope_revision}};
    }
    try {
      const result = await ctx.http(`${BASE}/${action}`, {method:'POST', body:pending.body});
      const receipt = result.receipt;
      if (result.snapshot) {
        snapshots.set(intent.scope, result.snapshot); loaded = true;
        prototype.set('MEMORY', facts().map(f => ({id:f.context_id, text:f.summary, when:f.updated_at})));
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
    if (!summary || [...summary].length > 500) throw new Error(t('badLength'));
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
      throw new Error(t('changed'));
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
    if (!selected) throw new Error(t('noScope'));
    composing = true;
    const input = prototype.get('input');
    if (!globalThis.matchMedia?.('(min-width:1181px)').matches) prototype.call('closePanel');
    input.value = t('prefix'); prototype.call('grow'); input.focus(); input.setSelectionRange(input.value.length,input.value.length);
  }

  function submit(event) {
    if (!composing || event.target.id !== 'composer') return;
    const input = prototype.get('input'), draft = input.value;
    if (!/^(?:记住[：:]|Remember:\s*)/i.test(draft)) { composing = false; return; }
    event.preventDefault(); event.stopImmediatePropagation();
    void remember(draft.replace(/^(?:记住[：:]|Remember:)\s*/i, '')).then(result => {
      if (result.receipt.applied === true || ['already_recorded','unchanged'].includes(result.receipt.reason)) {
        composing = false;
        if (input.value === draft) { input.value = ''; prototype.call('grow'); }
      }
    }).catch(error => ctx.ui.toast(error.message));
  }
  function toggleImport(force) {
    importOpen = typeof force === 'boolean' ? force : !importOpen;
    if (prototype.get('panelSub') !== 'memory') {
      prototype.set('panelSub', 'memory');
    }
    paint();
    return importHandle;
  }

  function change(event) { if (event.target.matches?.('[data-memory-scope]')) selected = event.target.value; }
  function handleClick(event) {
    const btn = event?.target?.closest?.('[data-memory-import-trigger]');
    if (btn) toggleImport();
  }
  const invalidateAuth = () => {
    ++generation;
    scopes = []; snapshots.clear(); selected = ''; pending = null; loaded = false;
    prototype.set('MEMORY', []);
    status = `当前记忆不可读取：AUTH_REQUIRED`;
    paint();
  };
  const resetComposing = () => { composing = false; };
  const offAuth = [
    ctx.on?.('auth:stale', invalidateAuth),
    ctx.on?.('auth:retired', invalidateAuth),
    ctx.on?.('shell:view', resetComposing),
    ctx.on?.('chat:session', resetComposing),
    ctx.on?.('migration:applied', () => { if (loaded) void refresh().catch(() => {}); }),
  ].filter(Boolean);
  prototype.set('MEMORY', []);
  prototype.set('renderPanel', render);
  ctx.root.addEventListener('submit', submit, true);
  ctx.root.addEventListener('change', change);
  ctx.root.addEventListener('click', handleClick);
  const doc=ctx.root.ownerDocument, onLanguage=()=>localize();
  doc?.addEventListener?.('mimi:language',onLanguage);
  return {open, add, remember, forget, refresh, toggleImport,
    dispose() {
      offAuth.forEach(fn => fn());
      importHandle?.dispose?.();
      importHandle = null;
      doc?.removeEventListener?.('mimi:language',onLanguage);
      ++generation;
      ctx.root.removeEventListener('submit', submit, true); ctx.root.removeEventListener('change', change);
      ctx.root.removeEventListener('click', handleClick);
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
    'memory:import': (payload, ctx) => instances.get(ctx).toggleImport(payload?.open),
  },
};
