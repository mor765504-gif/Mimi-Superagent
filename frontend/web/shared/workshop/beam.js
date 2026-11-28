// A short streak of light from a sent message to the lane view (the 总控 node or a
// lane), showing where the work went. Display only: callers fire it after the host
// accepted the message, never on a guess. Coordinates are taken once at call time.
const firedKeys = new Set();

export function resetBeamHistory() {
  firedKeys.clear();
}

export function beam(from, to, delay = 0, signal, options = {}) {
  const doc = from?.ownerDocument;
  if (!from?.isConnected || !to?.isConnected || signal?.aborted || !doc?.defaultView?.matchMedia || doc.hidden) return null;
  if (doc.documentElement?.dataset?.presentationMode === 'performance') return null;
  if (options.scopeOk === false) return null;
  const view = doc.defaultView, media = view.matchMedia('(prefers-reduced-motion:reduce)');
  if (media.matches) return null;

  const dedupeKey = options.dedupeKey ? String(options.dedupeKey) : '';
  if (dedupeKey) {
    if (firedKeys.has(dedupeKey)) return null;
    firedKeys.add(dedupeKey);
    if (firedKeys.size > 512) {
      const oldest = firedKeys.values().next().value;
      firedKeys.delete(oldest);
    }
  }

  delay = Math.min(2000, Math.max(0, Number(delay) || 0));
  const a = from.getBoundingClientRect(), b = to.getBoundingClientRect();
  if (!a.width || !b.width) return null;
  const x0 = a.right - 12, y0 = a.top + a.height / 2, x1 = b.left + b.width / 2, y1 = b.top + b.height / 2;
  const lift = Math.min(120, Math.abs(x1 - x0) * .18);
  const el = doc.createElement('i');
  el.className = 'beam';
  el.setAttribute('aria-hidden', 'true');
  if (dedupeKey) el.dataset.beamKey = dedupeKey;
  el.style.offsetPath = `path("M ${x0} ${y0} C ${x0 + (x1 - x0) * .4} ${Math.min(y0, y1) - lift}, ${x1 - (x1 - x0) * .25} ${y1 - lift * .3}, ${x1} ${y1}")`;
  if (delay) el.style.setProperty('--bdelay', `${delay}ms`);
  let timer;
  const cleanup = () => {
    view.clearTimeout(timer); observer.disconnect();
    el.removeEventListener('animationend', cleanup); el.removeEventListener('animationcancel', cleanup);
    media.removeEventListener('change', preference); doc.removeEventListener('visibilitychange', visibility);
    signal?.removeEventListener('abort', cleanup); el.remove();
  };
  const preference = () => { if (media.matches) cleanup(); };
  const visibility = () => { if (doc.hidden) cleanup(); };
  const observer = new view.MutationObserver(() => { if (!from.isConnected || !to.isConnected || !el.isConnected) cleanup(); });
  el.addEventListener('animationend', cleanup); el.addEventListener('animationcancel', cleanup);
  media.addEventListener('change', preference); doc.addEventListener('visibilitychange', visibility);
  signal?.addEventListener('abort', cleanup, {once:true});
  doc.body.append(el);
  observer.observe(doc.body, {childList:true, subtree:true});
  // Even absent/suppressed CSS or a lost animation event cannot retain an orphan.
  timer = view.setTimeout(cleanup, delay + 1200);
  return el;
}
