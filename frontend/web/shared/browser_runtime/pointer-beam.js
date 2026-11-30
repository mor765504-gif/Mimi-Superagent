// Standalone Computer Use Luminous Agent Pointer compositor (CU-PTR-01).
// Completely independent from shared/workshop/beam.js (zero imports, zero workshop timing/geometry).
// Pure client-side presentation layer aligned to the guest viewport; pointer-events: none.

export const CALIBRATION_STATUS = 'UNFROZEN_CANDIDATE';
export const WAITING_USER_CONFIRMATION = true;

export const POINTER_PRESETS = Object.freeze({
  balanced: Object.freeze({
    id: 'balanced',
    label: 'Balanced Luminous Stream',
    calibration_status: CALIBRATION_STATUS,
    waiting_user_confirmation: WAITING_USER_CONFIRMATION,
    stream_length_px: 54,
    head_radius_px: 5.5,
    tail_width_px: 3.4,
    core_width_px: 1.5,
    bloom_radius_px: 12,
    color_head: '#FFFFFF',
    color_mid: '#52C4FF',
    color_tail: '#2B6BFF',
    click_ring_radius_px: 18,
    click_duration_ms: 280,
    stationary_radius_px: 6.5,
    trail_decay_ms: 210,
    smoothing_ms: 68,
  }),
  crisp_halo: Object.freeze({
    id: 'crisp_halo',
    label: 'Crisp Halo Stream',
    calibration_status: CALIBRATION_STATUS,
    waiting_user_confirmation: WAITING_USER_CONFIRMATION,
    stream_length_px: 42,
    head_radius_px: 4.5,
    tail_width_px: 2.8,
    core_width_px: 1.4,
    bloom_radius_px: 8,
    color_head: '#FFFFFF',
    color_mid: '#7AE2FF',
    color_tail: '#2563EB',
    click_ring_radius_px: 15,
    click_duration_ms: 240,
    stationary_radius_px: 5.5,
    trail_decay_ms: 170,
    smoothing_ms: 56,
  }),
  compact_stream: Object.freeze({
    id: 'compact_stream',
    label: 'Compact Precision Stream',
    calibration_status: CALIBRATION_STATUS,
    waiting_user_confirmation: WAITING_USER_CONFIRMATION,
    stream_length_px: 34,
    head_radius_px: 4.0,
    tail_width_px: 2.4,
    core_width_px: 1.2,
    bloom_radius_px: 6,
    color_head: '#FFFFFF',
    color_mid: '#38BDF8',
    color_tail: '#1D4ED8',
    click_ring_radius_px: 13,
    click_duration_ms: 210,
    stationary_radius_px: 5.0,
    trail_decay_ms: 145,
    smoothing_ms: 48,
  }),
});

export function getPresetConfig(presetId = 'balanced') {
  return POINTER_PRESETS[presetId] || POINTER_PRESETS.balanced;
}

