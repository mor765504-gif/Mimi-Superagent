import {createAcceptanceActions} from './actions.js';
import {translator, updateCopy} from '../../shared/i18n.js';

const copy={missing:['未提供','Not provided'],accepted:['验收通过','Acceptance passed'],running:['正在执行只读验收','Read-only acceptance running'],notRequested:['尚未派验收','Acceptance not requested'],unknown:['验收状态未知','Acceptance status unknown'],rejected:['验收被拒绝','Acceptance rejected'],failed:['验收未通过 / 待确认','Acceptance failed / awaiting confirmation'],source:['来源','Source'],candidate:['候选','Candidate'],target:['目标','Target'],observed:['观察','Observed'],valid:['有效至','Valid until'],title:['派验收','Request acceptance'],waiting:['等待可信宿主回读','Awaiting trusted host readback'],resume:['查询 / 继续同一验收','Check / continue the same acceptance'],dispatch:['总控派验收','Dispatch acceptance'],refresh:['刷新验收结果','Refresh acceptance result'],input:['输入提交','Input commit'],combined:['组合提交','Combined commit'],targetCommit:['目标提交','Target commit'],request:['请求','Request'],run:['检查运行','Check run']};

const mounted = new WeakMap();
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const time = (n,t) => n == null ? t('missing') : new Date(n*1000).toLocaleString();
export function acceptanceHTML(view, id, doc) {
  const t=translator(copy,doc);
  const accepted = view?.accepted === true && view?.state === 'ACCEPTED';
  const label = t(accepted ? 'accepted' : view?.state === 'RUNNING' ? 'running' : view?.state === 'NOT_REQUESTED' ? 'notRequested' : view?.state === 'REJECTED' ? 'rejected' : view?.state === 'FAILED' ? 'failed' : 'unknown');
  const checks = (view?.evidence ?? []).map(e => `<li><b>${esc(e.command_ref)} · ${esc(e.outcome)}</b><p class="d-p">${t('source')} ${esc(e.producer)} · ${esc(e.environment_ref)}<br>${t('candidate')} ${esc(e.candidate_sha)}<br>${t('target')} ${esc(e.target_sha)}<br>${t('observed')} ${esc(time(e.observed_at,t))} · ${t('valid')} ${esc(time(e.valid_until,t))}<br>dependency ${esc(e.dependency_digest)} · fixture ${esc(e.fixture_digest)} · assertion ${esc(e.assertion_digest)}</p><div class="arts">${(e.output_refs ?? []).map(r => `<span class="artchip">${esc(r)}</span>`).join('')}</div></li>`).join('');
  return `<section data-workshop-accept="${esc(id)}" aria-live="polite" style="overflow-wrap:anywhere"><div class="d-h">${t('title')}</div><div class="d-title">${label}</div>${view?.reason ? `<p class="d-p" role="alert">${esc(view.reason)}</p>` : ''}<p class="d-meta">${esc(view?.source ?? t('waiting'))} · ${esc(view?.status ?? 'unknown')}</p><div class="three two tdec"><button class="primary" data-act="task" data-v="accept" data-id="${esc(id)}">${t(view?.request_key ? 'resume' : 'dispatch')}</button><button data-act="workshop_accept:refresh" data-id="${esc(id)}">${t('refresh')}</button></div><p class="d-p">attempt ${esc(view?.attempt_id)}<br>${t('input')} ${esc(view?.candidate_input_sha)}<br>${t('combined')} ${esc(view?.combined_sha)}<br>${t('targetCommit')} ${esc(view?.target_sha)}<br>${t('request')} ${esc(view?.request_key)} · ${t('run')} ${esc(view?.run_id)}</p>${(view?.checks ?? []).map(c => `<p class="ro">${esc(c.command_ref)} · ${esc((c.argv ?? []).join(' '))}</p>`).join('')}<ul>${checks}</ul></section>`;
}

export default {
  id:'workshop_accept',
  async mount(ctx) {
    const views = new Map();
    let disposed = false;
    const state = {views}; mounted.set(ctx,state);
    function render(detail) {
      if (disposed) return;
      const sub = detail?.panelSub ?? ctx.prototype.get('panelSub');
      const body = detail?.element ?? ctx.slots['p-body'];
      if (!body || !sub?.startsWith('tk:')) return;
      const id = sub.slice(3);
      let slot = [...body.querySelectorAll('[data-workshop-accept]')].find(e => e.dataset.workshopAccept === id);
      if (slot) slot.outerHTML = acceptanceHTML(views.get(id),id,body.ownerDocument);
      else body.insertAdjacentHTML('beforeend',acceptanceHTML(views.get(id),id,body.ownerDocument));
    }
    state.actions = createAcceptanceActions(ctx,(id,view) => {
      if (disposed) return;
      const previous = views.get(id);
      views.set(id,view); render();
      if (!previous || previous.request_key !== view.request_key || previous.state !== view.state
          || previous.accepted !== view.accepted || previous.status !== view.status) {
        ctx.emit('workshop:acceptance',{task_id:id,...view});
      }
    });
    const loading = new Set();
    const refreshPanel = detail => {
      render(detail);
      const sub = detail?.panelSub ?? ctx.prototype.get('panelSub');
      if (!sub?.startsWith('tk:') || loading.has(sub)) return;
      loading.add(sub);
      void state.actions.read(sub.slice(3)).catch(error => {
        if (!disposed) { views.set(sub.slice(3),{state:'UNKNOWN',accepted:false,reason:error.message}); render(); }
      }).finally(() => loading.delete(sub));
    };
    const off = ctx.on('shell:render-panel',refreshPanel);
    const doc=ctx.root?.ownerDocument || ctx.slots['p-body']?.ownerDocument;
    const onLanguage=()=>{const body=ctx.slots['p-body'];for(const slot of body?.querySelectorAll('[data-workshop-accept]') || []) { const template=doc.createElement('template');template.innerHTML=acceptanceHTML(views.get(slot.dataset.workshopAccept),slot.dataset.workshopAccept,doc);updateCopy(slot,template.content.firstElementChild.innerHTML); }};
    doc?.addEventListener?.('mimi:language',onLanguage);
    // The original fixture renderer predates shell events. Observe only native
    // panel replacements, ignoring our own section updates, without replacing
    // I0/U18's renderer or changing their state.
    const body = ctx.slots['p-body'];
    const observer = body && globalThis.MutationObserver ? new MutationObserver(records => {
      const external = records.some(r => r.target === body && [...r.addedNodes,...r.removedNodes]
        .some(n => n.nodeType !== 1 || !n.hasAttribute('data-workshop-accept')));
      if (external) refreshPanel();
    }) : null;
    observer?.observe(body,{childList:true});
    refreshPanel();
    return () => { disposed = true; doc?.removeEventListener?.('mimi:language',onLanguage); off(); observer?.disconnect(); mounted.delete(ctx); };
  },
  actions:{
    'task:accept':async (payload,ctx) => {
      const state = mounted.get(ctx);
      if (!state) throw new Error('验收模块尚未挂载');
      const result = await state.actions.run(payload);
      ctx.ui.toast(result.accepted && result.state === 'ACCEPTED' ? '验收通过 · 当前候选' : result.reason ?? '已回读当前验收状态');
      return result;
    },
    'workshop_accept:refresh':(payload,ctx) => mounted.get(ctx).actions.read(payload.id),
  },
};
