import { open } from 'node:fs/promises';
import { constants } from 'node:fs';
import { randomUUID } from 'node:crypto';
import { lookup } from 'node:dns/promises';
import { isIP } from 'node:net';
import { request as httpRequest } from 'node:http';
import { request as httpsRequest } from 'node:https';
import { CookieJar, siteURL } from './cookie_jar.mjs';
import { GatewayResult, CapabilityRecord, PROTOCOL_VERSION } from './contracts.mjs';
import { credentialFreeUrl } from './files.mjs';

// Named read surfaces only. Extensions require owner review; policy can restrict,
// never add routes/functions. Asset access is a host-only G3 binary port.
const ROUTES = Object.freeze({
  identity:['',[]],catalog:['my/courses.php',['page']],course:['course/view.php',['id','section']],
  section:['course/section.php',['id']],
  assignment:['mod/assign/view.php',['id']],page:['mod/page/view.php',['id']],
  book:['mod/book/view.php',['id','chapterid']],folder:['mod/folder/view.php',['id']],
  resource:['mod/resource/view.php',['id']],forum:['mod/forum/view.php',['id']],
  discussion:['mod/forum/discuss.php',['d','page']],quiz:['mod/quiz/view.php',['id']],
  calendar:['calendar/view.php',['course','time']]
});
const FUNCTIONS = Object.freeze({
  core_webservice_get_site_info:[],core_enrol_get_users_courses:['userid','returnusercount'],
  core_course_get_contents:['courseid','options'],core_course_get_updates_since:['courseid','since','filter'],
  core_calendar_get_calendar_events:['events','options'],
  mod_assign_get_assignments:['courseids','capabilities','includenotenrolledcourses'],
  mod_forum_get_forums_by_courses:['courseids'],
  mod_forum_get_forum_discussions:['forumid','sortorder','page','perpage','groupid'],
  mod_forum_get_discussion_posts:['discussionid','sortby','sortdirection'],
  core_course_get_enrolled_courses_by_timeline_classification:['classification','limit','offset','sort','customfieldname','customfieldvalue'],
  core_courseformat_get_state:['courseid']
});
const SECRET_KEY=/^(?:sesskey|wstoken|.*token|cookie|authorization|password|api[_-]?key|secret|signature|sig|x-amz-.+|x-goog-.+)$/i;
const REDIRECTS = new Set([301,302,303,307,308]);
const ownObject = value => value !== null && typeof value === 'object' && !Array.isArray(value) && Object.getPrototypeOf(value) === Object.prototype;
class Failure extends Error {
  constructor(outcome,code) {super(code);this.outcome=outcome;this.code=code;}
}
const fail=(outcome,code)=>{throw new Failure(outcome,code);};
// Match the conservative address policy consumed by G3 files.mjs.
function publicAddress(address) {
  if (typeof address!=='string') return false;
  const ip=address.replace(/^\[|\]$/g,'').toLowerCase(), version=isIP(ip);
  if (version===4) {
    const [a,b]=ip.split('.').map(Number);
    return !(a===0 || a===10 || a===127 || a>=224 || (a===169&&b===254) || (a===172&&b>=16&&b<=31) || (a===192&&(b===168||b===0)) || (a===100&&b>=64&&b<=127) || (a===198&&(b===18||b===19)));
  }
  return version===6 && /^[23][0-9a-f]{3}:/.test(ip) && !ip.startsWith('2002:') && !ip.startsWith('2001:0:') && !ip.startsWith('2001:db8:');
}
// Native connection uses a validated address without another DNS resolution.
// The URL hostname remains intact for Host, TLS SNI and certificate validation.
function pinnedAssetFetch(value,options,requestImpl) {
  return new Promise((resolve,reject)=>{
    const url=new URL(value), address=options.resolved_addresses[0];
    const pinnedLookup=(_host,opts,callback)=>{
      const entry={address,family:isIP(address)};
      if (opts?.all) callback(null,[entry]);else callback(null,address,entry.family);
    };
    const request=(requestImpl??(url.protocol==='https:'?httpsRequest:httpRequest))(url,{
      method:'GET',headers:options.headers,signal:options.signal,agent:false,lookup:pinnedLookup
    },response=>{
      const remote=response.socket.remoteAddress?.replace(/^::ffff:/,'');
      if (!options.resolved_addresses.includes(remote)) {
        response.destroy();request.destroy();reject(new Failure('denied','asset_address_mismatch'));return;
      }
      const headers=new Headers();
      for (const [key,value] of Object.entries(response.headers)) {
        for (const item of Array.isArray(value)?value:[value]) if(item!==undefined) headers.append(key,item);
      }
      resolve({status:response.statusCode,headers,body:response,remote_address:remote});
    });
    request.on('error',reject);request.end();
  });
}
function assetFilename(headers,url) {
  const disposition=headers.get('content-disposition')??'';
  const extended=/filename\*\s*=\s*UTF-8''([^;\s]+)/i.exec(disposition);
  const plain=/filename\s*=\s*(?:"([^"]*)"|([^;\s]+))/i.exec(disposition);
  let name;
  try {name=extended?decodeURIComponent(extended[1]):plain?(plain[1]??plain[2]):decodeURIComponent(url.pathname.split('/').at(-1));} catch {return null;}
  if (!name || name.length>240 || name==='.' || name==='..' || /[\\/\x00-\x1f\x7f]/.test(name)) return null;
  try {if (/[\\/\x00-\x1f\x7f]/.test(decodeURIComponent(name))) return null;} catch {return null;}
  return name;
}
function errorOutcome(payload) {
  if (!ownObject(payload)) return null;
  const error=ownObject(payload.exception)?payload.exception:payload;
  if (!(payload.error === true || payload.exception || payload.errorcode)) return null;
  const code=String(error.errorcode ?? error.code ?? '');
  if (/invalidsesskey|requirelogin|notloggedin|sessionerror|invalidtoken|invalidsession/i.test(code)) return ['login_required','session_invalid'];
  if (/permission|access|denied|forbidden|requirecapability/i.test(code)) return ['denied','permission_denied'];
  if (code==='servicenotavailable') return ['unavailable','servicenotavailable'];
  return ['unavailable','remote_error'];
}
function loginPage(text) {
  return /\bid\s*=\s*["']page-login-index["']/i.test(text) || /<input\b[^>]*\btype\s*=\s*["']password["']/i.test(text) || /<form\b[^>]*\baction\s*=\s*["'][^"']*(?:login\/index\.php|saml|oauth2\/authorize)/i.test(text);
}
function positiveUserid(value) {
  if (!['string','number'].includes(typeof value) || !/^\d+$/.test(String(value))) return null;
  const id=Number(value);return Number.isSafeInteger(id) && id>0?id:null;
}
/** Shared conservative identity rule for HTTP attributes and browser DOM.
 * M.cfg.userid and a profile link alone are not account proof.
 */
