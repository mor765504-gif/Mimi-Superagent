import { mountOverview, shellText } from './overview.js';
import { http } from '../shared/http.js';
import { createRuntime } from './runtime.js';
import { mountPrototype } from './prototype.js';
import { startEnterpriseProducer, createEnterpriseSurface } from './enterprise.js';
import { featureEntries } from './feature-registry.generated.js';

const root = document.querySelector('#app');
const overview = mountOverview(root);
addEventListener('pagehide', () => overview.dispose(), {once:true});
function toast(text) {
  let el = document.querySelector('#shell-status');
  if (!el) { el = document.createElement('div'); el.id = 'shell-status'; el.className = 'toast'; el.setAttribute('role', 'status'); document.body.append(el); }
  el.textContent = text; el.classList.add('on'); clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.remove('on'), 4500);
}
function freeze(value) {
  if (value && typeof value === 'object') { Object.values(value).forEach(freeze); Object.freeze(value); }
  return value;
}
try {
  const context = await http('/api/context');
  overview.status(context.fixture ? 'fixture' : 'candidate');
  const runtime = createRuntime({ http, root, auth: freeze(context.auth), fixture: context.fixture === true,
    ui: { toast, refresh() { for (const name of ['renderList', 'renderHead', 'renderThread', 'renderPanel']) runtime.ctx.prototype.call(name); } } });
  let stopped = false, stopEnterprise = () => {}, stopSurface = () => {}, offScope = () => {};
  addEventListener('pagehide', () => { stopped = true; offScope(); try { stopEnterprise(); } finally { try { runtime.dispose(); } finally { stopSurface(); } } }, { once: true });
  runtime.attachPrototype(mountPrototype(runtime.ctx));
  stopSurface = createEnterpriseSurface(runtime.ctx);
  if (!context.fixture) document.querySelector('.mebtn .who b').textContent = context.auth.profile?.display_name || '访客';
  const banner = document.createElement('div'); banner.className = 'shell-mode'; banner.setAttribute('role', 'status');
  banner.textContent = context.fixture ? 'FIXTURE · 样例交互，未连接真实服务' : '本地组合候选 · 服务状态见各功能回执';
  document.body.append(banner);
  const failed = [];
  for (const entry of featureEntries) {
    if (stopped) break;
    try { const module = await entry.load(); if (stopped) break; await runtime.mount(module.default, entry.id); }
    catch (error) { if (stopped) break; failed.push(entry.id); toast(`${entry.owner} 挂载失败：${error.message}`); console.error(error); }
  }
  if (context.features.includes('mimi_profiles')) {
    try { await runtime.mount((await import('../features/mimi_profiles/feature.js')).default, 'mimi_profiles'); }
    catch(error) { failed.push('mimi_profiles'); toast(error.message); }
  }
  if (stopped) throw Object.assign(new Error('runtime disposed'), {code:'RUNTIME_DISPOSED'});
  // Deliberate public integration port for producers and isolated browser tests.
  window.ui26 = Object.freeze({ ctx: runtime.ctx, mounted: [...runtime.mounted], failed, ready: true });
  stopEnterprise = startEnterpriseProducer(runtime.ctx);
  // A trusted host that changes enterprise identity in-place must signal this
  // after changing its binding. Retire all old consumers synchronously.
  offScope = runtime.ctx.on('enterprise:scope-changed', () => {
    if (stopped) return;
    stopEnterprise({abort:false});
    for (const id of ['enterprise_finance','enterprise_meetings','browser_runtime']) runtime.ctx.emit('enterprise:configure', {id,config:{}});
    stopEnterprise = startEnterpriseProducer(runtime.ctx);
  });
  runtime.ctx.emit('shell:ready', { mounted: [...runtime.mounted] });
} catch (error) {
  if (error.code !== 'RUNTIME_DISPOSED') {
  overview.status('unavailable');
  const failure = document.createElement('p'); failure.className='ro'; failure.setAttribute('role','alert'); failure.textContent=shellText('unavailable'); root.querySelector('#thread').replaceChildren(failure);
  root.setAttribute('data-shell-error', error.code || 'BOOT_FAILED');
  toast(`${shellText('unavailable')} (${error.code || 'BOOT_FAILED'})`); console.error(error);
  }
}
