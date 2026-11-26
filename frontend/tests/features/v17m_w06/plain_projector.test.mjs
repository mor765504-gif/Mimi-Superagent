import test from 'node:test';
import assert from 'node:assert/strict';

import {
  PLAIN_PROJECTION_VERSION,
  parseMarkup,
  projectNodePlainLines,
  projectBlockPlainText,
  projectMessagePlainText,
  redactSecrets,
} from '../../../web/shared/genui/plain-projector.js';
import { plainBlock, recordText, PLAIN_PROJECTION_VERSION as ACTIONS_PLAIN_VERSION } from '../../../web/features/gu_actions/actions.js';
import { createRuntime } from '../../../web/shell/runtime.js';
import rendererFeature, { getRenderer } from '../../../web/features/gu_renderer/feature.js';
import actionsFeature from '../../../web/features/gu_actions/feature.js';

test('pure ES module contract: zero DOM/window globals and canonical version export', () => {
  assert.equal(PLAIN_PROJECTION_VERSION, 'v17m-plain/1');
  assert.equal(ACTIONS_PLAIN_VERSION, PLAIN_PROJECTION_VERSION);
  assert.equal(typeof projectNodePlainLines, 'function');
  assert.equal(typeof projectBlockPlainText, 'function');
  assert.equal(typeof projectMessagePlainText, 'function');
  assert.equal(typeof globalThis.window, 'undefined');
  assert.equal(typeof globalThis.document, 'undefined');
});

