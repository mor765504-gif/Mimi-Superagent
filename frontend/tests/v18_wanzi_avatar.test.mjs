import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  WANZI_PALETTES,
  WANZI_PARTS,
  WANZI_PRESETS,
  AGENT_STATE_EXPRESSIONS,
  recolorBodyPixels,
  normalizeWanziSpec,
  resolveWanziExpression,
  randomWanziSpec,
  renderWanziAvatarHTML,
  mountWanziAvatar,
} from '../web/shared/avatar/wanzi.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ASSETS_DIR = resolve(__dirname, '../web/assets/wanzi');
const WANZI_JS_PATH = resolve(__dirname, '../web/shared/avatar/wanzi.js');
const WANZI_CSS_PATH = resolve(__dirname, '../web/shared/avatar/wanzi.css');

const EXPECTED_PNG_FILES = [
  'body-base.png',
  'eyes-round.png',
  'eyes-squint.png',
  'eyes-closed.png',
  'eyes-half.png',
  'eyes-wink.png',
  'mouth-omega.png',
  'mouth-smile.png',
  'mouth-open.png',
  'mouth-frown.png',
  'mouth-flat.png',
  'mouth-sleep.png',
  'blush-round.png',
  'blush-slash.png',
  'acc-question.png',
  'acc-anger.png',
  'acc-sparkle.png',
  'acc-zzz.png',
  'acc-cookie.png',
  'acc-hands.png',
];

