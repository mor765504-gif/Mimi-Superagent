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

function renderSecurityTierBadge(tierObj, en) {
  const tierId = tierObj?.tier_id || 'unverified';
  const meta = SECURITY_TIERS[tierId] || SECURITY_TIERS.unverified;
  const label = en ? (tierObj?.en_label || meta.en) : (tierObj?.zh_label || meta.zh);
  return `<span class="sc-badge" data-sc-tier="${esc(tierId)}" data-tone="${esc(meta.tone)}">${esc(label)}</span>`;
}

function renderProvidersSection(state, en) {
  const t = (zh, english) => (en ? english : zh);
  const pState = state.providers || {};
  const byGroup = pState.catalog_by_group || {};
  const codex = pState.codex_auth || {};
  const selectedId = state.selectedProviderId;
  const allKnown = [
    ...(byGroup.subscriptions || []),
    ...(byGroup.api_providers || []),
    ...(byGroup.custom_local || []),
  ];
  const selectedMeta = allKnown.find(p => p.provider_id === selectedId) || null;

  const codexBanner = `
    <div class="sc-row" data-sc-codex-banner>
      <div class="sc-row-main">
        ${renderBrandIconHTML('openai', 'Codex')}
        <div class="sc-row-text">
          <b>${t('Codex CLI / ChatGPT 订阅复用', 'Codex CLI / ChatGPT Subscription Reuse')}</b>
          <span>${codex.ready
            ? `${t('已检测到有效登录', 'Detected active login')}${codex.plan_type ? ` · ${esc(codex.plan_type)}` : ''}${codex.email_masked ? ` · ${esc(codex.email_masked)}` : ''}`
            : (codex.detected
              ? t('检测到 ~/.codex/auth.json 但已过期或未就绪', 'Detected ~/.codex/auth.json but expired or incomplete')
              : t('未检测到本地 ~/.codex/auth.json；可通过 codex login 登录后一键复用', 'No ~/.codex/auth.json detected; sign in via codex login then reuse'))}</span>
        </div>
      </div>
      <div class="sc-row-actions">
        <button type="button" class="sc-btn sc-btn-primary" data-sc-act="reuse-codex">${t('复用 Codex 登录', 'Reuse Codex Auth')}</button>
      </div>
    </div>`;

  const groupHtml = PROVIDER_GROUPS.map(grp => {
    const items = Array.isArray(byGroup[grp.id]) ? byGroup[grp.id] : [];
    const rowsHtml = items.length
      ? items.map(item => {
          const pid = item.provider_id;
          const label = en ? (item.en_name || item.display_name || pid) : (item.zh_name || item.display_name || pid);
          const connected = Boolean(item.connected);
          const ready = Boolean(item.ready);
          const hint = item.credential_hint ? ` · ${esc(item.credential_hint)}` : '';
          const statusBadge = ready
            ? `<span class="sc-badge" data-tone="ok">${t('已连接', 'Connected')}</span>`
            : (connected
              ? `<span class="sc-badge" data-tone="warn">${t('待验证', 'Needs Check')}</span>`
              : `<span class="sc-badge">${t('未连接', 'Not Connected')}</span>`);
          return `
            <div class="sc-row" data-sc-provider="${esc(pid)}" data-sc-group="${esc(grp.id)}">
              <div class="sc-row-main">
                ${renderBrandIconHTML(item.brand_icon || pid, label)}
                <div class="sc-row-text">
                  <b>${esc(label)}</b>
                  <span>${esc(item.protocol || 'openai_chat')} · ${esc(item.default_model || t('未指定模型', 'No default model'))}${hint}</span>
                </div>
              </div>
              <div class="sc-row-actions">
                ${statusBadge}
                <button type="button" class="sc-btn" data-sc-act="select-provider" data-provider-id="${esc(pid)}">${connected ? t('配置', 'Configure') : t('接入', 'Connect')}</button>
                <button type="button" class="sc-btn" data-sc-act="probe-provider" data-provider-id="${esc(pid)}">${t('探测', 'Probe')}</button>
                ${connected ? `<button type="button" class="sc-btn sc-btn-danger" data-sc-act="confirm-disconnect-provider" data-provider-id="${esc(pid)}" data-label="${esc(label)}">${t('断开', 'Remove')}</button>` : ''}
              </div>
            </div>`;
        }).join('')
      : `<div class="sc-row"><span class="sc-sub">${t('暂无已连接供应商，可从下方订阅、API 或本地模型接入。', 'No connected providers yet. Connect a subscription, API key, or local endpoint below.')}</span></div>`;

    return `
      <div class="sc-section-head"><h4 class="sc-section-title">${en ? grp.en : grp.zh}</h4></div>
      <div class="sc-group" data-sc-provider-group="${esc(grp.id)}">
        ${grp.id === 'subscriptions' ? codexBanner : ''}
        ${rowsHtml}
      </div>`;
  }).join('');

  const formPid = selectedMeta?.provider_id || 'custom';
  const formProtocol = selectedMeta?.protocol || 'openai_chat';
  const formBaseUrl = selectedMeta?.base_url ?? selectedMeta?.default_base_url ?? '';
  const formModel = selectedMeta?.default_model || '';
  const formTitle = selectedMeta
    ? `${t('配置供应商：', 'Configure Provider: ')}${en ? (selectedMeta.en_name || formPid) : (selectedMeta.zh_name || formPid)}`
    : t('接入 API Key / 自定义端点 / 本地模型', 'Connect API Key / Custom Endpoint / Local Model');

  return `
    <div class="sc-group">
      <form class="sc-form" data-sc-form="connect-provider">
        <b style="font-size:13px">${esc(formTitle)}</b>
        <div class="sc-field-grid">
          <input class="sc-input" name="provider_id" value="${esc(formPid)}" placeholder="provider_id (e.g. openai, deepseek, custom, ollama)" required>
          <select class="sc-select" name="protocol" aria-label="${t('协议', 'Protocol')}">
            ${['openai_chat', 'openai_responses', 'anthropic_messages', 'gemini_generate', 'codex_responses', 'ollama_native'].map(proto => `<option value="${proto}" ${proto === formProtocol ? 'selected' : ''}>${proto}</option>`).join('')}
          </select>
          <input class="sc-input" name="base_url" value="${esc(formBaseUrl)}" placeholder="Base URL (https://... or http://127.0.0.1:11434/v1)">
          <input class="sc-input" name="model_id" value="${esc(formModel)}" placeholder="${t('模型 ID (如 gpt-5 / qwen2.5:14b)', 'Model ID (e.g. gpt-5)')}" required>
        </div>
        <div class="sc-field-grid">
          <input class="sc-input" type="password" name="api_key" autocomplete="off" placeholder="${t('API Key（本地加密存储 0600，绝不回显明文）', 'API Key (stored 0600 locally, never echoed)')}">
          <input class="sc-input" name="display_name" value="${esc(selectedMeta?.display_name || '')}" placeholder="${t('显示名称（可选）', 'Display name (optional)')}">
        </div>
        <div style="display:flex;justify-content:flex-end;gap:8px">
          <button type="submit" class="sc-btn sc-btn-primary" data-sc-act="save-provider">${t('保存并连接', 'Save & Connect')}</button>
        </div>
      </form>
    </div>
    ${groupHtml}`;
}

