import source from '/web/features/mimi_feed_source/feature.js';
import state from '/web/features/mimi_feed_state/feature.js';
import { listHTML } from '/web/shared/feed/content.js';
import { createEvents } from '/web/shared/ui/events.js';

const checks = [], responses = [], snapshots = [], toasts = [], events = [];
const body = document.querySelector('#p-body');
const data = { FEED: [], panelSub: null, view: 'mimi' };
const pause = () => new Promise(resolve => setTimeout(resolve, 0));
async function until(check) {
  for (let i = 0; i < 200; i++) { if (check()) return; await new Promise(resolve => setTimeout(resolve, 10)); }
  throw new Error('focused test wait timed out');
}
function check(name, condition) { checks.push({ name, pass: Boolean(condition) }); if (!condition) throw new Error(name); }
let visible = 1, hold = null, cleanupSource, cleanupState;
function gate() {
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  hold = { wait, release, received: false };
  return hold;
}
async function http(path, options = {}) {
  const response = await fetch(path, { method: options.method || 'GET',
    headers: { 'Content-Type': 'application/json' }, ...(options.body ? { body: JSON.stringify(options.body) } : {}) });
  const result = await response.json();
  if (path.includes('/mimi_feed_state/')) {
    responses.push({ path, status: response.status, request: options.body, result });
    const pending = hold;
    if (pending) { pending.received = true; await pending.wait; }
  }
  if (!response.ok) throw Object.assign(new Error(result.error.message), { status: response.status });
  if (path.endsWith('/mimi_feed_source/items')) return { ...result, items: result.items.slice(0, visible) };
  return result;
}
const ctx = { ...createEvents(), slots: { 'p-body': body }, root: document.documentElement,
  http, ui: { toast: message => toasts.push(message) },
  prototype: { get: key => data[key], set: (key, value) => { data[key] = value; }, call: name => name === 'isMimiView' },
};
ctx.on('feed:state', event => events.push(event));
const rows = () => [...body.querySelectorAll('[data-act="feed"]')];
function unknown(row, label) {
  check(label + ': explicit visible unknown, no read/unread marker',
    row.textContent.includes('已读状态未知') && !row.querySelector('.unread') && !row.querySelector('.read'));
  const status = row.querySelector('[data-read-state="unknown"]');
  check(label + ': accessible unknown status', status?.getAttribute('role') === 'img' && status.getAttribute('aria-label') === '已读状态未知');
  check(label + ': visible status has layout', status?.getBoundingClientRect().width > 0 && status.getBoundingClientRect().height > 0 && getComputedStyle(status).visibility === 'visible');
}
function known(row, unread, label) {
  const marker = row.querySelector(unread ? '.unread:not(.read)' : '.unread.read');
  check(label, Boolean(marker) && !row.querySelector('[data-read-state="unknown"]') && marker.getAttribute('aria-label') === (unread ? '未读' : '已读'));
}
function snapshot(phase) {
  snapshots.push({ phase, html: body.innerHTML, values: data.FEED.map(({ content_id, unread }) => ({ content_id, unread: unread ?? null })) });
}
try {
  cleanupSource = await source.mount(ctx);
  const initial = gate();
  const mounting = state.mount(ctx);
  await until(() => initial.received);
  check('U24 initial decoration is unset while actual Core response is withheld', data.FEED[0].unread === undefined && events.at(-1).known === false);
  snapshot('initial-before-hydration');
  unknown(rows()[0], 'initial pending');
  initial.release(); hold = null; cleanupState = await mounting; await pause();
  check('actual Core initial get response is null read_at', responses[0].status === 200 && responses[0].result.states[0].read_at === null);
  known(rows()[0], true, 'successful hydration renders known unread');
  const firstId = data.FEED[0].content_id;
  await state.actions['mark-read']({ id: firstId }, ctx);
  check('actual Core read receipt confirmed', responses.at(-1).result.applied === true && typeof responses.at(-1).result.states[0].read_at === 'string');
  known(rows()[0], false, 'known false remains read');
  visible = 2;
  const added = gate();
  await source.actions['feed-refresh']({}, ctx);
  await until(() => added.received);
  check('new source item remains undecorated until U24 accepts get', data.FEED.length === 2 && data.FEED[1].unread === undefined && events.at(-1).known === false);
  known(rows()[0], false, 'existing item remains read during new-item hydration');
  unknown(rows()[1], 'new item pending'); snapshot('new-before-hydration');
  added.release(); hold = null;
  await until(() => data.FEED[1].unread === true);
  known(rows()[1], true, 'new item successful hydration renders unread');
  check('stable IDs survive hydration and refresh', data.FEED[0].content_id === firstId && rows()[0].dataset.id === firstId);
  await http('/api/features/mimi_feed_source/test-state-control', { method: 'POST', body: { fail: true } });
  visible = 3;
  const failing = gate();
  await source.actions['feed-refresh']({}, ctx);
  await until(() => failing.received);
  unknown(rows()[2], 'failure pending');
  failing.release(); hold = null;
  await until(() => toasts.length > 0);
  check('failure is actual host HTTP 401, no success receipt', responses.at(-1).status === 401 && responses.at(-1).result.error.code === 'AUTH_REQUIRED');
  unknown(rows()[2], 'failed hydration');
  known(rows()[0], false, 'known read survives unrelated hydration failure');
  known(rows()[1], true, 'known unread survives unrelated hydration failure');
  check('U24 failure remains visible and controls remain available', document.querySelector('[data-feed-state-status]').textContent.includes('失败') && body.querySelector('[data-act="feed-refresh"]') && body.querySelector('[data-act="mark-read"]'));
  check('failed unknown is not guessed or changed', data.FEED[2].unread === undefined && events.at(-1).unread_count === null);
  snapshot('failed-hydration');
  // Unset/null and nonboolean inputs must never imply a known state.
  for (const value of [undefined, null, 0, 'false']) {
    const host = document.createElement('div'); host.innerHTML = listHTML([{ ...data.FEED[0], unread: value }]);
    check('nonboolean ' + String(value) + ' stays unknown', host.querySelector('[data-read-state="unknown"]') && !host.querySelector('.read') && !host.querySelector('.unread'));
  }
  window.u06Result = { status: 'PASS', evidence_level: 'actual U06/U24 modules and U24 HTTP/Core with temp SQLite; saved synthetic RSS, delayed actual responses and test-only auth loss; no deployed/live claim', checks, responses, snapshots, events, toasts };
} catch (error) {
  window.u06Result = { status: 'FAIL', error: error.message, stack: error.stack, checks, responses, snapshots, events, toasts };
} finally {
  hold?.release();
  cleanupState?.(); cleanupSource?.();
}
document.documentElement.dataset.u06Result = window.u06Result.status;
await fetch('/api/features/mimi_feed_source/test-result', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(window.u06Result) });
