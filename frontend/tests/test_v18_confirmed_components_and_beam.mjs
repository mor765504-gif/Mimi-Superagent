import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {spawnSync, spawn} from 'node:child_process';
import {trackedBeam} from '../web/shared/ui/motion.js';
import workshopRedo from '../web/features/workshop_redo/feature.js';
import {createController} from '../web/features/workshop_hold_stop/feature.js';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { computeLayerPalette, OPTICAL_LAYER_SPECS } from '../web/shared/optical/motion-v4.js';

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
      const disconnect = node => { node.isConnected = false; for (const child of node.children) disconnect(child); };
      disconnect(this);
    }
    getBoundingClientRect() { return this.isConnected ? this._rect : {left:0,right:0,top:0,bottom:0,width:0,height:0}; }
    closest(sel) {
      for (let node=this;node;node=node.parentElement) {
        if ((node.getAttribute('class') || '').split(/\s+/).includes(sel.slice(1))) return node;
      }
      return null;
    }
    querySelector(sel) {
      if (sel === '.lhead i') return this.querySelectorAll('.lhead')[0]?.children[0] || null;
      return this.querySelectorAll(sel)[0] || null;
    }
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
    getComputedStyle: node => node.style,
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


// Controlled native executor, actual Core/C1/Runtime/NativeWorkshop HTTP routes.
// This is product event-flow regression with a minimal DOM, not visual/provider acceptance.
function nativeProductFlow(temp) {
  const script = String.raw`
import asyncio, json, sqlite3, sys, threading
from pathlib import Path
from types import SimpleNamespace
root, source = Path(sys.argv[1]), Path.cwd()
for p in (source, source/'core', source/'frontend', source/'deploy/hermes/plugins'):
    sys.path.insert(0, str(p))
from assisthub_core.store import Store as CoreStore
from assisthub_core.ui26_profiles import NativeReadback
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.runtime import Runtime
from server.shared.profiles_host import ProfilesHost
from server.app import App, Request
from server.features.workshop_redo.feature import register
from deploy.mimi_cli.mimi_workshop import build
class Executor:
    async def ensure_started(self, attempt_id, basis, execution_binding):
        return {'status':'BOUND','native_ref':{'delegation_id':attempt_id}}
core = CoreStore(root/'core.db', root/'blobs')
conn = sqlite3.connect(root/'native.db', check_same_thread=False)
migrate(conn); conn.commit()
store = Store(conn); epoch = store.acquire_writer('beam-regression')
scope=('owner','default'); port=object()
auth={'authenticated':True,'principal':'owner','profile':'default'}
host=ProfilesHost(SimpleNamespace(store=core), selectors={scope:'selector'},identity_for=lambda _:auth,
    scopes={scope:dict(bindings={'mimi':'default'},config_revision='1',native_port=port,clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)})
c1=host.services[scope]
r=c1.reserve('mimi','create'); a=c1.mark_native_attempt(port,r['route_id'],r['revision'])
route=c1.complete_native(port,NativeReadback(a['route_id'],a['attempt_id'],a['native_sid'],'default','created'),a['revision'])
sid=route['native_sid']; url='/api/sessions/'+sid+'/chat'
env=c1.issue_turn(port,'turn',sid,'POST',url,b'{}')
admitted=c1.admit_turn(port,env,native_sid=sid,hermes_profile='default',method='POST',path=url,body=b'{}')
class C1Client:
    def call(self, requested_scope, operation, **values):
        assert requested_scope==list(scope) and operation=='validate'
        return c1.validate_operation(port,values['operation_id'])
class Resolver:
    runner=SimpleNamespace(_ui26_native_client=C1Client())
    def resolve(self, task): return {'resource_capacities':{'cpu':2}}
rt=Runtime(store,Executor(),writer_epoch=epoch,resolve_binding=Resolver().resolve,verifiers={'ok':lambda t,e:True})
context=dict(principal_ref='p',scope_ref='s',origin_event_id='origin',writer_epoch=epoch)
node=dict(node_key='one',goal='Read controlled result',context_refs=[],result_rule={'kind':'native_check','name':'ok'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
tid=rt.submit_plan(context,'submit',1,[node],[])['refs']['one']
loop=asyncio.new_event_loop(); thread=threading.Thread(target=loop.run_forever); thread.start()
def run(coro): return asyncio.run_coroutine_threadsafe(coro,loop).result(10)
run(rt.start()); run(rt.pump())
task=store.get('tasks',tid); a=store.get('attempts',task['current_attempt'])
with store.atomic(epoch):
    task['ui26_turn_ref']={'scope':list(scope),'operation_id':admitted['operation_id']}
    store.put('tasks',tid,task)
options,cleanup=build(core_host=SimpleNamespace(store=core),profile_host=host,native=rt,scope=scope,workspace=source,repo_id='local',state_dir=root,execution_profiles={'inherit':{'source_profile':'default'}})
app=App(services=options['services']); app.set_auth_provider(lambda _:auth); register(app)
def request(method, suffix, body=None):
    status, data=app.handle(Request(method,'/api/features/workshop_redo/'+suffix,{}, {},json=body))
    assert status==200,(status,data)
    return data
def snap(): return request('GET','tasks')
def event(attempt, name, kind, **kw):
    rt.record_native_event(dict(event_id=name,attempt_id=attempt['attempt_id'],native_ref=attempt['native_ref'],native_seq=1,kind=kind,evidence_ref='controlled',**kw))
    run(rt.pump())
try:
    initial=snap()
    event(a,'start','execution_started'); started=snap()
    body=dict(task_id=tid,attempt_id=a['attempt_id'],expected_version=started['revision'],request_key='collect')
    pending=request('POST','collect',body); assert pending['status']=='pending'
    event(a,'finish','execution_finished',receipt_id='receipt',result_ref='mimi-00000000000000000000000000000000:result',basis=a['basis'],receipt={'results':[{'status':'completed','summary':'controlled result'}]})
    finished=snap(); collected=request('POST','collect',body)
    assert collected['status']=='collected'
    assert request('POST','collect',body)==collected
    event(a,'quiet','execution_quiet'); quiet=snap()
    redo_body=dict(task_id=tid,attempt_id=a['attempt_id'],expected_version=quiet['revision'],request_key='redo')
    redo=request('POST','redo',redo_body)
    for _ in range(8):
        if redo['status']!='pending': break
        run(rt.pump())
        new_id=store.get('tasks',tid)['current_attempt']
        new=store.get('attempts',new_id)
        if new_id!=a['attempt_id'] and new.get('native_ref'):
            event(new,'start-redo','execution_started')
        redo=request('POST','redo',redo_body)
    assert redo['status']=='started',(redo,store.get('tasks',tid),store.all('actions'))
    run(rt.pump()); new=store.get('attempts',redo['attempt_id'])
    redone=snap()
    print(json.dumps(dict(initial=initial,started=started,pending=pending,finished=finished,collected=collected,redo=redo,redone=redone)))
finally:
    cleanup(); run(rt.close()); loop.call_soon_threadsafe(loop.stop); thread.join(5); loop.close(); conn.close(); core.close()
`;
  const runtimePython = path.join(os.homedir(), 'Dev/vnext18-runtime/venv/bin/python');
  const python = process.env.PYTHON || (fs.existsSync(runtimePython) ? runtimePython : 'python3');
  const result = spawnSync(python,
    ['-B', '-c', script, temp], {cwd:REPO_ROOT, encoding:'utf8', timeout:30000,
      env:{...process.env, TMPDIR:temp, PYTHONDONTWRITEBYTECODE:'1'}});
  assert.ifError(result.error);
  assert.equal(result.status, 0, result.stderr || result.stdout || `Python exited with ${result.signal}`);
  return JSON.parse(result.stdout);
}

