// V17P-W09: Native Plugin Management Leaf Controller & Feature Module.
// Mounts inside the existing Capability Center dialog (`mountPluginManagementView(ctx, container)`)
// with zero eager startup network traffic and 100% real `/api/features/plugins/*` readback.

import { language } from '../../shared/i18n.js';
import {
  CATALOG_PRESETS,
  PLUGIN_HOST_BINDING_FIELDS,
  SECRET_FIELD_NAMES,
  buildUnifiedCapabilityCatalog,
  containsSecretLiteral,
  normalizeCompatibility,
  normalizeMarketDiscovery,
  normalizePluginEntry,
  normalizePluginInventory,
  redactPluginSecrets,
  sanitizeDisplayText,
  stripToolModelBindings,
} from '../../shared/capabilities/plugin-catalog.js';
import { CAPABILITY_REGIONS, renderPluginManagementHTML } from './panel.js';
import { mountPluginAppContainer } from '../plugin_apps/app-container.js';

const DEFAULT_MARKET_INDEX_URL = 'https://plugins.dsh.example/format-1/index.json';

function makeIdempotencyKey(prefix = 'v17p') {
  const cleanPrefix = String(prefix).replace(/[^A-Za-z0-9._:-]/g, '-').slice(0, 32) || 'v17p';
  const rand = typeof globalThis.crypto?.randomUUID === 'function'
    ? globalThis.crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  return `${cleanPrefix}:${rand}`.slice(0, 120);
}

function extractErrorMessage(err, fallback = 'Plugin operation failed') {
  const raw = err?.details?.error?.message
    || err?.details?.message
    || err?.error?.message
    || err?.message
    || fallback;
  return sanitizeDisplayText(String(raw));
}

function mergeCatalogAndStatus(catalogInv, statusInv) {
  const byId = new Map();
  for (const item of catalogInv.entries) {
    byId.set(item.plugin_id, item);
  }
  for (const statusItem of statusInv.entries) {
    const prev = byId.get(statusItem.plugin_id);
    if (!prev) {
      byId.set(statusItem.plugin_id, statusItem);
      continue;
    }
    // Merge descriptor richness from /catalog with authoritative live runtime/package state from /status.
    const mergedRaw = {
      ...prev,
      ...statusItem,
      name: statusItem.name !== statusItem.plugin_id ? statusItem.name : prev.name,
      description: statusItem.description || prev.description,
      publisher: statusItem.publisher !== 'community' ? statusItem.publisher : prev.publisher,
      capabilities: statusItem.capabilities?.length ? statusItem.capabilities : prev.capabilities,
      credential_refs: statusItem.credential_refs?.length ? statusItem.credential_refs : prev.credential_refs,
      required_grants: statusItem.required_grants?.length ? statusItem.required_grants : prev.required_grants,
      config_schema: statusItem.config_schema || prev.config_schema,
      config: Object.keys(statusItem.config || {}).length ? statusItem.config : prev.config,
      selected_credential_ref: statusItem.selected_credential_ref ?? prev.selected_credential_ref,
      compatibility: statusItem.compatibility || prev.compatibility,
      source_ref: statusItem.source_ref || prev.source_ref,
      source_kind: statusItem.source_kind || prev.source_kind,
      runtime_kind: statusItem.runtime_kind !== 'unsupported' ? statusItem.runtime_kind : prev.runtime_kind,
      available_version: statusItem.available_version || prev.available_version,
      rollback_version: statusItem.rollback_version ?? prev.rollback_version,
    };
    const normalized = normalizePluginEntry(mergedRaw, { metadataOnly: false });
    if (normalized) byId.set(normalized.plugin_id, normalized);
  }
  const mergedEntries = [...byId.values()].sort((a, b) => a.plugin_id.localeCompare(b.plugin_id));
  const credRefsMap = new Map();
  for (const r of [...catalogInv.available_credential_refs, ...statusInv.available_credential_refs]) {
    if (r?.ref_id) credRefsMap.set(r.ref_id, r);
  }
  return {
    entries: mergedEntries,
    compatibility: statusInv.compatibility || catalogInv.compatibility,
    available_credential_refs: [...credRefsMap.values()],
  };
}

function validateNonSecretObject(obj, path = '$.config') {
  if (typeof obj === 'string') {
    if (containsSecretLiteral(obj)) {
      throw new Error(`Raw secret or token literal is forbidden at ${path}; use a host-brokered credential_ref handle`);
    }
    return;
  }
  if (Array.isArray(obj)) {
    obj.forEach((v, idx) => validateNonSecretObject(v, `${path}[${idx}]`));
    return;
  }
  if (obj && typeof obj === 'object') {
    for (const [k, v] of Object.entries(obj)) {
      if (SECRET_FIELD_NAMES.has(k.toLowerCase())) {
        throw new Error(`Secret field "${k}" is forbidden; bind credentials via credential_ref selector`);
      }
      validateNonSecretObject(v, `${path}.${k}`);
    }
  }
}

function validateToolArguments(obj, path = '$.arguments') {
  if (typeof obj === 'string') {
    if (containsSecretLiteral(obj)) {
      throw new Error(`Tool arguments must not contain raw secret literals at ${path}`);
    }
    return;
  }
  if (Array.isArray(obj)) {
    obj.forEach((v, idx) => validateToolArguments(v, `${path}[${idx}]`));
    return;
  }
  if (obj && typeof obj === 'object') {
    for (const [k, v] of Object.entries(obj)) {
      if (PLUGIN_HOST_BINDING_FIELDS.has(k)) {
        throw new Error(`Host authority field "${k}" is forbidden in tool arguments`);
      }
      if (SECRET_FIELD_NAMES.has(k.toLowerCase())) {
        throw new Error(`Raw secret field "${k}" is forbidden in tool arguments`);
      }
      validateToolArguments(v, `${path}.${k}`);
    }
  }
}

