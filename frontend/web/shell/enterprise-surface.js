// Home navigation owns no enterprise ports, bundles, watches or business reads.
export function createEnterpriseSurface(ctx,{open=()=>{},close=()=>{}}={}) {
 const body=ctx.slots['p-body'],panel=ctx.slots.panel,doc=ctx.root.ownerDocument,header=panel.querySelector('.t-head');
 const button=doc.createElement('button');button.type='button';button.className='ghost enterprise-nav';button.textContent='企业';button.setAttribute('aria-pressed','false');
 const browserButton=doc.createElement('button');browserButton.type='button';browserButton.className='ghost browser-nav';browserButton.textContent='浏览器';browserButton.setAttribute('aria-pressed','false');
 const surface=doc.createElement('div');surface.className='enterprise-surface';surface.hidden=true;surface.setAttribute('aria-label','企业服务');
 const nav=doc.createElement('nav');nav.setAttribute('aria-label','企业领域');nav.hidden=true;let current='enterprise_finance',shown=false,disposed=false;
 const labels={enterprise_finance:'企业财务',enterprise_meetings:'企业会议',browser_runtime:'浏览器运行'};
 const buttons=new Map();
 function syncTabs(){
  browserButton.setAttribute('aria-pressed',shown&&current==='browser_runtime'?'true':'false');
  for(const [id,el] of buttons){
   const active=id===current;
   el.setAttribute('aria-pressed',active?'true':'false');
   el.classList?.toggle?.('active',active);
  }
 }
 for(const [id,label] of Object.entries(labels)){const el=doc.createElement('button');el.type='button';el.textContent=label;el.addEventListener('click',()=>{if(current===id)return;close(current);current=id;syncTabs();open(current);});nav.append(el);buttons.set(id,el);}
 syncTabs();
 function language(){let en=false;try{en=doc.documentElement.lang ? doc.documentElement.lang.toLowerCase().startsWith('en') : doc.defaultView.localStorage.getItem('mimi.language')==='en';}catch{}button.textContent=en?'Enterprise':'企业';browserButton.textContent=en?'Browser':'浏览器';surface.setAttribute('aria-label',en?'Enterprise services':'企业服务');nav.setAttribute('aria-label',en?'Enterprise domains':'企业领域');for(const [id,el] of buttons)el.textContent=en?({enterprise_finance:'Finance',enterprise_meetings:'Meetings',browser_runtime:'Browser'})[id]:labels[id];}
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
 function hide(){if(!shown)return;shown=false;surface.hidden=true;nav.hidden=true;body.hidden=false;button.setAttribute('aria-pressed','false');browserButton.setAttribute('aria-pressed','false');close(current);}
 function toggle(){if(disposed)return;if(shown){hide();return;}shown=true;surface.hidden=false;nav.hidden=false;body.hidden=true;button.setAttribute('aria-pressed','true');syncTabs();ctx.prototype?.call('openPanel');open(current);}
 function toggleBrowser(){if(disposed)return;if(shown&&current==='browser_runtime'){hide();return;}activate('browser_runtime');}
 function activate(name=current){
  if(disposed)return false;
  const next=(typeof name==='string'&&Object.prototype.hasOwnProperty.call(labels,name))?name:current;
  const wasShown=shown,prev=current;
  if(wasShown&&prev!==next)close(prev);
  current=next;shown=true;surface.hidden=false;nav.hidden=false;body.hidden=true;button.setAttribute('aria-pressed','true');syncTabs();openPanel();
  if(!wasShown||prev!==next)open(current);
  return true;
 }
 button.addEventListener('click',toggle);
 browserButton.addEventListener('click',toggleBrowser);
 const offView=ctx.on?.('shell:view',hide) || (()=>{});
 const offResource=ctx.on?.('mimi:resource-opened',hide) || (()=>{});
 const offActivate=ctx.on?.('enterprise:activate',({feature}={})=>activate(feature||'browser_runtime')) || (()=>{});
 // Closing the original panel also releases its enterprise view, including narrow layouts.
 const onClick=e=>{const action=e.target.closest('[data-act]')?.dataset.act;if(['panel-close','scrim','panel','settings','memory','feed','goal','new-goal','workers','view','nav-today'].includes(action))hide();};doc.addEventListener?.('click',onClick);
 const onKey=e=>{if(e.key==='Escape')hide();};doc.addEventListener?.('keydown',onKey);
 const offClose=ctx.prototype?.wrap?.('closePanel',next=>(...args)=>{hide();return next(...args);});
 const stop=()=>{if(disposed)return;disposed=true;hide();offView();offResource();offActivate();offClose?.();doc.removeEventListener?.('mimi:language',language);doc.removeEventListener?.('keydown',onKey);doc.removeEventListener?.('click',onClick);button.removeEventListener('click',toggle);browserButton.removeEventListener('click',toggleBrowser);delete ctx.slots.enterprise;surface.remove();nav.remove();button.remove();browserButton.remove();};
 stop.activate=activate;
 return stop;
}
