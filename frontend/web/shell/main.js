import { mountOverview, shellText } from './overview.js';
import { http } from '../shared/http.js';
import { createRuntime } from './runtime.js';
import { mountPrototype } from './prototype.js';
import { createEnterpriseSurface } from './enterprise-surface.js';
import { mountCapabilityCenter } from './capability-center.js';
import pluginAppsFeature from '../features/plugin_apps/index.js';
import { resolveIcon } from '../shared/icons/resolve.js';
import { renderActivityGroup } from '../shared/activity/index.js';
import { renderImage, renderMediaList, renderGallery, bindMediaInteractions } from '../shared/genui/media/index.js';
import { renderArtifactCard, renderGithubCard, renderAppArtifact, bindArtifactActions } from '../shared/genui/artifacts/index.js';
import { renderToolTemplate, mapToolResultToTemplate, supportedTemplates, toPlainText, bindTemplateActions } from '../shared/genui/templates/index.js';
import { renderInlineCite, renderSourcesPanel, openImageLightbox, bindResearchInteractions } from '../shared/genui/research/index.js';
import { featureEntries, bootstrap } from './feature-registry.generated.js';

const root = document.querySelector('#app');
const overview = mountOverview(root);
addEventListener('pagehide', () => overview.dispose(), {once:true});
function toast(text) {
  let el = document.querySelector('#shell-status');
  if (!el) { el = document.createElement('div'); el.id = 'shell-status'; el.className = 'toast'; el.setAttribute('role', 'status'); document.body.append(el); }
  el.textContent = text; el.classList.add('on'); clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.remove('on'), 4500);
}

function showRecovery(kind) {
  let box=document.querySelector('#workspace-recovery');
  if(!box){box=document.createElement('section');box.id='workspace-recovery';box.className='workspace-recovery';box.setAttribute('role','alert');document.body.append(box);}
  const en=document.documentElement.lang.startsWith('en');
  box.replaceChildren();
  const title=document.createElement('strong');title.textContent=en?'Workspace connection needs attention':'工作区连接需要处理';
  const detail=document.createElement('p');detail.textContent=kind==='auth'?(en?'Sign in to Mimi, then retry.':'请先登录秘秘，然后重试。'):(en?'Mimi is not ready yet. Complete setup, then retry.':'秘秘尚未准备好。请完成设置，然后重试。');
  const retry=document.createElement('button');retry.type='button';retry.textContent=en?'Retry connection':'重试连接';retry.onclick=()=>location.reload();
  box.append(title,detail,retry);
}