export function mapGuestToCanvas(gx, gy, rect, viewport) {
  const vw = Math.max(1, Number(viewport?.width) || 1);
  const vh = Math.max(1, Number(viewport?.height) || 1);
  const rw = Math.max(0, Number(rect?.width) || 0);
  const rh = Math.max(0, Number(rect?.height) || 0);
  return {
    x: (Number(gx) * rw) / vw,
    y: (Number(gy) * rh) / vh,
  };
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function lerp(a, b, t) {
  return a + (b - a) * t;
}

export function mountPointerOverlay({
  root,
  img,
  win = null,
  doc = null,
  preset = 'balanced',
  reducedMotion = null,
  nowFn = null,
  onRender = null,
} = {}) {
  const ownerDoc = doc || img?.ownerDocument || root?.ownerDocument;
  const view = win || ownerDoc?.defaultView || globalThis;
  const getNow = typeof nowFn === 'function' ? nowFn : () => view?.performance?.now?.() ?? Date.now();

  if (!root || !img || !ownerDoc) {
    return {
      canvas: null,
      update() {},
      clear() {},
      setPreset() {},
      setReducedMotion() {},
      syncBounds() {},
      renderAt() {},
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

  const canvas = ownerDoc.createElement('canvas');
  canvas.setAttribute?.('data-cu-pointer-overlay', 'true');
  canvas.setAttribute?.('aria-hidden', 'true');
  if (canvas.style) {
    canvas.style.position = 'absolute';
    canvas.style.left = '0px';
    canvas.style.top = '0px';
    canvas.style.pointerEvents = 'none';
    canvas.style.zIndex = '2';
    canvas.style.margin = '0';
    canvas.style.padding = '0';
    canvas.style.border = '0';
    canvas.style.background = 'transparent';
    canvas.style.display = 'none';
  }
  root.append?.(canvas);

  const ctx = typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
  let activePreset = getPresetConfig(preset);
  let explicitReducedMotion = typeof reducedMotion === 'boolean' ? reducedMotion : null;
  const mediaQuery = typeof view?.matchMedia === 'function' ? view.matchMedia('(prefers-reduced-motion: reduce)') : null;

  const isReducedMotion = () => {
    if (explicitReducedMotion !== null) return explicitReducedMotion;
    return Boolean(mediaQuery?.matches);
  };

  let destroyed = false;
  let rafId = 0;
  let lastDrawAt = 0;
  let rect = { left: 0, top: 0, width: 0, height: 0 };
  let dpr = Math.max(1, Number(view?.devicePixelRatio) || 1);

  // Authoritative session + pointer state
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

  // Presentation state (never authoritative for actions)
  let currentPos = null; // { x, y } in guest space
  let targetPos = null; // { x, y } in guest space
  let dragOrigin = null; // { x, y } in guest space
  let pointerState = 'idle';
  let pointerConfirmed = false;
  let trail = []; // [{ x, y, ts }]
  let clickPulse = null; // { x, y, startTs, actionId }
  let lastClickActionId = null;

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
    rect = { left, top, width: w, height: h };
    if (canvas.style) {
      canvas.style.left = `${left}px`;
      canvas.style.top = `${top}px`;
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
    }
    const pxW = Math.max(1, Math.round(w * dpr));
    const pxH = Math.max(1, Math.round(h * dpr));
    if (canvas.width !== pxW) canvas.width = pxW;
    if (canvas.height !== pxH) canvas.height = pxH;
  }

  function clearCanvas() {
    if (ctx && canvas.width > 0 && canvas.height > 0) {
      ctx.save?.();
      ctx.setTransform?.(1, 0, 0, 1, 0, 0);
      ctx.clearRect?.(0, 0, canvas.width, canvas.height);
      ctx.restore?.();
    }
  }

  function stopRaf() {
    if (rafId && typeof view?.cancelAnimationFrame === 'function') {
      view.cancelAnimationFrame(rafId);
    }
    rafId = 0;
  }

  function clear(reason = 'cleared') {
    stopRaf();
    trail = [];
    clickPulse = null;
    dragOrigin = null;
    currentPos = null;
    targetPos = null;
    pointerConfirmed = false;
    pointerState = reason === 'disconnected' ? 'disconnected' : 'paused';
    visible = false;
    applyCursorSuppression(false);
    if (canvas.style) {
      canvas.style.display = 'none';
    }
    clearCanvas();
    if (typeof onRender === 'function') {
      try {
        onRender(getDiagnostics());
      } catch {}
    }
  }

  function trimTrail(now) {
    const cutoff = now - activePreset.trail_decay_ms;
    while (trail.length > 0 && trail[0].ts < cutoff) {
      trail.shift();
    }
  }

  function drawReducedMotionMarker(cPos) {
    if (!ctx) return;
    const r = activePreset.stationary_radius_px;
    ctx.save();
    ctx.beginPath();
    ctx.arc(cPos.x, cPos.y, r + 3.5, 0, Math.PI * 2);
    ctx.strokeStyle = activePreset.color_tail;
    ctx.lineWidth = 2;
    ctx.globalAlpha = 0.88;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(cPos.x, cPos.y, r, 0, Math.PI * 2);
    ctx.strokeStyle = activePreset.color_mid;
    ctx.lineWidth = 1.75;
    ctx.globalAlpha = 1;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(cPos.x, cPos.y, 2.5, 0, Math.PI * 2);
    ctx.fillStyle = activePreset.color_head;
    ctx.fill();
    ctx.restore();
  }

  function drawStreamTrail(points, reducedEffects) {
    if (!ctx || points.length < 2) return;
    const n = points.length;
    for (let i = 1; i < n; i++) {
      const a = points[i - 1];
      const b = points[i];
      const frac = i / (n - 1);
      const width = lerp(0.8, activePreset.tail_width_px, frac);
      ctx.save();
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      if (!reducedEffects) {
        ctx.shadowColor = activePreset.color_mid;
        ctx.shadowBlur = activePreset.bloom_radius_px * frac;
      }
      ctx.strokeStyle = frac > 0.55 ? activePreset.color_mid : activePreset.color_tail;
      ctx.globalAlpha = clamp(0.18 + 0.72 * frac, 0, 1);
      ctx.lineWidth = width;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();

      if (frac > 0.45) {
        ctx.shadowBlur = 0;
        ctx.strokeStyle = activePreset.color_head;
        ctx.globalAlpha = clamp((frac - 0.45) * 1.4, 0, 0.92);
        ctx.lineWidth = Math.max(0.8, activePreset.core_width_px * frac);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
      }
      ctx.restore();
    }
  }

  function drawDragTether(originCanvas, headCanvas, reducedEffects) {
    if (!ctx || !originCanvas || !headCanvas) return;
    ctx.save();
    ctx.lineCap = 'round';
    if (!reducedEffects) {
      ctx.shadowColor = activePreset.color_mid;
      ctx.shadowBlur = activePreset.bloom_radius_px * 0.7;
    }
    ctx.strokeStyle = activePreset.color_mid;
    ctx.globalAlpha = 0.78;
    ctx.lineWidth = Math.max(1.8, activePreset.tail_width_px * 0.75);
    ctx.beginPath();
    ctx.moveTo(originCanvas.x, originCanvas.y);
    ctx.lineTo(headCanvas.x, headCanvas.y);
    ctx.stroke();

    ctx.shadowBlur = 0;
    ctx.beginPath();
    ctx.arc(originCanvas.x, originCanvas.y, 3.5, 0, Math.PI * 2);
    ctx.fillStyle = activePreset.color_mid;
    ctx.globalAlpha = 0.9;
    ctx.fill();
    ctx.restore();
  }

  function drawHead(cPos, isStationary, reducedEffects) {
    if (!ctx) return;
    ctx.save();
    if (!reducedEffects) {
      const grad = ctx.createRadialGradient?.(
        cPos.x,
        cPos.y,
        0,
        cPos.x,
        cPos.y,
        activePreset.bloom_radius_px + activePreset.head_radius_px,
      );
      if (grad) {
        grad.addColorStop(0, 'rgba(255,255,255,0.95)');
        grad.addColorStop(0.42, 'rgba(82,196,255,0.52)');
        grad.addColorStop(1, 'rgba(43,107,255,0)');
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(cPos.x, cPos.y, activePreset.bloom_radius_px + activePreset.head_radius_px, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    if (isStationary) {
      ctx.beginPath();
      ctx.arc(cPos.x, cPos.y, activePreset.stationary_radius_px, 0, Math.PI * 2);
      ctx.strokeStyle = activePreset.color_mid;
      ctx.lineWidth = 1.6;
      ctx.globalAlpha = 0.92;
      ctx.stroke();
    } else {
      ctx.beginPath();
      ctx.arc(cPos.x, cPos.y, activePreset.head_radius_px, 0, Math.PI * 2);
      ctx.fillStyle = activePreset.color_mid;
      ctx.globalAlpha = 0.72;
      ctx.fill();
    }

    ctx.beginPath();
    ctx.arc(cPos.x, cPos.y, Math.max(2.0, activePreset.core_width_px + 0.9), 0, Math.PI * 2);
    ctx.fillStyle = activePreset.color_head;
    ctx.globalAlpha = 1;
    ctx.fill();
    ctx.restore();
  }

  function drawClickPulse(cPos, progress, reducedEffects) {
    if (!ctx) return;
    const ease = 1 - Math.pow(1 - clamp(progress, 0, 1), 2);
    const radius = lerp(4, activePreset.click_ring_radius_px, ease);
    const alpha = clamp(1 - progress, 0, 1);
    ctx.save();
    if (!reducedEffects) {
      ctx.shadowColor = activePreset.color_mid;
      ctx.shadowBlur = activePreset.bloom_radius_px * 0.6;
    }
    ctx.beginPath();
    ctx.arc(cPos.x, cPos.y, radius, 0, Math.PI * 2);
    ctx.strokeStyle = activePreset.color_mid;
    ctx.lineWidth = 2.0 * (1 - 0.5 * ease);
    ctx.globalAlpha = alpha * 0.95;
    ctx.stroke();

    ctx.shadowBlur = 0;
    ctx.beginPath();
    ctx.arc(cPos.x, cPos.y, radius * 0.55, 0, Math.PI * 2);
    ctx.strokeStyle = activePreset.color_head;
    ctx.lineWidth = 1.2;
    ctx.globalAlpha = alpha * 0.85;
    ctx.stroke();
    ctx.restore();
  }

  function renderFrame(now) {
    if (destroyed) return;
    if (!visible || !targetPos || currentOwner !== 'agent' || !isConnected || ownerDoc?.hidden) {
      return;
    }

    syncBounds();
    if (rect.width <= 0 || rect.height <= 0) return;

    const reduced = isReducedMotion();
    const reducedEffects = currentMode === 'performance';

    if (reduced) {
      currentPos = { ...targetPos };
      trail = [];
      clickPulse = null;
    } else {
      if (!currentPos) {
        currentPos = { ...targetPos };
      } else {
        const dt = Math.max(1, now - (lastDrawAt || now));
        const alpha = pointerState === 'stationary' ? 1 : clamp(dt / Math.max(16, activePreset.smoothing_ms), 0.25, 1);
        currentPos = {
          x: lerp(currentPos.x, targetPos.x, alpha),
          y: lerp(currentPos.y, targetPos.y, alpha),
        };
      }
      trimTrail(now);
    }

    lastDrawAt = now;
    if (canvas.style) {
      canvas.style.display = 'block';
    }

    if (ctx) {
      ctx.save?.();
      ctx.setTransform?.(1, 0, 0, 1, 0, 0);
      ctx.clearRect?.(0, 0, canvas.width, canvas.height);
      ctx.setTransform?.(dpr, 0, 0, dpr, 0, 0);
      ctx.beginPath?.();
      ctx.rect?.(0, 0, rect.width, rect.height);
      ctx.clip?.();

      const headCanvas = mapGuestToCanvas(currentPos.x, currentPos.y, rect, viewport);
      if (reduced) {
        drawReducedMotionMarker(headCanvas);
      } else {
        if (dragOrigin && (pointerState === 'drag_start' || pointerState === 'drag_move')) {
          const originCanvas = mapGuestToCanvas(dragOrigin.x, dragOrigin.y, rect, viewport);
          drawDragTether(originCanvas, headCanvas, reducedEffects);
        }
        const canvasTrail = trail.map(pt => mapGuestToCanvas(pt.x, pt.y, rect, viewport));
        if (canvasTrail.length >= 2) {
          drawStreamTrail(canvasTrail, reducedEffects);
        }
        const isStationary = pointerState === 'stationary' || (trail.length === 0 && !clickPulse && pointerState !== 'drag_start' && pointerState !== 'drag_move');
        drawHead(headCanvas, isStationary, reducedEffects);
        if (clickPulse) {
          const elapsed = now - clickPulse.startTs;
          if (elapsed <= activePreset.click_duration_ms) {
            const pCanvas = mapGuestToCanvas(clickPulse.x, clickPulse.y, rect, viewport);
            drawClickPulse(pCanvas, elapsed / activePreset.click_duration_ms, reducedEffects);
          } else {
            clickPulse = null;
          }
        }
      }
      ctx.restore?.();
    }

    if (typeof onRender === 'function') {
      try {
        onRender(getDiagnostics());
      } catch {}
    }

    const needsMoreFrames =
      !reduced &&
      visible &&
      (trail.length > 0 ||
        clickPulse !== null ||
        Math.hypot(targetPos.x - currentPos.x, targetPos.y - currentPos.y) > 0.35);
    if (!needsMoreFrames) {
      stopRaf();
    } else if (typeof view?.requestAnimationFrame === 'function' && !rafId) {
      const minIntervalMs = currentMode === 'performance' ? 1000 / 60 : 1000 / 15;
      rafId = view.requestAnimationFrame(ts => {
        rafId = 0;
        const t = typeof ts === 'number' && Number.isFinite(ts) ? ts : getNow();
        if (t - lastDrawAt >= minIntervalMs - 1) {
          renderFrame(t);
        } else if (visible && !destroyed && (trail.length > 0 || clickPulse !== null || Math.hypot(targetPos.x - currentPos.x, targetPos.y - currentPos.y) > 0.35)) {
          rafId = view.requestAnimationFrame(nextTs => {
            rafId = 0;
            renderFrame(typeof nextTs === 'number' && Number.isFinite(nextTs) ? nextTs : getNow());
          });
        }
      });
    }
  }

  function update(payload, fence = {}) {
    if (destroyed || !payload || typeof payload !== 'object') return;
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
    if (activeHandle && payload.handle !== activeHandle) {
      // Handle switched: drop prior history without replay
      trail = [];
      clickPulse = null;
      currentPos = null;
      lastEventSeq = -1;
      lastSceneGen = -1;
    }
    if (activeGeneration !== null && payload.generation !== activeGeneration) {
      // Generation changed (e.g., takeover -> release): zero history replay
      trail = [];
      clickPulse = null;
      currentPos = null;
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

    // Never replay older or duplicate stale sequence events backward
    const returningFromHidden = !visible;
    if (!returningFromHidden && payload.event_seq < lastEventSeq) {
      return;
    }
    lastEventSeq = payload.event_seq;

    const now = getNow();
    const nextPos = { x: Number(ptr.x) || 0, y: Number(ptr.y) || 0 };
    pointerState = ptr.state;
    pointerConfirmed = Boolean(ptr.confirmed);
    dragOrigin = ptr.drag_origin ? { x: Number(ptr.drag_origin.x), y: Number(ptr.drag_origin.y) } : null;

    if (returningFromHidden || expectedHandle !== activeHandle || expectedGen !== activeGeneration) {
      // First frame on return to agent: snap directly with zero history replay
      trail = [];
      clickPulse = null;
      currentPos = { ...nextPos };
    }

    targetPos = { ...nextPos };
    visible = true;
    applyCursorSuppression(Boolean(payload.guest_cursor_suppressed && isConnected && currentOwner === 'agent'));

    const reduced = isReducedMotion();
    if (!reduced) {
      if (pointerState === 'stationary' || pointerState === 'idle') {
        trail = [];
        currentPos = { ...nextPos };
      } else if (pointerState === 'move' || pointerState === 'drag_start' || pointerState === 'drag_move' || pointerState === 'drag_end') {
        const lastPt = trail[trail.length - 1];
        if (!lastPt || Math.hypot(nextPos.x - lastPt.x, nextPos.y - lastPt.y) > 0.5) {
          trail.push({ x: nextPos.x, y: nextPos.y, ts: now });
          if (trail.length > 24) trail.shift();
        }
      }
      if (pointerState === 'click' && pointerConfirmed && ptr.action_id && ptr.action_id !== lastClickActionId) {
        lastClickActionId = ptr.action_id;
        clickPulse = { x: nextPos.x, y: nextPos.y, startTs: now, actionId: ptr.action_id };
      }
    }

    renderFrame(now);
  }

  function setPreset(nextPreset) {
    activePreset = getPresetConfig(nextPreset);
    if (visible && !destroyed) {
      renderFrame(getNow());
    }
  }

  function setReducedMotion(nextVal) {
    explicitReducedMotion = typeof nextVal === 'boolean' ? nextVal : null;
    if (visible && !destroyed) {
      renderFrame(getNow());
    }
  }

  function getDiagnostics() {
    const mapped = currentPos ? mapGuestToCanvas(currentPos.x, currentPos.y, rect, viewport) : null;
    return {
      mounted: !destroyed,
      visible,
      handle: activeHandle,
      generation: activeGeneration,
      sceneGeneration: lastSceneGen,
      owner: currentOwner,
      connected: isConnected,
      mode: currentMode,
      targetFps: currentMode === 'performance' ? 60 : 15,
      reducedEffectsFallback: currentMode === 'performance',
      reducedMotion: isReducedMotion(),
      cursorSuppressed,
      pointerState,
      pointerConfirmed,
      preset: activePreset.id,
      calibration_status: activePreset.calibration_status,
      waiting_user_confirmation: activePreset.waiting_user_confirmation,
      guestPos: currentPos ? { ...currentPos } : null,
      canvasPos: mapped,
      rect: { ...rect },
      dpr,
      viewport: { ...viewport },
      trailCount: trail.length,
      hasClickPulse: clickPulse !== null,
      hasDragTether: Boolean(dragOrigin && (pointerState === 'drag_start' || pointerState === 'drag_move')),
    };
  }

  const onViewportChange = () => {
    syncBounds();
    if (visible && !destroyed) renderFrame(getNow());
  };
  const onVisibilityChange = () => {
    if (ownerDoc?.hidden) clear('paused');
  };
  const onMediaChange = () => {
    if (visible && !destroyed) renderFrame(getNow());
  };

  let resizeObserver = null;
  if (typeof view?.ResizeObserver === 'function') {
    resizeObserver = new view.ResizeObserver(onViewportChange);
    resizeObserver.observe(img);
    resizeObserver.observe(root);
  }
  view?.addEventListener?.('resize', onViewportChange);
  view?.addEventListener?.('scroll', onViewportChange, true);
  ownerDoc?.addEventListener?.('visibilitychange', onVisibilityChange);
  mediaQuery?.addEventListener?.('change', onMediaChange);
  syncBounds();

  return {
    canvas,
    update,
    clear,
    setPreset,
    setReducedMotion,
    syncBounds,
    renderAt: now => renderFrame(now),
    getDiagnostics,
    destroy() {
      if (destroyed) return;
      clear('disconnected');
      destroyed = true;
      resizeObserver?.disconnect?.();
      view?.removeEventListener?.('resize', onViewportChange);
      view?.removeEventListener?.('scroll', onViewportChange, true);
      ownerDoc?.removeEventListener?.('visibilitychange', onVisibilityChange);
      mediaQuery?.removeEventListener?.('change', onMediaChange);
      canvas.remove?.();
    },
  };
}
