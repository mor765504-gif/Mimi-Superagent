// V17P-W09: Leaf Panel Renderer for Existing Capability Center (Installed & Connectors + Market Discover).
// Renders inside an existing Capability Center container — ZERO standalone plugin store window.

import { renderIconHTML } from '../../shared/icons/resolve.js';
import { renderPluginModalHTML } from './modals.js';

const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[ch]));

const CONNECTOR_AVAIL_COPY = Object.freeze({
  READY: ['已就绪', 'Ready'],
  AUTH_REQUIRED: ['待授权', 'Auth required'],
  EXPIRED: ['已过期', 'Expired'],
  REVOKED: ['已撤权', 'Revoked'],
  UNVERIFIED: ['未核验', 'Unverified'],
  DISABLED: ['已停用', 'Disabled'],
  NOT_CONNECTED: ['未连接', 'Not connected'],
  WAIT_AUTH: ['待授权', 'Awaiting authorization'],
  CONNECTED: ['已连接', 'Connected'],
  UNAVAILABLE: ['不可用', 'Unavailable'],
  DEFERRED_INVESTIGATION: ['暂缓调查', 'Deferred investigation'],
  HARD_EXCLUDED: ['不支持接入', 'Excluded'],
});

export const CAPABILITY_REGIONS = Object.freeze(['CN', 'HK', 'US', 'KR', 'SG', 'GLOBAL']);

export function capabilityStateLabel(state, en) {
  return (CONNECTOR_AVAIL_COPY[state] || CONNECTOR_AVAIL_COPY.UNVERIFIED)[en ? 1 : 0];
}

export function renderCapabilityRegionControls(region, includeUnavailable, say) {
  return `<div class="cap-presets">
    <label>${esc(say('地区', 'Region'))}
      <select data-capability-region>
        ${CAPABILITY_REGIONS.map(code => `<option value="${code}" ${code === region ? 'selected' : ''}>${code}</option>`).join('')}
      </select>
    </label>
    <label><input type="checkbox" data-capability-show-unavailable ${includeUnavailable ? 'checked' : ''}>
      ${esc(say('显示在我的地区不可用的服务', 'Show unavailable in my region'))}
    </label>
  </div>`;
}

function connectorDisplayKey(availability, connState) {
  if (availability === 'AUTH_REQUIRED' && (connState === 'EXPIRED' || connState === 'REVOKED')) {
    return connState;
  }
  return availability || 'UNVERIFIED';
}