test('6. actual native routes → mounted workshop consumer: collect, redo, replay and scope', async t => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'v18-beam-flow-'));
  t.after(() => fs.rmSync(temp, {recursive:true,force:true}));
  const flow = nativeProductFlow(temp);
  const storageDescriptor=Object.getOwnPropertyDescriptor(globalThis,'sessionStorage'), stored=new Map();
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{getItem:key=>stored.get(key),setItem:(key,value)=>stored.set(key,value)}});
  t.after(()=>{if(storageDescriptor)Object.defineProperty(globalThis,'sessionStorage',storageDescriptor);else delete globalThis.sessionStorage;});
  resetBeamHistory();
  const env=createBeamTestEnv(), doc=env.document;
  const lanes=new env.FakeEl('div'), head=new env.FakeEl('div');
  lanes.setAttribute('class','lanes');head.setAttribute('class','lhead');
  let trunk=new env.FakeEl('i'); head.append(trunk);lanes.append(head);env.body.append(lanes);
  let rows=[], html='', current=flow.initial, receipt=flow.pending, unavailable=false;
  const ports={view:'c0',panelSub:null}, listeners=new Map();
  // Endpoint nodes come only from the feature's real tasksHTML projection.
  const slot={dataset:{},querySelector:()=>null,querySelectorAll:()=>[],
    set innerHTML(value){
      html=value; for(const row of rows) row.remove(); rows=[];
      for(const match of value.matchAll(/data-task-id="([^"]*)" data-attempt-id="([^"]*)"/g)) {
        const row=new env.FakeEl('button'), node=new env.FakeEl('i');
        row.dataset={taskId:match[1],attemptId:match[2]};
        node._rect={left:500,right:508,top:100,bottom:108,width:8,height:8};
        row.append(node);
        row.querySelector=sel=>sel==='.nd'?node:null; lanes.append(row); rows.push(row);
      }
    },get innerHTML(){return html;}};
  doc.querySelector=sel=>sel==='.lanes .lhead i'?trunk:sel.startsWith('link')?{}:null;
  doc.querySelectorAll=sel=>sel==='.lanes .lane[data-task-id]'?rows:[];
  const body={ownerDocument:doc,querySelector:()=>slot};
  const ctx={auth:{authenticated:true,principal:'owner',profile:'default'},slots:{'p-body':body},
    prototype:{get:k=>ports[k],set:(k,v)=>ports[k]=v},ui:{refresh(){},toast(){}},
    http:async (_url,opts)=>{if(unavailable)throw Error('offline'); return opts?.method==='POST'?receipt:current;},
    on:(name,fn)=>{if(!listeners.has(name))listeners.set(name,new Set());listeners.get(name).add(fn);return()=>listeners.get(name).delete(fn);},
    emit:(name,data)=>{for(const fn of listeners.get(name)||[])fn(data);}};
  let cleanup=await workshopRedo.mount(ctx);
  t.after(()=>{cleanup();resetBeamHistory();});
  assert.equal(getActiveBeamCount(),0,'cold initial snapshot');
  current=flow.started;
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),1,'actual execution_started reaches lane SVG');
  const first=env.body.querySelectorAll('.beam-svg')[0];
  assert.equal(first.dataset.beamKey.includes(flow.started.events[0].event_id), true);
  assert.equal(stored.size,0,'SVG creation does not consume durable dedupe');
  const beamBodyPath = svg => svg?.children?.[1]?.children?.[2]?.getAttribute('d') ?? svg?.children?.[2]?.getAttribute('d');
  assert.equal(beamBodyPath(first), buildTaperedBeamPaths(trunk._rect,rows[0].children[0]._rect,0.08).bodyPath, 'dispatch geometry starts at coordinator');
  // Actual rerender regression: remove BOTH real endpoints before the first rAF.
  const detachedTarget=rows[0].children[0], detachedTrunk=trunk;
  trunk.remove(); trunk=new env.FakeEl('i'); head.append(trunk);
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(detachedTarget.isConnected,false);
  assert.equal(detachedTarget.getBoundingClientRect().width,0);
  assert.equal(detachedTrunk.isConnected,false);
  let elapsed=0, previousPath=beamBodyPath(first);
  for (const dt of [7,53,90,150]) {
    elapsed+=dt;
    rows[0].children[0]._rect={left:500+elapsed,right:508+elapsed,top:100,bottom:108,width:8,height:8};
    env.view.dispatchEvent(new Event('resize'));
    env.stepRaf(dt);
    assert.equal(getActiveBeamCount(),1,`flight survives at ${elapsed}ms`);
    assert.equal(first.isConnected,true);
    const actual=beamBodyPath(first);
    assert.equal(actual,buildTaperedBeamPaths(trunk._rect,rows[0].children[0]._rect,elapsed/900).bodyPath);
    if(elapsed>=60) {assert.notEqual(actual,'');assert.notEqual(actual,previousPath);}
    previousPath=actual;
    await workshopRedo.actions['workshop:refresh']({},ctx);
  }
  assert.ok([...stored.values()].some(value=>value.includes(flow.started.events[0].event_id)),'dedupe stored after visible frames');
  env.stepRaf(1000);
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),0,'duplicate snapshot does not replay');
  await workshopRedo.actions['task:collect']({id:flow.collected.task_id},ctx);
  assert.equal(getActiveBeamCount(),0,'pending receipt is no return');
  current=flow.finished; receipt=flow.collected;
  await workshopRedo.actions['task:collect']({id:flow.collected.task_id},ctx);
  assert.equal(getActiveBeamCount(),1,'actual collect receipt reaches return SVG');
  assert.equal(beamBodyPath(env.body.querySelectorAll('.beam-svg').at(-1)), buildTaperedBeamPaths(rows[0].children[0]._rect,trunk._rect,0.08).bodyPath, 'collection geometry returns from exact lane');
  env.stepRaf(100); env.stepRaf(100); env.stepRaf(1000);
  await workshopRedo.actions['task:collect']({id:flow.collected.task_id},ctx);
  assert.equal(getActiveBeamCount(),0,'same collection operation deduplicates');
  unavailable=true;
  await workshopRedo.actions['workshop:refresh']({},ctx);
  unavailable=false; current={...flow.redone,events:[...flow.redone.events].reverse()};
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),1,'recovered new attempt reaches exact new lane');
  assert.match(env.body.querySelectorAll('.beam-svg').at(-1).dataset.beamKey,new RegExp(flow.redo.attempt_id));
  env.stepRaf(1000);
  cleanup(); cleanup=await workshopRedo.mount(ctx);
  assert.equal(getActiveBeamCount(),0,'remount suppresses all historical events');
  current={...flow.redone,revision:flow.redone.revision+1,events:[...flow.redone.events,
    {...flow.redone.events.at(-1),seq:99,event_id:'foreign',scope:{principal:'other',profile:'default'}}]};
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),0,'foreign principal suppressed');
  current={...current,revision:current.revision+1,events:[...current.events,
    {...flow.started.events[0],seq:100,event_id:'stale-attempt'}]};
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),0,'old attempt cannot target new attempt DOM');
  current={...current,revision:current.revision+1,events:[...current.events,
    {...flow.redone.events.at(-1),seq:101,event_id:'off-view'}]};
  ports.view='mimi';
  await workshopRedo.actions['workshop:refresh']({},ctx);
  ports.view='c0';
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),0,'off-view event is consumed without later catch-up');
  // A missing endpoint must remain retryable, despite advancement of the event cursor.
  current={...current,revision:current.revision+1,events:[...current.events,
    {...flow.redone.events.at(-1),seq:102,event_id:'retry-unpainted'}]};
  trunk.remove();
  await workshopRedo.actions['workshop:refresh']({},ctx);
  env.stepRaf(1500);
  assert.equal(getActiveBeamCount(),0);
  assert.ok(![...stored.values()].some(value=>value.includes('retry-unpainted')));
  head.append(trunk);
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),1,'unpainted event is retryable on same snapshot');
  env.stepRaf(100);env.stepRaf(100);
  assert.ok([...stored.values()].some(value=>value.includes('retry-unpainted')));
  ctx.emit('shell:view');
  assert.equal(getActiveBeamCount(),0,'view change aborts current flight immediately');
  assert.equal(env.stats().pendingRafs,0);
  // An already-pending missing endpoint becoming clipped is suppressed for good.
  current={...current,events:[...current.events,
    {...flow.redone.events.at(-1),seq:103,event_id:'clipped-no-replay'}]};
  trunk.remove();
  await workshopRedo.actions['workshop:refresh']({},ctx);env.stepRaf(1500);
  trunk._rect={left:40,right:48,top:3989,bottom:3997,width:8,height:8};head.append(trunk);
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),0,'offscreen source cannot launch');
  trunk._rect={left:40,right:48,top:100,bottom:108,width:8,height:8};
  await workshopRedo.actions['workshop:refresh']({},ctx);env.stepRaf(1600);
  assert.equal(getActiveBeamCount(),0,'clipped retry is removed without replay');
  assert.ok(![...stored.values()].some(value=>value.includes('clipped-no-replay')));
  current={...current,events:[...current.events,
    {...flow.redone.events.at(-1),seq:104,event_id:'same-list-positive'}]};
  // A globally selected header in another list must never become this source.
  const wrong=new env.FakeEl('i');env.body.append(wrong);
  wrong._rect={left:1000,right:1008,top:100,bottom:108,width:8,height:8};
  const query=doc.querySelector;doc.querySelector=sel=>sel==='.lanes .lhead i'?wrong:query(sel);
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),1);
  const local=env.body.querySelectorAll('.beam-svg').at(-1);
  assert.equal(beamBodyPath(local),buildTaperedBeamPaths(trunk._rect,rows[0].children[0]._rect,0.08).bodyPath);
  env.stepRaf(60);env.stepRaf(60);
  rows[0].children[0]._rect.top=4578;rows[0].children[0]._rect.bottom=4586;
  env.stepRaf(16);assert.equal(getActiveBeamCount(),0,'midflight target leaves viewport');
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),0,'painted event does not replay');
  doc.querySelector=query;
  console.log(JSON.stringify({boundary:'CONTROLLED_NATIVE_PRODUCT_ROUTES_MINIMAL_DOM',
    tasks:flow.redone.tasks.length,attempts:flow.redone.attempts.length,
    events:[flow.initial.events.length,flow.started.events.length,flow.finished.events.length,flow.redone.events.length],
    collected:flow.collected.status,redo:flow.redo.status}));
});

