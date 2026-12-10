/**
 * Mimi Desktop Shell connection bootstrapper.
 * Pure helpers are exported for unit testing in Node; DOM wiring activates in the Tauri WebView.
 */

const ALLOWED_PROTOCOLS = new Set(['http:', 'https:']);
const ALLOWED_AUTH_MODES = new Set(['auto', 'remote', 'local']);

const COPY = {
  zh: {
    pageTitle: '秘秘',
    brandName: '秘秘',
    brandBadge: '桌面端',
    subtitle: '连接到你的秘秘主机，进入统一工作区',
    accentMist: '云雾蓝',
    accentViolet: '静谧紫',
    serverUrlLabel: '服务器地址',
    serverUrlPlaceholder: 'https://mimi.example.com:18443 或 http://127.0.0.1:18260',
    serverUrlHint: '支持 HTTPS 远程主机、局域网或本机运行的秘秘服务。',
    authModeLabel: '连接方式',
    authAuto: '自动识别',
    authRemote: 'HTTPS 远程',
    authLocal: '局域网 / 本机',
    deviceNameLabel: '设备名称',
    deviceNamePlaceholder: '我的电脑',
    passwordLabel: '访问密码',
    passwordPlaceholder: '输入主机访问密码',
    passwordHint: '仅用于本次安全验证，绝不写入本地配置或日志。',
    connectBtn: '进入工作区',
    probeBtn: '检测连通性',
    clearBtn: '忘记地址',
    footVersion: '秘秘桌面端 · v1.8.0',
    noSavedHost: '尚未记录上次连接的服务器',
    savedHost: (url) => `上次连接 · ${url}`,
    probing: (origin) => `正在检测 ${origin} ...`,
    probeOk: (origin, mode, auth) => `主机在线 · ${origin}（${mode}，${auth}）`,
    modeRemote: 'HTTPS 远程',
    modeLocal: '局域网 / 本机',
    authReady: '待验证',
    authAuthed: '已登录',
    connecting: (origin) => `正在连接 ${origin} ...`,
    clearedSaved: '已清除上次保存的服务器地址。',
    autoConnecting: (url) => `正在自动连接 ${url} ...`,
    shortcutHint: (isMac) =>
      isMac ? '⌘⇧S 切换服务器 · ⌘R 刷新' : 'Ctrl+Shift+S 切换服务器 · Ctrl+R 刷新',
  },
  en: {
    pageTitle: 'Mimi',
    brandName: 'Mimi',
    brandBadge: 'Desktop',
    subtitle: 'Connect to your Mimi host to open the unified workspace',
    accentMist: 'Mist Blue',
    accentViolet: 'Quiet Violet',
    serverUrlLabel: 'Server Address',
    serverUrlPlaceholder: 'https://mimi.example.com:18443 or http://127.0.0.1:18260',
    serverUrlHint: 'Supports HTTPS remote hosts as well as LAN or local Mimi servers.',
    authModeLabel: 'Connection Mode',
    authAuto: 'Auto Detect',
    authRemote: 'HTTPS Remote',
    authLocal: 'LAN / Local',
    deviceNameLabel: 'Device Name',
    deviceNamePlaceholder: 'My Computer',
    passwordLabel: 'Access Password',
    passwordPlaceholder: 'Enter host password',
    passwordHint: 'Used only for one-time sign-in; never written to config files or logs.',
    connectBtn: 'Open Workspace',
    probeBtn: 'Test Host',
    clearBtn: 'Forget',
    footVersion: 'Mimi Desktop · v1.8.0',
    noSavedHost: 'No saved server yet',
    savedHost: (url) => `Last server · ${url}`,
    probing: (origin) => `Checking ${origin} ...`,
    probeOk: (origin, mode, auth) => `Host reachable · ${origin} (${mode}, ${auth})`,
    modeRemote: 'HTTPS Remote',
    modeLocal: 'LAN / Local',
    authReady: 'ready to sign in',
    authAuthed: 'signed in',
    connecting: (origin) => `Connecting to ${origin} ...`,
    clearedSaved: 'Cleared saved server address.',
    autoConnecting: (url) => `Auto-connecting to ${url} ...`,
    shortcutHint: (isMac) =>
      isMac ? '⌘⇧S Switch Server · ⌘R Reload' : 'Ctrl+Shift+S Switch Server · Ctrl+R Reload',
  },
};