function renderInstalledPluginCard(plugin, state, say, en, theme) {
  const badge = plugin.badge;
  const badgeLabel = en ? badge.label_en : badge.label_zh;
  const pkgLabel = en ? badge.package_label_en : badge.package_label_zh;
  const rtLabel = en ? badge.runtime_label_en : badge.runtime_label_zh;
  const iconHtml = renderIconHTML(plugin, { size: 20, theme });
  const pendingOp = state.pendingByPlugin.get(plugin.plugin_id) || null;
  const localErr = state.localErrors.get(plugin.plugin_id) || null;
  const hostErr = plugin.error?.message || null;
  const effectiveErr = localErr || hostErr;
  const lastToolOutput = state.lastToolOutputs.get(plugin.plugin_id) || null;

  const flagsHtml = badge.projection_flags.map(flag => (
    `<span class="plg-flag" data-projection-flag="${esc(flag)}">${esc(flag === 'incompatible' ? say('不兼容', 'Incompatible') : say('已撤权', 'Revoked'))}</span>`
  )).join('');

  const callableSet = new Set(plugin.callable_capabilities || []);
  const toolsHtml = plugin.capabilities.length
    ? `<div class="plg-tools-row" data-plugin-tools="${esc(plugin.plugin_id)}">
        <span class="plg-row-label">${esc(say('工具/能力：', 'Tools:'))}</span>
        ${plugin.capabilities.map(cap => {
          const isCallable = badge.is_ready && callableSet.has(cap.raw_name);
          return `<span class="plg-tool-pill" data-tool-callable="${String(isCallable)}" title="${esc(cap.description || cap.raw_name)}">
            <code>${esc(cap.raw_name)}</code>
            <small>${esc(cap.kind)}</small>
          </span>`;
        }).join('')}
      </div>`
    : `<div class="plg-tools-row" data-plugin-tools="${esc(plugin.plugin_id)}"><span class="plg-muted">${esc(say('未声明工具', 'No tools declared'))}</span></div>`;

  const hasUpdate = Boolean(
    plugin.available_version
    && plugin.available_version !== plugin.version,
  );
  const hasRollback = Boolean(
    plugin.rollback_version
    && plugin.rollback_version !== plugin.version,
  );

  return `<article class="plg-card"
    data-plugin-card="${esc(plugin.plugin_id)}"
    data-plugin-badge="${esc(badge.state)}"
    data-package-state="${esc(plugin.package_state)}"
    data-runtime-state="${esc(plugin.runtime_state)}"
    data-runtime-kind="${esc(plugin.runtime_kind)}"
    data-ready="${String(badge.is_ready)}">
    <div class="plg-card-head">
      <div class="plg-ident">
        <span class="cap-icon-box" aria-hidden="true">${iconHtml}</span>
        <div class="plg-ident-text">
          <b class="plg-title">${esc(plugin.name)}</b>
          <span class="plg-sub">${esc(plugin.plugin_id)} · v${esc(plugin.version)}</span>
        </div>
      </div>
      <span class="plg-badge" data-tone="${esc(badge.tone)}" data-badge-state="${esc(badge.state)}">${esc(badgeLabel)}</span>
    </div>

    <div class="plg-meta-pills">
      <span class="plg-meta-pill" data-meta-kind="runtime-kind"><code>${esc(plugin.runtime_kind)}</code></span>
      <span class="plg-meta-pill" data-meta-kind="package-state">${esc(say('安装状态', 'Package'))}: <code>${esc(pkgLabel)}</code></span>
      <span class="plg-meta-pill" data-meta-kind="runtime-state">${esc(say('运行状态', 'Status'))}: <code>${esc(rtLabel)}</code></span>
      ${plugin.active_grant ? `<span class="plg-meta-pill ok" data-meta-kind="grant">${esc(say('已授权', 'Granted'))}: <code>${esc(plugin.granted_scopes.join(',') || 'scoped')}</code></span>` : `<span class="plg-meta-pill" data-meta-kind="grant">${esc(say('未授权', 'No active grant'))}</span>`}
      ${plugin.selected_credential_ref ? `<span class="plg-meta-pill" data-meta-kind="cred-ref">ref: <code>${esc(plugin.selected_credential_ref)}</code></span>` : ''}
      ${flagsHtml}
    </div>

    <div class="plg-digest-line">
      <span>${esc(plugin.source_kind)}</span>
      ${plugin.source_digest ? ` · <code class="plg-digest" data-source-digest="${esc(plugin.source_digest)}">${esc(plugin.source_digest)}</code>` : ''}
      ${hasRollback ? ` · <span class="plg-rollback-tag">${esc(say('可回滚至', 'Rollback'))}: v${esc(plugin.rollback_version)}</span>` : ''}
      ${hasUpdate ? ` · <span class="plg-update-tag">${esc(say('可升级至', 'Update'))}: v${esc(plugin.available_version)}</span>` : ''}
    </div>

    ${!plugin.compatibility.compatible && plugin.compatibility.summary ? `<p class="plg-compat-warn" data-compat-reason>${esc(plugin.compatibility.summary)}</p>` : ''}
    ${badge.reason && badge.state !== 'READY' && plugin.compatibility.compatible ? `<p class="plg-reason-line">${esc(badge.reason)}</p>` : ''}

    ${toolsHtml}

    ${lastToolOutput ? `<div class="plg-inline-result" data-plugin-last-result="${esc(plugin.plugin_id)}">
      <span>${esc(say('最近测试结果：', 'Latest tool output:'))}</span>
      <code>${esc(lastToolOutput)}</code>
    </div>` : ''}

    ${effectiveErr ? `<div class="plg-error-bar" role="alert" data-plugin-error="${esc(plugin.plugin_id)}">
      <span>${esc(effectiveErr)}</span>
      <div class="plg-error-actions">
        <button type="button" class="plg-btn mini" data-plugin-act="retry" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('重试检查', 'Retry check'))}</button>
        <button type="button" class="plg-btn mini ghost" data-plugin-act="clear-error" data-plugin-id="${esc(plugin.plugin_id)}">${esc(say('清除提示', 'Clear Error'))}</button>
      </div>
    </div>` : ''}

    <div class="plg-actions">
      <button type="button" class="plg-btn" data-plugin-act="inspect" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('详情', 'Inspect'))}</button>
      <button type="button" class="plg-btn" data-plugin-act="configure" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('配置', 'Configure'))}</button>
      <button type="button" class="plg-btn" data-plugin-act="grant" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('授权', 'Grant'))}</button>
      ${plugin.active_grant ? `<button type="button" class="plg-btn danger" data-plugin-act="revoke" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('撤权', 'Revoke'))}</button>` : ''}
      ${plugin.enabled
        ? `<button type="button" class="plg-btn" data-plugin-act="disable" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('停用', 'Disable'))}</button>`
        : `<button type="button" class="plg-btn primary" data-plugin-act="enable" data-plugin-id="${esc(plugin.plugin_id)}" ${(pendingOp || !plugin.compatibility.compatible) ? 'disabled' : ''}>${esc(say('启用', 'Enable'))}</button>`}
      <button type="button" class="plg-btn" data-plugin-act="probe" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('检查状态', 'Check status'))}</button>
      ${plugin.capabilities.length ? `<button type="button" class="plg-btn" data-plugin-act="run-tool" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('测试工具', 'Run Tool Test'))}</button>` : ''}
      ${hasUpdate ? `<button type="button" class="plg-btn" data-plugin-act="update" data-plugin-id="${esc(plugin.plugin_id)}" data-target-version="${esc(plugin.available_version)}" ${pendingOp ? 'disabled' : ''}>${esc(say(`升级 v${plugin.available_version}`, `Update v${plugin.available_version}`))}</button>` : ''}
      ${hasRollback ? `<button type="button" class="plg-btn" data-plugin-act="rollback" data-plugin-id="${esc(plugin.plugin_id)}" data-target-version="${esc(plugin.rollback_version)}" ${pendingOp ? 'disabled' : ''}>${esc(say(`回滚 v${plugin.rollback_version}`, `Rollback v${plugin.rollback_version}`))}</button>` : ''}
      <button type="button" class="plg-btn danger" data-plugin-act="uninstall" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('卸载', 'Uninstall'))}</button>
    </div>
  </article>`;
}

