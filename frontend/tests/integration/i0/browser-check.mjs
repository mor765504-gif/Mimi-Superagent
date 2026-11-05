// Dependency-free isolated Chrome DevTools smoke of the actual Python host.
// No remote service calls. This is implementation verification, not independent acceptance.
import { expectedFeatures, mountedExpression, registeredInventoryExpression, requiredMountedExpression } from '../ui26/expected_features.mjs';
import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, writeFile, readFile } from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
const root = process.cwd(), shellPrototype = process.argv.includes('--shell-prototype');
const out = path.resolve(process.env.UI26_EVIDENCE_DIR || path.join(root, shellPrototype ? '.local/i0-shell-prototype-browser' : '.local/i0-integrated-browser'));
const python = process.env.UI26_PYTHON || 'python3';
const backend = path.resolve(process.env.UI26_BACKEND || '../backend');
const state = await mkdtemp('/tmp/i0-integrated-');
const stop = path.resolve(root, '../../control/STOP_REQUESTED');
async function checkStop() { try { await readFile(stop); throw Error('STOP_REQUESTED'); } catch (e) { if(e.code!=='ENOENT') throw e; } }
await checkStop();
const expected = await expectedFeatures(root);
await mkdir(out, { recursive: true });
const processes = [], logs = [];
const chrome = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const childEnv = Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR','PYTHONPATH'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));
Object.assign(childEnv,{HOME:path.join(state,'home'),HERMES_HOME:path.join(state,'hermes'),PYTHONDONTWRITEBYTECODE:'1',PYTHONNOUSERSITE:'1',PYTHONPATH:[root,backend,path.join(backend,'core')].join(path.delimiter)});
const start = (cmd, args) => { const p = spawn(cmd, args, { cwd: root, env:childEnv, stdio: ['ignore', 'pipe', 'pipe'] }); processes.push(p); let output = ''; p.stdout.on('data', b => output += b); p.stderr.on('data', b => output += b); p.on('error', error => output += error.message); const result = { p, output: () => output }; logs.push(result); return result; };
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
async function waitFor(url) {
  for (let i = 0; i < 100; i++) { try { const r = await fetch(url,{signal:AbortSignal.timeout(1500)}); if (r.ok) return r; } catch {} await delay(100); }
  throw new Error('Timed out: ' + url);
}
const checks = [], exceptions = [], networkRequests = [], navigations = [];
let socket, contextRequest;
try {
  if(shellPrototype) start(python, ['tests/integration/i0/shell_prototype_host.py','--normal','--port','18263']);
  else start(python, ['server/app.py', '--port', '18263']);
  if(shellPrototype) start(python, ['tests/integration/i0/shell_prototype_host.py', '--port', '18264']);
  else start(python, ['tools/run-ui26.py', '--python', python, '--backend', backend, '--state-root', state, '--factory', 'tests/integration/ui26/isolated_host.py', '--test-config', '--port', '18264']);
  await Promise.all([waitFor('http://127.0.0.1:18263/api/health'), waitFor('http://127.0.0.1:18264/api/health')]);
  await checkStop();
  const profile = await mkdtemp('/tmp/i0-chrome-');
  const browser = start(chrome, ['--headless=new', '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions', '--disable-features=MediaRouter,OptimizationHints', '--metrics-recording-only', '--password-store=basic', '--use-mock-keychain', '--remote-debugging-port=18269', `--user-data-dir=${profile}`, 'about:blank']);
  await waitFor('http://127.0.0.1:18269/json/version');
  const pages = await (await fetch('http://127.0.0.1:18269/json/list')).json();
  socket = new WebSocket(pages.find(p => p.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  let id = 0; const pending = new Map();
  socket.addEventListener('message', event => { const message = JSON.parse(event.data); if (message.id) { const p = pending.get(message.id); if(!p)return; pending.delete(message.id); message.error ? p.reject(Error(JSON.stringify(message.error))) : p.resolve(message.result); } else if(message.method==='Network.requestWillBeSent') networkRequests.push(message.params.request.url); else if(message.method==='Fetch.requestPaused') { const u=new URL(message.params.request.url); if(!contextRequest && u.pathname==='/api/context') contextRequest=message.params.requestId; else { const local=u.protocol==='http:'&&u.hostname==='127.0.0.1'&&['18263','18264','18265'].includes(u.port);void cdp(local?'Fetch.continueRequest':'Fetch.failRequest',{requestId:message.params.requestId,...(local?{}:{errorReason:'BlockedByClient'})}); } } else if (message.method === 'Runtime.exceptionThrown') exceptions.push(message.params.exceptionDetails); });
  const cdp = (method, params = {}) => new Promise((resolve, reject) => { const key = ++id; const timer=setTimeout(()=>{pending.delete(key);reject(Error('CDP timeout '+method));},20000);pending.set(key, { resolve:v=>{clearTimeout(timer);resolve(v)}, reject:e=>{clearTimeout(timer);reject(e)} }); socket.send(JSON.stringify({ id: key, method, params })); });
  const evaluate = async expression => { const r = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails)); return r.result.value; };
  await cdp('Runtime.enable'); await cdp('Page.enable'); await cdp('Network.enable');
  await cdp('Network.setBlockedURLs', { urls: ['https://*', 'http://fonts.*'] });
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  const newDocument = async trigger => {
    const before = await evaluate('performance.timeOrigin');
    await trigger();
    for(let i=0;i<150;i++) {
      const after = await evaluate('performance.timeOrigin');
      if(after!==before){navigations.push({before,after});return;}
      await delay(50);
    }
    throw Error('Navigation did not create a new document');
  };
  const waitReady = async () => {
    for(let i=0;i<150;i++){if(await evaluate('window.ui26?.ready===true'))return;await delay(50);}
    throw Error('New document did not mount runtime');
  };
  const reload = async () => {await newDocument(()=>cdp('Page.reload'));await waitReady();};
  const navigate = async (port, unavailable=false) => {
    await newDocument(()=>cdp('Page.navigate', {url:`http://127.0.0.1:${port}/`}));
    if(unavailable){
      for(let i=0;i<150;i++){if(await evaluate("document.querySelector('#app')?.dataset.shellError==='AUTH_REQUIRED' && !window.ui26"))return;await delay(50);}
      throw Error('Unauthenticated app did not publish AUTH_REQUIRED');
    }
    await waitReady();
    if(await evaluate("document.querySelector('#mimi-overview')?.open===true"))await evaluate("document.querySelector('#overview-enter').click()");
  };
  const check = async (name, expression) => { await checkStop(); assert.equal(await evaluate(expression), true, name); checks.push({ name, status: 'PASS' }); };
  const until = async (expression, label) => { for(let i=0;i<150;i++){ if(await evaluate(expression)) return; await delay(50); } throw Error('Timed out: '+label); };
  const click = selector => evaluate(`document.querySelector(${JSON.stringify(selector)}).click(); true`);
  const screenshot = async name => { await delay(80); const result = await cdp('Page.captureScreenshot', { format: 'png' }); await writeFile(path.join(out, name), Buffer.from(result.data, 'base64')); };
  if (process.env.UI26_PROTOTYPE_SOURCE) {
    const baseline = path.join(out, 'source-fixture'); await mkdir(baseline, {recursive:true});
    const source = await readFile(process.env.UI26_PROTOTYPE_SOURCE, 'utf8');
    await writeFile(path.join(baseline, 'index.html'), source.replace(/<link[^>]+https:\/\/fonts[^>]+>/g, ''));
    start(python, ['-m','http.server','18265','--bind','127.0.0.1','--directory',baseline]);
    await waitFor('http://127.0.0.1:18265/');
    await cdp('Page.navigate', {url:'http://127.0.0.1:18265/'});
    for(let i=0;i<100;i++){if(await evaluate("!!document.querySelector('#thread .hero .av')")) break; await delay(50)}
    await evaluate("document.head.insertAdjacentHTML('beforeend','<style>*{animation:none!important;transition:none!important;caret-color:transparent!important}</style>'); true");
    await screenshot('source-desktop.png');
    checks.push({name:'fixed source browser reference captured',status:'PASS'});
  }
  // Force the real app's context request to fail before any runtime mounts.
  await cdp('Fetch.enable',{patterns:[{urlPattern:'*/api/context',requestStage:'Request'}]});
  await cdp('Page.navigate',{url:'http://127.0.0.1:18263/'});
  for(let i=0;i<100;i++){if(contextRequest && await evaluate("document.querySelector('#mimi-overview')?.open===true"))break;await delay(50);}
  await check('intro renders before context resolves', `document.querySelector('#mimi-overview').open && !window.ui26 && document.querySelector('.overview-connection').textContent.includes('检查')`);
  assert.ok(contextRequest,'context request paused');
  await cdp('Fetch.failRequest',{requestId:contextRequest,errorReason:'BlockedByClient'});
  await cdp('Fetch.disable');
  await cdp('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});
  for(let i=0;i<100;i++){if(await evaluate("!!document.querySelector('#app[data-shell-error]')"))break;await delay(50);}
  await check('overview survives context failure before runtime', `document.querySelector('#mimi-overview').open && document.querySelectorAll('.overview-groups article').length===6 && !window.ui26 && document.querySelector('.overview-connection').textContent.includes('不可用')`);
  await screenshot('overview-unavailable-zh.png');
  await click('#overview-language');
  await check('overview controls switch to English', `document.documentElement.lang==='en' && document.querySelector('#overview-enter').textContent.includes('Enter workspace') && document.querySelector('.overview-connection').textContent.includes('unavailable')`);
  await screenshot('overview-unavailable-en.png');
  await click('#overview-enter');
  await check('failed workspace can reopen overview', `!document.querySelector('#mimi-overview').open && document.querySelector('#overview-entry').textContent==='Meet Mimi'`);
  await click('#overview-entry'); await click('#overview-close');
  await cdp('Network.setBlockedURLs',{urls:['https://*','http://fonts.*']});
  if(!shellPrototype) await cdp('Network.setCookie', {name:'ui26_test_session',value:(await readFile(path.join(state,'browser-session-token'),'utf8')).trim(),url:'http://127.0.0.1:18264',httpOnly:true,sameSite:'Strict'});
  await navigate(18264);
  await check('host mode is truthfully labelled', shellPrototype ? `document.querySelector('.overview-connection').textContent.includes('FIXTURE')` : `!window.ui26.ctx.fixture && document.querySelector('.shell-mode').textContent.includes('本地组合候选')`);
  if(!shellPrototype) {
    await check('complete registered inventory: 30 server / 28 browser / 41 aliases and owners',registeredInventoryExpression(expected));
    await check('ordinary home mounts eight necessary modules including Today',mountedExpression(['approval','attachments','groups','gu_actions','gu_renderer','notifications','target_role','mimi_today_brief']));
    assert.deepEqual(networkRequests.filter(url=>/\/api\/features\/enterprise_|\/web\/features\/enterprise_|\/web\/shell\/enterprise\.js/.test(url)),[],'ordinary home has zero enterprise requests or bundles');
    checks.push({name:'ordinary home has zero enterprise requests or bundles',status:'PASS'});
  }
  await click('#overview-entry');
  if(await evaluate("document.documentElement.lang==='en'")) await click('#overview-language');
  await check('explicit fixture locale starts Chinese', `document.documentElement.lang==='zh-CN'`);
  await click('#overview-enter');
  await evaluate(`window.ui26.ctx.prototype.call('go','law');window.introInput=document.querySelector('#input');window.introCtx=window.ui26.ctx;window.introInput.value='intro draft';true`);
  await click('#overview-entry'); await click('#overview-language'); await click('#overview-close');
  await check('locale changes to English through overview control', `document.documentElement.lang==='en' && document.querySelector('.rs-tile .l').textContent==='Today'`);
  await check('intro preserves draft', `document.querySelector('#input').value==='intro draft'`);
  await check('intro preserves selected view', `window.ui26.ctx.prototype.get('view')==='law'`);
  await check('intro preserves input node', `document.querySelector('#input')===window.introInput`);
  await check('intro preserves runtime identity', `window.ui26.ctx===window.introCtx && window.ui26.ready`);
  await reload();
  await check('dismissal and language persist across reload', `!document.querySelector('#mimi-overview').open && document.documentElement.lang==='en' && document.querySelector('.rs-tile .l').textContent==='Today'`);
  await click('#overview-entry');
  for(const [size,width,height] of [['desktop',1440,1000],['mobile',390,844]]){
    await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:size==='mobile'});
    for(const theme of ['light','dark']){
      await evaluate(`document.documentElement.dataset.theme=${JSON.stringify(theme)};true`);
      await check(`overview meaningful text uses secondary ink ${size} ${theme}`, `Array.from(document.querySelectorAll('.overview-groups small,.overview-connection,.overview-content > .ro')).every(el=>getComputedStyle(el).color===getComputedStyle(document.documentElement).getPropertyValue('--ink-2').trim() || (()=>{const p=document.createElement('span');p.style.color='var(--ink-2)';document.body.append(p);const expected=getComputedStyle(p).color;p.remove();return getComputedStyle(el).color===expected})())`);
      await screenshot(`overview-${size}-${theme}.png`);
    }
  }
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
  await evaluate("document.documentElement.dataset.theme='light';true");
  await click('#overview-language');await click('#overview-close');
  if(shellPrototype) {
  await evaluate(`const p=window.ui26.ctx.prototype;p.set('mood','idle');p.call('renderList');const flags=p.get('FLAGS');flags[0].st='revoked';p.call('renderList');true`);
  await check('pending count reduction never manufactures completion', `document.querySelector('.me-brand .mark').dataset.mood==='idle'`);
  }
  await evaluate(`window.ui26.ctx.dispatch('view',{id:'org'}).then(()=>true)`);await delay(100);
  if(!shellPrototype) await check('organization navigation mounts required owners',requiredMountedExpression(['org_formal','org_actual']));
  await check('existing legal and security roles use optimized art', `['law','sec'].every(id=>Array.from(document.querySelectorAll('#thread img')).some(img=>img.src.endsWith('/'+id+'.png') && img.complete && img.naturalWidth>0 && img.alt===''))`);
  await evaluate(`window.ui26.ctx.prototype.call('go','mimi');true`);await delay(100);
  await evaluate(`document.querySelector('#scroll').scrollTop=0;true`);await delay(100);
  await evaluate(`document.querySelector('#thread .hero .mimi').dispatchEvent(new MouseEvent('click',{bubbles:true}));true`);
  await check('visible mascot jump is interactive', `document.querySelector('#thread .hero .m-hop').getAnimations().length>0`);
  await cdp('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});await delay(100);
  await check('runtime reduced motion cancels jump and pointer motion', `document.querySelector('#app').classList.contains('motion-paused') && document.querySelector('#thread .hero .m-hop').getAnimations().length===0 && !document.querySelector('#thread .hero .mimi').style.getPropertyValue('--lx')`);
  await cdp('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'no-preference'}]});await delay(100);
  await check('runtime motion preference resumes visible mascot only', `!document.querySelector('#app').classList.contains('motion-paused') && document.querySelectorAll('.mimi.motion-active').length===1`);
  await evaluate(`document.querySelector('#thread .hero .mimi').dispatchEvent(new MouseEvent('click',{bubbles:true}));const sc=document.querySelector('#scroll');document.querySelector('#thread .hero').style.marginBottom='2200px';sc.scrollTop+=document.querySelector('#thread .hero .mimi').getBoundingClientRect().bottom-sc.getBoundingClientRect().top+5;true`);await delay(150);
  await check('internally clipped hero remains within viewport but stops animation', `(()=>{const m=document.querySelector('#thread .hero .mimi'),r=m.getBoundingClientRect();return r.bottom>0 && r.top<innerHeight && !m.classList.contains('motion-active') && !m.style.getPropertyValue('--lx') && m.querySelector('.m-hop').getAnimations().length===0})()`);
  await evaluate(`const h=document.querySelector('#thread .hero');h.style.marginTop='';h.style.marginBottom='';document.querySelector('#scroll').scrollTop=0;true`);await delay(100);
  if(shellPrototype) await evaluate(`window.ui26.ctx.prototype.get('FLAGS')[0].st=null;window.ui26.ctx.prototype.call('renderList');true`);

  await evaluate("document.head.insertAdjacentHTML('beforeend','<style>*{animation:none!important;transition:none!important;caret-color:transparent!important}</style>'); true");
  if(shellPrototype) await check('fixture label, mascot and original message render', `document.querySelector('.shell-mode')?.textContent.includes('FIXTURE') && !!document.querySelector('#mimi-body') && document.querySelector('#thread').textContent.includes('导师')`);
  await screenshot('fixture-desktop.png');
  await click('[data-act="theme"]');
  await until(`document.documentElement.dataset.theme==='dark'`,'theme entry applied after lazy owner mount');
  await check('theme toggle', `document.documentElement.dataset.theme === 'dark'`);
  await click('[data-act="theme"]');
  await until(`document.documentElement.dataset.theme===''`,'theme restored');
  await click('[data-act="panel"]');
  if(!shellPrototype) await until(`['mimi_today_brief','mimi_tasks','mimi_goals','mimi_feed_source','mimi_feed_state'].every(id=>window.ui26.mounted.includes(id))`,'panel entry owner mounts');
  await check('detail panel opens', `document.querySelector('#app').classList.contains('calm') === false`);
  if(shellPrototype) {
  await click('[data-act="track"][data-id="t1"]');
  await delay(25);
  await check('fixture task checkbox retains original interaction', `window.ui26.ctx.prototype.get('TRACK').find(x=>x.id==='t1').done === true`);
  } else {
    await evaluate(`(async()=>{const c=window.ui26.ctx;window.i0Task=(await c.http('/api/features/mimi_tasks/commands/record_task',{method:'POST',body:{title:'I0 integrated task',request_key:crypto.randomUUID()}})).task;await c.dispatch('tracking-refresh',{});})()`);
    const taskId=await evaluate(`window.ui26.ctx.prototype.get('TRACK').find(t=>t.original_id===window.i0Task.task_id).id`);
    await click(`[data-act="track"][data-id="${taskId}"]`);
    await until(`window.ui26.ctx.prototype.get('TRACK').some(t=>t.original_id===window.i0Task.task_id&&t.done)`, 'actual task checkbox readback');
    await check('actual task checkbox completes and reads back Core task', `(async()=>{const r=await window.ui26.ctx.http('/api/features/mimi_tasks/items');return r.items.some(t=>t.original_id===window.i0Task.task_id&&t.done) && window.ui26.ctx.prototype.get('TRACK').some(t=>t.original_id===window.i0Task.task_id&&t.done)})()`);
  }
  await click('[data-act="new-goal"]'); await delay(25);
  await evaluate(`document.querySelector('#g-name').value='I0 fixture goal'; document.querySelector('#g-step').value='first'; true`);
  await click('[data-act="save-goal"]');
  await until(`window.ui26.ctx.prototype.get('GOALS')[0]?.title==='I0 fixture goal'`, 'goal form persistence');
  await check('goal form saves through original action', `window.ui26.ctx.prototype.get('GOALS')[0].title === 'I0 fixture goal'`);
  if(!shellPrototype) await check('goal is durably read from actual Core service', `(async()=>{const r=await window.ui26.ctx.http('/api/features/mimi_goals/items');return r.goals.some(g=>g.title==='I0 fixture goal'&&g.steps[0].title==='first'&&!g.steps[0].done)})()`);
  await click('[data-act="new-group"]'); await delay(25);
  await click('[data-act="nk"][data-id="group"]'); await delay(25);
  await evaluate(`document.querySelector('#mf-name').value='I0 fixture group'; true`);
  await click('[data-act="create-group"]');
  await until(`window.ui26.ctx.prototype.get('GROUPS').some(g=>g.name==='I0 fixture group')`, 'group form persistence');
  await check('fixture group form navigates original shell', `window.ui26.ctx.prototype.get('GROUPS').some(g=>g.name==='I0 fixture group')`);
  if(!shellPrototype) {
    await check('group is durably read from actual Core and native binding', `(async()=>{const r=await window.ui26.ctx.http('/api/features/groups/items');const g=r.items.find(g=>g.name==='I0 fixture group');return !!g?.session_id && window.ui26.ctx.prototype.get('GROUPS').some(p=>p.id===g.resource_id)})()`);
    await reload();
    // Tracking/goals project their Core rows only after the existing Today entry.
    await evaluate(`window.ui26.ctx.dispatch('panel').then(()=>window.ui26.ctx.dispatch('nav-today')).then(()=>true)`);
    await check('reload Today navigation mounts required mutation owners',requiredMountedExpression(['mimi_today_brief','mimi_tasks','mimi_goals','mimi_feed_source','mimi_feed_state']));
    await check('Core mutations survive full browser reload', `window.ui26.ctx.prototype.get('TRACK').some(t=>t.title==='I0 integrated task'&&t.done)&&window.ui26.ctx.prototype.get('GOALS').some(g=>g.title==='I0 fixture goal')&&window.ui26.ctx.prototype.get('GROUPS').some(g=>g.name==='I0 fixture group')`);
  }
  await evaluate(`window.ui26.ctx.dispatch('view',{id:'org'}).then(()=>true)`); await delay(100);
  await check('original organization graph mounts', `!!document.querySelector('#ograph .gn2')`);
  await screenshot('fixture-organization.png');
  await cdp('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await evaluate(`window.ui26.ctx.prototype.call('go','mimi'); true`);
  await delay(100); await click('[data-act="panel-close"]'); await delay(50); await screenshot('fixture-mobile.png');
  await check('mobile mode label does not overlap identity', `(()=>{const a=document.querySelector('.shell-mode').getBoundingClientRect(),b=document.querySelector('#ident').getBoundingClientRect();return a.bottom<=b.top||a.top>=b.bottom||a.right<=b.left||a.left>=b.right})()`);
  await check('mobile shell remains within viewport', `document.documentElement.scrollWidth <= innerWidth + 1`);
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  if(shellPrototype) {
  await navigate(18263);
  await check('normal mode has no sample domain state or success claims', `document.querySelector('.mebtn .who b').textContent==='访客' && !window.ui26.ctx.fixture && ['TASKS','WORKERS','FEED','MEMORY','GOALS','SEATS'].every(n=>window.ui26.ctx.prototype.get(n).length===0) && !document.querySelector('#thread').textContent.includes('导师') && document.querySelector('#thread').textContent.includes('尚未连接')`);
  await evaluate(`document.querySelector('#input').value='keep this draft'; document.querySelector('#composer').requestSubmit(); true`);
  await delay(50);
  await writeFile(path.join(out,'unavailable-chat.json'),JSON.stringify(await evaluate(`({input:document.querySelector('#input').value,threads:window.ui26.ctx.prototype.get('THREADS'),status:document.querySelector('#shell-status').textContent,auth:window.ui26.ctx.auth})`),null,2));
  await screenshot('normal-desktop.png');
  await check('unavailable chat preserves draft and creates no fake reply', `document.querySelector('#input').value==='keep this draft' && Object.keys(window.ui26.ctx.prototype.get('THREADS')).length===0 && ${shellPrototype ? "document.querySelector('#shell-status').textContent.includes('尚未连接')" : "document.querySelector('#shell-status').textContent==='请先选择或创建真实会话' && !window.ui26.ctx.auth.authenticated"}`);
  if(!shellPrototype) await check('unconfigured actual U01 reports SESSION_REQUIRED without accepting send', `(async()=>{try{await window.ui26.ctx.dispatch('chat:send',{view:'mimi',value:'keep this draft'});return false}catch(e){return e.code==='SESSION_REQUIRED'&&document.querySelector('#input').value==='keep this draft'&&Object.keys(window.ui26.ctx.prototype.get('THREADS')).length===0}})()`);
  } else {
    // Preserve the real U01 failure test on an authenticated runtime without a session.
    await evaluate(`window.ui26.ctx.dispatch('view',{id:'law'}).then(()=>{document.querySelector('#input').value='keep this draft';window.i0ThreadsBefore=JSON.stringify(window.ui26.ctx.prototype.get('THREADS'));document.querySelector('#composer').requestSubmit();return true})`);
    await until(`document.querySelector('#shell-status')?.textContent==='请先选择或创建真实会话'`,'session-required submit failure');
    await check('unavailable authenticated chat preserves draft and creates no fake reply', `document.querySelector('#input').value==='keep this draft' && JSON.stringify(window.ui26.ctx.prototype.get('THREADS'))===window.i0ThreadsBefore && window.ui26.ctx.auth.authenticated`);
    await check('unconfigured actual U01 reports SESSION_REQUIRED without accepting send', `(async()=>{try{await window.ui26.ctx.dispatch('chat:send',{view:'law',value:'keep this draft'});return false}catch(e){return e.code==='SESSION_REQUIRED'&&document.querySelector('#input').value==='keep this draft'&&JSON.stringify(window.ui26.ctx.prototype.get('THREADS'))===window.i0ThreadsBefore}})()`);
    await check('ordinary chat failure retains notification owner and runtime', `window.ui26.ready && window.ui26.mounted.includes('notifications') && window.ui26.failed.length===0`);
    await writeFile(path.join(out,'unavailable-chat.json'),JSON.stringify(await evaluate(`({input:document.querySelector('#input').value,threads:window.ui26.ctx.prototype.get('THREADS'),status:document.querySelector('#shell-status').textContent,auth:window.ui26.ctx.auth})`),null,2));
    await navigate(18263,true);
    await writeFile(path.join(out,'unauthenticated-dom.html'),await evaluate('document.documentElement.outerHTML'));
    await check('normal unauthenticated app exposes unavailable overview without candidate runtime or samples', `!window.ui26 && document.querySelector('#app').dataset.shellError==='AUTH_REQUIRED' && (document.documentElement.lang==='en' ? document.querySelector('.overview-connection').textContent.includes('unavailable') : document.documentElement.lang==='zh-CN' && document.querySelector('.overview-connection').textContent.includes('不可用')) && !document.querySelector('.shell-mode') && !document.querySelector('#thread').textContent.includes('导师') && document.querySelectorAll('#thread [role="alert"]').length===1 && !document.querySelector('[data-chat-toolbar]')`);
    await check('unauthenticated context and protected API retain exact denial contract', `(async()=>{const c=await(await fetch('/api/context')).json();const r=await fetch('/api/features/mimi_goals/items');return c.fixture===false && c.auth.authenticated===false && c.auth.principal===null && c.auth.profile===null && c.auth.allowed_sessions.length===0 && c.auth.allowed_seats.length===0 && r.status===401 && (await r.json()).error.code==='AUTH_REQUIRED'})()`);
  }
  await check('normal API reports missing feature, not success', `(async()=>{const r=await fetch('/api/features/missing/do',{method:'POST'});return r.status===503 && (await r.json()).error.code==='FEATURE_UNAVAILABLE'})()`);
  await screenshot('normal-desktop.png');
  assert.deepEqual(exceptions, [], 'No uncaught browser exceptions');
  checks.push({ name: 'no uncaught browser exceptions', status: 'PASS' });
  await checkStop();
  const report = { status: 'PASS', stage: shellPrototype ? 'legacy_shell_prototype' : 'real_paired_application', checks, exceptions, networkRequests, navigations, python, backend, chrome, state, scope: shellPrototype ? 'Frozen shell sample interactions only; no business acceptance' : 'Actual paired app/Core/P5/RegistryReader; external protocols synthetic; no production/provider acceptance', artifacts: ['overview-desktop-light.png','overview-desktop-dark.png','overview-mobile-light.png','overview-mobile-dark.png','overview-unavailable-zh.png', 'overview-unavailable-en.png', 'fixture-desktop.png', 'fixture-organization.png', 'fixture-mobile.png', 'normal-desktop.png'] };
  await writeFile(path.join(out, 'report.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} catch (error) {
  await writeFile(path.join(out, 'report.json'), JSON.stringify({ status: 'FAIL', checks, exceptions, networkRequests, navigations, python, backend, chrome, state, error: error.stack }, null, 2));
  console.error(error); process.exitCode = 1;
} finally {
  await writeFile(path.join(out,'process.log'),logs.map((log,i)=>`PROCESS ${i}\n${log.output()}`).join('\n'));
  socket?.close(); for (const p of processes.reverse()) { if(p.exitCode===null&&p.signalCode===null){p.kill('SIGINT');await Promise.race([new Promise(r=>p.once('exit',r)),delay(3000)]);if(p.exitCode===null&&p.signalCode===null){p.kill('SIGKILL');await new Promise(r=>p.once('exit',r));}} p.stdout.destroy();p.stderr.destroy(); }
}