function resolveUiLocale() {
  if (typeof window === 'undefined') return 'zh';
  try {
    const queryLang = new URLSearchParams(window.location.search).get('lang');
    if (queryLang && queryLang.toLowerCase().startsWith('en')) return 'en';
    if (queryLang && queryLang.toLowerCase().startsWith('zh')) return 'zh';
  } catch {
    // Ignore malformed query strings.
  }
  try {
    const saved = localStorage.getItem('mimi.desktop.lang');
    if (saved === 'en' || saved === 'zh') return saved;
  } catch {
    // Ignore restricted storage contexts.
  }
  return 'zh';
}

export function normalizeServerUrl(raw) {
  if (typeof raw !== 'string') {
    throw new Error('Server URL must be a string');
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    throw new Error('Please enter a Mimi server URL');
  }
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error('Invalid server URL format (expected https://host:port or http://host:port)');
  }
  if (!ALLOWED_PROTOCOLS.has(parsed.protocol)) {
    throw new Error('Only http:// and https:// server URLs are supported');
  }
  if (!parsed.hostname) {
    throw new Error('Server URL must include a valid host');
  }
  if (parsed.username || parsed.password) {
    throw new Error('Server URL must not contain embedded credentials');
  }
  if (parsed.search || parsed.hash) {
    throw new Error('Server URL must not contain query parameters or fragments');
  }
  if (parsed.pathname && parsed.pathname !== '/') {
    throw new Error('Server URL must be an origin without a sub-path (e.g. https://host:18443)');
  }
  return parsed.origin;
}

export function normalizeAuthMode(mode) {
  if (typeof mode !== 'string') return 'auto';
  const normalized = mode.trim().toLowerCase();
  return ALLOWED_AUTH_MODES.has(normalized) ? normalized : 'auto';
}

export function resolveAuthStrategy({ authMode = 'auto', remoteEnabled = false } = {}) {
  const mode = normalizeAuthMode(authMode);
  if (mode === 'remote') return 'remote';
  if (mode === 'local') return 'local';
  return remoteEnabled ? 'remote' : 'local';
}

export function buildAuthRequest({
  baseUrl,
  authMode = 'auto',
  remoteEnabled = false,
  password,
  deviceId = 'desktop-client',
  deviceName = 'Mimi Desktop',
}) {
  const origin = normalizeServerUrl(baseUrl);
  if (typeof password !== 'string' || password.length === 0) {
    throw new Error('Password is required to authenticate');
  }
  const strategy = resolveAuthStrategy({ authMode, remoteEnabled });
  if (strategy === 'remote') {
    return {
      strategy: 'remote',
      url: `${origin}/api/remote/session`,
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Mimi-CSRF': '1',
      },
      body: {
        password,
        device_id: String(deviceId || 'desktop-client').slice(0, 64),
        device_name: String(deviceName || 'Mimi Desktop').slice(0, 64),
      },
    };
  }
  return {
    strategy: 'local',
    url: `${origin}/api/local-login`,
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: {
      password,
    },
  };
}

export function resolveWorkspaceTarget(baseUrl) {
  const origin = normalizeServerUrl(baseUrl);
  return `${origin}/`;
}

export function redactSecrets(message, secrets = []) {
  let out = String(message ?? '');
  out = out.replace(/mimi_rt_[A-Za-z0-9._-]+/g, '[REDACTED_TOKEN]');
  out = out.replace(/ui26_(?:remote_)?session=[^;\s]+/g, 'ui26_session=[REDACTED]');
  for (const secret of secrets) {
    if (typeof secret === 'string' && secret.length >= 3) {
      out = out.split(secret).join('[REDACTED]');
    }
  }
  return out;
}

export function classifyConnectionError(error, secrets = []) {
  const raw = typeof error === 'string' ? error : (error?.message || String(error || 'Unknown error'));
  const clean = redactSecrets(raw, secrets);
  const isEn = resolveUiLocale() === 'en';
  if (/401|LOGIN_FAILED|rejected|unauthorized/i.test(clean)) {
    return isEn
      ? 'Sign-in rejected. Please check your password and connection mode.'
      : '认证未通过，请确认访问密码与连接方式。';
  }
  if (/403|INVALID_HOST|INVALID_ORIGIN/i.test(clean)) {
    return isEn
      ? 'Server rejected this host or origin. Please verify your server allowlist.'
      : '主机拒绝了当前来源访问，请核对允许列表与协议。';
  }
  if (/certificate|tls|ssl|handshake/i.test(clean)) {
    return isEn
      ? 'TLS certificate verification failed. Please ensure the HTTPS certificate is trusted.'
      : 'TLS 证书校验失败，请确认 HTTPS 证书已受系统信任。';
  }
  if (/connect|refused|timed out|dns|unreachable|network/i.test(clean)) {
    return isEn
      ? `Could not reach server (${clean})`
      : `无法连接到秘秘主机，请确认服务已运行且网络可达（Could not reach server: ${clean}）`;
  }
  if (/Password is required/i.test(clean)) {
    return isEn
      ? 'Please enter the access password for this Mimi server.'
      : '请输入该秘秘主机的访问密码。';
  }
  return clean;
}

