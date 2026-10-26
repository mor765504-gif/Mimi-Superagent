// Existing consumer checks execute real modules from the explicit frozen composition.
export async function resolve(specifier,context,nextResolve) {
  const url=new URL(specifier,context.parentURL);
  for(const peer of ['/ui26/U13/web/','/ui26/U09/web/','/ui26/U09/.local/rc-a13-source/web/']) {
    if(url.pathname.includes(peer))return nextResolve(new URL('../../../.local/rc-a14-u09a7/web/'+url.pathname.split(peer)[1],import.meta.url).href,context);
  }
  return nextResolve(specifier,context);
}
