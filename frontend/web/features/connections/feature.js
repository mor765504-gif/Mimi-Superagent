import {language} from '../../shared/i18n.js';
const say = (zh, en) => language() === 'en' ? en : zh;
// Keep the native settings renderer, fonts, habits, mascot and layout.
// Only the five owned rows receive authoritative source facts and actions.
export const SOURCE_ROWS = Object.freeze({c1: 'wecom', c2: 'zotero', c3: 'bilibili', c4: 'gmail', c5: 'calendar'});
const states = new WeakMap();
const fields = ['configured', 'healthy', 'enabled', 'full_ready'];
const display = value => value === true ? say('是', 'Yes') : value === false ? say('否', 'No') : say('未知', 'Unknown');

function state(ctx) {
  if (!states.has(ctx)) states.set(ctx, {sources: new Map(), pending: new Map(), error: null, loading: false});
  return states.get(ctx);
}

export function present(status) {
  return fields.map(key => `${key}: ${display(status?.[key])}`).join(' · ');
}

function paint(ctx, body) {
  if (ctx.prototype.get?.('panelSub') === 'memory') return;
  const s = state(ctx);
  const doc = body?.ownerDocument || ctx.root?.ownerDocument || globalThis.document;
  if (doc?.createElement && !body.querySelector?.('[data-connections-cap-entry]')) {
    const firstOpt = body.querySelector?.('.opt');
    if (firstOpt?.parentNode) {
      const capEntry = doc.createElement('div');
      capEntry.className = 'opt';
      capEntry.dataset.connectionsCapEntry = '';
      capEntry.innerHTML = `<span class="t"><b>${say('能力目录与认证队列', 'Capability Catalog & Auth Queue')}</b><span>${say('国内 / 国际双预设 · 五列快选与恢复', 'CN / Global presets · 5-column quick select')}</span></span><button type="button" class="mini" data-open-capabilities>${say('打开能力中心', 'Capabilities')}</button>`;
      firstOpt.parentNode.insertBefore(capEntry, firstOpt);
    }
  } else if (body.querySelector?.('[data-connections-cap-entry]')) {
    const capEntry = body.querySelector('[data-connections-cap-entry]');
    const title = capEntry.querySelector('.t b'), desc = capEntry.querySelector('.t span'), btn = capEntry.querySelector('[data-open-capabilities]');
    if (title) title.textContent = say('能力目录与认证队列', 'Capability Catalog & Auth Queue');
    if (desc) desc.textContent = say('国内 / 国际双预设 · 五列快选与恢复', 'CN / Global presets · 5-column quick select');
    if (btn) btn.textContent = say('打开能力中心', 'Capabilities');
  }
  if (doc?.createElement && !body.querySelector?.('[data-connections-usage-entry]')) {
    const capEntry = body.querySelector?.('[data-connections-cap-entry]') || body.querySelector?.('.opt');
    if (capEntry?.parentNode) {
      const usageEntry = doc.createElement('div');
      usageEntry.className = 'opt';
      usageEntry.dataset.connectionsUsageEntry = '';
      usageEntry.innerHTML = `<span class="t"><b>${say('真实用量与号池额度', 'Usage & Quota Readback')}</b><span>${say('仅显示宿主实测与账本回读，缺失保持未知', 'Observed ledger & quota readback only; missing values stay unknown')}</span></span><button type="button" class="mini" data-act="pools">${say('查看用量与额度', 'Usage & quota')}</button>`;
      capEntry.after ? capEntry.after(usageEntry) : capEntry.parentNode.insertBefore(usageEntry, capEntry.nextSibling);
    }
  } else if (body.querySelector?.('[data-connections-usage-entry]')) {
    const usageEntry = body.querySelector('[data-connections-usage-entry]');
    const title = usageEntry.querySelector('.t b'), desc = usageEntry.querySelector('.t span'), btn = usageEntry.querySelector('[data-act="pools"]');
    if (title) title.textContent = say('真实用量与号池额度', 'Usage & Quota Readback');
    if (desc) desc.textContent = say('仅显示宿主实测与账本回读，缺失保持未知', 'Observed ledger & quota readback only; missing values stay unknown');
    if (btn) btn.textContent = say('查看用量与额度', 'Usage & quota');
  }
  for (const button of body.querySelectorAll('button[data-act="connect"]')) {
    const source = SOURCE_ROWS[button.dataset.id];
    if (!source) continue;
    const status = s.sources.get(source), request = s.pending.get(source), pending = request?.running;
    const row = button.closest('.opt');
    if (!row) continue;
    const text = row.querySelector('.t');
    const facts = text.querySelector('[data-connections-facts]') || doc.createElement('span');
    facts.dataset.connectionsFacts = source;
    const reason = s.error || status?.last_action_error || status?.reason;
    facts.textContent = `${present(status)}${reason ? ` · ${reason}` : ''}`;
    facts.setAttribute('role', 'status');
    if (!facts.isConnected) text.append(facts);
    const target = status?.binding_target || status?.observed_target;
    if (target) {
      const binding = text.querySelector('[data-connections-binding]') || doc.createElement('span');
      binding.dataset.connectionsBinding = '';
      binding.textContent = `${say('绑定', 'Binding')}: ${target} · ${status.activation_scope || 'core_binding'}`;
      if (!binding.isConnected) text.append(binding);
    } else {
      text.querySelector('[data-connections-binding]')?.remove();
    }
    if (status?.last_verified) {
      const time = text.querySelector('[data-connections-time]') || doc.createElement('span');
      time.dataset.connectionsTime = '';
      time.textContent = `${say('来源观察', 'Last observed')}: ${status.last_verified}${status.fresh === false ? ` · ${say('已过期', 'Stale')}` : ''}`;
      if (!time.isConnected) text.append(time);
    } else {
      text.querySelector('[data-connections-time]')?.remove();
    }
    if (status?.next_action) {
      const repair = text.querySelector('[data-connections-repair]') || doc.createElement('span');
      repair.dataset.connectionsRepair = '';
      repair.textContent = status.next_action;
      if (!repair.isConnected) text.append(repair);
    } else {
      text.querySelector('[data-connections-repair]')?.remove();
    }
    button.classList.toggle('on', status?.full_ready === true);
    button.dataset.operation = request?.operation || (status?.enabled === true ? 'disconnect' : 'connect');
    button.textContent = pending ? say('处理中…', 'Working…') : request ? say('核对结果', 'Check result') : status?.enabled === true ? say('停用', 'Disable') : say('连接', 'Connect');
    button.setAttribute('aria-label', `${button.textContent} ${source}`);
    button.setAttribute('aria-busy', String(Boolean(pending)));
    button.disabled = Boolean(pending); // Only while that exact action is in flight.
    const refresh = row.querySelector('[data-act="connections-refresh"]') || doc.createElement('button');
    refresh.className = 'mini'; refresh.dataset.act = 'connections-refresh';
    refresh.dataset.id = button.dataset.id; refresh.textContent = say('回读', 'Refresh');
    if (!refresh.isConnected) row.append(refresh);
  }
}