function localizeValidationError(err, locale) {
  const msg = err?.message || String(err || '');
  if (locale === 'en') return msg;
  if (/enter a Mimi server URL/i.test(msg)) return '请输入秘秘服务器地址。';
  if (/Only http:\/\/ and https:\/\//i.test(msg)) return '仅支持 http:// 或 https:// 开头的服务器地址。';
  if (/embedded credentials/i.test(msg)) return '服务器地址不能包含内嵌账号或密码。';
  if (/query parameters/i.test(msg)) return '服务器地址不能包含查询参数或锚点。';
  if (/without a sub-path/i.test(msg)) return '请填写主机根地址，不要包含子路径（例如 https://host:18443）。';
  if (/Invalid server URL|valid host/i.test(msg)) return '服务器地址格式不正确，请输入如 https://host:18443 的地址。';
  return msg;
}

function formatPlatformLabel(rawPlatform, locale) {
  const raw = String(rawPlatform || '').toLowerCase();
  const isMac = raw.startsWith('macos');
  const osName = raw.startsWith('windows')
    ? 'Windows'
    : raw.startsWith('linux')
      ? 'Linux'
      : isMac
        ? 'macOS'
        : '';
  const shortcut = COPY[locale].shortcutHint(isMac);
  return osName ? `${osName} · ${shortcut}` : shortcut;
}

function getInvoke() {
  const invoke = globalThis.__TAURI__?.core?.invoke || globalThis.__TAURI_INTERNALS__?.invoke;
  return typeof invoke === 'function' ? invoke : null;
}

function applyAccent(accent) {
  const safe = accent === 'quiet-violet' ? 'quiet-violet' : 'mist-blue';
  document.documentElement.dataset.accent = safe;
  for (const btn of document.querySelectorAll('.pill[data-accent]')) {
    const active = btn.dataset.accent === safe;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  }
  try {
    localStorage.setItem('mimi.desktop.accent', safe);
  } catch {
    // Ignore storage errors in restricted contexts.
  }
}

function applyLocale(locale) {
  const dict = COPY[locale] || COPY.zh;
  document.documentElement.lang = locale === 'en' ? 'en' : 'zh-CN';
  document.title = dict.pageTitle;
  for (const el of document.querySelectorAll('[data-i18n]')) {
    const key = el.dataset.i18n;
    if (typeof dict[key] === 'string') {
      el.textContent = dict[key];
    }
  }
  const urlInput = document.getElementById('server-url');
  const deviceInput = document.getElementById('device-name');
  const passwordInput = document.getElementById('password');
  if (urlInput) urlInput.placeholder = dict.serverUrlPlaceholder;
  if (deviceInput) deviceInput.placeholder = dict.deviceNamePlaceholder;
  if (passwordInput) passwordInput.placeholder = dict.passwordPlaceholder;
}

function initLauncher() {
  const form = document.getElementById('connect-form');
  if (!form) return;

  const locale = resolveUiLocale();
  const t = COPY[locale] || COPY.zh;
  applyLocale(locale);

  const urlInput = document.getElementById('server-url');
  const authModeSelect = document.getElementById('auth-mode');
  const deviceNameInput = document.getElementById('device-name');
  const passwordInput = document.getElementById('password');
  const statusBanner = document.getElementById('status-banner');
  const connectBtn = document.getElementById('connect-btn');
  const probeBtn = document.getElementById('probe-btn');
  const savedLabel = document.getElementById('saved-label');
  const hostDot = document.getElementById('host-dot');
  const clearBtn = document.getElementById('clear-btn');
  const platformTag = document.getElementById('platform-tag');

  let busy = false;
  let hasEnvPassword = false;

  const setBanner = (kind, text) => {
    if (!text) {
      statusBanner.className = 'status-banner hidden';
      statusBanner.textContent = '';
      return;
    }
    statusBanner.className = `status-banner ${kind}`;
    statusBanner.textContent = redactSecrets(text, [passwordInput.value]);
  };

  const setBusy = (next) => {
    busy = next;
    connectBtn.disabled = next;
    probeBtn.disabled = next;
  };

  const updateSavedMeta = (savedUrl) => {
    if (savedUrl) {
      savedLabel.textContent = t.savedHost(savedUrl);
      hostDot.className = 'dot ok';
      clearBtn.hidden = false;
    } else {
      savedLabel.textContent = t.noSavedHost;
      hostDot.className = 'dot';
      clearBtn.hidden = true;
    }
  };

  // Default shortcut footer before Rust bootstrap reports exact platform
  if (platformTag) {
    const isMacUa = typeof navigator !== 'undefined' && /Mac/i.test(navigator.platform || navigator.userAgent || '');
    platformTag.textContent = t.shortcutHint(isMacUa);
  }
  updateSavedMeta(null);

  // Accent toggle (Mist Blue / Quiet Violet)
  try {
    applyAccent(localStorage.getItem('mimi.desktop.accent') || 'mist-blue');
  } catch {
    applyAccent('mist-blue');
  }
  for (const btn of document.querySelectorAll('.pill[data-accent]')) {
    btn.addEventListener('click', () => applyAccent(btn.dataset.accent));
  }

  const invoke = getInvoke();

  async function runProbe() {
    if (busy) return;
    let origin;
    try {
      origin = normalizeServerUrl(urlInput.value);
    } catch (err) {
      setBanner('error', localizeValidationError(err, locale));
      return;
    }
    setBusy(true);
    setBanner('info', t.probing(origin));
    try {
      if (!invoke) {
        throw new Error('Tauri runtime IPC unavailable');
      }
      const probe = await invoke('probe_server', { url: origin });
      const modeDesc = probe.remote_enabled ? t.modeRemote : t.modeLocal;
      const authDesc = probe.authenticated ? t.authAuthed : t.authReady;
      setBanner('ok', t.probeOk(probe.origin, modeDesc, authDesc));
      hostDot.className = 'dot ok';
    } catch (err) {
      hostDot.className = 'dot warn';
      setBanner('error', classifyConnectionError(err, [passwordInput.value]));
    } finally {
      setBusy(false);
    }
  }

  async function runConnect({ useEnvPassword = false } = {}) {
    if (busy) return;
    let origin;
    try {
      origin = normalizeServerUrl(urlInput.value);
    } catch (err) {
      setBanner('error', localizeValidationError(err, locale));
      return;
    }
    const password = passwordInput.value;
    const authMode = normalizeAuthMode(authModeSelect.value);
    const deviceName = deviceNameInput.value.trim();

    setBusy(true);
    setBanner('info', t.connecting(origin));
    try {
      if (!invoke) {
        throw new Error('Tauri runtime IPC unavailable');
      }
      await invoke('begin_connect', {
        request: {
          url: origin,
          password: password || null,
          use_env_password: useEnvPassword && !password && hasEnvPassword,
          auth_mode: authMode,
          device_name: deviceName || null,
        },
      });
      // WebView navigation to the live Mimi Web Workspace is triggered natively by Rust.
    } catch (err) {
      setBanner('error', classifyConnectionError(err, [password]));
      setBusy(false);
    }
  }

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    runConnect({ useEnvPassword: hasEnvPassword });
  });

  probeBtn.addEventListener('click', () => {
    runProbe();
  });

  clearBtn.addEventListener('click', async () => {
    if (!invoke) return;
    try {
      await invoke('clear_saved_config');
      urlInput.value = '';
      updateSavedMeta(null);
      setBanner('info', t.clearedSaved);
    } catch (err) {
      setBanner('error', classifyConnectionError(err));
    }
  });

  // Bootstrap saved config + CLI/env launch args from Rust.
  if (invoke) {
    invoke('get_bootstrap_state')
      .then((state) => {
        if (!state) return;
        hasEnvPassword = Boolean(state.has_env_password);
        if (state.platform && platformTag) {
          platformTag.textContent = formatPlatformLabel(state.platform, locale);
        }
        const savedUrl = state.config?.last_remote_url || null;
        updateSavedMeta(savedUrl);

        const initialUrl = state.cli_remote_url || savedUrl || '';
        if (initialUrl) {
          urlInput.value = initialUrl;
        }
        if (state.cli_auth_mode || state.config?.auth_mode) {
          authModeSelect.value = normalizeAuthMode(state.cli_auth_mode || state.config?.auth_mode);
        }
        if (state.config?.device_name) {
          deviceNameInput.value = state.config.device_name;
        }
        if (state.last_error) {
          setBanner('error', classifyConnectionError(state.last_error));
        }
        if (state.auto_connect && initialUrl) {
          const delayMs = Math.max(0, Number(state.launcher_delay_ms || 0));
          setBanner('info', t.autoConnecting(initialUrl));
          setTimeout(() => {
            runConnect({ useEnvPassword: true });
          }, delayMs);
        }
      })
      .catch((err) => {
        setBanner('error', classifyConnectionError(err));
      });
  }
}

if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initLauncher, { once: true });
  } else {
    initLauncher();
  }
}
