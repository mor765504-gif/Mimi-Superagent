import {copy as ui} from './copy.js';
// Read-only monitor/ledger projection. Unknown, stale and coverage stay explicit.
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const finite = n => typeof n === 'number' && Number.isFinite(n);
export function projectQuota(status, now = Date.now(), maxAgeMs = 300000) {
  const quotas = status?.sources?.quotas;
  const items = Array.isArray(quotas?.items) ? quotas.items : [];
  return items.map(item => {
    const stamp = item.observed_at ?? quotas.observed_at ?? null;
    const age = now - Date.parse(stamp);
    const remaining = finite(item.remaining_pct) ? item.remaining_pct : null;
    const unknown = quotas.status === 'unknown' || quotas.status === 'unavailable' || (remaining != null && (remaining < 0 || remaining > 100)) || item.status === 'unknown' || item.status === 'unavailable' || remaining == null;
    const stale = quotas.stale === true || item.stale === true || item.status === 'stale' ||
      !Number.isFinite(age) || age < 0 || age > maxAgeMs;
    return {...item, quota_label_missing: item.label == null && item.name == null && item.provider == null && item.id == null, label: item.label ?? item.name ?? item.provider ?? item.id ?? '额度来源未标明',
      source: item.source ?? quotas.source ?? item.provider ?? null,
      remaining_pct: remaining, observed_at: stamp,
      freshness: unknown ? 'unknown' : stale ? 'stale' : 'fresh',
      // Cached numbers can be displayed, but never offered as current capacity.
      available_pct: !unknown && !stale && remaining >= 0 && remaining <= 100 ? remaining : null};
  });
}
export function quotaHTML(items, {execution, usage} = {}) {
  const rows = items.length ? items.map(p => {
    const available=p.available_pct, cached=p.freshness!=='fresh';
    const zh=p.remaining_pct==null?'未知':`${p.remaining_pct}%${cached?'（缓存）':''}`;
    const en=p.remaining_pct==null?'Unknown':`${p.remaining_pct}%${cached?' (cached)':''}`;
    const freshness=p.freshness==='fresh'?['已观测','Observed']:p.freshness==='stale'?['数据已过期','Stale data']:['额度未知','Quota unknown'];
    const note=[ui(...freshness),p.source?esc(p.source):'',p.observed_at?ui(`观测 ${p.observed_at}`,`Observed ${p.observed_at}`):'',p.reset_at?ui(`重置 ${p.reset_at}`,`Resets ${p.reset_at}`):'',...[p.counter_scope,p.billing_mode,p.currency,p.note].filter(Boolean).map(esc)].filter(Boolean).join(' · ');
    return `<div class="pool" data-freshness="${p.freshness}"><b>${p.quota_label_missing?ui('额度来源未标明','Quota source unspecified'):esc(p.label)}</b><span>${ui(`剩 ${zh}`,`Remaining ${en}`)}</span>${available==null?'':`<div class="meter ${available<25?'low':''}"><i style="width:${available}%"></i></div>`}<small>${note}</small></div>`;
  }).join('') : `<p class="ro">${ui('额度未知，尚无来源观测。','Quota unknown; no source observation yet.')}</p>`;
  const counts=execution?.counts;
  const capacity=counts?`<p class="ro">${ui('执行者计数','Executor counts')} ${esc(JSON.stringify(counts))}${execution.lower_bound||counts.lower_bound?ui(' · 下界，非完整容量',' · lower bound, not total capacity'):''}</p>`:'';
  const ledger=usage?.items?.length?usage.items.map(r=>`<p class="ro">${esc(r.provider)} · ${esc(r.billing_mode)} · ${esc(r.attempt_id)}：${r.cost==null?ui('费用未知','Cost unknown'):esc(`${r.cost} ${usage.currency} (${r.cost_status})`)} · ${ui(`输入 ${r.input_tokens??'未知'} / 输出 ${r.output_tokens??'未知'} token`,`Input ${r.input_tokens??'unknown'} / output ${r.output_tokens??'unknown'} tokens`)} · ${esc(r.observed_at)} · ${esc(usage.counter_scope)} · ${esc(usage.coverage)}</p>`).join(''):`<p class="ro">${ui('用量覆盖未知，未提供可见账本记录。','Usage coverage unknown; no visible ledger records supplied.')}</p>`;
  const native=(usage?.native_items??[]).map(r=>`<p class="ro">${esc(r.provider)} · ${esc(r.job_id)} · ${ui(`运行 ${r.execution_id}`,`Run ${r.execution_id}`)} · fire ${esc(r.fire_id)}：${ui('费用未知','Cost unknown')} · ${ui(`输入 ${r.prompt_tokens??'未知'} / 输出 ${r.completion_tokens??'未知'} token`,`Input ${r.prompt_tokens??'unknown'} / output ${r.completion_tokens??'unknown'} tokens`)} · ${esc(r.ts)} · ${ui('原生审计下界，Core attempt 关联未知','Native audit lower bound; Core attempt association unknown')}</p>`).join('');
  const hb=usage?.hosted_balance;
  const hosted=hb&&typeof hb==='object'?`<p class="ro">${ui('托管计费模式','Hosted billing')}: ${esc(hb.billing_mode||'unknown')} · ${hb.status==='available'&&finite(hb.balance_usd)?`${esc(hb.balance_usd)} ${esc(hb.currency||'USD')}`:ui('余额未知 / 未配置','Balance unknown / unconfigured')}</p>`:'';
  return rows+capacity+hosted+ledger+native;
}
