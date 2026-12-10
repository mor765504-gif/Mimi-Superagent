import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { CATALOG_VERSION, GU_CAT, V2_GENUI_TAGS, SEMANTIC_CATALOG_DOCS } from './catalog.js';
import { createIncrementalParser, compileBlock } from './blocks.js';
import { createMarkupParser, guEval, guHTML, guPlainText } from './renderer.js';
import { niceLinearScale, MIMI_CHART_PALETTE } from './d3-scale-axis.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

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
  assert.match(html, /class="gu-chart-svg"[\s\S]*?width="560" height="\d+" viewBox="0 0 560 /, 'Chart SVG must emit crisp 560px coordinate grid');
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

test('genui v2 inherits Mimi tokens, renders dark-safe Diagram/Code/Map/Svg variants, and projects all 10 tags to plain text', () => {
  const css = fs.readFileSync(path.join(__dirname, 'genui-v2.css'), 'utf8');
  assert.ok(!css.includes('--gu-'), 'genui-v2.css must inherit Mimi tokens directly');
  assert.ok(css.includes('var(--sheet)'), 'genui-v2.css must use var(--sheet)');
  assert.ok(css.includes('.gu-map > svg') && !css.includes('.gu-map svg'), 'genui-v2.css must only target direct child .gu-map > svg so figcaption icons stay 14px');

  const src = [
    '<Card title="V2 Suite">',
    '  <StepTracker current="1" steps="阶段一,阶段二,阶段三"/>',
    '  <Diagram kind="timeline" nodes="抓取|索引|问答"/>',
    '  <Diagram kind="sequence" edges="Mimi->Gateway:请求|Gateway->Model:脱敏"/>',
    '  <Svg width="120" height="40" viewBox="0 0 120 40"><circle cx="20" cy="20" r="10"/></Svg>',
    '  <Math expr="E = mc^2"/>',
    '  <Code lang="python" copy="true">print("hello")</Code>',
    '  <Map title="行程" markers="东京站,35.68,139.76|京都站,34.98,135.75"/>',
    '  <Map title="接机"><Stop title="机场" kind="origin" lat="35.55" lng="139.78"/></Map>',
    '  <ActionCard title="执行部署" sub="就绪" prompt="go" cta="继续" primary="true"/>',
    '  <ChoiceChips name="picks" options="A,B"/>',
    '  <Icon name="sparkles" label="状态"/>',
    '</Card>',
  ].join('\n');

  const html = guHTML({
    id: 'v2_suite',
    session_id: 's1',
    message_id: 'm1',
    block_id: 'ui_v2',
    state_revision: 1,
    ui: { src, S: { __cl: {}, picks: 'A' }, done: true },
  });

  assert.ok(html.includes('data-diagram-kind="timeline"'));
  assert.ok(html.includes('data-diagram-kind="sequence"'));
  assert.ok(html.includes('<marker id="gu-arr-'), 'Diagram sequence/flowchart must emit directional arrowheads');
  assert.match(html, /class="gu-diagram"[\s\S]*?<svg width="\d+" height="\d+" viewBox="/, 'Diagram SVG must declare explicit 1:1 native width and height');
  assert.match(html, /class="gu-map"[\s\S]*?<svg width="\d+" height="\d+" viewBox="/, 'Map SVG must declare explicit 1:1 native width and height');
  assert.ok(!html.includes('#ffffff'), 'Diagram SVG must use CSS vars instead of hardcoded light #ffffff');
  assert.ok(!html.includes('#eef2ff'), 'Diagram SVG must use CSS vars instead of hardcoded light #eef2ff');
  assert.ok(html.includes('width="120"') && html.includes('height="40"'));
  assert.ok(html.includes('data-act="gu-btn"') && html.includes('复制'), 'Code copy button must render when copy is set');
  assert.ok(html.includes('东京站') && html.includes('京都站'));
  assert.ok(html.includes('机场'));

  const routeWithStopHtml = guHTML({
    id: 'v2_map_merge',
    session_id: 's1',
    message_id: 'm2',
    block_id: 'ui_map_merge',
    state_revision: 1,
    ui: {
      src: '<Map title="海外执行节点航路" lat="22.319" lng="114.169" markers="本地总控,22.285,114.158|hk-exit 桌面,22.332,114.205"><Stop title="hk-exit · XFCE :1" kind="origin" time="16:40" note="TigerVNC + AT-SPI 2"/></Map>',
      S: { __cl: {} },
      done: true,
    },
  });
  assert.ok(routeWithStopHtml.includes('本地总控') && routeWithStopHtml.includes('hk-exit 桌面'), 'Map with Stop child must preserve markers route points');
  assert.ok(routeWithStopHtml.includes('<path d="M ') && routeWithStopHtml.includes('gu-map-clip-v2_map_merge-'), 'Map must emit route path and scoped clipPath');
  assert.ok(!routeWithStopHtml.includes('feDropShadow') && !routeWithStopHtml.includes('gu-map-dots-'), 'Map must avoid legacy drop-shadow filters and dot-matrix backgrounds');
  assert.ok(!routeWithStopHtml.includes('#ffffff') && !routeWithStopHtml.includes('#eef2ff'), 'Map SVG must stay free of hardcoded light hex');

  const plain = guPlainText({
    id: 'v2_suite_plain',
    session_id: 's1',
    message_id: 'm1',
    block_id: 'ui_v2',
    state_revision: 1,
    ui: { src, S: { __cl: {}, picks: 'A' }, done: true },
  });
  for (const expected of ['阶段一', '抓取', 'Mimi', 'E = mc^2', 'print("hello")', '行程', '东京站', '机场', '执行部署', 'A', '状态']) {
    assert.ok(plain.includes(expected), `guPlainText must include "${expected}"`);
  }
});
