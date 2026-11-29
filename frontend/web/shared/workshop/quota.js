import {copy as ui} from './copy.js';
// Read-only monitor/ledger projection (BZ07 / BZ13). Unknown, stale, tariff,
// credit buckets, pending settlement, and Official T0 vs BYOK stay explicit.
// Currency formatting and aggregation strictly use integer minor/micro-units (no floats).

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const finite = n => typeof n === 'number' && Number.isFinite(n);
const intVal = n => typeof n === 'bigint' ? n : (typeof n === 'number' && Number.isSafeInteger(n) ? BigInt(n) : null);

export const OFFICIAL_CNY_TARIFF = Object.freeze({
  currency: 'CNY',
  model: 'deepseek-flash',
  unit_tokens: 1000000,
  cached_input_per_1m_fen: 5,
  uncached_input_per_1m_fen: 250,
  output_per_1m_fen: 1000,
  first_topup_fen: 1000,
  first_topup_label: '¥10',
});

export function decimalToMicros(value) {
  if (typeof value === 'bigint') return value * 1000000n;
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return null;
    return decimalToMicros(value.toFixed(6));
  }
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!/^-?\d+(?:\.\d+)?$/.test(trimmed)) return null;
  const neg = trimmed.startsWith('-');
  const abs = neg ? trimmed.slice(1) : trimmed;
  const [whole, frac = ''] = abs.split('.');
  const padded = (frac + '000000').slice(0, 6);
  const micros = BigInt(whole) * 1000000n + BigInt(padded);
  return neg ? -micros : micros;
}

export function formatMicros(micros, currency = 'CNY', minDecimals = 2) {
  const m = intVal(micros);
  if (m === null) return null;
  const neg = m < 0n;
  const abs = neg ? -m : m;
  const whole = abs / 1000000n;
  let frac = String(abs % 1000000n).padStart(6, '0').replace(/0+$/, '');
  while (frac.length < minDecimals) frac += '0';
  const sym = currency === 'CNY' ? '¥' : currency === 'USD' ? '$' : `${currency} `;
  return `${neg ? '-' : ''}${sym}${whole}${frac ? `.${frac}` : ''}`;
}

export function formatFen(fen, currency = 'CNY') {
  const f = intVal(fen);
  if (f === null) return null;
  return formatMicros(f * 10000n, currency, 2);
}

function resolveAmountText(obj, keys, currency = 'CNY') {
  if (!obj || typeof obj !== 'object') return null;
  for (const k of keys) {
    if (obj[k] == null) continue;
    if (k.endsWith('_micros')) {
      const m = intVal(obj[k]);
      if (m !== null) return formatMicros(m, currency);
    }
    if (k.endsWith('_fen') || k.endsWith('_minor') || k.endsWith('_cents')) {
      const f = intVal(obj[k]);
      if (f !== null) return formatFen(f, currency);
    }
    if (typeof obj[k] === 'string' && /^-?\d+(?:\.\d+)?$/.test(obj[k].trim())) {
      const m = decimalToMicros(obj[k]);
      if (m !== null) return formatMicros(m, currency);
    }
  }
  return null;
}

function classifyBillingMode(mode) {
  const m = String(mode ?? '').toLowerCase();
  if (m === 'byok' || m === 'user_key') return 'byok';
  if (m === 'hosted' || m === 'official_t0' || m === 't0' || m === 'hosted_t0') return 'official_t0';
  return 'other';
}

