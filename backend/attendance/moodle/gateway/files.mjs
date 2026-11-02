/** G3 host-only storage/download port. Never expose bindPrivateStaging to models.
 * G1 wiring: resolveHost(host) -> IP[], read('asset', args) -> GatewayResult with
 * data={status,headers,body,url?,remote_address?}; body is bytes/async iterable.
 * Requests MUST use manual redirects and pin a validated resolved_addresses IP
 * for the actual connection (including DNS rebinding protection). G1 owns cookies
 * and must recompute their scope at each hop. This module does not perform I/O
 * to the network itself or invent another MaterialRef: EvidenceRef is G0/F0's
 * shared profile, consumed by the existing Python mapping at integration.
 */
import { open, lstat, realpath, unlink, link, readFile } from 'node:fs/promises';
import { resolve, join, extname } from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
import { isIP } from 'node:net';
import { isDeepStrictEqual } from 'node:util';
import { EvidenceRef, ObjectRef } from './contracts.mjs';

const bindings = new WeakMap(), blobs = new Map();
const DEFAULT_FILE = 100 * 1024 ** 2, DEFAULT_BUNDLE = 512 * 1024 ** 2;
const secretKey = /^(sesskey|wstoken|token|access_token|refresh_token|authorization|cookie|password|api_key|key|signature|sig|expires|key-pair-id|policy|x-amz-.+|x-goog-.+)$/i;
function unsafeIdentity(ref) {
  return Object.values(ref).some(value=>typeof value==='string'&&/^https?:\/\//i.test(value)&&credentialFreeUrl(value)!==new URL(value).href);
}
export function credentialFreeUrl(value) {
  try {
    const url = new URL(value); if (!['https:','http:'].includes(url.protocol)) return null;
    url.username=''; url.password=''; url.hash='';
    for (const key of [...url.searchParams.keys()]) if (secretKey.test(key)) url.searchParams.delete(key);
    return url.href;
  } catch { return null; }
}
export async function bindPrivateStaging(root) {
  const path = resolve(root), info = await lstat(path);
  if (!info.isDirectory() || info.isSymbolicLink() || (info.mode & 0o077) !== 0 || (process.getuid && info.uid !== process.getuid())) throw new TypeError('staging must be a private host-owned directory');
  if (await realpath(path) !== path) throw new TypeError('staging cannot traverse symlinks');
  const capability = Object.freeze({});
  bindings.set(capability,{root:path,dev:info.dev,ino:info.ino,id:randomUUID(),used:0});
  return capability;
}
async function binding(staging) {
  const bound = bindings.get(staging);
  if (!bound) throw new TypeError('host-bound staging capability required');
  const info = await lstat(bound.root);
  if (!info.isDirectory() || info.isSymbolicLink() || info.dev!==bound.dev || info.ino!==bound.ino || (info.mode&0o077)!==0 || await realpath(bound.root)!==bound.root) throw new TypeError('host-bound staging directory changed');
  return bound;
}
function positiveLimit(value, fallback) {
  if (value === undefined) return fallback;
  if (!Number.isSafeInteger(value) || value <= 0) throw new TypeError('limits must be positive safe integers');
  return value;
}
function sizeLimits(limits) { return {file:positiveLimit(limits.maxFileBytes,DEFAULT_FILE), bundle:positiveLimit(limits.maxBundleBytes,DEFAULT_BUNDLE),idle:positiveLimit(limits.idleTimeoutMs,30000)}; }
function safeName(name) {
  if (typeof name !== 'string' || !name.trim() || name.length>240 || /[\\/\x00-\x1f\x7f]/.test(name) || name==='.' || name==='..') return false;
  try { const decoded=decodeURIComponent(name); return !/[\\/\x00-\x1f\x7f]/.test(decoded) && decoded!=='.' && decoded!=='..'; } catch { return false; }
}
function gap(asset, status, reason) {
  return {status,original_name:safeName(asset.original_name)?asset.original_name:null,source_ref:asset.source_ref,url:credentialFreeUrl(asset.url),reason};
}
class AssetFailure extends Error { constructor(status,message) { super(message); this.status=status; } }
const fail = (status,message) => { throw new AssetFailure(status,message); };
function stagedBasename(sha256, originalName) {
  const prefix = `${sha256}-${randomUUID()}-`, budget = 255-prefix.length;
  // Only the host's storage name changes; evidence/export retain the original.
  const safe = originalName.replace(/[^A-Za-z0-9_.-]/g,'_')
    .replace(/_+/g,'_').replace(/\.{2,}/g,'.').replace(/\.+$/,'') || '_';
  const extension = extname(safe);
  if (extension.length >= budget) fail('inaccessible','staged extension exceeds basename budget');
  const stem = safe.slice(0,safe.length-extension.length).slice(0,budget-extension.length)
    .replace(/\.+$/,'') || '_';
  return prefix+stem+extension;
}
function publicIP(address) {
  const ip = address.replace(/^\[|\]$/g,'').toLowerCase(), version=isIP(ip);
  if (version===4) {
    const [a,b]=ip.split('.').map(Number);
    return !(a===0 || a===10 || a===127 || a>=224 || (a===169&&b===254) || (a===172&&b>=16&&b<=31) || (a===192&&(b===168||b===0)) || (a===100&&b>=64&&b<=127) || (a===198&&(b===18||b===19)));
  }
  // Accept only global-unicast IPv6; mapped/compatible/ULA/link-local/loopback
  // and transition tunnels are refused, rather than bypassing IPv4 checks.
  return version===6 && /^[23][0-9a-f]{3}:/.test(ip) && !ip.startsWith('2002:') && !ip.startsWith('2001:0:') && !ip.startsWith('2001:db8:');
}
async function publicUrl(transport,value) {
  let url; try { url=new URL(value); } catch { fail('inaccessible','invalid asset URL'); }
  if (!['https:','http:'].includes(url.protocol) || url.username || url.password || (url.port && !['80','443'].includes(url.port))) fail('inaccessible','unsafe asset URL');
  const host=url.hostname.replace(/^\[|\]$/g,'').toLowerCase();
  if (host==='localhost' || host.endsWith('.localhost') || host.endsWith('.local') || !host.includes('.')&&!isIP(host)) fail('inaccessible','local destination refused');
  if (isIP(host)) { if (!publicIP(host)) fail('inaccessible','private destination refused'); return [host]; }
  if (typeof transport.resolveHost!=='function') fail('external_handoff','host DNS policy unavailable');
  const addresses=await transport.resolveHost(host);
  if (!Array.isArray(addresses) || !addresses.length || addresses.some(ip=>typeof ip!=='string'||!publicIP(ip))) fail('inaccessible','private or unresolved destination refused');
  return addresses;
}
const headersOf = input => Object.fromEntries(input?.entries ? input.entries() : Object.entries(input??{}).map(([k,v])=>[k.toLowerCase(),String(v)]));
function checkSignature(bytes,mime,name) {
  const head=bytes.subarray(0,512).toString('utf8').trimStart();
  const html=/^(?:<!doctype\s+html|<html|<head|<body|<form)/i.test(head);
  if (html) fail('parse_failed','HTML response is not an original file');
  const begins=prefix=>bytes.subarray(0,prefix.length).equals(Buffer.from(prefix));
  const zip=bytes.length>=4&&bytes[0]===0x50&&bytes[1]===0x4b&&[[3,4],[5,6],[7,8]].some(([a,b])=>bytes[2]===a&&bytes[3]===b);
  const checks={
    'application/pdf':()=>begins('%PDF-'),
    'image/png':()=>bytes.subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10])),
    'image/jpeg':()=>bytes[0]===255&&bytes[1]===216&&bytes[2]===255,
    'image/gif':()=>begins('GIF87a')||begins('GIF89a'),
    'image/webp':()=>begins('RIFF')&&bytes.subarray(8,12).toString()==='WEBP',
    'application/zip':()=>zip,
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document':()=>zip,
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':()=>zip,
    'application/vnd.openxmlformats-officedocument.presentationml.presentation':()=>zip,
    'application/msword':()=>bytes.subarray(0,8).equals(Buffer.from([208,207,17,224,161,177,26,225])),
  };
  const extensions={pdf:'application/pdf',png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',gif:'image/gif',webp:'image/webp',zip:'application/zip',docx:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',xlsx:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',pptx:'application/vnd.openxmlformats-officedocument.presentationml.presentation',doc:'application/msword'};
  const expected=extensions[name.split('.').at(-1).toLowerCase()];
  if (!bytes.length || !mime || mime==='text/html' || expected&&mime!==expected) fail('parse_failed','MIME or filename mismatch');
  if (checks[mime]) { if (!checks[mime]()) fail('parse_failed','file signature mismatch'); }
  else if (mime.startsWith('text/') || ['application/json','application/xml','image/svg+xml'].includes(mime)) {
    try { new TextDecoder('utf-8',{fatal:true}).decode(bytes); } catch { fail('parse_failed','invalid text signature'); }
    if (bytes.includes(0)) fail('parse_failed','binary response with text MIME');
    if (mime==='application/json') { try { JSON.parse(bytes.toString('utf8')); } catch { fail('parse_failed','invalid JSON signature'); } }
    if (mime==='image/svg+xml'&&!/<svg(?:\s|>)/i.test(head)) fail('parse_failed','invalid SVG signature');
  } else fail('parse_failed','unverified file signature for MIME');
}
async function nextWithTimeout(iterator,ms) {
  let timer;
  try { return await Promise.race([iterator.next(),new Promise((_,reject)=>{timer=setTimeout(()=>reject(new AssetFailure('inaccessible','download idle timeout')),ms);})]); }
  finally { clearTimeout(timer); }
}
async function* chunks(body) {
  if (Buffer.isBuffer(body)||body instanceof Uint8Array) { yield Buffer.from(body); return; }
  if (body?.[Symbol.asyncIterator]) { yield* body; return; }
  fail('parse_failed','download body unavailable');
}
function reference(asset,bound,file,bytes,mime,kind,fetchedAt,locators=[]) {
  const sha256=createHash('sha256').update(bytes).digest('hex');
  const blob_ref=`staging:${bound.id}/${file}`;
  const evidence=EvidenceRef({source_ref:asset.source_ref,revision:sha256,sha256,mime,original_name:asset.original_name??null,blob_ref,fetched_at:fetchedAt,locators,kind,cmid:asset.cmid??null,module_instance_id:asset.module_instance_id??null,url:credentialFreeUrl(asset.url),parser_version:kind==='web_snapshot'?'g3/parse5-v1':null});
  blobs.set(blob_ref,{path:join(bound.root,file),bound,evidence:structuredClone(evidence)}); return evidence;
}
async function persist(body,asset,mime,staging,limits,{kind='original',fetchedAt=new Date().toISOString(),length=null,locators=[]}={}) {
  const bound=await binding(staging), cap=sizeLimits(limits);
  if (length!==null && (!Number.isSafeInteger(length)||length<0)) fail('parse_failed','invalid Content-Length');
  if (length!==null && (length>cap.file || bound.used+length>cap.bundle)) fail('budget_exceeded','declared length exceeds budget');
  const temp=`.partial-${randomUUID()}`, path=join(bound.root,temp);
  let handle, reserved=0, committed=false, finalPath;
  const collected=[], iterator=chunks(body)[Symbol.asyncIterator]();
  try {
    handle=await open(path,'wx',0o600);
    for (;;) {
      const {value,done}=await nextWithTimeout(iterator,cap.idle); if (done) break;
      if (!(value instanceof Uint8Array)) fail('parse_failed','non-byte download chunk');
      const chunk=Buffer.from(value);
      if (reserved+chunk.length>cap.file || bound.used+chunk.length>cap.bundle) fail('budget_exceeded','actual length exceeds budget');
      bound.used+=chunk.length; reserved+=chunk.length;
      await handle.writeFile(chunk); collected.push(chunk);
    }
    if (length!==null && reserved!==length) fail('parse_failed','Content-Length mismatch');
    const bytes=Buffer.concat(collected);
    if (kind==='original') checkSignature(bytes,mime,asset.original_name);
    const sha256=createHash('sha256').update(bytes).digest('hex');
    const file=kind==='web_snapshot'?`${sha256}-${randomUUID()}.html`:stagedBasename(sha256,asset.original_name);
    await handle.close(); handle=null;
    await binding(staging); finalPath=join(bound.root,file);
    // Exclusive hard link avoids rename's overwrite behavior, even for same name.
    await link(path,finalPath); await unlink(path);
    const evidence=reference(asset,bound,file,bytes,mime,kind,fetchedAt,locators);
    committed=true; return evidence;
  } finally {
    if (handle) await handle.close();
    await unlink(path).catch(e=>{if(e.code!=='ENOENT')throw e;});
    if (!committed) { bound.used-=reserved; if(finalPath)await unlink(finalPath).catch(()=>{}); void iterator.return?.().catch(()=>{}); }
  }
}
export function resolveStagedEvidence(evidence) {
  EvidenceRef(evidence);
  const record=blobs.get(evidence.blob_ref); if (!record) throw new TypeError('unknown host staging ref');
  if(!isDeepStrictEqual(record.evidence,evidence))throw new TypeError('staging evidence metadata mismatch');
  return record.path;
}
export async function readStagedEvidence(evidence) {
  const path=resolveStagedEvidence(evidence), record=blobs.get(evidence.blob_ref), info=await lstat(path);
  if (!info.isFile() || info.isSymbolicLink() || (info.mode&0o077)!==0 || await realpath(path)!==path) throw new TypeError('unsafe staging evidence');
  const rootInfo=await lstat(record.bound.root);
  if(rootInfo.dev!==record.bound.dev || rootInfo.ino!==record.bound.ino)throw new TypeError('staging directory changed');
  const bytes=await readFile(path);
  if (createHash('sha256').update(bytes).digest('hex')!==evidence.sha256) throw new TypeError('staging hash mismatch');
  return bytes;
}
export async function storeWebSnapshot(staging,source,html,limits={}) {
  await binding(staging); ObjectRef(source.source_ref);
  if(unsafeIdentity(source.source_ref))return gap({...source,source_ref:null},'inaccessible','credential-bearing source identity refused');
  try { return await persist(Buffer.from(html,'utf8'),{...source,original_name:null},'text/html',staging,limits,{kind:'web_snapshot',fetchedAt:source.fetched_at??new Date().toISOString(),locators:source.locators??[]}); }
  catch (error) { return gap(source,error.status??'inaccessible',error instanceof AssetFailure?error.message:'snapshot storage failed'); }
}
// Host-local bytes from the named resource transport, with the same signature,
// budget, private-storage and EvidenceRef checks as pluginfile downloads.
export async function storeOriginal(staging,asset,bytes,mime,limits={}) {
  await binding(staging);ObjectRef(asset.source_ref);sizeLimits(limits);
  if(unsafeIdentity(asset.source_ref)||!safeName(asset.original_name))return gap(asset,'inaccessible','unsafe original identity or filename');
  try {return await persist(bytes,asset,mime,staging,limits);}
  catch(error){return gap(asset,error.status??'inaccessible',error instanceof AssetFailure?error.message:'original storage failed');}
}
export async function fetchAsset(transport,assetRef,limits={},staging) {
  await binding(staging); ObjectRef(assetRef.source_ref); sizeLimits(limits);
  if(unsafeIdentity(assetRef.source_ref))return gap({...assetRef,source_ref:null},'inaccessible','credential-bearing source identity refused');
  if (!safeName(assetRef.original_name)) return gap(assetRef,'inaccessible','unsafe original filename');
  let url=assetRef.url;
  try {
    for (let hop=0;hop<=5;hop++) {
      const addresses=await publicUrl(transport,url);
      const result=await transport.read('asset',{asset_ref:{...assetRef,url},redirect:'manual',credential_scope:'origin',resolved_addresses:addresses,freshness:'refresh'});
      if(result.outcome!=='ok')return {...gap(assetRef,result.outcome==='unavailable'?'external_handoff':'inaccessible','asset transport unavailable or denied'),outcome:result.outcome,code:result.error?.code};
      const data=result.data??{}, headers=headersOf(data.headers);
      if(data.url && new URL(data.url).href!==new URL(url).href)fail('inaccessible','transport followed unvalidated redirect');
      if(data.remote_address && !addresses.includes(data.remote_address))fail('inaccessible','connected address disagrees with DNS policy');
      if([301,302,303,307,308].includes(data.status)) {
        if(hop===5||!headers.location)fail('inaccessible','redirect limit or missing location');
        url=new URL(headers.location,url).href; continue;
      }
      if(data.status!==200)fail('inaccessible','asset HTTP access failed');
      const mime=headers['content-type']?.split(';')[0].trim().toLowerCase()??'';
      const declared=headers['content-length'];
      if(declared!==undefined&&!/^\d+$/.test(declared))fail('parse_failed','invalid Content-Length');
      return await persist(data.body,{...assetRef,url},mime,staging,limits,{length:declared===undefined?null:Number(declared)});
    }
  } catch (error) { return gap(assetRef,error.status??'inaccessible',error instanceof AssetFailure?error.message:'asset download failed'); }
}
