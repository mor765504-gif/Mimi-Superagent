// Keep the native settings renderer, fonts, habits, mascot and layout.
// Only the five owned rows receive authoritative source facts and actions.
export const SOURCE_ROWS = Object.freeze({c1: 'wecom', c2: 'zotero', c3: 'bilibili', c4: 'gmail', c5: 'calendar'});
const states = new WeakMap();
const fields = ['configured', 'healthy', 'enabled', 'full_ready'];
const display = value => value === true ? '是' : value === false ? '否' : '未知';

function state(ctx) {
  if (!states.has(ctx)) states.set(ctx, {sources: new Map(), pending: new Map(), error: null, loading: false});
  return states.get(ctx);
}

export function present(status) {
  return fields.map(key => `${key}: ${display(status?.[key])}`).join(' · ');
}

function paint(ctx, body) {
  const s = state(ctx);
  for (const button of body.querySelectorAll('button[data-act="connect"]')) {
    const source = SOURCE_ROWS[button.dataset.id];
    if (!source) continue;
    const status = s.sources.get(source), request = s.pending.get(source), pending = request?.running;
    const row = button.closest('.opt');
    if (!row) continue;
    const text = row.querySelector('.t');
    const facts = document.createElement('span');
    facts.dataset.connectionsFacts = source;
    const reason = s.error || status?.last_action_error || status?.reason;
    facts.textContent = `${present(status)}${reason ? ` · ${reason}` : ''}`;
    facts.setAttribute('role', 'status');
    text.append(facts);
    const target = status?.binding_target || status?.observed_target;
    if (target) {
      const binding = document.createElement('span');
      binding.textContent = `绑定：${target} · ${status.activation_scope || 'core_binding'}`;
      text.append(binding);
    }
    if (status?.last_verified) {
      const time = document.createElement('span');
      time.textContent = `来源观察：${status.last_verified}${status.fresh === false ? ' · 已过期' : ''}`;
      text.append(time);
    }
    if (status?.next_action) {
      const repair = document.createElement('span');
      repair.textContent = status.next_action;
      text.append(repair);
    }
    button.classList.toggle('on', status?.full_ready === true);
    button.dataset.operation = request?.operation || (status?.enabled === true ? 'disconnect' : 'connect');
    button.textContent = pending ? '处理中…' : request ? '核对结果' : status?.enabled === true ? '停用' : '连接';
    button.setAttribute('aria-label', `${button.textContent} ${source}`);
    button.setAttribute('aria-busy', String(Boolean(pending)));
    button.disabled = Boolean(pending); // Only while that exact action is in flight.
    const refresh = document.createElement('button');
    refresh.className = 'mini'; refresh.dataset.act = 'connections-refresh';
    refresh.dataset.id = button.dataset.id; refresh.textContent = '回读';
    row.append(refresh);
  }
}

function refreshPanel(ctx) { ctx.prototype.call('renderPanel'); }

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

export async function connect(payload, ctx) {
  const s = state(ctx), id = payload.id ?? payload.args?.[0];
  const source = SOURCE_ROWS[id];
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
      ctx.ui.toast(operation === 'disconnect' ? '已停用此绑定；第三方授权保留' : '绑定已回读');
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
    const stop = ctx.on('connections:reload', () => { void load(ctx).catch(error => ctx.ui.toast(error.message)); });
    const timer = setInterval(() => {
      if (ctx.root.querySelector('button[data-act="connect"]')) void load(ctx).catch(error => ctx.ui.toast(error.message));
    }, 60000);
    // Mount stays installed on unavailable upstream; buttons remain real actions.
    await load(ctx).catch(error => ctx.ui.toast(error.message));
    return () => {
      stop();
      clearInterval(timer);
      if (ctx.prototype.get('settingsPanel') === renderer) ctx.prototype.set('settingsPanel', original);
      states.delete(ctx);
    };
  },
  actions: {connect, 'connections-refresh': (_payload, ctx) => load(ctx)},
};
