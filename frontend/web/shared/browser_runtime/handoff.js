// SEAM-05 / VNext17 Seam-4: Mimi Browser Bidirectional Handoff UI Card,
// User-Initiated Takeover, Pause/Resume & Zero-Secret Enforcement.
// Consumes `browser.handoff` (`mimi-ui/1` SSE event) and exposes explicit
// `requestHandoff`, `initiateUserTakeover`, `syncStatus`, `resumeAfterUserAuth`,
// and `cancelHandoff` actions.
// Passwords, OTPs, cookies, auth headers, and payment secrets are NEVER accepted,
// rendered as inputs, stored in frontend state, or logged.

export const HANDOFF_REASONS = Object.freeze(['login', 'mfa', 'payment', 'captcha']);
export const USER_TAKEOVER_REASONS = Object.freeze(['manual']);
export const ALL_HANDOFF_REASONS = Object.freeze(['login', 'mfa', 'payment', 'captcha', 'manual']);

const SECRET_FIELD_NAMES = new Set([
  'password', 'passwd', 'pwd', 'secret', 'otp', 'totp', 'code', 'passcode',
  'cookie', 'cookies', 'set_cookie', 'authorization', 'auth_header', 'headers',
  'token', 'access_token', 'refresh_token', 'id_token',
  'card_number', 'cvv', 'cvc', 'pan', 'pin', 'credential', 'api_key',
]);

const REASON_PROMPTS = Object.freeze({
  login: {
    zhTitle: '需要你在 Mimi 浏览器完成账号登录',
    enTitle: 'Sign in directly in Mimi Browser',
    zhBody: '当前页面触发了登录门禁。请切到 Mimi 浏览器亲自完成登录后点击「我已完成，继续」；秘秘不会代填或读取密码。',
    enBody: 'A login gate was reached. Sign in directly inside Mimi Browser, then click Resume. Mimi never fills or reads passwords.',
  },
  mfa: {
    zhTitle: '需要你在 Mimi 浏览器完成双重验证 (MFA)',
    enTitle: 'Complete MFA verification in Mimi Browser',
    zhBody: '请在 Mimi 浏览器中输入验证码或确认设备推送，完成后点击「我已完成，继续」。',
    enBody: 'Enter your verification code or approve the prompt inside Mimi Browser, then click Resume.',
  },
  payment: {
    zhTitle: '检测到支付确认边界，请在 Mimi 浏览器亲自核对',
    enTitle: 'Payment boundary — review and confirm in Mimi Browser',
    zhBody: '涉及订单或支付确认的操作已暂停。请在 Mimi 浏览器核对金额与收款方并自行决定是否完成，或点击「取消接管」。',
    enBody: 'Automation paused at a payment step. Review the order directly in Mimi Browser, or cancel this handoff.',
  },
  captcha: {
    zhTitle: '需要你在 Mimi 浏览器完成人机验证',
    enTitle: 'Complete human verification in Mimi Browser',
    zhBody: '目标站点要求真人完成验证挑战。请在 Mimi 浏览器完成后点击「我已完成，继续」。',
    enBody: 'The site requested human verification. Complete it directly in Mimi Browser, then click Resume.',
  },
  manual: {
    zhTitle: '你已接管 Mimi 浏览器控制权',
    enTitle: 'You have taken over Mimi Browser',
    zhBody: '秘秘自动化操作已暂停，不会与你的输入争用。在 Mimi 浏览器中完成操作后，点击「归还控制权，继续」。',
    enBody: 'Agent automation is paused so it will not fight your input. When finished in Mimi Browser, click Resume to return control.',
  },
});

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

export function sanitizeOrigin(raw) {
  if (typeof raw !== 'string' || !raw.trim()) return 'unknown-origin';
  const trimmed = raw.trim();
  if (trimmed === 'about:blank') return 'about:blank';
  if (trimmed === 'file://local') return 'file://local';
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'file:') return 'file://local';
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return 'unknown-origin';
    // URL.origin only contains scheme + host + optional port (never userinfo, path, query, or hash).
    return parsed.origin;
  } catch {
    return 'unknown-origin';
  }
}