function freeze(value) {
  if (value && typeof value === 'object') { Object.values(value).forEach(freeze); Object.freeze(value); }
  return value;
}
try {
  const context = await http('/api/context');
  if(!context.auth?.authenticated && !context.fixture)throw Object.assign(Error('需要可信身份'),{code:'AUTH_REQUIRED'});
  overview.status(context.fixture ? 'fixture' : 'candidate');
  const genuiLeaves = Object.freeze({
    media: Object.freeze({ renderImage, renderMediaList, renderGallery, bindMediaInteractions }),
    artifacts: Object.freeze({ renderArtifactCard, renderGithubCard, renderAppArtifact, bindArtifactActions }),
    templates: Object.freeze({ renderToolTemplate, mapToolResultToTemplate, supportedTemplates, toPlainText, bindTemplateActions }),
    research: Object.freeze({ renderInlineCite, renderSourcesPanel, openImageLightbox, bindResearchInteractions }),
  });
  const runtime = createRuntime({ http, root, auth: freeze(context.auth), fixture: context.fixture === true, entries:featureEntries, hostFeatures:context.features || [], genuiFlags:context.genui_flags,
    onAuthRetired(){document.querySelector('#menu')?.replaceChildren();showRecovery('auth');},
    ui: { toast, activityRenderer: { renderActivityGroup, resolveIcon }, genuiLeaves, refresh() { for (const name of ['renderList', 'renderHead', 'renderThread', 'renderPanel']) runtime.ctx.prototype.call(name); } } });
  let stopped = false, stopEnterprise = () => {}, stopSurface = () => {}, offScope = () => {}, offHandoffDemand = () => {}, offFollowup = () => {}, stopPluginApps = null, capabilityCenter = null, browserHandoff = null;
  offFollowup = runtime.ctx.on('mimi:evidence-followup', detail => {
    if (stopped || !detail) return;
    const hint = typeof detail.prompt_hint === 'string' && detail.prompt_hint.trim()
      ? detail.prompt_hint.trim()
      : (detail.entity ? `继续了解 ${detail.entity}` : '');
    const inputEl = root.querySelector('#input');
    if (hint && inputEl) {
      inputEl.value = inputEl.value.trim() ? `${inputEl.value.trimEnd()}\n${hint}` : hint;
      runtime.ctx.prototype.call('grow');
      inputEl.focus?.();
    }
  });
  addEventListener('pagehide', () => { stopped = true; offScope(); offHandoffDemand(); offFollowup(); stopPluginApps?.(); capabilityCenter?.dispose?.(); browserHandoff?.dispose?.(); try { stopEnterprise(); } finally { try { runtime.dispose(); } finally { stopSurface(); } } }, { once: true });
  runtime.ctx.on('auth:retired',()=>{stopped=true;offScope();offHandoffDemand();offFollowup();stopPluginApps?.();capabilityCenter?.dispose?.();browserHandoff?.dispose?.();stopEnterprise();stopSurface();});
  runtime.ctx.on('auth:stale',()=>{
    let bar=document.querySelector('#authority-stale');if(bar)return;
    bar=document.createElement('div');bar.id='authority-stale';bar.className='authority-stale';bar.setAttribute('role','alert');
    const message=document.createElement('span');message.textContent=document.documentElement.lang.startsWith('en')?'Identity could not be refreshed. Existing work may continue. Retry the connection and check the result before repeating an action.':'身份刷新失败。已接收的工作可能继续；请重试连接并回读结果，再决定是否重复操作。';
    const retry=document.createElement('button');retry.textContent=document.documentElement.lang.startsWith('en')?'Retry':'重试';retry.onclick=async()=>{retry.disabled=true;try{await runtime.refreshAuth();}catch(error){toast(error.message);}finally{retry.disabled=false;}};
    bar.append(message,retry);document.body.append(bar);
  });
  runtime.ctx.on('auth:restored',()=>{document.querySelector('#authority-stale')?.remove();document.querySelector('#shell-status')?.classList.remove('on');});
  runtime.attachPrototype(mountPrototype(runtime.ctx));
  if(!context.fixture){runtime.ctx.prototype.set('GROUPS',[]);runtime.ctx.prototype.set('SIDES',[]);runtime.ctx.prototype.call('renderList');}
  let demand = null, epoch = 0;
  const retire = () => { epoch++; stopEnterprise(); stopEnterprise=()=>{}; if(demand)runtime.deactivate(demand); };
  const open = async id => {
    retire(); demand=id; const token=epoch;
    try {
      await runtime.refreshAuth();
      if(stopped || token!==epoch)return;
      await runtime.activate(id);
      if(stopped || token!==epoch){if(demand!==id)runtime.deactivate(id);return;}
      const {startEnterpriseProducer}=await import('./enterprise.js');
      if(stopped || token!==epoch)return;
      stopEnterprise=startEnterpriseProducer(runtime.ctx,{domains:[id]});
    } catch(error) {if(token===epoch){runtime.deactivate(id);toast(error.message);}}
  };
  stopSurface = createEnterpriseSurface(runtime.ctx,{open,close(){retire();demand=null;}});
  capabilityCenter = mountCapabilityCenter(runtime.ctx);
  stopPluginApps = pluginAppsFeature.mount({
    root,
    doc: document,
    http,
    on: runtime.ctx.on,
    emit: runtime.ctx.emit,
    identity: context.auth,
  });
  let browserHandoffPromise = null;
  const pendingHandoffs = [];
  offHandoffDemand = runtime.ctx.on('browser:handoff', payload => {
    if (stopped || browserHandoff) return;
    pendingHandoffs.push(payload);
    if (!browserHandoffPromise) {
      browserHandoffPromise = import('../shared/browser_runtime/handoff.js')
        .then(({ mountBrowserHandoff }) => {
          if (stopped) return;
          offHandoffDemand();
          browserHandoff = mountBrowserHandoff(runtime.ctx);
          while (pendingHandoffs.length) {
            try { browserHandoff.controller.requestHandoff(pendingHandoffs.shift()); } catch (e) { toast(e.message); }
          }
        })
        .catch(error => {
          pendingHandoffs.length = 0;
          browserHandoffPromise = null;
          toast(error.message);
        });
    }
  });
  if (!context.fixture) document.querySelector('.mebtn .who b').textContent = context.auth.profile?.display_name || '访客';
  const banner = document.createElement('div'); banner.className = 'shell-mode'; banner.setAttribute('role', 'status');
  const updateBanner = () => { banner.textContent = shellText(context.fixture ? 'fixture' : 'candidate'); };
  updateBanner(); document.addEventListener('mimi:language', updateBanner);
  addEventListener('pagehide', () => document.removeEventListener('mimi:language', updateBanner), {once:true});
  (root.querySelector('.head') || document.body).append(banner);
  const failed = [];
  for (const id of bootstrap) {
    try {await runtime.ensure(id);} catch(error){failed.push(id);toast(`${id}: ${error.message}`);console.error(error);}
  }
  if(context.features?.includes('mimi_today_brief')) {
    try {await runtime.ensure('mimi_today_brief');} catch(error) {failed.push('mimi_today_brief');toast(`${shellText('unavailable')} (mimi_today_brief)`);console.error(error);}
  }
  if(context.features?.includes('mimi_profiles')) {
    try {await runtime.mount((await import('../features/mimi_profiles/feature.js')).default,'mimi_profiles');}
    catch(error) {failed.push('mimi_profiles');toast(error.message);}
  }
  if(!stopped)await runtime.ctx.dispatch('chat:restore-selection');
  if (stopped) throw Object.assign(new Error('runtime disposed'), {code:'RUNTIME_DISPOSED'});
  // Deliberate public integration port for producers and isolated browser tests.
  window.ui26 = Object.freeze({ ctx: runtime.ctx, get mounted(){return [...runtime.mounted];}, inspect:runtime.inspect, ensure:runtime.ensure, activate:open, deactivate:()=>{retire();demand=null;}, entries:featureEntries.map(({load,...entry})=>entry), failed, pluginApps: stopPluginApps ? Object.freeze({ mountApp: stopPluginApps.mountApp, activityBridge: stopPluginApps.activityBridge }) : null, ready: true });

  // A trusted host that changes enterprise identity in-place must signal this
  // after changing its binding. Retire all old consumers synchronously.
  offScope = runtime.ctx.on('enterprise:scope-changed', () => {
    if (stopped) return;
    const id=demand;retire();if(id)void open(id);
  });
  runtime.ctx.emit('shell:ready', { mounted: [...runtime.mounted] });
} catch (error) {
  if (error.code !== 'RUNTIME_DISPOSED') {
  overview.status('unavailable');
  const failure = document.createElement('p'); failure.className='ro'; failure.setAttribute('role','alert'); failure.textContent=shellText('unavailable'); root.querySelector('#thread').replaceChildren(failure);
  root.setAttribute('data-shell-error', error.code || 'BOOT_FAILED');
  showRecovery(error.status===401 || error.code==='AUTH_REQUIRED' ? 'auth' : 'config');
  toast(`${shellText('unavailable')} (${error.code || 'BOOT_FAILED'})`); console.error(error);
  }
}

// A restored page must rebuild auth and native streams. Existing U01 session storage
// restores drafts/pending records; the old SSE connection is not claimed to survive.
addEventListener('pageshow', event => {if(event.persisted)location.reload();});
