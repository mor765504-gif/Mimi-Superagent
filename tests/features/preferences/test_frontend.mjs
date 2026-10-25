import test from 'node:test';
import assert from 'node:assert/strict';
import feature from '../../../web/features/preferences/feature.js';

function fixture({ saved = new Map(), http } = {}) {
  const classes = new Set(), calls = [], notices = [], events = [];
  const doc = {
    documentElement: { dataset: {} },
    defaultView: { localStorage: { getItem: key => saved.get(key) ?? null,
      setItem: (key, value) => saved.set(key, value) } },
    getElementById: () => null, querySelector: () => null,
    createElement: () => ({}), head: { appendChild() {} },
  };
  const values = { FONT: 'sys', FONTS: [{ id: 'sys' }, { id: 'round' }, { id: 'kai' }],
    PREFS: [{ id: 'p1', on: true }, { id: 'p2', on: true }, { id: 'p3', on: false }] };
  const ctx = { root: { ownerDocument: doc, dataset: {}, querySelector: () => null,
    classList: { contains: k => classes.has(k) } },
    prototype: { get: key => values[key], set: (key, value) => { values[key] = value; },
      call: (name, key, on) => {
        calls.push(name);
        if (name === 'setLayout') { on ? classes.add(key) : classes.delete(key); saved.set(key, on ? '1' : ''); }
      } },
    http, ui: { toast: text => notices.push(text) },
    on: () => () => {}, emit: (...args) => events.push(args) };
  return { ctx, doc, values, saved, calls, notices, events };
}
function preferences(version = 0, patch = {}) {
  return { version, timezone: 'Asia/Shanghai', consumers: {}, values: {
    off_peak_browsing_enabled: true, auto_collect_follow_enabled: true,
    proactive_suggestions_enabled: false, ...patch } };
}

test('native display hooks restore theme/font and current shell layout keys', async () => {
  const first = fixture({ http: async () => preferences() });
  await feature.mount(first.ctx);
  feature.actions.theme({}, first.ctx);
  feature.actions.font({ id: 'round' }, first.ctx);
  feature.actions['roster-toggle']({}, first.ctx);
  // The shell can change no-panel after the last display-save.
  first.saved.set('no-panel', '1');
  const next = fixture({ saved: first.saved, http: async () => preferences(2, { proactive_suggestions_enabled: true }) });
  await feature.mount(next.ctx);
  assert.equal(next.doc.documentElement.dataset.theme, 'dark');
  assert.equal(next.values.FONT, 'round');
  assert.equal(next.ctx.root.classList.contains('no-roster'), true);
  assert.equal(next.ctx.root.classList.contains('no-panel'), true);
  assert.equal(next.values.PREFS[2].on, true);
  assert.match(next.ctx.root.dataset.preferencesStatus, /已保存 v2.*等待下次消费者读取/);
});

test('own pref action saves exact boolean/version, reuses ambiguous request, and never fakes success', async () => {
  let fail = true;
  const requests = [];
  const f = fixture({ http: async (path, options) => {
    if (!options) return preferences();
    requests.push(structuredClone(options.body));
    if (fail) throw new Error('Connection lost after possible save');
    return { saved_version: 1, preferences: preferences(1, { off_peak_browsing_enabled: false }) };
  } });
  await feature.mount(f.ctx);
  await assert.rejects(feature.actions.pref({ id: 'p1' }, f.ctx), /Connection lost/);
  assert.equal(f.values.PREFS[0].on, true);
  assert.match(f.ctx.root.dataset.preferencesStatus, /未保存/);
  fail = false;
  await feature.actions.pref({ id: 'p1' }, f.ctx);
  assert.deepEqual(requests[0], requests[1]);
  assert.equal(requests[0].expected_version, 0);
  assert.deepEqual(requests[0].changes, { off_peak_browsing_enabled: false });
  assert.equal(f.values.PREFS[0].on, false);
  assert.match(f.ctx.root.dataset.preferencesStatus, /已保存 v1/);
});

test('stale version refreshes authority, reports conflict and requires new user intent', async () => {
  let gets = 0, patches = 0;
  const f = fixture({ http: async (path, options) => {
    if (!options) return preferences(gets++ === 0 ? 0 : 5, { auto_collect_follow_enabled: false });
    patches++;
    throw Object.assign(new Error('Version conflict'), { status: 409, code: 'VERSION_CONFLICT' });
  } });
  await feature.mount(f.ctx);
  await assert.rejects(feature.actions.pref({ id: 'p3' }, f.ctx), /Version conflict/);
  assert.equal(patches, 1);
  assert.equal(f.values.PREFS[2].on, false);
  assert.equal(f.values.PREFS[1].on, false);
  assert.match(f.ctx.root.dataset.preferencesStatus, /Version conflict/);
});

test('missing backend remains unavailable and malformed readback never becomes saved', async () => {
  let gets = 0;
  const f = fixture({ http: async () => {
    gets++;
    throw new Error('Core unavailable');
  } });
  await feature.mount(f.ctx);
  assert.match(f.ctx.root.dataset.preferencesStatus, /Core unavailable/);
  await assert.rejects(feature.actions.pref({ id: 'p1' }, f.ctx), /Core unavailable/);
  assert.equal(gets, 2);
  const malformed = fixture({ http: async () => ({ version: 1, values: {} }) });
  await feature.mount(malformed.ctx);
  assert.match(malformed.ctx.root.dataset.preferencesStatus, /回读格式错误/);
});
