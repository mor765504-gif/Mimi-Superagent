/** Passive export from the collector-owned live context. Never opens a page. */
import {unlink} from 'node:fs/promises';
import {bootstrapFromContext} from './auth.mjs';
import {CookieJar,siteURL} from './cookie_jar.mjs';
import {resolveUserid} from './transport.mjs';

export async function refreshGatewaySession({context,page,baseUrl,outRef,loginMonitor}) {
  if(!outRef)return 'disabled';
  try {
    const site=siteURL(baseUrl);
    page??=context.pages().find(p=>{try{return new URL(p.url()).origin===site.origin;}catch{return false;}});
    let authenticated=false;
    if(page && new URL(page.url()).origin===site.origin) {
      const sources=await page.evaluate(()=>({bodyUserid:document.body?.getAttribute('data-userid')??null,
        userids:Array.from(document.querySelectorAll('[data-userid]'),e=>e.getAttribute('data-userid')),
        profileHrefs:Array.from(document.querySelectorAll('a[href]'),e=>e.getAttribute('href')),
        sesskey:globalThis.M?.cfg?.sesskey??null,
        loginRequired:!!document.querySelector('#page-login-index, form input[type="password"]')}));
      authenticated=new URL(page.url()).origin===site.origin && resolveUserid(sources)!==null &&
        typeof sources.sesskey==='string' && !!sources.sesskey && !sources.loginRequired &&
        new CookieJar({baseUrl,cookies:await context.cookies()}).activeCookies().some(c=>/^MoodleSession[A-Za-z0-9_-]*$/.test(c.name));
    }
    if(!authenticated) {
      await unlink(outRef).catch(e=>{if(e.code!=='ENOENT')throw e;});
      await loginMonitor?.observe(false,'gateway_export');return 'login_required';
    }
    await bootstrapFromContext({context,page,baseUrl,outRef});return 'ok';
  }catch{return 'unavailable';} // No raw URLs/cookies/Playwright diagnostics.
}
