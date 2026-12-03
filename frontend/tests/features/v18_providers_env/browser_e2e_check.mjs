// Real Headless Chrome CDP + Live Python HTTP Server E2E Verification for VNext18 Settings Center (Spec 01-09).
import { spawn } from 'node:child_process';
import net from 'node:net';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '../../..');
const REPO_ROOT = path.resolve(FRONTEND_DIR, '..');
const PYTHON_BIN = process.env.V18_PYTHON || '/Users/jeonchoi/Dev/vnext18-runtime/venv/bin/python';
const CHROME_BIN = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

const delay = ms => new Promise(r => setTimeout(r, ms));

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

async function waitForUrl(url, proc, label) {
  for (let i = 0; i < 100; i++) {
    if (proc.exitCode !== null) throw new Error(`${label} exited early (${proc.exitCode})`);
    try {
      const r = await fetch(url, { signal: AbortSignal.timeout(1500) });
      if (r.ok) return r;
    } catch {}
    await delay(100);
  }
  throw new Error(`Timed out waiting for ${label} at ${url}`);
}

const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'v18-prov-chrome-'));
const stateRoot = path.join(tmpDir, 'state');
const chromeProfile = path.join(tmpDir, 'chrome-profile');
await fs.mkdir(stateRoot, { recursive: true, mode: 0o700 });
await fs.mkdir(chromeProfile, { recursive: true });

const httpPort = await getFreePort();
const cdpPort = await getFreePort();

const serverScript = `
import base64, json, os, sys
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(REPO_ROOT)})
sys.path.insert(0, ${JSON.stringify(FRONTEND_DIR)})
from frontend.server.app import App, create_server

state_root = Path(${JSON.stringify(stateRoot)})
codex_auth = state_root / "codex_auth.json"
hdr = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').decode().rstrip("=")
body = base64.urlsafe_b64encode(json.dumps({
    "exp": 4102444800,
    "email": "browser.user@example.com",
    "https://api.openai.com/auth": {"chatgpt_plan_type": "plus", "chatgpt_account_id": "acct_browser_1"}
}).encode()).decode().rstrip("=")
jwt_tok = f"{hdr}.{body}.fakesig"
codex_auth.write_text(json.dumps({
    "auth_mode": "chatgpt",
    "tokens": {"access_token": jwt_tok, "refresh_token": "rt_browser_secret", "id_token": jwt_tok}
}), encoding="utf-8")

class _PrefsService:
    def __init__(self):
        self.v = 1
        self.vals = {"off_peak_browsing_enabled": False, "auto_collect_follow_enabled": False, "proactive_suggestions_enabled": False}
    def get(self, *_a):
        return {"version": self.v, "timezone": "Asia/Shanghai", "consumers": {}, "values": dict(self.vals)}
    def save(self, _p, _pr, changes, expected_version=0, request_key=""):
        self.vals.update(changes)
        self.v += 1
        return {"saved_version": self.v, "preferences": self.get()}

app = App(
    root=Path(${JSON.stringify(FRONTEND_DIR)}),
    fixture=True,
    services={
        "v18_state_root": state_root,
        "codex_auth_path": codex_auth,
        "preferences": _PrefsService(),
    },
)
app.set_auth_provider(lambda _r: {"authenticated": True, "principal": "browser-owner", "profile": "default"})
app.register_features()
srv = create_server(app, port=${httpPort})
print("READY", flush=True)
srv.serve_forever()
`;

let hostProc = null;
let chromeProc = null;
let socket = null;

