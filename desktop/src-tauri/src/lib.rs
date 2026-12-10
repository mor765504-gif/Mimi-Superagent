use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
#[cfg(target_os = "macos")]
use tauri::menu::{MenuBuilder, MenuItemBuilder, SubmenuBuilder};
use tauri::{AppHandle, Manager, State, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const CONFIG_FILE_NAME: &str = "desktop-config.json";
const DEFAULT_DEVICE_NAME: &str = "Mimi Desktop";

const WORKSPACE_BRIDGE_JS: &str = r#"(function () {
  if (window.__mimiDesktopBridgeInstalled) return;
  window.__mimiDesktopBridgeInstalled = true;

  const isLauncher =
    window.location.protocol === 'tauri:' ||
    window.location.hostname === 'tauri.localhost';
  if (isLauncher) return;

  // Presentation-only desktop host contract for R2 unified 3-column workspace (never alters auth grants).
  window.__mimiHost = Object.assign({}, window.__mimiHost || {}, {
    platform: 'mimi-desktop-tauri',
    contract: 'mimi-ui/1',
    channel: 'desktop',
  });

  function onDomReady(cb) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', cb, { once: true });
    } else {
      cb();
    }
  }

  function applyDesktopDataset() {
    const root = document.documentElement;
    if (!root) return;
    root.dataset.mimiPlatform = 'desktop-tauri';
    root.dataset.mimiShell = 'desktop';
    if (root.dataset.mimiWorkspace !== 'workshop') {
      root.dataset.mimiWorkspace = 'unified';
    }
  }

  applyDesktopDataset();
  onDomReady(applyDesktopDataset);

  function getInvoke() {
    const fn =
      (window.__TAURI__ && window.__TAURI__.core && window.__TAURI__.core.invoke) ||
      (window.__TAURI_INTERNALS__ && window.__TAURI_INTERNALS__.invoke);
    return typeof fn === 'function' ? fn : null;
  }

  function ensureShellOverlayStyle() {
    if (document.getElementById('mimi-desktop-shell-style')) return;
    const style = document.createElement('style');
    style.id = 'mimi-desktop-shell-style';
    style.textContent = [
      '#mimi-desktop-auth-overlay {',
      '  position: fixed; inset: 0; z-index: 2147483645; display: flex; flex-direction: column;',
      '  align-items: center; justify-content: center; gap: 10px;',
      '  background: rgba(242, 244, 248, 0.96); color: #1C1F25;',
      '  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;',
      '  backdrop-filter: blur(18px);',
      '}',
      '#mimi-desktop-disconnect-banner {',
      '  position: fixed; top: 14px; left: 50%; transform: translateX(-50%); z-index: 2147483646;',
      '  display: inline-flex; align-items: center; gap: 10px; max-width: calc(100vw - 32px);',
      '  padding: 7px 9px 7px 14px; border-radius: 999px;',
      '  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;',
      '  font-size: 12.5px; line-height: 1.3; color: #1C1F25;',
      '  background: rgba(255, 255, 255, 0.94); border: 1px solid rgba(24, 28, 38, 0.12);',
      '  box-shadow: 0 12px 32px rgba(20, 26, 40, 0.14), 0 2px 6px rgba(20, 26, 40, 0.06);',
      '  backdrop-filter: blur(16px); user-select: none; box-sizing: border-box;',
      '}',
      '#mimi-desktop-disconnect-banner .mdn-dot {',
      '  width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; background: #DC2626;',
      '}',
      '#mimi-desktop-disconnect-banner .mdn-dot.reconnecting { background: #D97706; }',
      '#mimi-desktop-disconnect-banner .mdn-msg {',
      '  font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;',
      '}',
      '#mimi-desktop-disconnect-banner .mdn-actions {',
      '  display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0;',
      '}',
      '#mimi-desktop-disconnect-banner button {',
      '  border: 1px solid rgba(24, 28, 38, 0.14); background: rgba(24, 28, 38, 0.04);',
      '  color: #1C1F25; border-radius: 999px; padding: 4px 11px; font-size: 12px; font-weight: 600;',
      '  cursor: pointer; line-height: 1.25; white-space: nowrap;',
      '}',
      '#mimi-desktop-disconnect-banner button:hover { background: rgba(24, 28, 38, 0.09); }',
      '#mimi-desktop-disconnect-banner button.mdn-primary {',
      '  background: #5C7CF6; border-color: #5C7CF6; color: #FFFFFF;',
      '}',
      '#mimi-desktop-disconnect-banner button.mdn-primary:hover { background: #4666E5; border-color: #4666E5; }',
      '#mimi-desktop-disconnect-banner button.mdn-close {',
      '  border: 0; background: transparent; padding: 3px 6px; font-size: 14px; opacity: 0.6;',
      '}',
      '#mimi-desktop-disconnect-banner button.mdn-close:hover { opacity: 1; background: transparent; }',
      '@media (prefers-color-scheme: dark) {',
      '  #mimi-desktop-auth-overlay { background: rgba(13, 15, 20, 0.96); color: #FFFFFF; }',
      '  #mimi-desktop-disconnect-banner {',
      '    background: rgba(24, 26, 34, 0.95); color: #FFFFFF;',
      '    border-color: rgba(255, 255, 255, 0.12); box-shadow: 0 14px 36px rgba(0, 0, 0, 0.5);',
      '  }',
      '  #mimi-desktop-disconnect-banner button {',
      '    border-color: rgba(255, 255, 255, 0.16); background: rgba(255, 255, 255, 0.08); color: #FFFFFF;',
      '  }',
      '  #mimi-desktop-disconnect-banner button:hover { background: rgba(255, 255, 255, 0.14); }',
      '}'
    ].join('\n');
    (document.head || document.documentElement).appendChild(style);
  }

  let authOverlayDismissed = false;

  function showAuthOverlay(text) {
    authOverlayDismissed = false;
    onDomReady(() => {
      if (authOverlayDismissed) return;
      ensureShellOverlayStyle();
      let el = document.getElementById('mimi-desktop-auth-overlay');
      if (!el) {
        el = document.createElement('div');
        el.id = 'mimi-desktop-auth-overlay';
        document.body.appendChild(el);
      }
      el.innerHTML = '';
      const h = document.createElement('strong');
      h.style.fontSize = '18px';
      h.style.fontWeight = '600';
      h.textContent = '秘秘';
      const p = document.createElement('span');
      p.style.fontSize = '13px';
      p.style.opacity = '0.78';
      p.textContent = text;
      el.append(h, p);
    });
  }

  function hideAuthOverlay() {
    authOverlayDismissed = true;
    const el = document.getElementById('mimi-desktop-auth-overlay');
    if (el) el.remove();
  }

  let currentStatus = { state: 'connecting', principal: null, profile: null, origin: window.location.origin };
  let wasDisconnected = false;
  let bannerDismissedForDisconnect = false;

  function hideDisconnectBanner() {
    const el = document.getElementById('mimi-desktop-disconnect-banner');
    if (el) el.remove();
  }

  function showDisconnectBanner(state, message) {
    if (bannerDismissedForDisconnect && state === 'disconnected') return;
    onDomReady(() => {
      if (currentStatus.state === 'connected') {
        hideDisconnectBanner();
        return;
      }
      ensureShellOverlayStyle();
      let el = document.getElementById('mimi-desktop-disconnect-banner');
      if (!el) {
        el = document.createElement('div');
        el.id = 'mimi-desktop-disconnect-banner';
        el.setAttribute('role', 'status');
        el.setAttribute('aria-live', 'polite');

        const dot = document.createElement('span');
        dot.className = 'mdn-dot';
        const msg = document.createElement('span');
        msg.className = 'mdn-msg';

        const actions = document.createElement('div');
        actions.className = 'mdn-actions';

        const reconnectBtn = document.createElement('button');
        reconnectBtn.type = 'button';
        reconnectBtn.className = 'mdn-primary';
        reconnectBtn.textContent = '重新连接';
        reconnectBtn.addEventListener('click', () => {
          bannerDismissedForDisconnect = false;
          triggerReconnect();
        });

        const switchBtn = document.createElement('button');
        switchBtn.type = 'button';
        switchBtn.textContent = '切换服务器';
        switchBtn.addEventListener('click', () => { triggerSwitchServer(); });

        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'mdn-close';
        closeBtn.setAttribute('aria-label', '关闭提示');
        closeBtn.textContent = '×';
        closeBtn.addEventListener('click', () => {
          bannerDismissedForDisconnect = true;
          hideDisconnectBanner();
        });

        actions.append(reconnectBtn, switchBtn, closeBtn);
        el.append(dot, msg, actions);
        document.body.appendChild(el);
      }

      const dotEl = el.querySelector('.mdn-dot');
      const msgEl = el.querySelector('.mdn-msg');
      if (dotEl) dotEl.className = state === 'reconnecting' ? 'mdn-dot reconnecting' : 'mdn-dot';
      if (msgEl && message) msgEl.textContent = message;
    });
  }

  function hasMountedWorkspace() {
    const app = document.getElementById('app');
    return Boolean(app && app.childElementCount > 0);
  }

  async function probeContext() {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4500);
    try {
      const resp = await fetch('/api/context', {
        method: 'GET',
        credentials: 'same-origin',
        cache: 'no-store',
        signal: controller.signal,
      });
      if (!resp.ok) {
        currentStatus.state = 'disconnected';
        wasDisconnected = true;
        showDisconnectBanner('disconnected', '服务器响应异常 (' + resp.status + ')');
        return { ok: false, status: resp.status };
      }
      const data = await resp.json();
      const authenticated = Boolean(data && data.auth && data.auth.authenticated);
      const fixture = Boolean(data && data.fixture);
      if (authenticated || fixture) {
        const recovered = wasDisconnected;
        currentStatus.state = 'connected';
        currentStatus.principal = (data.auth && data.auth.principal) || 'fixture';
        currentStatus.profile = (data.auth && data.auth.profile) || 'default';
        wasDisconnected = false;
        bannerDismissedForDisconnect = false;
        hideDisconnectBanner();
        if (recovered) {
          window.dispatchEvent(
            new CustomEvent('mimi:desktop-reconnected', { detail: { ...currentStatus } })
          );
        }
        return { ok: true, authenticated: true, data };
      }
      currentStatus.state = 'disconnected';
      wasDisconnected = true;
      showDisconnectBanner('disconnected', '会话已过期，请重新登录');
      return { ok: true, authenticated: false, data };
    } catch (_err) {
      currentStatus.state = 'disconnected';
      wasDisconnected = true;
      showDisconnectBanner('disconnected', '与服务器断开连接');
      return { ok: false, status: 0 };
    } finally {
      clearTimeout(timer);
    }
  }

  async function triggerReconnect() {
    const previouslyDisconnected = currentStatus.state === 'disconnected' || wasDisconnected;
    if (previouslyDisconnected) {
      currentStatus.state = 'reconnecting';
      bannerDismissedForDisconnect = false;
      showDisconnectBanner('reconnecting', '正在重新连接...');
    }
    const res = await probeContext();
    if (res.ok && res.authenticated) {
      hideDisconnectBanner();
      wasDisconnected = false;
      if (!hasMountedWorkspace()) {
        window.location.reload();
        return true;
      }
      if (previouslyDisconnected) {
        window.dispatchEvent(new Event('online'));
        window.dispatchEvent(
          new CustomEvent('mimi:desktop-reconnected', { detail: { ...currentStatus } })
        );
      }
      return true;
    }
    if (res.ok && !res.authenticated) {
      const invoke = getInvoke();
      if (invoke) {
        invoke('mimi_auth_failed', {
          reason: '会话已过期或未登录，请重新认证。',
        }).catch(() => {});
      }
    }
    return false;
  }

  function triggerSwitchServer() {
    const invoke = getInvoke();
    if (invoke) {
      invoke('mimi_switch_server').catch(() => {});
    }
  }

  function installDesktopShortcuts() {
    window.addEventListener('keydown', (e) => {
      if (e.defaultPrevented) return;
      const mod = e.ctrlKey || e.metaKey;
      if (!mod || e.altKey) return;
      const key = String(e.key || '').toLowerCase();
      if (e.shiftKey && key === 's') {
        e.preventDefault();
        triggerSwitchServer();
      } else if (e.shiftKey && key === 'r') {
        e.preventDefault();
        triggerReconnect();
      } else if (!e.shiftKey && key === 'r') {
        e.preventDefault();
        window.location.reload();
      }
    });
  }

  let monitorStarted = false;
  function startConnectionMonitor() {
    if (monitorStarted) return;
    monitorStarted = true;
    onDomReady(() => {
      applyDesktopDataset();
      installDesktopShortcuts();
      probeContext();
      window.addEventListener('online', () => {
        bannerDismissedForDisconnect = false;
        probeContext();
      });
      window.addEventListener('offline', () => {
        currentStatus.state = 'disconnected';
        wasDisconnected = true;
        bannerDismissedForDisconnect = false;
        showDisconnectBanner('disconnected', '网络已离线');
      });
      setInterval(() => {
        if (document.hidden && currentStatus.state === 'connected') return;
        probeContext();
      }, 15000);
    });
  }

  window.__mimiDesktopShell = {
    checkHealth: probeContext,
    reconnect: triggerReconnect,
    switchServer: triggerSwitchServer,
    getStatus: () => ({ ...currentStatus }),
  };

  async function bootstrapSameOriginAuth() {
    const invoke = getInvoke();
    if (!invoke) {
      startConnectionMonitor();
      return;
    }
    let pending = null;
    try {
      pending = await invoke('mimi_consume_pending_auth');
    } catch (_e) {
      pending = null;
    }
    if (!pending) {
      startConnectionMonitor();
      return;
    }

    showAuthOverlay('正在连接 ' + window.location.origin + ' ...');
    try {
      let resp;
      if (pending.strategy === 'remote') {
        resp = await fetch('/api/remote/session', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            'X-Mimi-CSRF': '1',
          },
          body: JSON.stringify({
            password: pending.password,
            device_id: pending.device_id,
            device_name: pending.device_name,
          }),
        });
      } else {
        resp = await fetch('/api/local-login', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            password: pending.password,
          }),
        });
      }

      if (!resp.ok) {
        const reason =
          resp.status === 401
            ? 'LOGIN_FAILED: Sign-in rejected by server (401)'
            : 'Server sign-in returned HTTP ' + resp.status;
        await invoke('mimi_auth_failed', { reason });
        return;
      }

      const ctxResp = await fetch('/api/context', {
        method: 'GET',
        credentials: 'same-origin',
        cache: 'no-store',
      });
      const ctxData = ctxResp.ok ? await ctxResp.json() : null;
      const principal = (ctxData && ctxData.auth && ctxData.auth.principal) || null;
      const profile = (ctxData && ctxData.auth && ctxData.auth.profile) || null;
      await invoke('mimi_auth_succeeded', { principal, profile }).catch(() => {});
      hideAuthOverlay();
      onDomReady(() => {
        setTimeout(() => { window.location.reload(); }, 50);
      });
    } catch (_err) {
      await invoke('mimi_auth_failed', {
        reason: 'Could not complete same-origin sign-in handshake.',
      }).catch(() => {});
    }
  }

  bootstrapSameOriginAuth();
})();
"#;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DesktopConfig {
    pub last_remote_url: Option<String>,
    pub auth_mode: String,
    pub device_id: String,
    pub device_name: String,
}

