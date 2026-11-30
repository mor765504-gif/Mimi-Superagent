// Computer Use Continuous Optical Pointer (Mimi Optical Motion V4.2, CU-PTR-01).
// Visual authority: docs/design-authority/optical-motion-v4/README.md,
//   mimi-pointer-v42.html & mimi-pointer-v42-renderer.js
// Shares the unified V4 optical core (frontend/web/shared/optical/motion-v4.js).
// Zero imports from shared/workshop/*; pure client-side presentation layer aligned to guest viewport.
//
// Invariants strictly enforced:
//   - Moving (q -> 1): ONLY the double-taper asymmetric luminous ribbon; ZERO separate focus dot.
//   - Rest (q = 0): The EXACT SAME 51 SVG paths continuously contract into a precise circular dot
//     (nominal diameter 6.5 CSS px) centered on the real authoritative hotspot.
//   - Click: Confirmed real click ONLY; tightens the SAME optical body (scale 1 - 0.18 * pulse, 170ms);
//     ZERO extra rings, ZERO ripples, ZERO delay to actual input.
//   - Full 48 optical shells + 2 Gaussian halos + 1 lower-edge caustic preserved unconditionally.

import {
  OPTICAL_AUTHORITY,
  V4_OPTICAL_SPEC,
  clamp,
  createSvgNode,
  createV42PointerPacket,
  normalizeOpticalTheme,
  resolveDocumentOpticalAppearance,
} from '../optical/motion-v4.js';

export const CALIBRATION_STATUS = 'FROZEN_V42_AUTHORITY';
export const WAITING_USER_CONFIRMATION = false;
export const OPTICAL_MODEL = 'v4.2';

export const POINTER_AUTHORITY_CONFIG = Object.freeze({
  id: 'v4.2',
  label: 'Mimi V4.2 Continuous Optical Pointer',
  calibration_status: CALIBRATION_STATUS,
  waiting_user_confirmation: WAITING_USER_CONFIRMATION,
  optical_model: OPTICAL_MODEL,
  shell_count: OPTICAL_AUTHORITY.shellCount,
  halo_count: OPTICAL_AUTHORITY.haloCount,
  caustic_count: OPTICAL_AUTHORITY.causticCount,
  total_layer_count: OPTICAL_AUTHORITY.totalLayerCount,
  ribbon_length_px: V4_OPTICAL_SPEC.lengthPx,
  rest_diameter_px: V4_OPTICAL_SPEC.pointer.restDiameterPx,
  rest_radius_px: V4_OPTICAL_SPEC.pointer.restRadiusPx,
  up_peak_px: V4_OPTICAL_SPEC.upPeak,
  down_peak_px: V4_OPTICAL_SPEC.downPeak,
  taper_skew: V4_OPTICAL_SPEC.taperSkew,
  far_halo_blur_px: V4_OPTICAL_SPEC.farHalo.blur,
  near_halo_blur_px: V4_OPTICAL_SPEC.nearHalo.blur,
  caustic_blur_px: V4_OPTICAL_SPEC.caustic.blur,
  expand_ref_ms: V4_OPTICAL_SPEC.pointer.expandRefMs,
  contract_ref_ms: V4_OPTICAL_SPEC.pointer.contractRefMs,
  click_ref_ms: V4_OPTICAL_SPEC.pointer.clickRefMs,
  click_tighten_ratio: V4_OPTICAL_SPEC.pointer.clickTightenRatio,
  separate_focus_dot: false,
  click_ring_or_ripple: false,
});

// Preserved export name for callers; all entries resolve to the single frozen V4.2 authority.
export const POINTER_PRESETS = Object.freeze({
  'v4.2': POINTER_AUTHORITY_CONFIG,
  balanced: POINTER_AUTHORITY_CONFIG,
});

export function getPresetConfig() {
  return POINTER_AUTHORITY_CONFIG;
}

