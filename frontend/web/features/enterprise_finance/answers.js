import {exportRevision} from './exports.js';
import {translator, updateCopy} from '../../shared/i18n.js';
const copy = {
  revision:['当前版本','Current revision'], unknown:['未知','unknown'], question:['问题','Question'], ask:['提问','Ask'],
  source:['打开原文','Open source'], sourceUnavailable:['原文服务未配置','Source service is not configured'], export:['导出版本','Export revision'],
  exported:['导出','Export'], page:['页','page'], table:['表','table'], row:['行','row'], column:['列','column'],
  idle:['尚未提问','Not asked'], waiting:['处理中','Processing'], success:['已完成','Completed'], denial:['已拒绝','Denied'], failure:['失败','Failed'], conflict:['冲突','Conflict'], error:['错误','Error'], unverified:['未核验','Unverified'],
  'Invalid fixture response':['响应格式无效','Invalid response'], 'Unknown error':['未知错误','Unknown error'],
  'Question and current revision required':['需要问题和当前版本','Question and current revision required'],
  'Invalid answer or citations':['回答或引用无效','Invalid answer or citations'], 'An answer is required':['需要先获得回答','An answer is required']
};
const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// Provisional fixture port: ask({question, revision}) returns a C-F-style
// outcome envelope with payload {revision, answer, citations: FinancialCell[]}.
export function createAnswers(port, onChange = () => {}) {
  const state = {revision: null, answer: null, status: 'idle', message: '', exportResult: null};
  let pending = null, disposed = false, generation = 0;
  const update = patch => { if (!disposed) { Object.assign(state, patch); onChange({...state}); } };
  async function run(operation, initial = {}) {
    if (disposed || pending?.generation === generation) return;
    const token = generation, operationToken = {generation: token};
    pending = operationToken; update({status:'waiting', message:'', ...initial});
    try {
      const result = await operation();
      if (disposed || token !== generation) return;
      if (!result || !['success','denial','failure','unknown','conflict'].includes(result.outcome)) throw new Error('Invalid fixture response');
      if (result.outcome !== 'success') { update({status:result.outcome, message:result.reason || 'Unknown error'}); return; }
      update({status:'success', message:''});
    } catch (error) { if (token === generation) update({status:'error', message:error.message || String(error)}); }
    finally { if (pending === operationToken) pending = null; }
  }
  return {
    state,
    dispose() { disposed = true; generation++; },
    setRevision(revision) { if (disposed) return; generation++; update({revision, answer:null, exportResult:null, status:'idle', message:''}); },
    ask(question) { return run(async () => {
      if (!state.revision || !question.trim()) throw new Error('Question and current revision required');
      const revision = state.revision, token = generation;
      const result = await port.ask({question:question.trim(), revision});
      if (disposed || token !== generation) return result;
      if (result?.outcome === 'success') {
        const p = result.payload;
        if (p?.revision !== state.revision || typeof p.answer !== 'string' || !Array.isArray(p.citations) || !p.citations.every(c => c && c.revision === p.revision && typeof c.document_id === 'string' && ['page','table','row','column'].every(k => Number.isInteger(c[k]) && c[k] > 0) && typeof c.text === 'string' && c.verification_status === 'unverified')) throw new Error('Invalid answer or citations');
        update({answer:p, exportResult:null});
      }
      return result;
    }, {answer:null, exportResult:null}); },
    export(idempotencyKey) { return run(async () => {
      if (!state.answer) throw new Error('An answer is required');
      const token = generation; const result = await exportRevision(port, state.revision, idempotencyKey);
      if (disposed || token !== generation) return result;
      if (result?.outcome === 'success') update({exportResult:result.payload});
      return result;
    }); }
  };
}
export function answersHTML(state, doc) {
  const t=translator(copy,doc);
  const a = state.answer;
  return `<section class="finance-answers"><p>${t('revision')}: ${esc(state.revision || t('unknown'))}</p><p role="status">${esc(t(state.status))} ${esc(t(state.message))}</p><form data-finance-question><label>${t('question')} <input name="question" required></label><button ${state.status === 'waiting' ? 'disabled' : ''}>${t('ask')}</button></form>${a ? `<p>${esc(a.answer)}</p><ul>${a.citations.map((c,i) => `<li>${esc(c.document_id)} · ${esc(c.revision)} · ${t('page')} ${c.page} ${t('table')} ${c.table} ${t('row')} ${c.row} ${t('column')} ${c.column}: ${esc(c.text)} (${esc(t(c.verification_status))}) <button type="button" data-finance-source="${i}">${t('source')}</button></li>`).join('')}</ul><button data-finance-export ${state.status === 'waiting' ? 'disabled' : ''}>${t('export')}</button>` : ''}${state.exportResult ? `<p>${t('exported')}: ${esc(state.exportResult.export_id)} · ${t('revision')} ${esc(state.exportResult.revision)}</p>` : ''}</section>`;
}

// Host supplies a revision and stable key generator; no global mount is installed.
export function mountAnswers(root, port, {revision, newKey}) {
  let key;
  const doc=root.ownerDocument, t=translator(copy,doc);
  const paint = (state, inPlace=false) => { const html=answersHTML(state,doc); if(inPlace) updateCopy(root,html); else root.innerHTML=html; if (typeof port.openSource!=='function') for (const button of root.querySelectorAll('[data-finance-source]')) { button.disabled=true; button.title=t('sourceUnavailable'); } };
  const controller = createAnswers(port, state => paint(state));
  const onLanguage=()=>paint(controller.state,true);
  doc?.addEventListener?.('mimi:language',onLanguage);
  const onSubmit = event => {
    if (!event.target.matches('[data-finance-question]')) return;
    event.preventDefault(); key = undefined;
    controller.ask(new FormData(event.target).get('question') || '');
  };
  const onClick = event => {
    const source=event.target.closest('[data-finance-source]');
    if (source) { const cell=controller.state.answer?.citations[Number(source.dataset.financeSource)]; if (cell && typeof port.openSource==='function') void port.openSource(cell).catch(e=>{ const status=root.querySelector('[role="status"]'); if(status)status.textContent=e.message; }); return; }
    if (!event.target.closest('[data-finance-export]')) return;
    key ||= newKey(); controller.export(key);
  };
  root.addEventListener('submit', onSubmit); root.addEventListener('click', onClick);
  controller.setRevision(revision);
  const dispose = controller.dispose;
  controller.dispose = () => { doc?.removeEventListener?.('mimi:language',onLanguage); root.removeEventListener('submit', onSubmit); root.removeEventListener('click', onClick); dispose(); };
  return controller;
}
