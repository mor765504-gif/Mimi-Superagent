// State schema & default catalog definitions for VNext18 Settings Center (Spec 01-08).

export const SETTINGS_SECTIONS = Object.freeze([
  Object.freeze({ id: 'account', zh: '账户', en: 'Account', identityLayer: 'mimi_account' }),
  Object.freeze({ id: 'providers', zh: '模型供应商', en: 'Model Providers', identityLayer: 'model_providers' }),
  Object.freeze({ id: 'model_roles', zh: '模型配置', en: 'Model Roles', identityLayer: 'model_providers' }),
  Object.freeze({ id: 'environments', zh: '执行环境', en: 'Execution Environments', identityLayer: 'execution_environments' }),
  Object.freeze({ id: 'privacy_security', zh: '隐私与安全', en: 'Privacy & Security', identityLayer: 'shared' }),
  Object.freeze({ id: 'appearance', zh: '外观', en: 'Appearance', identityLayer: 'shared' }),
  Object.freeze({ id: 'official_services', zh: '官方服务', en: 'Official Services', identityLayer: 'mimi_account' }),
  Object.freeze({ id: 'updates', zh: '软件更新', en: 'Software Updates', identityLayer: 'shared' }),
]);

export const PROVIDER_GROUPS = Object.freeze([
  Object.freeze({ id: 'connected', zh: '已连接', en: 'Connected' }),
  Object.freeze({ id: 'subscriptions', zh: '订阅与账号', en: 'Subscriptions & Accounts' }),
  Object.freeze({ id: 'api_providers', zh: 'API 供应商', en: 'API Providers' }),
  Object.freeze({ id: 'custom_local', zh: '自定义与本地', en: 'Custom & Local' }),
]);

