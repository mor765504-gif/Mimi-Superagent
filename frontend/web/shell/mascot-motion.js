// Dango mascot motion removed per VNext18 DESIGN_REFERENCE §4.
// Retains the exported runtime motion-paused lifecycle hook (prefers-reduced-motion,
// visibilitychange, inert) without animating any mascot face, eye-tracking, or hop.
export function mountMascotMotion(root) {
  if (!root) return () => {};
  const media = matchMedia('(prefers-reduced-motion: reduce)');
  const sync = () => {
    root.classList.toggle('motion-paused', Boolean(document.hidden || media.matches || root.inert));
  };
  const mutations = new MutationObserver(sync);
  mutations.observe(root, { attributes: true, attributeFilter: ['inert'] });
  media.addEventListener('change', sync);
  document.addEventListener('visibilitychange', sync);
  sync();
  return () => {
    mutations.disconnect();
    media.removeEventListener('change', sync);
    document.removeEventListener('visibilitychange', sync);
    root.classList.remove('motion-paused');
  };
}
