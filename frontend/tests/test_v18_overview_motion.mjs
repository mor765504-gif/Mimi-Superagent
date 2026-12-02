// Actual normal product route + frozen CSS in an isolated Chrome profile.
// UI wiring regression only: no provider, business or release acceptance.
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm } from 'node:fs/promises';
import { tmpdir, homedir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { mountOverview } from '../web/shell/overview.js';

const frontend = fileURLToPath(new URL('..', import.meta.url));
const python = path.join(homedir(), 'Dev/vnext18-runtime/venv/bin/python');
const chrome = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

test('isolated DOM overview wiring: body sibling, modes, rerender, close and disposal', () => {
  // Deliberately scoped DOM double: proves wiring/lifecycle, never browser geometry.
  const storage = new Map(), ios = [], mutations = [], frames = new Map();
  const media = new EventTarget(); media.matches = false;
  let frameId = 0, doc;
  class Element extends EventTarget {
    constructor(tag = 'div') {
      super(); this.tagName = tag.toUpperCase(); this.ownerDocument = doc;
      this.dataset = {}; this.attrs = new Map(); this.children = []; this.scrollTop = 0;
      this.style = { setProperty: (k,v) => this.attrs.set(k,v), removeProperty: k => this.attrs.delete(k) };
    }
    append(...els) { for (const el of els) { this.children.push(el); el.parentElement = this; } }
    remove() { this.parentElement.children = this.parentElement.children.filter(e => e !== this); }
    focus() { doc.activeElement = this; }
    setAttribute(k,v) { this.attrs.set(k,v); }
    hasAttribute(k) { return this.attrs.has(k); }
    removeAttribute(k) { this.attrs.delete(k); }
    closest(selector) { return selector === '[inert]' ? (this.inert ? this : this.parentElement?.closest(selector)) : null; }
    showModal() { this.open = true; }
    close() { this.open = false; this.dispatchEvent(new Event('close')); }
    set innerHTML(value) {
      this.html = value; this.refs = new Map();
      for (const id of ['overview-close','overview-enter','overview-migrate','overview-language']) this.refs.set('#'+id,new Element('button'));
      this.refs.set('details',new Element('details'));
      this.hero = new Element('svg'); this.cards = Array.from({length:6},()=>new Element('article'));
      for (const el of [...this.refs.values(),this.hero,...this.cards]) el.parentElement = this;
    }
    querySelector(sel) { return this.refs?.get(sel) || null; }
    querySelectorAll(sel) {
      if (sel === '[data-motion-reveal]') return this.cards || [];
      if (sel.includes('[data-motion-parallax]')) return this.hero ? [this.hero] : [];
      return [];
    }
  }
  doc = new EventTarget(); doc.documentElement = new Element('html'); doc.hidden = false;
  doc.body = new Element('body'); doc.body.parentElement = doc.documentElement;
  doc.activeElement = doc.body; doc.createElement = tag => new Element(tag);
  doc.defaultView = {
    matchMedia: () => media,
    localStorage: { getItem: k => storage.get(k) ?? null, setItem: (k,v) => storage.set(k,v) },
    requestAnimationFrame: cb => { frames.set(++frameId,cb); return frameId; },
    cancelAnimationFrame: id => frames.delete(id),
    IntersectionObserver: class {
      constructor(cb) { this.cb = cb; this.targets = new Set(); ios.push(this); }
      observe(el) { this.targets.add(el); }
      unobserve(el) { this.targets.delete(el); }
      disconnect() { this.targets.clear(); }
    },
    MutationObserver: class {
      constructor(cb) { this.cb = cb; this.targets = new Map(); mutations.push(this); }
      observe(el, options) { this.targets.set(el, options); }
      disconnect() { this.targets.clear(); }
    },
  };
  const root = new Element(); doc.body.append(root);
  const oldDoc = globalThis.document, oldStorage = globalThis.localStorage;
  globalThis.document = doc; globalThis.localStorage = doc.defaultView.localStorage;
  const flush = () => { const pending = [...frames.values()]; frames.clear(); pending.forEach(cb=>cb()); };
  const activeTargets = () => ios.reduce((n,o)=>n+o.targets.size,0);
  const notifyMode = () => { mutations.filter(m=>m.targets.get(doc.documentElement)?.attributeFilter.includes('data-presentation-mode')).forEach(m=>m.cb([])); flush(); };
  let overview;
  try {
    overview = mountOverview(root);
    const dialog = doc.body.children.find(el => el.id === 'mimi-overview');
    const entry = doc.body.children.find(el => el.id === 'overview-entry');
    assert.equal(dialog.parentElement, doc.body); assert.equal(root.inert,true);
    assert.equal((dialog.html.match(/<article data-motion-reveal>/g)||[]).length,6);
    assert.equal(activeTargets(),6);
    dialog.scrollTop = 480; dialog.dispatchEvent(new Event('scroll')); flush();
    assert.equal(dialog.hero.attrs.get('--mo-parallax-y'),'12px');
    media.matches = true; media.dispatchEvent(new Event('change')); flush();
    assert.equal(dialog.hero.attrs.has('--mo-parallax-y'),false);
    assert.equal(dialog.cards.filter(el=>el.attrs.get('data-motion-revealed')==='true').length,6);
    assert.equal(activeTargets(),0);
    media.matches = false; media.dispatchEvent(new Event('change')); flush();
    assert.equal(dialog.hero.attrs.get('--mo-parallax-y'),'12px');
    doc.documentElement.dataset.presentationMode = 'performance'; notifyMode();
    dialog.querySelector('#overview-language').onclick(); flush();
    assert.equal(dialog.hero.attrs.has('--mo-parallax-y'),false);
    assert.equal(dialog.cards.filter(el=>el.attrs.get('data-motion-revealed')==='true').length,6);
    doc.documentElement.dataset.presentationMode = 'normal'; notifyMode();
    dialog.querySelector('#overview-language').onclick(); flush();
    assert.equal(activeTargets(),6);
    assert.equal(dialog.hero.attrs.get('--mo-parallax-y'),'12px');
    for (const io of ios) for (const el of [...io.targets]) io.cb([{target:el,isIntersecting:true,intersectionRatio:1}]);
    assert.equal(activeTargets(),0);
    doc.hidden = true; doc.dispatchEvent(new Event('visibilitychange')); flush();
    assert.equal(dialog.hero.attrs.has('--mo-parallax-y'),false);
    doc.hidden = false; doc.dispatchEvent(new Event('visibilitychange')); flush();
    assert.equal(dialog.hero.attrs.get('--mo-parallax-y'),'12px');
    for (let i=0;i<3;i++) {
      dialog.querySelector('#overview-close').onclick(); flush();
      assert.equal(root.inert,false); assert.equal(activeTargets(),0);
      assert.equal(mutations.every(m=>m.targets.size===0),true);
      entry.onclick(); flush(); assert.equal(dialog.hero.attrs.get('--mo-parallax-y'),'12px');
    }
    dialog.dispatchEvent(new Event('cancel',{cancelable:true}));
    assert.equal(root.inert,false); assert.equal(activeTargets(),0);
    entry.onclick(); dialog.close(); flush();
    assert.equal(root.inert,false); assert.equal(dialog.hero.attrs.has('--mo-parallax-y'),false);
    overview.setEnvironmentConfigured(true);
    entry.onclick(); dialog.querySelector('#overview-migrate').onclick(); flush();
    assert.equal(root.inert,true); assert.equal(dialog.open,true);
    dialog.querySelector('#overview-close').onclick(); flush();
    assert.equal(root.inert,false); assert.equal(activeTargets(),0);
    entry.onclick(); overview.dispose(); overview = null; flush();
    assert.equal(doc.body.children.includes(dialog),false);
    assert.equal(activeTargets(),0); assert.equal(frames.size,0);
    assert.equal(mutations.every(m=>m.targets.size===0),true);
  } finally {
    overview?.dispose(); globalThis.document = oldDoc; globalThis.localStorage = oldStorage;
  }
});

test('MO01/MO03 actual overview route: scroll, modes, rerender and teardown', { timeout: 90000 }, async t => {
  const temp = await mkdtemp(path.join(tmpdir(), 'v18-overview-motion-'));
  await mkdir(path.join(temp, 'home'));
  const children = [], logs = [];
  const env = { PATH: process.env.PATH, HOME: path.join(temp, 'home'), TMPDIR: temp,
    PYTHONPATH: [frontend, path.resolve(frontend, '..'), path.resolve(frontend, '../core')].join(path.delimiter),
    PYTHONDONTWRITEBYTECODE: '1', PYTHONNOUSERSITE: '1' };
  function start(command, args) {
    const child = spawn(command, args, { cwd: frontend, env, stdio: ['ignore', 'pipe', 'pipe'] });
    children.push(child);
    child.stdout.on('data', b => logs.push(String(b)));
    child.stderr.on('data', b => logs.push(String(b)));
    child.on('error', e => logs.push(String(e)));
    return child;
  }
  async function until(fn, label) {
    for (let i = 0; i < 120; i++) {
      if (await fn()) return;
      await delay(50);
    }
    throw Error('Timed out: ' + label);
  }
  let socket;
  try {
    // The actual normal App/HTTP route, with no configured external upstreams.
    start(python, ['-c', "from server.app import App, Transport, create_server; app=App(fixture=False, transport=Transport({})); app.register_features(); server=create_server(app, 0); print('MOTION_PORT='+str(server.server_address[1]), flush=True); server.serve_forever()"]);
    await until(async () => /^MOTION_PORT=\d+/m.test(logs.join('')), 'product host');
    const port = Number(logs.join('').match(/^MOTION_PORT=(\d+)/m)[1]);
    const origin = `http://127.0.0.1:${port}`;
    start(chrome, ['--headless=new', '--no-first-run', '--no-default-browser-check',
      '--disable-background-networking', '--disable-component-update', '--disable-sync',
      '--disable-extensions', '--disable-features=MediaRouter,OptimizationHints',
      '--metrics-recording-only', '--password-store=basic', '--use-mock-keychain',
      '--remote-debugging-port=0', `--user-data-dir=${temp}/profile`, 'about:blank']);
    let debugPort;
    await until(async () => {
      try { debugPort = Number((await readFile(path.join(temp, 'profile/DevToolsActivePort'), 'utf8')).split('\n')[0]); return debugPort > 0; }
      catch { return false; }
    }, 'Chrome CDP');
    const pages = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
    socket = new WebSocket(pages.find(p => p.type === 'page').webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
    let id = 0;
    const pending = new Map(), errors = [];
    const cdp = (method, params = {}) => new Promise((resolve, reject) => {
      const key = ++id;
      const timer = setTimeout(() => { pending.delete(key); reject(Error('CDP timeout: ' + method)); }, 10000);
      pending.set(key, { resolve: v => { clearTimeout(timer); resolve(v); }, reject: e => { clearTimeout(timer); reject(e); } });
      socket.send(JSON.stringify({ id: key, method, params }));
    });
    socket.addEventListener('message', event => {
      const msg = JSON.parse(event.data);
      if (msg.id) {
        const p = pending.get(msg.id); if (!p) return;
        pending.delete(msg.id); msg.error ? p.reject(Error(JSON.stringify(msg.error))) : p.resolve(msg.result);
      } else if (msg.method === 'Runtime.exceptionThrown') errors.push(msg.params.exceptionDetails);
      else if (msg.method === 'Fetch.requestPaused') {
        const local = msg.params.request.url.startsWith(origin + '/');
        void cdp(local ? 'Fetch.continueRequest' : 'Fetch.failRequest', { requestId: msg.params.requestId, ...(local ? {} : { errorReason: 'BlockedByClient' }) });
      }
    });
    async function evaluate(expression) {
      const r = await cdp('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
      assert.equal(r.exceptionDetails, undefined, JSON.stringify(r.exceptionDetails));
      return r.result.value;
    }
    const wait = async expression => {
      try { await until(() => evaluate(expression), expression); }
      catch (error) {
        t.diagnostic(JSON.stringify(await evaluate('window.motionState?.()')));
        throw error;
      }
    };
    const check = async (label, expression) => {
      const actual = await evaluate(expression);
      if (!actual) t.diagnostic(JSON.stringify(await evaluate('motionState()')));
      assert.equal(actual, true, label); t.diagnostic(label);
    };
    await cdp('Runtime.enable'); await cdp('Page.enable');
    await cdp('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
    await cdp('Emulation.setDeviceMetricsOverride', { width: 800, height: 650, deviceScaleFactor: 1, mobile: false });
    await cdp('Emulation.setFocusEmulationEnabled', { enabled: true });
    await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `
      window.overviewObservers=[];
      const NativeIO=window.IntersectionObserver;
      window.IntersectionObserver=class extends NativeIO {
        constructor(cb, options){super(cb,options);this.targets=new Set();overviewObservers.push(this);}
        observe(el){this.targets.add(el);super.observe(el);}
        unobserve(el){this.targets.delete(el);super.unobserve(el);}
        disconnect(){this.targets.clear();super.disconnect();}
      };
      window.motionState=()=>{const d=document.querySelector('#mimi-overview'), e=d?.querySelector('[data-motion-parallax]');
        const transform=e?getComputedStyle(e).transform:null;
        return {
        open:d?.open, scroll:d?.scrollTop, y:e?.style.getPropertyValue('--mo-parallax-y'),
        transform,
        zeroTransform:transform!==null && (transform==='none' || new DOMMatrixReadOnly(transform).isIdentity),
        mode:document.documentElement.dataset.presentationMode,
        reveals:d?.querySelectorAll('[data-motion-revealed="true"]').length,
        nodes:d?.querySelectorAll('[data-motion-reveal]').length,
        readable:[...(d?.querySelectorAll('[data-motion-reveal]')||[])].filter(el=>{
          const s=getComputedStyle(el), r=el.getBoundingClientRect();
          return s.opacity==='1' && s.visibility==='visible' && s.display!=='none' && r.width>0 && r.height>0;
        }).length,
        observed:overviewObservers.reduce((n,o)=>n+[...o.targets].filter(e=>e.closest('#mimi-overview')).length,0)
      }};
    ` });
    await cdp('Page.navigate', { url: origin + '/' });
    await wait(`document.querySelector('#mimi-overview')?.open===true`);
    await check('actual body-mounted overview and inert app', `document.querySelector('#mimi-overview').parentElement===document.body && document.querySelector('#app').inert && motionState().nodes===6`);
    await check('all six reveal nodes observed or already revealed', `motionState().observed+motionState().reveals===6`);
    await evaluate(`document.querySelector('#mimi-overview').scrollTop=480`);
    await wait(`motionState().scroll===480 && motionState().y==='12px' && motionState().reveals===6`);
    await delay(350);
    await check('normal 800x650 scroll 0→480 gives 12px and six visible reveals', `motionState().transform==='matrix(1, 0, 0, 1, 0, 12)' && [...document.querySelectorAll('#mimi-overview article')].every(e=>getComputedStyle(e).opacity==='1')`);
    t.diagnostic(JSON.stringify(await evaluate('motionState()')));

    await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    await wait(`motionState().y===''`);
    await check('live reduced motion resets parallax', `motionState().transform==='none' && motionState().reveals===6`);
    await evaluate(`document.querySelector('#overview-language').click()`);
    await wait(`motionState().reveals===6 && motionState().observed===0`);
    await check('language rerender under reduced motion reveals six replacement nodes', `motionState().y==='' && motionState().transform==='none'`);
    await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'no-preference' }] });
    await wait(`motionState().y==='12px'`);
    await evaluate(`document.documentElement.dataset.presentationMode='performance'`);
    await wait(`motionState().y===''`);
    await evaluate(`document.querySelector('#overview-language').click()`);
    await wait(`motionState().reveals===6 && motionState().observed===0`);
    // The body-mounted dialog is outside '.mimi *' performance selectors.
    // Removing the inline offset leaves the MO01 CSS fallback translate3d(0,0,0):
    // its computed identity matrix is equivalent to 'none', after transition settles.
    await wait(`motionState().zeroTransform && motionState().readable===6`);
    await check('performance mode and rerender retain six readable nodes', `motionState().zeroTransform && motionState().y==='' && motionState().nodes===6 && motionState().reveals===6 && motionState().observed===0 && motionState().readable===6`);
    t.diagnostic(JSON.stringify(await evaluate('motionState()')));
    await evaluate(`document.documentElement.dataset.presentationMode='normal'`);
    await wait(`motionState().y==='12px'`);
    await evaluate(`document.querySelector('#overview-language').click()`);
    await wait(`motionState().observed+motionState().reveals===6 && motionState().y==='12px'`);
    await check('normal rerender uses replacement hero and cards', `motionState().nodes===6`);

    for (let i = 0; i < 3; i++) {
      await evaluate(`document.querySelector('#overview-close').click()`);
      await wait(`!motionState().open && motionState().observed===0 && motionState().y===''`);
      await check(`close ${i+1} releases overview observers and app inert`, `!document.querySelector('#app').inert`);
      await evaluate(`document.querySelector('#overview-entry').click()`);
      await wait(`motionState().open && motionState().y==='12px'`);
    }
    await evaluate(`document.querySelector('#mimi-overview').dispatchEvent(new Event('cancel',{cancelable:true}))`);
    await wait(`!motionState().open && motionState().observed===0`);
    await evaluate(`document.querySelector('#overview-entry').click();document.querySelector('#mimi-overview').close()`);
    await wait(`!document.querySelector('#app').inert && motionState().observed===0 && motionState().y===''`);
    await evaluate(`localStorage.setItem('mimi.onboarding.env_configured','1');document.dispatchEvent(new Event('mimi:onboarding-env-configured'));document.querySelector('#overview-entry').click();document.querySelector('#overview-migrate').click()`);
    await wait(`motionState().open && document.querySelector('[data-overview-migration-host]')!==null`);
    await check('embedded migration retains active overview dialog and inert app', `document.querySelector('#app').inert && motionState().open`);
    await evaluate(`document.querySelector('#overview-close').click()`);
    await wait(`!motionState().open && motionState().observed===0 && motionState().y===''`);
    await check('closing after migration clears overview motion and releases inert', `!document.querySelector('#app').inert`);
    await evaluate(`dispatchEvent(new Event('pagehide'))`);
    await check('pagehide disposes overview DOM and all intersection targets', `!document.querySelector('#mimi-overview') && overviewObservers.every(o=>o.targets.size===0)`);
    assert.equal(errors.length, 0, JSON.stringify(errors));
    t.diagnostic('uncaught page errors=0; external requests blocked; business acceptance NOT_RUN');
  } catch (error) {
    t.diagnostic(logs.join('').slice(-4000));
    throw error;
  } finally {
    socket?.close();
    for (const child of children.reverse()) {
      if (child.exitCode === null) {
        child.kill('SIGTERM');
        await Promise.race([new Promise(resolve => child.once('exit', resolve)), delay(2000)]);
        if (child.exitCode === null) child.kill('SIGKILL');
      }
      child.stdout.destroy(); child.stderr.destroy();
    }
    await rm(temp, { recursive: true, force: true });
  }
});
