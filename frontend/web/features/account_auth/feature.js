import { language, mapUserError } from '../../shared/i18n.js';

export const DOMESTIC_PROVIDERS = Object.freeze([
  Object.freeze({ id: 'qq', zh: 'QQ 登录', en: 'Sign in with QQ', surface: 'desktop_web', kind: 'oauth2' }),
  Object.freeze({ id: 'wechat_web_qr', zh: '微信扫码', en: 'WeChat QR', surface: 'desktop_web', kind: 'qr' }),
  Object.freeze({ id: 'wechat_in_app', zh: '微信内授权', en: 'WeChat In-App', surface: 'wechat_in_app_browser', kind: 'redirect' }),
  Object.freeze({ id: 'wechat_mobile_sdk', zh: '微信原生移动 SDK', en: 'WeChat Mobile SDK', surface: 'native_mobile', kind: 'sdk' }),
]);

export const INTERNATIONAL_PROVIDERS = Object.freeze([
  Object.freeze({ id: 'google', zh: 'Google 登录', en: 'Continue with Google', surface: 'all', kind: 'oidc' }),
  Object.freeze({ id: 'apple', zh: '通过 Apple 登录', en: 'Sign in with Apple', surface: 'apple_eligible', kind: 'oidc' }),
]);

export const AUTH_STATES = Object.freeze([
  'idle',
  'loading',
  'qr',
  'redirect',
  'callback_success',
  'denied',
  'retry',
  'cancel',
  'offline',
  'session_expired',
]);