export function sanitizeHandoffPayload(raw) {
  if (!raw || typeof raw !== 'object') throw new Error('Invalid browser.handoff payload');
  const cleaned = {};
  for (const [k, v] of Object.entries(raw)) {
    if (SECRET_FIELD_NAMES.has(k.toLowerCase())) continue;
    if (typeof v === 'string' && /(password|cookie|bearer\s+[a-z0-9._-]+|cvv)/i.test(k)) continue;
    cleaned[k] = v;
  }
  const handoff_id = String(cleaned.handoff_id || '').trim();
  if (!handoff_id) throw new Error('handoff_id required');
  const reason = ALL_HANDOFF_REASONS.includes(cleaned.reason) ? cleaned.reason : 'login';
  const browser_app = String(cleaned.browser_app || 'mimi_browser').trim() || 'mimi_browser';
  const session_id = String(cleaned.session_id || '').trim();
  const status = ['waiting_user', 'resumed', 'cancelled'].includes(cleaned.status)
    ? cleaned.status
    : 'waiting_user';
  const out = {
    handoff_id,
    browser_app,
    session_id,
    reason,
    target_url_origin: sanitizeOrigin(cleaned.target_url_origin),
    status,
  };
  if (typeof cleaned.environment_id === 'string' && cleaned.environment_id.trim()) {
    out.environment_id = cleaned.environment_id.trim();
  }
  if (cleaned.initiated_by === 'user' || cleaned.initiated_by === 'agent') {
    out.initiated_by = cleaned.initiated_by;
  }
  if (cleaned.control_owner === 'human' || cleaned.control_owner === 'agent') {
    out.control_owner = cleaned.control_owner;
  }
  return out;
}

export function renderHandoffCardHTML(record, { lang = 'zh-CN' } = {}) {
  const en = String(lang).toLowerCase().startsWith('en');
  const copy = REASON_PROMPTS[record.reason] || REASON_PROMPTS.login;
  const waiting = record.status === 'waiting_user';
  const busy = Boolean(record.busy);
  const appLabel = (record.browser_app === 'mimi_browser' || record.browser_app === 'ego_lite')
    ? 'Mimi Browser'
    : record.browser_app;
  const controlLabel = waiting
    ? (en ? 'Human control (agent paused)' : '人工控制中（助手已暂停）')
    : (en ? 'Agent control' : '助手控制中');
  const resumeLabel = record.reason === 'manual'
    ? (en ? 'Return control — Resume' : '归还控制权，继续')
    : (en ? 'I finished — Resume' : '我已完成，继续');

  let statusNote = '';
  if (record.status === 'resumed') {
    statusNote = en ? 'Verified and resumed.' : '已确认会话就绪并恢复执行。';
  } else if (record.status === 'cancelled') {
    statusNote = en ? 'Handoff cancelled; no action or input was submitted.' : '已取消接管，未提交任何输入或操作。';
  } else if (record.notice) {
    statusNote = record.notice;
  }

  return `<section class="browser-handoff-card" data-handoff-card="${esc(record.handoff_id)}" data-handoff-reason="${esc(record.reason)}" data-handoff-status="${esc(record.status)}" data-control-owner="${esc(waiting ? 'human' : 'agent')}"${record.environment_id ? ` data-environment-id="${esc(record.environment_id)}"` : ''} role="region" aria-label="${esc(en ? 'Browser handoff' : '浏览器人工接管')}">
    <div class="browser-handoff-top">
      <span class="browser-handoff-app">${esc(appLabel)} · ${esc(record.reason.toUpperCase())} · ${esc(controlLabel)}</span>
      <code class="browser-handoff-origin">${esc(record.target_url_origin)}</code>
      ${record.environment_id ? `<code class="browser-handoff-env">${esc(record.environment_id)}</code>` : ''}
    </div>
    <b>${esc(en ? copy.enTitle : copy.zhTitle)}</b>
    <p>${esc(en ? copy.enBody : copy.zhBody)}</p>
    <p class="browser-handoff-sec">${esc(en
      ? 'Zero-secret boundary: passwords, OTPs, cookies, and payment details are never entered into or stored by Mimi.'
      : '安全边界：密码、验证码、Cookie 与支付信息仅在内置浏览器窗口内由你本人操作，秘秘绝不采集或写入日志。')}</p>
    ${statusNote ? `<p role="status"><b>${esc(statusNote)}</b></p>` : ''}
    <div class="browser-handoff-actions">
      ${waiting ? `<button type="button" data-handoff-focus-app="${esc(record.handoff_id)}" ${busy ? 'disabled' : ''}>${esc(en ? 'Open Mimi Browser' : '切到 Mimi 浏览器')}</button>` : ''}
      <button type="button" class="primary" data-handoff-resume="${esc(record.handoff_id)}" ${!waiting || busy ? 'disabled' : ''}>${esc(resumeLabel)}</button>
      <button type="button" data-handoff-cancel="${esc(record.handoff_id)}" ${!waiting || busy ? 'disabled' : ''}>${esc(en ? 'Cancel handoff' : '取消接管')}</button>
    </div>
  </section>`;
}

