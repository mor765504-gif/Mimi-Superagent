import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { resolve } from 'node:path';

import {
  GU_CAT,
  CATALOG_VERSION,
  V17M_EXTENSION_VERSION,
  V17M_EXTENSION_TAGS,
  GU_EXTENDED_CAT,
  GENUI_BUDGETS,
} from '../../../web/shared/genui/catalog.js';
import { compileBlock } from '../../../web/shared/genui/blocks.js';
import { guHTML, guPlainText, guMorph } from '../../../web/shared/genui/renderer.js';
import { projectBlockPlainText, projectMessagePlainText } from '../../../web/shared/genui/plain-projector.js';
import { createBlockStore } from '../../../web/shared/genui-state.js';
import rendererFeature, {
  getRenderer,
  getBlockState,
  flushPendingControlState,
  GENUI_V17M_STYLESHEET_PATH,
} from '../../../web/features/gu_renderer/feature.js';

const compileComplete = (raw_markup, extra = {}) => compileBlock({
  raw_markup,
  closed: true,
  catalog_version: CATALOG_VERSION,
  status: 'complete',
  session_id: 's-w07',
  message_id: 'm-w07',
  block_id: 'ui_0',
  state_revision: 0,
  native_identity: 'verified',
  ...extra,
});

function runValidator(payload) {
  const script = resolve(new URL('../../../web/shared/genui/validate.mjs', import.meta.url).pathname);
  const res = spawnSync(process.execPath, [script], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
  });
  return res;
}

test('preserves all 25 original GU_CAT tags and exports frozen V17M bounded extensions + budgets', () => {
  assert.equal(CATALOG_VERSION, 'mimi-ui/1');
  assert.equal(Object.keys(GU_CAT).length, 25);
  assert.equal(V17M_EXTENSION_VERSION, 'mimi-ui-ext/v17m-1');
  for (const tag of ['Grid', 'Tabs', 'Tab', 'TabPanel', 'Fold', 'TextInput', 'NumberInput', 'DataList', 'DataItem', 'Chart', 'Series', 'Point']) {
    assert.ok(V17M_EXTENSION_TAGS[tag], `missing extension tag ${tag}`);
    assert.ok(GU_EXTENDED_CAT[tag], `missing extended catalog tag ${tag}`);
  }
  assert.ok(Object.isFrozen(V17M_EXTENSION_TAGS));
  assert.ok(Object.isFrozen(GENUI_BUDGETS));
  assert.ok(GENUI_BUDGETS.maxNodes >= 200);
  assert.ok(GENUI_BUDGETS.maxChartPoints > 0);
  assert.ok(GENUI_BUDGETS.maxExprTokens > 0);

  const catRes = runValidator({ operation: 'catalog' });
  assert.equal(catRes.status, 0, catRes.stderr);
  const parsed = JSON.parse(catRes.stdout);
  assert.equal(parsed.catalog_version, 'mimi-ui/1');
  assert.equal(Object.keys(parsed.tags).length, 25);
  assert.equal(parsed.extension_version, V17M_EXTENSION_VERSION);
  assert.equal(parsed.capabilities.boundedV17m, true);
  assert.ok(parsed.extension_tags.Chart);
  assert.deepEqual(parsed.budgets, GENUI_BUDGETS);
});

