// Actual shell + real isolated application, driven by local Chrome DevTools.
// Implementation verification; C0's independent Luna acceptance is separate.
import {spawn} from 'node:child_process';
import {mkdtemp, mkdir, writeFile} from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';

const out = path.resolve('tests/features/workshop_hold_stop/evidence');
const processes = [], checks = [], exceptions = [];
const unknownOnly = process.env.UI26_U17_BROWSER_MODE === 'unknown';
const reportName = unknownOnly ? 'browser-unknown.json' : 'browser.json';
const delay = ms => new Promise(r => setTimeout(r, ms));
let socket, debugEvaluate;
function start(cmd, args, log) {
  const process = spawn(cmd, args, {stdio: ['ignore', 'pipe', 'pipe']});
  let output = '';
  process.stdout.on('data', b => {output += b;}); process.stderr.on('data', b => {output += b;});
  process.on('error', error => {output += String(error);});
  processes.push({process, log, output: () => output}); return process;
}
async function waitFor(fn, label, attempts = 300) {
  for (let i = 0; i < attempts; i++) {if (await fn()) return; await delay(100);}
  throw Error('Timed out: ' + label);
}
const available = url => async () => {try {return (await fetch(url)).ok;} catch {return false;}};
try {
  await mkdir(out, {recursive: true});
  start('python3.11', ['tests/features/workshop_hold_stop/browser_host.py', ...(unknownOnly ? ['--unknown'] : [])], unknownOnly ? 'browser-unknown-host.txt' : 'browser-host.txt');
  await waitFor(available('http://127.0.0.1:18470/api/health'), 'actual app');
  const profile = await mkdtemp('/tmp/u17-chrome-');
  start('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', ['--headless=new', '--no-first-run',
    '--no-default-browser-check', '--disable-background-networking', '--disable-component-update', '--disable-sync',
    '--disable-extensions', '--disable-features=MediaRouter,OptimizationHints', '--metrics-recording-only',
    '--password-store=basic', '--use-mock-keychain', '--remote-debugging-port=18479', `--user-data-dir=${profile}`, 'about:blank'], 'chrome.txt');
  await waitFor(available('http://127.0.0.1:18479/json/version'), 'isolated Chrome');
  const pages = await (await fetch('http://127.0.0.1:18479/json/list')).json();
  socket = new WebSocket(pages.find(p => p.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {socket.addEventListener('open', resolve, {once: true}); socket.addEventListener('error', reject, {once: true});});
  let id = 0; const pending = new Map();
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.id) {const p = pending.get(message.id); pending.delete(message.id); message.error ? p.reject(Error(JSON.stringify(message.error))) : p.resolve(message.result);}
    else if (message.method === 'Runtime.exceptionThrown') exceptions.push(message.params.exceptionDetails);
  });
  const cdp = (method, params = {}) => new Promise((resolve, reject) => {const key = ++id; pending.set(key, {resolve, reject}); socket.send(JSON.stringify({id: key, method, params}));});
  const evaluate = async expression => {const r = await cdp('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true}); if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails)); return r.result.value;};
  debugEvaluate = evaluate;
  const check = async (name, expression) => {assert.equal(await evaluate(expression), true, name); checks.push({name, status: 'PASS'});};
  const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click(); true`);
  const screen = async name => {const r = await cdp('Page.captureScreenshot', {format: 'png'}); await writeFile(path.join(out, name), Buffer.from(r.data, 'base64'));};
  await cdp('Runtime.enable'); await cdp('Page.enable'); await cdp('Network.enable');
  await cdp('Network.setBlockedURLs', {urls: ['https://*']});
  await cdp('Emulation.setDeviceMetricsOverride', {width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false});
  await cdp('Page.navigate', {url: 'http://127.0.0.1:18470/'});
  await waitFor(() => evaluate('window.ui26?.ready === true'), 'feature mount');
  await check('normal shell mounts actual U17 feature', `window.ui26.mounted.includes('workshop_hold_stop') && !window.ui26.ctx.fixture && window.ui26.failed.length===0`);
  await evaluate(`window.ui26.ctx.dispatch('workers')`);
  await check('workers navigation from Mimi and roster use real read model', `window.ui26.ctx.prototype.get('view')==='c0' && !!document.querySelector('#wq') && document.querySelector('.wsum .t b').textContent==='1 个 worker' && document.querySelector('.wsum .s').textContent.includes('${unknownOnly ? '1 UNKNOWN' : '1 在跑'}')`);
  if (unknownOnly) {
    await evaluate(`window.ui26.ctx.dispatch('wfilter',{id:'unknown'})`);
    await check('UNKNOWN filter displays actual P1 uncertainty', `!!document.querySelector('[data-act="worker"]') && document.querySelector('#p-body').textContent.includes('UNKNOWN · 仍占资源')`);
    await click('[data-act="pkg"][data-id="task"]'); await click('[data-act="worker"]');
    await click('[data-act="wstop"]');
    await waitFor(() => evaluate(`document.querySelector('#p-body [role="status"]').textContent.includes('UNKNOWN') && !document.querySelector('[data-act="workshop:inspect"]').disabled`), 'unknown stop receipt');
    await check('UNKNOWN stop retains claims and no release control', `document.querySelector('#p-body').textContent.includes('仍占用 1 项资源') && !document.querySelector('[data-act="workshop:release"]')`);
    await click('[data-act="workshop:inspect"]');
    await waitFor(() => evaluate(`!!document.querySelector('#p-body [role="alert"]')`), 'truthful missing host receipt');
    await check('failed query keeps UNKNOWN visible and allows another query', `document.querySelector('#p-body [role="status"]').textContent.includes('UNKNOWN') && !document.querySelector('[data-act="workshop:inspect"]').disabled`);
    await screen('unknown-desktop.png');
    await evaluate(`window.ui26.ctx.dispatch('workers')`);
    for (const [width,height,name,mobile] of [[834,1194,'unknown-ipad.png',false],[390,844,'unknown-mobile.png',true]]) {
      await cdp('Emulation.setDeviceMetricsOverride', {width,height,deviceScaleFactor:1,mobile});
      await delay(150); await screen(name);
      await check(name+' stays within viewport', `document.documentElement.scrollWidth<=innerWidth+1`);
    }
    assert.deepEqual(exceptions, []);
    const report = {status:'PASS',stage:'actual_P1_unknown_UI_without_process_launch',checks,exceptions,
      real_process_stop:'NOT_RUN in this bounded check; see prior full browser and process receipts',independent_acceptance:'NOT_RUN'};
    await writeFile(path.join(out, reportName), JSON.stringify(report,null,2)); console.log(JSON.stringify(report,null,2));
  } else {
  await evaluate(`window.ui26.ctx.dispatch('view',{id:'c0'})`);
  await check('overview uses actual source and pending task controls', `document.querySelector('#p-body').textContent.includes('ControlClient.snapshot') && !!document.querySelector('[data-act="hold"][data-id="ready-task"]')`);
  await click('[data-act="hold"][data-id="ready-task"]');
  await waitFor(() => evaluate(`document.querySelector('#p-body').textContent.includes('阻止再次调度')`), 'READY hold');
  await check('hold is persisted through actual route', `(async()=>{const s=await(await fetch('/api/features/workshop_hold_stop/snapshot?repo_id=r')).json();return s.tasks.find(t=>t.spec.task_id==='ready-task').state==='BLOCKED' && s.holds.find(h=>h.task_id==='ready-task').active})()`);
  await click('[data-act="workshop:resume"][data-id="ready-task"]');
  await waitFor(() => evaluate(`(()=>{const b=document.querySelector('[data-act="workshop:resume"][data-id="ready-task"]');return b && !b.disabled && b.closest('.task').querySelector('.model').textContent==='READY'})()`), 'READY resume readback');
  await evaluate(`window.ui26.ctx.dispatch('hold',{id:'task',reason:'运行中只阻塞再次调度'})`);
  await evaluate(`window.ui26.ctx.dispatch('workers')`);
  await check('native list and model search retain source metadata', `!!document.querySelector('#wq') && document.querySelector('#p-body').textContent.includes('harmless-local-test') && document.querySelector('#p-body').textContent.includes('UNKNOWN')`);
  await evaluate(`document.querySelector('#wq').value='no-match'; document.querySelector('#wq').dispatchEvent(new Event('input',{bubbles:true})); true`);
  await check('search filters native list', `document.querySelector('#p-body').textContent.includes('没有符合的 worker')`);
  await evaluate(`document.querySelector('#wq').value='harmless'; document.querySelector('#wq').dispatchEvent(new Event('input',{bubbles:true})); true`);
  await click('[data-act="pkg"][data-id="task"]');
  await click('[data-act="worker"]');
  await check('worker detail keeps actual task attempt input/history', `document.querySelector('#p-body').textContent.includes('generation 1') && document.querySelector('#p-body').textContent.includes('运行历史') && document.querySelector('#p-body').textContent.includes('输入') && !!document.querySelector('[data-act="wstop"]')`);
  await screen('worker-running-desktop.png');
  await click('[data-act="wstop"]');
  await check('request pending is visible before receipt', `document.querySelector('#p-body').textContent.includes('请求中')`);
  await waitFor(() => evaluate(`document.querySelector('#p-body').textContent.includes('CANCEL_REQUESTED')`), 'cancel admission');
  await check('admission alone does not claim stopped', `!document.querySelector('#p-body').textContent.includes('已停 · 退出已确认') && document.querySelector('#p-body').textContent.includes('仍占用 1 项资源')`);
  await screen('cancel-requested.png');
  await delay(600);
  await click('[data-act="workshop:inspect"]');
  await waitFor(() => evaluate(`document.querySelector('#p-body').textContent.includes('已停 · 退出已确认')`), 'trusted terminal publication');
  await check('confirmed exit still retains claims until release', `!!document.querySelector('[data-act="workshop:release"]') && document.querySelector('#p-body').textContent.includes('仍占用 1 项资源')`);
  await screen('confirmed-exit.png');
  await click('[data-act="workshop:release"]');
  await waitFor(() => evaluate(`document.querySelector('#p-body').textContent.includes('当前资源声明为空')`), 'claims release');
  await evaluate(`window.ui26.ctx.dispatch('workshop:resume',{id:'task'})`);
  await check('actual terminal + release permits held running task resume', `(async()=>{const s=await(await fetch('/api/features/workshop_hold_stop/snapshot?repo_id=r')).json();return s.tasks.find(t=>t.spec.task_id==='task').state==='READY' && s.claims.length===0})()`);
  await evaluate(`window.ui26.ctx.dispatch('workers')`);
  await cdp('Emulation.setDeviceMetricsOverride', {width: 834, height: 1194, deviceScaleFactor: 1, mobile: false});
  await delay(150); await screen('workers-ipad.png');
  await check('iPad has no horizontal overflow', `document.documentElement.scrollWidth<=innerWidth+1`);
  await cdp('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
  await delay(150); await screen('workers-mobile.png');
  await check('phone retains native layout without horizontal overflow', `document.documentElement.scrollWidth<=innerWidth+1`);
  assert.deepEqual(exceptions, []); checks.push({name: 'no uncaught browser exceptions', status: 'PASS'});
  const report = {status: 'PASS', stage: 'isolated_real_application_browser', checks, exceptions,
    evidence: ['worker-running-desktop.png', 'cancel-requested.png', 'confirmed-exit.png', 'workers-ipad.png', 'workers-mobile.png'],
    independent_acceptance: 'NOT_RUN: C0 must dispatch gpt-6-luna high', live: 'NOT_RUN'};
  await writeFile(path.join(out, reportName), JSON.stringify(report, null, 2)); console.log(JSON.stringify(report, null, 2));
  }
} catch (error) {
  if (debugEvaluate) {
    try {await writeFile(path.join(out, 'browser-failure-state.txt'), await debugEvaluate(`document.querySelector('#p-body')?.textContent || document.body.textContent`));} catch {}
  }
  await writeFile(path.join(out, reportName), JSON.stringify({status: 'FAIL', checks, exceptions, error: error.stack}, null, 2));
  console.error(error); process.exitCode = 1;
} finally {
  socket?.close();
  for (const {process, log, output} of processes.reverse()) {
    process.kill('SIGTERM');
    await Promise.race([new Promise(resolve => process.once('exit', resolve)), delay(5000)]);
    await writeFile(path.join(out, log), output());
  }
}
