// A short streak of light from a sent message to the lane view (the 总控 node or a
// lane), showing where the work went. Display only: callers fire it after the host
// accepted the message, never on a guess. Coordinates are taken once at call time.
export function beam(from, to, delay = 0) {
  const doc = from?.ownerDocument;
  if (!from || !to || !doc?.defaultView?.matchMedia || doc.defaultView.matchMedia('(prefers-reduced-motion:reduce)').matches) return null;
  const a = from.getBoundingClientRect(), b = to.getBoundingClientRect();
  if (!a.width || !b.width) return null;
  const x0 = a.right - 12, y0 = a.top + a.height / 2, x1 = b.left + b.width / 2, y1 = b.top + b.height / 2;
  const lift = Math.min(120, Math.abs(x1 - x0) * .18);
  const el = doc.createElement('i');
  el.className = 'beam';
  el.setAttribute('aria-hidden', 'true');
  el.style.offsetPath = `path("M ${x0} ${y0} C ${x0 + (x1 - x0) * .4} ${Math.min(y0, y1) - lift}, ${x1 - (x1 - x0) * .25} ${y1 - lift * .3}, ${x1} ${y1}")`;
  if (delay) el.style.setProperty('--bdelay', `${delay}ms`);
  el.addEventListener('animationend', () => el.remove());
  doc.body.append(el);
  return el;
}