export const DEFAULT_PROVIDERS_CATALOG = Object.freeze([
  { provider_id: 'openai-codex', group: 'subscriptions', brand_icon: 'openai', zh_name: 'Codex / ChatGPT 订阅', en_name: 'Codex / ChatGPT Subscription', protocol: 'codex_responses', default_base_url: 'https://chatgpt.com/backend-api/codex/responses', default_model: 'gpt-6.2-sol', requires_api_key: false },
  { provider_id: 'google-ai-ultra', group: 'subscriptions', brand_icon: 'gemini', zh_name: 'Google AI Ultra（订阅预留）', en_name: 'Google AI Ultra (Reserved)', protocol: 'gemini_interactions', default_base_url: 'https://generativelanguage.googleapis.com', default_model: 'gemini-3.1-pro', requires_api_key: false, reserved: true },
  { provider_id: 'openai', group: 'api_providers', brand_icon: 'openai', zh_name: 'OpenAI API', en_name: 'OpenAI API', protocol: 'openai_responses', default_base_url: 'https://api.openai.com/v1', default_model: 'gpt-5', requires_api_key: true },
  { provider_id: 'anthropic', group: 'api_providers', brand_icon: 'anthropic', zh_name: 'Anthropic API', en_name: 'Anthropic API', protocol: 'anthropic_messages', default_base_url: 'https://api.anthropic.com', default_model: 'claude-sonnet-4-5', requires_api_key: true },
  { provider_id: 'deepseek', group: 'api_providers', brand_icon: 'deepseek', zh_name: 'DeepSeek API', en_name: 'DeepSeek API', protocol: 'openai_chat', default_base_url: 'https://api.deepseek.com/v1', default_model: 'deepseek-chat', requires_api_key: true },
  { provider_id: 'openrouter', group: 'api_providers', brand_icon: 'openrouter', zh_name: 'OpenRouter', en_name: 'OpenRouter', protocol: 'openai_chat', default_base_url: 'https://openrouter.ai/api/v1', default_model: 'openai/gpt-5', requires_api_key: true },
  { provider_id: 'google', group: 'api_providers', brand_icon: 'gemini', zh_name: 'Google Gemini API', en_name: 'Google Gemini API', protocol: 'gemini_generate', default_base_url: 'https://generativelanguage.googleapis.com/v1beta', default_model: 'gemini-2.5-pro', requires_api_key: true },
  { provider_id: 'qwen', group: 'api_providers', brand_icon: 'qwen', zh_name: '通义千问 / 百炼', en_name: 'Qwen / Bailian', protocol: 'openai_chat', default_base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', default_model: 'qwen-max', requires_api_key: true },
  { provider_id: 'kimi', group: 'api_providers', brand_icon: 'kimi', zh_name: 'Kimi / Moonshot', en_name: 'Kimi / Moonshot', protocol: 'openai_chat', default_base_url: 'https://api.moonshot.cn/v1', default_model: 'kimi-k2', requires_api_key: true },
  { provider_id: 'custom', group: 'custom_local', brand_icon: 'generic', zh_name: '自定义端点', en_name: 'Custom Endpoint', protocol: 'openai_chat', default_base_url: '', default_model: '', requires_api_key: false },
  { provider_id: 'ollama', group: 'custom_local', brand_icon: 'ollama', zh_name: 'Ollama 本地模型', en_name: 'Ollama (Local)', protocol: 'openai_chat', default_base_url: 'http://127.0.0.1:11434/v1', default_model: 'qwen2.5:14b', requires_api_key: false },
  { provider_id: 'lmstudio', group: 'custom_local', brand_icon: 'lmstudio', zh_name: 'LM Studio 本地模型', en_name: 'LM Studio (Local)', protocol: 'openai_chat', default_base_url: 'http://127.0.0.1:1234/v1', default_model: 'local-model', requires_api_key: false },
]);

export const SECURITY_TIERS = Object.freeze({
  apple_silicon_sep: Object.freeze({
    tier_id: 'apple_silicon_sep',
    zh: 'Apple Silicon 安全隔区 (SEP)',
    en: 'Apple Silicon Secure Enclave (SEP)',
    tone: 'ok',
  }),
  standard_vps: Object.freeze({
    tier_id: 'standard_vps',
    zh: '标准云主机 (VPS)',
    en: 'Standard VPS',
    tone: 'accent',
  }),
  hardware_cvm_snp_tdx: Object.freeze({
    tier_id: 'hardware_cvm_snp_tdx',
    zh: '硬件机密计算 (SNP / TDX)',
    en: 'Hardware Confidential VM (SNP / TDX)',
    tone: 'ok',
  }),
  unverified: Object.freeze({
    tier_id: 'unverified',
    zh: '未验证环境',
    en: 'Unverified Environment',
    tone: 'warn',
  }),
});

export const PERSONALIZATION_SLOT_ID = 'personalization';

export function createSettingsCenterState(overrides = {}) {
  return {
    loaded: false,
    loading: false,
    activeSection: 'all',
    selectedProviderId: null,
    providerFormProtocolOverride: null,
    formGeneration: 0,
    savingProvider: false,
    error: null,
    identities: {
      decoupled: true,
      mimi_account: { signed_in: false, required_for_local_or_byok: false },
      model_providers: { connected_count: 0, connected_ids: [], codex_detected: false, codex_ready: false },
      execution_environments: { active_environment_id: 'local', local_ready: true, cloud_pc_count: 0, paired_device_count: 0 },
    },
    providers: {
      groups: [...PROVIDER_GROUPS],
      catalog_by_group: {
        connected: [],
        subscriptions: DEFAULT_PROVIDERS_CATALOG.filter(p => p.group === 'subscriptions'),
        api_providers: DEFAULT_PROVIDERS_CATALOG.filter(p => p.group === 'api_providers'),
        custom_local: DEFAULT_PROVIDERS_CATALOG.filter(p => p.group === 'custom_local'),
      },
      connected_providers: [],
      codex_auth: { detected: false, ready: false, auth_source: 'none' },
      pi_sdk: { available: false, google_ai_ultra_configured: false, google_ai_ultra_status: 'reserved_awaiting_oauth_approval' },
      lastProbe: null,
    },
    modelRoles: {
      version: 0,
      roles: {
        coordinator: { role_id: 'coordinator', zh_label: '默认总控模型', en_label: 'Default Coordinator Model', provider_id: 'openai-codex', model_id: 'gpt-6.2-sol', reasoning_effort: 'medium' },
        auxiliary: { role_id: 'auxiliary', zh_label: '辅助模型', en_label: 'Auxiliary Model', provider_id: 'deepseek', model_id: 'deepseek-chat', reasoning_effort: 'medium' },
        worker: { role_id: 'worker', zh_label: 'Worker 模型', en_label: 'Worker Model', provider_id: 'anthropic', model_id: 'claude-sonnet-4-5', reasoning_effort: 'medium' },
      },
      lastResolvedRoute: null,
      routeError: null,
      drafts: {},
      testingRoleId: null,
      lastTestCompletion: null,
    },
    environments: {
      active_environment_id: 'local',
      environments: [
        {
          env_id: 'local',
          kind: 'local',
          label: '本机 / This Device',
          status: 'ready',
          security_tier: { tier_id: 'unverified', zh_label: '未验证环境', en_label: 'Unverified Environment', verified_controls: [], missing_or_unproven: [] },
          capabilities: { shell: true, files: true, browser: true, gui: true },
          remote_desktop: { supported: true, transport: 'local_window', viewport: { width: 1440, height: 900, scale: 2 }, frame: null, last_input_receipt: null },
        },
      ],
      cloud_environments: [],
      paired_devices: [],
      activeDesktop: null,
      activeRun: null,
    },
    sync: {
      version: 1,
      active_environment_id: 'local',
      appearance: { theme_mode: 'system', color_theme: 'mist-blue', presentation_mode: 'normal', font_id: 'sys' },
      last_client_surface: 'desktop_web',
      updated_at: null,
    },
    usageStats: null,
    usageIncludeExternal: true,
    confirmDialog: null,
    ...overrides,
  };
}