impl Default for DesktopConfig {
    fn default() -> Self {
        Self {
            last_remote_url: None,
            auth_mode: "auto".to_string(),
            device_id: generate_device_id(),
            device_name: default_device_name(),
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LaunchOptions {
    pub remote_url: Option<String>,
    pub auth_mode: Option<String>,
    pub env_password: Option<String>,
    pub config_dir: Option<PathBuf>,
    pub auto_connect: bool,
    pub launcher_delay_ms: u64,
}

#[derive(Debug, Clone, Serialize)]
pub struct BootstrapState {
    pub config: DesktopConfig,
    pub cli_remote_url: Option<String>,
    pub cli_auth_mode: Option<String>,
    pub has_env_password: bool,
    pub auto_connect: bool,
    pub launcher_delay_ms: u64,
    pub last_error: Option<String>,
    pub platform: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct ServerProbeResult {
    pub origin: String,
    pub remote_enabled: bool,
    pub authenticated: bool,
    pub fixture: bool,
    pub principal: Option<String>,
    pub profile: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ConnectRequest {
    pub url: String,
    pub password: Option<String>,
    #[serde(default)]
    pub use_env_password: bool,
    pub auth_mode: Option<String>,
    pub device_name: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct PendingAuthPayload {
    pub strategy: String,
    pub password: String,
    pub device_id: String,
    pub device_name: String,
}

#[derive(Debug, Clone)]
struct PendingAuthState {
    origin: String,
    payload: PendingAuthPayload,
}

struct ShellState {
    config_dir: PathBuf,
    config: DesktopConfig,
    launch: LaunchOptions,
    launcher_url: Url,
    active_remote_origin: Option<String>,
    pending_auth: Option<PendingAuthState>,
    last_error: Option<String>,
    bound_principal: Option<String>,
    bound_profile: Option<String>,
}

struct ManagedShellState(Arc<Mutex<ShellState>>);

fn generate_device_id() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let pid = std::process::id();
    let os = std::env::consts::OS;
    format!("desktop-{}-{:x}-{:x}", os, pid, nanos & 0xFFFF_FFFF)
}

fn default_device_name() -> String {
    let os_label = match std::env::consts::OS {
        "linux" => "Linux",
        "windows" => "Windows",
        "macos" => "macOS",
        other => other,
    };
    format!("{} ({})", DEFAULT_DEVICE_NAME, os_label)
}

pub fn platform_label() -> String {
    format!("{}/{}", std::env::consts::OS, std::env::consts::ARCH)
}

pub fn default_launcher_url() -> Url {
    #[cfg(target_os = "windows")]
    let raw = "http://tauri.localhost/";
    #[cfg(not(target_os = "windows"))]
    let raw = "tauri://localhost/";
    Url::parse(raw).expect("valid default launcher URL")
}

pub fn is_local_launcher_url(url: &Url) -> bool {
    if url.scheme() == "tauri" {
        return true;
    }
    matches!(url.scheme(), "http" | "https") && url.host_str() == Some("tauri.localhost")
}

pub fn validate_and_normalize_server_url(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err("Please enter a Mimi server URL".to_string());
    }
    let parsed = Url::parse(trimmed)
        .map_err(|_| "Invalid server URL format (expected https://host:port or http://host:port)".to_string())?;
    match parsed.scheme() {
        "http" | "https" => {}
        _ => return Err("Only http:// and https:// server URLs are supported".to_string()),
    }
    if parsed.host_str().is_none() {
        return Err("Server URL must include a valid host".to_string());
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err("Server URL must not contain embedded credentials".to_string());
    }
    if parsed.query().is_some() || parsed.fragment().is_some() {
        return Err("Server URL must not contain query parameters or fragments".to_string());
    }
    if !parsed.path().is_empty() && parsed.path() != "/" {
        return Err("Server URL must be an origin without a sub-path".to_string());
    }
    let origin = parsed.origin().ascii_serialization();
    if origin == "null" {
        return Err("Server URL must have a valid network origin".to_string());
    }
    Ok(origin)
}

pub fn normalize_auth_mode(raw: Option<&str>) -> String {
    match raw.map(|s| s.trim().to_ascii_lowercase()).as_deref() {
        Some("remote") => "remote".to_string(),
        Some("local") => "local".to_string(),
        _ => "auto".to_string(),
    }
}

pub fn resolve_auth_strategy(auth_mode: &str, remote_enabled: bool) -> &'static str {
    match auth_mode {
        "remote" => "remote",
        "local" => "local",
        _ => {
            if remote_enabled {
                "remote"
            } else {
                "local"
            }
        }
    }
}

pub fn is_navigation_allowed(url: &Url, active_remote_origin: Option<&str>) -> bool {
    if is_local_launcher_url(url) || url.scheme() == "about" {
        return true;
    }
    if let Some(expected_origin) = active_remote_origin {
        return matches!(url.scheme(), "http" | "https")
            && url.origin().ascii_serialization() == expected_origin;
    }
    false
}

pub fn redact_secrets(message: &str, secrets: &[&str]) -> String {
    let mut out = message.to_string();
    // Redact mimi_rt_ tokens
    while let Some(start) = out.find("mimi_rt_") {
        let end = out[start..]
            .find(|c: char| !(c.is_ascii_alphanumeric() || c == '_' || c == '-' || c == '.'))
            .map(|rel| start + rel)
            .unwrap_or(out.len());
        out.replace_range(start..end, "[REDACTED_TOKEN]");
    }
    for secret in secrets {
        if secret.len() >= 3 {
            out = out.replace(secret, "[REDACTED]");
        }
    }
    out
}

pub fn parse_launch_options<I, S, F>(args: I, env_lookup: F) -> LaunchOptions
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
    F: Fn(&str) -> Option<String>,
{
    let mut opts = LaunchOptions::default();

    if let Some(val) = env_lookup("MIMI_DESKTOP_REMOTE_URL").filter(|v| !v.trim().is_empty()) {
        if let Ok(norm) = validate_and_normalize_server_url(&val) {
            opts.remote_url = Some(norm);
            opts.auto_connect = true;
        }
    }
    if let Some(val) = env_lookup("MIMI_DESKTOP_AUTH_MODE").filter(|v| !v.trim().is_empty()) {
        opts.auth_mode = Some(normalize_auth_mode(Some(&val)));
    }
    if let Some(val) = env_lookup("MIMI_DESKTOP_PASSWORD").filter(|v| !v.is_empty()) {
        opts.env_password = Some(val);
    }
    if let Some(val) = env_lookup("MIMI_DESKTOP_CONFIG_DIR").filter(|v| !v.trim().is_empty()) {
        opts.config_dir = Some(PathBuf::from(val));
    }
    if let Some(val) = env_lookup("MIMI_DESKTOP_LAUNCHER_DELAY_MS") {
        if let Ok(ms) = val.trim().parse::<u64>() {
            opts.launcher_delay_ms = ms.min(30_000);
        }
    }

    let mut iter = args.into_iter().map(|s| s.as_ref().to_string());
    // Skip argv[0]
    let _ = iter.next();
    while let Some(arg) = iter.next() {
        if arg == "--remote-url" {
            if let Some(val) = iter.next() {
                if let Ok(norm) = validate_and_normalize_server_url(&val) {
                    opts.remote_url = Some(norm);
                    opts.auto_connect = true;
                }
            }
        } else if let Some(val) = arg.strip_prefix("--remote-url=") {
            if let Ok(norm) = validate_and_normalize_server_url(val) {
                opts.remote_url = Some(norm);
                opts.auto_connect = true;
            }
        } else if arg == "--auth-mode" {
            if let Some(val) = iter.next() {
                opts.auth_mode = Some(normalize_auth_mode(Some(&val)));
            }
        } else if let Some(val) = arg.strip_prefix("--auth-mode=") {
            opts.auth_mode = Some(normalize_auth_mode(Some(val)));
        } else if arg == "--config-dir" {
            if let Some(val) = iter.next() {
                if !val.trim().is_empty() {
                    opts.config_dir = Some(PathBuf::from(val));
                }
            }
        } else if let Some(val) = arg.strip_prefix("--config-dir=") {
            if !val.trim().is_empty() {
                opts.config_dir = Some(PathBuf::from(val));
            }
        } else if arg == "--launcher-delay-ms" {
            if let Some(val) = iter.next() {
                if let Ok(ms) = val.trim().parse::<u64>() {
                    opts.launcher_delay_ms = ms.min(30_000);
                }
            }
        } else if let Some(val) = arg.strip_prefix("--launcher-delay-ms=") {
            if let Ok(ms) = val.trim().parse::<u64>() {
                opts.launcher_delay_ms = ms.min(30_000);
            }
        } else if arg == "--no-auto-connect" {
            opts.auto_connect = false;
        } else if arg == "--auto-connect" {
            opts.auto_connect = true;
        }
    }

    opts
}

pub fn load_config(dir: &Path) -> DesktopConfig {
    let path = dir.join(CONFIG_FILE_NAME);
    let raw = match fs::read_to_string(&path) {
        Ok(content) => content,
        Err(_) => return DesktopConfig::default(),
    };
    let mut cfg: DesktopConfig = match serde_json::from_str(&raw) {
        Ok(parsed) => parsed,
        Err(_) => return DesktopConfig::default(),
    };
    cfg.last_remote_url = cfg
        .last_remote_url
        .as_deref()
        .and_then(|u| validate_and_normalize_server_url(u).ok());
    cfg.auth_mode = normalize_auth_mode(Some(&cfg.auth_mode));
    if cfg.device_id.trim().is_empty() {
        cfg.device_id = generate_device_id();
    }
    if cfg.device_name.trim().is_empty() {
        cfg.device_name = default_device_name();
    }
    cfg
}

pub fn save_config(dir: &Path, config: &DesktopConfig) -> Result<(), String> {
    fs::create_dir_all(dir).map_err(|e| format!("Failed to create config dir: {}", e))?;
    let path = dir.join(CONFIG_FILE_NAME);
    let tmp_path = dir.join(format!("{}.tmp.{}", CONFIG_FILE_NAME, std::process::id()));
    let json = serde_json::to_string_pretty(config)
        .map_err(|e| format!("Failed to serialize config: {}", e))?;
    fs::write(&tmp_path, json.as_bytes())
        .map_err(|e| format!("Failed to write temp config: {}", e))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&tmp_path, fs::Permissions::from_mode(0o600));
    }
    fs::rename(&tmp_path, &path).map_err(|e| format!("Failed to persist config: {}", e))?;
    Ok(())
}

fn probe_server_blocking(origin: &str) -> Result<ServerProbeResult, String> {
    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(8))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(|e| format!("HTTP client initialization failed: {}", e))?;
    let probe_url = format!("{}/api/context", origin);
    let resp = client
        .get(&probe_url)
        .header("Accept", "application/json")
        .send()
        .map_err(|e| format!("Connection failed: {}", e))?;

