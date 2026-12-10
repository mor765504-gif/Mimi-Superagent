import { mountOverview, shellText } from './overview.js';
import { mountOpeningSplash } from '../shared/motion/opening-splash.js';
import { http } from '../shared/http.js';
import { createRuntime } from './runtime.js';
import { mountPrototype } from './prototype.js';
import { createEnterpriseSurface } from './enterprise-surface.js';
import { mountCapabilityCenter } from './capability-center.js';
import { mountFirstRunOnboarding } from '../features/commercial/feature.js';
import { mountMotionSystem } from '../shared/ui/motion.js';
import { mapUserError, sanitizeUserText, language, PRODUCT_NOTICES, isAppStoreChannel } from '../shared/i18n.js';
import pluginAppsFeature from '../features/plugin_apps/index.js';
import { mountPaymentSandbox } from '../features/payment_sandbox/feature.js';
import { mountAgentCreator } from '../features/agent_creator/feature.js';
import { resolveIcon } from '../shared/icons/resolve.js';
import { renderActivityGroup } from '../shared/activity/index.js';
import { renderImage, renderMediaList, renderGallery, bindMediaInteractions } from '../shared/genui/media/index.js';
import { renderArtifactCard, renderGithubCard, renderAppArtifact, bindArtifactActions } from '../shared/genui/artifacts/index.js';
import { renderToolTemplate, mapToolResultToTemplate, supportedTemplates, toPlainText, bindTemplateActions } from '../shared/genui/templates/index.js';
import { renderInlineCite, renderSourcesPanel, openImageLightbox, bindResearchInteractions } from '../shared/genui/research/index.js';
import { FIRST_RELEASE_ASR_DEFERRED } from '../features/asr/feature.js';
import { featureEntries, bootstrap } from './feature-registry.generated.js';

