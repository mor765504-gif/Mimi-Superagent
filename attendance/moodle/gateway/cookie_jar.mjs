/** Deliberately small RFC6265 subset. No browser/SSO or cross-origin authority. */
export function siteURL(baseUrl) {
  const url = new URL(baseUrl);
  if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new TypeError('Invalid Moodle site configuration');
  return url;
}
export function domainMatches(host, domain, hostOnly) {
  const normalized = domain.toLowerCase().replace(/^\./, '');
  return hostOnly ? host === normalized : host === normalized || host.endsWith(`.${normalized}`);
}
function pathMatches(path, scope) {
  return path === scope || (path.startsWith(scope) && (scope.endsWith('/') || path[scope.length] === '/'));
}
function normalizedCookie(cookie, host) {
  if (!cookie || typeof cookie.name !== 'string' || !/^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/.test(cookie.name) || typeof cookie.value !== 'string' || /[\x00-\x20\x7f;,]/.test(cookie.value)) return null;
  if (typeof cookie.domain !== 'string' || !cookie.domain || typeof cookie.path !== 'string' || !cookie.path.startsWith('/') || typeof cookie.secure !== 'boolean' || typeof cookie.httpOnly !== 'boolean' || !Number.isFinite(cookie.expires)) return null;
  const hostOnly = cookie.hostOnly ?? !cookie.domain.startsWith('.');
  if (typeof hostOnly !== 'boolean' || !domainMatches(host, cookie.domain, hostOnly)) return null;
  // Reject single-label domain cookies. Full public-suffix policy is browser-owned.
  if (!hostOnly && cookie.domain.replace(/^\./, '').split('.').length < 2) return null;
  return {name:cookie.name,value:cookie.value,domain:cookie.domain.toLowerCase(),path:cookie.path,secure:cookie.secure,httpOnly:cookie.httpOnly,expires:cookie.expires,hostOnly};
}
export class CookieJar {
  #redactionValues = new Set();
  constructor({baseUrl, cookies = [], now = Date.now}) {
    this.site = siteURL(baseUrl); this.now = now; this.cookies = [];
    for (const item of cookies) {
      const cookie = normalizedCookie(item, this.site.hostname);
      if (cookie) this.#put(cookie);
    }
  }
  #put(cookie) {
    this.#redactionValues.add(cookie.value);
    const domain = cookie.domain.replace(/^\./, '');
    this.cookies = this.cookies.filter(item => !(item.name === cookie.name && item.domain.replace(/^\./, '') === domain && item.path === cookie.path));
    this.cookies.push(cookie);
  }
  activeCookies() {return this.cookies.filter(cookie => cookie.expires === -1 || cookie.expires * 1000 > this.now());}
  redactionValues() {return [...this.#redactionValues];}
  header(target) {
    const url = new URL(target);
    if (url.origin !== this.site.origin || url.username || url.password) return '';
    return this.activeCookies().filter(cookie => domainMatches(url.hostname,cookie.domain,cookie.hostOnly) && pathMatches(url.pathname,cookie.path) && (!cookie.secure || url.protocol === 'https:'))
      .sort((a,b) => b.path.length-a.path.length).map(cookie => `${cookie.name}=${cookie.value}`).join('; ');
  }
  absorb(target, headers) {
    const url = new URL(target);
    if (url.origin !== this.site.origin) return;
    const values = typeof headers.getSetCookie === 'function' ? headers.getSetCookie() : [headers.get('set-cookie')].filter(Boolean);
    for (const value of values) {
      const [pair,...attributes] = value.split(';'); const equal=pair.indexOf('=');
      if (equal < 1) continue;
      const cookie = {name:pair.slice(0,equal).trim(),value:pair.slice(equal+1).trim(),domain:url.hostname,hostOnly:true,path:url.pathname.slice(0,url.pathname.lastIndexOf('/')) || '/',secure:false,httpOnly:false,expires:-1};
      let maxAge = null;
      for (const attribute of attributes) {
        const index=attribute.indexOf('='); const key=(index<0?attribute:attribute.slice(0,index)).trim().toLowerCase(); const val=index<0?'':attribute.slice(index+1).trim();
        if (key === 'domain') {cookie.domain=val.toLowerCase();cookie.hostOnly=false;}
        if (key === 'path' && val.startsWith('/')) cookie.path=val;
        if (key === 'secure') cookie.secure=true;
        if (key === 'httponly') cookie.httpOnly=true;
        if (key === 'expires' && Number.isFinite(Date.parse(val))) cookie.expires=Date.parse(val)/1000;
        if (key === 'max-age' && /^-?\d+$/.test(val)) maxAge=Number(val);
      }
      if (maxAge !== null) cookie.expires=maxAge<=0 ? 0 : this.now()/1000+maxAge;
      // A secure cookie cannot be overwritten by an insecure response.
      if (url.protocol !== 'https:' && (cookie.secure || this.cookies.some(item => item.name===cookie.name && item.secure))) continue;
      const normalized=normalizedCookie(cookie,this.site.hostname);
      if (normalized) this.#put(normalized);
    }
  }
}
