import { language, mapUserError, PRODUCT_NOTICES, isAppStoreChannel } from '../../shared/i18n.js';
import { createAuthState, renderAuthPanelHTML, bindAuthActions, refreshAuthState } from '../account_auth/feature.js';
import { createCommercialState, renderCommercialSettingsHTML, bindCommercialActions, refreshCommercialState } from '../commercial/feature.js';
import { createOtaState, renderOtaPanelHTML, bindOtaActions, refreshOtaState } from '../ota/feature.js';
import {
  PERSONALIZATION_SLOT_ID,
  bindSettingsCenterActions,
  createSettingsCenterState,
  ensureSettingsStylesheet,
  mountPersonalizationSlot,
  refreshSettingsCenterState,
  registerPersonalizationMountHook,
  renderSettingsCenterHTML,
} from '../settings_center/index.js';
import { mountPersonalizationPanel } from '../personalization/index.js';
import { mountLocalVaultPanel } from '../vault/feature.js';
export { PERSONALIZATION_SLOT_ID, registerPersonalizationMountHook };
registerPersonalizationMountHook((hookCtx, slot) => mountPersonalizationPanel(hookCtx, slot));
const say = (zh, en) => language() === 'en' ? en : zh;
// Original renderers, markup, mascot and responsive shell remain the UI.
export const HABITS = Object.freeze({
  p1: 'off_peak_browsing_enabled',
  p2: 'auto_collect_follow_enabled',
  p3: 'proactive_suggestions_enabled',
});
export const THEME_MODES = Object.freeze(['system', 'light', 'dark']);
export const COLOR_THEMES = Object.freeze(['mist-blue', 'quiet-violet']);
export const PRESENTATION_MODES = Object.freeze(['normal', 'performance']);
export const PRODUCT_VERSION = '0.1.18';
const hostProductVersion = doc => {
  const v = doc?.defaultView?.__mimiHost?.appVersion || globalThis.__mimiHost?.appVersion;
  return (typeof v === 'string' && v.trim()) ? v.trim() : PRODUCT_VERSION;
};
export const PRIVACY_SCOPE_NOTICE = Object.freeze({
  zh: '仅保护秘秘自身总控及内部辅助模型出网请求，不接管外部 Agent 或第三方站点，普通 API 脱敏不等同硬件级零访问',
  en: "Protects only Mimi's own coordinator & internal auxiliary model outbound requests; does not intercept external Agents or third-party sites, and standard API redaction is not hardware-level zero-access.",
});
const CONSUMERS = { bili_browse: ['刷站', 'Browsing'], bili_collect: ['收藏', 'Collecting'], bili_follow: ['关注', 'Following'], proactive: ['主动提议', 'Suggestions'] };
const states = new WeakMap();
const DISPLAY_KEY = 'ui26.preferences.display.v1';

const ABOUT_TOPICS = Object.freeze({
  terms: {
    zhTitle: '服务条款',
    enTitle: 'Terms of Service',
    zhBody: '使用秘秘即表示你同意仅在合法授权范围内处理个人与工作区资料，并对重要决策保留最终判断。',
    enBody: 'By using Mimi, you agree to process personal and workspace materials within authorized boundaries and retain final judgment on critical decisions.',
  },
  privacy: {
    zhTitle: '隐私政策',
    enTitle: 'Privacy Policy',
    zhBody: '你的本地设置与对话历史按当前账号与权限边界保存；外部服务连接仅在你明确授权后启用。',
    enBody: 'Local preferences and conversation records remain scoped to your signed-in profile; external services run only when you explicitly authorize them.',
  },
  support: {
    zhTitle: '反馈与支持',
    enTitle: 'Feedback & Support',
    zhBody: '如遇异常或需要建议支持，可通过应用内「设置与连接」导出诊断信息或联系支持团队（support@mimi.local）。',
    enBody: 'If you encounter an issue or need assistance, use Settings & Connections or contact support (support@mimi.local).',
  },
  licenses: {
    zhTitle: '第三方开源许可',
    enTitle: 'Third-Party Licenses',
    zhBody: '秘秘包含遵循 MIT、Apache-2.0 与 BSD 许可的开源组件，完整声明随应用分发包提供。',
    enBody: 'Mimi includes open-source components licensed under MIT, Apache-2.0, and BSD licenses, distributed with the application bundle.',
  },
  account: {
    zhTitle: '数据与账号管理',
    enTitle: 'Data & Account Management',
    zhBody: '你可以在本面板管理外部账号连接、查看或删除「秘秘记得的事」，以及随时撤销已授出的服务权限。',
    enBody: 'Manage connected accounts, review or delete saved memories, and revoke service authorizations anytime from this panel.',
  },
});