export function mapGuestToOverlay(gx, gy, rect, viewport) {
  const vw = Math.max(1, Number(viewport?.width) || 1);
  const vh = Math.max(1, Number(viewport?.height) || 1);
  const rw = Math.max(0, Number(rect?.width) || 0);
  const rh = Math.max(0, Number(rect?.height) || 0);
  return {
    x: (Number(gx) * rw) / vw,
    y: (Number(gy) * rh) / vh,
  };
}

// Backwards-compatible alias for coordinate mapping.
export const mapGuestToCanvas = mapGuestToOverlay;

let pointerInstanceSeq = 0;

export function mountPointerOverlay({
  root,
  img,
  win = null,
  doc = null,
  theme = null,
  dark = null,
  reducedMotion = null,
  nowFn = null,
  onRender = null,
} = {}) {
  const ownerDoc = doc || img?.ownerDocument || root?.ownerDocument;
  const view = win || ownerDoc?.defaultView || globalThis;
  const getNow = typeof nowFn === 'function' ? nowFn : () => view?.performance?.now?.() ?? Date.now();

  if (!root || !img || !ownerDoc) {
    return {
      svg: null,
      element: null,
      update() {},
      clear() {},
      setTheme() {},
      setPreset() {},
      setReducedMotion() {},
      syncBounds() {},
      renderAt() {},
      setDeterministicPreview() {},
      getDiagnostics: () => ({ mounted: false }),
      destroy() {},
    };
  }

  if (root.style && !root.style.position) {
    const computedPos = view?.getComputedStyle?.(root)?.position;
    if (!computedPos || computedPos === 'static') {
      root.style.position = 'relative';
    }
  }

  const instancePrefix = `mimi-v42-ptr-${++pointerInstanceSeq}`;
  const svg = createSvgNode(ownerDoc, 'svg', {
    'data-cu-pointer-overlay': 'true',
    'data-optical-model': OPTICAL_MODEL,
    'data-shell-count': String(OPTICAL_AUTHORITY.shellCount),
    'data-halo-count': String(OPTICAL_AUTHORITY.haloCount),
    'data-caustic-count': String(OPTICAL_AUTHORITY.causticCount),
    'data-instance-prefix': instancePrefix,
    'aria-hidden': 'true',
    viewBox: '0 0 1 1',
  });
  if (svg.style) {
    svg.style.position = 'absolute';
    svg.style.left = '0px';
    svg.style.top = '0px';
    svg.style.width = '0px';
    svg.style.height = '0px';
    svg.style.pointerEvents = 'none';
    svg.style.zIndex = '2';
    svg.style.margin = '0';
    svg.style.padding = '0';
    svg.style.border = '0';
    svg.style.background = 'transparent';
    svg.style.overflow = 'hidden';
    svg.style.display = 'none';
  }

  const defs = createSvgNode(ownerDoc, 'defs', {}, svg);
  const clipId = `${instancePrefix}-viewport-clip`;
  const clipPath = createSvgNode(ownerDoc, 'clipPath', { id: clipId }, defs);
  const clipRect = createSvgNode(ownerDoc, 'rect', { x: 0, y: 0, width: 1, height: 1 }, clipPath);

  const clippedGroup = createSvgNode(ownerDoc, 'g', { 'clip-path': `url(#${clipId})` }, svg);
  const posGroup = createSvgNode(ownerDoc, 'g', { 'data-cu-pointer-pos': 'true', transform: 'translate(0 0)' }, clippedGroup);

  // Reusable 51-layer V4.2 optical packet (2 halos + 48 shells + 1 caustic; fixed 128 cubic segments).
  const packet = createV42PointerPacket(ownerDoc, defs, posGroup, instancePrefix);

  root.append?.(svg);

  let explicitTheme = theme ? normalizeOpticalTheme(theme) : null;
  let explicitDark = typeof dark === 'boolean' ? dark : null;
  let currentTheme = 'violet';
  let currentDark = true;

  function syncAppearance() {
    const resolved = resolveDocumentOpticalAppearance(ownerDoc, {
      theme: explicitTheme || undefined,
      dark: explicitDark !== null ? explicitDark : undefined,
    });
    currentTheme = resolved.theme;
    currentDark = resolved.dark;
    packet.setPalette(currentTheme, currentDark);
  }
  syncAppearance();

  let explicitReducedMotion = typeof reducedMotion === 'boolean' ? reducedMotion : null;
  const mediaQuery = typeof view?.matchMedia === 'function' ? view.matchMedia('(prefers-reduced-motion: reduce)') : null;
  const isReducedMotion = () => (explicitReducedMotion !== null ? explicitReducedMotion : Boolean(mediaQuery?.matches));

  let destroyed = false;
  let rafId = 0;
  let lastFrameTs = 0;
  let rect = { left: 0, top: 0, width: 0, height: 0 };
  let dpr = Math.max(1, Number(view?.devicePixelRatio) || 1);

  // Authoritative session + pointer state (never mutated by visual smoothing)
  let activeHandle = null;
  let activeGeneration = null;
  let lastSceneGen = -1;
  let lastEventSeq = -1;
  let currentMode = 'normal';
  let currentOwner = 'none';
  let isConnected = false;
  let cursorSuppressed = false;
  let visible = false;
  let viewport = { width: 1280, height: 800 };
  let authoritativeGuestPos = null; // { x, y } in guest space
  let dragOrigin = null;
  let pointerState = 'idle';
  let pointerConfirmed = false;
  let lastClickActionId = null;

  // Presentation state (V4.2 continuous optical body)
  let posX = 0;
  let posY = 0;
  let targetX = 0;
  let targetY = 0;
  let hasPos = false;
  let q = 0;
  let angle = 0;
  let lastMoveTs = -1e6;
  let pulseStartTs = -1e6;
  let lastPulse = 0;
  let lastScale = 1;
  let deterministicOverride = false;

  // Measured performance counters (zero overhead, always live)
  let frameCount = 0;
  let totalFrameComputeMs = 0;
  let maxFrameComputeMs = 0;

  function applyCursorSuppression(suppress) {
    const next = Boolean(suppress);
    cursorSuppressed = next;
    if (img?.style) {
      img.style.cursor = next ? 'none' : '';
    }
  }

  function syncBounds() {
    if (destroyed) return;
    const imgRect = img.getBoundingClientRect?.() || { left: 0, top: 0, width: 0, height: 0 };
    const rootRect = root.getBoundingClientRect?.() || { left: 0, top: 0, width: 0, height: 0 };
    const w = Math.max(0, Number(imgRect.width) || 0);
    const h = Math.max(0, Number(imgRect.height) || 0);
    const left = (Number(imgRect.left) || 0) - (Number(rootRect.left) || 0);
    const top = (Number(imgRect.top) || 0) - (Number(rootRect.top) || 0);
    dpr = Math.max(1, Number(view?.devicePixelRatio) || 1);
    const prevW = rect.width;
    const prevH = rect.height;
    rect = { left, top, width: w, height: h };

    if (svg.style) {
      svg.style.left = `${left}px`;
      svg.style.top = `${top}px`;
      svg.style.width = `${w}px`;
      svg.style.height = `${h}px`;
    }
    const vbW = Math.max(1, w);
    const vbH = Math.max(1, h);
    svg.setAttribute('viewBox', `0 0 ${vbW} ${vbH}`);
    clipRect.setAttribute('width', String(vbW));
    clipRect.setAttribute('height', String(vbH));

    // Re-project authoritative coordinate immediately on resize so hotspot stays locked.
    if (authoritativeGuestPos && (w !== prevW || h !== prevH) && w > 0 && h > 0) {
      const mapped = mapGuestToOverlay(authoritativeGuestPos.x, authoritativeGuestPos.y, rect, viewport);
      targetX = mapped.x;
      targetY = mapped.y;
      if (hasPos) {
        if (prevW > 0 && prevH > 0) {
          posX = (posX / prevW) * w;
          posY = (posY / prevH) * h;
        } else {
          posX = mapped.x;
          posY = mapped.y;
        }
      }
    }
  }

  function stopRaf() {
    if (rafId && typeof view?.cancelAnimationFrame === 'function') {
      view.cancelAnimationFrame(rafId);
    }
    rafId = 0;
    lastFrameTs = 0;
  }

  function clear(reason = 'cleared') {
    stopRaf();
    deterministicOverride = false;
    authoritativeGuestPos = null;
    dragOrigin = null;
    hasPos = false;
    q = 0;
    pulseStartTs = -1e6;
    lastPulse = 0;
    lastScale = 1;
    lastMoveTs = -1e6;
    pointerConfirmed = false;
    pointerState = reason === 'disconnected' ? 'disconnected' : 'paused';
    visible = false;
    applyCursorSuppression(false);
    if (svg.style) {
      svg.style.display = 'none';
    }
    if (typeof onRender === 'function') {
      try { onRender(getDiagnostics()); } catch {}
    }
  }

  function paintPacket(x, y, morphQ, rotRad, pulseVal, forceShape = false) {
    const t0 = view?.performance?.now?.() ?? Date.now();
    const clampedQ = clamp(morphQ, 0, 1);
    packet.applyShape(clampedQ, forceShape);
    const k = 1 - V4_OPTICAL_SPEC.pointer.clickTightenRatio * clamp(pulseVal, 0, 1);
    const deg = (rotRad * 180) / Math.PI;
    posGroup.setAttribute('transform', `translate(${x.toFixed(3)} ${y.toFixed(3)}) rotate(${deg.toFixed(3)}) scale(${k.toFixed(4)})`);
    lastPulse = clamp(pulseVal, 0, 1);
    lastScale = k;
    const elapsed = (view?.performance?.now?.() ?? Date.now()) - t0;
    frameCount += 1;
    totalFrameComputeMs += Math.max(0, elapsed);
    if (elapsed > maxFrameComputeMs) maxFrameComputeMs = elapsed;
  }

  function renderFrame(now) {
    if (destroyed || deterministicOverride) return;
    if (!visible || !authoritativeGuestPos || currentOwner !== 'agent' || !isConnected || ownerDoc?.hidden) {
      stopRaf();
      return;
    }

    syncBounds();
    if (rect.width <= 0 || rect.height <= 0) {
      stopRaf();
      return;
    }

    const mappedTarget = mapGuestToOverlay(authoritativeGuestPos.x, authoritativeGuestPos.y, rect, viewport);
    targetX = mappedTarget.x;
    targetY = mappedTarget.y;

    const reduced = isReducedMotion();
    const dt = lastFrameTs ? clamp(now - lastFrameTs, 1, 32) : 16;
    lastFrameTs = now;

    if (svg.style) {
      svg.style.display = 'block';
    }

    if (reduced) {
      posX = targetX;
      posY = targetY;
      hasPos = true;
      q = 0;
      angle = 0;
      pulseStartTs = -1e6;
      paintPacket(posX, posY, 0, 0, 0, false);
      stopRaf();
      if (typeof onRender === 'function') {
        try { onRender(getDiagnostics()); } catch {}
      }
      return;
    }

    if (!hasPos) {
      posX = targetX;
      posY = targetY;
      hasPos = true;
    }

    const dx = targetX - posX;
    const dy = targetY - posY;
    const dist = Math.hypot(dx, dy);

    const isMotionState = pointerState === 'move' || pointerState === 'drag_start' || pointerState === 'drag_move';
    const recentlyMoved = (now - lastMoveTs) < 80;
    const activeMotion = (isMotionState && recentlyMoved) || dist > 0.7;
    const goalQ = activeMotion ? 1 : 0;

    if (dist > 0.5) {
      const targetAngle = Math.atan2(dy, dx);
      const delta = Math.atan2(Math.sin(targetAngle - angle), Math.cos(targetAngle - angle));
      angle += delta * (1 - Math.exp(-dt / 45));
    }

    posX += dx * (1 - Math.exp(-dt / 42));
    posY += dy * (1 - Math.exp(-dt / 42));
    if (dist < 0.1) {
      posX = targetX;
      posY = targetY;
    }

    // Continuous morph: ~160ms expand (tau=45ms), ~320ms contract (tau=75ms). Never threshold-swapped.
    const tau = goalQ > q ? 45 : 75;
    q += (goalQ - q) * (1 - Math.exp(-dt / tau));
    if (Math.abs(goalQ - q) < 0.002) {
      q = goalQ;
    }

    // Confirmed click pulse: 170ms sin^2 tightening of the SAME optical body (no ring/ripple).
    const clickRefMs = V4_OPTICAL_SPEC.pointer.clickRefMs;
    const pulseAge = now - pulseStartTs;
    const pulse = pulseAge >= 0 && pulseAge < clickRefMs
      ? Math.sin((Math.PI * pulseAge) / clickRefMs) ** 2
      : 0;

    paintPacket(posX, posY, q, angle, pulse, false);

    if (typeof onRender === 'function') {
      try { onRender(getDiagnostics()); } catch {}
    }

    const distAfter = Math.hypot(targetX - posX, targetY - posY);
    const pulseActive = pulseAge >= 0 && pulseAge < clickRefMs;
    const needsMoreFrames =
      visible &&
      !destroyed &&
      (activeMotion || q > 0 || distAfter > 0.1 || pulseActive);

    if (!needsMoreFrames) {
      // Snap cleanly to exact authoritative hotspot once settled at rest.
      posX = targetX;
      posY = targetY;
      q = 0;
      paintPacket(posX, posY, 0, angle, 0, false);
      stopRaf();
    } else if (typeof view?.requestAnimationFrame === 'function' && !rafId) {
      rafId = view.requestAnimationFrame(ts => {
        rafId = 0;
        const nextNow = typeof ts === 'number' && Number.isFinite(ts) ? ts : getNow();
        renderFrame(nextNow);
      });
    }
  }

  function update(payload, fence = {}) {
    if (destroyed || !payload || typeof payload !== 'object') return;
    deterministicOverride = false;

    const expectedHandle = fence.expectedHandle ?? activeHandle;
    const expectedGen = fence.expectedGeneration ?? activeGeneration;

    if (fence.expectedHandle && payload.handle !== fence.expectedHandle) {
      clear('stale');
      return;
    }
    if (fence.expectedGeneration !== undefined && fence.expectedGeneration !== null && payload.generation !== fence.expectedGeneration) {
      clear('stale');
      return;
    }

    let resetPresentation = false;
    if (activeHandle && payload.handle !== activeHandle) {
      resetPresentation = true;
      lastEventSeq = -1;
      lastSceneGen = -1;
    }
    if (activeGeneration !== null && payload.generation !== activeGeneration) {
      resetPresentation = true;
      lastEventSeq = -1;
    }
    if (lastSceneGen >= 0 && payload.scene_generation < lastSceneGen) {
      clear('stale');
      return;
    }

    activeHandle = payload.handle;
    activeGeneration = payload.generation;
    lastSceneGen = payload.scene_generation;
    currentMode = payload.mode === 'performance' ? 'performance' : 'normal';
    currentOwner = payload.owner || 'none';
    isConnected = Boolean(payload.connected);
    if (payload.viewport?.width > 0 && payload.viewport?.height > 0) {
      viewport = { width: payload.viewport.width, height: payload.viewport.height };
    }

    if (ownerDoc?.hidden || !isConnected || currentOwner !== 'agent') {
      clear(isConnected ? 'paused' : 'disconnected');
      return;
    }

    const ptr = payload.pointer;
    if (!ptr || ptr.state === 'paused' || ptr.state === 'disconnected') {
      clear(ptr?.state === 'disconnected' ? 'disconnected' : 'paused');
      return;
    }

    const returningFromHidden = !visible;
    if (!returningFromHidden && payload.event_seq < lastEventSeq) {
      return;
    }
    lastEventSeq = payload.event_seq;

    syncBounds();
    const now = getNow();
    const nextGuest = { x: Number(ptr.x) || 0, y: Number(ptr.y) || 0 };
    const mapped = mapGuestToOverlay(nextGuest.x, nextGuest.y, rect, viewport);
    const prevTargetX = targetX;
    const prevTargetY = targetY;
    const hadPreviousTarget = hasPos && !returningFromHidden && !resetPresentation;

    pointerState = ptr.state;
    pointerConfirmed = Boolean(ptr.confirmed);
    dragOrigin = ptr.drag_origin ? { x: Number(ptr.drag_origin.x), y: Number(ptr.drag_origin.y) } : null;
    authoritativeGuestPos = nextGuest;
    targetX = mapped.x;
    targetY = mapped.y;

    if (returningFromHidden || resetPresentation || expectedHandle !== activeHandle || expectedGen !== activeGeneration) {
      // Zero history replay on return to agent, takeover release, or handle switch.
      posX = mapped.x;
      posY = mapped.y;
      hasPos = true;
      q = 0;
      pulseStartTs = -1e6;
      lastMoveTs = -1e6;
      lastFrameTs = now;
    } else if (hadPreviousTarget) {
      const movedDist = Math.hypot(mapped.x - prevTargetX, mapped.y - prevTargetY);
      if (movedDist > 0.35 && (pointerState === 'move' || pointerState === 'drag_start' || pointerState === 'drag_move' || pointerState === 'drag_end')) {
        lastMoveTs = now;
      }
    }

    // Confirmed real click triggers optical body tightening only (zero extra rings/ripples).
    if (!isReducedMotion() && pointerState === 'click' && pointerConfirmed && ptr.action_id && ptr.action_id !== lastClickActionId) {
      lastClickActionId = ptr.action_id;
      pulseStartTs = now;
    }

    visible = true;
    applyCursorSuppression(Boolean(payload.guest_cursor_suppressed && isConnected && currentOwner === 'agent'));
    renderFrame(now);
  }

  function setTheme(nextTheme, nextDark) {
    explicitTheme = nextTheme ? normalizeOpticalTheme(nextTheme) : null;
    explicitDark = typeof nextDark === 'boolean' ? nextDark : null;
    syncAppearance();
    if ((visible || deterministicOverride) && !destroyed) {
      packet.applyShape(q, true);
    }
  }

  function setPreset() {
    // Frozen V4.2 optical authority; retained as a no-op compatibility hook.
    if (visible && !destroyed) renderFrame(getNow());
  }

  function setReducedMotion(nextVal) {
    explicitReducedMotion = typeof nextVal === 'boolean' ? nextVal : null;
    if (visible && !destroyed) renderFrame(getNow());
  }

  // Deterministic preview hook on the REAL production SVG overlay for 1:1 pixel verification.
  function setDeterministicPreview({
    x,
    y,
    q: nextQ = 0,
    angle: nextAngle = 0,
    pulse = 0,
    theme: nextTheme = currentTheme,
    dark: nextDark = currentDark,
  } = {}) {
    if (destroyed) return;
    stopRaf();
    syncBounds();
    deterministicOverride = true;
    visible = true;
    setTheme(nextTheme, nextDark);
    posX = typeof x === 'number' ? x : rect.width / 2;
    posY = typeof y === 'number' ? y : rect.height / 2;
    targetX = posX;
    targetY = posY;
    hasPos = true;
    q = clamp(nextQ, 0, 1);
    angle = Number(nextAngle) || 0;
    if (svg.style) svg.style.display = 'block';
    paintPacket(posX, posY, q, angle, clamp(pulse, 0, 1), true);
  }

  function getDiagnostics() {
    const mapped = hasPos
      ? { x: +posX.toFixed(3), y: +posY.toFixed(3) }
      : (authoritativeGuestPos ? mapGuestToOverlay(authoritativeGuestPos.x, authoritativeGuestPos.y, rect, viewport) : null);
    const authMapped = authoritativeGuestPos
      ? mapGuestToOverlay(authoritativeGuestPos.x, authoritativeGuestPos.y, rect, viewport)
      : null;
    return {
      mounted: !destroyed,
      visible,
      opticalModel: OPTICAL_MODEL,
      shellCount: OPTICAL_AUTHORITY.shellCount,
      haloCount: OPTICAL_AUTHORITY.haloCount,
      causticCount: OPTICAL_AUTHORITY.causticCount,
      totalLayerCount: packet.layers.length,
      hasFocusDot: false,
      hasClickRing: false,
      degraded: false,
      handle: activeHandle,
      generation: activeGeneration,
      sceneGeneration: lastSceneGen,
      owner: currentOwner,
      connected: isConnected,
      mode: currentMode,
      targetFps: 60,
      reducedEffectsFallback: false,
      reducedMotion: isReducedMotion(),
      cursorSuppressed,
      pointerState,
      pointerConfirmed,
      preset: POINTER_AUTHORITY_CONFIG.id,
      calibration_status: CALIBRATION_STATUS,
      waiting_user_confirmation: WAITING_USER_CONFIRMATION,
      theme: currentTheme,
      dark: currentDark,
      q: +q.toFixed(4),
      angle: +angle.toFixed(4),
      pulse: +lastPulse.toFixed(4),
      scale: +lastScale.toFixed(4),
      guestPos: authoritativeGuestPos ? { ...authoritativeGuestPos } : null,
      authoritativeOverlayPos: authMapped,
      overlayPos: mapped,
      canvasPos: mapped,
      rect: { ...rect },
      dpr,
      viewport: { ...viewport },
      hasClickPulse: lastPulse > 0.001 || (getNow() - pulseStartTs >= 0 && getNow() - pulseStartTs < V4_OPTICAL_SPEC.pointer.clickRefMs),
      dragging: Boolean(dragOrigin && (pointerState === 'drag_start' || pointerState === 'drag_move')),
      rafActive: rafId !== 0,
      instancePrefix,
      perfStats: {
        frameCount,
        meanComputeMs: frameCount ? +(totalFrameComputeMs / frameCount).toFixed(3) : 0,
        maxComputeMs: +maxFrameComputeMs.toFixed(3),
      },
    };
  }

  const onViewportChange = () => {
    syncBounds();
    if (visible && !destroyed && !deterministicOverride) renderFrame(getNow());
  };
  const onVisibilityChange = () => {
    if (ownerDoc?.hidden) clear('paused');
  };
  const onMediaChange = () => {
    if (visible && !destroyed && !deterministicOverride) renderFrame(getNow());
  };
  const onThemeEvent = () => {
    syncAppearance();
    if ((visible || deterministicOverride) && !destroyed) packet.applyShape(q, true);
  };

  let resizeObserver = null;
  if (typeof view?.ResizeObserver === 'function') {
    resizeObserver = new view.ResizeObserver(onViewportChange);
    resizeObserver.observe(img);
    resizeObserver.observe(root);
  }
  let themeObserver = null;
  if (typeof view?.MutationObserver === 'function' && ownerDoc?.documentElement) {
    themeObserver = new view.MutationObserver(onThemeEvent);
    themeObserver.observe(ownerDoc.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'data-color-theme'],
    });
  }
  view?.addEventListener?.('resize', onViewportChange);
  view?.addEventListener?.('scroll', onViewportChange, true);
  ownerDoc?.addEventListener?.('visibilitychange', onVisibilityChange);
  ownerDoc?.addEventListener?.('mimi:theme', onThemeEvent);
  mediaQuery?.addEventListener?.('change', onMediaChange);
  syncBounds();

  return {
    svg,
    element: svg,
    update,
    clear,
    setTheme,
    setPreset,
    setReducedMotion,
    syncBounds,
    renderAt: now => renderFrame(now),
    setDeterministicPreview,
    getDiagnostics,
    destroy() {
      if (destroyed) return;
      clear('disconnected');
      destroyed = true;
      resizeObserver?.disconnect?.();
      themeObserver?.disconnect?.();
      view?.removeEventListener?.('resize', onViewportChange);
      view?.removeEventListener?.('scroll', onViewportChange, true);
      ownerDoc?.removeEventListener?.('visibilitychange', onVisibilityChange);
      ownerDoc?.removeEventListener?.('mimi:theme', onThemeEvent);
      mediaQuery?.removeEventListener?.('change', onMediaChange);
      svg.remove?.();
    },
  };
}
