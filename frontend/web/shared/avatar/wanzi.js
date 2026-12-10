/**
 * Clean-room Wanzi Pixel Avatar Engine.
 *
 * Zero Node built-ins; safe for browser, Node, and Bun ES module runtimes.
 * Provides 8 pastel mochi palettes, per-pixel body recoloring, 7-state agent
 * expression resolution, deterministic random generation, HTML rendering,
 * and progressive client-side <canvas> pixel-accurate mounting.
 */

export const WANZI_PALETTES = Object.freeze([
  {
    id: 'cream',
    labelZh: '原味奶油',
    labelEn: 'Cream',
    baseHex: '#FEEBE3',
    shadeHex: '#D7B4C5',
    outlineHex: '#422F42',
    hueRotate: 0,
    saturate: 1,
    brightness: 1,
    cssFilter: 'none',
  },
  {
    id: 'lavender',
    labelZh: '芋泥牛乳',
    labelEn: 'Lavender',
    baseHex: '#F3ECFF',
    shadeHex: '#D3C3EB',
    outlineHex: '#4A3B5C',
    hueRotate: 248,
    saturate: 0.75,
    brightness: 1.03,
    cssFilter: 'hue-rotate(248deg) saturate(0.75) brightness(1.03)',
  },
  {
    id: 'sky',
    labelZh: '海盐牛奶',
    labelEn: 'Sky',
    baseHex: '#EAF4FF',
    shadeHex: '#C2D7EC',
    outlineHex: '#38475C',
    hueRotate: 192,
    saturate: 0.72,
    brightness: 1.03,
    cssFilter: 'hue-rotate(192deg) saturate(0.72) brightness(1.03)',
  },
  {
    id: 'mint',
    labelZh: '薄荷奶冻',
    labelEn: 'Mint',
    baseHex: '#D9F7E8',
    shadeHex: '#A8D6C2',
    outlineHex: '#2D483E',
    hueRotate: 132,
    saturate: 0.68,
    brightness: 1.03,
    cssFilter: 'hue-rotate(132deg) saturate(0.68) brightness(1.03)',
  },
  {
    id: 'blush',
    labelZh: '樱花大福',
    labelEn: 'Blush',
    baseHex: '#FFEAF0',
    shadeHex: '#E9C3D2',
    outlineHex: '#523645',
    hueRotate: 334,
    saturate: 0.95,
    brightness: 1.02,
    cssFilter: 'hue-rotate(334deg) saturate(0.95) brightness(1.02)',
  },
  {
    id: 'butter',
    labelZh: '烤布蕾',
    labelEn: 'Butter',
    baseHex: '#FFF7DF',
    shadeHex: '#E8D4A8',
    outlineHex: '#544432',
    hueRotate: 28,
    saturate: 0.88,
    brightness: 1.03,
    cssFilter: 'hue-rotate(28deg) saturate(0.88) brightness(1.03)',
  },
  {
    id: 'coral',
    labelZh: '白桃乌龙',
    labelEn: 'Coral',
    baseHex: '#FFEDE3',
    shadeHex: '#E8C3B3',
    outlineHex: '#543934',
    hueRotate: 356,
    saturate: 0.95,
    brightness: 1.02,
    cssFilter: 'hue-rotate(356deg) saturate(0.95) brightness(1.02)',
  },
  {
    id: 'slate',
    labelZh: '芝麻奶霜',
    labelEn: 'Slate',
    baseHex: '#EEF1F7',
    shadeHex: '#C8D0DF',
    outlineHex: '#3B4050',
    hueRotate: 205,
    saturate: 0.18,
    brightness: 1.02,
    cssFilter: 'saturate(0.18) brightness(1.02)',
  },
]);

export const WANZI_PARTS = Object.freeze({
  eyes: Object.freeze(['round', 'squint', 'closed', 'half', 'wink']),
  mouths: Object.freeze(['omega', 'smile', 'open', 'frown', 'flat', 'sleep']),
  blush: Object.freeze(['round', 'slash', 'none']),
  accessories: Object.freeze(['none', 'sparkle', 'cookie', 'hands', 'question', 'anger', 'zzz']),
  animations: Object.freeze(['breathe', 'bounce', 'sway', 'blink', 'none']),
});

