import { open, rename, unlink } from 'node:fs/promises';
import { dirname, basename, isAbsolute, join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { CookieJar, siteURL } from './cookie_jar.mjs';
import { resolveUserid } from './transport.mjs';

const unavailable=()=>new Error('Moodle bootstrap unavailable; check login, profile lock and private output configuration');

/** Export while the caller's authenticated context is still online. The caller
 * owns the context and profile lock; this function never closes that context.
 * A supplied page is inspected in place. Otherwise reuse an existing same-origin
 * page, or navigate a new page inside this context. No browser is reopened.
 * Caller owns a private parent directory. Returns only an opaque file reference;
 * emits no stdout/logs (interactive scripts may print status words only).
 */
export async function bootstrapFromContext({context,page,baseUrl,outRef}) {
  let temporary;
  try {
    const site=siteURL(baseUrl);
    if (!context || !isAbsolute(outRef)) throw new TypeError('Invalid private configuration');
    if (!page) {
      page=context.pages?.().find(candidate=>{
        try {return new URL(candidate.url()).origin===site.origin;} catch {return false;}
      });
      if (!page) {
        page=await context.newPage();
        const root=site.href.endsWith('/')?site.href:`${site.href}/`;
        await page.goto(new URL('my/',root).href,{waitUntil:'domcontentloaded',timeout:30000});
      }
    }
    if (new URL(page.url()).origin!==site.origin) throw new Error('Login required');
    const sources=await page.evaluate(()=>({
      bodyUserid:document.body?.getAttribute('data-userid')??null,
      userids:Array.from(document.querySelectorAll('[data-userid]'),element=>element.getAttribute('data-userid')),
      profileHrefs:Array.from(document.querySelectorAll('a[href]'),element=>element.getAttribute('href')),
      sesskey:globalThis.M?.cfg?.sesskey??null,
      loginRequired:!!document.querySelector('#page-login-index, form input[type="password"]')
    }));
    // Recheck after evaluate in case the page navigated to SSO in the meantime.
    if (new URL(page.url()).origin!==site.origin) throw new Error('Login required');
    const userid=sources?resolveUserid(sources):null;
    if (userid===null || typeof sources.sesskey!=='string' || !sources.sesskey || sources.loginRequired) throw new Error('Login required');
    const jar=new CookieJar({baseUrl,cookies:await context.cookies()});
    const cookies=jar.activeCookies().filter(cookie=>/^MoodleSession[A-Za-z0-9_-]*$/.test(cookie.name));
    if (!cookies.length) throw new Error('Login required');
    temporary=join(dirname(outRef),`.${basename(outRef)}.${randomUUID()}.tmp`);
    const file=await open(temporary,'wx',0o600);
    try {
      await file.writeFile(JSON.stringify({version:1,origin:site.origin,userid,sesskey:sources.sesskey,cookies}));
      await file.sync();
    } finally {await file.close();}
    await rename(temporary,outRef);temporary=null;
    return outRef;
  } catch {
    // Raw Playwright/filesystem exceptions may include authenticated URLs.
    throw unavailable();
  } finally {
    if (temporary) await unlink(temporary).catch(()=>{});
  }
}

/** Caller owns profile locking and a private parent directory. Never logs secrets.
 * Okta may require interactive login after a persistent profile is reopened;
 * headless reopen is not silent renewal. After normal interactive login, call
 * bootstrapFromContext before closing the authenticated context instead.
 * contextFactory(profileDir) is a test seam; production lazily loads Playwright.
 * Returned file reference is opaque to consumers (transport is its sole reader).
 */
export async function bootstrap({profileDir,baseUrl,outRef,contextFactory}) {
  let context;
  try {
    const site=siteURL(baseUrl);
    if (!isAbsolute(profileDir) || !isAbsolute(outRef)) throw new TypeError('Invalid private paths');
    const factory=contextFactory??(async profile=>{
      const {chromium}=await import('playwright');
      return chromium.launchPersistentContext(profile,{headless:true});
    });
    context=await factory(profileDir);
    const page=await context.newPage();
    const root=site.href.endsWith('/')?site.href:`${site.href}/`;
    await page.goto(new URL('my/',root).href,{waitUntil:'domcontentloaded',timeout:30000});
    return await bootstrapFromContext({context,page,baseUrl,outRef});
  } catch {
    throw unavailable();
  } finally {
    if (context) await context.close().catch(()=>{});
  }
}