try {
  hostProc = spawn(PYTHON_BIN, ['-c', serverScript], {
    cwd: FRONTEND_DIR,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
  });
  let hostOut = '';
  hostProc.stdout.on('data', d => { hostOut += d; });
  hostProc.stderr.on('data', d => { hostOut += d; });
  await waitForUrl(`http://127.0.0.1:${httpPort}/api/health`, hostProc, 'ui26-host');

  chromeProc = spawn(CHROME_BIN, [
    '--headless=new',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-extensions',
    `--remote-debugging-port=${cdpPort}`,
    `--user-data-dir=${chromeProfile}`,
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });

  await waitForUrl(`http://127.0.0.1:${cdpPort}/json/version`, chromeProc, 'chrome');
  const pages = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
  const pageWs = pages.find(p => p.type === 'page')?.webSocketDebuggerUrl;
  assert.ok(pageWs, 'Chrome page target available');

  socket = new WebSocket(pageWs);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true });
    socket.addEventListener('error', reject, { once: true });
  });

  let seq = 0;
  const pending = new Map();
  const exceptions = [];
  socket.addEventListener('message', ev => {
    const msg = JSON.parse(ev.data);
    if (msg.id) {
      const p = pending.get(msg.id);
      if (!p) return;
      pending.delete(msg.id);
      if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
      else p.resolve(msg.result);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      exceptions.push(msg.params.exceptionDetails?.text || 'exception');
    }
  });
  const cdp = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 15000);
    pending.set(id, {
      resolve: v => { clearTimeout(timer); resolve(v); },
      reject: e => { clearTimeout(timer); reject(e); },
    });
    socket.send(JSON.stringify({ id, method, params }));
  });
  const evalJs = async expr => {
    const res = await cdp('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (res.exceptionDetails) {
      console.error('BROWSER_EXCEPTIONS:', exceptions);
      throw new Error(JSON.stringify(res.exceptionDetails));
    }
    return res.result?.value;
  };

  await cdp('Page.enable');
  await cdp('Runtime.enable');
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1280, height: 800, deviceScaleFactor: 2, mobile: false });
  await cdp('Page.navigate', { url: `http://127.0.0.1:${httpPort}/` });

  // Wait for shell ready, then open settings panel
  await evalJs(`new Promise((resolve, reject) => {
    const t0 = Date.now();
    const tick = () => {
      if (window.ui26?.ready) {
        const btn = document.querySelector('[data-act="settings"]');
        if (btn) { btn.click(); return resolve(true); }
      }
      if (Date.now() - t0 > 15000) return reject(new Error('ui26.ready / Settings button not found: ready=' + Boolean(window.ui26?.ready) + ' err=' + document.querySelector('#app')?.getAttribute('data-shell-error')));
      setTimeout(tick, 50);
    };
    tick();
  })`);

  // Wait for [data-settings-variant="A"] and loaded state
  const iaCheck = await evalJs(`new Promise((resolve, reject) => {
    const t0 = Date.now();
    const tick = () => {
      const root = document.querySelector('[data-settings-variant="A"]');
      const codex = document.querySelector('[data-sc-codex-banner]');
      if (root && codex && document.querySelectorAll('[data-sc-section]').length === 8) {
        return resolve({
          variant: root.getAttribute('data-settings-variant'),
          sections: document.querySelectorAll('[data-sc-section]').length,
          hasSlot: Boolean(document.querySelector('[data-settings-slot="personalization"]')),
          overflowDesktop: document.documentElement.scrollWidth > window.innerWidth,
        });
      }
      if (Date.now() - t0 > 10000) return reject(new Error('Settings Center IA did not mount'));
      setTimeout(tick, 50);
    };
    tick();
  })`);

  assert.equal(iaCheck.variant, 'A');
  assert.equal(iaCheck.sections, 8);
  assert.equal(iaCheck.hasSlot, true);
  assert.equal(iaCheck.overflowDesktop, false, 'Zero horizontal overflow on desktop 1280px');

  // Verify 4-theme computed styles (OLED #000000, Quiet Violet #72246C CTA, 44pt row height)
  await evalJs(`
    document.querySelector('[data-v18-act="theme-mode"][data-value="dark"]').click();
    document.querySelector('[data-v18-act="color-theme"][data-value="quiet-violet"]').click();
  `);
  await delay(350);
  const styleCheck = await evalJs(`(() => {
    const bodyBg = getComputedStyle(document.body).backgroundColor;
    const cta = document.querySelector('.sc-btn-primary');
    const ctaBg = cta ? getComputedStyle(cta).backgroundColor : '';
    const row = document.querySelector('.sc-row');
    const rowMinH = row ? getComputedStyle(row).minHeight : '';
    const navGlass = document.querySelector('.sc-nav-glass');
    const navBlur = navGlass ? (getComputedStyle(navGlass).backdropFilter || getComputedStyle(navGlass).webkitBackdropFilter) : '';
    const rowBlur = row ? (getComputedStyle(row).backdropFilter || getComputedStyle(row).webkitBackdropFilter) : '';
    return {
      theme: document.documentElement.dataset.theme,
      colorTheme: document.documentElement.dataset.colorTheme,
      bodyBg,
      ctaBg,
      rowMinH,
      navBlur,
      rowBlur,
    };
  })()`);
  assert.equal(styleCheck.theme, 'dark');
  assert.equal(styleCheck.colorTheme, 'quiet-violet');
  assert.equal(styleCheck.bodyBg, 'rgb(0, 0, 0)', 'Dark OLED true #000000');
  assert.equal(styleCheck.ctaBg, 'rgb(114, 36, 108)', 'Quiet Violet primary CTA #72246C');
  assert.equal(styleCheck.rowMinH, '44px', '44pt grouped row height');
  assert.match(styleCheck.navBlur, /blur\(/, 'Liquid glass present on nav');
  assert.equal(styleCheck.rowBlur, 'none', 'No liquid glass on content rows');

  // Verify remaining 3 theme permutations
  for (const [tm, ct] of [['light', 'mist-blue'], ['light', 'quiet-violet'], ['dark', 'mist-blue']]) {
    await evalJs(`
      document.querySelector('[data-v18-act="theme-mode"][data-value="${tm}"]').click();
      document.querySelector('[data-v18-act="color-theme"][data-value="${ct}"]').click();
    `);
    await delay(320);
    const themeSnap = await evalJs(`({
      theme: document.documentElement.dataset.theme,
      colorTheme: document.documentElement.dataset.colorTheme,
      bodyBg: getComputedStyle(document.body).backgroundColor,
    })`);
    assert.equal(themeSnap.colorTheme, ct);
    if (tm === 'dark') assert.equal(themeSnap.bodyBg, 'rgb(0, 0, 0)', `Dark OLED #000000 for ${ct}`);
  }

  // Click Reuse Codex Auth in real browser -> verify real HTTP roundtrip updates DOM
  await evalJs(`document.querySelector('[data-sc-act="reuse-codex"]').click()`);
  const codexUpdated = await evalJs(`new Promise((resolve, reject) => {
    const t0 = Date.now();
    const tick = () => {
      const pill = document.querySelector('[data-sc-identity="model_providers"] strong')?.textContent || '';
      if (pill.includes('1') && pill.includes('Codex')) return resolve(pill);
      if (Date.now() - t0 > 8000) return reject(new Error('Codex reuse did not update UI: ' + pill));
      setTimeout(tick, 50);
    };
    tick();
  })`);
  assert.match(codexUpdated, /1.*Codex/);

  // Responsive mobile check (390x844)
  await cdp('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await delay(100);
  const mobileOverflow = await evalJs(`document.documentElement.scrollWidth > window.innerWidth`);
  assert.equal(mobileOverflow, false, 'Zero horizontal overflow on mobile 390px');
  assert.deepEqual(exceptions, [], 'Zero uncaught runtime exceptions in real Chrome');

  console.log('BROWSER_E2E_PASS', JSON.stringify({ iaCheck, styleCheck, codexUpdated, mobileOverflow }));
} finally {
  socket?.close();
  chromeProc?.kill('SIGKILL');
  hostProc?.kill('SIGKILL');
  await fs.rm(tmpDir, { recursive: true, force: true });
}
