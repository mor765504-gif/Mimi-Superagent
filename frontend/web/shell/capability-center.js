// SEAM-04 On-Demand Capability Center & Onboarding UI.
// Zero eager network requests at startup; loads catalog & connection readbacks on demand.

import {
  CATALOG_PRESETS,
  DEFAULT_CAPABILITY_CATALOG,
  buildCapabilityCatalog,
  buildAuthQueue,
} from '../shared/capabilities/catalog.js';
import { renderIconHTML } from '../shared/icons/resolve.js';
import { SOURCE_ROWS } from '../features/connections/feature.js';
import { mapUserError, language } from '../shared/i18n.js';
import { CAPABILITY_REGIONS, capabilityStateLabel, renderCapabilityRegionControls } from '../features/plugins/panel.js';
import { renderMcpConnectionForm } from '../features/plugins/modals.js';

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

const CORE_SOURCE_TO_ROW = Object.freeze(
  Object.fromEntries(Object.entries(SOURCE_ROWS).map(([rowId, source]) => [source, rowId])),
);

const CATEGORY_COPY = {
  messaging: ['消息入口', 'Messaging'],
  docs: ['协作文档', 'Docs'],
  storage: ['云存储', 'Storage'],
  media: ['视频媒体', 'Media'],
  mail: ['邮件', 'Mail'],
  calendar: ['日程日历', 'Calendar'],
  code: ['代码托管', 'Code'],
  research: ['文献研究', 'Research'],
  search: ['搜索', 'Search'],
  maps: ['地图', 'Maps'],
  mcp: ['MCP 服务', 'MCP'],
  '待核': ['扩展服务', 'Services'],
  general: ['通用', 'General'],
};

const AUTH_MODE_COPY = {
  public_unauthenticated: ['免认证', 'No auth'],
  browser_handoff: ['浏览器登录', 'Browser sign-in'],
  api_key: ['API 密钥', 'API key'],
  oauth: ['OAuth 授权', 'OAuth'],
  manual: ['手动配置', 'Manual'],
  native_cli: ['本地 CLI', 'Local CLI'],
};

function authModeLabel(mode, en) {
  if (!mode) return '';
  const pair = AUTH_MODE_COPY[String(mode).trim()];
  return pair ? pair[en ? 1 : 0] : String(mode);
}

const AVAILABILITY_COPY = {
  READY: ['已就绪', 'Ready'],
  AUTH_REQUIRED: ['待授权', 'Auth required'],
  EXPIRED: ['已过期', 'Expired'],
  REVOKED: ['已撤权', 'Revoked'],
  UNVERIFIED: ['未核验', 'Unverified'],
  DISABLED: ['已停用', 'Disabled'],
};

function availabilityDisplayKey(availability, connState) {
  if (availability === 'AUTH_REQUIRED' && (connState === 'EXPIRED' || connState === 'REVOKED')) {
    return connState;
  }
  return availability;
}