test('7. actual event page is forwarded by workshop controller', async () => {
  const messages=[];
  const controller=createController({auth:{},prototype:{set(){}},
    http:async url=>url.includes('/events?')?{events:[{seq:1,event_id:'event'}]}:{repo_id:'r',tasks:[],attempts:[],workers:[]},
    emit:(name,data)=>messages.push([name,data])},{repoId:'r'});
  await controller.refresh();
  assert.deepEqual(messages.map(([name])=>name),['workshop:snapshot','workshop:events']);
  assert.equal(messages[1][1].events[0].event_id,'event');
  controller.dispose();
});


test('8. tracked beam resolves live geometry across frames and fences scope, cancel and motion modes', () => {
  for (const theme of ['mist-blue','quiet-violet']) {
    resetBeamHistory();
    const env=createBeamTestEnv(), doc=env.document;
    doc.documentElement.dataset.colorTheme=theme;
    let from=new env.FakeEl('i'), to=new env.FakeEl('i'), allowed=true, paints=0, finishes=0;
    const signal=new AbortController();
    env.body.append(from,to);
    to._rect={left:500,right:508,top:100,bottom:108,width:8,height:8};
    trackedBeam(doc,()=>[from,to],{signal:signal.signal,scopeOk:()=>allowed,dedupeKey:theme,
      onPaint:()=>paints++,onFinish:()=>finishes++});
    const svg=env.body.querySelectorAll('.beam-svg')[0];
    from.remove();to.remove();
    from=new env.FakeEl('i');to=new env.FakeEl('i');env.body.append(from,to);
    let elapsed=0,last='';
    for(const dt of [11,49,90,150]) {
      elapsed+=dt;
      to._rect={left:500+elapsed,right:508+elapsed,top:100,bottom:108,width:8,height:8};
      env.view.dispatchEvent(new Event('resize'));
      env.stepRaf(dt);
      assert.ok(svg.isConnected,theme);
      const d=svg.children[1].children[2].getAttribute('d');
      assert.equal(d,buildTaperedBeamPaths(from._rect,to._rect,elapsed/900).bodyPath);
      if(elapsed>=60) {assert.notEqual(d,'');assert.notEqual(d,last);}
      last=d;
    }
    assert.equal(paints,1);
    allowed=false;env.stepRaf(16);
    assert.equal(svg.isConnected,false);assert.equal(finishes,1);
    assert.equal(getActiveBeamCount(),0);assert.equal(env.stats().pendingRafs,0);
    allowed=true;
    trackedBeam(doc,()=>[from,to],{signal:signal.signal});
    signal.abort();assert.equal(getActiveBeamCount(),0);assert.equal(env.stats().pendingRafs,0);
    for(const mode of ['performance','reduced','hidden']) {
      doc.documentElement.dataset.presentationMode=mode==='performance'?'performance':'normal';
      env.setReducedMotion(mode==='reduced');doc.hidden=mode==='hidden';
      trackedBeam(doc,()=>[from,to],{onPaint:()=>paints++});
      assert.equal(getActiveBeamCount(),0);assert.equal(env.stats().pendingRafs,0);
    }
    assert.equal(paints,1);
  }
});