function renderModelRolesSection(state, en) {
  const t = (zh, english) => (en ? english : zh);
  const mr = state.modelRoles || {};
  const roles = mr.roles || {};
  const byGroup = state.providers?.catalog_by_group || {};
  const providerChoices = [
    ...(byGroup.subscriptions || []),
    ...(byGroup.api_providers || []),
    ...(byGroup.custom_local || []),
  ];
  const roleOrder = ['coordinator', 'auxiliary', 'worker'];

  const rowsHtml = roleOrder.map(rid => {
    const r = roles[rid] || { role_id: rid, provider_id: 'openai-codex', model_id: 'gpt-5.3-codex', reasoning_effort: 'medium' };
    const title = en ? (r.en_label || rid) : (r.zh_label || rid);
    const desc = en ? (r.en_desc || '') : (r.zh_desc || '');
    return `
      <div class="sc-row" data-sc-role="${esc(rid)}">
        <div class="sc-row-main">
          ${renderBrandIconHTML(r.provider_id, title)}
          <div class="sc-row-text">
            <b>${esc(title)}</b>
            <span>${esc(desc)}</span>
          </div>
        </div>
        <div class="sc-row-actions">
          <select class="sc-select" style="width:auto;min-width:128px" data-sc-role-provider="${esc(rid)}" aria-label="${esc(title)} provider">
            ${providerChoices.map(p => `<option value="${esc(p.provider_id)}" ${p.provider_id === r.provider_id ? 'selected' : ''}>${esc(en ? (p.en_name || p.provider_id) : (p.zh_name || p.provider_id))}</option>`).join('')}
          </select>
          <input class="sc-input" style="width:140px" data-sc-role-model="${esc(rid)}" value="${esc(r.model_id || '')}" aria-label="${esc(title)} model">
          <button type="button" class="sc-btn" data-sc-act="resolve-role" data-role-id="${esc(rid)}">${t('验证路由', 'Test Route')}</button>
        </div>
      </div>`;
  }).join('');

  const routeBox = mr.lastResolvedRoute
    ? `<div class="sc-row" data-sc-resolved-route><span class="sc-sub">${t('路由解析成功：', 'Resolved route: ')}<b>${esc(mr.lastResolvedRoute.role_id)}</b> → ${esc(mr.lastResolvedRoute.provider_id)} / ${esc(mr.lastResolvedRoute.model_id)} (${esc(mr.lastResolvedRoute.auth_source)}${mr.lastResolvedRoute.used_fallback ? ` · fallback: ${esc(mr.lastResolvedRoute.fallback_reason)}` : ''})</span></div>`
    : (mr.routeError
      ? `<div class="sc-row" data-sc-route-error><span class="sc-sub" style="color:var(--sc-danger)">${esc(mr.routeError)}</span></div>`
      : '');

  return `
    <div class="sc-group">
      ${rowsHtml}
      ${routeBox}
      <div class="sc-row">
        <span class="sc-sub">${t('版本', 'Version')} v${Number(mr.version || 0)} · ${t('按角色实际解析推理后端，不静默降级', 'Resolves real provider route per role without silent swaps')}</span>
        <button type="button" class="sc-btn sc-btn-primary" data-sc-act="save-model-roles">${t('保存模型分工', 'Save Model Roles')}</button>
      </div>
    </div>`;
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
    const caps = env.capabilities || {};
    const capsText = ['shell', 'files', 'browser', 'gui']
      .map(c => `${c}:${caps[c] ? '✓' : '✗'}`)
      .join(' · ');
    return `
      <div class="sc-row" data-sc-env="${esc(env.env_id)}" data-sc-env-kind="${esc(env.kind)}">
        <div class="sc-row-main">
          <div class="sc-row-text">
            <b>${esc(env.label)} ${isActive ? `<span class="sc-badge" data-tone="accent">${t('当前活动', 'Active')}</span>` : ''}</b>
            <span>${esc(env.status)} · ${esc(env.os_name || '?')}/${esc(env.arch || '?')} · ${esc(capsText)}</span>
            <div style="margin-top:4px">${renderSecurityTierBadge(env.security_tier, en)}</div>
          </div>
        </div>
        <div class="sc-row-actions">
          ${!isActive ? `<button type="button" class="sc-btn sc-btn-primary" data-sc-act="set-active-env" data-env-id="${esc(env.env_id)}">${t('设为活动', 'Use')}</button>` : ''}
          ${isLocal
            ? `<button type="button" class="sc-btn" data-sc-act="probe-local">${t('探测本机安全', 'Probe Local')}</button>`
            : `
              <button type="button" class="sc-btn" data-sc-act="probe-cloud" data-env-id="${esc(env.env_id)}">${t('探测', 'Probe')}</button>
              <button type="button" class="sc-btn" data-sc-act="install-cloud" data-env-id="${esc(env.env_id)}">${t('安装', 'Install')}</button>
              <button type="button" class="sc-btn" data-sc-act="${env.status === 'running' ? 'stop-cloud' : 'start-cloud'}" data-env-id="${esc(env.env_id)}">${env.status === 'running' ? t('停止', 'Stop') : t('启动', 'Start')}</button>
              <button type="button" class="sc-btn" data-sc-act="pair-cloud" data-env-id="${esc(env.env_id)}">${t('配对', 'Pair')}</button>
              <button type="button" class="sc-btn" data-sc-act="open-desktop" data-env-id="${esc(env.env_id)}">${t('远程桌面', 'Desktop')}</button>
              ${env.install_job_id ? `<button type="button" class="sc-btn sc-btn-danger" data-sc-act="confirm-rollback-cloud" data-env-id="${esc(env.env_id)}" data-label="${esc(env.label)}">${t('回滚', 'Rollback')}</button>` : ''}
              <button type="button" class="sc-btn sc-btn-danger" data-sc-act="confirm-remove-cloud" data-env-id="${esc(env.env_id)}" data-label="${esc(env.label)}">${t('移除', 'Remove')}</button>
            `}
        </div>
      </div>`;
  }).join('');

  const desktop = envState.activeDesktop;
  const desktopHtml = desktop ? `
    <div class="sc-desktop-viewport" data-sc-remote-desktop="${esc(desktop.env_id)}">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
        <b>${t('远程桌面视口', 'Remote Desktop Viewport')} · ${esc(desktop.env_id)}</b>
        <span class="sc-badge" data-tone="${desktop.supported ? 'ok' : 'warn'}">${desktop.supported ? esc(desktop.transport) : esc(desktop.reason || 'GUI_UNSUPPORTED')}</span>
      </div>
      <div class="sc-desktop-canvas">
        ${desktop.supported
          ? `<span>${t('视口', 'Viewport')}: ${Number(desktop.viewport?.width || 0)}×${Number(desktop.viewport?.height || 0)} · ${desktop.frame ? `Frame #${desktop.frame.frame_seq} (${esc(desktop.frame.content_sha256?.slice(0, 12) || '')})` : t('等待首帧推流', 'Waiting for frame readback')}</span>`
          : `<span>${t('当前无头环境不支持 GUI 远程桌面（不伪造画面）', 'Headless environment does not support GUI desktop')}</span>`}
      </div>
      ${desktop.supported ? `
        <form class="sc-field-grid" data-sc-form="desktop-input" data-env-id="${esc(desktop.env_id)}">
          <input class="sc-input" name="x" type="number" value="120" min="0" placeholder="X">
          <input class="sc-input" name="y" type="number" value="80" min="0" placeholder="Y">
          <button type="submit" class="sc-btn sc-btn-primary" data-sc-act="desktop-click" data-env-id="${esc(desktop.env_id)}">${t('发送点击并回读', 'Send Click & Readback')}</button>
        </form>` : ''}
      ${desktop.last_input_receipt ? `<span class="sc-sub" data-sc-desktop-receipt>${t('输入回执', 'Input receipt')}: #${desktop.last_input_receipt.input_seq} · ack=${String(desktop.last_input_receipt.acked)} · ${esc(JSON.stringify(desktop.last_input_receipt.echo))}</span>` : ''}
    </div>` : '';

  const run = envState.activeRun;
  const runHtml = `
    <div class="sc-row" data-sc-run-continuity>
      <div class="sc-row-text">
        <b>${t('后台任务断线重连连续性', 'Reconnectable Background Run Continuity')}</b>
        <span data-sc-run-status>${run
          ? `${esc(run.run_id)} · ${esc(run.status)} · seq=${Number(run.seq || 0)} · connected=${String(run.client_connected)} · events=${Number(run.total_events || run.events?.length || 0)}`
          : t('在活动环境启动后台任务，客户端断线后任务不中断，重连可补全全部事件。', 'Start a background run on active environment; continues across client disconnect & reconnect.')}</span>
      </div>
      <div class="sc-row-actions">
        <button type="button" class="sc-btn" data-sc-act="start-run">${t('启动后台任务', 'Start Run')}</button>
        ${run ? `<button type="button" class="sc-btn" data-sc-act="disconnect-run">${t('模拟断线', 'Disconnect')}</button><button type="button" class="sc-btn sc-btn-primary" data-sc-act="reconnect-run">${t('重连回读', 'Reconnect')}</button>` : ''}
      </div>
    </div>`;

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
      ${runHtml}
    </div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('云电脑 SSH 导入（严禁上传私钥原文，仅使用 known_hosts 固定指纹）', 'Cloud PC SSH Import (Pinned known_hosts, no raw private keys)')}</h4></div>
    <div class="sc-group">
      <form class="sc-form" data-sc-form="import-cloud">
        <div class="sc-field-grid">
          <input class="sc-input" name="host" placeholder="Host (e.g. cloud.example.com)" required>
          <input class="sc-input" name="username" placeholder="SSH Username (e.g. ubuntu)" required>
          <input class="sc-input" name="port" type="number" value="22" min="1" max="65535" placeholder="Port">
          <input class="sc-input" name="known_hosts_path" placeholder="known_hosts path (e.g. ~/.ssh/known_hosts)" required>
          <input class="sc-input" name="ssh_identity_path" placeholder="SSH identity path (optional)">
          <input class="sc-input" name="label" placeholder="${t('名称标签（可选）', 'Label (optional)')}">
        </div>
        <div style="display:flex;justify-content:flex-end">
          <button type="submit" class="sc-btn sc-btn-primary">${t('导入云电脑', 'Import Cloud PC')}</button>
        </div>
      </form>
    </div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('其他已连接设备', 'Other Connected Devices')}</h4></div>
    <div class="sc-group" data-sc-paired-devices>${pairedHtml}</div>`;
}

