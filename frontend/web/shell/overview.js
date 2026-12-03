import { PRODUCT_NOTICES, isAppStoreChannel } from '../shared/i18n.js';
import { markFirstLaunchIntro, mountScrollReveal, mountWelcomeParallax } from '../shared/ui/motion.js';
import { renderIconHTML } from '../shared/icons/resolve.js';
import { mountPersonalMigrationView } from '../features/personal_migration/index.js';
// Display preferences never change authority, sessions or chat drafts.
const read=k=>{try{return localStorage.getItem(k)}catch{return null}};
const save=(k,v)=>{try{localStorage.setItem(k,v)}catch{}};
let lang=read('mimi.language')==='en'?'en':'zh';
const copy={zh:{today:'今天',tasks:'任务',discover:'发现',library:'资料库',organization:'组织',overview:'认识秘秘',enter:'进入工作区',close:'关闭介绍',migrate:'导入与迁移',migrateLead:'可选：模型与执行环境已就绪，可从 ChatGPT、Claude、Gemini 及其他智能体安全导入，也可随时在「设置 > 个性化 > 导入与迁移」完成。',migrateGated:'请先完成模型与执行环境配置，之后可在此快捷进入「导入与迁移」。',importSetup:'导入与迁移',dismissHint:'暂时隐藏',modeLabel:'回复方式',modeNormal:'常规',modeBrainstorm:'发散',modeStudy:'学习',title:'把琐事交给秘秘，把精力留给自己。',lead:'从找资料到推进任务，把对话、来源和执行进展放在同一个工作区。',scope:'可离线阅读 · 先直接开始对话，需要时再按需启用工具或迁移工作环境；具体能力以实际状态为准。',how:'每个结果，都应该有来处。',detailsTitle:'运行方式与隐私详情',detailsBody:'工作区在本地与可信服务之间核对身份、会话与工具权限；外部工具和写入操作仅在你明确授权后执行，并保留可核对的结果记录。',privacy:'隐私与数据：你的对话与资料仅在当前授权工作区内使用；外部工具连接需要你明确启用并授权。',pending:'正在检查工作区连接…',unavailable:'工作区连接不可用或尚未登录。你仍可阅读产品介绍，或稍后重试连接。',fixture:'示例演示 · 当前为本地演示模式，未连接实时服务',candidate:'工作区已连接 · 各功能以实时状态为准'},en:{today:'Today',tasks:'Tasks',discover:'Discover',library:'Library',organization:'Organization',overview:'Meet Mimi',enter:'Enter workspace',close:'Close overview',migrate:'Import and Migration',migrateLead:'Optional: model & execution environment are ready. Import from ChatGPT, Claude, Gemini and other agents now, or anytime in Settings > Personalization > Import and Migration.',migrateGated:'Configure your model and execution environment first; the Import and Migration shortcut unlocks right after.',importSetup:'Import and Migration',dismissHint:'Hide',modeLabel:'Response mode',modeNormal:'Normal',modeBrainstorm:'Brainstorm',modeStudy:'Study',title:'Let Mimi handle the details. Keep your focus.',lead:'Bring conversations, sources and task progress into one workspace, from research to execution.',scope:'Readable offline · Start chatting right away and add tools or migrate setups only when needed. Capabilities reflect actual live status.',how:'Every result should have a source.',detailsTitle:'How it works & privacy details',detailsBody:'The workspace verifies identity, sessions, and tool permissions across local and trusted services. External tools and write actions run only within your explicit authorization and keep verifiable records.',privacy:'Privacy & data: Conversations and files remain scoped to your authorized workspace; external services activate only after explicit sign-in.',pending:'Checking workspace connection…',unavailable:'Workspace connection unavailable or sign-in required. You can still read this guide and retry anytime.',fixture:'Demo mode · Sample data only, not connected to live services',candidate:'Workspace connected · Features reflect live status'}};
export const shellText=key=>copy[lang][key];
export const isMigrationHintDismissed=()=>read('mimi.onboarding.migration.dismissed')==='1';
export const dismissMigrationHint=()=>save('mimi.onboarding.migration.dismissed','1');
export const isOnboardingEnvironmentConfigured=()=>read('mimi.onboarding.env_configured')==='1';
export const markOnboardingEnvironmentConfigured=(configured=true)=>save('mimi.onboarding.env_configured',configured?'1':'0');
const MIMI_EMBLEM_SVG = `<svg class="mimi-emblem" data-motion-parallax viewBox="110 180 770 680" width="96" height="84" aria-hidden="true"><path fill="currentColor" d="M212 330C220 328 226 328 234 330C242 332 250 334 257 339C264 344 271 351 276 357C281 363 283 370 285 375C287 380 288 381 288 388C288 395 290 398 288 419C286 440 276 486 274 516C272 546 272 576 273 599C274 622 278 639 281 651C284 663 287 667 290 672C293 677 296 680 300 682C304 684 311 686 317 686C323 686 324 688 336 679C348 670 374 645 387 634C400 623 404 621 413 615C422 609 432 604 441 600C450 596 459 592 470 591C481 590 498 590 508 591C518 592 523 595 529 597C535 599 538 601 545 605C552 609 558 613 568 622C578 631 596 652 606 660C616 668 622 669 629 671C636 673 640 673 647 671C654 669 660 668 671 661C682 654 698 640 710 632C722 624 736 616 746 611C756 606 764 604 772 603C780 602 789 602 796 602C803 602 807 603 814 606C821 609 830 614 836 620C842 626 847 635 850 642C853 649 854 656 853 664C852 672 850 681 846 688C842 695 838 700 832 705C826 710 821 713 813 718C805 723 798 724 782 734C766 744 735 768 719 778C703 788 695 790 684 794C673 798 666 800 655 801C644 802 632 804 619 802C606 800 590 796 578 792C566 788 563 786 550 777C537 768 512 744 502 737C492 730 494 733 489 732C484 731 480 730 474 732C468 734 462 734 451 743C440 752 422 772 409 783C396 794 386 804 375 811C364 818 353 824 345 828C337 832 335 832 328 834C321 836 313 838 304 838C295 838 284 838 274 836C264 834 253 830 245 826C237 822 231 818 225 814C219 810 216 808 210 802C204 796 194 786 188 778C182 770 176 762 172 754C168 746 166 744 161 732C156 720 148 700 144 679C140 658 135 636 134 606C133 576 133 532 136 497C139 462 147 419 151 399C155 379 155 384 158 377C161 370 165 362 170 356C175 350 180 344 187 340C194 336 204 332 212 330Z"/><path fill="#3757FF" d="M778 203C786 203 802 202 812 205C822 208 833 214 840 219C847 224 851 229 856 234C861 239 864 241 868 250C872 259 880 273 883 286C886 299 886 316 885 327C884 338 882 343 880 349C878 355 876 358 874 363C872 368 869 372 865 377C861 382 856 387 851 391C846 395 839 399 834 401C829 403 826 404 820 405C814 406 802 407 796 407C790 407 787 406 782 404C777 402 769 399 764 396C759 393 758 394 753 388C748 382 740 376 734 363C728 350 721 321 718 309C715 297 716 300 715 293C714 286 714 275 715 267C716 259 719 251 722 245C725 239 728 235 731 231C734 227 738 223 743 219C748 215 758 210 764 207C770 204 770 203 778 203Z"/></svg>`;
const groups=[
 ['search','search',['搜索与研究','Search & research'],['查来源、读原文，让回答有据可查。','Find sources, read originals and keep answers traceable.'],['接入搜索服务后即可查阅一手网页来源。','Connect a search service to browse primary web sources.']],
 ['lit','docs',['资料与记忆','Materials & memory'],['连接文件、偏好与上下文。','Connect files, preferences and context.'],['支持本地资料与文献库按需联动。','Connect local files and literature libraries on demand.']],
 ['workshop','code',['任务与工坊','Tasks & workshop'],['看清执行、等待、验收与交付。','Follow execution, waits, verification and delivery.'],['实时展示任务进展、差异预览与需要你确认的步骤。','Track live task progress, diffs, and steps awaiting your confirmation.']],
 ['finance','finance',['财务与会议','Finance & meetings'],['追溯数字与材料，确认纪要后生成任务。','Trace figures to material; turn reviewed notes into tasks.'],['支持账单核对、纪要整理与结构化导出。','Supports statement reconciliation, meeting notes, and structured export.']],
 ['default','calendar',['日常与连接','Daily work & connections'],['简报、例程、邮件与日历。','Briefs, routines, mail and calendar.'],['重要外发操作均需经你确认后才会执行。','External actions proceed only after your confirmation.']],
 ['fix','tool',['专业席位','Specialist seats'],['维护、研究、财务、法务与安全支持。','Maintenance, research, finance, legal and security support.'],['各项能力均按当前已授权的连接范围运行。','Each capability operates strictly within your authorized connections.']]
];
export function mountOverview(root,options={}){
 const entry=document.createElement('button');entry.type='button';entry.id='overview-entry';entry.className='overview-entry';
 const dialog=document.createElement('dialog');dialog.id='mimi-overview';dialog.className='mimi-overview';dialog.setAttribute('aria-labelledby','overview-title');document.body.append(entry,dialog);
 let connection='pending',previousFocus,envConfigured=Boolean(options.environmentConfigured ?? isOnboardingEnvironmentConfigured()),migrationOpen=false,migrationHandle=null,stopMotion=()=>{};
 const resolveCtx=()=>options.ctx || document.defaultView?.ui26?.ctx || globalThis.ui26?.ctx || null;
 function startOverviewMotion(){
  stopMotion();
  if(!dialog.open)return;
  const stops=[mountWelcomeParallax(dialog),mountScrollReveal(dialog)];
  stopMotion=()=>{for(const stop of stops){try{stop?.();}catch{}}};
 }
 function stopOverviewMotion(){stopMotion();stopMotion=()=>{};}
 function close(){stopOverviewMotion();migrationHandle?.dispose?.();migrationHandle=null;migrationOpen=false;save('mimi.overview.dismissed','1');if(dialog.open)dialog.close();root.inert=false;(previousFocus?.isConnected&&previousFocus!==document.body?previousFocus:entry).focus?.();}
 function ensureMigrationStylesheet(){
  if(!document.head||typeof document.createElement!=='function')return;
  if(document.head.querySelector?.('link[data-pmig-stylesheet]'))return;
  const link=document.createElement('link');link.rel='stylesheet';link.href='/web/features/personal_migration/migration.css';link.setAttribute?.('data-pmig-stylesheet','true');document.head.append?.(link);
 }
 function openMigration(){
  if(!envConfigured) return false;
  migrationOpen=true;
  if(!dialog.open) open();
  render();
  const host=dialog.querySelector('[data-overview-migration-host]');
  const migCtx=resolveCtx();
  if(host && migCtx && typeof migCtx.http==='function'){
   ensureMigrationStylesheet();
   migrationHandle?.dispose?.();
   migrationHandle=mountPersonalMigrationView(migCtx,host,{embedded:true,entrySource:'first_run_onboarding'});
  } else if(migCtx?.emit){
   migCtx.emit('personalization:open-migration',{expandMigration:true,entrySource:'first_run_onboarding'});
  }
  return true;
 }
 function setEnvironmentConfigured(configured=true){
  envConfigured=Boolean(configured);
  markOnboardingEnvironmentConfigured(envConfigured);
  render();
 }
 function open(){if(dialog.open)return;previousFocus=document.activeElement;root.inert=true;dialog.showModal();startOverviewMotion();}
 function render(){stopOverviewMotion();const t=copy[lang],n=lang==='en'?1:0;const techOpen=Boolean(dialog.querySelector('details')?.open);const appStore=isAppStoreChannel(document);document.documentElement.lang=n?'en':'zh-CN';entry.textContent=t.overview;
 const betaLine=appStore?'':`<p style="margin:0" data-overview-beta>${n?PRODUCT_NOTICES.beta.en:PRODUCT_NOTICES.beta.zh}</p>`;
 const migrateBtnHtml=envConfigured?`<button type="button" class="ghost overview-migrate" id="overview-migrate" data-open-migration data-post-setup-migration="true">${t.migrate}</button>`:'';
 const migrateNoteHtml=envConfigured?`<p class="overview-migrate-note" data-post-setup-migration-note>${t.migrateLead}</p>`:`<p class="overview-migrate-note" data-migration-gated="awaiting-model-env">${t.migrateGated}</p>`;
 const migrationHostHtml=envConfigured&&migrationOpen?`<div class="overview-migration-host" data-overview-migration-host></div>`:'';
 dialog.innerHTML=`<header><b>MIMI · ${t.overview}</b><div><button type="button" class="ghost" id="overview-language" aria-label="${n?'切换为中文':'Switch to English'}">${n?'中文':'English'}</button><button type="button" class="ghost" id="overview-close">${t.close}</button></div></header><div class="overview-content"><section class="overview-hero"><div><h1 id="overview-title">${t.title}</h1><p>${t.lead}</p><div class="overview-actions"><button type="button" class="primary" id="overview-enter">${t.enter} →</button>${migrateBtnHtml}</div>${migrateNoteHtml}${migrationHostHtml}</div>${MIMI_EMBLEM_SVG}</section><p class="ro">${t.scope}</p><p class="overview-connection" role="status">${t[connection]}</p><div class="overview-groups">${groups.map(g=>`<article data-motion-reveal><span class="overview-group-icon" aria-hidden="true">${renderIconHTML({id:g[1],category:g[1],name:g[2][n]},{size:28})}</span><h2>${g[2][n]}</h2><p>${g[3][n]}</p><small>${g[4][n]}</small></article>`).join('')}</div><h2>${t.how}</h2><ol class="overview-flow">${(n?['Describe the goal and attach material.','Connect the tools and accounts you choose.','Review steps and approve important actions.','Inspect sources, artifacts, and final results.']:['提出目标，带上相关资料。','按需连接你的账号与常用工具。','执行过程中清晰查看进展，关键操作先经你确认。','直接核对来源、生成产物与最终结果。']).map(s=>`<li>${s}</li>`).join('')}</ol><section class="overview-notices" aria-label="${n?'Product notices':'使用说明'}">${betaLine}<p style="margin:0">${t.privacy}</p><p style="margin:0" data-overview-ai-disclaimer>${n?PRODUCT_NOTICES.aiDisclaimer.en:PRODUCT_NOTICES.aiDisclaimer.zh}</p></section><details${techOpen?' open':''}><summary>${t.detailsTitle}</summary><p>${t.detailsBody}</p><p>${t.privacy}</p></details></div>`;
 dialog.querySelector('#overview-close').onclick=close;dialog.querySelector('#overview-enter').onclick=close;const migBtn=dialog.querySelector('#overview-migrate');if(migBtn)migBtn.onclick=openMigration;dialog.querySelector('#overview-language').onclick=()=>{lang=n?'zh':'en';save('mimi.language',lang);render();document.dispatchEvent(new Event('mimi:language'));dialog.querySelector('#overview-language').focus?.();};startOverviewMotion();}
 const onEnvReady=()=>setEnvironmentConfigured(true);
 document.addEventListener?.('mimi:onboarding-env-configured',onEnvReady);
 entry.onclick=open;dialog.addEventListener('close',()=>{if(!dialog.open){stopOverviewMotion();root.inert=false;}});dialog.addEventListener('cancel',e=>{e.preventDefault();close();});render();markFirstLaunchIntro(dialog.querySelector?.('.overview-hero'),document);if(read('mimi.overview.dismissed')!=='1')open();
 return {status(value){connection=value;const statusEl=dialog.querySelector('.overview-connection');if(statusEl){statusEl.textContent=copy[lang][connection]??String(value);return;}const focused=dialog.querySelector(':focus')?.id;render();if(focused)dialog.querySelector('#'+focused)?.focus?.();},setEnvironmentConfigured,isEnvironmentConfigured:()=>envConfigured,openMigration,getMigrationHandle:()=>migrationHandle,dispose(){stopOverviewMotion();document.removeEventListener?.('mimi:onboarding-env-configured',onEnvReady);migrationHandle?.dispose?.();migrationHandle=null;if(dialog.open)dialog.close();root.inert=false;dialog.remove();entry.remove();}};
}