test('9. missing/zero geometry does not consume a beam before paint; pending frame work cancels', () => {
  resetBeamHistory();
  const env=createBeamTestEnv(),doc=env.document,signal=new AbortController();
  let to=null,paints=0;
  const from=new env.FakeEl('i');env.body.append(from);
  trackedBeam(doc,()=>[from,to],{signal:signal.signal,onPaint:()=>paints++});
  env.stepRaf(16);assert.equal(paints,0);assert.equal(getActiveBeamCount(),0);
  to=new env.FakeEl('i');env.body.append(to);to._rect.width=0;
  env.stepRaf(16);assert.equal(paints,0);assert.equal(getActiveBeamCount(),0);
  to._rect={left:500,right:508,top:100,bottom:108,width:8,height:8};
  env.stepRaf(16);assert.equal(getActiveBeamCount(),1);assert.equal(paints,0);
  env.stepRaf(60);env.stepRaf(60);assert.equal(paints,1);
  signal.abort();assert.equal(getActiveBeamCount(),0);assert.equal(env.stats().pendingRafs,0);
});


test('viewport and nested scroll clipping suppress offscreen flights without consuming paint', () => {
  for (const theme of ['mist-blue','quiet-violet']) {
    for (const endpoint of [0,1]) {
      for (const hidden of [
        {left:40,top:4578}, {left:40,top:3989}, {left:1440,top:40},
        {left:-8,top:40}, {left:40,top:-8}, {left:40,top:1000},
      ]) {
        resetBeamHistory();
        const env=createBeamTestEnv(),doc=env.document;
        env.view.innerWidth=1440;env.view.innerHeight=1000;
        doc.documentElement.dataset.colorTheme=theme;
        const nodes=[new env.FakeEl('i'),new env.FakeEl('i')];env.body.append(...nodes);
        nodes[endpoint]._rect={...hidden,right:hidden.left+8,bottom:hidden.top+8,width:8,height:8};
        let paints=0,reason;
        trackedBeam(doc,()=>nodes,{onPaint:()=>paints++,onFinish:(_painted,why)=>reason=why});
        env.stepRaf(60);env.stepRaf(60);
        assert.equal(getActiveBeamCount(),0);assert.equal(paints,0);assert.equal(reason,'clipped');
        assert.equal(env.stats().pendingRafs,0);
      }
    }
    for (const overflow of ['auto','scroll','hidden','clip']) {
      resetBeamHistory();
      const env=createBeamTestEnv(),doc=env.document;
      const outer=new env.FakeEl('div'),inner=new env.FakeEl('div');
      outer.style.overflow=overflow;outer._rect={left:20,top:20,right:320,bottom:220,width:300,height:200};
      outer.clientLeft=2;outer.clientTop=2;outer.clientWidth=296;outer.clientHeight=196;
      inner.style.overflow='auto';inner._rect={left:10,top:10,right:600,bottom:600,width:590,height:590};
      inner.clientWidth=590;inner.clientHeight=590;
      outer.append(inner);env.body.append(outer);
      const nodes=[new env.FakeEl('i'),new env.FakeEl('i')];inner.append(...nodes);
      nodes[0]._rect={left:40,top:50,right:48,bottom:58,width:8,height:8};
      nodes[1]._rect={left:250,top:100,right:258,bottom:108,width:8,height:8};
      let paints=0,reason;
      trackedBeam(doc,()=>nodes,{onPaint:()=>paints++,onFinish:(_painted,why)=>reason=why});
      env.stepRaf(60);env.stepRaf(60);assert.equal(paints,1,'visible positive');
      // No scroll event: per-frame ancestor reads must catch layout/clip changes.
      outer.clientHeight=20;
      env.stepRaf(16);
      assert.equal(getActiveBeamCount(),0,'midflight ancestor clip');assert.equal(reason,'clipped');
      outer.clientHeight=196;env.stepRaf(16);
      assert.equal(getActiveBeamCount(),0,'no automatic replay');assert.equal(paints,1);
      nodes[1]._rect={left:400,top:100,right:408,bottom:108,width:8,height:8};
      trackedBeam(doc,()=>nodes,{onPaint:()=>paints++});
      assert.equal(getActiveBeamCount(),0,'ancestor horizontal clip despite viewport visibility');
      assert.equal(paints,1);assert.equal(env.stats().pendingRafs,0);
    }
    for (const endpoint of [0,1]) {
      resetBeamHistory();const env=createBeamTestEnv(),nodes=[new env.FakeEl('i'),new env.FakeEl('i')];
      env.body.append(...nodes);let paints=0,reason;
      trackedBeam(env.document,()=>nodes,{onPaint:()=>paints++,onFinish:(_painted,why)=>reason=why});
      // display:none has a zero DOMRect in a real browser.
      nodes[endpoint].style.display='none';
      nodes[endpoint]._rect={left:0,right:0,top:0,bottom:0,width:0,height:0};
      env.stepRaf(16);assert.equal(getActiveBeamCount(),0);assert.equal(paints,0);
      assert.equal(reason,'clipped');assert.equal(env.stats().pendingRafs,0);
    }
    resetBeamHistory();
    {
      const env=createBeamTestEnv(),nodes=[new env.FakeEl('i'),new env.FakeEl('i')];
      env.body.append(...nodes);
      nodes[0]._rect={left:-4,top:30,right:4,bottom:38,width:8,height:8};
      const stop=trackedBeam(env.document,()=>nodes);
      const clipped={left:0,top:30,right:4,bottom:38,width:4,height:8};
      assert.equal(env.body.querySelectorAll('.beam-svg')[0].children[1].children[2].getAttribute('d'),
        buildTaperedBeamPaths(clipped,nodes[1]._rect,0.08).bodyPath,'geometry uses visible intersection');
      stop();assert.equal(getActiveBeamCount(),0);
    }
    for (const endpoint of [0,1]) {
      resetBeamHistory();const env=createBeamTestEnv(),nodes=[new env.FakeEl('i'),new env.FakeEl('i')];
      env.body.append(...nodes);let paints=0;
      trackedBeam(env.document,()=>nodes,{onPaint:()=>paints++});
      nodes[endpoint]._rect={left:40,top:3989,right:48,bottom:3997,width:8,height:8};
      env.stepRaf(16);assert.equal(getActiveBeamCount(),0);assert.equal(paints,0,'hide before paint');
      assert.equal(env.stats().pendingRafs,0);
    }
  }
});