export function projectBillingSummary(usage) {
  if (!usage || typeof usage !== 'object') return null;
  const currency = usage.currency || usage.tariff?.currency || usage.hosted_balance?.currency || 'CNY';

  const t = usage.tariff && typeof usage.tariff === 'object' ? usage.tariff : null;
  const tariff = t ? {
    version: t.version ?? null,
    model: t.model ?? OFFICIAL_CNY_TARIFF.model,
    currency: t.currency || 'CNY',
    cached_input: resolveAmountText(t, ['cached_input_per_1m_fen', 'cached_input_per_1m_micros', 'input_cached'], t.currency || 'CNY')
      ?? (t.use_official_cny_defaults ? formatFen(OFFICIAL_CNY_TARIFF.cached_input_per_1m_fen, 'CNY') : null),
    uncached_input: resolveAmountText(t, ['uncached_input_per_1m_fen', 'uncached_input_per_1m_micros', 'input_uncached'], t.currency || 'CNY')
      ?? (t.use_official_cny_defaults ? formatFen(OFFICIAL_CNY_TARIFF.uncached_input_per_1m_fen, 'CNY') : null),
    output: resolveAmountText(t, ['output_per_1m_fen', 'output_per_1m_micros', 'output'], t.currency || 'CNY')
      ?? (t.use_official_cny_defaults ? formatFen(OFFICIAL_CNY_TARIFF.output_per_1m_fen, 'CNY') : null),
    first_topup: resolveAmountText(t, ['first_topup_fen', 'first_topup_micros', 'first_topup'], t.currency || 'CNY')
      ?? (t.use_official_cny_defaults ? formatFen(OFFICIAL_CNY_TARIFF.first_topup_fen, 'CNY') : null),
  } : null;

  const hb = usage.hosted_balance && typeof usage.hosted_balance === 'object' ? usage.hosted_balance : null;
  const bucketSource = usage.buckets ?? hb?.buckets ?? hb;
  const hasBuckets = Boolean(
    usage.buckets || hb?.buckets ||
    hb?.paid_balance_fen != null || hb?.paid_balance_micros != null ||
    hb?.promo_balance_fen != null || hb?.promo_balance_micros != null
  );
  const buckets = hasBuckets ? {
    currency: bucketSource?.currency || currency,
    paid: resolveAmountText(bucketSource, ['paid_balance_fen', 'paid_balance_micros', 'paid_fen', 'paid_micros', 'paid'], bucketSource?.currency || currency),
    promo: resolveAmountText(bucketSource, ['promo_balance_fen', 'promo_balance_micros', 'promo_fen', 'promo_micros', 'promo'], bucketSource?.currency || currency),
    status: bucketSource?.status || hb?.status || 'unknown',
  } : null;

  const ps = usage.pending_settlement && typeof usage.pending_settlement === 'object'
    ? usage.pending_settlement
    : (hb?.pending_settlement_fen != null || hb?.pending_settlement_micros != null ? hb : null);
  const pending = ps ? {
    currency: ps.currency || currency,
    amount: resolveAmountText(ps, ['pending_settlement_fen', 'pending_settlement_micros', 'amount_fen', 'amount_micros', 'amount'], ps.currency || currency),
    count: Number.isInteger(ps.count) ? ps.count : (Number.isInteger(ps.pending_count) ? ps.pending_count : null),
    status: ps.status || 'pending',
  } : null;

  const items = Array.isArray(usage.items) ? usage.items : [];
  let officialMicros = 0n;
  let officialKnownCount = 0;
  let officialUnknownCount = 0;
  let byokMicros = 0n;
  let byokKnownCount = 0;
  let byokUnknownCount = 0;

  for (const item of items) {
    const cls = classifyBillingMode(item.billing_mode);
    if (cls !== 'official_t0' && cls !== 'byok') continue;
    const itemCurrency = item.currency || currency;
    let m = null;
    if (item.cost_micros != null) m = intVal(item.cost_micros);
    else if (item.cost_fen != null) {
      const f = intVal(item.cost_fen);
      m = f !== null ? f * 10000n : null;
    } else if (item.cost != null && item.cost_status !== 'unknown') {
      m = decimalToMicros(typeof item.cost === 'number' ? item.cost.toFixed(6) : String(item.cost));
    }
    if (m === null || itemCurrency !== currency) {
      if (cls === 'official_t0') officialUnknownCount++;
      else byokUnknownCount++;
    } else if (cls === 'official_t0') {
      officialMicros += m;
      officialKnownCount++;
    } else {
      byokMicros += m;
      byokKnownCount++;
    }
  }

  const hasModeSeparation = (officialKnownCount + officialUnknownCount + byokKnownCount + byokUnknownCount) > 0 || Boolean(usage.summary_by_mode);
  const separation = hasModeSeparation ? {
    currency,
    official_t0: {
      total: officialKnownCount > 0 ? formatMicros(officialMicros, currency) : null,
      known_count: officialKnownCount,
      unknown_count: officialUnknownCount,
    },
    byok: {
      total: byokKnownCount > 0 ? formatMicros(byokMicros, currency) : null,
      known_count: byokKnownCount,
      unknown_count: byokUnknownCount,
    },
  } : null;

  return { tariff, buckets, pending, separation };
}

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
    const available = p.available_pct, cached = p.freshness !== 'fresh';
    const zh = p.remaining_pct == null ? '未知' : `${p.remaining_pct}%${cached ? '（缓存）' : ''}`;
    const en = p.remaining_pct == null ? 'Unknown' : `${p.remaining_pct}%${cached ? ' (cached)' : ''}`;
    const freshness = p.freshness === 'fresh' ? ['已观测', 'Observed'] : p.freshness === 'stale' ? ['数据已过期', 'Stale data'] : ['额度未知', 'Quota unknown'];
    const note = [ui(...freshness), p.source ? esc(p.source) : '', p.observed_at ? ui(`观测 ${p.observed_at}`, `Observed ${p.observed_at}`) : '', p.reset_at ? ui(`重置 ${p.reset_at}`, `Resets ${p.reset_at}`) : '', ...[p.counter_scope, p.billing_mode, p.currency, p.note].filter(Boolean).map(esc)].filter(Boolean).join(' · ');
    return `<div class="pool" data-freshness="${p.freshness}"><b>${p.quota_label_missing ? ui('额度来源未标明', 'Quota source unspecified') : esc(p.label)}</b><span>${ui(`剩 ${zh}`, `Remaining ${en}`)}</span>${available == null ? '' : `<div class="meter ${available < 25 ? 'low' : ''}"><i style="width:${available}%"></i></div>`}<small>${note}</small></div>`;
  }).join('') : `<p class="ro">${ui('额度未知，尚无来源观测。', 'Quota unknown; no source observation yet.')}</p>`;

  const counts = execution?.counts;
  const capacity = counts ? `<p class="ro">${ui('执行者计数', 'Executor counts')} ${esc(JSON.stringify(counts))}${execution.lower_bound || counts.lower_bound ? ui(' · 下界，非完整容量', ' · lower bound, not total capacity') : ''}</p>` : '';

  const hb = usage?.hosted_balance;
  const hbBalance = hb?.status === 'available'
    ? (resolveAmountText(hb, ['balance_fen', 'balance_micros'], hb.currency || 'CNY')
      ?? (finite(hb.balance_usd) ? `${esc(hb.balance_usd)} ${esc(hb.currency || 'USD')}` : null))
    : null;
  const hosted = hb && typeof hb === 'object'
    ? `<p class="ro">${ui('托管计费模式', 'Hosted billing')}: ${esc(hb.billing_mode || 'unknown')} · ${hbBalance ?? ui('余额未知 / 未配置', 'Balance unknown / unconfigured')}</p>`
    : '';

  const billing = projectBillingSummary(usage);
  const tariffHtml = billing?.tariff
    ? `<p class="ro quota-tariff">${ui('官方 T0 费率', 'Official T0 tariff')} (${esc(billing.tariff.model)}${billing.tariff.version ? ` · ${esc(billing.tariff.version)}` : ''})：${ui('缓存命中', 'Cached')} ${esc(billing.tariff.cached_input ?? ui('未知', 'Unknown'))} / ${ui('未命中', 'Uncached')} ${esc(billing.tariff.uncached_input ?? ui('未知', 'Unknown'))} / ${ui('输出', 'Output')} ${esc(billing.tariff.output ?? ui('未知', 'Unknown'))} ${ui('每百万 token', 'per 1M tokens')}${billing.tariff.first_topup ? ` · ${ui('首充', 'First top-up')} ${esc(billing.tariff.first_topup)}` : ''}</p>`
    : '';

  const bucketsHtml = billing?.buckets
    ? `<p class="ro quota-buckets">${ui('付费余额', 'Paid credit')}: ${esc(billing.buckets.paid ?? ui('未知', 'Unknown'))} · ${ui('赠送额度', 'Promo credit')}: ${esc(billing.buckets.promo ?? ui('未知', 'Unknown'))}</p>`
    : '';

  const pendingHtml = billing?.pending
    ? `<p class="ro quota-pending">${ui('待结算', 'Pending settlement')}: ${esc(billing.pending.amount ?? ui('待结算未知', 'Pending unknown'))}${billing.pending.count != null ? ` (${billing.pending.count})` : ''}</p>`
    : '';

  const separationHtml = billing?.separation
    ? `<p class="ro quota-cost-separation">${ui('官方 T0 消费', 'Official T0 spend')}: ${esc(billing.separation.official_t0.total ?? ui('费用未知', 'Cost unknown'))}${billing.separation.official_t0.unknown_count ? ` (${ui(`含 ${billing.separation.official_t0.unknown_count} 笔未知`, `${billing.separation.official_t0.unknown_count} unknown`)})` : ''} · ${ui('BYOK 消费（不扣托管余额）', 'BYOK spend (no hosted deduction)')}: ${esc(billing.separation.byok.total ?? ui('费用未知', 'Cost unknown'))}${billing.separation.byok.unknown_count ? ` (${ui(`含 ${billing.separation.byok.unknown_count} 笔未知`, `${billing.separation.byok.unknown_count} unknown`)})` : ''}</p>`
    : '';

  const ledger = usage?.items?.length ? usage.items.map(r => {
    const rowCurrency = r.currency || usage.currency || 'USD';
    const costLabel = r.cost_fen != null || r.cost_micros != null
      ? `${resolveAmountText(r, ['cost_fen', 'cost_micros'], rowCurrency)} (${esc(r.cost_status || 'confirmed')})`
      : r.cost == null ? ui('费用未知', 'Cost unknown') : esc(`${r.cost} ${rowCurrency} (${r.cost_status})`);
    return `<p class="ro">${esc(r.provider)} · ${esc(r.billing_mode)} · ${esc(r.attempt_id)}：${costLabel} · ${ui(`输入 ${r.input_tokens ?? '未知'} / 输出 ${r.output_tokens ?? '未知'} token`, `Input ${r.input_tokens ?? 'unknown'} / output ${r.output_tokens ?? 'unknown'} tokens`)} · ${esc(r.observed_at)} · ${esc(usage.counter_scope)} · ${esc(usage.coverage)}</p>`;
  }).join('') : `<p class="ro">${ui('用量覆盖未知，未提供可见账本记录。', 'Usage coverage unknown; no visible ledger records supplied.')}</p>`;

  const native = (usage?.native_items ?? []).map(r => `<p class="ro">${esc(r.provider)} · ${esc(r.job_id)} · ${ui(`运行 ${r.execution_id}`, `Run ${r.execution_id}`)} · fire ${esc(r.fire_id)}：${ui('费用未知', 'Cost unknown')} · ${ui(`输入 ${r.prompt_tokens ?? '未知'} / 输出 ${r.completion_tokens ?? '未知'} token`, `Input ${r.prompt_tokens ?? 'unknown'} / output ${r.completion_tokens ?? 'unknown'} tokens`)} · ${esc(r.ts)} · ${ui('原生审计下界，Core attempt 关联未知', 'Native audit lower bound; Core attempt association unknown')}</p>`).join('');

  return rows + capacity + hosted + tariffHtml + bucketsHtml + pendingHtml + separationHtml + ledger + native;
}
