import { language, mapUserError } from '../../shared/i18n.js';
import {
  OFFICIAL_CNY_TARIFF,
  decimalToMicros,
  formatFen,
  formatMicros,
  projectBillingSummary,
} from '../../shared/workshop/quota.js';

export const ALLOWED_COMMERCIAL_SURFACES = Object.freeze([
  'first_run_service_picker',
  'model_settings_balance',
  'cloud_buying_advisor',
]);

export const DENIED_COMMERCIAL_SURFACES = Object.freeze([
  'chat',
  'research',
  'genui',
  'task_result',
]);

export const OFFICIAL_T0_DISCLOSURE = '官方T0付费服务';
export const CLOUD_REFERRAL_DISCLOSURE = '腾讯云推广链接，可能获得佣金';
const VERIFIED_REFERRAL_STATUSES = new Set(['VERIFIED_REFERRAL', 'AUTHORIZED', 'ACTIVE', 'VERIFIED']);

export const NEUTRAL_CLOUD_ALTERNATIVES = Object.freeze([
  Object.freeze({
    id: 'tencent_cloud_direct',
    zhLabel: '腾讯云官方选购入口（无返佣直连）',
    enLabel: 'Tencent Cloud Direct (Non-Referral)',
    url: 'https://cloud.tencent.com/product/cvm',
    lighthouseUrl: 'https://cloud.tencent.com/product/lighthouse',
  }),
  Object.freeze({
    id: 'byo_mac',
    zhLabel: '使用自己的 Mac (BYO Mac)',
    enLabel: 'Use Your Own Mac (BYO Mac)',
  }),
  Object.freeze({
    id: 'byo_server',
    zhLabel: '使用自己的服务器 (BYO Server)',
    enLabel: 'Use Your Own Server (BYO Server)',
  }),
  Object.freeze({
    id: 'other_clouds',
    zhLabel: '其他云厂商或自定义供应商（自行直购）',
    enLabel: 'Other Cloud or Custom Provider (Direct)',
  }),
]);

const SERVICE_MODES = new Set(['official_t0', 'byok', 'self_hosted']);
const HOST_MODES = new Set(['local', 'remote']);
const PRESET_TOPUP_FEN = Object.freeze([1000, 5000, 10000]);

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

