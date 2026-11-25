// SEAM-04 On-Demand Capability Center & Onboarding UI.
// Zero eager network requests at startup; loads catalog & connection readbacks on demand.

import {
  CATALOG_PRESETS,
  DEFAULT_CAPABILITY_CATALOG,
  buildCapabilityCatalog,
  buildAuthQueue,
} from '../shared/capabilities/catalog.js';
import { SOURCE_ROWS } from '../features/connections/feature.js';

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
  general: ['通用', 'General'],
};

const AVAILABILITY_COPY = {
  READY: ['已就绪', 'Ready'],
  AUTH_REQUIRED: ['待授权', 'Auth required'],
  UNVERIFIED: ['未核验', 'Unverified'],
  DISABLED: ['已停用', 'Disabled'],
};

export function mountCapabilityCenter(ctx) {
  const doc = ctx.root?.ownerDocument || globalThis.document;
  if (!doc?.createElement) return { dispose() {} };

  const en = () => Boolean(doc.documentElement?.lang?.toLowerCase().startsWith('en'));
  const say = (zh, english) => (en() ? english : zh);

  let disposed = false;
  let preset = 'cn';
  let loading = false;
  let loadError = null;
  let previousFocus = null;

  const selectedIds = new Set();
  const authRequiredIds = new Set();
  const disabledIds = new Set();
  const runtimeVerifications = {};
  const authStatuses = {};
  const customEntriesByPreset = {};

  // Header button in .head .tools (on-demand entry)
  const headTools = ctx.root.querySelector?.('.head .tools');
  const triggerBtn = doc.createElement('button');
  triggerBtn.type = 'button';
  triggerBtn.className = 'cap-trigger';
  triggerBtn.dataset.openCapabilities = '';
  const triggerLabel = doc.createElement('span');
  const triggerBadge = doc.createElement('span');
  triggerBadge.className = 'cap-badge';
  triggerBadge.hidden = true;
  triggerBtn.append(triggerLabel, triggerBadge);
  if (headTools) headTools.prepend(triggerBtn);

  // Modal dialog
  const dialog = doc.createElement('dialog');
  dialog.id = 'mimi-capability-center';
  dialog.className = 'cap-center';
  dialog.setAttribute('aria-label', say('能力中心', 'Capability Center'));
  doc.body?.append(dialog);

  function updateTriggerCopy() {
    triggerLabel.textContent = say('能力', 'Capabilities');
    triggerBtn.setAttribute('aria-label', say('打开能力中心', 'Open Capability Center'));
    dialog.setAttribute('aria-label', say('能力中心', 'Capability Center'));
    const pendingCount = authRequiredIds.size;
    triggerBadge.hidden = pendingCount === 0;
    triggerBadge.textContent = pendingCount ? String(pendingCount) : '';
  }

  function currentCatalog() {
    return buildCapabilityCatalog(preset, {
      runtimeVerifications,
      authStatuses,
      disabledIds,
      customEntries: customEntriesByPreset[preset] || null,
    });
  }

  function allEntriesMap() {
    const map = new Map();
    for (const p of CATALOG_PRESETS) {
      for (const item of buildCapabilityCatalog(p, {
        runtimeVerifications,
        authStatuses,
        disabledIds,
        customEntries: customEntriesByPreset[p] || null,
      })) {
        map.set(item.id, item);
      }
    }
    return map;
  }

  async function refreshFromHost() {
    if (disposed || loading) return;
    loading = true;
    loadError = null;
    render();
    const targetPreset = preset;
    try {
      try {
        const res = await ctx.http(`/api/features/capabilities/catalog?preset=${encodeURIComponent(targetPreset)}`);
        if (res && Array.isArray(res.entries)) {
          customEntriesByPreset[targetPreset] = res.entries;
          for (const item of res.entries) {
            if (typeof item?.id === 'string') {
              runtimeVerifications[item.id] = item.official_mcp_verified === true;
              if (item.enabled === false) disabledIds.add(item.id);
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

      // Fallback to existing Core connections readback (/api/features/connections/sources)
      const connRes = await ctx.http('/api/features/connections/sources');
      if (connRes && Array.isArray(connRes.sources)) {
        for (const row of connRes.sources) {
          if (!row?.source) continue;
          const state = row.full_ready === true
            ? 'AUTHORIZED'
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
          if (row.enabled === false && row.configured === true) {
            // Keep disabled state distinct only when explicitly disabled in capability center;
            // Core binding disabled remains reconnectable via Authorize.
          }
        }
      }
    } catch (err) {
      loadError = err?.message || ' catalog_unavailable';
    } finally {
      loading = false;
      if (!disposed) render();
    }
  }

  function render() {
    if (disposed) return;
    updateTriggerCopy();
    if (!dialog.open && !dialog.hasAttribute('data-rendered-once')) return;
    dialog.setAttribute('data-rendered-once', 'true');

    const items = currentCatalog();
    const entriesById = allEntriesMap();
    const queue = buildAuthQueue(entriesById, selectedIds, authRequiredIds, authStatuses, disabledIds);

    const cardsHtml = items.map(item => {
      const displayName = en() ? item.name : item.name_zh;
      const catLabel = (CATEGORY_COPY[item.category] || CATEGORY_COPY.general)[en() ? 1 : 0];
      const availLabel = (AVAILABILITY_COPY[item.availability] || AVAILABILITY_COPY.UNVERIFIED)[en() ? 1 : 0];
      const selected = selectedIds.has(item.id);
      const alts = item.alternatives
        .map(altId => {
          const alt = entriesById.get(altId) || DEFAULT_CAPABILITY_CATALOG.find(d => d.id === altId);
          const altName = alt ? (en() ? alt.name : alt.name_zh) : altId;
          return `<button type="button" data-cap-swap-alt="${esc(altId)}" data-from="${esc(item.id)}">${esc(say(`换用 ${altName}`, `Use ${altName}`))}</button>`;
        })
        .join('');

      return `<article class="cap-card" data-cap-card="${esc(item.id)}" data-availability="${esc(item.availability)}" data-selected="${String(selected)}">
        <div>
          <div class="cap-card-top">
            <div>
              <b class="cap-card-name">${esc(displayName)}</b>
              <span class="cap-card-cat">${esc(catLabel)} · ${esc(item.auth_mode)}</span>
            </div>
            <span class="cap-state" data-availability="${esc(item.availability)}">${esc(availLabel)}</span>
          </div>
          ${item.tencent_prioritized ? `<span class="cap-priority-tag">${esc(say('腾讯生态优先', 'Tencent preferred'))}</span>` : ''}
        </div>
        ${alts ? `<div class="cap-card-alts"><span>${esc(say('可选替代：', 'Alternatives:'))}</span>${alts}</div>` : ''}
        <div class="cap-card-actions">
          <button type="button" class="${selected ? 'primary' : ''}" data-cap-select="${esc(item.id)}" aria-pressed="${String(selected)}" ${!item.enabled ? 'disabled' : ''}>
            ${esc(selected ? say('已选入队列', 'Selected') : say('快速点选', 'Select'))}
          </button>
          <button type="button" data-cap-toggle-enable="${esc(item.id)}" aria-pressed="${String(item.enabled)}">
            ${esc(item.enabled ? say('停用', 'Disable') : say('启用', 'Enable'))}
          </button>
        </div>
      </article>`;
    }).join('');

    const queueHtml = queue.length
      ? queue.map(q => {
          const qName = en() ? q.name : q.name_zh;
          const availLabel = (AVAILABILITY_COPY[q.availability] || AVAILABILITY_COPY.UNVERIFIED)[en() ? 1 : 0];
          const sharedNote = q.shared_auth_provider
            ? say(`官方共享认证 (${q.shared_auth_provider}) · 独立回执`, `Official shared auth (${q.shared_auth_provider}) · independent receipt`)
            : say(`认证方式：${q.auth_mode}`, `Auth mode: ${q.auth_mode}`);
          const receiptNote = q.receipt_ref
            ? say(`回执：${q.receipt_ref}`, `Receipt: ${q.receipt_ref}`)
            : say('尚无授权回执', 'No auth receipt yet');
          return `<div class="cap-queue-item" data-cap-queue-row="${esc(q.id)}" data-availability="${esc(q.availability)}">
            <div class="cap-queue-meta">
              <b>${esc(qName)}</b> · <span class="cap-state" data-availability="${esc(q.availability)}">${esc(availLabel)}</span>
              <small>${esc(sharedNote)} · ${esc(receiptNote)}${q.reason ? ` · ${esc(q.reason)}` : ''}</small>
            </div>
            <div class="cap-queue-btns">
              <button type="button" class="primary" data-cap-auth-start="${esc(q.id)}" ${q.availability === 'DISABLED' ? 'disabled' : ''}>${esc(say('发起授权', 'Authorize'))}</button>
              <button type="button" data-cap-auth-resume="${esc(q.id)}">${esc(say('恢复/核验', 'Resume / Verify'))}</button>
              <button type="button" data-cap-manual-fallback="${esc(q.id)}" data-fallback-url="${esc(q.manual_fallback_url)}">${esc(say('手动配置路径', 'Manual fallback'))}</button>
              ${(q.state === 'AUTHORIZED' || q.receipt_ref) ? `<button type="button" class="danger" data-cap-auth-revoke="${esc(q.id)}">${esc(say('撤权', 'Revoke'))}</button>` : ''}
            </div>
          </div>`;
        }).join('')
      : `<p class="ro">${esc(say('点选上方卡片加入认证队列；禁用项不会执行，未核验服务商不会标记为已就绪。', 'Select cards above to queue setup. Disabled items never execute; unverified providers never show as Ready.'))}</p>`;

    dialog.innerHTML = `<header class="cap-head">
      <div class="cap-head-title">
        <b>${esc(say('能力中心 · 按需启用与认证', 'Capability Center · On-demand Tools & Auth'))}</b>
        <span>${esc(loading ? say('正在同步状态…', 'Syncing status…') : loadError ? `${say('离线目录投影：', 'Catalog projection: ')}${loadError}` : say('仅启用你需要的能力；未核验的服务商绝不显示为官方可用', 'Enable only what you need; unverified providers are never marked Ready'))}</span>
      </div>
      <div class="cap-head-controls">
        <div class="cap-presets" role="tablist" aria-label="${esc(say('生态预设', 'Ecosystem preset'))}">
          <button type="button" role="tab" data-cap-preset="cn" aria-selected="${String(preset === 'cn')}">${esc(say('国内生态 (CN)', 'Domestic (CN)'))}</button>
          <button type="button" role="tab" data-cap-preset="global" aria-selected="${String(preset === 'global')}">${esc(say('国际生态 (Global)', 'International (Global)'))}</button>
        </div>
        <button type="button" class="ghost" data-cap-refresh title="${esc(say('刷新状态', 'Refresh'))}">${esc(say('刷新', 'Refresh'))}</button>
        <button type="button" class="ghost" data-cap-close aria-label="${esc(say('关闭能力中心', 'Close Capability Center'))}">${esc(say('关闭', 'Close'))}</button>
      </div>
    </header>
    <div class="cap-body">
      <p class="cap-honesty-note" role="note">${esc(preset === 'cn'
        ? say('国内目录优先排列腾讯成熟服务（企业微信、腾讯文档、腾讯云 COS），同时保留飞书等可选替代；所有服务须经宿主实际核验与授权后才会进入「已就绪」。', 'Domestic preset prioritizes mature Tencent services (WeCom, Tencent Docs, Tencent COS) while keeping alternatives like Feishu selectable. Providers become Ready only after runtime verification and authorization.')
        : say('国际目录同一服务商（如 Google 的 Gmail 与 Calendar）仅在官方支持时合并认证，仍保留各自独立回执与手动回退入口。', 'International preset merges auth only where officially supported (e.g., Google for Gmail & Calendar), preserving separate receipts and manual fallback paths.'))}</p>
      <div class="cap-grid" data-cap-grid>${cardsHtml}</div>
      <section class="cap-queue" data-cap-auth-queue aria-label="${esc(say('认证与恢复队列', 'Authorization & recovery queue'))}">
        <div class="cap-queue-head">
          <h3>${esc(say('认证队列与恢复', 'Auth Queue & Recovery'))} (${queue.length})</h3>
        </div>
        ${queueHtml}
      </section>
    </div>`;
  }

  function open(initialPreset) {
    if (disposed) return;
    if (initialPreset && CATALOG_PRESETS.includes(initialPreset)) preset = initialPreset;
    previousFocus = doc.activeElement;
    if (ctx.root) ctx.root.inert = true;
    if (typeof dialog.showModal === 'function' && !dialog.open) dialog.showModal();
    else dialog.setAttribute('open', '');
    render();
    void refreshFromHost();
  }

  function close() {
    if (ctx.root) ctx.root.inert = false;
    if (typeof dialog.close === 'function' && dialog.open) dialog.close();
    else dialog.removeAttribute('open');
    if (previousFocus?.focus) previousFocus.focus();
  }

  async function startProviderAuth(providerId) {
    const entry = allEntriesMap().get(providerId);
    if (!entry || !entry.enabled) return;
    selectedIds.add(providerId);
    if (entry.auth_mode === 'browser_handoff') {
      ctx.emit('browser:handoff', {
        handoff_id: `cap-${providerId}-${Date.now()}`,
        browser_app: 'ego_lite',
        session_id: ctx.auth?.allowed_sessions?.[0] || 'capability-setup',
        reason: 'login',
        target_url_origin: providerId === 'bilibili' ? 'https://passport.bilibili.com' : 'https://localhost',
        status: 'waiting_user',
      });
      ctx.ui?.toast?.(say('已在当前会话发起 EgoLite 浏览器登录接管', 'Opened EgoLite browser login handoff in session'));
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
      ctx.ui?.toast?.(say('已更新授权状态', 'Authorization status updated'));
    } catch (err) {
      const rowId = CORE_SOURCE_TO_ROW[providerId];
      if (rowId && [404, 501, 503].includes(err?.status)) {
        try {
          await ctx.dispatch('connect', { id: rowId, operation: 'connect' });
          await refreshFromHost();
          return;
        } catch (connErr) {
          ctx.ui?.toast?.(connErr.message);
        }
      } else {
        ctx.ui?.toast?.(err?.message || say('请在宿主手动配置路径完成授权', 'Complete setup via manual fallback path'));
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
      }
      render();
      return res;
    } catch (err) {
      if ([404, 501, 503].includes(err?.status)) {
        await refreshFromHost();
        return null;
      }
      ctx.ui?.toast?.(err?.message || say('状态回读失败', 'Status readback failed'));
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
      authStatuses[providerId] = {
        ...(authStatuses[providerId] || {}),
        ...(res?.connection || {}),
        state: 'REVOKED',
      };
    } catch (err) {
      const rowId = CORE_SOURCE_TO_ROW[providerId];
      if (rowId && [404, 501, 503].includes(err?.status)) {
        try { await ctx.dispatch('connect', { id: rowId, operation: 'disconnect' }); } catch {}
      }
      authStatuses[providerId] = { ...(authStatuses[providerId] || {}), state: 'REVOKED' };
    }
    ctx.ui?.toast?.(say('已标记撤权；保留原回执供核查', 'Authorization revoked; receipt reference retained'));
    render();
  }

  async function toggleProviderEnabled(providerId) {
    const willDisable = !disabledIds.has(providerId);
    if (willDisable) {
      disabledIds.add(providerId);
      selectedIds.delete(providerId);
    } else {
      disabledIds.delete(providerId);
    }
    try {
      await ctx.http('/api/features/capabilities/toggle', {
        method: 'POST',
        body: { provider_id: providerId, enabled: !willDisable },
      });
    } catch {
      // Local UI projection still enforces disabled state honestly until host syncs.
    }
    render();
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
    selectedIds.add(id);
    authStatuses[id] = {
      ...(authStatuses[id] || {}),
      state: 'AUTH_REQUIRED',
      reason: payload.reason || 'AUTH_REQUIRED',
      ...(payload.manual_fallback_url ? { manual_fallback_url: payload.manual_fallback_url } : {}),
    };
    updateTriggerCopy();
    if (dialog.open) render();
  }

  const onDocClick = event => {
    const opener = event.target?.closest?.('[data-open-capabilities]');
    if (opener) {
      event.preventDefault();
      open(opener.dataset?.preset);
      return;
    }
    if (!dialog.contains?.(event.target)) return;

    const closeBtn = event.target.closest('[data-cap-close]');
    if (closeBtn) { close(); return; }

    const refreshBtn = event.target.closest('[data-cap-refresh]');
    if (refreshBtn) { void refreshFromHost(); return; }

    const presetBtn = event.target.closest('[data-cap-preset]');
    if (presetBtn) {
      const next = presetBtn.dataset.capPreset;
      if (CATALOG_PRESETS.includes(next) && next !== preset) {
        preset = next;
        render();
        void refreshFromHost();
      }
      return;
    }

    const selectBtn = event.target.closest('[data-cap-select]');
    if (selectBtn) {
      const id = selectBtn.dataset.capSelect;
      if (disabledIds.has(id)) return;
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
      if (altId && !disabledIds.has(altId)) {
        selectedIds.add(altId);
        const altEntry = DEFAULT_CAPABILITY_CATALOG.find(d => d.id === altId);
        if (altEntry && altEntry.preset !== 'both' && altEntry.preset !== preset) {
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
  const onLanguage = () => { updateTriggerCopy(); if (dialog.open) render(); };

  doc.addEventListener?.('click', onDocClick);
  dialog.addEventListener?.('cancel', onCancel);
  doc.addEventListener?.('mimi:language', onLanguage);

  const offs = [
    ctx.on?.('capability:open', p => open(p?.preset)),
    ctx.on?.('capability:auth-required', enqueueAuthRequired),
    ctx.on?.('auth:retired', () => close()),
  ].filter(Boolean);

  updateTriggerCopy();

  const publicApi = Object.freeze({
    open,
    close,
    setPreset(next) {
      if (!CATALOG_PRESETS.includes(next)) throw new Error('Invalid preset');
      preset = next;
      render();
    },
    selectProvider(id) {
      if (disabledIds.has(id)) return false;
      selectedIds.add(id);
      render();
      return true;
    },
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
      const queue = buildAuthQueue(allEntriesMap(), selectedIds, authRequiredIds, authStatuses, disabledIds);
      return { preset, entries, queue, selected: [...selectedIds], disabled: [...disabledIds] };
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      if (ctx.root) ctx.root.inert = false;
      offs.forEach(off => off());
      doc.removeEventListener?.('click', onDocClick);
      dialog.removeEventListener?.('cancel', onCancel);
      doc.removeEventListener?.('mimi:language', onLanguage);
      triggerBtn.remove?.();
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