function refreshPanel(ctx) {
  const sub = ctx.prototype.get?.('panelSub');
  const body = ctx.slots?.['p-body'] || ctx.root?.querySelector?.('#p-body');
  if (sub === 'settings' && body?.querySelector?.('[data-v18-settings-root]')) {
    paint(ctx, body);
    return;
  }
  if (typeof sub !== 'string' || sub === '' || sub === 'settings') ctx.prototype.call('renderPanel');
}

export async function load(ctx) {
  const s = state(ctx);
  if (s.loading) return s.loading;
  s.loading = (async () => {
    try {
      const result = await ctx.http('/api/features/connections/sources');
      if (!Array.isArray(result.sources)) throw new Error('连接状态回执无效');
      s.sources = new Map(result.sources.map(row => [row.source, row])); s.error = null;
      // Prototype on is presentation only, derived from current host readback.
      const rows = ctx.prototype.get('CONNECT');
      for (const row of rows) row.on = s.sources.get(SOURCE_ROWS[row.id])?.full_ready === true;
      ctx.emit('connections:status', result);
      return result;
    } catch (error) {
      s.error = error.code || error.message;
      // Stale successful states must not remain executable after a failed read.
      s.sources = new Map([...s.sources].map(([key, row]) => [key, {...row,
        healthy: null, full_ready: false, executable: false, fresh: false}]));
      for (const row of ctx.prototype.get('CONNECT')) row.on = false;
      throw error;
    } finally { s.loading = false; refreshPanel(ctx); }
  })();
  return s.loading;
}

const KNOWN_SOURCES = new Set(Object.values(SOURCE_ROWS));

