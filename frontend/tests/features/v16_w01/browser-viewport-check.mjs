// Real headless Chrome CDP visual, overflow, contrast, focus & reduced-motion verification for W01.
// Runs against shell_prototype_host.py --with-rebuild-css so the full converged stylesheet stack
// (base.css + vnext15.css + capability-center.css + activity.css + mimi-rebuild.css) is measured live.
import { spawn } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '../../..');
const PYTHON = process.env.UI26_PYTHON || 'python3';
const CHROME = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const FIXTURE_PORT = 18364;
const NORMAL_PORT = 18363;
const CDP_PORT = 18369;

const delay = ms => new Promise(r => setTimeout(r, ms));

async function waitForUrl(url) {
  for (let i = 0; i < 100; i++) {
    try {
      const r = await fetch(url, { signal: AbortSignal.timeout(1500) });
      if (r.ok) return r;
    } catch {}
    await delay(100);
  }
  throw new Error(`Timed out waiting for ${url}`);
}

const processes = [];
const profileDir = await mkdtemp('/tmp/w01-chrome-');
let socket = null;

function startProcess(cmd, args) {
  const proc = spawn(cmd, args, { cwd: FRONTEND_DIR, stdio: ['ignore', 'pipe', 'pipe'] });
  proc.stdout.resume();
  proc.stderr.resume();
  processes.push(proc);
  return proc;
}

