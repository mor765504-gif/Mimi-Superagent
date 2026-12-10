// Renderer for VNext18 Settings Center ([data-settings-variant="A"]).
import { renderBrandIconHTML } from './icons.js';
import {
  PERSONALIZATION_SLOT_ID,
  PROVIDER_GROUPS,
  SECURITY_TIERS,
  SETTINGS_SECTIONS,
} from './state.js';

const esc = v => String(v ?? '').replace(/[&<>"']/g, ch => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[ch]));

const PROTOCOL_LABELS = {
  openai_chat: ['OpenAI 兼容', 'OpenAI Compatible'],
  openai_responses: ['OpenAI Responses', 'OpenAI Responses'],
  anthropic_messages: ['Anthropic API', 'Anthropic API'],
  gemini_generate: ['Gemini API', 'Gemini API'],
  gemini_interactions: ['Gemini Interactions (OAuth)', 'Gemini Interactions (OAuth)'],
  codex_responses: ['Codex 订阅协议', 'Codex Subscription'],
  ollama_native: ['Ollama 本地协议', 'Ollama Native'],
};

const ENV_STATUS_LABELS = {
  ready: ['就绪', 'Ready'],
  running: ['运行中', 'Running'],
  stopped: ['已停止', 'Stopped'],
  unavailable: ['不可用', 'Unavailable'],
  offline: ['离线', 'Offline'],
  connecting: ['连接中', 'Connecting'],
};

const OS_LABELS = {
  darwin: 'macOS',
  linux: 'Linux',
  win32: 'Windows',
  windows: 'Windows',
};

const SURFACE_LABELS = {
  desktop_web: ['桌面端', 'Desktop'],
  macos_native: ['macOS 桌面端', 'macOS Desktop'],
  ios_native: ['iOS 客户端', 'iOS App'],
};

const SOURCE_LABELS = {
  wecom: ['企业微信', 'WeCom'],
  zotero: ['Zotero 文献', 'Zotero'],
  bilibili: ['B 站', 'Bilibili'],
  gmail: ['Gmail 邮件', 'Gmail'],
  calendar: ['日历', 'Calendar'],
};

const ROLE_LABELS = {
  coordinator: ['主对话模型', 'Coordinator'],
  auxiliary: ['辅助模型', 'Auxiliary'],
  worker: ['执行模型', 'Worker'],
};

const AUTH_SOURCE_LABELS = {
  codex_auth_reuse: ['Codex 登录复用', 'Codex Auth Reuse'],
  byok_key_file: ['本地加密 API Key', 'Local Encrypted API Key'],
  local_key_file: ['本地加密密钥', 'Local Key File'],
  local_no_auth: ['本地模型（免密钥）', 'Local Model (No Key)'],
  custom_no_auth: ['自定义端点（免密钥）', 'Custom Endpoint (No Key)'],
  no_auth_required: ['免认证本地模型', 'No Auth Required'],
  official_t0: ['官方 T0 服务', 'Official T0'],
  env_var: ['环境变量密钥', 'Environment Variable'],
};

const EFFORT_LABELS = {
  low: ['低', 'Low'],
  medium: ['中', 'Medium'],
  high: ['高', 'High'],
  xhigh: ['极高', 'Extra High'],
};

const SECURITY_EVIDENCE_LABELS = {
  apple_silicon_arm64: ['Apple Silicon (ARM64)', 'Apple Silicon (ARM64)'],
  filevault_enabled: ['FileVault 已开启', 'FileVault enabled'],
  filevault_unknown: ['FileVault 未探测', 'FileVault unverified'],
  sip_enabled: ['SIP 已开启', 'SIP enabled'],
  sip_unknown: ['SIP 未探测', 'SIP unverified'],
  ssv_enabled: ['SSV 已开启', 'SSV enabled'],
  ssv_unknown: ['SSV 未探测', 'SSV unverified'],
  secure_enclave_entitlement_absent: ['未启用安全隔区权限', 'Secure Enclave entitlement absent'],
  secure_enclave_ready: ['安全隔区已就绪', 'Secure Enclave ready'],
  ssh_known_hosts_pinned: ['SSH 指纹已固定', 'SSH host key pinned'],
  disk_encryption_verified: ['磁盘加密已验证', 'Disk encryption verified'],
  sev_snp_verified: ['AMD SEV-SNP 已验证', 'AMD SEV-SNP verified'],
  intel_tdx_verified: ['Intel TDX 已验证', 'Intel TDX verified'],
};

function labelOf(map, key, en, fallback = key) {
  const pair = map[String(key || '').trim()];
  if (pair) return Array.isArray(pair) ? pair[en ? 1 : 0] : pair;
  return fallback;
}

function formatEnvLabel(env, en) {
  const raw = String(env?.label || env?.env_id || '').trim();
  if (!raw || raw === 'local' || raw === '本机 / This Device') return en ? 'This Device' : '本机';
  return raw;
}

function renderSecurityTierBadge(tierObj, en) {
  const tierId = tierObj?.tier_id || 'unverified';
  const meta = SECURITY_TIERS[tierId] || SECURITY_TIERS.unverified;
  const label = en ? (tierObj?.en_label || meta.en) : (tierObj?.zh_label || meta.zh);
  return `<span class="sc-badge" data-sc-tier="${esc(tierId)}" data-tone="${esc(meta.tone)}">${esc(label)}</span>`;
}

function collectAllProviders(state) {
  const byGroup = state?.providers?.catalog_by_group || {};
  const map = new Map();
  const add = item => {
    if (!item || !item.provider_id) return;
    const prev = map.get(item.provider_id);
    if (!prev) {
      map.set(item.provider_id, item);
    } else {
      map.set(item.provider_id, {
        ...prev,
        ...item,
        models: Array.from(new Set([
          ...(Array.isArray(item.models) ? item.models : []),
          ...(Array.isArray(item.last_probe?.discovered_models) ? item.last_probe.discovered_models : []),
          ...(Array.isArray(prev.models) ? prev.models : []),
          item.default_model,
          prev.default_model,
        ].filter(Boolean))),
      });
    }
  };
  for (const grp of ['subscriptions', 'api_providers', 'custom_local', 'connected']) {
    for (const item of (byGroup[grp] || [])) add(item);
  }
  for (const item of (state?.providers?.connected_providers || [])) add(item);
  return [...map.values()];
}

function providerDisplayName(p, en) {
  if (!p) return '';
  return en ? (p.en_name || p.display_name || p.provider_id) : (p.zh_name || p.display_name || p.provider_id);
}

function modelsForProvider(p) {
  if (!p) return [];
  return Array.from(new Set([
    ...(Array.isArray(p.last_probe?.discovered_models) ? p.last_probe.discovered_models : []),
    ...(Array.isArray(p.models) ? p.models : []),
    p.default_model,
  ].filter(m => typeof m === 'string' && m.trim())));
}

function formatFallbackReason(reason, allProviders, en) {
  const raw = String(reason || '').trim();
  if (!raw) return '';
  const m = raw.match(/^primary_provider_not_ready:(.+)$/);
  if (m) {
    const pid = m[1];
    const prov = allProviders.find(p => p.provider_id === pid);
    const name = prov ? providerDisplayName(prov, en) : pid;
    return en ? `primary "${name}" not ready` : `主供应商「${name}」未就绪`;
  }
  return raw;
}

function renderProvidersSection(state, en) {
  const t = (zh, english) => (en ? english : zh);
  const pState = state.providers || {};
  const byGroup = pState.catalog_by_group || {};
  const codex = pState.codex_auth || {};
  const piSdk = pState.pi_sdk || {};
  const selectedId = state.selectedProviderId;
  const allKnown = collectAllProviders(state);
  const selectedMeta = allKnown.find(p => p.provider_id === selectedId) || null;

  const connectedIds = new Set((byGroup.connected || []).map(p => p.provider_id));
  const codexConnected = connectedIds.has('openai-codex');
  const probingId = pState.probingId || null;
  const probeResults = pState.probeResults || {};

  const renderProbeBanner = (pid) => {
    const probe = probeResults[pid];
    if (!probe) return '';
    if (probe.ok) {
      const models = Array.isArray(probe.discovered_models) ? probe.discovered_models : [];
      const detail = pid === 'openai-codex'
        ? t('本地 Codex 凭据已就绪（若对话出现 401 令牌失效，请重新运行 codex login 后点击「刷新复用状态」）', 'Local Codex credentials detected (if chat returns HTTP 401, re-run codex login and refresh reuse)')
        : (models.length
          ? t(`端点可达，已发现 ${models.length} 个模型`, `Endpoint reachable · ${models.length} models discovered`)
          : t('端点与凭据检查通过', 'Endpoint and credentials reachable'));
      return `<div class="sc-probe-banner" data-sc-probe-result="${esc(pid)}" data-tone="ok"><b>${t('探测通过', 'Probe Passed')}</b><span>${esc(detail)}</span></div>`;
    }
    const httpCode = probe.http_status ? `HTTP ${probe.http_status}` : '';
    const detail = probe.error
      || (pid === 'openai-codex'
        ? t('未检测到有效 Codex 登录凭据，请先在终端执行 codex login', 'No valid Codex credentials found; run codex login in terminal')
        : probe.http_status === 401 || probe.http_status === 403
          ? t(`${httpCode}：API Key 无效或权限不足`, `${httpCode}: Invalid API key or insufficient permission`)
          : probe.http_status === 404
            ? t(`${httpCode}：未找到模型列表接口，请核对 Base URL`, `${httpCode}: Models endpoint not found; verify Base URL`)
            : t(`${httpCode ? `${httpCode} · ` : ''}连接未通过，请检查网络、Base URL 或凭据`, `${httpCode ? `${httpCode} · ` : ''}Probe failed; check network, Base URL, or credentials`));
    return `<div class="sc-probe-banner" data-sc-probe-result="${esc(pid)}" data-tone="bad"><b>${t('探测失败', 'Probe Failed')}</b><span>${esc(detail)}</span></div>`;
  };

  const piSdkBanner = `
    <div class="sc-row" data-sc-pi-sdk-banner>
      <div class="sc-row-main">
        ${renderBrandIconHTML('gemini', 'Pi AI SDK')}
        <div class="sc-row-text">
          <b>${t('Pi AI SDK 统一推理层 (@earendil-works/pi-ai)', 'Pi AI SDK Unified Transport (@earendil-works/pi-ai)')}</b>
          <span>${piSdk.available
            ? t('SDK 桥接已就绪 · 已解耦 Mimi/1.0 应用身份与 OAuth/PKCE 协议层', 'Bridge ready · Mimi/1.0 identity decoupled from OAuth/PKCE & stream transport')
            : t('尚未启用 Node Pi AI SDK 桥接（已回退直连传输或待安装依赖）', 'Node Pi AI SDK bridge unavailable (using direct transport fallback)')}</span>
        </div>
      </div>
      <div class="sc-row-actions">
        <span class="sc-badge" data-tone="${piSdk.available ? 'ok' : ''}">${piSdk.available ? t('SDK 已就绪', 'SDK Ready') : t('未启用', 'Standby')}</span>
      </div>
    </div>`;

  const codexBanner = `
    <div class="sc-row" data-sc-codex-banner>
      <div class="sc-row-main">
        ${renderBrandIconHTML('openai', 'Codex')}
        <div class="sc-row-text">
          <b>${t('Codex CLI / ChatGPT 订阅复用', 'Codex CLI / ChatGPT Subscription Reuse')}</b>
          <span>${codex.ready
            ? `${codexConnected ? t('已复用本机登录', 'Active login reused') : t('已检测到有效登录', 'Detected active login')}${codex.plan_type ? ` · ${esc(codex.plan_type)}` : ''}${codex.email_masked ? ` · ${esc(codex.email_masked)}` : ''}`
            : (codex.detected
              ? t('检测到 ~/.codex/auth.json 但已过期或未就绪', 'Detected ~/.codex/auth.json but expired or incomplete')
              : t('未检测到本地 ~/.codex/auth.json；可通过 codex login 登录后一键复用', 'No ~/.codex/auth.json detected; sign in via codex login then reuse'))}</span>
        </div>
      </div>
      <div class="sc-row-actions">
        <button type="button" class="sc-btn ${codexConnected ? '' : 'sc-btn-primary'}" data-sc-act="reuse-codex">${codexConnected ? t('刷新复用状态', 'Refresh Reuse') : t('复用 Codex 登录', 'Reuse Codex Auth')}</button>
      </div>
    </div>`;

  const renderGroupBlock = grp => {
    const rawItems = Array.isArray(byGroup[grp.id]) ? byGroup[grp.id] : [];
    const items = grp.id === 'connected'
      ? rawItems
      : rawItems.filter(item => !connectedIds.has(item.provider_id));
    const rowsHtml = items.length
      ? items.map(item => {
          const pid = item.provider_id;
          const label = en ? (item.en_name || item.display_name || pid) : (item.zh_name || item.display_name || pid);
          const connected = Boolean(item.connected);
          const ready = Boolean(item.ready);
          const isReservedGoogle = pid === 'google-ai-ultra' && !piSdk.google_ai_ultra_configured && !connected;
          const isProbing = probingId === pid;
          const hint = item.credential_hint ? ` · ${esc(item.credential_hint)}` : '';
          const statusBadge = isReservedGoogle
            ? `<span class="sc-badge sc-badge-wrap" data-sc-google-ultra-reserved="true">${t('待 Google 开放 OAuth 授权 · 接线已就绪', 'Awaiting Google OAuth Approval · Bridge Ready')}</span>`
            : (ready
              ? `<span class="sc-badge" data-tone="ok">${t('已连接', 'Connected')}</span>`
              : (connected
                ? `<span class="sc-badge" data-tone="warn">${t('待验证', 'Needs Check')}</span>`
                : `<span class="sc-badge">${t('未连接', 'Not Connected')}</span>`));
          const protoLabel = labelOf(PROTOCOL_LABELS, item.protocol || 'openai_chat', en);
          const canProbeDirectly = !isReservedGoogle && (connected || pid === 'openai-codex' || pid === 'ollama' || pid === 'lmstudio');
          const connectBtn = isReservedGoogle
            ? `<button type="button" class="sc-btn" data-sc-act="select-provider" data-provider-id="${esc(pid)}" disabled title="${t('需配置 MIMI_GOOGLE_CLIENT_ID 与开放授权后启用', 'Requires MIMI_GOOGLE_CLIENT_ID & OAuth approval')}">${t('待开放授权', 'Reserved')}</button>`
            : `<button type="button" class="sc-btn" data-sc-act="select-provider" data-provider-id="${esc(pid)}">${connected ? t('配置', 'Configure') : t('接入', 'Connect')}</button>`;
          return `
            <div class="sc-row" data-sc-provider="${esc(pid)}" data-sc-group="${esc(grp.id)}">
              <div class="sc-row-main">
                ${renderBrandIconHTML(item.brand_icon || pid, label)}
                <div class="sc-row-text">
                  <b>${esc(label)}</b>
                  <span>${esc(protoLabel)} · ${esc(item.default_model || t('未指定模型', 'No default model'))}${hint}</span>
                </div>
              </div>
              <div class="sc-row-actions">
                ${statusBadge}
                ${connectBtn}
                ${canProbeDirectly ? `<button type="button" class="sc-btn" data-sc-act="probe-provider" data-provider-id="${esc(pid)}" ${isProbing ? 'disabled aria-busy="true"' : ''}>${isProbing ? t('探测中…', 'Probing…') : t('探测', 'Probe')}</button>` : ''}
                ${connected ? `<button type="button" class="sc-btn sc-btn-danger" data-sc-act="confirm-disconnect-provider" data-provider-id="${esc(pid)}" data-label="${esc(label)}">${t('断开', 'Remove')}</button>` : ''}
              </div>
              ${renderProbeBanner(pid)}
            </div>`;
        }).join('')
      : (grp.id === 'connected'
        ? `<div class="sc-row"><span class="sc-sub">${t('暂无已连接供应商，可从下方订阅、API 或本地模型接入。', 'No connected providers yet. Connect a subscription, API key, or local endpoint below.')}</span></div>`
        : '');

    return `
      <div class="sc-section-head"><h4 class="sc-section-title">${en ? grp.en : grp.zh}</h4></div>
      <div class="sc-group" data-sc-provider-group="${esc(grp.id)}">
        ${grp.id === 'subscriptions' ? `${piSdkBanner}${codexBanner}` : ''}
        ${rowsHtml}
      </div>`;
  };

  const connectedGrp = PROVIDER_GROUPS.find(g => g.id === 'connected');
  const otherGroups = PROVIDER_GROUPS.filter(g => g.id !== 'connected');

  const formPid = selectedMeta?.provider_id || 'custom';
  const formProtocol = state.providerFormProtocolOverride || selectedMeta?.protocol || 'openai_chat';
  const formBaseUrl = selectedMeta?.base_url ?? selectedMeta?.default_base_url ?? '';
  const formModel = selectedMeta?.default_model || '';
  const formModels = modelsForProvider(selectedMeta);
  const noKeyRequired = selectedMeta?.requires_api_key === false || formProtocol === 'codex_responses' || formProtocol === 'ollama_native' || formPid === 'ollama' || formPid === 'lmstudio' || formPid === 'custom' || formPid.startsWith('custom:');
  const alreadyHasKey = Boolean(selectedMeta?.connected && selectedMeta?.credential_configured);
  const formTitle = selectedMeta
    ? `${t('配置供应商：', 'Configure Provider: ')}${en ? (selectedMeta.en_name || selectedMeta.display_name || formPid) : (selectedMeta.zh_name || selectedMeta.display_name || formPid)}`
    : t('接入 API Key / 自定义端点 / 本地模型', 'Connect API Key / Custom Endpoint / Local Model');
  const saving = Boolean(state.savingProvider);
  const keyLabel = alreadyHasKey
    ? t('API Key（已保存，留空保持不变）', 'API Key (Saved; leave blank to keep)')
    : (noKeyRequired ? t('API Key（当前协议/端点免填）', 'API Key (Optional for this endpoint)') : t('API Key（本地 0600 加密存储）', 'API Key (Local 0600 storage)'));
  const keyPlaceholder = alreadyHasKey
    ? (selectedMeta?.credential_hint ? `${t('当前已保存 ', 'Saved: ')}${selectedMeta.credential_hint}` : t('留空保持原密钥，输入新密钥可替换', 'Leave blank to keep existing key'))
    : (noKeyRequired ? t('本协议通过订阅/本地服务鉴权，可留空', 'Optional — uses local/subscription auth') : t('输入 API Key，绝不回显明文', 'Enter API Key (never echoed)'));

  const formBlock = `
    <div class="sc-group">
      <form class="sc-form" data-sc-form="connect-provider">
        <div class="sc-form-head">
          <b style="font-size:13px">${esc(formTitle)}</b>
          ${selectedMeta ? `<button type="button" class="sc-btn sc-btn-xs" data-sc-act="clear-selected-provider">${t('取消编辑', 'Reset')}</button>` : ''}
        </div>
        <div class="sc-field-grid">
          <label class="sc-field"><span>${t('供应商 ID', 'Provider ID')}</span><input class="sc-input" name="provider_id" value="${esc(formPid)}" placeholder="${t('如 openai / deepseek / ollama', 'e.g. openai, deepseek, ollama')}" required></label>
          <label class="sc-field"><span>${t('接口协议', 'Protocol')}</span><select class="sc-select" name="protocol" aria-label="${t('协议', 'Protocol')}">
            ${['openai_chat', 'openai_responses', 'anthropic_messages', 'gemini_generate', 'gemini_interactions', 'codex_responses', 'ollama_native'].map(proto => `<option value="${proto}" ${proto === formProtocol ? 'selected' : ''}>${esc(labelOf(PROTOCOL_LABELS, proto, en))}</option>`).join('')}
          </select></label>
          <label class="sc-field"><span>${t('接口地址 (Base URL)', 'Base URL')}</span><input class="sc-input" name="base_url" value="${esc(formBaseUrl)}" placeholder="https://api.example.com/v1"></label>
          <label class="sc-field"><span>${t('默认模型 ID', 'Default Model ID')}</span><input class="sc-input" name="model_id" value="${esc(formModel)}" ${formModels.length ? 'list="sc-provider-models"' : ''} placeholder="${t('如 gpt-5 / deepseek-chat', 'e.g. gpt-5 / deepseek-chat')}" required></label>
        </div>
        ${formModels.length ? `<datalist id="sc-provider-models">${formModels.map(m => `<option value="${esc(m)}"></option>`).join('')}</datalist>` : ''}
        <div class="sc-field-grid">
          <label class="sc-field"><span>${keyLabel}</span><input class="sc-input" type="password" name="api_key" autocomplete="off" placeholder="${esc(keyPlaceholder)}"></label>
          <label class="sc-field"><span>${t('显示名称（可选）', 'Display Name (Optional)')}</span><input class="sc-input" name="display_name" value="${esc(selectedMeta?.display_name || '')}" placeholder="${t('自定义展示名称', 'Custom display name')}"></label>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:2px">
          <button type="submit" class="sc-btn sc-btn-primary" data-sc-act="save-provider" ${saving ? 'disabled aria-busy="true"' : ''}>${saving ? t('保存中…', 'Saving…') : t('保存并连接', 'Save & Connect')}</button>
        </div>
      </form>
    </div>`;

  return `
    ${connectedGrp ? renderGroupBlock(connectedGrp) : ''}
    ${formBlock}
    ${otherGroups.map(renderGroupBlock).join('')}`;
}

function renderModelRolesSection(state, en) {
  const t = (zh, english) => (en ? english : zh);
  const mr = state.modelRoles || {};
  const roles = mr.roles || {};
  const drafts = mr.drafts || {};
  const testingRoleId = mr.testingRoleId || null;
  const providerChoices = collectAllProviders(state);
  const connectedChoices = providerChoices.filter(p => p.connected);
  const unconnectedChoices = providerChoices.filter(p => !p.connected);
  const hasDrafts = Object.keys(drafts).length > 0;
  const roleOrder = ['coordinator', 'auxiliary', 'worker'];

  const renderProviderOptions = (selectedPid, { includeEmpty = false } = {}) => {
    const optHtml = p => {
      const name = providerDisplayName(p, en);
      const tag = p.connected ? (p.ready ? ' ✓' : ` (${t('待验证', 'Check')})`) : ` (${t('未连接', 'Not connected')})`;
      return `<option value="${esc(p.provider_id)}" ${p.provider_id === selectedPid ? 'selected' : ''}>${esc(name + tag)}</option>`;
    };
    const emptyOpt = includeEmpty ? `<option value="" ${!selectedPid ? 'selected' : ''}>${t('不启用备用', 'No fallback')}</option>` : '';
    const hasSelected = !selectedPid || providerChoices.some(p => p.provider_id === selectedPid);
    const customSelectedOpt = (!hasSelected && selectedPid)
      ? `<option value="${esc(selectedPid)}" selected>${esc(selectedPid)}</option>`
      : '';
    if (!connectedChoices.length) {
      return emptyOpt + customSelectedOpt + providerChoices.map(optHtml).join('');
    }
    return emptyOpt
      + customSelectedOpt
      + `<optgroup label="${esc(t('已连接供应商', 'Connected Providers'))}">${connectedChoices.map(optHtml).join('')}</optgroup>`
      + (unconnectedChoices.length ? `<optgroup label="${esc(t('其他供应商（需先接入）', 'Other Providers (Connect First)'))}">${unconnectedChoices.map(optHtml).join('')}</optgroup>` : '');
  };

  const effortChoices = ['low', 'medium', 'high', 'xhigh'];
  const rowsHtml = roleOrder.map(rid => {
    const saved = roles[rid] || { role_id: rid, provider_id: 'openai-codex', model_id: 'gpt-5.3-codex', reasoning_effort: 'medium' };
    const r = drafts[rid] ? { ...saved, ...drafts[rid] } : saved;
    const title = en ? (saved.en_label || rid) : (saved.zh_label || rid);
    const desc = en ? (saved.en_desc || '') : (saved.zh_desc || '');
    const curEffort = effortChoices.includes(r.reasoning_effort) ? r.reasoning_effort : 'medium';
    const selProv = providerChoices.find(p => p.provider_id === r.provider_id) || null;
    const selModels = modelsForProvider(selProv);
    const fbPid = r.fallback_provider_id || '';
    const fbProv = fbPid ? (providerChoices.find(p => p.provider_id === fbPid) || null) : null;
    const fbModels = modelsForProvider(fbProv);
    const isTesting = testingRoleId === rid;
    const modelChipsHtml = selModels.length
      ? `<div class="sc-model-chips" role="group" aria-label="${esc(t('可选模型快捷切换', 'Quick model picks'))}">
          ${selModels.slice(0, 6).map(mid => `<button type="button" class="sc-model-chip" data-sc-act="pick-role-model" data-role-id="${esc(rid)}" data-model-id="${esc(mid)}" aria-pressed="${String(mid === r.model_id)}">${esc(mid)}</button>`).join('')}
        </div>`
      : '';
    const provStatusBadge = selProv?.ready
      ? `<span class="sc-badge" data-tone="ok">${t('已就绪', 'Ready')}</span>`
      : (selProv?.connected
        ? `<span class="sc-badge" data-tone="warn">${t('待验证', 'Needs Check')}</span>`
        : `<span class="sc-badge">${t('未连接', 'Not Connected')}</span>`);
    return `
      <div class="sc-row sc-role-row" data-sc-role="${esc(rid)}">
        <div class="sc-role-head">
          <div class="sc-row-main">
            ${renderBrandIconHTML(selProv?.brand_icon || r.provider_id, title)}
            <div class="sc-row-text">
              <b>${esc(title)} ${provStatusBadge}</b>
              <span>${esc(desc)}</span>
            </div>
          </div>
          <div class="sc-role-controls">
            <label class="sc-field"><span>${t('供应商', 'Provider')}</span><select class="sc-select" data-sc-role-provider="${esc(rid)}" aria-label="${esc(title)} provider">
              ${renderProviderOptions(r.provider_id)}
            </select></label>
            <label class="sc-field"><span>${t('模型 ID', 'Model ID')}</span><input class="sc-input" data-sc-role-model="${esc(rid)}" value="${esc(r.model_id || '')}" ${selModels.length ? `list="sc-role-models-${esc(rid)}"` : ''} placeholder="${t('输入或下方点选模型 ID', 'Enter or pick model ID')}" aria-label="${esc(title)} model"></label>
            ${selModels.length ? `<datalist id="sc-role-models-${esc(rid)}">${selModels.map(m => `<option value="${esc(m)}"></option>`).join('')}</datalist>` : ''}
            ${modelChipsHtml}
            <div class="sc-role-inline-pair">
              <select class="sc-select" data-sc-role-effort="${esc(rid)}" aria-label="${esc(title)} reasoning effort">
                ${effortChoices.map(eff => `<option value="${eff}" ${eff === curEffort ? 'selected' : ''}>${esc(t('推理强度：', 'Effort: ') + labelOf(EFFORT_LABELS, eff, en))}</option>`).join('')}
              </select>
              <div class="sc-role-action-btns">
                <button type="button" class="sc-btn" data-sc-act="resolve-role" data-role-id="${esc(rid)}">${t('验证路由', 'Test Route')}</button>
                <button type="button" class="sc-btn" data-sc-act="test-role-completion" data-role-id="${esc(rid)}" ${isTesting ? 'disabled aria-busy="true"' : ''}>${isTesting ? t('测试中…', 'Testing…') : t('实测对话', 'Test Chat')}</button>
              </div>
            </div>
          </div>
        </div>
        <div class="sc-role-fallback">
          <span class="sc-sub">${t('备用模型（主供应商不可用时自动切换）', 'Fallback (auto-used when primary is unavailable)')}</span>
          <select class="sc-select" data-sc-role-fallback-provider="${esc(rid)}" aria-label="${esc(title)} fallback provider">
            ${renderProviderOptions(fbPid, { includeEmpty: true })}
          </select>
          <input class="sc-input" data-sc-role-fallback-model="${esc(rid)}" value="${esc(fbPid ? (r.fallback_model_id || '') : '')}" ${fbModels.length ? `list="sc-role-fb-models-${esc(rid)}"` : ''} ${!fbPid ? 'disabled' : ''} placeholder="${fbPid ? t('备用模型 ID（可选）', 'Fallback model ID') : t('选择备用供应商后可填写模型', 'Select fallback provider first')}" aria-label="${esc(title)} fallback model">
          ${fbModels.length ? `<datalist id="sc-role-fb-models-${esc(rid)}">${fbModels.map(m => `<option value="${esc(m)}"></option>`).join('')}</datalist>` : ''}
        </div>
      </div>`;
  }).join('');

  const routeBox = mr.lastResolvedRoute
    ? `<div class="sc-row" data-sc-resolved-route><div class="sc-probe-banner" data-tone="ok"><b>${t('路由验证通过', 'Route Verified')}</b><span>${esc(labelOf(ROLE_LABELS, mr.lastResolvedRoute.role_id, en))} → ${esc(mr.lastResolvedRoute.provider_id)} / ${esc(mr.lastResolvedRoute.model_id)}（${esc(labelOf(AUTH_SOURCE_LABELS, mr.lastResolvedRoute.auth_source, en))}${mr.lastResolvedRoute.used_fallback ? ` · ${t('已切换备用：', 'fallback: ')}${esc(formatFallbackReason(mr.lastResolvedRoute.fallback_reason, providerChoices, en))}` : ''}）</span></div></div>`
    : (mr.routeError
      ? `<div class="sc-row" data-sc-route-error><div class="sc-probe-banner" data-tone="bad"><b>${t('路由不可用', 'Route Unavailable')}</b><span>${esc(mr.routeError)}</span></div></div>`
      : '');

  const testRes = mr.lastTestCompletion;
  const testBox = testRes
    ? `<div class="sc-row" data-sc-test-completion><div class="sc-probe-banner" data-tone="${testRes.ok ? 'ok' : 'bad'}"><b>${testRes.ok ? t('实测对话通过', 'Live Chat Test Passed') : t('实测对话失败', 'Live Chat Test Failed')}</b><span>${esc(testRes.summary || '')}</span></div></div>`
    : '';

  return `
    <div class="sc-group">
      ${rowsHtml}
      ${routeBox}
      ${testBox}
      <div class="sc-row">
        <span class="sc-sub">${t('版本', 'Version')} v${Number(mr.version || 0)}${hasDrafts ? ` · <strong style="color:var(--sc-accent)">${t('有未保存更改', 'Unsaved changes')}</strong>` : ` · ${t('按角色实际解析推理后端，不静默降级', 'Resolves real provider route per role without silent swaps')}`}</span>
        <button type="button" class="sc-btn sc-btn-primary" data-sc-act="save-model-roles">${t('保存模型分工', 'Save Model Roles')}</button>
      </div>
    </div>`;
}

function renderRuntimeMetrics(metrics, en) {
  if (!metrics) return `<span>${en ? 'Remote metrics unavailable' : '远端用量暂不可用'}</span>`;
  const unknown = en ? 'unknown' : '未知';
  const gib = value => Number.isFinite(value) ? `${(value / 2 ** 30).toFixed(1)} GiB` : unknown;
  const cpu = Number.isFinite(metrics.cpu_percent) ? `${metrics.cpu_percent}%` : unknown;
  const memory = Number.isFinite(metrics.memory_available_bytes)
    ? metrics.memory_total_bytes - metrics.memory_available_bytes : null;
  const uptime = seconds => Number.isFinite(seconds)
    ? `${Math.floor(seconds / 3600)}h ${Math.floor(seconds / 60) % 60}m ${seconds % 60}s` : unknown;
  return `<span data-sc-env-metrics>CPU ${cpu} (${Number.isInteger(metrics.cpu_count) ? metrics.cpu_count : unknown})
    · RAM ${gib(memory)} / ${gib(metrics.memory_total_bytes)}
    · ${en ? 'Disk' : '磁盘'} ${gib(metrics.disk_used_bytes)} / ${gib(metrics.disk_total_bytes)}
    · ${en ? 'Runtime uptime' : '服务时长'} ${uptime(metrics.runtime_uptime_seconds)}
    · ${en ? 'Session uptime' : '会话时长'} ${uptime(metrics.session_uptime_seconds)}</span>`;
}

function renderEnvironmentsSection(state, en) {
  const t = (zh, english) => (en ? english : zh);
  const envState = state.environments || {};
  const activeId = envState.active_environment_id || 'local';
  const envs = Array.isArray(envState.environments) ? envState.environments : [];
  const pairedDevices = Array.isArray(envState.paired_devices) ? envState.paired_devices : [];

  const envRows = envs.map(env => {
    const isActive = env.env_id === activeId;
    const isLocal = env.kind === 'local';
    const metrics = envState.runtimeMetrics?.[env.env_id];
    const status = metrics ? (metrics.service_running ? 'running' : 'stopped') : env.status;
    const caps = env.capabilities || {};
    const hasFullDesktop = Boolean(
      caps.full_desktop === true
      || env.full_desktop_available === true
      || env.viewport_kind === 'linux_desktop',
    );
    const envViewportKind = env.viewport_kind
      || (hasFullDesktop ? 'linux_desktop' : ((caps.browser || caps.gui) ? 'wpe_browser_viewport' : 'none'));
    const capNames = { shell: t('终端', 'Shell'), files: t('文件', 'Files'), browser: t('浏览器', 'Browser'), gui: t('界面', 'GUI') };
    const capsText = ['shell', 'files', 'browser', 'gui']
      .map(c => `${capNames[c]} ${caps[c] ? '✓' : '✗'}`)
      .join(' · ');
    const statusLabel = labelOf(ENV_STATUS_LABELS, status, en);
    const osLabel = OS_LABELS[String(env.os_name || '').toLowerCase()] || env.os_name || '?';
    const envDisplayLabel = formatEnvLabel(env, en);
    const viewportBadge = isLocal
      ? ''
      : (hasFullDesktop
        ? `<span class="sc-badge" data-tone="ok" data-sc-env-viewport-kind="linux_desktop" data-sc-full-desktop-available="true">${t('完整 Linux 桌面', 'Full Linux Desktop')}</span>`
        : (envViewportKind === 'wpe_browser_viewport'
          ? `<span class="sc-badge" data-tone="warn" data-sc-env-viewport-kind="wpe_browser_viewport" data-sc-full-desktop-available="false">${t('仅 WPE 浏览器视口（非完整 Linux 桌面）', 'WPE Browser Viewport Only (Not Full Linux Desktop)')}</span>`
          : `<span class="sc-badge" data-sc-env-viewport-kind="none" data-sc-full-desktop-available="false">${t('无头终端（无图形桌面）', 'Headless (No Desktop GUI)')}</span>`));
    return `
      <div class="sc-row" data-sc-env="${esc(env.env_id)}" data-sc-env-kind="${esc(env.kind)}" data-sc-viewport-kind="${esc(envViewportKind)}" data-sc-full-desktop-available="${String(hasFullDesktop)}">
        <div class="sc-row-main">
          <div class="sc-row-text">
            <b>${esc(envDisplayLabel)} ${isActive ? `<span class="sc-badge" data-tone="accent">${t('当前活动', 'Active')}</span>` : ''}</b>
            <span>${esc(statusLabel)} · ${esc(osLabel)} (${esc(env.arch || '?')}) · ${esc(capsText)}</span>
            <div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap">${renderSecurityTierBadge(env.security_tier, en)}${viewportBadge}</div>
            ${!isLocal && env.install_job_id ? renderRuntimeMetrics(metrics, en) : ''}
          </div>
        </div>
        <div class="sc-row-actions">
          ${!isActive ? `<button type="button" class="sc-btn sc-btn-primary" data-sc-act="set-active-env" data-env-id="${esc(env.env_id)}">${t('设为活动', 'Use')}</button>` : ''}
          ${isLocal
            ? `<button type="button" class="sc-btn" data-sc-act="probe-local">${t('探测本机安全', 'Probe Local')}</button>`
            : `
              <button type="button" class="sc-btn" data-sc-act="probe-cloud" data-env-id="${esc(env.env_id)}">${t('探测', 'Probe')}</button>
              <button type="button" class="sc-btn" data-sc-act="install-cloud" data-env-id="${esc(env.env_id)}">${t('安装', 'Install')}</button>
              <button type="button" class="sc-btn" data-sc-act="${status === 'running' ? 'stop-cloud' : 'start-cloud'}" data-env-id="${esc(env.env_id)}">${status === 'running' ? t('停止', 'Stop') : t('启动', 'Start')}</button>
              <button type="button" class="sc-btn" data-sc-act="pair-cloud" data-env-id="${esc(env.env_id)}">${t('配对', 'Pair')}</button>
              <button type="button" class="sc-btn" data-sc-act="open-desktop" data-env-id="${esc(env.env_id)}">${hasFullDesktop ? t('完整 Linux 桌面', 'Full Linux Desktop') : t('浏览器视口', 'Browser Viewport')}</button>
              ${env.install_job_id ? `<button type="button" class="sc-btn sc-btn-danger" data-sc-act="confirm-rollback-cloud" data-env-id="${esc(env.env_id)}" data-label="${esc(env.label)}">${t('回滚', 'Rollback')}</button>` : ''}
              <button type="button" class="sc-btn sc-btn-danger" data-sc-act="confirm-remove-cloud" data-env-id="${esc(env.env_id)}" data-label="${esc(env.label)}">${t('移除', 'Remove')}</button>
            `}
        </div>
      </div>`;
  }).join('');

  const desktop = envState.activeDesktop;
  const isFullDesktop = Boolean(desktop?.full_desktop_available === true || desktop?.viewport_kind === 'linux_desktop');
  const resolvedViewportKind = desktop?.viewport_kind || (isFullDesktop ? 'linux_desktop' : 'wpe_browser_viewport');
  const viewportTitle = isFullDesktop
    ? t('完整 Linux 桌面', 'Full Linux Desktop')
    : t('WPE 浏览器视口（非完整 Linux 桌面）', 'WPE Browser Viewport (Not Full Linux Desktop)');
  const viewportHonestNote = isFullDesktop
    ? t('当前提供完整 Linux 桌面会话（viewport_kind: linux_desktop，full_desktop_available: true）。', 'Full Linux desktop session available (viewport_kind: linux_desktop, full_desktop_available: true).')
    : t('当前仅提供受隔离的 WPE 浏览器视口（viewport_kind: wpe_browser_viewport），不提供完整 Linux 桌面会话（full_desktop_available: false）。', 'Isolated WPE browser viewport only (viewport_kind: wpe_browser_viewport); full Linux desktop session is not available (full_desktop_available: false).');
  const desktopHtml = desktop ? `
    <div class="sc-desktop-viewport" data-sc-remote-desktop="${esc(desktop.env_id)}" data-sc-viewport-kind="${esc(resolvedViewportKind)}" data-sc-full-desktop-available="${String(isFullDesktop)}">
      <div class="sc-row">
        <div class="sc-row-text">
          <b>${viewportTitle} · ${esc(desktop.env_id)}</b>
          <span class="sc-sub" data-sc-viewport-disclosure>${esc(viewportHonestNote)}</span>
        </div>
        <button type="button" class="sc-btn" data-sc-act="close-desktop">${t('关闭', 'Close')}</button>
      </div>
      ${desktop.supported
        ? '<div class="brw-preview-root" data-sc-wpe-viewport></div>'
        : `<span role="status">${esc(desktop.reason)} · ${desktop.reason === 'GUI_UNSUPPORTED_HEADLESS'
          ? t('此无头环境没有可用的图形会话。', 'This headless host has no graphical session.')
          : t('在此环境运行聊天任务后打开 WPE 浏览器视口。', 'Start a chat task on this environment to open its WPE browser viewport.')}</span>`}
    </div>` : '';

  const pairedHtml = pairedDevices.length
    ? pairedDevices.map(dev => `
      <div class="sc-row" data-sc-paired-device="${esc(dev.device_id)}">
        <div class="sc-row-text">
          <b>${esc(dev.label || dev.device_id)}</b>
          <span>${esc(dev.algorithm || 'ecdsa-p256')} · ${esc(dev.key_backing || 'software')} · ${dev.revoked ? t('已撤销', 'Revoked') : t('已配对', 'Paired')}</span>
        </div>
        <div class="sc-row-actions">
          ${dev.revoked ? '' : `<button type="button" class="sc-btn sc-btn-danger" data-sc-act="confirm-revoke-device" data-device-id="${esc(dev.device_id)}" data-label="${esc(dev.label || dev.device_id)}">${t('撤销设备', 'Revoke')}</button>`}
        </div>
      </div>`).join('')
    : `<div class="sc-row"><span class="sc-sub">${t('暂无其他已配对设备。', 'No other paired devices yet.')}</span></div>`;

  return `
    <div class="sc-group">
      ${envRows}
      ${desktopHtml}
      <div class="sc-row">
        <div class="sc-row-text">
          <b>${t('账单', 'Billing')}</b>
          <span>${t('官方 T0 · 通过秘秘计费的官方模型用量', 'Official T0 · Official model usage billed by Mimi')}</span>
          <span>${t('BYOK · 自带密钥的模型用量由模型提供商计费', 'BYOK · Model usage billed by your model provider')}</span>
          <span>${t('云主机 · 用户直接付费给云服务商，独立于 T0 余额。未接入实时账单。', 'Cloud host · You pay the cloud provider directly. Charges are separate from your T0 balance. Live billing is unavailable.')}</span>
        </div>
      </div>
    </div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('云电脑 SSH 导入（仅使用 known_hosts 固定指纹）', 'Cloud PC SSH Import (Pinned known_hosts)')}</h4></div>
    <div class="sc-group">
      <form class="sc-form" data-sc-form="import-cloud">
        <div class="sc-field-grid">
          <label class="sc-field"><span>${t('主机地址', 'Host')}</span><input class="sc-input" name="host" placeholder="${t('如 cloud.example.com 或 IP', 'e.g. cloud.example.com')}" required></label>
          <label class="sc-field"><span>${t('SSH 用户名', 'SSH Username')}</span><input class="sc-input" name="username" placeholder="${t('如 ubuntu / root', 'e.g. ubuntu')}" required></label>
          <label class="sc-field"><span>${t('端口', 'Port')}</span><input class="sc-input" name="port" type="number" value="22" min="1" max="65535" placeholder="22"></label>
          <label class="sc-field"><span>${t('known_hosts 路径', 'known_hosts Path')}</span><input class="sc-input" name="known_hosts_path" placeholder="${t('如 ~/.ssh/known_hosts', 'e.g. ~/.ssh/known_hosts')}" required></label>
          <label class="sc-field"><span>${t('SSH 密钥路径（可选）', 'SSH Identity Path (Optional)')}</span><input class="sc-input" name="ssh_identity_path" placeholder="${t('如 ~/.ssh/id_ed25519', 'e.g. ~/.ssh/id_ed25519')}"></label>
          <label class="sc-field"><span>${t('显示标签（可选）', 'Label (Optional)')}</span><input class="sc-input" name="label" placeholder="${t('自定义主机名称', 'Custom label')}"></label>
        </div>
        <div style="display:flex;justify-content:flex-end;margin-top:2px">
          <button type="submit" class="sc-btn sc-btn-primary">${t('导入云电脑', 'Import Cloud PC')}</button>
        </div>
      </form>
    </div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('其他已连接设备', 'Other Connected Devices')}</h4></div>
    <div class="sc-group" data-sc-paired-devices>${pairedHtml}</div>`;
}

function formatCompactTokens(n) {
  const v = Number(n || 0);
  if (!Number.isFinite(v) || v <= 0) return '0';
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return Math.round(v).toLocaleString('en-US');
}

function formatDurationMs(ms, en) {
  const v = Number(ms || 0);
  if (!Number.isFinite(v) || v <= 0) return '—';
  const totalSec = Math.round(v / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const totalMin = Math.floor(totalSec / 60);
  const remSec = totalSec % 60;
  const hrs = Math.floor(totalMin / 60);
  const remMin = totalMin % 60;
  if (hrs > 0) return `${hrs}h ${remMin}m`;
  return remSec > 0 && totalMin < 5 ? `${totalMin}m ${remSec}s` : (en ? `${totalMin}m` : `${totalMin}m`);
}

function renderUniversalUsageCard(state, en) {
  const t = (zh, english) => (en ? english : zh);
  const stats = state?.usageStats;
  const includeExt = state?.usageIncludeExternal !== false;
  const lifetime = Number(stats?.lifetime_tokens || 0);
  const estimated = Number(stats?.estimated_tokens || 0);
  const unknownCalls = Number(stats?.unknown_usage_calls || 0);
  const totalCalls = Number(stats?.total_calls || 0);
  const peakDay = Number(stats?.peak_daily_tokens || 0);
  const curStreak = Number(stats?.current_streak_days || 0);
  const maxStreak = Number(stats?.longest_streak_days || 0);
  const longestMs = Number(stats?.longest_task_duration_ms || 0);
  const byProv = Array.isArray(stats?.by_provider) ? stats.by_provider : [];
  const origins = stats?.by_source_origin || {};
  const nativeCalls = Number(origins?.mimi_native?.calls || 0);
  const externalCalls = Number(origins?.external_import?.calls || 0);
  const tonePalette = ['var(--sc-accent)', 'var(--sc-ok)', '#8B5CF6', '#0EA5E9', '#E08A1E', 'var(--sc-ink-2)'];

  const barsHtml = byProv.length
    ? byProv.map((row, idx) => {
        const lbl = en ? (row.label_en || row.family) : (row.label_zh || row.family);
        const pct = Math.max(0, Math.min(100, Number(row.share_pct || 0)));
        const barColor = tonePalette[idx % tonePalette.length];
        return `
          <div class="sc-usage-bar-row" data-usage-family="${esc(row.family)}">
            <div class="sc-usage-bar-head">
              <b>${esc(lbl)}</b>
              <span>${esc(formatCompactTokens(row.tokens))} · ${pct.toFixed(1)}%</span>
            </div>
            <div class="sc-usage-track"><i style="width:${pct}%;background:${barColor}"></i></div>
          </div>`;
      }).join('')
    : `<div class="sc-usage-empty">${t('暂无已记录的模型调用，发起对话、子任务或本地推理后将自动计入账本。', 'No recorded calls yet. Conversations, subagents, and local inference will accumulate here.')}</div>`;

  const auditParts = [
    t(`秘秘原生 ${nativeCalls} 次`, `Mimi native ${nativeCalls}`),
    t(`外部导入 ${externalCalls} 次`, `External imported ${externalCalls}`),
  ];
  if (estimated > 0) auditParts.push(t(`字节估算 ${formatCompactTokens(estimated)}`, `Estimated ${formatCompactTokens(estimated)}`));
  if (unknownCalls > 0) auditParts.push(t(`${unknownCalls} 次未返回用量`, `${unknownCalls} calls usage unknown`));

  return `
    <div class="sc-group sc-usage-card" data-sc-universal-usage>
      <div class="sc-usage-hero">
        <div class="sc-usage-hero-main">
          <small>${t('全平台累计 Token · 跨供应商账本', 'Lifetime tokens · Universal Ledger')}</small>
          <strong title="${esc(lifetime.toLocaleString('en-US'))}">${esc(lifetime.toLocaleString('en-US'))}</strong>
          <span class="sc-usage-sub">${esc(auditParts.join(' · '))}${totalCalls > 0 ? '' : ` · ${t('按真实返回统计，不伪造数据', 'Truthful metering · zero fabricated numbers')}`}</span>
        </div>
        <div class="sc-row-actions">
          <button type="button" class="sc-btn sc-btn-xs" data-sc-act="toggle-usage-external" aria-pressed="${String(includeExt)}">${includeExt ? t('含外部 CLI 导入', 'Incl. External CLI') : t('仅秘秘原生', 'Mimi Native Only')}</button>
          <button type="button" class="sc-btn sc-btn-xs" data-sc-act="refresh-usage">${t('刷新', 'Refresh')}</button>
        </div>
      </div>
      <div class="sc-usage-bars">${barsHtml}</div>
      <div class="sc-usage-kpis">
        <div class="sc-usage-kpi"><small>${t('单日峰值', 'Peak day')}</small><b>${esc(peakDay > 0 ? formatCompactTokens(peakDay) : '0')}</b></div>
        <div class="sc-usage-kpi"><small>${t('最长任务', 'Longest task')}</small><b>${esc(formatDurationMs(longestMs, en))}</b></div>
        <div class="sc-usage-kpi"><small>${t('当前连续使用', 'Current streak')}</small><b>${curStreak} ${t('天', 'd')}</b></div>
        <div class="sc-usage-kpi"><small>${t('历史最长连续', 'Longest streak')}</small><b>${maxStreak} ${t('天', 'd')}</b></div>
      </div>
      <div class="sc-usage-note">${esc(en ? (stats?.honesty_note_en || 'Token counts across different models can be summed numerically, but do not represent equivalent compute cost.') : (stats?.honesty_note || '不同模型的 Token 可进行数量汇总，但不代表等量的计算资源消耗。'))}</div>
    </div>`;
}

function renderPrivacySecuritySection(state, en, { privacyHtml = '', connectionsSummary = null } = {}) {
  const t = (zh, english) => (en ? english : zh);
  const envState = state.environments || {};
  const envs = Array.isArray(envState.environments) ? envState.environments : [];
  const activeEnvId = envState.active_environment_id || 'local';
  const activeEnv = envs.find(e => e.env_id === activeEnvId)
    || envState.active_environment
    || envState.local_environment
    || envs[0];
  const tier = activeEnv?.security_tier || {};
  const activeEnvLabel = formatEnvLabel(activeEnv || { env_id: activeEnvId }, en);
  const verifiedControls = Array.isArray(tier.verified_controls) ? tier.verified_controls : [];
  const missingControls = Array.isArray(tier.missing_or_unproven) ? tier.missing_or_unproven : [];
  const controlsHtml = (verifiedControls.length || missingControls.length)
    ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px" data-sc-tier-evidence>`
      + verifiedControls.map(c => `<span class="sc-badge" data-tone="ok" data-evidence-key="${esc(c)}">✓ ${esc(labelOf(SECURITY_EVIDENCE_LABELS, c, en))}</span>`).join('')
      + missingControls.map(c => `<span class="sc-badge" data-tone="warn" data-evidence-key="${esc(c)}">! ${esc(labelOf(SECURITY_EVIDENCE_LABELS, c, en))}</span>`).join('')
      + `</div>`
    : '';
  const tiersList = ['apple_silicon_sep', 'standard_vps', 'hardware_cvm_snp_tdx'];
  const sources = Array.isArray(connectionsSummary?.sources) ? connectionsSummary.sources : [];

  return `
    <div class="sc-group" data-v18-privacy-section>${privacyHtml}</div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('本地保险库', 'Local Vault')}</h4></div>
    <div class="sc-group" data-settings-slot="local_vault" data-sc-vault-slot></div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('数据权限与外部连接', 'Data Permissions & Connections')}</h4></div>
    <div class="sc-group" data-sc-data-permissions>
      ${sources.length
        ? sources.map(src => `<div class="sc-row"><div class="sc-row-text"><b>${esc(labelOf(SOURCE_LABELS, src.source, en))}</b><span>${src.full_ready ? t('已授权就绪', 'Authorized & Ready') : t('未授权或未就绪', 'Not authorized')}</span></div></div>`).join('')
        : `<div class="sc-row"><span class="sc-sub">${t('仅在用户明确授权后访问外部数据源；可随时在连接或下方撤销权限。', 'External data sources are accessed only with explicit authorization.')}</span></div>`}
    </div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('机密计算与安全等级诚实矩阵', 'Confidential Computing & Security Tier Honesty')}</h4></div>
    <div class="sc-group" data-sc-confidential-matrix data-active-env-id="${esc(activeEnv?.env_id || activeEnvId)}">
      <div class="sc-row">
        <div class="sc-row-text">
          <b>${t('当前活动环境安全等级', 'Active Environment Tier')} · ${esc(activeEnvLabel)}</b>
          <span>${esc(en ? (tier.en_summary || '') : (tier.zh_summary || ''))}</span>
          ${controlsHtml}
        </div>
        <div class="sc-row-actions">${renderSecurityTierBadge(tier, en)}</div>
      </div>
      ${tiersList.map(tid => {
        const meta = SECURITY_TIERS[tid];
        return `<div class="sc-row" data-sc-tier-row="${esc(tid)}"><div class="sc-row-text"><b>${esc(en ? meta.en : meta.zh)}</b><span>${tid === 'hardware_cvm_snp_tdx' ? t('仅 Linux + AMD SEV-SNP / Intel TDX 远程证明通过时显示；macOS 绝不冒充', 'Requires verified Linux SEV-SNP/TDX attestation; macOS never upgrades to CVM') : (tid === 'apple_silicon_sep' ? t('需验证 Apple Silicon + FileVault + SIP + SSV', 'Requires verified Apple Silicon + FileVault + SIP + SSV') : t('标准云主机需验证 SSH 固定指纹与磁盘加密', 'Requires SSH pinning & disk encryption'))}</span></div></div>`;
      }).join('')}
    </div>`;
}

function renderAppearanceSection(state, en, { themeMode, colorTheme, presMode } = {}) {
  const t = (zh, english) => (en ? english : zh);
  const sync = state.sync || {};
  return `
    <div class="sc-group" data-v18-theme-controls>
      <div class="sc-row">
        <div class="sc-row-text"><b>${t('明暗外观', 'Theme Mode')}</b><span>${t('支持浅色、跟随系统与纯黑 OLED', 'System, Light, and True Black OLED')}</span></div>
        <div class="sc-row-actions" role="group" aria-label="${t('明暗外观', 'Appearance')}">
          <button type="button" class="v18-choice-btn sc-btn" data-v18-act="theme-mode" data-value="system" aria-pressed="${String(themeMode === 'system')}">${t('跟随系统', 'System')}</button>
          <button type="button" class="v18-choice-btn sc-btn" data-v18-act="theme-mode" data-value="light" aria-pressed="${String(themeMode === 'light')}">${t('浅色', 'Light')}</button>
          <button type="button" class="v18-choice-btn sc-btn" data-v18-act="theme-mode" data-value="dark" aria-pressed="${String(themeMode === 'dark')}">${t('深色 (OLED)', 'Dark (OLED)')}</button>
        </div>
      </div>
      <div class="sc-row">
        <div class="sc-row-text"><b>${t('主题色', 'Color Palette')}</b><span>${t('雾霾蓝 / 静谧紫 (#72246C)', 'Mist Blue / Quiet Violet (#72246C)')}</span></div>
        <div class="sc-row-actions" role="group" aria-label="${t('主题色', 'Color theme')}">
          <button type="button" class="v18-choice-btn sc-btn" data-v18-act="color-theme" data-value="mist-blue" aria-pressed="${String(colorTheme === 'mist-blue')}"><span class="v18-swatch" data-swatch="mist-blue" aria-hidden="true"></span><span>${t('雾霾蓝', 'Mist Blue')}</span></button>
          <button type="button" class="v18-choice-btn sc-btn" data-v18-act="color-theme" data-value="quiet-violet" aria-pressed="${String(colorTheme === 'quiet-violet')}"><span class="v18-swatch" data-swatch="quiet-violet" aria-hidden="true"></span><span>${t('静谧紫', 'Quiet Violet')}</span></button>
        </div>
      </div>
    </div>
    <div class="sc-group" data-v18-presentation-mode>
      <div class="sc-row">
        <div class="sc-row-text"><b>${t('动画与性能模式', 'Animation & Performance Mode')}</b><span>${t('性能模式会关闭磨砂玻璃与复杂动效', 'Performance mode disables glass blur & heavy motion')}</span></div>
        <div class="sc-row-actions" role="group" aria-label="${t('显示模式', 'Presentation mode')}">
          <button type="button" class="v18-choice-btn sc-btn" data-v18-act="presentation-mode" data-value="normal" aria-pressed="${String(presMode === 'normal')}">${t('普通模式', 'Normal')}</button>
          <button type="button" class="v18-choice-btn sc-btn" data-v18-act="presentation-mode" data-value="performance" aria-pressed="${String(presMode === 'performance')}">${t('性能模式', 'Performance')}</button>
        </div>
      </div>
      <div class="sc-row" data-sc-sync-bar>
        <div class="sc-row-text"><b>${t('跨端配置同步 (Mac / iOS / Web)', 'Cross-Client Sync (Mac / iOS / Web)')}</b><span>${t('同步版本', 'Sync v')}${Number(sync.version || 1)} · ${esc(labelOf(SURFACE_LABELS, sync.last_client_surface || 'desktop_web', en))}</span></div>
        <div class="sc-row-actions">
          <button type="button" class="sc-btn sc-btn-primary" data-sc-act="sync-config">${t('同步到后端', 'Sync Now')}</button>
        </div>
      </div>
    </div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('个性化与导入迁移', 'Personalization & Migration')}</h4></div>
    <div class="sc-group" data-settings-slot="${PERSONALIZATION_SLOT_ID}" data-sc-personalization-slot>
      <div class="sc-row">
        <div class="sc-row-text">
          <b>${t('个性化设置', 'Personalization')}</b>
          <span>${t('自定义指令、长期记忆与导入迁移', 'Custom instructions, long-term memory, and workspace migration')}</span>
        </div>
      </div>
    </div>`;
}

function renderConfirmDialog(dialog, en) {
  if (!dialog) return '';
  const t = (zh, english) => (en ? english : zh);
  return `
    <div class="sc-dialog-backdrop" data-sc-confirm-backdrop>
      <div class="sc-confirm-dialog" role="alertdialog" aria-modal="true" data-sc-confirm-dialog="${esc(dialog.action)}">
        <b style="font-size:15px">${esc(en ? dialog.enTitle : dialog.zhTitle)}</b>
        <p style="margin:0;color:var(--sc-ink-2)">${esc(en ? dialog.enBody : dialog.zhBody)}</p>
        <div class="sc-confirm-actions">
          <button type="button" class="sc-btn" data-sc-act="confirm-cancel">${t('取消', 'Cancel')}</button>
          <button type="button" class="sc-btn sc-btn-danger" data-sc-act="confirm-execute">${esc(en ? dialog.enConfirm : dialog.zhConfirm)}</button>
        </div>
      </div>
    </div>`;
}

export function renderSettingsCenterHTML(state, {
  en = false,
  authHtml = '',
  privacyHtml = '',
  commercialHtml = '',
  otaHtml = '',
  aboutHtml = '',
  connectionsSummary = null,
  themeMode = 'system',
  colorTheme = 'mist-blue',
  presMode = 'normal',
} = {}) {
  const t = (zh, english) => (en ? english : zh);
  const active = state.activeSection || 'all';
  const ids = state.identities || {};
  const mimiAcct = ids.mimi_account || {};
  const provIds = ids.model_providers || {};
  const envIds = ids.execution_environments || {};

  const navTabs = [
    { id: 'all', zh: '全部设置', en: 'All' },
    ...SETTINGS_SECTIONS,
  ].map(sec => `
    <button type="button" class="sc-nav-tab" data-sc-act="nav-section" data-section="${esc(sec.id)}" aria-current="${String(active === sec.id)}">${en ? sec.en : sec.zh}</button>
  `).join('');

  const identitiesBar = `
    <div class="sc-identities-bar" data-sc-identities>
      <div class="sc-identity-pill" data-sc-identity="mimi_account">
        <small>${t('① 秘秘账户（可选）', '① Mimi Account (Optional)')}</small>
        <strong>${mimiAcct.signed_in ? esc(mimiAcct.display_name || mimiAcct.account_id || t('已登录', 'Signed in')) : t('未注册亦可完整使用 BYOK 与云电脑', 'Optional — BYOK & Cloud PC work without it')}</strong>
      </div>
      <div class="sc-identity-pill" data-sc-identity="model_providers">
        <small>${t('② 模型供应商账户', '② Model Providers')}</small>
        <strong>${Number(provIds.connected_count || 0)} ${t('个已连接', 'connected')}${provIds.codex_ready ? ' · Codex ✓' : ''}</strong>
      </div>
      <div class="sc-identity-pill" data-sc-identity="execution_environments">
        <small>${t('③ 执行设备', '③ Execution Device')}</small>
        <strong>${esc(!envIds.active_environment_id || envIds.active_environment_id === 'local' ? t('本机', 'Local') : envIds.active_environment_id)} · ${Number(envIds.cloud_pc_count || 0)} ${t('云电脑', 'Cloud PC')}</strong>
      </div>
    </div>`;

  const sectionVisible = id => (active === 'all' || active === id) ? '' : 'hidden';

  const sectionsHtml = `
    <section class="sc-section" data-sc-section="account" ${sectionVisible('account')}>
      <div class="sc-section-head"><h3 class="sc-section-title">1. ${t('账户 · 秘秘账户 / 设备绑定 / 注销', 'Account · Mimi Account / Devices / Deletion')}</h3></div>
      <div class="sc-group" data-v18-auth-section>${authHtml}</div>
    </section>

    <section class="sc-section" data-sc-section="providers" ${sectionVisible('providers')}>
      <div class="sc-section-head"><h3 class="sc-section-title">2. ${t('模型供应商 · 订阅 / API / 自定义与本地', 'Model Providers · Subscriptions / API / Custom & Local')}</h3></div>
      ${renderProvidersSection(state, en)}
    </section>

    <section class="sc-section" data-sc-section="model_roles" ${sectionVisible('model_roles')}>
      <div class="sc-section-head"><h3 class="sc-section-title">3. ${t('模型配置 · 总控 / 辅助 / Worker', 'Model Roles · Coordinator / Auxiliary / Worker')}</h3></div>
      ${renderModelRolesSection(state, en)}
    </section>

    <section class="sc-section" data-sc-section="environments" ${sectionVisible('environments')}>
      <div class="sc-section-head"><h3 class="sc-section-title">4. ${t('执行环境 · 本机 / 云电脑 / 已连接设备', 'Execution Environments · Local / Cloud PC / Devices')}</h3></div>
      ${renderEnvironmentsSection(state, en)}
    </section>

    <section class="sc-section" data-sc-section="privacy_security" ${sectionVisible('privacy_security')}>
      <div class="sc-section-head"><h3 class="sc-section-title">5. ${t('隐私与安全 · 隐私网关 / 权限 / 机密计算', 'Privacy & Security · Gateway / Permissions / Confidential')}</h3></div>
      ${renderPrivacySecuritySection(state, en, { privacyHtml, connectionsSummary })}
    </section>

    <section class="sc-section" data-sc-section="appearance" ${sectionVisible('appearance')}>
      <div class="sc-section-head"><h3 class="sc-section-title">6. ${t('外观 · 主题 / 颜色 / 动画 / 个性化', 'Appearance · Theme / Color / Motion / Personalization')}</h3></div>
      ${renderAppearanceSection(state, en, { themeMode, colorTheme, presMode })}
    </section>

    <section class="sc-section" data-sc-section="official_services" ${sectionVisible('official_services')}>
      <div class="sc-section-head"><h3 class="sc-section-title">7. ${t('官方服务 · Token / 用量 / 余额 / 账单', 'Official Services · Token / Usage / Balance / Billing')}</h3></div>
      ${renderUniversalUsageCard(state, en)}
      <div class="sc-group" data-v18-commercial-section>${commercialHtml}</div>
    </section>

    <section class="sc-section" data-sc-section="updates" ${sectionVisible('updates')}>
      <div class="sc-section-head"><h3 class="sc-section-title">8. ${t('软件更新 · 版本 / 更新 / 回滚', 'Software Updates · Version / Update / Rollback')}</h3></div>
      <div class="sc-group" data-v18-ota-section>${otaHtml}</div>
      ${aboutHtml}
    </section>`;

  return `
    <div class="sc-root" data-settings-variant="A">
      <nav class="sc-nav-glass" aria-label="${t('设置分区', 'Settings sections')}">${navTabs}</nav>
      ${identitiesBar}
      ${sectionsHtml}
      ${renderConfirmDialog(state.confirmDialog, en)}
    </div>`;
}