function makeKey(prefix = 'comm') {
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

function safeHref(raw) {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  return /^https?:\/\//i.test(trimmed) ? trimmed : '';
}

export function isCommercialSurfaceAllowed(surface) {
  if (typeof surface !== 'string') return false;
  const s = surface.trim();
  if (DENIED_COMMERCIAL_SURFACES.includes(s)) return false;
  return ALLOWED_COMMERCIAL_SURFACES.includes(s);
}

export function createCommercialState(overrides = {}) {
  return {
    loaded: false,
    loading: false,
    unavailableReason: null,
    activeRoute: {
      service_mode: 'byok',
      host_mode: 'local',
      provider: 'openai',
      model: '',
      remote_endpoint: '',
      configured: false,
      offline_capable: true,
    },
    picker: {
      service_mode: 'byok',
      host_mode: 'local',
      provider: 'openai',
      model: 'gpt-4o-mini',
      remote_endpoint: '',
      official_confirmed: false,
      skip_optional_imports: false,
      skip_mcp: false,
      skip_memory: false,
      status: 'idle',
      error: null,
      result: null,
    },
    flags: {
      official_t0: true,
      cloud_referral: true,
      commercial_recommendations: true,
    },
    purePlugin: {
      installed: false,
      enabled: false,
      version: '1.0.0',
      license: 'MIT',
    },
    usage: {
      currency: 'CNY',
      tariff: {
        version: 'v1',
        model: OFFICIAL_CNY_TARIFF.model,
        use_official_cny_defaults: true,
      },
      hosted_balance: null,
      pending_settlement: null,
      items: [],
    },
    invoices: [],
    orders: [],
    referral: {
      status: 'WAIT_REFERRAL',
      cps_active: false,
      referral_url: null,
      disclosure: CLOUD_REFERRAL_DISCLOSURE,
    },
    redeemStatus: null,
    topupStatus: null,
    actionError: null,
    ...overrides,
  };
}

function normalizeCommercialSnapshot(state, data) {
  if (!data || typeof data !== 'object') return state;
  const activeRoute = data.active_route || data.state?.active_route || data.first_run_flow?.active_route || data.preserved?.active_route || data.result?.route;
  if (activeRoute && typeof activeRoute === 'object') {
    state.activeRoute = { ...state.activeRoute, ...activeRoute };
  }
  const effFlags = data.effective_flags || data.presentation?.effective_flags || data.result?.effective_flags || data.pure?.effective_flags;
  if (effFlags && typeof effFlags === 'object') {
    state.flags = { ...state.flags, ...effFlags };
  }
  if (data.pure && typeof data.pure === 'object') {
    const pureEnabled = Boolean(data.pure.pure_enabled ?? data.pure.enabled);
    const pureInstalled = Boolean(data.pure.installed ?? data.pure.pure_enabled ?? data.pure.enabled);
    state.purePlugin = {
      ...state.purePlugin,
      ...data.pure,
      enabled: pureEnabled,
      installed: pureInstalled,
    };
    if (pureEnabled) {
      state.flags.commercial_recommendations = false;
      state.flags.cloud_referral = false;
    }
  }
  if (data.pure_mode && typeof data.pure_mode === 'object') {
    const pureEnabled = Boolean(data.pure_mode.pure_enabled ?? data.pure_mode.enabled);
    state.purePlugin.enabled = pureEnabled;
    if (data.pure_mode.installed !== undefined || data.pure_mode.pure_enabled !== undefined || data.pure_mode.enabled !== undefined) {
      state.purePlugin.installed = Boolean(data.pure_mode.installed ?? data.pure_mode.pure_enabled ?? data.pure_mode.enabled);
    }
    if (pureEnabled) {
      state.flags.commercial_recommendations = false;
      state.flags.cloud_referral = false;
    }
  }
  if (data.pure_plugin && typeof data.pure_plugin === 'object') {
    state.purePlugin = { ...state.purePlugin, ...data.pure_plugin };
  }
  if (data.usage && typeof data.usage === 'object') {
    state.usage = { ...state.usage, ...data.usage };
  }
  const bal = data.balance || data.preserved?.balance;
  if (bal && typeof bal === 'object') {
    const cur = bal.currency || state.usage?.currency || 'CNY';
    state.usage = {
      ...state.usage,
      currency: cur,
      hosted_balance: {
        ...(state.usage?.hosted_balance || {}),
        billing_mode: 'hosted',
        status: 'available',
        currency: cur,
        ...(bal.paid_balance_micro != null ? { paid_balance_micros: bal.paid_balance_micro } : {}),
        ...(bal.promo_credit_micro != null ? { promo_balance_micros: bal.promo_credit_micro } : {}),
      },
      ...(bal.reserved_micro != null ? {
        pending_settlement: {
          currency: cur,
          pending_settlement_micros: bal.reserved_micro,
          count: bal.reserved_micro > 0 ? 1 : 0,
        },
      } : {}),
    };
  }
  if (Array.isArray(data.invoices)) state.invoices = data.invoices;
  if (Array.isArray(data.orders)) state.orders = data.orders;
  if (Array.isArray(data.preserved?.orders)) state.orders = data.preserved.orders;
  const ref = data.referral || data.tencent_referral;
  if (ref && typeof ref === 'object') {
    state.referral = { ...state.referral, ...ref };
  }
  if (data.payment_availability && data.payment_availability.live_available === false) {
    state.paymentAvailability = data.payment_availability;
  }
  state.loaded = true;
  state.unavailableReason = null;
  return state;
}

function formatMoneyValue(obj, currency = 'CNY') {
  if (!obj || typeof obj !== 'object') return null;
  if (obj.amount_micros != null) return formatMicros(obj.amount_micros, obj.currency || currency);
  if (obj.amount_fen != null) return formatFen(obj.amount_fen, obj.currency || currency);
  if (typeof obj.amount_decimal === 'string') {
    const m = decimalToMicros(obj.amount_decimal);
    if (m !== null) return formatMicros(m, obj.currency || currency);
  }
  return null;
}

export function renderFirstRunServicePicker(stateInput, options = {}) {
  const surface = options.surface || 'first_run_service_picker';
  if (!isCommercialSurfaceAllowed(surface)) return '';

  const doc = options.doc || globalThis.document;
  const en = isEn(options, doc);
  const t = (zh, english) => (en ? english : zh);
  const s = stateInput || createCommercialState();
  const picker = s.picker || createCommercialState().picker;
  const pureEnabled = Boolean(s.purePlugin?.enabled);
  const promoVisible = !pureEnabled && s.flags?.commercial_recommendations !== false && s.flags?.official_t0 !== false;
  const selectedMode = SERVICE_MODES.has(picker.service_mode) ? picker.service_mode : 'byok';
  const hostMode = HOST_MODES.has(picker.host_mode) ? picker.host_mode : 'local';
  const isOfficial = selectedMode === 'official_t0';
  const isSelfHosted = selectedMode === 'self_hosted';
  const isByok = selectedMode === 'byok';
  const activeIsT0 = s.activeRoute?.service_mode === 'official_t0';

  const tariffCached = formatFen(OFFICIAL_CNY_TARIFF.cached_input_per_1m_fen, 'CNY');
  const tariffUncached = formatFen(OFFICIAL_CNY_TARIFF.uncached_input_per_1m_fen, 'CNY');
  const tariffOutput = formatFen(OFFICIAL_CNY_TARIFF.output_per_1m_fen, 'CNY');
  const firstTopup = OFFICIAL_CNY_TARIFF.first_topup_label;

  const officialSection = promoVisible
    ? `<button type="button" class="v18-choice-btn" style="min-height:44px;flex-direction:column;align-items:flex-start;text-align:left;padding:10px 12px" data-picker-act="mode" data-value="official_t0" aria-pressed="${String(isOfficial)}">
        <b>${t('使用秘秘官方服务', 'Use Official Mimi Service')}</b>
        <span style="font-size:12px;color:var(--ink-3)">${esc(OFFICIAL_T0_DISCLOSURE)} · ${t(`缓存 ${tariffCached} / 未缓存 ${tariffUncached} / 输出 ${tariffOutput} 每百万 token · 首充 ${firstTopup}`, `Cached ${tariffCached} / Uncached ${tariffUncached} / Output ${tariffOutput} per 1M · First top-up ${firstTopup}`)}</span>
      </button>`
    : `<div class="v18-notice-box" data-picker-promo-suppressed="true">
        <span>${t('已开启纯净模式或关闭商业推荐：默认优先使用自带模型或自部署服务，无推广提示。', 'Pure mode or recommendation opt-out active: promotional placements are hidden.')}</span>
        ${activeIsT0 ? `<span>${t('你当前已启用的官方 T0 路由与已充值余额保持不变。', 'Your existing Official T0 route and paid balance remain preserved.')}</span>` : ''}
      </div>`;

  const modeDetails = isOfficial
    ? `<div class="v18-notice-box" data-picker-official-gate>
        <b>${esc(OFFICIAL_T0_DISCLOSURE)} · ${t('需明确确认后启用', 'Explicit confirmation required')}</b>
        <span>${t('官方服务按真实用量扣费，离线时不会绕过配额校验；不会自动扣款或自动充值。', 'Official service bills actual usage, does not bypass quota checks offline, and never auto-charges.')}</span>
        <label style="display:flex;align-items:center;gap:8px;min-height:44px;cursor:pointer">
          <input type="checkbox" data-picker-input="official-confirm" ${picker.official_confirmed ? 'checked' : ''} />
          <span>${t('我已了解官方T0付费服务费率，确认切换到官方服务', 'I understand the Official T0 paid tariff and confirm switching')}</span>
        </label>
      </div>`
    : isByok
      ? `<div class="v18-settings-group" data-picker-byok-fields>
          <p class="ro" style="margin:0;font-size:12.5px;color:var(--ink-2)">${t('无需邀请码，无需官方账号；支持离线使用本地模型或自定义供应商。', 'No invite code or official account required; supports local offline models or custom providers.')}</p>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12.5px">
            <span>${t('模型供应商', 'Model provider')}</span>
            <input type="text" data-picker-input="provider" value="${esc(picker.provider || 'openai')}" placeholder="openai / deepseek / ollama" style="min-height:44px;padding:8px 12px;border-radius:12px;border:1px solid var(--line);background:var(--mist);color:var(--ink)" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12.5px">
            <span>${t('模型名称（可选）', 'Model name (optional)')}</span>
            <input type="text" data-picker-input="model" value="${esc(picker.model || '')}" placeholder="gpt-4o-mini / qwen2.5" style="min-height:44px;padding:8px 12px;border-radius:12px;border:1px solid var(--line);background:var(--mist);color:var(--ink)" />
          </label>
        </div>`
      : `<div class="v18-settings-group" data-picker-self-hosted-fields>
          <p class="ro" style="margin:0;font-size:12.5px;color:var(--ink-2)">${t('连接你自己的秘秘服务实例；无需邀请码，保留自有数据控制权。', 'Connect your own Mimi instance; no invite code required.')}</p>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12.5px">
            <span>${t('自部署服务地址', 'Self-hosted endpoint URL')}</span>
            <input type="url" data-picker-input="remote-endpoint" value="${esc(picker.remote_endpoint || '')}" placeholder="https://mimi.example.com" style="min-height:44px;padding:8px 12px;border-radius:12px;border:1px solid var(--line);background:var(--mist);color:var(--ink)" />
          </label>
        </div>`;

  const statusHtml = picker.error
    ? `<div class="v18-notice-box" role="alert" data-picker-error style="border-color:var(--bad)">${esc(picker.error)}</div>`
    : picker.status === 'ready'
      ? `<div class="v18-notice-box" role="status" data-picker-ready style="border-color:var(--ok)">${t('已完成服务模式配置，所有现有任务与会话均完整保留。', 'Service mode configured; existing tasks and history are preserved.')}</div>`
      : '';

  return `<section class="v18-settings-group" data-first-run-service-picker data-surface="${esc(surface)}">
    <div style="display:flex;flex-direction:column;gap:4px">
      <h2 style="margin:0;font-size:18px">${t('选择你的秘秘运行方式', 'Choose how Mimi runs')}</h2>
      <p style="margin:0;font-size:13px;color:var(--ink-2)">${t('随时可无损切换，无需配置工程路径，也无需邀请码即可使用自带模型或自部署服务。', 'Switch anytime without losing data; no engineering paths or invite codes required for BYOK or self-hosted.')}</p>
    </div>
    <div class="v18-settings-group" role="group" aria-label="${t('服务模式', 'Service mode')}" style="margin:0">
      ${officialSection}
      <button type="button" class="v18-choice-btn" style="min-height:44px;flex-direction:column;align-items:flex-start;text-align:left;padding:10px 12px" data-picker-act="mode" data-value="byok" aria-pressed="${String(isByok)}">
        <b>${t('使用自己的模型', 'Use Your Own Model (BYOK)')}</b>
        <span style="font-size:12px;color:var(--ink-3)">${t('免邀请码 · 直接填入自己的模型配置，费用由自有供应商结算', 'No invite code · Use your own model provider')}</span>
      </button>
      <button type="button" class="v18-choice-btn" style="min-height:44px;flex-direction:column;align-items:flex-start;text-align:left;padding:10px 12px" data-picker-act="mode" data-value="self_hosted" aria-pressed="${String(isSelfHosted)}">
        <b>${t('连接自部署秘秘', 'Connect Self-Hosted Mimi')}</b>
        <span style="font-size:12px;color:var(--ink-3)">${t('免邀请码 · 连接自建节点或私有工作区', 'No invite code · Connect your own host or server')}</span>
      </button>
    </div>
    <div class="d-h" style="margin:4px 0 0">${t('运行环境', 'Host environment')}</div>
    <div class="v18-seg-row" role="group" aria-label="${t('运行环境', 'Host environment')}">
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-picker-act="host" data-value="local" aria-pressed="${String(hostMode === 'local')}">${t('本机', 'Local')}</button>
      <button type="button" class="v18-choice-btn" style="min-height:44px" data-picker-act="host" data-value="remote" aria-pressed="${String(hostMode === 'remote')}">${t('远程', 'Remote')}</button>
    </div>
    ${modeDetails}
    <div class="d-h" style="margin:4px 0 0">${t('可选步骤（可全部跳过）', 'Optional steps (all skippable)')}</div>
    <div class="v18-notice-box" style="margin:0">
      <label style="display:flex;align-items:center;gap:8px;min-height:44px;cursor:pointer">
        <input type="checkbox" data-picker-input="skip-imports" ${picker.skip_optional_imports ? 'checked' : ''} />
        <span>${t('跳过导入已有配置', 'Skip importing existing setup')}</span>
      </label>
      <label style="display:flex;align-items:center;gap:8px;min-height:44px;cursor:pointer">
        <input type="checkbox" data-picker-input="skip-mcp" ${picker.skip_mcp ? 'checked' : ''} />
        <span>${t('跳过 MCP 工具配置', 'Skip MCP tool setup')}</span>
      </label>
      <label style="display:flex;align-items:center;gap:8px;min-height:44px;cursor:pointer">
        <input type="checkbox" data-picker-input="skip-memory" ${picker.skip_memory ? 'checked' : ''} />
        <span>${t('跳过记忆初始化', 'Skip memory setup')}</span>
      </label>
    </div>
    ${statusHtml}
    <div style="display:flex;flex-wrap:wrap;gap:8px">
      <button type="button" class="v18-choice-btn" style="min-height:44px;flex:1 1 160px;background:var(--primary-solid, var(--accent));color:var(--on-primary-solid, #fff)" data-picker-act="submit" ${picker.status === 'submitting' ? 'disabled' : ''}>${picker.status === 'submitting' ? t('保存中…', 'Saving…') : t('确认并继续', 'Confirm & Continue')}</button>
      <button type="button" class="v18-choice-btn" style="min-height:44px;flex:1 1 140px" data-picker-act="skip-all">${t('跳过可选步骤开始', 'Skip Optional & Start')}</button>
    </div>
  </section>`;
}

export function renderCommercialSettingsHTML(stateInput, options = {}) {
  if (options?.surface && !isCommercialSurfaceAllowed(options.surface)) {
    return '';
  }

  const doc = options.doc || globalThis.document;
  const en = isEn(options, doc);
  const t = (zh, english) => (en ? english : zh);
  const s = stateInput || createCommercialState();
  const pureEnabled = Boolean(s.purePlugin?.enabled);
  const commercialOn = s.flags?.commercial_recommendations !== false && !pureEnabled;
  const activeIsT0 = s.activeRoute?.service_mode === 'official_t0';
  const summary = projectBillingSummary(s.usage);

  const tariffCached = summary?.tariff?.cached_input || formatFen(OFFICIAL_CNY_TARIFF.cached_input_per_1m_fen, 'CNY');
  const tariffUncached = summary?.tariff?.uncached_input || formatFen(OFFICIAL_CNY_TARIFF.uncached_input_per_1m_fen, 'CNY');
  const tariffOutput = summary?.tariff?.output || formatFen(OFFICIAL_CNY_TARIFF.output_per_1m_fen, 'CNY');
  const firstTopup = summary?.tariff?.first_topup || OFFICIAL_CNY_TARIFF.first_topup_label;

  const paidStr = summary?.buckets?.paid ?? t('未连接 / 未知', 'Unavailable / Unknown');
  const promoStr = summary?.buckets?.promo ?? t('未连接 / 未知', 'Unavailable / Unknown');
  const pendingStr = summary?.pending?.amount
    ? `${summary.pending.amount}${summary.pending.count != null ? ` (${summary.pending.count})` : ''}`
    : t('无待结算或未连接', 'None or unavailable');
  const t0Spend = summary?.separation?.official_t0?.total ?? t('暂无记录', 'No records');
  const byokSpend = summary?.separation?.byok?.total ?? t('暂无记录', 'No records');

  const ledgerRows = Array.isArray(s.usage?.items) && s.usage.items.length
    ? s.usage.items.slice(0, 6).map(item => {
      const cur = item.currency || s.usage?.currency || 'CNY';
      const amt = item.cost_micros != null
        ? formatMicros(item.cost_micros, cur)
        : item.cost_fen != null
          ? formatFen(item.cost_fen, cur)
          : t('费用未知', 'Cost unknown');
      const modeLabel = String(item.billing_mode || '').toLowerCase() === 'byok' ? 'BYOK' : t('官方 T0', 'Official T0');
      const kindMap = {
        redemption: t('兑换入账', 'Redemption'),
        topup: t('充值入账', 'Top-up'),
        settle: t('用量结算', 'Usage Settle'),
        reserve: t('预占扣减', 'Reserve'),
        release: t('预占释放', 'Release'),
        refund: t('退款', 'Refund'),
      };
      const label = kindMap[item.entry_type] || item.provider || item.entry_type || 'ledger';
      return `<div class="v18-about-link" style="min-height:44px;cursor:default"><span>${esc(label)} · ${esc(modeLabel)}</span><span>${esc(amt)}</span></div>`;
    }).join('')
    : `<p class="ro" style="margin:0;font-size:12.5px;color:var(--ink-3)">${t('暂无账本明细，连接服务端后将显示真实用量记录。', 'No ledger entries yet; live usage records appear when connected.')}</p>`;

  const invoiceRows = Array.isArray(s.invoices) && s.invoices.length
    ? s.invoices.slice(0, 4).map(inv => {
      const amt = formatMoneyValue(inv, 'CNY') || t('金额未知', 'Amount unknown');
      return `<div class="v18-about-link" style="min-height:44px;cursor:default"><span>${esc(inv.invoice_id || inv.order_id || 'invoice')} · ${esc(inv.status || 'issued')}</span><span>${esc(amt)}</span></div>`;
    }).join('')
    : `<p class="ro" style="margin:0;font-size:12.5px;color:var(--ink-3)">${t('暂无发票或充值订单记录。', 'No invoices or top-up orders yet.')}</p>`;

  const refUrl = safeHref(s.referral?.referral_url);
  const referralStatus = String(s.referral?.status || 'WAIT_REFERRAL');
  const showReferralPromo = commercialOn && s.flags?.cloud_referral !== false
    && VERIFIED_REFERRAL_STATUSES.has(referralStatus) && Boolean(refUrl);

  const cloudAdvisorHtml = `<div class="v18-notice-box" data-commercial-cloud-advisor style="margin:0">
    <b>${t('云服务器选购参考（不转售、不绑定）', 'Cloud Buying Advisor (No Resale / Lock-in)')}</b>
    <span>${esc(CLOUD_REFERRAL_DISCLOSURE)}</span>
    ${pureEnabled || !commercialOn
      ? `<span data-cloud-referral-suppressed="true">${t('已隐藏商业推广链接，以下中立官方直连与自带设备方案仍可正常使用。', 'Commercial referral links are hidden; neutral direct and BYO options remain available.')}</span>`
      : showReferralPromo
        ? `<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
            <a class="v18-about-link" style="min-height:44px;flex:1" href="${esc(refUrl)}" target="_blank" rel="noopener noreferrer" data-cloud-referral-link>${t('腾讯云推广参考入口（可能获得佣金）', 'Tencent Cloud Referral Link (Commission Disclosed)')}</a>
          </div>`
        : `<div data-cloud-referral-wait="WAIT_REFERRAL" style="font-size:12.5px;color:var(--ink-2)">
            <span>${t('当前推广状态：WAIT_REFERRAL（暂未配置有效推广链接，绝不自动跳转或伪造推广码）', 'Referral status: WAIT_REFERRAL (no verified referral link configured; zero auto-redirect)')}</span>
          </div>`}
    <div class="v18-about-links" data-neutral-cloud-alternatives>
      ${NEUTRAL_CLOUD_ALTERNATIVES.map(alt => (alt.url
        ? `<a class="v18-about-link" style="min-height:44px" href="${esc(alt.url)}" target="_blank" rel="noopener noreferrer"><span>${esc(en ? alt.enLabel : alt.zhLabel)}</span><span>›</span></a>`
        : `<div class="v18-about-link" style="min-height:44px;cursor:default"><span>${esc(en ? alt.enLabel : alt.zhLabel)}</span></div>`)).join('')}
    </div>
  </div>`;

  const promoBlock = commercialOn
    ? `<div class="v18-notice-box" data-commercial-promo-banner style="margin:0">
        <b>${esc(OFFICIAL_T0_DISCLOSURE)}</b>
        <span>${t(`官方 T0 费率（${OFFICIAL_CNY_TARIFF.model}）：${tariffCached} 缓存输入 / ${tariffUncached} 未缓存输入 / ${tariffOutput} 输出 每百万 token，首充 ${firstTopup}`, `Official T0 tariff (${OFFICIAL_CNY_TARIFF.model}): ${tariffCached} cached / ${tariffUncached} uncached / ${tariffOutput} output per 1M tokens, first top-up ${firstTopup}`)}</span>
      </div>`
    : `<div class="v18-notice-box" data-commercial-promo-suppressed="true" style="margin:0">
        <b>${t('已静默商业推广', 'Commercial Promos Hidden')}</b>
        <span>${t('仅隐藏推广与推荐弹窗；已充值的付费余额、发票、订单与当前官方 T0 路由均完整保留。', 'Only promotional prompts are hidden; paid balances, invoices, orders, and your active Official T0 route are preserved.')}</span>
      </div>`;

  const billingAccessNote = activeIsT0 || commercialOn
    ? `<div class="v18-notice-box" data-commercial-billing-summary style="margin:0">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
          <b>${t('官方 T0 账户与用量对账', 'Official T0 Balance & Usage')}</b>
          <button type="button" class="v18-choice-btn" style="min-height:44px;padding:6px 12px" data-comm-act="refresh">${t('刷新账单', 'Refresh')}</button>
        </div>
        <span>${esc(OFFICIAL_T0_DISCLOSURE)} · ${t(`费率：${tariffCached} 缓存输入 / ${tariffUncached} 未缓存输入 / ${tariffOutput} 输出 每百万 token（首充 ${firstTopup}）`, `Tariff: ${tariffCached} cached / ${tariffUncached} uncached / ${tariffOutput} output per 1M (first top-up ${firstTopup})`)}</span>
        <div class="v18-about-links">
          <div class="v18-about-link" style="min-height:44px;cursor:default"><span>${t('付费余额（可退款范围）', 'Paid Balance')}</span><b data-comm-paid>${esc(paidStr)}</b></div>
          <div class="v18-about-link" style="min-height:44px;cursor:default"><span>${t('赠送额度（不可提现）', 'Promo Credit')}</span><b data-comm-promo>${esc(promoStr)}</b></div>
          <div class="v18-about-link" style="min-height:44px;cursor:default"><span>${t('待结算预占', 'Pending Settlement')}</span><b data-comm-pending>${esc(pendingStr)}</b></div>
          <div class="v18-about-link" style="min-height:44px;cursor:default"><span>${t('官方 T0 消费', 'Official T0 Spend')}</span><b data-comm-t0-spend>${esc(t0Spend)}</b></div>
          <div class="v18-about-link" style="min-height:44px;cursor:default"><span>${t('BYOK 消费（不扣托管余额）', 'BYOK Spend (No Hosted Charge)')}</span><b data-comm-byok-spend>${esc(byokSpend)}</b></div>
        </div>
        <form data-comm-form="redeem" style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px">
          <input type="text" data-comm-input="redeem-code" placeholder="${t('输入兑换码', 'Enter redemption code')}" aria-label="${t('兑换码', 'Redemption code')}" style="flex:1 1 160px;min-height:44px;padding:8px 12px;border-radius:12px;border:1px solid var(--line);background:var(--page);color:var(--ink)" />
          <button type="submit" class="v18-choice-btn" style="min-height:44px" data-comm-act="redeem">${t('兑换额度', 'Redeem')}</button>
        </form>
        ${s.redeemStatus ? `<span role="status" data-comm-redeem-status>${esc(s.redeemStatus)}</span>` : ''}
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px">
          ${PRESET_TOPUP_FEN.map(fen => `<button type="button" class="v18-choice-btn" style="min-height:44px;flex:1 1 auto;white-space:nowrap" data-comm-act="topup" data-amount-fen="${fen}">${t('沙盒充值', 'Sandbox Top-up')} ${esc(formatFen(fen, 'CNY'))}</button>`).join('')}
        </div>
        ${s.topupStatus ? `<span role="status" data-comm-topup-status>${esc(s.topupStatus)}</span>` : ''}
        <div class="d-h" style="margin:6px 0 0">${t('账本明细', 'Ledger Entries')}</div>
        <div class="v18-about-links">${ledgerRows}</div>
        <div class="d-h" style="margin:6px 0 0">${t('发票与充值订单', 'Invoices & Orders')}</div>
        <div class="v18-about-links">${invoiceRows}</div>
      </div>`
    : '';

  const purePluginHtml = `<div class="v18-notice-box" data-mimi-pure-controls style="margin:0">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;min-height:44px">
      <div style="flex:1 1 auto;min-width:0">
        <b>${t('商业推荐与推广展示', 'Commercial Recommendations')}</b>
        <div style="font-size:12px;color:var(--ink-3)">${t('核心设置直接开关，无需安装扩展即可关闭商业推荐', 'Core toggle works directly without installing plugins')}</div>
      </div>
      <button type="button" class="v18-choice-btn" role="switch" style="min-height:44px;flex:0 0 auto;white-space:nowrap;word-break:keep-all" data-comm-act="toggle-commercial" aria-checked="${String(s.flags?.commercial_recommendations !== false)}">${s.flags?.commercial_recommendations !== false ? t('已开启', 'On') : t('已关闭', 'Off')}</button>
    </div>
    <div style="display:flex;flex-direction:column;gap:6px;padding-top:6px;border-top:1px solid var(--line)">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
        <span><b>Mimi Pure</b> · <small style="color:var(--ink-3)">${s.purePlugin?.installed ? (pureEnabled ? t('已安装并启用', 'Installed & Enabled') : t('已安装（已停用）', 'Installed (Disabled)')) : t('未安装（开源 MIT 插件）', 'Not Installed (MIT Plugin)')}</small></span>
      </div>
      <span style="font-size:12px;color:var(--ink-2)">${t('启用 Mimi Pure 仅隐藏商业推荐与推广，已充值的付费余额、发票、订单与当前官方 T0 路由均完整保留。', 'Mimi Pure only suppresses promos and referrals; paid balances, invoices, orders, and your active Official T0 route are preserved.')}</span>
      <div style="display:flex;flex-wrap:wrap;gap:6px">
        ${!s.purePlugin?.installed ? `<button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-comm-act="pure-install">${t('安装 Mimi Pure', 'Install Mimi Pure')}</button>` : ''}
        ${!pureEnabled ? `<button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-comm-act="pure-enable">${t('启用纯净模式', 'Enable Pure Mode')}</button>` : `<button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-comm-act="pure-disable">${t('停用纯净模式', 'Disable Pure Mode')}</button>`}
        ${s.purePlugin?.installed ? `<button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-comm-act="pure-uninstall">${t('卸载插件', 'Uninstall')}</button>` : ''}
      </div>
    </div>
  </div>`;

  const unavailBanner = s.unavailableReason
    ? `<div class="v18-notice-box" role="status" data-commercial-unavailable style="margin:0">${esc(s.unavailableReason)}</div>`
    : '';
  const errBanner = s.actionError
    ? `<div class="v18-notice-box" role="alert" data-commercial-error style="margin:0;border-color:var(--bad)">${esc(s.actionError)}</div>`
    : '';

  return `<div class="v18-settings-group" style="margin:0" data-commercial-panel>
    ${unavailBanner}
    ${errBanner}
    ${promoBlock}
    ${billingAccessNote}
    ${purePluginHtml}
    ${cloudAdvisorHtml}
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <button type="button" class="v18-choice-btn" style="min-height:44px;flex:1" data-open-service-picker data-comm-act="open-picker">${t('切换运行模式（官方 / 自带模型 / 自部署）', 'Switch Service Mode (Official / BYOK / Self-Hosted)')}</button>
    </div>
  </div>`;
}

export async function refreshCommercialState(ctx, state, onChange = () => {}) {
  if (!ctx?.http) return state;
  state.loading = true;
  state.actionError = null;
  onChange(state);
  try {
    const data = await ctx.http('/api/features/commercial/overview?surface=model_settings_balance');
    normalizeCommercialSnapshot(state, data);
  } catch (err) {
    if (isRouteUnavailable(err)) {
      state.unavailableReason = language(ctx?.root?.ownerDocument) === 'en'
        ? 'Commercial billing service is not connected; local mode and neutral alternatives remain available.'
        : '商业计费服务暂未连接；本地模式与中立备选方案可正常使用。';
    } else {
      state.actionError = mapUserError(err, { doc: ctx?.root?.ownerDocument });
    }
  } finally {
    state.loading = false;
    onChange(state);
  }
  return state;
}

export function bindCommercialActions(container, ctx, state, onChange = () => {}) {
  const s = state || createCommercialState();
  const doc = container?.ownerDocument || ctx?.root?.ownerDocument || globalThis.document;
  const en = () => language(doc) === 'en';
  const t = (zh, english) => (en() ? english : zh);

  const handleClick = async event => {
    const btn = event?.target?.closest?.('[data-comm-act], [data-picker-act]');
    if (!btn) return;
    if (container && typeof container.contains === 'function' && !container.contains(btn)) return;

    const pickerAct = btn.dataset?.pickerAct || btn.getAttribute?.('data-picker-act');
    if (pickerAct) {
      s.picker.error = null;
      if (pickerAct === 'mode') {
        const val = btn.dataset?.value || btn.getAttribute?.('data-value');
        if (SERVICE_MODES.has(val)) s.picker.service_mode = val;
        onChange(s);
        return;
      }
      if (pickerAct === 'host') {
        const val = btn.dataset?.value || btn.getAttribute?.('data-value');
        if (HOST_MODES.has(val)) s.picker.host_mode = val;
        onChange(s);
        return;
      }
      if (pickerAct === 'skip-all' || pickerAct === 'submit') {
        const skipAll = pickerAct === 'skip-all';
        if (skipAll) {
          s.picker.skip_optional_imports = true;
          s.picker.skip_mcp = true;
          s.picker.skip_memory = true;
        }
        if (s.picker.service_mode === 'official_t0' && !s.picker.official_confirmed) {
          s.picker.error = t('切换到官方 T0 付费服务前，请先勾选确认了解费率。', 'Please confirm the Official T0 tariff before activating.');
          onChange(s);
          return;
        }
        if (s.picker.service_mode === 'self_hosted' && !String(s.picker.remote_endpoint || '').trim()) {
          s.picker.error = t('请输入自部署服务地址。', 'Please enter a self-hosted endpoint URL.');
          onChange(s);
          return;
        }
        s.picker.status = 'submitting';
        onChange(s);
        const body = {
          service_mode: s.picker.service_mode,
          host_mode: s.picker.host_mode,
          provider: s.picker.provider,
          model: s.picker.model,
          remote_endpoint: s.picker.remote_endpoint,
          explicit_user_confirmation: s.picker.service_mode === 'official_t0' ? Boolean(s.picker.official_confirmed) : false,
          skip_optional_imports: Boolean(s.picker.skip_optional_imports),
          skip_mcp: Boolean(s.picker.skip_mcp),
          skip_memory: Boolean(s.picker.skip_memory),
        };
        try {
          if (typeof ctx?.http !== 'function') {
            throw Object.assign(new Error('Host HTTP client unavailable'), { status: 503, code: 'NETWORK_ERROR' });
          }
          const res = await ctx.http('/api/features/commercial/onboarding', { method: 'POST', body });
          if (!res || typeof res !== 'object' || res.ok === false || res.error) {
            const errMsg = typeof res?.error === 'string'
              ? res.error
              : (res?.error?.message || res?.message || 'Service configuration failed');
            throw Object.assign(new Error(errMsg), {
              status: Number(res?.status || 500),
              code: res?.code || res?.error?.code || 'ONBOARDING_FAILED',
            });
          }
          normalizeCommercialSnapshot(s, res);
          const resRoute = res.active_route
            || res.state?.active_route
            || res.first_run_flow?.active_route
            || res.preserved?.active_route
            || res.result?.route;
          const isConfigured = resRoute && typeof resRoute === 'object' && 'configured' in resRoute
            ? Boolean(resRoute.configured)
            : true;
          s.activeRoute = {
            ...s.activeRoute,
            service_mode: body.service_mode,
            host_mode: body.host_mode,
            provider: body.provider,
            model: body.model,
            remote_endpoint: body.remote_endpoint,
            ...(resRoute && typeof resRoute === 'object' ? resRoute : {}),
            configured: isConfigured,
          };
          s.picker.status = isConfigured ? 'ready' : 'idle';
          s.picker.result = isConfigured ? body : null;
          if (isConfigured) {
            ctx?.emit?.('commercial:onboarding-selected', { route: s.activeRoute });
          }
        } catch (err) {
          // Never falsely write configured: true or status: 'ready' when the backend request fails
          // or is unavailable (VNext18 FINAL F2 honesty requirement).
          s.picker.status = 'error';
          s.picker.result = null;
          s.picker.error = isRouteUnavailable(err)
            ? t('服务配置接口暂不可用，尚未保存配置，请检查宿主连接后重试。', 'Service configuration service is unavailable; changes were not saved.')
            : mapUserError(err, { doc });
        }
        onChange(s);
        return;
      }
      return;
    }

    const act = btn.dataset?.commAct || btn.getAttribute?.('data-comm-act');
    if (!act) return;
    s.actionError = null;

    if (act === 'open-picker') {
      ctx?.emit?.('onboarding:open', { source: 'commercial_settings' });
      return;
    }
    if (act === 'refresh') {
      await refreshCommercialState(ctx, s, onChange);
      return;
    }
    if (act === 'toggle-commercial') {
      const next = !(s.flags?.commercial_recommendations !== false);
      try {
        if (typeof ctx?.http !== 'function') {
          throw Object.assign(new Error('Host HTTP client unavailable'), { status: 503, code: 'NETWORK_ERROR' });
        }
        const res = await ctx.http('/api/features/commercial/pure', {
          method: 'POST',
          body: { action: 'set_commercial_recommendations', enabled: next },
        });
        if (!res || typeof res !== 'object' || res.ok === false || res.error) {
          throw Object.assign(new Error(res?.error?.message || res?.message || 'Commercial toggle failed'), {
            status: Number(res?.status || 500),
            code: res?.code || res?.error?.code || 'COMMERCIAL_TOGGLE_FAILED',
          });
        }
        normalizeCommercialSnapshot(s, res);
        if (res.effective_flags === undefined && res.result?.effective_flags === undefined && res.pure?.effective_flags === undefined) {
          s.flags.commercial_recommendations = next;
          if (next && s.purePlugin.enabled) s.purePlugin.enabled = false;
        }
      } catch (err) {
        s.actionError = isRouteUnavailable(err)
          ? t('商业设置服务暂不可用，未保存更改，请检查宿主连接后重试。', 'Commercial settings service is unavailable; changes were not saved.')
          : mapUserError(err, { doc });
      }
      onChange(s);
      return;
    }
    if (act === 'pure-install' || act === 'pure-enable' || act === 'pure-disable' || act === 'pure-uninstall') {
      const op = act.replace('pure-', '');
      try {
        if (typeof ctx?.http !== 'function') {
          throw Object.assign(new Error('Host HTTP client unavailable'), { status: 503, code: 'NETWORK_ERROR' });
        }
        const res = await ctx.http('/api/features/commercial/pure', {
          method: 'POST',
          body: { action: op },
        });
        if (!res || typeof res !== 'object' || res.ok === false || res.error) {
          throw Object.assign(new Error(res?.error?.message || res?.message || 'Mimi Pure action failed'), {
            status: Number(res?.status || 500),
            code: res?.code || res?.error?.code || 'PURE_ACTION_FAILED',
          });
        }
        normalizeCommercialSnapshot(s, res);
        if (!res.pure && !res.pure_mode && !res.pure_plugin) {
          if (op === 'install') s.purePlugin.installed = true;
          if (op === 'enable') {
            s.purePlugin.installed = true;
            s.purePlugin.enabled = true;
            s.flags.commercial_recommendations = false;
            s.flags.cloud_referral = false;
          }
          if (op === 'disable') s.purePlugin.enabled = false;
          if (op === 'uninstall') {
            s.purePlugin.installed = false;
            s.purePlugin.enabled = false;
          }
        }
      } catch (err) {
        s.actionError = isRouteUnavailable(err)
          ? t('纯净模式服务暂不可用，未保存更改，请检查宿主连接后重试。', 'Mimi Pure service is unavailable; changes were not saved.')
          : mapUserError(err, { doc });
      }
      onChange(s);
      return;
    }
    if (act === 'topup') {
      const amountFen = Number.parseInt(btn.dataset?.amountFen || btn.getAttribute?.('data-amount-fen') || '0', 10);
      if (!Number.isSafeInteger(amountFen) || amountFen <= 0) return;
      const amountCnyStr = (formatFen(amountFen, 'CNY') || '').replace(/^¥/, '');
      try {
        const res = await ctx.http('/api/features/commercial/orders', {
          method: 'POST',
          body: { amount_cny: amountCnyStr, environment: 'sandbox', idempotency_key: makeKey('topup') },
        });
        normalizeCommercialSnapshot(s, res);
        s.topupStatus = res?.status === 'WAIT_COMMERCIAL'
          ? t('在线支付尚未开通（WAIT_COMMERCIAL），可使用沙盒或兑换码体验。', 'Live merchant checkout is not open yet (WAIT_COMMERCIAL).')
          : t(`已创建充值订单 (${formatFen(amountFen, 'CNY')})`, `Top-up order created (${formatFen(amountFen, 'CNY')})`);
      } catch (err) {
        if (String(err?.code || '').toUpperCase() === 'WAIT_COMMERCIAL') {
          s.topupStatus = t('在线支付暂未开通（WAIT_COMMERCIAL），绝不跳过验签入账。', 'Live checkout unavailable (WAIT_COMMERCIAL).');
        } else if (isRouteUnavailable(err)) {
          s.topupStatus = t('支付通道当前未连接（不可用），未创建任何扣款。', 'Top-up service unavailable; no charge was created.');
        } else {
          s.actionError = mapUserError(err, { doc });
        }
      }
      onChange(s);
    }
  };

  const handleSubmit = async event => {
    const form = event?.target?.closest?.('[data-comm-form="redeem"]');
    if (!form) return;
    if (container && typeof container.contains === 'function' && !container.contains(form)) return;
    event.preventDefault?.();
    const input = form.querySelector?.('[data-comm-input="redeem-code"]');
    const code = String(input?.value || '').trim();
    if (!code) {
      s.redeemStatus = t('请输入兑换码。', 'Please enter a redemption code.');
      onChange(s);
      return;
    }
    try {
      const res = await ctx.http('/api/features/commercial/redeem', {
        method: 'POST',
        body: { code, idempotency_key: makeKey('redeem') },
      });
      normalizeCommercialSnapshot(s, res);
      s.redeemStatus = t('兑换成功，余额已更新。', 'Redemption applied; balance updated.');
      if (input) input.value = '';
    } catch (err) {
      s.redeemStatus = isRouteUnavailable(err)
        ? t('兑换服务当前未连接，请稍后再试。', 'Redemption service is not connected right now.')
        : mapUserError(err, { doc });
    }
    onChange(s);
  };

  const handleChange = event => {
    const el = event?.target;
    const key = el?.dataset?.pickerInput || el?.getAttribute?.('data-picker-input');
    if (!key) return;
    if (container && typeof container.contains === 'function' && !container.contains(el)) return;
    if (key === 'official-confirm') s.picker.official_confirmed = Boolean(el.checked);
    else if (key === 'skip-imports') s.picker.skip_optional_imports = Boolean(el.checked);
    else if (key === 'skip-mcp') s.picker.skip_mcp = Boolean(el.checked);
    else if (key === 'skip-memory') s.picker.skip_memory = Boolean(el.checked);
    else if (key === 'provider') s.picker.provider = String(el.value || '');
    else if (key === 'model') s.picker.model = String(el.value || '');
    else if (key === 'remote-endpoint') s.picker.remote_endpoint = String(el.value || '');
  };

  const listen = typeof container?.addEventListener === 'function';
  if (listen) {
    container.addEventListener('click', handleClick);
    container.addEventListener('submit', handleSubmit);
    container.addEventListener('change', handleChange);
    container.addEventListener('input', handleChange);
  }

  return {
    handleClick,
    handleSubmit,
    handleChange,
    refresh: () => refreshCommercialState(ctx, s, onChange),
    dispose() {
      if (listen) {
        container.removeEventListener('click', handleClick);
        container.removeEventListener('submit', handleSubmit);
        container.removeEventListener('change', handleChange);
        container.removeEventListener('input', handleChange);
      }
    },
  };
}

export function mountFirstRunOnboarding(ctx, containerOrOptions = {}) {
  const isNode = containerOrOptions && typeof containerOrOptions.querySelector === 'function' && containerOrOptions.nodeType === 1;
  const opts = isNode ? {} : (containerOrOptions || {});
  const doc = (isNode ? containerOrOptions.ownerDocument : null) || ctx?.root?.ownerDocument || globalThis.document;
  const root = opts.root || ctx?.root || doc?.getElementById?.('app');
  const state = opts.state || createCommercialState();

  let dialog = null;
  let hostContainer = isNode ? containerOrOptions : null;
  let previousFocus = null;
  let binding = null;

  function render() {
    const target = hostContainer || dialog?.querySelector?.('[data-first-run-body]');
    if (!target) return;
    target.innerHTML = renderFirstRunServicePicker(state, { doc, surface: 'first_run_service_picker' });
  }

  function ensureDialog() {
    if (hostContainer || dialog || !doc?.createElement) return;
    dialog = doc.createElement('dialog');
    dialog.id = 'mimi-first-run-picker';
    dialog.className = 'mimi-overview';
    dialog.setAttribute('aria-label', language(doc) === 'en' ? 'Service Mode Setup' : '服务模式选择');
    dialog.innerHTML = `<header><b>MIMI · ${language(doc) === 'en' ? 'Service Setup' : '服务模式'}</b><button type="button" class="ghost" data-picker-close style="min-height:44px">${language(doc) === 'en' ? 'Close' : '关闭'}</button></header><div class="overview-content" data-first-run-body></div>`;
    doc.body?.append?.(dialog);
    dialog.addEventListener?.('cancel', e => { e.preventDefault?.(); close(); });
    dialog.addEventListener?.('click', e => {
      if (e?.target?.closest?.('[data-picker-close]')) close();
    });
    binding = bindCommercialActions(dialog, ctx, state, render);
    render();
  }

  if (hostContainer) {
    binding = bindCommercialActions(hostContainer, ctx, state, render);
    render();
  }

  function open() {
    ensureDialog();
    render();
    if (dialog && !dialog.open) {
      previousFocus = doc?.activeElement || null;
      if (root) root.inert = true;
      dialog.showModal?.();
      dialog.open = true;
    }
  }

  function close() {
    if (dialog && dialog.open) {
      dialog.close?.();
      dialog.open = false;
    }
    if (root) root.inert = false;
    previousFocus?.focus?.();
  }

  return {
    open,
    close,
    render,
    getState: () => state,
    dispose() {
      binding?.dispose?.();
      if (dialog) {
        if (dialog.open) dialog.close?.();
        dialog.remove?.();
        dialog = null;
      }
      if (root) root.inert = false;
    },
  };
}

export function getCommercialSettingsSnapshot(state) {
  return {
    loaded: Boolean(state?.loaded),
    activeRoute: state?.activeRoute || null,
    pureMode: state?.pureMode || null,
    balance: state?.balance || null,
  };
}

export default {
  id: 'commercial',
  renderFirstRunServicePicker,
  mountFirstRunOnboarding,
  renderCommercialSettingsHTML,
  bindCommercialActions,
  refreshCommercialState,
  getCommercialSettingsSnapshot,
};