export function resolveUserid({bodyUserid=null,userids=[],profileHrefs=[]}) {
  if (bodyUserid!==null) return positiveUserid(bodyUserid);
  const ids=new Set(userids.map(positiveUserid));
  if (ids.size!==1 || ids.has(null)) return null;
  const userid=[...ids][0];const profiles=new Set();
  for (const href of profileHrefs) {
    let url;try {url=new URL(href,'https://identity.invalid/');} catch {continue;}
    if (!url.pathname.endsWith('/user/profile.php') || !url.searchParams.has('id')) continue;
    for (const id of url.searchParams.getAll('id')) profiles.add(positiveUserid(id));
  }
  if (profiles.size && (profiles.size!==1 || !profiles.has(userid))) return null;
  return userid;
}
function attributeText(value) {
  return value.replace(/&(?:amp|quot|apos|lt|gt);|&#(?:x[0-9a-f]+|\d+);/gi,entity=>{
    if (entity[1]==='#') {
      const code=entity[2].toLowerCase()==='x'?parseInt(entity.slice(3,-1),16):Number(entity.slice(2,-1));
      return code>0 && code<=0x10ffff?String.fromCodePoint(code):'\ufffd';
    }
    return {'&amp;':'&','&quot;':'"','&apos;':"'",'&lt;':'<','&gt;':'>'}[entity.toLowerCase()];
  });
}
function htmlUserid(text) {
  // Scan only start-tag attributes, not comments or script/text contents. This
  // is an identity attribute reader, not a nested content/rubric parser.
  const markup=text.replace(/<!--[\s\S]*?(?:-->|$)|<(script|style|textarea|title)\b[^>]*>[\s\S]*?(?:<\/\1\s*>|$)/gi,'');
  let bodyUserid=null;const userids=[];const profileHrefs=[];
  for (const tag of markup.matchAll(/<([a-z][\w:-]*)\b((?:"[^"]*"|'[^']*'|[^'">])*)>/gi)) {
    const attrs=new Map();
    for (const attr of tag[2].matchAll(/([^\s=\/'"<>`]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) {
      const name=attr[1].toLowerCase();if(!attrs.has(name))attrs.set(name,attributeText(attr[2]??attr[3]??attr[4]??''));
    }
    if (attrs.has('data-userid')) {
      const value=attrs.get('data-userid');userids.push(value);
      if (tag[1].toLowerCase()==='body') bodyUserid=value;
    }
    if (tag[1].toLowerCase()==='a' && attrs.has('href')) profileHrefs.push(attrs.get('href'));
  }
  return resolveUserid({bodyUserid,userids,profileHrefs});
}
function identityOf(data, text) {return ownObject(data) && Object.hasOwn(data,'userid') ? positiveUserid(data.userid) : text!==null?htmlUserid(text):null;}
function checkIdentity(identity,state,required=false) {
  const userid=positiveUserid(identity);
  if (userid===null) {if(required)fail('unavailable','identity_unresolved');return;}
  if (userid!==state.userid) fail('denied','account_mismatch');
}
function clean(value,secrets) {
  if (typeof value === 'string') {
    for (const secret of secrets) if (secret) value=value.split(secret).join('[redacted]');
    return value.replace(/([?&](?:sesskey|wstoken|token|access_token|refresh_token|signature|sig)=)[^\s"'<>&#]*/gi,'$1[redacted]');
  }
  if (Array.isArray(value)) return value.map(item=>clean(item,secrets));
  if (ownObject(value)) return Object.fromEntries(Object.entries(value).map(([key,item])=>[key,SECRET_KEY.test(key)?'[redacted]':clean(item,secrets)]));
  return value;
}
function safeArgs(args,allowed) {
  if (!ownObject(args) || Object.keys(args).some(key=>!allowed.includes(key))) return false;
  let count=0;
  function scan(value,depth=0) {
    if (++count>2000 || depth>8) return false;
    if (typeof value==='number') return Number.isSafeInteger(value);
    if (typeof value==='boolean' || value===null) return true;
    if (typeof value==='string') return value.length<=1000 && !/[\x00-\x1f]/.test(value);
    if (Array.isArray(value)) return value.every(item=>scan(item,depth+1));
    return ownObject(value) && Object.entries(value).every(([key,item])=>!SECRET_KEY.test(key) && !['url','host','baseUrl','authStateRef','headers'].includes(key) && scan(item,depth+1));
  }
  return scan(args);
}
async function loadState(ref,site,{now=Date.now,maxAgeMs=Infinity,expectedUserid}={}) {
  let file;
  try {
    if (typeof ref !== 'string' || !ref) fail('login_required','auth_unavailable');
    // Reject special files via this FD without blocking on a FIFO's writer.
    file=await open(ref,constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    const stat=await file.stat();
    if (!stat.isFile() || stat.size>1024*1024 || (stat.mode & 0o077)!==0 || stat.uid!==process.getuid?.()) fail('login_required','auth_unavailable');
    if (Number.isFinite(maxAgeMs) && (!Number.isFinite(stat.mtimeMs) || now()-stat.mtimeMs>maxAgeMs || now()<stat.mtimeMs-60000)) fail('login_required','session_expired');
    const state=JSON.parse(await file.readFile('utf8'));
    if (state.origin!==site.origin) fail('denied','auth_scope_mismatch');
    if (state.version!==1 || !Number.isSafeInteger(state.userid) || state.userid<=0 || typeof state.sesskey!=='string' || !state.sesskey || !Array.isArray(state.cookies)) fail('login_required','auth_unavailable');
    if (expectedUserid!==undefined && state.userid!==expectedUserid) fail('denied','account_mismatch');
    if (state.wstoken!==undefined && (typeof state.wstoken!=='string' || !state.wstoken)) fail('login_required','auth_unavailable');
    return state;
  } catch(error) {
    if (error instanceof Failure) throw error;
    fail('login_required','auth_unavailable');
  } finally {await file?.close();}
}
function retryDelay(value,now) {
  if (!value) return 1000;
  if (/^\d+$/.test(value.trim())) return Number(value)*1000;
  const date=Date.parse(value);
  return Number.isFinite(date)?Math.max(0,date-now):1000;
}
function appendForm(form,key,value) {
  if (Array.isArray(value) || ownObject(value)) for(const [index,item] of Object.entries(value)) appendForm(form,`${key}[${index}]`,item);
  else if(value!==null) form.append(key,String(value));
}

/** All policy and auth references are trusted host configuration, never model JSON.
 * timeoutMs may only shorten the 30s limit; now/sleep are deterministic test seams.
 * ajax(calls) returns one independently classified GatewayResult per input item.
 */
export function createTransport({authStateRef,baseUrl,policy={},fetchImpl=globalThis.fetch}) {
  const requestId=policy.requestId ?? randomUUID();
  let site,configurationError;
  try {site=siteURL(baseUrl);} catch {configurationError=new Failure('unavailable','site_unavailable');}
  const now=policy.now ?? Date.now;
  const timeoutMs=Math.min(30000,Number.isFinite(policy.timeoutMs) && policy.timeoutMs>0 ? policy.timeoutMs:30000);
  let sessionPromise;
  function envelope(outcome,data=null,code=null,secrets=[]) {
    return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id:requestId,outcome,data:clean(data,secrets),coverage_gaps:[],evidence:[],error:code?{code,message:{login_required:'Moodle login required',denied:'Moodle access denied',unavailable:'Moodle surface unavailable'}[outcome]}:null});
  }
  const errorResult = error => envelope(error instanceof Failure?error.outcome:'unavailable',null,error instanceof Failure?error.code:'transport_unavailable');
  async function session() {
    if (configurationError) throw configurationError;
    sessionPromise ??= loadState(authStateRef,site,{now,maxAgeMs:policy.authMaxAgeMs,expectedUserid:policy.expectedUserid}).then(state=>({state,jar:new CookieJar({baseUrl,cookies:state.cookies,now})}));
    const current=await sessionPromise;
    if (!current.jar.activeCookies().some(cookie=>/^MoodleSession[A-Za-z0-9_-]*$/.test(cookie.name))) fail('login_required','session_expired');
    return current;
  }
  const root=()=>site.href.endsWith('/')?site.href:`${site.href}/`;
  function routeURL(route,args) {
    if (!Object.hasOwn(ROUTES,route) || (policy.routes && !policy.routes.includes(route))) fail('denied','route_not_allowed');
    const [path,keys]=ROUTES[route];
    if (!safeArgs(args,keys) || keys.some(key=>Object.hasOwn(args,key) && (!Number.isSafeInteger(args[key]) || args[key]<(key==='page'?0:1))) || (['id','d'].some(key=>keys.includes(key) && !Object.hasOwn(args,key)))) fail('denied','invalid_route_args');
    const url=new URL(path,root());for(const [key,value] of Object.entries(args)) url.searchParams.set(key,String(value));return url;
  }
  function validateCall(name,args,kind) {
    if (!Object.hasOwn(FUNCTIONS,name) || (policy[`${kind}Functions`] && !policy[`${kind}Functions`].includes(name))) fail('denied','function_not_allowed');
    if (!safeArgs(args,FUNCTIONS[name])) fail('denied','invalid_function_args');
  }
  async function exchange(initialURL,options,current) {
    const {state,jar}=current;
    const controller=new AbortController();const deadline=now()+timeoutMs;
    let timer;
    const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>{controller.abort();reject(new Failure('unavailable','request_timeout'));},timeoutMs);});
    const bounded=work=>Promise.race([Promise.resolve().then(work),timeout]);
    const wait=async ms=>{
      if (!Number.isFinite(ms) || ms>=deadline-now()) fail('unavailable','retry_budget_exceeded');
      await bounded(()=>policy.sleep?policy.sleep(ms):new Promise(resolve=>setTimeout(resolve,ms)));
    };
    let url=initialURL;let method=options.method ?? 'GET';let body=options.body;let headers={...options.headers};let redirects=0;let retries=0;
    try {
      for (;;) {
        const requestHeaders={Accept:'application/json, text/html',...headers};
        // Never trust a prior hop's Cookie/Authorization header.
        delete requestHeaders.Cookie;delete requestHeaders.Authorization;
        const cookie=jar.header(url.href);if(cookie) requestHeaders.Cookie=cookie;
        let response;
        try {response=await bounded(()=>fetchImpl(url.href,{method,body,headers:requestHeaders,redirect:'manual',credentials:'omit',signal:controller.signal}));}
        catch(error) {
          if (controller.signal.aborted || error instanceof Failure) throw error;
          if (retries++>=2) fail('unavailable','network_failure');
          continue;
        }
        jar.absorb(url.href,response.headers);
        if (REDIRECTS.has(response.status)) {
          const location=response.headers.get('location');
          if (!location) fail('unavailable','redirect_missing');
          if (redirects++>=5) fail('unavailable','redirect_limit');
          let next;try {next=new URL(location,url);} catch {fail('unavailable','redirect_invalid');}
          if (!['https:','http:'].includes(next.protocol) || next.username || next.password) fail('unavailable','redirect_invalid');
          if (/\/(?:login(?:\/|$)|saml|oauth2\/authorize|authorize(?:\/|$)|sso(?:\/|$))/i.test(next.pathname)) fail('login_required','login_redirect');
          // External fetch/handoff is a separate adapter; no SSO/REST POST follows it.
          if (next.origin!==site.origin) fail('unavailable','external_handoff');
          if (next.hash || [...next.searchParams.keys()].some(key=>SECRET_KEY.test(key))) fail('unavailable','redirect_invalid');
          if (response.status===303 && method!=='HEAD' || [301,302].includes(response.status) && method==='POST') {method='GET';body=undefined;headers={};}
          url=next;continue;
        }
        if (response.status===401) fail('login_required','http_unauthorized');
        if (response.status===403) fail('denied','http_forbidden');
        if (response.status===429) {
          if (retries++>=2) fail('unavailable','rate_limited');
          await wait(retryDelay(response.headers.get('retry-after'),now()));continue;
        }
        let text;
        try {text=await bounded(()=>response.text());} catch(error) {
          if(controller.signal.aborted || error instanceof Failure) throw error;
          if(retries++>=2) fail('unavailable','network_failure');continue;
        }
        let data=null;let isJSON=false;
        try {data=JSON.parse(text);isJSON=true;} catch {}
        if (!isJSON && loginPage(text)) fail('login_required','login_page');
        const classified=errorOutcome(data);if(classified) fail(...classified);
        // Explicit per-item authentication/permission failures are terminal even
        // if a provider sets a 5xx batch status. Leave classification to ajax().
        const terminalBatch = options.batch && Array.isArray(data) && data.some(item => {
          const classified=errorOutcome(item);
          return classified && ['login_required','denied'].includes(classified[0]);
        });
        if (response.status>=500 && response.status<=599 && !terminalBatch) {
          if(retries++>=2) fail('unavailable','server_failure');continue;
        }
        if((response.status<200 || response.status>=300) && !terminalBatch) fail('unavailable','http_failure');
        return {data,text,isJSON,mime:response.headers.get('content-type') ?? 'application/octet-stream',state,jar};
      }
    } finally {clearTimeout(timer);controller.abort();}
  }
  function secrets(current) {return [current.state.sesskey,current.state.wstoken,...current.jar.redactionValues()];}
  /** Host-only DNS port: public IP[], not DNS records or a model tool.
   * policy.resolveHost, assetRequestImpl and fetchImpl are trusted test seams.
   */
  async function resolveHost(host) {
    if (typeof host!=='string' || /[\s/\\@%]/.test(host)) fail('denied','asset_host_invalid');
    host=host.replace(/^\[|\]$/g,'').toLowerCase();
    if (host==='localhost' || host.endsWith('.localhost') || host.endsWith('.local') || (!host.includes('.')&&!isIP(host))) fail('denied','asset_host_invalid');
    const addresses=isIP(host)?[host]:policy.resolveHost?await policy.resolveHost(host):(await lookup(host,{all:true,verbatim:true})).sort((a,b)=>a.family-b.family).map(item=>item.address);
    if (!Array.isArray(addresses) || !addresses.length || !addresses.every(publicAddress)) fail('denied','asset_private_address');
    return [...new Set(addresses)];
  }
  function assetURL(value) {
    let url;try {url=new URL(value);} catch {fail('denied','asset_url_invalid');}
    url.hash=''; // Fragments never form part of the request target or evidence.
    if (url.origin!==site.origin) fail('denied','external_handoff');
    if (url.username || url.password || (url.port&&!['80','443'].includes(url.port)) || credentialFreeUrl(url.href)!==url.href || [...url.searchParams.keys()].some(key=>SECRET_KEY.test(key))) fail('denied','asset_url_invalid');
    const prefix=new URL(root()).pathname;
    const path=url.pathname.slice(prefix.length);
    if (!url.pathname.startsWith(prefix) || !/^(?:pluginfile|tokenpluginfile|draftfile)\.php(?:\/|$)/.test(path)) fail('denied','asset_route_not_allowed');
    return url;
  }
  function assetRedirectURL(value) {
    // The initial URL is always a validated Moodle file route. Only this port
    // may follow a CDN redirect; normal page/AJAX/REST redirects stay unchanged.
    value.hash='';
    if (value.origin===site.origin) return assetURL(value.href);
    if (value.protocol!=='https:') fail('denied','asset_redirect_https_required');
    if (value.username || value.password || (value.port && value.port!=='443')) fail('denied','asset_url_invalid');
    const hosts=policy.assetRedirectHosts??['*.cloudfront.net'];
    if (!Array.isArray(hosts) || hosts.some(host=>typeof host!=='string' || !/^(?:\*\.)?[a-z0-9]+(?:[.-][a-z0-9]+)*\.[a-z0-9]+$/i.test(host))) fail('denied','invalid_asset_policy');
    const hostname=value.hostname.toLowerCase();
    if (!hosts.some(host=>{
      host=host.toLowerCase();
      // Require a dot boundary and at least one subdomain label: never accept
      // cloudfront.net itself or cloudfront.net.evil.test/evilcloudfront.net.
      return host.startsWith('*.')?hostname.endsWith(host.slice(1)) && hostname.length>host.length-1:hostname===host;
    })) fail('denied','asset_redirect_host_not_allowed');
    return value;
  }
  async function readAsset(args,resourceURL=null) {
    let controller,timer,response,iterator;
    try {
      if(configurationError) throw configurationError;
      if (!ownObject(args) || Object.keys(args).some(key=>!['url','asset_ref','redirect','credential_scope','resolved_addresses','freshness'].includes(key)) ||
          (args.url!==undefined&&args.asset_ref!==undefined) ||
          (args.redirect!==undefined&&args.redirect!=='manual') ||
          (args.credential_scope!==undefined&&args.credential_scope!=='origin') ||
          (args.freshness!==undefined&&args.freshness!=='refresh') ||
          (!resourceURL&&policy.routes&&!policy.routes.includes('asset'))) fail('denied','invalid_asset_args');
      // resourceURL comes only from routeURL('resource', validated cmid).
      // Public asset arguments still require the pluginfile allowlist.
      let url=resourceURL??assetURL(args.url??args.asset_ref?.url);
      const sourceURL=url.href;
      let credentialless=false;
      const limit=policy.maxFileBytes??100*1024**2;
      if (!Number.isSafeInteger(limit)||limit<=0) fail('denied','invalid_asset_policy');
      controller=new AbortController();
      const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>{controller.abort();reject(new Failure('unavailable','request_timeout'));},timeoutMs);});
      const bounded=work=>Promise.race([Promise.resolve().then(work),timeout]);
      const current=await bounded(session);
      async function cancelBody() {
        try {await iterator?.return?.();} catch {}
        iterator=null;
        try {await response?.body?.cancel?.();} catch {}
        response?.body?.destroy?.();
      }
      for(let hop=0;hop<=5;hop++) {
        const addresses=await bounded(()=>resolveHost(url.hostname));
        // G3's address hint binds the initial source only. Every later hop is
        // resolved and pinned independently, including a return to Moodle.
        if (hop===0 && args.resolved_addresses!==undefined && (!Array.isArray(args.resolved_addresses) || !args.resolved_addresses.length || !args.resolved_addresses.every(ip=>addresses.includes(ip)))) fail('denied','asset_address_mismatch');
        const headers={Accept:'*/*'}, cookie=credentialless?'':current.jar.header(url.href);
        if(cookie)headers.Cookie=cookie;
        const fetchAsset=policy.assetRequestImpl || fetchImpl===globalThis.fetch?
          (url,options)=>pinnedAssetFetch(url,options,policy.assetRequestImpl):fetchImpl;
        response=await bounded(()=>fetchAsset(url.href,{
          method:'GET',headers,redirect:'manual',credentials:'omit',signal:controller.signal,
          resolved_addresses:hop===0?(args.resolved_addresses??addresses):addresses
        }));
        if (response.remote_address&&!addresses.includes(response.remote_address)) fail('denied','asset_address_mismatch');
        if (response.url && response.url!==url.href) fail('denied','asset_automatic_redirect');
        if (!credentialless) current.jar.absorb(url.href,response.headers);
        // Only public metadata crosses the local binary port, never Set-Cookie.
        const metadata=Object.fromEntries(['content-type','content-length','content-disposition'].flatMap(key=>{
          const value=response.headers.get(key);return value===null?[]:[[key,value]];
        }));
        const success=data=>({...envelope('ok'),data}); // local bytes cannot enter JSONL/clean().
        if(REDIRECTS.has(response.status)) {
          const location=response.headers.get('location');
          if(!location) fail('unavailable','redirect_missing');
          let next;try {next=new URL(location,url);} catch {fail('denied','redirect_invalid');}
          if (credentialless && next.protocol!=='https:') fail('denied','asset_redirect_https_required');
          if(/\/(?:login(?:\/|$)|saml|oauth2\/authorize|sso(?:\/|$))/i.test(next.pathname)) fail('login_required','login_redirect');
          next=assetRedirectURL(next);
          await bounded(()=>resolveHost(next.hostname));
          await bounded(cancelBody);response=null;
          if(hop===5)fail(credentialless || next.origin!==site.origin?'denied':'unavailable','redirect_limit');
          if (next.origin!==site.origin) credentialless=true;
          // Even for G3's manual binary port, consume the entire bounded chain
          // here so a signed Location never leaves transport and hop budgets
          // cannot reset across calls. Each underlying HTTP request is manual.
          url=next;continue;
        }
        if(response.status===401)fail('login_required','http_unauthorized');
        if(response.status===403)fail('denied',url.origin!==site.origin?'signed_url_rejected':'http_forbidden');
        if(response.status!==200)fail('unavailable','asset_http_failure');
        const declared=metadata['content-length'];
        if(declared!==undefined&&(!/^\d+$/.test(declared)||!Number.isSafeInteger(Number(declared))))fail('unavailable','asset_length_invalid');
        if(declared!==undefined&&Number(declared)>limit)fail('unavailable','asset_size_limit');
        if(!response.body?.[Symbol.asyncIterator])fail('unavailable','asset_body_unavailable');
        iterator=response.body[Symbol.asyncIterator]();
        let length=0;const chunks=[];
        for(;;) {
          const {value,done}=await bounded(()=>iterator.next());if(done)break;
          if(!(value instanceof Uint8Array))fail('unavailable','asset_body_invalid');
          length+=value.byteLength;if(length>limit)fail('unavailable','asset_size_limit');
          chunks.push(Buffer.from(value));
        }
        iterator=null;
        const bytes=Buffer.concat(chunks,length);
        const mime=(metadata['content-type']??'application/octet-stream').split(';')[0].trim().toLowerCase();
        if(loginPage(bytes.subarray(0,65536).toString('utf8')))fail('login_required','login_page');
        if(declared!==undefined&&Number(declared)!==length)fail('unavailable','asset_length_mismatch');
        const finalURL=new URL(credentialFreeUrl(url.href));
        if (url.origin!==site.origin) finalURL.search='';
        // url identifies G3's requested source; final_url is public metadata.
        // A redirected connection's IP does not describe that source URL; its
        // DNS/socket validation has already been enforced at every hop above.
        return success({status:200,headers:metadata,body:bytes,bytes,mime,length,url:args.redirect==='manual'?sourceURL:finalURL.href,source_url:sourceURL,final_url:finalURL.href,filename:assetFilename(response.headers,url),remote_address:args.redirect==='manual'&&hop>0?null:response.remote_address??null});
      }
    } catch(error) {return errorResult(error);}
    finally {
      clearTimeout(timer);controller?.abort();
      // Cancel without waiting for a provider that ignores AbortSignal.
      void iterator?.return?.().catch(()=>{});
      try {void response?.body?.cancel?.().catch(()=>{});} catch {}
      response?.body?.destroy?.();
    }
  }
  async function read(route,args={}) {
    if(route==='asset') return readAsset(args);
    try {
      if(configurationError) throw configurationError;
      if(route==='resource') {
        const value=await readAsset({},routeURL(route,args));
        if(value.outcome!=='ok'||value.data.mime!=='text/html')return value;
        const current=await session(),text=value.data.bytes.toString('utf8');
        checkIdentity(htmlUserid(text),current.state);
        return envelope('ok',{html:text,mime:'text/html'},null,secrets(current));
      }
      const url=routeURL(route,args);const current=await session();const reply=await exchange(url,{},current);
      const identity=identityOf(reply.data,reply.isJSON?null:reply.text);checkIdentity(identity,current.state,route==='identity');
      const data=route==='identity'?{userid:Number(identity)}:reply.isJSON?reply.data:{html:reply.text,mime:reply.mime,...(identity!==null?{userid:Number(identity)}:{})};
      return envelope('ok',data,null,secrets(current));
    } catch(error) {return errorResult(error);}
  }
  async function ajax(calls) {
    if(!Array.isArray(calls) || calls.length===0 || calls.length>100) return [errorResult(new Failure('denied','invalid_batch'))];
    const results=new Array(calls.length);const pending=[];
    for(const [index,call] of calls.entries()) {
      try {
        if(!ownObject(call) || Object.keys(call).some(key=>!['methodname','args'].includes(key))) fail('denied','invalid_call');
        validateCall(call.methodname,call.args,'ajax');pending.push({index,call});
      } catch(error) {results[index]=errorResult(error);}
    }
    if(!pending.length) return results;
    try {
      const current=await session();
      for(const {call} of pending) if(call.methodname==='core_enrol_get_users_courses') checkIdentity(call.args.userid,current.state,true);
      const url=new URL('lib/ajax/service.php',root());url.searchParams.set('sesskey',current.state.sesskey);
      const payload=pending.map(({call},index)=>({index,methodname:call.methodname,args:call.args}));
      const reply=await exchange(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),batch:true},current);
      if(!reply.isJSON || !Array.isArray(reply.data) || reply.data.length!==pending.length) fail('unavailable','invalid_ajax_response');
      for(const [position,{index,call}] of pending.entries()) {
        try {
          const item=reply.data[position];const classified=errorOutcome(item);if(classified) fail(...classified);
          if(!ownObject(item) || item.error!==false || !Object.hasOwn(item,'data')) fail('unavailable','invalid_ajax_item');
          checkIdentity(identityOf(item.data,null),current.state,call.methodname==='core_webservice_get_site_info');
          results[index]=envelope('ok',item.data,null,secrets(current));
        } catch(error) {results[index]=errorResult(error);}
      }
    } catch(error) {for(const {index} of pending) results[index]=errorResult(error);}
    return results;
  }
  async function rest(name,args={}) {
    try {
      validateCall(name,args,'rest');const current=await session();
      if(!current.state.wstoken) fail('unavailable','rest_not_configured');
      if(name==='core_enrol_get_users_courses') checkIdentity(args.userid,current.state,true);
      const form=new URLSearchParams({wstoken:current.state.wstoken,wsfunction:name,moodlewsrestformat:'json'});
      for(const [key,value] of Object.entries(args)) appendForm(form,key,value);
      const reply=await exchange(new URL('webservice/rest/server.php',root()),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:form.toString()},current);
      if(!reply.isJSON) fail('unavailable','invalid_rest_response');
      checkIdentity(identityOf(reply.data,null),current.state,name==='core_webservice_get_site_info');
      return envelope('ok',reply.data,null,secrets(current));
    } catch(error) {return errorResult(error);}
  }
  /** Fresh observations only; no capability cache or private HTML in output. */
  async function probe() {
    const identity=await read('identity');
    if (identity.outcome!=='ok') return identity;
    const capabilities=[];
    function record(transport,functionOrRoute,outcome) {
      capabilities.push(CapabilityRecord({site_ref:policy.siteRef??site.origin,account_ref:policy.accountRef??String(identity.data.userid),surface:'identity',transport,function_or_route:functionOrRoute,outcome,observed_at:new Date(now()).toISOString(),parser_version:'identity/2',evidence_ref:null}));
    }
    record('http',new URL(root()).pathname,'supported');
    const [info]=await ajax([{methodname:'core_webservice_get_site_info',args:{}}]);
    if (info.outcome==='login_required' || info.error?.code==='account_mismatch') return info;
    const outcome=info.outcome==='ok'?'supported':info.error?.code==='servicenotavailable'?'unsupported':info.outcome==='denied'?'denied':'transient';
    record('ajax','core_webservice_get_site_info',outcome);
    return envelope('ok',{userid:identity.data.userid,capabilities});
  }
  return Object.freeze({read,ajax,rest,probe,resolveHost});
}