test('9b. trackedBeam onPaint handles non-Array HTMLCollection packet children', () => {
  resetBeamHistory();
  const env = createBeamTestEnv();
  const nodes = [new env.FakeEl('i'), new env.FakeEl('i')];
  nodes[0]._rect = { left: 40, top: 200, right: 48, bottom: 208, width: 8, height: 8 };
  nodes[1]._rect = { left: 400, top: 100, right: 408, bottom: 108, width: 8, height: 8 };
  env.body.append(...nodes);
  const origCreateSvg = env.document.createElementNS.bind(env.document);
  env.document.createElementNS = (ns, tag) => {
    const el = origCreateSvg(ns, tag);
    if (tag === 'g') {
      const items = el.children;
      // Mimic DOM HTMLCollection: iterable with indexed access + length, but NO .some() method.
      const collection = {
        get length() { return items.length; },
        push(...args) {
          const n = items.push(...args);
          for (let i = 0; i < items.length; i++) collection[i] = items[i];
          return n;
        },
        [Symbol.iterator]() { return items[Symbol.iterator](); },
      };
      el.children = collection;
      el.append = (...args) => {
        for (const c of args) {
          if (c) { c.parentElement = el; c.isConnected = el.isConnected; collection.push(c); }
        }
      };
    }
    return el;
  };
  let paints = 0;
  const stop = trackedBeam(env.document, () => nodes, { onPaint: () => paints++ });
  env.stepRaf(60);
  env.stepRaf(60);
  assert.equal(paints, 1, 'onPaint must fire when packet.children is an HTMLCollection-like iterable');
  stop();
  assert.equal(getActiveBeamCount(), 0);
});