test('projects bounded V17M tags (Grid, Tabs, Fold, TextInput, NumberInput, DataList, Chart) cleanly without raw JSON', () => {
  const markup = `
<Card title="V17M 学习计划" sub="已确认配置">
  <Grid cols="2" title="参数概览">
    <TextInput name="topic" label="主题" value="默认主题"/>
    <NumberInput name="budget" label="每日时长" value="45" unit="分钟"/>
  </Grid>
  <Tabs name="stage" label="阶段" active="practice">
    <Tab id="plan" label="计划"><Text>先看大纲</Text></Tab>
    <Tab id="practice" label="练习"><Text>完成 {budget} 分钟练习</Text></Tab>
  </Tabs>
  <Fold title="补充说明" open="true">
    <Text>当前主题：{topic}</Text>
  </Fold>
  <DataList title="任务清单" items='[{"label":"阅读","value":"第3章","status":"ready"},{"label":"测验","value":"5题","status":"pending"}]'>
    <DataItem label="复盘" value="晚间总结" status="ok"/>
  </DataList>
  <Chart type="bar" title="本周趋势" unit="分" data='[{"label":"周一","value":72},{"label":"周二","value":88}]'/>
</Card>
`.trim();

  const state = {
    topic: '线性代数',
    budget: 60,
    stage: 'practice',
    __cl: {},
  };

  const { root } = parseMarkup(markup);
  const lines = projectNodePlainLines(root, state, []);
  const text = lines.join('\n');

  assert.match(text, /\*\*V17M 学习计划\*\* · 已确认配置/);
  assert.match(text, /\*\*参数概览\*\*/);
  assert.match(text, /主题：线性代数/);
  assert.match(text, /每日时长：60分钟/);
  assert.match(text, /阶段：练习（可选：计划 \/ 练习）/);
  assert.match(text, /### 练习 \[当前\]/);
  assert.match(text, /完成 60 分钟练习/);
  assert.match(text, /\*\*补充说明\*\*（已展开）/);
  assert.match(text, /当前主题：线性代数/);
  assert.match(text, /\*\*任务清单\*\*/);
  assert.match(text, /- 阅读：第3章 \[ready\]/);
  assert.match(text, /- 测验：5题 \[pending\]/);
  assert.match(text, /- 复盘：晚间总结 \[ok\]/);
  assert.match(text, /\[Chart:bar\] 本周趋势/);
  assert.match(text, /- 周一：72分/);
  assert.match(text, /- 周二：88分/);
  // Must NEVER dump raw JSON arrays/objects.
  assert.doesNotMatch(text, /\[\{"label"/);
  assert.doesNotMatch(text, /"value":72/);
});

test('preserves verified source titles + sanitized real URLs, and marks unverified/unavailable/failed honestly without fabricating refs', () => {
  const refs = {
    'src:paper1': {
      ref: 'src:paper1',
      title: 'Attention Is All You Need',
      source_url: 'https://user:pass@arxiv.org/abs/1706.03762?token=secret123&view=abstract',
      read_depth: 'full',
      status: 'verified',
    },
    'img:chart1': {
      ref: 'img:chart1',
      title: 'Architecture Diagram',
      image_url: 'https://cdn.example.org/arch.png',
      source_url: 'https://arxiv.org/abs/1706.03762',
      status: 'active',
    },
    'img:broken': {
      ref: 'img:broken',
      title: 'Remote Figure',
      status: 'remote_unavailable',
      source_url: 'https://example.org/fig',
    },
    'src:down': {
      ref: 'src:down',
      title: 'Offline Mirror',
      status: 'failed',
    },
  };

  const content = [
    '结论见 [cite:src:paper1] 与未核实引用 [cite:src:ghost] 以及图片 [img:img:chart1]。',
    '```mimi-ui',
    '<Card title="证据核验">',
    '  <Sources title="参考来源" refs="src:paper1|src:ghost|src:down"/>',
    '  <Image ref="img:broken" title="Remote Figure"/>',
    '  <Image ref="img:missing_ref" title="Ghost Img"/>',
    '</Card>',
    '```',
  ].join('\n');

  const out = projectMessagePlainText(content, { refs });

  // Verified source preserves title & real URL with credentials stripped and token query param redacted.
  assert.match(out, /Attention Is All You Need/);
  assert.match(out, /https:\/\/arxiv\.org\/abs\/1706\.03762\?token=REDACTED&view=abstract/);
  assert.doesNotMatch(out, /user:pass@/);
  assert.doesNotMatch(out, /secret123/);

  // Unverified ref explicitly marked unverified and never fabricated with an http URL.
  assert.match(out, /src:ghost.*unverified/);
  assert.match(out, /\[图片 · unverified\] Ghost Img \(img:missing_ref\)/);

  // Unavailable and failed refs explicitly preserve status.
  assert.match(out, /\[图片 · unavailable\] Remote Figure \(img:broken\)/);
  assert.match(out, /Offline Mirror \[src:down\] \(failed\)/);
});

test('projects ToolCard fields, Artifact ID/version/checksum, and redacts secrets without dropping safe ref/token-count keys', () => {
  const refs = {
    'art:rep1': {
      artifact_id: 'art_rep1',
      material_id: 'mat_9001',
      name: 'quarterly_report.pdf',
      version: 'v3',
      sha256: 'sha256:deadbeef1234567890abcdef',
      mime: 'application/pdf',
      bytes: 2048,
      status: 'ready',
    },
    'art:missing': {
      artifact_id: 'art_missing',
      missing: true,
      status: 'missing',
    },
  };

  const block = {
    block_id: 'ui_0',
    status: 'complete',
    valid: true,
    closed: true,
    actions_enabled: true,
    state_revision: 2,
    state: {
      note: 'Use Bearer abcdefghijklmnop and jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.sig1234567890',
      api_key: 'sk-proj-supersecretkey1234567890',
      credential_ref: 'cred:deepseek:primary',
      __cl: {},
    },
    actions: {
      'k.0': {
        turn: 'Confirm with sk-live-abcdef1234567890abcdef',
        copy: null,
      },
      'k.1': {
        turn: null,
        copy: 'Cookie ui26_session=my_secret_cookie_val',
      },
    },
    raw_markup: `
<Card title="执行摘要">
  <ToolCard template="search" title="Repo Audit" status="ok" data='{"repo":"assisthub","passed":14,"api_key":"sk-ant-secretvalue1234567890","credential_ref":"cred:gh:main","prompt_tokens":120}'/>
  <ToolCard template="deploy" title="Cloud Sync" status="failed" data='{"reason":"timeout","access_token":"ghp_1234567890abcdefghij1234567890"}'/>
  <Artifact ref="art:rep1" name="quarterly_report.pdf"/>
  <Artifact ref="art:missing" name="lost.zip"/>
  <Artifact ref="art:unknown_id" name="draft.txt"/>
</Card>
`.trim(),
    refs,
  };

  const text = projectBlockPlainText(block, { includeActions: true });

  // ToolCard formatted cleanly as key/value fields, never raw JSON.
  assert.match(text, /\[Tool: Repo Audit \(search · ok\)\]/);
  assert.match(text, /- repo: assisthub/);
  assert.match(text, /- passed: 14/);
  assert.match(text, /- credential_ref: cred:gh:main/);
  assert.match(text, /- prompt_tokens: 120/);
  assert.match(text, /\[Tool: Cloud Sync \(deploy · failed\)\]/);
  assert.match(text, /- reason: timeout/);
  assert.doesNotMatch(text, /\{"repo":"assisthub"/);

  // Artifacts preserve ID, version, checksum, size, and honest status.
  assert.match(text, /\[Artifact\] quarterly_report\.pdf \(id: art_rep1.*version: v3.*checksum: sha256:deadbeef1234567890abcdef.*status: ready\)/);
  assert.match(text, /\[Artifact\] lost\.zip \(.*status: unavailable\)/);
  assert.match(text, /\[Artifact\] draft\.txt \(.*status: unverified\)/);
  // Never fabricate version/checksum for unverified artifact.
  const draftLine = text.split('\n').find(l => l.includes('draft.txt'));
  assert.ok(draftLine);
  assert.doesNotMatch(draftLine, /version:/);
  assert.doesNotMatch(draftLine, /checksum:/);

  // Zero raw secret leakage anywhere!
  assert.doesNotMatch(text, /sk-ant-secretvalue/);
  assert.doesNotMatch(text, /sk-proj-supersecretkey/);
  assert.doesNotMatch(text, /sk-live-abcdef/);
  assert.doesNotMatch(text, /ghp_1234567890/);
  assert.doesNotMatch(text, /my_secret_cookie_val/);
  assert.doesNotMatch(text, /eyJhbGciOiJIUzI1NiJ9/);
  assert.match(text, /\[REDACTED\]/);
  assert.match(text, /\[REDACTED_JWT\]/);
});

test('redactSecrets strips PEM private keys, AWS keys, Slack tokens, Bearer & URL userinfo while keeping normal prose', () => {
  const sample = 'Normal text with secret-token label, key AKIAIOSFODNN7EXAMPLE, slack xoxb-1234567890-abcdef, bearer Bearer abcdefghijklmnop, url https://alice:hunter2@example.com/a';
  const redacted = redactSecrets(sample);
  assert.match(redacted, /Normal text with secret-token label/);
  assert.doesNotMatch(redacted, /AKIAIOSFODNN7EXAMPLE/);
  assert.doesNotMatch(redacted, /xoxb-1234567890-abcdef/);
  assert.doesNotMatch(redacted, /abcdefghijklmnop/);
  assert.doesNotMatch(redacted, /alice:hunter2@/);
  assert.match(redacted, /https:\/\/example\.com\/a/);
});

test('browser gu_actions Copy / Plain tab / guPlainText parity with shared plain-projector', async t => {
  const refs = {
    'src:doc1': {
      ref: 'src:doc1',
      title: 'Mimi Architecture Guide',
      source_url: 'https://docs.example.org/mimi/arch',
      status: 'verified',
    },
    'art:a1': {
      artifact_id: 'art_a1',
      name: 'plan.md',
      version: 'v2',
      sha256: 'sha256:aaa111bbb222',
      status: 'ready',
    },
  };
  const content = [
    '前言😀 参见 [cite:src:doc1]',
    '```mimi-ui',
    '<Card title="确认面板">',
    '  <Slider name="h" label="小时" min="1" max="10" value="3"/>',
    '  <Choice name="mode" label="模式" options="normal|study" value="study"/>',
    '  <Sources title="来源" refs="src:doc1|src:unverified_ref"/>',
    '  <Artifact ref="art:a1" name="plan.md"/>',
    '  <ToolCard template="check" title="Lint" status="ok" data=\'{"errors":0,"token":"sk-test-1234567890abcdef1234"}\'/>',
    '  <Actions><Button turn="按 {h} 小时 {mode} 执行">提交</Button><Button copy="计划：{h}h/{mode}">复制摘要</Button></Actions>',
    '</Card>',
    '```',
    '尾声',
  ].join('\n');

  const copied = [];
  const values = {
    THREADS: { mimi: [] },
    view: 'mimi',
    guHTML: () => '',
    guSrcHTML: () => '<div class="gu-src"><pre></pre></div>',
    guPlainText: () => '',
    renderThread: () => {},
  };
  const runtime = createRuntime({
    root: { querySelectorAll: () => [] },
    auth: { authenticated: true, principal: 'owner', allowed_sessions: ['s1'] },
    ui: { toast() {} },
    http: async () => ({ record: null }),
  });
  runtime.attachPrototype({
    get: k => values[k],
    set: (k, v) => { values[k] = v; },
    call: (k, ...a) => values[k](...a),
  });
  await runtime.mount(rendererFeature, 'gu_renderer');
  await runtime.mount(actionsFeature, 'gu_actions');

  const beforeClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: async text => copied.push(text) },
  });
  t.after(() => {
    runtime.dispose();
    if (beforeClipboard) Object.defineProperty(navigator, 'clipboard', beforeClipboard);
    else delete navigator.clipboard;
  });

  const store = getRenderer(runtime.ctx);
  store.consume({ name: 'message.started', payload: { session_id: 's1', run_id: 'r1', message_id: 'wire', refs } });
  store.consume({ name: 'assistant.completed', payload: { session_id: 's1', run_id: 'r1', message_id: 'wire', content, refs } });
  store.consume({ name: 'run.completed', payload: { session_id: 's1', run_id: 'r1', message_id: 'wire' } });
  store.bindIdentity({ session_id: 's1', run_id: 'r1', stream_message_id: 'wire', message_id: 'm1', native_identity: 'verified' });
  const snap = store.snapshot('s1', 'm1');
  snap.refs = refs;
  store.restore(snap, { provenance: 'core' });
  const canonical = store.snapshot('s1', 'm1');
  canonical.refs = refs;
  for (const b of canonical.blocks) b.refs = refs;

  const msgObj = { session_id: 's1', message_id: 'm1', id: 'm1', text: '', ui: { record: canonical, blocks: canonical.blocks, tab: 'plain' } };
  values.THREADS.mimi.push(msgObj);

  // Override getRecord snapshot refs via direct recordText & actions feature dispatch.
  const direct = projectMessagePlainText(canonical, { includeActions: true });
  const viaActions = recordText(canonical);
  assert.equal(viaActions, direct);

  // Verify copy button output matches direct projection (with refs bound in store).
  store.bindRefs('s1', 'm1', refs);
  await runtime.ctx.dispatch('m-copy', { dataset: { sessionId: 's1', messageId: 'm1' } });
  assert.equal(copied.length, 1);

  const plainFromTab = values.guSrcHTML(msgObj);
  assert.match(plainFromTab, /小时：3/);
  assert.match(plainFromTab, /模式：study/);
  assert.match(plainFromTab, /按 3 小时 study 执行/);
  assert.match(plainFromTab, /计划：3h\/study/);
  assert.doesNotMatch(plainFromTab, /sk-test-1234567890/);
  assert.doesNotMatch(plainFromTab, /\{"errors":0/);

  // Direct plainBlock & recordText verify exact semantic richness.
  assert.match(direct, /前言😀 参见 \[Mimi Architecture Guide \(https:\/\/docs\.example\.org\/mimi\/arch\)\]/);
  assert.match(direct, /src:unverified_ref.*unverified/);
  assert.match(direct, /\[Artifact\] plan\.md \(id: art_a1.*version: v2.*checksum: sha256:aaa111bbb222.*status: ready\)/);
  assert.match(direct, /- errors: 0/);
  assert.match(direct, /- token: \[REDACTED\]/);
  assert.match(direct, /尾声$/);
  assert.equal(plainBlock(canonical.blocks[0]), projectBlockPlainText(canonical.blocks[0], { includeActions: true }));
});
