// Read the shell's preference; this module never stores a second preference.
export function language(doc = globalThis.document) {
  const lang = doc?.documentElement?.lang;
  if (lang) return lang.toLowerCase().startsWith('en') ? 'en' : 'zh';
  try { return globalThis.localStorage?.getItem('mimi.language') === 'en' ? 'en' : 'zh'; }
  catch { return 'zh'; }
}
export function translator(copy, doc) {
  return (key, ...args) => {
    const value = copy[key]?.[language(doc) === 'en' ? 1 : 0] ?? key;
    return typeof value === 'function' ? value(...args) : value;
  };
}
// Same template structure on locale changes: update text/attributes in place.
// Never replace controls, their values, selection, focus or IME composition.
export function updateCopy(target, html) {
  const template = target.ownerDocument.createElement('template');
  template.innerHTML = html;
  function patch(old, next) {
    if (old.nodeType === 3) { if (old.data !== next.data) old.data = next.data; return; }
    if (old.nodeType !== 1) return;
    if (old.tagName === 'OPTION' && next.hasAttribute('data-i18n-copy') && !old.hasAttribute('value') && old.textContent !== next.textContent) old.setAttribute('value', old.value);
    for (const attr of next.attributes) {
      if (['value','checked','selected'].includes(attr.name)) continue;
      if (old.getAttribute(attr.name) !== attr.value) old.setAttribute(attr.name, attr.value);
    }
    if (['INPUT','TEXTAREA'].includes(old.tagName)) return;
    // Options may contain user data. Only templates explicitly marking UI copy
    // opt in; the option nodes and their live selection are never replaced.
    if (old.tagName === 'OPTION' && !next.hasAttribute('data-i18n-copy')) return;
    [...old.childNodes].forEach((child, i) => patch(child, next.childNodes[i]));
  }
  function same(a,b) {
    return a.nodeType === b.nodeType && a.nodeName === b.nodeName && a.childNodes.length === b.childNodes.length && [...a.childNodes].every((n,i)=>same(n,b.childNodes[i]));
  }
  if (target.childNodes.length === template.content.childNodes.length && [...target.childNodes].every((n,i)=>same(n,template.content.childNodes[i]))) {
    [...target.childNodes].forEach((n,i)=>patch(n,template.content.childNodes[i]));
    return true;
  } else if (!target.contains(target.ownerDocument.activeElement)) { target.innerHTML = html; return true; }
  return false;
}
