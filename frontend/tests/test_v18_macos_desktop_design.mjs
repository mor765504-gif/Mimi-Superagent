import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(FRONTEND_DIR, '..');

function readRepo(relPath) {
  return fs.readFileSync(path.join(REPO_ROOT, relPath), 'utf8');
}

function getSection8C(css) {
  const marker = '8C. #490 macOS Desktop Design System';
  const idx = css.indexOf(marker);
  assert.ok(idx > 0, 'mimi-rebuild.css must include Section 8C macOS Desktop Design System');
  const blockStart = css.lastIndexOf('/*', idx);
  return css.slice(blockStart >= 0 ? blockStart : idx);
}

function stripCssComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, '');
}

test('1. macOS desktop design contract defines 32 choices & single-floating-panel ~16%/64%/20% spatial spec', () => {
  const macContract = JSON.parse(readRepo('design-system/desktop/USER_CONFIRMED_MACOS_20261130.json'));
  const mobileContract = JSON.parse(readRepo('design-system/components/USER_CONFIRMED_20261130.json'));

  assert.equal(macContract.confirmed_choice_count, 32);
  const allChoices = [
    ...macContract.sections.frontstage,
    ...macContract.sections.sidebar,
    ...macContract.sections.backstage,
  ];
  assert.equal(allChoices.length, 32);
  assert.deepEqual(
    allChoices.map(c => c.id),
    [
      'F01', 'F02', 'F03', 'F04', 'F05', 'F06', 'F07', 'F08', 'F09', 'F10', 'F11', 'F12',
      'S01', 'S02', 'S03', 'S04', 'S05', 'S06', 'S07', 'S08', 'S09', 'S10',
      'B01', 'B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B08', 'B09', 'B10',
    ],
  );

  assert.equal(macContract.spatial_contract.persistent_floating_main_panels, 1);
  assert.equal(macContract.spatial_contract.frontstage, 'single_floating_frosted_content_panel');
  assert.equal(macContract.spatial_contract.sidebar, 'recessed_environment_layer');
  assert.equal(macContract.spatial_contract.backstage, 'recessed_environment_layer');
  assert.deepEqual(macContract.spatial_contract.wide_desktop_reference.observed_reference_approx_percent, {
    sidebar: 16,
    frontstage: 64,
    backstage: 20,
  });
  assert.equal(macContract.spatial_contract.wide_desktop_reference.do_not_expand_right_pane_to_35_percent_as_default, true);
  assert.equal(macContract.precedence.composer_width_overrides_legacy_62_percent, true);
  assert.equal(macContract.inherit.mobile_contract_unchanged, true);
  assert.equal(mobileContract.components.length, 12);
});