// Opt in with V18_REAL_BEAM_BROWSER=1. Isolated Chrome profile + file source
// over loopback CDP only: this is real layout/rAF regression, not native business replay.
test('10. real Chromium: V4.1 beam and activity motion across four theme combinations',
  {skip:process.env.V18_REAL_BEAM_BROWSER !== '1', timeout:60000}, async t => {
  const temp=fs.mkdtempSync(path.join(os.tmpdir(),'v18-real-beam-'));
  t.after(()=>fs.rmSync(temp,{recursive:true,force:true}));
  const chrome=spawn(process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    ['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking',
      '--disable-component-update','--disable-sync','--disable-extensions',
      '--disable-features=MediaRouter,OptimizationHints','--password-store=basic','--use-mock-keychain',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
      '--allow-file-access-from-files','--remote-debugging-port=0',`--user-data-dir=${temp}/profile`,'about:blank'],
    {stdio:['ignore','ignore','pipe']});
  let stderr='';
  let launchError;
  chrome.stderr.on('data',chunk=>stderr+=chunk);
  chrome.on('error',error=>{launchError=error;});
  let socket;
  t.after(()=>{
    socket?.close();chrome.kill();chrome.stderr.destroy();chrome.unref();
  });
  const portFile = path.join(temp, 'profile', 'DevToolsActivePort');
  for (let attempt = 0; !fs.existsSync(portFile) && attempt < 400; attempt += 1) {
    if (launchError || chrome.exitCode !== null) break;
    await delay(50);
  }
  assert.ifError(launchError);
  assert.ok(fs.existsSync(portFile), `Chrome CDP did not start: ${stderr}`);
  const [port] = fs.readFileSync(portFile, 'utf8').split('\n');
  const pages = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  socket = new WebSocket(pages.find(page => page.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once:true});
    socket.addEventListener('error', reject, {once:true});
  });
  let seq=0;
  const pending=new Map();
  socket.addEventListener('message', event => {
    const message=JSON.parse(event.data),waiter=pending.get(message.id);
    if(waiter){pending.delete(message.id);message.error?waiter.reject(Error(JSON.stringify(message.error))):waiter.resolve(message.result);}
  });
  socket.addEventListener('close', () => {
    for (const waiter of pending.values()) waiter.reject(Error('Chrome CDP closed: '+stderr));
    pending.clear();
  });
  const cdp=(method,params={})=>new Promise((resolve,reject)=>{
    const id=++seq;
    const timer=setTimeout(()=>{pending.delete(id);reject(Error('CDP timeout: '+method+'; '+stderr));},15000);
    pending.set(id,{resolve:value=>{clearTimeout(timer);resolve(value);},reject:error=>{clearTimeout(timer);reject(error);}});
    socket.send(JSON.stringify({id,method,params}));
  });
  const origin=pathToFileURL(FRONTEND_DIR).href;
  const themeMatrix = ['mist-blue', 'quiet-violet'].flatMap(theme => ['light', 'dark'].map(appearance => [theme, appearance]));
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
  await cdp('Emulation.setEmulatedMedia', {features:[{name:'prefers-reduced-motion', value:'no-preference'}]});
  await cdp('Page.navigate',{url:origin+'/web/shared/ui/motion.js'});
  // Runtime.evaluate below imports the fixed candidate's actual ES modules.
  const result=await cdp('Runtime.evaluate',{awaitPromise:true,returnByValue:true,expression:`(async()=>{
    const {trackedBeam}=await import('${origin}/web/shared/ui/motion.js');
    const {getActiveBeamCount}=await import('${origin}/web/shared/workshop/beam.js');
    const style=document.createElement('link');style.rel='stylesheet';style.href='${origin}/web/shared/workshop/lanes.css';document.head.append(style);
    await new Promise((resolve,reject)=>{style.onload=resolve;style.onerror=reject;});
    const frame=()=>new Promise(requestAnimationFrame), results=[];
    for(const [theme, appearance] of ${JSON.stringify(themeMatrix)}){
      document.documentElement.dataset.colorTheme=theme;
      document.documentElement.dataset.theme=appearance;
      document.documentElement.dataset.presentationMode='normal';
      const host=document.createElement('div');document.body.append(host);
      const render=x=>{host.innerHTML='<i style="position:fixed;left:40px;top:200px;width:8px;height:8px"></i><i style="position:fixed;left:'+x+'px;top:100px;width:8px;height:8px"></i>';};
      render(500);let painted=0;
      const abort=new AbortController();
      trackedBeam(document,()=>[...host.children],{durationMs:2400,signal:abort.signal,onPaint:()=>painted++});
      const svg=document.querySelector('.beam-svg'), old=[...host.children];render(520);
      const samples=[];
      for(let i=0;i<12;i++){
        await frame();
        if(i===4)render(620);
        const box=svg.getBoundingClientRect(),bodyNode=svg.children[1].children[2],d=bodyNode.getAttribute('d');
        samples.push({connected:svg.isConnected,width:box.width,height:box.height,d,
          opacity:Number(getComputedStyle(svg).opacity),color:getComputedStyle(bodyNode).fill});
      }
      const stops = [...svg.querySelectorAll('linearGradient')][2].querySelectorAll('stop');
      results.push({theme, appearance, stopColors:[...stops].map(stop=>stop.getAttribute('stop-color')),
        detached:old.every(node=>!node.isConnected&&node.getBoundingClientRect().width===0),painted,samples});
      abort.abort();host.remove();
      if(getActiveBeamCount()!==0)throw Error('flight leaked');
    }
    const clipping=[];
    for(const theme of ['mist-blue','quiet-violet']) {
      document.documentElement.dataset.colorTheme=theme;
      const host=document.createElement('div');
      host.style.cssText='position:fixed;left:20px;top:20px;width:700px;height:400px;overflow:auto';
      host.innerHTML='<div style="position:relative;width:1400px;height:5000px"><i style="position:absolute;left:40px;top:40px;width:8px;height:8px"></i><i style="position:absolute;left:400px;top:140px;width:8px;height:8px"></i></div>';
      document.body.append(host);
      const nodes=[...host.querySelectorAll('i')];let painted=0;
      const options={onPaint:()=>painted++};
      for(const index of [0,1]) {
        const saved=nodes[index].style.top;
        nodes[index].style.top=(index===0?3989:4578)+'px';
        trackedBeam(document,()=>nodes,options);await frame();
        if(getActiveBeamCount()!==0||painted!==0)throw Error('offscreen endpoint painted');
        nodes[index].style.top=saved;
      }
      // Both rectangles are in the viewport, but the scrollport clips the target.
      host.style.height='80px';trackedBeam(document,()=>nodes,options);await frame();
      if(getActiveBeamCount()!==0||painted!==0)throw Error('scroll clipping ignored');
      host.style.height='400px';
      trackedBeam(document,()=>nodes,options);
      for(let i=0;i<8;i++)await frame();
      if(painted!==1||getActiveBeamCount()!==1)throw Error('visible positive failed');
      // Changing clip geometry without dispatching scroll must stop the next frame.
      host.style.height='80px';await frame();
      if(getActiveBeamCount()!==0)throw Error('midflight clipping leaked');
      host.style.height='400px';for(let i=0;i<3;i++)await frame();
      if(getActiveBeamCount()!==0||painted!==1||host.scrollTop!==0||host.scrollLeft!==0)throw Error('replay or forced scroll');
      clipping.push({theme,offscreenSuppressed:2,scrollClipSuppressed:1,visiblePaints:painted,midflightStopped:true,scrollTop:host.scrollTop,scrollLeft:host.scrollLeft});
      host.remove();
    }
    return {results,clipping};
  })()`});
  assert.equal(result.exceptionDetails,undefined,JSON.stringify(result.exceptionDetails));
  assert.equal(result.result.value.results.length,4);
  for(const item of result.result.value.results){
    assert.equal(item.detached,true);assert.equal(item.painted,1);
    assert.equal(item.samples.length,12);
    assert.ok(item.samples.every(sample=>sample.connected&&sample.width>0&&sample.height>0),
      `${item.theme} ${item.appearance} frames: ${JSON.stringify(item.samples.map(({connected,width,height})=>({connected,width,height})))}`);
    const visible=item.samples.filter(sample=>sample.opacity>0&&sample.d.endsWith(' Z'));
    assert.ok(visible.length>=8,JSON.stringify(item));
    assert.ok(new Set(visible.map(sample=>sample.d)).size>=8);
    const palette = computeLayerPalette(OPTICAL_LAYER_SPECS[2], item.theme, item.appearance === 'dark');
    assert.deepEqual(item.stopColors, palette.stopColors, `${item.theme} ${item.appearance} gradient`);
    console.log(JSON.stringify({boundary:'REAL_CHROMIUM_LAYOUT_SYNTHETIC_ENDPOINTS',theme:item.theme,
      appearance:item.appearance,connectedFrames:item.samples.length,visibleFrames:visible.length,movingPaths:new Set(visible.map(sample=>sample.d)).size,
      color:visible[0].color}));
  }
  assert.equal(result.result.value.clipping.length,2);
  console.log(JSON.stringify({boundary:'REAL_CHROMIUM_SYNTHETIC_CLIPPING',checks:result.result.value.clipping}));

  const activityStyles = await cdp('Runtime.evaluate', {awaitPromise:true, expression:`Promise.all(
    ['web/styles/base.css', 'web/shared/activity/activity.css', 'web/styles/mimi-rebuild.css'].map(path =>
      new Promise((resolve, reject) => {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = '${origin}/' + path;
        link.onload = () => resolve();
        link.onerror = () => reject(Error('Could not load ' + path));
        document.head.append(link);
      }))
  )`});
  assert.equal(activityStyles.exceptionDetails, undefined, JSON.stringify(activityStyles.exceptionDetails));

  for (const motion of ['no-preference', 'reduce']) {
    await cdp('Emulation.setEmulatedMedia', {features:[{name:'prefers-reduced-motion', value:motion}]});
    const activity = await cdp('Runtime.evaluate', {awaitPromise:true, returnByValue:true, expression:`(async () => {
      const {renderActivity} = await import('${origin}/web/shared/activity/index.js');
      const {trackedBeam} = await import('${origin}/web/shared/ui/motion.js');
      const {getActiveBeamCount} = await import('${origin}/web/shared/workshop/beam.js');
      const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
      const host = document.createElement('div');
      document.body.append(host);
      const results = [];
      for (const [theme, appearance] of ${JSON.stringify(themeMatrix)}) {
        Object.assign(document.documentElement.dataset, {colorTheme:theme, theme:appearance});
        const activities = ['reasoning', 'tool'].map(type => renderActivity({
          activity_id:type, type, status:'running', title:type === 'tool' ? 'Search' : 'Thinking',
        }, host, {locale:'en'}));
        const cards = activities.map(({element}) => {
          const title = getComputedStyle(element.querySelector('.act-title'));
          const status = element.querySelector('.act-status-pill');
          const spinner = element.querySelector('.act-spinner-dot, .act-spinner-rotor');
          return {
            shimmer:title.animationName, textColor:title.color, textFill:title.webkitTextFillColor,
            spinner:getComputedStyle(spinner).animationName, statusColor:getComputedStyle(status).color,
            statusText:status.textContent.trim(), border:getComputedStyle(element).borderTopColor,
          };
        });
        results.push({theme, appearance, cards});
        if (reduced) {
          let painted = false;
          const stop = trackedBeam(document, () => activities.map(item => item.element), {
            onPaint:() => { painted = true; },
          });
          await new Promise(requestAnimationFrame);
          if (painted || getActiveBeamCount() || document.querySelector('.beam-svg')) {
            stop();
            throw Error('Reduced-motion beam appeared: ' + theme + ' ' + appearance);
          }
        }
        for (const item of activities) item.destroy();
      }
      host.remove();
      return {reduced, results};
    })()`});
    assert.equal(activity.exceptionDetails, undefined, JSON.stringify(activity.exceptionDetails));
    const {reduced, results} = activity.result.value;
    assert.equal(reduced, motion === 'reduce');
    assert.equal(results.length, 4);
    assert.equal(new Set(results.map(item => item.cards[0].statusColor)).size, 4);
    assert.equal(new Set(results.map(item => item.cards[0].border)).size, 4);
    for (const {cards} of results) {
      assert.deepEqual(cards.map(card => card.shimmer), Array(2).fill(reduced ? 'none' : 'act-shimmer-sweep'));
      assert.deepEqual(cards.map(card => card.spinner), reduced ? ['none', 'none'] : ['act-dot-fade', 'act-spin']);
      assert.ok(cards.every(card => card.statusText && card.statusColor === cards[0].statusColor));
      if (reduced) {
        assert.ok(cards.every(card => card.textColor !== 'rgba(0, 0, 0, 0)' && card.textFill === card.textColor));
      }
    }
  }
});
