// Decorative motion only. Never changes run status or suppresses state rendering.
export function scrollMotion(view = window) {
  return view.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
}

// A bounded set of known animation hosts, not a document-wide animation manager.
export function watchMotion(root, selector, changed = () => {}) {
  const doc = root.ownerDocument, view = doc.defaultView;
  const media = view.matchMedia('(prefers-reduced-motion: reduce)');
  const targets = new Map();
  const sync = (el, intersecting) => {
    const active = el.isConnected && intersecting && !el.closest('[inert]') && !doc.hidden && !media.matches;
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
  mutations.observe(root, {subtree:true, childList:true, attributes:true, attributeFilter:['class','data-mood','inert']});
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
