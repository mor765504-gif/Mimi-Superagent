import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import feature from '../../../web/features/mimi_feed_source/feature.js';
import { contentId, detailHTML, listHTML, prototypeItem, feedItem } from '../../../web/shared/feed/content.js';

const item = {
  content_id: contentId('ai_daily', 'https://example.com/x'), provider: 'ai_daily',
  native_key: 'https://example.com/x', url: 'https://example.com/x', title: '<source title>',
  summary: 'actual summary', author: null, published_at: null, points: [], freshness: 'unknown',
  fetched_at: null, as_of: '2026-10-26T00:00:00Z', provenance: { provider: 'ai_daily', issue_url: 'https://daily.juya.uk/issues/test/' },
};
function setup(dispatch, sourceItem = item) {
  const values = { FEED: [{ id: 'sample-must-go' }], panelSub: null, view: 'mimi' };
  const emissions = [], calls = [];
  const ctx = {
    auth: { authenticated: true, principal: 'test-alice', allowed_sessions: ['session-1'] },
    slots: {}, root: { ownerDocument: { defaultView: {} } },
    async http(path) { calls.push(path); return path.endsWith('/items') ? { items: [sourceItem], sources: [] } : { item: sourceItem }; },
    prototype: { get: name => values[name], set(name, value) { values[name] = value; }, call(name) { return name === 'isMimiView' ? true : undefined; } },
    dispatch, emit(name, payload) { emissions.push({ name, payload }); }, on() { return () => {}; },
  };
  return { ctx, values, emissions, calls };
}

test('stable ID and render unknown fields, safe original link, escaped content', () => {
  assert.equal(contentId('bilibili', 'BV1abc'), 'feed:bilibili:BV1abc');
  assert.equal(contentId('ai_daily', "https://example.com/x?a='()!"), 'feed:ai_daily:https%3A%2F%2Fexample.com%2Fx%3Fa%3D%27%28%29%21');
  const html = detailHTML(item);
  assert.match(html, /作者未知/); assert.match(html, /发布时间未知/); assert.match(html, /来源未提供要点/);
  assert.match(html, /href="https:\/\/example.com\/x"/); assert.match(html, /&lt;source title&gt;/);
  assert.doesNotMatch(html, /昨夜|在 B 站打开/);
  assert.match(listHTML([item]), /新鲜度未知/);
  assert.throws(() => feedItem({ ...item, content_id: 'by-title' }));
  assert.throws(() => feedItem({ ...item, url: 'javascript:alert(1)' }));
});

test('mount discards prototype samples, detail uses actual adapter without mutating unread', async () => {
  const { ctx, values, calls } = setup();
  const cleanup = await feature.mount(ctx);
  assert.equal(values.FEED.length, 1);
  assert.equal(values.FEED[0].content_id, item.content_id);
  values.FEED[0].unread = true; values.FEED[0].rate = 'up';
  await feature.actions.feed({ id: item.content_id }, ctx);
  assert.equal(values.FEED[0].unread, true); assert.equal(values.FEED[0].rate, 'up');
  assert.match(calls.at(-1), /feed%3Aai_daily%3A/);
  assert.equal(values.panelSub, 'feed-source:' + item.content_id);
  await feature.actions['feed-refresh']({}, ctx);
  assert.equal(values.FEED[0].unread, true); assert.equal(values.FEED[0].rate, 'up');
  cleanup();
});

test('share calls U01 once, captures original view, preserves source and native receipt', async () => {
  let resolveSend, sent;
  const native = { session_id: 'session-1', message_id: 'user-message-1', run_id: 'run-1' };
  const { ctx, values, emissions } = setup((name, payload) => {
    assert.equal(name, 'chat:send'); sent = payload;
    return new Promise(resolve => { resolveSend = resolve; });
  });
  const cleanup = await feature.mount(ctx);
  const first = feature.actions.share({ id: item.content_id }, ctx);
  const duplicate = feature.actions.share({ id: item.content_id }, ctx);
  values.view = 'another-thread';
  await Promise.resolve();
  assert.equal(sent.view, 'mimi');
  assert.equal(sent.references[0].content_id, item.content_id);
  assert.equal(sent.references[0].provenance.issue_url, item.provenance.issue_url);
  assert.match(sent.value, /https:\/\/example.com\/x/);
  assert.match(sent.value, /content_id: feed:ai_daily:/);
  resolveSend(native);
  assert.deepEqual(await first, native); assert.deepEqual(await duplicate, native);
  assert.equal(emissions.filter(e => e.name === 'feed:shared').length, 1);
  cleanup();
});

