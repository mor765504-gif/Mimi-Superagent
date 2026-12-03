// SEAM-04: Dual-Preset Capability Catalog, Honesty Engine & Auth Coordination.
// Mirrors deploy/mimi_cli/capabilities.py and adapters/ui26_connections.py invariants:
// 1. Only two directory presets ('cn' and 'global'); entries declare 'cn', 'global', or 'both'.
// 2. Domestic ('cn') prioritizes mature Tencent services ahead of selectable alternatives.
// 3. Unverified or disabled providers NEVER resolve to 'READY'.
// 4. Shared auth merges ONLY for officially supported providers ('google': gmail + calendar)
//    while preserving independent per-consumer receipts and manual fallback URLs.

import { resolveIcon } from '../icons/resolve.js';

export const CATALOG_PRESETS = Object.freeze(['cn', 'global']);
export const ENTRY_PRESETS = Object.freeze(['cn', 'global', 'both']);
export const AUTH_MODES = Object.freeze([
  'oauth', 'api_key', 'browser_handoff', 'native_cli', 'manual', 'native_app', 'none',
]);
export const AVAILABILITY_STATES = Object.freeze([
  'UNVERIFIED', 'AUTH_REQUIRED', 'READY', 'DISABLED',
]);
export const CONNECTION_STATES = Object.freeze([
  'UNCONFIGURED', 'AUTH_REQUIRED', 'AUTHORIZED', 'EXPIRED', 'REVOKED', 'ERROR', 'DISABLED',
]);

export const OFFICIAL_SHARED_AUTH_PROVIDERS = Object.freeze({
  google: Object.freeze(['gmail', 'calendar']),
});

export const MANUAL_FALLBACK_URLS = Object.freeze({
  wecom: 'mimi://settings/connections/wecom',
  tencent_docs: 'mimi://settings/connections/tencent_docs',
  tencent_cos: 'mimi://settings/connections/tencent_cos',
  tencent_maps: 'mimi://settings/connections/tencent_maps',
  bilibili: 'mimi://settings/connections/bilibili',
  feishu: 'mimi://settings/connections/feishu',
  gmail: 'mimi://settings/connections/google',
  calendar: 'mimi://settings/connections/google',
  github: 'mimi://settings/connections/github',
  youtube: 'mimi://settings/connections/youtube',
  google_maps: 'mimi://settings/connections/google_maps',
  zotero: 'mimi://settings/connections/zotero',
  web_search: 'mimi://settings/connections/web_search',
});

const TENCENT_IDS = new Set(['wecom', 'tencent_docs', 'tencent_cos', 'tencent_maps']);