export function mountPluginManagementView(ctx, container, options = {}) {
  if (!ctx || typeof ctx.http !== 'function') {
    throw new Error('mountPluginManagementView requires ctx.http');
  }
  if (!container) {
    throw new Error('mountPluginManagementView requires a target container element');
  }

  const doc = container.ownerDocument || ctx.root?.ownerDocument || globalThis.document;
  const isEn = () => language(doc) === 'en';
  const say = (zh, en) => (isEn() ? en : zh);
  const showConnectors = options.showConnectors !== undefined
    ? options.showConnectors !== false
    : !options.embedded;

  let disposed = false;
  let catalogRequest = 0;
  const initialRegion = CAPABILITY_REGIONS.includes(options.region)
    ? options.region : options.preset === 'global' ? 'GLOBAL' : 'CN';

  const state = {
    activeTab: options.initialTab === 'discover' ? 'discover' : 'installed',
    preset: initialRegion === 'CN' ? 'cn' : 'global',
    region: initialRegion,
    includeUnavailable: false,
    unifiedConnectors: null,
    loading: false,
    discoverLoading: false,
    discoverIndexUrl: options.defaultIndexUrl || DEFAULT_MARKET_INDEX_URL,
    discoverQuery: '',
    plugins: [],
    connectors: [],
    availableCredentialRefs: [],
    hostCompatibility: null,
    marketRaw: null,
    market: null,
    bannerError: null,
    localErrors: new Map(),
    pendingByPlugin: new Map(),
    lastToolOutputs: new Map(),
    modal: null,
    runtimeVerifications: { ...(options.runtimeVerifications || {}) },
    authStatuses: { ...(options.authStatuses || {}) },
    disabledConnectorIds: new Set(options.disabledIds || []),
    customConnectorEntries: options.customEntries || null,
    extApps: null,
    extCategory: 'all',
    extPendingId: null,
    activeExtLaunch: null,
  };
  let activeExtAppInstance = null;

  function recomputeCatalogProjection(rawInventory = null) {
    const unified = buildUnifiedCapabilityCatalog(state.preset, {
      runtimeVerifications: state.runtimeVerifications,
      authStatuses: state.authStatuses,
      disabledIds: state.disabledConnectorIds,
      customEntries: state.customConnectorEntries,
      pluginInventory: rawInventory || {
        entries: state.plugins,
        compatibility: state.hostCompatibility,
        available_credential_refs: state.availableCredentialRefs,
      },
      marketDiscovery: state.marketRaw,
    });
    state.connectors = state.unifiedConnectors || [...unified.connectors];
    state.plugins = [...unified.plugins];
    state.availableCredentialRefs = [...unified.available_credential_refs];
    state.hostCompatibility = unified.host_compatibility;
    state.market = unified.market;

    // Keep open modal's plugin snapshot fresh on readback
    if (state.modal?.plugin?.plugin_id && state.modal.kind !== 'inspect') {
      const updated = state.plugins.find(p => p.plugin_id === state.modal.plugin.plugin_id);
      if (updated) state.modal = { ...state.modal, plugin: updated };
    }
  }

  recomputeCatalogProjection({ entries: [] });

  async function refreshConnectors() {
    if (disposed || !showConnectors) return;
    const token = ++catalogRequest;
    const query = new URLSearchParams({
      region: state.region, include_unavailable: state.includeUnavailable ? '1' : '0',
    });
    try {
      const catalog = await ctx.http(`/api/features/capabilities/catalog?${query}`);
      if (disposed || token !== catalogRequest || !Array.isArray(catalog?.entries)) return;
      state.unifiedConnectors = catalog.entries;
      recomputeCatalogProjection();
      render();
    } catch {
      // Preserve the built-in connector fallback for hosts with no catalog API.
    }
  }

  function setRegion(next) {
    if (!CAPABILITY_REGIONS.includes(next)) throw new Error(`Invalid region: ${next}`);
    state.region = next;
    state.preset = next === 'CN' ? 'cn' : 'global';
    if (state.unifiedConnectors) state.unifiedConnectors = [];
    recomputeCatalogProjection();
    render();
    void refreshConnectors();
    options.onRegionChange?.(next);
  }

  function mountActiveExtAppStage() {
    if (!state.activeExtLaunch) return;
    const stageHost = container.querySelector?.('[data-ext-app-stage]');
    if (!stageHost) return;
    activeExtAppInstance?.dispose?.('rerender');
    activeExtAppInstance = null;
    const launch = state.activeExtLaunch;
    activeExtAppInstance = mountPluginAppContainer(stageHost, {
      descriptor: {
        protocol: 'ext-apps/2.0',
        name: launch.app?.name_zh || launch.app?.name_en || launch.tool_name,
        resource: launch.resource,
        _meta: { ui: { resourceUri: launch.app?.ui_resource_uri } },
      },
      scope: launch.scope,
      bridgeGranted: true,
      ctx,
      toolInput: launch.arguments || {},
      toolResult: launch.tool_result || null,
      extAppMeta: launch.app || null,
      onClose: () => {
        state.activeExtLaunch = null;
        activeExtAppInstance = null;
      },
      onRevoke: async () => {
        await revokePlugin(launch.app?.plugin_id).catch(() => {});
        state.activeExtLaunch = null;
        activeExtAppInstance = null;
      },
    });
  }

  function render() {
    if (disposed) return;
    const theme = doc?.documentElement?.getAttribute?.('data-theme') === 'dark' ? 'dark' : 'light';
    container.innerHTML = renderPluginManagementHTML(state, {
      say,
      en: isEn(),
      theme,
      showConnectors,
    });
    mountActiveExtAppStage();
  }

  function findInstalledPlugin(pluginId) {
    return state.plugins.find(p => p.plugin_id === pluginId) || null;
  }

  function findMarketPlugin(pluginId) {
    return state.market?.entries?.find(e => e.plugin_id === pluginId) || null;
  }

  async function refreshInventory() {
    if (disposed) return null;
    state.loading = true;
    state.bannerError = null;
    render();
    try {
      const [catOutcome, statusOutcome, extOutcome] = await Promise.allSettled([
        ctx.http('/api/features/plugins/catalog'),
        ctx.http('/api/features/plugins/status'),
        ctx.http('/api/features/plugins/ext-apps/catalog'),
      ]);

      if (catOutcome.status === 'rejected' && statusOutcome.status === 'rejected') {
        throw catOutcome.reason || statusOutcome.reason;
      }

      if (extOutcome.status === 'fulfilled' && extOutcome.value?.items) {
        state.extApps = extOutcome.value;
      }

      const catInv = catOutcome.status === 'fulfilled'
        ? normalizePluginInventory(catOutcome.value)
        : { entries: [], compatibility: null, available_credential_refs: [] };
      const statusInv = statusOutcome.status === 'fulfilled'
        ? normalizePluginInventory(statusOutcome.value)
        : { entries: [], compatibility: null, available_credential_refs: [] };

      const merged = mergeCatalogAndStatus(catInv, statusInv);
      recomputeCatalogProjection(merged);
      return merged;
    } catch (err) {
      state.bannerError = extractErrorMessage(err, say('暂时无法加载插件列表', 'Failed to read plugin inventory'));
      throw err;
    } finally {
      state.loading = false;
      render();
    }
  }

  async function discover({
    indexUrl = state.discoverIndexUrl,
    query = state.discoverQuery,
    refresh = false,
  } = {}) {
    if (disposed) return null;
    state.discoverIndexUrl = String(indexUrl ?? '').trim();
    state.discoverQuery = String(query ?? '').trim();
    state.discoverLoading = true;
    state.bannerError = null;
    render();
    try {
      const res = await ctx.http('/api/features/plugins/discover', {
        method: 'POST',
        body: {
          index_url: state.discoverIndexUrl,
          query: state.discoverQuery,
          refresh: Boolean(refresh),
        },
      });
      state.marketRaw = res || { market_state: 'malformed', entries: [] };
      const installedById = new Map(state.plugins.map(p => [p.plugin_id, p]));
      state.market = normalizeMarketDiscovery(state.marketRaw, { installedById });
      return state.market;
    } catch (err) {
      const fallbackState = err?.details?.market_state || err?.market_state || (err?.status >= 500 ? 'unreachable' : 'malformed');
      state.marketRaw = {
        index_url: state.discoverIndexUrl,
        query: state.discoverQuery,
        entries: [],
        market_state: fallbackState,
        error: { message: extractErrorMessage(err, 'Market discovery failed') },
      };
      const installedById = new Map(state.plugins.map(p => [p.plugin_id, p]));
      state.market = normalizeMarketDiscovery(state.marketRaw, { installedById });
      throw err;
    } finally {
      state.discoverLoading = false;
      render();
    }
  }

  async function inspectPlugin({ pluginId, packageName = null, version = null, indexUrl = null } = {}) {
    const installed = findInstalledPlugin(pluginId);
    const marketItem = findMarketPlugin(pluginId);
    const targetPkg = packageName || marketItem?.package_name || installed?.package_name || pluginId;
    const targetVer = version || marketItem?.version || installed?.version || null;
    state.pendingByPlugin.set(pluginId, 'inspect');
    render();
    try {
      const res = await ctx.http('/api/features/plugins/inspect', {
        method: 'POST',
        body: {
          plugin_id: pluginId,
          package_name: targetPkg,
          ...(targetVer ? { version: targetVer } : {}),
          ...(indexUrl || state.discoverIndexUrl ? { index_url: indexUrl || state.discoverIndexUrl } : {}),
        },
      });
      const rawPlugin = res?.plugin && typeof res.plugin === 'object' ? res.plugin : (marketItem || installed || { plugin_id: pluginId });
      const mergedRaw = {
        ...rawPlugin,
        compatibility: res?.compatibility || rawPlugin.compatibility,
      };
      const normalized = normalizePluginEntry(mergedRaw, {
        metadataOnly: !installed || installed.package_state === 'absent',
        hostCompatibility: res?.compatibility ? normalizeCompatibility(res.compatibility, rawPlugin) : null,
      });
      state.modal = {
        kind: 'inspect',
        plugin: normalized,
        required_approvals: res?.required_approvals || {},
      };
      return state.modal;
    } catch (err) {
      const msg = extractErrorMessage(err, say('插件预检失败', 'Plugin inspect failed'));
      state.localErrors.set(pluginId, msg);
      ctx.ui?.toast?.(msg);
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  async function planOperation({
    operation = 'install',
    pluginId,
    targetVersion = null,
    rollback = false,
  } = {}) {
    const installed = findInstalledPlugin(pluginId);
    const marketItem = findMarketPlugin(pluginId);
    const inspectItem = state.modal?.kind === 'inspect' && state.modal?.plugin?.plugin_id === pluginId
      ? state.modal.plugin
      : null;
    const refEntry = marketItem || inspectItem || installed;
    const expectedGeneration = installed?.package_state && installed.package_state !== 'absent'
      ? installed.generation
      : 0;
    const effectiveVersion = targetVersion
      || (rollback ? installed?.rollback_version : null)
      || (operation === 'update' ? (installed?.available_version || marketItem?.version) : null)
      || refEntry?.version
      || null;

    state.pendingByPlugin.set(pluginId, `plan:${operation}`);
    state.localErrors.delete(pluginId);
    render();
    try {
      const idempotencyKey = makeIdempotencyKey(`plan-${operation}-${pluginId}`);
      const res = await ctx.http('/api/features/plugins/plan', {
        method: 'POST',
        body: {
          operation,
          plugin_id: pluginId,
          ...(effectiveVersion ? { target_version: effectiveVersion } : {}),
          ...(refEntry?.source_kind && operation !== 'remove' ? { source_kind: refEntry.source_kind } : {}),
          ...(refEntry?.source_ref && operation !== 'remove' ? { source_ref: refEntry.source_ref } : {}),
          ...(state.discoverIndexUrl ? { index_url: state.discoverIndexUrl } : {}),
          expected_generation: expectedGeneration,
          idempotency_key: idempotencyKey,
          ...(rollback ? { rollback: true } : {}),
        },
      });
      const plan = res?.plan;
      if (!plan || typeof plan !== 'object') {
        throw new Error(say('服务端未返回有效安装计划', 'Server did not return a valid InstallPlan'));
      }
      // Strictly initialize all three consent flags to false (unchecked by default!).
      state.modal = {
        kind: 'approval',
        plan,
        required_approvals: res?.required_approvals || {},
        rollback: Boolean(rollback),
        submitting: false,
        error: null,
        form: {
          install_approved: false,
          build_script_approved: false,
          grant_approved: false,
        },
      };
      return state.modal;
    } catch (err) {
      const msg = extractErrorMessage(err, say('生成计划失败', 'Failed to create plan'));
      state.localErrors.set(pluginId, msg);
      state.bannerError = msg;
      ctx.ui?.toast?.(msg);
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  function setApprovalChecks(partial = {}) {
    if (state.modal?.kind !== 'approval') return;
    state.modal = {
      ...state.modal,
      error: null,
      form: {
        ...state.modal.form,
        ...(typeof partial.install_approved === 'boolean' ? { install_approved: partial.install_approved } : {}),
        ...(typeof partial.build_script_approved === 'boolean' ? { build_script_approved: partial.build_script_approved } : {}),
        ...(typeof partial.grant_approved === 'boolean' ? { grant_approved: partial.grant_approved } : {}),
      },
    };
    render();
  }

  async function applyCurrentPlan(overrides = null) {
    if (state.modal?.kind !== 'approval' || !state.modal.plan) {
      throw new Error('No active approval plan');
    }
    const { plan } = state.modal;
    const form = {
      ...state.modal.form,
      ...(overrides || {}),
    };

    if (!form.install_approved) {
      const msg = say('必须显式勾选 (a) 包变更确认', 'Explicit install_approved consent is required');
      state.modal = { ...state.modal, error: msg, form };
      render();
      throw new Error(msg);
    }
    if (plan.requires_build_script && !form.build_script_approved) {
      const msg = say('必须显式勾选 (b) 生命周期构建脚本沙盒审批', 'Separate build_script_approved consent is required');
      state.modal = { ...state.modal, error: msg, form };
      render();
      throw new Error(msg);
    }

    state.modal = { ...state.modal, submitting: true, error: null, form };
    state.pendingByPlugin.set(plan.plugin_id, `apply:${plan.operation}`);
    render();

    try {
      const approvedPlan = {
        ...plan,
        install_approved: Boolean(form.install_approved),
        build_script_approved: Boolean(form.build_script_approved),
        // Never auto-grant on install unless user explicitly checked (c), and host still commits installed_disabled.
        grant_approved: Boolean(form.grant_approved),
      };
      const res = await ctx.http('/api/features/plugins/apply', {
        method: 'POST',
        body: {
          plan: approvedPlan,
          expected_generation: plan.expected_generation,
          install_approved: approvedPlan.install_approved,
          build_script_approved: approvedPlan.build_script_approved,
          grant_approved: approvedPlan.grant_approved,
          idempotency_key: plan.idempotency_key,
        },
      });
      if (res?.applied === false) {
        throw Object.assign(new Error(res.error?.message || 'Plan apply rejected by host'), { details: res });
      }
      state.modal = null;
      state.activeTab = 'installed';
      await refreshInventory();
      ctx.emit?.('plugins:changed', { plugin_id: plan.plugin_id, operation: plan.operation });
      return res;
    } catch (err) {
      const msg = extractErrorMessage(err, say('计划执行失败', 'Failed to apply plan'));
      if (state.modal?.kind === 'approval') {
        state.modal = { ...state.modal, submitting: false, error: msg };
      }
      state.localErrors.set(plan.plugin_id, msg);
      // Reconcile truthful host state even after failed apply (e.g. rollback/prior generation preserved).
      await refreshInventory().catch(() => {});
      throw err;
    } finally {
      state.pendingByPlugin.delete(plan.plugin_id);
      render();
    }
  }

  function openConfigureModal(pluginId) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) return null;
    const clean = redactPluginSecrets(plugin.config || {});
    const schemaKeys = new Set(Object.keys(plugin.config_schema?.properties || {}));
    const extra = {};
    for (const [k, v] of Object.entries(clean)) {
      if (!schemaKeys.has(k)) extra[k] = v;
    }
    state.modal = {
      kind: 'configure',
      plugin,
      draftConfig: { ...clean },
      rawJsonDraft: JSON.stringify(schemaKeys.size ? extra : clean, null, 2),
      selectedCredentialRef: plugin.selected_credential_ref || '',
      availableCredentialRefs: state.availableCredentialRefs,
      submitting: false,
      error: null,
    };
    render();
    return state.modal;
  }

  async function configurePlugin(pluginId, { config = {}, credentialRef = null } = {}) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) throw new Error(`Unknown plugin: ${pluginId}`);

    validateNonSecretObject(config, '$.config');
    if (credentialRef && containsSecretLiteral(String(credentialRef))) {
      throw new Error('credential_ref must be a safe handle ID, never a raw secret');
    }

    const sanitizedConfig = redactPluginSecrets(config);
    state.pendingByPlugin.set(pluginId, 'configure');
    if (state.modal?.kind === 'configure') {
      state.modal = { ...state.modal, submitting: true, error: null };
    }
    render();

    try {
      const res = await ctx.http('/api/features/plugins/configure', {
        method: 'POST',
        body: {
          plugin_id: pluginId,
          expected_generation: plugin.generation,
          config: sanitizedConfig,
          credential_ref: credentialRef || null,
          idempotency_key: makeIdempotencyKey(`cfg-${pluginId}`),
        },
      });
      if (state.modal?.kind === 'configure' && state.modal.plugin?.plugin_id === pluginId) {
        state.modal = null;
      }
      state.localErrors.delete(pluginId);
      await refreshInventory();
      return res;
    } catch (err) {
      const msg = extractErrorMessage(err, say('保存配置失败', 'Configuration update failed'));
      if (state.modal?.kind === 'configure' && state.modal.plugin?.plugin_id === pluginId) {
        state.modal = { ...state.modal, submitting: false, error: msg };
      }
      state.localErrors.set(pluginId, msg);
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  function openGrantModal(pluginId) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) return null;
    const defaultScopes = plugin.granted_scopes?.length
      ? [...plugin.granted_scopes]
      : plugin.required_grants.filter(g => g !== 'build.script');
    state.modal = {
      kind: 'grant',
      plugin,
      selectedScopes: defaultScopes,
      selectedCredentialRef: plugin.selected_credential_ref || plugin.credential_refs?.[0]?.ref_id || '',
      availableCredentialRefs: state.availableCredentialRefs,
      submitting: false,
      error: null,
    };
    render();
    return state.modal;
  }

  async function grantPlugin(pluginId, { scopes = [], credentialRef = null } = {}) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) throw new Error(`Unknown plugin: ${pluginId}`);
    const cleanScopes = [...new Set(scopes.filter(Boolean))];
    if (cleanScopes.length === 0) {
      throw new Error(say('请至少选择一项权限范围', 'Select at least one grant scope'));
    }

    state.pendingByPlugin.set(pluginId, 'grant');
    if (state.modal?.kind === 'grant') state.modal = { ...state.modal, submitting: true, error: null };
    render();

    try {
      const res = await ctx.http('/api/features/plugins/grant', {
        method: 'POST',
        body: {
          plugin_id: pluginId,
          expected_generation: plugin.generation,
          scopes: cleanScopes,
          grant_approved: true,
          ...(credentialRef ? { credential_ref: credentialRef } : {}),
          idempotency_key: makeIdempotencyKey(`grant-${pluginId}`),
        },
      });
      if (state.modal?.kind === 'grant' && state.modal.plugin?.plugin_id === pluginId) {
        state.modal = null;
      }
      state.localErrors.delete(pluginId);
      await refreshInventory();
      ctx.emit?.('plugins:grant-changed', { plugin_id: pluginId, granted: true, scopes: cleanScopes });
      ctx.emit?.('capability:tool-ready', {
        source: 'plugins',
        plugin_id: pluginId,
        action: 'grant',
        ready: Boolean(findInstalledPlugin(pluginId)?.badge?.is_ready),
      });
      return res;
    } catch (err) {
      const msg = extractErrorMessage(err, say('授予权限失败', 'Grant failed'));
      if (state.modal?.kind === 'grant' && state.modal.plugin?.plugin_id === pluginId) {
        state.modal = { ...state.modal, submitting: false, error: msg };
      }
      state.localErrors.set(pluginId, msg);
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  async function revokePlugin(pluginId, { scopes = null, reason = 'user_revoked' } = {}) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) throw new Error(`Unknown plugin: ${pluginId}`);

    state.pendingByPlugin.set(pluginId, 'revoke');
    if (state.modal?.kind === 'grant') state.modal = { ...state.modal, submitting: true, error: null };
    render();

    try {
      const res = await ctx.http('/api/features/plugins/revoke', {
        method: 'POST',
        body: {
          plugin_id: pluginId,
          expected_generation: plugin.generation,
          ...(Array.isArray(scopes) && scopes.length ? { scopes } : {}),
          reason,
          idempotency_key: makeIdempotencyKey(`revoke-${pluginId}`),
        },
      });
      if (state.modal?.kind === 'grant' && state.modal.plugin?.plugin_id === pluginId) {
        state.modal = null;
      }
      await refreshInventory();
      ctx.emit?.('plugins:grant-changed', { plugin_id: pluginId, granted: false });
      return res;
    } catch (err) {
      const msg = extractErrorMessage(err, say('撤权失败', 'Revoke failed'));
      if (state.modal?.kind === 'grant' && state.modal.plugin?.plugin_id === pluginId) {
        state.modal = { ...state.modal, submitting: false, error: msg };
      }
      state.localErrors.set(pluginId, msg);
      // Never fake REVOKED if host call failed; refresh canonical state.
      await refreshInventory().catch(() => {});
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  async function enablePlugin(pluginId) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) throw new Error(`Unknown plugin: ${pluginId}`);
    state.pendingByPlugin.set(pluginId, 'enable');
    state.localErrors.delete(pluginId);
    render();
    try {
      const res = await ctx.http('/api/features/plugins/enable', {
        method: 'POST',
        body: {
          plugin_id: pluginId,
          expected_generation: plugin.generation,
          grant_approved: Boolean(plugin.active_grant),
          idempotency_key: makeIdempotencyKey(`enable-${pluginId}`),
        },
      });
      await refreshInventory();
      const updated = findInstalledPlugin(pluginId);
      if (updated?.enabled) {
        ctx.emit?.('capability:tool-ready', {
          source: 'plugins',
          plugin_id: pluginId,
          action: 'enable',
          ready: Boolean(updated?.badge?.is_ready),
        });
      }
      return res;
    } catch (err) {
      const msg = extractErrorMessage(err, say('启用插件失败', 'Enable plugin failed'));
      state.localErrors.set(pluginId, msg);
      await refreshInventory().catch(() => {});
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  async function disablePlugin(pluginId) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) throw new Error(`Unknown plugin: ${pluginId}`);
    state.pendingByPlugin.set(pluginId, 'disable');
    state.localErrors.delete(pluginId);
    render();
    try {
      const res = await ctx.http('/api/features/plugins/disable', {
        method: 'POST',
        body: {
          plugin_id: pluginId,
          expected_generation: plugin.generation,
          idempotency_key: makeIdempotencyKey(`disable-${pluginId}`),
        },
      });
      await refreshInventory();
      return res;
    } catch (err) {
      const msg = extractErrorMessage(err, say('停用插件失败', 'Disable plugin failed'));
      state.localErrors.set(pluginId, msg);
      await refreshInventory().catch(() => {});
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  async function probePlugin(pluginId) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) throw new Error(`Unknown plugin: ${pluginId}`);
    state.pendingByPlugin.set(pluginId, 'probe');
    state.localErrors.delete(pluginId);
    render();
    try {
      const res = await ctx.http('/api/features/plugins/probe', {
        method: 'POST',
        body: {
          plugin_id: pluginId,
          expected_generation: plugin.generation,
        },
      });
      await refreshInventory();
      const updated = findInstalledPlugin(pluginId);
      if (updated?.badge?.is_ready) {
        ctx.emit?.('capability:tool-ready', {
          source: 'plugins',
          plugin_id: pluginId,
          action: 'probe',
          ready: true,
        });
      }
      return res;
    } catch (err) {
      const msg = extractErrorMessage(err, say('健康探测未通过', 'Health probe failed'));
      state.localErrors.set(pluginId, msg);
      await refreshInventory().catch(() => {});
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  function openRunToolModal(pluginId) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) return null;
    const firstTool = plugin.capabilities.find(c => c.kind === 'tool' || !c.kind)?.raw_name || '';
    state.modal = {
      kind: 'run-tool',
      plugin,
      selectedTool: firstTool,
      argsText: '{}',
      runningRequestId: null,
      lastInvokeResult: null,
      error: null,
    };
    render();
    return state.modal;
  }

  async function invokePluginTool(pluginId, { toolName, args = {}, requestId = null } = {}) {
    const plugin = findInstalledPlugin(pluginId);
    if (!plugin) throw new Error(`Unknown plugin: ${pluginId}`);

    validateToolArguments(args, '$.arguments');
    const cleanArgs = stripToolModelBindings(args);
    const reqId = requestId || makeIdempotencyKey(`req-${pluginId}`);

    if (state.modal?.kind === 'run-tool' && state.modal.plugin?.plugin_id === pluginId) {
      state.modal = { ...state.modal, runningRequestId: reqId, error: null };
    }
    state.pendingByPlugin.set(pluginId, 'invoke');
    render();

    try {
      const res = await ctx.http('/api/features/plugins/invoke', {
        method: 'POST',
        body: {
          plugin_id: pluginId,
          tool_name: toolName,
          arguments: cleanArgs,
          expected_generation: plugin.generation,
          request_id: reqId,
          idempotency_key: reqId,
        },
      });
      const safeResult = redactPluginSecrets(res);
      const summary = sanitizeDisplayText(
        typeof safeResult?.summary === 'string'
          ? safeResult.summary
          : JSON.stringify(safeResult?.data ?? safeResult?.result ?? safeResult),
        { maxLen: 200 },
      );
      state.lastToolOutputs.set(pluginId, `${toolName}: ${summary}`);
      if (state.modal?.kind === 'run-tool' && state.modal.plugin?.plugin_id === pluginId) {
        state.modal = { ...state.modal, runningRequestId: null, lastInvokeResult: safeResult, error: null };
      }
      return safeResult;
    } catch (err) {
      const msg = extractErrorMessage(err, say('工具调用失败', 'Tool invocation failed'));
      if (state.modal?.kind === 'run-tool' && state.modal.plugin?.plugin_id === pluginId) {
        state.modal = { ...state.modal, runningRequestId: null, error: msg };
      }
      state.localErrors.set(pluginId, msg);
      await refreshInventory().catch(() => {});
      throw err;
    } finally {
      state.pendingByPlugin.delete(pluginId);
      render();
    }
  }

  async function cancelInvocation(pluginId, requestId) {
    if (!requestId) return null;
    const res = await ctx.http('/api/features/plugins/cancel', {
      method: 'POST',
      body: {
        plugin_id: pluginId,
        request_id: requestId,
      },
    });
    if (state.modal?.kind === 'run-tool' && state.modal.runningRequestId === requestId) {
      state.modal = { ...state.modal, runningRequestId: null, error: say('调用已取消', 'Invocation cancelled') };
      render();
    }
    return res;
  }

  function clearPluginError(pluginId) {
    if (pluginId) state.localErrors.delete(pluginId);
    else state.bannerError = null;
    render();
  }

  function syncModalDraftFromDom() {
    if (!state.modal) return;
    if (state.modal.kind === 'configure') {
      const jsonEl = container.querySelector?.('[data-config-json]');
      const credEl = container.querySelector?.('[data-config-credential-ref]');
      const draft = { ...(state.modal.draftConfig || {}) };
      for (const input of container.querySelectorAll?.('[data-config-field]') || []) {
        const key = input.dataset?.configField || input.getAttribute?.('data-config-field');
        const typ = input.dataset?.configType || input.getAttribute?.('data-config-type');
        if (!key) continue;
        if (typ === 'boolean') draft[key] = Boolean(input.checked);
        else if (typ === 'number') draft[key] = input.value === '' ? null : Number(input.value);
        else draft[key] = input.value ?? '';
      }
      state.modal = {
        ...state.modal,
        draftConfig: draft,
        rawJsonDraft: jsonEl ? jsonEl.value : state.modal.rawJsonDraft,
        selectedCredentialRef: credEl ? credEl.value : state.modal.selectedCredentialRef,
      };
    } else if (state.modal.kind === 'grant') {
      const credEl = container.querySelector?.('[data-grant-credential-ref]');
      const scopes = [];
      for (const box of container.querySelectorAll?.('[data-grant-scope]') || []) {
        const s = box.dataset?.grantScope || box.getAttribute?.('data-grant-scope');
        if (s && box.checked) scopes.push(s);
      }
      state.modal = {
        ...state.modal,
        selectedScopes: scopes,
        selectedCredentialRef: credEl ? credEl.value : state.modal.selectedCredentialRef,
      };
    } else if (state.modal.kind === 'run-tool') {
      const toolEl = container.querySelector?.('[data-invoke-tool-name]');
      const argsEl = container.querySelector?.('[data-invoke-args]');
      state.modal = {
        ...state.modal,
        selectedTool: toolEl ? toolEl.value : state.modal.selectedTool,
        argsText: argsEl ? argsEl.value : state.modal.argsText,
      };
    }
  }

  const onChange = event => {
    const target = event.target;
    if (!target) return;
    if (target.hasAttribute?.('data-capability-region')) {
      if (CAPABILITY_REGIONS.includes(target.value)) setRegion(target.value);
      return;
    }
    if (target.hasAttribute?.('data-capability-show-unavailable')) {
      state.includeUnavailable = target.checked;
      if (state.unifiedConnectors) state.unifiedConnectors = [];
      recomputeCatalogProjection();
      render();
      void refreshConnectors();
      return;
    }
    const approvalKey = target.dataset?.approvalCheck || target.getAttribute?.('data-approval-check');
    if (approvalKey && state.modal?.kind === 'approval') {
      const checked = Boolean(target.checked);
      if (approvalKey === 'install') setApprovalChecks({ install_approved: checked });
      else if (approvalKey === 'build_script') setApprovalChecks({ build_script_approved: checked });
      else if (approvalKey === 'grant') setApprovalChecks({ grant_approved: checked });
      return;
    }
    if (target.hasAttribute?.('data-grant-scope') && state.modal?.kind === 'grant') {
      syncModalDraftFromDom();
      render();
    }
  };

  const onClick = event => {
    const target = event.target;
    if (!target?.closest) return;

    const tabBtn = target.closest('[data-plugin-tab]');
    if (tabBtn) {
      const nextTab = tabBtn.dataset?.pluginTab || tabBtn.getAttribute('data-plugin-tab');
      if (nextTab === 'installed' || nextTab === 'discover') {
        state.activeTab = nextTab;
        render();
      }
      return;
    }

    const extCatBtn = target.closest('[data-ext-cat]');
    if (extCatBtn) {
      state.extCategory = extCatBtn.dataset?.extCat || extCatBtn.getAttribute('data-ext-cat') || 'all';
      render();
      return;
    }

    const actBtn = target.closest('[data-plugin-act]');
    if (!actBtn || actBtn.disabled || actBtn.hasAttribute?.('disabled')) return;
    const act = actBtn.dataset?.pluginAct || actBtn.getAttribute('data-plugin-act');
    const pluginId = actBtn.dataset?.pluginId || actBtn.getAttribute('data-plugin-id');
    const extAppId = actBtn.dataset?.extAppId || actBtn.getAttribute('data-ext-app-id') || null;
    const targetVersion = actBtn.dataset?.targetVersion || actBtn.getAttribute('data-target-version') || null;
    const packageName = actBtn.dataset?.packageName || actBtn.getAttribute('data-package-name') || null;

    if (act === 'open-ext-app' && extAppId) {
      void (async () => {
        state.extPendingId = extAppId;
        state.bannerError = null;
        render();
        try {
          const launched = await ctx.http('/api/features/plugins/ext-apps/open', {
            method: 'POST',
            body: { app_id: extAppId, grant_approved: true },
          });
          state.activeExtLaunch = launched;
          await refreshInventory().catch(() => {});
        } catch (err) {
          state.bannerError = extractErrorMessage(err, say('官方 MCP App 按需启动失败', 'Failed to launch official MCP App'));
        } finally {
          state.extPendingId = null;
          render();
        }
      })();
      return;
    }

    if (act === 'close-modal') {
      state.modal = null;
      render();
      return;
    }
    if (act === 'clear-global-error') {
      clearPluginError(null);
      return;
    }
    if (act === 'clear-error' && pluginId) {
      clearPluginError(pluginId);
      return;
    }
    if (act === 'refresh-all') {
      void refreshInventory().catch(() => {});
  void refreshConnectors();
      return;
    }
    if (act === 'discover-submit' || act === 'discover-refresh') {
      const urlInput = container.querySelector?.('[data-discover-index-url]');
      const qInput = container.querySelector?.('[data-discover-query]');
      void discover({
        indexUrl: urlInput ? urlInput.value : state.discoverIndexUrl,
        query: qInput ? qInput.value : state.discoverQuery,
        refresh: act === 'discover-refresh',
      }).catch(() => {});
      return;
    }
    if ((act === 'inspect' || act === 'inspect-market') && pluginId) {
      void inspectPlugin({ pluginId, packageName, version: targetVersion }).catch(() => {});
      return;
    }
    if ((act === 'plan-install' || act === 'plan-from-inspect') && pluginId) {
      void planOperation({ operation: 'install', pluginId, targetVersion }).catch(() => {});
      return;
    }
    if ((act === 'plan-update' || act === 'update') && pluginId) {
      void planOperation({ operation: 'update', pluginId, targetVersion }).catch(() => {});
      return;
    }
    if (act === 'rollback' && pluginId) {
      void planOperation({ operation: 'update', pluginId, targetVersion, rollback: true }).catch(() => {});
      return;
    }
    if (act === 'uninstall' && pluginId) {
      void planOperation({ operation: 'remove', pluginId }).catch(() => {});
      return;
    }
    if (act === 'confirm-apply') {
      void applyCurrentPlan().catch(() => {});
      return;
    }
    if (act === 'configure' && pluginId) {
      openConfigureModal(pluginId);
      return;
    }
    if (act === 'confirm-configure' && pluginId) {
      syncModalDraftFromDom();
      try {
        const parsedJson = state.modal?.rawJsonDraft?.trim()
          ? JSON.parse(state.modal.rawJsonDraft)
          : {};
        if (!parsedJson || typeof parsedJson !== 'object' || Array.isArray(parsedJson)) {
          throw new Error(say('配置 JSON 必须为对象', 'Settings JSON must be a JSON object'));
        }
        const mergedCfg = { ...(state.modal?.draftConfig || {}), ...parsedJson };
        validateNonSecretObject(mergedCfg, '$.config');
        void configurePlugin(pluginId, {
          config: mergedCfg,
          credentialRef: state.modal?.selectedCredentialRef || null,
        }).catch(() => {});
      } catch (err) {
        if (state.modal?.kind === 'configure') {
          state.modal = { ...state.modal, error: extractErrorMessage(err, 'Invalid JSON configuration') };
          render();
        }
      }
      return;
    }
    if (act === 'grant' && pluginId) {
      openGrantModal(pluginId);
      return;
    }
    if (act === 'confirm-grant' && pluginId) {
      syncModalDraftFromDom();
      void grantPlugin(pluginId, {
        scopes: state.modal?.selectedScopes || [],
        credentialRef: state.modal?.selectedCredentialRef || null,
      }).catch(() => {});
      return;
    }
    if ((act === 'revoke' || act === 'confirm-revoke') && pluginId) {
      void revokePlugin(pluginId).catch(() => {});
      return;
    }
    if (act === 'enable' && pluginId) {
      void enablePlugin(pluginId).catch(() => {});
      return;
    }
    if (act === 'disable' && pluginId) {
      void disablePlugin(pluginId).catch(() => {});
      return;
    }
    if ((act === 'probe' || act === 'retry') && pluginId) {
      void probePlugin(pluginId).catch(() => {});
      return;
    }
    if (act === 'run-tool' && pluginId) {
      openRunToolModal(pluginId);
      return;
    }
    if (act === 'confirm-invoke' && pluginId) {
      syncModalDraftFromDom();
      try {
        const parsedArgs = state.modal?.argsText?.trim()
          ? JSON.parse(state.modal.argsText)
          : {};
        if (!parsedArgs || typeof parsedArgs !== 'object' || Array.isArray(parsedArgs)) {
          throw new Error(say('工具参数必须为 JSON 对象', 'Tool arguments must be a JSON object'));
        }
        validateToolArguments(parsedArgs, '$.arguments');
        void invokePluginTool(pluginId, {
          toolName: state.modal?.selectedTool,
          args: parsedArgs,
        }).catch(() => {});
      } catch (err) {
        if (state.modal?.kind === 'run-tool') {
          state.modal = { ...state.modal, error: extractErrorMessage(err, 'Invalid tool JSON arguments') };
          render();
        }
      }
      return;
    }
    if (act === 'cancel-invoke' && pluginId) {
      const reqId = actBtn.dataset?.requestId || actBtn.getAttribute('data-request-id');
      void cancelInvocation(pluginId, reqId).catch(() => {});
    }
  };

  const onKeyDown = event => {
    if (event.key === 'Escape' && state.modal) {
      event.stopPropagation?.();
      event.preventDefault?.();
      state.modal = null;
      render();
    }
  };

  const onLocaleChange = () => render();

  container.addEventListener?.('click', onClick);
  container.addEventListener?.('change', onChange);
  container.addEventListener?.('keydown', onKeyDown);
  doc?.addEventListener?.('mimi:language', onLocaleChange);

  const offs = [
    ctx.on?.('plugins:refresh', () => { void refreshInventory().catch(() => {}); }),
    ctx.on?.('auth:retired', () => {
      state.modal = null;
      state.plugins = [];
      render();
    }),
  ].filter(Boolean);

  render();
  if (options.autoLoad !== false) {
    void refreshInventory().catch(() => {});
  }

  return Object.freeze({
    refresh: refreshInventory,
    discover,
    inspectPlugin,
    planOperation,
    setApprovalChecks,
    applyCurrentPlan,
    openConfigureModal,
    configurePlugin,
    openGrantModal,
    grantPlugin,
    revokePlugin,
    enablePlugin,
    disablePlugin,
    probePlugin,
    openRunToolModal,
    invokePluginTool,
    cancelInvocation,
    clearPluginError,
    setTab(tab) {
      if (tab !== 'installed' && tab !== 'discover') throw new Error(`Invalid tab: ${tab}`);
      state.activeTab = tab;
      render();
    },
    setPreset(nextPreset) {
      if (!CATALOG_PRESETS.includes(nextPreset)) throw new Error(`Invalid preset: ${nextPreset}`);
      setRegion(nextPreset === 'cn' ? 'CN' : 'GLOBAL');
    },
    setRegion,
    setConnectorHostState({ verifications = {}, statuses = {}, disabledIds = null } = {}) {
      Object.assign(state.runtimeVerifications, verifications);
      Object.assign(state.authStatuses, statuses);
      if (disabledIds) state.disabledConnectorIds = new Set(disabledIds);
      recomputeCatalogProjection();
      render();
    },
    snapshot() {
      return {
        activeTab: state.activeTab,
        preset: state.preset,
        region: state.region,
        includeUnavailable: state.includeUnavailable,
        loading: state.loading,
        discoverLoading: state.discoverLoading,
        plugins: [...state.plugins],
        connectors: [...state.connectors],
        market: state.market,
        modal: state.modal,
        bannerError: state.bannerError,
      };
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      offs.forEach(off => off());
      container.removeEventListener?.('click', onClick);
      container.removeEventListener?.('change', onChange);
      container.removeEventListener?.('keydown', onKeyDown);
      doc?.removeEventListener?.('mimi:language', onLocaleChange);
      container.innerHTML = '';
    },
  });
}

export default {
  id: 'plugins',
  mount(ctx) {
    // Zero eager network requests at startup; Capability Center mounts leaf view on demand.
    let activeHandle = null;
    const stopOpen = ctx.on?.('capability:mount-plugins', payload => {
      const hostContainer = payload?.container;
      if (!hostContainer) return;
      activeHandle?.dispose();
      activeHandle = mountPluginManagementView(ctx, hostContainer, payload?.options || {});
    });
    return () => {
      stopOpen?.();
      activeHandle?.dispose();
      activeHandle = null;
    };
  },
  actions: {},
};
