import { beam } from '../workshop/beam.js';

// Decorative motion only. Never changes run status or suppresses state rendering.
const FIRST_LAUNCH_INTRO_KEY = 'mimi.motion.intro.played.v1';

function isMotionPaused(doc, view) {
  const media = view?.matchMedia?.('(prefers-reduced-motion: reduce)');
  const perf = doc?.documentElement?.dataset?.presentationMode === 'performance';
  return Boolean(doc?.hidden || media?.matches || perf);
}

export function scrollMotion(view = window) {
  const doc = view?.document;
  if (doc?.documentElement?.dataset?.presentationMode === 'performance') return 'instant';
  return view.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
}

// A bounded set of known animation hosts, not a document-wide animation manager.
export function watchMotion(root, selector, changed = () => {}) {
  const doc = root.ownerDocument, view = doc.defaultView;
  const media = view.matchMedia('(prefers-reduced-motion: reduce)');
  const targets = new Map();
  const sync = (el, intersecting) => {
    const perf = doc?.documentElement?.dataset?.presentationMode === 'performance';
    const active = el.isConnected && intersecting && !el.closest('[inert]') && !doc.hidden && !media.matches && !perf;
    const paused = !active;
    if (el.hasAttribute('data-motion-paused') !== paused) {
      el.toggleAttribute('data-motion-paused', paused);
    }
    if (targets.get(el)?.active !== active) {
      targets.set(el, { intersecting, active }); changed(el, active);
    } else targets.get(el).intersecting = intersecting;
  };
  const observer = new view.IntersectionObserver(entries => {
    for (const entry of entries) if (targets.has(entry.target)) sync(entry.target, entry.isIntersecting && entry.intersectionRatio > 0);
  });
  const reconcile = () => {
    const current = new Set(root.querySelectorAll(selector));
    for (const [el] of targets) if (!current.has(el) || !el.isConnected) {
      changed(el, false); observer.unobserve(el); if (el.hasAttribute('data-motion-paused')) el.removeAttribute('data-motion-paused'); targets.delete(el);
    }
    for (const el of current) if (!targets.has(el)) {
      targets.set(el, {intersecting:false, active:undefined}); sync(el, false); observer.observe(el);
    }
  };
  const syncAll = () => { for (const [el, state] of targets) sync(el, state.intersecting); };
  const mutations = new view.MutationObserver(() => { reconcile(); syncAll(); });
  mutations.observe(root, {subtree:true, childList:true, attributes:true, attributeFilter:['class','data-mood','inert','data-motion-marquee']});
  if (doc?.documentElement) {
    mutations.observe(doc.documentElement, {attributes:true, attributeFilter:['data-presentation-mode']});
  }
  // Observe only ancestor attributes: inert can be inherited from outside root.
  for (let ancestor = root.parentElement; ancestor; ancestor = ancestor.parentElement) {
    mutations.observe(ancestor, {attributes:true, attributeFilter:['inert']});
  }
  media.addEventListener('change', syncAll); doc.addEventListener('visibilitychange', syncAll); reconcile();
  return () => {
    mutations.disconnect(); observer.disconnect(); media.removeEventListener('change', syncAll); doc.removeEventListener('visibilitychange', syncAll);
    for (const [el] of targets) { changed(el, false); if (el.hasAttribute('data-motion-paused')) el.removeAttribute('data-motion-paused'); } targets.clear();
  };
}

export function mountLoopMotion(root) {
  return watchMotion(root, '.role.busy,.av.mark:not([data-mood="idle"]):not([data-mood="done"]):not([data-mood="sleeping"]) .mark-dot,.conductor .orbit,.working i,.live .body,.segs i.now,.gu-pend,.lane .nd.now,.lane .sg.flow');
}