    let status = resp.status();
    if !status.is_success() {
        return Err(format!("Server probe returned HTTP {}", status.as_u16()));
    }
    let body: serde_json::Value = resp
        .json()
        .map_err(|_| "Server /api/context did not return valid JSON".to_string())?;

    let remote_enabled = body
        .get("remote_enabled")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let fixture = body
        .get("fixture")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let auth = body.get("auth");
    let authenticated = auth
        .and_then(|a| a.get("authenticated"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let principal = auth
        .and_then(|a| a.get("principal"))
        .and_then(|v| v.as_str())
        .map(|s| s.to_string());
    let profile = auth
        .and_then(|a| a.get("profile"))
        .and_then(|v| v.as_str())
        .map(|s| s.to_string());

    Ok(ServerProbeResult {
        origin: origin.to_string(),
        remote_enabled,
        authenticated,
        fixture,
        principal,
        profile,
    })
}

fn ensure_launcher_caller(webview: &WebviewWindow) -> Result<(), String> {
    let url = webview
        .url()
        .map_err(|_| "Unable to determine caller origin".to_string())?;
    if !is_local_launcher_url(&url) {
        return Err("Launcher command rejected from remote origin".to_string());
    }
    Ok(())
}

fn ensure_active_remote_caller(
    webview: &WebviewWindow,
    state: &ShellState,
) -> Result<String, String> {
    let url = webview
        .url()
        .map_err(|_| "Unable to determine caller origin".to_string())?;
    let expected = state
        .active_remote_origin
        .as_deref()
        .ok_or_else(|| "No active remote workspace session".to_string())?;
    if url.origin().ascii_serialization() != expected {
        return Err("Remote command rejected from unauthorized origin".to_string());
    }
    Ok(expected.to_string())
}

fn navigate_to_launcher(app: &AppHandle, state: &Arc<Mutex<ShellState>>, error_msg: Option<String>) {
    let launcher_url = {
        let mut guard = state.lock().expect("state lock");
        guard.active_remote_origin = None;
        guard.pending_auth = None;
        guard.last_error = error_msg;
        guard.launch.auto_connect = false;
        guard.launcher_url.clone()
    };
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.navigate(launcher_url);
    }
}

#[tauri::command]
fn get_bootstrap_state(
    webview: WebviewWindow,
    managed: State<'_, ManagedShellState>,
) -> Result<BootstrapState, String> {
    ensure_launcher_caller(&webview)?;
    let mut guard = managed.0.lock().expect("state lock");
    let last_error = guard.last_error.take();
    Ok(BootstrapState {
        config: guard.config.clone(),
        cli_remote_url: guard.launch.remote_url.clone(),
        cli_auth_mode: guard.launch.auth_mode.clone(),
        has_env_password: guard.launch.env_password.is_some(),
        auto_connect: guard.launch.auto_connect,
        launcher_delay_ms: guard.launch.launcher_delay_ms,
        last_error,
        platform: platform_label(),
    })
}

#[tauri::command]
fn clear_saved_config(
    webview: WebviewWindow,
    managed: State<'_, ManagedShellState>,
) -> Result<(), String> {
    ensure_launcher_caller(&webview)?;
    let mut guard = managed.0.lock().expect("state lock");
    guard.config.last_remote_url = None;
    guard.launch.remote_url = None;
    guard.launch.auto_connect = false;
    let dir = guard.config_dir.clone();
    let cfg = guard.config.clone();
    save_config(&dir, &cfg)
}

#[tauri::command]
async fn probe_server(
    webview: WebviewWindow,
    url: String,
) -> Result<ServerProbeResult, String> {
    ensure_launcher_caller(&webview)?;
    let origin = validate_and_normalize_server_url(&url)?;
    tauri::async_runtime::spawn_blocking(move || probe_server_blocking(&origin))
        .await
        .map_err(|e| format!("Probe task failed: {}", e))?
}

#[tauri::command]
async fn begin_connect(
    webview: WebviewWindow,
    managed: State<'_, ManagedShellState>,
    request: ConnectRequest,
) -> Result<ServerProbeResult, String> {
    ensure_launcher_caller(&webview)?;
    let origin = validate_and_normalize_server_url(&request.url)?;
    let probe_origin = origin.clone();
    let probe = tauri::async_runtime::spawn_blocking(move || probe_server_blocking(&probe_origin))
        .await
        .map_err(|e| format!("Probe task failed: {}", e))??;

    let auth_mode = normalize_auth_mode(request.auth_mode.as_deref());
    let strategy = resolve_auth_strategy(&auth_mode, probe.remote_enabled).to_string();

    let effective_password: Option<String> = {
        let guard = managed.0.lock().expect("state lock");
        match request.password.filter(|p| !p.is_empty()) {
            Some(p) => Some(p),
            None if request.use_env_password => guard.launch.env_password.clone(),
            None => None,
        }
    };

    if effective_password.is_none() && !probe.authenticated && !probe.fixture {
        return Err("Password is required to sign in to this Mimi server".to_string());
    }

    let workspace_url = Url::parse(&format!("{}/", origin))
        .map_err(|_| "Failed to construct workspace URL".to_string())?;

    {
        let mut guard = managed.0.lock().expect("state lock");
        guard.config.last_remote_url = Some(origin.clone());
        guard.config.auth_mode = auth_mode;
        if let Some(name) = request.device_name.filter(|s| !s.trim().is_empty()) {
            guard.config.device_name = name.trim().chars().take(64).collect();
        }
        let dir = guard.config_dir.clone();
        let cfg = guard.config.clone();
        save_config(&dir, &cfg)?;

        guard.active_remote_origin = Some(origin.clone());
        guard.last_error = None;
        guard.bound_principal = probe.principal.clone();
        guard.bound_profile = probe.profile.clone();

        if let Some(password) = effective_password {
            guard.pending_auth = Some(PendingAuthState {
                origin: origin.clone(),
                payload: PendingAuthPayload {
                    strategy,
                    password,
                    device_id: guard.config.device_id.clone(),
                    device_name: guard.config.device_name.clone(),
                },
            });
        } else {
            guard.pending_auth = None;
        }
    }

    webview
        .navigate(workspace_url)
        .map_err(|e| format!("Failed to navigate to Mimi workspace: {}", e))?;

    Ok(probe)
}

#[tauri::command]
fn mimi_consume_pending_auth(
    webview: WebviewWindow,
    managed: State<'_, ManagedShellState>,
) -> Result<Option<PendingAuthPayload>, String> {
    let mut guard = managed.0.lock().expect("state lock");
    let caller_origin = ensure_active_remote_caller(&webview, &guard)?;
    let pending = guard.pending_auth.take();
    match pending {
        Some(item) if item.origin == caller_origin => Ok(Some(item.payload)),
        _ => Ok(None),
    }
}

#[tauri::command]
fn mimi_auth_succeeded(
    webview: WebviewWindow,
    managed: State<'_, ManagedShellState>,
    principal: Option<String>,
    profile: Option<String>,
) -> Result<(), String> {
    let mut guard = managed.0.lock().expect("state lock");
    let _ = ensure_active_remote_caller(&webview, &guard)?;
    guard.bound_principal = principal;
    guard.bound_profile = profile;
    guard.last_error = None;
    Ok(())
}

#[tauri::command]
fn mimi_auth_failed(
    app: AppHandle,
    webview: WebviewWindow,
    managed: State<'_, ManagedShellState>,
    reason: String,
) -> Result<(), String> {
    {
        let guard = managed.0.lock().expect("state lock");
        let _ = ensure_active_remote_caller(&webview, &guard)?;
    }
    let clean = redact_secrets(&reason, &[]);
    navigate_to_launcher(&app, &managed.0, Some(clean));
    Ok(())
}

#[tauri::command]
fn mimi_switch_server(
    app: AppHandle,
    webview: WebviewWindow,
    managed: State<'_, ManagedShellState>,
) -> Result<(), String> {
    {
        let guard = managed.0.lock().expect("state lock");
        let _ = ensure_active_remote_caller(&webview, &guard)?;
    }
    navigate_to_launcher(&app, &managed.0, None);
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let launch = parse_launch_options(std::env::args(), |k| std::env::var(k).ok());

    tauri::Builder::default()
        .setup(move |app| {
            let config_dir = launch
                .config_dir
                .clone()
                .or_else(|| app.path().app_config_dir().ok())
                .unwrap_or_else(|| std::env::temp_dir().join("mimi-desktop"));

            let config = load_config(&config_dir);
            let shared_state = Arc::new(Mutex::new(ShellState {
                config_dir,
                config,
                launch: launch.clone(),
                launcher_url: default_launcher_url(),
                active_remote_origin: None,
                pending_auth: None,
                last_error: None,
                bound_principal: None,
                bound_profile: None,
            }));
            app.manage(ManagedShellState(Arc::clone(&shared_state)));

            #[cfg(target_os = "macos")]
            {
                let reload_item = MenuItemBuilder::with_id("mimi-reload", "Reload Workspace")
                    .accelerator("CmdOrCtrl+R")
                    .build(app)?;
                let reconnect_item = MenuItemBuilder::with_id("mimi-reconnect", "Reconnect Workspace")
                    .accelerator("CmdOrCtrl+Shift+R")
                    .build(app)?;
                let switch_item = MenuItemBuilder::with_id("mimi-switch-server", "Switch Server...")
                    .accelerator("CmdOrCtrl+Shift+S")
                    .build(app)?;
                let quit_item = MenuItemBuilder::with_id("mimi-quit", "Quit Mimi")
                    .accelerator("CmdOrCtrl+Q")
                    .build(app)?;
                let mimi_menu = SubmenuBuilder::new(app, "Mimi")
                    .item(&reload_item)
                    .item(&reconnect_item)
                    .item(&switch_item)
                    .separator()
                    .item(&quit_item)
                    .build()?;
                let menu = MenuBuilder::new(app).item(&mimi_menu).build()?;
                app.set_menu(menu)?;
            }

            let nav_state = Arc::clone(&shared_state);
            let main_window = WebviewWindowBuilder::new(
                app,
                "main",
                WebviewUrl::App("index.html".into()),
            )
            .title("Mimi")
            .inner_size(1280.0, 840.0)
            .min_inner_size(900.0, 600.0)
            .resizable(true)
            .center()
            .initialization_script(WORKSPACE_BRIDGE_JS)
            .on_navigation(move |url| {
                let guard = nav_state.lock().expect("state lock");
                is_navigation_allowed(url, guard.active_remote_origin.as_deref())
            })
            .build()?;

            // On Windows & Linux, remove the window menu bar completely so the Mimi Web Workspace
            // renders full-bleed without redundant top chrome. Keyboard shortcuts (Ctrl+Shift+S,
            // Ctrl+R, Ctrl+Shift+R) and the disconnect-only floating banner stay active in WebView.
            #[cfg(not(target_os = "macos"))]
            {
                let _ = app.remove_menu();
                let _ = main_window.remove_menu();
            }

            if let Ok(actual_url) = main_window.url() {
                if is_local_launcher_url(&actual_url) {
                    let mut guard = shared_state.lock().expect("state lock");
                    guard.launcher_url = actual_url;
                }
            }

            #[cfg(target_os = "macos")]
            {
                let menu_state = Arc::clone(&shared_state);
                app.on_menu_event(move |app_handle, event| match event.id().as_ref() {
                    "mimi-reload" => {
                        if let Some(win) = app_handle.get_webview_window("main") {
                            let _ = win.eval("window.location.reload()");
                        }
                    }
                    "mimi-switch-server" => {
                        navigate_to_launcher(app_handle, &menu_state, None);
                    }
                    "mimi-reconnect" => {
                        if let Some(win) = app_handle.get_webview_window("main") {
                            let _ = win.eval(
                                "window.__mimiDesktopShell ? window.__mimiDesktopShell.reconnect() : window.location.reload()",
                            );
                        }
                    }
                    "mimi-quit" => {
                        app_handle.exit(0);
                    }
                    _ => {}
                });
            }

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_bootstrap_state,
            clear_saved_config,
            probe_server,
            begin_connect,
            mimi_consume_pending_auth,
            mimi_auth_succeeded,
            mimi_auth_failed,
            mimi_switch_server,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Mimi Desktop");
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    #[test]
    fn validates_and_normalizes_http_and_https_origins() {
        assert_eq!(
            validate_and_normalize_server_url("https://mimi.example.com:18443/").unwrap(),
            "https://mimi.example.com:18443"
        );
        assert_eq!(
            validate_and_normalize_server_url("  http://127.0.0.1:18260  ").unwrap(),
            "http://127.0.0.1:18260"
        );
        assert_eq!(
            validate_and_normalize_server_url("https://host.lima.internal:18443").unwrap(),
            "https://host.lima.internal:18443"
        );
    }

    #[test]
    fn rejects_invalid_schemes_credentials_paths_and_queries() {
        assert!(validate_and_normalize_server_url("").is_err());
        assert!(validate_and_normalize_server_url("javascript:alert(1)").is_err());
        assert!(validate_and_normalize_server_url("file:///etc/passwd").is_err());
        assert!(validate_and_normalize_server_url("https://user:pass@mimi.example.com").is_err());
        assert!(validate_and_normalize_server_url("https://mimi.example.com/sub").is_err());
        assert!(validate_and_normalize_server_url("https://mimi.example.com/?k=v").is_err());
    }

    #[test]
    fn enforces_origin_lock_on_navigation() {
        let local = Url::parse("tauri://localhost/index.html").unwrap();
        let win_local = Url::parse("http://tauri.localhost/index.html").unwrap();
        let allowed = Url::parse("https://host.lima.internal:18443/").unwrap();
        let allowed_sub = Url::parse("https://host.lima.internal:18443/web/shell/main.js").unwrap();
        let evil = Url::parse("https://evil.example.com/").unwrap();

        assert!(is_navigation_allowed(&local, None));
        assert!(is_navigation_allowed(&win_local, None));
        assert!(!is_navigation_allowed(&allowed, None));
        assert!(is_navigation_allowed(
            &allowed,
            Some("https://host.lima.internal:18443")
        ));
        assert!(is_navigation_allowed(
            &allowed_sub,
            Some("https://host.lima.internal:18443")
        ));
        assert!(!is_navigation_allowed(
            &evil,
            Some("https://host.lima.internal:18443")
        ));
    }

    #[test]
    fn resolves_auth_strategy_accurately() {
        assert_eq!(resolve_auth_strategy("auto", true), "remote");
        assert_eq!(resolve_auth_strategy("auto", false), "local");
        assert_eq!(resolve_auth_strategy("remote", false), "remote");
        assert_eq!(resolve_auth_strategy("local", true), "local");
    }

    #[test]
    fn parses_cli_and_env_launch_options() {
        let mut env_map = HashMap::new();
        env_map.insert(
            "MIMI_DESKTOP_REMOTE_URL".to_string(),
            "https://env.example.com:18443/".to_string(),
        );
        env_map.insert("MIMI_DESKTOP_PASSWORD".to_string(), "ephemeral-secret".to_string());

        let opts = parse_launch_options(
            [
                "mimi-desktop",
                "--remote-url",
                "https://host.lima.internal:18443/",
                "--auth-mode=remote",
                "--launcher-delay-ms",
                "1500",
            ],
            |k| env_map.get(k).cloned(),
        );

        assert_eq!(
            opts.remote_url.as_deref(),
            Some("https://host.lima.internal:18443")
        );
        assert_eq!(opts.auth_mode.as_deref(), Some("remote"));
        assert_eq!(opts.env_password.as_deref(), Some("ephemeral-secret"));
        assert!(opts.auto_connect);
        assert_eq!(opts.launcher_delay_ms, 1500);
    }

    #[test]
    fn persists_and_reloads_non_secret_config_cleanly() {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "mimi-desktop-test-{}-{}",
            std::process::id(),
            unique
        ));
        let cfg = DesktopConfig {
            last_remote_url: Some("https://host.lima.internal:18443".to_string()),
            auth_mode: "remote".to_string(),
            device_id: "desktop-linux-test".to_string(),
            device_name: "Ubuntu Test Box".to_string(),
        };

        save_config(&dir, &cfg).expect("save config");
        let loaded = load_config(&dir);
        assert_eq!(loaded, cfg);

        let raw = fs::read_to_string(dir.join(CONFIG_FILE_NAME)).expect("read config file");
        assert!(!raw.contains("password"));
        assert!(!raw.contains("token"));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn redacts_tokens_and_passwords_from_error_text() {
        let text = "error with mimi_rt_0123456789abcdef and SuperSecret42!";
        let clean = redact_secrets(text, &["SuperSecret42!"]);
        assert!(!clean.contains("mimi_rt_0123456789abcdef"));
        assert!(!clean.contains("SuperSecret42!"));
        assert!(clean.contains("[REDACTED_TOKEN]"));
        assert!(clean.contains("[REDACTED]"));
    }

    #[test]
    fn workspace_bridge_injects_r2_host_contract_without_top_bar() {
        assert!(WORKSPACE_BRIDGE_JS.contains("platform: 'mimi-desktop-tauri'"));
        assert!(WORKSPACE_BRIDGE_JS.contains("contract: 'mimi-ui/1'"));
        assert!(WORKSPACE_BRIDGE_JS.contains("channel: 'desktop'"));
        assert!(WORKSPACE_BRIDGE_JS.contains("mimiPlatform = 'desktop-tauri'"));
        assert!(WORKSPACE_BRIDGE_JS.contains("mimiShell = 'desktop'"));
        assert!(WORKSPACE_BRIDGE_JS.contains("mimiWorkspace = 'unified'"));
        assert!(!WORKSPACE_BRIDGE_JS.contains("mimi-desktop-bar"));
        assert!(!WORKSPACE_BRIDGE_JS.contains("padding-top: 36px"));
        assert!(!WORKSPACE_BRIDGE_JS.contains("calc(100vh - 36px)"));
        assert!(!WORKSPACE_BRIDGE_JS.contains("mountDesktopBar"));
    }
}