export function createBrowserHandoffController(
  ctx,
  { requestKey = () => globalThis.crypto?.randomUUID?.() || `hk-${Date.now()}-${Math.random().toString(36).slice(2)}` } = {},
) {
  const handoffs = new Map();
  let disposed = false;

  const doc = () => ctx.root?.ownerDocument || globalThis.document;
  const en = () => Boolean(doc()?.documentElement?.lang?.toLowerCase().startsWith('en'));

  function activeSessionId() {
    const thread = ctx.slots?.thread || ctx.root?.querySelector?.('#thread');
    const fromNode = thread?.querySelector?.('[data-session-id]')?.dataset?.sessionId;
    if (fromNode) return fromNode;
    return ctx.auth?.allowed_sessions?.[0] || null;
  }

  function paint() {
    if (disposed) return;
    const thread = ctx.slots?.thread || ctx.root?.querySelector?.('#thread');
    if (!thread?.ownerDocument?.createElement) return;

    const currentSid = activeSessionId();
    const visible = [...handoffs.values()].filter(
      h => !currentSid || !h.session_id || h.session_id === currentSid || h.session_id === 'capability-setup',
    );

    let container = thread.querySelector?.(':scope > [data-browser-handoff-host]');
    if (!visible.length) {
      container?.remove?.();
      return;
    }
    if (!container) {
      container = thread.ownerDocument.createElement('div');
      container.className = 'browser-handoff-list';
      container.dataset.browserHandoffHost = '';
      thread.append(container);
    } else if (container.nextSibling) {
      thread.append(container);
    }
    const lang = doc()?.documentElement?.lang || 'zh-CN';
    container.innerHTML = visible.map(item => renderHandoffCardHTML(item, { lang })).join('');
  }

  function requestHandoff(raw) {
    const clean = sanitizeHandoffPayload(raw);
    const existing = handoffs.get(clean.handoff_id);
    const record = {
      ...clean,
      busy: false,
      notice: existing?.notice || '',
      resumeKey: existing?.resumeKey || null,
      cancelKey: existing?.cancelKey || null,
    };
    handoffs.set(clean.handoff_id, record);
    paint();
    const snap = snapshot(clean.handoff_id);
    ctx.emit?.('browser:handoff-state', snap);
    ctx.emit?.('browser:control-state', {
      session_id: snap.session_id,
      control_owner: snap.status === 'waiting_user' ? 'human' : 'agent',
      human_takeover_active: snap.status === 'waiting_user',
      handoff_id: snap.handoff_id,
      ...(snap.environment_id ? { environment_id: snap.environment_id } : {}),
    });
    return snap;
  }

  async function initiateUserTakeover({
    session_id = activeSessionId(),
    target_url_origin = 'about:blank',
    environment_id = null,
    reason = 'manual',
  } = {}) {
    if (!session_id) throw new Error('session_id required');
    const body = {
      session_id,
      reason: ALL_HANDOFF_REASONS.includes(reason) ? reason : 'manual',
      target_url: sanitizeOrigin(target_url_origin),
      initiated_by: 'user',
      request_key: requestKey(),
    };
    if (environment_id) body.environment_id = String(environment_id).trim();
    const res = await ctx.http('/api/features/browser_runtime/handoff/request', {
      method: 'POST',
      body,
    });
    return requestHandoff({
      handoff_id: res?.handoff_id,
      browser_app: res?.browser_app || 'mimi_browser',
      session_id: res?.session_id || session_id,
      reason: res?.reason || body.reason,
      target_url_origin: res?.target_url_origin || body.target_url,
      status: res?.status || 'waiting_user',
      initiated_by: 'user',
      control_owner: 'human',
      ...(res?.environment_id || environment_id ? { environment_id: res?.environment_id || environment_id } : {}),
    });
  }

  async function syncStatus(sessionId = activeSessionId()) {
    if (!sessionId) return null;
    const res = await ctx.http('/api/features/browser_runtime/handoff/status', {
      method: 'POST',
      body: { session_id: sessionId },
    });
    if (res?.active_handoff?.handoff_id) {
      requestHandoff(res.active_handoff);
    } else if (res && res.paused === false) {
      for (const rec of handoffs.values()) {
        if (rec.session_id === sessionId && rec.status === 'waiting_user') {
          rec.status = res.status === 'cancelled' ? 'cancelled' : 'resumed';
          rec.control_owner = 'agent';
          rec.resumeKey = null;
          rec.cancelKey = null;
          rec.notice = '';
        }
      }
      paint();
    }
    ctx.emit?.('browser:control-state', {
      session_id: sessionId,
      control_owner: res?.control_owner || (res?.paused ? 'human' : 'agent'),
      human_takeover_active: Boolean(res?.human_takeover_active || res?.paused),
      ...(res?.environment_id ? { environment_id: res.environment_id } : {}),
    });
    return res;
  }

  async function resumeAfterUserAuth(handoffId) {
    const record = handoffs.get(handoffId);
    if (!record) throw new Error('Unknown handoff_id');
    if (record.status !== 'waiting_user' || record.busy) return snapshot(handoffId);

    record.resumeKey ||= requestKey();
    record.busy = true;
    record.notice = '';
    paint();

    try {
      const res = await ctx.http('/api/features/browser_runtime/handoff/resume', {
        method: 'POST',
        body: {
          handoff_id: record.handoff_id,
          session_id: record.session_id,
          request_key: record.resumeKey,
        },
      });
      if (res?.ready === false || res?.status === 'waiting_user') {
        record.notice = en()
          ? 'Browser session is still waiting for user authentication in Mimi Browser.'
          : 'Mimi 浏览器会话尚未完成验证，请在浏览器内完成后再点继续。';
      } else if (res?.status === 'resumed' || res?.status === 'confirmed' || res?.ready === true) {
        record.status = 'resumed';
        record.control_owner = 'agent';
        record.resumeKey = null;
        record.notice = '';
        const snap = snapshot(handoffId);
        ctx.emit?.('browser:handoff-resumed', snap);
        ctx.emit?.('browser:control-state', {
          session_id: record.session_id,
          control_owner: 'agent',
          human_takeover_active: false,
          handoff_id: record.handoff_id,
          ...(record.environment_id ? { environment_id: record.environment_id } : {}),
        });
        if (record.session_id && record.session_id !== 'capability-setup') {
          ctx.emit?.('chat:refresh', { session_id: record.session_id });
        }
      } else {
        throw new Error(res?.reason || 'Unexpected handoff resume receipt');
      }
      return snapshot(handoffId);
    } catch (error) {
      if (error?.status >= 400 && error?.status < 500 && error?.status !== 409) {
        record.resumeKey = null;
      }
      record.notice = error?.message || (en() ? 'Could not verify browser session readiness.' : '无法确认浏览器会话状态，请重试。');
      throw error;
    } finally {
      record.busy = false;
      paint();
    }
  }

  async function cancelHandoff(handoffId) {
    const record = handoffs.get(handoffId);
    if (!record) throw new Error('Unknown handoff_id');
    if (record.status !== 'waiting_user' || record.busy) return snapshot(handoffId);

    record.cancelKey ||= requestKey();
    record.busy = true;
    record.notice = '';
    paint();

    try {
      await ctx.http('/api/features/browser_runtime/handoff/cancel', {
        method: 'POST',
        body: {
          handoff_id: record.handoff_id,
          session_id: record.session_id,
          request_key: record.cancelKey,
        },
      });
      record.status = 'cancelled';
      record.control_owner = 'agent';
      record.cancelKey = null;
      record.notice = '';
      ctx.emit?.('browser:handoff-cancelled', snapshot(handoffId));
      ctx.emit?.('browser:control-state', {
        session_id: record.session_id,
        control_owner: 'agent',
        human_takeover_active: false,
        handoff_id: record.handoff_id,
      });
      return snapshot(handoffId);
    } catch (error) {
      // If server endpoint is not mounted in offline/local preview, still honor explicit user cancellation locally
      // without retrying or submitting any browser effect.
      if ([404, 501, 503].includes(error?.status)) {
        record.status = 'cancelled';
        record.control_owner = 'agent';
        record.cancelKey = null;
        ctx.emit?.('browser:handoff-cancelled', snapshot(handoffId));
        return snapshot(handoffId);
      }
      record.notice = error?.message || (en() ? 'Cancel failed; nothing was submitted.' : '取消请求未确认；未提交任何输入。');
      throw error;
    } finally {
      record.busy = false;
      paint();
    }
  }

  function activateBrowserApp(handoffId) {
    const record = handoffs.get(handoffId);
    if (!record) return false;
    const bridge = doc()?.defaultView?.__mimiHost;
    if (typeof bridge?.activateBrowserApp === 'function') {
      bridge.activateBrowserApp(record.browser_app);
      return true;
    }
    ctx.ui?.toast?.(en()
      ? 'Switch to the built-in browser window to complete verification.'
      : '请切换到内置浏览器窗口完成操作。');
    return false;
  }

  function snapshot(handoffId) {
    const r = handoffs.get(handoffId);
    if (!r) return null;
    const out = {
      handoff_id: r.handoff_id,
      browser_app: r.browser_app,
      session_id: r.session_id,
      reason: r.reason,
      target_url_origin: r.target_url_origin,
      status: r.status,
      busy: r.busy,
      notice: r.notice,
    };
    if (r.environment_id) out.environment_id = r.environment_id;
    if (r.initiated_by) out.initiated_by = r.initiated_by;
    if (r.control_owner) out.control_owner = r.control_owner;
    return out;
  }

  function clear() {
    handoffs.clear();
    paint();
  }

  return {
    requestHandoff,
    initiateUserTakeover,
    syncStatus,
    resumeAfterUserAuth,
    cancelHandoff,
    activateBrowserApp,
    snapshot,
    all: () => [...handoffs.keys()].map(snapshot),
    paint,
    clear,
    dispose() {
      disposed = true;
      handoffs.clear();
    },
  };
}