function state(ctx) {
  if (!states.has(ctx)) {
    const principal = ctx.auth?.principal;
    const authenticated = Boolean(ctx.auth?.authenticated && principal && principal !== 'guest');
    states.set(ctx, {
      current: null,
      pending: false,
      error: null,
      retry: null,
      aboutTopic: null,
      authState: createAuthState({
        authenticated,
        account: authenticated ? { principal, display_name: ctx.auth?.profile?.display_name || principal } : null,
      }),
      commercialState: createCommercialState(),
      otaState: createOtaState({ current_version: hostProductVersion(ctx.root?.ownerDocument) }),
      settingsCenterState: createSettingsCenterState(),
      connectionsSummary: null,
      privacyState: {
        loaded: false,
        pending: false,
        enabled: false,
        status: 'unloaded',
        engine_ready: false,
        engine_details: null,
        strict_fail_closed: true,
        private_assets: [],
        watchlist_terms: [],
        generation: 1,
        version: 0,
        revoked: false,
        revoked_at: null,
        last_failure: null,
        unavailableReason: null,
        error: null,
      },
      enhancementsLoaded: { auth: false, commercial: false, ota: false, privacy: false, settingsCenter: false },
      bindings: null,
      personalizationHandle: null,
      personalizationSlotEl: null,
      vaultHandle: null,
      vaultSlotEl: null,
      vaultLoaded: false,
      lastRenderedSection: null,
      lastRenderedFormGen: 0,
      lastRenderedSelectedProvider: null,
      connectionsSig: '',
      renderScheduled: false,
      pendingMigrationExpand: false,
    });
  }
  return states.get(ctx);
}
function documentOf(ctx) { return ctx.root.ownerDocument; }
function storage(ctx) { return documentOf(ctx).defaultView?.localStorage; }
function normalizeThemeMode(value) {
  if (value === 'system' || value === 'light' || value === 'dark') return value;
  if (value === '') return 'light';
  return 'system';
}
function resolveEffectiveTheme(doc, mode) {
  if (mode === 'dark') return 'dark';
  if (mode === 'light') return '';
  const mq = doc?.defaultView?.matchMedia?.('(prefers-color-scheme: dark)');
  return mq?.matches ? 'dark' : '';
}
function normalizeColorTheme(value) {
  return COLOR_THEMES.includes(value) ? value : 'mist-blue';
}
function normalizePresentationMode(value) {
  return PRESENTATION_MODES.includes(value) ? value : 'normal';
}
function syncThemeMeta(doc) {
  const dark = doc?.documentElement?.dataset?.theme === 'dark';
  const meta = doc?.querySelector?.('meta[name="theme-color"]');
  if (meta?.setAttribute) meta.setAttribute('content', dark ? '#000000' : '#F2F3F7');
}
function displaySave(ctx) {
  const doc = documentOf(ctx);
  const mode = normalizeThemeMode(doc.documentElement.dataset.themeMode ?? (doc.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'));
  const value = {
    theme: mode === 'system' ? 'system' : (mode === 'dark' ? 'dark' : ''),
    colorTheme: normalizeColorTheme(doc.documentElement.dataset.colorTheme),
    presentationMode: normalizePresentationMode(doc.documentElement.dataset.presentationMode),
    font: ctx.prototype.get('FONT'),
  };
  try { storage(ctx)?.setItem(DISPLAY_KEY, JSON.stringify(value)); }
  catch { ctx.ui.toast(say('浏览器未保存展示设置，刷新后可能恢复默认', 'Display preferences could not be saved locally.')); }
}
function fontApply(ctx, id) {
  if (!ctx.prototype.get('FONTS').some(font => font.id === id)) throw new Error('未知字体');
  const doc = documentOf(ctx);
  ctx.prototype.set('FONT', id);
  if (id === 'kai' && !doc.getElementById('kai-css')) {
    const link = doc.createElement('link');
    link.id = 'kai-css'; link.rel = 'stylesheet';
    link.href = 'https://cdn.jsdelivr.net/npm/lxgw-wenkai-screen-webfont@1.7.0/style.css';
    doc.head.appendChild(link);
  }
  doc.documentElement.dataset.font = id;
}
function themeApply(ctx, value) {
  const doc = documentOf(ctx);
  const mode = normalizeThemeMode(value);
  const normalized = resolveEffectiveTheme(doc, mode);
  doc.documentElement.dataset.themeMode = mode;
  doc.documentElement.dataset.theme = normalized;
  doc.getElementById('theme-ico')?.setAttribute('href', normalized === 'dark' ? '#i-sun' : '#i-moon');
  ctx.root.querySelector('[data-act="theme"]')?.setAttribute('aria-label', normalized === 'dark' ? say('切到浅色', 'Switch to light theme') : say('切到深色', 'Switch to dark theme'));
  syncThemeMeta(doc);
  return { mode, theme: normalized };
}
function colorThemeApply(ctx, value) {
  const doc = documentOf(ctx);
  const normalized = normalizeColorTheme(value);
  doc.documentElement.dataset.colorTheme = normalized;
  return normalized;
}
function presentationModeApply(ctx, value) {
  const doc = documentOf(ctx);
  const normalized = normalizePresentationMode(value);
  doc.documentElement.dataset.presentationMode = normalized;
  return normalized;
}
function statusText(ctx) {
  const s = state(ctx);
  if (s.pending) return say('正在保存习惯…', 'Saving habits…');
  if (s.error) return `${say('习惯未保存', 'Habits not saved')}: ${s.error.message}. ${say('再次点击可重试。', 'Click again to retry.')}`;
  if (!s.current) return say('习惯尚未读取', 'Habits have not been loaded');
  const waiting = Object.keys(CONSUMERS).filter(name => s.current.consumers?.[name]?.version !== s.current.version);
  const saved = s.current.version === 0 ? say('默认习惯 v0', 'Default habits v0') : `${say('已保存', 'Saved')} v${s.current.version}`;
  return `${saved} · ${waiting.length ? `${say('等待下次消费者读取', 'Waiting for consumers to read this version')} (${waiting.map(name => say(...CONSUMERS[name])).join(', ')})` : say('消费者已读取此版本', 'Consumers have read this version')}`;
}
function visibleStatusText(ctx) {
  const s = state(ctx);
  if (s.pending) return say('正在保存习惯…', 'Saving habits…');
  if (s.error) {
    const clean = mapUserError(s.error, { lang: language(documentOf(ctx)) });
    return `${say('习惯未保存', 'Habits not saved')}：${clean} ${say('再次点击可重试。', 'Click again to retry.')}`;
  }
  if (!s.current) return say('习惯尚未读取', 'Habits have not been loaded');
  const waiting = Object.keys(CONSUMERS).filter(name => s.current.consumers?.[name]?.version !== s.current.version);
  const saved = s.current.version === 0 ? say('默认习惯 v0', 'Default habits v0') : `${say('已保存', 'Saved')} v${s.current.version}`;
  return `${saved} · ${waiting.length ? `${say('等待下次消费者读取', 'Waiting for consumers to read this version')} (${waiting.map(name => say(...CONSUMERS[name])).join(', ')})` : say('消费者已读取此版本', 'Consumers have read this version')}`;
}
function escHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}
function applyPrivacySnapshot(s, data) {
  if (!data || typeof data !== 'object' || typeof data.enabled !== 'boolean') {
    throw new Error('隐私保护状态格式错误');
  }
  s.privacyState = {
    ...s.privacyState,
    loaded: true,
    enabled: Boolean(data.enabled),
    status: String(data.status || (data.enabled ? 'active' : 'disabled')),
    engine_ready: Boolean(data.engine_ready),
    engine_details: data.engine_details && typeof data.engine_details === 'object' ? data.engine_details : s.privacyState.engine_details,
    strict_fail_closed: data.strict_fail_closed !== false,
    private_assets: Array.isArray(data.private_assets) ? data.private_assets : s.privacyState.private_assets,
    watchlist_terms: Array.isArray(data.watchlist_terms) ? data.watchlist_terms : s.privacyState.watchlist_terms,
    generation: Number.isInteger(data.generation) ? data.generation : s.privacyState.generation,
    version: Number.isInteger(data.version) ? data.version : s.privacyState.version,
    revoked: Boolean(data.revoked),
    revoked_at: data.revoked_at || null,
    last_failure: data.last_failure || null,
    unavailableReason: null,
    error: null,
  };
}
async function refreshPrivacyState(ctx) {
  const s = state(ctx);
  try {
    const data = await ctx.http('/api/features/preferences/privacy');
    applyPrivacySnapshot(s, data);
  } catch (err) {
    const status = Number(err?.status || 0);
    if (status === 404 || status === 501 || status === 503) {
      s.privacyState.unavailableReason = err?.code || `HTTP_${status}`;
      s.privacyState.status = 'unavailable';
      s.privacyState.enabled = false;
      s.privacyState.last_failure = err?.code || `HTTP_${status}`;
    } else {
      s.privacyState.error = err;
      s.privacyState.last_failure = err?.code || err?.message || 'PRIVACY_READ_FAILED';
    }
  }
  renderSettingsEnhancements(ctx);
}
async function togglePrivacyProtection(ctx, targetEnabled) {
  const s = state(ctx);
  if (s.privacyState.pending) return;
  s.privacyState.pending = true;
  renderSettingsEnhancements(ctx);
  try {
    const data = await ctx.http('/api/features/preferences/privacy', {
      method: 'PATCH',
      body: { enabled: Boolean(targetEnabled), expected_version: s.privacyState.version },
    });
    applyPrivacySnapshot(s, data);
  } catch (err) {
    if (err?.details && typeof err.details === 'object' && typeof err.details.enabled === 'boolean') {
      applyPrivacySnapshot(s, err.details);
    } else if (typeof ctx?.http === 'function') {
      try {
        const fresh = await ctx.http('/api/features/preferences/privacy');
        applyPrivacySnapshot(s, fresh);
      } catch (readErr) {
        const status = Number(readErr?.status || err?.status || 0);
        if (status === 404 || status === 501 || status === 503 || err?.code === 'PRIVACY_ENGINE_UNAVAILABLE') {
          s.privacyState.enabled = false;
          s.privacyState.status = 'unavailable';
          s.privacyState.unavailableReason = readErr?.code || err?.code || `HTTP_${status || 503}`;
        }
        s.privacyState.last_failure = err?.code || err?.message || 'PRIVACY_UPDATE_FAILED';
      }
    } else if (err?.code === 'PRIVACY_ENGINE_UNAVAILABLE') {
      s.privacyState.enabled = false;
      s.privacyState.status = 'unavailable';
      s.privacyState.last_failure = err.code;
    } else {
      s.privacyState.last_failure = err?.code || err?.message || 'PRIVACY_UPDATE_FAILED';
    }
    s.privacyState.error = err;
    ctx.ui?.toast?.(mapUserError(err, { lang: language(documentOf(ctx)) }));
  } finally {
    s.privacyState.pending = false;
    renderSettingsEnhancements(ctx);
  }
}
async function revokePrivacyScope(ctx) {
  const s = state(ctx);
  if (s.privacyState.pending) return;
  s.privacyState.pending = true;
  renderSettingsEnhancements(ctx);
  try {
    const data = await ctx.http('/api/features/preferences/privacy/revoke', { method: 'POST', body: {} });
    applyPrivacySnapshot(s, data);
  } catch (err) {
    s.privacyState.error = err;
    s.privacyState.last_failure = err?.code || err?.message || 'PRIVACY_REVOKE_FAILED';
    ctx.ui?.toast?.(mapUserError(err, { lang: language(documentOf(ctx)) }));
  } finally {
    s.privacyState.pending = false;
    renderSettingsEnhancements(ctx);
  }
}
async function addPrivacyAsset(ctx, label, value) {
  const s = state(ctx);
  if (s.privacyState.pending) return;
  s.privacyState.pending = true;
  renderSettingsEnhancements(ctx);
  try {
    const data = await ctx.http('/api/features/preferences/privacy/assets', { method: 'POST', body: { label, value } });
    applyPrivacySnapshot(s, data);
  } catch (err) {
    ctx.ui?.toast?.(mapUserError(err, { lang: language(documentOf(ctx)) }));
  } finally {
    s.privacyState.pending = false;
    renderSettingsEnhancements(ctx);
  }
}
async function removePrivacyAsset(ctx, assetId) {
  const s = state(ctx);
  if (s.privacyState.pending || !assetId) return;
  s.privacyState.pending = true;
  renderSettingsEnhancements(ctx);
  try {
    const data = await ctx.http('/api/features/preferences/privacy/assets/' + encodeURIComponent(assetId), { method: 'DELETE' });
    applyPrivacySnapshot(s, data);
  } catch (err) {
    ctx.ui?.toast?.(mapUserError(err, { lang: language(documentOf(ctx)) }));
  } finally {
    s.privacyState.pending = false;
    renderSettingsEnhancements(ctx);
  }
}
async function addPrivacyWatchlist(ctx, term, category = 'business') {
  const s = state(ctx);
  if (s.privacyState.pending) return;
  s.privacyState.pending = true;
  renderSettingsEnhancements(ctx);
  try {
    const data = await ctx.http('/api/features/preferences/privacy/watchlist', { method: 'POST', body: { term, category } });
    applyPrivacySnapshot(s, data);
  } catch (err) {
    ctx.ui?.toast?.(mapUserError(err, { lang: language(documentOf(ctx)) }));
  } finally {
    s.privacyState.pending = false;
    renderSettingsEnhancements(ctx);
  }
}
async function removePrivacyWatchlist(ctx, termId) {
  const s = state(ctx);
  if (s.privacyState.pending || !termId) return;
  s.privacyState.pending = true;
  renderSettingsEnhancements(ctx);
  try {
    const data = await ctx.http('/api/features/preferences/privacy/watchlist/' + encodeURIComponent(termId), { method: 'DELETE' });
    applyPrivacySnapshot(s, data);
  } catch (err) {
    ctx.ui?.toast?.(mapUserError(err, { lang: language(documentOf(ctx)) }));
  } finally {
    s.privacyState.pending = false;
    renderSettingsEnhancements(ctx);
  }
}
function privacyStatusLabel(ps, en) {
  if (ps.pending) return en ? 'Updating…' : '正在更新…';
  if (ps.status === 'active' && ps.enabled) return en ? `Active (gen ${ps.generation})` : `已开启脱敏保护（代次 ${ps.generation}）`;
  if (ps.status === 'revoked' || ps.revoked) return en ? `Revoked (gen ${ps.generation})` : `已撤销占位符作用域（代次 ${ps.generation}）`;
  if (ps.status === 'unavailable' || ps.unavailableReason) return en ? 'Unavailable (fail-closed)' : '保护不可用（已阻断放行）';
  if (ps.last_failure || ps.status === 'failed') return en ? 'Error / Fail-closed' : '状态异常（未启用保护）';
  if (!ps.loaded) return en ? 'Not loaded yet' : '未启用 / 待读取';
  return en ? 'Off (not redacting)' : '未开启保护';
}
function renderPrivacyGatewayHTML(ctx, en) {
  const s = state(ctx);
  const ps = s.privacyState;
  const t = (zh, english) => (en ? english : zh);
  const statusTextVal = privacyStatusLabel(ps, en);
  const failureDetail = ps.last_failure
    ? `<p class="v18-privacy-detail" data-v18-privacy-failure>${t('最近状态/失败：', 'Last failure/status: ')}${escHtml(ps.last_failure)}</p>`
    : '';
  const revokedDetail = ps.revoked_at
    ? `<p class="v18-privacy-revoked" data-v18-privacy-revoked-at>${t('最近撤销时间：', 'Last revoked: ')}${escHtml(ps.revoked_at)}</p>`
    : '';
  const badgeTone = ps.status === 'active' && ps.enabled
    ? 'ok'
    : (ps.status === 'unavailable' || ps.unavailableReason || ps.last_failure || ps.status === 'failed' ? 'warn' : '');
  const ed = ps.engine_details || {};
  const engineLabel = ed.astrlink_onnx_ready
    ? t('AstrLink ONNX 本地模型已加载 · Fail-Closed', 'AstrLink ONNX Loaded · Fail-Closed')
    : (ed.explicit_rules_ready
      ? t('正则与显式资产模式（未加载 ONNX 权重）· Fail-Closed', 'Regex & Explicit Assets Mode (No ONNX Weights) · Fail-Closed')
      : t('未检测到本地 ONNX/网关引擎', 'Local ONNX/Gateway Engine Not Configured'));
  const assets = Array.isArray(ps.private_assets) ? ps.private_assets : [];
  const watchlist = Array.isArray(ps.watchlist_terms) ? ps.watchlist_terms : [];
  const assetsHtml = assets.length
    ? assets.map(a => `<div class="sc-row v18-privacy-asset-row" data-v18-privacy-asset="${escHtml(a.id)}"><div class="sc-row-main"><div class="sc-row-text"><b>${escHtml(a.label)}</b><span>${escHtml(a.value_preview)}</span></div></div><button type="button" class="v18-choice-btn v18-privacy-asset-rm" data-v18-act="privacy-asset-remove" data-asset-id="${escHtml(a.id)}" ${ps.pending ? 'disabled' : ''}>${t('移除', 'Remove')}</button></div>`).join('')
    : `<p class="v18-privacy-empty">${t('尚未标记显式私密资产（标记后绝不依赖模型猜测，确定性拦截出网）', 'No explicit private assets tagged yet')}</p>`;
  const watchlistHtml = watchlist.length
    ? watchlist.map(w => `<span class="sc-badge v18-privacy-chip" data-v18-privacy-watchlist="${escHtml(w.id)}">${escHtml(w.term)} <button type="button" class="v18-privacy-chip-del" data-v18-act="privacy-watchlist-remove" data-term-id="${escHtml(w.id)}" aria-label="${t('删除词条', 'Remove term')}">×</button></span>`).join('')
    : `<span class="v18-privacy-empty">${t('暂无商业敏感词', 'No watchlist terms yet')}</span>`;
  return `
    <div class="v18-privacy-head">
      <b>${t('出网隐私脱敏网关', 'Outbound Privacy Gateway')}</b>
      <span class="sc-badge"${badgeTone ? ` data-tone="${badgeTone}"` : ''} data-v18-privacy-status="${escHtml(ps.status)}">${escHtml(statusTextVal)}</span>
    </div>
    <p class="v18-privacy-mode" data-v18-privacy-engine-mode>${escHtml(engineLabel)}</p>
    <div class="v18-seg-row" role="group" aria-label="${t('出网隐私脱敏保护', 'Outbound privacy gateway protection')}">
      <button type="button" class="v18-choice-btn" data-v18-act="privacy-toggle" data-value="on" aria-pressed="${String(Boolean(ps.enabled))}" ${ps.pending ? 'disabled' : ''}>${t('开启保护', 'Enable Protection')}</button>
      <button type="button" class="v18-choice-btn" data-v18-act="privacy-toggle" data-value="off" aria-pressed="${String(!ps.enabled)}" ${ps.pending ? 'disabled' : ''}>${t('关闭保护', 'Disable')}</button>
    </div>
    <div class="v18-privacy-revoke-row">
      <button type="button" class="v18-choice-btn" data-v18-act="privacy-revoke" ${ps.pending ? 'disabled' : ''}>${t('立即撤销当前占位符凭证', 'Revoke Active Scope')}</button>
    </div>
    <div class="v18-privacy-section" data-v18-privacy-assets>
      <b>${t('显式私密资产（确定性拦截）', 'Explicit Private Assets')}</b>
      <form class="v18-privacy-form" data-v18-form="privacy-asset">
        <input class="sc-input" name="label" placeholder="${t('资产标签（如 客户代号）', 'Label')}">
        <input class="sc-input" name="value" placeholder="${t('敏感原值（本地加密保存，不回显）', 'Sensitive literal')}" required>
        <button type="submit" class="v18-choice-btn" ${ps.pending ? 'disabled' : ''}>${t('添加标记', 'Tag Asset')}</button>
      </form>
      ${assetsHtml}
    </div>
    <div class="v18-privacy-section" data-v18-privacy-watchlist-box>
      <b>${t('商业语境敏感词表', 'Business Watchlist')}</b>
      <form class="v18-privacy-form" data-v18-form="privacy-watchlist">
        <input class="sc-input" name="term" placeholder="${t('添加项目代号 / 商业敏感词', 'Add project or commercial keyword')}" required>
        <button type="submit" class="v18-choice-btn" ${ps.pending ? 'disabled' : ''}>${t('加入词表', 'Add Term')}</button>
      </form>
      <div class="v18-privacy-chip-list">${watchlistHtml}</div>
    </div>
    <div class="v18-notice-box v18-privacy-notice">
      <p data-v18-privacy-scope-notice>${en ? PRIVACY_SCOPE_NOTICE.en : PRIVACY_SCOPE_NOTICE.zh}</p>
      ${failureDetail}
      ${revokedDetail}
    </div>`;
}
function renderSettingsEnhancements(ctx) {
  const doc = documentOf(ctx);
  const body = doc?.getElementById?.('p-body');
  if (!body || typeof body.querySelector !== 'function' || typeof doc.createElement !== 'function') return;
  if (!body.querySelector('[data-act="pref"]')) return;
  const s = state(ctx);
  const en = language(doc) === 'en';
  const t = (zh, english) => (en ? english : zh);
  const dark = doc.documentElement?.dataset?.theme === 'dark';
  const colorTheme = normalizeColorTheme(doc.documentElement?.dataset?.colorTheme);
  const presMode = normalizePresentationMode(doc.documentElement?.dataset?.presentationMode);
  const appStore = isAppStoreChannel(doc);

  let host = body.querySelector('[data-v18-settings-root]');
  if (!host) {
    host = doc.createElement('section');
    if (host.dataset) host.dataset.v18SettingsRoot = 'true';
    host.setAttribute?.('data-v18-settings-root', 'true');
    const firstPrefHeading = body.querySelector('.d-h');
    if (firstPrefHeading && typeof body.insertBefore === 'function') {
      body.insertBefore(host, firstPrefHeading);
    } else {
      body.appendChild?.(host);
    }
  }
  const activeTopic = s.aboutTopic && ABOUT_TOPICS[s.aboutTopic] ? ABOUT_TOPICS[s.aboutTopic] : null;
  const betaHtml = appStore ? '' : `<p style="margin:0" data-v18-beta-notice>${en ? PRODUCT_NOTICES.beta.en : PRODUCT_NOTICES.beta.zh}</p>`;
  const themeMode = normalizeThemeMode(doc.documentElement?.dataset?.themeMode ?? (dark ? 'dark' : 'light'));
  const langCode = en ? 'en' : 'zh';
  const displayVersion = (s.otaState?.loaded && s.otaState?.current_version) ? s.otaState.current_version : hostProductVersion(doc);
  ensureSettingsStylesheet(doc);
  const authHtml = renderAuthPanelHTML(s.authState, { doc, lang: langCode });
  const privacyHtml = renderPrivacyGatewayHTML(ctx, en);
  const commercialHtml = renderCommercialSettingsHTML(s.commercialState, { doc, lang: langCode, surface: 'model_settings_balance' });
  const otaHtml = renderOtaPanelHTML(s.otaState, { doc, lang: langCode });
  const aboutHtml = `
    <div class="d-h">${t('关于 Mimi', 'About Mimi')}</div>
    <div class="v18-about-card" data-v18-about-mimi>
      <div>
        <b style="display:block;font-size:14.5px">Mimi</b>
        <span style="font-size:12.5px;color:var(--ink-3)" data-about-mimi-version>${t('版本', 'Version')} ${displayVersion}</span>
      </div>
      <div class="v18-notice-box" style="margin:0">
        ${betaHtml}
        <p style="margin:0" data-v18-ai-disclaimer>${en ? PRODUCT_NOTICES.aiDisclaimer.en : PRODUCT_NOTICES.aiDisclaimer.zh}</p>
      </div>
      <div class="v18-about-links">
        ${Object.entries(ABOUT_TOPICS).map(([key, item]) => `<button type="button" class="v18-about-link" data-v18-act="about-topic" data-topic="${key}" aria-expanded="${String(s.aboutTopic === key)}"><span>${en ? item.enTitle : item.zhTitle}</span><span>${s.aboutTopic === key ? '−' : '›'}</span></button>`).join('')}
      </div>
      ${activeTopic ? `<div class="v18-notice-box" data-v18-about-detail style="margin:0"><b style="color:var(--ink)">${en ? activeTopic.enTitle : activeTopic.zhTitle}</b><p style="margin:0">${en ? activeTopic.enBody : activeTopic.zhBody}</p></div>` : ''}
    </div>`;
  const html = renderSettingsCenterHTML(s.settingsCenterState, {
    en,
    authHtml,
    privacyHtml,
    commercialHtml,
    otaHtml,
    aboutHtml,
    connectionsSummary: s.connectionsSummary,
    themeMode,
    colorTheme,
    presMode,
  });
  const nextSection = s.settingsCenterState.activeSection || 'all';
  const sectionChanged = s.lastRenderedSection !== null && s.lastRenderedSection !== nextSection;
  const nextFormGen = Number(s.settingsCenterState.formGeneration || 0);
  const nextSelectedProvider = s.settingsCenterState.selectedProviderId || null;
  const formReset = (s.lastRenderedFormGen !== nextFormGen) || (s.lastRenderedSelectedProvider !== nextSelectedProvider);
  s.lastRenderedSection = nextSection;
  s.lastRenderedFormGen = nextFormGen;
  s.lastRenderedSelectedProvider = nextSelectedProvider;
  if (host.dataset) host.dataset.scActiveSection = nextSection;
  host.setAttribute?.('data-sc-active-section', nextSection);
  // Compare raw source template instead of browser-normalized host.innerHTML to avoid MutationObserver loops.
  if (host._v18RenderedHtml !== html) {
    const prevScrollTop = typeof body.scrollTop === 'number' ? body.scrollTop : 0;
    const activeEl = doc.activeElement;
    let activeSnapshot = null;
    if (!formReset && activeEl && typeof host.contains === 'function' && host.contains(activeEl) && /^(INPUT|TEXTAREA|SELECT)$/.test(String(activeEl.tagName || ''))) {
      const formKind = activeEl.closest?.('[data-sc-form]')?.getAttribute?.('data-sc-form') || '';
      const nameAttr = activeEl.getAttribute?.('name') || '';
      const roleProv = activeEl.getAttribute?.('data-sc-role-provider') || '';
      const roleMod = activeEl.getAttribute?.('data-sc-role-model') || '';
      const roleEff = activeEl.getAttribute?.('data-sc-role-effort') || '';
      const roleFbProv = activeEl.getAttribute?.('data-sc-role-fallback-provider') || '';
      const roleFbMod = activeEl.getAttribute?.('data-sc-role-fallback-model') || '';
      const commIn = activeEl.getAttribute?.('data-comm-input') || '';
      const selector = formKind && nameAttr
        ? `[data-sc-form="${formKind}"] [name="${nameAttr}"]`
        : roleProv ? `[data-sc-role-provider="${roleProv}"]`
        : roleMod ? `[data-sc-role-model="${roleMod}"]`
        : roleEff ? `[data-sc-role-effort="${roleEff}"]`
        : roleFbProv ? `[data-sc-role-fallback-provider="${roleFbProv}"]`
        : roleFbMod ? `[data-sc-role-fallback-model="${roleFbMod}"]`
        : commIn ? `[data-comm-input="${commIn}"]`
        : null;
      if (selector) {
        activeSnapshot = {
          selector,
          value: activeEl.value,
          selStart: typeof activeEl.selectionStart === 'number' ? activeEl.selectionStart : null,
          selEnd: typeof activeEl.selectionEnd === 'number' ? activeEl.selectionEnd : null,
        };
      }
    }
    const dirtyFields = new Map();
    if (!sectionChanged && !formReset && typeof host.querySelectorAll === 'function') {
      for (const formEl of host.querySelectorAll('[data-sc-form]')) {
        const fk = formEl.getAttribute?.('data-sc-form');
        if (!fk) continue;
        for (const inp of formEl.querySelectorAll?.('input, textarea, select') || []) {
          const nm = inp.getAttribute?.('name');
          if (!nm) continue;
          const def = inp.getAttribute?.('value') ?? '';
          if (inp.value && inp.value !== def && nm !== 'provider_id' && nm !== 'protocol') {
            dirtyFields.set(`[data-sc-form="${fk}"] [name="${nm}"]`, inp.value);
          }
        }
      }
    }

    const canPreserveNodes = typeof host.contains === 'function';
    const livePersSlot = canPreserveNodes && s.personalizationHandle && s.personalizationSlotEl && host.contains(s.personalizationSlotEl)
      ? s.personalizationSlotEl
      : null;
    const liveVaultSlot = canPreserveNodes && s.vaultHandle && s.vaultSlotEl && host.contains(s.vaultSlotEl)
      ? s.vaultSlotEl
      : null;

    host._v18RenderedHtml = html;
    host.innerHTML = html;

    const freshPersSlot = host.querySelector?.(`[data-settings-slot="${PERSONALIZATION_SLOT_ID}"]`);
    if (livePersSlot && freshPersSlot?.parentNode) {
      if (typeof freshPersSlot.parentNode.replaceChild === 'function') {
        freshPersSlot.parentNode.replaceChild(livePersSlot, freshPersSlot);
      } else {
        freshPersSlot.parentNode.insertBefore(livePersSlot, freshPersSlot);
        freshPersSlot.remove?.();
      }
    } else {
      s.personalizationHandle?.dispose?.();
      s.personalizationHandle = mountPersonalizationSlot(ctx, host);
      s.personalizationSlotEl = host.querySelector?.(`[data-settings-slot="${PERSONALIZATION_SLOT_ID}"]`) || null;
    }

    const freshVaultSlot = host.querySelector?.('[data-settings-slot="local_vault"]');
    if (liveVaultSlot && freshVaultSlot?.parentNode) {
      if (typeof freshVaultSlot.parentNode.replaceChild === 'function') {
        freshVaultSlot.parentNode.replaceChild(liveVaultSlot, freshVaultSlot);
      } else {
        freshVaultSlot.parentNode.insertBefore(liveVaultSlot, freshVaultSlot);
        freshVaultSlot.remove?.();
      }
      if (!s.vaultLoaded && s.enhancementsLoaded.settingsCenter) {
        s.vaultLoaded = true;
        void s.vaultHandle?.refresh?.();
      }
    } else {
      s.vaultHandle?.dispose?.();
      const defer = !s.enhancementsLoaded.settingsCenter;
      s.vaultLoaded = !defer;
      s.vaultHandle = (freshVaultSlot && typeof ctx?.http === 'function')
        ? mountLocalVaultPanel(ctx, freshVaultSlot, { deferLoad: defer })
        : null;
      s.vaultSlotEl = freshVaultSlot || null;
    }

    if (!sectionChanged && dirtyFields.size) {
      for (const [sel, val] of dirtyFields) {
        const node = host.querySelector?.(sel);
        if (node && node.value !== val) node.value = val;
      }
    }
    if (activeSnapshot && !sectionChanged) {
      const target = host.querySelector?.(activeSnapshot.selector);
      if (target) {
        if (typeof activeSnapshot.value === 'string' && target.value !== activeSnapshot.value) {
          target.value = activeSnapshot.value;
        }
        try {
          target.focus?.({ preventScroll: true });
          if (activeSnapshot.selStart !== null && typeof target.setSelectionRange === 'function') {
            target.setSelectionRange(activeSnapshot.selStart, activeSnapshot.selEnd ?? activeSnapshot.selStart);
          }
        } catch {}
      }
    }
    if (typeof body.scrollTop === 'number') {
      body.scrollTop = sectionChanged ? 0 : prevScrollTop;
    }
  } else if (sectionChanged && typeof body.scrollTop === 'number') {
    body.scrollTop = 0;
  }
  if (s.pendingMigrationExpand && s.personalizationHandle?.openImportAndMigration) {
    s.pendingMigrationExpand = false;
    s.personalizationHandle.openImportAndMigration(true);
  }
}
function scheduleSettingsRender(ctx) {
  const s = state(ctx);
  if (s.renderScheduled) return;
  s.renderScheduled = true;
  queueMicrotask(() => {
    s.renderScheduled = false;
    renderSettingsEnhancements(ctx);
  });
}
function loadSettingsEnhancementsOnDemand(ctx) {
  const s = state(ctx);
  const features = Array.isArray(ctx.hostFeatures) ? ctx.hostFeatures : [];
  const rerender = () => scheduleSettingsRender(ctx);
  if (!s.enhancementsLoaded.auth && (features.includes('account_auth') || features.includes('auth'))) {
    s.enhancementsLoaded.auth = true;
    void refreshAuthState(ctx, s.authState, rerender);
  }
  if (!s.enhancementsLoaded.commercial && features.includes('commercial')) {
    s.enhancementsLoaded.commercial = true;
    void refreshCommercialState(ctx, s.commercialState, rerender);
  }
  if (!s.enhancementsLoaded.ota && features.includes('ota')) {
    s.enhancementsLoaded.ota = true;
    void refreshOtaState(ctx, s.otaState, rerender);
  }
  if (!s.enhancementsLoaded.privacy) {
    s.enhancementsLoaded.privacy = true;
    void refreshPrivacyState(ctx);
  }
  if (!s.enhancementsLoaded.settingsCenter && (features.includes('providers_env') || features.includes('settings_ia'))) {
    s.enhancementsLoaded.settingsCenter = true;
    void refreshSettingsCenterState(ctx, s.settingsCenterState, rerender);
  }
}
function paintStatus(ctx) {
  const s = state(ctx), doc = documentOf(ctx);
  if (s._painting) return;
  s._painting = true;
  try {
    ctx.root.dataset.preferencesStatus = statusText(ctx);
    const body = doc.getElementById('p-body');
    if (!body?.querySelector('[data-act="pref"]')) return;
    renderSettingsEnhancements(ctx);
    let note = body.querySelector('[data-preferences-status]');
    if (!note) {
      note = doc.createElement('p'); note.dataset.preferencesStatus = '';
      note.className = 't-foot'; note.setAttribute('role', 'status'); body.appendChild(note);
    }
    const text = visibleStatusText(ctx);
    if (note.textContent !== text) note.textContent = text;
    body.querySelectorAll('[data-act="pref"]').forEach(button => {
      button.setAttribute('aria-busy', String(s.pending));
      if (!s.current) button.setAttribute('aria-checked', 'mixed');
    });
  } finally {
    s._painting = false;
  }
}
const ACTIVE_RUN_STATUSES = new Set(['submitting', 'running', 'stopping']);
function isRunActive(ctx) {
  const doc = documentOf(ctx);
  const toolbarStatus = doc?.querySelector?.('[data-chat-toolbar]')?.dataset?.status;
  if (toolbarStatus && ACTIVE_RUN_STATUSES.has(toolbarStatus)) return true;
  const activeNode = doc?.querySelector?.('[data-chat-status="running"],[data-chat-status="submitting"],[data-chat-status="stopping"]');
  return Boolean(activeNode);
}
function shouldRenderPanel(ctx) {
  const sub = ctx.prototype.get?.('panelSub');
  return typeof sub !== 'string' || sub === '' || sub === 'settings';
}
function project(ctx, current) {
  if (!current || !Number.isInteger(current.version) || current.version < 0 ||
      Object.values(HABITS).some(key => typeof current.values?.[key] !== 'boolean')) {
    throw new Error('习惯回读格式错误');
  }
  const s = state(ctx);
  if (s.current && current.version < s.current.version) return;
  s.current = current;
  ctx.prototype.get('PREFS').forEach(pref => { if (HABITS[pref.id]) pref.on = current.values[HABITS[pref.id]]; });
  if (shouldRenderPanel(ctx)) ctx.prototype.call('renderPanel');
  paintStatus(ctx);
  ctx.emit('preferences:loaded', current);
}
async function reload(ctx) {
  const current = await ctx.http('/api/features/preferences');
  state(ctx).error = null;
  project(ctx, current);
  return current;
}

export default {
  id: 'preferences',
  async mount(ctx) {
    const s = state(ctx);
    const doc = documentOf(ctx);
    let display;
    try { display = JSON.parse(storage(ctx)?.getItem(DISPLAY_KEY) || 'null'); }
    catch { ctx.ui.toast(say('展示设置读取失败，将使用当前界面设置', 'Could not read display preferences; using defaults.')); }
    colorThemeApply(ctx, display?.colorTheme);
    presentationModeApply(ctx, display?.presentationMode);
    if (display && typeof display === 'object') {
      if (display.theme === 'system' || display.theme === '' || display.theme === 'dark' || display.theme === 'light') {
        themeApply(ctx, display.theme);
      } else {
        themeApply(ctx, 'system');
      }
      if (ctx.prototype.get('FONTS').some(font => font.id === display.font)) fontApply(ctx, display.font);
    } else {
      themeApply(ctx, 'system');
    }
    const systemMedia = doc.defaultView?.matchMedia?.('(prefers-color-scheme: dark)');
    const onSystemThemeChange = () => {
      if (normalizeThemeMode(doc.documentElement?.dataset?.themeMode) !== 'system') return;
      const applied = themeApply(ctx, 'system');
      renderSettingsEnhancements(ctx);
      ctx.emit('shell:theme', { theme: applied.theme });
    };
    systemMedia?.addEventListener?.('change', onSystemThemeChange);
    // Preserve the prototype's native layout keys, including changes made by
    // shell-owned panel controls after the last theme/font change.
    try {
      for (const key of ['no-roster', 'no-panel']) {
        const saved = storage(ctx)?.getItem(key);
        if (saved !== null && saved !== undefined) ctx.prototype.call('setLayout', key, saved === '1');
      }
    } catch { ctx.ui.toast(say('布局设置读取失败，将保留当前布局', 'Could not read layout preferences.')); }
    if (!ctx.fixture) {
      ctx.prototype.get('PREFS').forEach(pref => { if (HABITS[pref.id]) pref.on = false; });
    }
    ctx.prototype.call('applyCalm');
    if (shouldRenderPanel(ctx)) ctx.prototype.call('renderPanel');
    try { await reload(ctx); }
    catch (error) { s.error = error; ctx.ui.toast(mapUserError(error, { lang: language(doc) })); paintStatus(ctx); }
    const Observer = doc.defaultView?.MutationObserver;
    const observer = Observer && new Observer(() => {
      paintStatus(ctx);
      observer?.takeRecords?.();
    });
    observer?.observe(doc.getElementById('p-body') || ctx.root, { childList: true, subtree: true });
    const rerenderSettings = () => renderSettingsEnhancements(ctx);
    s.bindings = {
      auth: bindAuthActions(null, ctx, s.authState, rerenderSettings),
      commercial: bindCommercialActions(null, ctx, s.commercialState, rerenderSettings),
      ota: bindOtaActions(null, ctx, s.otaState, rerenderSettings),
      settingsCenter: bindSettingsCenterActions(doc?.getElementById?.('p-body'), ctx, s.settingsCenterState, rerenderSettings),
    };
    const isInsideSettings = target => {
      const root = doc?.getElementById?.('p-body')?.querySelector?.('[data-v18-settings-root]');
      if (!root || typeof root.contains !== 'function' || !target) return true;
      return root.contains(target);
    };
    const onSettingsClick = event => {
      const btn = event?.target?.closest?.('[data-v18-act]');
      if (btn) {
        const act = btn.dataset?.v18Act || btn.getAttribute?.('data-v18-act');
        if (act === 'theme-mode') {
          const raw = btn.dataset?.value;
          const val = raw === 'system' ? 'system' : (raw === 'dark' ? 'dark' : 'light');
          const applied = themeApply(ctx, val);
          displaySave(ctx);
          renderSettingsEnhancements(ctx);
          ctx.emit('shell:theme', { theme: applied.theme });
        } else if (act === 'color-theme') {
          const nextColor = colorThemeApply(ctx, btn.dataset?.value);
          displaySave(ctx);
          renderSettingsEnhancements(ctx);
          ctx.emit('shell:color-theme', { colorTheme: nextColor });
        } else if (act === 'presentation-mode') {
          const nextMode = presentationModeApply(ctx, btn.dataset?.value);
          displaySave(ctx);
          renderSettingsEnhancements(ctx);
          ctx.emit('shell:presentation-mode', { presentationMode: nextMode });
        } else if (act === 'about-topic') {
          const topic = btn.dataset?.topic;
          s.aboutTopic = s.aboutTopic === topic ? null : topic;
          renderSettingsEnhancements(ctx);
        } else if (act === 'privacy-toggle') {
          const targetEnabled = btn.dataset?.value === 'on';
          void togglePrivacyProtection(ctx, targetEnabled);
        } else if (act === 'privacy-revoke') {
          void revokePrivacyScope(ctx);
        } else if (act === 'privacy-asset-remove') {
          void removePrivacyAsset(ctx, btn.dataset?.assetId || btn.getAttribute?.('data-asset-id'));
        } else if (act === 'privacy-watchlist-remove') {
          void removePrivacyWatchlist(ctx, btn.dataset?.termId || btn.getAttribute?.('data-term-id'));
        }
        return;
      }
      if (!isInsideSettings(event?.target)) return;
      void s.bindings?.settingsCenter?.handleClick(event);
      void s.bindings?.auth?.handleClick(event);
      void s.bindings?.commercial?.handleClick(event);
      void s.bindings?.ota?.handleClick(event);
    };
    const onSettingsSubmit = event => {
      const privForm = event?.target?.closest?.('[data-v18-form]');
      if (privForm) {
        event.preventDefault?.();
        const kind = privForm.dataset?.v18Form || privForm.getAttribute?.('data-v18-form');
        if (kind === 'privacy-asset') {
          const labelVal = privForm.querySelector?.('[name="label"]')?.value || '';
          const secretVal = privForm.querySelector?.('[name="value"]')?.value || '';
          if (secretVal.trim()) void addPrivacyAsset(ctx, labelVal, secretVal);
        } else if (kind === 'privacy-watchlist') {
          const termVal = privForm.querySelector?.('[name="term"]')?.value || '';
          if (termVal.trim()) void addPrivacyWatchlist(ctx, termVal);
        }
        return;
      }
      if (!isInsideSettings(event?.target)) return;
      void s.bindings?.settingsCenter?.handleSubmit(event);
      void s.bindings?.commercial?.handleSubmit(event);
    };
    const onSettingsChange = event => {
      if (!isInsideSettings(event?.target)) return;
      s.bindings?.settingsCenter?.handleChange?.(event);
      s.bindings?.auth?.handleChange(event);
      s.bindings?.commercial?.handleChange(event);
    };
    const onSettingsInput = event => {
      if (!isInsideSettings(event?.target)) return;
      s.bindings?.settingsCenter?.handleInput?.(event);
      s.bindings?.commercial?.handleChange?.(event);
    };
    doc.addEventListener?.('click', onSettingsClick);
    doc.addEventListener?.('submit', onSettingsSubmit);
    doc.addEventListener?.('change', onSettingsChange);
    doc.addEventListener?.('input', onSettingsInput);
    const localeChanged = () => { paintStatus(ctx); renderSettingsEnhancements(ctx); const dark = doc.documentElement.dataset.theme === 'dark'; ctx.root.querySelector('[data-act="theme"]')?.setAttribute('aria-label', dark ? say('切到浅色', 'Switch to light theme') : say('切到深色', 'Switch to dark theme')); };
    doc.addEventListener?.('mimi:language', localeChanged);
    const invalidateAuth = code => {
      s.current = null; s.retry = null; s.error = Object.assign(new Error(say('身份状态需要重新确认', 'Identity requires re-confirmation')), { code });
      ctx.prototype.get('PREFS').forEach(pref => { if (HABITS[pref.id]) pref.on = false; });
      if (shouldRenderPanel(ctx)) ctx.prototype.call('renderPanel');
      paintStatus(ctx);
    };
    const unsubs = [
      ctx.on('preferences:refresh', () => {
        void reload(ctx).catch(error => { s.error = error; paintStatus(ctx); });
      }),
      ctx.on('shell:render-panel', detail => {
        if (detail?.panelSub === 'settings') {
          renderSettingsEnhancements(ctx);
          loadSettingsEnhancementsOnDemand(ctx);
        }
      }),
      ctx.on('personalization:open-migration', detail => {
        const expand = detail?.expandMigration !== false;
        s.pendingMigrationExpand = expand;
        const body = doc?.getElementById?.('p-body');
        if (!body?.querySelector?.('[data-act="pref"]')) {
          if (typeof ctx.prototype?.action === 'function') {
            void ctx.prototype.action('settings');
          } else if (typeof ctx.dispatch === 'function') {
            void ctx.dispatch('settings');
          }
          return;
        }
        renderSettingsEnhancements(ctx);
        loadSettingsEnhancementsOnDemand(ctx);
        if (s.personalizationHandle?.openImportAndMigration) {
          s.pendingMigrationExpand = false;
          s.personalizationHandle.openImportAndMigration(expand);
        }
      }),
      ctx.on('settings:open-section', detail => {
        const sec = detail?.section;
        if (typeof sec === 'string' && sec) {
          s.settingsCenterState.activeSection = sec;
          renderSettingsEnhancements(ctx);
          loadSettingsEnhancementsOnDemand(ctx);
        }
      }),
      ctx.on('model_roles:changed', detail => {
        if (!detail || typeof detail !== 'object') return;
        const roleId = detail.role || 'coordinator';
        if (detail.version != null) s.settingsCenterState.modelRoles.version = detail.version;
        if (detail.roles && typeof detail.roles === 'object') {
          s.settingsCenterState.modelRoles.roles = {
            ...s.settingsCenterState.modelRoles.roles,
            ...detail.roles,
          };
        } else if (detail.provider_id && (detail.model_id || detail.model)) {
          const prev = s.settingsCenterState.modelRoles.roles?.[roleId] || { role_id: roleId };
          s.settingsCenterState.modelRoles.roles = {
            ...s.settingsCenterState.modelRoles.roles,
            [roleId]: {
              ...prev,
              provider_id: detail.provider_id,
              model_id: detail.model_id || detail.model,
            },
          };
        }
        if (s.settingsCenterState.modelRoles?.drafts) {
          delete s.settingsCenterState.modelRoles.drafts[roleId];
        }
        renderSettingsEnhancements(ctx);
      }),
      ctx.on('ota:version-updated', () => {
        renderSettingsEnhancements(ctx);
      }),
      ctx.on('connections:status', result => {
        s.connectionsSummary = result;
        let nextSig = '';
        try { nextSig = JSON.stringify((result?.sources || []).map(x => [x.source, x.full_ready, x.enabled, x.healthy])); } catch {}
        if (nextSig && nextSig === s.connectionsSig) return;
        s.connectionsSig = nextSig;
        renderSettingsEnhancements(ctx);
      }),
      ctx.on('auth:stale', () => invalidateAuth('AUTH_STALE')),
      ctx.on('auth:retired', () => invalidateAuth('AUTH_RETIRED')),
    ];
    return () => {
      systemMedia?.removeEventListener?.('change', onSystemThemeChange);
      doc.removeEventListener?.('click', onSettingsClick);
      doc.removeEventListener?.('submit', onSettingsSubmit);
      doc.removeEventListener?.('change', onSettingsChange);
      doc.removeEventListener?.('input', onSettingsInput);
      doc.removeEventListener?.('mimi:language', localeChanged);
      s.bindings?.auth?.dispose?.();
      s.bindings?.commercial?.dispose?.();
      s.bindings?.ota?.dispose?.();
      s.bindings?.settingsCenter?.dispose?.();
      s.vaultHandle?.dispose?.();
      s.vaultHandle = null;
      observer?.disconnect();
      unsubs.forEach(fn => fn?.());
      states.delete(ctx);
    };
  },
  actions: {
    async pref(payload, ctx) {
      const s = state(ctx), key = HABITS[payload.id ?? payload.args?.[0]];
      if (!key) throw new Error('未知习惯开关');
      if (s.pending) return; // One in-flight mutation per mounted UI.
      s.pending = true; paintStatus(ctx);
      try {
        if (!s.current) await reload(ctx);
        const value = typeof payload.value === 'boolean' ? payload.value : !s.current.values[key];
        // A transport failure reuses the exact intent/key. A different intent
        // first refreshes the authority, avoiding overwriting an uncertain save.
        let body;
        if (s.retry && Object.hasOwn(s.retry.changes, key) && s.retry.changes[key] === value) body = s.retry;
        else {
          if (s.retry) { await reload(ctx); s.retry = null; }
          body = { changes: { [key]: typeof payload.value === 'boolean' ? payload.value : !s.current.values[key] },
            expected_version: s.current.version, request_key: globalThis.crypto.randomUUID() };
        }
        s.retry = body;
        const result = await ctx.http('/api/features/preferences', { method: 'PATCH', body });
        project(ctx, result.preferences);
        s.retry = null; s.error = null;
        ctx.emit('preferences:saved', result);
        return result;
      } catch (error) {
        s.error = error;
        if (error.status === 409) {
          s.retry = null;
          await reload(ctx).catch(() => {});
          s.error = error;
        }
        throw error;
      } finally { s.pending = false; paintStatus(ctx); }
    },
    font(payload, ctx) {
      fontApply(ctx, payload.id ?? payload.args?.[0]); displaySave(ctx);
      if (shouldRenderPanel(ctx)) ctx.prototype.call('renderPanel');
      paintStatus(ctx);
    },
    theme(payload, ctx) {
      const doc = documentOf(ctx);
      const explicit = payload?.value ?? payload?.id;
      const requested = (explicit === 'system' || explicit === 'dark' || explicit === '' || explicit === 'light')
        ? explicit
        : (doc.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
      const applied = themeApply(ctx, requested);
      displaySave(ctx);
      renderSettingsEnhancements(ctx);
      // Preserve live streaming/GenUI DOM during active runs or incremental rendering.
      if (!ctx.genuiFlags?.incremental_rendering && !isRunActive(ctx) && doc.querySelector('.gu-app')) {
        ctx.prototype.call('renderThread');
      }
      ctx.emit('shell:theme', { theme: applied.theme });
    },
    'color-theme'(payload, ctx) {
      const nextColor = colorThemeApply(ctx, payload?.id ?? payload?.value ?? payload?.args?.[0]);
      displaySave(ctx);
      renderSettingsEnhancements(ctx);
      ctx.emit('shell:color-theme', { colorTheme: nextColor });
      return nextColor;
    },
    'presentation-mode'(payload, ctx) {
      const nextMode = presentationModeApply(ctx, payload?.id ?? payload?.value ?? payload?.args?.[0]);
      displaySave(ctx);
      renderSettingsEnhancements(ctx);
      ctx.emit('shell:presentation-mode', { presentationMode: nextMode });
      return nextMode;
    },
    'roster-toggle'(payload, ctx) {
      ctx.prototype.call('setLayout', 'no-roster', !ctx.root.classList.contains('no-roster'));
      displaySave(ctx);
      ctx.emit('workspace:layout', { key: 'no-roster', value: ctx.root.classList.contains('no-roster') });
    },
  },
};
