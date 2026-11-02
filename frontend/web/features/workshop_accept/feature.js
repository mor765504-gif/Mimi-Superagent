import {createAcceptanceActions} from './actions.js';

const mounted = new WeakMap();
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const time = n => n == null ? '未提供' : new Date(n*1000).toLocaleString();
export function acceptanceHTML(view, id) {
  const accepted = view?.accepted === true && view?.state === 'ACCEPTED';
  const label = accepted ? '验收通过' : view?.state === 'RUNNING' ? '正在执行只读验收' : view?.state === 'NOT_REQUESTED' ? '尚未派验收' : '验收未通过 / 待确认';
  const checks = (view?.evidence ?? []).map(e => `<li><b>${esc(e.command_ref)} · ${esc(e.outcome)}</b><p class="d-p">来源 ${esc(e.producer)} · ${esc(e.environment_ref)}<br>候选 ${esc(e.candidate_sha)}<br>目标 ${esc(e.target_sha)}<br>观察 ${esc(time(e.observed_at))} · 有效至 ${esc(time(e.valid_until))}<br>dependency ${esc(e.dependency_digest)} · fixture ${esc(e.fixture_digest)} · assertion ${esc(e.assertion_digest)}</p><div class="arts">${(e.output_refs ?? []).map(r => `<span class="artchip">${esc(r)}</span>`).join('')}</div></li>`).join('');
  return `<section data-workshop-accept="${esc(id)}" aria-live="polite" style="overflow-wrap:anywhere"><div class="d-h">派验收</div><div class="d-title">${label}</div>${view?.reason ? `<p class="d-p" role="alert">${esc(view.reason)}</p>` : ''}<p class="d-meta">${esc(view?.source ?? '等待可信宿主回读')} · ${esc(view?.status ?? 'unknown')}</p><div class="three two tdec"><button class="primary" data-act="task" data-v="accept" data-id="${esc(id)}">${view?.request_key ? '查询 / 继续同一验收' : '总控派验收'}</button><button data-act="workshop_accept:refresh" data-id="${esc(id)}">刷新验收结果</button></div><p class="d-p">attempt ${esc(view?.attempt_id)}<br>输入提交 ${esc(view?.candidate_input_sha)}<br>组合提交 ${esc(view?.combined_sha)}<br>目标提交 ${esc(view?.target_sha)}<br>请求 ${esc(view?.request_key)} · 检查运行 ${esc(view?.run_id)}</p>${(view?.checks ?? []).map(c => `<p class="ro">${esc(c.command_ref)} · ${esc((c.argv ?? []).join(' '))}</p>`).join('')}<ul>${checks}</ul></section>`;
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
      if (slot) slot.outerHTML = acceptanceHTML(views.get(id),id);
      else body.insertAdjacentHTML('beforeend',acceptanceHTML(views.get(id),id));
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
    return () => { disposed = true; off(); observer?.disconnect(); mounted.delete(ctx); };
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
