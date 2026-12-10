// Home navigation owns no enterprise ports, bundles, watches or business reads.
export function createEnterpriseSurface(ctx,{open=()=>{},close=()=>{}}={}) {
 const body=ctx.slots['p-body'],panel=ctx.slots.panel,doc=ctx.root.ownerDocument,header=panel.querySelector('.t-head');
 const hostFeatures=Array.isArray(ctx.hostFeatures)?ctx.hostFeatures:[];
 const hasEnterpriseFeatures=hostFeatures.length===0||hostFeatures.some(f=>f==='enterprise_finance'||f==='enterprise_meetings'||f==='enterprise_access');
 const plat=String(doc.documentElement?.dataset?.mimiPlatform||'').toLowerCase();
 const isDesktopShell=plat==='macos-desktop'||plat==='desktop-tauri';
 const vmOnlySurface=isDesktopShell||(hostFeatures.includes('browser_runtime')&&!hasEnterpriseFeatures);
 const button=doc.createElement('button');button.type='button';button.className='ghost enterprise-nav';button.textContent='企业';button.setAttribute('aria-pressed','false');
 if(!hasEnterpriseFeatures||isDesktopShell)button.hidden=true;
 const browserButton=doc.createElement('button');browserButton.type='button';browserButton.className='ghost browser-nav';browserButton.innerHTML='<svg class="ico" aria-hidden="true"><use href="#i-globe"/></svg>';browserButton.setAttribute('aria-pressed','false');browserButton.setAttribute('aria-label','浏览器视口');browserButton.setAttribute('title','浏览器视口 (⌘⇧B)');
 const surface=doc.createElement('div');surface.className='enterprise-surface';surface.hidden=true;surface.setAttribute('aria-label','企业服务');
 const nav=doc.createElement('nav');nav.setAttribute('aria-label','企业领域');nav.hidden=true;let current='enterprise_finance',shown=false,directBrowserMode=false,disposed=false,savedPanelTitle=null,justToggledBrowser=false;
 const panelTitleEl=()=>panel.querySelector?.('#p-title')||doc.getElementById?.('p-title');
 const updatePanelTitle=()=>{
  const el=panelTitleEl();if(!el)return;
  if(shown){
   if(savedPanelTitle===null)savedPanelTitle=el.textContent;
   const en=isEn();
   el.textContent=current==='browser_runtime'?(en?(vmOnlySurface?'VM':'Browser Viewport'):(vmOnlySurface?'虚拟机':'浏览器视口')):(en?'Enterprise':'企业服务');
  }else if(savedPanelTitle!==null){
   el.textContent=savedPanelTitle;
   savedPanelTitle=null;
  }
 };
 const labels={enterprise_finance:'企业财务',enterprise_meetings:'企业会议',browser_runtime:'浏览器运行'};
 const buttons=new Map();
 const isEn=()=>{try{return doc.documentElement?.lang ? doc.documentElement.lang.toLowerCase().startsWith('en') : doc.defaultView?.localStorage?.getItem?.('mimi.language')==='en';}catch{return false;}};
 const getPreviewRoot=()=>surface.querySelector?.('.brw-preview-root')||null;
 const hasLiveBrowserStream=()=>{
  const diag=getPreviewRoot()?.__mimiSelkiesDiagnostics?.();
  return Boolean(diag&&diag.status!=='closed'&&(diag.transport==='selkies-webrtc'||diag.transport==='connecting'||diag.peerId));
 };
 const isPanelVisuallyCollapsed=()=>{
  const app=ctx.root?.querySelector?.('#app')||doc.getElementById?.('app');
  if(!app?.classList)return false;
  const wide=typeof ctx.prototype?.get==='function'
   ? (()=>{try{const fn=ctx.prototype.get('isWide');return typeof fn==='function'?Boolean(fn()):true;}catch{return true;}})()
   : true;
  if(wide)return app.classList.contains('no-panel')||app.classList.contains('calm');
  return !app.classList.contains('today-open');
 };
 const syncLiveBrowserView=()=>{
  const brw=getPreviewRoot();
  if(!brw)return;
  brw.__mimiPointerOverlay?.syncBounds?.();
  const vid=brw.querySelector?.('.brw-video');
  if(vid&&!vid.hidden&&vid.srcObject)void vid.play?.().catch?.(()=>{});
 };
 function syncSurfaceLabels(){
  const en=isEn();
  const isBrowser=current==='browser_runtime';
  surface.setAttribute('aria-label',isBrowser?(en?'Browser Viewport':'浏览器视口'):(en?'Enterprise services':'企业服务'));
  if(surface.dataset)surface.dataset.surfaceScope=isBrowser?'general_browser':'enterprise';
 }
 function syncTabs(){
  browserButton.setAttribute('aria-pressed',shown&&current==='browser_runtime'&&!isPanelVisuallyCollapsed()?'true':'false');
  for(const [id,el] of buttons){
   const active=id===current;
   el.setAttribute('aria-pressed',active?'true':'false');
   el.classList?.toggle?.('active',active);
  }
  syncSurfaceLabels();
  updatePanelTitle();
 }
 for(const [id,label] of Object.entries(labels)){const el=doc.createElement('button');el.type='button';el.textContent=label;el.addEventListener('click',()=>{if(current===id)return;close(current);current=id;directBrowserMode=false;syncTabs();open(current);});nav.append(el);buttons.set(id,el);}
 syncTabs();
 function language(){
  const en=isEn();
  button.textContent=en?'Enterprise':'企业';
  browserButton.setAttribute('aria-label',en?'Browser Viewport':'浏览器视口');
  browserButton.setAttribute('title',en?'Browser Viewport (⌘⇧B)':'浏览器视口 (⌘⇧B)');
  nav.setAttribute('aria-label',en?'Enterprise domains':'企业领域');
  for(const [id,el] of buttons)el.textContent=en?({enterprise_finance:'Finance',enterprise_meetings:'Meetings',browser_runtime:'Browser'})[id]:labels[id];
  syncSurfaceLabels();
  updatePanelTitle();
 }
 language();doc.addEventListener?.('mimi:language',language);
 const content=surface;header.append(button,browserButton);body.parentElement.append(nav,surface);ctx.slots.enterprise=content;
 function openPanel(){
  if(!ctx.prototype?.call)return;
  if(typeof ctx.prototype.get==='function'){
   try{if(typeof ctx.prototype.get('showPanelWide')==='function'){ctx.prototype.call('showPanelWide');return;}}catch{}
  }else{
   try{ctx.prototype.call('showPanelWide');return;}catch{}
  }
  ctx.prototype.call('openPanel');
 }
 function collapsePanelKeepalive(){
  if(surface.dataset)surface.dataset.panelKeepalive='true';
  if(ctx.prototype?.action){
   void ctx.prototype.action('panel-close',{});
  }else if(ctx.dispatch){
   void ctx.dispatch('panel-close',{});
  }else{
   ctx.prototype?.call?.('closePanel');
  }
  syncTabs();
 }
 function hide(){
  if(!shown)return;
  shown=false;directBrowserMode=false;surface.hidden=true;nav.hidden=true;body.hidden=false;
  if(surface.dataset)delete surface.dataset.panelKeepalive;
  button.setAttribute('aria-pressed','false');
  browserButton.setAttribute('aria-pressed','false');
  updatePanelTitle();
  close(current);
 }
 function toggle(){
  if(disposed||!hasEnterpriseFeatures)return;
  if(shown&&!directBrowserMode){hide();return;}
  if(shown&&directBrowserMode){
   directBrowserMode=false;
   nav.hidden=false;
   button.setAttribute('aria-pressed','true');
   openPanel();
   syncTabs();
   return;
  }
  directBrowserMode=false;
  shown=true;surface.hidden=false;nav.hidden=false;body.hidden=true;
  button.setAttribute('aria-pressed','true');
  syncTabs();ctx.prototype?.call('openPanel');open(current);
 }
 function toggleBrowser(){
  if(disposed)return;
  justToggledBrowser=true;
  queueMicrotask(()=>{justToggledBrowser=false;});
  if(shown&&current==='browser_runtime'){
   if(isPanelVisuallyCollapsed()){
    if(surface.dataset)delete surface.dataset.panelKeepalive;
    openPanel();
    syncTabs();
    queueMicrotask(syncLiveBrowserView);
    return;
   }
   if(hasLiveBrowserStream()){
    collapsePanelKeepalive();
    return;
   }
   hide();
   if(ctx.prototype?.action) void ctx.prototype.action('panel-close',{});
   else if(ctx.dispatch) void ctx.dispatch('panel-close',{});
   else ctx.prototype?.call?.('closePanel');
   return;
  }
  activate('browser_runtime',{direct:true});
 }
 function activate(name=current,{direct=false}={}){
  if(disposed)return false;
  const next=(typeof name==='string'&&Object.prototype.hasOwnProperty.call(labels,name))?name:current;
  const forceDirect=!hasEnterpriseFeatures&&next==='browser_runtime';
  const wasShown=shown,prev=current;
  if(wasShown&&prev!==next)close(prev);
  current=next;shown=true;
  directBrowserMode=Boolean((direct||forceDirect)&&next==='browser_runtime');
  surface.hidden=false;
  nav.hidden=directBrowserMode;
  body.hidden=true;
  if(surface.dataset)delete surface.dataset.panelKeepalive;
  button.setAttribute('aria-pressed',directBrowserMode?'false':'true');
  syncTabs();openPanel();
  if(!wasShown||prev!==next)open(current);
  else if(current==='browser_runtime')queueMicrotask(syncLiveBrowserView);
  return true;
 }
 button.addEventListener('click',toggle);
 browserButton.addEventListener('click',toggleBrowser);
 const offView=ctx.on?.('shell:view',hide) || (()=>{});
 const offResource=ctx.on?.('mimi:resource-opened',hide) || (()=>{});
 const offActivate=ctx.on?.('enterprise:activate',({feature,direct}={})=>activate(feature||'browser_runtime',{direct:Boolean(direct)})) || (()=>{});
 const offBrowserToggle=ctx.on?.('browser:toggle',()=>toggleBrowser()) || (()=>{});
 const offBrowserOpen=ctx.on?.('browser:open',()=>activate('browser_runtime',{direct:true})) || (()=>{});
 // Closing the panel keeps live browser_runtime WebRTC peers alive (AUD295-017) only on panel collapse,
 // while switching back to tasks/settings/panel/Escape exits cleanly without trapping the user.
 const onClick=e=>{
  const action=e.target.closest?.('[data-act]')?.dataset?.act;
  if(!action)return;
  if(['settings','memory','feed','goal','new-goal','workers','view','nav-today','desktop-tracking','mobile-panel','tdetail','art'].includes(action)){hide();return;}
  if(['panel-close','scrim','panel'].includes(action)){
   if(action==='panel'&&(justToggledBrowser||vmOnlySurface||ctx.prototype?.get?.('isMimiVmOnlyRightRail')?.()))return;
   if(shown&&current==='browser_runtime'&&hasLiveBrowserStream()&&action!=='panel'){
    queueMicrotask(()=>{
     if(disposed||!shown||current!=='browser_runtime')return;
     const collapsed=isPanelVisuallyCollapsed();
     if(surface.dataset){
      if(collapsed)surface.dataset.panelKeepalive='true';
      else delete surface.dataset.panelKeepalive;
     }
     syncTabs();
     if(!collapsed)syncLiveBrowserView();
    });
    return;
   }
   hide();
  }
 };
 doc.addEventListener?.('click',onClick);
 const onKey=e=>{
  if(e.key!=='Escape')return;
  if(shown&&current==='browser_runtime'){
   const mode=getPreviewRoot()?.dataset?.brwExpandMode;
   if(mode&&mode!=='inline')return;
  }
  hide();
 };
 doc.addEventListener?.('keydown',onKey);
 const offClose=ctx.prototype?.wrap?.('closePanel',next=>(...args)=>{
  if(shown&&current==='browser_runtime'&&hasLiveBrowserStream()){
   if(surface.dataset)surface.dataset.panelKeepalive='true';
   const res=next(...args);
   syncTabs();
   return res;
  }
  hide();
  return next(...args);
 });
 const stop=()=>{
  if(disposed)return;
  disposed=true;hide();
  offView();offResource();offActivate();offBrowserToggle();offBrowserOpen();offClose?.();
  doc.removeEventListener?.('mimi:language',language);
  doc.removeEventListener?.('keydown',onKey);
  doc.removeEventListener?.('click',onClick);
  button.removeEventListener('click',toggle);
  browserButton.removeEventListener('click',toggleBrowser);
  delete ctx.slots.enterprise;
  surface.remove();nav.remove();button.remove();browserButton.remove();
 };
 stop.activate=activate;
 stop.toggleBrowser=toggleBrowser;
 return stop;
}