// Keep each bounded motion root in sync with live accessibility preferences.
function watchMotionPreferences(root, sync) {
  const doc = root.ownerDocument, view = doc.defaultView;
  const media = view.matchMedia?.('(prefers-reduced-motion: reduce)');
  const mutations = view.MutationObserver ? new view.MutationObserver(sync) : null;
  if (doc.documentElement) mutations?.observe(doc.documentElement, { attributes: true, attributeFilter: ['data-presentation-mode', 'inert'] });
  for (let el = root; el; el = el.parentElement) {
    if (el === doc.documentElement) continue;
    mutations?.observe(el, { attributes: true, attributeFilter: ['inert'] });
  }
  media?.addEventListener?.('change', sync);
  doc.addEventListener?.('visibilitychange', sync);
  return () => {
    mutations?.disconnect();
    media?.removeEventListener?.('change', sync);
    doc.removeEventListener?.('visibilitychange', sync);
  };
}

// MO01: Welcome/cover parallax only (never main chat thread messages)
export function mountWelcomeParallax(root) {
  const doc = root?.ownerDocument, view = doc?.defaultView;
  if (!doc || !view) return () => {};
  const scroller = root.querySelector('#scroll') || root;
  const selector = '.workspace-welcome [data-motion-parallax], .overview-hero [data-motion-parallax]';
  let raf = 0;
  const reset = () => {
    for (const el of root.querySelectorAll(selector)) {
      el.style?.removeProperty?.('--mo-parallax-y');
    }
  };
  const update = () => {
    raf = 0;
    if (isMotionPaused(doc, view) || root.inert || root.closest?.('[inert]')) { reset(); return; }
    const scrollTop = Number(scroller.scrollTop) || 0;
    const shift = Math.max(-12, Math.min(12, Math.round(scrollTop * 0.12)));
    for (const el of root.querySelectorAll(selector)) {
      el.style?.setProperty?.('--mo-parallax-y', `${shift}px`);
    }
  };
  const onScroll = () => {
    if (raf) return;
    raf = view.requestAnimationFrame ? view.requestAnimationFrame(update) : (update(), 0);
  };
  scroller.addEventListener?.('scroll', onScroll, { passive: true });
  const stopPreferences = watchMotionPreferences(root, onScroll);
  onScroll();
  return () => {
    if (raf) view.cancelAnimationFrame?.(raf);
    scroller.removeEventListener?.('scroll', onScroll);
    stopPreferences();
    reset();
  };
}

// MO03: One-shot scroll reveal via IntersectionObserver
export function mountScrollReveal(root, selector = '[data-motion-reveal]') {
  const doc = root?.ownerDocument, view = doc?.defaultView;
  if (!doc || !view || !view.IntersectionObserver) return () => {};
  const revealed = new WeakSet();
  const reveal = el => {
    if (!el || revealed.has(el)) return;
    revealed.add(el);
    el.setAttribute('data-motion-revealed', 'true');
    if (el.dataset) el.dataset.motionReveal = 'revealed';
  };
  const observer = new view.IntersectionObserver(entries => {
    for (const entry of entries) {
      if (entry.isIntersecting && entry.intersectionRatio > 0) {
        if (root.inert || root.closest?.('[inert]')) continue;
        reveal(entry.target);
        observer.unobserve(entry.target);
      }
    }
  });
  const scan = () => {
    if (root.inert || root.closest?.('[inert]')) return;
    const paused = isMotionPaused(doc, view);
    for (const el of root.querySelectorAll(selector)) {
      if (revealed.has(el)) continue;
      if (paused) { reveal(el); observer.unobserve(el); continue; }
      observer.observe(el);
    }
  };
  const mutations = view.MutationObserver ? new view.MutationObserver(scan) : null;
  mutations?.observe(root, { subtree: true, childList: true });
  const stopPreferences = watchMotionPreferences(root, scan);
  scan();
  return () => {
    mutations?.disconnect();
    stopPreferences();
    observer.disconnect();
  };
}

// MO05: First-launch welcome intro once per install/storage
export function markFirstLaunchIntro(el, doc = globalThis.document) {
  if (!el || !doc) return false;
  const view = doc.defaultView || globalThis;
  if (isMotionPaused(doc, view)) return false;
  try {
    if (view.localStorage?.getItem(FIRST_LAUNCH_INTRO_KEY) === '1') return false;
    view.localStorage?.setItem(FIRST_LAUNCH_INTRO_KEY, '1');
  } catch {}
  el.setAttribute('data-first-launch-intro', 'true');
  return true;
}