export function mountBrowserHandoff(ctx) {
  const controller = createBrowserHandoffController(ctx);
  const doc = ctx.root?.ownerDocument || globalThis.document;

  const onClick = event => {
    const resumeBtn = event.target?.closest?.('[data-handoff-resume]');
    if (resumeBtn) {
      event.preventDefault();
      void controller.resumeAfterUserAuth(resumeBtn.dataset.handoffResume).catch(e => ctx.ui?.toast?.(e.message));
      return;
    }
    const cancelBtn = event.target?.closest?.('[data-handoff-cancel]');
    if (cancelBtn) {
      event.preventDefault();
      void controller.cancelHandoff(cancelBtn.dataset.handoffCancel).catch(e => ctx.ui?.toast?.(e.message));
      return;
    }
    const focusBtn = event.target?.closest?.('[data-handoff-focus-app]');
    if (focusBtn) {
      event.preventDefault();
      controller.activateBrowserApp(focusBtn.dataset.handoffFocusApp);
      return;
    }
    const takeoverBtn = event.target?.closest?.('[data-browser-takeover-trigger]');
    if (takeoverBtn) {
      event.preventDefault();
      const sid = takeoverBtn.dataset.sessionId || undefined;
      const envId = takeoverBtn.dataset.environmentId || undefined;
      void controller.initiateUserTakeover({ session_id: sid, environment_id: envId }).catch(e => ctx.ui?.toast?.(e.message));
    }
  };

  const onLanguage = () => controller.paint();
  doc?.addEventListener?.('click', onClick);
  doc?.addEventListener?.('mimi:language', onLanguage);

  const offs = [
    ctx.on?.('browser:handoff', p => {
      try { controller.requestHandoff(p); } catch (e) { ctx.ui?.toast?.(e.message); }
    }),
    ctx.on?.('chat:projection', () => queueMicrotask(() => controller.paint())),
    ctx.on?.('shell:render-thread', () => queueMicrotask(() => controller.paint())),
    ctx.on?.('shell:view', () => queueMicrotask(() => controller.paint())),
    ctx.on?.('auth:stale', () => controller.clear()),
    ctx.on?.('auth:retired', () => controller.clear()),
  ].filter(Boolean);

  if (doc?.defaultView) {
    doc.defaultView.ui26BrowserHandoff = controller;
  }

  return {
    controller,
    dispose() {
      offs.forEach(off => off());
      doc?.removeEventListener?.('click', onClick);
      doc?.removeEventListener?.('mimi:language', onLanguage);
      if (doc?.defaultView?.ui26BrowserHandoff === controller) {
        delete doc.defaultView.ui26BrowserHandoff;
      }
      controller.dispose();
    },
  };
}
