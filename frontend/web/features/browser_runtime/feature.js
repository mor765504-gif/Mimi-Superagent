import {enterpriseFeature} from '../../shell/enterprise.js';
import {sanitizeHandoffPayload} from '../../shared/browser_runtime/handoff.js';
import {language} from '../../shared/i18n.js';

const base = enterpriseFeature('browser_runtime');

function handoffLabel(record, doc) {
  const en = language(doc) === 'en';
  const statusMap = {
    waiting_user: en ? 'Waiting for you in the browser' : '等待你在浏览器中完成操作',
    resumed: en ? 'Resumed' : '已恢复执行',
    cancelled: en ? 'Cancelled' : '已取消接管',
  };
  const parts = [
    (record.browser_app === 'mimi_browser' || record.browser_app === 'ego_lite')
      ? 'Mimi Browser'
      : record.browser_app,
    record.reason?.toUpperCase?.() || 'LOGIN',
    record.target_url_origin || 'unknown-origin',
    statusMap[record.status] || record.status || 'UNKNOWN',
  ];
  if (record.environment_id) {
    parts.push(record.environment_id);
  }
  return parts.join(' · ');
}

function controlLabel(controlState, doc) {
  const en = language(doc) === 'en';
  const human = Boolean(controlState?.human_takeover_active || controlState?.control_owner === 'human');
  const text = human
    ? (en ? 'Browser control: Human takeover active (agent paused)' : '浏览器控制权：人工接管中（助手已暂停）')
    : (en ? 'Browser control: Agent active' : '浏览器控制权：助手控制中');
  return controlState?.environment_id ? `${text} · ${controlState.environment_id}` : text;
}

export default {
  id: 'browser_runtime',
  mount(ctx) {
    const baseCleanup = base.mount(ctx);
    const doc = ctx.root?.ownerDocument || globalThis.document;
    const handoffs = new Map();
    let controlState = null;
    let disposed = false;

    const existing = doc?.defaultView?.ui26BrowserHandoff?.all?.();
    if (Array.isArray(existing)) {
      for (const item of existing) {
        try {
          const clean = sanitizeHandoffPayload(item);
          handoffs.set(clean.handoff_id, clean);
        } catch {}
      }
    }

    const paint = () => {
      if (disposed || !doc?.createElement) return;
      const host = (ctx.slots?.enterprise || ctx.root)?.querySelector?.('[data-enterprise-feature="browser_runtime"]');
      if (!host) return;
      let box = host.querySelector('[data-browser-handoff-status]');
      const records = [...handoffs.values()];
      if (!records.length && !controlState) {
        box?.remove?.();
        return;
      }
      if (!box) {
        box = doc.createElement('div');
        box.dataset.browserHandoffStatus = '';
        box.setAttribute('role', 'status');
        host.prepend(box);
      }
      box.replaceChildren();
      if (controlState) {
        const badge = doc.createElement('p');
        badge.dataset.browserControlOwner = controlState.human_takeover_active ? 'human' : 'agent';
        if (controlState.environment_id) {
          badge.dataset.environmentId = controlState.environment_id;
        }
        badge.textContent = controlLabel(controlState, doc);
        box.append(badge);
      }
      for (const rec of records) {
        const p = doc.createElement('p');
        p.dataset.handoffId = rec.handoff_id;
        p.dataset.handoffStatus = rec.status;
        if (rec.environment_id) {
          p.dataset.environmentId = rec.environment_id;
        }
        p.textContent = handoffLabel(rec, doc);
        box.append(p);
      }
    };

    const recordEvent = (raw, overrideStatus = null) => {
      if (disposed || !raw || typeof raw !== 'object') return;
      try {
        const clean = sanitizeHandoffPayload({
          ...raw,
          ...(overrideStatus ? { status: overrideStatus } : {}),
        });
        handoffs.set(clean.handoff_id, clean);
        controlState = {
          session_id: clean.session_id,
          control_owner: clean.status === 'waiting_user' ? 'human' : 'agent',
          human_takeover_active: clean.status === 'waiting_user',
          environment_id: clean.environment_id || controlState?.environment_id || null,
        };
        paint();
      } catch {}
    };

    const recordControl = raw => {
      if (disposed || !raw || typeof raw !== 'object') return;
      controlState = {
        session_id: raw.session_id || controlState?.session_id || '',
        control_owner: raw.control_owner === 'human' || raw.human_takeover_active ? 'human' : 'agent',
        human_takeover_active: Boolean(raw.human_takeover_active || raw.control_owner === 'human'),
        environment_id: raw.environment_id || controlState?.environment_id || null,
      };
      paint();
    };

    const clear = () => {
      handoffs.clear();
      controlState = null;
      paint();
    };

    const offs = [
      ctx.on?.('browser:handoff', p => recordEvent(p)),
      ctx.on?.('browser:handoff-state', p => recordEvent(p)),
      ctx.on?.('browser:handoff-resumed', p => recordEvent(p, 'resumed')),
      ctx.on?.('browser:handoff-cancelled', p => recordEvent(p, 'cancelled')),
      ctx.on?.('browser:control-state', p => recordControl(p)),
      ctx.on?.('enterprise:configure', d => { if (d?.id === 'browser_runtime') queueMicrotask(paint); }),
      ctx.on?.('auth:stale', clear),
      ctx.on?.('auth:retired', clear),
    ].filter(Boolean);

    const onLanguage = () => paint();
    doc?.addEventListener?.('mimi:language', onLanguage);
    paint();

    const cleanup = () => {
      if (disposed) return;
      disposed = true;
      offs.forEach(fn => fn());
      doc?.removeEventListener?.('mimi:language', onLanguage);
      handoffs.clear();
      controlState = null;
      baseCleanup?.();
    };
    cleanup.ready = baseCleanup?.ready;
    return cleanup;
  },
};