export async function connect(payload, ctx) {
  const s = state(ctx), id = payload.id ?? payload.args?.[0];
  const candidate = payload.source ?? id;
  const source = SOURCE_ROWS[id] || (KNOWN_SOURCES.has(candidate) ? candidate : null);
  if (!source) throw new Error('未知连接来源');
  if (s.pending.get(source)?.running) return s.pending.get(source).promise;
  let status = s.sources.get(source);
  if (!status || s.error) { await load(ctx); status = s.sources.get(source); }
  if (s.pending.get(source)?.running) return s.pending.get(source).promise;
  if (!Number.isInteger(status?.version)) throw new Error(status?.reason || '来源权限或状态不可用');
  const requested = payload.operation || payload.dataset?.operation;
  const operation = s.pending.get(source)?.operation || requested || (status.enabled === true ? 'disconnect' : 'connect');
  if (!status.actions?.includes(operation)) throw new Error('宿主未授予此来源操作权限');
  // Keep the same request key across transport failures. A repeated click can
  // read the durable Core receipt, never implicitly replay an external effect.
  let pending = s.pending.get(source);
  if (!pending || pending.operation !== operation) {
    pending = {operation, request_key: globalThis.crypto.randomUUID(), expected_version: status.version};
  }
  pending.running = true; s.pending.set(source, pending); refreshPanel(ctx);
  pending.promise = (async () => {
    try {
      const receipt = await ctx.http('/api/features/connections/action', {method: 'POST', body: {
        source, operation, request_key: pending.request_key, expected_version: pending.expected_version,
      }});
      if (receipt.status !== 'PASS' || !receipt.current) throw new Error(receipt.reason || '连接操作未成功');
      s.sources.set(source, receipt.current); s.pending.delete(source);
      ctx.emit('connections:receipt', receipt);
      ctx.ui.toast(operation === 'disconnect' ? say('已停用此绑定；第三方授权保留', 'Binding disabled; third-party authorization remains') : say('绑定已回读', 'Binding refreshed'));
      await load(ctx);
      return receipt;
    } catch (error) {
      const receipt = error.details;
      if (receipt?.current) {
        s.sources.set(source, {...receipt.current, last_action_error: receipt.reason});
        s.pending.delete(source); ctx.emit('connections:receipt', receipt);
      } else if (error.status && error.status < 500) {
        s.pending.delete(source);
      }
      const row = s.sources.get(source);
      if (row) s.sources.set(source, {...row,
        ...(!receipt?.current ? {full_ready: false, executable: false} : {}),
        last_action_error: error.code || error.message});
      throw error;
    } finally { pending.running = false; refreshPanel(ctx); }
  })();
  return pending.promise;
}

export default {
  id: 'connections',
  async mount(ctx) {
    const original = ctx.prototype.get('settingsPanel');
    const rows = ctx.prototype.get('CONNECT');
    for (const row of rows) row.on = false;
    const renderer = body => { original(body); paint(ctx, body); };
    ctx.prototype.set('settingsPanel', renderer);
    const invalidate = reason => {
      const s = state(ctx);
      s.error = reason;
      s.sources = new Map([...s.sources].map(([key, row]) => [key, {...row,
        healthy: null, full_ready: false, executable: false, fresh: false}]));
      if (reason === 'AUTH_RETIRED') s.pending.clear();
      for (const row of ctx.prototype.get('CONNECT')) row.on = false;
      refreshPanel(ctx);
    };
    const stops = [
      ctx.on('connections:reload', () => { void load(ctx).catch(error => ctx.ui.toast(error.message)); }),
      ctx.on('auth:stale', () => invalidate('AUTH_REQUIRED')),
      ctx.on('auth:retired', () => invalidate('AUTH_RETIRED')),
    ];
    const doc = ctx.root.ownerDocument;
    const localeChanged = () => { const body = ctx.slots['p-body']; if (body) paint(ctx, body); };
    doc?.addEventListener?.('mimi:language', localeChanged);
    const timer = setInterval(() => {
      if (doc?.visibilityState === 'hidden') return;
      if (ctx.root.querySelector('button[data-act="connect"]')) void load(ctx).catch(error => ctx.ui.toast(error.message));
    }, 60000);
    // Mount stays installed on unavailable upstream; buttons remain real actions.
    await load(ctx).catch(error => ctx.ui.toast(error.message));
    return () => {
      stops.forEach(fn => fn?.());
      doc?.removeEventListener?.('mimi:language', localeChanged);
      clearInterval(timer);
      if (ctx.prototype.get('settingsPanel') === renderer) ctx.prototype.set('settingsPanel', original);
      states.delete(ctx);
    };
  },
  actions: {connect, 'connections-refresh': (_payload, ctx) => load(ctx)},
};

export function getConnectionsSnapshot(ctx) {
  const s = states.get(ctx);
  return {
    loaded: Boolean(s && s.sources.size > 0),
    error: s?.error || null,
    sources: s ? [...s.sources.values()] : [],
  };
}