function renderConnectorSummaryCard(item, say, en, theme) {
  const displayName = en ? item.name : item.name_zh || item.name;
  const connState = item.connection?.state || 'UNCONFIGURED';
  const displayKey = item.state || connectorDisplayKey(item.availability, connState);
  const availLabel = capabilityStateLabel(displayKey, en);
  const iconHtml = renderIconHTML(item, { size: 18, theme });

  const authMap = {
    public_unauthenticated: ['免认证', 'No auth'],
    browser_handoff: ['浏览器登录', 'Browser sign-in'],
    api_key: ['API 密钥', 'API key'],
    oauth: ['OAuth 授权', 'OAuth'],
    manual: ['手动配置', 'Manual'],
    native_cli: ['本地 CLI', 'Local CLI'],
  };
  const authLabel = authMap[item.auth_mode]?.[en ? 1 : 0] || item.auth_mode;
  return `<article class="plg-connector-card"
    data-connector-card="${esc(item.id)}"
    data-availability="${esc(displayKey)}"
    data-connection-state="${esc(connState)}">
    <div class="plg-ident">
      <span class="cap-icon-box" aria-hidden="true">${iconHtml}</span>
      <div class="plg-ident-text">
        <b>${esc(displayName)}</b>
        <span class="plg-sub">${esc(item.category)} · ${esc(authLabel)}${item.tencent_prioritized ? ` · ${esc(say('腾讯优先', 'Tencent preferred'))}` : ''}</span>
      </div>
    </div>
    <span class="cap-state" data-availability="${esc(displayKey)}" data-connection-state="${esc(connState)}">${esc(availLabel)}</span>
  </article>`;
}