test('2. Spatial contract, ~16%/64%/20% wide proportions, recessed panes, <1100px collapse, S09 hide & native macOS webview mode', () => {
  const css = readRepo('frontend/web/styles/mimi-rebuild.css');
  const s8c = getSection8C(css);

  // Wide desktop reference defaults: 232px left / 290px right at 1440px (R2 TARGET.json)
  assert.match(s8c, /@media\s*\(min-width:\s*1024px\)\s*and\s*\(pointer:\s*fine\)\s*\{[\s\S]*?--roster:\s*clamp\(180px,\s*16\.111111vw,\s*310px\);[\s\S]*?--today:\s*clamp\(220px,\s*20\.138889vw,\s*376px\);/);
  assert.match(s8c, /@media\s*\(min-width:\s*1100px\)\s*\{[\s\S]*?--roster:\s*clamp\(180px,\s*16\.111111vw,\s*310px\);[\s\S]*?--today:\s*clamp\(220px,\s*20\.138889vw,\s*376px\);/);

  // Mathematical check at 1440px reference width
  const rosterAt1440 = Math.round(Math.min(Math.max(180, (16.111111 / 100) * 1440), 310));
  const todayAt1440 = Math.round(Math.min(Math.max(220, (20.138889 / 100) * 1440), 376));
  const centerRatio = (1440 - rosterAt1440 - todayAt1440 - 42) / 1440;
  assert.equal(rosterAt1440, 232);
  assert.equal(todayAt1440, 290);
  assert.ok(centerRatio >= 0.60, `Center stage must remain dominant (~64%), got ${(centerRatio * 100).toFixed(1)}%`);

  // Single floating frosted center panel (.sheet) & recessed .roster / .today
  assert.match(s8c, /\.app\s*>\s*\.sheet\s*\{[^}]*border-radius:\s*32px;[^}]*backdrop-filter:\s*blur\(22px\)/);
  assert.match(s8c, /\.app\s*>\s*\.roster\s*\{[^}]*background:\s*transparent;[^}]*border:\s*0;[^}]*border-radius:\s*0;[^}]*box-shadow:\s*none;/);
  assert.match(s8c, /@media\s*\(min-width:\s*1100px\)[\s\S]*?\.app\s*>\s*\.today\s*\{[^}]*border-radius:\s*0;[^}]*border:\s*0;[^}]*background:\s*transparent;[^}]*box-shadow:\s*none;/);
  assert.match(s8c, /@media\s*\(min-width:\s*1100px\)[\s\S]*?\.app\s*>\s*\.today\s*>\s*\.today-in\s*\{[^}]*border-radius:\s*0;[^}]*border:\s*0;[^}]*background:\s*transparent;[^}]*box-shadow:\s*none;/);

  // < 1100px narrow desktop keeps .today collapsed as on-demand slide-over
  assert.match(s8c, /@media\s*\(min-width:\s*761px\)\s*and\s*\(max-width:\s*1099px\)[\s\S]*?\.app\s*>\s*\.today\s*\{[\s\S]*?transform:\s*translateX\(calc\(100%\s*\+\s*30px\)\)/);
  assert.match(s8c, /@media\s*\(min-width:\s*761px\)\s*and\s*\(max-width:\s*1099px\)[\s\S]*?\.app\.today-open\s*>\s*\.today\s*\{\s*transform:\s*none;/);

  // S09: .app.no-roster collapses --roster: 0px completely (zero narrow icon rail)
  assert.match(s8c, /\.app\.no-roster[\s\S]*?--roster:\s*0px;/);
  assert.match(s8c, /\.app\.no-roster\s*>\s*\.roster\s*\{[^}]*visibility:\s*hidden;[^}]*width:\s*0;/);
  assert.match(s8c, /\.app\.no-roster\s+\.show-roster\s*\{\s*display:\s*flex;\s*\}/);

  // Native macOS webview mode (Mimi.app NSSplitViewController, excluding ?workspace=workshop)
  assert.match(s8c, /:root\[data-mimi-desktop-native="macos"\]:not\(\[data-workspace="workshop"\]\)\s+\.app\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);\s*padding:\s*0;/);
  assert.match(s8c, /:root\[data-mimi-desktop-native="macos"\]:not\(\[data-workspace="workshop"\]\)\s+\.app\s*>\s*\.roster,\s*:root\[data-mimi-desktop-native="macos"\]:not\(\[data-workspace="workshop"\]\)(?::not\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\))*\s+\.app\s*>\s*\.today,\s*:root\[data-mimi-desktop-native="macos"\]:not\(\[data-workspace="workshop"\]\)\s+\.app\s*>\s*\.sheet\s*>\s*\.head\s*\{\s*display:\s*none;/);
  assert.match(s8c, /:root\[data-mimi-desktop-native="macos"\]:not\(\[data-workspace="workshop"\]\)\s+\.scroll\s*>\s*\.thread,\s*:root\[data-mimi-desktop-native="macos"\]:not\(\[data-workspace="workshop"\]\)\s+\.composer\s*\{[^}]*max-width:\s*700px;/);
});

