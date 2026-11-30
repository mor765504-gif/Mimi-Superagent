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
});

function connectorDisplayKey(availability, connState) {
  if (availability === 'AUTH_REQUIRED' && (connState === 'EXPIRED' || connState === 'REVOKED')) {
    return connState;
  }
  return availability || 'UNVERIFIED';
}

function renderInstalledPluginCard(plugin, state, say, en, theme) {
  const badge = plugin.badge;
  const badgeLabel = en ? badge.label_en : badge.label_zh;
  const pkgLabel = en ? badge.package_label_en : `${badge.package_label_zh} (${badge.package_state})`;
  const rtLabel = en ? badge.runtime_label_en : `${badge.runtime_label_zh} (${badge.runtime_state})`;
  const iconHtml = renderIconHTML(plugin, { size: 20, theme });
  const pendingOp = state.pendingByPlugin.get(plugin.plugin_id) || null;
  const localErr = state.localErrors.get(plugin.plugin_id) || null;
  const hostErr = plugin.error?.message || null;
  const effectiveErr = localErr || hostErr;
  const lastToolOutput = state.lastToolOutputs.get(plugin.plugin_id) || null;

  const flagsHtml = badge.projection_flags.map(flag => (
    `<span class="plg-flag" data-projection-flag="${esc(flag)}">${esc(flag === 'incompatible' ? say('不兼容 (incompatible)', 'incompatible') : say('已撤权 (revoked)', 'revoked'))}</span>`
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
          <span class="plg-sub">${esc(plugin.plugin_id)} · v${esc(plugin.version)} · gen #${esc(plugin.generation)}</span>
        </div>
      </div>
      <span class="plg-badge" data-tone="${esc(badge.tone)}" data-badge-state="${esc(badge.state)}">${esc(badgeLabel)}</span>
    </div>

    <div class="plg-meta-pills">
      <span class="plg-meta-pill" data-meta-kind="runtime-kind"><code>${esc(plugin.runtime_kind)}</code></span>
      <span class="plg-meta-pill" data-meta-kind="package-state">${esc(say('包态', 'Pkg'))}: <code>${esc(pkgLabel)}</code></span>
      <span class="plg-meta-pill" data-meta-kind="runtime-state">${esc(say('运行态', 'Runtime'))}: <code>${esc(rtLabel)}</code></span>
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
      <span>${esc(say('最近工具回读：', 'Last tool readback:'))}</span>
      <code>${esc(lastToolOutput)}</code>
    </div>` : ''}

    ${effectiveErr ? `<div class="plg-error-bar" role="alert" data-plugin-error="${esc(plugin.plugin_id)}">
      <span>${esc(effectiveErr)}</span>
      <div class="plg-error-actions">
        <button type="button" class="plg-btn mini" data-plugin-act="retry" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('重试核验', 'Retry / Probe'))}</button>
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
      <button type="button" class="plg-btn" data-plugin-act="probe" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('健康探测', 'Probe'))}</button>
      ${plugin.capabilities.length ? `<button type="button" class="plg-btn" data-plugin-act="run-tool" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('测试工具', 'Run Tool Test'))}</button>` : ''}
      ${hasUpdate ? `<button type="button" class="plg-btn" data-plugin-act="update" data-plugin-id="${esc(plugin.plugin_id)}" data-target-version="${esc(plugin.available_version)}" ${pendingOp ? 'disabled' : ''}>${esc(say(`升级 v${plugin.available_version}`, `Update v${plugin.available_version}`))}</button>` : ''}
      ${hasRollback ? `<button type="button" class="plg-btn" data-plugin-act="rollback" data-plugin-id="${esc(plugin.plugin_id)}" data-target-version="${esc(plugin.rollback_version)}" ${pendingOp ? 'disabled' : ''}>${esc(say(`回滚 v${plugin.rollback_version}`, `Rollback v${plugin.rollback_version}`))}</button>` : ''}
      <button type="button" class="plg-btn danger" data-plugin-act="uninstall" data-plugin-id="${esc(plugin.plugin_id)}" ${pendingOp ? 'disabled' : ''}>${esc(say('卸载', 'Uninstall'))}</button>
    </div>
  </article>`;
}

function renderConnectorSummaryCard(item, say, en, theme) {
  const displayName = en ? item.name : item.name_zh;
  const connState = item.connection?.state || 'UNCONFIGURED';
  const displayKey = connectorDisplayKey(item.availability, connState);
  const availLabel = (CONNECTOR_AVAIL_COPY[displayKey] || CONNECTOR_AVAIL_COPY.UNVERIFIED)[en ? 1 : 0];
  const iconHtml = renderIconHTML(item, { size: 18, theme });

  return `<article class="plg-connector-card"
    data-connector-card="${esc(item.id)}"
    data-availability="${esc(item.availability)}"
    data-connection-state="${esc(connState)}">
    <div class="plg-ident">
      <span class="cap-icon-box" aria-hidden="true">${iconHtml}</span>
      <div class="plg-ident-text">
        <b>${esc(displayName)}</b>
        <span class="plg-sub">${esc(item.category)} · ${esc(item.auth_mode)}${item.tencent_prioritized ? ` · ${esc(say('腾讯优先', 'Tencent preferred'))}` : ''}</span>
      </div>
    </div>
    <span class="cap-state" data-availability="${esc(item.availability)}" data-connection-state="${esc(connState)}">${esc(availLabel)}</span>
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
      ${installed ? `<span class="plg-meta-pill" data-canonical-installed="true">${esc(say(`已装 v${installed.version} (${installed.badge.state})`, `Installed v${installed.version} (${installed.badge.state})`))}</span>` : ''}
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
          <button type="button" class="plg-btn mini" data-plugin-act="refresh-all">${esc(say('重试回读', 'Retry Readback'))}</button>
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
          <span>${esc(say('输入受控 DSH format-1 市场索引地址并发起检索；发现过程绝不执行插件代码。', 'Query an approved DSH format-1 market index; discovery never executes plugin code.'))}</span>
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
        <input type="url" class="plg-input" data-discover-index-url placeholder="${esc(say('市场索引 URL (format-1 index.json)', 'Market index URL (format-1 index.json)'))}" value="${esc(state.discoverIndexUrl)}">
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
          <p>${esc(say('当前尚未安装任何扩展插件；已安装插件默认停用 (installed_disabled)，经显式授权与健康探测通过后方进入已就绪 (READY)。', 'No plugins installed yet. Installed packages commit as installed_disabled and become READY only after explicit grant, enable, and healthy probe.'))}</p>
          <button type="button" class="plg-btn primary" data-plugin-tab="discover">${esc(say('浏览插件市场', 'Browse Plugin Market'))}</button>
        </div>`;

    const connectorsSectionHtml = showConnectors
      ? `<section class="plg-connectors-sec" data-plugin-connectors-section aria-label="${esc(say('既有能力连接器目录', 'Existing Capability Connectors'))}">
          <div class="plg-sec-head">
            <div>
              <h4>${esc(say('内置生态连接器', 'Built-in Ecosystem Connectors'))} (${connectors.length})</h4>
              <small>${esc(state.preset === 'cn'
                ? say('国内生态优先排列腾讯成熟服务，保留可选替代且绝不篡改既有预设', 'Domestic CN preset preserves Tencent priority and selectable alternatives')
                : say('国际生态保留官方共享认证边界与独立回执', 'Global preset preserves official shared-auth boundaries and receipts'))}</small>
            </div>
            <div class="plg-presets" role="tablist" aria-label="${esc(say('连接器预设', 'Connector preset'))}">
              <button type="button" role="tab" data-plugin-preset="cn" aria-selected="${String(state.preset === 'cn')}">${esc(say('国内 (CN)', 'CN'))}</button>
              <button type="button" role="tab" data-plugin-preset="global" aria-selected="${String(state.preset === 'global')}">${esc(say('国际 (Global)', 'Global'))}</button>
            </div>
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
      ? `<section class="plg-extapps-sec" data-ext-apps-section aria-label="${esc(say('内置官方 MCP UI 扩展包', 'Built-in Official MCP Apps'))}">
          <div class="plg-sec-head">
            <div>
              <h4>${esc(say('内置官方 MCP UI 扩展包', 'Built-in Official MCP Apps'))} (${extItems.length})</h4>
              <small>${esc(say(
                `锁定 @modelcontextprotocol/ext-apps v${extApps.bundle_version || '2.0.4'} · 标准 AppBridge + GenUI + MGRS 按需启动；已安装 4 套官方 Skills`,
                `Pinned @modelcontextprotocol/ext-apps v${extApps.bundle_version || '2.0.4'} · AppBridge -> GenUI -> MGRS on-demand; 4 Skills installed`,
              ))}</small>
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
              const runnerBadge = item.runner_kind === 'uv' ? 'uv (Python)' : `npm@${item.pinned_version}`;
              const isBusy = state.extPendingId === item.app_id;
              return `<article class="plg-card ext-app" data-ext-app-card="${esc(item.app_id)}" data-ext-category="${esc(item.category)}" data-runtime-state="${esc(item.runtime_state || 'stopped')}">
                <div class="plg-card-head">
                  <div class="plg-ident">
                    <div class="plg-ident-text">
                      <b class="plg-title">${esc(title)}</b>
                      <span class="plg-sub">${esc(item.plugin_id)} · ${esc(en ? item.category : item.category_zh)} · <code>${esc(item.entry_tool)}</code></span>
                    </div>
                  </div>
                  <span class="plg-badge" data-tone="${item.runtime_state === 'ready' ? 'ok' : 'neutral'}">${esc(item.runtime_state === 'ready' ? say('运行中', 'Ready') : say('按需待命', 'On-demand'))}</span>
                </div>
                <div class="plg-meta-pills">
                  <span class="plg-meta-pill"><code>${esc(runnerBadge)}</code></span>
                  ${item.is_demo_dataset
                    ? `<span class="plg-meta-pill warn" data-demo-disclosure="true">${esc(say('演示数据 · 非真实业务数据', 'Demo Data · Non-production'))}</span>`
                    : `<span class="plg-meta-pill">${esc(say('实时执行', 'Live Local/API'))}</span>`}
                </div>
                <p class="plg-desc">${esc(desc)}</p>
                <div class="plg-actions">
                  <button type="button" class="plg-btn primary" data-plugin-act="open-ext-app" data-ext-app-id="${esc(item.app_id)}" ${isBusy ? 'disabled' : ''}>
                    ${esc(isBusy ? say('MGRS 授权启动中…', 'Launching via MGRS…') : say('授权并打开 UI', 'Authorize & Open UI'))}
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
          <h4>${esc(say('已安装插件实例', 'Installed Plugins'))} (${installedPlugins.length})</h4>
          <small>${esc(say('严格区分包状态 (package_state) 与运行态 (runtime_state)；仅授权且实测健康时显示已就绪', 'Separates package_state from runtime_state; READY requires active grant and healthy probe'))}</small>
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
          ${esc(say('发现市场 (Discover)', 'Discover Market'))}
        </button>
      </div>
      <div class="plg-toolbar-right">
        ${state.loading ? `<span class="plg-sync-tag" data-plugin-syncing>${esc(say('同步宿主回读…', 'Syncing readback…'))}</span>` : ''}
        <button type="button" class="plg-btn" data-plugin-act="refresh-all" ${state.loading ? 'disabled' : ''}>${esc(say('回读刷新', 'Refresh'))}</button>
      </div>
    </div>
    ${topErrorHtml}
    ${bodyHtml}
    <div class="plg-modal-host" data-plugin-modal-host>${renderPluginModalHTML(state.modal, say)}</div>
  </section>`;
}
