import { http } from '../shared/http.js';
import { createRuntime } from './runtime.js';
import { mountPrototype } from './prototype.js';
import { featureEntries } from './feature-registry.generated.js';

const root = document.querySelector('#app');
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
  const runtime = createRuntime({ http, root, auth: freeze(context.auth), fixture: context.fixture === true,
    ui: { toast, refresh() { for (const name of ['renderList', 'renderHead', 'renderThread', 'renderPanel']) runtime.ctx.prototype.call(name); } } });
  runtime.attachPrototype(mountPrototype(runtime.ctx));
  if (!context.fixture) document.querySelector('.mebtn .who b').textContent = context.auth.profile?.display_name || '访客';
  const banner = document.createElement('div'); banner.className = 'shell-mode'; banner.setAttribute('role', 'status');
  banner.textContent = context.fixture ? 'FIXTURE · 样例交互，未连接真实服务' : '本地组合候选 · 服务状态见各功能回执';
  document.body.append(banner);
  const failed = [];
  for (const entry of featureEntries) {
    try { await runtime.mount((await entry.load()).default, entry.id); }
    catch (error) { failed.push(entry.id); toast(`${entry.owner} 挂载失败：${error.message}`); console.error(error); }
  }
  // Deliberate public integration port for producers and isolated browser tests.
  window.ui26 = Object.freeze({ ctx: runtime.ctx, mounted: [...runtime.mounted], failed, ready: true });
  runtime.ctx.emit('shell:ready', { mounted: [...runtime.mounted] });
  addEventListener('pagehide', () => runtime.dispose(), { once: true });
} catch (error) {
  root.setAttribute('data-shell-error', error.code || 'BOOT_FAILED');
  toast(`应用启动失败：${error.message}`); console.error(error);
}