export const DEFAULT_CAPABILITY_CATALOG = Object.freeze([
  // Domestic ('cn'): Tencent mature offerings prioritized first, alternatives retained.
  Object.freeze({
    id: 'wecom',
    name: 'WeCom (Tencent)',
    name_zh: '企业微信（腾讯）',
    category: 'messaging',
    preset: 'cn',
    official_mcp_verified: false,
    priority_rank: 1,
    alternatives: Object.freeze(['feishu']),
    auth_mode: 'native_cli',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'tencent_docs',
    name: 'Tencent Docs',
    name_zh: '腾讯文档',
    category: 'docs',
    preset: 'cn',
    official_mcp_verified: false,
    priority_rank: 2,
    alternatives: Object.freeze(['feishu']),
    auth_mode: 'oauth',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'tencent_cos',
    name: 'Tencent COS',
    name_zh: '腾讯云对象存储',
    category: 'storage',
    preset: 'cn',
    official_mcp_verified: false,
    priority_rank: 3,
    alternatives: Object.freeze([]),
    auth_mode: 'api_key',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'bilibili',
    name: 'Bilibili',
    name_zh: '哔哩哔哩',
    category: 'media',
    preset: 'cn',
    official_mcp_verified: false,
    priority_rank: 4,
    alternatives: Object.freeze(['youtube']),
    auth_mode: 'browser_handoff',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'tencent_maps',
    name: 'Tencent Maps',
    name_zh: '腾讯地图',
    category: 'maps',
    preset: 'cn',
    official_mcp_verified: false,
    priority_rank: 7,
    alternatives: Object.freeze(['google_maps']),
    auth_mode: 'api_key',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'feishu',
    name: 'Feishu / Lark',
    name_zh: '飞书 / Lark',
    category: 'messaging',
    preset: 'cn',
    official_mcp_verified: false,
    priority_rank: 10,
    alternatives: Object.freeze(['wecom', 'tencent_docs']),
    auth_mode: 'oauth',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  // International ('global')
  Object.freeze({
    id: 'gmail',
    name: 'Gmail',
    name_zh: 'Gmail 邮箱',
    category: 'mail',
    preset: 'global',
    official_mcp_verified: false,
    priority_rank: 1,
    alternatives: Object.freeze(['wecom']),
    auth_mode: 'oauth',
    shared_auth_provider: 'google',
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'calendar',
    name: 'Google Calendar',
    name_zh: 'Google 日历',
    category: 'calendar',
    preset: 'global',
    official_mcp_verified: false,
    priority_rank: 2,
    alternatives: Object.freeze([]),
    auth_mode: 'oauth',
    shared_auth_provider: 'google',
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'github',
    name: 'GitHub',
    name_zh: 'GitHub',
    category: 'code',
    preset: 'global',
    official_mcp_verified: false,
    priority_rank: 3,
    alternatives: Object.freeze([]),
    auth_mode: 'oauth',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'youtube',
    name: 'YouTube',
    name_zh: 'YouTube',
    category: 'media',
    preset: 'global',
    official_mcp_verified: false,
    priority_rank: 4,
    alternatives: Object.freeze(['bilibili']),
    auth_mode: 'api_key',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'google_maps',
    name: 'Google Maps',
    name_zh: 'Google 地图',
    category: 'maps',
    preset: 'global',
    official_mcp_verified: false,
    priority_rank: 7,
    alternatives: Object.freeze(['tencent_maps']),
    auth_mode: 'api_key',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  // Shared across both ('both')
  Object.freeze({
    id: 'zotero',
    name: 'Zotero',
    name_zh: 'Zotero 文献库',
    category: 'research',
    preset: 'both',
    official_mcp_verified: false,
    priority_rank: 5,
    alternatives: Object.freeze([]),
    auth_mode: 'manual',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
  Object.freeze({
    id: 'web_search',
    name: 'Web Search',
    name_zh: '网页搜索',
    category: 'search',
    preset: 'both',
    official_mcp_verified: false,
    priority_rank: 6,
    alternatives: Object.freeze([]),
    auth_mode: 'api_key',
    shared_auth_provider: null,
    enabled: true,
    availability: 'UNVERIFIED',
  }),
]);

export function resolveProviderAvailability({ enabled, official_mcp_verified, auth_state }) {
  if (!enabled) return 'DISABLED';
  if (official_mcp_verified !== true) return 'UNVERIFIED';
  if (auth_state !== 'AUTHORIZED') return 'AUTH_REQUIRED';
  return 'READY';
}

export function queryConnectionStatus(
  providerId,
  {
    authStatuses = {},
    disabled = false,
    sharedAuthProvider = null,
    manualFallbackUrl = null,
  } = {},
) {
  const fallback = manualFallbackUrl || MANUAL_FALLBACK_URLS[providerId] || `mimi://settings/connections/${providerId}`;
  const own = authStatuses && typeof authStatuses[providerId] === 'object' ? authStatuses[providerId] : {};
  let receiptRef = typeof own.receipt_ref === 'string' && own.receipt_ref.trim() ? own.receipt_ref : null;
  const lastVerifiedAt = own.last_verified_at ?? null;

  if (disabled) {
    return {
      provider_id: providerId,
      state: 'DISABLED',
      receipt_ref: receiptRef,
      manual_fallback_url: fallback,
      last_verified_at: lastVerifiedAt,
    };
  }

  let state = CONNECTION_STATES.includes(own.state) ? own.state : 'UNCONFIGURED';

  // Official-only shared auth merge: never merge non-official providers, always keep distinct receipts.
  const allowedShared = sharedAuthProvider && OFFICIAL_SHARED_AUTH_PROVIDERS[sharedAuthProvider];
  if (
    (state === 'UNCONFIGURED' || state === 'AUTH_REQUIRED') &&
    Array.isArray(allowedShared) &&
    allowedShared.includes(providerId)
  ) {
    const upstream = authStatuses[sharedAuthProvider];
    if (upstream && upstream.official_shared_auth === true) {
      if (['AUTHORIZED', 'EXPIRED', 'REVOKED'].includes(upstream.state)) {
        state = upstream.state;
        if (!receiptRef && typeof upstream.receipt_ref === 'string' && upstream.receipt_ref.trim()) {
          receiptRef = `${providerId}:${upstream.receipt_ref}`;
        }
      }
    }
  }

  return {
    provider_id: providerId,
    state,
    receipt_ref: receiptRef,
    manual_fallback_url: own.manual_fallback_url || fallback,
    last_verified_at: lastVerifiedAt,
    reason: own.reason || null,
  };
}

export function buildCapabilityCatalog(
  preset,
  {
    runtimeVerifications = {},
    authStatuses = {},
    disabledIds = new Set(),
    customEntries = null,
  } = {},
) {
  if (!CATALOG_PRESETS.includes(preset)) {
    throw new Error(`Invalid catalog preset: ${preset}`);
  }
  const disabledSet = disabledIds instanceof Set ? disabledIds : new Set(disabledIds || []);
  const sourceEntries = Array.isArray(customEntries) ? customEntries : DEFAULT_CAPABILITY_CATALOG;
  const out = [];

  for (const raw of sourceEntries) {
    if (!raw || typeof raw !== 'object' || typeof raw.id !== 'string' || !raw.id.trim()) continue;
    const entryPreset = ENTRY_PRESETS.includes(raw.preset) ? raw.preset : 'both';
    if (entryPreset !== preset && entryPreset !== 'both') continue;

    const id = raw.id.trim();
    const enabled = raw.enabled !== false && !disabledSet.has(id);
    // Static catalog cannot self-verify: runtime verification must be explicitly true.
    const verified = typeof runtimeVerifications[id] === 'boolean'
      ? runtimeVerifications[id]
      : (Array.isArray(customEntries) ? raw.official_mcp_verified === true : false);

    const conn = queryConnectionStatus(id, {
      authStatuses,
      disabled: !enabled,
      sharedAuthProvider: raw.shared_auth_provider || null,
      manualFallbackUrl: raw.manual_fallback_url || null,
    });

    const availability = resolveProviderAvailability({
      enabled,
      official_mcp_verified: verified,
      auth_state: conn.state,
    });

    // Hard honesty invariant guard: never allow unverified or disabled to become READY.
    if ((!verified || !enabled) && availability === 'READY') {
      throw new Error(`Honesty invariant violation for provider: ${id}`);
    }

    const defaultMatch = DEFAULT_CAPABILITY_CATALOG.find(d => d.id === id);
    const name = String(raw.name || defaultMatch?.name || id);
    const category = String(raw.category || defaultMatch?.category || 'general');
    const icon = resolveIcon({
      id,
      name,
      category,
      kind: 'capability',
      mcp_icons: raw.mcp_icons,
      cached_favicon_url: raw.cached_favicon_url,
      domain: raw.domain,
    });
    out.push({
      id,
      name,
      name_zh: String(raw.name_zh || defaultMatch?.name_zh || raw.name || id),
      category,
      preset: entryPreset,
      official_mcp_verified: verified,
      priority_rank: Number.isInteger(raw.priority_rank) ? raw.priority_rank : 99,
      alternatives: Array.isArray(raw.alternatives) ? [...raw.alternatives] : [],
      auth_mode: AUTH_MODES.includes(raw.auth_mode) ? raw.auth_mode : 'manual',
      shared_auth_provider: raw.shared_auth_provider || null,
      enabled,
      availability,
      tencent_prioritized: preset === 'cn' && TENCENT_IDS.has(id),
      connection: conn,
      mcp_icons: raw.mcp_icons || null,
      cached_favicon_url: raw.cached_favicon_url || null,
      domain: raw.domain || null,
      icon,
    });
  }

  out.sort((a, b) => (a.priority_rank - b.priority_rank) || a.id.localeCompare(b.id));
  return out;
}

export function buildAuthQueue(allEntriesById, selectedIds, authRequiredIds, authStatuses = {}, disabledIds = new Set()) {
  const orderedIds = [...new Set([...(authRequiredIds || []), ...(selectedIds || [])])];
  const queue = [];
  for (const id of orderedIds) {
    const base = allEntriesById.get(id) || DEFAULT_CAPABILITY_CATALOG.find(e => e.id === id);
    if (!base) continue;
    const disabled = disabledIds.has(id) || base.enabled === false;
    const conn = queryConnectionStatus(id, {
      authStatuses,
      disabled,
      sharedAuthProvider: base.shared_auth_provider || null,
    });
    const verified = base.official_mcp_verified === true;
    const availability = resolveProviderAvailability({
      enabled: !disabled,
      official_mcp_verified: verified,
      auth_state: conn.state,
    });
    const sharedGroup = base.shared_auth_provider &&
      OFFICIAL_SHARED_AUTH_PROVIDERS[base.shared_auth_provider]?.includes(id)
      ? base.shared_auth_provider
      : null;

    queue.push({
      id,
      name: base.name,
      name_zh: base.name_zh || base.name,
      category: base.category || 'general',
      auth_mode: base.auth_mode,
      official_mcp_verified: verified,
      availability,
      state: conn.state,
      receipt_ref: conn.receipt_ref,
      manual_fallback_url: conn.manual_fallback_url,
      reason: conn.reason,
      shared_auth_provider: sharedGroup,
      icon: base.icon || resolveIcon({
        id,
        name: base.name,
        category: base.category || 'general',
        kind: 'capability',
        mcp_icons: base.mcp_icons,
        cached_favicon_url: base.cached_favicon_url,
        domain: base.domain,
      }),
    });
  }
  return queue;
}

// --- NS01: Canonical Native Service Provenance, Channel Separation & Orthogonal State ---

export const SERVICE_PROVENANCES = Object.freeze([
  'official_mcp', 'official_sdk', 'community_mcp', 'unverified_candidate', 'excluded',
]);
const ATTRIBUTION_BY_PROVENANCE = Object.freeze({
  official_mcp: 'official_first_party',
  official_sdk: 'official_sdk_wrapped',
  community_mcp: 'community_unofficial',
  unverified_candidate: 'unverified_candidate',
  excluded: 'excluded',
});
export const SERVICE_TIERS = Object.freeze(['A', 'B', 'C', 'D', 'E', 'EXCLUDED']);
export const CHANNEL_ROLES = Object.freeze([
  'channel_only', 'native_channel', 'api_consumer_channel', 'optional_org_channel_and_service',
]);

export const CHANNEL_ONLY_IDS = Object.freeze([
  'wechat', 'qq', 'telegram', 'whatsapp', 'line', 'discord',
]);
export const ORG_CHANNEL_SERVICE_IDS = Object.freeze([
  'wecom', 'feishu', 'dingtalk', 'slack', 'microsoft_teams', 'google_chat',
]);
export const EXCLUDED_PRIVATE_SOCIAL_IDS = Object.freeze(['qzone', 'tantan', 'momo']);
export const EXCLUDED_FINANCIAL_TRADING_IDS = Object.freeze([
  'icbc', 'icbc_hq', 'icbc_sz_life', 'icbc_asia',
  'cmb', 'cmb_life', 'alipay_personal_finance',
  'xiaoyuan_anxinfu', 'tencent_licaotong', 'cqrcb',
]);

export const DISCOVERY_STATES = Object.freeze([
  'CANDIDATE', 'CATALOGED', 'TOOLS_DISCOVERED', 'EXCLUDED',
]);
export const AUTH_STATES = Object.freeze([
  'UNCONFIGURED', 'WAIT_AUTH', 'AUTH_REQUIRED', 'AUTHORIZED', 'EXPIRED', 'REVOKED', 'NOT_REQUIRED', 'DENIED',
]);
export const PROBE_STATES = Object.freeze([
  'NOT_PROBED', 'PROBED_OK', 'PROBE_FAILED', 'UNSUPPORTED',
]);
export const READBACK_STATES = Object.freeze([
  'NOT_VERIFIED', 'READBACK_OK', 'READBACK_FAILED', 'STALE',
]);

const CHANNEL_ONLY_SET = new Set(CHANNEL_ONLY_IDS);
const HARD_EXCLUDED_SET = new Set([
  ...EXCLUDED_PRIVATE_SOCIAL_IDS,
  ...EXCLUDED_FINANCIAL_TRADING_IDS,
]);

export function isChannelOnlyService(serviceId) {
  return CHANNEL_ONLY_SET.has(String(serviceId || '').trim());
}

export function isExcludedService(serviceId) {
  const id = String(serviceId || '').trim();
  return HARD_EXCLUDED_SET.has(id) || CHANNEL_ONLY_SET.has(id);
}

export function resolveOrthogonalServiceReadiness({
  enabled = true,
  excluded = false,
  channel_only = false,
  provenance = 'unverified_candidate',
  execution_boundary = 'standard_mcp',
  official_mcp_verified = false,
  auth_state = 'UNCONFIGURED',
  probe_state = 'NOT_PROBED',
  readback_state = 'NOT_VERIFIED',
} = {}) {
  if (excluded || channel_only || provenance === 'excluded') return 'EXCLUDED';
  if (!enabled) return 'DISABLED';
  if (execution_boundary !== 'standard_mcp' || provenance === 'unverified_candidate') return 'UNVERIFIED';
  if (probe_state !== 'PROBED_OK' || readback_state !== 'READBACK_OK') return 'UNVERIFIED';
  if (provenance === 'official_mcp' && official_mcp_verified !== true) return 'UNVERIFIED';
  if (auth_state !== 'AUTHORIZED' && auth_state !== 'NOT_REQUIRED') return 'AUTH_REQUIRED';
  return 'READY';
}

export function validateNativeServiceRecord(record) {
  if (!record || typeof record !== 'object' || typeof record.service_id !== 'string' || !record.service_id.trim()) {
    throw new Error('native_service_record_invalid');
  }
  const id = record.service_id.trim();
  if (!SERVICE_PROVENANCES.includes(record.provenance)) throw new Error(`invalid_service_provenance:${id}`);
  const tier = SERVICE_TIERS.includes(record.tier) ? record.tier : null;
  if (!tier) throw new Error(`invalid_service_tier:${id}`);
  const claimsOfficial = record.provenance === 'official_mcp' || record.provenance === 'official_sdk';
  const provenance = tier === 'E' && claimsOfficial ? 'unverified_candidate' : record.provenance;
  const executionBoundary = record.execution_boundary ?? 'standard_mcp';
  const channelOnly = record.channel_only === true || isChannelOnlyService(id);
  const excluded = record.excluded === true || isExcludedService(id) || provenance === 'excluded';
  const state = record.states ?? record;
  const discovery_state = DISCOVERY_STATES.includes(state.discovery_state)
    ? state.discovery_state
    : (excluded ? 'EXCLUDED' : 'CANDIDATE');
  const auth_state = AUTH_STATES.includes(state.auth_state)
    ? state.auth_state
    : (excluded ? 'DENIED' : 'UNCONFIGURED');
  const probe_state = PROBE_STATES.includes(state.probe_state)
    ? state.probe_state
    : (excluded ? 'UNSUPPORTED' : 'NOT_PROBED');
  const readback_state = READBACK_STATES.includes(state.readback_state)
    ? state.readback_state
    : 'NOT_VERIFIED';
  const officialMcpVerified = provenance === 'official_mcp'
    && executionBoundary === 'standard_mcp' && state.official_mcp_verified === true;

  const availability = resolveOrthogonalServiceReadiness({
    enabled: state.enabled !== false && !excluded,
    excluded,
    channel_only: channelOnly,
    provenance,
    execution_boundary: executionBoundary,
    official_mcp_verified: officialMcpVerified,
    auth_state,
    probe_state,
    readback_state,
  });

  if (availability === 'READY' && (excluded || channelOnly || probe_state !== 'PROBED_OK' || readback_state !== 'READBACK_OK')) {
    throw new Error(`honesty_invariant_violation:${id}`);
  }

  return {
    ...record,
    ...(record.states && { states: { ...state, official_mcp_verified: officialMcpVerified } }),
    service_id: id,
    tier,
    provenance,
    attribution_tier: ATTRIBUTION_BY_PROVENANCE[provenance],
    is_official: provenance === 'official_mcp' || provenance === 'official_sdk',
    official_mcp_verified: officialMcpVerified,
    official_owner: record.official_owner ?? null,
    license_spdx: record.license_spdx ?? null,
    commercial_terms_url: record.commercial_terms_url ?? null,
    commercial_approval_required: record.commercial_approval_required ?? null,
    supported_regions: record.supported_regions ?? [],
    blocked_regions: record.blocked_regions ?? [],
    account_eligibility: record.account_eligibility ?? [],
    execution_boundary: executionBoundary,
    channel_only: channelOnly,
    excluded,
    discovery_state,
    auth_state,
    probe_state,
    readback_state,
    availability,
  };
}

export function buildNativeServiceCatalogView(records, { includeExcluded = true } = {}) {
  const out = [];
  for (const raw of records || []) {
    const normalized = validateNativeServiceRecord(raw);
    if (!includeExcluded && normalized.excluded) continue;
    out.push(normalized);
  }
  return out;
}
