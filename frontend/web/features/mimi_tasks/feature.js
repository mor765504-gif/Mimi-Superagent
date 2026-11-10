import {updateCopy} from '../../shared/i18n.js';
import {createTasks} from './client.js';
import {renderTracking, subtitle, text} from './view.js';
const mounted = new WeakMap();
const current = ctx => { const x=mounted.get(ctx); if (!x) throw new Error('Tasks feature is not mounted'); return x; };
const id = p => p.id ?? p.dataset?.id;

export async function mount(ctx) {
  const state = {expanded:false, detail:null, loaded:false, error:null, newWaiting:false, newTask:false, taskDraft:{}, waitingDraft:{}, drafts:{}, disposed:false};
  let painting = false, lastHTML = null, scheduled = false;
  const body = () => ctx.slots?.['p-body'] || ctx.root.querySelector('#p-body');
  const client = createTasks(ctx.http, {emit(name, detail) {
    if (state.disposed) return;
    if (name === 'tasks:model') {
      state.loaded=true;
      ctx.prototype.set('TRACK',detail.items.map(t=>({...t,sub:subtitle(t)})));
    }
    if(name==='tasks:error') state.unknown=detail.unknown;
    if(name==='domain:receipt') state.unknown=false;
    ctx.emit(name,detail);
    paint();
  }});
  function paint(copyOnly=false) {
    if (state.disposed || painting || !ctx.prototype.call('isMimiView')) return;
    const sub = ctx.prototype.get('panelSub');
    if (sub) return;
    const target=body();
    if (!target) return;
    painting=true;
    try {
      let section=target.querySelector('[data-mimi-tasks]');
      if (!section) {
        const label=[...target.querySelectorAll('.label')].find(e=>e.querySelector('span')?.textContent==='要盯着的');
        section=target.ownerDocument.createElement('section');
        section.setAttribute('data-mimi-tasks','');
        if (label) {
          // Replace only the task projection between existing native labels.
          let next=label.nextElementSibling;
          while (next && !next.classList.contains('label')) {
            const old=next; next=next.nextElementSibling; old.remove();
          }
          label.after(section);
        } else {
          // Normal host's unbound panel has no native today section yet.
          const ownLabel=target.ownerDocument.createElement('div');
          ownLabel.className='label'; ownLabel.innerHTML='<span>要盯着的</span>';
          target.append(ownLabel,section);
        }
        lastHTML=null;
      }
      const label=section.previousElementSibling?.querySelector('span');
      if (label && label.textContent !== text('要盯着的')) label.textContent=text('要盯着的');
      const html=renderTracking(client,state);
      if (html!==lastHTML) { if(copyOnly) { if(updateCopy(section,html)) lastHTML=html; } else { section.innerHTML=html; lastHTML=html; } }
    } finally { painting=false; }
  }
  async function refresh() {
    try { const result=await client.refresh(); state.error=null; paint(); return result; }
    catch(error) { state.error=error.message; paint(); throw error; }
  }
  async function act(itemId, operation='toggle', value) {
    state.error=null;
    try {
      const receipt=await client.act(itemId,operation,value);
      state.error=receipt.applied ? null : (receipt.reason || 'not_applied');
      ctx.ui.toast(text(state.error || '已保存并回读'));
      return receipt;
    } catch(error) { state.error=error.message; throw error; }
    finally { paint(); }
  }
  const submit=async event=>{
    const form=event.target.closest?.('form[data-tracking-form]');
    if (!form || !ctx.root.contains(form)) return;
    event.preventDefault(); event.stopPropagation();
    const operation=form.dataset.trackingForm, values=Object.fromEntries(new FormData(form));
    state.error=null;
    try {
      if (operation==='record_task') {
        state.taskDraft=values;
        // Capture the selected native chat; the server independently authorizes it.
        const captured=await ctx.dispatch('chat:draft-capture',{});
        const sid=captured?.session_id;
        if (typeof sid!=='string' || !sid.trim() || sid!==sid.trim() ||
            ctx.auth?.authenticated!==true || !Array.isArray(ctx.auth.allowed_sessions) ||
            !ctx.auth.allowed_sessions.includes(sid)) throw new Error('current_chat_unavailable');
        const receipt=await client.command(operation,{...values,session_id:sid},'new-task');
        if(receipt.applied || receipt.reason==='already_recorded') {state.newTask=false;state.taskDraft={};}
        else state.error=receipt.reason;
      } else if (operation==='record_waiting') {
        state.waitingDraft=values;
        const receipt=await client.command(operation,values,'new-waiting');
        if (receipt.applied || receipt.reason==='already_recorded') { state.newWaiting=false; state.waitingDraft={}; }
        else state.error=receipt.reason;
      } else {
        state.drafts[form.dataset.id+':'+operation]=values.value;
        await act(form.dataset.id,operation,operation==='update_task' ? {title:values.value} : values.value || null);
      }
    } catch(error) { state.error=error.message; ctx.ui.toast(text(error.message)); }
    finally { paint(); }
  };
  const input=event=>{
    const form=event.target.closest?.('form[data-tracking-form]');
    if (!form || !ctx.root.contains(form) || !event.target.name) return;
    if (form.dataset.trackingForm==='record_task') state.taskDraft[event.target.name]=event.target.value;
    else if (form.dataset.trackingForm==='record_waiting') state.waitingDraft[event.target.name]=event.target.value;
    else state.drafts[form.dataset.id+':'+form.dataset.trackingForm]=event.target.value;
  };
  // The observer composes after U03's today paint, without replacing another
  // owner's todayHTML/renderPanel function. It never observes other panels.
  const target=body();
  const observer=typeof MutationObserver==='undefined' || !target ? null : new MutationObserver(()=>{
    if (scheduled || state.disposed) return;
    scheduled=true; queueMicrotask(()=>{ scheduled=false; paint(); });
  });
  observer?.observe(target,{childList:true,subtree:true});
  ctx.root.addEventListener('submit',submit,true);
  ctx.root.addEventListener('input',input,true);
  const unsubs=['shell:render-panel','shell:view','tasks:changed','waiting:changed'].map(name=>ctx.on(name,()=>{
    if (name.endsWith(':changed')) void refresh().catch(error=>ctx.ui.toast(text(error.message)));
    else queueMicrotask(paint);
  }));
  const doc=ctx.root.ownerDocument;
  const onLanguage=()=>{ paint(true); };
  doc?.addEventListener?.('mimi:language',onLanguage);
  mounted.set(ctx,{client,state,refresh,act,paint});
  paint();
  await refresh().catch(error=>ctx.ui.toast(text(error.message)));
  return ()=>{ state.disposed=true; doc?.removeEventListener?.('mimi:language',onLanguage); observer?.disconnect(); unsubs.forEach(fn=>fn()); ctx.root.removeEventListener('submit',submit,true); ctx.root.removeEventListener('input',input,true); mounted.delete(ctx); };
}
export const actions={
  track:(p,ctx)=>id(p) ? current(ctx).act(id(p)) : current(ctx).refresh(),
  'more-track':(_,ctx)=>{const x=current(ctx);x.state.expanded=!x.state.expanded;ctx.prototype.set('showAllTrack',x.state.expanded);x.paint();},
  'track-details':(p,ctx)=>{const x=current(ctx);x.state.detail=x.state.detail===id(p)?null:id(p);x.paint();},
  'tracking-refresh':(_,ctx)=>current(ctx).refresh(),
  'tracking-confirm-read':async(p,ctx)=>{const x=current(ctx);await x.client.reconcile(id(p));x.state.error=null;x.state.unknown=false;x.paint();},
  'task-snooze':(p,ctx)=>current(ctx).act(id(p),'snooze',p.value),
  'task-reschedule':(p,ctx)=>current(ctx).act(id(p),'reschedule_task',p.value),
  'waiting-status':(p,ctx)=>current(ctx).act(id(p),'update_waiting',p.value ?? p.dataset?.status),
  'task-new':(_,ctx)=>{const x=current(ctx);x.state.newTask=!x.state.newTask;x.paint();},
  'waiting-new':(_,ctx)=>{const x=current(ctx);x.state.newWaiting=!x.state.newWaiting;x.paint();},
  'waiting-record':(p,ctx)=>current(ctx).client.command('record_waiting',p.args?.[0] || p.value,'new-waiting'),
};
export default {id:'mimi_tasks',mount,actions};
