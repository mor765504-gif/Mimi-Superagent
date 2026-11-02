// Compose original U13 + U14 modules without writing either owner's checkout.
export async function resolve(specifier,context,nextResolve) {
 try { return await nextResolve(specifier,context); }
 catch(error) {
  const url=new URL(specifier,context.parentURL).href;
  if(url.includes('/U13/web/features/gu_actions/'))
   return nextResolve(url.replace('/U13/web/features/gu_actions/','/U14/web/features/gu_actions/'),context);
  throw error;
 }
}
