import { createThreadScroll } from '../shared/ui/thread-scroll.js';
import { scrollMotion, watchMotion, mountLoopMotion } from '../shared/ui/motion.js';
import { shellText, isMigrationHintDismissed, dismissMigrationHint } from './overview.js';
import { mountMascotMotion } from './mascot-motion.js';
import { renderIconHTML } from '../shared/icons/resolve.js';
import { renderFileTypeIconHTML } from '../shared/icons/filetype.js';
import { sanitizeUserText } from '../shared/i18n.js';
import { laneOf as sharedLaneOf, taskStateMeta as sharedTaskStateMeta } from '../shared/workshop/tasks.js';
import { FIRST_RELEASE_ASR_DEFERRED } from '../features/asr/feature.js';
import { renderWanziAvatarHTML, normalizeWanziSpec, resolveWanziExpression, syncWanziActivityTransitions } from '../shared/avatar/wanzi.js';
import { mountMimiResourceHost, getMimiResourceController } from '../shared/dsh_resources/mimi-router.js';
import { renderAppleMapRightPanelHTML } from '../shared/genui/templates/apple-maps-client.js';
export { FIRST_RELEASE_ASR_DEFERRED };
// Fixed research-agent-v2 6f53951dc4fe13293dab06bc362a692050f548e8.
// Track 5 UF/IC convergence: geometric Mimi emblem + 4-layer keyed sidebar, zero dango assets.
export function mountPrototype(ctx){
const ROLE_ICONS={a1:'i-nav-find',a2:'i-nav-lib',a3:'i-nav-maint',fin:'i-dept-fin',research:'i-dept-research',build:'i-nav-tasks',law:'i-dept-law',sec:'i-dept-sec'};
const squircle=(x,y,w,h,r)=>{ const a=Math.min(r*1.5,w/2,h/2), c=a*.36, X=x+w, Y=y+h, n=v=>+v.toFixed(1); return `M${n(x+a)} ${n(y)}H${n(X-a)}C${n(X-c)} ${n(y)} ${n(X)} ${n(y+c)} ${n(X)} ${n(y+a)}V${n(Y-a)}C${n(X)} ${n(Y-c)} ${n(X-c)} ${n(Y)} ${n(X-a)} ${n(Y)}H${n(x+a)}C${n(x+c)} ${n(Y)} ${n(x)} ${n(Y-c)} ${n(x)} ${n(Y-a)}V${n(y+a)}C${n(x)} ${n(y+c)} ${n(x+c)} ${n(y)} ${n(x+a)} ${n(y)}Z` };
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
document.body.insertAdjacentHTML('afterbegin',`<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs><symbol id="i-menu" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="3.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M9.2 4.5v15" fill="none" stroke="currentColor" stroke-width="1.2"/></symbol><symbol id="i-sidebar" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="3.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M9.2 4.5v15" fill="none" stroke="currentColor" stroke-width="1.2"/></symbol><symbol id="i-sidebar-right" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="3.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M14.8 4.5v15" fill="none" stroke="currentColor" stroke-width="1.2"/></symbol><symbol id="i-panel" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="3.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M14.8 4.5v15" fill="none" stroke="currentColor" stroke-width="1.2"/></symbol><symbol id="i-new" viewBox="0 0 24 24"><path d="M12 4.5H6.8A2.3 2.3 0 0 0 4.5 6.8v10.4a2.3 2.3 0 0 0 2.3 2.3h10.4a2.3 2.3 0 0 0 2.3-2.3V12" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/><path d="M18.4 4.1a1.9 1.9 0 0 1 2.7 2.7l-7.9 7.9-3.4.8.8-3.4 7.8-8Z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></symbol><symbol id="i-plus" viewBox="0 0 24 24"><path d="M12 5.5v13M5.5 12h13" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></symbol><symbol id="i-close" viewBox="0 0 24 24"><path d="M6.5 6.5l11 11M17.5 6.5l-11 11" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></symbol><symbol id="i-back" viewBox="0 0 24 24"><path d="M14.5 6.5L9 12l5.5 5.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></symbol><symbol id="i-dots" viewBox="0 0 24 24"><circle cx="6.5" cy="12" r="1.05" fill="currentColor"/><circle cx="12" cy="12" r="1.05" fill="currentColor"/><circle cx="17.5" cy="12" r="1.05" fill="currentColor"/></symbol><symbol id="i-search" viewBox="0 0 24 24"><circle cx="10.75" cy="10.75" r="6.25" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M15.4 15.4L19.5 19.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></symbol><symbol id="i-gear" viewBox="0 0 24 24"><circle cx="12" cy="12" r="2.8" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M19.4 15a1.5 1.5 0 0 0 .3 1.65l.05.05a1.8 1.8 0 0 1-2.55 2.55l-.05-.05a1.5 1.5 0 0 0-1.65-.3 1.5 1.5 0 0 0-.9 1.38V20.4a1.8 1.8 0 0 1-3.6 0v-.08a1.5 1.5 0 0 0-.98-1.38 1.5 1.5 0 0 0-1.65.3l-.05.05a1.8 1.8 0 1 1-2.55-2.55l.05-.05a1.5 1.5 0 0 0 .3-1.65 1.5 1.5 0 0 0-1.38-.9H3.6a1.8 1.8 0 0 1 0-3.6h.08a1.5 1.5 0 0 0 1.38-.98 1.5 1.5 0 0 0-.3-1.65l-.05-.05a1.8 1.8 0 1 1 2.55-2.55l.05.05a1.5 1.5 0 0 0 1.65.3h.07a1.5 1.5 0 0 0 .91-1.38V3.6a1.8 1.8 0 0 1 3.6 0v.08a1.5 1.5 0 0 0 .9 1.38 1.5 1.5 0 0 0 1.65-.3l.05-.05a1.8 1.8 0 1 1 2.55 2.55l-.05.05a1.5 1.5 0 0 0-.3 1.65v.07a1.5 1.5 0 0 0 1.38.91h.08a1.8 1.8 0 0 1 0 3.6h-.08a1.5 1.5 0 0 0-1.38.9Z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></symbol><symbol id="i-grid" viewBox="0 0 24 24"><rect x="4.2" y="4.2" width="6.4" height="6.4" rx="2" fill="none" stroke="currentColor" stroke-width="1.2"/><rect x="13.4" y="4.2" width="6.4" height="6.4" rx="2" fill="none" stroke="currentColor" stroke-width="1.2"/><rect x="4.2" y="13.4" width="6.4" height="6.4" rx="2" fill="none" stroke="currentColor" stroke-width="1.2"/><rect x="13.4" y="13.4" width="6.4" height="6.4" rx="2" fill="none" stroke="currentColor" stroke-width="1.2"/></symbol><symbol id="i-file" viewBox="0 0 24 24"><path d="M14 3.5H7.5A2.5 2.5 0 0 0 5 6v12a2.5 2.5 0 0 0 2.5 2.5h9A2.5 2.5 0 0 0 19 18V8.5L14 3.5Z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/><path d="M14 3.5V8.5H19" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></symbol><symbol id="i-image" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="3" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="9" cy="9.5" r="1.4" fill="currentColor"/><path d="M4.5 16.5 9.2 12l3.4 3.2 2.6-2.5L19.5 16.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></symbol><symbol id="i-send" viewBox="0 0 24 24"><g transform="translate(12 12) scale(1.08) translate(-12.75 -11.25)" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"><path d="M19.469 2.173 A1.85 1.85 0 0 1 21.827 4.531 L16.633 19.347 A1.6 1.6 0 0 1 13.662 19.468 L11.334 14.238 A3.1 3.1 0 0 0 9.762 12.666 L4.532 10.338 A1.6 1.6 0 0 1 4.653 7.367 Z"/><path d="M21.390 2.610L10.694 13.306"/></g></symbol><symbol id="i-nav-today" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.6" fill="none" stroke="currentColor" stroke-width="1.2"/><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" d="M12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6L18 18M18 6l-1.4 1.4M7.4 16.6L6 18"/></symbol><symbol id="i-nav-tasks" viewBox="0 0 24 24"><path d="M12 4.2 4 8.4l8 4.2 8-4.2-8-4.2Z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M4 12.2l8 4.2 8-4.2M4 16l8 4.2 8-4.2" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></symbol><symbol id="i-nav-tasks-active" viewBox="0 0 24 24"><path d="M12 4.2 4 8.4l8 4.2 8-4.2-8-4.2Z" fill="currentColor" fill-opacity="0.14" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M4 12.2l8 4.2 8-4.2M4 16l8 4.2 8-4.2" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></symbol><symbol id="i-nav-find" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.2"/><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round" d="M15.1 8.9l-1.8 4.4-4.4 1.8 1.8-4.4z"/></symbol><symbol id="i-nav-lib" viewBox="0 0 24 24"><path d="M4 8a2 2 0 0 1 2-2h3.6l1.7 1.8H18a2 2 0 0 1 2 2v7.7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8Z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></symbol><symbol id="i-nav-chat" viewBox="0 0 24 24"><path d="M12 4.2c4.4 0 7.8 3 7.8 6.9s-3.4 6.9-7.8 6.9c-1.1 0-2.2-.2-3.2-.6l-3.4 1.2.9-3A6.5 6.5 0 0 1 4.2 11.1c0-3.9 3.4-6.9 7.8-6.9Z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></symbol><symbol id="i-nav-chat-active" viewBox="0 0 24 24"><path d="M12 4.2c4.4 0 7.8 3 7.8 6.9s-3.4 6.9-7.8 6.9c-1.1 0-2.2-.2-3.2-.6l-3.4 1.2.9-3A6.5 6.5 0 0 1 4.2 11.1c0-3.9 3.4-6.9 7.8-6.9Z" fill="currentColor" fill-opacity="0.14" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></symbol><symbol id="i-nav-group" viewBox="0 0 24 24"><circle cx="9.2" cy="8.6" r="2.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" d="M4.5 18c0-2.4 2.1-4 4.7-4s4.7 1.6 4.7 4"/><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" d="M15 6.8a2.2 2.2 0 010 4.2M16.1 14.2c1.9.4 3.4 1.7 3.4 3.8"/></symbol><symbol id="i-nav-maint" viewBox="0 0 24 24"><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" d="M4.5 7.5h15M4.5 12h15M4.5 16.5h15"/><circle cx="9" cy="7.5" r="1.9" fill="var(--page)" stroke="currentColor" stroke-width="1.2"/><circle cx="15.2" cy="12" r="1.9" fill="var(--page)" stroke="currentColor" stroke-width="1.2"/><circle cx="10.4" cy="16.5" r="1.9" fill="var(--page)" stroke="currentColor" stroke-width="1.2"/></symbol><symbol id="i-dept-fin" viewBox="0 0 24 24"><rect x="4" y="5.5" width="16" height="13" rx="3" fill="none" stroke="currentColor" stroke-width="1.2"/><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" d="M4 9.8h16M7.6 14.3h4.4M14.8 14.3h1.6"/></symbol><symbol id="i-dept-law" viewBox="0 0 24 24"><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" d="M12 4.5v14.8M8.5 19.3h7M5.5 7.8h13M7.5 7.8L5 13.2a2.6 2.6 0 005 0L7.5 7.8zM16.5 7.8L14 13.2a2.6 2.6 0 005 0L16.5 7.8z"/></symbol><symbol id="i-dept-sec" viewBox="0 0 24 24"><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" d="M12 3.8l6.5 2.5v5.1c0 4.3-2.8 7.5-6.5 8.9-3.7-1.4-6.5-4.6-6.5-8.9V6.3zM9.4 12l1.9 1.9 3.7-3.8"/></symbol><symbol id="i-dept-research" viewBox="0 0 24 24"><circle cx="10.75" cy="10.75" r="6.25" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M15.4 15.4L19.5 19.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></symbol><symbol id="i-spark" viewBox="0 0 24 24"><path d="M12 3.5l1.7 4.8L18.5 10l-4.8 1.7L12 16.5l-1.7-4.8L5.5 10l4.8-1.7L12 3.5z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></symbol><symbol id="i-globe" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.25" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M4 12h16M12 3.75c2.4 2.3 3.6 5.1 3.6 8.25S14.4 17.95 12 20.25C9.6 17.95 8.4 15.15 8.4 12S9.6 6.05 12 3.75Z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></symbol><symbol id="i-at" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.8" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M15.8 8.2V13a2.4 2.4 0 0 0 4.8 0v-1a8.6 8.6 0 1 0-3.1 6.6" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></symbol><radialGradient id="pl-halo" cx="50%" cy="50%" r="50%"><stop offset="0" stop-color="currentColor" stop-opacity=".22"/><stop offset=".65" stop-color="currentColor" stop-opacity=".06"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/></radialGradient><radialGradient id="pl-shade" cx="32%" cy="28%" r="72%"><stop offset="0" stop-color="#FFFFFF" stop-opacity=".46"/><stop offset=".45" stop-color="#FFFFFF" stop-opacity="0"/><stop offset="1" stop-color="#000000" stop-opacity=".36"/></radialGradient></defs></svg>`);
{
 const svgs=[...(document.body?.querySelectorAll?.('svg')||[])];
 const injectedDefs=svgs[0]?.querySelector?.('defs');
 const staticDefs=svgs[1]?.querySelector?.('defs');
 if(injectedDefs&&staticDefs){
  [...(injectedDefs.querySelectorAll?.('symbol[id]')||[])].forEach(sym=>{
   const prev=staticDefs.querySelector?.(`#${sym.id}`);
   if(prev){ prev.setAttribute('viewBox',sym.getAttribute('viewBox')||'0 0 24 24'); prev.innerHTML=sym.innerHTML; sym.remove(); }
  });
 }
 document.querySelectorAll('svg use').forEach(u=>{ const h=u.getAttribute('href'); if(h&&h.startsWith('#i-')){ u.setAttribute('href',''); u.setAttribute('href',h); } });
}
document.querySelectorAll('#pbtn svg use, .solo.r svg use').forEach(u=>u.setAttribute('href','#i-sidebar-right'));
const esc=t=>String(t).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// Explicit copy bindings separate fixed phrasing from names and registry content.
const L=(zh,en)=>`<span data-shell-copy data-zh="${esc(zh)}" data-en="${esc(en)}">${esc(document.documentElement.lang.startsWith('en')?en:zh)}</span>`;
const A=(zh,en)=>`data-shell-aria-zh="${esc(zh)}" data-shell-aria-en="${esc(en)}" aria-label="${esc(document.documentElement.lang.startsWith('en')?en:zh)}"`;
const ic=(id,c='ico')=>`<svg class="${c}"><use href="#i-${id}"/></svg>`;
const MIMI_INK_PATH='M287.10 836.94C273.41 835.17 259.78 831.07 246.98 825.14C234.19 819.21 222.26 811.47 211.64 802.38C201.02 793.30 191.72 782.88 183.71 771.58C175.71 760.28 168.99 748.12 163.30 735.45C157.60 722.78 152.91 709.62 149.01 696.17C145.11 682.72 142.00 668.97 139.60 655.04C137.20 641.11 135.54 626.99 134.58 612.87C133.63 598.74 133.39 584.63 133.65 570.70C133.92 556.78 134.67 543.05 135.52 529.45C136.37 515.86 137.28 502.38 138.14 488.69C139.00 475.00 139.79 461.06 141.15 446.80C142.52 432.55 144.51 417.95 148.28 403.79C152.06 389.63 157.72 375.94 165.82 364.32C173.93 352.71 184.50 343.24 196.54 337.52C208.59 331.79 222.01 329.86 234.59 332.20C247.18 334.54 258.81 341.14 267.69 350.91C276.56 360.68 282.65 373.54 285.84 387.52C289.03 401.51 289.41 416.52 288.26 431.05C287.12 445.59 284.54 459.61 281.89 473.02C279.25 486.42 276.54 499.28 274.44 512.48C272.33 525.68 270.79 539.33 270.12 553.91C269.45 568.49 269.65 584.02 271.21 599.43C272.78 614.85 275.75 630.06 280.56 642.82C285.36 655.58 292.03 665.78 300.35 671.68C308.66 677.59 318.59 679.15 329.34 676.58C340.10 674.00 351.63 667.35 363.33 658.61C375.03 649.87 386.90 639.15 398.90 628.94C410.90 618.74 423.07 609.11 435.54 601.89C448.01 594.66 460.81 589.85 473.75 588.21C486.69 586.57 499.74 588.11 512.53 592.51C525.33 596.91 537.84 604.18 549.96 612.87C562.08 621.56 573.83 631.61 585.37 640.68C596.91 649.74 608.28 657.71 619.63 662.40C630.98 667.09 642.31 668.41 653.74 665.92C665.16 663.43 676.67 657.13 688.57 648.91C700.46 640.70 712.79 630.71 725.85 622.08C738.90 613.45 752.74 606.32 766.80 603.03C780.87 599.73 795.15 600.31 807.86 604.88C820.57 609.44 831.61 617.92 838.94 628.49C846.27 639.06 849.80 651.60 848.91 663.93C848.02 676.26 842.73 688.31 834.38 698.94C826.03 709.57 814.74 718.81 802.55 726.92C790.36 735.03 777.36 742.10 764.70 748.94C752.03 755.79 739.66 762.48 727.45 769.24C715.24 775.99 703.12 782.80 690.60 788.75C678.08 794.69 665.14 799.70 651.85 802.35C638.55 805.00 624.93 805.21 611.47 802.44C598.00 799.67 584.72 793.90 571.88 786.36C559.05 778.83 546.65 769.62 534.58 761.28C522.51 752.95 510.75 745.63 499.16 741.56C487.56 737.50 476.14 736.77 464.91 739.80C453.67 742.83 442.66 749.57 431.78 758.46C420.90 767.35 410.17 778.28 399.21 788.88C388.25 799.48 377.03 809.67 365.17 817.72C353.31 825.77 340.79 831.68 327.65 834.90C314.52 838.13 300.80 838.71 287.10 836.94Z';
const MIMI_DOT_PATH='M796.13 406.41C787.86 405.59 779.69 403.40 772.16 399.97C764.64 396.54 757.78 391.87 751.92 386.24C746.05 380.62 741.20 374.06 737.23 366.95C733.26 359.85 730.15 352.23 727.51 344.41C724.87 336.59 722.66 328.58 720.73 320.52C718.79 312.46 717.14 304.33 716.08 296.17C715.03 288.01 714.62 279.81 715.34 271.73C716.06 263.65 717.94 255.68 721.14 248.18C724.34 240.69 728.86 233.67 734.45 227.54C740.04 221.41 746.68 216.18 753.94 212.15C761.21 208.12 769.09 205.30 777.15 203.82C785.22 202.35 793.48 202.22 801.55 203.39C809.61 204.55 817.49 207.01 824.88 210.55C832.27 214.09 839.17 218.70 845.42 224.08C851.67 229.45 857.28 235.60 862.16 242.24C867.05 248.88 871.22 256.03 874.63 263.50C878.04 270.97 880.69 278.77 882.51 286.76C884.34 294.75 885.34 302.93 885.46 311.14C885.59 319.35 884.84 327.60 883.16 335.67C881.49 343.74 878.88 351.63 875.34 359.07C871.79 366.51 867.29 373.49 861.92 379.69C856.54 385.88 850.29 391.27 843.35 395.55C836.41 399.83 828.78 403.00 820.78 404.85C812.78 406.70 804.41 407.24 796.13 406.41Z';
const mimiEmblem=(w=28,h=28)=>`<svg class="av mimi-emblem" style="width:${w}px;height:${h}px" viewBox="125 198 770 642" aria-hidden="true"><path class="mimi-ink" fill="currentColor" d="${MIMI_INK_PATH}"/><path class="mimi-dot" fill="#3757FF" d="${MIMI_DOT_PATH}"/></svg>`;
const dango=(_f,w=28,h=28)=>mimiEmblem(w,h);
const mimiMark=(_f,w=28,h=28)=>mimiEmblem(w,h);
let cid=0;
function planetSys(size,busy,label,cls,nodes){
 const n1=nodes[0]||`<circle class="p-planet" r="3.4"/><circle class="p-pshade" r="3.4" fill="url(#pl-shade)"/>`;
 const n2=nodes[1]?`<g transform="translate(-19 0)"><g class="p-counter2"><g transform="scale(1 2.639)">${nodes[1]}</g></g></g>`:'';
 const n3=nodes[2]?`<g transform="translate(-24 0)"><g class="p-counter1"><g transform="scale(1 2.525)">${nodes[2]}</g></g></g>`:'';
 return `<svg class="conductor p-sys${cls?' '+cls:''}" data-busy="${!!busy}" width="${size}" height="${size}" viewBox="0 0 64 64" role="img" aria-label="${esc(label)}">
  <circle class="p-halo" cx="32" cy="32" r="24" fill="url(#pl-halo)"/>
  <g transform="translate(32 32) rotate(-24)"><path class="p-ring p-ring-back" d="M-24 0A24 9.5 0 0 1 24 0"/></g>
  <g transform="translate(32 32) rotate(32)"><path class="p-ring p-ring-back p-ring-2" d="M-19 0A19 7.2 0 0 1 19 0"/></g>
  <circle class="p-star" cx="32" cy="32" r="8.2"/>
  <circle class="p-shade" cx="32" cy="32" r="8.2" fill="url(#pl-shade)"/>
  <circle class="p-glint" cx="29.4" cy="29.2" r="2.1"/>
  <g transform="translate(32 32) rotate(-24)"><path class="p-ring p-ring-front" d="M-24 0A24 9.5 0 0 0 24 0"/></g>
  <g transform="translate(32 32) rotate(32)"><path class="p-ring p-ring-front p-ring-2" d="M-19 0A19 7.2 0 0 0 19 0"/></g>
  <g class="p-plane" transform="translate(32 32) rotate(-24) scale(1 0.396)"><g class="orbit p-orb1"><g transform="translate(24 0)"><g class="p-counter1"><g transform="scale(1 2.525)">${n1}</g></g></g>${n3}</g></g>
  ${n2?`<g class="p-plane" transform="translate(32 32) rotate(32) scale(1 0.379)"><g class="orbit p-orb2">${n2}</g></g>`:''}
 </svg>`;
}
function conductor(size,busy){
 return planetSys(size,busy,'总控','', [
  `<circle class="p-planet p-primary" r="3.4"/><circle class="p-pshade" r="3.4" fill="url(#pl-shade)"/>`,
  `<circle class="p-planet p-moon" r="2.5"/><circle class="p-pshade" r="2.5" fill="url(#pl-shade)"/>`
 ]);
}
function crew(g,size){
 const ws=g.members.map(bot).filter(b=>b.kind==='w').slice(0,3);
 const busy=ws.some(w=>w.st==='busy');
 const mk=b=>`<circle class="p-planet c-node" data-st="${b.st}" r="3.2"/><circle class="p-pshade" r="3.2" fill="url(#pl-shade)"/>`;
 return planetSys(size,busy,g.name,'crew',ws.map(mk));
}
const isSmall=()=>matchMedia('(max-width:760px)').matches;
const isWide=()=>matchMedia('(min-width:1181px)').matches||(typeof innerWidth==='number'&&innerWidth>=1181&&!matchMedia('(max-width:1180px)').matches);
const isWorkshopWorkspace=()=>{
 if(document.documentElement?.dataset?.mimiWorkspace==='workshop'||document.documentElement?.dataset?.workspace==='workshop')return true;
 try{return new URLSearchParams(globalThis.location?.search||'').get('workspace')==='workshop';}catch{return false;}
};
const isUnifiedDesktopWorkspace=()=>document.documentElement?.dataset?.mimiWorkspace==='unified'||document.documentElement?.dataset?.mimiShell==='desktop'||globalThis.__mimiHost?.platform==='macos-wkwebview'||globalThis.__mimiHost?.platform==='mimi-desktop-tauri';
let capabilityCenterOpen=false;
if(isWorkshopWorkspace()){
 document.documentElement.dataset.mimiWorkspace='workshop';
 document.documentElement.dataset.workspace='workshop';
}else if(isUnifiedDesktopWorkspace()&&!document.documentElement?.dataset?.mimiWorkspace){
 document.documentElement.dataset.mimiWorkspace='unified';
}
const ST={ok:'var(--ok)',busy:'var(--busy)',rest:'var(--rest)',bad:'var(--bad)'};

/* ================= 数据（示例） ================= */
const BOTS=[
 {id:'mimi',kind:'mimi',face:'idle',name:'秘秘',act:'在',t:'刚刚',st:'ok'},
 {id:'c0',kind:'cond',name:'总控',via:'cc',model:'Opus 5.5',act:'派了 3 包，1 包在验收',t:'刚刚',st:'busy'},
 {id:'a1',kind:'mimi',face:'searching',name:'秘秘 · 刷站',act:'在看今天的第 12 个视频',t:'02:14',st:'busy'},
 {id:'a2',kind:'mimi',face:'listening',name:'秘秘 · 文献',act:'Zotero 里新进 2 篇',t:'08:40',st:'ok'},
 {id:'a3',kind:'mimi',face:'writing',name:'秘秘 · 维修',act:'一切正常',t:'09:12',st:'rest'},
 {id:'w1',kind:'w',name:'Sol',via:'codex',model:'gpt-6.1-sol high',act:'R6 修复写完了，等总控收结果',t:'09:31',st:'ok'},
 {id:'w2',kind:'w',name:'验收',via:'cc',model:'haiku',act:'正在跑 acc/V2 的只读验收',t:'09:28',st:'busy'},
 {id:'w3',kind:'w',name:'Luna',via:'codex',model:'gpt-6-luna',act:'看门狗：没有异常，不出声',t:'昨天',st:'rest'},
 {id:'w4',kind:'w',name:'agy',via:'agy',model:'gemini flash',act:'转写完 2 段讲座',t:'08:02',st:'ok'},
 {id:'audit',kind:'seat',ico:'audit',name:'督工',model:'chatgpt-web xhigh',act:'提了 2 条疑点',t:'09:40',st:'busy'},
 {id:'fin',kind:'seat',ico:'fin',name:'财务',model:'deepseek',act:'10 月订阅费对完账',t:'昨天',st:'rest'},
 {id:'law',kind:'seat',ico:'law',name:'法务',model:'opus',act:'30 天没被叫过',t:'09-21',st:'rest'},
 {id:'sec',kind:'seat',ico:'sec',name:'网安',model:'gpt-6.1-sol',act:'检查本地配置与权限边界',t:'08:50',st:'ok'},
 {id:'research',kind:'seat',ico:'research',name:'调研',model:'gemini pro',act:'Grok Bot 拆解报告写完',t:'昨天',st:'ok'}];
const SEAT_REPLY={mimi:'好，我来办，有结果告诉你。',audit:'收到。我只看证据、只报疑点，不改代码。',fin:'收到。我只读账单 PDF，不动钱。',law:'收到。先发我合同原文，我标出要你决定的条款。',sec:'收到。我先列暴露面，涉及改配置的会先问你。',research:'收到。英文一手资料优先，中文二手只当线索。'};
const GROUPS=[{id:'g1',name:'任务',members:['mimi','c0','w1','w2','w3','w4'],act:'R6 在验收',t:'09:42'},{id:'g2',name:'秘秘小组',members:['mimi','a1','a2','a3'],act:'今晚谷时继续刷',t:'08:05'}];
const STEPS=['派出','运行中','worker 完成','已收结果','已验收','已交付'];
const TASKS=[{id:'R6',name:'fix/R6 · 网关超时',owner:'w1',at:3,ts:['08:55','09:02','09:31','09:33'],arts:['diff.patch','test.log']},{id:'V2',name:'acc/V2 · 只读验收',owner:'w2',at:1,ts:['09:20','09:28']},{id:'MODEL',name:'vpn/MODEL · 订阅模型',owner:'w1',at:1,stuck:true,ts:['07:40','07:42'],why:'同一失败两轮没有新证据，总控已停了重试。'}];
let manageMembers=false, panelPrev=null, lastPanelSub=null;
const ROUTINES=[{id:'r1',name:'谷时刷 B 站',owner:'a1',when:'每天 12:00、18:00 起，最多 5 轮',on:true},{id:'r2',name:'早报',owner:'c0',when:'工作日 8:00',on:true},{id:'r3',name:'看门狗巡查',owner:'w3',when:'只在异常时触发',on:true},{id:'r4',name:'周日文献对账',owner:'a2',when:'每周日 21:00',on:false},{id:'r5',name:'夜间回归测试',owner:'w2',when:'每天 03:00',on:true}];
const RUNS=[
 {owner:'w1',ok:true,title:'R6 修复写完',sub:'3 个文件 · 测试 41 通过',t:'09:31',art:['diff.patch','test.log']},
 {owner:'w2',ok:false,title:'acc/V4 验收失败',sub:'回执缺 worker_id',t:'昨天',art:['report.md']},
 {owner:'w2',ok:true,title:'夜间回归测试',sub:'212 条通过',t:'03:00',art:['junit.xml']},
 {owner:'a1',ok:true,title:'谷时刷站',sub:'扫 50 条，细看 3 条',t:'02:14',art:['feed-1024.md']},
 {owner:'c0',ok:true,title:'早报',sub:'3 件事',t:'08:00',art:[]},
 {owner:'w4',ok:true,title:'讲座转写',sub:'2 段，共 64 分钟',t:'08:02',art:['lecture-1.srt','lecture-2.srt']},
 {owner:'w3',ok:true,title:'看门狗',sub:'链路完整，没有积压',t:'昨天',art:[]}];
const SPARK={w1:'ok ok bad ok ok ok ok ok ok ok ok ok',w2:'ok ok ok bad ok ok ok ok bad ok ok ok',a1:'ok ok ok ok ok ok ok ok ok ok ok ok',c0:'ok ok ok ok ok ok ok ok ok ok ok ok',w3:'ok ok ok ok ok ok ok ok ok ok ok ok',w4:'ok ok ok ok bad ok ok ok ok ok ok ok',a2:'ok ok ok ok ok ok ok ok ok ok ok ok',a3:'ok ok ok ok ok ok ok ok ok ok ok ok'};
const LOGS={w1:[['09:31','R6 写完，测试 41 通过，等总控收结果'],['09:02','读完网关超时的复现步骤'],['08:55','领到 fix/R6']],w2:[['09:28','开始 acc/V2 只读验收'],['03:00','夜间回归 212 条通过']],c0:[['09:30','派 验收 跑 R6'],['08:55','派 Sol 修 R6'],['08:00','发早报']],w3:[['昨天','链路完整，无积压，不触发']],w4:[['08:02','2 段讲座转写完成']],a1:[['02:14','扫 50 条，细看 3 条']],a2:[['08:40','Zotero 新进 2 篇']],a3:[['09:12','代理、VPS、额度正常']]};
const ARTS={'diff.patch':'--- a/gateway/client.py\n+++ b/gateway/client.py\n@@ -41,7 +41,7 @@\n-    timeout = 30\n+    timeout = 4\n     retries = 2','test.log':'collected 41 items\n\n41 passed in 6.21s','report.md':'# acc/V4\n\n结论：失败\n原因：回执缺 worker_id','junit.xml':'<testsuite tests="212" failures="0"/>','feed-1024.md':'1. 会淡忘的 AI 伙伴记忆\n2. 长上下文的缓存前缀怎么冻结\n3. 新公司法下的股东出资期限','lecture-1.srt':'1\n00:00:00,000 --> 00:00:04,000\n今天讲认缴出资期限……','lecture-2.srt':'1\n00:00:00,000 --> 00:00:03,500\n接着讲过渡期安排……'};
const POOLS=[{n:'Codex · Sol',v:62,note:'5 小时窗口，2:10 后重置'},{n:'agy · Gemini',v:85,note:'AI Pro 订阅，只走韩国出口'},{n:'DSH 免费池',v:18,note:'快见底了，粗筛会自动换池'},{n:'DeepSeek API',v:91,note:'按量计费，缓存命中 78%'}];
const PKGS=['assets-hub/UX','assets-hub/API','assets-hub/QA','fix/R6','fix/R7','fix/QMEM','fix/QAUTH','acc/V1','acc/V2','acc/V4','vpn/MODEL','vpn/RELEASE'];
const WSTATE={run:'运行中',wait:'等总控收结果',stuck:'卡住',done:'已完成'};
const FLAGS=[
 {id:'fl1',pkg:'fix/R7',worker:'Sol',kind:'疑似防御性施工',claim:'测试全绿，但超时问题没修：加了 6 处 try/except 把异常吞掉了。',ev:['diff 里新增 6 处 except Exception: pass','原复现脚本仍然超时，3 次里 3 次','新测试只断言「不抛异常」，不检查返回值'],st:null},
 {id:'fl2',pkg:'acc/V4',worker:'验收',kind:'疑似假验收',claim:'报告写「212 条通过」，这次实际只跑了 12 条，引用的是昨晚的日志。',ev:['report.md 引用 junit.xml 的时间是 03:00','本次运行日志只有 12 条 collected','验收清单第 4、5 项没有对应证据'],st:null}];
let openFlag=new Set();
const WORKERS=(()=>{ const out=[]; let n=0; const models=['gpt-6.1-sol high','haiku','gemini flash','gpt-6-luna'];
 PKGS.forEach((pk,pi)=>{ const k=6+((pi*7)%9); for(let i=0;i<k;i++){ n++; const r=(n*37)%100; const st=pk==='vpn/MODEL'&&i===0?'stuck':r<34?'run':r<38?'wait':'done';
  out.push({id:'wk'+n,pkg:pk,model:models[(n+pi)%4],st,what:st==='stuck'?'同一失败两轮没有新证据':st==='wait'?'写完了，等总控收结果':st==='run'?'在跑测试':'已交回结果',t:(8+(n%3))+':'+String((n*13)%60).padStart(2,'0')}) } });
 return out })();
let wFilter='all', wq='', openPkg=new Set();
const CUSTOM_AGENTS_STORAGE_KEY='mimi.custom_agents.v1';
function loadCustomAgents(){
 try{
  const storage=document.defaultView?.localStorage||globalThis.localStorage;
  const raw=storage?.getItem?.(CUSTOM_AGENTS_STORAGE_KEY);
  if(!raw) return [];
  const parsed=JSON.parse(raw);
  return Array.isArray(parsed)?parsed.filter(x=>x&&typeof x==='object'&&(x.id||x.name)):[];
 }catch{ return []; }
}
const bot=id=>{
 const legacy=BOTS.find(b=>b.id===id);
 if(legacy) return legacy;
 const custom=loadCustomAgents().find(a=>a.id===id);
 if(custom){
  const rawState=String(custom.state||custom.status||'idle').toLowerCase();
  const st=rawState==='running'||rawState==='thinking'?'busy':(rawState==='blocked'||rawState==='failed')?'bad':rawState==='done'?'ok':'rest';
  const wanziSpec=resolveWanziExpression(rawState,normalizeWanziSpec(custom.wanzi||custom.avatar_spec||custom.spec,custom.id||custom.name));
  return {id:custom.id,kind:'custom_agent',name:custom.name||custom.id,model:custom.model||'',act:custom.act||custom.summary||custom.role||(document.documentElement.lang.toLowerCase().startsWith('en')?'Ready':'待命'),st,wanziSpec};
 }
 const s=SEATS.find(x=>x.seat_id===id||x.id===id);
 // Display projection only: registry activation is neither runtime health nor authorization.
 return {id,seat_id:id,kind:'seat',name:s?.name||id,ico:'file',face:'idle',st:'rest',act:s?.purpose||'',t:''};
}, grp=id=>GROUPS.find(g=>g.id===id);
/* ---------- 秘秘（默认入口）：从秘秘面板并入 ---------- */
const MOOD={idle:['在','var(--ok)'],thinking:['在想','var(--busy)'],searching:['在找','var(--busy)'],listening:['在听','var(--busy)'],writing:['在写','var(--busy)'],waiting:['等你点头','var(--ink-2)'],found:['找到了','var(--busy)'],done:['好了','var(--ok)'],sleeping:['在休息','var(--rest)']};
let mood='idle', mimiOpen=false, attached=[], rated={};
const SIDES=[{id:'s2',name:'首尔行程怎么排',act:'酒店比好了',t:'7:40'},{id:'s1',name:'读博 · 方法课',act:'问卷信度那段我查好了',t:'昨天'},{id:'s3',name:'10 月订阅对账',act:'对完了',t:'昨天'}];
const isSide=id=>SIDES.some(x=>x.id===id), side=id=>SIDES.find(x=>x.id===id), isMimiView=()=>view==='mimi'||isSide(view);
const FEED=[
 {id:'f1',url:'https://www.bilibili.com/video/BV1ednc6jE3j',title:'会淡忘的 AI 伙伴记忆',time:'02:14',src:'B 站 · 5 分 47 秒',kind:'技术',unread:true,rate:null,summary:'UP 主把 AI 伙伴的记忆、心情、主动搭话做成了插件并开源。',points:['记忆有鲜活度，半衰期 30 天，只淡不删','同一件事只保留最新一条','心情走 context 注入，不破坏前缀缓存'],use:'跟秘秘现在的记忆写法可以直接对照。'},
 {id:'f2',title:'长上下文的缓存前缀怎么冻结',time:'01:40',src:'B 站 · 12 分',kind:'技术',unread:true,rate:null,summary:'讲系统提示为什么要分段冻结：记忆和身份在一个压缩周期内不变，缓存才能一直命中。',points:['每轮重渲染动态内容，整段缓存都会失效','记忆快照按压缩周期冻结'],use:'秘秘主模型走高缓存，可以照搬。'},
 {id:'f3',title:'新公司法下的股东出资期限',time:'00:52',src:'B 站 · 讲座 38 分',kind:'法律',unread:false,rate:null,summary:'讲座梳理了认缴出资期限的规定和过渡安排。具体条文以官方文本为准。',points:['有限公司认缴出资期限的上限','存量公司的过渡期安排'],use:'公司法方向的背景材料，建议对照条文原文再用。'}];
const TRACK=[{id:'t1',title:'导师会议',sub:'下周三 10:00',done:false},{id:'t2',title:'作业参考文献',sub:'周一截止',done:false},{id:'t3',title:'VPN 续费',sub:'11 月 2 日',done:false},{id:'t4',title:'Zotero 插件更新',sub:'已装好',done:true}];
const GOALS=[
 {id:'gl1',title:'Doxa closure 研究',sub:'本周补两篇田野文献',steps:[['确定研究问题',1],['文献综述框架',1],['补两篇田野文献',0],['访谈提纲初稿',0]]},
 {id:'gl2',title:'读博',sub:'周一交作业',steps:[['选课确认',1],['作业初稿',1],['补齐参考文献',0],['周一提交',0]]},
 {id:'gl3',title:'秘秘工作区',sub:'可交互原型',steps:[['定视觉方向',1],['可交互原型',1],['接真实数据',0],['手机推送实测',0]]}];
const CONNECT=[{id:'c1',name:'企业微信',desc:'秘秘的入口之一',on:true},{id:'c2',name:'Zotero',desc:'文献库，只读',on:true},{id:'c3',name:'B 站小号',desc:'刷站、收藏、关注',on:true},{id:'c4',name:'Gmail',desc:'学校邮件',on:false},{id:'c5',name:'日历',desc:'截止日和会议',on:false}];
const PREFS=[{id:'p1',name:'谷时自动刷站',desc:'12–14 点、18–9 点',on:true},{id:'p2',name:'收藏关注自动允许',desc:'评分过线时',on:true},{id:'p3',name:'主动提议',desc:'一天最多两条',on:false}];
const MEMORY=[{id:'m1',text:'润在读博，真实研究项目只有 Doxa closure',when:'09-14'},{id:'m2',text:'早报 8 点发，周末不发',when:'09-30'},{id:'m3',text:'飞书已冻结，走企业微信',when:'10-23'}];
const FONTS=[{id:'sys',name:'系统 · 苹方（默认）',css:'var(--f-sys)'},{id:'round',name:'圆润 · Nunito + 思源黑体',css:'var(--f-round)'},{id:'kai',name:'温和 · 霞鹜文楷',css:'var(--f-kai)'}]; let FONT='sys';
let showAllTrack=false, showAllGoals=false;
function setMood(m){ mood=m; if(isMimiView()) renderHead() }
function ring(g){ const n=g.steps.length, d=g.steps.filter(s=>s[1]).length, C=2*Math.PI*16, p=d/n, left=n-d;
 return `<svg class="ring" viewBox="0 0 40 40" role="img" aria-label="完成 ${d} / ${n}"><circle class="trk" cx="20" cy="20" r="16" fill="none" stroke-width="3.5"/>${p>0?`<circle class="val" cx="20" cy="20" r="16" fill="none" stroke="${p===1?'#24A56C':'var(--steel)'}" stroke-width="3.5" stroke-linecap="round" stroke-dasharray="${(C*p).toFixed(2)} ${C.toFixed(2)}" transform="rotate(-90 20 20)"/>`:''}${p===1?'<path d="M14.5 20.5l3.8 3.8 7.4-8" fill="none" stroke="#24A56C" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>':`<text x="20" y="24" text-anchor="middle">${left}</text>`}</svg>` }
function todayHTML(){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const date=new Intl.DateTimeFormat(en?'en':'zh-CN',{dateStyle:'full'}).format(new Date());
 if(!ctx.fixture) return `<div class="date">${esc(en?'Local date: ':'本机日期：')}${esc(date)}</div><p class="brief" role="status">${esc(en?'Today has not been loaded yet.':'今天的数据尚未读取。')}</p>`;
 const unread=FEED.filter(f=>f.unread).length, todo=TRACK.filter(t=>!t.done).length;
 const tracks=showAllTrack?TRACK:TRACK.slice(0,3), goals=showAllGoals?GOALS:GOALS.slice(0,2);
 return `<div class="date">${esc(date)}</div><p class="brief">${unread?`${unread} 条新内容`:'没有新内容'} · ${todo?`${todo} 件要盯`:'没有待办'}</p>`+
  `<div class="label"><span>昨夜刷到</span>${FEED.some(f=>f.unread)?`<button data-act="mark-read">全部已读</button>`:''}</div>`+
  (FEED.map(f=>`<button class="item" data-act="feed" data-id="${f.id}">${f.unread?'<i class="unread" aria-label="未读"></i>':'<i class="unread read"></i>'}<span class="t"><b>${esc(f.title)}</b><span>${esc(f.src)} · 昨夜 ${f.time}</span></span></button>`).join('')||'<p class="empty-line">都处理完了。</p>')+
  `<div class="label"><span>要盯着的</span></div>`+
  tracks.map(t=>`<button class="item ${t.done?'done':''}" data-act="track" data-id="${t.id}" role="checkbox" aria-checked="${t.done}"><span class="chk ${t.done?'on':''}" aria-hidden="true">${t.done?ic('check','ico s'):''}</span><span class="t"><b>${esc(t.title)}</b><span>${esc(t.sub)}</span></span></button>`).join('')+
  (TRACK.length>3?`<button class="linkish" data-act="more-track">${showAllTrack?'收起':`还有 ${TRACK.length-3} 件`}</button>`:'')+
  `<div class="label"><span>在推进的</span><button data-act="new-goal">新建</button></div>`+
  goals.map(g=>{ const left=g.steps.filter(s=>!s[1]).length; return `<button class="item" data-act="goal" data-id="${g.id}">${ring(g)}<span class="t"><b>${esc(g.title)}</b><span>${left?`还差 ${left} 步 · `:'已完成 · '}${esc(g.sub)}</span></span></button>` }).join('')+
  (GOALS.length>2?`<button class="linkish" data-act="more-goals">${showAllGoals?'收起':`还有 ${GOALS.length-2} 个`}</button>`:'');
}
const ensureDshResourcesStylesheet=()=>{
 if(document?.head&&typeof document.createElement==='function'&&!document.head.querySelector?.('[data-dsh-resources-css]')){
  const link=document.createElement('link');
  link.rel='stylesheet';
  link.setAttribute?.('data-dsh-resources-css','true');
  link.href='/web/shared/dsh_resources/dsh-resources.css';
  document.head.append?.(link);
 }
};
const ensureDshResourceController=()=>{
 const appEl=$('#app');
 if(!appEl||!$('#p-body'))return null;
 ensureDshResourcesStylesheet();
 return getMimiResourceController(ctx)||mountMimiResourceHost(ctx,{doc:document,root:appEl,sessionId:typeof view==='string'?view:null});
};
function mimiPanel(B){
 const k=panelSub||'';
 if(k.startsWith('feed:')){ const f=FEED.find(x=>x.id===k.slice(5)); if(!f){ $('#p-title').textContent=L('详情','Detail'); B.innerHTML='<p class="ro">暂无内容。</p>'; return } f.unread=false; $('#p-title').textContent=f.kind;
  B.innerHTML=`<div class="d-meta">${esc(f.src)} · ${L("昨夜","Last night")} ${f.time}</div><div class="d-title">${esc(f.title)}</div><p class="d-p">${esc(f.summary)}</p><div class="d-h">要点</div><ul class="d-list">${f.points.map((p,i)=>`<li><em>${i+1}</em><span>${esc(p)}</span></li>`).join('')}</ul><div class="d-h">对你有什么用</div><p class="d-p">${esc(f.use)}</p>${f.url?`<a class="src" href="${f.url}" target="_blank" rel="noopener">在 B 站打开原视频</a>`:''}<div class="t-foot three-foot"><button data-act="rate" data-id="${f.id}" data-v="up" aria-pressed="${f.rate==='up'}">有用</button><button data-act="rate" data-id="${f.id}" data-v="down" aria-pressed="${f.rate==='down'}">没用</button><button class="primary" data-act="share" data-id="${f.id}">发到对话</button></div>`; return }
 if(k.startsWith('goal:')){ const g=GOALS.find(x=>x.id===k.slice(5)); $('#p-title').textContent='在推进的'; const left=g.steps.filter(s=>!s[1]).length;
  B.innerHTML=`<div class="g-top">${ring(g)}<div><div class="d-title" style="margin:0">${esc(g.title)}</div><div class="d-meta" style="margin:2px 0 0">${left?'还差 '+left+' 步 · ':'都完成了 · '}${esc(g.sub)}</div></div></div><div class="d-h">步骤</div>${g.steps.map((st,i)=>`<button class="step ${st[1]?'on':''}" data-act="step" data-id="${g.id}" data-i="${i}" role="checkbox" aria-checked="${!!st[1]}"><span class="chk ${st[1]?'on':''}" aria-hidden="true">${st[1]?ic('check','ico s'):''}</span><span>${esc(st[0])}</span></button>`).join('')}<form class="addstep" data-goal="${g.id}"><label class="sr" for="step-in">加一步</label><input id="step-in" placeholder="加一步，回车确认"><button type="submit">加上</button></form><div class="t-foot three-foot"><button data-act="del-goal" data-id="${g.id}">删掉</button><button class="primary" data-act="push-goal" data-id="${g.id}">让秘秘推进</button></div>`; return }
 if(k==='new-goal'){ $('#p-title').textContent='新建';
  B.innerHTML=`<div class="d-title">想推进什么</div><div class="field"><label for="g-name">名字</label><input id="g-name" placeholder="比如：写完方法论一章"></div><div class="err" id="g-err"></div><div class="field"><label for="g-step">第一步</label><input id="g-step" placeholder="比如：列出要读的五篇"></div><div class="t-foot three-foot"><button data-act="sub-back">算了</button><button class="primary" data-act="save-goal">建好</button></div>`;
  setTimeout(()=>$('#g-name')?.focus(),200); return }
 $('#p-title').textContent='今天'; B.innerHTML=todayHTML() }
function settingsPanel(B){
 if(panelSub==='memory'){ $('#p-title').textContent='秘秘记得的事';
  B.innerHTML=`<p class="d-p" style="margin-top:6px">不对的就删掉，她以后不会再用。</p>${MEMORY.map(m=>`<div class="mem"><span class="t">${esc(m.text)}<small>${m.when} 记下</small></span><button class="ghost" data-act="del-mem" data-id="${m.id}" aria-label="删掉这条">${ic('close','ico s')}</button></div>`).join('')||'<p class="d-p">暂时没有。</p>'}<div class="t-foot"><button class="primary" data-act="add-mem">让秘秘记一条</button></div>`; return }
 $('#p-title').textContent='设置与连接';
 const legacyHtml=`<div class="d-h" style="margin-top:6px">连接</div>${CONNECT.map(c=>`<div class="opt"><span class="t"><b>${esc(c.name)}</b><span>${esc(c.desc)}</span></span><button class="mini ${c.on?'on':''}" data-act="connect" data-id="${c.id}">${c.on?'已连接':'连接'}</button></div>`).join('')}<div class="d-h">字体</div><div class="fonts">${FONTS.map(f=>`<button class="font-opt" data-act="font" data-id="${f.id}" aria-pressed="${FONT===f.id}" style="font-family:${f.css}"><b>${esc(f.name)}</b><span>秘秘在呢 Aa 123</span></button>`).join('')}</div><div class="d-h">秘秘的习惯</div>${PREFS.map(p=>`<div class="opt"><span class="t"><b>${esc(p.name)}</b>${p.desc?`<span>${esc(p.desc)}</span>`:''}</span><button class="switch" role="switch" data-act="pref" data-id="${p.id}" aria-checked="${p.on}" aria-label="${esc(p.name)}"></button></div>`).join('')}<div class="t-foot"><button data-act="memory">秘秘记得的事 · ${MEMORY.length}</button></div>`;
 const hasSettingsCenter=Array.isArray(ctx.hostFeatures)&&(ctx.hostFeatures.includes('providers_env')||ctx.hostFeatures.includes('settings_ia'));
 B.innerHTML=hasSettingsCenter?`<div class="d-h" hidden aria-hidden="true"></div><details class="sc-legacy-habits" data-sc-legacy-fallback><summary>${esc(document.documentElement.lang.startsWith('en')?'Legacy quick switches & memory':'更多基础偏好与记忆')}</summary>${legacyHtml}</details>`:legacyHtml;
 updateSettingsCopy() }
/* 宽屏与桌面后台可见性（B03）：有真实任务或显式打开详情时自动展示；空后台自动收起，不遮挡内联审批/告警 */
const manualBackstageByView=new Map();
function hasOpenInlineApprovalOrAlert(){
 const app=$('#app'), scope=app||document;
 if(scope.querySelector?.('#thread .approval-card:not([data-resolved]), #thread .decide'))return true;
 const guard=scope.querySelector?.('#thread .guard');
 if(guard&&!guard.querySelector?.('.after'))return true;
 return Boolean(document.querySelector?.('#workspace-recovery, #authority-stale, [role="alert"].authority-stale'));
}
function hasActiveBackstageTasks(){return Array.isArray(TASKS)&&TASKS.length>0;}
function applyCalm(){
 const app=$('#app'); if(!app) return;
 const A=app.classList, small=isSmall(), wide=isWide(), mimiView=isMimiView();
 const hasTasks=hasActiveBackstageTasks();
 const dshOpen=app.dataset?.dshResourceOpen==='true';
 const forcedConsole=isWorkshopWorkspace();
 const unifiedShell=isUnifiedDesktopWorkspace();
 const explicitOpen=dshOpen||Boolean(panelSub)||mimiOpen||(view==='org'&&Boolean(orgSel))||forcedConsole;
 const manual=manualBackstageByView.get(view);
 const blockedByApproval=hasOpenInlineApprovalOrAlert();
 if(!small){
  const isWorkshopView=view==='c0'||forcedConsole;
  const shouldShow=explicitOpen?(dshOpen||manual!=='collapsed'||Boolean(panelSub)||mimiOpen||forcedConsole):(isWorkshopView?manual!=='collapsed':manual==='expanded');
  const autoHidden=!shouldShow&&!explicitOpen&&manual!=='expanded'&&!isWorkshopView;
  app.dataset.desktopBackstageAutoHidden=autoHidden?'true':'false';
  app.dataset.backstageEmpty=autoHidden?'true':'false';
  app.dataset.desktopEmptyHome=String(mimiView&&!hasActiveThreadMessages());
  A.toggle('calm',wide&&mimiView&&!shouldShow);
  A.toggle('no-panel',!shouldShow);
  if(!wide&&blockedByApproval&&A.contains('today-open')&&!dshOpen) A.remove('today-open');
  if(!shouldShow&&!wide) A.remove('today-open');
 }else{
  delete app.dataset.desktopBackstageAutoHidden;
  delete app.dataset.desktopEmptyHome;
  A.toggle('calm',false);
 }
 A.toggle('slim-home',!ctx.fixture&&mimiView);
 const heroEl=$('#thread')?.querySelector?.(':scope > .hero');
 if(heroEl&&mimiView) heroEl.setAttribute('data-desktop-minimal-hero','true');
 syncPanelBtn();
 scheduleSyncShellState();
}
function showPanelWide(){
 if(!isWide()){ openPanel(); return; }
 manualBackstageByView.set(view,'expanded');
 if(isMimiView()&&!panelSub&&!isMimiVmOnlyRightRail()) mimiOpen=true;
 setLayout('no-panel',false);
 $('#app')?.classList?.remove('calm');
 openPanel();
 applyCalm();
}
function renderAttach(){ const el=$('#attach'); if(el) el.innerHTML=attached.map((a,i)=>`<span class="chip">${a.quote?ic('quote','ico s'):''}${esc(a.name)}<button type="button" data-act="unattach" data-i="${i}" aria-label="移除 ${esc(a.name)}">${ic('close','ico s')}</button></span>`).join(''); $('#comp')?.classList?.toggle('has-text',!!input?.value?.trim()||attached.length>0) }
let recT=0, recS=0;
function startRec(){ if(FIRST_RELEASE_ASR_DEFERRED){ $('#comp')?.classList?.remove('recording'); return {ok:false,status:'DEFERRED_BY_USER'}; } $('#comp').classList.add('recording'); setMood('listening'); recS=0; $('#rec-time').textContent='0:00'; recT=setInterval(()=>{ recS++; $('#rec-time').textContent='0:'+String(recS).padStart(2,'0'); if(recS>=30) stopRec() },1000) }
function stopRec(){ clearInterval(recT); recT=0; $('#comp')?.classList?.remove('recording'); setMood('idle'); if(FIRST_RELEASE_ASR_DEFERRED){ return {ok:false,status:'DEFERRED_BY_USER'}; } input.value='帮我看看今天有什么'; grow(); $('#comp').classList.add('has-text'); input.focus() }
let view=isWorkshopWorkspace()?'c0':'mimi', panelSub=null, q='', syncShellTimer=0, savedBackstageBeforeOverlay=null;
function closeSettingsOverlay(){
 const snap=savedBackstageBeforeOverlay;
 savedBackstageBeforeOverlay=null;
 if(snap){
  panelSub=snap.prevSub||null;
  mimiOpen=Boolean(snap.mimiOpen);
  if(snap.manual!=null) manualBackstageByView.set(view,snap.manual);
  else manualBackstageByView.delete(view);
  if(isWide()) setLayout('no-panel',Boolean(snap.noPanel));
  else if(snap.noPanel) closePanel();
 }else{
  panelSub=null;
  mimiOpen=false;
  if(!isSmall()){
   const keepWorkshopOpen=view==='c0'||isWorkshopWorkspace();
   if(isWide()) setLayout('no-panel',!keepWorkshopOpen);
   else if(!keepWorkshopOpen) closePanel();
  }
 }
 renderPanel();
 applyCalm();
 renderList();
 return true;
}
function closeOtherOverlays(except=''){
 if(except!=='menu'&&menu.classList.contains('open')) closeMenu();
 if(except!=='task_detail') closeTaskDetailModal();
 if(except!=='genui_expand') collapseExpandedGenui();
 if(except!=='settings'&&(panelSub==='settings'||panelSub==='memory')) closeSettingsOverlay();
 ctx.emit?.('overlay:close-others',{except});
}
const THREADS={};


/* ================= 组织（示例；正式数据来自 seats.yaml + 30 天运行日志） ================= */
const LAYERS={apex:'你',middle:'中间线',core:'干活的',techno:'定标准、做检查',support:'按需调用的部门'};
const SEATS=[
 {id:'run',name:'润',layer:'apex',parent:null},
 {id:'mimi',name:'秘秘',layer:'middle',parent:'run',purpose:'个人事务总入口，听懂你要什么再转给合适的岗位',model:'deepseek v4-flash',mem:'长期（Hermes 默认）',perm:[['读邮件、日历、Zotero','允许'],['替你发消息','要问你'],['花钱','不允许']],sum:'这个月主要在排早报、转刷站结果、帮你约会议。',go:'mimi'},
 {id:'c0',name:'总控',layer:'middle',parent:'run',purpose:'多 agent 并发派工、集成、验收收口和交付（特调过）',model:'Opus 5.5',mem:'长期（control-plane 共享状态）',perm:[['合并进 main','允许'],['部署','要问你'],['对外发消息','不允许']],sum:'这个月派了 12 包，交付 9 包，1 包卡住。',go:'c0'},
 {id:'a1',name:'刷站',layer:'core',parent:'mimi',purpose:'谷时刷 B 站/抖音，粗筛技术内容进早报',model:'gemini flash',mem:'长期（口味画像）',perm:[['收藏、关注','允许'],['评论、点赞、私信','不允许']],sum:'30 天扫了 1,400 条，细看 62 条，进早报 41 条。',go:'a1'},
 {id:'a2',name:'文献',layer:'core',parent:'mimi',purpose:'Zotero 新文献对账、导读',model:'deepseek',mem:'长期',perm:[['改 Zotero 条目','要问你']],sum:'新进 18 篇，导读 6 篇。',go:'a2'},
 {id:'a3',name:'维修',layer:'core',parent:'mimi',purpose:'代理、VPS、额度巡查',model:'deepseek',mem:'长期',perm:[['改 Clash 配置','要问你']],sum:'一切正常，修过 1 次 IPv6 出站。',go:'a3'},
 {id:'build',name:'施工',layer:'core',parent:'c0',temps:true,purpose:'按派工单写代码、跑测试，只在自己的分支里写',model:'gpt-6.1-sol 等',mem:'不留长期记忆，结论写回总控',perm:[['写自己的 worktree','允许'],['合并','不允许']],sum:'只以临时 worker 的形式存在。',go:'@workers'},
 {id:'w2',name:'验收',layer:'techno',parent:'c0',purpose:'只读验收',model:'haiku',mem:'不留长期记忆',perm:[['改代码','不允许']],sum:'30 天跑了 40 次验收，2 次不通过。',go:'w2'},
 {id:'audit',name:'督工',layer:'techno',parent:'c0',purpose:'查防御性施工和假验收，疑点直接推给你',model:'chatgpt-web xhigh',mem:'不留长期记忆',perm:[['改代码','不允许'],['疑点直接给你','允许']],sum:'30 天提了 5 条疑点，你打回 3 条。',go:'audit'},
 {id:'w3',name:'Luna',layer:'techno',parent:'c0',purpose:'流程看门狗，只在异常时触发',model:'gpt-6-luna',mem:'不留长期记忆',perm:[['改任何东西','不允许']],sum:'触发 6 次，都是完成队列积压。',go:'w3'},
 {id:'fin',name:'财务',layer:'support',parent:'run',via:['mimi'],purpose:'账单、报销、订阅费用对账',model:'deepseek',mem:'长期（只记结论）',perm:[['读账单 PDF','允许'],['花钱、交易','不允许']],sum:'对了 10 月订阅费，发现 1 个重复扣费。',go:'fin'},
 {id:'law',name:'法务',layer:'support',parent:'run',via:['mimi','c0'],purpose:'合同、条款、公司法/慈善法问题',model:'opus',mem:'长期',perm:[['替你签或发','不允许']],sum:'30 天没被叫过。',go:'law'},
 {id:'sec',name:'网安',layer:'support',parent:'run',via:['a3'],purpose:'密钥、权限、暴露面检查',model:'gpt-6.1-sol',mem:'长期',perm:[['改防火墙、密钥','要问你']],sum:'这个月多数是总控叫它查施工里的密钥和权限。',go:'sec'},
 {id:'research',name:'调研',layer:'support',parent:'run',via:['mimi','c0'],purpose:'英文信源优先的调研和拆解',model:'gemini pro',mem:'长期',perm:[['对外发帖','不允许']],sum:'写了 Grok Bot、Muse 两份拆解。',go:'research'}];
const CALLS=[['run','mimi',86],['run','c0',64],['mimi','a1',30],['mimi','a2',12],['mimi','a3',8],['c0','build',212],['c0','w2',40],['c0','audit',18],['c0','w3',6],['mimi','fin',4],['mimi','research',9],['c0','research',5],['c0','sec',14],['a3','sec',3],['mimi','w4',5]];
const PROPOSALS=[
 {id:'p1',seat:'sec',kind:'调整入口',text:'总控 30 天叫了网安 14 次，但正式结构里网安只由维修调用。建议把总控加进网安的调用方，并把网安拉进工坊。',st:null},
 {id:'p2',kind:'设新岗位',text:'临时任务「讲座转写」30 天出现 5 次，都是秘秘派给 agy。建议设成岗位「转写」，挂在秘秘下，以后直接 @转写。',st:null},
 {id:'p3',seat:'law',kind:'不用动',text:'法务 30 天没被叫过。它是按需调用的部门，低频正常，不建议撤。',st:null,info:true}];
let orgMode='formal', orgSel=null;
const seat=id=>SEATS.find(x=>x.id===id);
function seatMark(x,px=26){ if(x.id==='run') return youSvg(px+8); if(x.id==='c0') return conductor(px+14,false); if(x.id==='mimi') return mimiEmblem(px+10,px+10); if(ROLE_ICONS[x.id]) return `<svg class="ico dico" style="width:${px+4}px;height:${px+4}px"><use href="#${ROLE_ICONS[x.id]}"/></svg>`; const b=bot(x.id); if(b&&b.kind==='mimi') return mimiEmblem(px+8,px+8); const fixedIco={w2:'check',w3:'moon',zhuanxie:'file'}[x.id]||(b&&b.ico); if(fixedIco) return `<svg class="ico dico" style="width:${px+6}px;height:${px+6}px"><use href="#d-${fixedIco}"/></svg>`; const spec=resolveWanziExpression(String(x.status||'idle').toLowerCase()==='busy'?'running':'idle',normalizeWanziSpec(x.wanzi||x.avatar_spec,x.id||x.name||'seat')); return renderWanziAvatarHTML(spec,{size:px+14,assetBase:'/web/assets/wanzi',label:x.name||x.id||''}); }
function youSvg(px){ return `<svg viewBox="0 0 36 36" style="width:${px}px;height:${px}px"><circle cx="18" cy="18" r="18" fill="var(--mist-2)"/><circle cx="18" cy="14.6" r="6.2" fill="var(--ink-3)" opacity=".7"/><path d="M5.5 37c0-7.6 5.6-12.6 12.5-12.6S30.5 29.4 30.5 37z" fill="var(--ink-3)" opacity=".7"/></svg>` }
function tempsOf(id){ if(id==='build') return WORKERS.filter(w=>w.st==='run').length; if(id==='mimi') return 2; if(id==='research') return 1; return 0 }
function orgPos(){ const P={run:[340,290]}; const put=(id,ang,r)=>{ const a=ang*Math.PI/180; P[id]=[340+r*Math.cos(a),290+r*Math.sin(a)] };
 put('mimi',180,118); put('c0',0,118);
 const kids=(pid,center,spread)=>{ const ks=SEATS.filter(x=>x.parent===pid&&x.layer!=='support'); ks.forEach((k,i)=>put(k.id,center+(i-(ks.length-1)/2)*spread,236)) };
 kids('mimi',180,30); kids('c0',0,26);
 const sup=SEATS.filter(x=>x.layer==='support'); const top=sup.slice(0,Math.ceil(sup.length/2)), bot2=sup.slice(Math.ceil(sup.length/2));
 top.forEach((k,i)=>put(k.id,270+(i-(top.length-1)/2)*34,236)); bot2.forEach((k,i)=>put(k.id,90+(i-(bot2.length-1)/2)*34,236));
 return P }
function formalEdges(){ const E=[]; SEATS.forEach(x=>{ if(x.parent) E.push([x.parent,x.id,'p']); (x.via||[]).forEach(v=>E.push([v,x.id,'v'])) }); return E }
function orgChart(){ const P=orgPos(); const W=680,H=580, C=[340,290]; const pt=id=>P[id];
 const F=formalEdges(); const fk=new Set(F.map(e=>e[0]+'>'+e[1]));
 const R=id=>{ const x=seat(id); return x&&(x.layer==='apex'||x.layer==='middle')?36:31 };
 const path=(a,b,bend)=>{ const A=pt(a),B=pt(b); const dx=B[0]-A[0],dy=B[1]-A[1],L=Math.hypot(dx,dy)||1; const ux=dx/L,uy=dy/L;
  const s0=[A[0]+ux*R(a),A[1]+uy*R(a)], s1=[B[0]-ux*R(b),B[1]-uy*R(b)];
  if(!bend||a==='run'||b==='run') return {d:`M${s0[0].toFixed(1)} ${s0[1].toFixed(1)}L${s1[0].toFixed(1)} ${s1[1].toFixed(1)}`,m:[(s0[0]+s1[0])/2,(s0[1]+s1[1])/2]};
  const mx=(s0[0]+s1[0])/2,my=(s0[1]+s1[1])/2; let nx=-uy,ny=ux; if((mx-C[0])*nx+(my-C[1])*ny<0){nx=-nx;ny=-ny}
  const k=L*.16, cx=mx+nx*k, cy=my+ny*k; return {d:`M${s0[0].toFixed(1)} ${s0[1].toFixed(1)}Q${cx.toFixed(1)} ${cy.toFixed(1)} ${s1[0].toFixed(1)} ${s1[1].toFixed(1)}`,m:[(mx+cx)/2,(my+cy)/2]} };
 const E=[];
 if(orgMode==='formal') F.filter(e=>pt(e[0])&&pt(e[1])).forEach(e=>E.push({a:e[0],b:e[1],cls:e[2]==='v'?'via':'',bend:e[2]==='v'}));
 else { const used=new Set(); CALLS.filter(c=>pt(c[0])&&pt(c[1])).forEach(c=>{ used.add(c[0]+'>'+c[1]); E.push({a:c[0],b:c[1],n:c[2],cls:'act'+(fk.has(c[0]+'>'+c[1])?'':' off'),w:(1+Math.log2(1+c[2])*.75).toFixed(2),bend:!['run'].includes(c[0])&&seat(c[1]).layer==='support'}) });
  F.filter(e=>!used.has(e[0]+'>'+e[1])&&e[0]!=='run'&&pt(e[0])&&pt(e[1])).forEach(e=>E.push({a:e[0],b:e[1],cls:'idle',bend:e[2]==='v'})) }
 const focus=orgSel;
 const lines=E.map(e=>{ const g=path(e.a,e.b,e.bend); const hot=focus&&(e.a===focus||e.b===focus); const other=e.a===focus?e.b:e.a;
  const lab=hot&&e.n!=null?`<text class="ecount" x="${g.m[0].toFixed(1)}" y="${(g.m[1]+4).toFixed(1)}">${e.n}</text>`:'';
  return `<path d="${g.d}" class="oe ${e.cls} ${hot?'hot':focus?'dim':''}" data-a="${e.a}" data-b="${e.b}"${e.w?` style="stroke-width:${e.w}px"`:''}><title>${esc(seat(e.a).name)} → ${esc(seat(e.b).name)}${e.n!=null?`：30 天 ${e.n} 次`:''}</title></path>${lab}` }).join('');
 const rings=`<circle cx="340" cy="290" r="118" class="oring"/><circle cx="340" cy="290" r="236" class="oring"/>`;
 const nodes=SEATS.filter(x=>P[x.id]).map(x=>{ const [cx,cy]=P[x.id]; const t=tempsOf(x.id); const near=focus&&(x.id===focus||E.some(e=>(e.a===focus&&e.b===x.id)||(e.b===focus&&e.a===x.id)));
  return `<button class="onode ${x.layer} ${orgSel===x.id?'sel':''} ${focus&&!near?'dim':''}" data-act="oseat" data-id="${x.id}" style="left:${(cx/W*100).toFixed(2)}%;top:${(cy/H*100).toFixed(2)}%" aria-label="${esc(x.name)}"><span class="plate">${seatMark(x)}${t?`<em>${t}</em>`:''}</span><span class="nm">${esc(x.name)}</span></button>` }).join('');
 return `<div class="ochart" data-act="org-bg"><svg viewBox="0 0 ${W} ${H}" aria-hidden="true">${rings}${lines}</svg>${nodes}</div>` }
function orgList(){ return Object.keys(LAYERS).filter(l=>l!=='apex').map(l=>`<div class="tgrp"><span>${L(LAYERS[l],({middle:"Middle line",core:"Delivery",techno:"Standards and review",support:"On-demand departments"})[l]||LAYERS[l])}</span><em>${SEATS.filter(x=>x.layer===l).length}</em></div>`+SEATS.filter(x=>x.layer===l).map(x=>{ const t=tempsOf(x.id); return `<button class="trow olrow" data-act="oseat" data-id="${x.id}"><span class="olm">${seatMark(x,20)}</span><span class="t"><b>${esc(x.name)}${t?` <small>${L(`· ${t} 个临时在跑`,`· ${t} temporary agents running`)}</small>`:''}</b><span class="s">${esc(x.sum||x.purpose||'')}</span></span></button>` }).join('')).join('') }

/* ---------- 组织图谱：分层组织图（真形象、圆角连接线） ---------- */
let orgView=matchMedia('(max-width:760px)').matches?'list':'graph', orgCollab=false;
const GR={nodes:new Map(),links:[],k:1,tx:0,ty:0,w:0,h:0,hover:null,pan:null,el:null,bands:[],sup:null};
const ROLE_EN={run:'All seats report to you',mimi:'Personal affairs',c0:'Concurrent work and delivery',a1:'Browse and screen',a2:'Literature reconciliation',a3:'Proxy and quota checks',build:'Code and tests',w2:'Read-only verification',audit:'Implementation review',w3:'Workflow monitor',fin:'Billing reconciliation',law:'Contracts and terms',sec:'Keys and permissions',research:'English-source research',zhuanxie:'Transcription'};
const ROLE={run:'所有岗位向你负责',mimi:'个人事务总入口',c0:'并发派工与交付',a1:'刷站粗筛',a2:'文献对账',a3:'代理与额度巡查',build:'写代码、跑测试',w2:'只读验收',audit:'查假施工',w3:'流程看门狗',fin:'账单对账',law:'合同与条款',sec:'密钥与权限',research:'英文信源调研',zhuanxie:'录音转写'};
function treeLayout(){ GR.caps=[]; GR.boxes=[]; GR.bands=[]; if(GR.vert) vertLayout(); else horzLayout() }
/* 横排：秘秘、总控在中间线；按需调用的部门挂在你旁边，检查岗位挂在总控旁边（Mintzberg 的支持人员和技术结构） */
function horzLayout(){ const N=new Map(), X=92, Y=[0,196,392,540]; const put=(id,x,y,extra)=>N.set(id,Object.assign({id,x,y},extra||{}));
 const kidsOf=pid=>SEATS.filter(x=>x.parent===pid&&x.layer!=='support');
 const mk=kidsOf('mimi'), core=kidsOf('c0').filter(x=>x.layer!=='techno'), tech=kidsOf('c0').filter(x=>x.layer==='techno');
 let x=0; mk.forEach(k=>{ put(k.id,x,Y[2]); x+=X }); const mimiX=mk.length?(N.get(mk[0].id).x+N.get(mk[mk.length-1].id).x)/2:0;
 x+=X*.35; const cs=x; core.forEach(k=>{ put(k.id,x,Y[2]); x+=X }); const c0X=core.length?(cs+x-X)/2:cs;
 put('mimi',mimiX,Y[1]); put('c0',c0X,Y[1]); const runX=(mimiX+c0X)/2; put('run',runX,Y[0]);
 const BX=84; const box=(ids,ax,y,label,below)=>{ if(!ids.length) return; const bi=GR.boxes.length; let bx=ax+118; const st=bx; ids.forEach(k=>{ put(k.id,bx,y,{boxI:bi}); bx+=BX }); GR.boxes.push({x0:st-52,x1:bx-BX+52,y,label,below}) };
 box(SEATS.filter(x=>x.layer==='support'),runX,Y[0],'按需调用的部门 · 直接向你负责');
 box(tech,c0X,Y[1],'检查 · 定标准、做检查',true);
 const gs=orgCollab?GROUPS.slice(0,2):[]; gs.forEach((g,i)=>put(g.id,i===0?c0X:mimiX,Y[3],{group:true}));
 GR.bands=[{y:Y[0],t:'你'},{y:Y[1],t:'中间线'},{y:Y[2],t:'下属岗位'}].concat(orgCollab?[{y:Y[3],t:'群'}]:[]);
 finishLayout(N,gs) }
/* 竖排（窄屏）：从上往下的缩进树，线从上级下方汇出再弯进下属 */
function vertLayout(){ const N=new Map(), RH=68, CAP=34, LX=[0,58,116]; let y=0; const put=(id,x)=>{ N.set(id,{id,x,y}); y+=RH };
 const cap=(x,t)=>{ GR.caps.push({x:x-22,y:y-RH/2+22,t}); y+=CAP };
 const kidsOf=pid=>SEATS.filter(x=>x.parent===pid&&x.layer!=='support');
 put('run',LX[0]);
 ['mimi','c0'].forEach(m=>{ put(m,LX[1]); const ks=kidsOf(m); ks.filter(k=>k.layer!=='techno').forEach(k=>put(k.id,LX[2])); const tech=ks.filter(k=>k.layer==='techno'); if(tech.length){ cap(LX[2],'检查'); tech.forEach(k=>put(k.id,LX[2])) } });
 cap(LX[1],'按需调用的部门'); SEATS.filter(x=>x.layer==='support').forEach(k=>put(k.id,LX[1]));
 GR.vh=y-RH; finishLayout(N,[]) }
function finishLayout(N,gs){
 SEATS.forEach(s0=>{ const n=N.get(s0.id); if(n){ n.label=s0.name; n.kind=s0.layer; n.temps=tempsOf(s0.id); n.role=ROLE[s0.id]||'' } });
 gs.forEach(g=>{ const n=N.get(g.id); n.label=g.name; n.kind='group'; n.role=g.members.length+' 个成员' });
 const L=[], seen=new Set(); const add=(a,b,cls)=>{ const k=a+'|'+b+cls; if(seen.has(k)||!N.has(a)||!N.has(b)) return; seen.add(k); L.push({s:a,t:b,cls}) };
 SEATS.forEach(x=>{ if(x.parent) add(x.parent,x.id,x.layer==='support'||(!GR.vert&&x.layer==='techno')?'ps':'p') });
 if(!GR.vert){ SEATS.forEach(x=>(x.via||[]).forEach(v=>add(v,x.id,'v')));
  gs.forEach(g=>g.members.map(m=>m==='w1'?'build':m).forEach(m=>add(g.id,m,'g')));
  SEATS.forEach(x=>offCalls(x.id).forEach(c=>add(c[0],x.id,'off'))) }
 GR.nodes=N; GR.links=L }
const PR=n=>GR.vert?(n.kind==='apex'||n.kind==='middle'?26:22):(n.kind==='apex'||n.kind==='middle'?34:28);
const jY=A=>A.y+PR(A)+70;
function edgeGeom(l){ const A=GR.nodes.get(l.s),B=GR.nodes.get(l.t);
 if(GR.vert&&(l.cls==='p'||l.cls==='ps')){ const sy=A.y+PR(A)+4, ex=B.x-PR(B)-6; return {c:[[A.x,sy],[A.x,B.y],[A.x,B.y],[ex,B.y]]} }
 if(l.cls==='p'){ const y0=A.y+PR(A)+50, y1=B.y-PR(B)-8, my=(y0+y1)/2; return {c:[[A.x,y0],[A.x,my],[B.x,my],[B.x,y1]]} }
 if(l.cls==='ps'){ const x0=A.x+PR(A)+2, x1=GR.boxes[B.boxI].x0; return {c:[[x0,A.y],[x0,A.y],[x1,A.y],[x1,A.y]]} }
 const ax=A.x, ay=A.y, bx=B.x, by=B.y; const mx=(ax+bx)/2, my=(ay+by)/2, dx=bx-ax, dy=by-ay, L=Math.hypot(dx,dy)||1, bend=Math.min(70,L*.25);
 const ux=dx/L, uy=dy/L; return {q:[[ax+ux*PR(A),ay+uy*PR(A)],[mx-uy*bend,my+ux*bend],[bx-ux*(PR(B)+3),by-uy*(PR(B)+3)]]} }
function edgePath(l){ const g=edgeGeom(l), f=v=>v.toFixed(1);
 if(g.c){ const P=g.c; return `M${f(P[0][0])} ${f(P[0][1])}C${f(P[1][0])} ${f(P[1][1])} ${f(P[2][0])} ${f(P[2][1])} ${f(P[3][0])} ${f(P[3][1])}` }
 const [a,c,b]=g.q; return `M${f(a[0])} ${f(a[1])}Q${f(c[0])} ${f(c[1])} ${f(b[0])} ${f(b[1])}` }

/* 光点沿线的位置用纯数学算（不调 getPointAtLength，避免每帧强制整页重排） */
function edgeSamples(l,N=48){ const g=edgeGeom(l); let f;
 if(g.c){ const P=g.c; f=t=>{ const u=1-t; return [0,1].map(k=>u*u*u*P[0][k]+3*u*u*t*P[1][k]+3*u*t*t*P[2][k]+t*t*t*P[3][k]) } }
 else { const [s0,c,s1]=g.q; f=t=>{ const u=1-t; return [0,1].map(k=>u*u*s0[k]+2*u*t*c[k]+t*t*s1[k]) } }
 const pts=[], acc=[0]; for(let i=0;i<=N;i++) pts.push(f(i/N)); for(let i=1;i<=N;i++) acc.push(acc[i-1]+Math.hypot(pts[i][0]-pts[i-1][0],pts[i][1]-pts[i-1][1]));
 return {pts,acc,len:acc[N]} }
function sampleAt(S,d){ const a=S.acc; let lo=0,hi=a.length-1; while(hi-lo>1){ const m=(lo+hi)>>1; if(a[m]<d) lo=m; else hi=m } const seg=a[hi]-a[lo]||1, t=(d-a[lo])/seg; const P=S.pts; return [P[lo][0]+(P[hi][0]-P[lo][0])*t, P[lo][1]+(P[hi][1]-P[lo][1])*t] }
function nodeMark(n){ if(n.kind==='group'){ const g=grp(n.id); return stackOf(g,1) } return seatMark(seat(n.id),n.kind==='apex'||n.kind==='middle'?26:20) }
function graphHTML(){ return `<div class="ograph" id="ograph"><div class="ogtip" id="ogtip" hidden></div><div class="oglay" id="oglay" aria-hidden="true"></div><div class="ogworld" id="ogworld"><svg class="ogsvg" id="ogsvg" overflow="visible"><defs><marker id="ogarr" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M1 1.5L8 5L1 8.5" fill="none" stroke="var(--steel)" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></marker></defs><g id="ogbands"></g><defs id="ogdefs"></defs><g id="ogglow"></g><g id="oglinks"></g><g id="ogjoints"></g></svg><svg class="ogsvg ogflowsvg" overflow="visible"><g id="ogflow"></g></svg><div id="ognodes"></div></div><div class="ogtop"><button class="ogchip" data-act="og-collab" aria-pressed="${orgCollab}">${orgCollab?'隐藏':'显示'}协作关系</button></div><div class="ogtools"><button data-act="og-zoom" data-id="in" aria-label="放大">${ic('plus')}</button><button data-act="og-zoom" data-id="out" aria-label="缩小"><svg class="ico"><path d="M6 12h12" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button><button data-act="og-zoom" data-id="fit" aria-label="复位"><svg class="ico"><circle cx="12" cy="12" r="6.5" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="12" cy="12" r="1.6" fill="currentColor"/></svg></button></div></div>` }
function graphMount(){ const el=$('#ograph'); if(!el) return; GR.el=el; GR.vert=el.clientWidth<520; el.classList.toggle('vert',GR.vert); treeLayout(); GR.w=el.clientWidth;
 if(GR.vert){ const k=vertK(); el.style.height=Math.ceil(18+36*k+(GR.vh+34)*k+22)+'px' } else el.style.height=''; GR.h=el.clientHeight;
 const N=[...GR.nodes.values()]; const minX=Math.min(...N.map(n=>n.x));
 $('#oglay').innerHTML=GR.bands.map(b=>`<span data-y="${b.y}">${b.t}</span>`).join(''); $('#ogbands').innerHTML=GR.boxes.map(S=>`<path class="gsup" d="${squircle(S.x0,S.y-46,S.x1-S.x0,136,34)}"/><text class="gsupt${S.below?' end':''}" x="${S.below?S.x1-22:S.x0+22}" y="${S.below?S.y+110:S.y-58}">${S.label}</text>`).join('')+GR.caps.map(c=>`<text class="gcap" x="${c.x}" y="${c.y}">${c.t}</text>`).join('');
 const parents=[...new Set(GR.links.filter(l=>l.cls==='p').map(l=>l.s))];
 $('#ogjoints').innerHTML='';
 const grads=parents.map(pid=>{ const A=GR.nodes.get(pid); const ys=GR.links.filter(l=>l.cls==='p'&&l.s===pid).map(l=>GR.nodes.get(l.t).y); const y0=A.y+PR(A)+(GR.vert?4:50), y1=Math.max(...ys)-(GR.vert?0:30); return `<linearGradient id="gf-${pid}" gradientUnits="userSpaceOnUse" x1="0" y1="${y0}" x2="0" y2="${Math.max(y1,y0+40)}"><stop offset="0" class="gs0"/><stop offset="1" class="${GR.vert?'gs1o':'gs1'}"/></linearGradient>` }).join('');
 $('#ogdefs').innerHTML=grads+'<filter id="ogglowf" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="3"/></filter>';
 $('#ogglow').innerHTML=GR.vert?'':GR.links.filter(l=>l.cls==='p').map(l=>{ const d=edgePath(l); return `<path d="${d}" fill="none" stroke="url(#gf-${l.s})" stroke-width="7" stroke-opacity=".07" stroke-linecap="round"/><path d="${d}" fill="none" stroke="url(#gf-${l.s})" stroke-width="3.5" stroke-opacity=".14" stroke-linecap="round"/>` }).join('');
 $('#oglinks').innerHTML=GR.links.map((l,i)=>`<path id="ge${i}" data-i="${i}" class="gl ${l.cls}" d="${edgePath(l)}"${l.cls==='p'?` style="stroke:url(#gf-${l.s})"`:''}${l.cls==='off'?' marker-end="url(#ogarr)"':''}/>`).join('');
 $('#ogflow').innerHTML=GR.links.map((l,i)=>{ if(!['p','off'].includes(l.cls)) return ''; const n=(CALLS.find(c=>c[0]===l.s&&c[1]===l.t)||[0,0,0])[2]; if(!n) return ''; const per=Math.max(5.5,14-Math.log2(1+n)*1.15);
  return `<g class="gp ${l.cls}" data-i="${i}" data-per="${per.toFixed(2)}" data-off="${((i*.618)%1*per).toFixed(2)}" style="opacity:0"><circle class="gh" r="5.5"/><circle r="${l.cls==='off'?2.3:2}"/></g>` }).join('');
 flowStart();
 const offLabels='';
 $('#ognodes').innerHTML=N.map(n=>{ const sx=seat(n.id), off=sx?offCalls(n.id):[], idle=sx&&n.id!=='run'&&!calledN(n.id);
  const from=off.length?seat(off[0][0]).name:'';
  const sub=GR.vert&&off.length?`<small class="offs">${L(`${from}常叫 · 没登记`,`${from} calls frequently · not registered`)}</small>`:n.temps?`<small>${L(`${n.temps} 个临时在跑`,`${n.temps} temporary agents running`)}</small>`:idle?`<small>${L('30 天没被叫','No calls in 30 days')}</small>`:`<small>${n.kind==='group'?L(n.role,`${(grp(n.id)?.members||[]).length} members`):ROLE_EN[n.id]?L(n.role,ROLE_EN[n.id]):esc(n.role)}</small>`;
  const zhAria=n.label+(idle?'，30 天没被叫':'')+(off.length?'，常叫但没登记':'');
  const enAria=n.label+(idle?', no calls in 30 days':'')+(off.length?', frequent calls not registered':'');
  return `<div class="gn2 ${n.kind} ${sx?.isNew?'isnew':''} ${idle?'idle':''}" data-id="${n.id}" tabindex="0" role="button" ${A(zhAria,enAria)} style="left:${n.x}px;top:${n.y}px"><span class="pl">${sx?.isNew?'<i class="newb">新</i>':''}${off.length?'<i class="gbadge"></i>':''}${nodeMark(n)}${n.temps?`<em>${n.temps}</em>`:''}</span><b>${esc(n.label)}</b>${sub}</div>` }).join('')+offLabels;
 el.classList.toggle('collab',orgCollab); graphFit();
 GR.ro&&GR.ro.disconnect(); GR.ro=new ResizeObserver(()=>{ if(!document.body.contains(el)) { GR.ro.disconnect(); return } const w=el.clientWidth; if(Math.abs(w-GR.w)<2) return; if((w<520)!==GR.vert){ requestAnimationFrame(graphMount); return } GR.w=w; GR.h=el.clientHeight; if(GR.vert) el.style.height=Math.ceil(18+36*vertK()+(GR.vh+34)*vertK()+22)+'px'; graphFit() }); GR.ro.observe(el); GR.lastF=GR.lastSel=undefined; graphHL();
 el.onpointercancel=()=>{ GR.pan=null };
 el.onpointerdown=e=>{ if(e.target.closest('.ogtop,.ogtools')) return; if(GR.vert){ GR.pan={sx:e.clientX,sy:e.clientY,moved:false,vert:true,node:e.target.closest('.gn2')?.dataset.id}; return } el.setPointerCapture(e.pointerId); GR.pan={sx:e.clientX,sy:e.clientY,tx:GR.tx,ty:GR.ty,moved:false,node:e.target.closest('.gn2')?.dataset.id} };
 el.onpointermove=e=>{ if(GR.pan){ const q=GR.pan; if(Math.hypot(e.clientX-q.sx,e.clientY-q.sy)>(q.vert?8:4)) q.moved=true; if(q.vert) return; if(q.moved){ graphTip(null); GR.tx=q.tx+e.clientX-q.sx; GR.ty=q.ty+e.clientY-q.sy; if(!GR.pq){ GR.pq=1; requestAnimationFrame(()=>{ GR.pq=0; graphPaint() }) } } return }
  const g=e.target.closest('.gn2'); const id=g?g.dataset.id:null; if(id!==GR.hover){ GR.hover=id; if(!GR.hlq){ GR.hlq=1; requestAnimationFrame(()=>{ GR.hlq=0; graphHL(); graphTip(GR.hover) }) } } };
 el.onpointerup=e=>{ const q=GR.pan; GR.pan=null; if(!q||q.moved) return; const id=q.node;
  if(id){ if(seat(id)){ orgSel=orgSel===id&&isWide()?null:id; graphHL(); renderPanel(); if(orgSel) openPanel() } else if(grp(id)) go(id) }
  else if(orgSel){ orgSel=null; graphHL(); renderPanel() } };
 el.onpointerleave=()=>{ graphTip(null); if(!GR.pan&&GR.hover){ GR.hover=null; graphHL() } };
 el.ondblclick=e=>{ const g=e.target.closest('.gn2'); if(!g) return; const x=seat(g.dataset.id); if(x&&x.go){ if(x.go==='@workers'){ go('c0'); panelSub='workers'; renderPanel(); openPanel() } else go(x.go) } };
 el.onkeydown=e=>{ const g=e.target.closest('.gn2'); if(!g||!(e.key==='Enter'||e.key===' ')) return; e.preventDefault(); const id=g.dataset.id; if(seat(id)){ orgSel=orgSel===id&&isWide()?null:id; graphHL(); renderPanel(); if(orgSel) openPanel() } else if(grp(id)) go(id) };
 el.onfocusin=e=>{ const g=e.target.closest('.gn2'); GR.hover=g?g.dataset.id:null; graphHL() };
 el.onwheel=e=>{ if(GR.vert||(!e.ctrlKey&&!e.metaKey)) return; e.preventDefault(); GR.wheelAt=performance.now(); graphTip(null); const r=el.getBoundingClientRect(); zoomAt(e.clientX-r.left,e.clientY-r.top,Math.exp(-e.deltaY*.003)) } }

let flowRAF=0, flowItems=[], stopFlowMotion=()=>{};
function flowStart(){ stopFlowMotion(); cancelAnimationFrame(flowRAF); flowRAF=0;
 const graph=document.getElementById('ograph'); if(!graph) return;
 let active=false;
 flowItems=$$('#ogflow .gp').map(g=>{ const S=edgeSamples(GR.links[+g.dataset.i]); return {g,S,len:S.len,per:+g.dataset.per*1000,off:+g.dataset.off*1000,shown:false} });
 const ease=t=>t<.5?2*t*t:1-Math.pow(-2*t+2,2)/2;
 const TRAVEL=3400;
 const step=now=>{ flowRAF=0; if(!active||!graph.isConnected||document.hidden||matchMedia('(prefers-reduced-motion:reduce)').matches) return;
  const busy=GR.pan&&GR.pan.moved||now-(GR.wheelAt||0)<220;
  if(!document.hidden&&!busy){ for(const it of flowItems){ const u=((now+it.off)%it.per)/TRAVEL;
    if(u>1){ if(it.shown){ it.g.style.opacity=0; it.shown=false } continue }
    const p=sampleAt(it.S,ease(u)*it.len); it.g.setAttribute('transform',`translate(${p[0].toFixed(1)} ${p[1].toFixed(1)})`); it.g.style.opacity=u<.12?u/.12:u>.85?(1-u)/.15:1; it.shown=true } }
  flowRAF=requestAnimationFrame(step) };
 stopFlowMotion=watchMotion($('#app'), '#ograph', (el, visible)=>{
  if(el!==graph) return; active=visible; cancelAnimationFrame(flowRAF); flowRAF=0;
  if(active) flowRAF=requestAnimationFrame(step);
 }); }

function graphTip(id){ const tip=$('#ogtip'); if(!tip) return; const x=id&&seat(id); if(!x||isSmall()){ tip.hidden=true; return }
 const n=GR.nodes.get(id); const by=CALLS.filter(c=>c[1]===id).sort((a,b)=>b[2]-a[2]); const tot=by.reduce((a,c)=>a+c[2],0), t=tempsOf(id);
 tip.innerHTML=`<b>${esc(x.name)}</b><span>${x.purpose?esc(x.purpose):ROLE_EN[id]?L(ROLE[id],ROLE_EN[id]):''}</span><div class="tk"><i>${L('30 天被叫','Calls in 30 days')}</i><em>${L(tot?`${tot} 次`:'没有',tot?`${tot} calls`:'None')}</em></div>${by.slice(0,2).map(c=>`<div class="tk sub"><i>${L(`来自 ${seat(c[0]).name}`,`From ${seat(c[0]).name}`)}</i><em>${c[2]}</em></div>`).join('')}${t?`<div class="tk"><i>${L('临时 agent 在跑','Temporary agents running')}</i><em>${t}</em></div>`:''}${offCalls(id).map(c=>`<div class="tk offk"><i>${L(`${seat(c[0]).name}常叫 ${c[2]} 次`,`${seat(c[0]).name} called ${c[2]} times`)}</i><em>${L('没登记','Not registered')}</em></div>`).join('')}<small>${L('点一下看详情 · 双击进对话','Click for details · double-click to chat')}</small>`;
 const sx=GR.tx+n.x*GR.k, sy=GR.ty+n.y*GR.k; const W=GR.w; tip.hidden=false; const tw=tip.offsetWidth; let left=sx+40*GR.k+14; if(left+tw>W-10) left=sx-40*GR.k-14-tw; tip.style.left=Math.max(10,left)+'px'; tip.style.top=Math.max(10,sy-36)+'px' }
function vertK(){ return Math.min(1,(GR.w-28)/(Math.max(...[...GR.nodes.values()].map(n=>n.x))+190)) }
function graphFit(){ const N=[...GR.nodes.values()]; if(!N.length) return;
 if(GR.vert){ const k=vertK(); GR.k=k; GR.tx=14+30*k; GR.ty=18+36*k; graphPaint(); return }
 let x0=1e9,y0=1e9,x1=-1e9,y1=-1e9; N.forEach(n=>{ x0=Math.min(x0,n.x-64); x1=Math.max(x1,n.x+64); y0=Math.min(y0,n.y-44); y1=Math.max(y1,n.y+66) }); GR.boxes.forEach(b=>{ x1=Math.max(x1,b.x1+10) });
 const k=Math.max(.35,Math.min(1.05,Math.min((GR.w-32)/(x1-x0),(GR.h-48)/(y1-y0)))); GR.k=k; GR.tx=GR.w/2-(x0+x1)/2*k; GR.ty=GR.h/2-(y0+y1)/2*k; graphPaint() }
function zoomAt(cx,cy,f){ const k=Math.min(2.4,Math.max(.35,GR.k*f)); f=k/GR.k; GR.tx=cx-(cx-GR.tx)*f; GR.ty=cy-(cy-GR.ty)*f; GR.k=k; graphPaint() }
function graphPaint(){ const v=$('#ogworld'); if(!v) return; v.style.transform=`translate3d(${GR.tx.toFixed(1)}px,${GR.ty.toFixed(1)}px,0) scale(${GR.k.toFixed(3)})`; const L=$('#oglay'); if(L) for(const e of L.children) e.style.transform=`translate3d(0,${(GR.ty+(+e.dataset.y-50)*GR.k).toFixed(1)}px,0)` }
function graphHL(){ const f=GR.hover||orgSel; if(GR.lastF===f&&GR.lastSel===orgSel) return; GR.lastSel=orgSel; const nb=new Set(f?[f]:[]); if(f) GR.links.forEach(l=>{ if(l.s===f) nb.add(l.t); if(l.t===f) nb.add(l.s) });
 $$('#ognodes .gn2').forEach(g=>{ const id=g.dataset.id; g.classList.toggle('on',!!f&&nb.has(id)); g.classList.toggle('dim',!!f&&!nb.has(id)); g.classList.toggle('sel',orgSel===id) });
 GR.lastF=f; const G=$('#oglinks'); for(const e of G.children){ const l=GR.links[+e.dataset.i]; const on=f&&(l.s===f||l.t===f); e.classList.toggle('on',!!on); e.classList.toggle('dim',!!f&&!on) } G.querySelectorAll('.on').forEach(e=>G.appendChild(e));
 $$('#ogflow .gp').forEach(c=>{ const l=GR.links[+c.dataset.i]; const on=f&&(l.s===f||l.t===f); c.classList.toggle('on',!!on); c.classList.toggle('dim',!!f&&!on) }) }
function orgOverview(){ const real=SEATS.filter(x=>x.id!=='run'); const tot=CALLS.reduce((a,c)=>a+c[2],0); const busy=[...real].sort((a,b)=>calledN(b.id)-calledN(a.id)).slice(0,3); const idle=real.filter(x=>!calledN(x.id)); const diff=real.filter(x=>offCalls(x.id).length); const open=PROPOSALS.filter(p=>!p.st&&!p.info); const temps=real.reduce((a,x)=>a+tempsOf(x.id),0);
 const pick=y=>`<button class="ovl" data-act="oseat" data-id="${y.id}"><span>${esc(y.name)}</span><b>${calledN(y.id)} 次</b></button>`;
 return `<div class="ostat"><div><b>${tot}</b><span>30 天调用</span></div><div><b>${real.length}</b><span>个岗位</span></div><div><b>${temps}</b><span>临时在跑</span></div></div>`+
  `<div class="d-h">最忙</div>${busy.map(pick).join('')}`+
  (diff.length?`<div class="d-h">和登记表不一致</div>${diff.map(y=>`<button class="ovl" data-act="oseat" data-id="${y.id}"><span>${esc(y.name)}</span><b class="ask">${offCalls(y.id).map(c=>esc(seat(c[0]).name)).join('、')}常叫</b></button>`).join('')}`:'')+
  (idle.length?`<div class="d-h">30 天没被叫</div>${idle.map(pick).join('')}`:'')+
  (open.length?`<div class="t-foot" style="padding:18px 6px 0"><button class="primary" data-act="org-prop" data-id="${open[0].id}">${open.length} 条建议等你定</button></div>`:'')+
  `<p class="ro" style="margin:14px 8px 0">点任一岗位看职责、权限和找它的方式。</p>` }
function propsHTML(){ const open=PROPOSALS.filter(p=>!p.st); return `<div class="d-h">调整建议${open.length?` · ${open.length}`:''}<small>模型对照登记表和 30 天调用记录写的，你采纳了才改登记表</small></div>`+
  PROPOSALS.map(p=>p.st?`<div class="after flagdone"><span>${p.st==='ok'?(p.info?'知道了：':'已采纳：')+esc(p.kind):'不采纳：'+esc(p.kind)}</span><button data-act="prop-undo" data-id="${p.id}">撤销</button></div>`:`<div class="flag prop" id="prop-${p.id}"><span class="k">${esc(p.kind)}</span><p>${esc(p.text)}</p><div class="three two">${p.info?`<button class="primary" data-act="prop" data-id="${p.id}" data-v="ok" style="grid-column:1/-1">知道了</button>`:`<button data-act="prop" data-id="${p.id}" data-v="no">不采纳</button><button class="primary" data-act="prop" data-id="${p.id}" data-v="ok">采纳</button>`}</div></div>`).join('') }
function calledN(id){ return CALLS.filter(c=>c[1]===id).reduce((a,c)=>a+c[2],0) }
function offCalls(id){ const x=seat(id); const ok=new Set([x.parent,...(x.via||[])]); return CALLS.filter(c=>c[1]===id&&!ok.has(c[0])&&c[2]>=5) }
function orow(x,head){ const n=calledN(x.id), t=tempsOf(x.id), off=offCalls(x.id); const max=Math.log2(1+300);
 return `<button class="orow ${head?'otop':''} ${orgSel===x.id?'sel':''} ${!n&&x.id!=='run'?'idle':''}" data-act="oseat" data-id="${x.id}"><span class="om">${seatMark(x,head?24:20)}</span><span class="ot"><b>${esc(x.name)}${x.isNew?`<i class="newt">${L('新','New')}</i>`:''}${t?`<em>${L(`· ${t} 个临时`,`· ${t} temporary`)}</em>`:''}</b>${x.purpose?`<span class="opur">${esc(x.purpose)}</span>`:''}${x.sum?`<span class="orec">${esc(x.sum)}</span>`:''}<span class="ometa">${x.model?`<i>${esc(x.model)}</i>`:''}${x.via?`<i>${L(`${x.via.map(v=>seat(v).name).join('、')}转来`,`Referred by ${x.via.map(v=>seat(v).name).join(', ')}`)}</i>`:''}${(x.perm||[]).filter(q=>q[1]!=='允许').map(q=>`<i class="${q[1]==='不允许'?'pno':'pask'}">${esc(q[0])} · ${L(q[1],q[1]==='不允许'?'Not allowed':q[1]==='要问你'?'Ask you':q[1])}</i>`).join('')}${off.map(c=>`<i class="offtag">${L(`${seat(c[0]).name}常叫 · 未登记`,`${seat(c[0]).name} calls frequently · not registered`)}</i>`).join('')}</span></span><span class="ou" data-shell-title-zh="30 天被叫 ${n} 次" data-shell-title-en="${n} calls in 30 days" title="30 天被叫 ${n} 次"><b>${n?n:'—'}${n?`<small>${L('次','calls')}</small>`:''}</b><span class="trk"><i style="width:${n?Math.max(8,Math.log2(1+n)/max*100):0}%"></i></span></span></button>` }
function orgHTML(){ const open=PROPOSALS.filter(p=>!p.st);
 const kids=(pid,filter)=>SEATS.filter(x=>x.parent===pid&&x.layer!=='support'&&(!filter||filter(x)));
 const col=(pid,groups)=>`<div class="ocol">${orow(seat(pid),true)}${groups.map(g=>{ const ks=kids(pid,g[1]); return ks.length?`<div class="osub">${g[0]?`<span class="osl">${g[0]}</span>`:''}<div class="otree">${ks.map(k=>orow(k)).join('')}</div></div>`:'' }).join('')}</div>`;
 const sup=SEATS.filter(x=>x.layer==='support');
 const tog=`<div class="seg oseg2" role="tablist"><button role="tab" data-act="orgview" data-id="graph" aria-selected="${orgView==='graph'}">图谱</button><button role="tab" data-act="orgview" data-id="list" aria-selected="${orgView==='list'}">列表</button></div>`;
 if(orgView==='graph') return `<div class="org">${tog}${graphHTML()}<div class="oglegend"><span><i class="lk p"></i>上下级</span><span><i class="gdot flow"></i>光点越常出现 = 30 天调用越多</span><span class="lgoff"><i class="lk off"></i><i class="gbdg"></i>常叫但没登记</span>${orgCollab?'<span><i class="lk v"></i>平时由谁转来</span><span><i class="lk g"></i>在同一个群</span>':''}<span><i class="gdot"></i>临时 agent</span></div>`+propsHTML()+`</div>`;
 return `<div class="org">${tog}<div class="oroot">${youSvg(30)}<span><b>${esc(seat("run")?.name||"")}</b><small>右边是 30 天被叫的次数</small></span></div>`+
  `<div class="ocols">${col('mimi',[['',null]])}${col('c0',[['干活',x=>x.layer==='core'],['检查',x=>x.layer==='techno']])}<div class="ocol"><div class="ohead2"><span class="om"><svg class="ico"><use href="#i-org"/></svg></span><span class="ot"><b>按需调用的部门</b><span>直接向你负责，按需拉进来</span></span></div><div class="otree flat">${sup.map(x=>orow(x)).join('')}</div></div></div>`+
  propsHTML()+
  `<p class="ro" style="margin:18px 8px 8px">结构由脚本读 seats.yaml 生成，次数由脚本统计最近 30 天的运行日志。临时 agent 不单独列，只算在派它的岗位上。</p></div>` }
function seatDetail(x,inChat){ const by=CALLS.filter(c=>c[1]===x.id), to=CALLS.filter(c=>c[0]===x.id); const n=by.reduce((a,c)=>a+c[2],0); const t=tempsOf(x.id);
 if(x.id==='run') return `<div class="d-title" style="margin-top:6px">${L('你','You')}</div><p class="d-p">${L('所有岗位最终向你负责。你只叫岗位名，临时 agent 由岗位自己派。','All seats report to you. Address a seat by name; it assigns temporary agents.')}</p><div class="d-h">${L('你最常找','Most contacted')}</div>${to.map(c=>`<div class="kv"><span>${esc(seat(c[1]).name)}</span><b>${L(`${c[2]} 次`,`${c[2]} calls`)}</b></div>`).join('')}`;
 return `<div class="d-meta" style="margin-top:4px">${L(`${LAYERS[x.layer]} · 上级 ${seat(x.parent)?.name||''}${x.via?` · 平时由 ${x.via.map(v=>seat(v).name).join('、')} 转来`:''}`,`${({apex:'You',middle:'Middle line',core:'Delivery',techno:'Standards and review',support:'On-demand departments'})[x.layer]||x.layer} · Reports to ${seat(x.parent)?.name||''}${x.via?` · Usually referred by ${x.via.map(v=>seat(v).name).join(', ')}`:''}`)}</div><div class="d-title">${esc(x.purpose||'')}</div>`+
  (x.sum?`<div class="osum"><small>${L('最近在干什么 · 模型总结','Recent activity · model summary')}</small>${esc(x.sum)}</div>`:'')+
  offCalls(x.id).map(c=>{ const pr=PROPOSALS.find(q=>q.seat===x.id&&!q.st); return `<div class="odiff"><b>${L('和登记表不一致','Differs from registry')}</b><p>${L(`${seat(c[0]).name} 30 天叫了它 ${c[2]} 次，但登记表里没写${seat(c[0]).name}能叫它。`,`${seat(c[0]).name} called ${c[2]} times in 30 days but is not registered as a caller.`)}</p>${pr?`<button data-act="org-prop" data-id="${pr.id}">${L('看调整建议','View suggested change')}</button>`:''}</div>` }).join('')+
  `<div class="d-h">${L('怎么找它','How to reach')}</div><div class="kv"><span class="shell-label">${L('直接','Direct')}</span><b>@${esc(x.name)}</b></div>${x.via?`<div class="kv"><span class="shell-label">${L('平时转来','Usually referred by')}</span><b>${x.via.map(v=>esc(seat(v).name)).join('、')}</b></div>`:x.parent&&x.parent!=='run'?`<div class="kv"><span class="shell-label">${L('平时转来','Usually referred by')}</span><b>${esc(seat(x.parent).name)}</b></div>`:''}`+
  `<div class="d-h">${L('最近 30 天','Last 30 days')}</div><div class="kv"><span class="shell-label">${L('被叫','Calls')}</span><b>${L(`${n} 次`,`${n} calls`)}</b></div>${by.map(c=>`<div class="kv sub"><span>${L(`来自 ${seat(c[0]).name}`,`From ${seat(c[0]).name}`)}</span><b>${c[2]}</b></div>`).join('')}<div class="kv"><span class="shell-label">${L('临时 agent 在跑','Temporary agents running')}</span><b>${t}</b></div>${(()=>{ const sub=SEATS.filter(y=>y.parent===x.id).reduce((a,y)=>a+tempsOf(y.id),0); return sub?`<div class="kv sub"><span class="shell-label">${L('下属岗位名下','Under subordinate seats')}</span><b>${sub}</b></div>`:'' })()}`+
  `<div class="d-h">${L('权限','Permissions')}</div>${(x.perm||[]).map(p=>`<div class="kv"><span>${esc(p[0])}</span><b class="pv ${p[1]==='不允许'?'no':p[1]==='要问你'?'ask':'yes'}">${L(p[1],p[1]==='允许'?'Allowed':p[1]==='不允许'?'Not allowed':p[1]==='要问你'?'Ask you':p[1])}</b></div>`).join('')}`+
  `<div class="d-h">${L('配置','Configuration')}</div><div class="kv"><span class="shell-label">${L('模型','Model')}</span><b class="mono">${esc(x.model||'')}</b></div><div class="kv"><span class="shell-label">${L('记忆','Memory')}</span><b>${esc(x.mem||'')}</b></div>`+
  (x.go&&!inChat?`<div class="t-foot" style="padding:18px 6px 0"><button class="primary" data-act="oseat-go" data-id="${x.id}">${x.go==='@workers'?L('看 worker','View workers'):L('去对话','Open chat')}</button></div>`:'') }

/* ================= 名单 ================= */
const seatIco=(b,px=22)=>`<svg class="ico dico" style="width:${px}px;height:${px}px"><use href="#d-${b.ico}"/></svg>`;
const markOf=(b,size=48)=>b.wanziSpec?`<span class="wmark wmark-wanzi">${renderWanziAvatarHTML(b.wanziSpec,{size:Math.min(36,size),assetBase:'/web/assets/wanzi',label:b.name||''})}</span>`:b.kind==='seat'?`<span class="wmark seat"><span class="sp">${seatIco(b)}</span></span>`:b.kind==='cond'?`<span class="wmark">${conductor(size-4,b.st==='busy')}</span>`:b.kind==='mimi'?`<span class="halo">${mimiEmblem(Math.max(22,size-18),Math.max(22,size-18))}</span>`:`<span class="wmark"><i class="pip" style="background:${ST[b.st]}"></i></span>`;
function faceOf(id,px){ const b=bot(id); return b.kind==='cond'?conductor(px,false):mimiEmblem(px,px) }
function stackOf(g,sm){ const hasW=g.members.some(m=>bot(m).kind==='w'); const px=sm?40:46; const m=g.members.map(bot).find(b=>b.kind==='mimi'); if(hasW||!m) return crew(g,px); return mimiEmblem(sm?28:26,sm?28:26) }
const match=s=>!q||s.toLowerCase().includes(q.toLowerCase());
function needYou(){ return FLAGS.filter(f=>!f.st).length }
function decisions(){
 const out=[];
 Object.entries(THREADS).forEach(([id,ms])=>(ms||[]).forEach(m=>{ if(m.ask&&!m.ask.state) out.push({view:id,title:m.ask.title||String(m.text||'').split(/[\n。]/)[0]}) }));
 TASKS.filter(t=>t.stuck).forEach(t=>out.push({view:'c0',title:t.name}));
 FLAGS.filter(f=>!f.st).forEach(f=>out.push({view:'c0',title:f.kind}));
 return out;
}

function dockOverviewEntry(){
 const brand=$('.brand'); if(!brand) return;
 let left=brand.querySelector('.brand-left');
 const me=brand.querySelector('.me-brand');
 if(!left&&me){ left=document.createElement('div'); left.className='brand-left'; me.replaceWith(left); left.append(me); }
 const entry=document.getElementById('overview-entry');
 if(entry&&left){
  const label=entry.textContent?.trim()||(document.documentElement.lang.toLowerCase().startsWith('en')?'Meet Mimi':'认识秘秘');
  entry.title=label;
  entry.setAttribute('aria-label',label);
  if(entry.parentElement!==left) left.append(entry);
 }
}
function syncBrandHeaderOverflow(){
 const brand=$('.brand'); if(!brand) return [];
 const actions=brand.querySelector(':scope > span, .brand-actions'); if(!actions) return [];
 const leftEl=brand.querySelector('.brand-left, .me-brand');
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 let moreBtn=actions.querySelector('.brand-more-btn');
 if(!moreBtn){
  moreBtn=document.createElement('button');
  moreBtn.type='button';
  moreBtn.className='ghost brand-more-btn';
  moreBtn.dataset.act='brand-more';
  moreBtn.setAttribute('aria-haspopup','menu');
  moreBtn.setAttribute('aria-expanded','false');
  actions.append(moreBtn);
 }
 moreBtn.innerHTML=ic('dots','ico');
 moreBtn.setAttribute('aria-label',en?'More':'更多');
 moreBtn.title=en?'More':'更多';
 const foldCandidates=[
  {key:'org', el:actions.querySelector('[data-act="view"][data-id="org"]')},
  {key:'find', el:actions.querySelector('[data-act="find"]')},
  {key:'new-group', el:actions.querySelector('[data-act="new-group"]')}
 ];
 for(const item of foldCandidates){
  if(item.el) item.el.removeAttribute('data-brand-overflow');
 }
 moreBtn.hidden=true;
 moreBtn.dataset.folded='';
 moreBtn.setAttribute('aria-expanded','false');
 const cs=document.defaultView?.getComputedStyle?.(brand);
 const padX=(parseFloat(cs?.paddingLeft||'0')||0)+(parseFloat(cs?.paddingRight||'0')||0);
 const clientW=Number(brand.clientWidth||0)||Math.round(Number(brand.getBoundingClientRect?.().width||0));
 const availW=clientW>0?Math.max(0,clientW-padX):0;
 if(!(availW>0)) return [];
 const leftCs=leftEl?document.defaultView?.getComputedStyle?.(leftEl):null;
 const leftRectW=Number(leftEl?.getBoundingClientRect?.().width||0);
 const leftVisible=Boolean(leftEl&&leftCs?.display!=='none'&&leftCs?.visibility!=='hidden'&&(leftRectW>0||Number(leftEl?.offsetWidth||0)>0||Number(leftEl?.scrollWidth||0)>0));
 const wordmarkW=leftVisible?Math.max(leftRectW,Number(leftEl?.offsetWidth||0),Number(leftEl?.scrollWidth||0),42):0;
 const minGap=leftVisible?6:0, actionGap=4;
 const btnW=el=>{
  const rw=Number(el?.getBoundingClientRect?.().width||0);
  const ow=Number(el?.offsetWidth||0);
  return Math.max(24,rw,ow);
 };
 const isElVisible=el=>{
  if(!el||el.hidden||el.getAttribute('data-brand-overflow')==='true') return false;
  const ecs=document.defaultView?.getComputedStyle?.(el);
  return ecs?.display!=='none';
 };
 const totalWidth=includeMore=>{
  const visible=[...actions.children].filter(el=>el!==moreBtn&&isElVisible(el));
  if(includeMore) visible.push(moreBtn);
  const btnsW=visible.reduce((sum,el)=>sum+btnW(el),0);
  const gapsW=Math.max(0,visible.length-1)*actionGap;
  return wordmarkW+minGap+btnsW+gapsW;
 };
 if(totalWidth(false)<=availW) return [];
 const folded=[];
 moreBtn.hidden=false;
 for(const item of foldCandidates){
  if(!item.el) continue;
  item.el.setAttribute('data-brand-overflow','true');
  folded.push(item.key);
  if(totalWidth(true)<=availW) break;
 }
 moreBtn.dataset.folded=folded.join(',');
 return folded;
}
function renderBrand(todo){
 const brand=$('.brand'); if(!brand) return;
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const brandName=en?'Mimi':'秘秘';
 const label=en?'Mimi · Back to top':'秘秘 · 回到顶部';
 const tip=en?'Back to top':'回到顶部';
 const lightsMarkup='<span class="brand-lights" aria-hidden="true"><i class="bl-dot bl-r"></i><i class="bl-dot bl-y"></i><i class="bl-dot bl-g"></i></span><b class="sr-only"></b>';
 let me=brand.querySelector('.me-brand');
 if(!me){
  const old=brand.querySelector(':scope > b');
  me=document.createElement('button');
  me.type='button';
  me.className='me-brand';
  me.innerHTML=lightsMarkup;
  old.replaceWith(me);
 }else if(me.querySelector('.mimi-emblem')||!me.querySelector('.brand-lights')||!me.querySelector('b')){
  me.innerHTML=lightsMarkup;
 }
 me.dataset.act='brand-top';
 delete me.dataset.id;
 me.setAttribute('aria-label',label);
 me.title=tip;
 dockOverviewEntry();
 const titleEl=me.querySelector('b');
 if(titleEl) titleEl.textContent=brandName;
 syncBrandHeaderOverflow();
}
const sidebarPinKey=()=>`ui26.sidebar.pinned.v1:${JSON.stringify([ctx.auth?.principal||null,ctx.auth?.profile||null])}`;
let pinnedMem=null;
function loadPinnedIds(){
 if(Array.isArray(pinnedMem)) return [...pinnedMem];
 try{
  const storage=document.defaultView?.localStorage||globalThis.localStorage;
  if(storage){
   const raw=storage.getItem(sidebarPinKey());
   if(raw){
    const arr=JSON.parse(raw);
    if(Array.isArray(arr)){ pinnedMem=arr.filter(x=>typeof x==='string'&&x); return [...pinnedMem]; }
   }
  }
 }catch{}
 pinnedMem=[];
 return [];
}
function savePinnedIds(ids){
 const deduped=[];
 for(const id of ids) if(typeof id==='string'&&id&&!deduped.includes(id)) deduped.push(id);
 pinnedMem=deduped;
 try{
  const storage=document.defaultView?.localStorage||globalThis.localStorage;
  if(storage) storage.setItem(sidebarPinKey(),JSON.stringify(deduped));
 }catch{}
 return [...deduped];
}
function togglePinItem(id){
 if(!id) return;
 const list=loadPinnedIds();
 const idx=list.indexOf(id);
 if(idx>=0) list.splice(idx,1); else list.unshift(id);
 savePinnedIds(list);
}
function movePinnedItem(id,delta){
 if(!id||!delta) return;
 const list=loadPinnedIds();
 const idx=list.indexOf(id);
 if(idx<0) return;
 const nextIdx=Math.max(0,Math.min(list.length-1,idx+delta));
 if(nextIdx===idx) return;
 const [item]=list.splice(idx,1);
 list.splice(nextIdx,0,item);
 savePinnedIds(list);
}
function syncAttributesInPlace(existing,nextChild){
 if(!existing||!nextChild) return;
 if(typeof existing.getAttributeNames==='function'&&typeof nextChild.getAttributeNames==='function'){
  for(const name of existing.getAttributeNames()) if(!nextChild.hasAttribute(name)) existing.removeAttribute(name);
  for(const name of nextChild.getAttributeNames()){
   const val=nextChild.getAttribute(name);
   if(existing.getAttribute(name)!==val) existing.setAttribute(name,val);
  }
  return;
 }
 for(const attr of ['aria-label','aria-current','open']){
  if(nextChild.hasAttribute?.(attr)) existing.setAttribute?.(attr,nextChild.getAttribute(attr));
  else existing.removeAttribute?.(attr);
 }
}
function patchKeyedChildren(parent,incomingParent){
 if(!parent||!incomingParent||typeof parent.insertBefore!=='function') return false;
 const oldMap=new Map();
 for(const el of [...(parent.children||[])]){
  const k=el.dataset?.listKey;
  if(k) oldMap.set(k,el); else el.remove?.();
 }
 let cursor=parent.firstElementChild||null;
 for(const nextChild of [...(incomingParent.children||[])]){
  const key=nextChild.dataset?.listKey;
  if(!key||typeof nextChild.cloneNode!=='function') return false;
  const existing=oldMap.get(key);
  if(existing){
   oldMap.delete(key);
   if(existing.tagName!==nextChild.tagName||existing.className!==nextChild.className){
    const cloned=nextChild.cloneNode(true);
    parent.insertBefore(cloned,cursor);
    existing.remove?.();
    cursor=cloned.nextElementSibling||null;
    continue;
   }
   if(existing.tagName==='DETAILS'&&existing.open!==nextChild.open&&nextChild.hasAttribute?.('open')) existing.open=true;
   if(existing.querySelector?.('.rs-pin-list')&&nextChild.querySelector?.('.rs-pin-list')){
    if(!patchKeyedChildren(existing.querySelector('.rs-pin-list'),nextChild.querySelector('.rs-pin-list'))) return false;
   }else if(existing.querySelector?.('.rs-recent-list')&&nextChild.querySelector?.('.rs-recent-list')){
    if(!patchKeyedChildren(existing.querySelector('.rs-recent-list'),nextChild.querySelector('.rs-recent-list'))) return false;
   }else if(existing.querySelector?.('.rs-agents-list')&&nextChild.querySelector?.('.rs-agents-list')){
    if(!patchKeyedChildren(existing.querySelector('.rs-agents-list'),nextChild.querySelector('.rs-agents-list'))) return false;
   }else{
    if(existing.innerHTML!==nextChild.innerHTML){
     existing.innerHTML=nextChild.innerHTML;
    }else if(!nextChild.innerHTML&&(nextChild.children?.length||existing.children?.length)&&typeof existing.replaceChildren==='function'){
     existing.replaceChildren(...[...(nextChild.children||[])].map(c=>c.cloneNode(true)));
    }
    syncAttributesInPlace(existing,nextChild);
   }
   if(existing!==cursor) parent.insertBefore(existing,cursor);
   else cursor=existing.nextElementSibling||null;
  }else{
   const clone=nextChild.cloneNode(true);
   parent.insertBefore(clone,cursor);
  }
 }
 for(const leftover of oldMap.values()) leftover.remove?.();
 return true;
}
function patchSidebarList(listEl,html){
 if(!listEl||listEl.dataset?.keyed!=='1'||typeof listEl.insertBefore!=='function') return false;
 const activeEl=document.activeElement&&listEl.contains?.(document.activeElement)?document.activeElement:null;
 const focusKey=activeEl?.closest?.('[data-list-key]')?.dataset?.listKey||null;
 const focusAct=activeEl?.dataset?.act||null;
 const focusId=activeEl?.dataset?.id||null;
 const prevScroll=listEl.scrollTop||0;
 const tpl=document.createElement('div');
 tpl.innerHTML=html;
 const kids=[...(tpl.children||[])];
 if(!kids.length||!kids.some(ch=>ch.dataset?.listKey)||typeof kids[0]?.cloneNode!=='function') return false;
 if(!patchKeyedChildren(listEl,tpl)) return false;
 listEl.scrollTop=prevScroll;
 if(focusAct&&focusId){
  const target=[...(listEl.querySelectorAll?.(`[data-act="${focusAct}"]`)||[])].find(n=>n.dataset?.id===focusId);
  target?.focus?.({preventScroll:true});
 }else if(focusKey){
  const node=[...(listEl.querySelectorAll?.('[data-list-key]')||[])].find(n=>n.dataset?.listKey===focusKey);
  node?.querySelector?.('button,summary')?.focus?.({preventScroll:true});
 }
 return true;
}
function wanziStateForWorker(st){
 return st==='run'?'running':st==='wait'?'wait_auth':st==='done'?'done':(st==='cancel'||st==='stuck')?'blocked':'idle';
}
function buildSidebarAgentEntries(){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const entries=[];
 const seenIds=new Set();
 for(const a of loadCustomAgents()){
  const id=String(a.id||a.name||'').trim();
  if(!id||seenIds.has(id)) continue;
  seenIds.add(id);
  const rawState=String(a.state||a.status||'idle').toLowerCase();
  const wanziSpec=resolveWanziExpression(rawState,normalizeWanziSpec(a.wanzi||a.avatar_spec||a.spec,id));
  const sub=String(a.act||a.summary||a.model||a.role||(en?'Custom agent · Ready':'自定义 Agent · 待命')).trim();
  entries.push({id,name:String(a.name||id),sub,rowAct:'view',current:view===id,wanziSpec});
 }
 if(WORKERS.length){
  const rank=w=>w.st==='run'?0:w.st==='wait'?1:w.st==='stuck'?2:3;
  const sorted=[...WORKERS].sort((a,b)=>rank(a)-rank(b)).slice(0,8);
  for(const w of sorted){
   const id=String(w.id||'').trim();
   if(!id||seenIds.has(id)) continue;
   seenIds.add(id);
   const st=wanziStateForWorker(w.st);
   const wanziSpec=resolveWanziExpression(st,normalizeWanziSpec(w.wanzi||w.avatar_spec,id));
   const cleanModel=(w.model&&w.model!=='模型未知'&&String(w.model).toLowerCase()!=='unknown')?w.model:'';
   const sub=[w.what,cleanModel].filter(Boolean).join(' · ')||(en?'Active worker':'运行中');
   entries.push({id,workerId:id,name:String(w.pkg||w.name||id),sub,rowAct:'worker-open',current:panelSub==='wk:'+id,wanziSpec});
  }
 }else{
  const configuredSeats=SEATS.filter(s=>{
   const sid=String(s.seat_id||s.id||'');
   if(!sid||sid==='run'||sid==='mimi'||sid==='c0') return false;
   if(s.name==='inherit'&&(s.profile_ref==='inherit'||s.declaration_source==='mimi_orchestration.execution_profiles')) return false;
   return true;
  });
  if(configuredSeats.length){
   for(const s of configuredSeats){
    const id=String(s.seat_id||s.id);
    if(seenIds.has(id)) continue;
    seenIds.add(id);
    const rawState=String(s.status||'idle').toLowerCase()==='busy'?'running':'idle';
    const wanziSpec=resolveWanziExpression(rawState,normalizeWanziSpec(s.wanzi||s.avatar_spec,id));
    const sub=String(s.purpose||s.model||(en?'Standby':'待命'));
    entries.push({id,name:String(s.name||id),sub,rowAct:'view',current:view===id,wanziSpec});
   }
  }else if(ctx.fixture){
   for(const b of BOTS){
    if(b.id==='mimi'||b.id==='c0'||(b.kind!=='w'&&b.kind!=='seat')) continue;
    if(seenIds.has(b.id)) continue;
    seenIds.add(b.id);
    const st=b.st==='busy'?'running':b.st==='ok'?'done':b.st==='bad'?'blocked':'idle';
    const wanziSpec=resolveWanziExpression(st,normalizeWanziSpec(b.wanzi||b.avatar_spec,b.id));
    const sub=b.act||b.model||(en?'Standby':'待命');
    entries.push({id:b.id,name:b.name,sub,rowAct:'view',current:view===b.id,wanziSpec});
   }
  }
 }
 return entries;
}
 function renderList(){
 const todo=decisions();
 renderBrand(todo);
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const listEl=$('#list');
 const deptSym=id=>({fin:'i-dept-fin',law:'i-dept-law',sec:'i-dept-sec',research:'i-dept-research'}[id]);
 const botSym=b=>deptSym(b.id)||(b.kind==='seat'?'d-'+(b.ico||'file'):b.id==='a3'?'i-nav-maint':b.id==='a2'?'i-nav-lib':b.id==='a1'?'i-nav-find':'i-nav-chat');
 const chat=(id,name,t,act='',sym='',opts={})=>{
  const pinned=!!opts.pinned;
  const attention=!!(opts.unread||opts.attention);
  const idx=Number.isFinite(opts.pinIdx)?opts.pinIdx:-1;
  const count=Number.isFinite(opts.pinCount)?opts.pinCount:0;
  const pinLabel=pinned?(en?'Unpin':'取消置顶'):(en?'Pin':'置顶');
  const pinIcon=pinned?'×':'↑';
  const rowCls=pinned?'rs-chat rs-chat--pinned':'rs-chat rs-chat--title';
  const rowKey=(pinned?'pin:':'recent:')+id;
  const secondaryInfo=[act,t].filter(Boolean).join(' · ');
  const ariaFull=secondaryInfo?`${name}，${secondaryInfo}`:name;
  const orderCtrls=pinned?`<span class="rs-pin-actions">${idx>0?`<button type="button" class="rs-pin-act" data-act="pin-up" data-id="${esc(id)}" aria-label="${esc(en?'Move pinned item up':'上移置顶')}">↑</button>`:''}${idx>=0&&idx<count-1?`<button type="button" class="rs-pin-act" data-act="pin-down" data-id="${esc(id)}" aria-label="${esc(en?'Move pinned item down':'下移置顶')}">↓</button>`:''}<button type="button" class="rs-pin-act rs-pin-btn" data-act="pin-toggle" data-id="${esc(id)}" aria-pressed="true" title="${esc(pinLabel)}" aria-label="${esc(pinLabel)}">${pinIcon}</button></span>`:`<button type="button" class="rs-pin-act rs-pin-btn" data-act="pin-toggle" data-id="${esc(id)}" aria-pressed="false" title="${esc(pinLabel)}" aria-label="${esc(pinLabel)}">${pinIcon}</button>`;
  const actSpan=act?`<small class="rs-secondary${pinned||attention?'':' rs-hover-reveal'}">${esc(act)}</small>`:'';
  return `<div class="rs-row" data-list-key="${esc(rowKey)}"><button class="${rowCls}" data-act="view" data-id="${esc(id)}" aria-current="${view===id}" aria-label="${esc(ariaFull)}" title="${esc(secondaryInfo||name)}"><span class="rs-ic">${attention?'<i class="rs-attn" aria-hidden="true"></i>':''}<svg class="ico"><use href="#${(view===id&&(!sym||sym==='i-nav-chat'))?'i-nav-chat-active':(sym||(id.startsWith('g')?'i-nav-group':'i-nav-chat'))}"/></svg></span><span class="rs-meta"><b>${esc(name)}</b>${actSpan}</span>${t?`<time class="rs-time">${esc(t)}</time>`:''}</button>${orderCtrls}</div>`;
 };
 if(q){
  const customHit=loadCustomAgents().filter(a=>match((a.name||'')+(a.act||'')+(a.model||'')+(a.role||''))).map(a=>chat(a.id,a.name||a.id,'',a.act||a.model||'','i-nav-chat'));
  const hit=[...SIDES.filter(x=>match(x.name+x.act)).map(x=>chat(x.id,x.name,x.t,x.act,'i-nav-chat',{unread:false})),...GROUPS.filter(g=>match(g.name+g.act)).map(g=>chat(g.id,g.name,g.t,g.act,'i-nav-group')),
   ...customHit,
   ...(ctx.fixture?BOTS:[]).filter(b=>b.kind!=='w'&&b.id!=='mimi'&&match(b.name+b.act+(b.model||''))).map(b=>chat(b.id,b.name,b.t,b.act,botSym(b)))];
  const sh=`<div data-list-key="search">${hit.length?hit.join(''):`<div class="rs-none">${L(`没找到“${q}”`,`No results for “${q}”`)}</div>`}</div>`;
  if(!patchSidebarList(listEl,sh)){ if(listEl) listEl.dataset.keyed='1'; listEl.innerHTML=sh; }
  ctx.emit?.('shell:render-list',{element:listEl});
  scheduleSyncShellState();
  return;
 }
 const renderAgentsLayer=()=>{
  const items=buildSidebarAgentEntries();
  const rows=items.length
   ? items.map(item=>`<button type="button" class="rs-agent-row" data-list-key="agent:${esc(item.id)}" data-act="${item.rowAct}" data-id="${esc(item.id)}"${item.workerId?` data-worker-id="${esc(item.workerId)}"`:''} aria-current="${String(item.current)}" aria-label="${esc(item.name+(item.sub?'，'+item.sub:''))}" title="${esc(item.name+(item.sub?' · '+item.sub:''))}"><span class="rs-agent-av" aria-hidden="true">${renderWanziAvatarHTML(item.wanziSpec,{size:22,assetBase:'/web/assets/wanzi',label:item.name,avatarId:`sidebar-agent:${item.id}`})}</span><span class="rs-agent-meta"><b class="rs-agent-name">${esc(item.name)}</b><small class="rs-agent-sub">${esc(item.sub)}</small></span></button>`).join('')
   : `<p class="rs-agents-empty">${esc(en?'Click + to create an agent':'点击 + 创建智能体')}</p>`;
  return `<section class="rs-layer-agents" data-list-key="agents" aria-label="${esc(en?'Agents & Workers':'智能体与 Worker')}"><div class="rs-sec-head rs-agents-head"><span>${esc(en?'Agents':'智能体')}</span><button type="button" class="rs-agents-add" data-act="open-agent-creator" aria-label="${esc(en?'New Agent':'新建 Agent')}" title="${esc(en?'New Agent':'新建 Agent')}">${ic('plus','ico s')}</button></div><div class="rs-agents-list">${rows}</div></section>`;
 };
 const tile=(act,id,ico,tone,name,n,hot,current)=>`<button class="rs-tile" data-act="${act}"${id?` data-id="${id}"`:''} data-tone="${tone}" aria-current="${current}" aria-label="${name}${n?'，'+n:''}"><span class="rs-tile-ic">${ic(ico,'ico')}</span><span class="l">${name}</span><span class="n${hot?' hot':''}">${n||''}</span></button>`;
 const running=TASKS.filter(t=>typeof t.at==='number'?t.at<5:!['ACCEPTED','CANCELLED'].includes(t.state)).length, unread=FEED.filter(f=>f.unread).length;
 const inTasks=view==='c0'||panelSub==='workers';
 const rawTalkItems=[
  ...SIDES.map(x=>({id:x.id,name:x.name,t:x.t,act:x.act,sym:'i-nav-chat',unread:!!x.unread,attention:!!x.attention})),
  ...GROUPS.filter(g=>g.id!=='g1').map(g=>({id:g.id,name:g.name,t:g.t,act:g.act,sym:'i-nav-group',unread:!!g.unread,attention:!!g.attention}))
 ];
 const seenTalkIds=new Set();
 const allTalkItems=rawTalkItems.filter(item=>{ if(!item.id||seenTalkIds.has(item.id)) return false; seenTalkIds.add(item.id); return true; });
 const talkMap=new Map(allTalkItems.map(item=>[item.id,item]));
 const pinnedIds=loadPinnedIds().filter(id=>talkMap.has(id));
 const pinnedSet=new Set(pinnedIds);
 const pinnedTalks=pinnedIds.map((id,idx)=>{ const x=talkMap.get(id); return chat(x.id,x.name,x.t,x.act,x.sym,{pinned:true,pinIdx:idx,pinCount:pinnedIds.length,unread:x.unread,attention:x.attention}); });
 const recentTalks=allTalkItems.filter(x=>!pinnedSet.has(x.id)).map(x=>chat(x.id,x.name,x.t,x.act,x.sym,{pinned:false,unread:x.unread,attention:x.attention}));
 if(!isSmall()){
  const workshopId='c0';
  const desktopTile=(navKey,act,id,ico,tone,name,n,hot,current,extraAttr='')=>`<button type="button" class="rs-tile" data-desktop-nav="${navKey}"${act?` data-act="${act}"`:''}${id?` data-id="${id}"`:''}${extraAttr} data-tone="${tone}" aria-current="${current}" aria-label="${esc(name+(n?'，'+n:''))}"><span class="rs-tile-ic">${ic(ico,'ico')}</span><span class="l">${esc(name)}</span><span class="n${hot?' hot':''}">${n||''}</span></button>`;
  const mimiLabel=en?'Mimi':'秘秘';
  const workshopLabel=en?'Workshop':'工坊';
  const libraryLabel=en?'Library':'资料库';
  const capLabel=en?'Capabilities':'能力';
  const moreLabel=en?'More':'更多';
  const newChatLabel=en?'New chat':'新建对话';
  let h=`<div class="rs-layer-new" data-list-key="new-chat"><button type="button" class="rs-nav rs-new-chat" data-act="new-group" data-desktop-new-chat aria-label="${esc(newChatLabel)}">${ic('new','ico')}<span class="l">${esc(newChatLabel)}</span></button></div>`;
  h+=`<div class="rs-layer-primary" data-list-key="primary"><div class="rs-tiles desktop-primary-nav">`;
  const mimiActive=isMimiView()&&!mimiOpen;
  h+=desktopTile('mimi','view','mimi',mimiActive?'nav-chat-active':'nav-chat','blue',mimiLabel,todo.length,todo.length>0,mimiActive&&!capabilityCenterOpen);
  h+=desktopTile('workshop','view',workshopId,inTasks?'nav-tasks-active':'nav-tasks','indigo',workshopLabel,running,false,inTasks&&!capabilityCenterOpen);
  h+=desktopTile('library','view','a2','nav-lib','teal',libraryLabel,0,false,view==='a2'&&!capabilityCenterOpen);
  h+=desktopTile('capabilities','','','grid','amber',capLabel,0,false,capabilityCenterOpen,' data-open-capabilities');
  h+=`</div>`;
  if(inTasks){
   const runCount=WORKERS.filter(w=>w.st==='run').length;
   h+=`<div class="rs-subs"><button class="wsum rs-sub" data-act="workers" aria-current="${panelSub==='workers'}"><span class="t"><b>${WORKERS.length?L(`${WORKERS.length} 个 worker`,`${WORKERS.length} workers`):L('暂无运行中的 Worker','No active workers')}</b><span class="s">${WORKERS.length?L(`${runCount} 在跑`,`${runCount} running`):L('任务开始后显示','Appears when tasks run')}</span></span></button></div>`;
  }
  if(!isMigrationHintDismissed()){
   h+=`<div class="rs-onboard-hint" data-onboarding-migration><button type="button" class="rs-onboard-link" data-act="open-import-migration">${L('导入已有 AI 环境','Import existing AI setup')}</button><button type="button" class="rs-onboard-dismiss" data-dismiss-migration-hint ${A('隐藏导入提示','Hide import hint')} title="${en?'Hide':'隐藏'}">${ic('close','ico s')}</button></div>`;
  }
  const showAgentsInSidebar=inTasks||isWorkshopWorkspace();
  const moreOpen=owner?.dataset?.act==='desktop-more'&&menu.classList.contains('open');
  h+=`<button type="button" class="rs-nav rs-desktop-more" data-act="desktop-more" aria-haspopup="menu" aria-expanded="${String(moreOpen)}">${ic('dots','ico')}<span class="l">${esc(moreLabel)}</span></button></div>`;
  if(showAgentsInSidebar) h+=renderAgentsLayer();
  if(pinnedTalks.length){
   h+=`<section class="rs-layer-pinned" data-list-key="pinned" aria-label="${esc(en?'Pinned':'置顶')}"><div class="rs-when rs-pin-head">${en?'Pinned':'置顶'}</div><div class="rs-pin-list">${pinnedTalks.join('')}</div></section>`;
  }
  if(recentTalks.length){
   h+=`<section class="rs-layer-recent" data-list-key="recent" aria-label="${esc(en?'Recent conversations':'最近对话')}"><div class="rs-when">${en?'Recent conversations':'最近对话'}</div><div class="rs-recent-list">${recentTalks.join('')}</div></section>`;
  }
  if(patchSidebarList(listEl,h)){ syncWanziActivityTransitions(listEl); ctx.emit?.('shell:render-list',{element:listEl}); scheduleSyncShellState(); return; }
  if(listEl) listEl.dataset.keyed='1';
  $('#list').innerHTML=h;
  syncWanziActivityTransitions(listEl);
  ctx.emit?.('shell:render-list',{element:listEl});
  scheduleSyncShellState();
  return;
 }
 if(!ctx.fixture){
  const mimiLabel=en?'Mimi':'秘秘';
  const workshopLabel=en?'Workshop':'工坊';
  const libraryLabel=en?'Library':'资料库';
  const capLabel=en?'Capabilities':'能力';
  const mimiActive=isMimiView()&&!mimiOpen&&!capabilityCenterOpen;
  const mobileTile=(navKey,act,id,ico,tone,name,n,hot,current,extraAttr='')=>`<button type="button" class="rs-tile" data-desktop-nav="${navKey}"${act?` data-act="${act}"`:''}${id?` data-id="${id}"`:''}${extraAttr} data-tone="${tone}" aria-current="${current}" aria-label="${esc(name+(n?'，'+n:''))}"><span class="rs-tile-ic">${ic(ico,'ico')}</span><span class="l">${esc(name)}</span><span class="n${hot?' hot':''}">${n||''}</span></button>`;
  let h=`<div class="rs-layer-primary" data-list-key="primary"><div class="rs-tiles slim-tiles desktop-primary-nav">`;
  h+=mobileTile('mimi','view','mimi',mimiActive?'nav-chat-active':'nav-chat','blue',mimiLabel,todo.length,todo.length>0,mimiActive);
  h+=mobileTile('workshop','view','c0',inTasks?'nav-tasks-active':'nav-tasks','indigo',workshopLabel,running,false,inTasks&&!capabilityCenterOpen);
  h+=mobileTile('library','view','a2','nav-lib','teal',libraryLabel,0,false,view==='a2'&&!capabilityCenterOpen);
  h+=mobileTile('capabilities','','','grid','amber',capLabel,0,false,capabilityCenterOpen,' data-open-capabilities');
  const showAgentsInSidebar=inTasks||isWorkshopWorkspace();
  h+=`</div></div>`;
  if(showAgentsInSidebar) h+=renderAgentsLayer();
  if(pinnedTalks.length){
   h+=`<section class="rs-layer-pinned" data-list-key="pinned" aria-label="${esc(en?'Pinned':'置顶')}"><div class="rs-when rs-pin-head">${en?'Pinned':'置顶'}</div><div class="rs-pin-list">${pinnedTalks.join('')}</div></section>`;
  }
  if(recentTalks.length){
   h+=`<section class="rs-layer-recent" data-list-key="recent" aria-label="${esc(en?'Recent conversations':'最近对话')}"><div class="rs-when">${en?'Recent conversations':'最近对话'}</div><div class="rs-recent-list">${recentTalks.join('')}</div></section>`;
  }
  if(patchSidebarList(listEl,h)){ syncWanziActivityTransitions(listEl); ctx.emit?.('shell:render-list',{element:listEl}); scheduleSyncShellState(); return; }
  if(listEl) listEl.dataset.keyed='1';
  $('#list').innerHTML=h;
  syncWanziActivityTransitions(listEl);
  ctx.emit?.('shell:render-list',{element:listEl});
  scheduleSyncShellState();
  return;
 }
 let h=`<div class="rs-layer-primary" data-list-key="primary"><div class="rs-tiles">${tile('nav-today','','nav-today','blue',shellText('today'),todo.length,true,view==='mimi'&&mimiOpen)}${tile('view','c0',inTasks?'nav-tasks-active':'nav-tasks','indigo',shellText('tasks'),running,false,inTasks)}${tile('view','a1','nav-find','amber',shellText('discover'),unread,false,view==='a1')}${tile('view','a2','nav-lib','teal',shellText('library'),0,false,view==='a2')}</div>`;
 if(inTasks){
  const run=WORKERS.filter(w=>w.st==='run').length;
  h+=`<div class="rs-subs"><button class="wsum rs-sub" data-act="workers" aria-current="${panelSub==='workers'}"><span class="t"><b>${L(`${WORKERS.length} 个 worker`,`${WORKERS.length} workers`)}</b><span class="s">${L(`${run} 在跑`,`${run} running`)}</span></span></button></div>`;
 }
 h+=`<button class="rs-nav" type="button" data-open-capabilities><svg class="ico"><use href="#i-grid"/></svg>${en?'Capabilities':'能力中心'}</button>`;
 if(!isMigrationHintDismissed()){
  h+=`<div class="rs-onboard-hint" data-onboarding-migration><button type="button" class="rs-onboard-link" data-act="open-import-migration">${L('导入已有 AI 环境','Import existing AI setup')}</button><button type="button" class="rs-onboard-dismiss" data-dismiss-migration-hint ${A('隐藏导入提示','Hide import hint')} title="${en?'Hide':'隐藏'}">${ic('close','ico s')}</button></div>`;
 }
 h+=`<button class="rs-nav" data-act="attachment-link"><svg class="ico"><use href="#i-file"/></svg>${en?'Collect link':'收取链接'}</button></div>`;
 h+=renderAgentsLayer();
 if(pinnedTalks.length){
  h+=`<section class="rs-layer-pinned" data-list-key="pinned" aria-label="${esc(en?'Pinned':'置顶')}"><div class="rs-when rs-pin-head">${en?'Pinned':'置顶'}</div><div class="rs-pin-list">${pinnedTalks.join('')}</div></section>`;
 }
 if(recentTalks.length){
  h+=`<section class="rs-layer-recent" data-list-key="recent" aria-label="${esc(en?'Recent conversations':'最近对话')}"><div class="rs-when">${en?'Recent conversations':'最近对话'}</div><div class="rs-recent-list">${recentTalks.join('')}</div></section>`;
 }
 const fixBot=bot('a3');
 if(fixBot&&fixBot.id){
  h+=`<div data-list-key="work"><div class="rs-sec-head"><span>${L('做事','Work')}</span></div>`+`<button class="rs-dept" data-act="view" data-id="a3" aria-current="${view==='a3'}"><span class="rs-ic"><svg class="ico"><use href="#i-nav-maint"/></svg></span><span class="rs-meta"><b>${esc(fixBot.name)}<i class="rs-dot" style="background:${ST[fixBot.st]||'var(--rest)'}"></i></b>${fixBot.act?`<small>${esc(fixBot.act)}</small>`:''}</span><time>${esc(fixBot.t||'')}</time></button></div>`;
 }
 const depts=['fin','law','sec','research'].map(bot).filter(Boolean);
 if(depts.length){
  h+=`<div data-list-key="depts"><div class="rs-sec-head"><span>${L('部门','Departments')}</span><button class="rs-sec-link" data-act="view" data-id="org" aria-current="${view==='org'}">${L('组织图','Org map')}</button></div>`;
  h+=depts.map(d=>`<button class="rs-dept" data-act="view" data-id="${d.id}" aria-current="${view===d.id}"><span class="rs-ic"><svg class="ico"><use href="#${botSym(d)}"/></svg></span><span class="rs-meta"><b>${esc(d.name)}<i class="rs-dot" style="background:${ST[d.st]||'var(--rest)'}"></i></b>${d.act?`<small>${esc(d.act)}</small>`:''}</span><time>${esc(d.t||'')}</time></button>`).join('')+`</div>`;
 }
 if(patchSidebarList(listEl,h)){ ctx.emit?.('shell:render-list',{element:listEl}); scheduleSyncShellState(); return; }
 if(listEl) listEl.dataset.keyed='1';
 $('#list').innerHTML=h;
 ctx.emit?.('shell:render-list',{element:listEl});
 scheduleSyncShellState();
}
function ensureMobileNewChatBtn(){
 const tools=$('.head .tools'); if(!tools) return null;
 let btn=tools.querySelector('.mobile-new-chat-btn');
 if(!btn){
  btn=document.createElement('button');
  btn.type='button';
  btn.className='ghost mobile-new-chat-btn';
  btn.dataset.act='mobile-new-chat';
  btn.innerHTML=ic('new','ico');
  const pbtn=tools.querySelector('#pbtn');
  if(pbtn&&typeof tools.insertBefore==='function') tools.insertBefore(btn,pbtn);
  else tools.append(btn);
 }
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 btn.setAttribute('aria-label',en?'New chat':'新建对话');
 btn.title=en?'New chat':'新建对话';
 return btn;
}
function renderHead(){
 ensureMobileNewChatBtn();
 const small=isSmall();
 if(view==='org'){ $('#ident').innerHTML=`<span class="t"><b>${L("组织","Organization")}</b><small>${L(`${SEATS.length-1} 个岗位 · ${SEATS.reduce((a,x)=>a+tempsOf(x.id),0)} 个临时 agent 在跑`,`${SEATS.length-1} seats · ${SEATS.reduce((a,x)=>a+tempsOf(x.id),0)} temporary agents running`)}</small></span>`; return }
 if(view==='a2'){ $('#ident').innerHTML=`<span class="t"><b>${L("资料库","Library")}</b><small>${L("会话附件、工作区文件与同步文献","Attachments, workspace files & synced papers")}</small></span>`; return }
 const g=grp(view), b=bot(view);
 if(isMimiView()){
  const sd=side(view), m=MOOD[mood], name=sd?sd.name:'秘秘';
  if(small){
   $('#ident').innerHTML=`<button type="button" class="mobile-model-pill" data-act="desktop-model-picker" aria-haspopup="menu"><b>${esc(name)}</b><span class="pill-caret" aria-hidden="true">▾</span><small class="sr">${L(m[0],'Available')}</small></button>`;
  }else{
   $('#ident').innerHTML=`<span class="t"><b>${esc(name)}</b><small><span class="dot" style="background:${m[1]}"></span>${L(m[0],({idle:"Available",thinking:"Thinking",searching:"Searching",listening:"Listening",writing:"Writing",waiting:"Waiting for you",found:"Found",done:"Done",sleeping:"Resting"})[mood]||m[0])}</small></span>`;
  }
  $('#input').placeholder='给秘秘发消息';
  return;
 }
 if(g){ const hasW=g.members.some(m=>bot(m).kind==='w'); $('#ident').innerHTML=`${hasW?`<span class="halo">${stackOf(g,1)}</span>`:''}<span class="t"><b>${esc(g.name)}</b><small>${g.id==='g1'?(g.act==='尚未连接'&&!ctx.fixture?L('待命','Standby'):esc(g.act)):g.members.map(m=>esc(bot(m).name)).join('、')}</small></span>`; $('#input').placeholder=g.id==='g1'?'交代任务，@ 谁':'在'+g.name+'里派活，@ 谁'; }
 else { $('#ident').innerHTML=`${b.kind==='mimi'?'':markOf(b,42)}<span class="t"><b>${esc(b.name)}${b.model?`<span class="model">${esc(b.model)}</span>`:''}</b><small><span class="dot" style="background:${ST[b.st]}"></span>${b.act==='尚未连接'&&!ctx.fixture?L('待命','Standby'):esc(b.act)}</small></span>`; $('#input').placeholder='给'+b.name+'派活或问进度'; }
}
function renderPools(){}

/* ================= 生成式界面（mimi-ui，示例） =================
   秘秘在回复里写受限标记：组件目录里的标签 + {表达式}。这里做四件事：
   1. 容错解析：流式时切到最后一个完整标签，没闭合的元素先画出来；
   2. 按目录校验：不认识的组件、属性去掉，记进诊断；
   3. 渲染并就地打补丁：滑块、勾选、单选的状态留在前端，不调模型；只有按钮的 turn 回到秘秘；
   4. 降级：同一份标记转成纯文字，给企业微信用。
   表达式只走下面的小求值器，不用 eval。目录不够用时才用 <App>，放进没有同源权限的沙箱 iframe。 */
const GU_CAT={
 Card:{p:{title:'s',sub:'s',tone:['plain','ok','warn']}},
 Row:{p:{}},
 Stat:{p:{label:'s',value:'s',sub:'s',tone:['plain','ok','warn']},need:['label','value']},
 Text:{p:{muted:'b'}},
 Slider:{p:{name:'id',label:'s',min:'n',max:'n',step:'n',value:'n',unit:'s'},need:['name']},
 Choice:{p:{name:'id',label:'s',options:'s',value:'s'},need:['name','options']},
 Checklist:{p:{name:'id'},need:['name']},
 Item:{p:{done:'b',sub:'s'}},
 Table:{p:{cols:'s'},need:['cols']},
 Tr:{p:{hl:'b'}},
 Bars:{p:{unit:'s'}},
 Bar:{p:{label:'s',value:'n'},need:['label','value']},
 If:{p:{test:'x'},need:['test']},
 Actions:{p:{}},
 Button:{p:{turn:'s',copy:'s',primary:'b'}},
 App:{p:{height:'n'},raw:1}};
const GU_FN={ceil:Math.ceil,floor:Math.floor,round:(x,d=0)=>Math.round(x*10**d)/10**d,min:Math.min,max:Math.max,abs:Math.abs};
const GU_H={};
const own=(o,k)=>o!=null&&typeof o==='object'&&Object.prototype.hasOwnProperty.call(o,k);

function guEval(src,S){
 const T=src.match(/\d+(?:\.\d+)?|[A-Za-z_][\w.]*|>=|<=|==|!=|&&|\|\||"[^"]*"|'[^']*'|[-+*/%()<>,!?:]/g)||[];
 if(T.join('').replace(/\s+/g,'')!==src.replace(/\s+/g,'')||!T.length) throw 0;
 let p=0; const pk=()=>T[p], nx=()=>T[p++];
 const prim=()=>{ const t=nx(); if(t==null) throw 0;
  if(t==='('){ const v=tern(); if(nx()!==')') throw 0; return v }
  if(/^\d/.test(t)) return +t;
  if(t[0]==='"'||t[0]==="'") return t.slice(1,-1);
  if(t==='true'||t==='false') return t==='true';
  if(/^[A-Za-z_]/.test(t)){
   if(pk()==='('){ nx(); if(!own(GU_FN,t)) throw 0; const args=[]; if(pk()!==')'){ args.push(tern()); while(pk()===','){ nx(); args.push(tern()) } } if(nx()!==')') throw 0; return GU_FN[t](...args) }
   const v=t.split('.').reduce((o,k)=>own(o,k)?o[k]:undefined,S); if(v===undefined||typeof v==='object') throw 0; return v }
  throw 0 };
 const un=()=>{ if(pk()==='-'){ nx(); return -un() } if(pk()==='!'){ nx(); return !un() } return prim() };
 const mul=()=>{ let v=un(); while(['*','/','%'].includes(pk())){ const o=nx(), r=un(); v=o==='*'?v*r:o==='/'?v/r:v%r } return v };
 const add=()=>{ let v=mul(); while(pk()==='+'||pk()==='-'){ const o=nx(), r=mul(); v=o==='+'?v+r:v-r } return v };
 const cmp=()=>{ let v=add(); while(['>','<','>=','<=','==','!='].includes(pk())){ const o=nx(), r=add(); v=o==='>'?v>r:o==='<'?v<r:o==='>='?v>=r:o==='<='?v<=r:o==='=='?v==r:v!=r } return v };
 const and=()=>{ let v=cmp(); while(pk()==='&&'){ nx(); const r=cmp(); v=v&&r } return v };
 const or=()=>{ let v=and(); while(pk()==='||'){ nx(); const r=and(); v=v||r } return v };
 const tern=()=>{ const c=or(); if(pk()==='?'){ nx(); const a=tern(); if(nx()!==':') throw 0; const b=tern(); return c?a:b } return c };
 const v=tern(); if(p<T.length) throw 0; if(typeof v==='number'&&!isFinite(v)) throw 0; return v }

/* 解析：允许半截输入。最后一个没写完的标签丢掉，没闭合的元素标 open */
function guTagEnd(s,i){ let q=null,d=0; for(let j=i+1;j<s.length;j++){ const c=s[j]; if(q){ if(c===q) q=null; continue } if(c==='"'||c==="'"){ q=c; continue } if(c==='{'){ d++; continue } if(c==='}'){ d--; continue } if(c==='>'&&d<=0) return j } return -1 }
function guAttrs(s){ const a={}, re=/([A-Za-z_][\w-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|\{([^}]*)\}))?/g; let m; while((m=re.exec(s))) a[m[1]]=m[2]!=null?m[2]:m[3]!=null?m[3]:m[4]!=null?{x:m[4]}:true; return a }
function guParse(src){
 const root={t:'#root',a:{},k:[]}, st=[root], D=[]; let i=0;
 const top=()=>st[st.length-1], text=s=>{ if(s) top().k.push({t:'#text',v:s}) };
 while(i<src.length){
  const lt=src.indexOf('<',i);
  if(lt<0){ let s=src.slice(i); const o=s.lastIndexOf('{'); if(o>s.lastIndexOf('}')) s=s.slice(0,o); text(s); break }
  text(src.slice(i,lt));
  if(!/[A-Za-z\/]/.test(src[lt+1]||'')){ if(lt+1>=src.length) break; text('<'); i=lt+1; continue }
  const gt=guTagEnd(src,lt); if(gt<0) break;
  const raw=src.slice(lt+1,gt).trim(); i=gt+1;
  if(raw[0]==='/'){ const nm=raw.slice(1).trim(), at=st.map(x=>x.t).lastIndexOf(nm); if(at>0) st.length=at; else D.push(`多余的结束标签 </${nm}>，已忽略`); continue }
  const self=raw.endsWith('/'), body=self?raw.slice(0,-1):raw, nm=body.match(/^[A-Za-z]\w*/)[0];
  const node={t:nm,a:guAttrs(body.slice(nm.length)),k:[]}; top().k.push(node);
  if(nm==='App'&&!self){ const end=src.indexOf('</App>',i); if(end<0){ node.raw=src.slice(i); node.open=true; i=src.length; break } node.raw=src.slice(i,end); i=end+6; continue }
  if(!self) st.push(node);
 }
 st.slice(1).forEach(x=>x.open=true);
 return {root,D} }

/* 校验：按目录清洗属性；key 用原始位置，流式变长时保持稳定 */
function guCheck(n,D,key){
 if(n.t==='#text') return n;
 const c=n.t==='#root'?{p:{}}:GU_CAT[n.t]; if(!c){ D.push(`不认识的组件 <${n.t}>，已去掉`); return null }
 const a={};
 for(const [p,v] of Object.entries(n.a)){ const ty=c.p[p]; let out, ok=ty!==undefined;
  if(ok){ if(Array.isArray(ty)){ ok=ty.includes(v); out=v }
   else if(ty==='s'){ ok=v!==true; out=v }
   else if(ty==='n'){ if(typeof v==='object') out=v; else { out=+v; ok=v!==true&&v!==''&&isFinite(out) } }
   else if(ty==='b'){ ok=v===true||v==='true'||v==='false'; out=v===true||v==='true' }
   else if(ty==='id'){ ok=typeof v==='string'&&/^[A-Za-z_]\w*$/.test(v); out=v }
   else if(ty==='x'){ ok=v!==true; out=typeof v==='object'?v.x:v } }
  if(ok) a[p]=out; else D.push(`<${n.t}> 的属性 ${p}${ty===undefined?' 不在目录里':' 值不合法'}，已去掉`) }
 const miss=(c.need||[]).filter(p=>!(p in a));
 if(miss.length){ if(!n.open) D.push(`<${n.t}> 缺 ${miss.join('、')}，这一块没画`); return null }
 const k=c.raw?[]:n.k.map((ch,i)=>guCheck(ch,D,key+'.'+i)).filter(Boolean);
 return {t:n.t,a,k,key,raw:n.raw,open:n.open,leaf:n.open&&!k.some(x=>x.open)} }

function guInit(n,S){
 if(n.t==='Slider'&&!own(S,n.a.name)){ const v=typeof n.a.value==='number'?n.a.value:typeof n.a.min==='number'?n.a.min:0; S[n.a.name]=v }
 if(n.t==='Choice'&&!own(S,n.a.name)){ const o=String(n.a.options).split('|').map(x=>x.trim()).filter(Boolean); S[n.a.name]=n.a.value&&o.includes(n.a.value)?n.a.value:o[0]||'' }
 if(n.t==='Checklist'){ const arr=S.__cl[n.a.name]=S.__cl[n.a.name]||[]; n.k.filter(x=>x.t==='Item').forEach((it,i)=>{ if(arr[i]===undefined) arr[i]=!!it.a.done }) }
 (n.k||[]).forEach(x=>guInit(x,S)) }
function guScope(S){ const o={}; Object.keys(S).forEach(k=>{ if(k!=='__cl') o[k]=S[k] }); Object.entries(S.__cl).forEach(([k,arr])=>{ const d=arr.filter(Boolean).length; o[k]={done:d,total:arr.length,left:arr.length-d} }); return o }

const guShow=v=>typeof v==='number'?(+v.toFixed(2)).toLocaleString('zh-CN'):typeof v==='boolean'?(v?'是':'否'):String(v);
function guX(X,e){ try{ return guEval(e,X.scope) }catch(_){ X.errs.add(`算不出 {${e}}`); return '…' } }
const guI=(s,X)=>String(s).replace(/\{([^{}]*)\}/g,(_,e)=>guShow(guX(X,e)));
const guV=(v,X)=>typeof v==='object'&&v?guX(X,v.x):typeof v==='string'?guI(v,X):v;
const guN=(v,X,d)=>{ const r=+guV(v,X); return v==null||!isFinite(r)?d:r };
const guTxt=n=>n.k.filter(x=>x.t==='#text').map(x=>x.v).join('').trim();
const guPend=n=>n.leaf?`<div class="gu-pend" data-k="${n.key}.p" aria-hidden="true"></div>`:'';
const guKids=(n,X)=>n.k.map(c=>guR(c,X)).join('')+guPend(n);
const guOn=(X,e)=>{ const v=guX(X,e); return v!=='…'&&!!v };
const guAttr=(X,n)=>`data-mid="${X.mid}" data-name="${esc(n.a.name)}"`;
const GU_R={
 Card:(n,X)=>`<section class="gu-card" data-k="${n.key}" data-tone="${n.a.tone||'plain'}">${n.a.title||n.a.sub?`<header>${n.a.title?`<b>${esc(guV(n.a.title,X))}</b>`:''}${n.a.sub?`<span>${esc(guV(n.a.sub,X))}</span>`:''}</header>`:''}${guKids(n,X)}</section>`,
 Row:(n,X)=>`<div class="gu-row" data-k="${n.key}">${guKids(n,X)}</div>`,
 Stat:(n,X)=>`<div class="gu-stat" data-k="${n.key}" data-tone="${n.a.tone||'plain'}"><span>${esc(guV(n.a.label,X))}</span><b>${esc(guV(n.a.value,X))}</b>${n.a.sub?`<small>${esc(guV(n.a.sub,X))}</small>`:''}</div>`,
 Text:(n,X)=>`<p class="gu-text${n.a.muted?' muted':''}" data-k="${n.key}">${esc(guI(guTxt(n),X))}</p>`,
 Slider:(n,X)=>{ const v=X.S[n.a.name], l=n.a.label?guV(n.a.label,X):n.a.name, u=n.a.unit?guV(n.a.unit,X):'';
  return `<label class="gu-slider" data-k="${n.key}"><span>${esc(l)}</span><input type="range" min="${guN(n.a.min,X,0)}" max="${guN(n.a.max,X,10)}" step="${guN(n.a.step,X,1)}" value="${v}" data-gu-slider ${guAttr(X,n)} aria-label="${esc(l)}"${X.live?' disabled':''}><output>${esc(guShow(v)+u)}</output></label>` },
 Choice:(n,X)=>{ const o=String(guV(n.a.options,X)).split('|').map(x=>x.trim()).filter(Boolean), cur=X.S[n.a.name], l=n.a.label?guV(n.a.label,X):'';
  return `<div class="gu-choice" data-k="${n.key}">${l?`<span>${esc(l)}</span>`:''}<div class="gu-seg" role="group" aria-label="${esc(l||n.a.name)}">${o.map(x=>`<button type="button" data-k="${n.key}:${esc(x)}" data-act="gu-pick" ${guAttr(X,n)} data-v="${esc(x)}" aria-pressed="${x===cur}"${X.live?' disabled':''}>${esc(x)}</button>`).join('')}</div></div>` },
 Checklist:(n,X)=>{ const arr=X.S.__cl[n.a.name]||[], it=n.k.filter(x=>x.t==='Item'), d=it.filter((_,i)=>arr[i]).length;
  return `<div class="gu-check" data-k="${n.key}"><div class="gu-ch-h"><span>${d}/${it.length} 完成</span><div class="gu-meter"><i style="--w:${it.length?(d/it.length*100).toFixed(1):0}%"></i></div></div>${it.map((x,i)=>`<button type="button" class="gu-item" role="checkbox" aria-checked="${!!arr[i]}" data-k="${x.key}" data-act="gu-tick" ${guAttr(X,n)} data-i="${i}"${X.live?' disabled':''}><span class="box">${ic('check')}</span><span class="tx"><b>${esc(guI(guTxt(x),X))}</b>${x.a.sub?`<small>${esc(guV(x.a.sub,X))}</small>`:''}</span></button>`).join('')}${guPend(n)}</div>` },
 Item:(n,X)=>`<p class="gu-text" data-k="${n.key}">· ${esc(guI(guTxt(n),X))}</p>`,
 Table:(n,X)=>{ const c=String(guV(n.a.cols,X)).split('|'), rows=n.k.filter(x=>x.t==='Tr');
  return `<div class="gu-tw" data-k="${n.key}"><table><thead><tr>${c.map(x=>`<th>${esc(x.trim())}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr class="${r.a.hl?'hl':''}" data-k="${r.key}">${guI(guTxt(r),X).split('|').map(x=>`<td>${esc(x.trim())}</td>`).join('')}</tr>`).join('')}</tbody></table>${guPend(n)}</div>` },
 Tr:(n,X)=>`<p class="gu-text" data-k="${n.key}">${esc(guI(guTxt(n),X))}</p>`,
 Bars:(n,X)=>{ const bs=n.k.filter(x=>x.t==='Bar'), v=bs.map(b=>guN(b.a.value,X,0)), mx=Math.max(1,...v), u=n.a.unit?guV(n.a.unit,X):'';
  const fmtBar=val=>{ const s=guShow(val); if(!u) return s; return /^[¥$€£￥]/.test(u)?u+s:s+(u.startsWith(' ')?u:' '+u); };
  return `<div class="gu-bars" data-k="${n.key}">${bs.map((b,i)=>`<div class="gu-bar" data-k="${b.key}"><span>${esc(guV(b.a.label,X))}</span><span class="tr"><i style="--w:${(v[i]/mx*100).toFixed(1)}%"></i></span><b>${esc(fmtBar(v[i]))}</b></div>`).join('')}${guPend(n)}</div>` },
 Bar:()=>'',
 If:(n,X)=>`<div class="gu-if" data-k="${n.key}">${guOn(X,n.a.test)?guKids(n,X):''}</div>`,
 Actions:(n,X)=>`<div class="gu-acts" data-k="${n.key}">${guKids(n,X)}</div>`,
 Button:(n,X)=>{ X.acts[n.key]={turn:n.a.turn!=null?guV(n.a.turn,X):null,copy:n.a.copy!=null?guV(n.a.copy,X):null};
  return `<button type="button" class="gu-btn${n.a.primary?' primary':''}" data-k="${n.key}" data-act="gu-btn" data-mid="${X.mid}"${X.live||n.open?' disabled':''}>${esc(guI(guTxt(n),X)||'好')}</button>` },
 App:(n,X)=>{ if(n.open) return `<div class="gu-app-wait" data-k="${n.key}">在写小工具…</div>`;
  const h=GU_H[X.mid+n.key]||guN(n.a.height,X,160);
  return `<iframe class="gu-app" data-k="${n.key}" title="秘秘写的小工具" sandbox="allow-scripts" referrerpolicy="no-referrer" style="height:${h}px" srcdoc="${esc(guDoc(n.raw))}"></iframe>` }};
function guR(n,X){
 if(n.t==='#text'){ const s=n.v.trim(); return s?`<p class="gu-text">${esc(guI(s,X))}</p>`:'' }
 try{ return GU_R[n.t](n,X) }catch(e){ X.errs.add(`<${n.t}> 没画出来`); return `<div class="gu-err" data-k="${n.key}">这一块没画出来</div>` } }
function guDoc(raw){ const cs=getComputedStyle(document.documentElement), vars=['--ink','--ink-2','--ink-3','--sheet','--mist','--mist-2','--line','--font'].map(v=>`${v}:${cs.getPropertyValue(v)}`).join(';');
 return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"><style>:root{${vars}}html,body{margin:0;background:transparent;color:var(--ink);font-family:var(--font)}</style></head><body>${raw}<script>new ResizeObserver(()=>parent.postMessage({gu:'h',h:document.documentElement.scrollHeight},'*')).observe(document.documentElement)<\/script></body></html>` }

function guBuild(m){
 const {root:r,D}=guParse(m.ui.src), root=guCheck(r,D,'k'); guInit(root,m.ui.S);
 const X={mid:m.id,S:m.ui.S,scope:guScope(m.ui.S),errs:new Set(),acts:{},live:!m.ui.done};
 return {root,X,D} }
function guHTML(m){ const {root,X,D}=guBuild(m); const inner=root.k.map(c=>guR(c,X)).join('')+(m.ui.done?'':guPend({leaf:1,key:'k'}));
 m.ui.acts=X.acts; m.ui.diag=[...new Set([...D,...X.errs])]; return `<div class="gu" data-gu="${m.id}"${ctx.fixture?' data-genui-motion="true"':''}>${inner}</div>` }
function guPlain(n,X,o){ const V=v=>guShow(guV(v,X)), kids=()=>n.k.forEach(c=>guPlain(c,X,o));
 switch(n.t){
  case '#root': case 'Row': kids(); break;
  case '#text': { const s=n.v.trim(); if(s) o.push(guI(s,X)); break }
  case 'Card': o.push(`**${n.a.title?V(n.a.title):''}**${n.a.sub?' · '+V(n.a.sub):''}`); kids(); o.push(''); break;
  case 'Stat': o.push(`${V(n.a.label)}：${V(n.a.value)}${n.a.sub?'（'+V(n.a.sub)+'）':''}`); break;
  case 'Text': case 'Item': case 'Tr': o.push(guI(guTxt(n),X)); break;
  case 'Slider': o.push(`${n.a.label?V(n.a.label):n.a.name}：${guShow(X.S[n.a.name])}${n.a.unit?V(n.a.unit):''}`); break;
  case 'Choice': { const opts=String(guV(n.a.options,X)).split('|').map(x=>x.trim()).filter(Boolean); o.push(`${n.a.label?V(n.a.label)+'：':''}${X.S[n.a.name]}（可选：${opts.join(' / ')}）`); break }
  case 'Checklist': { const arr=X.S.__cl[n.a.name]||[]; n.k.filter(x=>x.t==='Item').forEach((it,i)=>o.push(`- [${arr[i]?'x':' '}] ${guI(guTxt(it),X)}${it.a.sub?'（'+V(it.a.sub)+'）':''}`)); break }
  case 'Table': { const c=String(guV(n.a.cols,X)).split('|').map(x=>x.trim()); o.push('| '+c.join(' | ')+' |','|'+c.map(()=>' --- |').join('')); n.k.filter(x=>x.t==='Tr').forEach(r=>o.push('| '+guI(guTxt(r),X).split('|').map(x=>x.trim()).join(' | ')+' |')); break }
  case 'Bars': { const u=n.a.unit?V(n.a.unit):''; n.k.filter(x=>x.t==='Bar').forEach(b=>o.push(`- ${V(b.a.label)}：${u}${V(b.a.value)}`)); break }
  case 'If': if(guOn(X,n.a.test)) kids(); break;
  case 'Actions': { const b=n.k.filter(x=>x.t==='Button').map(x=>guI(guTxt(x),X)); if(b.length) o.push('可以回我：'+b.map(x=>'「'+x+'」').join(' ')); break }
  case 'App': o.push('（这里有个小工具，要在面板里打开才能用）'); break }
 return o }
function guPlainText(m){ const {root,X}=guBuild(m); return ((m.text?m.text+'\n\n':'')+guPlain(root,X,[]).join('\n')).replace(/\n{3,}/g,'\n\n').trim()+'\n\n（在面板里打开可以直接点）' }

/* 打补丁：同标签、同 data-k 的节点原地改属性，其余新建或替换；正在拖的滑块不动它的值 */
function guMorph(a,b,ops){
 for(const {name} of [...a.attributes]) if(!b.hasAttribute(name)){ a.removeAttribute(name); ops.set++ }
 for(const {name,value} of [...b.attributes]) if(a.getAttribute(name)!==value){ a.setAttribute(name,value); ops.set++ }
 if(a.tagName==='INPUT'){ if(document.activeElement!==a&&a.value!==b.value) a.value=b.value; return }
 if(a.tagName==='IFRAME') return;
 const B=[...b.childNodes], same=(x,y)=>x.nodeType===y.nodeType&&(x.nodeType!==1||(x.tagName===y.tagName&&x.dataset.k===y.dataset.k));
 B.forEach((bn,i)=>{ const an=a.childNodes[i];
  if(!an){ a.appendChild(bn); ops.create++ }
  else if(same(an,bn)){ if(an.nodeType===1) guMorph(an,bn,ops); else if(an.data!==bn.data){ an.data=bn.data; ops.set++ } }
  else { a.replaceChild(bn,an); ops.place++ } });
 while(a.childNodes.length>B.length){ a.lastChild.remove(); ops.remove++ } }
function guPaint(m){ const el=thread.querySelector(`[data-gu="${m.id}"]`)||document.getElementById('desktop-genui-modal')?.querySelector(`[data-gu="${m.id}"]`); if(!el){ if((THREADS[view]||[]).includes(m)) renderThread(); return }
 const tmp=document.createElement('div'); tmp.innerHTML=guHTML(m); const ops={create:0,set:0,place:0,remove:0}; guMorph(el,tmp.firstElementChild,ops); m.ui.ops=ops; m.ui.ticks=(m.ui.ticks||0)+1 }
const guMsg=id=>Object.values(THREADS).flat().find(x=>x.id===id);
function guSrcHTML(m){ const tab=m.ui.tab||'src', o=m.ui.ops||{create:0,set:0,place:0,remove:0};
 const body=tab==='src'?m.ui.src:tab==='plain'?guPlainText(m):(m.ui.diag.length?m.ui.diag.map(d=>'· '+d).join('\n'):'没有问题')+`\n\n流式补丁 ${m.ui.ticks||0} 次；最近一次：新建 ${o.create} · 改 ${o.set} · 替换 ${o.place} · 删除 ${o.remove}\n控件状态留在前端：${JSON.stringify(guScope(m.ui.S))}`;
 return `<div class="gu-src"><div class="gu-tabs" role="tablist">${[['src','秘秘写的'],['plain','企业微信里'],['diag','诊断']].map(([k,l])=>`<button type="button" role="tab" aria-selected="${tab===k}" data-act="gu-tab" data-mid="${m.id}" data-v="${k}">${l}${k==='diag'&&m.ui.diag.length?` · ${m.ui.diag.length}`:''}</button>`).join('')}</div><pre>${esc(body)}</pre></div>` }
const guBlock=m=>guHTML(m)+(m.ui.show&&m.ui.done?guSrcHTML(m):'');
const guNew=(src,done)=>({src,done,S:{__cl:{}}});

async function guStream(tid,ex){
 setMood('writing'); const m=push(tid,{who:'mimi',text:ex.intro,ui:guNew('',false)});
 for(let p=0;p<ex.src.length;){ p=Math.min(ex.src.length,p+6+Math.floor(Math.random()*16)); m.ui.src=ex.src.slice(0,p); if(view===tid){ guPaint(m); bottom() } await wait(40) }
 m.ui.done=true; if(view===tid) renderThread() }

const GU_EX=[
 {re:/^(帮我)?(排|安排).*文献|文献计划/,intro:'按这周的目标排了一下，拖滑块能改节奏：',src:`<Card title="本周文献计划" sub="Doxa closure · 补两篇田野文献">
<Slider name="h" label="每天读" min="0.5" max="4" step="0.5" value="1.5" unit=" 小时"/>
<Row>
<Stat label="预计读完" value="{ceil(9/h)} 天"/>
<Stat label="本周还剩" value="5 天"/>
</Row>
<If test="ceil(9/h)>5"><Text muted>按这个节奏本周读不完，周日前只能读完第一篇。</Text></If>
<If test="ceil(9/h)<=5"><Text muted>周五前能读完，周末留给访谈提纲。</Text></If>
<Checklist name="todo">
<Item done>确定研究问题</Item>
<Item done>文献综述框架</Item>
<Item sub="约 4 小时">补第一篇田野文献</Item>
<Item sub="约 5 小时">补第二篇田野文献</Item>
</Checklist>
<Actions>
<Button primary turn="按每天 {h} 小时把两篇田野文献排进日历">排进日历</Button>
<Button turn="换两篇短一点的田野文献">换短一点的</Button>
</Actions>
</Card>`},
 {re:/对比|比较|选哪个/,intro:'三个都试过，放一起看：',src:`<Card title="翻译模型怎么选" sub="日常读论文译文">
<Table cols="模型|缓存|费用|结论">
<Tr hl>DeepSeek 官方 API|命中率高|最便宜|日常就用它</Tr>
<Tr>百炼|一般|只有测试额度|试新模型时用</Tr>
<Tr>V4 Pro|一般|贵|已否决</Tr>
</Table>
<Choice name="pick" label="定哪个" options="DeepSeek 官方 API|百炼" value="DeepSeek 官方 API"/>
<Actions>
<Button primary turn="翻译就用 {pick}">定下来</Button>
</Actions>
</Card>`},
 {re:/订阅|花了|花费|账单/,intro:'财务对过 10 月的账了：',src:`<Card title="10 月订阅费" sub="示例数据">
<Row>
<Stat label="合计" value="¥1,286" tone="warn" color="red"/>
<Stat label="比 9 月" value="+¥148"/>
</Row>
<Bars unit="¥">
<Bar label="ChatGPT" value="520"/>
<Bar label="Claude" value="360"/>
<Bar label="VPS" value="168"/>
<Bar label="Google AI Pro" value="150"/>
<Bar label="DeepSeek API" value="88"/>
</Bars>
<Text muted>Google AI Pro 本月扣了两次，第二笔像是重复扣费。</Text>
<Actions>
<Button primary turn="帮我申请 Google AI Pro 重复扣费的退款">申请退款</Button>
<Button copy="10 月订阅费合计 ¥1,286，比 9 月多 ¥148">复制合计</Button>
</Actions>
</Card>`},
 {re:/番茄|计时|小工具/,intro:'组件目录里没有计时器，我写了个小工具，在沙箱里跑：',src:`<App height="96"><style>.w{display:flex;align-items:center;flex-wrap:wrap;gap:12px;padding:16px 18px;background:var(--sheet);border-radius:18px}.t{font-size:38px;font-weight:600;font-variant-numeric:tabular-nums;letter-spacing:-.02em;min-width:120px;line-height:1.1}.s{font-size:13px;color:var(--ink-3)}button{font:inherit;font-size:14px;font-weight:600;border:0;border-radius:999px;height:40px;padding:0 18px;background:var(--mist-2);color:var(--ink);cursor:pointer}button.p{background:var(--ink);color:var(--sheet)}</style>
<div class="w"><div><div class="t" id="t">25:00</div><div class="s" id="s">专注 25 分钟</div></div><button class="p" id="go">开始</button><button id="mode">换成休息 5 分钟</button></div>
<script>let left=1500,iv=null,brk=false;const $=i=>document.getElementById(i),draw=()=>{$('t').textContent=String(Math.floor(left/60)).padStart(2,'0')+':'+String(left%60).padStart(2,'0')},stop=()=>{clearInterval(iv);iv=null};$('go').onclick=()=>{if(iv){stop();$('go').textContent='继续';return}$('go').textContent='暂停';iv=setInterval(()=>{left--;draw();if(left<=0){stop();$('go').textContent='再来一轮';$('s').textContent=brk?'休息好了':'这一轮完成了';left=brk?300:1500}},1000)};$('mode').onclick=()=>{brk=!brk;stop();left=brk?300:1500;draw();$('go').textContent='开始';$('s').textContent=brk?'休息 5 分钟':'专注 25 分钟';$('mode').textContent=brk?'换成专注 25 分钟':'换成休息 5 分钟'};<\/script>
</App>`}];
const guPick=t=>GU_EX.find(x=>x.re.test(t));
const GU_HINT=`<Actions><Button turn="排一下这周读文献">排文献计划</Button><Button turn="翻译模型对比一下">对比翻译模型</Button><Button turn="10 月订阅花了多少">10 月订阅</Button><Button turn="做个番茄钟">番茄钟</Button></Actions>`;

/* ================= 对话 ================= */
const thread=$('#thread'), scroller=$('#scroll');
const threadScroll=createThreadScroll(scroller,thread,{enabled:()=>!ctx.fixture&&ctx.genuiFlags?.incremental_rendering&&view!=='org'});
let restoringViewScroll=false, bottomRaf=0;
const bottom=()=>{
 if(restoringViewScroll){ cancelAnimationFrame(bottomRaf); bottomRaf=0; return; }
 cancelAnimationFrame(bottomRaf);
 bottomRaf=requestAnimationFrame(()=>{
  bottomRaf=0;
  if(view!=='org'&&!restoringViewScroll) scroller.scrollTop=scroller.scrollHeight;
 });
};
const nowT=()=>{const d=new Date();return d.getHours()+':'+String(d.getMinutes()).padStart(2,'0')};
let mid=0;
function push(tid,m){ m.id='m'+(++mid); m.t=m.t||nowT(); (THREADS[tid]=THREADS[tid]||[]).push(m); if(tid===view) renderThread(); return m }
function whoLine(b,t){ const icon=b.kind==='mimi'?`<span class="mimimini">${mimiEmblem(17,15)}</span>`:b.kind==='seat'?`<span class="seatmini">${seatIco(b,13)}</span>`:b.kind==='cond'?conductor(20,false):''; return `<div class="who" style="color:${b.kind==='w'?'var(--ink-2)':'var(--ink)'}">${icon}<span>${esc(b.name)}</span>${b.model&&b.kind==='w'?`<span class="model">${esc(b.model)}</span>`:''}<time>${t}</time></div>` }

thread.addEventListener('mouseover',e=>{ if(view!=='org'||orgSel) return; const n=e.target.closest('.onode'); const ch=thread.querySelector('.ochart'); if(!ch) return; const id=n&&n.dataset.id;
 ch.querySelectorAll('.oe').forEach(l=>{ const on=id&&(l.dataset.a===id||l.dataset.b===id); l.classList.toggle('hov',!!on); l.classList.toggle('dimh',!!id&&!on) }) });
thread.addEventListener('mouseleave',()=>{ thread.querySelectorAll('.oe').forEach(l=>l.classList.remove('hov','dimh')) });
const fmt=s=>esc(s).replace(/@([一-龥A-Za-z]+)/g,'<span class="mention">@$1</span>');
let patchMessage=()=>false,releaseMessage=()=>false;
const nativeMessageNodes=new Map();
function unloadNativeMessages(){for(const [key,row]of nativeMessageNodes){releaseMessage(key);row.container.remove();}nativeMessageNodes.clear();}
const isSoloMimiReply=m=>isMimiView()&&(!m?.who||m.who==='mimi');
const isMimiVmOnlyRightRail=()=>{
 if(!isMimiView()) return false;
 const plat=document.documentElement?.dataset?.mimiPlatform||'';
 if(plat==='macos-desktop'||plat==='desktop-tauri') return true;
 const hf=Array.isArray(ctx.hostFeatures)?ctx.hostFeatures:[];
 return hf.includes('browser_runtime')&&!hf.some(f=>f==='enterprise_finance'||f==='enterprise_meetings'||f==='enterprise_access');
};
 function reconcileThreadMessages(messages){
 if(view==='a2'&&!messages.some(m=>!m.stamp)){ thread.innerHTML=libraryEmptyHTML(); syncHelperModeBarVisibility(); applyCalm(); return; }
 threadScroll.beforeChange();
 const doc=thread.ownerDocument,keep=new Set();
 for(const m of messages){
  const key=m.presentation_key||m.local_key;if(!key)throw new Error('Native presentation identity required');
  keep.add(key);
  let row=nativeMessageNodes.get(key);
  if(!row){
   const container=doc.createElement('div');
   if(m.me){container.className='mine'+(m.img?' img':'');container.innerHTML=m.img?`<img src="${esc(m.img)}" alt="${esc(m.name||'图片')}">`:`${m.quote?`<span class="qline">${esc(m.quote)}</span>`:''}<span data-chat-text></span>`;row={container,bubble:container};}
   else{
    const solo=isSoloMimiReply(m);
    container.className=solo?'grp mimi-solo-reply':'grp';
    if(!solo) container.innerHTML=whoLine(bot(m.who),m.t||'');
    const bubble=doc.createElement('div');bubble.className='bub'+(isMimiView()?' mb':'');bubble.dataset.mid=m.id;
    bubble.innerHTML=`<span data-chat-text></span><span class="macts"><button data-act="m-src" data-id="${esc(m.id)}" aria-label="看源码" hidden>${ic('info','ico s')}</button><button data-act="m-quote" data-id="${esc(m.id)}" aria-label="引用">${ic('quote','ico s')}</button><button data-act="m-copy" data-id="${esc(m.id)}" aria-label="复制">${ic('copy','ico s')}</button><button data-act="m-rate" data-id="${esc(m.id)}" data-v="up" aria-label="有用">${ic('up','ico s')}</button><button data-act="m-rate" data-id="${esc(m.id)}" data-v="down" aria-label="没用">${ic('down','ico s')}</button></span>`;
    container.append(bubble);row={container,bubble,who:m.who};
   }
   container.dataset.messageRowKey=key;nativeMessageNodes.set(key,row);
  }else if(!m.me){
   const solo=isSoloMimiReply(m);
   row.container.classList.toggle('mimi-solo-reply',solo);
   const oldWho=row.container.querySelector(':scope > .who');
   if(solo){
    oldWho?.remove();
    row.who=m.who;
   }else if(row.who!==m.who||!oldWho){
    const tmp=doc.createElement('div');tmp.innerHTML=whoLine(bot(m.who),m.t||'');
    const nextWho=tmp.firstElementChild;
    if(oldWho&&nextWho) oldWho.replaceWith(nextWho);
    else if(nextWho) row.container.prepend(nextWho);
    row.who=m.who;
   }
  }
  row.bubble.dataset.presentationKey=key;row.bubble.dataset.mid=m.id;
  const source=row.bubble.querySelector('[data-act="m-src"]');if(source){source.hidden=!m.ui?.done;source.setAttribute('aria-pressed',String(!!m.ui?.show));}
  let panel=row.bubble.querySelector(':scope > .gu-src');
  if(m.ui?.show&&m.ui?.done){if(!panel){const template=doc.createElement('template');template.innerHTML=guSrcHTML(m);panel=template.content.firstElementChild;row.bubble.append(panel);}}
  else panel?.remove();
 }
 for(const [key,row]of nativeMessageNodes)if(!keep.has(key)){releaseMessage(key);row.container.remove();nativeMessageNodes.delete(key);}
 // Existing rows stay attached. Insert only newly created siblings around them.
 let cursor=thread.firstChild;
 for(const m of messages){const row=nativeMessageNodes.get(m.presentation_key||m.local_key);if(row.container===cursor){cursor=cursor.nextSibling;continue;}
  if(row.container.parentNode===thread){
   // A real history insertion can add before an existing App, without moving it.
   while(cursor&&cursor!==row.container){const next=cursor.nextSibling;if(!cursor.dataset?.messageRowKey)cursor.remove();cursor=next;}
   cursor=row.container.nextSibling;
  }else thread.insertBefore(row.container,cursor);
 }
 for(const child of [...thread.children])if(!child.dataset.messageRowKey&&!child.classList.contains('hero'))child.remove();
 const hero=thread.querySelector(':scope > .hero');if(messages.length)hero?.remove();
 else if(!hero){const welcome=doc.createElement('div');welcome.className='hero';welcome.innerHTML=`<b>秘秘</b><span></span>`;thread.append(welcome);}
 syncHelperModeBarVisibility();
 decorateExpandableGenUI();applyCalm();
 threadScroll.changed();
}

function heroGreeting(roleName){
 const now=new Date(), h=now.getHours();
 const wdZh=['周日','周一','周二','周三','周四','周五','周六'][now.getDay()];
 const wdEn=['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'][now.getDay()];
 const isWorkshop=roleName&&roleName!=='秘秘'&&roleName!=='Mimi';
 let zhTitle, enTitle, zhSub, enSub;
 if(h>=5&&h<9){ zhTitle=`${wdZh}早上好`; enTitle=`Good morning · ${wdEn}`; zhSub=isWorkshop?'工坊晨间就绪，输入目标即可拆解任务进度':'新的一天刚开始，先聊聊今天要推进哪件事'; enSub='Ready for morning priorities'; }
 else if(h>=9&&h<12){ zhTitle=`${wdZh}上午 · 工作时段`; enTitle=`${wdEn} morning`; zhSub=isWorkshop?'工坊与总控已在线，可随时派发或追踪任务':'上午精力充沛，适合处理重点任务与长文档'; enSub='Focused work session ready'; }
 else if(h>=12&&h<14){ zhTitle=`${wdZh}午间 · 稍作休整`; enTitle=`${wdEn} midday`; zhSub=isWorkshop?'工坊静默待命，下午可随时继续派工':'午间有想法可以先发一句记下来'; enSub='Workshop standing by'; }
 else if(h>=14&&h<18){ zhTitle=`${wdZh}下午 · 稳步推进`; enTitle=`${wdEn} afternoon`; zhSub=isWorkshop?'正在待命，适合并行验证、汇总结果与收口':'继续推进手头事项，或随时调用扩展工具'; enSub='Steady progress window'; }
 else if(h>=18&&h<22){ zhTitle=`${wdZh}晚上好 · 总结复盘`; enTitle=`Good evening · ${wdEn}`; zhSub=isWorkshop?'可集中验收今日任务并安排夜间例行检查':'梳理今日进展与明日待办'; enSub='Evening review & wrap-up'; }
 else { zhTitle=`${wdZh}深夜 · 保持在线`; enTitle=`${wdEn} late night`; zhSub=isWorkshop?'夜深工坊随时待命，留一句话即可记录并排队处理':'夜深注意休息，有临时想法发一句即可先记下'; enSub='Available anytime tonight'; }
 return `<b>${L(zhTitle,enTitle)}</b><span data-shell-copy="true">${L(zhSub,enSub)}</span>`;
}
/* ================= F12: 复杂 GenUI 可展开（保留实况 DOM 状态） ================= */
const COMPLEX_GENUI_SELECTOR='table, svg:not(.ico), .gu-bars, .gu-table, .gu-tw, iframe, .gu-app, [data-genui-surface="card"], .gu-card, .gu-commerce-card, .gu-gallery';
let expandedGenui=null;
function ensureGenuiModal(){
 let dlg=document.getElementById('desktop-genui-modal');
 if(dlg)return dlg;
 dlg=document.createElement('dialog');
 dlg.id='desktop-genui-modal';
 dlg.className='desktop-genui-modal';
 dlg.setAttribute('aria-labelledby','desktop-genui-modal-title');
 dlg.innerHTML=`<header class="desktop-modal-head"><b id="desktop-genui-modal-title">${L('展开视图','Expanded view')}</b><button type="button" class="ghost" data-act="genui-collapse" ${A('收起视图','Collapse view')}>${ic('shrink','ico s')}</button></header><div class="desktop-genui-body" data-genui-modal-body></div>`;
 dlg.addEventListener?.('cancel',e=>{e.preventDefault?.();collapseExpandedGenui();});
 dlg.addEventListener?.('click',e=>{if(e.target===dlg)collapseExpandedGenui();});
 document.body.append(dlg);
 return dlg;
}
function collapseExpandedGenui(){
 if(!expandedGenui)return false;
 const {node,placeholder,parent,trigger}=expandedGenui;
 expandedGenui=null;
 const dlg=document.getElementById('desktop-genui-modal');
 if(node){
  if(placeholder&&placeholder.parentNode){placeholder.parentNode.insertBefore(node,placeholder);placeholder.remove();}
  else if(parent&&parent.isConnected){parent.append(node);}
 }else{placeholder?.remove?.();}
 if(trigger){
  trigger.setAttribute('aria-expanded','false');
  const lbl=document.documentElement.lang.toLowerCase().startsWith('en')?'Expand':'展开';
  const span=trigger.querySelector?.('span');if(span)span.textContent=lbl;
 }
 if(dlg){dlg.close?.();dlg.open=false;dlg.classList?.remove('open');}
 if(trigger&&trigger.isConnected)trigger.focus?.();
 return true;
}
function findComplexGenuiTarget(bub){
 if(!bub||typeof bub.querySelector!=='function')return null;
 if(expandedGenui&&expandedGenui.bub===bub)return expandedGenui.node;
 const primary=bub.querySelector(':scope > .gu, :scope > [data-gu-block], :scope > [data-genui-surface="card"], :scope > .gu-card, :scope > .gu-commerce-card');
 const container=primary||bub;
 const complex=container.matches?.(COMPLEX_GENUI_SELECTOR)?container:container.querySelector?.(COMPLEX_GENUI_SELECTOR);
 if(!complex||complex.closest?.('.macts, .gu-pend'))return null;
 return primary||complex;
}
function expandGenuiNode(targetNode,triggerBtn){
 const bub=triggerBtn?.closest?.('.bub')||targetNode?.closest?.('.bub')||null;
 const node=targetNode||findComplexGenuiTarget(bub);
 if(!node)return false;
 if(expandedGenui&&expandedGenui.node===node){collapseExpandedGenui();return true;}
 if(expandedGenui)collapseExpandedGenui();
 closeOtherOverlays('genui_expand');
 const parent=node.parentNode||node.parentElement;
 if(!parent)return false;
 const placeholder=document.createElement('div');
 placeholder.className='gu-expand-placeholder';
 placeholder.dataset.genuiPlaceholder='true';
 const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
 placeholder.textContent=enLang?'Viewing in expanded window':'已在大视图中展开';
 parent.insertBefore(placeholder,node);
 const dlg=ensureGenuiModal();
 const body=dlg.querySelector('[data-genui-modal-body]');
 body?.append(node);
 const titleEl=dlg.querySelector('#desktop-genui-modal-title');
 const cardTitle=node.querySelector?.('header b, .gu-card header b, h2, h3')?.textContent?.trim();
 if(titleEl)titleEl.textContent=cardTitle||(enLang?'Expanded view':'展开视图');
 expandedGenui={node,placeholder,parent,trigger:triggerBtn||null,bub};
 if(triggerBtn){
  triggerBtn.setAttribute('aria-expanded','true');
  const span=triggerBtn.querySelector?.('span');if(span)span.textContent=enLang?'Collapse':'收起';
 }
 dlg.classList?.add('open');
 if(typeof dlg.showModal==='function'){ if(dlg.open) dlg.close?.(); try{ dlg.showModal(); }catch{ dlg.open=true; } }
 else { dlg.open=true; }
 dlg.querySelector('[data-act="genui-collapse"]')?.focus?.();
 return true;
}
function decorateExpandableGenUI(){
 if(!thread||typeof thread.querySelectorAll!=='function')return;
 const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
 for(const bub of thread.querySelectorAll('.bub')){
  const existingBtn=bub.querySelector('button[data-act="genui-expand"]');
  const isThisExpanded=Boolean(expandedGenui&&expandedGenui.bub===bub);
  const target=isThisExpanded?expandedGenui.node:findComplexGenuiTarget(bub);
  if(!target){existingBtn?.remove?.();continue;}
  let btn=existingBtn;
  if(!btn){
   btn=document.createElement('button');
   btn.type='button';
   btn.className='gu-expand-btn';
   btn.dataset.act='genui-expand';
   if(bub.dataset?.mid)btn.dataset.mid=bub.dataset.mid;
   btn.innerHTML=`${ic('expand','ico s')}<span>${esc(enLang?'Expand':'展开')}</span>`;
   const macts=bub.querySelector(':scope > .macts');
   if(macts&&macts.parentNode===bub)bub.insertBefore(btn,macts);else bub.append(btn);
  }
  btn.setAttribute('aria-expanded',String(isThisExpanded));
  btn.setAttribute('aria-label',enLang?'Expand complex view':'展开复杂视图');
  btn.title=enLang?'Expand':'展开';
 }
}

function libraryRowIconHTML(it){
 const title=String(it?.title||'').trim();
 if(/\.[a-z0-9]{1,8}$/i.test(title)||it?.mime){
  return renderFileTypeIconHTML(title,{mime:it?.mime,size:18,ariaHidden:true});
 }
 return ic('file');
}

function getLibraryItems(en=document.documentElement.lang.toLowerCase().startsWith('en')){
 const liveFeed=Array.isArray(FEED)?(ctx.fixture?FEED:FEED.filter(x=>Boolean(x?.content_id))):[];
 if(liveFeed.length) return liveFeed;
 if(!ctx.fixture) return [];
 return [
  {id:'lib-1',title:en?'Research Materials (Zotero Sync)':'研究资料（Zotero 同步）',src:en?'2 newly synced papers · Methods collection':'2 篇新增文献 · 方法课集合',time:en?'Today':'今天',mime:'text/markdown',content:en?'# Research Materials (Zotero Sync)\n\n2 newly synced papers in Methods collection.\n':'# 研究资料（Zotero 同步）\n\n方法课集合已同步 2 篇新增文献。\n'},
  {id:'lib-2',title:'方法课笔记.pdf',src:en?'PDF document · 2.4 MB · Reliability audit notes':'PDF 文档 · 2.4 MB · 问卷信度核查批注',time:en?'Yesterday':'昨天',mime:'application/pdf',content:en?'Reliability audit notes — PDF summary preview.\n':'问卷信度核查批注（PDF 文档摘要）。\n'},
  {id:'lib-3',title:'前端验收记录.md',src:en?'Markdown document · R3 desktop closure checklist':'Markdown 文档 · R3 对齐核查记录',time:en?'Today':'今天',mime:'text/markdown',content:'# 前端验收记录\n\n- R2 frozen layout\n- DSH right pane preview\n'},
  {id:'lib-4',title:'meeting_note.m4a',src:en?'Audio attachment preserved (ASR deferred)':'音频附件上传保留（首发 ASR 延后）',time:'2.4 MB',mime:'audio/mp4'}
 ];
}

function libraryEmptyHTML(){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const items=getLibraryItems(en);
 const body=items.length
  ? items.map(it=>`<button type="button" class="plain-row" data-act="feed" data-id="${esc(it.id)}"><span class="row-icon">${libraryRowIconHTML(it)}</span><span class="row-body"><b>${esc(it.title)}</b><small>${esc(it.src||'')}</small></span><span class="row-spacer"></span><span class="row-end">${esc(it.time||'')}</span></button>`).join('')
  : `<div class="plain-empty" data-r2-library-empty="true"><p>${en?'No synced files, attachments, or Zotero papers yet. Upload files in chat or connect Zotero in Capabilities.':'暂无会话附件、生成文件或 Zotero 同步文献。可在对话中上传文件，或在能力中心连接 Zotero。'}</p><div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px"><button type="button" class="ghost" data-act="settings">${en?'Open Settings & Connections':'前往设置与连接'}</button></div></div>`;
 return `<div class="device-page library-page" data-r2-library-view="true">`+
  `<h2>${en?'Library':'资料库'}</h2>`+
  `<p class="desc">${en?'Centralized view of session attachments, Zotero papers, and study notes.':'集中查看会话附件、Zotero 同步文献与研究资料。'}</p>`+
  `<div class="plain-section">${en?'Files & References':'文件与研究资料'}</div>`+
  body+
 `</div>`;
}

function renderThread(){
 $('#app').classList.toggle('org-mode',view==='org');
 $('#app').classList.toggle('library-mode',view==='a2');
 if(view==='org'){ thread.innerHTML=orgHTML(); if(orgView==='graph') requestAnimationFrame(graphMount); return }
 const ms=THREADS[view]||[];
 if(view==='a2'&&!ms.some(m=>!m.stamp)){ thread.innerHTML=libraryEmptyHTML(); syncHelperModeBarVisibility(); applyCalm(); return; }
 if(!ctx.fixture&&ctx.genuiFlags?.incremental_rendering&&ms.every(m=>m.presentation_key||m.local_key)){reconcileThreadMessages(ms);return;}
 let h=view==='mimi'?`<div class="hero">${heroGreeting()}</div>`:'', last=null;
 ms.forEach(m=>{
  if(m.stamp){ h+=`<div class="stamp">${esc(m.stamp)}</div>`; last=null; return }
  if(m.me){ h+=m.img?`<div class="mine img"><img src="${m.img}" alt="${esc(m.name||'图片')}"></div>`:`<div class="mine">${m.quote?`<span class="qline">${esc(m.quote)}</span>`:''}${fmt(m.text)}</div>`; last=null; return }
  if(m.handoff){ h+=`<div class="handoff"><span class="h">${ic('swap')}${esc(bot(m.from).name)} → ${esc(bot(m.to).name)} · 来自另一个助手，不带你的权限</span>${esc(m.text)}</div>`; last=null; return }
  if(m.guard){ h+=`<div class="guard" id="${m.id}">${m.state?`<span class="k" style="color:var(--ink-3)">花费守卫</span><div class="after"><span>${esc(m.state)}</span><button data-act="guard-undo" data-id="${m.id}">撤销</button></div>`:`<span class="k">花费守卫</span><b>${esc(m.title)}</b><p>还要继续吗？不理的话，明天这个时候会自动暂停。</p><div class="three"><button data-act="guard" data-id="${m.id}" data-v="pause">暂停</button><button data-act="guard" data-id="${m.id}" data-v="snooze">静音 30 天</button><button class="primary" data-act="guard" data-id="${m.id}" data-v="keep">继续跑</button></div>`}</div>`; last=null; return }
  if(m.working){ h+=`<div class="working" style="color:var(--ink-3)"><span>${esc(bot(m.who).name)} ${esc(m.text)}</span><i></i><i></i><i></i></div>`; last=null; return }
  const solo=isSoloMimiReply(m);
  const b=bot(m.who);
  if(solo){ h+=(last?'</div>':'')+'<div class="grp mimi-solo-reply">'; last='__solo__'; }
  else if(last!==m.who){ h+=(last?'</div>':'')+`<div class="grp">${whoLine(b,m.t)}`; last=m.who; }
  let body=m.ui?.record?'':fmt(m.text); if(m.ui) body+=guBlock(m); if(m.mapHtml) body+=m.mapHtml;
  if(m.ask) body+=m.ask.state?`<div class="after">${m.ask.state==='yes'?`<span class="okdot">${ic('check')}</span>`:''}<span>${esc(m.ask.state==='yes'?m.ask.doneYes:m.ask.doneNo)}</span><button data-act="undo" data-id="${m.id}">撤销</button></div>`:`<div class="decide"><button class="no" data-act="decide" data-id="${m.id}" data-v="no">${esc(m.ask.no)}</button><button class="yes" data-act="decide" data-id="${m.id}" data-v="yes">${esc(m.ask.yes)}</button></div>`;
  if(m.links) body+=`<span class="links">${m.links.map(id=>{ const f=FEED.find(x=>x.id===id); return `<button class="lk" data-act="feed" data-id="${f.id}">${esc(f.title)}</button>` }).join('')}</span>`;
  h+=isMimiView()?`<div class="bub mb${m.ui?' gu-bub':''}" data-mid="${m.id}">${body}<span class="macts">${m.ui&&m.ui.done?`<button data-act="m-src" data-id="${m.id}" aria-pressed="${!!m.ui.show}" aria-label="看源码和企业微信里的样子">${ic('info','ico s')}</button>`:''}<button data-act="m-quote" data-id="${m.id}" aria-label="引用">${ic('quote','ico s')}</button><button data-act="m-copy" data-id="${m.id}" aria-label="复制">${ic('copy','ico s')}</button><button data-act="m-rate" data-id="${m.id}" data-v="up" aria-pressed="${rated[m.id]==='up'}" aria-label="有用">${ic('up','ico s')}</button><button data-act="m-rate" data-id="${m.id}" data-v="down" aria-pressed="${rated[m.id]==='down'}" aria-label="没用">${ic('down','ico s')}</button></span></div>`:`<div class="bub${m.ui?' gu-bub':''}">${body}</div>`;
  const next=ms[ms.indexOf(m)+1]; if(!next||solo||isSoloMimiReply(next)||next.who!==m.who||next.me||next.stamp||next.handoff||next.guard||next.working){ h+='</div>'; last=null }
 });
 thread.innerHTML=h; decorateExpandableGenUI(); syncHelperModeBarVisibility(); applyCalm(); bottom();
}

/* ================= 运行面板 ================= */
function chainHTML(t){ const at=Math.min(t.at,STEPS.length); const cur=at>=STEPS.length?'已交付':STEPS[at]; const nx=nextAct(t);
 return `<div class="prog" role="img" aria-label="${STEPS.length} 步里到了第 ${Math.min(at+1,STEPS.length)} 步：${cur}"><div class="segs">${STEPS.map((s,i)=>`<i class="${i<at?'done':i===at?(t.stuck?'stuck':'now'):''}" title="${s}"></i>`).join('')}</div><div class="plabel"><b class="${t.stuck?'bad':''}">${t.stuck?'卡在'+cur:cur}</b>${at<STEPS.length?` · 下一步：${nx?nx[0]:'等它做完'}`:''}</div></div>` }
const nextAct=t=>t.stuck?['等你定要不要重派','redo']:t.at>=STEPS.length?null:t.at===2?['总控收结果','collect']:t.at===3?['总控派验收','accept']:t.at===4?['总控合并交付','deliver']:['等它做完','nudge'];

const STATE_LINE=t=>t.stuck?(t.hold?'先放着，不再自动重试':'卡住了，等你定要不要重派'):t.at>=STEPS.length?'已交付':['总控刚派出','在做','写完了，总控在收','总控已收，在派验收','验收过了，总控在合并','已交付'][t.at];
function stageIco(t){ const f=Math.min(t.at,STEPS.length)/STEPS.length, r=6.2, c=2*Math.PI*r;
 if(t.stuck) return `<svg class="stg bad" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M8 4.6v4.2M8 11.2v.2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`;
 if(f>=1) return `<svg class="stg ok" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7.5" fill="currentColor"/><path d="M5 8.2l2 2 4-4.2" fill="none" stroke="var(--sheet)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
 return `<svg class="stg" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" stroke-width="1.6" opacity=".35"/><circle cx="8" cy="8" r="${r/2}" fill="none" stroke="currentColor" stroke-width="${r}" stroke-dasharray="${(c/2*f).toFixed(2)} ${c}" transform="rotate(-90 8 8)"/></svg>` }
function taskStatusSnapshot(t){
 if(!t) return {kind:'queue',at:-1,label:'—',stuck:false,delivered:false,waitingApproval:false,owner:'—',time:'—'};
 if(typeof t.state==='string'&&t.state){
  const lane=sharedLaneOf(t);
  const lastEv=Array.isArray(t.events)&&t.events.length?t.events[t.events.length-1]:null;
  const rawTs=lastEv?.occurred_at??lastEv?.observed_at;
  let time='—';
  if(rawTs!=null){ const d=new Date(rawTs*1000), two=n=>String(n).padStart(2,'0'); time=`${two(d.getHours())}:${two(d.getMinutes())}`; }
  return {
   kind:lane.kind, at:lane.at, label:lane.label||'—',
   stuck:lane.kind==='bad', delivered:lane.kind==='done'&&lane.at>=5,
   waitingApproval:Boolean(t.takeover?.pending||t.waiting_approval||(lane.kind==='wait'&&t.state==='NATIVE_SATISFIED')),
   owner:t.owner?String(t.owner):'—', time
  };
 }
 const at=typeof t.at==='number'?Math.min(Math.max(t.at,-1),STEPS.length):-1;
 const stuck=Boolean(t.stuck);
 const hold=Boolean(t.hold);
 const delivered=!stuck&&at>=5;
 const done=!stuck&&at>=4;
 const waitingApproval=Boolean(t.waiting_approval||(!stuck&&at===2));
 const kind=stuck?'bad':hold?'hold':done?'done':waitingApproval?'wait':at<0?'queue':'run';
 const label=at>=0?STATE_LINE(t):'待派出';
 const ownerName=t.owner?(bot(t.owner)?.name||t.owner):'';
 const lastTime=Array.isArray(t.ts)&&t.ts.length?t.ts[t.ts.length-1]:'';
 return {kind,at,label:label||'—',stuck,delivered,waitingApproval,owner:ownerName||'—',time:lastTime||'—'};
}

/* ================= B07: 后台浮动通知与未读持久化 ================= */
const backstageUnreadNotifications=[];
const lastObservedTaskStates=new Map();
const emittedNotifKeys=new Set();
let taskNotificationsInitialized=false;

function renderBackstageUnreadHTML(){
 const unread=backstageUnreadNotifications.filter(n=>n.unread);
 if(!unread.length) return '';
 const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
 return `<section class="backstage-unread-list" data-backstage-unread aria-label="${esc(enLang?'Backstage notifications':'后台待处理提醒')}"><div class="d-h mrow">${esc(enLang?'Backstage updates':'后台提醒')} (${unread.length})<button type="button" data-act="backstage-notif-read-all">${esc(enLang?'Mark read':'全部已读')}</button></div>`+
  unread.map(n=>`<div class="backstage-unread-item" data-notif-id="${esc(n.id)}" data-notif-kind="${esc(n.kind)}"><button type="button" class="backstage-unread-link" data-act="tdetail" data-id="${esc(n.task_id)}"><b>${esc(n.title)}</b><span>${esc(n.body)}</span></button><button type="button" class="ghost" data-act="backstage-notif-read" data-id="${esc(n.id)}" aria-label="${esc(enLang?'Dismiss':'已读')}">${ic('close','ico s')}</button></div>`).join('')+
  `</section>`;
}

function showWebBackstageToast(entry){
 const host=document.defaultView?.__mimiHost||globalThis.__mimiHost;
 if(host?.nativeDesktopShell) return;
 let wrap=document.querySelector('.backstage-float-toasts');
 if(!wrap){
  wrap=document.createElement('div');
  wrap.className='backstage-float-toasts';
  wrap.setAttribute('aria-live','polite');
  document.body.append(wrap);
 }
 const el=document.createElement('div');
 el.className='backstage-float-toast';
 el.setAttribute('role','status');
 el.setAttribute('aria-live','polite');
 el.dataset.notifId=entry.id;
 el.dataset.notifKind=entry.kind;
 el.innerHTML=`<button type="button" class="backstage-toast-btn" data-act="tdetail" data-id="${esc(entry.task_id)}"><b>${esc(entry.title)}</b><span>${esc(entry.body)}</span></button><button type="button" class="ghost" data-act="backstage-notif-read" data-id="${esc(entry.id)}" aria-label="关闭">${ic('close','ico s')}</button>`;
 wrap.append(el);
 setTimeout(()=>{ el.remove(); },6000);
}

function emitBackstageNotification({task_id='',kind='info',title='',body='',dedupeKey=''}={}){
 const key=dedupeKey||`${task_id}:${kind}:${title}`;
 if(key&&emittedNotifKeys.has(key)) return null;
 if(key) emittedNotifKeys.add(key);
 const id='bn-'+Date.now()+'-'+Math.random().toString(16).slice(2,7);
 const entry={id,task_id:String(task_id||''),kind:String(kind||'info'),title:String(title||''),body:String(body||''),timestamp:Date.now(),unread:true};
 backstageUnreadNotifications.unshift(entry);
 if(backstageUnreadNotifications.length>50) backstageUnreadNotifications.length=50;
 const host=document.defaultView?.__mimiHost||globalThis.__mimiHost;
 if(typeof host?.emitBackstageNotification==='function'){
  try{ host.emitBackstageNotification({...entry,unread_count:backstageUnreadNotifications.filter(x=>x.unread).length}); }catch{}
 }
 showWebBackstageToast(entry);
 scheduleSyncShellState();
 return entry;
}

function observeTaskTransitions(list){
 const tasks=Array.isArray(list)?list:[];
 const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
 const seenNow=new Set();
 for(const t of tasks){
  if(!t||!t.id) continue;
  const tid=String(t.id);
  seenNow.add(tid);
  const next=taskStatusSnapshot(t);
  const prev=lastObservedTaskStates.get(tid);
  if(taskNotificationsInitialized){
   const taskTitle=t.name||tid;
   if(prev&&prev.kind==='run'&&(next.kind==='done'||(next.at>=4&&!next.stuck))){
    emitBackstageNotification({task_id:tid,kind:'done',title:enLang?`Task done: ${taskTitle}`:`任务完成：${taskTitle}`,body:`${next.label} · ${next.owner}`,dedupeKey:`${tid}:done:${next.at}`});
   }
   if((!prev||!prev.stuck)&&next.stuck){
    emitBackstageNotification({task_id:tid,kind:'stuck',title:enLang?`Task blocked: ${taskTitle}`:`任务卡住：${taskTitle}`,body:`${next.label} · ${next.owner}`,dedupeKey:`${tid}:stuck:${next.at}:${next.label}`});
   }
   if((!prev||!prev.waitingApproval)&&next.waitingApproval&&(!prev||prev.kind==='run'||t.takeover?.pending||t.waiting_approval)){
    emitBackstageNotification({task_id:tid,kind:'waiting_approval',title:enLang?`Awaiting action: ${taskTitle}`:`待处理：${taskTitle}`,body:`${next.label} · ${next.owner}`,dedupeKey:`${tid}:wait:${next.at}`});
   }
   if((!prev||!prev.delivered)&&next.delivered){
    emitBackstageNotification({task_id:tid,kind:'delivered',title:enLang?`Delivered: ${taskTitle}`:`已交付：${taskTitle}`,body:`${next.label} · ${next.owner}`,dedupeKey:`${tid}:delivered:${next.at}`});
   }
  }
  lastObservedTaskStates.set(tid,next);
 }
 for(const oldId of [...lastObservedTaskStates.keys()]) if(!seenNow.has(oldId)) lastObservedTaskStates.delete(oldId);
 taskNotificationsInitialized=true;
}

/* ================= B05: 浮动任务详情窗口 ================= */
let taskDetailPrevFocus=null, activeTaskDetailId=null;
function ensureTaskDetailModal(){
 let dlg=document.getElementById('desktop-task-detail-modal');
 if(dlg) return dlg;
 dlg=document.createElement('dialog');
 dlg.id='desktop-task-detail-modal';
 dlg.className='desktop-task-detail-modal';
 dlg.setAttribute('aria-labelledby','desktop-task-detail-title');
 dlg.addEventListener?.('cancel',e=>{ e.preventDefault?.(); closeTaskDetailModal(); });
 dlg.addEventListener?.('click',e=>{ if(e.target===dlg) closeTaskDetailModal(); });
 document.body.append(dlg);
 return dlg;
}
function closeTaskDetailModal(){
 const dlg=document.getElementById('desktop-task-detail-modal');
 if(!dlg||(!dlg.open&&!dlg.classList?.contains('open'))) return false;
 dlg.close?.(); dlg.open=false; dlg.classList?.remove('open');
 if(panelSub&&activeTaskDetailId&&panelSub==='tk:'+activeTaskDetailId){ panelSub=null; renderPanel(); }
 activeTaskDetailId=null;
 const prev=taskDetailPrevFocus;
 taskDetailPrevFocus=null;
 if(prev&&prev.isConnected) prev.focus?.();
 return true;
}
function renderTaskDetailModalContent(t,id){
 const dlg=ensureTaskDetailModal();
 const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
 const snap=taskStatusSnapshot(t||{id,name:id});
 const titleText=t?.name||id;
 const bodyHtml=t?taskDetail(t):`<p class="ro">${esc(enLang?'Task details unavailable':'暂无任务详情')}</p>`;
 dlg.innerHTML=`<header class="desktop-modal-head"><div class="desktop-modal-title-wrap"><b id="desktop-task-detail-title">${esc(titleText)}</b><small>${esc(snap.label)} · ${esc(snap.owner)} · ${esc(snap.time)}</small></div><button type="button" class="ghost" data-act="task-detail-close" aria-label="${esc(enLang?'Close':'关闭')}">${ic('close','ico s')}</button></header>`+
  `<div class="desktop-task-actions" role="group" aria-label="${esc(enLang?'Task actions':'任务操作')}">`+
  `<button type="button" data-act="task-detail-copy" data-id="${esc(id)}">${esc(enLang?'Copy':'复制')}</button>`+
  `<button type="button" data-act="task" data-v="redo" data-id="${esc(id)}">${esc(enLang?'Redo':'重派')}</button>`+
  `<button type="button" data-act="hold" data-id="${esc(id)}">${esc(enLang?'Hold':'先放着')}</button>`+
  `<button type="button" data-act="workshop:resume" data-id="${esc(id)}">${esc(enLang?'Resume':'恢复')}</button>`+
  `<button type="button" data-act="wstop" data-id="${esc(id)}" data-attempt-id="${esc(t?.attempt_id||'')}">${esc(enLang?'Stop':'停止')}</button>`+
  `</div><div class="desktop-modal-body" data-task-detail-body>${bodyHtml}</div>`;
}
function openTaskDetailFloating(id,triggerEl){
 closeOtherOverlays('task_detail');
 const t=TASKS.find(x=>x.id===id)||null;
 const snap=taskStatusSnapshot(t||{id,name:id});
 const payload={task_id:id,id,name:t?.name||id,state:t?.state||snap.label,status:snap.label,owner:snap.owner,time:snap.time,attempt_id:t?.attempt_id||t?.current_attempt_id||'',stage_at:snap.at,events:t?.events||[],arts:t?.arts||[]};
 const host=document.defaultView?.__mimiHost||globalThis.__mimiHost;
 if(typeof host?.openTaskDetail==='function'){
  try{ host.openTaskDetail(payload); return true; }catch{}
 }
 taskDetailPrevFocus=triggerEl||document.activeElement||null;
 activeTaskDetailId=id;
 const dlg=ensureTaskDetailModal();
 renderTaskDetailModalContent(t,id);
 dlg.classList?.add('open');
 if(typeof dlg.showModal==='function'){ if(dlg.open) dlg.close?.(); try{ dlg.showModal(); }catch{ dlg.open=true; } }
 else { dlg.open=true; }
 dlg.querySelector('[data-act="task-detail-close"]')?.focus?.();
 return true;
}
function openWorkerDetailFloating(id,triggerEl){
 closeOtherOverlays('task_detail');
 const w=WORKERS.find(x=>x.id===id||x.pkg===id)||null;
 const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
 taskDetailPrevFocus=triggerEl||document.activeElement||null;
 activeTaskDetailId=null;
 const dlg=ensureTaskDetailModal();
 const titleText=w?.pkg||w?.name||id;
 const stText=w?(WSTATE[w.st]||w.st||'—'):(enLang?'Unavailable':'暂无记录');
 const timeStr=w?.t&&!/invalid\s*date/i.test(String(w.t))?String(w.t).trim():'';
 const subParts=[stText,w?.model||'',timeStr].filter(Boolean);
 const chainTask=w?{at:w.st==='done'?5:w.st==='wait'?2:1,stuck:w.st==='stuck'}:null;
 dlg.innerHTML=`<header class="desktop-modal-head"><div class="desktop-modal-title-wrap"><b id="desktop-task-detail-title">${esc(titleText)}</b>${subParts.length?`<small>${esc(subParts.join(' · '))}</small>`:''}</div><button type="button" class="ghost" data-act="task-detail-close" aria-label="${esc(enLang?'Close':'关闭')}">${ic('close','ico s')}</button></header>`+
  `<div class="desktop-modal-body" data-task-detail-body>`+
  (w?`<div class="d-title">${esc(w.what||titleText)}</div>${chainTask?`<div style="margin:4px 0 12px">${chainHTML(chainTask)}</div>`:''}<div class="d-h">${esc(enLang?'Scope':'权限边界')}</div><p class="d-p">${esc(enLang?`Works only inside ${titleText} branch and worktree; never touches main or external channels.`:`只在 ${titleText} 自己的分支与 worktree 内运行，不碰 main，也不擅自外发消息。`)}</p>`:`<p class="ro">${esc(enLang?'Worker details unavailable':'暂无 Worker 详情')}</p>`)+
  `</div>`;
 dlg.classList?.add('open');
 if(typeof dlg.showModal==='function'){ if(dlg.open) dlg.close?.(); try{ dlg.showModal(); }catch{ dlg.open=true; } }
 else { dlg.open=true; }
 dlg.querySelector('[data-act="task-detail-close"]')?.focus?.();
 return true;
}

function tasksHTML(list){
 if(!list.length) return '<p class="ro">没有进行中的任务。</p>';
 const row=t=>{
  const snap=taskStatusSnapshot(t);
  const at=Math.max(-1,Math.min(snap.at,STEPS.length-1));
  let trk='';
  for(let i=0;i<STEPS.length;i++){
   if(i){ const c=i<=at?'done':i===at+1?(snap.kind==='run'?'flow':snap.kind==='wait'?'gap':snap.kind==='bad'?'bad':''):''; trk+=`<i class="sg ${c}"></i>`; }
   let c='';
   if(snap.kind==='done'&&i===at) c='ok';
   else if(i<at) c='done';
   else if(i===at) c=({run:'now',done:'done',hold:'done'}[snap.kind]??snap.kind);
   trk+=`<i class="nd ${c}" title="${STEPS[i]}">${c==='ok'?'<svg viewBox="0 0 8 8"><path d="M1.6 4.2l1.6 1.6 3.2-3.4" fill="none" stroke="var(--sheet)" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>':''}</i>`;
  }
  const taskName=t.name||t.id||'—';
  const actionsHTML=`<span class="lane-actions" role="group" aria-label="${esc(taskName)} 操作"><button type="button" class="lane-act" data-act="tdetail" data-id="${esc(t.id)}" aria-label="${esc(`详情：${taskName}`)}">详情</button><button type="button" class="lane-act" data-act="task" data-v="redo" data-id="${esc(t.id)}" aria-label="${esc(`重派：${taskName}`)}">重派</button><button type="button" class="lane-act" data-act="hold" data-id="${esc(t.id)}" aria-label="${esc(`先放着：${taskName}`)}">先放着</button><button type="button" class="lane-act" data-act="workshop:resume" data-id="${esc(t.id)}" aria-label="${esc(`恢复：${taskName}`)}">恢复</button><button type="button" class="lane-act" data-act="wstop" data-id="${esc(t.id)}" aria-label="${esc(`停止：${taskName}`)}" data-attempt-id="${esc(t.attempt_id||'')}">停止</button></span>`;
  return `<div class="lane st-${snap.kind}" role="button" tabindex="0" data-act="tdetail" data-id="${esc(t.id)}" data-task-id="${esc(t.id)}" data-stage-at="${at}" data-stage-kind="${snap.kind}" aria-label="${esc(taskName)}：${esc(snap.label)} · ${esc(snap.owner)} · ${esc(snap.time)}"><svg class="fork" viewBox="0 0 26 20" aria-hidden="true"><path d="M7.25 0C7.25 7 9 10 16 10H26"/></svg><span class="lt"><b>${esc(taskName)}</b><time data-task-time>${esc(snap.time)}</time></span><span class="ls"><span class="ls-meta"><span class="ls-status" data-task-status>${esc(snap.label)}</span> · <span class="ls-owner" data-task-owner>${esc(snap.owner)}</span></span>${actionsHTML}</span><span class="trk" aria-hidden="true">${trk}</span></div>`;
 };
 return `<div class="lanes"><div class="lhead"><i></i><b>总控</b><span>派出 ${list.filter(t=>taskStatusSnapshot(t).at>=0).length} 包</span></div>${list.map(row).join('')}</div>`+
  `<div class="llegend"><span><i style="background:var(--lane-run, #5C7CF6)"></i>在做</span><span><i style="background:var(--lane-wait, #E08A1E)"></i>写完没人收</span><span><i style="background:var(--lane-bad, var(--bad))"></i>卡住</span><span><i style="background:var(--lane-ok, var(--ok))"></i>已验收 / 已交付</span></div>`;
}
function taskSummary(list){ const n=k=>list.filter(k).length; const a=[[n(t=>t.stuck&&!t.hold),'包等你定'],[n(t=>!t.stuck&&t.at<3),'包在做'],[n(t=>!t.stuck&&t.at>=3&&t.at<STEPS.length),'包在收尾'],[n(t=>!t.stuck&&t.at>=STEPS.length),'包已交付']].filter(x=>x[0]); return `${list.length} 包：`+a.map(x=>x[0]+' '+x[1]).join('，')+'。' }
function taskDetail(t){ const at=Math.min(t.at,STEPS.length);
 const tl=STEPS.map((s,i)=>{ const st=i<at?'done':i===at?(t.stuck?'bad':'now'):''; const tm=t.ts&&t.ts[i]?t.ts[i]:''; return `<li class="${st}"><i></i><span>${s}${i===at&&t.stuck?' · 卡住':''}</span><time>${i<at||i===at?tm:''}</time></li>` }).join('');
 return `<div class="d-meta" style="margin-top:4px">${esc(bot(t.owner).name)} · ${esc(bot(t.owner).model||'')}</div><div class="d-title">${esc(STATE_LINE(t))}</div>${t.why&&t.stuck?`<p class="d-p">${esc(t.why)}</p>`:''}`+
  (t.stuck&&!t.hold?`<div class="three two tdec"><button data-act="hold" data-id="${t.id}">先放着</button><button class="primary" data-act="task" data-id="${t.id}" data-v="redo">换思路重派</button></div>`:'')+
  `<div class="d-h">经过</div><ol class="tl">${tl}</ol>`+(t.arts&&t.arts.length?`<div class="d-h">交回的东西</div><div class="arts">${t.arts.map(a=>`<button class="artchip" data-act="art" data-id="${a}"><svg class="ico"><use href="#i-file"/></svg>${esc(a)}</button>`).join('')}</div>`:'')+
  `<p class="ro" style="margin-top:16px">收结果、派验收、合并都由总控做，你只在卡住或督工有疑点时拍板。</p>` }
function taskHTML(t){ return `<div class="task"><div class="top"><b>${esc(t.name)}</b><span class="model">${esc(bot(t.owner).name)}</span>${t.at>=STEPS.length?'<span class="tdone">已交付</span>':''}${t.stuck?'<span class="warn">同一失败两轮没有新证据，总控已停了重试，在对话里问你。</span>':''}</div>${chainHTML(t)}</div>` }
function routinesHTML(list){ return list.map(r=>`<div class="routine"><span class="t"><b>${esc(r.name)}</b><span>${esc(bot(r.owner).name)} · ${esc(r.when)}</span></span>${isSmall()?`<span class="rstate${r.on?' on':''}">${r.on?'开着':'停了'}</span>`:`<button class="switch" role="switch" data-act="routine" data-id="${r.id}" aria-checked="${r.on}" aria-label="${esc(r.name)}"></button>`}</div>`).join('')+(isSmall()?'<p class="ro">手机上只读，去电脑上改。</p>':'') }
function runsHTML(owners){ const rs=RUNS.filter(r=>owners.includes(r.owner)); const sp=(SPARK[owners[0]]||'').split(' ').filter(Boolean);
 return (owners.length===1&&sp.length?`<div class="spark" aria-label="最近 12 次运行">${sp.map((k,i)=>`<i class="${k}" style="height:${k==='bad'?9:12+((i*7)%12)}px"></i>`).join('')}</div>`:'')+rs.map(r=>`<div class="run"><i class="d" style="background:${r.ok?'var(--ok)':'var(--bad)'}"></i><b>${esc(r.title)}</b><time>${r.t}</time><span class="s">${esc(bot(r.owner).name)} · ${esc(r.sub)}</span>${r.art.length?`<span class="art">${r.art.map(a=>`<button class="artchip" data-act="art" data-id="${a}"><svg class="ico"><use href="#i-file"/></svg>${esc(a)}</button>`).join('')}</span>`:''}</div>`).join('')||'<p class="ro">还没有运行记录。</p>' }
function poolsHTML(){ return POOLS.map(p=>`<div class="pool"><b>${esc(p.n)}</b><span>剩 ${p.v}%</span><div class="meter ${p.v<25?'low':''}"><i style="width:${p.v}%"></i></div><small>${esc(p.note)}</small></div>`).join('') }
const MAP_PANELS=new Map();
let lastMapSnapRequest={key:'',at:0};
function currentMapDarkMode(){
 return document.documentElement?.dataset?.theme==='dark';
}
async function refreshMapPanelSnapshot(id){
 const st=MAP_PANELS.get(id); if(!st) return;
 const host=document.defaultView?.__mimiHost||globalThis.__mimiHost;
 if(typeof host?.appleMapsSnapshot!=='function'){
  st.loading=false;
  if(!st.image_data_url){
   st.error=document.documentElement.lang.toLowerCase().startsWith('en')
    ?'Apple Maps native snapshot requires macOS desktop host.'
    :'Apple 地图原生预览需在 macOS 桌面端运行。';
  }
  if(panelSub==='map:'+id) renderPanel();
  return;
 }
 const reqKey=JSON.stringify([id,st.query,st.lat,st.lng,st.spanMeters,st.mapType,currentMapDarkMode()]);
 const now=Date.now();
 if(st.loading&&lastMapSnapRequest.key===reqKey&&now-lastMapSnapRequest.at<200) return;
 lastMapSnapRequest={key:reqKey,at:now};
 st.loading=true; st.error='';
 if(panelSub==='map:'+id) renderPanel();
 try{
  const req={
   query:st.query||st.name||'',
   spanMeters:st.spanMeters||1400,
   width:680,
   height:440,
   mapType:st.mapType||'standard',
   darkMode:currentMapDarkMode(),
  };
  if(typeof st.lat==='number'&&Number.isFinite(st.lat)&&typeof st.lng==='number'&&Number.isFinite(st.lng)){
   req.lat=st.lat; req.lng=st.lng;
  }
  const data=await host.appleMapsSnapshot(req);
  if(data?.ok===true&&typeof data.image_data_url==='string'&&/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(data.image_data_url)){
   st.image_data_url=data.image_data_url;
   if(typeof data.lat==='number'&&Number.isFinite(data.lat)){ st.lat=data.lat; if(st.centerLat===null) st.centerLat=data.lat; }
   if(typeof data.lng==='number'&&Number.isFinite(data.lng)){ st.lng=data.lng; if(st.centerLng===null) st.centerLng=data.lng; }
   if(data.name) st.name=String(data.name);
   if(data.address) st.address=String(data.address);
   if(data.country_code) st.country_code=String(data.country_code);
   if(data.region) st.region=String(data.region);
   if(data.map_url) st.map_url=String(data.map_url);
   st.error='';
  }else{
   st.error=data?.error||(document.documentElement.lang.toLowerCase().startsWith('en')?'Map snapshot unavailable.':'Apple 地图快照暂不可用。');
  }
 }catch(err){
  st.error=err?.message||'apple_maps_snapshot_failed';
 }finally{
  st.loading=false;
  if(panelSub==='map:'+id) renderPanel();
 }
}
function openMapPanel(payload={}){
 const query=String(payload?.query||payload?.destination||payload?.name||'').trim();
 const id=String(payload?.id||payload?.panelId||query||'default').trim()||'default';
 const existing=MAP_PANELS.get(id);
 const lat=typeof payload?.lat==='number'&&Number.isFinite(payload.lat)?payload.lat:(existing?.lat??null);
 const lng=typeof payload?.lng==='number'&&Number.isFinite(payload.lng)?payload.lng:(existing?.lng??null);
 const st={
  id,
  query:query||existing?.query||'',
  name:String(payload?.name||existing?.name||query||'').trim(),
  address:String(payload?.address||existing?.address||'').trim(),
  country_code:String(payload?.country_code||existing?.country_code||'').trim(),
  region:String(payload?.region||existing?.region||'').trim(),
  lat,
  lng,
  centerLat:existing?.centerLat??lat,
  centerLng:existing?.centerLng??lng,
  spanMeters:Number(payload?.spanMeters)||existing?.spanMeters||1400,
  mapType:['standard','hybrid','satellite'].includes(payload?.mapType)?payload.mapType:(existing?.mapType||'standard'),
  image_data_url:String(payload?.image_data_url||existing?.image_data_url||'').trim(),
  map_url:String(payload?.map_url||existing?.map_url||'').trim(),
  loading:existing?.loading||false,
  error:existing?.error||'',
 };
 MAP_PANELS.set(id,st);
 panelSub='map:'+id;
 renderPanel();
 showPanelWide();
 if(isSmall()) openPanel();
 if(!existing||!st.image_data_url){
  void refreshMapPanelSnapshot(id);
 }
 return st;
}
function renderPanel(){
 const B=$('#p-body'); if(!B) return;
 if($('#app')?.dataset?.dshResourceOpen==='true'&&!panelSub){ applyCalm(); scheduleSyncShellState(); return; }
 const subChanged=panelSub!==lastPanelSub; lastPanelSub=panelSub;
 const subBack=$('#sub-back'); if(subBack) subBack.hidden=!panelSub||panelSub==='settings';
 $('#panel')?.classList?.toggle('in-detail',!!panelSub&&panelSub!=='settings');
 const animateSub=()=>{ if(subChanged&&!matchMedia('(prefers-reduced-motion:reduce)').matches){ B.classList.remove('enter'); void B.offsetWidth; B.classList.add('enter'); } };
 const unreadHTML=!panelSub?renderBackstageUnreadHTML():'';
 const finishPanel=()=>{
  if(unreadHTML&&!B.querySelector('[data-backstage-unread]')) B.insertAdjacentHTML('afterbegin',unreadHTML);
  if(activeTaskDetailId&&document.getElementById('desktop-task-detail-modal')?.open){
   const cur=TASKS.find(x=>x.id===activeTaskDetailId);
   if(cur) renderTaskDetailModalContent(cur,activeTaskDetailId);
  }
  applyCalm();
  scheduleSyncShellState();
 };
 if(panelSub==='settings'||panelSub==='memory'){ settingsPanel(B); animateSub(); finishPanel(); return }
 if(panelSub&&panelSub.startsWith('map:')){
  const mapId=panelSub.slice(4);
  const st=MAP_PANELS.get(mapId);
  if(st){
   const lang=document.documentElement.lang.toLowerCase().startsWith('en')?'en':'zh';
   $('#p-title').textContent=(lang==='en'?'Apple Maps':'Apple 地图')+(st.name||st.query?` · ${st.name||st.query}`:'');
   B.innerHTML=renderAppleMapRightPanelHTML(st,{lang});
   const panelEl=B.querySelector('[data-apple-map-panel="true"]');
   panelEl?.querySelectorAll('[data-apple-map-zoom]')?.forEach(btn=>{
    btn.addEventListener('click',()=>{
     const dir=btn.dataset.appleMapZoom;
     const cur=st.spanMeters||1400;
     st.spanMeters=dir==='in'?Math.max(150,Math.round(cur*0.55)):Math.min(500000,Math.round(cur*1.8));
     void refreshMapPanelSnapshot(mapId);
    });
   });
   panelEl?.querySelectorAll('[data-apple-map-pan]')?.forEach(btn=>{
    btn.addEventListener('click',()=>{
     const dir=btn.dataset.appleMapPan;
     if(dir==='reset'){
      if(typeof st.centerLat==='number') st.lat=st.centerLat;
      if(typeof st.centerLng==='number') st.lng=st.centerLng;
      st.spanMeters=1400;
      void refreshMapPanelSnapshot(mapId);
      return;
     }
     if(typeof st.lat!=='number'||typeof st.lng!=='number') return;
     const span=st.spanMeters||1400;
     const dLat=(span*0.35)/111320;
     const cosLat=Math.max(0.2,Math.cos((st.lat*Math.PI)/180));
     const dLng=(span*0.35)/(111320*cosLat);
     if(dir==='n') st.lat=Math.min(85,st.lat+dLat);
     else if(dir==='s') st.lat=Math.max(-85,st.lat-dLat);
     else if(dir==='e') st.lng=st.lng+dLng;
     else if(dir==='w') st.lng=st.lng-dLng;
     void refreshMapPanelSnapshot(mapId);
    });
   });
   panelEl?.querySelectorAll('[data-apple-map-type]')?.forEach(btn=>{
    btn.addEventListener('click',()=>{
     const nextType=btn.dataset.appleMapType;
     if(['standard','hybrid','satellite'].includes(nextType)){
      st.mapType=nextType;
      void refreshMapPanelSnapshot(mapId);
     }
    });
   });
   animateSub(); finishPanel(); return;
  }
  panelSub=null;
 }
 if(isMimiView()){
  if(isMimiVmOnlyRightRail()&&!panelSub){
   $('#p-title').textContent=document.documentElement.lang.toLowerCase().startsWith('en')?'VM':'虚拟机';
   B.replaceChildren?.();
   animateSub(); finishPanel(); return;
  }
  if(!mimiOpen&&!panelSub&&(hasActiveBackstageTasks()||!ctx.fixture)&&!isSmall()){
   const runs=ctx.fixture?'':runsHTML(['c0','mimi']);
   $('#p-title').textContent=document.documentElement.lang.toLowerCase().startsWith('en')?(ctx.fixture?'Workshop tasks':'Tasks'):(ctx.fixture?'工坊任务':'任务');
   B.innerHTML=(hasActiveBackstageTasks()?`<p class="wlead">${taskSummary(TASKS)}</p>${tasksHTML(TASKS)}`:`<p class="ro">${L('暂无进行中的任务','No tasks in progress')}</p>`)+(runs?`<details class="calm-fold" data-runtime-log-fold><summary>${L('运行历史','Run history')}</summary>${runs}</details>`:'');
   animateSub(); finishPanel(); return;
  }
  mimiPanel(B); animateSub(); finishPanel(); return;
 }
 if(panelSub==='workers'){ $('#p-title').textContent='worker';
  const cnt=k=>WORKERS.filter(w=>w.st===k).length;
  const list=wFilter==='all'?WORKERS:WORKERS.filter(w=>w.st===wFilter);
  const shown=list.filter(w=>!wq||(w.pkg+w.model+w.what).toLowerCase().includes(wq.toLowerCase()));
  const wr=w=>`<button class="wrow" data-act="worker" data-id="${w.id}"><i class="pip" style="background:${w.st==='stuck'?'var(--bad)':w.st==='run'?'var(--ink-2)':'var(--rest)'}"></i><span class="t"><b>${esc(w.pkg)} · ${esc(w.what)}</b><span class="s">${esc(w.model)} · ${w.t}</span></span></button>`;
  const open=FLAGS.filter(f=>!f.st), closed=FLAGS.filter(f=>f.st);
  let body=`<p class="wlead">${cnt('run')} 个在跑，${cnt('wait')} 个写完了总控在收${cnt('stuck')?`，${cnt('stuck')} 个卡住总控已停了重试`:''}。这些不用你管。</p>`;
  body+=`<div class="d-h">督工的疑点${open.length?` · ${open.length}`:''}</div>`;
  body+=open.map(f=>`<div class="flag" id="${f.id}"><span class="k">${esc(f.kind)}</span><b>${esc(f.pkg)} · ${esc(f.worker)}</b><p>${esc(f.claim)}</p>${openFlag.has(f.id)?`<ul>${f.ev.map(e=>`<li>${esc(e)}</li>`).join('')}</ul>`:''}<button class="evbtn" data-act="flag-ev" data-id="${f.id}" aria-expanded="${openFlag.has(f.id)}">${openFlag.has(f.id)?'收起证据':`看证据 · ${f.ev.length} 条`}</button><div class="three two"><button data-act="flag" data-id="${f.id}" data-v="ok">没问题</button><button class="primary" data-act="flag" data-id="${f.id}" data-v="redo">打回重做</button></div></div>`).join('')||'<p class="ro" style="margin-bottom:6px">督工没发现问题。</p>';
  body+=closed.map(f=>`<div class="after flagdone"><span>${f.st==='redo'?`已打回 ${esc(f.pkg)}，${esc(f.worker)} 带着证据重做`:`${esc(f.pkg)} 标为没问题`}</span><button data-act="flag-undo" data-id="${f.id}">撤销</button></div>`).join('');
  body+=`<div class="d-h">全部 worker</div><div class="seg" role="tablist">${[['all','全部',WORKERS.length],['run','在跑',cnt('run')],['stuck','卡住',cnt('stuck')],['done','已完成',cnt('done')]].map(c=>`<button role="tab" data-act="wfilter" data-id="${c[0]}" aria-selected="${wFilter===c[0]}">${c[1]}<em class="${c[0]==='stuck'&&c[2]?'bad':''}">${c[2]}</em></button>`).join('')}</div><label class="wfind"><span class="sr">搜 worker</span><input id="wq" placeholder="搜任务包、模型" value="${esc(wq)}"></label>`;
  const by={}; shown.forEach(w=>(by[w.pkg]=by[w.pkg]||[]).push(w)); body+=Object.keys(by).map(k=>`<div class="pkg ${openPkg.has(k)?'open':''}"><button data-act="pkg" data-id="${esc(k)}" aria-expanded="${openPkg.has(k)}"><svg class="ico" viewBox="0 0 24 24"><use href="#i-back" transform="rotate(180 12 12)"/></svg>${esc(k)}${by[k].some(w=>w.st==='stuck')?'<i class="pip" style="background:var(--bad)"></i>':''}<em>${by[k].length}</em></button><div class="in">${by[k].map(wr).join('')}</div></div>`).join('')||'<p class="ro">没有符合的 worker。</p>';
  B.innerHTML=body; animateSub(); const wi=$('#wq'); wi?.addEventListener('input',()=>{ wq=wi.value; const pos=wi.selectionStart; renderPanel(); const n=$('#wq'); n?.focus(); n?.setSelectionRange?.(pos,pos) }); finishPanel(); return }
 if(panelSub&&panelSub.startsWith('wk:')){ const w=WORKERS.find(x=>x.id===panelSub.slice(3)); $('#p-title').textContent=w.pkg;
  B.innerHTML=`<div class="d-meta" style="margin-top:4px">${esc(WSTATE[w.st])} · ${esc(w.model)} · ${w.t}</div><div class="d-title">${esc(w.what)}</div>${(()=>{ const t={at:w.st==='done'?5:w.st==='wait'?2:1,stuck:w.st==='stuck'}; return `<div style="margin:0 8px">${chainHTML(t)}</div>` })()}<div class="d-h">它的权限</div><p class="d-p">只在 ${esc(w.pkg)} 自己的分支和 worktree 里写，不碰 main，不发外部消息。</p>`+(w.st==='wait'?`<p class="ro" style="margin-top:14px">总控会收它的结果，不用你动手。</p>`:w.st==='stuck'?`<p class="ro" style="margin-top:14px">总控已停了重试，会在对话里问你要不要换思路重派。</p>`:''); animateSub(); finishPanel(); return }
 if(panelSub&&panelSub.startsWith('tk:')){ const t=TASKS.find(x=>x.id===panelSub.slice(3)); if(t){ $('#p-title').textContent=t.name; B.innerHTML=taskDetail(t); animateSub(); finishPanel(); return } panelSub=null }
 if(panelSub==='pools'){ $('#p-title').textContent='号池额度'; B.innerHTML=poolsHTML(); animateSub(); finishPanel(); return }
 if(panelSub&&panelSub.startsWith('art:')){ const a=panelSub.slice(4); $('#p-title').textContent=a; const txt=ARTS[a]||'（空）'; B.innerHTML=/\.patch$|\.diff$/.test(a)?`<div class="code diff">${txt.split('\n').map(l=>`<span class="${/^\+(?!\+\+)/.test(l)?'add':/^-(?!--)/.test(l)?'del':/^@@/.test(l)?'hunk':''}">${esc(l)||' '}</span>`).join('')}</div>`:`<div class="code">${esc(txt)}</div>`; animateSub(); finishPanel(); return }
 if(view==='org'){ const x=seat(orgSel); $('#p-title').textContent=x?x.name:'组织'; B.innerHTML=x?seatDetail(x):orgOverview(); finishPanel(); return }
 const g=grp(view), b=bot(view);
 if(g){ $('#p-title').textContent=g.name;
  const gt=TASKS.filter(t=>g.members.includes(t.owner));
  B.innerHTML=(gt.length?`<p class="wlead">${taskSummary(gt)}</p>`:'')+tasksHTML(gt)+
   `<div class="d-h mrow">成员<button data-act="manage-members">${manageMembers?'完成':'管理'}</button></div>`+(manageMembers?`<div class="members">${['mimi','c0','a1','a2','a3','w1','w2','w3','w4'].map(m=>`<button class="mchip ${g.members.includes(m)?'on':''}" data-act="member" data-id="${m}" aria-pressed="${g.members.includes(m)}">${esc(bot(m).name.replace('秘秘 · ',''))}</button>`).join('')}</div>`:`<p class="d-p mline">${g.members.map(m=>{ const b=bot(m); return esc(b.name.replace('秘秘 · ','')) }).join('、')}</p>`)+(g.mine?`<button class="dropbtn" data-act="drop-group" data-id="${g.id}">解散这个群</button>`:'')+
   `<div class="d-h">例行任务</div>${routinesHTML(ROUTINES.filter(r=>g.members.includes(r.owner)))}`;
 }else if(b.kind==='cond'){ $('#p-title').textContent='总控';
  const livePools=ctx.fixture?POOLS:(Array.isArray(POOLS)?POOLS:[]);
  const liveRoutines=ctx.fixture?ROUTINES:(Array.isArray(ROUTINES)?ROUTINES:[]);
  const liveLogs=Array.isArray(LOGS.c0)?LOGS.c0:[];
  B.innerHTML=(TASKS.length?`<p class="wlead">${taskSummary(TASKS)}</p>${tasksHTML(TASKS)}`:(ctx.fixture?`<p class="wlead">${taskSummary(TASKS)}</p>${tasksHTML(TASKS)}`:''))+
   (livePools.length?`<div class="d-h">号池额度</div>${poolsHTML()}`:'')+
   (liveRoutines.length?`<div class="d-h">例行任务</div>${routinesHTML(liveRoutines)}`:'')+
   (liveLogs.length?`<details class="calm-fold" data-runtime-log-fold><summary>${L('运行日志与决策记录','Runtime logs & decisions')} (${liveLogs.length})</summary><ul class="log">${liveLogs.map(l=>`<li><time>${l[0]}</time><span>${esc(l[1])}</span></li>`).join('')}</ul></details>`:'');
 }else{ $('#p-title').textContent=b.name;
  const ts=TASKS.filter(t=>t.owner===b.id), rs=ROUTINES.filter(r=>r.owner===b.id);
  const sx=seat(b.id), runs=runsHTML([b.id]), lg=LOGS[b.id]||[];
  B.innerHTML=(sx?seatDetail(sx,true):'')+(ts.length?`<div class="d-h" style="margin-top:4px">手上的任务</div>${tasksHTML(ts)}`:'')+(rs.length?`<div class="d-h">例行任务</div>${routinesHTML(rs)}`:'')+(sx&&runs.includes('还没有')?'':`<details class="calm-fold" data-runtime-log-fold><summary>${L('运行历史','Run history')}</summary>${runs}</details>`)+(lg.length?`<details class="calm-fold" data-runtime-log-fold><summary>${b.id==='mimi'?L('最近转派','Recent handoffs'):L('工作日志','Activity log')} (${lg.length})</summary><ul class="log">${lg.map(l=>`<li><time>${l[0]}</time><span>${esc(l[1])}</span></li>`).join('')}</ul></details>`:sx?'':'<details class="calm-fold" data-runtime-log-fold><summary>'+L('工作日志','Activity log')+'</summary><p class="d-p">还没有记录。</p></details>');
 }
 finishPanel();
}
function openPanel(){ $('#app').classList.add('today-open'); $('#app').classList.remove('drawer'); syncPanelBtn() }
function closePanel(){ $('#app').classList.remove('today-open'); syncPanelBtn() }

/* ================= 模拟回复 ================= */
const wait=ms=>new Promise(r=>setTimeout(r,ms)); let busy=false;
function logTo(id,text){ (LOGS[id]=LOGS[id]||[]).unshift([nowT(),text]) }
function advance(t,toAt){ t.at=toAt; t.stuck=false; observeTaskTransitions(TASKS); if(view) renderPanel() }
async function reply(text){ if(!ctx.fixture) return ctx.dispatch('chat:send',{value:text,view});
 busy=true; const g=grp(view); let target=isSide(view)?'mimi':view;
 if(g){ const m=text.match(/@([一-龥A-Za-z]+)/); const hit=m&&BOTS.find(b=>b.name===m[1]||b.name.endsWith(m[1])); target=hit&&g.members.includes(hit.id)?hit.id:g.id==='g2'?'mimi':'c0'; if(g.id==='g1'&&!hit){ push(view,{who:'mimi',text:'好，已经排进去了。'}); await wait(500) } }
 const tb=bot(target); if(isMimiView()) setMood('thinking'); const w=push(view,{working:1,who:target,text:'在想'}); await wait(700);
 const drop=()=>{ THREADS[view].splice(THREADS[view].indexOf(w),1) };
 if(target==='w1'){ drop(); push(view,{who:'w1',text:'收到，开始做。做完交给验收。'}); logTo('w1','领到新活：'+text.slice(0,18)); await wait(900); push(view,{handoff:1,from:'w1',to:'w2',text:'改动在 fix/R7 分支，2 个文件，测试 18 条通过。清单在 report.md。'}); TASKS.unshift({id:'R7',name:'fix/R7 · '+text.replace(/@\S+\s?/,'').slice(0,10),owner:'w1',at:2,ts:[nowT(),nowT(),nowT()],arts:['report.md']}); bot('w1').act='R7 写完了，等总控收结果'; }
 else if(target==='w2'){ drop(); push(view,{who:'w2',text:'R6 验收通过：超时从 30s 降到 4s，没有越界改动。'}); const t=TASKS.find(x=>x.id==='R6'); if(t&&t.at<4) advance(t,4); bot('w2').act='R6 验收通过'; logTo('w2','R6 验收通过'); }
 else if(target==='w3'){ drop(); push(view,{who:'w3',text:'看过了：派工链路完整，完成队列没有积压。vpn/MODEL 同一失败两轮没有新证据，建议交给总控重派。'}) }
 else if(target==='c0'){ drop(); const t=TASKS.find(x=>x.at===4)||TASKS.find(x=>x.at===3);
  const flags=needYou(), st=TASKS.find(x=>x.stuck);
  if(t){ const was=t.at; advance(t,t.at===4?5:4); logTo('c0',(was===4?'合并交付 ':'派验收 ')+t.name); push(view,{who:'c0',text:`${t.name} ${was===4?'验收过了，我已合进 main，记入决策记录':'结果收到了，已派验收'}。`}) } else push(view,{who:'c0',text:'都在按链路推进，没有新进展。'});
  if(flags||st) push(view,{who:'c0',text:`等你的只有${[flags?`督工的 ${flags} 条疑点（在 worker 列表里）`:'',st?`${st.name} 要不要换思路重派`:''].filter(Boolean).join('，和 ')}。`}) }
 else if(target==='mimi'&&/记住|记一下|记得/.test(text)){ drop(); setMood('writing'); await wait(400); MEMORY.unshift({id:'x'+Date.now(),text:text.replace(/^(请|帮我)?(记住|记一下|记得)[：:，, ]*/,'')||text,when:'今天'}); push(view,{who:'mimi',text:'记下了。'}); if(panelSub==='memory') renderPanel() }
 else if(target==='mimi'&&guPick(text)){ drop(); await guStream(view,guPick(text)) }
 else if(target==='mimi'&&/今天|早报/.test(text)){ drop(); setMood('writing'); await wait(500); push(view,{who:'mimi',text:'今天三件事：\n1. 周一交作业，还差参考文献\n2. 导师问会议时间，草稿备好了\n3. 昨晚刷到 2 条值得看',links:['f1','f2']}) }
 else if(target==='mimi'&&text==='__file'){ drop(); setMood('writing'); await wait(500); push(view,{who:'mimi',text:'收到了，我先看一遍，有要你决定的再叫你。'}) }
 else if(target==='mimi'){ drop(); setMood('writing'); await wait(300); const R=[[/账|订阅|报销|扣费|花了|钱/,'fin'],[/合同|条款|法|协议/,'law'],[/密钥|权限|安全|暴露|泄露/,'sec'],[/调研|拆解|竞品|资料|查查/,'research'],[/论文|文献|zotero|Zotero/,'a2'],[/代理|vpn|VPN|vps|VPS|额度|节点/,'a3'],[/B ?站|抖音|视频|刷/,'a1'],[/代码|修|部署|bug|施工|派工/,'c0']]; const hit=R.find(r=>r[0].test(text)); const to=hit&&seat(hit[1]);
  push(view,{who:'mimi',text:to?`交给${to.name}了，办完告诉你。`:SEAT_REPLY.mimi}); if(to) logTo('mimi','转给'+to.name+'：'+text.slice(0,18)) }
 else { drop(); push(view,{who:target,text:SEAT_REPLY[target]||'收到，已经排进今晚的谷时。'}) }
 POOLS[0].v=Math.max(0,POOLS[0].v-3); renderPools(); renderList(); if(isWide()||$('#app').classList.contains('today-open')) renderPanel(); busy=false; if(isMimiView()) setMood('idle')
}
function send(text,quote){ if(ctx.routeSync('chat:send',{value:text,view,quote,dataset:{}})) return; text=text.trim(); if(!text||busy) return; push(view,quote?{me:1,text,quote}:{me:1,text}); reply(text) }

/* ================= 助手模式切换（normal | brainstorm | study） ================= */
const HELPER_MODES=[
 {id:'normal',zh:'常规',en:'Normal',hintZh:'直接帮你推进',hintEn:'Direct help'},
 {id:'brainstorm',zh:'发散',en:'Brainstorm',hintZh:'先一起想点子',hintEn:'Explore ideas'},
 {id:'study',zh:'学习',en:'Study',hintZh:'一步步带你学',hintEn:'Learn step by step'}
];
let helperMode='normal', activeHelperSessionId=null, pendingPreSessionMode=null;
const sessionHelperModes=new Map();
const readSessionStoredMode=sid=>{
 if(!sid)return null;
 try{
  const storage=document.defaultView?.sessionStorage || globalThis.sessionStorage;
  if(!storage)return null;
  const key='ui26-drafts:v1:'+JSON.stringify([ctx.auth?.principal,ctx.auth?.profile]);
  const raw=storage.getItem(key);if(!raw)return null;
  const parsed=JSON.parse(raw);
  const row=parsed?.rows&&Object.hasOwn(parsed.rows,sid)?parsed.rows[sid]:null;
  return ['normal','brainstorm','study'].includes(row?.mode)?row.mode:null;
 }catch{return null;}
};
let helperModeBar=null;
function hasActiveThreadMessages(){
 const list=THREADS[view];
 if(Array.isArray(list)&&list.some(m=>m&&!m.stamp))return true;
 return Boolean(thread?.querySelector?.('.bub, .mine, .handoff, .guard, [data-message-row-key]'));
}
function syncHelperModeBarVisibility(){
 if(!helperModeBar)return;
 const allowEmptyNewWindow=view!=='org'&&(view==='mimi'||isSide(view))&&!hasActiveThreadMessages();
 helperModeBar.hidden=!allowEmptyNewWindow;
}
function helperModeMenuHTML({heading=true}={}){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const pills=HELPER_MODES.map(m=>`<button type="button" role="menuitemradio" class="menu-mode-pill" data-helper-mode-pick="${m.id}" aria-checked="${String(helperMode===m.id)}" title="${en?m.hintEn:m.hintZh}">${en?m.en:m.zh}</button>`).join('');
 return `${heading?`<h6>${en?'Response mode':'回复方式'}</h6>`:`<div class="menu-mode-lbl">${en?'Response mode':'回复方式'}</div>`}<div class="menu-mode-pills" role="group" aria-label="${en?'Response mode':'回复方式'}">${pills}</div>`;
}
function syncHelperModeBar(){
 const addBtn=$('.comp .add');
 if(addBtn?.dataset)addBtn.dataset.helperMode=helperMode;
 if(!helperModeBar)return;
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 helperModeBar.dataset.helperMode=helperMode;
 helperModeBar.setAttribute('aria-label',en?'Response mode':'回复方式');
 const caption=helperModeBar.querySelector('[data-helper-mode-caption]');
 if(caption)caption.textContent=en?'Mode':'方式';
 const hint=helperModeBar.querySelector('[data-helper-mode-hint]');
 const activeSpec=HELPER_MODES.find(m=>m.id===helperMode)||HELPER_MODES[0];
 if(hint)hint.textContent=en?activeSpec.hintEn:activeSpec.hintZh;
 for(const btn of helperModeBar.querySelectorAll('[data-helper-mode]')){
  const m=HELPER_MODES.find(x=>x.id===btn.dataset.helperMode);
  if(!m)continue;
  const on=m.id===helperMode;
  btn.setAttribute('aria-checked',String(on));
  btn.tabIndex=on?0:-1;
  btn.title=en?m.hintEn:m.hintZh;
  btn.textContent=en?m.en:m.zh;
 }
 const menuEl=$('#menu');
 if(menuEl)for(const btn of menuEl.querySelectorAll('[data-helper-mode-pick]')){
  btn.setAttribute('aria-checked',String(btn.dataset.helperModePick===helperMode));
 }
 syncHelperModeBarVisibility();
}
function setHelperMode(nextMode,{dispatch=true}={}){
 const normalized=HELPER_MODES.some(m=>m.id===nextMode)?nextMode:'normal';
 helperMode=normalized;
 if(activeHelperSessionId){sessionHelperModes.set(activeHelperSessionId,normalized);pendingPreSessionMode=null;}
 else {pendingPreSessionMode=normalized;}
 syncHelperModeBar();
 if(dispatch&&typeof ctx.dispatch==='function'){
  Promise.resolve(ctx.dispatch('chat:set-mode',{mode:normalized,...(activeHelperSessionId?{session_id:activeHelperSessionId}:{})})).catch(()=>{});
 }
 ctx.emit?.('shell:helper-mode',{mode:normalized,session_id:activeHelperSessionId});
 return normalized;
}
function mountHelperModeBar(){
 const composer=$('#composer');
 if(!composer||typeof document.createElement!=='function')return;
 helperModeBar=composer.querySelector('[data-helper-mode-bar]');
 if(!helperModeBar){
  helperModeBar=document.createElement('div');
  helperModeBar.id='helper-mode-bar';
  helperModeBar.className='helper-mode-bar';
  helperModeBar.dataset.helperModeBar='';
  helperModeBar.setAttribute('role','radiogroup');
  const caption=document.createElement('span');
  caption.className='helper-mode-caption';
  caption.dataset.helperModeCaption='';
  const group=document.createElement('div');
  group.className='helper-mode-pills';
  for(const m of HELPER_MODES){
   const btn=document.createElement('button');
   btn.type='button';
   btn.className='helper-mode-btn';
   btn.setAttribute('role','radio');
   btn.dataset.helperMode=m.id;
   group.append(btn);
  }
  const hint=document.createElement('span');
  hint.className='helper-mode-hint';
  hint.dataset.helperModeHint='';
  helperModeBar.append(caption,group,hint);
  const compEl=$('#comp');
  if(compEl&&compEl.parentElement===composer){
   compEl.insertAdjacentElement?compEl.insertAdjacentElement('afterend',helperModeBar):composer.append(helperModeBar);
  }else{
   composer.append(helperModeBar);
  }
 }
 helperModeBar.addEventListener('click',e=>{
  const btn=e.target?.closest?.('[data-helper-mode]');
  if(!btn)return;
  e.preventDefault();
  setHelperMode(btn.dataset.helperMode,{dispatch:true});
 });
 helperModeBar.addEventListener('keydown',e=>{
  const btn=e.target?.closest?.('[data-helper-mode]');
  if(!btn)return;
  const idx=HELPER_MODES.findIndex(m=>m.id===btn.dataset.helperMode);
  if(idx<0)return;
  let nextIdx=-1;
  if(e.key==='ArrowRight'||e.key==='ArrowDown')nextIdx=(idx+1)%HELPER_MODES.length;
  else if(e.key==='ArrowLeft'||e.key==='ArrowUp')nextIdx=(idx-1+HELPER_MODES.length)%HELPER_MODES.length;
  else if(e.key==='Home')nextIdx=0;
  else if(e.key==='End')nextIdx=HELPER_MODES.length-1;
  if(nextIdx<0)return;
  e.preventDefault();
  const nextId=HELPER_MODES[nextIdx].id;
  setHelperMode(nextId,{dispatch:true});
  helperModeBar.querySelector(`[data-helper-mode="${nextId}"]`)?.focus?.();
 });
 syncHelperModeBar();
}
mountHelperModeBar();
const offHelperModeChanged=ctx.on?.('chat:mode-changed',p=>{
 if(!p?.mode||!HELPER_MODES.some(m=>m.id===p.mode))return;
 if(p.session_id)sessionHelperModes.set(p.session_id,p.mode);
 if(!activeHelperSessionId||!p.session_id||p.session_id===activeHelperSessionId){
  helperMode=p.mode;
  syncHelperModeBar();
 }
});
const offHelperSession=ctx.on?.('chat:session',p=>{
 const sid=p?.session_id||null;
 activeHelperSessionId=sid;
 if(!sid)return;
 const known=sessionHelperModes.get(sid)||readSessionStoredMode(sid);
 if(known){
  helperMode=known;
  sessionHelperModes.set(sid,known);
  pendingPreSessionMode=null;
  syncHelperModeBar();
 }else if(pendingPreSessionMode&&pendingPreSessionMode!=='normal'){
  const applyMode=pendingPreSessionMode;
  pendingPreSessionMode=null;
  setHelperMode(applyMode,{dispatch:true});
 }else{
  helperMode='normal';
  syncHelperModeBar();
 }
});

const offHelperProjection=ctx.on?.('chat:projection',()=>{syncHelperModeBarVisibility();decorateExpandableGenUI();applyCalm();});

/* ================= R2: 2-Button Composer (no permanent inline .comp-tool buttons; ASR deferred) ================= */
function ensureTuneSymbol(){
 if(typeof document.getElementById!=='function'||document.getElementById('i-tune'))return;
 const defs=document.querySelector?.('svg defs');
 if(!defs)return;
 const ns='http://www.w3.org/2000/svg';
 if(typeof document.createElementNS==='function'){
  const sym=document.createElementNS(ns,'symbol');
  sym.setAttribute('id','i-tune');
  sym.setAttribute('viewBox','0 0 24 24');
  sym.innerHTML='<path fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" d="M4.5 7.5h15M4.5 12h15M4.5 16.5h15"/><circle cx="9" cy="7.5" r="1.8" fill="var(--sheet)" stroke="currentColor" stroke-width="1.7"/><circle cx="15" cy="12" r="1.8" fill="var(--sheet)" stroke="currentColor" stroke-width="1.7"/><circle cx="10.5" cy="16.5" r="1.8" fill="var(--sheet)" stroke="currentColor" stroke-width="1.7"/>';
  defs.appendChild(sym);
 }
}
function syncComposerInlineTools(){
 ensureTuneSymbol();
 const comp=$('#comp'); if(!comp)return;
 comp.querySelector('[data-composer-inline-tools]')?.remove?.();
 for(const el of comp.querySelectorAll('.comp-tools, .comp-tool, [data-act="mic"]')) el.remove?.();
 if(FIRST_RELEASE_ASR_DEFERRED){
  const recBtn=comp.querySelector('[data-act="stop-rec"]'); if(recBtn) recBtn.hidden=true;
  const recEl=comp.querySelector('.rec'); if(recEl) recEl.hidden=true;
 }
}
syncComposerInlineTools();

/* ================= 输入 ================= */
const draftsByView=new Map(), attachmentsByView=new Map(), scrollByView=new Map();
const TOAST_COOLDOWN_MS=1600;
const input=$('#input');
function grow(){ input.style.height='auto'; input.style.height=Math.min(input.scrollHeight,160)+'px' }
input.addEventListener('input',()=>{ draftsByView.set(view,input.value); grow(); $('#comp').classList.toggle('has-text',!!input.value.trim()) });
input.addEventListener('keydown',e=>{ if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){ e.preventDefault(); $('#composer').requestSubmit() }});
$('#composer').addEventListener('submit',e=>{ e.preventDefault(); draftsByView.set(view,''); attachmentsByView.set(view,[]); if(ctx.routeSync('chat:send',{value:input.value,view,attachments:[...attached],element:e.target,event:e,dataset:{}})) return; const v=input.value; input.value=''; grow(); $('#comp').classList.remove('has-text');
 if(isMimiView()&&attached.length){ const q=attached.find(a=>a.quote), files=attached.filter(a=>!a.quote); attached=[]; renderAttach(); files.forEach(a=>push(view,a.img?{me:1,img:a.img,name:a.name,text:''}:{me:1,text:'文件：'+a.name+' · '+a.size})); if(v.trim()||q){ send(v.trim()||'看看这条',q&&q.quote) } else { busy||reply('__file') } return }
 send(v) });
$('#file-in').addEventListener('change',e=>{ if(ctx.routeSync('attachments:file',{files:[...e.target.files],element:e.target,event:e,dataset:{}})) return; const f=e.target.files[0]; if(f){ attached.push({name:f.name,size:f.size>1048576?(f.size/1048576).toFixed(1)+' MB':Math.max(1,Math.round(f.size/1024))+' KB'}); renderAttach() } e.target.value='' });
$('#img-in').addEventListener('change',e=>{ if(ctx.routeSync('attachments:image',{files:[...e.target.files],element:e.target,event:e,dataset:{}})) return; const f=e.target.files[0]; if(f){ attached.push({name:f.name,img:URL.createObjectURL(f)}); renderAttach() } e.target.value='' });
$('#wave').innerHTML=Array.from({length:30},(_,i)=>`<i style="animation-delay:${(i*37%11)/10}s"></i>`).join('');
function toast(t){ let el=$('#toast'); if(!el){ el=document.createElement('div'); el.id='toast'; el.className='toast'; document.body.appendChild(el) } el.setAttribute('role','status'); el.setAttribute('aria-live','polite'); const clean=sanitizeUserText(t,''); const msg=clean||((globalThis.document?.documentElement?.lang||'').startsWith('en')?'Service temporarily unavailable':'服务暂未连接，请稍后重试'); const now=Date.now(); if(el.classList.contains('on')&&el._lastToast&&el._lastToast.msg===msg&&(now-el._lastToast.at)<TOAST_COOLDOWN_MS) return; el._lastToast={msg,at:now}; el.textContent=msg; el.classList.add('on'); clearTimeout(el._t); el._t=setTimeout(()=>el.classList.remove('on'),TOAST_COOLDOWN_MS) }
/* 手机手势：左边缘右滑开名单，左滑关；详情浮层右滑返回或关闭 */
let sx0=null, sy0=0, sFrom='';
addEventListener('touchstart',e=>{ if(!isSmall()) return; const t=e.touches[0]; sx0=t.clientX; sy0=t.clientY; const A=$('#app').classList; sFrom=A.contains('drawer')?'drawer':A.contains('today-open')?'panel':(sx0<24?'edge':'') },{passive:true});
addEventListener('touchend',e=>{ if(sx0===null||!sFrom) return; const t=e.changedTouches[0], dx=t.clientX-sx0, dy=Math.abs(t.clientY-sy0); sx0=null; if(dy>60||Math.abs(dx)<60) return;
 if(sFrom==='edge'&&dx>0) $('#app').classList.add('drawer');
 else if(sFrom==='drawer'&&dx<0) $('#app').classList.remove('drawer');
 else if(sFrom==='panel'&&dx>0){ if(panelSub&&panelSub!=='settings'){ $('#sub-back').click() } else closePanel() } },{passive:true});
/* 手机长按消息出现操作条 */
let lpT=0; thread.addEventListener('touchstart',e=>{ const bb=e.target.closest('.bub.mb'); if(!bb) return; lpT=setTimeout(()=>{ $$('.bub.mb.show').forEach(x=>x!==bb&&x.classList.remove('show')); bb.classList.add('show') },450) },{passive:true});
thread.addEventListener('touchend',()=>clearTimeout(lpT),{passive:true}); thread.addEventListener('touchmove',()=>clearTimeout(lpT),{passive:true});
document.addEventListener('submit',e=>{ const f=e.target.closest('.addstep'); if(!f) return; e.preventDefault(); if(ctx.routeSync('goal:add-step',{id:f.dataset.goal,value:f.querySelector('input').value,element:f,event:e,dataset:{...f.dataset}})) return; const v=f.querySelector('input').value.trim(); if(!v){ f.querySelector('input').focus(); return } const g=GOALS.find(x=>x.id===f.dataset.goal); g.steps.push([v,0]); renderPanel(); setTimeout(()=>$('#step-in')?.focus(),30) });
$('#find-in').addEventListener('input',e=>{ q=e.target.value.trim(); renderList() });

/* ================= 菜单 ================= */
const menu=$('#menu'); let owner=null;
menu.addEventListener('keydown',e=>{ if(e.key==='Enter'&&e.target.id==='mf-name'){ e.preventDefault(); menu.querySelector('.mbtns .primary')?.click() } });

function buildAddMenuHTML({extraSectionsHtml=''}={}){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const activeSpec=HELPER_MODES.find(m=>m.id===helperMode)||HELPER_MODES[0];
 const modeLabel=en?activeSpec.en:activeSpec.zh;
 return `<div class="menu-r2" data-r2-add-menu="true">`+
  `<div class="menu-group" data-menu-group="content">`+
   `<h6>${en?'Add content':'添加内容'}</h6>`+
   `<button role="menuitem" data-act="pick-file">${ic('file')}${en?'Upload file':'上传文件'}</button>`+
   `<button role="menuitem" data-act="pick-img">${ic('image')}${en?'Upload image':'上传图片'}</button>`+
  `</div>`+
  `<div class="menu-sep"></div>`+
  `<div class="menu-group" data-menu-group="tools">`+
   `<h6>${en?'Tools & capabilities':'工具与能力'}</h6>`+
   `<button role="menuitem" data-open-capabilities>${ic('grid')}${en?'Capabilities':'选择能力'}</button>`+
   `<button role="menuitem" data-act="desktop-helper-mode">${ic('tune')}${en?'Work mode':'工作模式'}<small>${esc(modeLabel)}</small></button>`+
   `<button role="menuitem" data-act="browser-viewport-toggle">${ic('globe')}${en?'Browser viewport':'浏览器视口'}</button>`+
  `</div>`+
  `<div class="menu-sep"></div>`+
  `<div class="menu-group" data-menu-group="runtime">`+
   `<button role="menuitem" data-act="desktop-model-picker">${ic('spark')}${en?'Model':'切换模型'}<small>${esc(selectedRuntimeModelLabel())}</small></button>`+
   `<button role="menuitem" data-act="desktop-env-picker">${ic('globe')}${en?'Execution env':'执行环境'}<small>${esc(selectedRuntimeEnvLabel())}</small></button>`+
  `</div>`+
  (extraSectionsHtml?`<div class="menu-sep"></div>${extraSectionsHtml}`:'')+
 `</div>`;
}
function normalizeExternalAddMenu(a,html){
 if(typeof html!=='string'||html.includes('data-r2-add-menu')) return html;
 const isAddTrigger=a?.dataset?.act==='mention-menu'||a?.classList?.contains?.('add');
 if(!isAddTrigger||!html.includes('data-act="pick-file"')||!html.includes('data-act="pick-img"')) return html;
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const mentionMatches=(html.match(/<button[^>]*data-act="(?:mention|chat:clear-target)"[\s\S]*?<\/button>/g)||[]).map(btn=>{
  if(btn.includes('<svg')) return btn;
  const icon=btn.includes('data-act="chat:clear-target"')?ic('nav-chat'):ic('at');
  return btn.replace(/(<button[^>]*>)/,`$1${icon}`);
 });
 const hasQuote=html.includes('data-act="quote"');
 const extraParts=[];
 if(mentionMatches.length) extraParts.push(`<h6>${en?'Mention someone':'@ 谁'}</h6>${mentionMatches.join('')}`);
 if(hasQuote) extraParts.push(`<button role="menuitem" data-act="quote">${ic('quote')}${en?'Quote recent finds':'引用昨夜刷到的'}</button>`);
 return buildAddMenuHTML({extraSectionsHtml:extraParts.join('<div class="menu-sep"></div>')});
}
function openMenu(a,html){
 const normalized=normalizeExternalAddMenu(a,html);
 menu.innerHTML=normalized;
 if(FIRST_RELEASE_ASR_DEFERRED){ for(const el of menu.querySelectorAll('[data-act="mic"]')) el.remove(); }
 localizeShellCopy();
 menu.classList.add('open'); owner=a;
 const isAdd=a?.dataset?.act==='mention-menu'||a?.classList?.contains?.('add');
 if(menu.dataset) menu.dataset.menuKind=isAdd?'composer-add':'context';
 if(isAdd&&normalized.includes('data-act="desktop-env-picker"')) void hydrateActiveRuntimeEnv();
 if(isAdd&&normalized.includes('data-act="desktop-model-picker"')) void hydrateActiveRuntimeModel();
 const offset=(a?.closest?.('#comp')||isAdd||!isSmall())?10:8;
 const r=a.getBoundingClientRect(), mw=menu.offsetWidth, mh=menu.offsetHeight;
 let y=r.top-mh-offset; if(y<10) y=r.bottom+offset;
 menu.style.left=Math.max(10,Math.min(r.left,innerWidth-mw-10))+'px';
 menu.style.top=y+'px';
 menu.querySelector('button')?.focus({preventScroll:true});
}
function closeMenu(){ if(owner?.dataset?.act==='desktop-more'||owner?.dataset?.act==='mobile-more'||owner?.id==='pbtn') owner.setAttribute('aria-expanded','false'); menu.classList.remove('open'); owner=null }

/* ================= 所有按钮 ================= */
function go(id){
 if(!ctx.fixture&&id==='g1'&&!grp('g1')) id='c0';
 const prevView=view;
 if(prevView&&prevView!==id&&expandedGenui) collapseExpandedGenui();
 const prevInputValue=input?input.value:'';
 const scrollHost=scroller||thread?.closest?.('.scroll')||thread;
 if(prevView&&prevView!==id){
  draftsByView.set(prevView,prevInputValue);
  attachmentsByView.set(prevView,[...attached]);
  if(scrollHost) scrollByView.set(prevView,scrollHost.scrollTop||0);
 }
 const hasSavedScroll=scrollByView.has(id);
 const restoreScroll=()=>{
  if(!scrollHost)return;
  if(hasSavedScroll) scrollHost.scrollTop=scrollByView.get(id);
  else if(id==='org') scrollHost.scrollTop=0;
 };
 const restoreDraft=()=>{
  attached=[...(attachmentsByView.get(id)||[])];
  renderAttach();
  if(!input)return;
  const savedDraft=draftsByView.get(id);
  if(ctx.fixture||(prevView!==id&&input.value===prevInputValue)){
   input.value=savedDraft??'';
  }else if(!input.value&&savedDraft){
   input.value=savedDraft;
  }
  grow();
  $('#comp')?.classList?.toggle('has-text',!!input.value.trim()||attached.length>0);
 };
 if(!ctx.fixture){
  view=id; panelSub=null; if(!isMimiView()) mimiOpen=false;
  $('#app').classList.toggle('org-mode',view==='org');
  $('#app').classList.toggle('library-mode',view==='a2');
  applyCalm();
  renderList(); renderHead();
  restoringViewScroll=hasSavedScroll;
  try{ renderThread(); }finally{ restoringViewScroll=false; }
  renderPanel(); $('#app').classList.remove('drawer');
  ctx.emit('shell:view',{id});
  restoreDraft();
  restoreScroll();
  scheduleSyncShellState();
  return;
 }
 view=id; panelSub=null; if(!(id==='mimi'||isSide(id))) mimiOpen=false; applyCalm();
 if(isSide(id)&&!THREADS[id]){ push(id,{stamp:'侧聊 · '+side(id).name}); push(id,{who:'mimi',text:side(id).id==='s1'?'上次说到问卷信度，Cronbach α 和 ω 两种算法我都查好了，要看对比吗？':'好，「'+side(id).name+'」单独在这儿聊。'}) }
 if(id==='org'){
  orgSel=null; renderList(); renderHead();
  restoringViewScroll=hasSavedScroll;
  try{ renderThread(); }finally{ restoringViewScroll=false; }
  renderPanel();
  restoreDraft();
  restoreScroll();
  $('#app').classList.remove('drawer'); return;
 }
 renderList(); renderHead();
 restoringViewScroll=hasSavedScroll;
 try{ renderThread(); }finally{ restoringViewScroll=false; }
 renderPanel(); $('#app').classList.remove('drawer');
 if(!THREADS[id]&&id==='c0'){ push(id,{stamp:'今天'}); const run=WORKERS.filter(w=>w.st==='run').length, wait=WORKERS.filter(w=>w.st==='wait').length, st=TASKS.find(t=>t.stuck); push(id,{who:'c0',text:`现在 ${TASKS.length} 包在推进，${run} 个 worker 在跑，${wait} 个写完了我在收。${needYou()?`督工提了 ${needYou()} 条疑点，在工程组里等你看。`:''}${st?`\n${st.name} 卡住了：同一失败两轮没有新证据，我已经停了重试。`:''}`}); if(st) push(id,{who:'c0',text:'要我换个思路重派它吗？会带上 Luna 的证据。',ask:{no:'先放着',yes:'重派',doneYes:'已重派，从「运行中」重新开始',doneNo:'先放着，不再自动重试'},redo:st.id}) }
 if(!THREADS[id]){ push(id,{stamp:'今天'}); const b=bot(id); push(id,{who:b?id:'c0',text:b?(b.kind==='w'?'在。要派什么活？我只在自己的分支上写，不碰 main。':seat(id)?.purpose?`在。我管${seat(id).purpose.replace(/，.*$/,'')}，要我做什么？`:'在。要我做什么？'):id==='g2'?'今晚 12:00 谷时继续刷 B 站：刷站粗筛，挑中的交文献对一遍 Zotero，维修盯着代理和额度。':'群建好了，@ 谁就派给谁。'}); if(id==='g2'){ push(id,{who:'a1',text:'昨夜扫了 50 条，细看 3 条，已经放进早报。'}) } }
 restoreDraft();
 restoreScroll();
}
function scrollViewToTop(){
 const reduced=Boolean(document.defaultView?.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
 const behavior=reduced?'auto':'smooth';
 const targets=[scroller||thread?.closest?.('.scroll'),$('#list'),$('#p-body')];
 let scrolled=false;
 for(const host of targets){
  if(!host) continue;
  if((host.scrollTop||0)>2){
   scrolled=true;
   if(typeof host.scrollTo==='function'){
    try{ host.scrollTo({top:0,behavior}); }catch{ host.scrollTop=0; }
   }else{
    host.scrollTop=0;
   }
   host.dispatchEvent?.(new Event('scroll',{bubbles:true}));
  }
 }
 scrollByView.set(view,0);
 return scrolled;
}
const DESKTOP_SHELL_ACTIONS=new Set(['desktop-more','mobile-more','mobile-panel','mobile-new-chat','brand-more','brand-more-item','worker-open','desktop-helper-mode','desktop-model-picker','desktop-env-picker','menu-back-add','browser-viewport-toggle','desktop-tracking','open-independent-workshop','open-import-migration','genui-expand','genui-collapse','task-detail-close','task-detail-copy','backstage-notif-read','backstage-notif-read-all']);
function openBrandMoreMenu(b){
 if(owner===b&&menu.classList.contains('open')){ closeMenu(); return; }
 const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
 const m=(zh,enText)=>esc(enLang?enText:zh);
 const folded=String(b?.dataset?.folded||'').split(',').filter(Boolean);
 const keys=folded.length?folded:['org','find','new-group'];
 const meta={
  org:{act:'view',id:'org',ico:'org',label:m('组织','Organization')},
  find:{act:'find',id:'',ico:'search',label:m('搜索','Search')},
  'new-group':{act:'new-group',id:'',ico:'plus',label:m('新建群聊','New group chat')}
 };
 const items=keys.map(k=>meta[k]).filter(Boolean).map(it=>`<button role="menuitem" data-act="brand-more-item" data-brand-act="${esc(it.act)}" data-brand-id="${esc(it.id)}">${ic(it.ico)}${it.label}</button>`).join('');
 openMenu(b,`<h6>${m('更多','More')}</h6>${items}`);
 b?.setAttribute('aria-expanded','true');
}
function openMobileMoreMenu(b){
 if(owner===b){ closeMenu(); return; }
 const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
 const m=(zh,enText)=>esc(enLang?enText:zh);
 const items=[
  `<button role="menuitem" data-act="mobile-panel">${ic('panel')}${m('任务与详情面板','Tasks & details panel')}</button>`,
  `<button role="menuitem" data-act="nav-today">${ic('nav-today')}${m('今日简报','Today brief')}</button>`,
  `<button role="menuitem" data-open-capabilities>${ic('grid')}${m('能力中心','Capabilities')}</button>`,
  `<button role="menuitem" data-act="browser-viewport-toggle">${ic('globe')}${m('浏览器视口','Browser viewport')}</button>`,
  `<button role="menuitem" data-open-service-picker>${ic('swap')}${m('切换服务','Switch service')}</button>`,
  `<button role="menuitem" data-act="open-agent-creator">${ic('plus')}${m('新建 Agent','New Agent')}</button>`
 ].join('');
 openMenu(b,`<h6>${m('更多操作','More actions')}</h6>${items}`);
 b.setAttribute('aria-expanded','true');
}
let selectedRuntimeModelLabelCache='';
let selectedRuntimeEnvIdCache='';
let selectedRuntimeEnvLabelCache='';
let envPickerReqSeq=0;
try{
 const storage=document.defaultView?.localStorage||globalThis.localStorage;
 selectedRuntimeEnvIdCache=storage?.getItem?.('mimi.activeEnvironmentId')||'';
 selectedRuntimeEnvLabelCache=storage?.getItem?.('mimi.activeEnvironmentLabel')||'';
}catch{}
function persistRuntimeEnvCache(envId,label){
 if(envId) selectedRuntimeEnvIdCache=String(envId);
 if(label) selectedRuntimeEnvLabelCache=String(label);
 try{
  const storage=document.defaultView?.localStorage||globalThis.localStorage;
  if(storage){
   if(selectedRuntimeEnvIdCache) storage.setItem('mimi.activeEnvironmentId',selectedRuntimeEnvIdCache);
   if(selectedRuntimeEnvLabelCache) storage.setItem('mimi.activeEnvironmentLabel',selectedRuntimeEnvLabelCache);
  }
 }catch{}
 const pickerSmall=menu.querySelector?.('[data-act="desktop-env-picker"] small');
 if(pickerSmall) pickerSmall.textContent=selectedRuntimeEnvLabel();
}
function normalizeEnvironmentItems(envData,enLang){
 const merged=[];
 const seen=new Set();
 const add=item=>{
  if(!item||typeof item!=='object') return;
  const eid=String(item.env_id||item.id||'').trim();
  if(!eid||seen.has(eid)) return;
  seen.add(eid);
  merged.push({...item,env_id:eid,kind:item.kind||(eid==='local'?'local':'cloud_pc')});
 };
 if(envData?.local_environment) add(envData.local_environment);
 if(Array.isArray(envData?.environments)) for(const ev of envData.environments) add(ev);
 if(Array.isArray(envData?.cloud_environments)) for(const ev of envData.cloud_environments) add(ev);
 if(!merged.length){
  add({env_id:'local',label:enLang?'This Mac':'本机 Mac',kind:'local',status:'ready'});
 }
 merged.sort((a,b)=>{
  if(a.env_id==='local'||a.kind==='local') return -1;
  if(b.env_id==='local'||b.kind==='local') return 1;
  return 0;
 });
 return merged;
}
async function hydrateActiveRuntimeEnv(){
 if(typeof ctx.http!=='function') return null;
 try{
  const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
  const envData=await ctx.http('/api/features/environments');
  if(!envData||typeof envData!=='object') return null;
  const envs=normalizeEnvironmentItems(envData,enLang);
  const activeId=String(envData.active_environment_id||selectedRuntimeEnvIdCache||'local');
  const activeObj=envs.find(ev=>ev.env_id===activeId)||envs[0];
  if(activeObj) persistRuntimeEnvCache(activeObj.env_id,activeObj.label||activeObj.name||activeObj.env_id);
  return {envData,envs,activeId};
 }catch{
  return null;
 }
}
async function hydrateActiveRuntimeModel(){
 if(typeof ctx.http!=='function') return null;
 try{
  const rolesData=await ctx.http('/api/features/model_roles');
  const coord=rolesData?.roles?.coordinator;
  const mid=String(coord?.model_id||coord?.model||'').trim();
  if(mid){
   selectedRuntimeModelLabelCache=mid;
   const lbl=menu?.querySelector?.('[data-act="desktop-model-picker"] small');
   if(lbl&&menu.classList.contains('open')) lbl.textContent=mid;
  }
  return rolesData;
 }catch{
  return null;
 }
}
const offModelChanged=ctx.on?.('model_roles:changed',detail=>{
 if(!detail||typeof detail!=='object') return;
 if(detail.role&&detail.role!=='coordinator') return;
 const mid=String(detail.model_id||detail.model||detail.roles?.coordinator?.model_id||'').trim();
 if(mid){
  selectedRuntimeModelLabelCache=mid;
  const lbl=menu?.querySelector?.('[data-act="desktop-model-picker"] small');
  if(lbl&&menu.classList.contains('open')) lbl.textContent=mid;
 }
});
const offEnvSelected=ctx.on?.('environments:selected',detail=>{
 if(!detail||typeof detail!=='object') return;
 const eid=String(detail.env_id||detail.environment_id||'').trim();
 const label=String(detail.label||detail.environment?.label||eid||'').trim();
 if(eid||label) persistRuntimeEnvCache(eid,label);
});
const offCapState=ctx.on?.('capability-center:state',detail=>{
 capabilityCenterOpen=Boolean(detail?.open);
 renderList();
});
const offOverlayClose=ctx.on?.('overlay:close-others',detail=>{
 const ex=detail?.except||'';
 if(ex!=='menu'&&menu.classList.contains('open')) closeMenu();
 if(ex!=='task_detail') closeTaskDetailModal();
 if(ex!=='genui_expand') collapseExpandedGenui();
 if(ex!=='settings'&&(panelSub==='settings'||panelSub==='memory')) closeSettingsOverlay();
});
if(!ctx.fixture&&typeof ctx.http==='function'){ void hydrateActiveRuntimeEnv(); void hydrateActiveRuntimeModel(); }
function selectedRuntimeModelLabel(){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 return selectedRuntimeModelLabelCache||(en?'Default':'默认');
}
function selectedRuntimeEnvLabel(){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const raw=String(selectedRuntimeEnvLabelCache||'').trim();
 if(!raw||raw==='local'||raw==='本机 / This Device') return en?'This Mac':'本机';
 return raw;
}
async function handleAction(e){
 if(e.target.closest('#overview-entry, #mimi-overview') || e.composedPath?.().some(node=>node?.id==='mimi-overview')) return;
 const dismissMig=e.target.closest?.('[data-dismiss-migration-hint]');
 if(dismissMig){ e.preventDefault(); dismissMigrationHint(); dismissMig.closest('[data-onboarding-migration]')?.remove(); return }
 const pickModeBtn=e.target.closest?.('[data-helper-mode-pick]');
 if(pickModeBtn){ e.preventDefault(); setHelperMode(pickModeBtn.dataset.helperModePick,{dispatch:true}); if(!menu.querySelector('#mf-name')) closeMenu(); return }
 const pickModelBtn=e.target.closest?.('[data-composer-model-pick]');
 if(pickModelBtn){
  e.preventDefault();
  const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
  const provider=pickModelBtn.dataset.provider||'';
  const model=pickModelBtn.dataset.composerModelPick||'';
  if(provider&&model){
   try{
    let res=null;
    if(typeof ctx.http==='function'){
     res=await ctx.http('/api/features/model_roles',{method:'PATCH',body:{roles:{coordinator:{provider_id:provider,model_id:model}}}});
    }
    selectedRuntimeModelLabelCache=model;
    ctx.emit?.('model_roles:changed',{role:'coordinator',provider_id:provider,model,model_id:model,version:res?.version,roles:res?.roles});
    toast(enLang?`Switched coordinator model: ${model}`:`已切换总控模型：${model}`);
   }catch{
    toast(enLang?'Failed to switch model, please retry':'切换模型失败，请重试');
   }
  }
  closeMenu(); return;
 }
 const pickEnvBtn=e.target.closest?.('[data-composer-env-pick]');
 if(pickEnvBtn){
  e.preventDefault();
  const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
  const envId=String(pickEnvBtn.dataset.composerEnvPick||'').trim();
  const fallbackLabel=pickEnvBtn.dataset.envLabel||envId;
  if(envId){
   try{
    let persistedId=envId;
    let persistedLabel=fallbackLabel;
    let envObj=null;
    if(typeof ctx.http==='function'){
     const res=await ctx.http('/api/features/environments/active',{method:'POST',body:{env_id:envId}});
     if(res&&typeof res==='object'){
      persistedId=String(res.active_environment_id||res.environment?.env_id||envId);
      envObj=res.environment||null;
      persistedLabel=String(envObj?.label||fallbackLabel||persistedId);
     }
    }
    persistRuntimeEnvCache(persistedId,persistedLabel);
    ctx.emit?.('environments:selected',{environment_id:persistedId,env_id:persistedId,label:persistedLabel,environment:envObj});
    toast(enLang?`Environment switched: ${persistedLabel}`:`已切换执行环境：${persistedLabel}`);
   }catch{
    toast(enLang?'Failed to switch execution environment':'切换执行环境失败，请重试');
   }
  }
  closeMenu(); return;
 }
 if((e.target.closest?.('[data-open-capabilities]')||e.target.closest?.('[data-open-service-picker]'))&&menu.contains(e.target)){ closeMenu(); return; }
 if((panelSub==='settings'||panelSub==='memory')&&e.target===$('#panel')){ closeMenu(); void handleAction({target:$('#t-close')||Object.assign(document.createElement('button'),{dataset:{act:'panel-close'}})}); return }
 const b=e.target.closest('[data-act]'); if(!b){ if(!menu.contains(e.target)) closeMenu(); return }
 const a=b.dataset.act, id=b.dataset.id; if(!['mention-menu','new-group','quote','desktop-more','mobile-more','brand-more','panel','desktop-helper-mode','desktop-model-picker','desktop-env-picker','menu-back-add'].includes(a)&&!menu.contains(b)) closeMenu();
 if(a==='panel'&&isSmall()&&b?.id==='pbtn'&&!menu.contains(b)){ openMobileMoreMenu(b); return; }
 if(!DESKTOP_SHELL_ACTIONS.has(a) && !(a==='panel'&&isMimiVmOnlyRightRail()) && await ctx.route(a,{id,value:b.dataset.v,element:b,event:e,dataset:{...b.dataset}})) return;
 switch(a){
  case 'browser-viewport-toggle': { closeMenu(); ctx.emit?.('browser:toggle',{}); queueMicrotask(()=>{ const surf=$('.enterprise-surface:not([hidden])'); const brw=surf?.querySelector?.('.brw-preview-root'); if(surf && brw && brw.dataset?.brwState==='closed' && typeof brw.__mimiBrowserOpen==='function') void brw.__mimiBrowserOpen(); }); break; }
  case 'mobile-new-chat': {
   closeMenu();
   $('#app')?.classList?.remove('drawer');
   if(!ctx.fixture&&typeof ctx.route==='function'){
    const handled=await ctx.route('chat:new',{source:'mobile-header'});
    if(handled) break;
   }
   go('mimi');
   if(input){ input.value=''; grow(); input.focus?.(); }
   break;
  }
  case 'desktop-more': {
   if(owner===b){ closeMenu(); break }
   const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
   const m=(zh,enText)=>esc(enLang?enText:zh);
   const items=[
    `<button role="menuitem" data-act="nav-today">${ic('nav-today')}${m('今日简报','Today brief')}</button>`,
    `<button role="menuitem" data-act="desktop-tracking">${ic('nav-tasks')}${m('任务追踪','Task tracking')}</button>`,
    `<button role="menuitem" data-act="view" data-id="a1">${ic('nav-find')}${m('发现','Discover')}</button>`,
    `<button role="menuitem" data-act="view" data-id="org">${ic('org')}${m('组织架构','Organization')}</button>`,
    `<button role="menuitem" data-act="memory">${ic('info')}${m('记忆','Memory')}</button>`,
    `<button role="menuitem" data-act="settings">${ic('gear')}${m('设置','Settings')}</button>`,
    `<div class="menu-sep"></div>`,
    `<button role="menuitem" data-act="attachment-link">${ic('file')}${m('收取链接','Collect link')}</button>`,
    `<button role="menuitem" data-act="open-independent-workshop">${ic('expand')}${m('独立工坊','Independent workshop')}</button>`
   ].join('');
   openMenu(b,`<h6>${m('更多功能','More')}</h6>${items}`);
   b.setAttribute('aria-expanded','true');
   break;
  }
  case 'menu-back-add': {
   const anchor=$('.comp .add')||owner||b;
   const en=document.documentElement.lang.toLowerCase().startsWith('en');
   const quoteHtml=FEED.length?`<div class="menu-group" data-menu-group="context"><button role="menuitem" data-act="quote">${ic('quote')}${en?'Quote recent finds':'引用昨夜刷到的'}</button></div>`:'';
   if(isMimiView()){ openMenu(anchor,buildAddMenuHTML({extraSectionsHtml:quoteHtml})); break }
   const g=grp(view); const ids=g?g.members:[view];
   const mentionHtml=`<div class="menu-group" data-menu-group="mention"><h6>${en?'Mention someone':'@ 谁'}</h6>`+ids.map(m=>{const x=bot(m); const mk=x.kind==='seat'?seatIco(x,18):x.kind==='cond'?conductor(22,false):x.kind==='mimi'?mimiEmblem(20,20):`<i class="pip" style="background:${ST[x.st]}"></i>`; const shortModel=x.model&&!/seat has|no trusted|trusted runtime|unassigned|error|missing/i.test(x.model)?String(x.model).slice(0,24):''; return `<button role="menuitem" data-act="mention" data-id="${m}"><span class="mk">${mk}</span><span>${esc(x.name)}</span>${shortModel?`<small>${esc(shortModel)}</small>`:''}</button>`}).join('')+`</div>`+(quoteHtml?`<div class="menu-sep"></div>${quoteHtml}`:'');
   openMenu(anchor,buildAddMenuHTML({extraSectionsHtml:mentionHtml}));
   break;
  }
  case 'desktop-helper-mode': {
   const fromMenu=Boolean(menu.contains(b));
   if(!fromMenu&&owner===b){ closeMenu(); break }
   const anchor=fromMenu?(owner||$('.comp .add')||b):b;
   const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
   const subHead=fromMenu?`<div class="menu-subhead"><button type="button" class="menu-back" data-act="menu-back-add" aria-label="${enLang?'Back':'返回'}">←</button><h6>${enLang?'Work mode':'工作模式'}</h6></div>`:'';
   openMenu(anchor,`${subHead}${helperModeMenuHTML({heading:!fromMenu})}`);
   break;
  }
  case 'desktop-model-picker': {
   const anchor=menu.contains(b)?(owner||$('.comp .add')||b):b;
   const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
   const subHead=`<div class="menu-subhead"><button type="button" class="menu-back" data-act="menu-back-add" aria-label="${enLang?'Back':'返回'}">←</button><h6>${enLang?'Select model':'切换总控模型'}</h6></div>`;
   openMenu(anchor,`${subHead}<p class="ro">${enLang?'Loading configured models...':'正在加载可用模型…'}</p>`);
   try{
    const [rolesData,provData]=await Promise.all([
     ctx.http('/api/features/model_roles').catch(()=>null),
     ctx.http('/api/features/providers').catch(()=>null),
    ]);
    const current=rolesData?.roles?.coordinator||{};
    if(current.model_id||current.model) selectedRuntimeModelLabelCache=String(current.model_id||current.model);
    const rawConnected=Array.isArray(provData?.connected_providers)
     ?provData.connected_providers
     :(Array.isArray(provData?.catalog_by_group?.connected)
       ?provData.catalog_by_group.connected
       :(Array.isArray(provData?.providers)?provData.providers.filter(p=>p.configured||p.connected):[]));
    const items=[];
    for(const p of rawConnected){
     if(p.connected===false) continue;
     const pid=String(p.provider_id||p.id||'').trim();
     if(!pid) continue;
     const pname=enLang?(p.en_name||p.display_name||p.name||pid):(p.zh_name||p.display_name||p.name||pid);
     const modList=Array.from(new Set([
      ...(Array.isArray(p.last_probe?.discovered_models)?p.last_probe.discovered_models:[]),
      ...(Array.isArray(p.models)?p.models.map(mod=>typeof mod==='string'?mod:mod?.id):[]),
      p.default_model,
     ].filter(m=>typeof m==='string'&&m.trim())));
     for(const mid of modList){
      const active=current.provider_id===pid&&(current.model_id||current.model)===mid;
      items.push(`<button role="menuitemradio" data-composer-model-pick="${esc(mid)}" data-provider="${esc(pid)}" aria-pressed="${String(active)}" aria-checked="${String(active)}">${esc(mid)}<small>${esc(pname)}</small></button>`);
     }
    }
    const manageBtn=`<button role="menuitem" data-act="settings" data-settings-section="providers">${ic('gear')}${enLang?(items.length?'Manage providers & roles':'Configure provider in Settings'):(items.length?'管理模型供应商与分工':'去设置中配置模型供应商')}</button>`;
    const body=items.length?`${items.join('')}<div class="menu-sep"></div>${manageBtn}`:`<p class="ro">${enLang?'No model provider connected yet':'尚未连接模型供应商'}</p>${manageBtn}`;
    openMenu(anchor,`${subHead}${body}`);
   }catch{
    openMenu(anchor,`${subHead}<button role="menuitem" data-act="settings" data-settings-section="providers">${ic('gear')}${enLang?'Open Settings':'打开设置配置'}</button>`);
   }
   break;
  }
  case 'desktop-env-picker': {
   const anchor=menu.contains(b)?(owner||$('.comp .add')||b):b;
   const enLang=document.documentElement.lang.toLowerCase().startsWith('en');
   const reqSeq=++envPickerReqSeq;
   const subHead=`<div class="menu-subhead"><button type="button" class="menu-back" data-act="menu-back-add" aria-label="${enLang?'Back':'返回'}">←</button><h6>${enLang?'Execution environment':'选择执行环境'}</h6></div>`;
   openMenu(anchor,`${subHead}<p class="ro">${enLang?'Loading environments...':'正在加载执行环境…'}</p>`);
   try{
    const envData=typeof ctx.http==='function'?await ctx.http('/api/features/environments'):null;
    if(reqSeq!==envPickerReqSeq||!menu.classList.contains('open')) break;
    const envs=normalizeEnvironmentItems(envData,enLang);
    const activeId=String(envData?.active_environment_id||selectedRuntimeEnvIdCache||'local');
    const activeObj=envs.find(ev=>ev.env_id===activeId)||envs[0];
    if(activeObj) persistRuntimeEnvCache(activeObj.env_id,activeObj.label||activeObj.name||activeObj.env_id);
    const renderEnvBtn=ev=>{
     const eid=ev.env_id;
     const label=ev.label||ev.name||eid;
     const isLocal=ev.kind==='local'||eid==='local';
     const isActive=eid===activeId;
     const tierObj=ev.security_tier;
     const tierText=tierObj&&typeof tierObj==='object'
      ?(enLang?(tierObj.en_label||tierObj.tier_id||''):(tierObj.zh_label||tierObj.tier_id||''))
      :(typeof tierObj==='string'?tierObj:'');
     const kindTag=isLocal?(enLang?'Local':'本机'):(enLang?'Cloud PC':'云电脑');
     const hostInfo=!isLocal&&ev.host?String(ev.host):'';
     const statusInfo=ev.status?String(ev.status):'';
     const meta=[kindTag,hostInfo,statusInfo,tierText].filter(Boolean).join(' · ');
     return `<button role="menuitemradio" data-composer-env-pick="${esc(eid)}" data-env-label="${esc(label)}" data-env-kind="${esc(ev.kind||'local')}" aria-pressed="${String(isActive)}" aria-checked="${String(isActive)}">${isActive?'✓ ':''}${esc(label)}<small>${esc(meta)}</small></button>`;
    };
    const localEnvs=envs.filter(ev=>ev.kind==='local'||ev.env_id==='local');
    const remoteEnvs=envs.filter(ev=>ev.kind!=='local'&&ev.env_id!=='local');
    let sections=`${subHead}<h6>${enLang?'Local environment':'本机执行环境'}</h6>${localEnvs.map(renderEnvBtn).join('')}`;
    if(remoteEnvs.length){
     sections+=`<div class="menu-sep"></div><h6>${enLang?'Imported servers & Cloud PCs':'已导入服务器 / 云电脑'}</h6>${remoteEnvs.map(renderEnvBtn).join('')}`;
    }else{
     sections+=`<div class="menu-sep"></div><p class="ro">${enLang?'No cloud servers imported yet':'尚未导入云电脑或远端服务器'}</p>`;
    }
    openMenu(anchor,`${sections}<div class="menu-sep"></div><button role="menuitem" data-act="settings" data-settings-section="environments">${ic('gear')}${enLang?'Manage environments':'管理执行环境'}</button>`);
   }catch{
    if(reqSeq!==envPickerReqSeq||!menu.classList.contains('open')) break;
    const localFallback=`<button role="menuitemradio" data-composer-env-pick="local" data-env-label="${enLang?'This Mac':'本机 Mac'}" data-env-kind="local" aria-pressed="true" aria-checked="true">✓ ${enLang?'This Mac':'本机 Mac'}<small>${enLang?'Local':'本机'}</small></button>`;
    openMenu(anchor,`${subHead}<p class="ro">${enLang?'Could not load remote environments':'加载远端执行环境失败'}</p>${localFallback}<div class="menu-sep"></div><button role="menuitem" data-act="settings">${ic('gear')}${enLang?'Open Settings':'打开设置'}</button>`);
   }
   break;
  }
  case 'desktop-tracking': {
   closeMenu();
   if(!ctx.fixture) void ctx.route('nav-today',{});
   go('mimi'); panelSub=null; mimiOpen=true;
   manualBackstageByView.set(view,'expanded');
   renderPanel(); showPanelWide(); renderList();
   const trackTarget=$('#panel [data-mimi-tasks], #panel [data-act="track"], #panel .t-body');
   trackTarget?.scrollIntoView?.({behavior:scrollMotion(),block:'nearest'});
   break;
  }
  case 'open-independent-workshop': {
   closeMenu();
   const host=document.defaultView?.__mimiHost||globalThis.__mimiHost;
   if(typeof host?.openIndependentWorkshop==='function'){ host.openIndependentWorkshop(); break }
   if(typeof host?.openWorkshopWindow==='function'){ host.openWorkshopWindow(); break }
   let targetUrl='?workspace=workshop';
   try{ const u=new URL(globalThis.location?.href||'http://127.0.0.1/'); u.searchParams.set('workspace','workshop'); targetUrl=u.toString(); }catch{}
   if(typeof document.defaultView?.open==='function') document.defaultView.open(targetUrl,'mimi-workshop','noopener');
   else if(typeof globalThis.open==='function') globalThis.open(targetUrl,'mimi-workshop','noopener');
   ctx.emit?.('workshop:open-independent',{url:targetUrl});
   break;
  }
  case 'genui-expand': {
   const bub=b.closest?.('.bub');
   expandGenuiNode(findComplexGenuiTarget(bub),b);
   break;
  }
  case 'genui-collapse': {
   collapseExpandedGenui();
   break;
  }
  case 'task-detail-close': {
   closeTaskDetailModal();
   break;
  }
  case 'task-detail-copy': {
   const t=TASKS.find(x=>x.id===id);
   const snap=taskStatusSnapshot(t||{id,name:id});
   const summary=`${t?.name||id} · ${snap.label} · ${snap.owner} · ${snap.time}`;
   try{ await navigator.clipboard?.writeText(summary); toast(document.documentElement.lang.toLowerCase().startsWith('en')?'Copied':'已复制'); }catch{ toast('复制失败，请重试'); }
   break;
  }
  case 'backstage-notif-read': {
   const item=backstageUnreadNotifications.find(x=>x.id===id);
   if(item) item.unread=false;
   b.closest?.('.backstage-float-toast')?.remove?.();
   renderPanel();
   break;
  }
  case 'backstage-notif-read-all': {
   backstageUnreadNotifications.forEach(x=>{x.unread=false;});
   document.querySelectorAll?.('.backstage-float-toast').forEach(el=>el.remove());
   renderPanel();
   break;
  }
  case 'brand-top': {
   const didScroll=scrollViewToTop();
   $('#app')?.classList?.remove('drawer');
   if(!didScroll&&view!=='mimi'){ scrollByView.set('mimi',0); go('mimi'); scrollViewToTop(); }
   break;
  }
  case 'pin-toggle': togglePinItem(id); renderList(); break;
  case 'pin-up': movePinnedItem(id,-1); renderList(); break;
  case 'pin-down': movePinnedItem(id,1); renderList(); break;
  case 'view': go(id); break;
  case 'orgmode': orgMode=id; renderThread(); break;
  case 'orgview': orgView=id; renderThread(); break;
  case 'og-collab': orgCollab=!orgCollab; renderThread(); break;
  case 'og-zoom': { if(id==='fit'){ graphFit() } else { zoomAt(GR.w/2,GR.h/2,id==='in'?1.25:.8) } break }
  case 'oseat': orgSel=orgSel===id&&isWide()?null:id; renderThread(); renderPanel(); if(orgSel) openPanel(); break;
  case 'org-bg': if(orgSel){ orgSel=null; renderThread(); renderPanel() } break;
  case 'org-prop': { if(orgView!=='list'&&!document.getElementById('prop-'+id)){ orgView='list'; renderThread() } const el=document.getElementById('prop-'+id); if(el){ el.scrollIntoView({behavior:scrollMotion(),block:'center'}); el.classList.remove('ping'); void el.offsetWidth; el.classList.add('ping') } if(!isWide()) closePanel(); break }
  case 'oseat-go': { const x=seat(id); if(x.go==='@workers'){ go('c0'); panelSub='workers'; renderPanel(); openPanel() } else go(x.go); break }
  case 'prop': { const pr=PROPOSALS.find(x=>x.id===id); pr.st=b.dataset.v; if(pr.st==='ok'&&id==='p1'){ seat('sec').via=['a3','c0']; GROUPS[0].members.includes('sec')||GROUPS[0].members.push('sec') } if(pr.st==='ok'&&id==='p2'&&!seat('zhuanxie')) SEATS.push({id:'zhuanxie',isNew:true,name:'转写',layer:'core',parent:'mimi',purpose:'讲座、会议录音转写',model:'gemini flash',mem:'不留长期记忆',perm:[['外送录音给模型','允许']],sum:'刚设岗，由原来的临时任务转来。'}); if(!pr.info) logTo('c0',(pr.st==='ok'?'采纳组织建议：':'不采纳组织建议：')+pr.kind); renderThread(); renderHead(); break }
  case 'prop-undo': { const pr=PROPOSALS.find(x=>x.id===id); if(pr.st==='ok'&&id==='p1'){ seat('sec').via=['a3']; const i=GROUPS[0].members.indexOf('sec'); if(i>=0) GROUPS[0].members.splice(i,1) } if(pr.st==='ok'&&id==='p2'){ const i=SEATS.findIndex(x=>x.id==='zhuanxie'); if(i>=0) SEATS.splice(i,1) } pr.st=null; renderThread(); renderHead(); break }
  case 'workers': panelSub='workers'; renderPanel(); renderList(); openPanel(); break;
  case 'wfilter': wFilter=id; renderPanel(); break;
  case 'flag-ev': openFlag.has(id)?openFlag.delete(id):openFlag.add(id); renderPanel(); break;
  case 'flag': { const f=FLAGS.find(x=>x.id===id); f.st=b.dataset.v; logTo('c0',(f.st==='redo'?'按督工疑点打回 ':'督工疑点标为没问题 ')+f.pkg); renderPanel(); renderList(); break }
  case 'flag-undo': { const f=FLAGS.find(x=>x.id===id); f.st=null; renderPanel(); renderList(); break }
  case 'pkg': openPkg.has(id)?openPkg.delete(id):openPkg.add(id); renderPanel(); break;
  case 'worker': panelSub='wk:'+id; renderPanel(); break;
  case 'wcollect': case 'wredo': case 'wstop': { const w=WORKERS.find(x=>x.id===id); w.st=a==='wcollect'?'done':a==='wredo'?'run':'done'; w.what=a==='wcollect'?'结果已收':a==='wredo'?'换思路重派，在跑':'已停掉'; logTo('c0',(a==='wcollect'?'收结果 ':a==='wredo'?'重派 ':'停掉 ')+w.pkg); panelSub='workers'; renderPanel(); renderList(); break }
  case 'find': { const f=$('#find'), on=!f.classList.contains('on'); f.classList.toggle('on',on); b.setAttribute('aria-pressed',on); if(on) $('#find-in').focus(); else { q=''; $('#find-in').value=''; renderList() } break }
  case 'new-group': if(owner===b){ closeMenu(); break } openMenu(b,`<div class="seg mseg" role="tablist"><button role="tab" data-act="nk" data-id="side" aria-selected="true">侧聊</button><button role="tab" data-act="nk" data-id="group" aria-selected="false">群聊</button></div><div class="mform"><input id="mf-name" maxlength="20" placeholder="聊什么，比如 公司法作业" autocomplete="off"><div class="mbtns"><button data-act="menu-cancel">取消</button><button class="primary" id="mf-ok" data-act="create-side">建好</button></div></div>`); setTimeout(()=>$('#mf-name')?.focus()); break;
  case 'menu-cancel': closeMenu(); break;
  case 'create-group': { const chosenMode=helperMode; const nm=($('#mf-name')?.value||'').trim(); closeMenu(); const g={id:'g'+Date.now(),name:nm||'新群聊 '+(GROUPS.length+1),members:['c0'],act:'刚建好',t:nowT(),mine:true}; GROUPS.push(g); manageMembers=true; go(g.id); setHelperMode(chosenMode,{dispatch:true}); if(!isSmall()) openPanel(); break }
  case 'drop-group': { const i=GROUPS.findIndex(x=>x.id===id); if(i>=0) GROUPS.splice(i,1); delete THREADS[id]; manageMembers=false; go('c0'); break }
  case 'theme': { const d=document.documentElement.dataset.theme==='dark'; document.documentElement.dataset.theme=d?'':'dark'; document.documentElement.dataset.themeMode=d?'light':'dark'; $('#theme-ico')?.setAttribute('href',d?'#i-moon':'#i-sun'); if(!ctx.genuiFlags?.incremental_rendering&&thread.querySelector('.gu-app')) renderThread();ctx.emit('shell:theme',{theme:document.documentElement.dataset.theme}); b?.setAttribute?.('aria-label',d?'切到深色':'切到浅色'); break }
  case 'drawer': $('#app').classList.add('drawer'); break;
  case 'scrim': $('#app').classList.remove('drawer'); closePanel(); break;
  case 'roster-toggle': setLayout('no-roster',!$('#app').classList.contains('no-roster')); break;
  case 'brand-more': openBrandMoreMenu(b); break;
  case 'brand-more-item': {
   const targetAct=b.dataset.brandAct||'';
   const targetId=b.dataset.brandId||'';
   closeMenu();
   if(targetAct==='view'){ go(targetId||'org'); break; }
   if(targetAct==='find'){
    const findBtn=$('.brand [data-act="find"]');
    if(findBtn){ const f=$('#find'), on=!f.classList.contains('on'); f.classList.toggle('on',on); findBtn.setAttribute('aria-pressed',on); if(on) $('#find-in')?.focus(); else { q=''; const fi=$('#find-in'); if(fi) fi.value=''; renderList(); } }
    break;
   }
   if(targetAct==='new-group'){
    const anchor=$('.brand .brand-more-btn')||$('.brand [data-act="new-group"]')||b;
    openMenu(anchor,`<div class="seg mseg" role="tablist"><button role="tab" data-act="nk" data-id="side" aria-selected="true">侧聊</button><button role="tab" data-act="nk" data-id="group" aria-selected="false">群聊</button></div><div class="mform"><input id="mf-name" maxlength="20" placeholder="聊什么，比如 公司法作业" autocomplete="off"><div class="mbtns"><button data-act="menu-cancel">取消</button><button class="primary" id="mf-ok" data-act="create-side">建好</button></div></div>`);
    setTimeout(()=>$('#mf-name')?.focus());
    break;
   }
   break;
  }
  case 'nav-today': { closeMenu(); go('mimi'); panelSub=null; manualBackstageByView.set('mimi','expanded'); if(isWide()){ mimiOpen=true; renderPanel(); applyCalm() } else { renderPanel(); openPanel() } renderList(); break }
  case 'mobile-more': { openMobileMoreMenu(b); break; }
  case 'mobile-panel': { closeMenu(); panelSub=null; renderPanel(); openPanel(); break; }
  case 'worker-open': {
   if(!isSmall()){ openWorkerDetailFloating(id,b); $('#app')?.classList?.remove('drawer'); break; }
   panelSub='wk:'+id; manualBackstageByView.set(view,'expanded'); renderPanel(); showPanelWide(); renderList(); $('#app').classList.remove('drawer'); break;
  }
  case 'open-agent-creator': { closeMenu(); document.dispatchEvent(new CustomEvent('mimi:open-agent-creator')); ctx.emit?.('mimi:open-agent-creator',{}); break; }
  case 'panel': {
   if(isSmall()&&b?.id==='pbtn'&&!menu.contains(b)){ openMobileMoreMenu(b); break; }
   closeMenu();
   if(!isSmall()&&isMimiVmOnlyRightRail()){
    mimiOpen=false; panelSub=null;
    ctx.emit?.('browser:toggle');
    renderList();
    break;
   }
   if(!isSmall()){
    const appEl=$('#app');
    const currentlyOpen=isWide()?(!appEl.classList.contains('no-panel')&&!appEl.classList.contains('calm')):appEl.classList.contains('today-open');
    if(currentlyOpen){
     manualBackstageByView.set(view,'collapsed');
     mimiOpen=false;
     if(!isWide()) closePanel(); else setLayout('no-panel',true);
     applyCalm(); renderList(); break;
    }
    manualBackstageByView.set(view,'expanded');
    if(isMimiView()&&!hasActiveBackstageTasks()) mimiOpen=true;
    panelSub=panelSub||null;
    renderPanel();
    if(isWide()) setLayout('no-panel',false); else openPanel();
    applyCalm(); renderList(); break;
   }
   panelSub=null; renderPanel(); openPanel(); break;
  }
  case 'panel-close': {
   const closingSettings=panelSub==='settings'||panelSub==='memory';
   if($('#app')?.dataset?.dshResourceOpen==='true'){ await getMimiResourceController(ctx)?.closeAll?.(); }
   if(closingSettings&&!isSmall()){
    closeSettingsOverlay();
    break;
   }
   if(!isSmall()){
    panelSub=null;
    mimiOpen=false;
    manualBackstageByView.set(view,'collapsed');
    if(!isWide()) closePanel(); else setLayout('no-panel',true);
    renderPanel();
    applyCalm();
    renderList();
    break;
   }
   closePanel(); break;
  }
  case 'settings': {
   openNativePanelOverlay('settings');
   const sec=b?.dataset?.settingsSection||'';
   if(sec) ctx.emit?.('settings:open-section',{section:sec});
   break;
  }
  case 'open-import-migration': openNativePanelOverlay('settings'); ctx.emit?.('personalization:open-migration',{expandMigration:true,entrySource:'first_run_onboarding'}); break;
  case 'memory': openNativePanelOverlay('memory'); break;
  case 'connect': { const c=CONNECT.find(x=>x.id===id); c.on=!c.on; renderPanel(); break }
  case 'pref': { const q2=PREFS.find(x=>x.id===id); q2.on=!q2.on; renderPanel(); break }
  case 'font': { FONT=id; if(id==='kai'&&!document.getElementById('kai-css')){ const l=document.createElement('link'); l.id='kai-css'; l.rel='stylesheet'; ctx.ui.toast('离线字体使用系统回退') } document.documentElement.dataset.font=id; renderPanel(); break }
  case 'del-mem': MEMORY.splice(MEMORY.findIndex(x=>x.id===id),1); renderPanel(); break;
  case 'add-mem': if(!isWide()) closePanel(); input.value='记住：'; grow(); input.focus(); input.setSelectionRange(3,3); break;
  case 'feed': {
   const f=FEED.find(x=>x.id===id);
   const libItem=f||getLibraryItems().find(x=>x.id===id)||null;
   const ctrl=ensureDshResourceController();
   const isDocItem=Boolean(libItem&&(libItem.uri||libItem.mime||/\.(?:pdf|md|txt|py|js|ts|json|yaml|yml|csv|html|htm|svg|png|jpe?g|webp|mp3|m4a|mp4|zip|docx|pptx|xlsx)$/i.test(libItem.title||'')));
   if(ctrl&&(libItem?.uri||view==='a2'||!f||isDocItem)){
    if(libItem?.uri){ await ctrl.openResource(libItem.uri); renderList(); break; }
    if(libItem?.url&&!libItem?.summary){ await ctrl.openResource(libItem.url,{title:libItem.title}); renderList(); break; }
    if(libItem){
     const uri=ctrl.registerArtifact({
      id:`lib:${libItem.id}`,
      name:libItem.title||libItem.id,
      mime:libItem.mime||(libItem.url?'text/markdown':'text/plain'),
      content:libItem.content||libItem.summary||(libItem.points?`${libItem.title}\n\n${libItem.points.map((p,i)=>`${i+1}. ${p}`).join('\n')}`:`${libItem.title}\n${libItem.src||''}`),
      preview_url:libItem.url||null,
     });
     if(uri){ await ctrl.openResource(uri); renderList(); break; }
    }
   }
   panelSub='feed:'+id; renderPanel(); showPanelWide(); renderList(); break;
  }
  case 'goal': panelSub='goal:'+id; renderPanel(); break;
  case 'new-goal': panelSub='new-goal'; renderPanel(); break;
  case 'mark-read': FEED.forEach(f=>f.unread=false); renderPanel(); break;
  case 'track': { const t=TRACK.find(x=>x.id===id); t.done=!t.done; renderPanel(); break }
  case 'more-track': showAllTrack=!showAllTrack; renderPanel(); break;
  case 'more-goals': showAllGoals=!showAllGoals; renderPanel(); break;
  case 'rate': { const f=FEED.find(x=>x.id===id); f.rate=f.rate===b.dataset.v?null:b.dataset.v; renderPanel(); break }
  case 'share': { if(!isWide()) closePanel(); if(!isMimiView()) go('mimi'); push(view,{who:'mimi',text:'这条你可能会想看：',links:[id]}); break }
  case 'step': { const g=GOALS.find(x=>x.id===id); const st=g.steps[b.dataset.i]; st[1]=st[1]?0:1; renderPanel(); break }
  case 'push-goal': { const g=GOALS.find(x=>x.id===id); if(!isWide()) closePanel(); input.value='帮我推进「'+g.title+'」'; $('#composer').requestSubmit(); break }
  case 'del-goal': { const i=GOALS.findIndex(x=>x.id===id); const [g]=GOALS.splice(i,1); window._g={g,i}; panelSub=null; renderPanel(); $('#p-body').insertAdjacentHTML('afterbegin',`<div class="after" style="margin:0 2px 8px">已删掉「${esc(g.title)}」<button data-act="restore-goal">撤销</button></div>`); break }
  case 'restore-goal': if(window._g){ GOALS.splice(window._g.i,0,window._g.g); window._g=null; renderPanel() } break;
  case 'save-goal': { const n=$('#g-name').value.trim(); if(!n){ $('#g-err').textContent='先给它起个名字'; $('#g-name').focus(); return } const st=$('#g-step').value.trim(); const g={id:'gl'+Date.now(),title:n,sub:'刚建好',steps:[[st||'想清楚第一步',0]]}; GOALS.unshift(g); panelSub='goal:'+g.id; renderPanel(); break }
  case 'mic': closeMenu(); return startRec();
  case 'stop-rec': return stopRec();
  case 'pick-file': closeMenu(); $('#file-in').click(); break;
  case 'pick-img': closeMenu(); $('#img-in').click(); break;
  case 'quote': { const enLang=document.documentElement.lang.toLowerCase().startsWith('en'); openMenu(owner||$('.comp .add'),`<div class="menu-subhead"><button type="button" class="menu-back" data-act="menu-back-add" aria-label="${enLang?'Back':'返回'}">←</button><h6>${enLang?'Quote into chat':'引用到对话'}</h6></div>`+FEED.map(f=>`<button role="menuitem" data-act="quote-one" data-id="${f.id}">${esc(f.title)}</button>`).join('')); break; }
  case 'quote-one': { closeMenu(); const f=FEED.find(x=>x.id===id); attached.push({name:f.title,quote:'「'+f.title+'」'}); renderAttach(); input.focus(); break }
  case 'unattach': attached.splice(+b.dataset.i,1); renderAttach(); break;
  case 'm-quote': { const m=(THREADS[view]||[]).find(x=>x.id===id); const t=(m.text||'').replace(/\n/g,' '); attached=attached.filter(a=>!a.quote); attached.push({name:t.length>18?t.slice(0,18)+'…':t,quote:t}); renderAttach(); input.focus(); break }
  case 'm-copy': { const m=(THREADS[view]||[]).find(x=>x.id===id); try{ await navigator.clipboard.writeText(m.ui?guPlainText(m):m.text||''); toast('已复制') }catch(e){ toast('复制失败，请重试') } break }
  case 'm-src': { const m=guMsg(id); m.ui.show=!m.ui.show; renderThread(); break }
  case 'gu-tab': { const m=guMsg(b.dataset.mid); m.ui.tab=b.dataset.v; renderThread(); break }
  case 'gu-pick': { const m=guMsg(b.dataset.mid); m.ui.S[b.dataset.name]=b.dataset.v; guPaint(m); break }
  case 'gu-tick': { const m=guMsg(b.dataset.mid), arr=m.ui.S.__cl[b.dataset.name]; arr[+b.dataset.i]=!arr[+b.dataset.i]; guPaint(m); break }
  case 'gu-btn': { const m=guMsg(b.dataset.mid), x=m&&m.ui.acts[b.dataset.k]; if(!x) break; if(x.copy!=null){ try{ navigator.clipboard.writeText(String(x.copy)) }catch(e){} toast('已复制') } if(x.turn!=null) send(String(x.turn)); break }
  case 'm-rate': { rated[id]=rated[id]===b.dataset.v?null:b.dataset.v; renderThread(); if(rated[id]) toast(rated[id]==='up'?'记下了，这类回答多来点':'记下了，下次换个说法'); break }
  case 'nk': { menu.querySelectorAll('.mseg button').forEach(x=>x.setAttribute('aria-selected',x===b)); const g=id==='group'; $('#mf-ok').dataset.act=g?'create-group':'create-side'; localizeShellCopy(); $('#mf-name').focus(); break }
  case 'create-side': { const chosenMode=helperMode; const nm=($('#mf-name')?.value||'').trim(); closeMenu(); const x={id:'s'+Date.now(),name:nm||'新侧聊 '+(SIDES.length+1),act:'刚建好',t:nowT()}; SIDES.push(x); go(x.id); setHelperMode(chosenMode,{dispatch:true}); break }
  case 'drop-side': { const i=SIDES.findIndex(x=>x.id===view); if(i>=0){ SIDES.splice(i,1); delete THREADS[view] } go('mimi'); if(!isWide()) closePanel(); break }
  case 'sub-back': if(panelSub&&(panelSub.startsWith('feed:')||panelSub.startsWith('goal:')||panelSub==='new-goal')){ panelSub=null; renderPanel(); break } if(panelSub==='memory'){ panelSub='settings'; renderPanel(); break } panelSub=panelSub&&panelSub.startsWith('art:')&&panelPrev?panelPrev:panelSub&&panelSub.startsWith('wk:')?'workers':null; panelPrev=null; renderPanel(); renderList(); break;
  case 'pools': panelSub='pools'; renderPanel(); openPanel(); break;
  case 'tdetail': {
   if(!isSmall()){ openTaskDetailFloating(id,b); break }
   panelSub='tk:'+id; renderPanel(); openPanel(); break;
  }
  case 'hold': { const t=TASKS.find(x=>x.id===id); if(t){ t.hold=true; logTo('c0','先放着 '+t.name); push(view,{who:'c0',text:`${t.name} 先放着，不再自动重试。`}); observeTaskTransitions(TASKS); } renderThread(); renderPanel(); renderList(); break }
  case 'wstop': { const t=TASKS.find(x=>x.id===id); if(t){ t.hold=true; t.stuck=false; logTo('c0','停止 '+t.name); observeTaskTransitions(TASKS); renderPanel(); renderList(); break } const w=WORKERS.find(x=>x.id===id); if(w){ w.st='done'; w.what='已停掉'; logTo('c0','停掉 '+w.pkg); panelSub='workers'; renderPanel(); renderList(); } break }
  case 'manage-members': manageMembers=!manageMembers; renderPanel(); break;
  case 'art': {
   const ctrl=ensureDshResourceController();
   const artUri=b?.dataset?.mimiResource||b?.dataset?.mimiResourceUri||'';
   if(ctrl&&artUri){ await ctrl.openResource(artUri); break; }
   if(ctrl&&Object.hasOwn(ARTS,id)){
    const uri=ctrl.registerArtifact({id:`proto-art:${id}`,name:id,content:ARTS[id]??''});
    if(uri){ await ctrl.openResource(uri); break; }
   }
   panelPrev=panelSub&&!panelSub.startsWith('art:')?panelSub:null; panelSub='art:'+id; renderPanel(); showPanelWide(); break;
  }
  case 'routine': { const r=ROUTINES.find(x=>x.id===id); r.on=!r.on; renderPanel(); break }
  case 'member': { const g=grp(view); if(id==='c0') break; const i=g.members.indexOf(id); i>=0?g.members.splice(i,1):g.members.push(id); renderPanel(); renderHead(); renderList(); break }
  case 'task': { const t=TASKS.find(x=>x.id===id), v=b.dataset.v;
    if(v==='redo'){ t.stuck=false; t.hold=false; t.at=1; push(view,{who:'c0',text:`${t.name} 换个思路重派给 ${bot(t.owner).name}，带上 Luna 的证据。`}); logTo('c0','重派 '+t.name); observeTaskTransitions(TASKS); }
    else if(v==='collect'){ advance(t,3); push(view,{who:'c0',text:`${t.name} 结果收到了。`}); logTo('c0','收结果 '+t.name) }
    else if(v==='accept'){ push(view,{handoff:1,from:'c0',to:'w2',text:`请对 ${t.name} 做只读验收。`}); await wait(800); advance(t,4); push(view,{who:'w2',text:`${t.name} 验收通过。`}); logTo('c0','派验收 '+t.name) }
    else if(v==='deliver'){ advance(t,5); push(view,{who:'c0',text:`${t.name} 已交付。`}); logTo('c0','交付 '+t.name) }
    else { push(view,{who:'c0',text:`@${bot(t.owner).name} ${t.name} 进度怎样？`}) }
    renderPanel(); renderList(); break }
  case 'decide': { const m=THREADS[view].find(x=>x.id===id); m.ask.state=b.dataset.v; if(b.dataset.v==='yes'&&m.redo){ const t=TASKS.find(x=>x.id===m.redo); if(t){ m.prevAt=t.at; m.task=t.id; m.wasStuck=true; t.stuck=false; t.at=1; logTo('c0','重派 '+t.name) } }
 else if(b.dataset.v==='yes'&&m.task){ const t=TASKS.find(x=>x.id===m.task); if(t){ m.prevAt=t.at; advance(t,Math.max(5,t.at)) } logTo('c0','合并 '+(t?t.name:'')) } renderThread(); renderPanel(); renderList(); break }
  case 'undo': { const m=THREADS[view].find(x=>x.id===id); if(m.ask.state==='yes'&&m.task&&m.prevAt!=null){ const t=TASKS.find(x=>x.id===m.task); if(t){ t.at=m.prevAt; if(m.wasStuck) t.stuck=true } } m.ask.state=null; renderThread(); renderPanel(); renderList(); break }
  case 'guard': { const m=THREADS[view].find(x=>x.id===id); const r=ROUTINES.find(x=>x.id==='r1'); m.state={pause:'已暂停「谷时刷 B 站」',snooze:'30 天内不再问',keep:'继续跑，下次 20 次后再问'}[b.dataset.v]; if(b.dataset.v==='pause') r.on=false; renderThread(); renderPanel(); break }
  case 'guard-undo': { const m=THREADS[view].find(x=>x.id===id); m.state=null; ROUTINES.find(x=>x.id==='r1').on=true; renderThread(); renderPanel(); break }
  case 'mention-menu': {
   if(owner===b&&menu.classList.contains('open')){ closeMenu(); break }
   const en=document.documentElement.lang.toLowerCase().startsWith('en');
   const quoteHtml=FEED.length?`<div class="menu-group" data-menu-group="context"><button role="menuitem" data-act="quote">${ic('quote')}${en?'Quote recent finds':'引用昨夜刷到的'}</button></div>`:'';
   if(isMimiView()){ openMenu(b,buildAddMenuHTML({extraSectionsHtml:quoteHtml})); break }
   const g=grp(view); const ids=g?g.members:[view];
   const mentionHtml=`<div class="menu-group" data-menu-group="mention"><h6>${en?'Mention someone':'@ 谁'}</h6>`+ids.map(m=>{const x=bot(m); const mk=x.kind==='seat'?seatIco(x,18):x.kind==='cond'?conductor(22,false):x.kind==='mimi'?mimiEmblem(20,20):`<i class="pip" style="background:${ST[x.st]}"></i>`; const shortModel=x.model&&!/seat has|no trusted|trusted runtime|unassigned|error|missing/i.test(x.model)?String(x.model).slice(0,24):''; return `<button role="menuitem" data-act="mention" data-id="${m}"><span class="mk">${mk}</span><span>${esc(x.name)}</span>${shortModel?`<small>${esc(shortModel)}</small>`:''}</button>`}).join('')+`</div>`+(quoteHtml?`<div class="menu-sep"></div>${quoteHtml}`:'');
   openMenu(b,buildAddMenuHTML({extraSectionsHtml:mentionHtml}));
   break;
  }
  case 'mention': { closeMenu(); const n=bot(id).name; input.value='@'+n+' '+input.value; grow(); input.focus(); break }
 }
}
document.addEventListener('click',handleAction);
const stopMascotMotion=mountMascotMotion($('#app'));
const stopLoopMotion=mountLoopMotion($('#app'));
ensureDshResourceController();
// Static shell chrome is updated in place so drafts, open controls and focus survive.
const shellChrome = [
 ['#roster','aria-label','名单','Roster'],
 ['[data-act="roster-toggle"]','aria-label','收起名单','Collapse roster'],
 ['[data-act="roster-toggle"]','title','收起名单','Collapse roster'],
 ['.show-roster','aria-label','展开名单','Expand roster'],
 ['.show-roster','title','展开名单','Expand roster'],
 ['.brand [data-act="find"]','aria-label','搜索','Search'],
 ['.brand [data-id="org"]','aria-label','组织','Organization'],
 ['.brand [data-id="org"]','title','组织','Organization'],
 ['[data-act="new-group"]','aria-label','新建群聊','New group chat'],
 ['#find .sr','text','搜索','Search'], ['#find-in','placeholder','搜名字、模型、任务','Search names, models, tasks'],
 ['.mebtn','aria-label','设置与连接','Settings & connections'],
 ['.rs-foot-gear','aria-label','设置与连接','Settings & connections'],
 ['.rs-foot-gear','title','设置与连接','Settings & connections'],
 ['main.sheet','aria-label','对话','Conversation'], ['[data-act="drawer"]','aria-label','打开名单','Open roster'],
 ['.solo.r','aria-label','看详情','View details'], ['#pbtn','title','右侧详情','Details'],
 ['#pbtn span','text','详情','Details'], ['.comp .add','aria-label','添加','Add'],
 ['label[for="input"]','text','发消息','Message'], ['.send','aria-label','发送','Send'],
 ['#panel','aria-label','运行面板','Activity panel'],
 ['#sub-back','aria-label','返回','Back'], ['[data-act="panel-close"]','aria-label','关闭','Close'],
 ['.me-brand','aria-label','Mimi · 回到顶部','Mimi · Back to top'],
 ['.me-brand','title','回到顶部','Back to top']
];
// Only fixed chrome selectors are translated; registry names, messages and
// model-provided descriptions are deliberately never walked as copy.
const shellLabels = [
 ['#menu [data-act="nk"][data-id="side"]','侧聊','Side chat'], ['#menu [data-act="nk"][data-id="group"]','群聊','Group chat'],
 ['#menu [data-act="menu-cancel"]','取消','Cancel'], ['#menu #mf-ok','建好','Create'],
 ['#menu [data-act="pick-img"]','上传图片','Upload image'], ['#menu [data-act="pick-img"]','发图片','Send image'],
 ['#menu [data-act="pick-file"]','上传文件','Upload file'], ['#menu [data-open-capabilities]','选择能力','Capabilities'], ['#menu [data-open-capabilities]','能力中心','Capabilities'],
 ['#menu [data-open-service-picker]','切换服务','Switch service'], ['#menu [data-act="mobile-panel"]','任务与详情面板','Tasks & details panel'], ['#menu [data-act="open-agent-creator"]','新建 Agent','New Agent'],
 ['#menu [data-act="desktop-helper-mode"]','工作模式','Work mode'], ['#menu [data-act="chat:clear-target"]','由秘秘回复','Reply with Mimi'],
 ['#menu [data-act="quote"]','引用昨夜刷到的','Quote recent finds'],
 ['.oseg2 [data-id="graph"]','图谱','Graph'], ['.oseg2 [data-id="list"]','列表','List'],
 ['.oglegend span','上下级','Reporting line'], ['.oglegend span','光点越常出现 = 30 天调用越多','More pulses = more calls in 30 days'],
 ['.oglegend span','常叫但没登记','Frequent calls not registered'], ['.oglegend span','平时由谁转来','Usual referral'], ['.oglegend span','在同一个群','Same group'], ['.oglegend span','临时 agent','Temporary agents'],
 ['.org .d-h','调整建议','Suggested changes'], ['.org .d-h','最忙','Most active'], ['.org .d-h','和登记表不一致','Differs from registry'], ['.org .d-h','30 天没被叫','No calls in 30 days'],
 ['.org [data-act="prop-undo"]','撤销','Undo'], ['.org [data-act="prop"][data-v="no"]','不采纳','Decline'], ['.org [data-act="prop"][data-v="ok"]','采纳','Accept'], ['.org [data-act="prop"][data-v="ok"]','知道了','Got it'],
 ['#p-body .d-h','怎么找它','How to reach'], ['#p-body .d-h','最近 30 天','Last 30 days'], ['#p-body .d-h','权限','Permissions'], ['#p-body .d-h','配置','Configuration'], ['#p-body .d-h','你最常找','Most contacted'], ['#p-body .d-h','和登记表不一致','Differs from registry'],
 ['#p-body [data-act="org-prop"]','看调整建议','View suggested change'], ['#p-body [data-act="oseat-go"]','去对话','Open chat'], ['#p-body [data-act="oseat-go"]','看 worker','View workers'],
 ['#p-body .kv > .shell-label','直接','Direct'], ['#p-body .kv > .shell-label','平时转来','Usually referred by'], ['#p-body .kv > .shell-label','被叫','Calls'], ['#p-body .kv > .shell-label','临时 agent 在跑','Temporary agents running'], ['#p-body .kv > .shell-label','下属岗位名下','Under subordinate seats'], ['#p-body .kv > .shell-label','模型','Model'], ['#p-body .kv > .shell-label','记忆','Memory'],
 ['#p-body .label > span','昨夜刷到','Recent finds'], ['#p-body .label > span','要盯着的','To follow'], ['#p-body .label > span','在推进的','In progress'], ['#p-body [data-act="mark-read"]','全部已读','Mark all read'], ['#p-body [data-act="new-goal"]','新建','New'], ['#p-body .empty-line','都处理完了。','All handled.'],
 ['#p-body [data-act="drop-side"]','删掉这个侧聊','Delete this side chat'], ['#p-body .d-h','要点','Key points'], ['#p-body .d-h','对你有什么用','Why this matters'], ['#p-body [data-act="rate"][data-v="up"]','有用','Useful'], ['#p-body [data-act="rate"][data-v="down"]','没用','Not useful'], ['#p-body [data-act="share"]','发到对话','Send to chat'],
 ['#p-body .d-h','步骤','Steps'], ['#p-body [data-act="del-goal"]','删掉','Delete'], ['#p-body [data-act="push-goal"]','让秘秘推进','Ask Mimi to advance'], ['#p-body label[for="g-name"]','名字','Name'], ['#p-body label[for="g-step"]','第一步','First step'], ['#p-body [data-act="save-goal"]','建好','Create'], ['#p-body [data-act="sub-back"]','算了','Cancel']
];
// Only presentation fragments at known prototype slots are translated. Each
// text node keeps its original string so switching back never touches data.
const dynamicCopy = new WeakMap();
const fixedFragments = [
 [/^(\d+) 条新内容 · (\d+) 件要盯$/,m=>`${m[1]} new items · ${m[2]} to follow`], [/^没有新内容 · (\d+) 件要盯$/,m=>`No new items · ${m[1]} to follow`], [/^(\d+) 条新内容 · 没有待办$/,m=>`${m[1]} new items · No tasks`], [/^没有新内容 · 没有待办$/,()=>`No new items · No tasks`],
 [/^ · 昨夜 /,()=>` · Last night `], [/^昨夜 /,()=>`Last night `],
 [/^完成 (\d+) \/ (\d+)$/,m=>`Completed ${m[1]} / ${m[2]}`],

 [/^(\d+) 条新内容$/,m=>`${m[1]} new items`], [/^没有新内容$/,()=>`No new items`],
 [/^(\d+) 件要盯$/,m=>`${m[1]} to follow`], [/^没有待办$/,()=>`No tasks`],
 [/^还差 (\d+) 步 · /,m=>`${m[1]} steps remaining · `], [/^已完成 · /,()=>`Completed · `], [/^都完成了 · /,()=>`All completed · `],
 [/^还有 (\d+) 件$/,m=>`${m[1]} more`], [/^还有 (\d+) 个$/,m=>`${m[1]} more`], [/^收起$/,()=>`Show less`],
 [/^30 天调用$/,()=>`Calls in 30 days`], [/^个岗位$/,()=>`Seats`], [/^临时在跑$/,()=>`Temporary agents running`],
 [/^(\d+) 次$/,m=>`${m[1]} calls`], [/^(\d+) 条建议等你定$/,m=>`${m[1]} suggestions awaiting your decision`],
 [/^调整建议(.*)$/,m=>`Suggested changes${m[1]}`], [/^模型对照登记表和 30 天调用记录写的，你采纳了才改登记表$/,()=>`Suggestions compare the registry with 30 days of calls; the registry changes only when accepted.`],
 [/^点任一岗位看职责、权限和找它的方式。$/,()=>`Select a seat to see its responsibilities, permissions and contact options.`],
 [/^结构由脚本读 seats.yaml 生成，次数由脚本统计最近 30 天的运行日志。临时 agent 不单独列，只算在派它的岗位上。$/,()=>`The structure comes from the registry; counts cover the last 30 days. Temporary agents count under their assigning seat.`],
 [/^右边是 30 天被叫的次数$/,()=>`Calls in the last 30 days appear on the right`],
 [/^按需调用的部门$/,()=>`On-demand departments`], [/^直接向你负责，按需拉进来$/,()=>`Report to you and join as needed`], [/^干活$/,()=>`Work`], [/^检查$/,()=>`Review`],
 [/^你$/,()=>`You`], [/^中间线$/,()=>`Middle line`], [/^下属岗位$/,()=>`Subordinate seats`], [/^群$/,()=>`Groups`],
 [/^按需调用的部门 · 直接向你负责$/,()=>`On-demand departments · report to you`], [/^检查 · 定标准、做检查$/,()=>`Review · set standards and review`],
 [/^最近在干什么 · 模型总结$/,()=>`Recent activity · model summary`], [/^所有岗位最终向你负责。你只叫岗位名，临时 agent 由岗位自己派。$/,()=>`All seats report to you. Address a seat by name; it assigns temporary agents.`],
 [/^和登记表不一致$/,()=>`Differs from registry`], [/^上级 /,()=>`Reports to `], [/^ · 上级 /,()=>` · Reports to `], [/^ · 平时由 /,()=>` · Usually referred by `], [/^ 转来$/,()=>` `],
 [/^来自 /,()=>`From `], [/^30 天被叫$/,()=>`Calls in 30 days`], [/^没有$/,()=>`None`], [/^没登记$/,()=>`Not registered`],
 [/^点一下看详情 · 双击进对话$/,()=>`Click for details · double-click to chat`], [/^未登记$/,()=>`Not registered`],
 [/^允许$/,()=>`Allowed`], [/^不允许$/,()=>`Not allowed`], [/^要问你$/,()=>`Ask you`],
 [/^已采纳：/,()=>`Accepted: `], [/^知道了：/,()=>`Acknowledged: `], [/^不采纳：/,()=>`Declined: `],
 [/^没找到“(.*)”$/,m=>`No results for “${m[1]}”`], [/^(\d+) 个 worker$/,m=>`${m[1]} workers`], [/^Worker 尚未连接$/,()=>`Workers not connected`], [/^(\d+) 在跑$/,m=>`${m[1]} running`], [/^状态不可用$/,()=>`Status unavailable`],
 [/^· (\d+) 个临时$/,m=>`· ${m[1]} temporary`], [/^· (\d+) 个临时在跑$/,m=>`· ${m[1]} temporary running`],
 [/^(\d+) 个临时在跑$/,m=>`${m[1]} temporary running`], [/^30 天没被叫$/,()=>`No calls in 30 days`], [/^新$/,()=>`New`],
 [/^(.+)常叫 · 未登记$/,m=>`${m[1]} calls frequently · not registered`], [/^(.+)常叫 · 没登记$/,m=>`${m[1]} calls frequently · not registered`],
 [/^(.+)常叫$/,m=>`${m[1]} calls frequently`], [/^(.+)常叫 (\d+) 次$/,m=>`${m[1]} called ${m[2]} times`],
 [/^(.+)转来$/,m=>`Referred by ${m[1]}`], [/^来自 (.+)$/,m=>`From ${m[1]}`],
 [/^(.+) 30 天叫了它 (\d+) 次，但登记表里没写(.+)能叫它。$/,m=>`${m[1]} called ${m[2]} times in 30 days, but ${m[3]} is not registered as a caller.`],
 [/^中间线$/,()=>`Middle line`], [/^干活的$/,()=>`Delivery`], [/^定标准、做检查$/,()=>`Standards and review`],
 [/^转来$/,()=>`Referred`], [/^次$/,()=>`calls`], [/^尚未连接$/,()=>`Not connected`],
 [/^调整建议( · \d+)?$/,m=>`Suggested changes${m[1]||''}`],
 [/^在$/,()=>`Available`], [/^在想$/,()=>`Thinking`], [/^在找$/,()=>`Searching`], [/^在听$/,()=>`Listening`], [/^在写$/,()=>`Writing`], [/^等你点头$/,()=>`Waiting for you`], [/^找到了$/,()=>`Found`], [/^好了$/,()=>`Done`], [/^在休息$/,()=>`Resting`],
 [/^今天$/,()=>`Today`], [/^在推进的$/,()=>`In progress`], [/^新建$/,()=>`New`], [/^组织$/,()=>`Organization`],
 [/^(\d+) 个岗位 · (\d+) 个临时 agent 在跑$/,m=>`${m[1]} seats · ${m[2]} temporary agents running`],
 [/^(.+) · 上级 (.+)$/,m=>`${m[1]} · Reports to ${m[2]}`],
 [/^添加内容$/,()=>`Add content`], [/^工具与能力$/,()=>`Tools & capabilities`],
 [/^引用到对话$/,()=>`Quote in chat`], [/^@ 谁$/,()=>`Mention someone`], [/^在 B 站打开原视频$/,()=>`Open original video on Bilibili`],
 [/^想推进什么$/,()=>`What would you like to advance?`], [/^加一步$/,()=>`Add a step`], [/^加上$/,()=>`Add`],
];
function patchFixedText(el,en){
 for(const node of el.childNodes){if(node.nodeType!==3)continue;let item=dynamicCopy.get(node);
  if(item && node.data!==item.zh && node.data!==item.en)item=null;
  if(!item){const zh=node.data;let translated=zh;for(const [re,fn] of fixedFragments){translated=translated.replace(re,(...a)=>fn(a));}if(translated===zh)continue;item={zh,en:translated};dynamicCopy.set(node,item);}
  const value=en?item.en:item.zh;if(node.data!==value)node.data=value;
 }
}
function sideOfPlaceholder(){
 if(isMimiView())return {zh:'给秘秘发消息',en:'Message Mimi'};
 const g=grp(view); if(g)return {zh:g.id==='g1'?'交代任务，@ 谁':`在${g.name}里派活，@ 谁`,en:g.id==='g1'?'Assign a task, @ someone':`Assign a task in ${g.name}`};
 const b=bot(view);return b?{zh:`给${b.name}派活或问进度`,en:`Message ${b.name}`} : null;
}
function localizeWorkshopPanel(en){
 // Workshop features also refresh the panel asynchronously. Update presentation
 // in place so task IDs, status, actions, and drafts stay bound to the real data.
 const panel=$('#p-body');
 if(!panel) return;
 const setCopy=(el,zh,english)=>{
  if(!el) return;
  const value=en?english:zh;
  if(el.textContent!==value) el.textContent=value;
 };
 for(const el of panel.querySelectorAll('[data-runtime-console] .rt-summary-meta')){
  const label=el.querySelector('[data-workshop-copy]');
  const occupancy=label?.nextSibling;
  if(occupancy?.nodeType!==3) continue;
  const match=occupancy.data.match(/^\s*(?:(\d+)\s*\/\s*)?UNKNOWN(?=\s|$)(.*)$/);
  if(!match) continue;
  const [,count,alerts]=match;
  const [zh,english]=count===undefined?['运行状态暂不可用','Activity unavailable']
   :count==='0'?['暂无任务执行中','No tasks running']
   :[`正在使用 ${count} 个执行位置`, `${count} active slots`];
  label.dataset.zh=zh;
  label.dataset.en=english;
  setCopy(label,zh,english);
  occupancy.data=alerts;
 }
 for(const kv of panel.querySelectorAll('[data-runtime-console] .rt-kv > span')){
  for(const node of kv.childNodes){
   if(node.nodeType===3 && /\bUNKNOWN\b/.test(node.data)){
    node.data=node.data.replace(/\bUNKNOWN\b/g,en?'Unavailable':'暂不可用');
   }
  }
 }
 for(const note of panel.querySelectorAll('[data-runtime-console] .rt-card > p.ro')){
  const raw=note.textContent.trim();
  if(raw==='WORKSHOP_WORKSPACE_UNCONFIGURED'){
   setCopy(note,'工坊尚未绑定 Git 工作区，请先配置项目目录后再查看实时运行态。','Workshop has no Git workspace bound yet. Configure a project directory to inspect live runtime state.');
  }else if(raw==='WORKSHOP_UNCONFIGURED'){
   setCopy(note,'工坊运行服务暂未配置。','Workshop runtime service is not configured yet.');
  }else if(raw==='WORKSHOP_GIT_UNAVAILABLE'){
   setCopy(note,'当前环境未检测到可用的 Git，工坊运行态暂不可用。','Git is unavailable in the current environment.');
  }
 }
 for(const el of panel.querySelectorAll('[data-u17] .task > .top > .model, [data-runtime-console] .rt-node-top > .rt-pill')){
  if(['PLANNED','等待开始','Awaiting start'].includes(el.textContent.trim())) setCopy(el,'等待开始','Awaiting start');
 }
 for(const el of panel.querySelectorAll('[data-u17] .task > .ro')){
  const id=el.parentElement.querySelector('[data-u17-reason]')?.dataset.taskId;
  const text=el.firstChild;
  if(!id || text?.nodeType!==3) continue;
  if(el.textContent.trim()===id) el.hidden=true;
  else if(text.data.startsWith(id+' · ')) text.data=text.data.slice(id.length+3);
 }
 // The review harness supplies this named task. Keep its actual identity for
 // detail and control actions and give it a readable title in the panel.
 const taskTitles=[...panel.querySelectorAll('[data-u17] .task > .top > b, [data-workshop-u18] .lane .lt > b, [data-runtime-console] .rt-node-top > b')];
 if(panelSub?.startsWith('tk:')) taskTitles.push($('#p-title'));
 for(const el of taskTitles){
  if(el && ['VNext18 桌面运行态与扩展包巡检','桌面检查','Desktop check'].includes(el.textContent.trim())){
   setCopy(el,'桌面检查','Desktop check');
  }
 }
}
function localizeShellCopy(){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 localizeWorkshopPanel(en);
 for(const el of document.querySelectorAll('[data-shell-copy]')){const value=en?el.dataset.en:el.dataset.zh;if(el.textContent!==value)el.textContent=value;}
 for(const el of document.querySelectorAll('[data-shell-title-zh]')){const value=en?el.dataset.shellTitleEn:el.dataset.shellTitleZh;if(el.title!==value)el.title=value;}
 for(const el of document.querySelectorAll('[data-shell-aria-zh]')){const value=en?el.dataset.shellAriaEn:el.dataset.shellAriaZh;if(el.getAttribute('aria-label')!==value)el.setAttribute('aria-label',value);}
 for(const [selector,zh,english] of shellLabels) for(const el of document.querySelectorAll(selector)){
  // Preserve icons and dynamic siblings. Only exact fixed text nodes qualify.
  for(const node of el.childNodes) if(node.nodeType===3 && (node.data.trim()===zh || node.data.trim()===english)) { const value=en?english:zh; if(node.data!==value)node.data=value; }
 }
 const selectors=['#list .rs-none','#list .wsum .t > b','#list .wsum .s','#menu h6',
  '#p-body .brief','#p-body .brief *','#p-body [data-act=goal] .t > span','#p-body .g-top .d-meta','#p-body [data-act="more-track"]','#p-body [data-act="more-goals"]',
  '#p-body .ostat span','#p-body .ovl b','#p-body .t-foot [data-act="org-prop"]','#p-body .osum small','#p-body .odiff b','#p-body .kv .shell-label','#p-body .pv','#p-body .ro','#p-body .src','#p-body label[for="step-in"]','#p-body .addstep button',
  '.org .d-h','.org .d-h small','.org .oroot small','.org .ohead2 b','.org .ohead2 .ot > span','.org .osl','.org > .ro','.org .flagdone > span',
  '.tgrp > span','#p-title','#oglay span','#ogbands text','#ogtip .tk i','#ogtip .tk em','#ogtip > small','#ognodes .newb','.orow .newt','.orow .ot > b > em','.orow .ou small','#p-body .odiff p'];
 for(const selector of selectors)for(const el of document.querySelectorAll(selector)){if(el.closest('.kv')?.querySelector('.pv') && !el.classList.contains('pv'))continue;patchFixedText(el,en);}
 if(panelSub==='new-goal'){const title=document.querySelector('#p-body > .d-title');if(title)patchFixedText(title,en);}
 if(view==='org'){for(const el of document.querySelectorAll('#ident small, #p-body > .d-meta'))patchFixedText(el,en);}
 if(view==='org' && orgSel==='run'){for(const el of document.querySelectorAll('#p-body > .d-title, #p-body > .d-p'))patchFixedText(el,en);}
 for(const el of document.querySelectorAll('#list .rs-tile')){const label=el.querySelector('.l')?.textContent, count=el.querySelector('.n')?.textContent;if(label)el.setAttribute('aria-label',label+(count?`, ${count}`:''));}
 const placeholders=[['#g-name','比如：写完方法论一章','E.g. finish a methodology chapter'],['#g-step','比如：列出要读的五篇','E.g. list five papers to read'],['#step-in','加一步，回车确认','Add a step and press Enter']];
 for(const [selector,zh,english] of placeholders){const el=document.querySelector(selector);if(el)el.placeholder=en?english:zh;}
 const field=menu.querySelector('#mf-name'); if(field) {const group=menu.querySelector('[data-act="nk"][data-id="group"]')?.getAttribute('aria-selected')==='true';field.placeholder=en?(group?'Group name':'What is this chat about?'):(group?'群名，比如 R7 修复':'聊什么，比如 公司法作业');}
 const input=document.querySelector('#input');
 if(input){const p=input.placeholder;const side=sideOfPlaceholder();if(side && /^(给秘秘发消息|交代任务，@ 谁|在.*里派活，@ 谁|给.*派活或问进度|Message Mimi|Assign a task.*|Message .*)$/.test(p)) input.placeholder=en?side.en:side.zh;}
 for(const el of document.querySelectorAll('#ident .t > b'))if(view==='org')patchFixedText(el,en);
 const attrs=[['#p-body .ring','aria-label'],['#p-body [data-act="track"]','aria-label'],['#p-body .unread','aria-label'],['.orow .ou:not([data-shell-title-zh])','title']];
 for(const [selector,attr] of attrs)for(const el of document.querySelectorAll(selector)){
  const v=el.getAttribute(attr);if(v==null)continue;const key='locale'+attr.replace(/[^a-z]/g,'');
  if(!el.dataset[key])el.dataset[key]=v;const zh=el.dataset[key];let out=zh;
  if(en){out=out.replace(/^完成 (\d+) \/ (\d+)$/, 'Completed $1 / $2').replace(/^完成 (.+)$/, 'Complete $1').replace(/^未读$/, 'Unread').replace(/^30 天被叫 (\d+) 次$/, '$1 calls in 30 days');}
  if(v!==out)el.setAttribute(attr,out);
 }
 const zoom={in:['放大','Zoom in'],out:['缩小','Zoom out'],fit:['复位','Reset view']};
 for(const el of document.querySelectorAll('[data-act="og-zoom"]')){const c=zoom[el.dataset.id];if(c)el.setAttribute('aria-label',c[en?1:0]);}
 const collab=document.querySelector('[data-act="og-collab"]');if(collab){const value=en?(orgCollab?'Hide collaboration':'Show collaboration'):(orgCollab?'隐藏协作关系':'显示协作关系');if(collab.textContent!==value)collab.textContent=value;}
}
function updateSettingsCopy(){
 if(panelSub!=='settings') return;
 const en=document.documentElement.lang.toLowerCase().startsWith('en'), body=$('#p-body');
 const set=(el,zh,english)=>{if(el && el.textContent!==(en?english:zh))el.textContent=en?english:zh;};
 set($('#p-title'),'设置与连接','Settings & connections');
 const headings=body.querySelectorAll(':scope > .d-h');
 [['连接','Connections'],['字体','Fonts'],['秘秘的习惯','Mimi’s habits']].forEach(([zh,english],i)=>set(headings[i],zh,english));
 const fonts=[['系统 · 苹方（默认）','System · PingFang (default)'],['圆润 · Nunito + 思源黑体','Rounded · Nunito + Source Han Sans'],['温和 · 霞鹜文楷','Gentle · LXGW WenKai']];
 body.querySelectorAll('[data-act="font"]').forEach((el,i)=>{if(fonts[i])set(el.querySelector('b'),...fonts[i]);set(el.querySelector('span'),'秘秘在呢 Aa 123','Mimi is here Aa 123');});
 const habits={p1:['谷时自动刷站','Browse automatically off peak','12–14 点、18–9 点','12–14, 18–9'],p2:['收藏关注自动允许','Automatically allow saves and follows','评分过线时','When the score meets the threshold'],p3:['主动提议','Proactive suggestions','一天最多两条','Up to two per day']};
 body.querySelectorAll('[data-act="pref"]').forEach(el=>{const c=habits[el.dataset.id];if(!c)return;const row=el.closest('.opt');set(row?.querySelector('.t b'),c[0],c[1]);set(row?.querySelector('.t span'),c[2],c[3]);el.setAttribute('aria-label',en?c[1]:c[0]);});
 const mem=body.querySelector('[data-act="memory"]');if(mem)set(mem,`秘秘记得的事 · ${MEMORY.length}`,`Mimi’s memories · ${MEMORY.length}`);
}
function updateShellChrome(){
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 for(const [selector,attr,zh,english] of shellChrome) for(const el of document.querySelectorAll(selector)) {
  if(attr==='text') el.textContent=en?english:zh; else el.setAttribute(attr,en?english:zh);
 }
 const who=$('.mebtn .who b');
 if(who && !ctx.fixture){const profile=ctx.auth?.profile;const name=profile && typeof profile==='object' && typeof profile.display_name==='string' ? profile.display_name.trim() : '';who.textContent=name || (ctx.auth?.authenticated ? (en?'You':'你') : (en?'Guest':'访客'));}
}
const languageChanged=()=>{
 updateShellChrome(); updateSettingsCopy(); localizeShellCopy(); dockOverviewEntry(); syncHelperModeBar();
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 for(const [selector,key] of [['[data-act="nav-today"] .l','today'],['.rs-tile[data-id="g1"] .l','tasks'],['.rs-tile[data-id="c0"] .l','tasks'],['.rs-tile[data-id="a1"] .l','discover'],['.rs-tile[data-id="a2"] .l','library']]) {const el=$('#list '+selector);if(el&&!el.closest('[data-desktop-nav]'))el.textContent=shellText(key);}
 const dNavLabels={mimi:['秘秘','Mimi'],workshop:['工坊','Workshop'],library:['资料库','Library'],capabilities:['能力','Capabilities']};
 for(const [k,pair] of Object.entries(dNavLabels)){const el=$(`#list [data-desktop-nav="${k}"] .l`);if(el)el.textContent=en?pair[1]:pair[0];}
 const dNew=$('#list [data-desktop-new-chat]');if(dNew){dNew.setAttribute('aria-label',en?'New chat':'新建对话');const s=dNew.querySelector('.l');if(s)s.textContent=en?'New chat':'新建对话';}
 const dMore=$('#list [data-act="desktop-more"] .l');if(dMore)dMore.textContent=en?'More':'更多';
 const org=$('#list [data-id="org"]');if(org){const node=[...org.childNodes].find(n=>n.nodeType===3);if(node)node.data=shellText('organization');}
 const link=$('#list [data-act="attachment-link"]');if(link){const node=[...link.childNodes].find(n=>n.nodeType===3);if(node)node.data=en?'Collect link':'收取链接';}
 const capNav=$('#list [data-open-capabilities]:not([data-desktop-nav])');if(capNav){const node=[...capNav.childNodes].find(n=>n.nodeType===3);if(node)node.data=en?'Capabilities':'能力中心';}
 const moreSum=$('#list .rs-more > summary');if(moreSum)moreSum.textContent=en?'More workspaces':'更多入口';
 const agHead=$('#list .rs-agents-head > span');if(agHead)agHead.textContent=en?'Agents':'智能体';
 const agAdd=$('#list .rs-agents-add');if(agAdd){const lbl=en?'New Agent':'新建 Agent';agAdd.setAttribute('aria-label',lbl);agAdd.title=lbl;}
 const pinHead=$('#list [data-list-key="pinned"] .rs-pin-head');if(pinHead)pinHead.textContent=en?'Pinned':'置顶';
 const recent=$('#list [data-list-key="recent"] .rs-when, #list .rs-when');if(recent&&!recent.classList.contains('rs-pin-head'))recent.textContent=en?'Recent conversations':'最近对话';
 const hsub=thread.querySelector('.hero > span:last-child');if(hsub&&!hsub.hasAttribute('data-shell-copy'))hsub.textContent=new Date().toLocaleDateString(en?'en-US':'zh-CN',{month:'long',day:'numeric',weekday:'short'});
 scheduleSyncShellState();
};
queueMicrotask(()=>{ updateShellChrome(); dockOverviewEntry(); });
document.addEventListener('mimi:language',languageChanged);
const onAgentCreated=()=>{ renderList(); };
window?.addEventListener?.('mimi:agent-created',onAgentCreated);
const offAgentCreated=ctx.on?.('mimi:agent-created',onAgentCreated);
const localeObserver=new MutationObserver(localizeShellCopy); for(const node of [menu,$('#thread'),$('#p-body'),$('#list'),$('#ident')]) localeObserver.observe(node,{childList:true,subtree:true});
const onDocKeydown=e=>{
 if(e.key==='Enter'||e.key===' '){
  const roleBtn=e.target?.closest?.('[role="button"][data-act]');
  if(roleBtn&&roleBtn.tagName!=='BUTTON'&&roleBtn.tagName!=='A'){ e.preventDefault(); handleAction({target:roleBtn,preventDefault(){}}); return; }
 }
 if($('#mimi-overview')?.open||e.key!=='Escape') return;
 if(menu.classList.contains('open')){ closeMenu(); return }
 if(closeTaskDetailModal()) return;
 if(collapseExpandedGenui()) return;
 if(panelSub==='settings'||panelSub==='memory'){ closeSettingsOverlay(); return }
 if(view==='org'&&orgSel){ orgSel=null; if(orgView==='graph'){ graphHL() } else renderThread(); renderPanel(); return }
 $('#app').classList.remove('drawer');
 if(panelSub){ panelSub=null; renderPanel() } else if(!isWide()) closePanel();
};
document.addEventListener('keydown',onDocKeydown);
let lastSize=''; addEventListener('resize',()=>{ closeMenu(); syncBrandHeaderOverflow(); if(view==='org'&&orgView==='graph'){ clearTimeout(GR.rt); GR.rt=setTimeout(()=>{ const el=$('#ograph'); if(!el) return; if((el.clientWidth<520)!==GR.vert) graphMount(); else if(!GR.vert){ GR.w=el.clientWidth; GR.h=el.clientHeight; graphFit() } },160) } const s=isSmall()?'s':isWide()?'w':'m'; if(s!==lastSize){ lastSize=s; renderList(); renderPanel(); syncPanelBtn(); } });
const brandElForRo=$('.brand');
const brandHeaderRO=(typeof ResizeObserver==='function'&&brandElForRo)?(()=>{ const ro=new ResizeObserver(()=>syncBrandHeaderOverflow()); ro.observe(brandElForRo); return ro; })():null;

/* ================= 启动 ================= */
if(ctx.fixture){
THREADS.g1=[]; ['stamp','a','b','c','d'].forEach(()=>{});
push('g1',{stamp:'今天 9:30'});
push('g1',{who:'mimi',text:'今天 3 包：R6 在验收，V2 在跑，vpn/MODEL 卡住了，要你定一下。',t:'9:29'});
push('g1',{who:'c0',text:'@Sol R6 修复收到。@验收 接着跑 R6 的只读验收，过了我来合。',t:'9:30'});
push('g1',{handoff:1,from:'w1',to:'w2',text:'R6 的改动在 fix/R6 分支，3 个文件，测试 41 条通过。验收清单在 report.md。',t:'9:31'});
push('g1',{who:'w2',text:'收到，正在跑。',t:'9:32'});
push('g1',{guard:1,title:'「谷时刷 B 站」跑了 22 次，你 3 天没看结果了'});
LOGS.mimi=[['09:12','转给维修：看代理出口为什么慢'],['昨天','转给财务：对 10 月订阅费'],['昨天','转给调研：拆解 Grok Bot']];
push('mimi',{stamp:'今天 8:02'});
push('mimi',{who:'mimi',text:'周一要交的作业还差参考文献。导师问下周三的会，我拟了回复：\n“老师好，下周三上午 10 点我可以，地点照旧。”',t:'8:02',ask:{title:'导师的周三会议，回复发吗',no:'先不发',yes:'发送',doneYes:'已用学校邮箱发给导师',doneNo:'没发，草稿留着'}});
push('mimi',{who:'mimi',text:'昨晚刷到一条跟你的记忆方案很像：',links:['f1'],t:'8:03'});
push('mimi',{who:'mimi',text:'回复里现在可以带能点的界面了，想试试就点一个：',t:'8:04',ui:guNew(GU_HINT,true)});
}
const onGuSliderInput=e=>{ const s=e.target?.closest?.('[data-gu-slider]'); if(!s) return; if(!thread.contains(s)&&!document.getElementById('desktop-genui-modal')?.contains(s)) return; if(ctx.routeSync('gu:slider',{value:+s.value,element:s,event:e,dataset:{...s.dataset}})) return; const m=guMsg(s.dataset.mid); if(!m) return; m.ui.S[s.dataset.name]=+s.value; guPaint(m) };
document.addEventListener('input',onGuSliderInput);
addEventListener('message',e=>{ if(!e.data||e.data.gu!=='h') return; const f=[...thread.querySelectorAll('iframe.gu-app')].find(x=>x.contentWindow===e.source); if(!f) return; const h=Math.min(640,Math.max(48,Math.ceil(+e.data.h)||0)); const mid=f.closest('[data-gu]').dataset.gu; GU_H[mid+f.dataset.k]=h; f.style.height=h+'px' });

const originalRenderers={renderList,renderHead,renderThread,renderPanel};
if(!ctx.fixture){
 [TASKS,ROUTINES,RUNS,POOLS,PKGS,FLAGS,WORKERS,SIDES,FEED,TRACK,GOALS,MEMORY,SEATS,CALLS,PROPOSALS].forEach(a=>a.splice(0));
 [SPARK,LOGS,ARTS,THREADS].forEach(o=>Object.keys(o).forEach(k=>delete o[k]));
 BOTS.forEach(b=>{ LOGS[b.id]=[] });
 // These are static control definitions, not sample domain records.
 CONNECT.forEach(row=>{ row.on=false }); PREFS.forEach(row=>{ row.on=false });
 BOTS.forEach(b=>{ b.act='尚未连接'; b.t=''; b.st='rest'; b.model=''; b.face='idle' });
 GROUPS.forEach(g=>{ g.act='尚未连接'; g.t=''; g.members=[] });
 const originalHead=renderHead;
 renderHead=function(){ if(view==='org'){ $('#ident').innerHTML=`<span class="t"><b>${L('组织','Organization')}</b><small>${L('尚未连接','Not connected')}</small></span>`; return } originalHead(); if(isMimiView()){ const sm=$('#ident small'); if(sm) sm.innerHTML=L('尚未连接','Not connected'); } };
 renderThread=function(){
  $('#app').classList.toggle('org-mode',view==='org');
  $('#app').classList.toggle('library-mode',view==='a2');
  const projection={view,element:thread,handled:false};
  ctx.emit('shell:before-render-thread',projection);
  if(projection.handled){ctx.emit('shell:render-thread',projection);return;}
  unloadNativeMessages();
  thread.innerHTML=view==='org'?`<div class="org-tabs"><button data-act="orgmode" data-id="formal">正式组织</button><button data-act="orgmode" data-id="actual">实际协作</button></div><p class="ro">组织数据尚未连接</p>`:(view==='a2'?libraryEmptyHTML():(view==='mimi'?`<div class="hero" data-desktop-minimal-hero="true">${heroGreeting('秘秘')}</div>`:`<div class="hero" data-desktop-minimal-hero="true">${heroGreeting(bot(view)?.name||'工坊')}</div>`));
  ctx.emit('shell:render-thread',{view,element:thread});
  decorateExpandableGenUI();
  syncHelperModeBarVisibility();
  applyCalm();
 };
 renderPanel=function(){
  // Render the original native views from the real owner-populated models.
  // Runtime emits post-render decorators after all owner wrappers complete.
  originalRenderers.renderPanel();
  ctx.emit('shell:render-panel',{view,panelSub,element:$('#p-body')});
 };
}

lastSize=isSmall()?'s':isWide()?'w':'m';
try{ if(localStorage.getItem('no-roster')) $('#app').classList.add('no-roster') }catch(e){}
observeTaskTransitions(TASKS);
applyCalm();
renderList(); renderHead(); renderPools(); renderThread(); renderPanel();
function setLayout(k,on){ $('#app').classList.toggle(k,on); try{ localStorage.setItem(k,on?'1':'') }catch(e){} syncPanelBtn(); scheduleSyncShellState() }
function syncPanelBtn(){
 const b=$('#pbtn'); if(!b) return;
 const en=document.documentElement.lang.toLowerCase().startsWith('en');
 const small=isSmall();
 const useEl=b.querySelector?.('svg use');
 if(useEl) useEl.setAttribute('href',small?'#i-dots':'#i-sidebar-right');
 if(small){
  b.setAttribute('aria-haspopup','menu');
  b.setAttribute('aria-expanded',String(owner===b&&menu.classList.contains('open')));
  b.setAttribute('aria-label',en?'More actions':'更多操作');
  b.setAttribute('title',en?'More actions':'更多操作');
  b.removeAttribute('aria-pressed');
  return;
 }
 b.removeAttribute('aria-haspopup');
 b.removeAttribute('aria-expanded');
 const A=$('#app').classList;
 const on=isWide()?(!A.contains('no-panel')&&!A.contains('calm')):A.contains('today-open');
 b.setAttribute('aria-pressed',on);
 b.setAttribute('aria-label',on?(en?'Collapse details':'收起右侧详情'):(en?'Expand details':'展开右侧详情'));
 b.setAttribute('title',en?'Details':'右侧详情');
}
syncPanelBtn();
const onViewportResize=()=>{
 const nextSize=isSmall()?'s':isWide()?'w':'m';
 applyCalm();
 if(nextSize!==lastSize){ lastSize=nextSize; renderList(); renderHead(); }
};
addEventListener('resize',onViewportResize);
let getBlockState=()=>null, flushPendingControlState=async()=>({flushed:false});

/* ================= MACD09: 原生桥接调度与实时状态同步 ================= */
function buildShellStateSnapshot(){
 const todo=decisions();
 const running=TASKS.filter(t=>typeof t.at==='number'?t.at<5:!['ACCEPTED','CANCELLED'].includes(t.state)).length;
 const allTalkItems=[
  ...SIDES.map(x=>({id:x.id,name:x.name,t:x.t||'',act:x.act||'',unread:!!x.unread})),
  ...GROUPS.filter(g=>g.id!=='g1').map(g=>({id:g.id,name:g.name,t:g.t||'',act:g.act||'',unread:!!g.unread}))
 ];
 const talkMap=new Map(allTalkItems.map(item=>[item.id,item]));
 const pinnedIds=loadPinnedIds().filter(id=>talkMap.has(id));
 const pinnedSet=new Set(pinnedIds);
 const pendingCap=document.querySelectorAll('.cap-badge:not([hidden])').length;
 const appEl=$('#app');
 return {
  activeNav:view==='c0'?'workshop':view==='a2'?'library':isMimiView()?'mimi':view,
  active_view:view,
  panel_sub:panelSub,
  backstage_visible:Boolean(appEl&&!appEl.classList.contains('no-panel')&&!appEl.classList.contains('calm')),
  nav_counts:{mimi:todo.length,workshop:running,library:0,capabilities:pendingCap},
  pinned:pinnedIds.map(id=>talkMap.get(id)),
  recent:allTalkItems.filter(x=>!pinnedSet.has(x.id)),
  tasks:TASKS.map(t=>{const s=taskStatusSnapshot(t);return {id:t.id,name:t.name||t.id,owner:s.owner,status:s.label,kind:s.kind,at:s.at,time:s.time,hold:Boolean(t.hold||t.admission_held),stuck:Boolean(t.stuck),hold_reason:String(t.hold_reason||''),attempt_id:String(t.attempt_id||''),state:String(t.state||'')};}),
  agents:buildSidebarAgentEntries().map(item=>({
   id:item.id,
   name:item.name,
   sub:item.sub,
   row_act:item.rowAct,
   worker_id:item.workerId||null,
   current:Boolean(item.current),
   state:item.wanziSpec?.state||'idle',
   palette:item.wanziSpec?.palette||'cream'
  })),
  appearance:{
   theme:document.documentElement.dataset.theme||'',
   theme_mode:document.documentElement.dataset.themeMode||'system',
   color_theme:document.documentElement.dataset.colorTheme||'mist-blue',
   presentation_mode:document.documentElement.dataset.presentationMode||'normal',
   lang:document.documentElement.lang||'zh-CN'
  },
  user_display_name:$('.mebtn .who b')?.textContent?.trim()||ctx.auth?.profile?.display_name||'',
  unread_backstage_notifications:backstageUnreadNotifications.filter(n=>n.unread).length
 };
}
function scheduleSyncShellState(){
 const host=document.defaultView?.__mimiHost||globalThis.__mimiHost;
 if(typeof host?.syncShellState!=='function') return;
 clearTimeout(syncShellTimer);
 syncShellTimer=setTimeout(()=>{
  syncShellTimer=0;
  try{ host.syncShellState(buildShellStateSnapshot()); }catch{}
 },40);
}
function applyNativeAppearance(payload={}){
 const docEl=document.documentElement;
 if(!docEl?.dataset) return false;
 const mq=document.defaultView?.matchMedia?.('(prefers-color-scheme: dark)');
 if(payload.themeMode!==undefined||payload.theme!==undefined){
  const raw=payload.themeMode??payload.theme;
  const mode=raw==='dark'?'dark':raw==='system'?'system':'light';
  docEl.dataset.themeMode=mode;
  const effDark=mode==='dark'||(mode==='system'&&Boolean(mq?.matches));
  docEl.dataset.theme=effDark?'dark':'';
  const ico=$('#theme-ico'); if(ico) ico.setAttribute('href',effDark?'#i-sun':'#i-moon');
  const meta=document.querySelector('meta[name="theme-color"]');
  if(meta) meta.setAttribute('content',effDark?'#000000':'#F2F3F7');
 }
 if(payload.colorTheme==='mist-blue'||payload.colorTheme==='quiet-violet'){
  docEl.dataset.colorTheme=payload.colorTheme;
 }
 if(payload.presentationMode==='normal'||payload.presentationMode==='performance'){
  docEl.dataset.presentationMode=payload.presentationMode;
 }
 if(typeof payload.reduceTransparency==='boolean'){
  docEl.dataset.reduceTransparency=String(payload.reduceTransparency);
 }
 if(typeof payload.increaseContrast==='boolean'){
  docEl.dataset.increaseContrast=String(payload.increaseContrast);
 }
 try{
  const storage=document.defaultView?.localStorage||globalThis.localStorage;
  if(storage){
   const cur=JSON.parse(storage.getItem('ui26.preferences.display.v1')||'{}')||{};
   cur.theme=docEl.dataset.themeMode==='system'?'system':(docEl.dataset.theme==='dark'?'dark':'');
   cur.colorTheme=docEl.dataset.colorTheme||'mist-blue';
   cur.presentationMode=docEl.dataset.presentationMode||'normal';
   storage.setItem('ui26.preferences.display.v1',JSON.stringify(cur));
  }
 }catch{}
 ctx.emit?.('shell:theme',{theme:docEl.dataset.theme,themeMode:docEl.dataset.themeMode,colorTheme:docEl.dataset.colorTheme,presentationMode:docEl.dataset.presentationMode});
 scheduleSyncShellState();
 return true;
}
function openNativePanelOverlay(sub){
 closeOtherOverlays('settings');
 if(panelSub!=='settings'&&panelSub!=='memory'){
  savedBackstageBeforeOverlay={
   noPanel:Boolean($('#app')?.classList?.contains('no-panel')),
   manual:manualBackstageByView.has(view)?manualBackstageByView.get(view):null,
   mimiOpen,
   prevSub:panelSub||null,
  };
 }
 panelSub=sub;
 manualBackstageByView.set(view,'expanded');
 renderPanel();
 showPanelWide();
 $('#app')?.classList?.remove('drawer');
}
function nativeDispatch(action,payload={}){
 (globalThis.__mimiDispatches=globalThis.__mimiDispatches||[]).push({action,payload});
 switch(action){
  case 'open_account': {
   openNativePanelOverlay('settings');
   return true;
  }
  case 'select_chat': {
   const chatId=String(payload?.id||payload?.chat_id||payload?.view||'').trim();
   if(!chatId) return false;
   go(chatId);
   return true;
  }
  case 'worker_open': {
   const workerId=String(payload?.id||payload?.worker_id||'').trim();
   if(!workerId) return false;
   if(!isSmall()){ openWorkerDetailFloating(workerId); $('#app')?.classList?.remove('drawer'); return true; }
   panelSub='wk:'+workerId; manualBackstageByView.set(view,'expanded'); renderPanel(); showPanelWide(); renderList(); $('#app')?.classList?.remove('drawer');
   return true;
  }
  case 'navigate': {
   const target=String(payload?.view||payload?.id||payload?.nav||'').trim();
   if(!target) return false;
   if(target==='capabilities'){
    const btn=document.querySelector('[data-open-capabilities]');
    if(btn){ btn.click?.(); return true; }
    const center=document.defaultView?.ui26CapabilityCenter||globalThis.ui26CapabilityCenter;
    if(typeof center?.open==='function'){ center.open(payload); return true; }
    document.dispatchEvent(new CustomEvent('mimi:open-capabilities',{detail:payload}));
    return true;
   }
   if(target==='workshop'){ go('c0'); return true; }
   if(target==='library'){ go('a2'); return true; }
   if(target==='discover'){ go('a1'); return true; }
   if(target==='today'){ handleAction({target:Object.assign(document.createElement('button'),{dataset:{act:'nav-today'}})}); return true; }
   if(target==='tasks'){
    if(!ctx.fixture) void ctx.route('nav-today',{});
    go('mimi'); panelSub=null; mimiOpen=true;
    manualBackstageByView.set(view,'expanded');
    renderPanel(); showPanelWide(); renderList();
    const trackTarget=$('#panel [data-mimi-tasks], #panel [data-act="track"], #panel .t-body');
    trackTarget?.scrollIntoView?.({behavior:scrollMotion(),block:'nearest'});
    return true;
   }
   if(target==='search'){ return nativeDispatch('search',payload); }
   if(target==='migration'){
    openNativePanelOverlay('settings');
    ctx.emit?.('personalization:open-migration',{expandMigration:true,entrySource:'native_menu'});
    return true;
   }
   if(target==='collect_link'){
    const btn=document.createElement('button');
    btn.dataset.act='attachment-link';
    const linkValue=payload?.url??payload?.value;
    if(linkValue!=null) btn.dataset.v=String(linkValue);
    void handleAction({target:btn,preventDefault(){}});
    return true;
   }
   if(target==='agent_creator'){
    document.dispatchEvent(new CustomEvent('mimi:open-agent-creator'));
    ctx.emit?.('mimi:open-agent-creator',payload);
    return true;
   }
   if(target==='settings'||target==='memory'){
    openNativePanelOverlay(target);
    return true;
   }
   go(target); return true;
  }
  case 'set_appearance': return applyNativeAppearance(payload);
  case 'toggle_sidebar': {
   handleAction({target:Object.assign(document.createElement('button'),{dataset:{act:'roster-toggle'}})});
   return true;
  }
  case 'toggle_backstage': {
   if(payload?.auto===true){ manualBackstageByView.delete(view); mimiOpen=false; applyCalm(); renderList(); return true; }
   if(typeof payload?.open==='boolean'){
    manualBackstageByView.set(view,payload.open?'expanded':'collapsed');
    if(payload.open){
     if(isMimiView()&&!hasActiveBackstageTasks()) mimiOpen=true;
     renderPanel(); if(isWide()) setLayout('no-panel',false); else openPanel();
    }else{
     mimiOpen=false; if(isWide()) setLayout('no-panel',true); else closePanel();
    }
    applyCalm(); renderList(); return true;
   }
   handleAction({target:Object.assign(document.createElement('button'),{dataset:{act:'panel'}})});
   return true;
  }
  case 'toggle_preview':
  case 'toggle_browser':
  case 'toggle_browser_viewport': {
   ctx.emit?.('browser:toggle', payload && typeof payload === 'object' ? payload : {});
   return true;
  }
  case 'workshop_refresh': {
   ctx.emit?.('workshop:changed', payload && typeof payload === 'object' ? payload : {});
   return true;
  }
  case 'task_hold': return nativeDispatch('task_action', { ...payload, action: 'hold' });
  case 'task_resume': return nativeDispatch('task_action', { ...payload, action: 'resume' });
  case 'task_redo': return nativeDispatch('task_action', { ...payload, action: 'redo' });
  case 'task_stop': return nativeDispatch('task_action', { ...payload, action: 'stop' });
  case 'task_detail': return nativeDispatch('task_action', { ...payload, action: 'detail' });
  case 'task_action': {
   const op=String(payload?.action||payload?.op||'detail');
   const id=String(payload?.id||payload?.task_id||'');
   if(!id) return false;
   if(op==='detail'||op==='tdetail'){
    const trigger=document.querySelector(`.lane[data-task-id="${id}"]`)||null;
    if(!isSmall()){ openTaskDetailFloating(id,trigger); return true; }
    panelSub='tk:'+id; renderPanel(); openPanel(); return true;
   }
   if(op==='hold'||op==='wstop'||op==='workshop:resume'||op==='resume'){
    const btn=document.createElement('button');
    btn.dataset.act=op==='resume'?'workshop:resume':(op==='stop'?'wstop':op); btn.dataset.id=id;
    if(payload?.attempt_id) btn.dataset.attemptId=String(payload.attempt_id);
    void handleAction({target:btn});
    return true;
   }
   if(op==='stop'){
    const btn=document.createElement('button');
    btn.dataset.act='wstop'; btn.dataset.id=id;
    if(payload?.attempt_id) btn.dataset.attemptId=String(payload.attempt_id);
    void handleAction({target:btn});
    return true;
   }
   const btn=document.createElement('button');
   btn.dataset.act='task'; btn.dataset.id=id; btn.dataset.v=op;
   void handleAction({target:btn});
   return true;
  }
  case 'service_picker': {
   if(typeof ctx.ui?.openServicePicker==='function'){ ctx.ui.openServicePicker(); return true; }
   const btn=document.querySelector('[data-open-service-picker]');
   if(btn){ btn.click?.(); return true; }
   ctx.emit?.('onboarding:open',payload);
   return true;
  }
  case 'genui_expand': {
   if(payload?.collapse){ return collapseExpandedGenui(); }
   const midKey=payload?.mid??payload?.message_id;
   const targetEl=payload?.element||(midKey?thread.querySelector(`[data-gu="${midKey}"], [data-mid="${midKey}"]`):null)||[...thread.querySelectorAll('.bub')].map(b=>findComplexGenuiTarget(b)).find(Boolean)||null;
   const bub=targetEl?.closest?.('.bub')||thread.querySelector('.bub');
   const trigger=bub?.querySelector?.('[data-act="genui-expand"]')||null;
   return expandGenuiNode(targetEl,trigger);
  }
  case 'new_chat': {
   if(!ctx.fixture&&typeof ctx.route==='function'){
    void ctx.route('chat:new',payload).then(handled=>{
     if(!handled){ go('mimi'); input?.focus?.(); }
    });
    return true;
   }
   const s={id:'s'+Date.now(),name:(payload?.name||'').trim()||'新对话 '+(SIDES.length+1),act:'刚建好',t:nowT()};
   SIDES.push(s); go(s.id); input?.focus?.(); return true;
  }
  case 'search': {
   const f=$('#find'), fin=$('#find-in');
   if(f&&payload?.open!==false) f.classList.add('on');
   if(fin&&payload?.query!==undefined){ fin.value=String(payload.query); q=fin.value.trim(); renderList(); }
   else if(payload?.query!==undefined){ q=String(payload.query).trim(); renderList(); }
   if(payload?.focus!==false) fin?.focus?.();
   return true;
  }
  default: return false;
 }
}
const prevNativeDispatch=globalThis.__mimiNativeDispatch;
globalThis.__mimiNativeDispatch=nativeDispatch;
if(document.defaultView&&document.defaultView!==globalThis){
 document.defaultView.__mimiNativeDispatch=nativeDispatch;
}
scheduleSyncShellState();

const getters={conductor:()=>conductor,
openMapPanel:()=>openMapPanel,
MAP_PANELS:()=>MAP_PANELS,
crew:()=>crew,
setMood:()=>setMood,
ring:()=>ring,
todayHTML:()=>todayHTML,
mimiPanel:()=>mimiPanel,
settingsPanel:()=>settingsPanel,
applyCalm:()=>applyCalm,
showPanelWide:()=>showPanelWide,
renderAttach:()=>renderAttach,
startRec:()=>startRec,
stopRec:()=>stopRec,
seatMark:()=>seatMark,
youSvg:()=>youSvg,
tempsOf:()=>tempsOf,
orgPos:()=>orgPos,
formalEdges:()=>formalEdges,
orgChart:()=>orgChart,
orgList:()=>orgList,
treeLayout:()=>treeLayout,
horzLayout:()=>horzLayout,
vertLayout:()=>vertLayout,
finishLayout:()=>finishLayout,
edgeGeom:()=>edgeGeom,
edgePath:()=>edgePath,
edgeSamples:()=>edgeSamples,
sampleAt:()=>sampleAt,
nodeMark:()=>nodeMark,
graphHTML:()=>graphHTML,
graphMount:()=>graphMount,
flowStart:()=>flowStart,
graphTip:()=>graphTip,
vertK:()=>vertK,
graphFit:()=>graphFit,
zoomAt:()=>zoomAt,
graphPaint:()=>graphPaint,
graphHL:()=>graphHL,
orgOverview:()=>orgOverview,
propsHTML:()=>propsHTML,
calledN:()=>calledN,
offCalls:()=>offCalls,
orow:()=>orow,
orgHTML:()=>orgHTML,
seatDetail:()=>seatDetail,
faceOf:()=>faceOf,
stackOf:()=>stackOf,
needYou:()=>needYou,
decisions:()=>decisions,
renderList:()=>renderList,
renderHead:()=>renderHead,
renderPools:()=>renderPools,
guEval:()=>guEval,
guTagEnd:()=>guTagEnd,
guAttrs:()=>guAttrs,
guParse:()=>guParse,
guCheck:()=>guCheck,
guInit:()=>guInit,
guScope:()=>guScope,
guX:()=>guX,
guR:()=>guR,
guDoc:()=>guDoc,
guBuild:()=>guBuild,
guHTML:()=>guHTML,
guPlain:()=>guPlain,
guPlainText:()=>guPlainText,
guMorph:()=>guMorph,
guPaint:()=>guPaint,
guSrcHTML:()=>guSrcHTML,
guStream:()=>guStream,
push:()=>push,
whoLine:()=>whoLine,
renderThread:()=>renderThread,
patchMessage:()=>patchMessage,
getBlockState:()=>getBlockState,
flushPendingControlState:()=>flushPendingControlState,
reconcileThreadMessages:()=>reconcileThreadMessages,
releaseMessage:()=>releaseMessage,
chainHTML:()=>chainHTML,
stageIco:()=>stageIco,
tasksHTML:()=>tasksHTML,
taskSummary:()=>taskSummary,
taskDetail:()=>taskDetail,
taskHTML:()=>taskHTML,
routinesHTML:()=>routinesHTML,
runsHTML:()=>runsHTML,
poolsHTML:()=>poolsHTML,
renderPanel:()=>renderPanel,
openPanel:()=>openPanel,
closePanel:()=>closePanel,
logTo:()=>logTo,
advance:()=>advance,
reply:()=>reply,
send:()=>send,
grow:()=>grow,
toast:()=>toast,
openMenu:()=>openMenu,
closeMenu:()=>closeMenu,
go:()=>go,
setLayout:()=>setLayout,
syncPanelBtn:()=>syncPanelBtn,
BOTS:()=>BOTS,
GROUPS:()=>GROUPS,
TASKS:()=>TASKS,
ROUTINES:()=>ROUTINES,
RUNS:()=>RUNS,
SPARK:()=>SPARK,
LOGS:()=>LOGS,
ARTS:()=>ARTS,
POOLS:()=>POOLS,
PKGS:()=>PKGS,
FLAGS:()=>FLAGS,
WORKERS:()=>WORKERS,
SIDES:()=>SIDES,
FEED:()=>FEED,
TRACK:()=>TRACK,
GOALS:()=>GOALS,
CONNECT:()=>CONNECT,
PREFS:()=>PREFS,
MEMORY:()=>MEMORY,
FONTS:()=>FONTS,
SEATS:()=>SEATS,
CALLS:()=>CALLS,
PROPOSALS:()=>PROPOSALS,
GU_CAT:()=>GU_CAT,
GU_R:()=>GU_R,
GU_H:()=>GU_H,
GU_EX:()=>GU_EX,
GU_HINT:()=>GU_HINT,
GR:()=>GR,
LAYERS:()=>LAYERS,
bot:()=>bot,
grp:()=>grp,
seat:()=>seat,
side:()=>side,
isSide:()=>isSide,
isMimiView:()=>isMimiView,
isMimiVmOnlyRightRail:()=>isMimiVmOnlyRightRail,
dango:()=>dango,
ic:()=>ic,
esc:()=>esc,
guNew:()=>guNew,
guMsg:()=>guMsg,
guBlock:()=>guBlock,
guPick:()=>guPick,
input:()=>input,
thread:()=>thread,
scroller:()=>scroller,
threadScroll:()=>threadScroll,
ST:()=>ST,
MOOD:()=>MOOD,
THREADS:()=>THREADS,
view:()=>view,
panelSub:()=>panelSub,
panelPrev:()=>panelPrev,
manageMembers:()=>manageMembers,
mood:()=>mood,
mimiOpen:()=>mimiOpen,
attached:()=>attached,
rated:()=>rated,
FONT:()=>FONT,
showAllTrack:()=>showAllTrack,
showAllGoals:()=>showAllGoals,
orgMode:()=>orgMode,
orgView:()=>orgView,
orgSel:()=>orgSel,
orgCollab:()=>orgCollab,
wFilter:()=>wFilter,
wq:()=>wq,
q:()=>q,
busy:()=>busy,
openPkg:()=>openPkg,
openFlag:()=>openFlag,
mid:()=>mid,
helperMode:()=>helperMode,
helperModeMenuHTML:()=>helperModeMenuHTML,
setHelperMode:()=>setHelperMode,
nativeDispatch:()=>nativeDispatch,
emitBackstageNotification:()=>emitBackstageNotification,
backstageUnreadNotifications:()=>backstageUnreadNotifications,
decorateExpandableGenUI:()=>decorateExpandableGenUI,
collapseExpandedGenui:()=>collapseExpandedGenui,
closeTaskDetailModal:()=>closeTaskDetailModal,
draftsByView:()=>draftsByView,
scrollByView:()=>scrollByView,
FIRST_RELEASE_ASR_DEFERRED:()=>FIRST_RELEASE_ASR_DEFERRED,
buildAddMenuHTML:()=>buildAddMenuHTML,
syncBrandHeaderOverflow:()=>syncBrandHeaderOverflow};
const setters={conductor:v=>conductor=v,
crew:v=>crew=v,
setMood:v=>setMood=v,
ring:v=>ring=v,
todayHTML:v=>todayHTML=v,
mimiPanel:v=>mimiPanel=v,
settingsPanel:v=>settingsPanel=v,
applyCalm:v=>applyCalm=v,
showPanelWide:v=>showPanelWide=v,
renderAttach:v=>renderAttach=v,
startRec:v=>startRec=v,
stopRec:v=>stopRec=v,
seatMark:v=>seatMark=v,
youSvg:v=>youSvg=v,
tempsOf:v=>tempsOf=v,
orgPos:v=>orgPos=v,
formalEdges:v=>formalEdges=v,
orgChart:v=>orgChart=v,
orgList:v=>orgList=v,
treeLayout:v=>treeLayout=v,
horzLayout:v=>horzLayout=v,
vertLayout:v=>vertLayout=v,
finishLayout:v=>finishLayout=v,
edgeGeom:v=>edgeGeom=v,
edgePath:v=>edgePath=v,
edgeSamples:v=>edgeSamples=v,
sampleAt:v=>sampleAt=v,
nodeMark:v=>nodeMark=v,
graphHTML:v=>graphHTML=v,
graphMount:v=>graphMount=v,
flowStart:v=>flowStart=v,
graphTip:v=>graphTip=v,
vertK:v=>vertK=v,
graphFit:v=>graphFit=v,
zoomAt:v=>zoomAt=v,
graphPaint:v=>graphPaint=v,
graphHL:v=>graphHL=v,
orgOverview:v=>orgOverview=v,
propsHTML:v=>propsHTML=v,
calledN:v=>calledN=v,
offCalls:v=>offCalls=v,
orow:v=>orow=v,
orgHTML:v=>orgHTML=v,
seatDetail:v=>seatDetail=v,
faceOf:v=>faceOf=v,
stackOf:v=>stackOf=v,
needYou:v=>needYou=v,
decisions:v=>decisions=v,
renderList:v=>renderList=v,
renderHead:v=>renderHead=v,
renderPools:v=>renderPools=v,
guEval:v=>guEval=v,
guTagEnd:v=>guTagEnd=v,
guAttrs:v=>guAttrs=v,
guParse:v=>guParse=v,
guCheck:v=>guCheck=v,
guInit:v=>guInit=v,
guScope:v=>guScope=v,
guX:v=>guX=v,
guR:v=>guR=v,
guDoc:v=>guDoc=v,
guBuild:v=>guBuild=v,
guHTML:v=>guHTML=v,
guPlain:v=>guPlain=v,
guPlainText:v=>guPlainText=v,
guMorph:v=>guMorph=v,
guPaint:v=>guPaint=v,
guSrcHTML:v=>guSrcHTML=v,
guStream:v=>guStream=v,
push:v=>push=v,
whoLine:v=>whoLine=v,
renderThread:v=>renderThread=v,
patchMessage:v=>patchMessage=v,
releaseMessage:v=>releaseMessage=v,
chainHTML:v=>chainHTML=v,
stageIco:v=>stageIco=v,
tasksHTML:v=>tasksHTML=v,
taskSummary:v=>taskSummary=v,
taskDetail:v=>taskDetail=v,
taskHTML:v=>taskHTML=v,
routinesHTML:v=>routinesHTML=v,
runsHTML:v=>runsHTML=v,
poolsHTML:v=>poolsHTML=v,
renderPanel:v=>renderPanel=v,
openPanel:v=>openPanel=v,
closePanel:v=>closePanel=v,
logTo:v=>logTo=v,
advance:v=>advance=v,
reply:v=>reply=v,
send:v=>send=v,
grow:v=>grow=v,
toast:v=>toast=v,
openMenu:v=>openMenu=v,
closeMenu:v=>closeMenu=v,
go:v=>go=v,
setLayout:v=>setLayout=v,
syncPanelBtn:v=>syncPanelBtn=v,
view:v=>view=v,
panelSub:v=>panelSub=v,
panelPrev:v=>panelPrev=v,
manageMembers:v=>manageMembers=v,
mood:v=>mood=v,
mimiOpen:v=>mimiOpen=v,
attached:v=>attached=v,
rated:v=>rated=v,
FONT:v=>FONT=v,
showAllTrack:v=>showAllTrack=v,
showAllGoals:v=>showAllGoals=v,
orgMode:v=>orgMode=v,
orgView:v=>orgView=v,
orgSel:v=>orgSel=v,
orgCollab:v=>orgCollab=v,
wFilter:v=>wFilter=v,
wq:v=>wq=v,
q:v=>q=v,
busy:v=>busy=v,
openPkg:v=>openPkg=v,
openFlag:v=>openFlag=v,
mid:v=>mid=v,
getBlockState:v=>getBlockState=v,
flushPendingControlState:v=>flushPendingControlState=v,
helperMode:v=>setHelperMode(v,{dispatch:false})};
return Object.freeze({dispose(){threadScroll.dispose();localeObserver.disconnect();brandHeaderRO?.disconnect?.();stopFlowMotion();stopLoopMotion();stopMascotMotion();offHelperModeChanged?.();offHelperSession?.();offHelperProjection?.();offAgentCreated?.();offModelChanged?.();offEnvSelected?.();offCapState?.();offOverlayClose?.();window?.removeEventListener?.('mimi:agent-created',onAgentCreated);helperModeBar?.remove?.();document.removeEventListener('mimi:language',languageChanged);document.removeEventListener('input',onGuSliderInput);document.removeEventListener('click',handleAction);document.removeEventListener('keydown',onDocKeydown);removeEventListener('resize',onViewportResize);clearTimeout(syncShellTimer);cancelAnimationFrame(bottomRaf);cancelAnimationFrame(flowRAF);collapseExpandedGenui();closeTaskDetailModal();document.getElementById('desktop-genui-modal')?.remove?.();document.getElementById('desktop-task-detail-modal')?.remove?.();document.querySelector('.backstage-float-toasts')?.remove?.();if(globalThis.__mimiNativeDispatch===nativeDispatch){if(prevNativeDispatch===undefined)delete globalThis.__mimiNativeDispatch;else globalThis.__mimiNativeDispatch=prevNativeDispatch;}if(document.defaultView&&document.defaultView.__mimiNativeDispatch===nativeDispatch){delete document.defaultView.__mimiNativeDispatch;}},action(name,payload={}){const element=payload.element||document.createElement('button'); if(!payload.element){Object.assign(element.dataset,payload.dataset||{}, {act:name}); if(payload.id!=null)element.dataset.id=payload.id;if(payload.value!=null)element.dataset.v=payload.value}return handleAction(payload.event||{target:element})},get(name){if(name.startsWith("original:")){const fn=originalRenderers[name.slice(9)];if(!fn) throw new Error("Unknown original renderer: "+name);return fn} if(!getters[name]) throw new Error("Unknown prototype port: "+name); return getters[name]()},set(name,value){const old=this.get(name); if(setters[name]) return setters[name](value); if(Array.isArray(old)&&Array.isArray(value)){old.splice(0,old.length,...value);if(name==='TASKS'){observeTaskTransitions(TASKS);applyCalm();scheduleSyncShellState();}return old} if(old&&typeof old==="object"&&value&&typeof value==="object"){Object.keys(old).forEach(k=>delete old[k]);Object.assign(old,value);return old} throw new Error("Read-only prototype port: "+name)},call(name,...args){const fn=this.get(name); if(typeof fn!=="function") throw new Error("Not callable: "+name); return fn(...args)}});

}