const esc = v => String(v ?? '').replace(/[&<>"']/g, ch => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[ch]));

function isEn(options, doc) {
  if (options?.lang) return String(options.lang).toLowerCase().startsWith('en');
  return language(doc) === 'en';
}

function makeKey(prefix = 'auth') {
  const rand = typeof globalThis.crypto?.randomUUID === 'function'
    ? globalThis.crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}:${rand}`.slice(0, 120);
}

function isRouteUnavailable(err) {
  const status = Number(err?.status || 0);
  const code = String(err?.code || '').toUpperCase();
  return status === 404 || status === 501 || status === 503 || code === 'INVALID_API_RESPONSE' || code === 'NETWORK_ERROR';
}

function detectClientSurface(doc, options) {
  if (options?.clientSurface) return options.clientSurface;
  const view = doc?.defaultView;
  const hostPlatform = String(view?.__mimiHost?.platform || doc?.documentElement?.dataset?.platform || '').toLowerCase();
  if (hostPlatform === 'ios') return 'ios_native';
  if (hostPlatform === 'android') return 'android_native';
  if (hostPlatform === 'macos') return 'macos_native';
  const ua = String(view?.navigator?.userAgent || '').toLowerCase();
  if (ua.includes('micromessenger')) return 'wechat_in_app_browser';
  return 'desktop_web';
}

function isAppleApplicable(doc, options, state) {
  if (options?.appleAvailable === false || state?.appleAvailable === false) return false;
  if (options?.appleAvailable === true || state?.appleAvailable === true) return true;
  const region = state?.region || 'domestic';
  const surface = detectClientSurface(doc, options);
  return region === 'international' || surface === 'ios_native' || surface === 'macos_native';
}

export function createAuthState(overrides = {}) {
  return {
    loaded: false,
    loading: false,
    region: 'domestic',
    clientSurface: 'desktop_web',
    status: 'idle',
    authenticated: false,
    account: null,
    activeProvider: null,
    authFlow: null,
    passkey: {
      available: true,
      enrolled: false,
      offlineReady: true,
      deviceLabel: null,
    },
    providerReadiness: {},
    linkedIdentities: [],
    devices: [],
    deleteFlow: {
      open: false,
      confirmed: false,
      pendingObligations: [],
      blockedReason: null,
      status: 'idle',
    },
    error: null,
    unavailableReason: null,
    ...overrides,
  };
}

function normalizeAuthSnapshot(state, data) {
  if (!data || typeof data !== 'object') return state;
  if (data.region === 'domestic' || data.region === 'international') state.region = data.region;
  if (typeof data.authenticated === 'boolean') state.authenticated = data.authenticated;
  if (data.account && typeof data.account === 'object') state.account = data.account;
  if (Array.isArray(data.linked_identities)) state.linkedIdentities = data.linked_identities;
  if (Array.isArray(data.identities)) state.linkedIdentities = data.identities;
  if (Array.isArray(data.devices)) state.devices = data.devices;
  if (data.passkey && typeof data.passkey === 'object') state.passkey = { ...state.passkey, ...data.passkey };
  if (data.provider_readiness && typeof data.provider_readiness === 'object') {
    state.providerReadiness = { ...state.providerReadiness, ...data.provider_readiness };
  }
  if (Array.isArray(data.pending_obligations)) {
    state.deleteFlow.pendingObligations = data.pending_obligations;
  }
  if (AUTH_STATES.includes(data.status)) state.status = data.status;
  state.loaded = true;
  state.unavailableReason = null;
  return state;
}

function renderStatusBanner(state, t) {
  const st = AUTH_STATES.includes(state.status) ? state.status : 'idle';
  if (st === 'loading') {
    return `<div class="v18-notice-box" role="status" data-auth-state="loading" style="margin:0"><b>${t('正在发起授权…', 'Starting sign-in…')}</b><span>${esc(state.activeProvider || '')}</span><button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="cancel-login">${t('取消', 'Cancel')}</button></div>`;
  }
  if (st === 'qr') {
    const qrText = state.authFlow?.qr_url || state.authFlow?.authorize_url || '';
    return `<div class="v18-notice-box" role="status" data-auth-state="qr" style="margin:0">
      <b>${t('请使用微信扫码确认登录', 'Scan QR code with WeChat to sign in')}</b>
      <span style="word-break:break-all;font-size:12px">${qrText ? esc(qrText) : t('等待扫码授权中…', 'Waiting for QR scan…')}</span>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-auth-act="check-callback">${t('已完成扫码，核对登录结果', 'Check Sign-In Status')}</button>
        <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="cancel-login">${t('取消', 'Cancel')}</button>
      </div>
    </div>`;
  }
  if (st === 'redirect') {
    const authUrl = state.authFlow?.authorize_url || '';
    return `<div class="v18-notice-box" role="status" data-auth-state="redirect" style="margin:0">
      <b>${t('等待第三方身份提供商回调确认', 'Waiting for provider callback')}</b>
      ${authUrl ? `<a class="v18-about-link" style="min-height:44px" href="${esc(authUrl)}" target="_blank" rel="noopener noreferrer"><span>${t('前往授权页', 'Open Authorization Page')}</span><span>›</span></a>` : ''}
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-auth-act="check-callback">${t('核对授权结果', 'Verify Callback')}</button>
        <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="cancel-login">${t('取消', 'Cancel')}</button>
      </div>
    </div>`;
  }
  if (st === 'callback_success') {
    return `<div class="v18-notice-box" role="status" data-auth-state="callback_success" style="margin:0;border-color:var(--ok)">
      <b>${t('登录已验证通过', 'Sign-in verified')}</b>
      <span>${esc(state.account?.display_name || state.account?.account_id || t('已建立统一账号会话', 'Unified account session active'))}</span>
    </div>`;
  }
  if (st === 'denied') {
    return `<div class="v18-notice-box" role="alert" data-auth-state="denied" style="margin:0;border-color:var(--bad)">
      <b>${t('授权被拒绝或未通过', 'Authorization denied')}</b>
      <span>${esc(state.error || t('你取消了授权或提供商拒绝了本次登录请求。', 'Authorization was denied by the user or provider.'))}</span>
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="retry-login">${t('重试登录', 'Retry Sign-In')}</button>
    </div>`;
  }
  if (st === 'retry') {
    return `<div class="v18-notice-box" role="status" data-auth-state="retry" style="margin:0">
      <b>${t('请重新发起登录', 'Ready to retry sign-in')}</b>
      <span>${esc(state.error || t('上次授权未完成，请重新选择登录方式。', 'Previous attempt did not finish; please try again.'))}</span>
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="retry-login">${t('重试', 'Retry')}</button>
    </div>`;
  }
  if (st === 'cancel') {
    return `<div class="v18-notice-box" role="status" data-auth-state="cancel" style="margin:0">
      <b>${t('已取消本次登录', 'Sign-in cancelled')}</b>
      <span>${t('你可以随时重新选择国内、国际或本地通行密钥方式登录。', 'You can pick any domestic, international, or local passkey option anytime.')}</span>
    </div>`;
  }
  if (st === 'offline') {
    return `<div class="v18-notice-box" role="status" data-auth-state="offline" style="margin:0">
      <b>${t('离线状态 · 本地 Passkey 连续性可用', 'Offline · Local Passkey Continuity Available')}</b>
      <span>${t('中央身份服务当前不可达；可使用已配对的本地 Passkey 维持本地工作区使用，无法绕过官方 T0 付费配额。', 'Central identity server is unreachable; local Passkey keeps local workspace continuity without bypassing Official T0 quota.')}</span>
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="passkey-login">${t('使用本地 Passkey 验证', 'Verify with Local Passkey')}</button>
    </div>`;
  }
  if (st === 'session_expired') {
    return `<div class="v18-notice-box" role="alert" data-auth-state="session_expired" style="margin:0;border-color:var(--bad)">
      <b>${t('会话已过期', 'Session expired')}</b>
      <span>${t('请重新登录后继续访问云端账户功能与多端同步。', 'Please sign in again to continue using account and sync features.')}</span>
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="retry-login">${t('重新登录', 'Sign In Again')}</button>
    </div>`;
  }
  return '';
}

export function renderAuthPanelHTML(stateInput, options = {}) {
  const doc = options.doc || globalThis.document;
  const en = isEn(options, doc);
  const t = (zh, english) => (en ? english : zh);
  const s = stateInput || createAuthState();
  const region = s.region === 'international' ? 'international' : 'domestic';
  const surface = detectClientSurface(doc, options);
  const appleOn = isAppleApplicable(doc, options, s);

  const providers = region === 'domestic'
    ? DOMESTIC_PROVIDERS
    : INTERNATIONAL_PROVIDERS.filter(p => p.id !== 'apple' || appleOn);

  const surfaceHint = (p) => {
    if (p.id === 'wechat_web_qr') return surface === 'desktop_web' ? t('桌面网页扫码', 'Desktop Web QR') : t('仅限桌面端扫码', 'Desktop Web only');
    if (p.id === 'wechat_in_app') return surface === 'wechat_in_app_browser' ? t('当前微信内可用', 'Available in WeChat') : t('仅限微信内打开', 'WeChat in-app only');
    if (p.id === 'wechat_mobile_sdk') return (surface === 'ios_native' || surface === 'android_native') ? t('原生移动 SDK', 'Native Mobile SDK') : t('仅限移动客户端', 'Mobile App only');
    if (p.id === 'qq') return t('网页授权', 'Web Sign-In');
    if (p.id === 'google') return t('账号授权', 'Google Account');
    if (p.id === 'apple') return t('Apple ID', 'Apple ID');
    return t('安全授权', 'Sign-In');
  };

  const readinessText = (pid) => {
    const r = s.providerReadiness?.[pid];
    if (!r) return '';
    if (r.status === 'READY' || r.ready === true) return t('已就绪', 'Ready');
    if (r.status === 'WAIT_AUTH' || r.status === 'UNCONFIGURED') return t('待配置', 'Pending');
    return esc(r.status || t('待配置', 'Pending'));
  };

  const accountSummary = s.authenticated
    ? `<div class="v18-notice-box" data-auth-account-summary style="margin:0">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <div>
            <b>${esc(s.account?.display_name || s.account?.principal || t('已登录账号', 'Signed-in Account'))}</b>
            <div style="font-size:12px;color:var(--ink-3)">${t('账号标识', 'Account')}: ${esc(s.account?.account_id || s.account?.principal || 'local')}</div>
          </div>
          <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="logout">${t('退出登录', 'Sign Out')}</button>
        </div>
      </div>`
    : `<div class="v18-notice-box" data-auth-signed-out style="margin:0">
        <span>${t('当前未登录统一账号（本地功能可继续使用）。', 'Not signed in to a central account (local workspace features remain usable).')}</span>
      </div>`;

  const providerButtons = providers.map(p => {
    const readyBadge = readinessText(p.id);
    const label = en ? p.en : p.zh;
    const actionAttr = s.authenticated ? 'link-provider' : 'login-provider';
    return `<button type="button" class="v18-choice-btn" style="min-height:44px;justify-content:space-between" data-auth-act="${actionAttr}" data-provider="${esc(p.id)}">
      <span>${esc(s.authenticated ? `${t('关联', 'Link')} · ${label}` : label)}</span>
      <span style="font-size:11.5px;color:var(--ink-3)">${esc(surfaceHint(p))}${readyBadge ? ` · ${readyBadge}` : ''}</span>
    </button>`;
  }).join('');

  const passkeyBox = `<div class="v18-notice-box" data-auth-passkey-box style="margin:0">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
      <div>
        <b>${t('本地 Passkey 与离线连续性', 'Local Passkey & Offline Continuity')}</b>
        <div style="font-size:12px;color:var(--ink-3)">${s.passkey?.enrolled ? t('已配对本机通行密钥 · 支持离线验证', 'Local passkey paired · Offline verification ready') : t('未配对本机通行密钥 · 断网时仍可用于本地授权延续', 'No local passkey paired yet')}</div>
      </div>
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="passkey-login">${s.passkey?.enrolled ? t('Passkey 验证', 'Use Passkey') : t('配对本机 Passkey', 'Pair Passkey')}</button>
    </div>
  </div>`;

  const linkedList = Array.isArray(s.linkedIdentities) && s.linkedIdentities.length
    ? `<div class="v18-notice-box" data-auth-linked-identities style="margin:0">
        <b>${t('已关联登录方式', 'Linked Providers')}</b>
        <div class="v18-about-links">
          ${s.linkedIdentities.map(item => `<div class="v18-about-link" style="min-height:44px">
            <span>${esc(item.provider_id || item.provider)} · ${esc(item.display_label || item.subject || item.identity_id)}</span>
            <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="unlink-identity" data-identity-id="${esc(item.identity_id)}">${t('解绑', 'Unlink')}</button>
          </div>`).join('')}
        </div>
      </div>`
    : '';

  const devicesList = Array.isArray(s.devices) && s.devices.length
    ? `<div class="v18-notice-box" data-auth-devices style="margin:0">
        <b>${t('已配对设备与活跃会话', 'Paired Devices & Sessions')}</b>
        <div class="v18-about-links">
          ${s.devices.map(dev => `<div class="v18-about-link" style="min-height:44px">
            <span>${esc(dev.device_name || dev.device_id)} · ${esc(dev.platform || '')}${dev.current ? ` (${t('本机', 'Current')})` : ''}</span>
            <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="revoke-device" data-device-id="${esc(dev.device_id)}">${t('移除设备', 'Revoke')}</button>
          </div>`).join('')}
        </div>
      </div>`
    : '';

  const obligations = Array.isArray(s.deleteFlow?.pendingObligations) && s.deleteFlow.pendingObligations.length
    ? `<div style="font-size:12px;color:var(--bad)" data-auth-pending-obligations>${t('存在未结清事项，暂时阻止注销：', 'Deletion blocked by pending obligations: ')}${esc(s.deleteFlow.pendingObligations.join('、'))}</div>`
    : '';

  const deleteSection = s.deleteFlow?.open
    ? `<div class="v18-notice-box" data-auth-delete-dialog style="margin:0;border-color:var(--bad)">
        <b>${t('注销账号与未结清事项说明', 'Account Deletion & Pending Obligation Disclosure')}</b>
        <span>${t('若当前仍有进行中的任务、待结算账单或未完成退款，系统将拒绝注销。账号注销后，依法必须保留的账单与发票审计记录仍将按最小必要原则留存。', 'Account deletion is blocked if active tasks, pending billing settlement, or pending refunds exist. Legally required billing and invoice audit records are retained after deletion.')}</span>
        ${obligations}
        ${s.deleteFlow.blockedReason ? `<span role="alert" style="color:var(--bad)">${esc(s.deleteFlow.blockedReason)}</span>` : ''}
        <label style="display:flex;align-items:center;gap:8px;min-height:44px;cursor:pointer">
          <input type="checkbox" data-auth-input="delete-confirm" ${s.deleteFlow.confirmed ? 'checked' : ''} />
          <span>${t('我已知晓未结清校验规则及账单审计留存说明，确认注销', 'I understand the pending-obligation check and audit retention policy')}</span>
        </label>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button type="button" class="v18-choice-btn" style="min-height:44px;flex:1;color:var(--bad)" data-auth-act="delete-account-confirm">${t('确认注销账号', 'Confirm Deletion')}</button>
          <button type="button" class="v18-choice-btn" style="min-height:44px" data-auth-act="delete-account-cancel">${t('暂不注销', 'Cancel')}</button>
        </div>
      </div>`
    : (s.authenticated
      ? `<button type="button" class="v18-choice-btn" style="min-height:44px;color:var(--bad)" data-auth-act="delete-account-prompt">${t('注销账号…', 'Delete Account…')}</button>`
      : '');

  const statusHtml = renderStatusBanner(s, t);
  const unavailHtml = s.unavailableReason
    ? `<div class="v18-notice-box" role="status" data-auth-unavailable style="margin:0">${esc(s.unavailableReason)}</div>`
    : '';
  const errHtml = s.error && !['denied', 'retry', 'session_expired'].includes(s.status)
    ? `<div class="v18-notice-box" role="alert" data-auth-error style="margin:0;border-color:var(--bad)">${esc(s.error)}</div>`
    : '';

  return `<div class="v18-settings-group" style="margin:0" data-auth-panel data-region="${esc(region)}" data-surface="${esc(surface)}">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
      <span style="font-size:12px;color:var(--ink-2)">${t('登录区域入口（自主切换，不按 IP 封锁）', 'Sign-In Region Entry (Manual Switch, Never Geo-Locked)')}</span>
      <button type="button" class="v18-choice-btn" style="min-height:32px;padding:4px 12px" data-auth-act="refresh">${t('刷新状态', 'Refresh')}</button>
    </div>
    <div class="v18-seg-row" role="group" aria-label="${t('账号入口区域', 'Account region')}">
      <button type="button" class="v18-choice-btn" style="min-height:38px" data-auth-act="region" data-value="domestic" aria-pressed="${String(region === 'domestic')}">${t('国内 (QQ / 微信)', 'Domestic (QQ / WeChat)')}</button>
      <button type="button" class="v18-choice-btn" style="min-height:38px" data-auth-act="region" data-value="international" aria-pressed="${String(region === 'international')}">${t('国际 (Google / Apple)', 'International (Google / Apple)')}</button>
    </div>
    ${accountSummary}
    ${unavailHtml}
    ${errHtml}
    ${statusHtml}
    <div class="v18-settings-group" style="margin:0" data-auth-providers>
      ${providerButtons}
    </div>
    ${passkeyBox}
    ${linkedList}
    ${devicesList}
    ${deleteSection}
  </div>`;
}

export async function refreshAuthState(ctx, state, onChange = () => {}) {
  if (!ctx?.http) return state;
  state.loading = true;
  state.error = null;
  onChange(state);
  try {
    const surface = detectClientSurface(ctx?.root?.ownerDocument, { clientSurface: state.clientSurface });
    const providersRes = await ctx.http(`/api/features/auth/providers?region=${encodeURIComponent(state.region || 'domestic')}&client_surface=${encodeURIComponent(surface)}`);
    if (providersRes?.readiness && typeof providersRes.readiness === 'object') {
      state.providerReadiness = { ...state.providerReadiness, ...providersRes.readiness };
    }
    try {
      const sessRes = await ctx.http('/api/features/auth/session');
      normalizeAuthSnapshot(state, sessRes);
    } catch (sessErr) {
      if (sessErr?.status === 401) {
        state.authenticated = false;
        state.status = state.authenticated ? 'session_expired' : 'idle';
      } else if (!isRouteUnavailable(sessErr)) {
        throw sessErr;
      }
    }
    state.loaded = true;
    state.unavailableReason = null;
  } catch (err) {
    if (err?.status === 401 || String(err?.code || '').toUpperCase() === 'AUTH_STALE') {
      state.status = 'session_expired';
      state.authenticated = false;
    } else if (String(err?.code || '').toUpperCase() === 'NETWORK_ERROR') {
      state.status = 'offline';
    } else if (isRouteUnavailable(err)) {
      state.unavailableReason = language(ctx?.root?.ownerDocument) === 'en'
        ? 'Central account service is not connected; local Passkey continuity remains available.'
        : '统一账号服务暂未连接；本地 Passkey 与本地工作区可正常使用。';
    } else {
      state.error = mapUserError(err, { doc: ctx?.root?.ownerDocument });
    }
  } finally {
    state.loading = false;
    onChange(state);
  }
  return state;
}

export function bindAuthActions(container, ctx, state, onChange = () => {}) {
  const s = state || createAuthState();
  const doc = container?.ownerDocument || ctx?.root?.ownerDocument || globalThis.document;
  const en = () => language(doc) === 'en';
  const t = (zh, english) => (en() ? english : zh);

  const handleClick = async event => {
    const btn = event?.target?.closest?.('[data-auth-act]');
    if (!btn) return;
    if (container && typeof container.contains === 'function' && !container.contains(btn)) return;

    const act = btn.dataset?.authAct || btn.getAttribute?.('data-auth-act');
    if (!act) return;
    s.error = null;

    if (act === 'region') {
      const next = btn.dataset?.value || btn.getAttribute?.('data-value');
      if (next === 'domestic' || next === 'international') {
        s.region = next;
        onChange(s);
        if (typeof ctx?.http === 'function') {
          void refreshAuthState(ctx, s, onChange);
        }
      }
      return;
    }

    if (act === 'refresh') {
      await refreshAuthState(ctx, s, onChange);
      return;
    }

    if (act === 'cancel-login') {
      s.status = 'cancel';
      s.authFlow = null;
      onChange(s);
      return;
    }

    if (act === 'retry-login') {
      s.status = 'idle';
      s.error = null;
      onChange(s);
      return;
    }

    if (act === 'login-provider' || act === 'link-provider') {
      const providerId = btn.dataset?.provider || btn.getAttribute?.('data-provider');
      if (!providerId) return;
      const surface = detectClientSurface(doc, { clientSurface: s.clientSurface });
      s.activeProvider = providerId;
      s.status = 'loading';
      onChange(s);
      try {
        const origin = doc?.defaultView?.location?.origin || 'http://127.0.0.1';
        const redirectUri = `${origin}/auth/callback/${encodeURIComponent(providerId)}`;
        const res = await ctx.http('/api/features/auth/start', {
          method: 'POST',
          body: {
            provider_id: providerId,
            redirect_uri: redirectUri,
            client_surface: surface,
            flow_type: act === 'link-provider' ? 'link' : 'login',
          },
        });
        s.authFlow = { ...res, redirect_uri: res?.redirect_uri || redirectUri };
        if (res?.flow === 'qr' || providerId === 'wechat_web_qr') s.status = 'qr';
        else if (res?.authenticated) {
          normalizeAuthSnapshot(s, res);
          s.status = 'callback_success';
        } else {
          s.status = 'redirect';
        }
      } catch (err) {
        const code = String(err?.code || '').toUpperCase();
        if (code === 'ACCESS_DENIED' || code === 'OAUTH_DENIED') {
          s.status = 'denied';
          s.error = mapUserError(err, { doc });
        } else if (code === 'NETWORK_ERROR') {
          s.status = 'offline';
        } else if (isRouteUnavailable(err)) {
          s.status = 'idle';
          s.unavailableReason = t('该登录入口暂未在当前环境配置完成。', 'This sign-in provider is not configured on this host yet.');
        } else {
          s.status = 'retry';
          s.error = mapUserError(err, { doc });
        }
      }
      onChange(s);
      return;
    }

    if (act === 'check-callback') {
      try {
        const res = await ctx.http('/api/features/auth/callback', {
          method: 'POST',
          body: {
            state: s.authFlow?.state || '',
            redirect_uri: s.authFlow?.redirect_uri || '',
            provider_id: s.activeProvider || undefined,
            primary_region: s.region,
          },
        });
        normalizeAuthSnapshot(s, res);
        if (res?.authenticated || res?.account) {
          s.authenticated = true;
          s.status = 'callback_success';
        }
      } catch (err) {
        if (String(err?.code || '').toUpperCase() === 'NETWORK_ERROR') s.status = 'offline';
        else {
          s.status = 'denied';
          s.error = mapUserError(err, { doc });
        }
      }
      onChange(s);
      return;
    }

    if (act === 'passkey-login') {
      try {
        if (typeof ctx?.http !== 'function') {
          throw Object.assign(new Error('Host HTTP client unavailable'), { status: 503, code: 'NETWORK_ERROR' });
        }
        const res = await ctx.http('/api/features/auth/passkey/verify', {
          method: 'POST',
          body: { offline_fallback: s.status === 'offline', request_key: makeKey('passkey') },
        });
        if (!res || typeof res !== 'object' || res.ok === false || res.error) {
          throw Object.assign(new Error(res?.error?.message || res?.message || 'Passkey verification failed'), {
            status: Number(res?.status || 500),
            code: res?.code || res?.error?.code || 'PASSKEY_VERIFY_FAILED',
          });
        }
        normalizeAuthSnapshot(s, res);
        if (res.passkey?.enrolled === true || res.authenticated === true) {
          s.passkey.enrolled = true;
        }
        if (res.authenticated === true || res.status === 'callback_success') {
          s.status = 'callback_success';
        }
      } catch (err) {
        s.error = isRouteUnavailable(err)
          ? t('Passkey 验证接口当前未连接，尚未建立或验证凭证，请连接宿主后重试。', 'Passkey verification endpoint is unavailable; no credential was verified.')
          : mapUserError(err, { doc });
      }
      onChange(s);
      return;
    }

    if (act === 'unlink-identity') {
      const identityId = btn.dataset?.identityId || btn.getAttribute?.('data-identity-id');
      if (!identityId) return;
      try {
        const res = await ctx.http('/api/features/auth/unlink', {
          method: 'POST',
          body: { identity_id: identityId },
        });
        if (Array.isArray(res?.identities)) s.linkedIdentities = res.identities;
        else s.linkedIdentities = s.linkedIdentities.filter(i => i.identity_id !== identityId);
      } catch (err) {
        s.error = mapUserError(err, { doc });
      }
      onChange(s);
      return;
    }

    if (act === 'revoke-device') {
      const deviceId = btn.dataset?.deviceId || btn.getAttribute?.('data-device-id');
      if (!deviceId) return;
      try {
        const res = await ctx.http('/api/features/auth/devices/revoke', {
          method: 'POST',
          body: { device_id: deviceId },
        });
        if (Array.isArray(res?.devices)) s.devices = res.devices;
        else s.devices = s.devices.filter(d => d.device_id !== deviceId);
      } catch (err) {
        s.error = mapUserError(err, { doc });
      }
      onChange(s);
      return;
    }

    if (act === 'logout') {
      try {
        await ctx.http('/api/features/auth/logout', {
          method: 'POST',
          body: { reason: 'user_logout' },
        });
        s.authenticated = false;
        s.account = null;
        s.linkedIdentities = [];
        s.devices = [];
        s.status = 'idle';
        ctx?.emit?.('auth:logged-out', {});
      } catch (err) {
        if (isRouteUnavailable(err)) {
          s.authenticated = false;
          s.account = null;
          s.status = 'idle';
        } else {
          s.error = mapUserError(err, { doc });
        }
      }
      onChange(s);
      return;
    }

    if (act === 'delete-account-prompt') {
      s.deleteFlow.open = true;
      s.deleteFlow.blockedReason = null;
      onChange(s);
      return;
    }

    if (act === 'delete-account-cancel') {
      s.deleteFlow.open = false;
      s.deleteFlow.confirmed = false;
      s.deleteFlow.blockedReason = null;
      onChange(s);
      return;
    }

    if (act === 'delete-account-confirm') {
      if (!s.deleteFlow.confirmed) {
        s.deleteFlow.blockedReason = t('请先勾选确认未结清校验与账单审计留存说明。', 'Please confirm the pending-obligation and audit retention notice first.');
        onChange(s);
        return;
      }
      try {
        const res = await ctx.http('/api/features/auth/delete', {
          method: 'POST',
          body: { acknowledge_billing_audit_retention: true, reason: 'user_requested' },
        });
        if (res?.deleted) {
          s.authenticated = false;
          s.account = null;
          s.linkedIdentities = [];
          s.devices = [];
          s.deleteFlow.open = false;
          s.deleteFlow.status = 'deleted';
          s.status = 'idle';
        }
      } catch (err) {
        const obligations = err?.details?.pending_obligations;
        if (Array.isArray(obligations)) s.deleteFlow.pendingObligations = obligations;
        s.deleteFlow.blockedReason = mapUserError(err, { doc });
      }
      onChange(s);
    }
  };

  const handleChange = event => {
    const el = event?.target;
    const key = el?.dataset?.authInput || el?.getAttribute?.('data-auth-input');
    if (key !== 'delete-confirm') return;
    if (container && typeof container.contains === 'function' && !container.contains(el)) return;
    s.deleteFlow.confirmed = Boolean(el.checked);
  };

  const listen = typeof container?.addEventListener === 'function';
  if (listen) {
    container.addEventListener('click', handleClick);
    container.addEventListener('change', handleChange);
  }

  return {
    handleClick,
    handleChange,
    refresh: () => refreshAuthState(ctx, s, onChange),
    dispose() {
      if (listen) {
        container.removeEventListener('click', handleClick);
        container.removeEventListener('change', handleChange);
      }
    },
  };
}

export const IDENTITY_DECOUPLING_NOTICE = Object.freeze({
  zh: '秘秘账户与模型供应商、执行设备完全解耦：未登录秘秘账户也可使用 BYOK / Codex 与自有云电脑。',
  en: 'Mimi Account is decoupled from model providers and execution devices: BYOK, Codex, and Cloud PC work without signing in.',
});

export function getDecoupledAccountSummary(state) {
  return {
    decoupled: true,
    requiredForLocalOrByok: false,
    authenticated: Boolean(state?.authenticated),
    account: state?.account || null,
    deviceCount: Array.isArray(state?.devices) ? state.devices.length : 0,
  };
}

export default {
  id: 'account_auth',
  renderAuthPanelHTML,
  bindAuthActions,
  createAuthState,
  refreshAuthState,
  getDecoupledAccountSummary,
};
