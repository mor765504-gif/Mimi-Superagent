import test from 'node:test';
import assert from 'node:assert/strict';

import { CATALOG_VERSION, GU_CAT, V2_GENUI_TAGS, SEMANTIC_CATALOG_DOCS } from './catalog.js';
import { createIncrementalParser, compileBlock } from './blocks.js';
import { createMarkupParser, guEval, guHTML } from './renderer.js';
import { niceLinearScale, MIMI_CHART_PALETTE } from './d3-scale-axis.js';

test('catalog preserves frozen mimi-ui/1 base and exposes semantic v2 tags', () => {
  assert.equal(CATALOG_VERSION, 'mimi-ui/1');
  assert.ok(Object.keys(GU_CAT).length >= 16);
  for (const baseTag of ['Card', 'Row', 'Stat', 'Text', 'Table', 'If', 'Actions', 'Button']) {
    assert.ok(GU_CAT[baseTag], `missing frozen base tag ${baseTag}`);
  }
  for (const tag of ['Icon', 'Diagram', 'Svg', 'Math', 'Code', 'Map', 'Stop', 'ActionCard', 'ChoiceChips', 'StepTracker']) {
    assert.ok(V2_GENUI_TAGS[tag], `missing v2 tag ${tag}`);
    assert.ok(typeof V2_GENUI_TAGS[tag].d === 'string' && V2_GENUI_TAGS[tag].d.length > 0);
  }
  assert.ok(SEMANTIC_CATALOG_DOCS.Map.d.includes('MapKit'));
});

test('guEval v2 evaluates safe aggregations and blocks prototype pollution', () => {
  const S = {
    costs: [10, 20, 30],
    items: [{ name: 'A', v: 12 }, { name: 'B', v: -2 }, { name: 'C', v: 5 }],
    passed: 47,
    total: 50,
  };
  assert.equal(guEval('sum(costs)', S), 60);
  assert.equal(guEval('avg(costs)', S), 20);
  assert.equal(guEval("count(items, 'v > 0')", S), 2);
  assert.equal(guEval("join(pluck(filter(items, 'v > 0'), 'name'), ', ')", S), 'A, C');
  assert.equal(guEval('pct(passed, total)', S), '94%');
  assert.equal(guEval('clamp(150, 0, 100)', S), 100);
  assert.throws(() => guEval('__proto__.polluted', S));
  assert.throws(() => guEval('constructor.name', S));
});

test('D3 nice linear scale computes crisp ticks and 8-hue palette', () => {
  const sc = niceLinearScale(0, 73, { tickCount: 5 });
  assert.equal(sc.domain[0], 0);
  assert.ok(sc.domain[1] >= 73 && sc.domain[1] % 10 === 0);
  assert.ok(sc.ticks.length >= 4 && sc.ticks.length <= 10);
  assert.equal(MIMI_CHART_PALETTE.length, 8);
});

test('GenUI v2 renders Icon, Diagram, sanitized Svg, Math, Code, Map/Stop, ActionCard, and flattens nested Cards', () => {
  const src = `
<Card title="外层卡片">
  <Card title="内层卡片">
    <Icon name="sparkles" size="18" tone="accent" label="已验证"/>
    <Diagram kind="flowchart" direction="LR" title="执行流" nodes="输入|隐私脱敏|推理|还原"/>
    <Svg viewBox="0 0 100 40" title="受限图形"><script>alert(1)</script><circle cx="20" cy="20" r="10" onclick="evil()"/></Svg>
    <Math display="true" expr="E = mc^2" label="公式"/>
    <Code lang="python" title="示例">print("ok")</Code>
    <Chart type="bar" title="延迟对照" unit="ms">
      <Point label="P0" value="42"/>
      <Point label="P1" value="87"/>
      <Point label="P2" value="63"/>
      <Point label="P3" value="51"/>
    </Chart>
    <Map title="上海行程" lat="31.2304" lng="121.4737" zoom="13">
      <Stop title="虹桥站" kind="transit" time="09:00" lat="31.194" lng="121.320" status="准点"/>
      <Stop title="陆家嘴" kind="destination" eta="09:45" lat="31.239" lng="121.499"/>
    </Map>
    <ActionCard title="确认出票" sub="由用户最终决定" icon="plane" prompt="确认预订 09:00 班次" cta="发送确认" primary="true"/>
    <StepTracker title="发布进度" current="2" steps="规划|实现|验收"/>
  </Card>
</Card>`;
  const m = { id: 'm1', session_id: 's1', message_id: '42', block_id: 'ui_0', state_revision: 1, ui: { src, S: { __cl: {} }, done: true } };
  const html = guHTML(m);
  assert.ok(html.includes('data-nested="true"'), 'nested Card must auto-flatten');
  assert.ok(html.includes('data-lucide="sparkles"'));
  assert.ok(html.includes('class="gu-diagram"'));
  assert.ok(html.includes('data-sanitized="true"'));
  assert.ok(!html.includes('<script>'), 'XSS script in Svg must be stripped');
  assert.ok(!html.includes('onclick='), 'XSS event handler in Svg must be stripped');
  assert.ok(html.includes('data-katex-expr="E = mc^2"'));
  assert.ok(html.includes('class="lang-python"'));
  assert.ok(html.includes('data-scale="d3-nice"'));
  assert.ok(html.includes('data-native-map='));
  assert.ok(html.includes('data-stop-kind="transit"'));
  assert.ok(html.includes('class="gu-action-card"'));
  assert.ok(Object.values(m.ui.acts).some(a => a.turn === '确认预订 09:00 班次'), 'ActionCard must bind sendPrompt action');
  assert.ok(html.includes('class="gu-steps"'));
});