export const WANZI_PRESETS = Object.freeze([
  {
    id: 'classic',
    labelZh: '软糯元气',
    labelEn: 'Classic',
    palette: 'cream',
    eyes: 'round',
    mouth: 'omega',
    blush: 'round',
    accessory: 'none',
    animation: 'breathe',
  },
  {
    id: 'sparkle',
    labelZh: '闪耀星星',
    labelEn: 'Sparkle',
    palette: 'mint',
    eyes: 'round',
    mouth: 'open',
    blush: 'round',
    accessory: 'sparkle',
    animation: 'bounce',
  },
  {
    id: 'cookie',
    labelZh: '曲奇时刻',
    labelEn: 'Cookie',
    palette: 'butter',
    eyes: 'squint',
    mouth: 'smile',
    blush: 'round',
    accessory: 'cookie',
    animation: 'breathe',
  },
  {
    id: 'wink',
    labelZh: '眨眼问好',
    labelEn: 'Wink',
    palette: 'blush',
    eyes: 'wink',
    mouth: 'smile',
    blush: 'round',
    accessory: 'none',
    animation: 'sway',
  },
  {
    id: 'curious',
    labelZh: '好奇思索',
    labelEn: 'Curious',
    palette: 'lavender',
    eyes: 'round',
    mouth: 'frown',
    blush: 'round',
    accessory: 'question',
    animation: 'sway',
  },
  {
    id: 'focused',
    labelZh: '专注执行',
    labelEn: 'Focused',
    palette: 'sky',
    eyes: 'half',
    mouth: 'flat',
    blush: 'round',
    accessory: 'none',
    animation: 'bounce',
  },
  {
    id: 'polite',
    labelZh: '乖巧待命',
    labelEn: 'Polite',
    palette: 'coral',
    eyes: 'closed',
    mouth: 'smile',
    blush: 'round',
    accessory: 'hands',
    animation: 'breathe',
  },
  {
    id: 'sleepy',
    labelZh: '打盹小憩',
    labelEn: 'Sleepy',
    palette: 'slate',
    eyes: 'closed',
    mouth: 'sleep',
    blush: 'slash',
    accessory: 'zzz',
    animation: 'breathe',
  },
]);

export const AGENT_STATE_EXPRESSIONS = Object.freeze({
  idle: Object.freeze({
    eyes: 'round',
    mouth: 'omega',
    blush: 'round',
    accessory: 'none',
    animation: 'breathe',
  }),
  thinking: Object.freeze({
    eyes: 'round',
    mouth: 'frown',
    blush: 'round',
    accessory: 'question',
    animation: 'sway',
  }),
  running: Object.freeze({
    eyes: 'half',
    mouth: 'flat',
    blush: 'round',
    accessory: 'none',
    animation: 'bounce',
  }),
  done: Object.freeze({
    eyes: 'round',
    mouth: 'open',
    blush: 'round',
    accessory: 'sparkle',
    animation: 'bounce',
  }),
  blocked: Object.freeze({
    eyes: 'squint',
    mouth: 'frown',
    blush: 'round',
    accessory: 'anger',
    animation: 'sway',
  }),
  wait_auth: Object.freeze({
    eyes: 'round',
    mouth: 'frown',
    blush: 'round',
    accessory: 'question',
    animation: 'breathe',
  }),
  sleeping: Object.freeze({
    eyes: 'closed',
    mouth: 'sleep',
    blush: 'slash',
    accessory: 'zzz',
    animation: 'breathe',
  }),
});

const PALETTE_MAP = new Map(WANZI_PALETTES.map((p) => [p.id, p]));
const PRESET_MAP = new Map(WANZI_PRESETS.map((p) => [p.id, p]));

const DEFAULT_SPEC = Object.freeze({
  palette: 'cream',
  eyes: 'round',
  mouth: 'omega',
  blush: 'round',
  accessory: 'none',
  animation: 'breathe',
});