export function mountCapabilityCenter(ctx) {
  const doc = ctx.root?.ownerDocument || globalThis.document;
  if (!doc?.createElement) return { dispose() {} };

  const en = () => Boolean(doc.documentElement?.lang?.toLowerCase().startsWith('en'));
  const say = (zh, english) => (en() ? english : zh);

  let disposed = false;
  let preset = 'cn';
  let region = 'CN';
  let includeUnavailable = false;
  let search = '';
  let unifiedCatalog = null;
  let connectionForm = null;
  let authorization = null;
  let connectionPending = false;
  let refreshAfterMcp = false;
  let loading = false;
  let queuePrefsAvailable = false;
  let pendingProvider = null;
  let refreshAfterToggle = false;
  let loadError = null;
  let previousFocus = null;
  let returnBanner = null;

  const selectedIds = new Set();
  const authRequiredIds = new Set();
  const disabledIds = new Set();
  const runtimeVerifications = {};
  const authStatuses = {};
  const customEntriesByPreset = {};
  let pluginSlot = null;
  let pluginMountHandle = null;
  let pluginMountToken = 0;

  // Modal dialog (opened via sidebar 能力, composer + menu, mobile ··· menu, or mimi:open-capabilities)
  const dialog = doc.createElement('dialog');
  dialog.id = 'mimi-capability-center';
  dialog.className = 'cap-center';
  dialog.setAttribute('aria-label', say('能力中心', 'Capability Center'));
  doc.body?.append(dialog);

  function updateTriggerCopy() {
    dialog.setAttribute('aria-label', say('能力中心', 'Capability Center'));
  }

  function currentCatalog() {
    if (unifiedCatalog) {
      if (unifiedCatalog.key !== catalogKey()) return [];
      return unifiedCatalog.entries.map(item => {
        if (!item.is_preset) return item;
        const connection = authStatuses[item.id] || item.connection;
        const state = item.core_managed && item.region_available !== false
          ? ({ AUTHORIZED: 'CONNECTED', DISABLED: 'DISABLED', AUTH_REQUIRED: 'WAIT_AUTH',
            EXPIRED: 'WAIT_AUTH' })[connection?.state] || item.state
          : item.state;
        return { ...item, name_zh: DEFAULT_CAPABILITY_CATALOG.find(entry => entry.id === item.id)?.name_zh,
          connection, state };
      });
    }
    return buildCapabilityCatalog(preset, {
      runtimeVerifications,
      authStatuses,
      customEntries: customEntriesByPreset[preset] || null,
    });
  }

  function allEntriesMap() {
    const map = new Map();
    for (const p of CATALOG_PRESETS) {
      for (const item of buildCapabilityCatalog(p, {
        runtimeVerifications,
        authStatuses,
        customEntries: customEntriesByPreset[p] || null,
      })) {
        map.set(item.id, item);
      }
    }
    for (const item of currentCatalog()) {
      if (item.is_preset && item.region_available !== false) map.set(item.id, item);
    }
    return map;
  }

  function catalogKey() {
    return new URLSearchParams({ preset, region, q: search, include_unavailable: includeUnavailable ? '1' : '0' }).toString();
  }

  async function refreshFromHost() {
    if (disposed) return;
    if (pendingProvider) { refreshAfterToggle = true; return; }
    if (loading) return;
    loading = true;
    queuePrefsAvailable = false;
    loadError = null;
    render();
    const targetPreset = preset;
    const targetKey = catalogKey();
    try {
      try {
        const res = await ctx.http(`/api/features/capabilities/catalog?${targetKey}`);
        if (res && Array.isArray(res.entries)) {
          if (CAPABILITY_REGIONS.includes(res.region)) {
            unifiedCatalog = {
              key: targetKey, entries: res.entries, customMcpAvailable: res.custom_mcp_available === true,
            };
            if (authorization && res.entries.some(item => item.id === authorization.id && item.state === 'CONNECTED')) {
              authorization = null;
            }
          } else {
            customEntriesByPreset[targetPreset] = res.entries;
          }
          if (Array.isArray(res.disabled_provider_ids) &&
              res.disabled_provider_ids.every(id => typeof id === 'string' && id.length > 0)) {
            disabledIds.clear();
            for (const id of res.disabled_provider_ids) {
              disabledIds.add(id);
              selectedIds.delete(id);
            }
            queuePrefsAvailable = true;
          }
          for (const item of res.entries) {
            if (typeof item?.id === 'string') {
              runtimeVerifications[item.id] = item.official_mcp_verified === true;
              if (item.connection && typeof item.connection === 'object') {
                authStatuses[item.id] = { ...authStatuses[item.id], ...item.connection };
              }
            }
          }
          if (res.auth_statuses && typeof res.auth_statuses === 'object') {
            Object.assign(authStatuses, res.auth_statuses);
          }
          return;
        }
      } catch (capErr) {
        if (capErr?.status && ![404, 501, 503].includes(capErr.status)) throw capErr;
      }

      if (unifiedCatalog) {
        unifiedCatalog = { key: targetKey, entries: [], customMcpAvailable: false };
        throw new Error('Catalog unavailable');
      }
      // Fallback to existing Core connections readback (/api/features/connections/sources)
      const connRes = await ctx.http('/api/features/connections/sources');
      if (connRes && Array.isArray(connRes.sources)) {
        for (const row of connRes.sources) {
          if (!row?.source) continue;
          const state = row.full_ready === true
            ? 'AUTHORIZED'
            : (row.reason === 'binding_disabled' || (row.enabled === false && row.configured === true && row.authorized === true))
              ? 'DISABLED'
              : row.configured === false
                ? 'UNCONFIGURED'
                : row.authorized === false
                  ? 'AUTH_REQUIRED'
                  : 'UNCONFIGURED';
          // Preserve strict honesty: only mark runtime verified if host explicitly attests it.
          if (row.official_mcp_verified === true) runtimeVerifications[row.source] = true;
          authStatuses[row.source] = {
            state,
            receipt_ref: row.binding_target || row.observed_target || null,
            reason: row.reason || null,
          };
        }
      }
    } catch (err) {
      if (unifiedCatalog) unifiedCatalog = { key: targetKey, entries: [], customMcpAvailable: false };
      loadError = mapUserError(err, { lang: language(doc), fallbackZh: '目录暂不可用', fallbackEn: 'Catalog unavailable' });
    } finally {
      if (!queuePrefsAvailable) {
        disabledIds.clear();
      }
      loading = false;
      const refresh = refreshAfterMcp || targetKey !== catalogKey();
      refreshAfterMcp = false;
      if (!disposed) {
        render();
        if (dialog.open && refresh) void refreshFromHost();
      }
    }
  }

  function mcpActions(item) {
    const mcp = item.mcp;
    const id = esc(item.id);
    const busy = connectionPending ? 'disabled' : '';
    const connect = mcp.connectable && ['WAIT_AUTH', 'NOT_CONNECTED', 'UNAVAILABLE'].includes(mcp.state)
      && (!mcp.bound || mcp.state === 'WAIT_AUTH');
    const enable = mcp.connectable && mcp.bound && ['DISABLED', 'NOT_CONNECTED', 'UNAVAILABLE'].includes(mcp.state);
    return `<div class="cap-card-actions">
      ${connect ? `<button type="button" class="primary" data-cap-mcp-open="${id}" ${busy}>${esc(say('连接', 'Connect'))}</button>` : ''}
      ${enable ? `<button type="button" data-cap-mcp-operation="enable" data-cap-mcp-id="${id}" ${busy}>${esc(say('启用', 'Enable'))}</button>` : ''}
      ${mcp.bound && mcp.state !== 'DISABLED' ? `<button type="button" data-cap-mcp-operation="disable" data-cap-mcp-id="${id}" ${busy}>${esc(say('停用', 'Disable'))}</button>` : ''}
      ${mcp.bound ? `<button type="button" data-cap-mcp-operation="disconnect" data-cap-mcp-id="${id}" ${busy}>${esc(say('断开并撤权', 'Disconnect and revoke'))}</button>` : ''}
    </div>`;
  }

  function render() {
    if (disposed) return;
    updateTriggerCopy();
    if (!dialog.open && !dialog.hasAttribute('data-rendered-once')) return;
    dialog.setAttribute('data-rendered-once', 'true');

    const items = currentCatalog();
    const entriesById = allEntriesMap();
    const queue = buildAuthQueue(entriesById, selectedIds, authRequiredIds, authStatuses, new Set());

    const theme = doc.documentElement?.getAttribute?.('data-theme') === 'dark' ? 'dark' : 'light';

    const cardsHtml = items.map(item => {
      const displayName = en() ? item.name : item.name_zh || item.name;
      const catLabel = CATEGORY_COPY[item.category]?.[en() ? 1 : 0] || item.category;
      const connState = item.connection?.state || 'UNCONFIGURED';
      const displayKey = item.state || availabilityDisplayKey(item.availability, connState);
      const availLabel = item.region_available === false ? say('在此地区不可用', 'Unavailable in this region')
        : capabilityStateLabel(displayKey, en());
      const selected = selectedIds.has(item.id);
      const queueAllowed = !disabledIds.has(item.id);
      const toggleLabel = queueAllowed
        ? say('暂停授权排队', 'Pause setup queue')
        : say('恢复授权排队', 'Resume setup queue');
      const iconHtml = renderIconHTML(item, { size: 20, theme });
      const alts = (item.alternatives || [])
        .filter(altId => !unifiedCatalog || items.some(candidate => candidate.id === altId && candidate.region_available !== false))
        .map(altId => {
          const alt = entriesById.get(altId) || DEFAULT_CAPABILITY_CATALOG.find(d => d.id === altId);
          const altName = alt ? (en() ? alt.name : alt.name_zh) : altId;
          return `<button type="button" data-cap-swap-alt="${esc(altId)}" data-from="${esc(item.id)}">${esc(say(`换用 ${altName}`, `Use ${altName}`))}</button>`;
        })
        .join('');

      return `<article class="cap-card" data-cap-card="${esc(item.id)}" data-availability="${esc(displayKey)}" data-connection-state="${esc(connState)}" data-selected="${String(selected)}">
        <div>
          <div class="cap-card-top">
            <div class="cap-card-ident">
              <span class="cap-icon-box" aria-hidden="true">${iconHtml}</span>
              <div>
                <b class="cap-card-name">${esc(displayName)}</b>
                <span class="cap-card-cat">${esc([catLabel, authModeLabel(item.auth_mode, en())].filter(Boolean).join(' · '))}</span>
              </div>
            </div>
            <span class="cap-state" data-availability="${esc(displayKey)}" data-connection-state="${esc(connState)}">${esc(availLabel)}</span>
          </div>
        </div>
        ${alts ? `<div class="cap-card-alts"><span>${esc(say('可选替代：', 'Alternatives:'))}</span>${alts}</div>` : ''}
        ${item.mcp ? mcpActions(item) : (item.is_preset || !unifiedCatalog) && item.region_available !== false ? `<div class="cap-card-actions">
          <button type="button" class="${selected ? 'primary' : ''}" data-cap-select="${esc(item.id)}" aria-pressed="${String(selected)}" ${!item.enabled || !queueAllowed ? 'disabled' : ''}>
            ${esc(selected ? say('已选入队列', 'Selected') : say('快速点选', 'Select'))}
          </button>
          <button type="button" data-cap-toggle-enable="${esc(item.id)}" data-queue-enabled="${String(queueAllowed)}" aria-busy="${String(pendingProvider === item.id)}" ${!item.enabled || !queuePrefsAvailable || loading || pendingProvider ? 'disabled' : ''}>
            ${esc(pendingProvider === item.id ? say('正在保存…', 'Saving…') : toggleLabel)}
          </button>
        </div>` : ''}
      </article>`;
    }).join('');

    const queueHtml = queue.length
      ? queue.map(q => {
          const qName = en() ? q.name : q.name_zh;
          const displayKey = availabilityDisplayKey(q.availability, q.state);
          const availLabel = disabledIds.has(q.id)
            ? say('已暂停授权排队', 'Setup queue paused')
            : (AVAILABILITY_COPY[displayKey] || AVAILABILITY_COPY.UNVERIFIED)[en() ? 1 : 0];
          const iconHtml = renderIconHTML(q, { size: 20, theme });
          const sharedNote = q.shared_auth_provider
            ? say(`官方共享认证 (${q.shared_auth_provider}) · 独立回执`, `Official shared auth (${q.shared_auth_provider}) · independent receipt`)
            : say(`认证方式：${authModeLabel(q.auth_mode, false)}`, `Auth mode: ${authModeLabel(q.auth_mode, true)}`);
          const receiptNote = q.receipt_ref
            ? say(`回执：${q.receipt_ref}`, `Receipt: ${q.receipt_ref}`)
            : say('尚无授权回执', 'No auth receipt yet');
          const reason = q.reason === 'provider_readback_unavailable'
            ? say('当前宿主未提供此连接器的核验数据', 'This host has no verification data for this connector')
            : q.reason;
          return `<div class="cap-queue-item" data-cap-queue-row="${esc(q.id)}" data-availability="${esc(q.availability)}" data-connection-state="${esc(q.state)}" data-queue-paused="${String(disabledIds.has(q.id))}">
            <div class="cap-queue-ident">
              <span class="cap-icon-box" aria-hidden="true">${iconHtml}</span>
              <div class="cap-queue-meta">
                <b>${esc(qName)}</b> · <span class="cap-state" data-availability="${esc(q.availability)}" data-connection-state="${esc(q.state)}">${esc(availLabel)}</span>
                <small>${esc(sharedNote)} · ${esc(receiptNote)}${reason ? ` · ${esc(reason)}` : ''}</small>
              </div>
            </div>
            <div class="cap-queue-btns">
              <button type="button" class="primary" data-cap-auth-start="${esc(q.id)}" ${q.availability === 'DISABLED' ? 'disabled' : ''}>${esc(say('发起授权', 'Authorize'))}</button>
              <button type="button" data-cap-auth-resume="${esc(q.id)}">${esc(say('恢复/核验', 'Resume / Verify'))}</button>
              <button type="button" data-cap-manual-fallback="${esc(q.id)}" data-fallback-url="${esc(q.manual_fallback_url)}">${esc(say('手动配置路径', 'Manual fallback'))}</button>
              ${(q.state === 'AUTHORIZED' || q.receipt_ref) ? `<button type="button" class="danger" data-cap-auth-revoke="${esc(q.id)}">${esc(say('撤权', 'Revoke'))}</button>` : ''}
            </div>
          </div>`;
        }).join('')
      : `<p class="ro">${esc(say('点选上方卡片加入认证队列；未核验服务商不会标记为已就绪。', 'Select cards above to queue setup. Unverified providers never show as Ready.'))}</p>`;

    const selectedInPresetCount = items.filter(item => selectedIds.has(item.id)).length;
    const batchBarHtml = `<div class="cap-batch-bar" data-cap-batch-bar>
      <span class="cap-batch-summary">${esc(say('当前已选：', 'Selected: '))}<strong>${selectedInPresetCount}</strong> / ${items.length}</span>
      <div class="cap-batch-actions">
        <button type="button" data-cap-select-all>${esc(say('全选本页可用', 'Select all enabled'))}</button>
        <button type="button" data-cap-clear-selection>${esc(say('清空已选', 'Clear selection'))}</button>
      </div>
    </div>`;

    const returnBannerHtml = returnBanner
      ? `<div class="cap-return-banner" role="status" data-cap-return-banner data-return-kind="${esc(returnBanner.kind || 'ready')}">
          <span class="cap-return-copy">${esc(en() ? returnBanner.en : returnBanner.zh)}</span>
          <button type="button" class="primary" data-cap-return-task>${esc(say('回到当前对话', 'Return to active chat'))}</button>
        </div>`
      : '';

    dialog.innerHTML = `<header class="cap-head">
      <div class="cap-head-title">
        <b>${esc(say('能力中心 · 工具与连接', 'Capability Center · Tools & Connections'))}</b>
        <span>${esc(loading ? say('正在同步状态…', 'Syncing status…') : loadError ? `${say('离线目录：', 'Offline catalog: ')}${loadError}` : say('管理工具连接、授权与核验状态', 'Manage tool connections, authorization, and verification'))}</span>
      </div>
      <div class="cap-head-controls">
        ${renderCapabilityRegionControls(region, includeUnavailable, say)}
        <button type="button" class="ghost" data-cap-refresh title="${esc(say('刷新状态', 'Refresh'))}">${esc(say('刷新', 'Refresh'))}</button>
        <button type="button" class="ghost" data-cap-close aria-label="${esc(say('关闭能力中心', 'Close Capability Center'))}">${esc(say('关闭', 'Close'))}</button>
      </div>
    </header>
    <div class="cap-body">
      ${returnBannerHtml}
      <div class="cap-pane" data-cap-capabilities-pane>
        <div class="cap-toolbar-row">
          <form class="cap-search-form" data-cap-search-form role="search">
            <input type="search" name="q" maxlength="256" value="${esc(search)}" placeholder="${esc(say('搜索工具、连接或服务…', 'Search tools, connections, or services…'))}" aria-label="${esc(say('搜索服务', 'Search services'))}">
            <button type="submit">${esc(say('搜索', 'Search'))}</button>
          </form>
          ${unifiedCatalog?.customMcpAvailable ? `<button type="button" class="cap-add-mcp-btn" data-cap-mcp-add ${connectionPending ? 'disabled' : ''}>${esc(say('添加 MCP 服务器', 'Add MCP server'))}</button>` : ''}
        </div>
        ${connectionForm ? renderMcpConnectionForm(connectionForm.item, say,
          `${doc.defaultView?.location?.origin || ''}/api/features/auth/callback`) : ''}
        ${authorization ? `<p class="cap-honesty-note" role="status">
          <a href="${esc(authorization.url)}" target="_blank" rel="noopener noreferrer">${esc(say('打开授权页面', 'Open authorization page'))}</a>
          <button type="button" data-cap-refresh>${esc(say('检查连接', 'Check connection'))}</button>
        </p>` : ''}
        <p class="cap-honesty-note" role="note">${esc(say('暂停只影响能力中心的授权队列，不会撤销授权或改变运行权限。', 'Pausing only affects the Capability Center setup queue. It does not revoke authorization or change runtime access.'))}</p>
        ${!loading && !queuePrefsAvailable ? `<p class="cap-honesty-note" role="status">${esc(say('无法读取授权队列偏好，请刷新状态。', 'Setup queue preferences are unavailable. Refresh to try again.'))}</p>` : ''}
        ${batchBarHtml}
        ${connectionPending ? `<p role="status">${esc(say('正在更新连接…', 'Updating connection…'))}</p>` : ''}
        ${!loading && !items.length && !loadError ? `<p role="status">${esc(say('没有匹配的服务。', 'No matching services.'))}</p>` : ''}
        <div class="cap-grid cap-app-list" data-cap-grid data-capability-variant="A">${cardsHtml}</div>
        <section class="cap-queue" data-cap-auth-queue aria-label="${esc(say('认证与恢复队列', 'Authorization & recovery queue'))}">
          <div class="cap-queue-head">
            <h3>${esc(say('认证队列与恢复', 'Auth Queue & Recovery'))} (${queue.length})</h3>
          </div>
          ${queueHtml}
        </section>
        <section class="cap-plugins-section" data-cap-plugins-host aria-label="${esc(say('插件扩展管理', 'Plugin Extensions'))}"></section>
      </div>
    </div>`;
    const hostEl = typeof dialog.querySelector === 'function' ? dialog.querySelector('[data-cap-plugins-host]') : null;
    if (hostEl && pluginSlot) {
      hostEl.replaceChildren?.(pluginSlot);
    }
  }

  function ensurePluginsMounted() {
    if (disposed || typeof doc.createElement !== 'function' || typeof dialog.querySelector !== 'function') return;
    const token = ++pluginMountToken;
    if (!pluginSlot) {
      pluginSlot = doc.createElement('div');
      pluginSlot.setAttribute?.('data-cap-plugin-slot', '');
    }
    const hostEl = dialog.querySelector('[data-cap-plugins-host]');
    if (hostEl && !pluginSlot.parentNode) {
      hostEl.replaceChildren?.(pluginSlot);
    }
    if (pluginMountHandle) return;
    void import('../features/plugins/index.js')
      .then(({ mountPluginManagementView }) => {
        if (disposed || !dialog.open || token !== pluginMountToken || !pluginSlot || pluginMountHandle) return;
        pluginMountHandle = mountPluginManagementView(ctx, pluginSlot, {
          embedded: true,
          showConnectors: false,
          preset, region,
        });
      })
      .catch(() => {
        // Keep capability center resilient when plugins leaf is absent in minimal harnesses.
      });
  }

  function open(initialPresetOrOptions) {
    if (disposed) return;
    const opts = typeof initialPresetOrOptions === 'string'
      ? { preset: initialPresetOrOptions }
      : (initialPresetOrOptions && typeof initialPresetOrOptions === 'object' ? initialPresetOrOptions : {});
    if (CAPABILITY_REGIONS.includes(opts.region)) setRegion(opts.region, false);
    else if (CATALOG_PRESETS.includes(opts.preset)) setRegion(opts.preset === 'cn' ? 'CN' : 'GLOBAL', false);
    returnBanner = null;
    ctx.emit?.('overlay:close-others', { except: 'capabilities' });
    previousFocus = doc.activeElement;
    if (ctx.root) ctx.root.inert = true;
    if (typeof dialog.showModal === 'function' && !dialog.open) dialog.showModal();
    else dialog.setAttribute('open', '');
    ctx.emit?.('capability-center:state', { open: true });
    render();
    ensurePluginsMounted();
    void refreshFromHost();
  }

  function close({ returnToTask = false } = {}) {
    connectionForm = null;
    authorization = null;
    pluginMountToken += 1;
    try { pluginMountHandle?.dispose?.(); } catch {}
    pluginMountHandle = null;
    try { pluginSlot?.replaceChildren?.(); } catch {}
    returnBanner = null;
    if (ctx.root) ctx.root.inert = false;
    if (typeof dialog.close === 'function' && dialog.open) dialog.close();
    else dialog.removeAttribute('open');
    ctx.emit?.('capability-center:state', { open: false });
    if (returnToTask) {
      const inputEl = ctx.root?.querySelector?.('#input');
      if (inputEl && typeof inputEl.focus === 'function') {
        inputEl.focus();
      } else if (previousFocus?.focus) {
        previousFocus.focus();
      }
      ctx.emit?.('capability:returned-to-task', { section: 'capabilities' });
      return;
    }
    if (previousFocus?.focus) previousFocus.focus();
  }

  function returnToTask() {
    close({ returnToTask: true });
  }

  async function startProviderAuth(providerId) {
    const entry = allEntriesMap().get(providerId);
    if (!entry?.enabled || disabledIds.has(providerId)) return;
    selectedIds.add(providerId);
    if (entry.auth_mode === 'browser_handoff') {
      ctx.emit('browser:handoff', {
        handoff_id: `cap-${providerId}-${Date.now()}`,
        browser_app: 'mimi_browser',
        session_id: ctx.auth?.allowed_sessions?.[0] || 'capability-setup',
        reason: 'login',
        target_url_origin: providerId === 'bilibili' ? 'https://passport.bilibili.com' : 'https://localhost',
        status: 'waiting_user',
      });
      ctx.ui?.toast?.(say('已在当前会话发起 Mimi 浏览器登录接管', 'Opened Mimi Browser sign-in handoff in session'));
      render();
      return;
    }
    try {
      const res = await ctx.http('/api/features/capabilities/auth/start', {
        method: 'POST',
        body: { provider_id: providerId },
      });
      if (res?.connection) authStatuses[providerId] = { ...authStatuses[providerId], ...res.connection };
      if (typeof res?.official_mcp_verified === 'boolean') runtimeVerifications[providerId] = res.official_mcp_verified;
      if (authStatuses[providerId]?.state === 'AUTHORIZED') authRequiredIds.delete(providerId);
      if (authStatuses[providerId]?.state === 'AUTHORIZED' && runtimeVerifications[providerId] === true) {
        ctx.emit?.('capability:auth-resolved', {
          provider_id: providerId,
          state: 'AUTHORIZED',
          official_mcp_verified: true,
          receipt_ref: authStatuses[providerId]?.receipt_ref || null,
        });
      }
      ctx.ui?.toast?.(say('已更新授权状态', 'Authorization status updated'));
    } catch (err) {
      const rowId = CORE_SOURCE_TO_ROW[providerId];
      if (rowId && [404, 501, 503].includes(err?.status)) {
        try {
          await ctx.dispatch('connect', { id: rowId, operation: 'connect' });
          await refreshFromHost();
          return;
        } catch (connErr) {
          ctx.ui?.toast?.(mapUserError(connErr, { lang: language(doc) }));
        }
      } else {
        ctx.ui?.toast?.(mapUserError(err, { lang: language(doc), fallbackZh: '请通过手动配置完成授权', fallbackEn: 'Complete setup manually' }));
      }
    }
    render();
  }

  async function resumeProvider(providerId) {
    try {
      const res = await ctx.http('/api/features/capabilities/auth/resume', {
        method: 'POST',
        body: { provider_id: providerId },
      });
      if (res?.connection) authStatuses[providerId] = { ...authStatuses[providerId], ...res.connection };
      if (typeof res?.official_mcp_verified === 'boolean') runtimeVerifications[providerId] = res.official_mcp_verified;
      if (authStatuses[providerId]?.state === 'AUTHORIZED' && runtimeVerifications[providerId] === true) {
        authRequiredIds.delete(providerId);
        ctx.emit?.('capability:auth-resolved', {
          provider_id: providerId,
          state: 'AUTHORIZED',
          official_mcp_verified: true,
          receipt_ref: authStatuses[providerId]?.receipt_ref || null,
        });
      }
      render();
      return res;
    } catch (err) {
      if ([404, 501, 503].includes(err?.status)) {
        ctx.ui?.toast?.(say('连接核验服务暂不可用', 'Connection verification is unavailable'));
        await refreshFromHost();
        return null;
      }
      ctx.ui?.toast?.(mapUserError(err, { lang: language(doc), fallbackZh: '暂时无法获取最新状态，请重试', fallbackEn: 'Could not check status. Please retry.' }));
      render();
      throw err;
    }
  }

  async function revokeProvider(providerId) {
    try {
      const res = await ctx.http('/api/features/capabilities/auth/revoke', {
        method: 'POST',
        body: { provider_id: providerId },
      });
      const thirdPartyRevoked = res?.third_party_authorization_revoked !== false;
      const nextState = res?.connection?.state || (thirdPartyRevoked ? 'REVOKED' : 'DISABLED');
      authStatuses[providerId] = {
        ...(authStatuses[providerId] || {}),
        ...(res?.connection || {}),
        state: nextState,
      };
      ctx.ui?.toast?.(
        thirdPartyRevoked
          ? say('已标记撤权；保留原回执供核查', 'Authorization revoked; receipt reference retained')
          : say('已停用此绑定；第三方授权保留', 'Binding disabled; third-party authorization remains'),
      );
    } catch (err) {
      const rowId = CORE_SOURCE_TO_ROW[providerId];
      let disconnectReceipt = null;
      let disconnected = false;
      if (rowId && [404, 501, 503].includes(err?.status)) {
        try {
          disconnectReceipt = await ctx.dispatch('connect', { id: rowId, operation: 'disconnect' });
          disconnected = true;
        } catch (connErr) {
          ctx.ui?.toast?.(say('撤权失败：', 'Revoke failed: ') + mapUserError(connErr, { lang: language(doc), fallbackZh: '请重试或手动配置', fallbackEn: 'please retry or configure manually' }));
        }
      } else {
        ctx.ui?.toast?.(say('撤权失败：', 'Revoke failed: ') + mapUserError(err, { lang: language(doc), fallbackZh: '请重试或手动配置', fallbackEn: 'please retry or configure manually' }));
      }
      if (disconnected) {
        const current = disconnectReceipt?.current;
        const thirdPartyRevoked = disconnectReceipt?.third_party_authorization_revoked === true;
        const nextState = thirdPartyRevoked
          ? 'REVOKED'
          : current?.full_ready === true
            ? 'AUTHORIZED'
            : current?.reason === 'binding_disabled' || (current?.enabled === false && current?.configured === true && current?.authorized === true)
              ? 'DISABLED'
              : current?.authorized === false
                ? 'AUTH_REQUIRED'
                : 'DISABLED';
        authStatuses[providerId] = {
          ...(authStatuses[providerId] || {}),
          ...(current?.binding_target ? { receipt_ref: current.binding_target } : {}),
          ...(current?.reason ? { reason: current.reason } : {}),
          state: nextState,
        };
        ctx.ui?.toast?.(
          thirdPartyRevoked
            ? say('已标记撤权；保留原回执供核查', 'Authorization revoked; receipt reference retained')
            : say('已停用此绑定；第三方授权保留', 'Binding disabled; third-party authorization remains'),
        );
      }
    }
    render();
  }

  async function toggleProviderEnabled(providerId) {
    if (disposed || loading || pendingProvider || !queuePrefsAvailable ||
        !allEntriesMap().get(providerId)?.enabled) return false;
    const enabled = disabledIds.has(providerId);
    pendingProvider = providerId;
    render();
    try {
      const receipt = await ctx.http('/api/features/capabilities/toggle', {
        method: 'POST',
        body: { provider_id: providerId, enabled },
      });
      if (!receipt || receipt.provider_id !== providerId || receipt.enabled !== enabled) {
        throw new Error('Invalid setup queue preference receipt');
      }
      if (disposed) return false;
      if (enabled) disabledIds.delete(providerId);
      else {
        disabledIds.add(providerId);
        selectedIds.delete(providerId);
      }
      return true;
    } catch (err) {
      if (!disposed) {
        ctx.ui?.toast?.(say('没有确认保存。请刷新状态后重试。', 'Save was not confirmed. Refresh the status before trying again.'));
      }
      return false;
    } finally {
      pendingProvider = null;
      const refresh = refreshAfterToggle;
      refreshAfterToggle = false;
      if (!disposed) {
        render();
        if (refresh && dialog.open) void refreshFromHost();
      }
    }
  }

  function openManualFallback(providerId, url) {
    const hostBridge = doc.defaultView?.__mimiHost;
    if (typeof hostBridge?.openManualFallback === 'function') {
      hostBridge.openManualFallback(url);
    }
    ctx.ui?.toast?.(say(`手动配置入口：${url}`, `Manual fallback: ${url}`));
  }

  function enqueueAuthRequired(payload = {}) {
    const id = String(payload.provider_id || '').trim();
    if (!id) return;
    authRequiredIds.add(id);
    if (!disabledIds.has(id)) selectedIds.add(id);
    authStatuses[id] = {
      ...(authStatuses[id] || {}),
      state: 'AUTH_REQUIRED',
      reason: payload.reason || 'AUTH_REQUIRED',
      ...(payload.manual_fallback_url ? { manual_fallback_url: payload.manual_fallback_url } : {}),
    };
    updateTriggerCopy();
    if (dialog.open) render();
  }

  function setRegion(next, refresh = true) {
    if (!CAPABILITY_REGIONS.includes(next)) throw new Error('Invalid capability region');
    region = next;
    preset = next === 'CN' ? 'cn' : 'global';
    pluginMountHandle?.setRegion?.(next);
    if (refresh) void refreshFromHost();
  }

  function openConnectionForm(item) {
    connectionForm = { item };
    authorization = null;
    render();
    dialog.querySelector?.('[data-cap-mcp-form] input:not([disabled])')?.focus?.();
  }

  async function changeMcp(operation, body) {
    if (connectionPending || disposed) return;
    connectionPending = true;
    connectionForm = null;
    authorization = null;
    render();
    try {
      const result = await ctx.http(`/api/features/capabilities/mcp/${operation}`, {
        method: 'POST', body: { ...body, region, approved: true },
      });
      if (disposed) return;
      if (result?.authorization_url && dialog.open) {
        const url = new URL(result.authorization_url);
        if (url.protocol === 'https:') authorization = { url: url.href, id: result.id };
      }
      if (result?.state) {
        ctx.ui?.toast?.(capabilityStateLabel(result.state, en()));
        if (result.state === 'CONNECTED') ctx.emit?.('capability:tool-ready', { service_id: result.id });
      }
    } catch {
      if (!disposed) ctx.ui?.toast?.(say('无法更新 MCP 连接。请检查配置后重试。', 'MCP connection could not be updated. Check the configuration and try again.'));
    } finally {
      connectionPending = false;
      if (!disposed && dialog.open) {
        render();
        if (loading) refreshAfterMcp = true;
        else void refreshFromHost();
      }
    }
  }

  const onChange = event => {
    const target = event.target;
    if (!dialog.contains?.(target)) return;
    if (target.matches?.('[data-capability-region]')) {
      if (CAPABILITY_REGIONS.includes(target.value)) setRegion(target.value);
      return;
    }
    if (target.matches?.('[data-capability-show-unavailable]')) {
      includeUnavailable = target.checked;
      void refreshFromHost();
      return;
    }
    if (!target.matches?.('[data-cap-mcp-transport], [data-cap-mcp-auth-mode]')) return;
    const form = target.closest('[data-cap-mcp-form]');
    const stdio = form.elements.transport.value === 'stdio';
    const mode = stdio ? 'public_unauthenticated' : form.elements.auth_mode.value;
    for (const [part, field, active] of [
      ['url', 'url', !stdio], ['command', 'command', stdio], ['auth', 'auth_mode', !stdio],
      ['key', null, mode === 'api_key'], ['oauth', null, mode === 'oauth'],
    ]) {
      const group = form.querySelector(`[data-cap-mcp-${part}]`);
      group.hidden = !active;
      if (field) form.elements[field].disabled = !active;
      else group.disabled = !active;
    }
    if (mode !== 'api_key') form.elements.api_key.value = '';
  };

  const onSubmit = event => {
    const form = event.target;
    if (!dialog.contains?.(form)) return;
    if (form.matches?.('[data-cap-search-form]')) {
      event.preventDefault();
      search = form.elements.q.value.trim();
      void refreshFromHost();
      return;
    }
    if (!form.matches?.('[data-cap-mcp-form]') || !connectionForm) return;
    event.preventDefault();
    if (connectionPending || !form.elements.approved.checked) return;
    const body = Object.fromEntries(new FormData(form));
    delete body.approved;
    if (connectionForm.item) body.service_id = connectionForm.item.id;
    if (body.transport === 'stdio') {
      try {
        body.command = JSON.parse(body.command);
        if (!Array.isArray(body.command) || !body.command.length || body.command.some(arg => typeof arg !== 'string')) {
          throw new Error();
        }
      } catch {
        ctx.ui?.toast?.(say('请输入 JSON 命令参数数组。', 'Enter the command as a JSON argument array.'));
        return;
      }
    }
    form.elements.api_key.value = '';
    void changeMcp('connect', body);
  };

  const onDocClick = event => {
    const opener = event.target?.closest?.('[data-open-capabilities]');
    if (opener) {
      event.preventDefault();
      open({ preset: opener.dataset?.preset });
      return;
    }
    if (!dialog.contains?.(event.target)) return;

    const closeBtn = event.target.closest('[data-cap-close]');
    if (closeBtn) { close(); return; }

    const returnBtn = event.target.closest('[data-cap-return-task]');
    if (returnBtn) { close({ returnToTask: true }); return; }

    const refreshBtn = event.target.closest('[data-cap-refresh]');
    if (refreshBtn) { void refreshFromHost(); return; }

    if (event.target.closest('[data-cap-mcp-cancel]')) {
      connectionForm = null;
      render();
      return;
    }
    if (event.target.closest('[data-cap-mcp-add]')) {
      if (!connectionPending && unifiedCatalog?.customMcpAvailable) openConnectionForm(null);
      return;
    }
    const openMcp = event.target.closest('[data-cap-mcp-open]');
    if (openMcp) {
      const item = currentCatalog().find(row => row.id === openMcp.dataset.capMcpOpen);
      if (!connectionPending && item?.mcp?.connectable) openConnectionForm(item);
      return;
    }
    const mcpOperation = event.target.closest('[data-cap-mcp-operation]');
    if (mcpOperation) {
      const { capMcpOperation: operation, capMcpId: id } = mcpOperation.dataset;
      void changeMcp(operation, { service_id: id });
      return;
    }

    const selectAllBtn = event.target.closest('[data-cap-select-all]');
    if (selectAllBtn) {
      selectAllEnabled();
      return;
    }

    const clearSelBtn = event.target.closest('[data-cap-clear-selection]');
    if (clearSelBtn) {
      clearSelection();
      return;
    }

    const selectBtn = event.target.closest('[data-cap-select]');
    if (selectBtn) {
      const id = selectBtn.dataset.capSelect;
      if (disabledIds.has(id) || !allEntriesMap().get(id)?.enabled) return;
      if (selectedIds.has(id)) selectedIds.delete(id);
      else selectedIds.add(id);
      render();
      return;
    }

    const swapBtn = event.target.closest('[data-cap-swap-alt]');
    if (swapBtn) {
      const fromId = swapBtn.dataset.from;
      const altId = swapBtn.dataset.capSwapAlt;
      if (fromId) selectedIds.delete(fromId);
      if (altId && !disabledIds.has(altId) && allEntriesMap().get(altId)?.enabled) {
        selectedIds.add(altId);
        const altEntry = DEFAULT_CAPABILITY_CATALOG.find(d => d.id === altId);
        if (!unifiedCatalog && altEntry && altEntry.preset !== 'both' && altEntry.preset !== preset) {
          preset = altEntry.preset;
        }
      }
      render();
      return;
    }

    const toggleBtn = event.target.closest('[data-cap-toggle-enable]');
    if (toggleBtn) { void toggleProviderEnabled(toggleBtn.dataset.capToggleEnable); return; }

    const authBtn = event.target.closest('[data-cap-auth-start]');
    if (authBtn) { void startProviderAuth(authBtn.dataset.capAuthStart); return; }

    const resumeBtn = event.target.closest('[data-cap-auth-resume]');
    if (resumeBtn) { void resumeProvider(resumeBtn.dataset.capAuthResume).catch(() => {}); return; }

    const fallbackBtn = event.target.closest('[data-cap-manual-fallback]');
    if (fallbackBtn) {
      openManualFallback(fallbackBtn.dataset.capManualFallback, fallbackBtn.dataset.fallbackUrl);
      return;
    }

    const revokeBtn = event.target.closest('[data-cap-auth-revoke]');
    if (revokeBtn) { void revokeProvider(revokeBtn.dataset.capAuthRevoke); }
  };

  const onCancel = e => { e.preventDefault(); close(); };
  const onWindowFocus = () => {
    if (dialog.open && authorization) void refreshFromHost();
  };
  const onLanguage = () => { updateTriggerCopy(); if (dialog.open) render(); };
  const onExternalOpen = e => {
    const detail = e?.detail && typeof e.detail === 'object' ? e.detail : {};
    open(detail);
  };

  doc.addEventListener?.('click', onDocClick);
  doc.addEventListener?.('change', onChange);
  doc.addEventListener?.('submit', onSubmit);
  dialog.addEventListener?.('cancel', onCancel);
  doc.defaultView?.addEventListener?.('focus', onWindowFocus);
  doc.addEventListener?.('mimi:language', onLanguage);
  doc.addEventListener?.('mimi:open-capabilities', onExternalOpen);

  const offs = [
    ctx.on?.('capability:open', p => open(p)),
    ctx.on?.('capability:auth-required', enqueueAuthRequired),
    ctx.on?.('capability:auth-resolved', () => {
      if (!dialog.open) return;
      returnBanner = {
        kind: 'auth',
        zh: '授权已更新，可立即回到当前对话继续。',
        en: 'Authorization updated. Ready to return to your active chat.',
      };
      render();
    }),
    ctx.on?.('capability:tool-ready', () => {
      if (!dialog.open) return;
      returnBanner = {
        kind: 'plugin',
        zh: '工具状态已更新，可立即回到当前对话继续。',
        en: 'Tool status updated. Ready to return to your active chat.',
      };
      render();
    }),
    ctx.on?.('connections:receipt', () => { if (dialog.open) void refreshFromHost(); }),
    ctx.on?.('connections:status', () => { if (dialog.open) void refreshFromHost(); }),
    ctx.on?.('overlay:close-others', detail => { if (detail?.except !== 'capabilities' && dialog.open) close(); }),
    ctx.on?.('auth:retired', () => close()),
  ].filter(Boolean);

  updateTriggerCopy();

  function selectAllEnabled() {
    for (const item of currentCatalog()) {
      if (item.enabled && !item.mcp && item.region_available !== false && !disabledIds.has(item.id)) {
        selectedIds.add(item.id);
      }
    }
    render();
  }

  function clearSelection() {
    selectedIds.clear();
    render();
  }

  const publicApi = Object.freeze({
    open,
    close,
    returnToTask,
    setPreset(next) {
      if (!CATALOG_PRESETS.includes(next)) throw new Error('Invalid preset');
      setRegion(next === 'cn' ? 'CN' : 'GLOBAL', dialog.open);
    },
    setRegion(next) { setRegion(next, dialog.open); },
    selectProvider(id) {
      if (disabledIds.has(id) || !allEntriesMap().get(id)?.enabled) return false;
      selectedIds.add(id);
      render();
      return true;
    },
    selectAllEnabled,
    clearSelection,
    toggleProviderEnabled,
    resumeProvider,
    revokeProvider,
    enqueueAuthRequired,
    setHostState({ verifications = {}, statuses = {} } = {}) {
      Object.assign(runtimeVerifications, verifications);
      Object.assign(authStatuses, statuses);
      render();
    },
    snapshot() {
      const entries = currentCatalog();
      const queue = buildAuthQueue(allEntriesMap(), selectedIds, authRequiredIds, authStatuses, new Set())
        .map(item => ({ ...item, queue_paused: disabledIds.has(item.id) }));
      return {
        preset,
        region,
        includeUnavailable,
        section: 'capabilities',
        migrationMounted: false,
        returnBanner: returnBanner ? { ...returnBanner } : null,
        entries,
        queue,
        selected: [...selectedIds],
        disabled: [...disabledIds],
      };
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      pluginMountToken += 1;
      try { pluginMountHandle?.dispose?.(); } catch {}
      pluginMountHandle = null;
      pluginSlot = null;
      if (ctx.root) ctx.root.inert = false;
      offs.forEach(off => off());
      doc.removeEventListener?.('click', onDocClick);
      doc.removeEventListener?.('change', onChange);
      doc.removeEventListener?.('submit', onSubmit);
      dialog.removeEventListener?.('cancel', onCancel);
      doc.defaultView?.removeEventListener?.('focus', onWindowFocus);
      doc.removeEventListener?.('mimi:language', onLanguage);
      doc.removeEventListener?.('mimi:open-capabilities', onExternalOpen);
      dialog.remove?.();
      if (doc.defaultView?.ui26CapabilityCenter === publicApi) {
        delete doc.defaultView.ui26CapabilityCenter;
      }
    },
  });

  if (doc.defaultView) {
    doc.defaultView.ui26CapabilityCenter = publicApi;
  }

  return publicApi;
}
