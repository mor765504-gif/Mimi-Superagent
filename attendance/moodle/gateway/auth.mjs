import { open, rename, unlink } from 'node:fs/promises';
import { dirname, basename, isAbsolute, join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { CookieJar, siteURL } from './cookie_jar.mjs';

/** Caller owns profile locking and a private parent directory. Never logs secrets.
 * contextFactory(profileDir) is a test seam; production lazily loads Playwright.
 * Returned file reference is opaque to consumers (transport is its sole reader).
 */
export async function bootstrap({profileDir,baseUrl,outRef,contextFactory}) {
  let context; let temporary;
  try {
    const site=siteURL(baseUrl);
    if (!isAbsolute(profileDir) || !isAbsolute(outRef)) throw new TypeError('Invalid private paths');
    const factory=contextFactory ?? (async profile => {
      const {chromium}=await import('playwright');
      return chromium.launchPersistentContext(profile,{headless:true});
    });
    context=await factory(profileDir);
    const page=await context.newPage();
    const root=site.href.endsWith('/')?site.href:`${site.href}/`;
    await page.goto(new URL('my/',root).href,{waitUntil:'domcontentloaded',timeout:30000});
    if (new URL(page.url()).origin !== site.origin) throw new Error('Login required');
    const identity=await page.evaluate(() => ({
      userid:Number(globalThis.M?.cfg?.userid ?? document.body?.dataset.userid),
      sesskey:globalThis.M?.cfg?.sesskey ?? null,
      loginRequired:!!document.querySelector('#page-login-index, form input[type="password"]')
    }));
    if (!identity || !Number.isSafeInteger(identity.userid) || identity.userid<=0 || typeof identity.sesskey !== 'string' || !identity.sesskey || identity.loginRequired) throw new Error('Login required');
    const jar=new CookieJar({baseUrl,cookies:await context.cookies()});
    const cookies=jar.activeCookies().filter(cookie => /^MoodleSession[A-Za-z0-9_-]*$/.test(cookie.name));
    if (!cookies.length) throw new Error('Login required');
    await context.close(); context=null;
    temporary=join(dirname(outRef),`.${basename(outRef)}.${randomUUID()}.tmp`);
    const file=await open(temporary,'wx',0o600);
    try {
      await file.writeFile(JSON.stringify({version:1,origin:site.origin,userid:identity.userid,sesskey:identity.sesskey,cookies}));
      await file.sync();
    } finally {await file.close();}
    await rename(temporary,outRef);temporary=null;
    return outRef;
  } catch {
    // Raw Playwright/filesystem exceptions may include authenticated URLs.
    throw new Error('Moodle bootstrap unavailable; check login, profile lock and private output configuration');
  } finally {
    if (context) await context.close().catch(() => {});
    if (temporary) await unlink(temporary).catch(() => {});
  }
}