// MO06: Opt-in truncated marquee pausing offscreen / hidden / reduced-motion
export function mountMarquee(root) {
  const doc = root?.ownerDocument;
  if (!doc?.defaultView?.IntersectionObserver) return () => {};
  return watchMotion(root, '[data-motion-marquee="true"]', (el, active) => {
    const track = el.querySelector?.('.mo-marquee-track');
    const overflow = track ? Math.max(0, (track.scrollWidth || 0) - (el.clientWidth || 0)) : Math.max(0, (el.scrollWidth || 0) - (el.clientWidth || 0));
    const shouldRun = Boolean(active && overflow > 4);
    el.toggleAttribute?.('data-marquee-active', shouldRun);
    if (shouldRun) el.style?.setProperty?.('--mo-marquee-shift', `${overflow}px`);
    else el.style?.removeProperty?.('--mo-marquee-shift');
  });
}

// MO09: Long-report scroll narrative progress indicator
export function mountNarrativeProgress(root) {
  const doc = root?.ownerDocument, view = doc?.defaultView;
  if (!doc || !view) return () => {};
  const scroller = root.querySelector('#scroll');
  if (!scroller) return () => {};
  let bar = null, raf = 0;
  const sync = () => {
    raf = 0;
    const maxScroll = Math.max(0, (scroller.scrollHeight || 0) - (scroller.clientHeight || 0));
    const isLongReport = maxScroll > Math.max(360, (scroller.clientHeight || 600) * 0.6) && Boolean(scroller.querySelector('.gu-research, .gu-md, [data-report-long]'));
    if (!isLongReport || isMotionPaused(doc, view)) {
      if (bar) bar.hidden = true;
      return;
    }
    if (!bar) {
      bar = doc.createElement('div');
      bar.className = 'mo-narrative-progress';
      bar.dataset.motionProgress = 'true';
      bar.setAttribute('aria-hidden', 'true');
      bar.innerHTML = '<i></i>';
      scroller.prepend?.(bar);
    }
    bar.hidden = false;
    const progress = maxScroll > 0 ? Math.min(1, Math.max(0, (scroller.scrollTop || 0) / maxScroll)) : 0;
    bar.style?.setProperty?.('--mo-progress', progress.toFixed(4));
  };
  const scheduleSync = () => {
    if (raf) return;
    raf = view.requestAnimationFrame ? view.requestAnimationFrame(sync) : (sync(), 0);
  };
  const mutations = view.MutationObserver ? new view.MutationObserver(scheduleSync) : null;
  mutations?.observe(scroller, { subtree: true, childList: true });
  scroller.addEventListener?.('scroll', scheduleSync, { passive: true });
  doc.addEventListener?.('visibilitychange', scheduleSync);
  scheduleSync();
  return () => {
    if (raf) view.cancelAnimationFrame?.(raf);
    mutations?.disconnect();
    scroller.removeEventListener?.('scroll', scheduleSync);
    doc.removeEventListener?.('visibilitychange', scheduleSync);
    bar?.remove?.();
  };
}

// Unified shell motion entry covering MO01-MO09 cleanly
export function mountMotionSystem(root) {
  if (!root) return () => {};
  const stops = [
    mountWelcomeParallax(root),
    mountScrollReveal(root),
    mountMarquee(root),
    mountNarrativeProgress(root),
  ];
  return () => {
    for (const stop of stops) {
      try { stop?.(); } catch {}
    }
  };
}

