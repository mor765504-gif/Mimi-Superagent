// Test-only composition: actual I0 shell and U05 entry; no sample domain state.
import { createRuntime } from '/web/shell/runtime.js';
import { mountPrototype } from '/web/shell/prototype.js';
import feature from '/web/features/mimi_memory/feature.js';

const root = document.querySelector('#app');
async function http(path, options = {}) {
  const response = await fetch(path, {method: options.method || 'GET', headers:{'Content-Type':'application/json'},
    body: options.body ? JSON.stringify(options.body) : undefined});
  const value = await response.json();
  if (!response.ok) throw Object.assign(new Error(value.error?.message || response.statusText), {status:response.status,code:value.error?.code});
  return value;
}
const auth = (await http('/api/context')).auth;
const runtime = createRuntime({http, auth, fixture:false, root,
  ui:{toast(text){ document.querySelector('#u05-status').textContent=text; }, refresh(){ runtime.ctx.prototype.call('renderPanel'); }}});
const status = document.createElement('p'); status.id='u05-status'; status.setAttribute('role','status');
document.body.append(status);
runtime.attachPrototype(mountPrototype(runtime.ctx));
await runtime.mount(feature, 'mimi_memory');
window.ui26 = {ctx:runtime.ctx,ready:true};
await runtime.ctx.dispatch('memory');
runtime.ctx.prototype.call('showPanelWide');
