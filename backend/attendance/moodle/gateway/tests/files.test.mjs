import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir, chmod, symlink } from 'node:fs/promises';
import { basename } from 'node:path';
import { asset, response, fakeTransport, privateDir, pdf, hash } from './assignment_fakes.mjs';
import { stagedNameCases } from './staged_name_cases.mjs';

const implementation = async () => {
  try { return await import('../files.mjs'); }
  catch (error) { if (error.code === 'ERR_MODULE_NOT_FOUND' && error.url?.endsWith('/files.mjs')) assert.fail('G3 fetchAsset implementation is missing'); throw error; }
};
async function setup(t, routes) {
  const api = await implementation();
  const root = await privateDir(t);
  return {...api, root, staging:await api.bindPrivateStaging(root), transport:fakeTransport(routes)};
}
for (const [index, {name, suffix, rejected, mime='application/pdf'}] of stagedNameCases.entries()) {
  test(`safe staged basename preserves original metadata: case ${index}`, async t => {
    const s = await setup(t, {'https://school.invalid/file/one':response(pdf,mime)});
    const result = await s.fetchAsset(s.transport,asset(name),{},s.staging);
    if (rejected) {
      assert.equal(result.status,'inaccessible');
      assert.deepEqual(await readdir(s.root),[]);
      return;
    }
    assert.equal(result.sha256,hash(pdf),JSON.stringify(result));
    assert.equal(result.original_name,name);
    const staged = basename(s.resolveStagedEvidence(result));
    const prefix = new RegExp(`^${hash(pdf)}-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}-`);
    assert.match(staged,prefix);
    assert.match(staged,/^[A-Za-z0-9][A-Za-z0-9_.-]{0,254}$/);
    assert.ok(!staged.includes('..'));
    assert.ok(!staged.includes('__'));
    assert.ok(!staged.endsWith('.'));
    if (suffix) assert.equal(staged.replace(prefix,''),suffix);
    else {
      assert.equal(staged.length,255);
      assert.ok(staged.endsWith(name.endsWith('.pdf')?'.pdf':'s'));
    }
    assert.deepEqual(await readFile(s.resolveStagedEvidence(result)),pdf);
  });
}
test('actual downloaded bytes produce G0 evidence and matching hash', async t => {
  const s = await setup(t);
  const result = await s.fetchAsset(s.transport,asset(),{},s.staging);
  assert.equal(result.sha256,hash(pdf)); assert.equal(result.kind,'original');
  const bytes = await readFile(s.resolveStagedEvidence(result)); assert.deepEqual(bytes,pdf);
  const { EvidenceRef } = await import('../contracts.mjs'); assert.deepEqual(EvidenceRef(result),result);
});
test('HTML masquerading as PDF is rejected without retained files', async t => {
  const s = await setup(t, {'https://school.invalid/file/one':response(Buffer.from('<html><form>Login</form></html>'))});
  const result = await s.fetchAsset(s.transport,asset(),{},s.staging);
  assert.equal(result.status,'parse_failed'); assert.deepEqual(await readdir(s.root),[]);
});
test('same names and URL replacements never overwrite prior bytes', async t => {
  const s = await setup(t);
  const a = await s.fetchAsset(s.transport,asset(),{},s.staging);
  const changed = Buffer.from('%PDF-1.4\n% replaced synthetic bytes\n%%EOF\n');
  s.transport = fakeTransport({'https://school.invalid/file/one':response(changed)});
  const b = await s.fetchAsset(s.transport,asset(),{},s.staging);
  assert.notEqual(a.blob_ref,b.blob_ref); assert.notEqual(a.sha256,b.sha256);
  assert.deepEqual(await readFile(s.resolveStagedEvidence(a)),pdf);
  assert.deepEqual(await readFile(s.resolveStagedEvidence(b)),changed);
});
for (const name of ['../bad.pdf','..\\bad.pdf','%2e%2e%2fbad.pdf','/bad.pdf','bad\u0000.pdf']) {
  test(`path traversal rejected: ${JSON.stringify(name)}`, async t => {
    const s = await setup(t); const result = await s.fetchAsset(s.transport,asset(name),{},s.staging);
    assert.equal(result.status,'inaccessible'); assert.deepEqual(await readdir(s.root),[]);
  });
}
test('host staging capability required; model path or lookalike rejected', async t => {
  const s = await setup(t);
  await assert.rejects(s.fetchAsset(s.transport,asset(),{},s.root), /host-bound staging/);
  await assert.rejects(s.fetchAsset(s.transport,asset(),{},{root:s.root}), /host-bound staging/);
});
test('file and aggregate limits keep directory entry but no fetched evidence', async t => {
  const s = await setup(t);
  const over = await s.fetchAsset(s.transport,asset(),{maxFileBytes:4},s.staging);
  assert.equal(over.status,'budget_exceeded'); assert.equal(over.original_name,'synthetic.pdf');
  assert.deepEqual(await readdir(s.root),[]);
  const a = await s.fetchAsset(s.transport,asset(),{maxBundleBytes:pdf.length},s.staging);
  assert.equal(a.sha256,hash(pdf));
  const b = await s.fetchAsset(s.transport,asset(),{maxBundleBytes:pdf.length},s.staging);
  assert.equal(b.status,'budget_exceeded'); assert.equal((await readdir(s.root)).length,1);
});
test('partial stream failure and incorrect declared length clean temporary bytes', async t => {
  const broken = async function* () { yield pdf.subarray(0,5); throw new Error('network failure SYNTHETIC_SECRET'); };
  const s = await setup(t, {'https://school.invalid/file/one':{status:200,headers:{'content-type':'application/pdf'},body:broken()}});
  const result = await s.fetchAsset(s.transport,asset(),{},s.staging);
  assert.equal(result.status,'inaccessible'); assert.ok(!JSON.stringify(result).includes('SYNTHETIC_SECRET'));
  assert.deepEqual(await readdir(s.root),[]);
  s.transport = fakeTransport({'https://school.invalid/file/one':response(pdf,'application/pdf',{headers:{'content-type':'application/pdf','content-length':'999'}})});
  assert.equal((await s.fetchAsset(s.transport,asset(),{},s.staging)).status,'parse_failed');
  assert.deepEqual(await readdir(s.root),[]);
});
test('token URLs are stripped from success and denial outputs', async t => {
  const s = await setup(t); const a = asset('synthetic.pdf','https://u:p@external.invalid/file?token=SYNTHETIC_SECRET&part=2#secret');
  const result = await s.fetchAsset(s.transport,a,{},s.staging);
  assert.ok(!JSON.stringify(result).includes('SYNTHETIC_SECRET')); assert.ok(!JSON.stringify(result).includes('u:p'));
  // Credential URLs are refused rather than sent; token-only external links may be read by the host transport.
  assert.equal(result.status,'inaccessible');
  const b = {...a,url:'https://external.invalid/file?token=SYNTHETIC_SECRET&part=2'};
  const success = await s.fetchAsset(s.transport,b,{},s.staging);
  assert.equal(success.url,'https://external.invalid/file?part=2');
  assert.ok(!JSON.stringify(success).includes('SYNTHETIC_SECRET'));
});
for (const url of ['http://127.0.0.1/x','http://10.0.0.2/x','http://[::1]/x','http://[::ffff:127.0.0.1]/x','http://localhost/x']) {
  test(`private redirect refused before download: ${url}`, async t => {
    const s = await setup(t, {'https://school.invalid/file/one':{status:302,headers:{location:url},body:Buffer.alloc(0)}});
    const result = await s.fetchAsset(s.transport,asset(),{},s.staging);
    assert.equal(result.status,'inaccessible'); assert.deepEqual(await readdir(s.root),[]);
  });
}
test('resolved private DNS rejected; missing DNS policy fails closed', async t => {
  const s = await setup(t); s.transport.resolveHost = async () => ['192.168.0.5'];
  assert.equal((await s.fetchAsset(s.transport,asset(),{},s.staging)).status,'inaccessible');
  delete s.transport.resolveHost;
  assert.equal((await s.fetchAsset(s.transport,asset(),{},s.staging)).status,'external_handoff');
});
test('credential-bearing source identity is rejected without leaking or changing identity', async t => {
  const s = await setup(t), a=asset(); a.source_ref.object_id='https://external.invalid/file?token=SYNTHETIC_SECRET';
  const result=await s.fetchAsset(s.transport,a,{},s.staging);
  assert.equal(result.status,'inaccessible'); assert.equal(result.source_ref,null);
  assert.ok(!JSON.stringify(result).includes('SYNTHETIC_SECRET'));
});
test('real same name on different URLs retains both bytes', async t => {
  const s=await setup(t), bytes=Buffer.from('%PDF-1.4\n% second URL fixture\n%%EOF\n');
  s.transport=fakeTransport({'https://school.invalid/file/two':response(bytes)});
  const a=await s.fetchAsset(s.transport,asset(),{},s.staging),b=await s.fetchAsset(s.transport,asset('synthetic.pdf','https://school.invalid/file/two'),{},s.staging);
  assert.notEqual(a.blob_ref,b.blob_ref); assert.equal((await readdir(s.root)).length,2);
  assert.deepEqual(await readFile(s.resolveStagedEvidence(a)),pdf); assert.deepEqual(await readFile(s.resolveStagedEvidence(b)),bytes);
});
test('unknown MIME, signature mismatch, and HTML MIME all remain unfetched', async t => {
  const s=await setup(t);
  for(const data of [response(pdf,'text/html'),response(Buffer.from('plain text'),'application/pdf'),response(pdf,'application/octet-stream')]) {
    s.transport=fakeTransport({'https://school.invalid/file/one':data});
    assert.equal((await s.fetchAsset(s.transport,asset(),{},s.staging)).status,'parse_failed');
    assert.deepEqual(await readdir(s.root),[]);
  }
});
test('chunked actual bytes exceed limits and slow stream times out, cleaning all temporary files', async t => {
  const s=await setup(t);
  const parts=async function*(){yield pdf.subarray(0,8);yield pdf.subarray(8);};
  s.transport=fakeTransport({'https://school.invalid/file/one':{status:200,headers:{'content-type':'application/pdf'},body:parts()}});
  assert.equal((await s.fetchAsset(s.transport,asset(),{maxFileBytes:12},s.staging)).status,'budget_exceeded');
  const body={async *[Symbol.asyncIterator](){yield pdf.subarray(0,5);await new Promise(r=>setTimeout(r,30));yield pdf;}};
  s.transport=fakeTransport({'https://school.invalid/file/one':{status:200,headers:{'content-type':'application/pdf'},body}});
  assert.equal((await s.fetchAsset(s.transport,asset(),{idleTimeoutMs:5},s.staging)).status,'inaccessible');
  assert.deepEqual(await readdir(s.root),[]);
});
test('staging symlink and permissive directory rejected', async t => {
  const s=await setup(t),other=await privateDir(t);
  await symlink(other,`${s.root}/link`);
  await assert.rejects(s.bindPrivateStaging(`${s.root}/link`),/private|symlink/);
  await chmod(other,0o755); await assert.rejects(s.bindPrivateStaging(other),/private/);
});
test('manual public redirects work but transparent redirects and rebinding are refused', async t => {
  const s=await setup(t),url='https://external.invalid/file?token=SYNTHETIC_SECRET';
  s.transport=fakeTransport({'https://school.invalid/file/one':{status:302,headers:{location:url}},[url]:response()});
  assert.equal((await s.fetchAsset(s.transport,asset(),{},s.staging)).url,'https://external.invalid/file');
  for(const data of [response(pdf,'application/pdf',{url:'http://127.0.0.1/x'}),response(pdf,'application/pdf',{remote_address:'127.0.0.1'})]) {
    s.transport=fakeTransport({'https://school.invalid/file/one':data});
    assert.equal((await s.fetchAsset(s.transport,asset(),{},s.staging)).status,'inaccessible');
  }
});
test('default 100 MiB file budget rejects oversized header without reading bytes', async t => {
  const s=await setup(t,{'https://school.invalid/file/one':{status:200,headers:{'content-type':'application/pdf','content-length':String(100*1024**2+1)},body:pdf}});
  assert.equal((await s.fetchAsset(s.transport,asset(),{},s.staging)).status,'budget_exceeded');assert.deepEqual(await readdir(s.root),[]);
});
test('concurrent downloads cannot collectively exceed shared bundle budget', async t => {
  const s=await setup(t);
  const outcomes=await Promise.all([s.fetchAsset(s.transport,asset(),{maxBundleBytes:pdf.length},s.staging),s.fetchAsset(s.transport,asset('other.pdf','https://school.invalid/file/two'),{maxBundleBytes:pdf.length},s.staging)]);
  assert.equal(outcomes.filter(x=>x.sha256).length,1);assert.equal(outcomes.filter(x=>x.status==='budget_exceeded').length,1);
  assert.equal((await readdir(s.root)).length,1);
});
test('RW-G1d evidence and denial URLs strip all CDN signing parameters', async t => {
  const s=await setup(t);
  const url='https://synthetic.cloudfront.net/brief.pdf?Expires=123&Signature=SYNTHETIC_SECRET&Key-Pair-Id=synthetic&Policy=synthetic&part=2';
  assert.equal(s.credentialFreeUrl(url),'https://synthetic.cloudfront.net/brief.pdf?part=2');
  const value=await s.fetchAsset(s.transport,asset('synthetic.pdf',url),{},s.staging);
  assert.equal(value.url,'https://synthetic.cloudfront.net/brief.pdf?part=2');
  s.transport.resolveHost=async()=>['10.0.0.2'];
  const denied=await s.fetchAsset(s.transport,asset('synthetic.pdf',url),{},s.staging);
  assert.equal(denied.status,'inaccessible');assert.equal(denied.url,'https://synthetic.cloudfront.net/brief.pdf?part=2');
  for(const output of [value,denied]) assert.ok(!/Expires|Signature|Key-Pair-Id|Policy|SYNTHETIC_SECRET/.test(JSON.stringify(output)));
});