// Intersect the actual endpoint with the viewport and every clipping ancestor.
// Keep geometry tied to that node; never scroll or choose a replacement target.
function visibleBeamRect(node, doc) {
  if (!node?.isConnected) return null;
  const box = node.getBoundingClientRect(), view = doc.defaultView;
  if (!(box.width > 0 && box.height > 0)) return null;
  let left = Math.max(0, box.left), top = Math.max(0, box.top);
  let right = Math.min(view.innerWidth || doc.documentElement.clientWidth, box.right);
  let bottom = Math.min(view.innerHeight || doc.documentElement.clientHeight, box.bottom);
  for (let ancestor = node; ancestor; ancestor = ancestor.parentElement) {
    const style = view.getComputedStyle?.(ancestor);
    if (style?.display === 'none' || style?.visibility === 'hidden' || style?.visibility === 'collapse') return null;
    if (ancestor === node) continue;
    const clipsX = /^(auto|scroll|hidden|clip|overlay)$/.test(style?.overflowX || style?.overflow || '');
    const clipsY = /^(auto|scroll|hidden|clip|overlay)$/.test(style?.overflowY || style?.overflow || '');
    if (!clipsX && !clipsY) continue;
    const bounds = ancestor.getBoundingClientRect();
    const x = bounds.left + (ancestor.clientLeft || 0), y = bounds.top + (ancestor.clientTop || 0);
    if (clipsX) { left = Math.max(left, x); right = Math.min(right, x + ancestor.clientWidth); }
    if (clipsY) { top = Math.max(top, y); bottom = Math.min(bottom, y + ancestor.clientHeight); }
  }
  return right > left && bottom > top ? {left, right, top, bottom, width:right-left, height:bottom-top} : null;
}

function hasVisibleBeamPath(svg) {
  if (!svg) return false;
  if (svg.children[2]?.getAttribute?.('d')?.endsWith(' Z')) return true;
  const packet = svg.children[1];
  return Boolean(Array.from(packet?.children || []).some(node => node.getAttribute?.('d')?.endsWith(' Z')));
}

// A flight owns endpoint identities, not DOM nodes that shell rendering replaces.
// Each scheduler connectivity read refreshes the same rect object, so the beam's
// cached geometry also follows layout changes without requiring a scroll event.
export function trackedBeam(doc, resolve, {signal, scopeOk = () => true, dedupeKey = '', onPaint = () => {}, onFinish = () => {}} = {}) {
  const view = doc?.defaultView;
  if (!view?.requestAnimationFrame) { onFinish(); return; }
  const lifetime = new AbortController();
  let raf = 0, svg = null, finished = false, painted = false, previousVisible = false, clipped = false;
  const started = view.performance.now();
  const allowed = () => !signal?.aborted && !lifetime.signal.aborted && scopeOk() && !doc.hidden &&
    doc.documentElement?.dataset?.presentationMode !== 'performance' &&
    !view.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const endpoint = index => {
    const rect = {};
    const read = () => {
      const node = allowed() ? resolve()?.[index] : null;
      const raw = node?.isConnected ? node.getBoundingClientRect() : null;
      const box = visibleBeamRect(node, doc);
      if (!box) {
        if (raw?.width > 0 && raw?.height > 0) clipped = true;
        return false;
      }
      for (const key of ['left','right','top','bottom','width','height']) rect[key] = box[key];
      return true;
    };
    return {ownerDocument:doc, get isConnected() { return read(); },
      getBoundingClientRect() { read(); return rect; }};
  };
  const from = endpoint(0), to = endpoint(1);
  const finish = () => {
    if (finished) return;
    finished = true;
    if (raf) view.cancelAnimationFrame(raf);
    lifetime.abort(); signal?.removeEventListener('abort', finish);
    onFinish(painted, clipped ? 'clipped' : undefined);
  };
  const check = () => {
    raf = 0;
    if (!allowed() || view.performance.now() - started >= 1400) { finish(); return; }
    const fromVisible = from.isConnected, toVisible = to.isConnected;
    const endpointsVisible = fromVisible && toVisible;
    if (clipped || (svg && !endpointsVisible)) { clipped = true; finish(); return; }
    if (svg && !svg.isConnected) { finish(); return; }
    if (!svg && endpointsVisible) {
      // The caller owns durable dedupe after a paint opportunity; beam() must
      // not consume its global key before endpoints survive a real frame.
      svg = beam(from, to, 0, lifetime.signal);
      if (svg && dedupeKey) svg.dataset.beamKey = dedupeKey;
    }
    const visible = Boolean(svg?.isConnected && endpointsVisible &&
      Number(svg.style.opacity) > 0 && hasVisibleBeamPath(svg));
    if (previousVisible && visible && !painted) { painted = true; onPaint(); }
    previousVisible = visible;
    raf = view.requestAnimationFrame(check);
  };
  signal?.addEventListener('abort', finish, {once:true});
  check();
  return finish;
}