function renderPrivacySecuritySection(state, en, { privacyHtml = '', connectionsSummary = null } = {}) {
  const t = (zh, english) => (en ? english : zh);
  const localEnv = state.environments?.local_environment || state.environments?.environments?.[0];
  const tier = localEnv?.security_tier || {};
  const tiersList = ['apple_silicon_sep', 'standard_vps', 'hardware_cvm_snp_tdx'];
  const sources = Array.isArray(connectionsSummary?.sources) ? connectionsSummary.sources : [];

  return `
    <div class="sc-group" data-v18-privacy-section>${privacyHtml}</div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('数据权限与外部连接', 'Data Permissions & Connections')}</h4></div>
    <div class="sc-group" data-sc-data-permissions>
      ${sources.length
        ? sources.map(src => `<div class="sc-row"><div class="sc-row-text"><b>${esc(src.source)}</b><span>${src.full_ready ? t('已授权就绪', 'Authorized & Ready') : t('未授权或未就绪', 'Not authorized')}</span></div></div>`).join('')
        : `<div class="sc-row"><span class="sc-sub">${t('仅在用户明确授权后访问外部数据源；可随时在连接或下方撤销权限。', 'External data sources are accessed only with explicit authorization.')}</span></div>`}
    </div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('机密计算与安全等级诚实矩阵', 'Confidential Computing & Security Tier Honesty')}</h4></div>
    <div class="sc-group" data-sc-confidential-matrix>
      <div class="sc-row">
        <div class="sc-row-text">
          <b>${t('当前活动环境安全等级', 'Active Environment Tier')}</b>
          <span>${esc(en ? (tier.en_summary || '') : (tier.zh_summary || ''))}</span>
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
        <div class="sc-row-text"><b>${t('跨端配置同步 (Mac / iOS / Web)', 'Cross-Client Sync (Mac / iOS / Web)')}</b><span>${t('同步版本', 'Sync v')}${Number(sync.version || 1)} · ${esc(sync.last_client_surface || 'desktop_web')}</span></div>
        <div class="sc-row-actions">
          <button type="button" class="sc-btn sc-btn-primary" data-sc-act="sync-config">${t('同步到后端', 'Sync Now')}</button>
        </div>
      </div>
    </div>
    <div class="sc-section-head"><h4 class="sc-section-title">${t('个性化与导入迁移 (Track 4 挂载槽)', 'Personalization (Import & Migration Mount Slot)')}</h4></div>
    <div class="sc-group" data-settings-slot="${PERSONALIZATION_SLOT_ID}" data-sc-personalization-slot>
      <div class="sc-row">
        <div class="sc-row-text">
          <b>${t('设置 > 个性化', 'Settings > Personalization')}</b>
          <span>${t('等待导入与迁移模块挂载 (Import & Migration slot ready)', 'Ready for Import & Migration module mount')}</span>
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
        <strong>${esc(envIds.active_environment_id || 'local')} · ${Number(envIds.cloud_pc_count || 0)} ${t('云电脑', 'Cloud PC')}</strong>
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