function renderMarketCard(entry, state, say, en, theme) {
  const compat = entry.compatibility;
  const compatState = compat.compatible ? 'compatible' : (compat.status === 'unsupported' ? 'unsupported' : 'incompatible');
  const compatLabel = compat.compatible
    ? say('兼容可装', 'Compatible')
    : compatState === 'unsupported'
      ? say('不支持', 'Unsupported')
      : say('不兼容', 'Incompatible');
  const compatTone = compat.compatible ? 'ok' : 'bad';
  const iconHtml = renderIconHTML(entry, { size: 20, theme });
  const pendingOp = state.pendingByPlugin.get(entry.plugin_id) || null;
  const installed = entry.installed_entry;

  return `<article class="plg-card market"
    data-market-card="${esc(entry.plugin_id)}"
    data-compat-badge="${esc(compatState)}"
    data-runtime-kind="${esc(entry.runtime_kind)}">
    <div class="plg-card-head">
      <div class="plg-ident">
        <span class="cap-icon-box" aria-hidden="true">${iconHtml}</span>
        <div class="plg-ident-text">
          <b class="plg-title">${esc(entry.name)}</b>
          <span class="plg-sub">${esc(entry.package_name)} · v${esc(entry.version)} · ${esc(entry.publisher)}</span>
        </div>
      </div>
      <span class="plg-badge" data-tone="${compatTone}" data-compat-status="${esc(compatState)}">${esc(compatLabel)}</span>
    </div>

    <div class="plg-meta-pills">
      <span class="plg-meta-pill"><code>${esc(entry.runtime_kind)}</code></span>
      <span class="plg-meta-pill"><code>${esc(entry.source_kind)}</code></span>
      ${compat.engines_dsh ? `<span class="plg-meta-pill">dsh: <code>${esc(compat.engines_dsh)}</code></span>` : ''}
      ${entry.requires_build_script ? `<span class="plg-meta-pill warn">${esc(say('含构建脚本', 'Build script'))}</span>` : ''}
      ${installed ? `<span class="plg-meta-pill" data-canonical-installed="true">${esc(say(`已安装 v${installed.version}`, `Installed v${installed.version}`))}</span>` : ''}
    </div>

    ${entry.description ? `<p class="plg-desc">${esc(entry.description)}</p>` : ''}
    ${entry.source_digest ? `<div class="plg-digest-line"><code class="plg-digest">${esc(entry.source_digest)}</code></div>` : ''}
    ${!compat.compatible && compat.summary ? `<p class="plg-compat-warn" data-compat-reason>${esc(compat.summary)}</p>` : ''}

    <div class="plg-actions">
      <button type="button" class="plg-btn" data-plugin-act="inspect-market" data-plugin-id="${esc(entry.plugin_id)}" data-package-name="${esc(entry.package_name)}" data-target-version="${esc(entry.version)}" ${pendingOp ? 'disabled' : ''}>
        ${esc(say('预检详情', 'Inspect'))}
      </button>
      ${entry.is_installed && entry.has_update
        ? `<button type="button" class="plg-btn primary" data-plugin-act="plan-update" data-plugin-id="${esc(entry.plugin_id)}" data-target-version="${esc(entry.version)}" ${(pendingOp || !compat.compatible) ? 'disabled' : ''}>
            ${esc(say(`计划升级 v${entry.version}`, `Plan Update v${entry.version}`))}
          </button>`
        : `<button type="button" class="plg-btn primary" data-plugin-act="plan-install" data-plugin-id="${esc(entry.plugin_id)}" data-target-version="${esc(entry.version)}" ${(pendingOp || !compat.compatible || (entry.is_installed && !entry.has_update)) ? 'disabled' : ''}>
            ${esc(entry.is_installed && !entry.has_update
              ? say('已安装当前版本', 'Installed')
              : say('计划并安装…', 'Plan & Install…'))}
          </button>`}
    </div>
  </article>`;
}

