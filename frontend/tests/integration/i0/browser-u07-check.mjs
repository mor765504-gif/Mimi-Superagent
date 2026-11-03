// Targeted real feature -> generated registry -> I0 loader -> browser -> real Core check.
// Controlled external fixtures only. No live or independent acceptance claim.
import { spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { mkdir, mkdtemp, writeFile, readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';
import assert from 'node:assert/strict';

const root=process.cwd(), out=path.resolve(process.env.UI26_EVIDENCE_DIR||'/tmp/u07-current-evidence');
async function checkStop(){for(const file of [path.resolve(root,'../../control/STOP_REQUESTED'),path.join(process.env.HOME,'.control-plane/failover/STOP_REQUESTED')]){try{await readFile(file);throw Error('STOP_REQUESTED '+file);}catch(e){if(e.code!=='ENOENT')throw e;}}}
await checkStop();
await mkdir(out, { recursive: true });
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const state=await mkdtemp('/tmp/u07-browser-');
const childEnv=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR','PYTHONPATH','UI26_BACKEND','UI26_I0_ROOT','UI26_U07_ROOT','UI26_U07_HISTORICAL'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));
Object.assign(childEnv,{HOME:path.join(state,'home'),HERMES_HOME:path.join(state,'hermes'),UI26_EVIDENCE_DIR:out,PYTHONNOUSERSITE:'1'});
const processes = [], checks = [], exceptions = [], consoleErrors = [], network = [];
let socket;
const start = (cmd, args, name) => {
  const p = spawn(cmd, args, { cwd: root, env: { ...childEnv, PYTHONDONTWRITEBYTECODE: '1' }, stdio: ['ignore', 'pipe', 'pipe'] });
  const record = { p, name, output: '', error: null }; processes.push(record);
  p.stdout.on('data', b => record.output += b); p.stderr.on('data', b => record.output += b);
  p.on('error', error => record.error = error);
  return record;
};
async function waitFor(url, record) {
  for (let i = 0; i < 100; i++) {
    if (record.error || record.p.exitCode !== null) throw Error(`${record.name}: ${record.error || record.output}`);
    try { const r = await fetch(url,{signal:AbortSignal.timeout(2000)}); if (r.ok) return r; } catch {}
    await delay(100);
  }
  throw Error(`Timed out: ${url}\n${record.output}`);
}
try {
  // Refuse occupied ports; never attach to or stop another owner's process.
  for (const port of [18267, 18269]) await new Promise((resolve, reject) => {
    const probe = createServer(); probe.once('error', reject);
    probe.listen(port, '127.0.0.1', () => probe.close(resolve));
  });
  const host = start(process.env.UI26_PYTHON||'python3', ['tests/integration/i0/serve-u07-fixture.py'], 'u07-host');
  await waitFor('http://127.0.0.1:18267/api/health', host);
  const profile = await mkdtemp(path.join('/tmp', 'u07-chrome-'));
  const chrome = start(process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', [
    '--headless=new', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost', '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
    '--disable-component-update', '--disable-sync', '--disable-extensions',
    '--disable-features=MediaRouter,OptimizationHints', '--metrics-recording-only',
    '--password-store=basic', '--use-mock-keychain', '--remote-debugging-port=18269',
    `--user-data-dir=${profile}`, 'about:blank'], 'chrome');
  await waitFor('http://127.0.0.1:18269/json/version', chrome);
  const pages = await (await fetch('http://127.0.0.1:18269/json/list')).json();
  socket = new WebSocket(pages.find(p => p.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  let id = 0; const pending = new Map();
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.id) { const p = pending.get(message.id); if(!p)return;pending.delete(message.id); message.error ? p.reject(Error(JSON.stringify(message.error))) : p.resolve(message.result); }
    else if(message.method==='Runtime.consoleAPICalled'&&message.params.type==='error') consoleErrors.push(message.params.args.map(a=>a.value??a.description));
    else if (message.method === 'Runtime.exceptionThrown') exceptions.push(message.params.exceptionDetails);
    else if (message.method === 'Network.responseReceived') {
      const { url, status } = message.params.response;
      if (url.startsWith('http://127.0.0.1:18267/')) network.push({ url, status });
    }
  });
  const cdp = (method, params = {}) => new Promise((resolve, reject) => { const key = ++id; const timer=setTimeout(()=>{pending.delete(key);reject(Error('CDP timeout '+method));},20000);pending.set(key, { resolve:v=>{clearTimeout(timer);resolve(v)}, reject:e=>{clearTimeout(timer);reject(e)} }); socket.send(JSON.stringify({ id: key, method, params })); });
  const evaluate = async expression => {
    const result = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  };
  const check = async (name, expression) => { await checkStop(); assert.equal(await evaluate(expression), true, name); checks.push({ name, status: 'PASS' }); };
  const until = async expression => {
    for (let i = 0; i < 100; i++) { if (await evaluate(expression)) return; await delay(50); }
    throw Error('Browser condition timed out: ' + expression);
  };
  await cdp('Runtime.enable'); await cdp('Page.enable'); await cdp('Network.enable');
  await cdp('Network.setBlockedURLs', { urls: ['https://*', 'http://fonts.*'] });
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await cdp('Page.navigate', { url: 'http://127.0.0.1:18267/' });
  await until('window.ui26?.ready === true');
  await evaluate("document.querySelector('#mimi-overview')?.open && document.querySelector('#overview-enter').click()");
  await check('overview dismissal releases workspace',`!document.querySelector('#mimi-overview').open&&!document.querySelector('#app').inert`);
  await writeFile(path.join(out,'mount-diagnostics.json'),JSON.stringify({...(await evaluate(`({mounted:window.ui26.mounted,failed:window.ui26.failed,status:document.querySelector('#shell-status')?.textContent})`)),consoleErrors},null,2));
  await check('real generated entry mounted by actual main.js', `window.ui26.mounted.includes('connections') && window.ui26.failed.length === 0`);
  await check('targeted generated registry contains exactly actual U07',`JSON.stringify(window.ui26.mounted)===JSON.stringify(['connections'])`);
  await check('fixture and trusted identity visible through I0 context', `window.ui26.ctx.fixture && window.ui26.ctx.auth.principal === 'alice' && document.querySelector('.shell-mode').textContent.includes('FIXTURE')`);
  await evaluate(`window.receipts=[]; window.statuses=[]; window.ui26.ctx.on('connections:receipt', r=>window.receipts.push(r)); window.ui26.ctx.on('connections:status', r=>window.statuses.push(r)); document.querySelector('[data-act="settings"]').click(); true`);
  await until(`document.querySelectorAll('[data-connections-facts]').length === 5`);
  await check('actual U07 renderer decorates all five original settings rows', `['wecom','zotero','bilibili','gmail','calendar'].every(s=>document.querySelector('[data-connections-facts="'+s+'"]').textContent.includes('full_ready: 否'))`);
  await evaluate(`document.querySelector('[data-act="connect"][data-id="c2"]').click(); true`);
  await until(`window.receipts.length === 1 && window.statuses.length >= 1 && document.querySelector('[data-act="connect"][data-id="c2"]').textContent === '停用'`);
  await check('original button routed to real U07 action and Core receipt/readback', `window.receipts[0].status === 'PASS' && window.receipts[0].current.source === 'zotero' && window.receipts[0].current.full_ready === true && document.querySelector('[data-connections-facts="zotero"]').textContent.includes('full_ready: 是')`);
  await check('sibling source remains disabled', `window.statuses.at(-1).sources.find(s=>s.source==='gmail').enabled === false`);
  await evaluate(`window.reloadCount=window.statuses.length; window.ui26.ctx.emit('connections:reload'); true`);
  await until(`window.statuses.length > window.reloadCount`);
  await check('mounted feature subscription remains active on shared bus', `window.statuses.at(-1).sources.find(s=>s.source==='zotero').full_ready === true`);
  const baseline = JSON.parse(await readFile(path.join(out, 'u07-source-baseline.json'), 'utf8'));
  const served = await (await fetch('http://127.0.0.1:18267/web/features/connections/feature.js')).text();
  assert.equal(createHash('sha256').update(served).digest('hex'), baseline.sha256['assembled_feature.js']);
  for (const suffix of ['/web/shell/main.js', '/web/shell/runtime.js', '/web/shell/feature-registry.generated.js', '/web/features/connections/feature.js', '/api/features/connections/action']) {
    assert.ok(network.some(row => row.url.endsWith(suffix) && row.status === 200), suffix);
  }
  assert.deepEqual(exceptions, []);
  const screenshot = await cdp('Page.captureScreenshot', { format: 'png' });
  await writeFile(path.join(out, 'u07-mounted.png'), Buffer.from(screenshot.data, 'base64'));
  const observed = await evaluate(`({mounted:window.ui26.mounted, failed:window.ui26.failed, receipt:window.receipts[0], facts:[...document.querySelectorAll('[data-connections-facts]')].map(e=>e.textContent)})`);
  const report = { status: 'PASS', checks, exceptions, network, observed,
    scope: 'I0 implementation verification of real U07 mounting, real Core, controlled external fixtures. No full U07/live/RC/independent acceptance.' };
  await writeFile(path.join(out, 'u07-browser.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} catch (error) {
  await writeFile(path.join(out, 'u07-browser.json'), JSON.stringify({ status: 'FAIL', checks, exceptions, network, error: error.stack }, null, 2));
  console.error(error); process.exitCode = 1;
} finally {
  socket?.close();
  const cleanup = [];
  for (const record of processes.reverse()) {
    if (record.p.exitCode === null && record.p.signalCode === null && !record.error) {
      const exited = new Promise(resolve => record.p.once('exit', resolve));
      record.p.kill(record.name === 'u07-host' ? 'SIGINT' : 'SIGTERM');
      await Promise.race([exited,delay(3000)]);
      if(record.p.exitCode===null&&record.p.signalCode===null){record.p.kill('SIGKILL');await exited;}
    }
    record.p.stdout.destroy();record.p.stderr.destroy();
    await writeFile(path.join(out, `${record.name}.log`), record.output);
    cleanup.push({ name: record.name, pid: record.p.pid, exitCode: record.p.exitCode, signal: record.p.signalCode });
  }
  await writeFile(path.join(out, 'process-cleanup.json'), JSON.stringify(cleanup, null, 2));
}
