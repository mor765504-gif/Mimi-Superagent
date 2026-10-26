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
    return {...item, label: item.label ?? item.name ?? item.provider ?? item.id ?? '额度来源未标明',
      source: item.source ?? quotas.source ?? item.provider ?? null,
      remaining_pct: remaining, observed_at: stamp,
      freshness: unknown ? 'unknown' : stale ? 'stale' : 'fresh',
      // Cached numbers can be displayed, but never offered as current capacity.
      available_pct: !unknown && !stale && remaining >= 0 && remaining <= 100 ? remaining : null};
  });
}
export function quotaHTML(items, {execution, usage} = {}) {
  const rows = items.length ? items.map(p => {
    const available = p.available_pct;
    const value = p.remaining_pct == null ? '未知' : `${p.remaining_pct}%${p.freshness !== 'fresh' ? '（缓存）' : ''}`;
    const note = [p.freshness === 'fresh' ? '已观测' : p.freshness === 'stale' ? '数据已过期' : '额度未知',
      p.source, p.observed_at && `观测 ${p.observed_at}`, p.reset_at && `重置 ${p.reset_at}`,
      p.counter_scope, p.billing_mode, p.currency, p.note].filter(Boolean).join(' · ');
    return `<div class="pool" data-freshness="${p.freshness}"><b>${esc(p.label)}</b><span>剩 ${esc(value)}</span>${available == null ? '' : `<div class="meter ${available < 25 ? 'low' : ''}"><i style="width:${available}%"></i></div>`}<small>${esc(note)}</small></div>`;
  }).join('') : '<p class="ro">额度未知，尚无来源观测。</p>';
  const counts = execution?.counts;
  const capacity = counts ? `<p class="ro">执行者计数 ${esc(JSON.stringify(counts))}${execution.lower_bound || counts.lower_bound ? ' · 下界，非完整容量' : ''}</p>` : '';
  const ledger = usage?.items?.length ? usage.items.map(r => `<p class="ro">${esc(r.provider)} · ${esc(r.billing_mode)} · ${esc(r.attempt_id)}：${r.cost == null ? '费用未知' : esc(`${r.cost} ${usage.currency} (${r.cost_status})`)} · 输入 ${r.input_tokens == null ? '未知' : esc(r.input_tokens)} / 输出 ${r.output_tokens == null ? '未知' : esc(r.output_tokens)} token · ${esc(r.observed_at)} · ${esc(usage.counter_scope)} · ${esc(usage.coverage)}</p>`).join('') : '<p class="ro">用量覆盖未知，未提供可见账本记录。</p>';
  const native = (usage?.native_items ?? []).map(r => `<p class="ro">${esc(r.provider)} · ${esc(r.job_id)} · 运行 ${esc(r.execution_id)} · fire ${esc(r.fire_id)}：费用未知 · 输入 ${r.prompt_tokens == null ? '未知' : esc(r.prompt_tokens)} / 输出 ${r.completion_tokens == null ? '未知' : esc(r.completion_tokens)} token · ${esc(r.ts)} · 原生审计下界，Core attempt 关联未知</p>`).join('');
  return rows + capacity + ledger + native;
}
