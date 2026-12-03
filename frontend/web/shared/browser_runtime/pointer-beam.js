// Computer Use presentation. The pointer transport remains the input authority.
import { normalizeOpticalTheme, resolveDocumentOpticalAppearance } from '../optical/motion-v4.js';
import {
  createSweep05Renderer, geometryFromSamples, renderSweep05ToImageData,
  HISTORY_MS, IDLE_MS, LIGHT_SURFACE_STATUS, REAR_PX,
} from '../optical/sweep05-v45.js';

export const OPTICAL_MODEL = 'v4.5-continuous-sweep-05';
export const CALIBRATION_STATUS = 'FROZEN_SWEEP05_AUTHORITY';
export const WAITING_USER_CONFIRMATION = true;
export const POINTER_AUTHORITY_CONFIG = Object.freeze({
  id: OPTICAL_MODEL,
  calibration_status: CALIBRATION_STATUS,
  waiting_user_confirmation: WAITING_USER_CONFIRMATION,
  optical_model: OPTICAL_MODEL,
  rest_diameter_px: 6.5,
  position_lag_ms: 0,
  orientation_lag_ms: 0,
  idle_timeout_ms: IDLE_MS,
  light_surface_status: LIGHT_SURFACE_STATUS,
  click_ref_ms: 170,
  click_tighten_ratio: 0.18,
  separate_focus_dot: false,
  click_ring_or_ripple: false,
});
export const POINTER_PRESETS = Object.freeze({
  [OPTICAL_MODEL]: POINTER_AUTHORITY_CONFIG,
  'v4.2': POINTER_AUTHORITY_CONFIG,
  balanced: POINTER_AUTHORITY_CONFIG,
});

export const getPresetConfig = () => POINTER_AUTHORITY_CONFIG;

export function mapGuestToOverlay(gx, gy, rect, viewport) {
  const vw = Math.max(1, Number(viewport?.width) || 1);
  const vh = Math.max(1, Number(viewport?.height) || 1);
  const rw = Math.max(0, Number(rect?.width) || 0);
  const rh = Math.max(0, Number(rect?.height) || 0);
  return { x: (Number(gx) * rw) / vw, y: (Number(gy) * rh) / vh };
}

export const mapGuestToCanvas = mapGuestToOverlay;

const BUFFER_SIZE = 1024;
const OBSERVED = 'observed_execution';
const INTERPOLATED = 'presentation_interpolated';
const CLICK_MS = POINTER_AUTHORITY_CONFIG.click_ref_ms;
const CLICK_TIGHTEN = POINTER_AUTHORITY_CONFIG.click_tighten_ratio;
const MOVE_STATES = new Set(['move', 'drag_start', 'drag_move', 'drag_end']);
const PAUSED_STATES = new Set(['paused', 'disconnected']);
let instanceSequence = 0;

function metric() {
  const values = new Float64Array(512);
  let n = 0;
  let max = 0;
  let sum = 0;
  return {
    add(value) {
      values[n++ % values.length] = value;
      max = Math.max(max, value);
      sum += value;
    },
    mean: () => n ? sum / n : 0,
    read() {
      const size = Math.min(n, values.length);
      const samples = Array.from({ length: size }, (_, i) => values[(n - size + i) % values.length]);
      const sorted = samples.slice().sort((a, b) => a - b);
      const at = p => sorted[Math.max(0, Math.ceil(size * p) - 1)] ?? 0;
      return { samples, p50: at(0.5), p95: at(0.95), p99: at(0.99), max };
    },
  };
}

