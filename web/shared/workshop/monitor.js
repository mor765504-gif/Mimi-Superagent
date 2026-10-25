import { escapeHTML as e, TERMINAL } from './workers.js';

export function overview(snapshot) {
  if (!snapshot) return null;
  const workers = snapshot.workers || [];
  return {running: workers.filter(w => w.state === 'RUNNING').length,
    cancelling: workers.filter(w => w.state === 'CANCEL_REQUESTED').length,
    unknown: workers.filter(w => w.state === 'UNKNOWN').length,
    terminal: workers.filter(w => TERMINAL.has(w.state)).length,
    claims: snapshot.claims.length, held: snapshot.holds?.filter(h => h.active).length ?? null,
    observed_at: snapshot.observed_at, source: snapshot.source, revision: snapshot.revision};
}
export function overviewHTML(snapshot) {
  const m = overview(snapshot);
  return `<div class="d-h">工坊观察</div><p class="wlead">${m.running} 个在跑，${m.cancelling} 个等待退出确认，${m.unknown} 个 UNKNOWN，${m.terminal} 个已退出。</p>
    <p class="ro">${m.claims} 项资源声明 · ${m.held ?? '未知'} 个先放着 · revision ${m.revision}</p>
    <p class="ro">来源 ${e(m.source)} · 观察于 ${e(new Date(m.observed_at * 1000).toLocaleString())}</p>`;
}