test('W06 semantic projector is wired into compileBlockWork plain_text and guPlainText cleanly', () => {
  const refs = {
    'src:guide1': {
      ref: 'src:guide1',
      title: 'Bounded GenUI Spec',
      source_url: 'https://alice:secret@docs.example.org/genui?token=tok123&lang=zh',
      status: 'verified',
    },
    'art:plan1': {
      artifact_id: 'art_plan1',
      name: 'study-plan.md',
      version: 'v2',
      sha256: 'sha256:112233445566',
      mime: 'text/markdown',
      bytes: 1536,
      status: 'ready',
    },
  };
  const resolveRef = ref => refs[ref] || null;
  const raw = [
    '<Card title="语义投影验证" sub="统一出口">',
    '  <Grid cols="2" title="参数">',
    '    <TextInput name="topic" label="主题" value="图论"/>',
    '    <NumberInput name="mins" label="每日时长" min="10" max="120" step="10" value="40" unit="分钟"/>',
    '  </Grid>',
    '  <Sources title="参考" refs="src:guide1|src:missing_ref"/>',
    '  <Artifact ref="art:plan1" name="study-plan.md"/>',
    '  <ToolCard template="audit" title="Check" status="ok" data=\'{"passed":5,"api_key":"sk-proj-secret1234567890123456"}\'/>',
    '  <Chart type="bar" title="进度" unit="%" data=\'[{"label":"D1","value":40},{"label":"D2","value":80}]\'/>',
    '  <Actions><Button turn="按 {topic} {mins} 分钟继续">继续</Button></Actions>',
    '</Card>',
  ].join('\n');

  const compiled = compileComplete(raw, { resolveRef });
  assert.equal(compiled.valid, true, compiled.diagnostics.join('; '));
  assert.equal(compiled.actions_enabled, true);

  const directProjected = projectBlockPlainText(compiled, { includeActions: false, resolveRef });
  assert.equal(compiled.plain_text, directProjected);

  const m = { id: 'm-w07', text: '', ui: { src: raw, S: structuredClone(compiled.state), done: true, resolveRef } };
  const rendererPlain = guPlainText(m);
  assert.equal(rendererPlain, compiled.plain_text);

  // Verify semantic richness and zero secret/raw-JSON leakage
  assert.match(compiled.plain_text, /Bounded GenUI Spec/);
  assert.match(compiled.plain_text, /https:\/\/docs\.example\.org\/genui\?token=REDACTED&lang=zh/);
  assert.doesNotMatch(compiled.plain_text, /alice:secret@/);
  assert.doesNotMatch(compiled.plain_text, /sk-proj-secret/);
  assert.match(compiled.plain_text, /src:missing_ref.*unverified/);
  assert.match(compiled.plain_text, /\[Artifact\] study-plan\.md \(id: art_plan1.*version: v2.*checksum: sha256:112233445566/);
  assert.match(compiled.plain_text, /\[Chart:bar\] 进度/);
  assert.match(compiled.plain_text, /- D1：40%/);
  assert.doesNotMatch(compiled.plain_text, /\{"passed":5/);

  // Invalid block preserves raw_markup fallback invariant
  const invalid = compileComplete('<Card><Alien/></Card>');
  assert.equal(invalid.valid, false);
  assert.equal(invalid.plain_text, invalid.raw_markup);
});

test('renders all 7 bounded V17M primitives with accessibility, real SVG geometry, XSS safety and honest async/error states', () => {
  const raw = [
    '<Card title="V17M 完整组件测试">',
    '  <Grid cols="2" gap="md" title="输入区">',
    '    <TextInput name="goal" label="目标" value="掌握特征值" placeholder="输入学习目标" max_length="100" hint="仅本地草稿"/>',
    '    <NumberInput name="days" label="周期" min="1" max="30" step="1" value="7" unit="天"/>',
    '  </Grid>',
    '  <Tabs name="view" label="视图切换" active="line">',
    '    <Tab id="bar" label="柱状图">',
    '      <Chart type="bar" title="柱状统计" unit="题" data=\'[{"label":"一","value":12},{"label":"二","value":18}]\'/>',
    '    </Tab>',
    '    <Tab id="line" label="折线图">',
    '      <Chart type="line" title="折线趋势" unit="分" height="160">',
    '        <Point label="W1" value="65"/>',
    '        <Point label="W2" value="82"/>',
    '        <Point label="W3" value="91"/>',
    '      </Chart>',
    '    </Tab>',
    '    <Tab id="empty" label="空与异常态">',
    '      <Chart type="hbar" title="加载中图表" status="loading"/>',
    '      <Chart type="bar" title="空图表" status="empty" empty="本周尚无记录"/>',
    '      <Chart type="bar" title="失败图表" status="failed" error="指标源超时"/>',
    '      <Chart type="bar" title="未核实图表" status="unverified"/>',
    '    </Tab>',
    '  </Tabs>',
    '  <Fold name="details_open" title="数据源明细" open="true">',
    '    <DataList title="任务列表" items=\'[{"label":"阅读","value":"第3章","status":"ready","tone":"ok","url":"https://example.org/ch3"},{"label":"恶链","value":"测试","url":"javascript:alert(1)"}]\'>',
    '      <DataItem label="api_key" value="sk-live-abcdef12345678901234"/>',
    '      <DataItem label="脚本注入" value="<script>alert(1)</script>"/>',
    '    </DataList>',
    '    <DataList title="加载中列表" status="loading"/>',
    '    <DataList title="失败列表" status="error"/>',
    '  </Fold>',
    '  <Actions><Button primary turn="目标：{goal}，{days} 天，视图：{view}">确认提交</Button></Actions>',
    '</Card>',
  ].join('\n');

  const compiled = compileComplete(raw);
  assert.equal(compiled.valid, true, compiled.diagnostics.join('; '));
  assert.equal(compiled.actions_enabled, true);

  // Verify accessible DOM structure
  assert.match(compiled.html, /class="gu-grid"/);
  assert.match(compiled.html, /role="tablist"/);
  assert.match(compiled.html, /role="tab"/);
  assert.match(compiled.html, /aria-selected="true"[^>]*data-tab-id="line"|data-tab-id="line"[^>]*aria-selected="true"/);
  assert.match(compiled.html, /role="tabpanel"/);
  assert.match(compiled.html, /<details[^>]*class="gu-fold"[^>]* open>/);
  assert.match(compiled.html, /data-gu-text-input/);
  assert.match(compiled.html, /data-gu-number-input/);

  // Verify real SVG geometry for bar and line charts
  assert.match(compiled.html, /<svg class="gu-chart-svg" role="img"/);
  assert.match(compiled.html, /<rect class="gu-chart-bar"/);
  assert.match(compiled.html, /<polyline class="gu-chart-line"/);
  assert.match(compiled.html, /<circle class="gu-chart-dot"/);

  // Verify honest loading/empty/failed/unverified states without inventing numbers
  assert.match(compiled.html, /data-chart-state="loading"/);
  assert.match(compiled.html, /data-chart-state="empty"/);
  assert.match(compiled.html, /本周尚无记录/);
  assert.match(compiled.html, /data-chart-state="error"/);
  assert.match(compiled.html, /指标源超时/);
  assert.match(compiled.html, /data-chart-state="unverified"/);
  assert.match(compiled.html, /data-datalist-state="loading"/);
  assert.match(compiled.html, /data-datalist-state="error"/);

  // Verify zero unescaped HTML, zero javascript: links, zero leaked secrets
  assert.doesNotMatch(compiled.html, /<script>/i);
  assert.match(compiled.html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.doesNotMatch(compiled.html, /javascript:alert/i);
  assert.doesNotMatch(compiled.html, /sk-live-abcdef/);
  assert.match(compiled.html, /\[REDACTED\]/);

  // Verify action interpolation uses bounded state defaults
  const action = Object.values(compiled.actions)[0];
  assert.equal(action.turn, '目标：掌握特征值，7 天，视图：line');
});

test('enforces DOM node, nesting depth, expression, tab, data list, and chart point budgets', () => {
  // Exceeds maxTabs
  const tooManyTabs = `<Tabs>${Array.from({ length: GENUI_BUDGETS.maxTabs + 2 }, (_, i) => `<Tab id="t${i}" label="T${i}"><Text>${i}</Text></Tab>`).join('')}</Tabs>`;
  const tabsBlock = compileComplete(tooManyTabs);
  assert.equal(tabsBlock.valid, false);
  assert.equal(tabsBlock.actions_enabled, false);
  assert.match(tabsBlock.diagnostics.join(';'), /标签页数量超出上限/);

  // Exceeds maxChartPoints
  const tooManyPts = JSON.stringify(Array.from({ length: GENUI_BUDGETS.maxChartPoints + 5 }, (_, i) => ({ label: `P${i}`, value: i })));
  const chartBlock = compileComplete(`<Chart type="bar" title="过大图表" data='${tooManyPts}'/>`);
  assert.equal(chartBlock.valid, false);
  assert.match(chartBlock.diagnostics.join(';'), /图表数据点数量超出上限/);

  // Exceeds maxDataListItems
  const tooManyItems = JSON.stringify(Array.from({ length: GENUI_BUDGETS.maxDataListItems + 3 }, (_, i) => ({ label: `K${i}`, value: i })));
  const listBlock = compileComplete(`<DataList title="过大列表" items='${tooManyItems}'/>`);
  assert.equal(listBlock.valid, false);
  assert.match(listBlock.diagnostics.join(';'), /数据列表项数量超出上限/);

  // Exceeds maxDepth
  let deep = '<Text>leaf</Text>';
  for (let i = 0; i < GENUI_BUDGETS.maxDepth + 2; i++) deep = `<Card>${deep}</Card>`;
  const deepBlock = compileComplete(deep);
  assert.equal(deepBlock.valid, false);
  assert.match(deepBlock.diagnostics.join(';'), /嵌套层级超出上限/);

  // Exceeds maxExprLength
  const longExpr = Array.from({ length: 120 }, () => '1').join('+');
  const exprBlock = compileComplete(`<Text>{${longExpr}}</Text>`);
  assert.equal(exprBlock.valid, false);
  assert.match(exprBlock.diagnostics.join(';'), /表达式过长|算不出/);

  // Validate operation via validate.mjs CLI
  const valRes = runValidator({ operation: 'validate', block: { raw_markup: tooManyTabs } });
  assert.equal(valRes.status, 0, valRes.stderr);
  const valOut = JSON.parse(valRes.stdout);
  assert.equal(valOut.valid, false);
  assert.ok(valOut.diagnostics.some(d => d.includes('标签页数量超出上限')));
});

test('validate.mjs enforces bounds for TextInput, NumberInput, Tabs and Fold controls', () => {
  const store = createBlockStore();
  const content = [
    '```mimi-ui',
    '<Card title="控件校验">',
    '  <TextInput name="note" label="备注" value="init" max_length="10"/>',
    '  <NumberInput name="qty" label="数量" min="2" max="10" step="2" value="4"/>',
    '  <Tabs name="tab" active="a"><Tab id="a" label="A"><Text>A</Text></Tab><Tab id="b" label="B"><Text>B</Text></Tab></Tabs>',
    '  <Fold name="open_flag" title="更多" open="false"><Text>详情</Text></Fold>',
    '</Card>',
    '```',
  ].join('\n');
  store.consume({ name: 'assistant.completed', payload: { session_id: 's1', message_id: 'm1', native_message_id: 'm1', native_identity: 'verified', run_id: 'r1', seq: 1, content } });
  store.consume({ name: 'run.completed', payload: { session_id: 's1', message_id: 'm1', run_id: 'r1', seq: 2 } });
  const record = store.snapshot('s1', 'm1');

  // Valid TextInput update
  let res = runValidator({ operation: 'control', record, control: { block_id: 'ui_0', name: 'note', value: 'hello', expected_version: 0 } });
  assert.equal(res.status, 0, res.stderr);
  const afterNote = JSON.parse(res.stdout);
  assert.equal(afterNote.blocks[0].state.note, 'hello');
  assert.equal(afterNote.blocks[0].state_revision, 1);

  // Over-length TextInput rejected
  res = runValidator({ operation: 'control', record: afterNote, control: { block_id: 'ui_0', name: 'note', value: '12345678901', expected_version: 1 } });
  assert.equal(res.status, 1);

  // Out-of-step / out-of-range NumberInput rejected
  res = runValidator({ operation: 'control', record: afterNote, control: { block_id: 'ui_0', name: 'qty', value: 3, expected_version: 1 } });
  assert.equal(res.status, 1);
  res = runValidator({ operation: 'control', record: afterNote, control: { block_id: 'ui_0', name: 'qty', value: 12, expected_version: 1 } });
  assert.equal(res.status, 1);

  // Valid NumberInput update
  res = runValidator({ operation: 'control', record: afterNote, control: { block_id: 'ui_0', name: 'qty', value: 8, expected_version: 1 } });
  assert.equal(res.status, 0, res.stderr);
  const afterQty = JSON.parse(res.stdout);
  assert.equal(afterQty.blocks[0].state.qty, 8);

  // Invalid Tab rejected, valid Tab accepted
  res = runValidator({ operation: 'control', record: afterQty, control: { block_id: 'ui_0', name: 'tab', value: 'z', expected_version: 2 } });
  assert.equal(res.status, 1);
  res = runValidator({ operation: 'control', record: afterQty, control: { block_id: 'ui_0', name: 'tab', value: 'b', expected_version: 2 } });
  assert.equal(res.status, 0, res.stderr);
  const afterTab = JSON.parse(res.stdout);
  assert.equal(afterTab.blocks[0].state.tab, 'b');

  // Valid Fold boolean toggle accepted, non-boolean rejected
  res = runValidator({ operation: 'control', record: afterTab, control: { block_id: 'ui_0', name: 'open_flag', value: 'yes', expected_version: 3 } });
  assert.equal(res.status, 1);
  res = runValidator({ operation: 'control', record: afterTab, control: { block_id: 'ui_0', name: 'open_flag', value: true, expected_version: 3 } });
  assert.equal(res.status, 0, res.stderr);
  assert.equal(JSON.parse(res.stdout).blocks[0].state.open_flag, true);
});

test('W05 read-only port getBlockState & flushPendingControlState preserve streaming drafts and flush cleanly through Core', async () => {
  // Core backing store to simulate authentic PUT + GET readback
  const core = createBlockStore();
  const part1 = '```mimi-ui\n<Card title="学习草稿"><TextInput name="topic" label="主题" value="默认"/><NumberInput name="mins" label="时长" min="10" max="120" step="10" value="30"/>';
  const part2 = '<Chart type="bar" title="进度" status="loading"/><Actions><Button turn="继续 {topic} {mins}">确认</Button></Actions></Card>\n```';
  const fullContent = part1 + part2;

  const callbacks = new Map();
  const putCalls = [];
  const headLinks = [];
  const doc = {
    head: {
      querySelector: () => headLinks[0] || null,
      appendChild: el => headLinks.push(el),
    },
    createElement: tag => ({
      tagName: tag.toUpperCase(),
      dataset: {},
      remove() {
        const i = headLinks.indexOf(this);
        if (i >= 0) headLinks.splice(i, 1);
      },
    }),
    addEventListener() {},
    removeEventListener() {},
  };
  const values = {
    THREADS: { mimi: [] },
    guHTML: () => '',
    guSrcHTML: () => '',
    guPlainText: () => '',
    renderThread: () => {},
  };
  const readyEvents = [];
  const ctx = {
    root: {
      ownerDocument: doc,
      querySelectorAll: () => [],
    },
    genuiFlags: {
      incremental_rendering: false,
      local_streaming_interaction: true,
    },
    http: async (url, options = {}) => {
      if (options.method === 'PUT' && url === '/api/features/gu_renderer/state') {
        const b = options.body;
        putCalls.push(b);
        core.setControl(b.session_id, b.message_id, b.block_id, b.name, b.value, b.expected_version);
        return { record: core.snapshot(b.session_id, b.message_id) };
      }
      if (url.startsWith('/api/features/gu_renderer/blocks')) {
        const u = new URL('http://local' + url);
        const sid = u.searchParams.get('session_id');
        const mid = u.searchParams.get('message_id');
        if (mid) return { record: core.snapshot(sid, mid), capabilities: { absoluteChecklist: true } };
        return { records: core.all().filter(r => r.session_id === sid), capabilities: { absoluteChecklist: true } };
      }
      throw new Error(`Unexpected url ${url}`);
    },
    ui: { toast() {} },
    prototype: {
      get: k => values[k],
      set: (k, v) => { values[k] = v; },
      call: (k, ...a) => values[k]?.(...a),
    },
    on: (name, fn) => {
      callbacks.set(name, fn);
      return () => callbacks.delete(name);
    },
    emit: (name, detail) => {
      if (name === 'genui:ready') readyEvents.push(detail);
    },
  };

  // Mount feature (use incremental store for localInteraction)
  const store = createBlockStore({ localInteraction: true, authoritative: false });
  const unmount = rendererFeature.mount(ctx);
  try {
    // Verify stylesheet injected cleanly and path exposed
    assert.equal(GENUI_V17M_STYLESHEET_PATH, '/web/shared/genui/genui-v17m.css');
    assert.equal(headLinks.length, 1);
    assert.equal(headLinks[0].href, GENUI_V17M_STYLESHEET_PATH);
    assert.equal(readyEvents.length, 1);
    assert.equal(readyEvents[0].stylesheetPath, GENUI_V17M_STYLESHEET_PATH);
    assert.equal(typeof readyEvents[0].getBlockState, 'function');
    assert.equal(typeof readyEvents[0].flushPendingControlState, 'function');

    // Verify CSS file exists and includes responsive, dark/light tokens & reduced-motion
    const cssText = readFileSync(new URL('../../../web/shared/genui/genui-v17m.css', import.meta.url), 'utf8');
    assert.match(cssText, /prefers-reduced-motion:\s*reduce/);
    assert.match(cssText, /@media\s*\(max-width:\s*520px\)/);
    assert.match(cssText, /--ink/);
    assert.match(cssText, /\.gu-chart-svg/);

    // Test streaming draft preservation on localInteraction store
    store.consume({ name: 'assistant.delta', payload: { session_id: 's1', run_id: 'r1', message_id: 'wire1', seq: 1, delta: part1 } });
    store.editControl('s1', 'wire1', 'ui_0', 'topic', '线性代数');
    store.editControl('s1', 'wire1', 'ui_0', 'mins', 60);

    // Streaming delta arrives (adds Chart loading + Actions + closing fence): user drafts MUST survive!
    store.consume({ name: 'assistant.delta', payload: { session_id: 's1', run_id: 'r1', message_id: 'wire1', seq: 2, delta: part2 } });
    const midStream = store.getBlockState('wire1', 'ui_0');
    assert.equal(midStream.block_id, 'ui_0');
    assert.equal(midStream.state_revision, 0);
    assert.equal(midStream.confirmed_state.topic, '默认');
    assert.equal(midStream.draft_state.topic, '线性代数');
    assert.equal(midStream.draft_state.mins, 60);
    assert.equal(midStream.pending, true);

    // Returned snapshot is frozen & read-only: attempting mutation throws in strict mode and cannot corrupt internals
    assert.throws(() => { midStream.confirmed_state.topic = 'tampered'; }, TypeError);
    assert.throws(() => { midStream.draft_state.topic = 'tampered'; }, TypeError);
    assert.equal(store.getBlockState('wire1', 'ui_0').draft_state.topic, '线性代数');

    // Flushing while streaming never invents confirmation
    const stillPending = await store.flushPendingControlState('wire1', 'ui_0');
    assert.equal(stillPending.pending, true);
    assert.equal(stillPending.confirmed_state.topic, '默认');
    assert.equal(stillPending.draft_state.topic, '线性代数');

    // Now test full Core-backed flush via mounted gu_renderer/feature.js!
    // Complete message on both Core and mounted feature store
    const mountedStore = getRenderer(ctx);
    // Re-create mounted feature with incremental + localInteraction enabled so streaming drafts are editable
    unmount();
    ctx.genuiFlags.incremental_rendering = true;
    const unmountInc = rendererFeature.mount(ctx);
    try {
      const incStore = getRenderer(ctx);
      const wireEvt = (name, seq, extra = {}) => {
        const e = { name, payload: { session_id: 's1', run_id: 'r1', message_id: 'wire2', seq, ...extra } };
        incStore.consume(e);
        core.consume(e);
      };
      wireEvt('assistant.delta', 1, { delta: part1 });
      incStore.editControl('s1', 'wire2', 'ui_0', 'topic', '概率论');
      incStore.editControl('s1', 'wire2', 'ui_0', 'mins', 90);
      wireEvt('assistant.completed', 2, { content: fullContent });
      wireEvt('run.completed', 3, {});
      const idPayload = { session_id: 's1', origin_session_id: 's1', run_id: 'r1', stream_message_id: 'wire2', message_id: 'm-42', native_identity: 'verified' };
      incStore.bindIdentity(idPayload);
      core.bindIdentity(idPayload);
      // Restore Core baseline into client store (drafts must remain preserved!)
      incStore.restore(core.snapshot('s1', 'm-42'), { provenance: 'core' });

      // Check port via BOTH exported helpers and store method
      const preFlush = getBlockState('m-42', 'ui_0');
      assert.deepEqual(preFlush, getBlockState(ctx, 'm-42', 'ui_0'));
      assert.deepEqual(preFlush, values.getBlockState('m-42', 'ui_0'));
      assert.equal(preFlush.message_id, 'm-42');
      assert.equal(preFlush.block_id, 'ui_0');
      assert.equal(preFlush.state_revision, 0);
      assert.equal(preFlush.confirmed_state.topic, '默认');
      assert.equal(preFlush.draft_state.topic, '概率论');
      assert.equal(preFlush.draft_state.mins, 90);
      assert.equal(preFlush.pending, true);

      // Flush pending drafts to Core via W05 port
      const flushed = await flushPendingControlState('m-42', 'ui_0');
      assert.equal(putCalls.length, 2);
      assert.equal(flushed.message_id, 'm-42');
      assert.equal(flushed.block_id, 'ui_0');
      assert.equal(flushed.state_revision, 2);
      assert.equal(flushed.confirmed_state.topic, '概率论');
      assert.equal(flushed.confirmed_state.mins, 90);
      assert.equal(flushed.draft_state, null);
      assert.equal(flushed.pending, false);

      // Unknown message/block fails closed to null
      assert.equal(getBlockState('unknown-msg', 'ui_0'), null);
      assert.equal(getBlockState('m-42', 'ui_999'), null);

      // Verify gu_renderer standalone guPlainText uses W06 semantic projector
      const msgRecord = incStore.snapshot('s1', 'm-42');
      const plainViaProto = values.guPlainText({ ui: { record: msgRecord } });
      assert.equal(plainViaProto, projectMessagePlainText(msgRecord, { includeActions: false }));
      assert.match(plainViaProto, /主题：概率论/);
      assert.match(plainViaProto, /时长：90/);
    } finally {
      unmountInc();
    }
    assert.equal(headLinks.length, 0, 'stylesheet removed cleanly on unmount');
    assert.equal(mountedStore.getBlockState('m-42', 'ui_0'), null);
  } finally {
    unmount();
  }
});

test('guMorph preserves active user input draft and user-toggled Fold open state across streaming morph', () => {
  class MiniEl {
    constructor(tag, attrs = {}, children = []) {
      this.tagName = tag;
      this.nodeType = 1;
      this.attrs = new Map(Object.entries(attrs));
      this.childNodes = children;
      this.ownerDocument = {};
      this.value = attrs.value ?? '';
      for (const c of children) c.parent = this;
    }
    get dataset() {
      return Object.fromEntries(
        [...this.attrs]
          .filter(([k]) => k.startsWith('data-'))
          .map(([k, v]) => [k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase()), v]),
      );
    }
    get attributes() { return [...this.attrs].map(([name, value]) => ({ name, value })); }
    getAttribute(n) { return this.attrs.get(n) ?? null; }
    hasAttribute(n) { return this.attrs.has(n); }
    setAttribute(n, v) { this.attrs.set(n, v); }
    removeAttribute(n) { this.attrs.delete(n); }
    insertBefore(node, ref) {
      const idx = ref ? this.childNodes.indexOf(ref) : -1;
      if (idx >= 0) this.childNodes.splice(idx, 0, node);
      else this.childNodes.push(node);
    }
  }
  const inputBefore = new MiniEl('INPUT', { 'data-render-key': 'k.0', 'data-gu-dirty': 'true', value: 'old' });
  inputBefore.value = '用户正在输入的草稿';
  const foldBefore = new MiniEl('DETAILS', { 'data-render-key': 'k.1', 'data-fold-user-toggled': 'true', open: '' });
  const rootBefore = new MiniEl('DIV', {}, [inputBefore, foldBefore]);

  const inputAfter = new MiniEl('INPUT', { 'data-render-key': 'k.0', value: 'server-default' });
  const foldAfter = new MiniEl('DETAILS', { 'data-render-key': 'k.1' });
  const siblingNew = new MiniEl('P', { 'data-render-key': 'k.2' });
  const rootAfter = new MiniEl('DIV', {}, [inputAfter, foldAfter, siblingNew]);

  guMorph(rootBefore, rootAfter, {});
  assert.equal(inputBefore.value, '用户正在输入的草稿');
  assert.equal(foldBefore.hasAttribute('open'), true);
  assert.equal(rootBefore.childNodes.length, 3);
});
