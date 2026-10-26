// U06-only isolated browser command. CDP Browser.close replaces dump-dom's
// failing teardown; the actual Chrome child must exit 0 for this command to pass.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, mkdir, readFile, writeFile } from 'node:fs/promises';
import { openSync, closeSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const evidence = path.join(root, 'tests/features/mimi_feed_source/evidence/attempt3',
  'browser-' + new Date().toISOString().replace(/[:.]/g, '-'));
await mkdir(evidence, { recursive: true });
const dependencies = {};
for (const relative of ['web/shared/feed/content.js', 'web/features/mimi_feed_source/feature.js',
  '../U24/web/features/mimi_feed_state/feature.js', '../U24/server/features/mimi_feed_state/feature.py',
  '../U24/.local/backend/core/assisthub_core/ui26_schema_mimi_feed_state.sql',
  '../U24/tests/features/mimi_feed_state/support.py', '../I0/web/shared/ui/events.js', '../I0/web/styles/base.css',
  'tests/features/mimi_feed_source/read-state-server.py', 'tests/features/mimi_feed_source/read-state-check.mjs',
  'tests/features/mimi_feed_source/read-state-cdp.mjs']) {
  const absolute = path.resolve(root, relative);
  dependencies[absolute] = createHash('sha256').update(await readFile(absolute)).digest('hex');
}
await writeFile(path.join(evidence, 'source-identities.json'), JSON.stringify(dependencies, null, 2));
const profile = await mkdtemp('/private/tmp/ui26-u06-chrome-a3-');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(check, label, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) { const value = await check(); if (value) return value; await delay(100); }
  throw new Error('Timed out: ' + label);
}
async function freePort(port) {
  const net = await import('node:net');
  const server = net.createServer();
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(port, '127.0.0.1', resolve); });
  await new Promise(resolve => server.close(resolve));
}
function launch(command, args, name, env = process.env) {
  const fd = openSync(path.join(evidence, name + '.log'), 'wx');
  const child = spawn(command, args, { cwd: root, env, stdio: ['ignore', fd, fd] });
  closeSync(fd);
  const result = once(child, 'exit').then(([code, signal]) => ({ code, signal }));
  return { child, result };
}
let server, chrome, ws, cdp, failure;
const summary = { profile, ports: { server: 18369, cdp: 18360 }, evidence };
try {
  await freePort(18369); await freePort(18360);
  server = launch('python3', ['tests/features/mimi_feed_source/read-state-server.py'], 'server', {
    ...process.env, PYTHONDONTWRITEBYTECODE: '1', UI26_FEED_BROWSER_RESULT: path.join(evidence, 'page.json'),
  });
  await until(async () => { try { return (await fetch('http://127.0.0.1:18369/api/health')).ok; } catch { return false; } }, 'U06 server');
  chrome = launch('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-background-networking', '--disable-component-update', '--disable-sync',
    '--disable-extensions', '--metrics-recording-only',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
    '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=18360',
    '--user-data-dir=' + profile, '--window-size=1440,1000', 'about:blank',
  ], 'chrome');
  const version = await until(async () => {
    try { return await (await fetch('http://127.0.0.1:18360/json/version')).json(); } catch { return null; }
  }, 'isolated CDP');
  ws = new WebSocket(version.webSocketDebuggerUrl);
  await once(ws, 'open');
  let next = 1;
  const pending = new Map();
  cdp = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    const id = next++;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error('CDP timeout: ' + method)); }, 15000);
    pending.set(id, { resolve, reject, timer });
    ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
  });
  const blocked = [];
  ws.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.id) {
      const request = pending.get(message.id);
      if (!request) return;
      clearTimeout(request.timer); pending.delete(message.id);
      if (message.error) request.reject(new Error(JSON.stringify(message.error))); else request.resolve(message.result);
    } else if (message.method === 'Fetch.requestPaused') {
      const { requestId, request } = message.params;
      const allowed = request.url.startsWith('http://127.0.0.1:18369/');
      if (!allowed) blocked.push(request.url);
      cdp(allowed ? 'Fetch.continueRequest' : 'Fetch.failRequest',
        allowed ? { requestId } : { requestId, errorReason: 'BlockedByClient' }, message.sessionId).catch(error => { failure ||= error; });
    }
  });
  const { targetId } = await cdp('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp('Target.attachToTarget', { targetId, flatten: true });
  await cdp('Page.enable', {}, sessionId);
  await cdp('Fetch.enable', { patterns: [{ urlPattern: '*' }] }, sessionId);
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false }, sessionId);
  await cdp('Page.navigate', { url: 'http://127.0.0.1:18369/' }, sessionId);
  const page = await until(async () => {
    const result = await cdp('Runtime.evaluate', { expression: 'window.u06Result || null', returnByValue: true }, sessionId);
    return result.result?.value;
  }, 'page assertions');
  // Ensure the page's actual POST receipt has reached the isolated host.
  await until(async () => { try { return JSON.parse(await readFile(path.join(evidence, 'page.json'), 'utf8')); } catch { return null; } }, 'recorded page receipt');
  const ax = await cdp('Accessibility.getFullAXTree', {}, sessionId);
  await writeFile(path.join(evidence, 'accessibility.json'), JSON.stringify(ax, null, 2));
  if (page.status === 'PASS') assert.ok(ax.nodes.some(n => !n.ignored && n.role?.value === 'image' && n.name?.value === '已读状态未知'), 'unknown state must appear in actual accessibility tree');
  const dom = await cdp('Runtime.evaluate', { expression: 'document.documentElement.outerHTML', returnByValue: true }, sessionId);
  await writeFile(path.join(evidence, 'dom.html'), dom.result.value);
  const screenshot = await cdp('Page.captureScreenshot', { format: 'png' }, sessionId);
  await writeFile(path.join(evidence, 'desktop.png'), Buffer.from(screenshot.data, 'base64'));
  summary.page = page;
  summary.blocked_non_loopback = blocked;
  assert.equal(page.status, 'PASS', JSON.stringify(page));
  assert.equal(blocked.length, 0, 'unexpected non-loopback page requests');
} catch (error) { failure ||= error; }
finally {
  if (chrome) {
    try {
      if (cdp && ws?.readyState === WebSocket.OPEN) await cdp('Browser.close');
      else chrome.child.kill('SIGTERM');
      summary.chrome_exit = await Promise.race([chrome.result, delay(15000).then(() => null)]);
      if (!summary.chrome_exit) throw new Error('Chrome did not exit after Browser.close');
      assert.equal(summary.chrome_exit.code, 0, 'Chrome child exit must be zero');
      assert.equal(summary.chrome_exit.signal, null);
    } catch (error) { failure ||= error; chrome.child.kill('SIGKILL'); }
  }
  ws?.close();
  if (server) {
    server.child.kill('SIGINT');
    summary.server_exit = await Promise.race([server.result, delay(5000).then(() => null)]);
    if (!summary.server_exit || summary.server_exit.code !== 0) {
      failure ||= new Error('U06 server did not exit cleanly'); server.child.kill('SIGKILL');
    }
  }
  summary.status = failure ? 'FAIL' : 'PASS';
  if (failure) summary.error = failure.stack;
  await writeFile(path.join(evidence, 'command.json'), JSON.stringify(summary, null, 2));
  console.log(JSON.stringify(summary, null, 2));
}
if (failure) process.exitCode = 1;