test('per-element fault isolation keeps healthy siblings rendered when one node throws', () => {
  const badCatalog = {
    Explode: { p: {} },
  };
  const src = '<Card title="容错"><Stat label="正常指标" value="99"/><Explode/><Text>尾部文本完好</Text></Card>';
  const m = { id: 'm-iso', state_revision: 1, ui: { src, S: { __cl: {} }, done: true, catalog: badCatalog } };
  const html = guHTML(m);
  assert.ok(html.includes('正常指标'), 'healthy leading sibling rendered');
  assert.ok(html.includes('data-isolated-error="true"'), 'broken node rendered isolated error badge');
  assert.ok(html.includes('尾部文本完好'), 'healthy trailing sibling rendered');
});

test('5-byte streaming property test: monotonic valid render with zero crashes and exact final equivalence', () => {
  const fullMarkdown = [
    '先给出一份结构化对照：\n\n',
    '```mimi-ui\n',
    '<Card title="流式回归" sub="5-byte chunks">\n',
    '  <Row>\n',
    '    <Stat label="总和" value="{sum(vals)}" tone="ok"/>\n',
    '    <Stat label="通过率" value="{pct(47, 50)}"/>\n',
    '  </Row>\n',
    '  <Icon name="shield" size="16" tone="ok" label="隐私安全"/>\n',
    '  <Chart type="bar" title="指标" unit="ms">\n',
    '    <Point label="A" value="18"/>\n',
    '    <Point label="B" value="44"/>\n',
    '    <Point label="C" value="29"/>\n',
    '  </Chart>\n',
    '  <Map title="站点" lat="31.23" lng="121.47">\n',
    '    <Stop title="起点" kind="origin" lat="31.22" lng="121.45"/>\n',
    '    <Stop title="终点" kind="destination" lat="31.24" lng="121.49"/>\n',
    '  </Map>\n',
    '  <ActionCard title="下一步" prompt="进入 P2 实验" cta="继续" primary="true"/>\n',
    '</Card>\n',
    '```\n\n',
    '结论：流式逐块解析无抖动。\n',
  ].join('');

  const bytes = Buffer.from(fullMarkdown, 'utf8');
  const decoder = new TextDecoder('utf-8', { fatal: false });
  const inc = createIncrementalParser();
  let lastSnapshot = null;

  for (let offset = 0; offset < bytes.length; offset += 5) {
    const slice = bytes.subarray(offset, Math.min(bytes.length, offset + 5));
    const delta = decoder.decode(slice, { stream: offset + 5 < bytes.length });
    lastSnapshot = inc.append(delta);
    assert.ok(Array.isArray(lastSnapshot.blocks));
    for (const blk of lastSnapshot.blocks) {
      const m = {
        id: 'stream',
        session_id: 's-stream',
        message_id: '101',
        block_id: blk.block_id,
        state_revision: 1,
        ui: { src: blk.raw_markup, S: { __cl: {}, vals: [10, 20, 30] }, done: blk.closed },
      };
      const html = guHTML(m);
      assert.equal(typeof html, 'string');
      assert.ok(html.startsWith('<div class="gu"'));
    }
  }

  // Final incremental result matches one-shot full parse
  const oneShot = createIncrementalParser().full(fullMarkdown);
  assert.equal(lastSnapshot.blocks.length, 1);
  assert.equal(lastSnapshot.blocks[0].raw_markup, oneShot.blocks[0].raw_markup);
  const finalIncHtml = guHTML({
    id: 'eq',
    session_id: 's1',
    message_id: '1',
    block_id: 'ui_0',
    state_revision: 1,
    ui: { src: lastSnapshot.blocks[0].raw_markup, S: { __cl: {}, vals: [10, 20, 30] }, done: true },
  });
  const finalOneShotHtml = guHTML({
    id: 'eq',
    session_id: 's1',
    message_id: '1',
    block_id: 'ui_0',
    state_revision: 1,
    ui: { src: oneShot.blocks[0].raw_markup, S: { __cl: {}, vals: [10, 20, 30] }, done: true },
  });
  assert.equal(finalIncHtml, finalOneShotHtml);
  assert.ok(finalIncHtml.includes('60'));
  assert.ok(finalIncHtml.includes('94%'));

  // compileBlock smoke check verifies verified identity unlocks actions & pending locks actions
  const compiledVerified = compileBlock({
    raw_markup: oneShot.blocks[0].raw_markup,
    closed: true,
    catalog_version: CATALOG_VERSION,
    status: 'complete',
    session_id: 's1',
    message_id: '101',
    block_id: 'ui_0',
    state_revision: 1,
    native_identity: 'verified',
    state: { __cl: {}, vals: [10, 20, 30] },
  });
  assert.deepEqual(compiledVerified.diagnostics, []);
  assert.equal(compiledVerified.valid, true);
  assert.equal(compiledVerified.actions_enabled, true);

  const compiledPending = compileBlock({
    raw_markup: oneShot.blocks[0].raw_markup,
    closed: true,
    catalog_version: CATALOG_VERSION,
    status: 'complete',
    session_id: 's1',
    message_id: '101',
    block_id: 'ui_0',
    state_revision: 1,
    native_identity: 'pending',
    state: { __cl: {}, vals: [10, 20, 30] },
  });
  assert.equal(compiledPending.actions_enabled, false);
});