test('cancel/error/missing receipt never emits share success; failed refresh is stale', async () => {
  const { ctx, values, emissions } = setup(async () => { throw new Error('session busy'); });
  const cleanup = await feature.mount(ctx);
  await assert.rejects(feature.actions.share({ id: item.content_id }, ctx), /session busy/);
  assert.equal(emissions.filter(e => e.name === 'feed:shared').length, 0);
  ctx.dispatch = async () => undefined;
  await assert.rejects(feature.actions.share({ id: item.content_id }, ctx), /真实会话消息回执/);
  ctx.http = async () => { throw Object.assign(new Error('down'), { status: 503 }); };
  await feature.actions['feed-refresh']({}, ctx);
  assert.equal(values.FEED[0].freshness, 'stale');
  ctx.http = async () => { throw Object.assign(new Error('unauthorized'), { status: 401 }); };
  await feature.actions['feed-refresh']({}, ctx);
  assert.deepEqual(values.FEED, []);
  cleanup();
});

test('detail result does not hijack navigation after switching views', async () => {
  const { ctx, values } = setup();
  const cleanup = await feature.mount(ctx);
  let resolveDetail;
  ctx.http = () => new Promise(resolve => { resolveDetail = resolve; });
  const operation = feature.actions.feed({ id: item.content_id }, ctx);
  values.view = 'different-session-view';
  resolveDetail({ item }); await operation;
  assert.equal(values.panelSub, null);
  cleanup();
});

test('actual producer-shaped projection keeps Bilibili provenance through detail and U01 share boundary', async () => {
  const result = spawnSync(process.env.UI26_PYTHON || 'python3', ['-c', `
import json, os, sys, tempfile
from pathlib import Path
backend = Path(os.environ.get('UI26_BACKEND', '../backend')).resolve()
sys.path[:0] = [str(backend), str(backend/'tests/ui26/mimi_feed_source')]
from producer_artifacts import VERSION, write_artifacts
from adapters.ai_daily.ui26_feed import configured_service
with tempfile.TemporaryDirectory() as root:
    report, digest, text = write_artifacts(root)
    service = configured_service({'UI26_BILI_REPORTS_FILE': str(report),
        'UI26_BILI_RUNTIME_VERSION': VERSION, 'UI26_BILI_ARTIFACT_ROOT': root})
    print(json.dumps(service.snapshot({'authenticated': True, 'principal': 'action-test'})['items'][0]))
`], { cwd: new URL('../../../', import.meta.url), encoding: 'utf8', env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } });
  assert.equal(result.status, 0, result.stderr);
  const projected = JSON.parse(result.stdout);
  assert.equal(projected.title, '可复现研究方法');
  assert.equal(projected.author, '研究者甲');
  let sent;
  const { ctx, values, emissions } = setup(async (name, payload) => {
    assert.equal(name, 'chat:send'); sent = payload;
    throw new Error('isolated boundary: no send');
  }, projected);
  const cleanup = await feature.mount(ctx);
  await feature.actions.feed({ id: projected.content_id }, ctx);
  assert.deepEqual(values.FEED[0].provenance, projected.provenance);
  assert.deepEqual(values.FEED[0].points, ['保留失败证据', '标注来源范围']);
  await assert.rejects(feature.actions.share({ id: projected.content_id }, ctx), /isolated boundary/);
  assert.equal(sent.view, 'mimi');
  assert.equal(sent.references[0].content_id, 'feed:bilibili:BV1test123');
  assert.equal(sent.references[0].url, projected.url);
  assert.deepEqual(sent.references[0].provenance, projected.provenance);
  assert.equal(sent.references[0].provenance.artifact, 'digests/first.md');
  assert.equal(sent.references[0].provenance.report, 'reports.md');
  assert.ok(sent.value.includes(projected.url));
  assert.ok(sent.value.includes(projected.content_id));
  assert.equal(emissions.filter(e => e.name === 'feed:shared').length, 0);
  cleanup();
});
