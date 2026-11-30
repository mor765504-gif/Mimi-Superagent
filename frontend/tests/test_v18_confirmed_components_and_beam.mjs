import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {spawnSync} from 'node:child_process';
import workshopRedo from '../web/features/workshop_redo/feature.js';
import {createController} from '../web/features/workshop_hold_stop/feature.js';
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

test('3. Original Mimi Arc-Following Tapered Luminous Beam geometry & Lancer-inspired lifecycle', () => {
  const lanesCss = readRepo('frontend/web/shared/workshop/lanes.css');
  assert.match(lanesCss, /\.beam-svg\s*\{/);
  assert.match(lanesCss, /\.beam-body\s*\{/);
  assert.match(lanesCss, /\.beam-core\s*\{[^}]*fill:\s*#FFFFFF;/);
  assert.match(lanesCss, /:root\[data-color-theme="quiet-violet"\][\s\S]*?--beam-color:\s*#72246C;/);

  // Pure SVG tapered geometry math
  const rectA = { left: 20, right: 120, top: 300, bottom: 340, width: 100, height: 40 };
  const rectB = { left: 520, right: 620, top: 140, bottom: 180, width: 100, height: 40 };
  const geom = buildTaperedBeamPaths(rectA, rectB, 0.5);

  assert.ok(geom.bodyPath.startsWith('M ') && geom.bodyPath.endsWith(' Z'));
  assert.ok(geom.corePath.startsWith('M ') && geom.corePath.endsWith(' Z'));
  assert.ok(geom.bloomPath.startsWith('M ') && geom.bloomPath.endsWith(' Z'));

  // Both ends taper cleanly to zero width; mid-section noticeably wider
  assert.equal(geom.bodySamples[0].halfWidth, 0);
  assert.equal(geom.bodySamples[geom.bodySamples.length - 1].halfWidth, 0);
  const maxBodyHalf = Math.max(...geom.bodySamples.map(s => s.halfWidth));
  assert.ok(maxBodyHalf * 2 >= 3.8, `Expected wide mid-body >= 3.8px, got ${maxBodyHalf * 2}`);

  // Short pure-white inner core embedded inside wider colored body
  assert.equal(geom.coreSamples[0].halfWidth, 0);
  assert.equal(geom.coreSamples[geom.coreSamples.length - 1].halfWidth, 0);
  assert.ok(geom.coreStart > geom.sStart && geom.coreEnd < geom.sEnd);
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
  const dBefore = b1.children[2].getAttribute('d');
  dst1._rect = { left: 480, right: 580, top: 40, bottom: 80, width: 100, height: 40 };
  env.view.dispatchEvent(new Event('scroll'));
  env.stepRaf(300);
  const dAfter = b1.children[2].getAttribute('d');
  assert.notEqual(dAfter, dBefore, 'Dynamic endpoint tracking updates SVG path after scroll');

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
  const result = spawnSync(path.join(os.homedir(), 'Dev/vnext18-runtime/venv/bin/python'),
    ['-B', '-c', script, temp], {cwd:REPO_ROOT, encoding:'utf8', timeout:30000,
      env:{...process.env, TMPDIR:temp, PYTHONDONTWRITEBYTECODE:'1'}});
  assert.equal(result.status, 0, result.stderr || result.stdout);
  return JSON.parse(result.stdout);
}

test('6. actual native routes → mounted workshop consumer: collect, redo, replay and scope', async t => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'v18-beam-flow-'));
  t.after(() => fs.rmSync(temp, {recursive:true,force:true}));
  const flow = nativeProductFlow(temp);
  resetBeamHistory();
  const env=createBeamTestEnv(), doc=env.document;
  const trunk=new env.FakeEl('i'); env.body.append(trunk);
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
        row.querySelector=sel=>sel==='.nd'?node:null; env.body.append(row); rows.push(row);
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
  assert.ok(first.dataset.beamKey.includes(flow.started.events[0].event_id));
  assert.equal(first.children[2].getAttribute('d'), buildTaperedBeamPaths(trunk._rect,rows[0].children[0]._rect,0.16).bodyPath, 'dispatch geometry starts at coordinator');
  env.stepRaf(1000);
  await workshopRedo.actions['workshop:refresh']({},ctx);
  assert.equal(getActiveBeamCount(),0,'duplicate snapshot does not replay');
  await workshopRedo.actions['task:collect']({id:flow.collected.task_id},ctx);
  assert.equal(getActiveBeamCount(),0,'pending receipt is no return');
  current=flow.finished; receipt=flow.collected;
  await workshopRedo.actions['task:collect']({id:flow.collected.task_id},ctx);
  assert.equal(getActiveBeamCount(),1,'actual collect receipt reaches return SVG');
  assert.equal(env.body.querySelectorAll('.beam-svg').at(-1).children[2].getAttribute('d'), buildTaperedBeamPaths(rows[0].children[0]._rect,trunk._rect,0.16).bodyPath, 'collection geometry returns from exact lane');
  env.stepRaf(1000);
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
