// Real I0 native renderers + U08 frontend/HTTP adapter + temporary Core.
// External resource requests are blocked. No account or external effect is used.
import { spawn } from 'node:child_process';
import { mkdir, writeFile, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';

const root = process.cwd(), out = path.join(root, 'tests/features/preferences/evidence/browser');
await mkdir(out, { recursive: true });
const profile = await mkdtemp(path.join(tmpdir(), 'u08-chrome-'));
const processes = [], checks = [], exceptions = [];
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
function start(command, args) {
  const p = spawn(command, args, { cwd: root, stdio: ['ignore', 'pipe', 'pipe'] });
  processes.push(p);
  let output = '';
  p.stdout.on('data', b => { output += b; }); p.stderr.on('data', b => { output += b; });
  p.on('error', e => { output += e.message; });
  return { process: p, output: () => output };
}
async function waitFor(url) {
  for (let index = 0; index < 80; index++) {
    try { const r = await fetch(url); if (r.ok) return r; } catch {}
    await delay(100);
  }
  throw new Error('Endpoint not available: ' + url);
}
let socket, host, chrome;
try {
  if (!process.env.U08_BROWSER_HOST_EXTERNAL) host = start('python3', ['tests/features/preferences/browser_host.py']);
  await waitFor('http://127.0.0.1:18380/api/health');
  const initial = await (await fetch('http://127.0.0.1:18380/api/features/preferences')).json();
  assert.equal(initial.version, 0, 'Browser host must start with a fresh isolated DB');
  chrome = start(process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    ['--headless=new', '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
      '--disable-component-update', '--disable-sync', '--disable-extensions',
      '--disable-features=MediaRouter,OptimizationHints', '--metrics-recording-only',
      '--password-store=basic', '--use-mock-keychain', '--remote-debugging-port=18389',
      `--user-data-dir=${profile}`, 'about:blank']);
  await waitFor('http://127.0.0.1:18389/json/version');
  const pages = await (await fetch('http://127.0.0.1:18389/json/list')).json();
  socket = new WebSocket(pages.find(page => page.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  let sequence = 0;
  const pending = new Map();
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.id) {
      const request = pending.get(message.id); pending.delete(message.id);
      message.error ? request.reject(Error(JSON.stringify(message.error))) : request.resolve(message.result);
    } else if (message.method === 'Runtime.exceptionThrown') exceptions.push(message.params.exceptionDetails);
  });
  const cdp = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++sequence; pending.set(id, { resolve, reject }); socket.send(JSON.stringify({ id, method, params }));
  });
  const evaluate = async expression => {
    const result = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  };
  const until = async expression => {
    for (let index = 0; index < 100; index++) { if (await evaluate(expression)) return; await delay(50); }
    throw Error('UI condition did not become true: ' + expression);
  };
  const check = async (name, expression) => {
    assert.equal(await evaluate(expression), true, name); checks.push({ name, status: 'PASS' });
  };
  const click = async selector => { await evaluate(`document.querySelector(${JSON.stringify(selector)}).click(); true`); await delay(30); };
  const screenshot = async filename => {
    await delay(350); // Let the original CSS drawer/panel transition finish.
    const result = await cdp('Page.captureScreenshot', { format: 'png' });
    await writeFile(path.join(out, filename), Buffer.from(result.data, 'base64'));
  };
  await cdp('Runtime.enable'); await cdp('Page.enable'); await cdp('Network.enable');
  await cdp('Network.setBlockedURLs', { urls: ['https://*', 'http://fonts.*'] });
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await cdp('Page.navigate', { url: 'http://127.0.0.1:18380/' });
  await until('window.ui26?.ready === true');
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

  await check('owner feature mounted without error', `window.ui26.mounted.includes('preferences') && window.ui26.failed.length===0`);
  await click('[data-act="settings"]');
  await check('original three switches, fonts and mascot remain', `document.querySelectorAll('[data-act="pref"]').length===3 && document.querySelectorAll('[data-act="font"]').length===3 && !!document.querySelector('#mimi-body')`);
  await screenshot('desktop-light.png');
  await click('[data-act="theme"]'); await click('[data-act="font"][data-id="round"]');
  for (const id of ['p1', 'p2', 'p3']) {
    await click(`[data-act="pref"][data-id="${id}"]`);
    await until(`document.querySelector('[data-act="pref"][data-id="${id}"]').getAttribute('aria-busy')==='false'`);
  }
  await check('switch actions saved actual version and distinguish pending consumers', `document.querySelector('[data-preferences-status]').textContent.includes('已保存 v3') && document.querySelector('[data-preferences-status]').textContent.includes('等待下次消费者读取')`);
  await screenshot('desktop-dark-saved.png');
  await click('[data-act="roster-toggle"]');
  await cdp('Page.reload'); await until('window.ui26?.ready === true');
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

  await click('[data-act="settings"]');
  await check('reload restores theme/font/layout and Core habits', `document.documentElement.dataset.theme==='dark' && document.documentElement.dataset.font==='round' && document.querySelector('#app').classList.contains('no-roster') && ['p1','p2','p3'].every((id,i)=>document.querySelector('[data-act="pref"][data-id="'+id+'"]').getAttribute('aria-checked')===String(i===2)) && document.querySelector('[data-preferences-status]').textContent.includes('已保存 v3')`);
  await check('HTTP repeat is idempotent and stale writes reject', `(async()=>{const body={changes:{proactive_suggestions_enabled:false},expected_version:3,request_key:'browser-repeat'};const patch=body=>fetch('/api/features/preferences',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const a=await patch(body),b=await patch(body),c=await patch({...body,request_key:'browser-stale'});return a.status===200 && b.status===200 && (await b.json()).reason==='replayed' && c.status===409})()`);
  await cdp('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await click('[data-act="panel-close"]');
  await click('[data-act="drawer"]');
  await check('mobile native drawer opens', `document.querySelector('#app').classList.contains('drawer')`);
  await screenshot('mobile-drawer.png');
  await click('[data-act="scrim"]');
  await check('native scrim closes drawer and mobile stays in viewport', `!document.querySelector('#app').classList.contains('drawer') && document.documentElement.scrollWidth<=innerWidth+1`);
  await click('[data-act="drawer"]'); await click('[data-act="settings"]');
  await delay(350);
  await check('mobile settings panel finishes inside viewport', `(()=>{const r=document.querySelector('#panel').getBoundingClientRect();return r.left>=-1 && r.right<=innerWidth+1})()`);
  await evaluate(`document.querySelector('#p-body').scrollTop=document.querySelector('#p-body').scrollHeight; true`);
  await screenshot('mobile-settings.png');
  await check('mobile settings retain all switches', `document.querySelectorAll('[data-act="pref"]').length===3`);
  assert.deepEqual(exceptions, []);
  checks.push({ name: 'no uncaught browser exceptions', status: 'PASS' });
  const report = { status: 'PASS', stage: 'fixture_shell_isolated_real_core_browser', checks,
    evidence_level: 'Actual renderer, HTTP adapter and temporary Core; external consumers NOT live', exceptions };
  await writeFile(path.join(out, 'report.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} catch (error) {
  await writeFile(path.join(out, 'report.json'), JSON.stringify({ status: 'FAIL', checks, exceptions, error: error.stack }, null, 2));
  console.error(error); process.exitCode = 1;
} finally {
  socket?.close();
  await Promise.allSettled(processes.reverse().map(async child => {
    if (child.exitCode !== null) return;
    const exited = new Promise(resolve => child.once('exit', resolve));
    child.kill('SIGTERM');
    await Promise.race([exited, delay(1500)]);
  }));
  await rm(profile, { recursive: true, force: true });
  await writeFile(path.join(out, 'host.log'), host?.output() || 'Host started separately: python3 tests/features/preferences/browser_host.py');
  await writeFile(path.join(out, 'chrome.log'), chrome?.output() || 'Chrome not started');
}
