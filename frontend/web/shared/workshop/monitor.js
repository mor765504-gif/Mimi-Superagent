import {copy as ui} from './copy.js';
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
  return `<div class="d-h">${ui('工坊观察','Workshop observations')}</div><p class="wlead">${ui(`${m.running} 个在跑，${m.cancelling} 个等待退出确认，${m.unknown} 个 UNKNOWN，${m.terminal} 个已退出。`,`${m.running} running, ${m.cancelling} awaiting exit confirmation, ${m.unknown} UNKNOWN, ${m.terminal} exited.`)}</p>
    <p class="ro">${ui(`${m.claims} 项资源声明 · ${m.held ?? '未知'} 个先放着`,`${m.claims} resource claims · ${m.held ?? 'unknown'} on hold`)} · revision ${m.revision}</p>
    <p class="ro">${ui('来源','Source')} ${e(m.source)} · ${ui('观察于','Observed at')} ${e(new Date(m.observed_at * 1000).toLocaleString())}</p>`;
}
