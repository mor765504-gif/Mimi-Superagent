import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '../../..');
const BASE_CSS_PATH = path.join(FRONTEND_DIR, 'web/styles/base.css');
const REBUILD_CSS_PATH = path.join(FRONTEND_DIR, 'web/styles/mimi-rebuild.css');
const VNEXT15_CSS_PATH = path.join(FRONTEND_DIR, 'web/styles/vnext15.css');
const CAP_CSS_PATH = path.join(FRONTEND_DIR, 'web/shared/capabilities/capability-center.css');
const ACT_CSS_PATH = path.join(FRONTEND_DIR, 'web/shared/activity/activity.css');
const PROTO_JS_PATH = path.join(FRONTEND_DIR, 'web/shell/prototype.js');
const MANIFEST_PATH = path.join(FRONTEND_DIR, 'web/shell/import-manifest.json');
const HOST_PY_PATH = path.join(FRONTEND_DIR, 'tests/integration/i0/shell_prototype_host.py');
const WIRING_NOTE_PATH = path.join(__dirname, 'C0_WIRING_NOTE.md');

function hexToRgb(hex) {
  const clean = hex.replace('#', '').trim();
  assert.equal(clean.length, 6, `Expected 6-digit hex color, got ${hex}`);
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function relativeLuminance([r, g, b]) {
  const linear = [r, g, b].map(v => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrastRatio(hexA, hexB) {
  const l1 = relativeLuminance(hexToRgb(hexA));
  const l2 = relativeLuminance(hexToRgb(hexB));
  const [hi, lo] = l1 >= l2 ? [l1, l2] : [l2, l1];
  return (hi + 0.05) / (lo + 0.05);
}

function extractThemeBlock(css, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const re = new RegExp(`${escaped}\\s*\\{([\\s\\S]*?)\\}`, 'm');
  const match = css.match(re);
  assert.ok(match, `Missing CSS block for ${selector}`);
  const vars = {};
  for (const [, name, val] of match[1].matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/gi)) {
    vars[name] = val.trim();
  }
  return vars;
}

test('W01 base.css: preserves frozen prefix SHA-256 and applies post-prefix convergence fixes', () => {
  const baseCss = fs.readFileSync(BASE_CSS_PATH, 'utf8');
  const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf8'));
  const actualSha = createHash('sha256')
    .update(baseCss.slice(0, manifest.original_css_length))
    .digest('hex');
  assert.equal(actualSha, manifest.original_css_sha256, 'Frozen base.css prefix SHA-256 must remain intact');

  const suffix = baseCss.slice(manifest.original_css_length);
  assert.equal(
    suffix.includes('-webkit-mask-box-image'),
    false,
    'Legacy square squircle mask on .rs-tile must be removed so frameless nav rows are never clipped',
  );
  assert.match(
    suffix,
    /\.workspace-welcome\{[^}]*flex-direction:column/,
    '.workspace-welcome must stack vertically',
  );
});

test('W01 mimi-rebuild.css: Liquid Glass tokens, OLED #000000 dark mode, AA readability, and distinct status semantics', () => {
  const css = fs.readFileSync(REBUILD_CSS_PATH, 'utf8');
  const light = extractThemeBlock(css, ':root');
  const dark = extractThemeBlock(css, ':root[data-theme="dark"]');

  // Liquid Glass & OLED pure black dark mode
  assert.equal(light['--page'], '#F2F3F7');
  assert.equal(dark['--page'], '#000000', 'Dark mode canvas must be OLED pure black #000000');
  assert.match(css, /:root\[data-theme="dark"\]\s+body\s*\{\s*background:\s*#000000;/);
  for (const token of ['--glass', '--glass-strong', '--glass-elev', '--glass-edge', '--glass-stroke', '--glass-hi']) {
    assert.ok(light[token], `Light mode missing Liquid Glass token ${token}`);
    assert.ok(dark[token], `Dark mode missing Liquid Glass token ${token}`);
  }
  assert.match(css, /backdrop-filter:\s*blur\(/);

  // WCAG AA contrast checks (light text on #F2F3F7 & #FFFFFF; dark text on #000000 & #1C1C1C)
  assert.ok(contrastRatio(light['--ink'], '#F2F3F7') >= 12, 'Light --ink contrast');
  assert.ok(contrastRatio(light['--ink-2'], '#F2F3F7') >= 6.5, 'Light --ink-2 contrast');
  assert.ok(contrastRatio(light['--ink-3'], '#F2F3F7') >= 4.5, 'Light --ink-3 AA contrast');

  assert.ok(contrastRatio(dark['--ink'], '#000000') >= 15, 'Dark --ink contrast on OLED black');
  assert.ok(contrastRatio(dark['--ink-2'], '#1C1C1C') >= 7.0, 'Dark --ink-2 contrast on elevated glass');
  assert.ok(contrastRatio(dark['--ink-3'], '#1C1C1C') >= 4.5, 'Dark --ink-3 AA contrast on elevated glass');

  // Status semantics must remain distinct (error vs waiting vs running vs ok vs rest)
  for (const [label, theme] of [['light', light], ['dark', dark]]) {
    const distinct = new Set([theme['--ok'], theme['--bad'], theme['--busy'], theme['--steel'], theme['--rest']]);
    assert.equal(
      distinct.size,
      5,
      `${label} theme must keep ok/bad/busy/steel/rest visually distinct (got ${JSON.stringify([...distinct])})`,
    );
  }
  // Cool-gray / silver alerts (waiting/busy is neutral cool slate/silver, not orange)
  assert.notEqual(light['--busy'].toLowerCase(), '#e08a1e');
  assert.notEqual(dark['--busy'].toLowerCase(), '#e08a1e');
  assert.ok(contrastRatio(dark['--busy'], '#1C1C1C') >= 7.0, 'Dark cool-silver alert readable on dark cards');
  assert.ok(contrastRatio(dark['--bad'], '#1C1C1C') >= 4.5, 'Dark error color AA readable');
  assert.ok(contrastRatio(dark['--ok'], '#1C1C1C') >= 7.0, 'Dark ok color AA readable');
});

test('W01 mimi-rebuild.css: no brute-force global !important, fixes 520px .cap-presets overflow, preserves focus rings & reduced-motion', () => {
  const css = fs.readFileSync(REBUILD_CSS_PATH, 'utf8');

  // Zero brute-force global `* { ... !important }`
  assert.equal(
    /\*\s*,\s*\*::before[\s\S]*?!important/.test(css),
    false,
    'mimi-rebuild.css must not use brute-force global * !important',
  );
  // Org button in brand header uses normal specificity rather than !important
  assert.match(css, /\.roster\s+\.brand\s*>\s*span\s*>\s*\[data-id="org"\]\s*\{\s*display:\s*flex;\s*\}/);
  assert.equal(/display:\s*flex\s*!important/.test(css), false, 'Avoid !important for layout display overrides');

  // 520px / narrow .cap-presets overflow fix
  assert.match(css, /\.cap-head\s*\{[^}]*flex-wrap:\s*wrap;/);
  assert.match(css, /\.cap-presets\s*\{[^}]*flex-wrap:\s*wrap;[^}]*max-width:\s*100%;/);
  assert.match(css, /@media\s*\(max-width:\s*640px\)\s*\{[\s\S]*?\.cap-presets\s*\{[^}]*width:\s*100%;/);
  assert.match(css, /@media\s*\(max-width:\s*640px\)\s*\{[\s\S]*?\.cap-presets\s+button\s*\{[^}]*white-space:\s*normal;/);

  // Slim Home tiles follow vertical frameless smart nav cleanly
  assert.match(css, /\.rs-tiles,\s*\.rs-tiles\.slim-tiles\s*\{[^}]*display:\s*flex;[^}]*flex-direction:\s*column;/);

  // 2.5D planetary orbit animations
  assert.match(css, /@keyframes\s+pOrb/);
  assert.match(css, /@keyframes\s+pOrbCounter/);
  assert.match(css, /\.p-sys\s+\.p-orb1/);

  // Keyboard focus rings
  assert.match(css, /:focus-visible\s*\{[^}]*outline:\s*2px\s+solid\s+var\(--focus-ring\)/);
  assert.match(css, /\.cap-presets\s+button:focus-visible/);
  assert.match(css, /\.gn2:focus-visible\s+\.pl/);

  // Reduced motion preserves .act-shimmer readability and stops .p-sys orbits
  assert.match(css, /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*?\.p-sys\s+\.p-orb1/);
  assert.match(css, /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*?\.act-shimmer\s*\{[^}]*-webkit-text-fill-color:\s*var\(--act-ink\);/);

  // Preserved VNext15-UI stylesheets remain intact
  assert.ok(fs.readFileSync(VNEXT15_CSS_PATH, 'utf8').includes('.cap-center'));
  assert.ok(fs.readFileSync(CAP_CSS_PATH, 'utf8').includes('--cuhk-purple: #6A1B9A'));
  assert.ok(fs.readFileSync(ACT_CSS_PATH, 'utf8').includes('.act-status-pill[data-status="waiting_user"]'));
});

test('W01 prototype.js: 3-way convergence keeps VNext15-UI Slim Home & honest non-fixture guards alongside ed51f25 visuals', () => {
  const js = fs.readFileSync(PROTO_JS_PATH, 'utf8');
  const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf8'));

  // All 86 original data-act handlers intact
  for (const act of manifest.original_actions) {
    assert.ok(js.includes(`case '${act}':`), `Missing original action case '${act}'`);
  }

  // ed51f25 visual capabilities converged
  assert.ok(js.includes('id="i-sidebar-right"'), 'Right sidebar SVG symbol converged');
  assert.ok(js.includes('function planetSys('), '2.5D planetary system helper converged');
  assert.ok(js.includes('function dockOverviewEntry('), 'Docked hairline overview trigger converged');
  assert.ok(js.includes('function heroGreeting('), 'Dynamic typographic hero greeting converged');
  assert.ok(js.includes('lastPanelSub'), 'Panel detail slide transition converged');
  assert.ok(js.includes('prefers-reduced-motion:reduce'), 'Panel slide honors prefers-reduced-motion');

  // VNext15-UI functional shell & Slim Home preserved
  assert.ok(js.includes("A.toggle('slim-home',!ctx.fixture&&isMimiView())"), 'slim-home class toggle preserved');
  assert.ok(js.includes('data-open-capabilities'), 'Capability Center sidebar entry preserved');
  assert.ok(js.includes('data-slim-more'), 'Slim Home disclosure preserved');
  assert.ok(js.includes("const capNav=$('#list [data-open-capabilities]')"), 'Capability Center i18n preserved');
  assert.ok(js.includes("const moreSum=$('#list .rs-more > summary')"), 'Slim Home disclosure i18n preserved');

  // Non-fixture guard prevents demo fallbacks and static fake org data
  const nonFixtureBlock = js.slice(js.indexOf('if(!ctx.fixture){\n [TASKS,'));
  assert.ok(
    nonFixtureBlock.includes('[TASKS,ROUTINES,RUNS,POOLS,PKGS,FLAGS,WORKERS,SIDES,FEED,TRACK,GOALS,MEMORY,SEATS,CALLS,PROPOSALS].forEach(a=>a.splice(0));'),
    'Non-fixture mode must clear all sample domain arrays including SEATS/CALLS/PROPOSALS',
  );
  // In renderList(), the !ctx.fixture early-return branch must NOT render static hardcoded department rows
  const renderListStart = js.indexOf('function renderList(){');
  const renderHeadStart = js.indexOf('function renderHead(){');
  const renderListSrc = js.slice(renderListStart, renderHeadStart);
  const nonFixtureListEnd = renderListSrc.indexOf("  $('#list').innerHTML=h;\n  return;");
  assert.ok(nonFixtureListEnd > 0, 'renderList must have an explicit !ctx.fixture branch');
  const nonFixtureListBranch = renderListSrc.slice(0, nonFixtureListEnd);
  assert.equal(nonFixtureListBranch.includes('rs-dept'), false, 'Live mode sidebar must not inject static fake department rows');
  assert.ok(nonFixtureListBranch.includes('data-open-capabilities'), 'Live mode sidebar includes Capability Center trigger');
  assert.ok(nonFixtureListBranch.includes('data-slim-more'), 'Live mode sidebar includes Slim Home disclosure');
});

test('W01 shell_prototype_host.py & C0_WIRING_NOTE.md: prototype host contract and wiring instructions complete', () => {
  const hostPy = fs.readFileSync(HOST_PY_PATH, 'utf8');
  assert.ok(hostPy.includes('export const featureEntries = [];'));
  assert.ok(hostPy.includes('export const bootstrap = [];'));
  assert.ok(hostPy.includes('"chat:restore-selection"'));
  assert.ok(hostPy.includes('--with-rebuild-css'));

  const note = fs.readFileSync(WIRING_NOTE_PATH, 'utf8');
  assert.ok(note.includes('/web/styles/mimi-rebuild.css'));
  assert.ok(note.includes('frontend/index.html'));
  assert.ok(note.includes('frontend/web/styles/vnext15.css'));
  assert.ok(note.includes('#F2F3F7'));
});