test('3. Frontstage F05-F12: 14pt/21pt desktop typography, 700px column & aligned composer, zero min(62%, 580px) regression, unframed prose & GenUI expansion', () => {
  const css = readRepo('frontend/web/styles/mimi-rebuild.css');
  const s8c = getSection8C(css);

  // F05: 14px / 21px system font on desktop (>= 761px)
  assert.match(s8c, /@media\s*\(min-width:\s*761px\)[\s\S]*?font-family:\s*var\(--f-sys\);[\s\S]*?font-size:\s*14px;[\s\S]*?line-height:\s*21px;/);

  // F06, F07, F08 & R2: 700px reading column + continuous capsule composer aligned cleanly (0px edge diff)
  assert.match(s8c, /\.scroll\s*>\s*\.thread,\s*\.composer\s*\{\s*width:\s*min\(700px,\s*calc\(100%\s*-\s*48px\)\);\s*max-width:\s*700px;\s*margin-inline:\s*auto;/);
  assert.match(css, /\.comp\s*\{[^}]*border-radius:\s*9999px;/);

  // Zero min(62%, 580px) regression in macOS Desktop section & final cascade winner
  const s8cRules = stripCssComments(s8c);
  assert.equal(s8cRules.includes('min(62%, 580px)'), false, 'Section 8C rules must not contain legacy min(62%, 580px) composer width');
  assert.ok(
    css.lastIndexOf('max-width: 700px;') > css.lastIndexOf('min(62%, 580px)'),
    'Desktop .composer max-width: 700px must override legacy min(62%, 580px) in cascade order',
  );

  // F11: Unframed assistant prose while preserving GenUI/approval cards & .mine bubble
  assert.match(s8c, /\.bub:not\(\.gu-bub\):not\(\.approval-card\):not\(\.guard\):not\(\.working\)\s*\{[^}]*background:\s*transparent;[^}]*border:\s*0;[^}]*box-shadow:\s*none;/);
  assert.match(css, /\.gu-card,\s*\.gu-commerce-card,\s*\[data-genui-surface="card"\]\s*\{\s*border-radius:\s*20px;\s*padding:\s*16px;\s*\}/);
  assert.match(css, /\.approval-card,\s*\.guard\s*\{\s*border-radius:\s*20px;\s*padding:\s*16px;\s*\}/);

  // F12: Complex wide GenUI expansion controls
  assert.match(s8c, /\.gu-expand-btn\s*\{/);
  assert.match(s8c, /\.gu-expand-overlay\s*\{/);
  assert.match(s8c, /\.gu-expand-dialog\s*\{/);
});

test('4. Sidebar S03-S09 & mobile @media (max-width: 760px) frozen contract preservation', () => {
  const css = readRepo('frontend/web/styles/mimi-rebuild.css');
  const s8c = getSection8C(css);

  // S04: 34pt row density on desktop
  assert.match(s8c, /:is\(\.rs-tile,\s*\.rs-nav,\s*\.rs-chat,\s*\.rs-dept,\s*\.rs-sub\)[^}]*min-height:\s*34px;/);

  // S05: Left vertical indicator line (3px ::before bar, 10px subtle row fill) on desktop
  assert.match(s8c, /:is\(\.rs-tile,\s*\.rs-nav,\s*\.rs-chat,\s*\.rs-dept,\s*\.rs-sub\)\[aria-current="true"\]\s*\{[^}]*position:\s*relative;[^}]*border-radius:\s*10px;/);
  assert.match(s8c, /:is\(\.rs-tile,\s*\.rs-nav,\s*\.rs-chat,\s*\.rs-dept,\s*\.rs-sub\)\[aria-current="true"\]::before[^}]*width:\s*3px;[^}]*background:\s*var\(--accent\);/);

  // S08: Recent conversation time & secondary meta reveal on hover/focus-visible/focus-within
  assert.match(s8c, /\.rs-layer-recent\s+\.rs-chat\s+time\s*\{\s*opacity:\s*0;/);
  assert.match(s8c, /\.rs-layer-recent\s+\.rs-chat:hover\s+time[\s\S]*?\.rs-layer-recent\s+\.rs-chat:focus-visible\s+time[\s\S]*?opacity:\s*1;/);
  assert.match(s8c, /\.rs-layer-recent\s+\.rs-chat\s+\.rs-meta\s+small\s*\{\s*opacity:\s*0;\s*max-height:\s*0;/);
  assert.match(s8c, /\.rs-layer-recent\s+\.rs-row:focus-within\s+\.rs-chat\s+\.rs-meta\s+small[\s\S]*?opacity:\s*1;\s*max-height:\s*20px;/);

  // Mobile @media (max-width: 760px) frozen parameters completely untouched
  const mobile8BStart = css.indexOf('/* 1. Mobile Typography:');
  assert.ok(mobile8BStart > 0);
  const mobile8B = css.slice(mobile8BStart, css.indexOf('/* Variant A flat list rows', mobile8BStart));
  assert.match(mobile8B, /clamp\(17px,\s*1\.0625rem,\s*2\.25rem\)/);
  assert.match(mobile8B, /line-height:\s*calc\(26 \/ 17\);/);
  assert.match(mobile8B, /\.mine\s*\{\s*border-radius:\s*26px;\s*max-width:\s*90%;\s*padding:\s*12px 14px;\s*\}/);
  assert.match(mobile8B, /\.comp\s*\{[^}]*min-height:\s*44px;\s*border-radius:\s*22px;/);
  assert.match(css, /\.roster\[data-variant="B"\][\s\S]*?min-height:\s*44px;[\s\S]*?border-radius:\s*22px;/);
});