// Presentation-only identity from the existing native host bridge; no UA guessing or auth change.
const hostPlatformId = String(globalThis.__mimiHost?.platform || '').toLowerCase();
const isMacDesktopHost = hostPlatformId === 'macos-wkwebview';
const isTauriDesktopHost = hostPlatformId === 'mimi-desktop-tauri';
const isMobileHost = hostPlatformId === 'android-webview' || hostPlatformId === 'ios-wkwebview';
const isApplePlatform = isMacDesktopHost || hostPlatformId === 'ios-wkwebview';
document.documentElement.dataset.mimiSurface = isApplePlatform ? 'liquid-glass' : 'flat';
if (isMacDesktopHost) {
  document.documentElement.dataset.mimiPlatform = 'macos-desktop';
  document.documentElement.dataset.mimiShell = 'desktop';
  if (globalThis.__mimiHost?.nativeToolbar === true) {
    document.documentElement.dataset.mimiNativeToolbar = 'true';
  }
} else if (isTauriDesktopHost) {
  document.documentElement.dataset.mimiPlatform = 'desktop-tauri';
  document.documentElement.dataset.mimiShell = 'desktop';
} else if (isMobileHost) {
  document.documentElement.dataset.mimiPlatform = hostPlatformId === 'android-webview' ? 'android-client' : 'ios-client';
  document.documentElement.dataset.mimiShell = 'mobile';
} else {
  document.documentElement.dataset.mimiShell = (globalThis.innerWidth || 1280) <= 760 ? 'mobile' : 'desktop';
}
const root = document.querySelector('#app');
const isWorkshopWorkspace = (() => {
  try {
    return new URLSearchParams(globalThis.location?.search || '').get('workspace') === 'workshop';
  } catch {
    return false;
  }
})();
if (isWorkshopWorkspace) {
  document.documentElement.dataset.mimiWorkspace = 'workshop';
  document.documentElement.dataset.workspace = 'workshop';
} else {
  document.documentElement.dataset.mimiWorkspace = 'unified';
}
const openingSplash = mountOpeningSplash({ doc: document });
const overview = mountOverview(root);
const stopMotionSystem = mountMotionSystem(root);
addEventListener('pagehide', () => { openingSplash?.dispose?.(); stopMotionSystem?.(); overview.dispose(); }, {once:true});
const TOAST_COOLDOWN_MS = 2500;
function toast(text) {
  let el = document.querySelector('#shell-status');
  if (!el) {
    el = document.createElement('div');
    el.id = 'shell-status';
    el.className = 'toast';
    document.body.append(el);
  }
  el.setAttribute('role', 'status');
  el.setAttribute('aria-live', 'polite');
  const clean = sanitizeUserText(text, '');
  const msg = clean || mapUserError(text, { lang: language(document), fallbackZh: '当前功能暂未连接或尚未就绪，请稍后再试。', fallbackEn: 'This feature is not connected or ready yet. Please try again later.' });
  const now = Date.now();
  if (el._lastToast && el._lastToast.msg === msg && (now - el._lastToast.at) < TOAST_COOLDOWN_MS) return;
  el._lastToast = { msg, at: now };
  el.textContent = msg;
  el.classList.add('on'); clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.remove('on'), 4500);
}
function toastError(error, fallbackZh, fallbackEn) {
  toast(mapUserError(error, { lang: language(document), fallbackZh, fallbackEn }));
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
  let openServicePicker = () => {};
  const runtime = createRuntime({ http, root, auth: freeze(context.auth), fixture: context.fixture === true, entries:featureEntries, hostFeatures:context.features || [], genuiFlags:context.genui_flags,
    onAuthRetired(){document.querySelector('#menu')?.replaceChildren();showRecovery('auth');},
    ui: { toast, openServicePicker: () => openServicePicker(), activityRenderer: { renderActivityGroup, resolveIcon }, genuiLeaves, refresh() { for (const name of ['renderList', 'renderHead', 'renderThread', 'renderPanel']) runtime.ctx.prototype.call(name); } } });
  let stopped = false, stopEnterprise = () => {}, stopSurface = () => {}, offScope = () => {}, offHandoffDemand = () => {}, offFollowup = () => {}, offOnboarding = () => {}, offBrowserReceipt = () => {}, offBrowserConfigure = () => {}, offMapPanel = () => {}, pendingBrowserAutoOpen = false, pendingBrowserNavigate = null, onServicePickerClick = () => {}, onServicePickerEvent = () => {}, stopPluginApps = null, paymentSandbox = null, paymentHandoff = null, agentCreator = null, capabilityCenter = null, servicePicker = null, browserHandoff = null;
  offMapPanel = runtime.ctx.on('mimi:map-open-panel', payload => {
    if (!stopped) runtime.ctx.prototype.call('openMapPanel', payload);
  });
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
  addEventListener('pagehide', () => { stopped = true; pendingBrowserAutoOpen = false; pendingBrowserNavigate = null; offScope(); offHandoffDemand(); offFollowup(); offOnboarding(); offBrowserReceipt(); offBrowserConfigure(); offMapPanel(); document.removeEventListener('click', onServicePickerClick); document.removeEventListener('mimi:open-service-picker', onServicePickerEvent); stopPluginApps?.(); paymentSandbox?.dispose?.(); paymentHandoff?.dispose(); agentCreator?.dispose?.(); capabilityCenter?.dispose?.(); servicePicker?.dispose?.(); browserHandoff?.dispose?.(); try { stopEnterprise(); } finally { try { runtime.dispose(); } finally { stopSurface(); } } }, { once: true });
  runtime.ctx.on('auth:retired',()=>{stopped=true;pendingBrowserAutoOpen=false;pendingBrowserNavigate=null;offScope();offHandoffDemand();offFollowup();offOnboarding();offBrowserReceipt();offBrowserConfigure();offMapPanel();document.removeEventListener('click', onServicePickerClick);document.removeEventListener('mimi:open-service-picker', onServicePickerEvent);stopPluginApps?.();paymentSandbox?.dispose?.();paymentHandoff?.dispose();agentCreator?.dispose?.();capabilityCenter?.dispose?.();servicePicker?.dispose?.();browserHandoff?.dispose?.();stopEnterprise();stopSurface();});
  runtime.ctx.on('auth:stale',()=>{
    let bar=document.querySelector('#authority-stale');if(bar)return;
    bar=document.createElement('div');bar.id='authority-stale';bar.className='authority-stale';bar.setAttribute('role','alert');
    const message=document.createElement('span');message.textContent=document.documentElement.lang.startsWith('en')?'Identity could not be refreshed. Existing work may continue. Retry the connection and check the result before repeating an action.':'身份刷新失败。已接收的工作可能继续；请重试连接并回读结果，再决定是否重复操作。';
    const retry=document.createElement('button');retry.textContent=document.documentElement.lang.startsWith('en')?'Retry':'重试';retry.onclick=async()=>{retry.disabled=true;try{await runtime.refreshAuth();}catch(error){toastError(error,'刷新连接失败，请重试。','Could not refresh connection. Please retry.');}finally{retry.disabled=false;}};
    bar.append(message,retry);document.body.append(bar);
  });
  runtime.ctx.on('auth:restored',()=>{document.querySelector('#authority-stale')?.remove();document.querySelector('#shell-status')?.classList.remove('on');});
  runtime.attachPrototype(mountPrototype(runtime.ctx));
  if (FIRST_RELEASE_ASR_DEFERRED) {
    document.documentElement.dataset.mimiVoiceAsr = 'DEFERRED_BY_USER';
    const compEl = root?.querySelector?.('#comp');
    if (compEl) {
      for (const el of compEl.querySelectorAll('.comp-tools, .comp-tool, [data-act="mic"]')) el.remove?.();
      const recBtn = compEl.querySelector('[data-act="stop-rec"]');
      if (recBtn) recBtn.hidden = true;
      const recWave = compEl.querySelector('.rec');
      if (recWave) recWave.hidden = true;
    }
  }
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
    } catch(error) {if(token===epoch){runtime.deactivate(id);toastError(error,'当前页面暂时无法打开，请稍后重试。','Could not open this view right now. Please retry.');}}
  };
  stopSurface = createEnterpriseSurface(runtime.ctx,{open,close(closedId){if(!closedId||closedId==='browser_runtime'){pendingBrowserAutoOpen=false;pendingBrowserNavigate=null;}retire();demand=null;}});
  capabilityCenter = mountCapabilityCenter(runtime.ctx);
  servicePicker = mountFirstRunOnboarding(runtime.ctx, { root });
  openServicePicker = () => servicePicker?.open?.();
  onServicePickerClick = event => {
    if (stopped) return;
    if (event?.target?.closest?.('[data-open-service-picker]')) servicePicker?.open?.();
  };
  onServicePickerEvent = () => {
    if (!stopped) servicePicker?.open?.();
  };
  document.addEventListener('click', onServicePickerClick);
  document.addEventListener('mimi:open-service-picker', onServicePickerEvent);
  offOnboarding = runtime.ctx.on('onboarding:open', () => {
    if (!stopped) servicePicker?.open?.();
  });
  stopPluginApps = pluginAppsFeature.mount({
    root,
    doc: document,
    http,
    on: runtime.ctx.on,
    emit: runtime.ctx.emit,
    identity: context.auth,
    slots: {
      pluginApps: root.querySelector('#thread') || root,
      pluginActivities: runtime.ctx.slots?.['p-body'] || null,
    },
  });
  paymentSandbox = mountPaymentSandbox({
    root,
    doc: document,
    http,
    on: runtime.ctx.on,
    emit: runtime.ctx.emit,
  });
  if (context.features?.includes('payment_handoff')) {
    void import('../features/payment_handoff/feature.js').then(({ mountPaymentHandoff }) => {
      if (!stopped) paymentHandoff = mountPaymentHandoff({
        root, doc: document, http, on: runtime.ctx.on, notify: toast,
      });
    }).catch(error => {
      if (!stopped) toastError(error, '暂时无法加载支付接力。', 'Could not load payment handoff.');
    });
  }
  agentCreator = mountAgentCreator(runtime.ctx);
  const isSafeBrowserNavUrl = rawUrl => {
    if (typeof rawUrl !== 'string' || !rawUrl.trim()) return false;
    try {
      const parsed = new URL(rawUrl.trim());
      if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return false;
      const host = parsed.hostname.toLowerCase();
      return Boolean(host) && host !== 'localhost' && !host.endsWith('.localhost') && host !== '127.0.0.1' && host !== '[::1]' && host !== '::1' && host !== '0.0.0.0';
    } catch {
      return false;
    }
  };
  const navigatePendingBrowserUrl = async (brwRoot, nav) => {
    if (stopped || !nav?.url) return;
    try {
      let sid = typeof nav.sessionId === 'string' && nav.sessionId.trim() ? nav.sessionId.trim() : '';
      if (!sid) {
        const draft = await runtime.ctx.dispatch('chat:draft-capture');
        sid = typeof draft?.session_id === 'string' ? draft.session_id.trim() : '';
      }
      if (!sid || stopped) return;
      await http('/api/features/browser_runtime/navigate', {
        method: 'POST',
        body: { session_id: sid, url: nav.url },
      });
      if (stopped) return;
      brwRoot.querySelector?.('.brw-btn-refresh:not(:disabled)')?.click?.();
    } catch (err) {
      if (!stopped) {
        toastError(err, '内置浏览器导航暂不可用。', 'Built-in browser navigation unavailable.');
      }
    }
  };
  const tryOpenBrowserPreview = () => {
    if (stopped) return false;
    try {
      const container = runtime.ctx.slots?.enterprise || runtime.ctx.root;
      const brwRoot = container?.querySelector?.('[data-enterprise-feature="browser_runtime"] .brw-preview-root');
      if (!brwRoot) return false;
      pendingBrowserAutoOpen = false;
      const nav = pendingBrowserNavigate;
      pendingBrowserNavigate = null;
      let openPromise = null;
      if (typeof brwRoot.__mimiBrowserOpen === 'function') {
        openPromise = brwRoot.__mimiBrowserOpen();
      } else {
        brwRoot.querySelector?.('.brw-btn-open:not(:disabled)')?.click?.();
      }
      if (nav) {
        void Promise.resolve(openPromise).then(() => navigatePendingBrowserUrl(brwRoot, nav));
      }
      return true;
    } catch {
      return false;
    }
  };
  const scheduleBrowserAutoOpen = (attemptsLeft = 8) => {
    if (stopped || !pendingBrowserAutoOpen || tryOpenBrowserPreview()) return;
    if (attemptsLeft > 0) {
      queueMicrotask(() => scheduleBrowserAutoOpen(attemptsLeft - 1));
    }
  };
  offBrowserConfigure = runtime.ctx.on('enterprise:configure', detail => {
    if (stopped) return;
    if ((detail?.id || detail?.feature) === 'browser_runtime' && typeof detail?.config?.mountBrowser === 'function') {
      const surfaceVisible = !root.querySelector?.('.enterprise-surface')?.hidden;
      if (pendingBrowserAutoOpen || surfaceVisible) {
        pendingBrowserAutoOpen = true;
        scheduleBrowserAutoOpen();
      }
    }
  });
  offBrowserReceipt = runtime.ctx.on('browser:action-receipt', detail => {
    if (stopped) return;
    if (detail?.action === 'map_open_browser' && isSafeBrowserNavUrl(detail?.url)) {
      pendingBrowserNavigate = {
        url: detail.url.trim(),
        sessionId: typeof detail.session_id === 'string' ? detail.session_id.trim() : '',
      };
    }
    runtime.ctx.emit('enterprise:activate', { feature: 'browser_runtime' });
    pendingBrowserAutoOpen = true;
    if (!tryOpenBrowserPreview()) {
      scheduleBrowserAutoOpen();
    }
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
            try { browserHandoff.controller.requestHandoff(pendingHandoffs.shift()); } catch (e) { toastError(e,'浏览器接管请求未完成，请重试。','Could not start browser handoff. Please retry.'); }
          }
        })
        .catch(error => {
          pendingHandoffs.length = 0;
          browserHandoffPromise = null;
          toastError(error,'浏览器接管组件暂时不可用。','Browser handoff is temporarily unavailable.');
        });
    }
  });
  if (!context.fixture) document.querySelector('.mebtn .who b').textContent = context.auth.profile?.display_name || '访客';
  const banner = document.createElement('div'); banner.className = 'shell-mode'; banner.setAttribute('role', 'status'); banner.dataset.fixture = context.fixture ? 'true' : 'false';
  const composerEl = root.querySelector('#composer');
  let noticeBar = root.querySelector('.product-notice-bar');
  if (!noticeBar && composerEl) {
    noticeBar = document.createElement('div');
    noticeBar.className = 'product-notice-bar';
    noticeBar.setAttribute('role', 'note');
    composerEl.append(noticeBar);
  }
  const updateBanner = () => {
    const en = language(document) === 'en';
    banner.textContent = shellText(context.fixture ? 'fixture' : 'candidate');
    if (noticeBar) {
      const appStore = isAppStoreChannel(document);
      const parts = [];
      if (!appStore) parts.push(en ? PRODUCT_NOTICES.beta.en : PRODUCT_NOTICES.beta.zh);
      parts.push(en ? PRODUCT_NOTICES.aiDisclaimer.en : PRODUCT_NOTICES.aiDisclaimer.zh);
      noticeBar.textContent = parts.join(' · ');
    }
  };
  updateBanner(); document.addEventListener('mimi:language', updateBanner);
  addEventListener('pagehide', () => document.removeEventListener('mimi:language', updateBanner), {once:true});
  document.body.append(banner);
  const failed = [];
  for (const id of bootstrap) {
    try {await runtime.ensure(id);} catch(error){failed.push(id);toastError(error,'部分模块未能加载，请稍后重试。','Some features could not be loaded. Please retry.');console.error(error);}
  }
  if(context.features?.includes('mimi_today_brief')) {
    try {await runtime.ensure('mimi_today_brief');} catch(error) {failed.push('mimi_today_brief');toastError(error,'今日简报暂未就绪。','Today brief is not ready yet.');console.error(error);}
  }
  if(context.features?.includes('mimi_profiles')) {
    try {await runtime.mount((await import('../features/mimi_profiles/feature.js')).default,'mimi_profiles');}
    catch(error) {failed.push('mimi_profiles');toastError(error,'账号配置未能加载，请重试。','Could not load profile settings. Please retry.');}
  }
  if(!stopped)await runtime.ctx.dispatch('chat:restore-selection');
  if (!stopped && !context.fixture) {
    for (const wsId of ['workshop_hold_stop', 'workshop_redo']) {
      if (!Array.isArray(context.features) || context.features.includes(wsId)) {
        try { await runtime.ensure(wsId); } catch {}
      }
    }
  }
  if (!stopped && isWorkshopWorkspace) {
    runtime.ctx.prototype.call('go', 'c0');
    runtime.ctx.prototype.call('openPanel');
  }
  if (stopped) throw Object.assign(new Error('runtime disposed'), {code:'RUNTIME_DISPOSED'});
  // Deliberate public integration port for producers and isolated browser tests.
  window.ui26 = Object.freeze({ ctx: runtime.ctx, get mounted(){return [...runtime.mounted];}, inspect:runtime.inspect, ensure:runtime.ensure, activate:open, deactivate:()=>{retire();demand=null;}, openMapPanel: payload => runtime.ctx.prototype.call('openMapPanel', payload), entries:featureEntries.map(({load,...entry})=>entry), failed, pluginApps: stopPluginApps ? Object.freeze({ mountApp: stopPluginApps.mountApp, activityBridge: stopPluginApps.activityBridge }) : null, ready: true });

  // A trusted host that changes enterprise identity in-place must signal this
  // after changing its binding. Retire all old consumers synchronously.
  offScope = runtime.ctx.on('enterprise:scope-changed', () => {
    if (stopped) return;
    const id=demand;retire();if(id)void open(id);
  });
  openingSplash?.markReady?.();
  runtime.ctx.emit('shell:ready', { mounted: [...runtime.mounted] });
} catch (error) {
  openingSplash?.fail?.();
  if (error.code !== 'RUNTIME_DISPOSED') {
  overview.status('unavailable');
  const failure = document.createElement('p'); failure.className='ro'; failure.setAttribute('role','alert'); failure.textContent=shellText('unavailable'); root.querySelector('#thread').replaceChildren(failure);
  root.setAttribute('data-shell-error', error.code || 'BOOT_FAILED');
  showRecovery(error.status===401 || error.code==='AUTH_REQUIRED' ? 'auth' : 'config');
  toast(shellText('unavailable')); console.error(error);
  }
}

// A restored page must rebuild auth and native streams. Existing U01 session storage
// restores drafts/pending records; the old SSE connection is not claimed to survive.
addEventListener('pageshow', event => {if(event.persisted)location.reload();});
