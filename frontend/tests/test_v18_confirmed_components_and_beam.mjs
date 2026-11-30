import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  beam,
  resetBeamHistory,
  getActiveBeamCount,
  buildTaperedBeamPaths,
} from '../web/shared/workshop/beam.js';
import {
  OFFICIAL_CNY_TARIFF,
  decimalToMicros,
  formatMicros,
  formatFen,
  projectBillingSummary,
  projectQuota,
  quotaHTML,
} from '../web/shared/workshop/quota.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(FRONTEND_DIR, '..');

function readRepo(relPath) {
  return fs.readFileSync(path.join(REPO_ROOT, relPath), 'utf8');
}

function createBeamTestEnv() {
  let reducedMotion = false;
  let nowMs = 1000;
  let nextRafId = 1;
  const rafQueue = new Map();
  let rafRequests = 0;
  let rafCancels = 0;
  const docListeners = new Map();
  const winListeners = new Map();

  class FakeEl extends EventTarget {
    constructor(tag) {
      super();
      this.tagName = tag.toUpperCase();
      this.ownerDocument = document;
      this.children = [];
      this.parentElement = null;
      this.attrs = new Map();
      this.style = { opacity: '1', setProperty() {}, removeProperty() {} };
      this.dataset = {};
      this.isConnected = false;
      this._rect = { left: 10, right: 50, top: 20, bottom: 50, width: 40, height: 30 };
    }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    getAttribute(k) { return this.attrs.get(k) ?? null; }
    append(...nodes) {
      for (const n of nodes) {
        n.parentElement = this;
        n.isConnected = this.isConnected || this.tagName === 'BODY';
        const markConnected = (x, state) => {
          x.isConnected = state;
          for (const c of x.children) markConnected(c, state);
        };
        markConnected(n, this.tagName === 'BODY' || this.isConnected);
        this.children.push(n);
      }
    }
    remove() {
      if (this.parentElement) {
        const i = this.parentElement.children.indexOf(this);
        if (i >= 0) this.parentElement.children.splice(i, 1);
      }
      this.parentElement = null;
      this.isConnected = false;
    }
    getBoundingClientRect() { return this._rect; }
    querySelectorAll(sel) {
      const cls = sel.startsWith('.') ? sel.slice(1) : null;
      const out = [];
      const walk = n => {
        for (const c of n.children) {
          const classes = (c.getAttribute('class') || '').split(/\s+/);
          if (cls && classes.includes(cls)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }
  }

  const document = {
    hidden: false,
    documentElement: { dataset: { presentationMode: 'normal' }, clientWidth: 1280, clientHeight: 800 },
    body: null,
    defaultView: null,
    createElement: tag => new FakeEl(tag),
    createElementNS: (_ns, tag) => new FakeEl(tag),
    addEventListener: (t, fn) => {
      if (!docListeners.has(t)) docListeners.set(t, new Set());
      docListeners.get(t).add(fn);
    },
    removeEventListener: (t, fn) => docListeners.get(t)?.delete(fn),
    dispatchEvent(ev) {
      for (const fn of docListeners.get(ev.type) || []) fn(ev);
    },
  };

  const body = new FakeEl('body');
  body.isConnected = true;
  document.body = body;

  const view = {
    innerWidth: 1280,
    innerHeight: 800,
    performance: { now: () => nowMs },
    matchMedia: () => ({
      get matches() { return reducedMotion; },
      addEventListener() {},
      removeEventListener() {},
    }),
    MutationObserver: class {
      observe() {}
      disconnect() {}
    },
    requestAnimationFrame: fn => {
      rafRequests += 1;
      const id = nextRafId++;
      rafQueue.set(id, fn);
      return id;
    },
    cancelAnimationFrame: id => {
      rafCancels += 1;
      rafQueue.delete(id);
    },
    addEventListener: (t, fn) => {
      if (!winListeners.has(t)) winListeners.set(t, new Set());
      winListeners.get(t).add(fn);
    },
    removeEventListener: (t, fn) => winListeners.get(t)?.delete(fn),
    dispatchEvent(ev) {
      for (const fn of winListeners.get(ev.type) || []) fn(ev);
    },
    setTimeout,
    clearTimeout,
  };
  document.defaultView = view;

  const stepRaf = dtMs => {
    nowMs += dtMs;
    const entries = [...rafQueue.entries()];
    rafQueue.clear();
    for (const [, fn] of entries) fn(nowMs);
  };

  return {
    document,
    body,
    view,
    FakeEl,
    stepRaf,
    setReducedMotion: v => { reducedMotion = Boolean(v); },
    stats: () => ({ rafRequests, rafCancels, pendingRafs: rafQueue.size }),
  };
}

test('1. #485 Quiet Violet Frozen Palette in mimi-rebuild.css preserves Mist Blue, semantic lanes & 3-pane desktop', () => {
  const css = readRepo('frontend/web/styles/mimi-rebuild.css');

  const qvDarkStart = css.indexOf(':root[data-theme="dark"][data-color-theme="quiet-violet"]');
  assert.ok(qvDarkStart > 0);
  const qvDarkSlice = css.slice(qvDarkStart, css.indexOf('/* Unified color binding', qvDarkStart));

  assert.match(qvDarkSlice, /--page:\s*#000000;/);
  assert.match(qvDarkSlice, /--ink:\s*#FFFFFF;/);
  assert.match(qvDarkSlice, /--primary-solid:\s*#72246C;/);
  assert.match(qvDarkSlice, /--on-primary-solid:\s*#FFFFFF;/);
  assert.match(qvDarkSlice, /--me-1:\s*#451B4B;/);
  assert.match(qvDarkSlice, /--genui-surface:\s*#1C1C1C;/);
  assert.match(qvDarkSlice, /--composer-base:\s*#292929;/);
  assert.equal(qvDarkSlice.includes('#C88AC4'), false, 'Old #C88AC4 primary fill must be removed');
  assert.equal(css.includes('#301633'), false, 'Old #301633 bubble must not appear');
  assert.equal(css.includes('#2C1E2C'), false, 'Old #2C1E2C bubble must not appear');

  assert.match(qvDarkSlice, /\.mine\s*\{[^}]*background:\s*#451B4B;[^}]*background-image:\s*none;[^}]*color:\s*#FFFFFF;/);
  assert.match(qvDarkSlice, /\.comp\s*\{[^}]*background:\s*#292929;/);
  assert.match(css, /:root\[data-theme="dark"\]\[data-color-theme="quiet-violet"\]\[data-reduce-transparency="true"\] \.comp[\s\S]*?background:\s*#292929;/);

  // Semantic lane run blue preserved in Quiet Violet
  assert.match(css, /:root\[data-color-theme="quiet-violet"\][^}]*--lane-run:\s*#5C7CF6;/);
  assert.match(qvDarkSlice, /--lane-run:\s*#8FA6FF;/);

  // Mist Blue untouched
  assert.match(css, /:root\[data-color-theme="mist-blue"\][^}]*--accent:\s*#5C7CF6;/);
  assert.match(css, /:root\[data-theme="dark"\]\[data-color-theme="mist-blue"\][^}]*--accent:\s*#8FA6FF;/);
});

test('2. #486/#487 12 Confirmed Mobile Components in mimi-rebuild.css', () => {
  const css = readRepo('frontend/web/styles/mimi-rebuild.css');

  // Floating top nav: 44px left circle, right grouped capsule, 12px inset, no persistent center title
  assert.match(css, /\.app > \.sheet > \.head\s*\{[\s\S]*?12px[\s\S]*?background:\s*transparent;/);
  assert.match(css, /\.head \.solo\.l\s*\{[\s\S]*?width:\s*44px;[\s\S]*?height:\s*44px;/);
  assert.match(css, /\.head \.ident \.t,\s*\.head \.ident b\s*\{\s*display:\s*none;\s*\}/);
  assert.match(css, /\.head \.tools\s*\{[\s\S]*?min-height:\s*44px;[\s\S]*?border-radius:\s*999px;/);

  // Mobile typography 17px/26px/400 & 20px/600, user bubble R26 max-width 90% 12px 14px, composer 44px
  assert.match(css, /8B\. #486 \/ #487 User-Confirmed Mobile Components/);
  assert.match(css, /clamp\(17px,\s*1\.0625rem/);
  assert.match(css, /line-height:\s*calc\(26 \/ 17\);/);
  assert.match(css, /clamp\(20px,\s*1\.25rem/);
  assert.match(css, /\.mine\s*\{[\s\S]*?border-radius:\s*26px;[\s\S]*?max-width:\s*90%;[\s\S]*?padding:\s*12px 14px;/);
  assert.match(css, /\.comp\s*\{[\s\S]*?min-height:\s*44px;[\s\S]*?border-radius:\s*22px;/);

  // Bottom tabbar hidden when composer active, Sidebar Variant B, Quick Menu A, Settings/Capabilities A, GenUI A, Approval A
  assert.match(css, /\[data-chat-composer-active="true"\] \.mobile-tabbar[\s\S]*?display:\s*none;/);
  assert.match(css, /\.roster\[data-variant="B"\][\s\S]*?min-height:\s*44px;[\s\S]*?background:\s*transparent;/);
  assert.match(css, /\.roster\[data-variant="B"\][\s\S]*?border-radius:\s*22px;/);
  assert.match(css, /\.menu\[data-variant="A"\]\s*\{\s*border-radius:\s*28px;/);
  assert.match(css, /\.cap-app-row[\s\S]*?min-height:\s*44px;/);
  assert.match(css, /\.gu-card,\s*\.gu-commerce-card,\s*\[data-genui-surface="card"\]\s*\{\s*border-radius:\s*20px;\s*padding:\s*16px;\s*\}/);
  assert.match(css, /\.approval-card,\s*\.guard\s*\{\s*border-radius:\s*20px;\s*padding:\s*16px;\s*\}/);
  assert.match(css, /\.approval-panel--high-risk,\s*\[data-approval-risk="high"\]/);
});

test('3. Mimi V4.1 Optical Dispatch Beam geometry (48 shells + 2 halos + 1 caustic) & Lancer-inspired lifecycle', () => {
  const lanesCss = readRepo('frontend/web/shared/workshop/lanes.css');
  assert.match(lanesCss, /\.beam-svg\s*\{/);
  assert.match(lanesCss, /\.beam-body\s*\{/);
  assert.match(lanesCss, /\.beam-core\s*\{[^}]*fill:\s*#FFFFFF;/);
  assert.match(lanesCss, /:root\[data-color-theme="quiet-violet"\][\s\S]*?--beam-color:\s*#72246C;/);

  // Pure SVG V4.1 48-shell + 2-halo + 1-caustic tapered geometry math
  const rectA = { left: 20, right: 120, top: 300, bottom: 340, width: 100, height: 40 };
  const rectB = { left: 520, right: 620, top: 140, bottom: 180, width: 100, height: 40 };
  const geom = buildTaperedBeamPaths(rectA, rectB, 0.51);

  assert.equal(geom.model, 'v4.1');
  assert.equal(geom.shellCount, 48);
  assert.equal(geom.haloCount, 2);
  assert.equal(geom.causticCount, 1);
  assert.equal(geom.layerPaths.length, 51);
  assert.ok(geom.bodyPath.startsWith('M ') && geom.bodyPath.endsWith(' Z'));
  assert.ok(geom.corePath.startsWith('M ') && geom.corePath.endsWith(' Z'));
  assert.ok(geom.bloomPath.startsWith('M ') && geom.bloomPath.endsWith(' Z'));
  assert.ok(geom.causticPath.startsWith('M ') && geom.causticPath.endsWith(' Z'));

  // Both ends taper cleanly to zero width; mid-section noticeably wider
  assert.ok(geom.bodySamples[0].halfWidth < 1e-12);
  assert.ok(geom.bodySamples[geom.bodySamples.length - 1].halfWidth < 1e-12);
  const maxBodyHalf = Math.max(...geom.bodySamples.map(s => s.halfWidth));
  assert.ok(maxBodyHalf * 2 >= 8.0, `Expected V4.1 wide mid-body >= 8.0px, got ${maxBodyHalf * 2}`);
  assert.ok(geom.corePeakWidth < geom.bodyPeakWidth);

  // Arc-following curvature (mid point deviates vertically from straight chord)
  const firstPt = geom.bodySamples[0];
  const lastPt = geom.bodySamples[geom.bodySamples.length - 1];
  const midPt = geom.bodySamples[Math.floor(geom.bodySamples.length / 2)];
  const chordMidY = (firstPt.y + lastPt.y) / 2;
  assert.ok(Math.abs(midPt.y - chordMidY) > 2, 'Beam path must follow curved arc, not straight bar');

  // Lifecycle, single rAF, batched read/write, dynamic endpoint tracking, coldLoad & idle stop
  resetBeamHistory();
  const env = createBeamTestEnv();
  const src1 = new env.FakeEl('button');
  const dst1 = new env.FakeEl('div');
  const src2 = new env.FakeEl('button');
  const dst2 = new env.FakeEl('div');
  src1._rect = { left: 10, right: 60, top: 200, bottom: 240, width: 50, height: 40 };
  dst1._rect = { left: 400, right: 500, top: 100, bottom: 140, width: 100, height: 40 };
  src2._rect = { left: 10, right: 60, top: 260, bottom: 300, width: 50, height: 40 };
  dst2._rect = { left: 400, right: 500, top: 160, bottom: 200, width: 100, height: 40 };
  env.body.append(src1, dst1, src2, dst2);

  // Cold load suppresses history replay
  assert.equal(beam(src1, dst1, 0, undefined, { event_id: 'cold-1', coldLoad: true }), null);

  const ac = new AbortController();
  const b1 = beam(src1, dst1, 0, ac.signal, { event_id: 'evt-1', durationMs: 800 });
  const b2 = beam(src2, dst2, 0, ac.signal, { dedupeKey: 'evt-2', durationMs: 800 });
  assert.ok(b1 && b2);
  assert.equal(getActiveBeamCount(), 2);
  // Single active rAF loop shared by concurrent beams
  assert.equal(env.stats().rafRequests, 1);
  assert.equal(env.stats().pendingRafs, 1);

  // Move dst1 and dispatch scroll -> dynamic endpoint updates on next rAF tick
  const packetG = b1.children[1];
  assert.equal(packetG.children.length, 51);
  const dBefore = packetG.children[2].getAttribute('d');
  dst1._rect = { left: 480, right: 580, top: 40, bottom: 80, width: 100, height: 40 };
  env.view.dispatchEvent(new Event('scroll'));
  env.stepRaf(300);
  const dAfter = packetG.children[2].getAttribute('d');
  assert.notEqual(dAfter, dBefore, 'Dynamic endpoint tracking updates V4.1 SVG path after scroll');

  // Complete flight -> idle frame stop
  env.stepRaf(600);
  assert.equal(getActiveBeamCount(), 0, 'Completed flights stop cleanly');
  assert.equal(env.stats().pendingRafs, 0, 'Idle rAF loop stops when active flights == 0');

  // Reduced motion suppresses beam
  env.setReducedMotion(true);
  assert.equal(beam(src1, dst1, 0, undefined, { event_id: 'evt-rm' }), null);
  env.setReducedMotion(false);
  resetBeamHistory();
});

test('4. quota.js BZ07/BZ13 Official CNY Tariff, integer micro-units, credit buckets, pending settlement & Official T0 vs BYOK', () => {
  assert.equal(OFFICIAL_CNY_TARIFF.cached_input_per_1m_fen, 5);
  assert.equal(OFFICIAL_CNY_TARIFF.uncached_input_per_1m_fen, 250);
  assert.equal(OFFICIAL_CNY_TARIFF.output_per_1m_fen, 1000);
  assert.equal(OFFICIAL_CNY_TARIFF.first_topup_fen, 1000);

  // Integer arithmetic avoids float drift
  assert.equal(formatFen(5, 'CNY'), '¥0.05');
  assert.equal(formatFen(250, 'CNY'), '¥2.50');
  assert.equal(formatFen(1000, 'CNY'), '¥10.00');
  assert.equal(formatMicros(decimalToMicros('0.10') + decimalToMicros('0.20'), 'CNY'), '¥0.30');

  const now = Date.parse('2026-11-30T10:00:00Z');
  const quotas = projectQuota({
    sources: { quotas: { source: 'official', items: [{ label: '官方额度', remaining_pct: 80, observed_at: '2026-11-30T10:00:00Z' }] } },
  }, now);

  const usage = {
    currency: 'CNY',
    counter_scope: 'account',
    coverage: 'complete',
    tariff: { version: 'v1', model: 'deepseek-flash', use_official_cny_defaults: true },
    hosted_balance: {
      billing_mode: 'hosted',
      status: 'available',
      currency: 'CNY',
      balance_fen: 1500,
      paid_balance_fen: 1000,
      promo_balance_fen: 500,
    },
    pending_settlement: { currency: 'CNY', pending_settlement_fen: 35, count: 2 },
    items: [
      { provider: 'deepseek', billing_mode: 'official_t0', attempt_id: 'a1', currency: 'CNY', cost_fen: 15, cost_status: 'confirmed', input_tokens: 1000, output_tokens: 500, observed_at: '2026-11-30T10:00:00Z' },
      { provider: 'openai', billing_mode: 'byok', attempt_id: 'a2', currency: 'CNY', cost_fen: 42, cost_status: 'confirmed', input_tokens: 2000, output_tokens: 700, observed_at: '2026-11-30T10:00:00Z' },
    ],
  };

  const summary = projectBillingSummary(usage);
  assert.equal(summary.tariff.cached_input, '¥0.05');
  assert.equal(summary.tariff.uncached_input, '¥2.50');
  assert.equal(summary.tariff.output, '¥10.00');
  assert.equal(summary.tariff.first_topup, '¥10.00');
  assert.equal(summary.buckets.paid, '¥10.00');
  assert.equal(summary.buckets.promo, '¥5.00');
  assert.equal(summary.pending.amount, '¥0.35');
  assert.equal(summary.separation.official_t0.total, '¥0.15');
  assert.equal(summary.separation.byok.total, '¥0.42');

  const html = quotaHTML(quotas, { usage });
  assert.match(html, /¥0\.05/);
  assert.match(html, /¥2\.50/);
  assert.match(html, /¥10\.00/);
  assert.match(html, /付费余额.*¥10\.00/);
  assert.match(html, /赠送额度.*¥5\.00/);
  assert.match(html, /待结算.*¥0\.35/);
  assert.match(html, /官方 T0 消费.*¥0\.15/);
  assert.match(html, /BYOK 消费.*¥0\.42/);
});

test('5. ANATOMY_REDLINE_20261130.json & component-lab.html cover all 12 confirmed components and beam', () => {
  const confirmed = JSON.parse(readRepo('design-system/components/USER_CONFIRMED_20261130.json'));
  const redline = JSON.parse(readRepo('design-system/components/ANATOMY_REDLINE_20261130.json'));
  const labHtml = readRepo('design-system/fixtures/component-lab.html');

  assert.equal(redline.components.length, confirmed.components.length);
  assert.deepEqual(
    redline.components.map(c => c.id),
    confirmed.components.map(c => c.id),
  );
  for (const comp of redline.components) {
    assert.ok(Array.isArray(comp.css_selectors) && comp.css_selectors.length > 0);
    assert.ok(Array.isArray(comp.anatomy_parts) && comp.anatomy_parts.length > 0);
    assert.ok(Array.isArray(comp.states) && comp.states.length > 0);
  }

  assert.match(labHtml, /mimi-rebuild\.css/);
  assert.match(labHtml, /lanes\.css/);
  assert.match(labHtml, /beam\.js/);
  assert.match(labHtml, /quota\.js/);
  assert.match(labHtml, /buildTaperedBeamPaths/);
  assert.match(labHtml, /data-theme-pick="quiet-violet"/);
  assert.match(labHtml, /data-theme-pick="mist-blue"/);
});