export function mountPointerOverlay({
  root, img, win = null, doc = null, theme = null, dark = null,
  reducedMotion = null, nowFn = null, onRender = null,
} = {}) {
  const ownerDoc = doc || img?.ownerDocument || root?.ownerDocument;
  const view = win || ownerDoc?.defaultView || globalThis;
  const clock = () => view.performance?.now?.() ?? Date.now();
  const getNow = typeof nowFn === 'function' ? nowFn : clock;
  if (!root || !img || !ownerDoc) {
    const noop = () => {};
    return {
      element: null, canvas: null, svg: null, update: noop, ingestEvents: noop,
      clear: noop, setTheme: noop, setPreset: noop, setReducedMotion: noop,
      setTarget: noop, syncBounds: noop, renderAt: noop, setDeterministicPreview: noop,
      getDiagnostics: () => ({ mounted: false }), destroy: noop,
    };
  }
  let targetEl = img;

  if (root.style && !root.style.position) {
    const position = view.getComputedStyle?.(root)?.position;
    if (!position || position === 'static') root.style.position = 'relative';
  }
  const instancePrefix = `mimi-v45-ptr-${++instanceSequence}`;
  const canvas = ownerDoc.createElement('canvas');
  canvas.setAttribute('data-cu-pointer-overlay', 'true');
  canvas.setAttribute('data-optical-model', OPTICAL_MODEL);
  canvas.setAttribute('data-instance-prefix', instancePrefix);
  canvas.setAttribute('aria-hidden', 'true');
  Object.assign(canvas.style, {
    position: 'absolute', left: '0px', top: '0px', width: '0px', height: '0px',
    pointerEvents: 'none', zIndex: '2', margin: '0', padding: '0', border: '0',
    background: 'transparent', display: 'none',
  });
  let context = null;
  try { context = canvas.getContext?.('2d') ?? null; } catch {}
  root.append?.(canvas);

  const renderer = createSweep05Renderer(BUFFER_SIZE + 1);
  const { geometry } = renderer;
  const samplesX = new Float64Array(BUFFER_SIZE);
  const samplesY = new Float64Array(BUFFER_SIZE);
  const samplesT = new Float64Array(BUFFER_SIZE);
  const points = new Float64Array((BUFFER_SIZE + 1) * 2);
  const position = new Float64Array(2);
  const velocity = new Float64Array(2);
  const acceleration = new Float64Array(2);
  const compute = metric(), cadence = metric(), latency = metric(), sourceLatency = metric();

  let lastHandle = null, lastGeneration = -1, lastScene = -1, lastWindow = -1, lastSeq = -1;
  let owner = 'none', connected = false, mode = 'normal';
  let pointerState = 'idle', pointerConfirmed = false, dragging = false;
  const clickActions = new Set();
  let guestX = 0, guestY = 0;
  let visible = false, cursorSuppressed = false, destroyed = false, preview = false;
  let viewportW = 1280, viewportH = 800;
  let width = 0, height = 0, left = 0, top = 0, dpr = 1;
  let sx = 0, sy = 0, rasterW = 0, rasterH = 0;
  let image = null, oldX = 0, oldY = 0, oldW = 0, oldH = 0;
  let sampleHead = 0, sampleCount = 0, historyArc = 0;
  let lastClockKind = null, lastSourceTime = null, sourceOffset = null, eventLocalTime = -Infinity;
  let sampleTime = -Infinity, arrivalTime = -Infinity, moveAt = -Infinity, clickAt = -Infinity, pulse = 0;
  let sourceTimestamp = null, ignoredInterpolation = 0, interpolatedSegments = 0;
  let pendingEvent = false, pendingSourceTimestamp = null;
  let rafId = null, lastRaf = null, idleCallbacks = 0, frameCount = 0;
  let dirty = true, lastMoving = false, lastPaintPulse = -1;
  let explicitTheme = theme ? normalizeOpticalTheme(theme) : undefined;
  let explicitDark = typeof dark === 'boolean' ? dark : undefined;
  let currentTheme = 'violet', currentDark = true;
  let explicitReduced = typeof reducedMotion === 'boolean' ? reducedMotion : null;
  const mediaQuery = view.matchMedia?.('(prefers-reduced-motion: reduce)');
  const reduced = () => explicitReduced ?? Boolean(mediaQuery?.matches);

  function setCursor(suppress) {
    if (cursorSuppressed === suppress) return;
    cursorSuppressed = suppress;
    if (targetEl?.style) targetEl.style.cursor = suppress ? 'none' : '';
  }

  function erase() {
    if (oldW && oldH) context?.clearRect(oldX, oldY, oldW, oldH);
    oldW = oldH = 0;
  }

  function stopRaf() {
    if (rafId !== null) view.cancelAnimationFrame?.(rafId);
    rafId = lastRaf = null;
  }

  function resetHistory() {
    sampleHead = sampleCount = historyArc = interpolatedSegments = 0;
    moveAt = sampleTime = -Infinity;
    lastClockKind = lastSourceTime = sourceOffset = null;
    eventLocalTime = -Infinity;
  }

  function notify() {
    if (onRender) {
      try { onRender(getDiagnostics()); } catch {}
    }
  }

  function clear(reason = 'cleared', notifyRender = true) {
    stopRaf();
    erase();
    resetHistory();
    pendingEvent = false;
    visible = preview = dragging = pointerConfirmed = false;
    clickAt = -Infinity;
    pulse = geometry.q = geometry.speed = geometry.angle = geometry.cap = geometry.n = 0;
    pointerState = reason === 'disconnected' ? 'disconnected' : 'paused';
    setCursor(false);
    canvas.style.display = 'none';
    dirty = true;
    if (notifyRender) notify();
  }

  function indexedSample(back) {
    return (sampleHead - back + BUFFER_SIZE) % BUFFER_SIZE;
  }

  function trimHistory() {
    let arc = 0;
    for (let back = 1; back < sampleCount; back++) {
      const i = indexedSample(back), j = indexedSample(back - 1);
      if (samplesT[i] < sampleTime - HISTORY_MS) {
        sampleCount = back;
        break;
      }
      const dx = (samplesX[i] - samplesX[j]) * sx;
      const dy = (samplesY[i] - samplesY[j]) * sy;
      arc += Math.sqrt(dx * dx + dy * dy);
      if (arc >= REAR_PX) {
        // Keep the endpoint needed to clip the boundary segment at 330 CSS px.
        sampleCount = back + 1;
        break;
      }
    }
    historyArc = Math.min(REAR_PX, arc);
  }

  function appendSample(x, y, t) {
    if (sampleCount && t === samplesT[sampleHead]) {
      // Two transitions can share a clock tick. Only the latest coordinate is
      // useful for velocity at that timestamp. State/confirmation is separate.
      if (x === samplesX[sampleHead] && y === samplesY[sampleHead]) return;
    } else {
      sampleHead = (sampleHead + 1) % BUFFER_SIZE;
      sampleCount = Math.min(BUFFER_SIZE, sampleCount + 1);
    }
    samplesX[sampleHead] = x;
    samplesY[sampleHead] = y;
    samplesT[sampleHead] = t;
    trimHistory();
  }

  function buildGeometry(moving) {
    position[0] = guestX * sx;
    position[1] = guestY * sy;
    velocity.fill(0);
    acceleration.fill(0);
    points[0] = position[0];
    points[1] = position[1];
    let count = 1;
    interpolatedSegments = 0;
    if (moving && sampleCount > 1) {
      const prev = indexedSample(1);
      const dt = samplesT[sampleHead] - samplesT[prev];
      if (dt > 0) {
        velocity[0] = (samplesX[sampleHead] - samplesX[prev]) * sx / dt;
        velocity[1] = (samplesY[sampleHead] - samplesY[prev]) * sy / dt;
        if (sampleCount > 2) {
          const older = indexedSample(2);
          const priorDt = samplesT[prev] - samplesT[older];
          if (priorDt > 0) {
            acceleration[0] = (velocity[0] - (samplesX[prev] - samplesX[older]) * sx / priorDt) * 2 / (dt + priorDt);
            acceleration[1] = (velocity[1] - (samplesY[prev] - samplesY[older]) * sy / priorDt) * 2 / (dt + priorDt);
          }
        }
      }
      let arc = 0;
      for (let back = 1; back < sampleCount; back++) {
        const i = indexedSample(back);
        const x = samplesX[i] * sx, y = samplesY[i] * sy;
        const px = points[count * 2 - 2], py = points[count * 2 - 1];
        const dx = x - px, dy = y - py;
        const distance = Math.sqrt(dx * dx + dy * dy);
        if (distance < 1e-9) continue;
        const f = Math.min(1, (REAR_PX - arc) / distance);
        points[count * 2] = px + f * dx;
        points[count * 2 + 1] = py + f * dy;
        count++;
        // Segment interiors and swept-arc resamples are presentation geometry.
        interpolatedSegments++;
        arc += distance;
        if (arc >= REAR_PX) break;
      }
    }
    geometryFromSamples(position, velocity, acceleration, points, count, geometry, renderer.arc);
  }

  function paint() {
    const roi = renderSweep05ToImageData(renderer, image, rasterW, rasterH, dpr, currentTheme, 1 - CLICK_TIGHTEN * pulse);
    if (image) {
      erase();
      if (roi.width && roi.height) {
        context.putImageData(image, roi.x, roi.y, 0, 0, roi.width, roi.height);
        oldX = roi.x;
        oldY = roi.y;
        oldW = roi.width;
        oldH = roi.height;
      }
    }
  }

  function onFrame(ts) {
    rafId = null;
    const now = Number.isFinite(ts) && !nowFn ? ts : getNow();
    if (lastRaf !== null) cadence.add(Math.max(0, now - lastRaf));
    lastRaf = now;
    renderFrame(now, true);
  }

  function renderFrame(now, fromRaf = false) {
    if (destroyed || preview) return;
    if (ownerDoc.hidden) {
      clear('paused');
      return;
    }
    if (!visible || !width || !height) {
      stopRaf();
      canvas.style.display = 'none';
      return;
    }
    const staticOnly = reduced();
    if (staticOnly) clickAt = -Infinity;
    const moving = !staticOnly && now - moveAt < IDLE_MS && sampleCount > 1;
    const rawAge = now - clickAt;
    const clicking = Number.isFinite(clickAt) && rawAge > -50 && rawAge < CLICK_MS;
    const age = Math.max(0, rawAge);
    pulse = clicking ? Math.sin(Math.PI * age / CLICK_MS) ** 2 : 0;

    if (dirty || moving !== lastMoving || pulse !== lastPaintPulse) {
      const start = clock();
      if (dirty || moving !== lastMoving) buildGeometry(moving);
      if (!moving && now - moveAt >= IDLE_MS && sampleCount > 1) {
        sampleCount = 1;
        historyArc = 0;
      }
      paint();
      canvas.style.display = 'block';
      compute.add(Math.max(0, clock() - start));
      frameCount++;
      if (pendingEvent) {
        latency.add(Math.max(0, clock() - arrivalTime) + Math.max(0, arrivalTime - eventLocalTime));
        if (pendingSourceTimestamp !== null) sourceLatency.add(Math.max(0, Date.now() - pendingSourceTimestamp));
        pendingEvent = false;
      }
      dirty = false;
      lastMoving = moving;
      lastPaintPulse = pulse;
      notify();
    } else if (fromRaf && !moving && !clicking) {
      idleCallbacks++;
    }

    if ((moving || clicking) && rafId === null && view.requestAnimationFrame) {
      rafId = view.requestAnimationFrame(onFrame);
    } else if (!moving && !clicking) {
      stopRaf();
    }
  }

  function syncAppearance() {
    const appearance = resolveDocumentOpticalAppearance(ownerDoc, { theme: explicitTheme, dark: explicitDark });
    currentTheme = appearance.theme;
    currentDark = appearance.dark;
    dirty = true;
    if (preview) paint();
    else if (visible) renderFrame(getNow());
  }

  function syncBounds() {
    if (destroyed) return;
    const imgRect = targetEl?.getBoundingClientRect?.();
    const rootRect = root.getBoundingClientRect?.();
    const w = Math.max(0, Number(imgRect?.width) || 0);
    const h = Math.max(0, Number(imgRect?.height) || 0);
    const l = (Number(imgRect?.left) || 0) - (Number(rootRect?.left) || 0);
    const t = (Number(imgRect?.top) || 0) - (Number(rootRect?.top) || 0);
    const ratio = Math.max(0.1, Number(view.devicePixelRatio) || 1);
    if (l !== left || t !== top) {
      left = l;
      top = t;
      canvas.style.left = `${l}px`;
      canvas.style.top = `${t}px`;
    }
    if (w === width && h === height && ratio === dpr) return;
    width = w;
    height = h;
    dpr = ratio;
    sx = w / viewportW;
    sy = h / viewportH;
    trimHistory();
    rasterW = Math.ceil(w * dpr);
    rasterH = Math.ceil(h * dpr);
    canvas.width = rasterW;
    canvas.height = rasterH;
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
    oldW = oldH = 0;
    // Both the old and curved extents lie within 400 CSS px of the hotspot.
    const limit = Math.ceil(800 * dpr) + 2;
    image = context?.createImageData && rasterW && rasterH
      ? context.createImageData(Math.min(limit, rasterW), Math.min(limit, rasterH)) : null;
    dirty = true;
    if (preview) paint();
    else if (visible) renderFrame(getNow());
  }

  function alignEventTime(sourceTime, sourceKind, now, batchLatest) {
    if (lastClockKind !== sourceKind) {
      resetHistory();
      lastClockKind = sourceKind;
    }
    // Older packets in the same batch retain their own source times. Epoch
    // differences between the producer and WebView never affect velocity.
    if (sourceKind === 'monotonic') {
      const offset = now - batchLatest;
      sourceOffset = sourceOffset === null ? offset : Math.min(sourceOffset, offset);
      eventLocalTime = Math.min(now, sourceTime + sourceOffset);
    } else {
      eventLocalTime = now;
    }
    if (lastSourceTime !== null && sourceTime < lastSourceTime) return false;
    lastSourceTime = sourceTime;
    return true;
  }

  function update(payload, fence = {}) {
    if (destroyed || !payload || typeof payload !== 'object') return;
    const batch = payload.version === 'browser-pointer-batch/1';
    if (!batch && payload.version !== 'browser-pointer/1') return;
    if (batch && !Array.isArray(payload.events)) return;
    const events = payload.events;
    const last = batch ? events[events.length - 1] : payload.pointer;
    const { handle, generation } = payload;
    const nextOwner = payload.owner ?? last?.owner;
    const nextConnected = payload.connected ?? last?.connected;
    const nextScene = payload.scene_generation ?? last?.scene_generation;
    const nextWindow = payload.window_generation ?? last?.window_generation;
    if (typeof handle !== 'string' || !handle || !Number.isSafeInteger(generation) || generation < 0 ||
        !Number.isSafeInteger(nextScene) || nextScene < 0 || !Number.isSafeInteger(nextWindow) || nextWindow < 0 ||
        (fence.expectedHandle != null && handle !== fence.expectedHandle) ||
        (fence.expectedGeneration != null && generation !== fence.expectedGeneration) ||
        (fence.expectedSceneGeneration != null && nextScene !== fence.expectedSceneGeneration) ||
        (fence.expectedWindowGeneration != null && nextWindow !== fence.expectedWindowGeneration) ||
        (handle === lastHandle && (generation < lastGeneration ||
          (generation === lastGeneration && (nextScene < lastScene || nextWindow < lastWindow))))) {
      clear('stale');
      return;
    }

    const scopeChange = handle !== lastHandle || generation !== lastGeneration;
    const windowChange = scopeChange || nextWindow !== lastWindow;
    const prevScene = windowChange ? -1 : lastScene;
    if (windowChange || preview) clear('paused', false);
    if (scopeChange) {
      lastSeq = -1;
      clickActions.clear();
    }
    lastHandle = handle;
    lastGeneration = generation;
    lastScene = nextScene;
    lastWindow = nextWindow;
    owner = nextOwner;
    connected = nextConnected === true;
    mode = payload.mode === 'performance' ? 'performance' : 'normal';
    if (payload.viewport?.width > 0 && payload.viewport?.height > 0 &&
        (viewportW !== payload.viewport.width || viewportH !== payload.viewport.height)) {
      viewportW = payload.viewport.width;
      viewportH = payload.viewport.height;
      sx = width / viewportW;
      sy = height / viewportH;
      resetHistory();
      dirty = true;
    }

    if (ownerDoc.hidden || !connected || owner !== 'agent') {
      const seq = batch ? last?.seq : payload.event_seq;
      if (Number.isSafeInteger(seq)) lastSeq = Math.max(lastSeq, seq);
      clear(connected ? 'paused' : 'disconnected');
      return;
    }

    const now = getNow();
    let batchLatest = -Infinity;
    if (batch) {
      for (const event of events) {
        const eventOwner = event?.owner ?? nextOwner;
        const eventConnected = event?.connected ?? connected;
        if (event?.source_kind === OBSERVED && eventOwner === 'agent' && eventConnected === true &&
            event.window_generation === nextWindow &&
            event.scene_generation >= prevScene && event.scene_generation <= nextScene &&
            Number.isFinite(event.monotonic_ms)) batchLatest = Math.max(batchLatest, event.monotonic_ms);
      }
    }

    for (let i = 0; i < (batch ? events.length : 1); i++) {
      const event = batch ? events[i] : last;
      if (!event) {
        clear('paused');
        return;
      }
      const seq = batch ? event.seq : payload.event_seq;
      if (!Number.isSafeInteger(seq) || seq < 0 || seq <= lastSeq) continue;
      if (batch && (event.window_generation !== nextWindow ||
          event.scene_generation < prevScene || event.scene_generation > nextScene)) continue;
      if (batch && event.source_kind === INTERPOLATED) {
        ignoredInterpolation++;
        continue;
      }
      const eventOwner = event.owner ?? nextOwner;
      const eventConnected = event.connected ?? connected;
      if (batch && (eventConnected !== true || eventOwner !== 'agent') || PAUSED_STATES.has(event.state)) {
        lastSeq = seq;
        clear(eventConnected === false || event.state === 'disconnected' ? 'disconnected' : 'paused', false);
        continue;
      }
      if (batch && event.source_kind !== OBSERVED) continue;
      if (!Number.isFinite(event.x) || !Number.isFinite(event.y)) continue;
      const wasVisible = visible;
      const stamp = batch ? event.timestamp_ms : payload.timestamp_ms;
      const monotonic = batch ? event.monotonic_ms : payload.monotonic_ms;
      if (batch && !Number.isFinite(monotonic)) continue;
      const sourceKind = Number.isFinite(monotonic) ? 'monotonic' : 'legacy';
      // Legacy snapshots can repeat wall timestamps or omit event time.
      const t = sourceKind === 'monotonic' ? monotonic : now;
      if (!alignEventTime(t, sourceKind, now, batch ? batchLatest : t)) continue;
      lastSeq = seq;
      sourceTimestamp = Number.isFinite(stamp) ? stamp : null;
      pendingSourceTimestamp = sourceTimestamp > 1e12 && sourceTimestamp <= Date.now() ? sourceTimestamp : null;
      const moved = wasVisible && (guestX !== event.x || guestY !== event.y);
      const gap = t - sampleTime >= IDLE_MS;
      if (t - sampleTime > HISTORY_MS) sampleCount = 0;
      if (gap && sourceKind === 'monotonic') sampleCount = Math.min(1, sampleCount);
      guestX = event.x;
      guestY = event.y;
      sampleTime = t;
      appendSample(guestX, guestY, t);
      if (moved && MOVE_STATES.has(event.state)) moveAt = eventLocalTime;
      else if (!MOVE_STATES.has(event.state)) moveAt = -Infinity;
      pointerState = event.state;
      pointerConfirmed = event.confirmed === true;
      dragging = Boolean(event.drag_origin && (pointerState === 'drag_start' || pointerState === 'drag_move'));

      if ((batch || wasVisible) && pointerState === 'click' && pointerConfirmed && event.action_id &&
          !clickActions.has(event.action_id)) {
        clickActions.add(event.action_id);
        if (clickActions.size > 256) clickActions.delete(clickActions.values().next().value);
        if (!reduced()) clickAt = now;
      }
      visible = true;
      arrivalTime = now;
      pendingEvent = dirty = true;
    }
    setCursor(visible && payload.guest_cursor_suppressed === true);
    renderFrame(now);
    if (!visible) notify();
  }

  function setTheme(nextTheme, nextDark) {
    explicitTheme = nextTheme ? normalizeOpticalTheme(nextTheme) : undefined;
    explicitDark = typeof nextDark === 'boolean' ? nextDark : undefined;
    syncAppearance();
  }

  function setReducedMotion(nextVal) {
    explicitReduced = typeof nextVal === 'boolean' ? nextVal : null;
    renderFrame(getNow());
  }

  // Existing static preview entry. Live input never enters this path.
  function setDeterministicPreview({
    x = width / 2, y = height / 2, q = 0, angle = 0, pulse: nextPulse = 0,
    theme: nextTheme = currentTheme, dark: nextDark = currentDark,
  } = {}) {
    if (destroyed) return;
    clear('paused', false);
    syncBounds();
    preview = visible = true;
    const morph = Math.max(0, Math.min(1, q));
    // Invert the reference smoothstep to map the preview's morph request to a speed.
    const speed = morph ? 0.025 + 1.65 * (0.5 - Math.sin(Math.asin(1 - 2 * morph) / 3)) : 0;
    position[0] = x;
    position[1] = y;
    velocity[0] = Math.cos(angle) * speed;
    velocity[1] = Math.sin(angle) * speed;
    acceleration.fill(0);
    geometryFromSamples(position, velocity, acceleration, points, 0, geometry, renderer.arc);
    pulse = Math.max(0, Math.min(1, nextPulse));
    setTheme(nextTheme, nextDark);
    canvas.style.display = 'block';
  }

  function getDiagnostics() {
    const mapped = visible ? { x: geometry.x, y: geometry.y } : null;
    const nominal = Number(ownerDoc.documentElement?.dataset?.displayNominalRefreshHz) || null;
    return {
      mounted: !destroyed, visible, opticalModel: OPTICAL_MODEL,
      lightSurfaceStatus: LIGHT_SURFACE_STATUS, light_surface_status: LIGHT_SURFACE_STATUS,
      positionLagMs: 0, orientationLagMs: 0,
      hasFocusDot: false, hasClickRing: false, degraded: false,
      handle: lastHandle, generation: lastGeneration, sceneGeneration: lastScene,
      windowGeneration: lastWindow, eventSeq: lastSeq, owner, connected, mode,
      targetFps: null, displayNominalRefreshHz: nominal,
      reducedEffectsFallback: false, reducedMotion: reduced(), cursorSuppressed,
      pointerState, pointerConfirmed, preset: POINTER_AUTHORITY_CONFIG.id,
      calibration_status: CALIBRATION_STATUS, waiting_user_confirmation: WAITING_USER_CONFIRMATION,
      theme: currentTheme, dark: currentDark, q: geometry.q, angle: geometry.angle, speedPxMs: geometry.speed,
      rearSupportPx: geometry.cap, pulse, scale: 1 - CLICK_TIGHTEN * pulse,
      guestPos: visible && !preview ? { x: guestX, y: guestY } : null,
      authoritativeOverlayPos: visible && !preview ? { x: guestX * sx, y: guestY * sy } : null,
      overlayPos: mapped, canvasPos: mapped,
      rect: { left, top, width, height }, dpr, viewport: { width: viewportW, height: viewportH },
      hasClickPulse: pulse > 0 || (getNow() >= clickAt && getNow() - clickAt < CLICK_MS),
      dragging, canvasContextAvailable: Boolean(context), instancePrefix,
      sourceKind: visible && !preview ? OBSERVED : null, sourceTimestampMs: sourceTimestamp,
      sourceMonotonicMs: lastClockKind === 'monotonic' ? lastSourceTime : null,
      observedHistorySamples: sampleCount, observedHistoryArcPx: historyArc,
      presentationSourceKind: interpolatedSegments ? INTERPOLATED : null,
      presentationInterpolatedSegments: interpolatedSegments, ignoredInterpolation,
      rafActive: rafId !== null || lastRaf !== null, idleContinuousCallbacks: idleCallbacks,
      perfStats: {
        frameCount, computeMs: compute.read(), meanComputeMs: compute.mean(), maxComputeMs: compute.read().max,
        presentIntervalMs: cadence.read(), eventToPresentLatencyMs: latency.read(),
        sourceTimestampToSubmitMs: sourceLatency.read(), timingEndpoint: 'canvas_submit',
        presentIntervalSource: 'requestAnimationFrame',
        eventLatencyClock: 'producer_monotonic_aligned_to_receipt_or_legacy_receipt',
        coeffCacheHits: renderer.coeffCacheHits, coeffCacheMisses: renderer.coeffCacheMisses,
      },
    };
  }

  const onVisibilityChange = () => { if (ownerDoc.hidden) clear('paused'); };
  const onMediaChange = () => renderFrame(getNow());
  const resizeObserver = view.ResizeObserver ? new view.ResizeObserver(syncBounds) : null;
  resizeObserver?.observe(img);
  resizeObserver?.observe(root);
  const themeObserver = view.MutationObserver && ownerDoc.documentElement
    ? new view.MutationObserver(syncAppearance) : null;
  themeObserver?.observe(ownerDoc.documentElement, { attributes: true, attributeFilter: ['data-theme', 'data-color-theme'] });
  let dprMedia;
  let dprQuery = '';
  function monitorDpr() {
    syncBounds();
    const query = `(resolution: ${dpr}dppx)`;
    if (query === dprQuery) return;
    const nextMedia = view.matchMedia?.(query);
    if (!nextMedia || nextMedia === mediaQuery) return;
    dprQuery = query;
    dprMedia?.removeEventListener?.('change', monitorDpr);
    dprMedia = nextMedia;
    dprMedia.addEventListener?.('change', monitorDpr);
  }

  view.addEventListener?.('resize', syncBounds);
  view.addEventListener?.('scroll', syncBounds, true);
  targetEl.addEventListener?.('load', syncBounds);
  ownerDoc.addEventListener?.('visibilitychange', onVisibilityChange);
  ownerDoc.addEventListener?.('mimi:theme', syncAppearance);
  mediaQuery?.addEventListener?.('change', onMediaChange);
  syncAppearance();
  monitorDpr();

  function setTarget(nextEl) {
    if (destroyed || !nextEl || nextEl === targetEl) return;
    if (cursorSuppressed && targetEl?.style) targetEl.style.cursor = '';
    resizeObserver?.unobserve?.(targetEl);
    targetEl.removeEventListener?.('load', syncBounds);
    targetEl.removeEventListener?.('loadedmetadata', syncBounds);
    targetEl.removeEventListener?.('resize', syncBounds);
    targetEl = nextEl;
    resizeObserver?.observe?.(targetEl);
    targetEl.addEventListener?.('load', syncBounds);
    targetEl.addEventListener?.('loadedmetadata', syncBounds);
    targetEl.addEventListener?.('resize', syncBounds);
    if (cursorSuppressed && targetEl?.style) targetEl.style.cursor = 'none';
    syncBounds();
  }

  return {
    canvas, svg: canvas, element: canvas, update, ingestEvents: update, clear, setTheme,
    setPreset() {}, setReducedMotion, setTarget, syncBounds, renderAt: renderFrame,
    setDeterministicPreview, getDiagnostics,
    destroy() {
      if (destroyed) return;
      clear('disconnected');
      destroyed = true;
      resizeObserver?.disconnect();
      themeObserver?.disconnect();
      view.removeEventListener?.('resize', syncBounds);
      view.removeEventListener?.('scroll', syncBounds, true);
      targetEl.removeEventListener?.('load', syncBounds);
      targetEl.removeEventListener?.('loadedmetadata', syncBounds);
      targetEl.removeEventListener?.('resize', syncBounds);
      ownerDoc.removeEventListener?.('visibilitychange', onVisibilityChange);
      ownerDoc.removeEventListener?.('mimi:theme', syncAppearance);
      mediaQuery?.removeEventListener?.('change', onMediaChange);
      dprMedia?.removeEventListener?.('change', monitorDpr);
      canvas.remove?.();
    },
  };
}