export function renderPluginManagementHTML(state, { say, en, theme = 'light', showConnectors = true } = {}) {
  const installedPlugins = state.plugins.filter(p => p.package_state !== 'absent');
  const connectors = state.connectors || [];
  const market = state.market;

  const topErrorHtml = state.bannerError
    ? `<div class="plg-error-bar global" role="alert" data-plugin-global-error>
        <span>${esc(state.bannerError)}</span>
        <div class="plg-error-actions">
          <button type="button" class="plg-btn mini" data-plugin-act="refresh-all">${esc(say('重试', 'Retry'))}</button>
          <button type="button" class="plg-btn mini ghost" data-plugin-act="clear-global-error">${esc(say('关闭提示', 'Dismiss'))}</button>
        </div>
      </div>`
    : '';

  let bodyHtml = '';
  if (state.activeTab === 'discover') {
    const marketHealthHtml = market
      ? `<div class="plg-market-banner" data-market-state="${esc(market.market_state)}" data-tone="${esc(market.tone)}" role="status">
          <b>${esc(en ? market.status_label_en : market.status_label_zh)}</b>
          <span><code>${esc(market.market_state)}</code>${market.message ? ` · ${esc(market.message)}` : ''}</span>
        </div>`
      : `<div class="plg-market-banner" data-market-state="idle" data-tone="outline">
          <span>${esc(say('输入受控插件市场索引地址进行搜索；仅浏览目录，不会运行插件代码。', 'Search an approved plugin market index. Browsing never runs plugin code.'))}</span>
        </div>`;

    const marketCardsHtml = market?.entries?.length
      ? `<div class="plg-grid" data-plugin-market-list>${market.entries.map(item => renderMarketCard(item, state, say, en, theme)).join('')}</div>`
      : `<p class="plg-empty" data-plugin-market-empty>${esc(
          market && market.market_state !== 'ok' && market.market_state !== 'stale'
            ? say('因市场索引不可用或格式错误，未加载任何条目。', 'No entries loaded because market index is unavailable or malformed.')
            : say('暂无匹配的市场插件条目。', 'No matching market entries.'),
        )}</p>`;

    bodyHtml = `<section class="plg-pane" data-plugin-pane="discover" aria-label="${esc(say('插件市场发现', 'Plugin Market Discovery'))}">
      <div class="plg-discover-bar">
        <input type="url" class="plg-input" data-discover-index-url placeholder="${esc(say('输入插件市场索引地址', 'Enter plugin market index URL'))}" value="${esc(state.discoverIndexUrl)}">
        <input type="search" class="plg-input" data-discover-query placeholder="${esc(say('搜索插件名 / 能力关键词…', 'Search plugins or capabilities…'))}" value="${esc(state.discoverQuery)}">
        <button type="button" class="plg-btn primary" data-plugin-act="discover-submit" ${state.discoverLoading ? 'disabled' : ''}>
          ${esc(state.discoverLoading ? say('检索中…', 'Searching…') : say('检索市场', 'Discover'))}
        </button>
        <button type="button" class="plg-btn" data-plugin-act="discover-refresh" ${state.discoverLoading ? 'disabled' : ''}>
          ${esc(say('强制刷新', 'Refresh Index'))}
        </button>
      </div>
      ${marketHealthHtml}
      ${marketCardsHtml}
    </section>`;
  } else {
    const installedHtml = installedPlugins.length
      ? `<div class="plg-grid" data-plugin-installed-list>${installedPlugins.map(p => renderInstalledPluginCard(p, state, say, en, theme)).join('')}</div>`
      : `<div class="plg-empty-box" data-plugin-installed-empty>
          <p>${esc(say('还没有安装插件。安装后，请按提示授权并启用。', 'No plugins installed yet. After installation, follow the prompts to authorize and enable them.'))}</p>
          <button type="button" class="plg-btn primary" data-plugin-tab="discover">${esc(say('浏览插件市场', 'Browse Plugin Market'))}</button>
        </div>`;

    const connectorsSectionHtml = showConnectors
      ? `<section class="plg-connectors-sec" data-plugin-connectors-section aria-label="${esc(say('既有能力连接器目录', 'Existing Capability Connectors'))}">
          <div class="plg-sec-head">
            <h4>${esc(say('服务目录', 'Service Catalog'))} (${connectors.length})</h4>
            ${renderCapabilityRegionControls(state.region, state.includeUnavailable, say)}
          </div>
          <div class="plg-connector-grid" data-plugin-connectors-list>
            ${connectors.map(item => renderConnectorSummaryCard(item, say, en, theme)).join('')}
          </div>
        </section>`
      : '';

    const extApps = state.extApps;
    const extItems = extApps?.items || [];
    const extCat = state.extCategory || 'all';
    const filteredExt = extCat === 'all' ? extItems : extItems.filter(it => it.category === extCat);
    const extAppsSectionHtml = extItems.length
      ? `<section class="plg-extapps-sec" data-ext-apps-section aria-label="${esc(say('内置交互应用', 'Built-in interactive apps'))}">
          <div class="plg-sec-head">
            <div>
              <h4>${esc(say('内置交互应用', 'Built-in interactive apps'))} (${extItems.length})</h4>
              <small>${esc(say('需要时打开，首次使用需授权。', 'Open an app when you need it. Authorization is required on first use.'))}</small>
            </div>
            <div class="plg-presets" role="tablist" aria-label="${esc(say('扩展分类筛选', 'Extension categories'))}">
              <button type="button" role="tab" data-ext-cat="all" aria-selected="${String(extCat === 'all')}">${esc(say('全部', 'All'))} (${extItems.length})</button>
              ${(extApps.categories || []).map(cat => (
                `<button type="button" role="tab" data-ext-cat="${esc(cat.id)}" aria-selected="${String(extCat === cat.id)}">${esc(en ? cat.label_en : cat.label_zh)}</button>`
              )).join('')}
            </div>
          </div>
          <div class="plg-ext-stage" data-ext-app-stage></div>
          <div class="plg-grid" data-ext-apps-list>
            ${filteredExt.map(item => {
              const title = en ? item.name_en : item.name_zh;
              const desc = en ? item.description_en : item.description_zh;
              const isBusy = state.extPendingId === item.app_id;
              return `<article class="plg-card ext-app" data-ext-app-card="${esc(item.app_id)}" data-ext-category="${esc(item.category)}" data-runtime-state="${esc(item.runtime_state || 'stopped')}">
                <div class="plg-card-head">
                  <div class="plg-ident">
                    <div class="plg-ident-text">
                      <b class="plg-title">${esc(title)}</b>
                      <span class="plg-sub">${esc(en ? item.category : item.category_zh)}</span>
                    </div>
                  </div>
                  <span class="plg-badge" data-tone="${item.runtime_state === 'ready' ? 'ok' : 'neutral'}">${esc(item.runtime_state === 'ready' ? say('运行中', 'Running') : say('未启动', 'Opens on demand'))}</span>
                </div>
                <div class="plg-meta-pills">
                  ${item.is_demo_dataset
                    ? `<span class="plg-meta-pill warn" data-demo-disclosure="true">${esc(say('演示数据 · 非真实业务数据', 'Demo Data · Non-production'))}</span>`
                    : ''}
                </div>
                <p class="plg-desc">${esc(desc)}</p>
                <div class="plg-actions">
                  <button type="button" class="plg-btn primary" data-plugin-act="open-ext-app" data-ext-app-id="${esc(item.app_id)}" ${isBusy ? 'disabled' : ''}>
                    ${esc(isBusy ? say('正在打开…', 'Opening…') : say('授权并打开', 'Authorize and open'))}
                  </button>
                </div>
              </article>`;
            }).join('')}
          </div>
        </section>`
      : '';

    bodyHtml = `<section class="plg-pane" data-plugin-pane="installed" aria-label="${esc(say('已安装插件与连接器', 'Installed Plugins & Connectors'))}">
      <div class="plg-sec-head">
        <div>
          <h4>${esc(say('已安装插件', 'Installed Plugins'))} (${installedPlugins.length})</h4>
          <small>${esc(say('授权、启用并通过检查后，插件才会显示为已就绪。', 'Plugins show as ready after authorization, activation, and a successful check.'))}</small>
        </div>
      </div>
      ${installedHtml}
      ${extAppsSectionHtml}
      ${connectorsSectionHtml}
    </section>`;
  }

  return `<section class="plg-mgmt" data-plugin-mgmt data-active-tab="${esc(state.activeTab)}" data-preset="${esc(state.preset)}">
    <div class="plg-toolbar">
      <div class="plg-tabs" role="tablist" aria-label="${esc(say('插件与连接器视图', 'Plugin management views'))}">
        <button type="button" role="tab" data-plugin-tab="installed" aria-selected="${String(state.activeTab === 'installed')}">
          ${esc(say('已安装与连接器', 'Installed & Connectors'))} (${installedPlugins.length})
        </button>
        <button type="button" role="tab" data-plugin-tab="discover" aria-selected="${String(state.activeTab === 'discover')}">
          ${esc(say('发现市场', 'Discover Market'))}
        </button>
      </div>
      <div class="plg-toolbar-right">
        ${state.loading ? `<span class="plg-sync-tag" data-plugin-syncing>${esc(say('正在同步…', 'Syncing…'))}</span>` : ''}
        <button type="button" class="plg-btn" data-plugin-act="refresh-all" ${state.loading ? 'disabled' : ''}>${esc(say('刷新', 'Refresh'))}</button>
      </div>
    </div>
    ${topErrorHtml}
    ${bodyHtml}
    <div class="plg-modal-host" data-plugin-modal-host>${renderPluginModalHTML(state.modal, say)}</div>
  </section>`;
}
