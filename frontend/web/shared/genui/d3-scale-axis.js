// Pure D3-compatible linear scale, Wilkinson/Heckbert nice ticks, and accessible multi-hue palette.
// Zero DOM dependencies so Web, Desktop, and iOS JSContext can share the exact same scale math.
// tickStep (E10 / E5 / E2) follows d3-array (ISC License, Copyright (c) 2010-2023 Mike Bostock).

export const MIMI_CHART_PALETTE = Object.freeze([
  '#5C7CF6', // Mist Blue
  '#0D9488', // Teal
  '#D97706', // Amber
  '#72246C', // Quiet Violet
  '#D7384E', // Red
  '#1F9D5C', // Emerald
  '#EA580C', // Orange
  '#4F46E5', // Indigo
]);

export const MIMI_TONE_COLORS = Object.freeze({
  plain: 'var(--accent, #5C7CF6)',
  accent: 'var(--primary-solid, var(--accent, #5C7CF6))',
  ok: 'var(--ok, #1F9D5C)',
  warn: 'var(--busy, #D97706)',
  error: 'var(--bad, #D7384E)',
});

const E10 = Math.sqrt(50);
const E5 = Math.sqrt(10);
const E2 = Math.sqrt(2);

/**
 * D3-array tickIncrement algorithm for crisp human-readable axis ticks.
 */
export function tickStep(start, stop, count) {
  const step0 = Math.abs(stop - start) / Math.max(1, count);
  let step1 = Math.pow(10, Math.floor(Math.log(step0) / Math.LN10));
  const error = step0 / step1;
  if (error >= E10) step1 *= 10;
  else if (error >= E5) step1 *= 5;
  else if (error >= E2) step1 *= 2;
  return stop < start ? -step1 : step1;
}

/**
 * Compute nice rounded [domainMin, domainMax] and evenly spaced tick values.
 */
export function niceLinearScale(rawMin, rawMax, { tickCount = 5, rangeMin = 0, rangeMax = 100 } = {}) {
  let d0 = Number.isFinite(rawMin) ? rawMin : 0;
  let d1 = Number.isFinite(rawMax) ? rawMax : 1;
  if (d0 === d1) {
    const pad = Math.abs(d0) > 0 ? Math.abs(d0) * 0.2 : 1;
    d0 = d0 >= 0 ? 0 : d0 - pad;
    d1 = d1 + pad;
  }
  if (d0 > d1) [d0, d1] = [d1, d0];

  const step = Math.abs(tickStep(d0, d1, Math.max(2, tickCount))) || 1;
  const niceMin = Math.floor(d0 / step) * step;
  const niceMax = Math.ceil(d1 / step) * step;
  const span = niceMax - niceMin || 1;

  const ticks = [];
  const maxIter = 32;
  for (let i = 0; i <= maxIter; i++) {
    const v = +(niceMin + i * step).toPrecision(12);
    if (v > niceMax + step * 1e-6) break;
    ticks.push(Object.is(v, -0) ? 0 : v);
  }

  const scale = (value) => {
    const t = (Number(value) - niceMin) / span;
    return rangeMin + t * (rangeMax - rangeMin);
  };

  return {
    domain: [niceMin, niceMax],
    range: [rangeMin, rangeMax],
    step,
    ticks,
    scale,
  };
}

export function formatTickValue(v) {
  if (!Number.isFinite(v)) return '0';
  const abs = Math.abs(v);
  if (abs >= 1e9) return +(v / 1e9).toFixed(1) + 'B';
  if (abs >= 1e6) return +(v / 1e6).toFixed(1) + 'M';
  if (abs >= 1e4) return +(v / 1e3).toFixed(1) + 'k';
  if (Number.isInteger(v)) return String(v);
  return String(+v.toFixed(2));
}

export function colorForSeries(index, tone) {
  if (tone && tone !== 'plain' && Object.prototype.hasOwnProperty.call(MIMI_TONE_COLORS, tone)) {
    return MIMI_TONE_COLORS[tone];
  }
  return MIMI_CHART_PALETTE[Math.abs(index) % MIMI_CHART_PALETTE.length];
}