test('5. Backstage B03-B10, all 4 theme appearances & accessibility focus/hit-target contracts', () => {
  const css = readRepo('frontend/web/styles/mimi-rebuild.css');
  const s8c = getSection8C(css);
  const lanesCss = readRepo('frontend/web/shared/workshop/lanes.css');

  // B03: Collapse empty backstage unless manually opened
  assert.match(s8c, /\.app\[data-backstage-empty="true"\]:not\(\.today-open\)\s*>\s*\.today\s*\{\s*visibility:\s*hidden;/);

  // B04, B06, B10 in lanes.css
  assert.match(lanesCss, /\.lane\s+\.ls\s*\{/);
  assert.match(lanesCss, /\.lane\s+\.lt\s+time\s*\{/);
  assert.match(lanesCss, /\.t-sec-actions\s*\{\s*display:\s*inline-flex;[\s\S]*?opacity:\s*0;/);
  assert.match(lanesCss, /\.trow:hover\s+\.t-sec-actions,\s*\.trow:focus-within\s+\.t-sec-actions[\s\S]*?opacity:\s*1;\s*pointer-events:\s*auto;/);

  // B05 & B07 floating detail popover & floating event toasts
  assert.match(s8c, /\.task-detail-popover\s*\{/);
  assert.match(s8c, /\.backstage-float-toasts\s*\{/);
  assert.match(s8c, /\.backstage-float-toast\s*\{/);

  // All 4 theme appearances preserved + Quiet Violet Dark OLED floating container rules
  assert.match(css, /:root\[data-color-theme="mist-blue"\][^}]*--accent:\s*#5C7CF6;/);
  assert.match(css, /:root\[data-theme="dark"\]\[data-color-theme="mist-blue"\][^}]*--accent:\s*#8FA6FF;/);
  assert.match(css, /:root\[data-color-theme="quiet-violet"\][^}]*--primary-solid:\s*#72246C;/);
  assert.match(css, /:root\[data-theme="dark"\]\[data-color-theme="quiet-violet"\][\s\S]*?--page:\s*#000000;[\s\S]*?--ink:\s*#FFFFFF;[\s\S]*?--me-1:\s*#451B4B;[\s\S]*?--genui-surface:\s*#1C1C1C;[\s\S]*?--composer-base:\s*#292929;/);
  assert.match(s8c, /:root\[data-theme="dark"\]\[data-color-theme="quiet-violet"\]\s+\.gu-expand-dialog,\s*:root\[data-theme="dark"\]\[data-color-theme="quiet-violet"\]\s+\.task-detail-popover,\s*:root\[data-theme="dark"\]\[data-color-theme="quiet-violet"\]\s+\.backstage-float-toast\s*\{\s*background:\s*#1C1C1C;\s*color:\s*#FFFFFF;/);

  // Accessibility focus rings & 28px desktop / 44px mobile hit targets
  assert.match(css, /@media\s*\(min-width:\s*1025px\)[\s\S]*?min-width:\s*28px;\s*min-height:\s*28px;/);
  assert.match(css, /@media\s*\(max-width:\s*1024px\)[\s\S]*?min-width:\s*44px;\s*min-height:\s*44px;/);
  assert.match(css, /:focus-visible\s*\{\s*outline:\s*2px solid var\(--focus-ring\);\s*outline-offset:\s*2px;/);
  assert.match(lanesCss, /\.lane:focus-visible,\s*\.trow:focus-visible\s*\{[^}]*outline:\s*2px solid/);
});
