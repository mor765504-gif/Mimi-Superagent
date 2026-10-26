// Dependency-free isolated Chrome DevTools smoke of the actual Python host.
// No remote service calls. This is implementation verification, not independent acceptance.
import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, writeFile, readFile } from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
const root = process.cwd(), out = path.join(root, '.local/i0-browser');
await mkdir(out, { recursive: true });
const processes = [];
const chrome = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const start = (cmd, args) => { const p = spawn(cmd, args, { cwd: root, stdio: ['ignore', 'pipe', 'pipe'] }); processes.push(p); let output = ''; p.stdout.on('data', b => output += b); p.stderr.on('data', b => output += b); p.on('error', error => output += error.message); return { p, output: () => output }; };
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
async function waitFor(url) {
  for (let i = 0; i < 100; i++) { try { const r = await fetch(url); if (r.ok) return r; } catch {} await delay(100); }
  throw new Error('Timed out: ' + url);
}
const checks = [], exceptions = [];
let socket;
try {
  start('python3', ['server/app.py', '--port', '18263']);
  start('python3', ['server/app.py', '--fixture', '--port', '18264']);
  await Promise.all([waitFor('http://127.0.0.1:18263/api/health'), waitFor('http://127.0.0.1:18264/api/health')]);
  const profile = await mkdtemp(path.join(out, 'chrome-'));
  const browser = start(chrome, ['--headless=new', '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions', '--disable-features=MediaRouter,OptimizationHints', '--metrics-recording-only', '--password-store=basic', '--use-mock-keychain', '--remote-debugging-port=18269', `--user-data-dir=${profile}`, 'about:blank']);
  await waitFor('http://127.0.0.1:18269/json/version');
  const pages = await (await fetch('http://127.0.0.1:18269/json/list')).json();
  socket = new WebSocket(pages.find(p => p.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  let id = 0; const pending = new Map();
  socket.addEventListener('message', event => { const message = JSON.parse(event.data); if (message.id) { const p = pending.get(message.id); pending.delete(message.id); message.error ? p.reject(Error(JSON.stringify(message.error))) : p.resolve(message.result); } else if (message.method === 'Runtime.exceptionThrown') exceptions.push(message.params.exceptionDetails); });
  const cdp = (method, params = {}) => new Promise((resolve, reject) => { const key = ++id; pending.set(key, { resolve, reject }); socket.send(JSON.stringify({ id: key, method, params })); });
  const evaluate = async expression => { const r = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails)); return r.result.value; };
  await cdp('Runtime.enable'); await cdp('Page.enable'); await cdp('Network.enable');
  await cdp('Network.setBlockedURLs', { urls: ['https://*', 'http://fonts.*'] });
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  const navigate = async port => {
    await cdp('Page.navigate', { url: `http://127.0.0.1:${port}/` });
    for (let i = 0; i < 100; i++) { if (await evaluate('window.ui26?.ready === true')) return; await delay(50); }
    throw Error('UI failed to mount on ' + port);
  };
  const check = async (name, expression) => { assert.equal(await evaluate(expression), true, name); checks.push({ name, status: 'PASS' }); };
  const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click(); true`);
  const screenshot = async name => { await delay(80); const result = await cdp('Page.captureScreenshot', { format: 'png' }); await writeFile(path.join(out, name), Buffer.from(result.data, 'base64')); };
  if (process.env.UI26_PROTOTYPE_SOURCE) {
    const baseline = path.join(out, 'source-fixture'); await mkdir(baseline, {recursive:true});
    const source = await readFile(process.env.UI26_PROTOTYPE_SOURCE, 'utf8');
    await writeFile(path.join(baseline, 'index.html'), source.replace(/<link[^>]+https:\/\/fonts[^>]+>/g, ''));
    start('python3', ['-m','http.server','18265','--bind','127.0.0.1','--directory',baseline]);
    await waitFor('http://127.0.0.1:18265/');
    await cdp('Page.navigate', {url:'http://127.0.0.1:18265/'});
    for(let i=0;i<100;i++){if(await evaluate("!!document.querySelector('#thread .hero .av')")) break; await delay(50)}
    await evaluate("document.head.insertAdjacentHTML('beforeend','<style>*{animation:none!important;transition:none!important;caret-color:transparent!important}</style>'); true");
    await screenshot('source-desktop.png');
    checks.push({name:'fixed source browser reference captured',status:'PASS'});
  }
  await navigate(18264);
  await evaluate("document.head.insertAdjacentHTML('beforeend','<style>*{animation:none!important;transition:none!important;caret-color:transparent!important}</style>'); true");
  await check('fixture label, mascot atlas and original message render', `document.querySelector('.shell-mode')?.textContent.includes('FIXTURE') && !!document.querySelector('#atlas-img') && document.querySelector('#thread').textContent.includes('导师')`);
  await screenshot('fixture-desktop.png');
  await click('[data-act="theme"]');
  await check('theme toggle', `document.documentElement.dataset.theme === 'dark'`);
  await click('[data-act="theme"]');
  await click('[data-act="panel"]');
  await check('detail panel opens', `document.querySelector('#app').classList.contains('calm') === false`);
  await click('[data-act="track"][data-id="t1"]');
  await delay(25);
  await check('fixture task checkbox retains original interaction', `window.ui26.ctx.prototype.get('TRACK').find(x=>x.id==='t1').done === true`);
  await click('[data-act="new-goal"]'); await delay(25);
  await evaluate(`document.querySelector('#g-name').value='I0 fixture goal'; document.querySelector('#g-step').value='first'; true`);
  await click('[data-act="save-goal"]'); await delay(25);
  await check('fixture goal form saves through original action', `window.ui26.ctx.prototype.get('GOALS')[0].title === 'I0 fixture goal'`);
  await click('[data-act="new-group"]'); await delay(25);
  await click('[data-act="nk"][data-id="group"]'); await delay(25);
  await evaluate(`document.querySelector('#mf-name').value='I0 fixture group'; true`);
  await click('[data-act="create-group"]'); await delay(25);
  await check('fixture group form navigates original shell', `window.ui26.ctx.prototype.get('GROUPS').some(g=>g.name==='I0 fixture group')`);
  await evaluate(`window.ui26.ctx.dispatch('view',{id:'org'}).then(()=>true)`); await delay(100);
  await check('original organization graph mounts', `!!document.querySelector('#ograph .gn2')`);
  await screenshot('fixture-organization.png');
  await cdp('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await evaluate(`window.ui26.ctx.prototype.call('go','mimi'); true`);
  await delay(100); await click('[data-act="panel-close"]'); await delay(50); await screenshot('fixture-mobile.png');
  await check('mobile mode label does not overlap identity', `(()=>{const a=document.querySelector('.shell-mode').getBoundingClientRect(),b=document.querySelector('#ident').getBoundingClientRect();return a.bottom<=b.top||a.top>=b.bottom||a.right<=b.left||a.left>=b.right})()`);
  await check('mobile shell remains within viewport', `document.documentElement.scrollWidth <= innerWidth + 1`);
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await navigate(18263);
  await check('normal mode has no sample domain state or success claims', `document.querySelector('.mebtn .who b').textContent==='访客' && !window.ui26.ctx.fixture && ['TASKS','WORKERS','FEED','MEMORY','GOALS','SEATS'].every(n=>window.ui26.ctx.prototype.get(n).length===0) && !document.querySelector('#thread').textContent.includes('导师') && document.querySelector('#thread').textContent.includes('尚未连接')`);
  await evaluate(`document.querySelector('#input').value='keep this draft'; document.querySelector('#composer').requestSubmit(); true`);
  await delay(50);
  await check('unavailable chat preserves draft and creates no fake reply', `document.querySelector('#input').value==='keep this draft' && Object.keys(window.ui26.ctx.prototype.get('THREADS')).length===0 && document.querySelector('#shell-status').textContent.includes('尚未连接')`);
  await check('normal API reports missing feature, not success', `(async()=>{const r=await fetch('/api/features/missing/do',{method:'POST'});return r.status===503 && (await r.json()).error.code==='FEATURE_UNAVAILABLE'})()`);
  await screenshot('normal-desktop.png');
  assert.deepEqual(exceptions, [], 'No uncaught browser exceptions');
  checks.push({ name: 'no uncaught browser exceptions', status: 'PASS' });
  const report = { status: 'PASS', stage: 'isolated_browser_fixture_and_normal_shell', checks, exceptions, scope: 'I0 implementation verification only; no live backend or independent acceptance', artifacts: ['fixture-desktop.png', 'fixture-organization.png', 'fixture-mobile.png', 'normal-desktop.png'] };
  await writeFile(path.join(out, 'report.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} catch (error) {
  await writeFile(path.join(out, 'report.json'), JSON.stringify({ status: 'FAIL', checks, exceptions, error: error.stack }, null, 2));
  console.error(error); process.exitCode = 1;
} finally {
  socket?.close(); for (const p of processes.reverse()) p.kill('SIGTERM');
}