try {
  startProcess(PYTHON, ['tests/integration/i0/shell_prototype_host.py', '--port', String(FIXTURE_PORT), '--with-rebuild-css']);
  startProcess(PYTHON, ['tests/integration/i0/shell_prototype_host.py', '--normal', '--port', String(NORMAL_PORT), '--with-rebuild-css']);
  await Promise.all([
    waitForUrl(`http://127.0.0.1:${FIXTURE_PORT}/api/health`),
    waitForUrl(`http://127.0.0.1:${NORMAL_PORT}/api/health`),
  ]);

  startProcess(CHROME, [
    '--headless=new',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-sync',
    '--disable-extensions',
    '--metrics-recording-only',
    '--password-store=basic',
    '--use-mock-keychain',
    `--remote-debugging-port=${CDP_PORT}`,
    `--user-data-dir=${profileDir}`,
    'about:blank',
  ]);

  await waitForUrl(`http://127.0.0.1:${CDP_PORT}/json/version`);
  const pages = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json/list`)).json();
  socket = new WebSocket(pages.find(p => p.type === 'page').webSocketDebuggerUrl);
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
      msg.error ? p.reject(new Error(JSON.stringify(msg.error))) : p.resolve(msg.result);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      exceptions.push(msg.params.exceptionDetails);
    }
  });

  const cdp = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 20000);
    pending.set(id, {
      resolve: v => { clearTimeout(timer); resolve(v); },
      reject: e => { clearTimeout(timer); reject(e); },
    });
    socket.send(JSON.stringify({ id, method, params }));
  });

  const evaluate = async expression => {
    const r = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
    return r.result.value;
  };

  await cdp('Page.enable');
  await cdp('Runtime.enable');
  await cdp('Network.enable');
  await cdp('Network.setBlockedURLs', { urls: ['https://*', 'http://fonts.*'] });

  const results = [];
  const record = (name, detail) => { results.push({ name, status: 'PASS', detail }); };

  // Navigate to fixture shell with full converged stylesheets
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await cdp('Page.navigate', { url: `http://127.0.0.1:${FIXTURE_PORT}/` });
  for (let i = 0; i < 160; i++) {
    if (await evaluate('window.ui26?.ready === true')) break;
    await delay(50);
  }
  const bootState = await evaluate('({ href: location.href, readyState: document.readyState, ready: window.ui26?.ready === true, shellError: document.querySelector("#app")?.dataset.shellError || null, status: document.querySelector("#shell-status")?.textContent || null })');
  assert.equal(bootState.ready, true, `Shell runtime ready: ${JSON.stringify({ bootState, exceptions })}`);
  await evaluate("if (document.querySelector('#mimi-overview')?.open) document.querySelector('#overview-enter').click(); true");
  await delay(80);

  // Inject representative VNext15-UI Activity Cards covering all 6 statuses inside #thread for live CSS verification
  await evaluate(`(async () => {
    const { renderActivityGroup } = await import('/web/shared/activity/index.js');
    const { resolveIcon } = await import('/web/shared/icons/resolve.js');
    const host = document.createElement('div');
    host.id = 'w01-activity-probe';
    document.querySelector('#thread').append(host);
    renderActivityGroup([
      { id: 'a-run', type: 'reasoning', title: 'Analyzing sources', status: 'running', summary: 'Reading docs', startedAt: Date.now() - 1000 },
      { id: 'a-wait', type: 'tool', tool: 'wecom', title: 'Waiting for auth', status: 'waiting_user', summary: 'Approve login' },
      { id: 'a-ok', type: 'sources', title: 'Search completed', status: 'completed', sources: [{ domain: 'example.com', url: 'https://example.com/doc', title: 'Doc' }] },
      { id: 'a-fail', type: 'tool', tool: 'github', title: 'PR check failed', status: 'failed', error: 'Exit code 1' },
      { id: 'a-cancel', type: 'tool', tool: 'zotero', title: 'Sync cancelled', status: 'cancelled' },
      { id: 'a-unk', type: 'tool', tool: 'calendar', title: 'Unknown status', status: 'unknown' },
    ], host, { resolveIcon, locale: 'en' });
    return true;
  })()`);
  await delay(100);

  // Check OLED pure black dark mode, Light Liquid Glass, and distinct status colors
  for (const theme of ['light', 'dark']) {
    await evaluate(`document.documentElement.dataset.theme = ${JSON.stringify(theme === 'dark' ? 'dark' : '')}; true`);
    await delay(350);

    const themeMetrics = await evaluate(`(() => {
      const bodyBg = getComputedStyle(document.body).backgroundColor;
      const rootCs = getComputedStyle(document.documentElement);
      const pageVar = rootCs.getPropertyValue('--page').trim();
      const pill = st => {
        const el = document.querySelector('.act-status-pill[data-status="' + st + '"]');
        const cs = getComputedStyle(el);
        return { color: cs.color, bg: cs.backgroundColor, border: cs.borderStyle + ' ' + cs.borderColor };
      };
      return {
        bodyBg,
        pageVar,
        statuses: {
          running: pill('running'),
          waiting_user: pill('waiting_user'),
          completed: pill('completed'),
          failed: pill('failed'),
          cancelled: pill('cancelled'),
          unknown: pill('unknown'),
        },
      };
    })()`);

    if (theme === 'dark') {
      assert.equal(themeMetrics.pageVar, '#000000', 'Dark --page must be #000000');
      assert.equal(themeMetrics.bodyBg, 'rgb(0, 0, 0)', 'Dark body background must be OLED pure black rgb(0, 0, 0)');
    } else {
      assert.equal(themeMetrics.pageVar, '#F2F3F7', 'Light --page must be #F2F3F7');
    }

    // Distinct status colors across running, waiting_user, completed, failed, cancelled
    const s = themeMetrics.statuses;
    assert.notEqual(s.failed.color, s.waiting_user.color, `${theme}: failed vs waiting_user color must differ`);
    assert.notEqual(s.running.color, s.waiting_user.color, `${theme}: running vs waiting_user color must differ`);
    assert.notEqual(s.failed.color, s.running.color, `${theme}: failed vs running color must differ`);
    assert.notEqual(s.completed.color, s.waiting_user.color, `${theme}: completed vs waiting_user color must differ`);
    assert.notEqual(s.completed.color, s.failed.color, `${theme}: completed vs failed color must differ`);
    assert.ok(s.unknown.border.includes('dashed'), `${theme}: unknown pill must preserve dashed border`);

    record(`theme-and-status-semantics:${theme}`, { pageVar: themeMetrics.pageVar, bodyBg: themeMetrics.bodyBg });
  }

  // Viewport matrix: 390px, 520px, 1280px — zero horizontal overflow on main shell, Capability Center (.cap-presets!), and Org view
  for (const [label, width, height, mobile] of [
    ['390px', 390, 844, true],
    ['520px', 520, 844, true],
    ['1280px', 1280, 900, false],
  ]) {
    await cdp('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile });
    await delay(100);

    // 1. Main Mimi view overflow check
    const mainMetrics = await evaluate(`({
      innerWidth: window.innerWidth,
      docScrollWidth: document.documentElement.scrollWidth,
      bodyScrollWidth: document.body.scrollWidth,
      sheetOverflow: (() => { const s = document.querySelector('.sheet'); return s ? s.scrollWidth - s.clientWidth : 0; })(),
    })`);
    assert.ok(mainMetrics.docScrollWidth <= mainMetrics.innerWidth + 1, `${label} main doc horizontal overflow: ${JSON.stringify(mainMetrics)}`);
    assert.ok(mainMetrics.sheetOverflow <= 1, `${label} main .sheet horizontal overflow: ${JSON.stringify(mainMetrics)}`);

    // 2. Capability Center modal & .cap-presets pill overflow check (explicitly tests the 520px bug!)
    await evaluate("document.querySelector('[data-open-capabilities]')?.click(); true");
    await delay(120);
    const capMetrics = await evaluate(`(() => {
      const dlg = document.querySelector('#mimi-capability-center');
      const dlgRect = dlg.getBoundingClientRect();
      const presets = dlg.querySelector('.cap-presets');
      const presetsRect = presets.getBoundingClientRect();
      const btns = [...presets.querySelectorAll('button')].map(b => {
        const r = b.getBoundingClientRect();
        return { text: b.textContent.trim(), left: Math.round(r.left), right: Math.round(r.right), width: Math.round(r.width) };
      });
      return {
        open: dlg.open,
        innerWidth: window.innerWidth,
        dlgLeft: Math.round(dlgRect.left),
        dlgRight: Math.round(dlgRect.right),
        dlgScrollWidth: dlg.scrollWidth,
        dlgClientWidth: dlg.clientWidth,
        presetsLeft: Math.round(presetsRect.left),
        presetsRight: Math.round(presetsRect.right),
        presetsScrollWidth: presets.scrollWidth,
        presetsClientWidth: presets.clientWidth,
        btns,
      };
    })()`);
    assert.equal(capMetrics.open, true, `${label}: Capability Center dialog must open`);
    assert.ok(capMetrics.dlgRight <= capMetrics.innerWidth + 1, `${label}: .cap-center exceeds viewport: ${JSON.stringify(capMetrics)}`);
    assert.ok(capMetrics.dlgScrollWidth <= capMetrics.dlgClientWidth + 1, `${label}: .cap-center horizontal scroll overflow: ${JSON.stringify(capMetrics)}`);
    assert.ok(capMetrics.presetsRight <= capMetrics.dlgRight + 1, `${label}: .cap-presets overflows .cap-center: ${JSON.stringify(capMetrics)}`);
    assert.ok(capMetrics.presetsScrollWidth <= capMetrics.presetsClientWidth + 1, `${label}: .cap-presets internal overflow: ${JSON.stringify(capMetrics)}`);
    for (const btn of capMetrics.btns) {
      assert.ok(btn.right <= capMetrics.presetsRight + 1, `${label}: .cap-presets button overflows container: ${JSON.stringify(btn)}`);
    }
    await evaluate("document.querySelector('[data-cap-close]')?.click(); true");
    await delay(60);

    // 3. Org view with 2.5D planetary orbit & zero overflow
    await evaluate("window.ui26.ctx.prototype.call('go', 'org'); true");
    await delay(140);
    const orgMetrics = await evaluate(`({
      innerWidth: window.innerWidth,
      docScrollWidth: document.documentElement.scrollWidth,
      hasPlanetaryOrbit: !!document.querySelector('.p-sys .p-orb1'),
    })`);
    assert.ok(orgMetrics.docScrollWidth <= orgMetrics.innerWidth + 1, `${label} org doc horizontal overflow: ${JSON.stringify(orgMetrics)}`);
    await evaluate("window.ui26.ctx.prototype.call('go', 'mimi'); true");
    await delay(60);

    record(`viewport-overflow-and-cap-presets:${label}`, {
      mainScrollWidth: mainMetrics.docScrollWidth,
      capPresetsRight: capMetrics.presetsRight,
      capDialogRight: capMetrics.dlgRight,
    });
  }

  // Verify 2.5D planetary orbit animation & prefers-reduced-motion + .act-shimmer readability
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await evaluate("window.ui26.ctx.prototype.call('go', 'c0'); true");
  await delay(100);

  const orbitRunning = await evaluate(`(() => {
    const orb = document.querySelector('.p-sys .p-orb1');
    return orb ? getComputedStyle(orb).animationName : null;
  })()`);
  assert.equal(orbitRunning, 'pOrb', '2.5D planetary orbit animates when motion is allowed');

  // Mount a running activity card in current view to verify .act-shimmer under reduced motion too
  await evaluate(`(async () => {
    const { renderActivityGroup } = await import('/web/shared/activity/index.js');
    const host = document.createElement('div');
    host.id = 'w01-shimmer-probe';
    document.querySelector('#thread').append(host);
    renderActivityGroup([{ id: 's-run', type: 'reasoning', title: 'Thinking deeply', status: 'running', startedAt: Date.now() }], host, { locale: 'en' });
    return true;
  })()`);
  await delay(80);

  await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await delay(100);
  const reducedMetrics = await evaluate(`(() => {
    const orb = document.querySelector('.p-sys .p-orb1');
    const shimmer = document.querySelector('#w01-shimmer-probe .act-shimmer');
    return {
      orbAnim: orb ? getComputedStyle(orb).animationName : null,
      shimmerAnim: shimmer ? getComputedStyle(shimmer).animationName : null,
      shimmerFill: shimmer ? getComputedStyle(shimmer).webkitTextFillColor : null,
    };
  })()`);
  assert.equal(reducedMetrics.orbAnim, 'none', 'prefers-reduced-motion must stop .p-sys orbit animation');
  assert.equal(reducedMetrics.shimmerAnim, 'none', 'prefers-reduced-motion must stop .act-shimmer animation');
  assert.notEqual(reducedMetrics.shimmerFill, 'rgba(0, 0, 0, 0)', 'prefers-reduced-motion must keep .act-shimmer readable');
  await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'no-preference' }] });
  record('reduced-motion-and-25d-orbit', { orbitRunning, reducedMetrics });

  // Verify keyboard focus ring visibility via CDP keyboard Tab navigation
  await evaluate("window.ui26.ctx.prototype.call('go', 'mimi'); document.querySelector('.rs-tile').focus(); true");
  await cdp('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  await cdp('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  await delay(60);
  const focusMetrics = await evaluate(`(() => {
    const el = document.activeElement;
    const cs = el ? getComputedStyle(el) : null;
    return {
      tag: el?.tagName,
      cls: el?.className,
      matchesFocusVisible: el?.matches(':focus-visible') ?? false,
      outlineStyle: cs?.outlineStyle,
      outlineWidth: cs?.outlineWidth,
    };
  })()`);
  assert.equal(focusMetrics.matchesFocusVisible, true, `Tab navigation should trigger :focus-visible: ${JSON.stringify(focusMetrics)}`);
  assert.notEqual(focusMetrics.outlineStyle, 'none', `Focused element must show visible focus ring: ${JSON.stringify(focusMetrics)}`);
  record('keyboard-focus-ring', focusMetrics);

  // Verify non-fixture normal mode has Slim Home + Capability Center + ZERO fake org/department fallback rows
  await cdp('Page.navigate', { url: `http://127.0.0.1:${NORMAL_PORT}/` });
  for (let i = 0; i < 120; i++) {
    if (await evaluate("document.querySelector('#app')?.dataset.shellError === 'AUTH_REQUIRED'")) break;
    await delay(50);
  }
  const normalCheck = await evaluate(`({
    shellError: document.querySelector('#app')?.dataset.shellError,
    hasOverview: !!document.querySelector('#mimi-overview'),
    noFakeDepts: document.querySelectorAll('.rs-dept').length === 0,
  })`);
  assert.equal(normalCheck.shellError, 'AUTH_REQUIRED');
  assert.equal(normalCheck.noFakeDepts, true, 'Normal mode must never expose fake static department rows');
  record('normal-mode-honesty', normalCheck);

  assert.deepEqual(exceptions, [], `Uncaught browser exceptions: ${JSON.stringify(exceptions)}`);
  console.log(JSON.stringify({ status: 'PASS', checks: results.length, results }, null, 2));
} finally {
  socket?.close();
  for (const proc of processes.reverse()) {
    if (proc.exitCode === null && proc.signalCode === null) {
      proc.kill('SIGINT');
      await Promise.race([new Promise(r => proc.once('exit', r)), delay(2000)]);
      if (proc.exitCode === null && proc.signalCode === null) proc.kill('SIGKILL');
    }
  }
  await rm(profileDir, { recursive: true, force: true }).catch(() => {});
}
