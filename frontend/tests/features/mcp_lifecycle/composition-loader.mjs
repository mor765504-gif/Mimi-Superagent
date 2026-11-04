// Historic U01 tests name a peer U13 checkout. Resolve only that explicit port
// to this candidate's real integrated module, without copying or stubbing it.
export async function resolve(specifier,context,nextResolve) {
 const url=new URL(specifier,context.parentURL);
 if(url.pathname.endsWith('/U13/web/shared/genui-state.js'))return nextResolve(new URL('../../../web/shared/genui-state.js',import.meta.url).href,context);
 return nextResolve(specifier,context);
}
