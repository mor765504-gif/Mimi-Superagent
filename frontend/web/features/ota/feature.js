import { isAppStoreChannel, language, mapUserError } from '../../shared/i18n.js';

export const OTA_CHANNELS = Object.freeze(['internal', 'alpha', 'stable']);

export const OTA_STATES = Object.freeze([
  'up_to_date',
  'checking',
  'available',
  'downloading',
  'staged',
  'verifying',
  'restarting',
  'rollback',
  'failed',
  'offline',
  'APP_STORE_TESTFLIGHT_MANAGED',
]);

const DEFAULT_VERSION = '0.1.18';
const resolveDefaultVersion = () => {
  const hostVer = globalThis.__mimiHost?.appVersion;
  return (typeof hostVer === 'string' && hostVer.trim()) ? hostVer.trim() : DEFAULT_VERSION;
};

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

function makeKey(prefix = 'ota') {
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

function isReduceMotion(doc) {
  const perf = doc?.documentElement?.dataset?.presentationMode === 'performance';
  const mq = doc?.defaultView?.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
  return Boolean(perf || mq);
}

function isIosManaged(doc, state, options) {
  const plat = String(
    options?.platform
    || state?.platform
    || doc?.defaultView?.__mimiHost?.platform
    || doc?.documentElement?.dataset?.platform
    || '',
  ).toLowerCase();
  if (plat === 'ios') return true;
  if (isAppStoreChannel(doc)) return true;
  return state?.status === 'APP_STORE_TESTFLIGHT_MANAGED' || state?.errorCode === 'APP_STORE_TESTFLIGHT_MANAGED';
}

function computeRealProgressPct(state) {
  const dl = state?.bytes_downloaded;
  const total = state?.total_bytes;
  if (!Number.isSafeInteger(dl) || !Number.isSafeInteger(total) || total <= 0 || dl < 0) {
    return null;
  }
  const clamped = Math.min(dl, total);
  return Math.floor((clamped * 100) / total);
}

export function createOtaState(overrides = {}) {
  return {
    loaded: false,
    loading: false,
    platform: 'desktop',
    current_version: resolveDefaultVersion(),
    available_version: null,
    rollback_version: null,
    channel: 'stable',
    auto_update: true,
    status: 'up_to_date',
    bytes_downloaded: null,
    total_bytes: null,
    release_notes: '',
    error: null,
    errorCode: null,
    unavailableReason: null,
    ...overrides,
  };
}

function normalizeOtaSnapshot(state, data) {
  if (!data || typeof data !== 'object') return state;
  if (typeof data.platform === 'string') state.platform = data.platform;
  if (typeof data.current_version === 'string' && data.current_version) state.current_version = data.current_version;
  if (typeof data.active_version === 'string' && data.active_version) state.current_version = data.active_version;
  if (data.available_version !== undefined) state.available_version = data.available_version;
  if (data.candidate?.version) state.available_version = data.candidate.version;
  if (data.pending_update?.version) state.available_version = data.pending_update.version;
  if (data.rollback_version !== undefined) state.rollback_version = data.rollback_version;
  if (data.lkg?.version) state.rollback_version = data.lkg.version;
  if (OTA_CHANNELS.includes(data.channel)) state.channel = data.channel;
  if (typeof data.auto_update === 'boolean') state.auto_update = data.auto_update;
  if (data.platform_guard === 'APP_STORE_TESTFLIGHT_MANAGED') {
    state.status = 'APP_STORE_TESTFLIGHT_MANAGED';
    state.errorCode = 'APP_STORE_TESTFLIGHT_MANAGED';
  } else if (data.status === 'updated') {
    state.status = 'up_to_date';
    state.available_version = null;
    state.bytes_downloaded = null;
    state.total_bytes = null;
    if (typeof data.from_version === 'string' && data.from_version) state.rollback_version = data.from_version;
  } else if (data.update_available === true && (data.candidate?.version || state.available_version)) {
    state.status = 'available';
  } else if (data.update_available === false) {
    state.status = 'up_to_date';
    state.available_version = null;
    state.bytes_downloaded = null;
    state.total_bytes = null;
  } else if (data.status === 'rolled_back') {
    state.status = 'rollback';
    state.bytes_downloaded = null;
    state.total_bytes = null;
  } else if (OTA_STATES.includes(data.status)) {
    state.status = data.status;
  }
  if (Number.isSafeInteger(data.bytes_downloaded)) state.bytes_downloaded = data.bytes_downloaded;
  if (Number.isSafeInteger(data.total_bytes)) state.total_bytes = data.total_bytes;
  if (typeof data.release_notes === 'string') state.release_notes = data.release_notes;
  if (data.error_code) state.errorCode = String(data.error_code);
  state.loaded = true;
  state.unavailableReason = null;
  return state;
}

export function renderOtaPanelHTML(stateInput, options = {}) {
  const doc = options.doc || globalThis.document;
  const en = isEn(options, doc);
  const t = (zh, english) => (en ? english : zh);
  const s = stateInput || createOtaState();
  const reducedMotion = isReduceMotion(doc);
  const iosManaged = isIosManaged(doc, s, options);
  const effectiveStatus = iosManaged
    ? 'APP_STORE_TESTFLIGHT_MANAGED'
    : (OTA_STATES.includes(s.status) ? s.status : 'up_to_date');
  const channel = OTA_CHANNELS.includes(s.channel) ? s.channel : 'stable';
  const pct = computeRealProgressPct(s);

  const channelLabel = {
    internal: t('内部预览', 'Internal'),
    alpha: t('内测版', 'Alpha'),
    stable: t('稳定版', 'Stable'),
  };

  let statusCard = '';
  if (effectiveStatus === 'APP_STORE_TESTFLIGHT_MANAGED') {
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="APP_STORE_TESTFLIGHT_MANAGED" style="margin:0">
      <b>${t('由 App Store / TestFlight 托管更新', 'Managed by App Store / TestFlight')}</b>
      <span>${t('iOS 端禁止应用内自更新（APP_STORE_TESTFLIGHT_MANAGED），请通过 App Store 或 TestFlight 获取新版本。', 'In-app self-OTA is disabled on iOS (APP_STORE_TESTFLIGHT_MANAGED); please update through App Store or TestFlight.')}</span>
    </div>`;
  } else if (effectiveStatus === 'checking') {
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="checking" style="margin:0"><b>${t('正在检查更新…', 'Checking for updates…')}</b></div>`;
  } else if (effectiveStatus === 'available') {
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="available" style="margin:0;border-color:var(--accent-border)">
      <b>${t('发现新版本', 'Update available')}: ${esc(s.available_version || '')}</b>
      ${s.release_notes ? `<span>${esc(s.release_notes)}</span>` : ''}
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-ota-act="download">${t('下载并校验更新', 'Download & Verify Update')}</button>
    </div>`;
  } else if (effectiveStatus === 'downloading') {
    const progressText = pct !== null
      ? `${pct}% (${s.bytes_downloaded} / ${s.total_bytes} B)`
      : t('正在下载（待宿主上报真实字节进度）', 'Downloading (awaiting byte progress)');
    const barStyle = reducedMotion
      ? `width:${pct ?? 0}%;height:100%;background:var(--accent);transition:none`
      : `width:${pct ?? 0}%;height:100%;background:var(--accent);transition:width 180ms ease-out`;
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="downloading" style="margin:0">
      <b>${t('正在下载更新包…', 'Downloading update…')}</b>
      <span data-ota-progress-text>${esc(progressText)}</span>
      ${pct !== null ? `<div role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}" style="height:8px;border-radius:999px;background:var(--line);overflow:hidden"><div style="${barStyle}"></div></div>` : ''}
    </div>`;
  } else if (effectiveStatus === 'staged') {
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="staged" style="margin:0;border-color:var(--ok)">
      <b>${t('更新已就绪，等待安装', 'Update staged & verified')}</b>
      <span>${t(`版本 ${s.available_version || ''} 已通过安全签名与完整性校验，准备就绪。`, `Version ${s.available_version || ''} passed signature and integrity verification.`)}</span>
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-ota-act="install">${t('立即安装并重启校验', 'Install & Verify')}</button>
    </div>`;
  } else if (effectiveStatus === 'verifying') {
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="verifying" style="margin:0"><b>${t('正在执行签名校验与启动前检查…', 'Verifying integrity and running health check…')}</b></div>`;
  } else if (effectiveStatus === 'restarting') {
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="restarting" style="margin:0"><b>${t('正在切换版本并重启工作区服务…', 'Switching release and restarting…')}</b></div>`;
  } else if (effectiveStatus === 'rollback') {
    statusCard = `<div class="v18-notice-box" role="alert" data-ota-status="rollback" style="margin:0;border-color:var(--bad)">
      <b>${t('已回滚至稳定版本', 'Rolled back to stable version')}</b>
      <span>${esc(s.error || t(`已恢复到上一个已知可用版本 ${s.rollback_version || s.current_version}，历史数据与纯净模式设置已保留。`, `Restored last known good version ${s.rollback_version || s.current_version}.`))}</span>
    </div>`;
  } else if (effectiveStatus === 'failed') {
    statusCard = `<div class="v18-notice-box" role="alert" data-ota-status="failed" style="margin:0;border-color:var(--bad)">
      <b>${t('更新未完成', 'Update failed')}</b>
      <span>${esc(s.error || t('更新检查或校验失败，当前版本未受影响。', 'Update failed; current version remains intact.'))}</span>
    </div>`;
  } else if (effectiveStatus === 'offline') {
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="offline" style="margin:0">
      <b>${t('离线状态，暂无法连接更新源', 'Offline · Update mirror unreachable')}</b>
      <span>${t('你仍可正常使用当前本地版本。', 'Your current local version remains usable.')}</span>
    </div>`;
  } else {
    statusCard = `<div class="v18-notice-box" role="status" data-ota-status="up_to_date" style="margin:0">
      <b>${t('当前已是最新版本', 'Up to date')}</b>
      <span>${t('更新通道无需中央账号，独立验证发布签名。', 'Updates verify signatures directly without requiring a central account.')}</span>
    </div>`;
  }

  const controlsHtml = iosManaged
    ? ''
    : `<div class="d-h" style="margin:2px 0 0">${t('更新通道', 'Release Channel')}</div>
      <div class="v18-seg-row v18-seg-3" role="group" aria-label="${t('更新通道', 'Update channel')}">
        ${OTA_CHANNELS.map(ch => `<button type="button" class="v18-choice-btn" style="min-height:44px" data-ota-act="set-channel" data-value="${ch}" aria-pressed="${String(channel === ch)}">${esc(channelLabel[ch])}</button>`).join('')}
      </div>
      <div class="v18-notice-box" style="margin:0">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;min-height:44px">
          <span><b>${t('自动检查与准备更新', 'Automatic Updates')}</b></span>
          <button type="button" class="v18-choice-btn" role="switch" style="min-height:44px" data-ota-act="toggle-auto-update" aria-checked="${String(Boolean(s.auto_update))}">${s.auto_update ? t('已开启', 'On') : t('已关闭', 'Off')}</button>
        </div>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px">
        <button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-ota-act="check" ${effectiveStatus === 'checking' ? 'disabled' : ''}>${t('检查更新', 'Check for Updates')}</button>
        ${s.rollback_version ? `<button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-ota-act="rollback">${t('回滚到', 'Rollback to')} ${esc(s.rollback_version)}</button>` : ''}
      </div>`;

  const unavailHtml = s.unavailableReason
    ? `<div class="v18-notice-box" role="status" data-ota-unavailable style="margin:0">${esc(s.unavailableReason)}</div>`
    : '';

  return `<div class="v18-settings-group" style="margin:0" data-ota-panel data-reduced-motion="${String(reducedMotion)}">
    <div class="v18-notice-box" style="margin:0">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
        <span><b>${t('当前版本', 'Current Version')}</b></span>
        <span data-ota-current-version>${esc(s.current_version)}</span>
      </div>
      ${s.rollback_version ? `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:12px;color:var(--ink-3)"><span>${t('上一稳定版本', 'Last Known Good')}</span><span>${esc(s.rollback_version)}</span></div>` : ''}
    </div>
    ${unavailHtml}
    ${statusCard}
    ${controlsHtml}
  </div>`;
}

export async function refreshOtaState(ctx, state, onChange = () => {}) {
  if (!ctx?.http) return state;
  state.loading = true;
  state.error = null;
  onChange(state);
  try {
    const data = await ctx.http('/api/features/ota/status');
    normalizeOtaSnapshot(state, data);
  } catch (err) {
    if (String(err?.code || '').toUpperCase() === 'APP_STORE_TESTFLIGHT_MANAGED') {
      state.status = 'APP_STORE_TESTFLIGHT_MANAGED';
      state.errorCode = 'APP_STORE_TESTFLIGHT_MANAGED';
    } else if (String(err?.code || '').toUpperCase() === 'NETWORK_ERROR') {
      state.status = 'offline';
    } else if (isRouteUnavailable(err)) {
      state.unavailableReason = language(ctx?.root?.ownerDocument) === 'en'
        ? 'Update service is not connected on this host.'
        : '更新服务暂未在当前宿主连接。';
    } else {
      state.status = 'failed';
      state.error = mapUserError(err, { doc: ctx?.root?.ownerDocument });
    }
  } finally {
    state.loading = false;
    onChange(state);
  }
  return state;
}

export function bindOtaActions(container, ctx, state, onChange = () => {}) {
  const s = state || createOtaState();
  const doc = container?.ownerDocument || ctx?.root?.ownerDocument || globalThis.document;
  const en = () => language(doc) === 'en';
  const t = (zh, english) => (en() ? english : zh);

  const handleClick = async event => {
    const btn = event?.target?.closest?.('[data-ota-act]');
    if (!btn) return;
    if (container && typeof container.contains === 'function' && !container.contains(btn)) return;

    const act = btn.dataset?.otaAct || btn.getAttribute?.('data-ota-act');
    if (!act) return;

    if (isIosManaged(doc, s, {})) {
      s.status = 'APP_STORE_TESTFLIGHT_MANAGED';
      s.errorCode = 'APP_STORE_TESTFLIGHT_MANAGED';
      onChange(s);
      return;
    }

    s.error = null;

    if (act === 'set-channel') {
      const next = btn.dataset?.value || btn.getAttribute?.('data-value');
      if (!OTA_CHANNELS.includes(next)) return;
      try {
        if (typeof ctx?.http !== 'function') {
          throw Object.assign(new Error('Host HTTP client unavailable'), { status: 503, code: 'NETWORK_ERROR' });
        }
        const res = await ctx.http('/api/features/ota/config', {
          method: 'PATCH',
          body: { channel: next },
        });
        if (!res || typeof res !== 'object' || res.ok === false || res.error) {
          throw Object.assign(new Error(res?.error?.message || res?.message || 'OTA config update failed'), {
            status: Number(res?.status || 500),
            code: res?.code || res?.error?.code || 'OTA_CONFIG_FAILED',
          });
        }
        normalizeOtaSnapshot(s, res);
      } catch (err) {
        s.error = isRouteUnavailable(err)
          ? t('更新配置服务暂不可用，未保存更改，请检查宿主连接后重试。', 'Update configuration service is unavailable; changes were not saved.')
          : mapUserError(err, { doc });
      }
      onChange(s);
      return;
    }

    if (act === 'toggle-auto-update') {
      const next = !s.auto_update;
      try {
        if (typeof ctx?.http !== 'function') {
          throw Object.assign(new Error('Host HTTP client unavailable'), { status: 503, code: 'NETWORK_ERROR' });
        }
        const res = await ctx.http('/api/features/ota/config', {
          method: 'PATCH',
          body: { auto_update: next },
        });
        if (!res || typeof res !== 'object' || res.ok === false || res.error) {
          throw Object.assign(new Error(res?.error?.message || res?.message || 'OTA config update failed'), {
            status: Number(res?.status || 500),
            code: res?.code || res?.error?.code || 'OTA_CONFIG_FAILED',
          });
        }
        normalizeOtaSnapshot(s, res);
      } catch (err) {
        s.error = isRouteUnavailable(err)
          ? t('更新配置服务暂不可用，未保存更改，请检查宿主连接后重试。', 'Update configuration service is unavailable; changes were not saved.')
          : mapUserError(err, { doc });
      }
      onChange(s);
      return;
    }

    if (act === 'check') {
      s.status = 'checking';
      onChange(s);
      try {
        const res = await ctx.http('/api/features/ota/check', {
          method: 'POST',
          body: {},
        });
        normalizeOtaSnapshot(s, res);
      } catch (err) {
        const codeUpper = String(err?.code || '').toUpperCase();
        if (codeUpper === 'APP_STORE_TESTFLIGHT_MANAGED') {
          s.status = 'APP_STORE_TESTFLIGHT_MANAGED';
          s.errorCode = 'APP_STORE_TESTFLIGHT_MANAGED';
        } else if (codeUpper === 'NETWORK_ERROR') {
          s.status = 'offline';
        } else if (codeUpper === 'NOT_BOOTSTRAPPED' || codeUpper === 'TRUSTED_ROOT_MISSING' || codeUpper === 'REPO_FETCH_FAILED') {
          s.status = 'up_to_date';
          s.unavailableReason = t('当前本地安装包暂未接入在线更新源，当前版本可正常使用。', 'This local build is not connected to an online update mirror; your current version remains ready.');
        } else if (isRouteUnavailable(err)) {
          s.status = 'up_to_date';
          s.unavailableReason = t('更新检查接口当前未连接，本地版本可正常使用。', 'Update check endpoint is not connected; current local version remains active.');
        } else {
          s.status = 'failed';
          s.error = mapUserError(err, { doc });
        }
      }
      onChange(s);
      return;
    }

    if (act === 'download' || act === 'install') {
      s.status = act === 'download' ? 'downloading' : 'verifying';
      if (act === 'download') s.bytes_downloaded = 0;
      onChange(s);
      try {
        const res = await ctx.http('/api/features/ota/install', {
          method: 'POST',
          body: { manual: true },
        });
        normalizeOtaSnapshot(s, res);
        if (res?.active_version || res?.current_version) {
          ctx?.emit?.('ota:version-updated', { version: s.current_version });
        }
      } catch (err) {
        if (String(err?.code || '').toUpperCase() === 'NETWORK_ERROR') s.status = 'offline';
        else {
          s.status = err?.details?.rolled_back ? 'rollback' : 'failed';
          s.error = mapUserError(err, { doc });
        }
      }
      onChange(s);
      return;
    }

    if (act === 'rollback') {
      s.status = 'restarting';
      onChange(s);
      try {
        const res = await ctx.http('/api/features/ota/rollback', {
          method: 'POST',
          body: {},
        });
        normalizeOtaSnapshot(s, res);
        s.status = 'rollback';
      } catch (err) {
        s.status = 'failed';
        s.error = mapUserError(err, { doc });
      }
      onChange(s);
    }
  };

  const listen = typeof container?.addEventListener === 'function';
  if (listen) {
    container.addEventListener('click', handleClick);
  }

  return {
    handleClick,
    refresh: () => refreshOtaState(ctx, s, onChange),
    dispose() {
      if (listen) {
        container.removeEventListener('click', handleClick);
      }
    },
  };
}

export default {
  id: 'ota',
  renderOtaPanelHTML,
  bindOtaActions,
  createOtaState,
  refreshOtaState,
};