function readPngDimensions(buf) {
  // PNG signature: 89 50 4E 47 0D 0A 1A 0A, IHDR width/height at offsets 16..23
  assert.equal(buf.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
  return {
    width: buf.readUInt32BE(16),
    height: buf.readUInt32BE(20),
  };
}

test('wanzi.js contains zero Node built-ins', () => {
  const src = readFileSync(WANZI_JS_PATH, 'utf8');
  assert.doesNotMatch(src, /from\s+['"]node:/);
  assert.doesNotMatch(src, /require\s*\(\s*['"](fs|path|crypto|os|child_process)/);
});

test('extracted PNG assets and manifest.json exist with uniform dimensions', () => {
  const manifestPath = resolve(ASSETS_DIR, 'manifest.json');
  assert.ok(existsSync(manifestPath), 'manifest.json must exist');
  const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
  const { width, height } = manifest.canvas;
  assert.ok(width >= 64 && width === height, `expected square >= 64 canvas, got ${width}x${height}`);

  for (const name of EXPECTED_PNG_FILES) {
    const filePath = resolve(ASSETS_DIR, name);
    assert.ok(existsSync(filePath), `missing ${name}`);
    const dims = readPngDimensions(readFileSync(filePath));
    assert.equal(dims.width, width, `${name} width mismatch`);
    assert.equal(dims.height, height, `${name} height mismatch`);
    assert.ok(manifest.layers[name]?.opaquePixels > 0, `${name} must record opaquePixels > 0`);
  }
});

test('WANZI_PALETTES, WANZI_PARTS, WANZI_PRESETS, and AGENT_STATE_EXPRESSIONS match contract', () => {
  const expectedPaletteIds = ['cream', 'lavender', 'sky', 'mint', 'blush', 'butter', 'coral', 'slate'];
  assert.deepEqual(
    WANZI_PALETTES.map((p) => p.id),
    expectedPaletteIds,
  );
  for (const p of WANZI_PALETTES) {
    assert.ok(p.labelZh && p.labelEn);
    assert.match(p.baseHex, /^#[0-9A-F]{6}$/i);
    assert.match(p.shadeHex, /^#[0-9A-F]{6}$/i);
    assert.match(p.outlineHex, /^#[0-9A-F]{6}$/i);
    assert.equal(typeof p.cssFilter, 'string');
    assert.equal(typeof p.hueRotate, 'number');
    assert.equal(typeof p.saturate, 'number');
    assert.equal(typeof p.brightness, 'number');
  }

  assert.deepEqual(WANZI_PARTS.eyes, ['round', 'squint', 'closed', 'half', 'wink']);
  assert.deepEqual(WANZI_PARTS.mouths, ['omega', 'smile', 'open', 'frown', 'flat', 'sleep']);
  assert.deepEqual(WANZI_PARTS.blush, ['round', 'slash', 'none']);
  assert.deepEqual(WANZI_PARTS.accessories, ['none', 'sparkle', 'cookie', 'hands', 'question', 'anger', 'zzz']);
  assert.deepEqual(WANZI_PARTS.animations, ['breathe', 'bounce', 'sway', 'blink', 'none']);
  assert.ok(WANZI_PRESETS.length >= 6);

  assert.deepEqual(AGENT_STATE_EXPRESSIONS.idle, {
    eyes: 'round',
    mouth: 'omega',
    blush: 'round',
    accessory: 'none',
    animation: 'breathe',
  });
  assert.deepEqual(AGENT_STATE_EXPRESSIONS.thinking, {
    eyes: 'round',
    mouth: 'frown',
    blush: 'round',
    accessory: 'question',
    animation: 'sway',
  });
  assert.deepEqual(AGENT_STATE_EXPRESSIONS.running, {
    eyes: 'half',
    mouth: 'flat',
    blush: 'round',
    accessory: 'none',
    animation: 'bounce',
  });
  assert.deepEqual(AGENT_STATE_EXPRESSIONS.done, {
    eyes: 'round',
    mouth: 'open',
    blush: 'round',
    accessory: 'sparkle',
    animation: 'bounce',
  });
  assert.deepEqual(AGENT_STATE_EXPRESSIONS.blocked, {
    eyes: 'squint',
    mouth: 'frown',
    blush: 'round',
    accessory: 'anger',
    animation: 'sway',
  });
  assert.deepEqual(AGENT_STATE_EXPRESSIONS.wait_auth, {
    eyes: 'round',
    mouth: 'frown',
    blush: 'round',
    accessory: 'question',
    animation: 'breathe',
  });
  assert.deepEqual(AGENT_STATE_EXPRESSIONS.sleeping, {
    eyes: 'closed',
    mouth: 'sleep',
    blush: 'slash',
    accessory: 'zzz',
    animation: 'breathe',
  });
});

test('recolorBodyPixels swaps fill/shade/outline while preserving transparency, highlight, and shadow', () => {
  // Construct 1x6 synthetic vertical strip (height=10 so highlightCutoffY=3.6)
  // Row 0: transparent exterior
  // Row 1: top white specular highlight (y=1 < 3.6)
  // Row 2: dark outline
  // Row 5: cream body fill
  // Row 7: mauve bottom shading
  // Row 9: cool slate drop shadow
  const width = 1;
  const height = 10;
  const data = new Uint8ClampedArray(width * height * 4);
  const setPx = (y, r, g, b, a = 255) => {
    const i = y * 4;
    data[i] = r;
    data[i + 1] = g;
    data[i + 2] = b;
    data[i + 3] = a;
  };
  setPx(0, 0, 0, 0, 0);
  setPx(1, 254, 250, 248, 255); // specular highlight
  setPx(2, 66, 47, 66, 255);    // outline
  setPx(5, 254, 235, 227, 255); // main cream fill
  setPx(7, 215, 180, 197, 255); // bottom shading
  setPx(9, 143, 138, 172, 255); // bottom drop shadow

  const out = recolorBodyPixels({ width, height, data }, 'mint');
  const getPx = (y) => Array.from(out.data.slice(y * 4, y * 4 + 4));

  assert.deepEqual(getPx(0), [0, 0, 0, 0], 'transparent exterior preserved');
  assert.deepEqual(getPx(1), [254, 250, 248, 255], 'top specular highlight preserved');
  assert.deepEqual(getPx(2), [45, 72, 62, 255], 'outline tinted to mint outlineHex #2D483E');
  assert.deepEqual(getPx(5), [217, 247, 232, 255], 'fill swapped to mint baseHex #D9F7E8');
  assert.deepEqual(getPx(7), [168, 214, 194, 255], 'shading swapped to mint shadeHex #A8D6C2');
  assert.deepEqual(getPx(9), [143, 138, 172, 255], 'bottom drop shadow preserved');
});

test('randomWanziSpec is deterministic for same seed and normalizeWanziSpec validates fields', () => {
  const a1 = randomWanziSpec('agent-alpha');
  const a2 = randomWanziSpec('agent-alpha');
  const b1 = randomWanziSpec('agent-beta');
  assert.deepEqual(a1, a2);
  assert.ok(WANZI_PALETTES.some((p) => p.id === a1.palette));
  assert.notDeepEqual(a1, b1);

  const normInvalid = normalizeWanziSpec({ palette: 'invalid', eyes: 'laser', blush: 'unknown' }, 'seed-1');
  assert.equal(normInvalid.palette, randomWanziSpec('seed-1').palette);
  assert.equal(normInvalid.eyes, randomWanziSpec('seed-1').eyes);

  const presetNorm = normalizeWanziSpec('cookie');
  assert.equal(presetNorm.accessory, 'cookie');
  assert.equal(presetNorm.palette, 'butter');
});

test('resolveWanziExpression overlays runtime expressions onto chosen palette/blush/idle base', () => {
  const blocked = resolveWanziExpression('blocked', { palette: 'lavender', blush: 'slash' });
  assert.equal(blocked.palette, 'lavender');
  assert.equal(blocked.blush, 'slash');
  assert.equal(blocked.eyes, 'squint');
  assert.equal(blocked.mouth, 'frown');
  assert.equal(blocked.accessory, 'anger');
  assert.equal(blocked.animation, 'sway');
  assert.equal(blocked.state, 'blocked');

  const sleepingDefaultBlush = resolveWanziExpression('sleeping', { palette: 'sky' });
  assert.equal(sleepingDefaultBlush.palette, 'sky');
  assert.equal(sleepingDefaultBlush.blush, 'slash');
  assert.equal(sleepingDefaultBlush.eyes, 'closed');
  assert.equal(sleepingDefaultBlush.mouth, 'sleep');
  assert.equal(sleepingDefaultBlush.accessory, 'zzz');

  const idleCustom = resolveWanziExpression('idle', { palette: 'butter', eyes: 'wink', accessory: 'cookie' });
  assert.equal(idleCustom.palette, 'butter');
  assert.equal(idleCustom.eyes, 'wink');
  assert.equal(idleCustom.accessory, 'cookie');
  assert.equal(idleCustom.mouth, 'omega');
  assert.equal(idleCustom.state, 'idle');
});

test('renderWanziAvatarHTML outputs stacked layers, attributes, and escapes untrusted inputs', () => {
  const html = renderWanziAvatarHTML(
    { palette: 'sky', eyes: 'round', mouth: 'open', blush: 'none', accessory: 'sparkle', animation: 'bounce', state: 'done' },
    { size: 48, assetBase: '/web/assets/wanzi/', className: 'hero"x', label: '<script>alert(1)</script>' },
  );
  assert.match(html, /class="wanzi-avatar wanzi-palette-sky wanzi-anim-bounce hero&quot;x"/);
  assert.match(html, /aria-label="&lt;script&gt;alert\(1\)&lt;\/script&gt;"/);
  assert.match(html, /data-wanzi-palette="sky"/);
  assert.match(html, /data-wanzi-state="done"/);
  assert.match(html, /src="\/web\/assets\/wanzi\/body-base\.png"/);
  assert.match(html, /src="\/web\/assets\/wanzi\/eyes-round\.png"/);
  assert.match(html, /src="\/web\/assets\/wanzi\/mouth-open\.png"/);
  assert.match(html, /src="\/web\/assets\/wanzi\/acc-sparkle\.png"/);
  assert.doesNotMatch(html, /blush-/);
  assert.match(html, /width: 48px; height: 48px;/);

  const staticHtml = renderWanziAvatarHTML({ palette: 'cream', animation: 'bounce' }, { showStateMotion: false });
  assert.match(staticHtml, /wanzi-anim-none/);
  assert.match(staticHtml, /data-wanzi-animation="none"/);
});

test('mountWanziAvatar works in fallback mode and updates cleanly', () => {
  const root = {
    innerHTML: '',
    querySelector() {
      return null;
    },
  };
  const ctrl = mountWanziAvatar(root, { palette: 'coral', eyes: 'half' }, { size: 40 });
  assert.match(root.innerHTML, /data-wanzi-palette="coral"/);
  assert.match(root.innerHTML, /eyes-half\.png/);

  ctrl.update({ palette: 'mint', eyes: 'round', accessory: 'sparkle', state: 'done' });
  assert.match(root.innerHTML, /data-wanzi-palette="mint"/);
  assert.match(root.innerHTML, /acc-sparkle\.png/);

  ctrl.destroy();
  assert.equal(root.innerHTML, '');
});

test('wanzi.css defines pixelated rendering, palettes, animations, and reduced-motion rule', () => {
  const css = readFileSync(WANZI_CSS_PATH, 'utf8');
  assert.match(css, /\.wanzi-avatar\s*\{/);
  assert.match(css, /image-rendering:\s*pixelated;/);
  for (const p of WANZI_PALETTES) {
    assert.match(css, new RegExp(`\\.wanzi-palette-${p.id}`));
  }
  for (const anim of WANZI_PARTS.animations) {
    assert.match(css, new RegExp(`\\.wanzi-anim-${anim}`));
  }
  assert.match(css, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
});