function hashSeed(seed) {
  const str = String(seed);
  let h = 2166136261;
  for (let i = 0; i < str.length; i += 1) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function createRng(seed) {
  if (seed === undefined || seed === null || seed === '') {
    return () => Math.random();
  }
  let state = typeof seed === 'number' && Number.isFinite(seed) ? (seed >>> 0) || 1 : hashSeed(seed) || 1;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function pickFrom(list, rng) {
  return list[Math.floor(rng() * list.length) % list.length];
}

function parseHexRgb(hex) {
  const clean = String(hex || '').replace(/^#/, '');
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) {
    return [254, 235, 227];
  }
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function resolvePalette(paletteOrId) {
  if (paletteOrId && typeof paletteOrId === 'object') {
    if (paletteOrId.id && PALETTE_MAP.has(paletteOrId.id) && !paletteOrId.baseHex) {
      return PALETTE_MAP.get(paletteOrId.id);
    }
    if (paletteOrId.baseHex) {
      return paletteOrId;
    }
  }
  return PALETTE_MAP.get(String(paletteOrId || 'cream')) || WANZI_PALETTES[0];
}

/**
 * Recolor the cream body-base pixels inside an ImageData-like buffer while
 * preserving dark outlines (tinted to outlineHex), upper specular highlights,
 * and the bottom slate drop shadow.
 */
export function recolorBodyPixels(imageData, paletteOrId) {
  if (!imageData || !imageData.data || !imageData.width || !imageData.height) {
    throw new TypeError('recolorBodyPixels requires an ImageData-like { width, height, data } object');
  }

  const palette = resolvePalette(paletteOrId);
  const baseRgb = parseHexRgb(palette.baseHex);
  const shadeRgb = parseHexRgb(palette.shadeHex);
  const outlineRgb = parseHexRgb(palette.outlineHex);

  const { width, height, data } = imageData;
  const out = new Uint8ClampedArray(data);
  const highlightCutoffY = height * 0.36;

  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idx = (y * width + x) * 4;
      const a = out[idx + 3];
      if (a < 128) {
        continue;
      }

      const r = out[idx];
      const g = out[idx + 1];
      const b = out[idx + 2];

      const isOutline = r < 115 && g < 115 && b < 115;
      if (isOutline) {
        out[idx] = outlineRgb[0];
        out[idx + 1] = outlineRgb[1];
        out[idx + 2] = outlineRgb[2];
        continue;
      }

      const isShadow = (b - r) >= 14 && r < 190;
      if (isShadow) {
        continue;
      }

      const isHighlight = y < highlightCutoffY && r >= 246 && g >= 243 && b >= 240;
      if (isHighlight) {
        continue;
      }

      const isShade = r < 242 || g < 218;
      const target = isShade ? shadeRgb : baseRgb;
      out[idx] = target[0];
      out[idx + 1] = target[1];
      out[idx + 2] = target[2];
    }
  }

  if (typeof ImageData === 'function' && imageData instanceof ImageData) {
    return new ImageData(out, width, height);
  }
  return { width, height, data: out };
}

/**
 * Generate a Wanzi avatar specification, deterministic when `seed` is provided.
 */
export function randomWanziSpec(seed) {
  const rng = createRng(seed);
  const palette = pickFrom(WANZI_PALETTES, rng).id;
  const eyes = pickFrom(WANZI_PARTS.eyes, rng);
  const mouth = pickFrom(WANZI_PARTS.mouths, rng);
  const blush = rng() < 0.72 ? 'round' : rng() < 0.9 ? 'slash' : 'none';
  const accRoll = rng();
  const accessory = accRoll < 0.45 ? 'none' : pickFrom(WANZI_PARTS.accessories.slice(1), rng);
  const animation = pickFrom(['breathe', 'bounce', 'sway', 'blink'], rng);
  return {
    palette,
    eyes,
    mouth,
    blush,
    accessory,
    animation,
  };
}

/**
 * Normalize an arbitrary spec (preset id string, partial object, or null/undefined)
 * into a canonical Wanzi specification.
 */
export function normalizeWanziSpec(spec, seed) {
  const fallback = seed !== undefined && seed !== null && seed !== '' ? randomWanziSpec(seed) : DEFAULT_SPEC;
  let raw = spec;
  if (typeof raw === 'string') {
    if (PRESET_MAP.has(raw)) {
      raw = PRESET_MAP.get(raw);
    } else if (PALETTE_MAP.has(raw)) {
      raw = { palette: raw };
    } else {
      raw = null;
    }
  }
  const obj = raw && typeof raw === 'object' ? raw : {};

  const palette = PALETTE_MAP.has(obj.palette) ? obj.palette : fallback.palette;
  const eyes = WANZI_PARTS.eyes.includes(obj.eyes) ? obj.eyes : fallback.eyes;
  const mouth = WANZI_PARTS.mouths.includes(obj.mouth) ? obj.mouth : fallback.mouth;
  const blush = WANZI_PARTS.blush.includes(obj.blush) ? obj.blush : fallback.blush;
  const accessory = WANZI_PARTS.accessories.includes(obj.accessory) ? obj.accessory : fallback.accessory;
  const animation = WANZI_PARTS.animations.includes(obj.animation) ? obj.animation : fallback.animation;

  const out = {
    palette,
    eyes,
    mouth,
    blush,
    accessory,
    animation,
  };
  if (typeof obj.state === 'string' && Object.prototype.hasOwnProperty.call(AGENT_STATE_EXPRESSIONS, obj.state)) {
    out.state = obj.state;
  }
  return out;
}

/**
 * Overlay a runtime agent state expression onto an agent's chosen palette,
 * blush, or custom idle base look.
 */
export function resolveWanziExpression(agentState, baseSpec) {
  const rawObj =
    typeof baseSpec === 'string'
      ? PRESET_MAP.get(baseSpec) || (PALETTE_MAP.has(baseSpec) ? { palette: baseSpec } : {})
      : baseSpec && typeof baseSpec === 'object'
        ? baseSpec
        : {};
  const base = normalizeWanziSpec(baseSpec);

  const normalizedState = String(agentState || '').trim().toLowerCase();
  const stateExpr = AGENT_STATE_EXPRESSIONS[normalizedState];
  if (!stateExpr) {
    return base;
  }

  const hasExplicitBlush = WANZI_PARTS.blush.includes(rawObj.blush);
  if (normalizedState === 'idle') {
    return {
      palette: base.palette,
      eyes: WANZI_PARTS.eyes.includes(rawObj.eyes) ? rawObj.eyes : stateExpr.eyes,
      mouth: WANZI_PARTS.mouths.includes(rawObj.mouth) ? rawObj.mouth : stateExpr.mouth,
      blush: hasExplicitBlush ? rawObj.blush : stateExpr.blush,
      accessory: WANZI_PARTS.accessories.includes(rawObj.accessory) ? rawObj.accessory : stateExpr.accessory,
      animation: WANZI_PARTS.animations.includes(rawObj.animation) ? rawObj.animation : stateExpr.animation,
      state: 'idle',
    };
  }

  return {
    palette: base.palette,
    eyes: stateExpr.eyes,
    mouth: stateExpr.mouth,
    blush: hasExplicitBlush ? rawObj.blush : stateExpr.blush,
    accessory: stateExpr.accessory,
    animation: stateExpr.animation,
    state: normalizedState,
  };
}

function normalizeAssetBase(assetBase) {
  const raw = String(assetBase || '/web/assets/wanzi').trim();
  return raw.replace(/\/+$/, '') || '/web/assets/wanzi';
}

function getLayerUrls(spec, assetBase) {
  const base = normalizeAssetBase(assetBase);
  const urls = {
    body: `${base}/body-base.png`,
    blush: spec.blush !== 'none' ? `${base}/blush-${spec.blush}.png` : null,
    eyes: `${base}/eyes-${spec.eyes}.png`,
    mouth: `${base}/mouth-${spec.mouth}.png`,
    accessory: spec.accessory !== 'none' ? `${base}/acc-${spec.accessory}.png` : null,
  };
  return urls;
}

/**
 * Render crisp pixel-art stacked <img> Wanzi avatar HTML.
 */
export function renderWanziAvatarHTML(
  spec,
  { size = 36, assetBase = '/web/assets/wanzi', className = '', label = '', showStateMotion = true, avatarId = '' } = {},
) {
  const resolved = normalizeWanziSpec(spec);
  const palette = resolvePalette(resolved.palette);
  const safeSize = Number.isFinite(Number(size)) && Number(size) > 0 ? Math.round(Number(size)) : 36;
  const anim = showStateMotion ? resolved.animation : 'none';
  const stateAttr = resolved.state || 'idle';
  const urls = getLayerUrls(resolved, assetBase);

  const classes = ['wanzi-avatar', `wanzi-palette-${resolved.palette}`, `wanzi-anim-${anim}`];
  if (className) {
    for (const token of String(className).trim().split(/\s+/)) {
      if (token) classes.push(token);
    }
  }

  const ariaLabel = label ? esc(label) : esc(`Wanzi avatar (${palette.labelEn}, ${stateAttr})`);
  const recoloredSyncUrl = RECOLORED_BODY_URL_SYNC.get(`${urls.body}::${resolved.palette}`);
  const bodySrc = recoloredSyncUrl || urls.body;
  const filterStyle = !recoloredSyncUrl && palette.cssFilter && palette.cssFilter !== 'none' ? `filter: ${esc(palette.cssFilter)};` : '';
  const idAttr = avatarId ? `data-wanzi-id="${esc(avatarId)}" ` : '';

  const layers = [
    `<img class="wanzi-layer wanzi-layer-body" src="${esc(bodySrc)}" data-wanzi-base-src="${esc(urls.body)}" alt="" aria-hidden="true" draggable="false" decoding="async"${filterStyle ? ` style="${filterStyle}"` : ''} />`,
  ];
  if (urls.blush) {
    layers.push(
      `<img class="wanzi-layer wanzi-layer-blush" src="${esc(urls.blush)}" alt="" aria-hidden="true" draggable="false" decoding="async" />`,
    );
  }
  layers.push(
    `<img class="wanzi-layer wanzi-layer-eyes" src="${esc(urls.eyes)}" alt="" aria-hidden="true" draggable="false" decoding="async" />`,
  );
  layers.push(
    `<img class="wanzi-layer wanzi-layer-mouth" src="${esc(urls.mouth)}" alt="" aria-hidden="true" draggable="false" decoding="async" />`,
  );
  if (urls.accessory) {
    layers.push(
      `<img class="wanzi-layer wanzi-layer-accessory" src="${esc(urls.accessory)}" alt="" aria-hidden="true" draggable="false" decoding="async" />`,
    );
  }

  return (
    `<span class="${esc(classes.join(' '))}" ` +
    `role="img" aria-label="${ariaLabel}" ` +
    idAttr +
    `data-wanzi-palette="${esc(resolved.palette)}" ` +
    `data-wanzi-state="${esc(stateAttr)}" ` +
    `data-wanzi-eyes="${esc(resolved.eyes)}" ` +
    `data-wanzi-mouth="${esc(resolved.mouth)}" ` +
    `data-wanzi-blush="${esc(resolved.blush)}" ` +
    `data-wanzi-accessory="${esc(resolved.accessory)}" ` +
    `data-wanzi-animation="${esc(anim)}" ` +
    `data-wanzi-nudge="idle" ` +
    `style="--wanzi-size: ${safeSize}px; width: ${safeSize}px; height: ${safeSize}px;">` +
    layers.join('') +
    `</span>`
  );
}

// Global single-avatar Wanzi motion coordinator (Endgame UI-2):
// - Default static (initial observation never animates).
// - Triggers one gentle nudge (~460ms) ONLY on a real activity state change.
// - Never loops while running; strictly at most ONE Wanzi moves at any instant.
const WANZI_NUDGE_MS = 460;
const lastStateByAvatarId = new Map();
let activeNudge = null;

function prefersReducedMotion() {
  try {
    return Boolean(globalThis.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
  } catch {
    return false;
  }
}

function clearActiveNudge() {
  if (!activeNudge) return;
  const cur = activeNudge;
  activeNudge = null;
  if (cur.timer != null) clearTimeout(cur.timer);
  try {
    cur.el?.removeEventListener?.('animationend', cur.onEnd);
    if (cur.el?.dataset) cur.el.dataset.wanziNudge = 'idle';
    cur.el?.setAttribute?.('data-wanzi-nudge', 'idle');
  } catch {}
}

export function getActiveWanziNudgeId() {
  return activeNudge ? activeNudge.id : null;
}

export function resetWanziMotionCoordinator() {
  clearActiveNudge();
  lastStateByAvatarId.clear();
}

export function observeWanziStateTransition(el, avatarId, nextState, { durationMs = WANZI_NUDGE_MS } = {}) {
  const id = String(avatarId || '').trim();
  const state = String(nextState || 'idle').trim() || 'idle';
  if (!id) return false;
  if (!lastStateByAvatarId.has(id)) {
    lastStateByAvatarId.set(id, state);
    return false;
  }
  const prev = lastStateByAvatarId.get(id);
  if (prev === state) {
    return false;
  }
  lastStateByAvatarId.set(id, state);
  if (prefersReducedMotion() || !el) return false;
  const anim = el.dataset?.wanziAnimation ?? el.getAttribute?.('data-wanzi-animation') ?? 'none';
  if (anim === 'none') return false;
  // Single-avatar mutex: never animate two Wanzis simultaneously.
  if (activeNudge) return false;
  const onEnd = () => {
    if (activeNudge && activeNudge.id === id) clearActiveNudge();
  };
  try {
    if (el.dataset) el.dataset.wanziNudge = 'active';
    el.setAttribute?.('data-wanzi-nudge', 'active');
    el.addEventListener?.('animationend', onEnd, { once: true });
  } catch {}
  const timer = setTimeout(onEnd, Math.max(80, Number(durationMs) || WANZI_NUDGE_MS));
  activeNudge = { id, el, onEnd, timer };
  return true;
}

export function syncWanziActivityTransitions(root, opts = {}) {
  if (!root || typeof root.querySelectorAll !== 'function') return [];
  hydrateWanziBodies(root);
  const nudged = [];
  for (const el of root.querySelectorAll('.wanzi-avatar[data-wanzi-id]')) {
    const id = el.dataset?.wanziId ?? el.getAttribute?.('data-wanzi-id') ?? '';
    const st = el.dataset?.wanziState ?? el.getAttribute?.('data-wanzi-state') ?? 'idle';
    if (observeWanziStateTransition(el, id, st, opts)) {
      nudged.push(id);
    }
  }
  return nudged;
}

const IMAGE_CACHE = new Map();
const RECOLORED_BODY_CACHE = new Map();
const RECOLORED_BODY_URL_SYNC = new Map();

function getRecoloredBodyDataUrl(baseSrc, paletteId) {
  const key = `${baseSrc}::${paletteId}`;
  if (RECOLORED_BODY_CACHE.has(key)) {
    return RECOLORED_BODY_CACHE.get(key);
  }
  const promise = loadImageCached(baseSrc).then((bodyImg) => {
    if (typeof document === 'undefined' || typeof document.createElement !== 'function') {
      throw new Error('Document unavailable');
    }
    const canvas = document.createElement('canvas');
    const ctx = canvas?.getContext?.('2d');
    if (!ctx) throw new Error('2d context unavailable');
    const w = bodyImg.naturalWidth || bodyImg.width || 180;
    const h = bodyImg.naturalHeight || bodyImg.height || 180;
    canvas.width = w;
    canvas.height = h;
    ctx.imageSmoothingEnabled = false;
    ctx.clearRect(0, 0, w, h);
    ctx.drawImage(bodyImg, 0, 0, w, h);
    const raw = ctx.getImageData(0, 0, w, h);
    const recolored = recolorBodyPixels(raw, paletteId);
    ctx.putImageData(recolored, 0, 0);
    const dataUrl = canvas.toDataURL('image/png');
    RECOLORED_BODY_URL_SYNC.set(key, dataUrl);
    return dataUrl;
  });
  RECOLORED_BODY_CACHE.set(key, promise);
  return promise;
}

/**
 * Replace CSS hue-rotate filter tinting on inline <img> Wanzi avatars with cached
 * pixel-exact wagashi recolored body PNGs (preserving cream shadow & outline purity).
 */
export function hydrateWanziBodies(root) {
  if (!root || typeof root.querySelectorAll !== 'function') return;
  if (typeof document === 'undefined' || typeof Image !== 'function') return;
  for (const avatarEl of root.querySelectorAll('.wanzi-avatar[data-wanzi-palette]')) {
    const paletteId = avatarEl.dataset?.wanziPalette || avatarEl.getAttribute?.('data-wanzi-palette') || 'cream';
    if (!paletteId || paletteId === 'cream') continue;
    const bodyImgEl = avatarEl.querySelector?.('.wanzi-layer-body');
    if (!bodyImgEl) continue;
    if (bodyImgEl.dataset?.wanziHydratedPalette === paletteId) continue;
    const baseSrc = bodyImgEl.dataset?.wanziBaseSrc || bodyImgEl.getAttribute?.('data-wanzi-base-src') || bodyImgEl.getAttribute?.('src') || '/web/assets/wanzi/body-base.png';
    if (!baseSrc || baseSrc.startsWith('data:')) continue;
    const syncUrl = RECOLORED_BODY_URL_SYNC.get(`${baseSrc}::${paletteId}`);
    if (syncUrl) {
      bodyImgEl.src = syncUrl;
      if (bodyImgEl.style) bodyImgEl.style.filter = 'none';
      if (bodyImgEl.dataset) bodyImgEl.dataset.wanziHydratedPalette = paletteId;
      continue;
    }
    getRecoloredBodyDataUrl(baseSrc, paletteId)
      .then((dataUrl) => {
        if (!bodyImgEl.isConnected) return;
        const currentPalette = avatarEl.dataset?.wanziPalette || avatarEl.getAttribute?.('data-wanzi-palette') || '';
        if (currentPalette !== paletteId) return;
        bodyImgEl.src = dataUrl;
        if (bodyImgEl.style) bodyImgEl.style.filter = 'none';
        if (bodyImgEl.dataset) bodyImgEl.dataset.wanziHydratedPalette = paletteId;
      })
      .catch(() => {});
  }
}

function loadImageCached(url) {
  if (IMAGE_CACHE.has(url)) {
    return IMAGE_CACHE.get(url);
  }
  const promise = new Promise((resolve, reject) => {
    if (typeof Image !== 'function') {
      reject(new Error('Image constructor unavailable'));
      return;
    }
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.decoding = 'async';
    img.onload = () => resolve(img);
    img.onerror = (err) => reject(err || new Error(`Failed to load ${url}`));
    img.src = url;
  });
  IMAGE_CACHE.set(url, promise);
  return promise;
}

/**
 * Mount a Wanzi avatar into a DOM container with progressive pixel-accurate
 * <canvas> palette swapping and graceful layered <img> fallback.
 */
export function mountWanziAvatar(rootEl, spec, opts = {}) {
  if (!rootEl) {
    return null;
  }

  let currentSpec = normalizeWanziSpec(spec);
  let currentOpts = { ...opts };
  let mountEpoch = 0;
  let destroyed = false;

  const renderIntoRoot = () => {
    if (destroyed) return;
    mountEpoch += 1;
    const epoch = mountEpoch;
    rootEl.innerHTML = renderWanziAvatarHTML(currentSpec, currentOpts);
    const avatarEl = rootEl.querySelector('.wanzi-avatar');
    if (!avatarEl) return;

    if (typeof document === 'undefined' || typeof document.createElement !== 'function') {
      return;
    }
    const testCanvas = document.createElement('canvas');
    if (!testCanvas || typeof testCanvas.getContext !== 'function') {
      return;
    }
    const ctx = testCanvas.getContext('2d');
    if (!ctx) {
      return;
    }

    const assetBase = currentOpts.assetBase || '/web/assets/wanzi';
    const urls = getLayerUrls(currentSpec, assetBase);
    const layerOrder = [urls.body, urls.blush, urls.eyes, urls.mouth, urls.accessory].filter(Boolean);

    Promise.all(layerOrder.map(loadImageCached))
      .then((images) => {
        if (destroyed || epoch !== mountEpoch) return;
        const bodyImg = images[0];
        const w = bodyImg.naturalWidth || bodyImg.width || 180;
        const h = bodyImg.naturalHeight || bodyImg.height || 180;

        testCanvas.width = w;
        testCanvas.height = h;
        ctx.imageSmoothingEnabled = false;
        ctx.clearRect(0, 0, w, h);
        ctx.drawImage(bodyImg, 0, 0, w, h);

        const rawBody = ctx.getImageData(0, 0, w, h);
        const recolored = recolorBodyPixels(rawBody, currentSpec.palette);
        ctx.putImageData(recolored, 0, 0);

        for (let i = 1; i < images.length; i += 1) {
          ctx.drawImage(images[i], 0, 0, w, h);
        }

        testCanvas.className = 'wanzi-canvas';
        testCanvas.setAttribute('aria-hidden', 'true');
        avatarEl.innerHTML = '';
        avatarEl.appendChild(testCanvas);
        avatarEl.setAttribute('data-wanzi-mode', 'canvas');
      })
      .catch(() => {
        // Keep crisp layered <img> fallback when Image loading or canvas pixel access is unavailable.
      });
  };

  renderIntoRoot();

  return {
    update(nextSpec, nextOpts) {
      if (destroyed) return;
      if (nextSpec !== undefined) {
        currentSpec = normalizeWanziSpec(nextSpec);
      }
      if (nextOpts && typeof nextOpts === 'object') {
        currentOpts = { ...currentOpts, ...nextOpts };
      }
      renderIntoRoot();
    },
    destroy() {
      destroyed = true;
      mountEpoch += 1;
      if (rootEl) {
        rootEl.innerHTML = '';
      }
    },
  };
}
