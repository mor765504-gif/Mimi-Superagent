import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { GatewayResult, CapabilityRecord, PROTOCOL_VERSION } from '../contracts.mjs';
import { implementation, baseUrl, html, json, identityHTML, secret, sesskey, sequence } from './fixtures/transport/helpers.mjs';
import { privateFixture, privateDir, synthetic, scope, ref, base, hash, pdf } from './fixtures/cli/synthetic.mjs';
import { readFile, readdir, chmod, symlink, stat } from 'node:fs/promises';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
const request=(operation='probe',params={})=>({protocol_version:PROTOCOL_VERSION,request_id:'synthetic-request',operation,params});
function check(value,outcome) {assert.deepEqual(GatewayResult(value),value);assert.equal(value.outcome,outcome);assert.ok(!JSON.stringify(value).includes(secret));assert.ok(!JSON.stringify(value).includes(sesskey));}
test('probe uses host-bound auth and returns verified identity',async t => {const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML),json([{error:false,data:{userid:42}}])],seen)});check(value,'ok');assert.equal(value.request_id,'synthetic-request');assert.equal(value.data.userid,42);assert.equal(seen.length,2);assert.equal(value.data.capabilities.length,2);for(const record of value.data.capabilities)assert.deepEqual(CapabilityRecord(record),record);});
test('changes remains unavailable until G5 connects',async ()=>{const handleRequest=await implementation('cli','handleRequest');const value=await handleRequest(request('changes'));check(value,'unavailable');assert.equal(value.error.code,'operation_unavailable');});
for(const bad of [request('arbitrary'),{...request(),protocol_version:'future/v2'},{...request(),request_id:''},{...request(),params:null}]) test(`rejects invalid protocol request ${JSON.stringify(bad)}`,async ()=>{const handleRequest=await implementation('cli','handleRequest');check(await handleRequest(bad),'denied');});
test('probe refuses model-supplied credential/path/origin bindings',async t => {const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];check(await handleRequest(request('probe',{authStateRef:ref,baseUrl:'https://evil.example.test'}),{authStateRef:ref,baseUrl,fetchImpl:sequence([],seen)}),'denied');assert.equal(seen.length,0);});
test('probe without host auth is login_required',async ()=>{const handleRequest=await implementation('cli','handleRequest');check(await handleRequest(request()),'login_required');});
async function run(input,env={}) {
  return new Promise((resolve,reject)=>{
    const child=spawn(process.execPath,[fileURLToPath(new URL('../cli.mjs',import.meta.url))],{env:{PATH:process.env.PATH,NODE_OPTIONS:process.env.NODE_OPTIONS,...env},stdio:['pipe','pipe','pipe']});let stdout='',stderr='';child.stdout.on('data',data=>stdout+=data);child.stderr.on('data',data=>stderr+=data);child.on('error',reject);child.on('close',code=>resolve({code,stdout,stderr}));child.stdin.end(input);
  });
}
test('actual CLI outputs exactly one GatewayResult line and never logs input secrets',async ()=>{await implementation('cli','handleRequest');const output=await run(JSON.stringify(request('read',{cookie:secret,sesskey}))+'\n'+JSON.stringify(request())+'\n');assert.equal(output.code,0);assert.equal(output.stdout.trim().split('\n').length,1);check(JSON.parse(output.stdout),'denied');assert.equal(output.stderr,'');});
for(const input of ['not json SYNTHETIC_COOKIE_DO_NOT_LOG\n','',JSON.stringify({...request(),protocol_version:'unknown'})+'\n']) test(`actual CLI rejects malformed input ${input.slice(0,12)}`,async ()=>{await implementation('cli','handleRequest');const output=await run(input);check(JSON.parse(output.stdout),'denied');assert.equal(output.stderr,'');});

for(const payload of [[{error:true,exception:{errorcode:'servicenotavailable',message:secret}}],{errorcode:'servicenotavailable',message:sesskey}]) {
  test(`RW-G1 probe records unsupported site info ${Array.isArray(payload)?'batch':'top-level'} without failing HTML identity`,async t=>{
    const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];
    const content='<body><div data-userid="42"></div><a href="/user/profile.php?id=42">Profile</a></body>';
    const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(content),json(payload)],seen)});
    check(value,'ok');assert.equal(value.data.userid,42);assert.equal(seen.length,2);
    const record=value.data.capabilities.find(record=>record.function_or_route==='core_webservice_get_site_info');assert.deepEqual(CapabilityRecord(record),record);assert.equal(record.outcome,'unsupported');assert.equal(record.transport,'ajax');assert.ok(record.observed_at);assert.equal(record.evidence_ref,null);
  });
}
test('RW-G1 probe does not call AJAX or report mismatch when HTML identity unresolved',async t=>{
  const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);const seen=[];
  const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html('<body>Dashboard</body>')],seen)});
  check(value,'unavailable');assert.equal(value.error.code,'identity_unresolved');assert.equal(seen.length,1);
});
test('RW-G1 probe preserves AJAX invalid session and confirmed account mismatch',async t=>{
  const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);
  for(const [payload,outcome,code] of [[[{error:true,exception:{errorcode:'invalidsesskey'}}],'login_required','session_invalid'],[[{error:false,data:{userid:43}}],'denied','account_mismatch']]) {
    const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML),json(payload)])});check(value,outcome);assert.equal(value.error.code,code);
  }
});
test('RW-G1 repeated transport probes retry unsupported capability instead of caching permanently',async t=>{
  const createTransport=await implementation('transport','createTransport');const {ref}=await privateFixture(t);const seen=[];
  const client=createTransport({authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML),json([{error:true,exception:{errorcode:'servicenotavailable'}}]),html(identityHTML),json([{error:false,data:{userid:42}}])],seen)});
  assert.equal(typeof client.probe,'function');const first=await client.probe();const second=await client.probe();check(first,'ok');check(second,'ok');assert.equal(first.data.capabilities[1].outcome,'unsupported');assert.equal(second.data.capabilities[1].outcome,'supported');assert.equal(seen.length,4);
});
for(const [errorcode,expected] of [['nopermissions','denied'],['temporaryservicefailure','transient']]) {
  test(`RW-G1 site-info ${errorcode} is recorded as ${expected}, not unsupported`,async t=>{
    const handleRequest=await implementation('cli','handleRequest');const {ref}=await privateFixture(t);
    const value=await handleRequest(request(),{authStateRef:ref,baseUrl,fetchImpl:sequence([html(identityHTML),json([{error:true,exception:{errorcode}}])])});
    check(value,'ok');assert.equal(value.data.capabilities[1].outcome,expected);
  });
}

test('catalog uses host base including subdirectory and preserves request ID',async ()=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic();
  const value=await handleRequest(request('catalog',{scope}),s.host);check(value,'ok');
  assert.equal(value.request_id,'synthetic-request');assert.equal(value.data.scope.url,`${base}my/courses.php`);
  assert.equal(value.data.objects[0].module_type,'assign');assert.equal(value.data.objects[0].module_instance_id,101);
});
test('catalog cursor resumes bounded discovery without repeating emitted rows',async ()=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic({policy:{max_pages:1}});
  const first=await handleRequest(request('catalog',{scope}),s.host);check(first,'partial');assert.ok(first.data.cursor);
  const second=await handleRequest(request('catalog',{scope,cursor:first.data.cursor}),s.host);check(second,'ok');
  assert.equal(first.data.courses.length,1);assert.equal(second.data.courses.length,0);assert.equal(second.data.objects.length,1);
});
test('catalog actual G1 fetch port consumes synthetic AJAX JSON',async t=>{
  const {handleRequest}=await import('../cli.mjs'),{ref:authStateRef}=await privateFixture(t),seen=[];
  const value=await handleRequest(request('catalog',{scope}),{authStateRef,baseUrl,...scope,fetchImpl:sequence([json([{error:false,data:{courses:[{id:41,shortname:'MGM3782',fullname:'Synthetic',viewurl:`${baseUrl}/course/view.php?id=41`}],nextoffset:-1}}]),json([{error:false,data:{section:[{id:8,sectionnumber:1,cmlist:[71]}],cm:[{id:71,sectionid:8,instance:101,modname:'assign',name:'A2',url:`${baseUrl}/mod/assign/view.php?id=71`}]}}])],seen)});
  check(value,'ok');assert.equal(value.data.objects.length,1);assert.equal(seen.length,2);
});
test('read validates G0 ObjectRef before consuming content port',async ()=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic();
  const value=await handleRequest(request('read',{object_ref:ref('course_module',73)}),s.host);check(value,'ok');
  assert.match(value.data.text,/Synthetic readable page/);assert.equal(value.request_id,'synthetic-request');
  const invalid=await handleRequest(request('read',{object_ref:{...ref(),cmid:71}}),s.host);check(invalid,'denied');assert.equal(s.calls.length,1);
});
async function exported(t,options={},params={query:'MGM3782 A2'}) {
  const {handleRequest}=await import('../cli.mjs'),s=synthetic(options),exportDir=await privateDir(t);
  const value=await handleRequest(request('bundle',params),{...s.host,exportDir});
  return {s,exportDir,value};
}
test('catalog → resolve → single assignment builds byte-verified private package',async t=>{
  const {s,exportDir,value}=await exported(t);check(value,'ok');
  assert.equal(value.data.complete_within_scope,true);assert.equal(value.request_id,'synthetic-request');
  assert.match(value.data.bundle_ref,/^bundle-[a-f0-9-]+$/);assert.ok(!JSON.stringify(value).includes(exportDir));
  const out=join(exportDir,value.data.bundle_ref),manifest=JSON.parse(await readFile(join(out,'manifest.json'),'utf8'));
  assert.equal(value.data.manifest.file_count,manifest.files.length);assert.equal(manifest.coverage.complete_within_scope,true);
  for(const f of manifest.files)assert.equal(hash(await readFile(join(out,f.path))),f.sha256);
  assert.ok(manifest.files.some(f=>f.sha256===hash(pdf)));assert.equal((await stat(out)).mode&0o077,0);
  assert.equal(s.calls.filter(c=>c.route==='object').length,1);assert.equal(s.calls.find(c=>c.route==='object').args.freshness,'refresh');
  assert.ok(!JSON.stringify(manifest).includes('Synthetic private feedback'));
  const script='import json,sys\nfrom adapters.capability_contracts.mapping import moodle_evidence_ref_to_material_ref\nitems=json.load(sys.stdin)\nfor item in items: moodle_evidence_ref_to_material_ref(item).validate()\nprint("validated",len(items),"MaterialRef values")';
  const result=spawnSync(process.env.ATTENDANCE_TEST_PYTHON ?? `${process.env.HOME}/.hermes/hermes-agent/venv/bin/python`,['-c',script],{input:JSON.stringify(manifest.files.filter(f=>f.evidence_ref).map(f=>f.evidence_ref)),encoding:'utf8',env:{...process.env,PYTHONDONTWRITEBYTECODE:'1',PYTHONPATH:'core:.'}});
  assert.equal(result.status,0,result.stderr);assert.match(result.stdout,/validated [1-9]\d* MaterialRef/);
});
test('assign+lti returns component set, exports every readable part, leaves external handoff incomplete',async t=>{
  const {s,exportDir,value}=await exported(t,{lti:true});check(value,'partial');
  assert.equal(value.data.resolution,'components');assert.equal(value.data.complete_within_scope,false);
  assert.equal(value.data.components.length,2);assert.ok(value.data.components[0].bundle_ref);
  assert.equal(value.data.components[1].status,'external_handoff');assert.equal(value.data.components[1].bundle_ref,null);
  assert.equal(s.calls.filter(c=>c.route==='object').length,1);assert.equal((await readdir(exportDir)).filter(p=>p.startsWith('bundle-')).length,1);
});
test('ambiguous courses return all candidates and never build/export one automatically',async t=>{
  const {s,exportDir,value}=await exported(t,{ambiguous:true});check(value,'partial');
  assert.equal(value.data.resolution,'ambiguous');assert.equal(value.data.candidates.length,2);assert.equal(value.data.complete_within_scope,false);
  assert.equal(s.calls.filter(c=>c.route==='object').length,0);assert.deepEqual(await readdir(exportDir),[]);
});
test('inaccessible attachment exports honest partial with complete=false',async t=>{
  const {exportDir,value}=await exported(t,{blocked:true});check(value,'partial');assert.equal(value.data.complete_within_scope,false);
  assert.ok(value.coverage_gaps.some(g=>g.status==='inaccessible'));
  const manifest=JSON.parse(await readFile(join(exportDir,value.data.bundle_ref,'manifest.json'),'utf8'));assert.equal(manifest.coverage.complete_within_scope,false);
});
test('explicit assignment ref and personal option propagate without inferring instance from cmid',async t=>{
  const {s,exportDir,value}=await exported(t,{}, {assignment_ref:ref(),include_personal:true,freshness:'refresh'});check(value,'ok');
  assert.equal(s.calls.find(c=>c.route==='object').args.includePersonal,true);
  const personal=await readdir(join(exportDir,value.data.bundle_ref,'personal'));assert.ok(personal.length>0);
});
for(const params of [{scope:{...scope,url:base}},{scope:{...scope,host:'evil'}},{scope,cookie:secret},{scope,cursor:{url:'https://evil.invalid'}}])test('catalog rejects unknown keys/unsafe scope or cursor before transport',async()=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic();check(await handleRequest(request('catalog',params),s.host),'denied');assert.equal(s.calls.length,0);
});
for(const [operation,params] of [['read',{}],['read',{object_ref:ref(),path:'/private'}],['bundle',{query:'A2',url:base}],['bundle',{query:'A2',include_personal:'yes'}],['bundle',{query:''}],['bundle',{query:'A2',freshness:'invented'}],['bundle',{assignment_ref:ref('page',71)}],['changes',{cookie:secret}],['bundle',{assignment_ref:{...ref(),account_ref:'other'}}]])test(`rejects ${operation} invalid params ${JSON.stringify(params)}`,async()=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic();check(await handleRequest(request(operation,params),s.host),'denied');assert.equal(s.calls.length,0);
});
test('bundle missing EXPORT_DIR returns unavailable before external reads',async()=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic();const value=await handleRequest(request('bundle',{query:'MGM3782 A2'}),s.host);check(value,'unavailable');assert.equal(value.error.code,'export_unavailable');assert.equal(s.calls.length,0);
});
test('EXPORT_DIR must exist, be absolute/private and not traverse symlinks',async t=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic(),root=await privateDir(t),target=await privateDir(t);
  await chmod(target,0o755);await symlink(root,join(root,'alias'));
  for(const exportDir of ['relative',join(root,'missing'),target,join(root,'alias')]){check(await handleRequest(request('bundle',{query:'MGM3782 A2'}),{...s.host,exportDir}),'unavailable');}
  assert.equal(s.calls.length,0);assert.deepEqual((await readdir(root)).filter(n=>n!=='alias'),[]);
});
test('actual CLI applies EXPORT_DIR validation from host environment',async t=>{
  const root=await privateDir(t);
  for(const env of [{},{MOODLE_GATEWAY_EXPORT_DIR:join(root,'missing')}]) {
    const output=await run(JSON.stringify(request('bundle',{assignment_ref:ref()}))+'\n',{MOODLE_GATEWAY_BASE_URL:base,...env});
    check(JSON.parse(output.stdout),'unavailable');assert.equal(output.stderr,'');assert.equal(output.stdout.trim().split('\n').length,1);
  }
});

test('multiple readable assignment parts build every component and only then mark complete',async t=>{
  const {s,exportDir,value}=await exported(t,{twoAssign:true});check(value,'ok');assert.equal(value.data.complete_within_scope,true);
  assert.equal(value.data.components.length,2);assert.equal(s.calls.filter(c=>c.route==='object').length,2);
  for(const c of value.data.components){assert.equal(c.status,'fetched');assert.equal(c.manifest.coverage.complete_within_scope,true);await readFile(join(exportDir,c.bundle_ref,'manifest.json'));}
});
test('multiple readable parts remain incomplete if any one attachment fails',async t=>{
  const {value}=await exported(t,{twoAssign:true,blocked:true});check(value,'partial');assert.equal(value.data.complete_within_scope,false);
  assert.equal(value.data.components.length,2);assert.ok(value.data.components.every(c=>c.bundle_ref));
});
test('bundle follows catalog budgets before resolving and building',async t=>{
  const {s,value}=await exported(t,{policy:{max_pages:1}});check(value,'ok');assert.equal(value.data.complete_within_scope,true);
  assert.equal(s.calls.filter(c=>c.methodname).length,2);
});
test('untrusted cursor cannot inject raw URL/host/path/cookies or cached records',async()=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic();
  const malicious=Buffer.from(JSON.stringify({scope,chunk:1,url:'https://evil.invalid',pending:[],entries:[]})).toString('base64url');
  check(await handleRequest(request('catalog',{scope,cursor:malicious}),s.host),'denied');assert.equal(s.calls.length,0);
});
test('cursor cannot skip past the fresh catalog end and silently duplicate a finished page',async()=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic();
  const cursor=Buffer.from(JSON.stringify({scope,chunk:3})).toString('base64url');
  check(await handleRequest(request('catalog',{scope,cursor}),s.host),'denied');
});
test('G1 default object bridge resolves discovered cmid and stages actual HTML for G2',async t=>{
  const {handleRequest}=await import('../cli.mjs'),{ref:authStateRef}=await privateFixture(t),exportDir=await privateDir(t),seen=[];
  const fetchImpl=sequence([json([{error:false,data:{courses:[{id:41,shortname:'MGM3782',fullname:'Synthetic',viewurl:`${baseUrl}/course/view.php?id=41`}],nextoffset:-1}}]),json([{error:false,data:{section:[{id:8,sectionnumber:1,cmlist:[73]}],cm:[{id:73,sectionid:8,modname:'page',name:'Synthetic page',url:`${baseUrl}/mod/page/view.php?id=73`}]}}]),html('<div id="region-main"><div class="mod_page">Readable actual bridge fixture</div></div>')],seen);
  const value=await handleRequest(request('read',{object_ref:ref('course_module',73)}),{authStateRef,baseUrl,exportDir,fetchImpl,...scope});check(value,'ok');assert.match(value.data.text,/Readable actual bridge/);assert.equal(seen.length,3);assert.equal(seen[2].url,`${baseUrl}/mod/page/view.php?id=73`);
  assert.equal(value.evidence.length,1);assert.ok(!JSON.stringify(value).includes(exportDir));
});
test('bundle with only required environment bindings derives scope from authenticated probe',async t=>{
  const {handleRequest}=await import('../cli.mjs'),{ref:authStateRef}=await privateFixture(t),exportDir=await privateDir(t),seen=[];
  const fetchImpl=sequence([html(identityHTML),json([{error:false,data:{userid:42}}]),json([{error:false,data:{courses:[{id:41,shortname:'MGM3782',fullname:'Synthetic',viewurl:`${baseUrl}/course/view.php?id=41`}],nextoffset:-1}}]),json([{error:false,data:{section:[{id:8,sectionnumber:1,cmlist:[71]}],cm:[{id:71,sectionid:8,instance:101,modname:'assign',name:'A2',url:`${baseUrl}/mod/assign/view.php?id=71`}]}}]),html('<div id="region-main"><p>Actual G1 assignment bytes</p></div>')],seen);
  const value=await handleRequest(request('bundle',{query:'MGM3782 A2'}),{authStateRef,baseUrl,exportDir,fetchImpl});check(value,'partial');assert.equal(value.data.complete_within_scope,false);assert.ok(value.data.bundle_ref);assert.equal(seen.length,5);
  assert.ok(value.coverage_gaps.some(g=>g.name==='rubric'&&g.status==='not_checked'));assert.equal(value.data.manifest.assignment_ref.object_id,101);
});
test('host transport failures return sanitized unavailable and never echo thrown private paths',async t=>{
  const {handleRequest}=await import('../cli.mjs'),exportDir=await privateDir(t),s=synthetic();s.transport.read=async()=>{throw Error(`${secret} ${exportDir}`);};
  const value=await handleRequest(request('read',{object_ref:ref('course_module',73)}),s.host);check(value,'unavailable');assert.ok(!JSON.stringify(value).includes(exportDir));
});

test('RW-G3 explicit cmid reference is verified in catalog and resolves page instance',async t=>{
  const {s,value}=await exported(t,{noInstance:true},{assignment_ref:ref('course_module',71)});
  check(value,'ok');assert.equal(value.data.manifest.assignment_ref.object_id,101);
  assert.equal(value.data.manifest.assignment_ref.kind,'assignment');
  assert.equal(s.calls.filter(c=>c.route==='object').length,1);
  assert.equal(s.calls.find(c=>c.route==='object').args.object_ref.kind,'course_module');
});
test('RW-G3 cmid for unknown or non-assign catalog module is denied without object reads',async t=>{
  for(const cmid of [72,73,999]) {
    const {s,value}=await exported(t,{lti:true},{assignment_ref:ref('course_module',cmid)});
    check(value,'denied');assert.equal(value.error.code,'assignment_reference_unresolved');
    assert.equal(s.calls.filter(c=>c.route==='object').length,0);
  }
});
test('RW-G3 missing catalog instances do not prevent every assign+lti component export',async t=>{
  const {s,value}=await exported(t,{noInstance:true,lti:true});check(value,'partial');
  assert.equal(value.data.components.length,2);assert.ok(value.data.components[0].bundle_ref);
  assert.equal(value.data.components[0].manifest.assignment_ref.object_id,101);
  assert.equal(value.data.components[1].status,'external_handoff');assert.equal(value.data.components[1].bundle_ref,null);
  assert.equal(s.calls.filter(c=>c.route==='object').length,1);
  assert.equal(value.data.complete_within_scope,false);
});
test('RW-G3 all readable cmid components build independently and finish complete',async t=>{
  const {s,value}=await exported(t,{noInstance:true,twoAssign:true});check(value,'ok');
  assert.equal(value.data.complete_within_scope,true);assert.equal(value.data.components.length,2);
  assert.deepEqual(value.data.components.map(c=>c.manifest.assignment_ref.object_id),[101,102]);
  assert.ok(value.data.components.every(c=>c.bundle_ref&&c.manifest.file_count>0));
  assert.equal(new Set(s.calls.filter(c=>c.route==='object').map(c=>c.args.object_ref.object_id)).size,2);
});
test('RW-G3 raw ranges HTML exports a complete derived manifest through CLI',async t=>{
  const rawAssignmentHtml=await readFile(new URL('./fixtures/assignment/ranges.html',import.meta.url),'utf8');
  const {exportDir,value}=await exported(t,{noInstance:true,rawAssignmentHtml});check(value,'ok');
  const out=join(exportDir,value.data.bundle_ref),rubric=JSON.parse(await readFile(join(out,'derived/rubric.json'),'utf8'));
  assert.equal(rubric.criteria.length,5);assert.equal(value.data.complete_within_scope,true);
  const manifest=JSON.parse(await readFile(join(out,'manifest.json'),'utf8'));
  assert.equal(manifest.assignment_ref.object_id,901);
  for(const f of manifest.files)assert.equal(hash(await readFile(join(out,f.path))),f.sha256);
});
test('RW-G3 G1 bridge reads assignment by cmid without unavailable assign WS calls',async t=>{
  const {handleRequest}=await import('../cli.mjs'),{ref:authStateRef}=await privateFixture(t),exportDir=await privateDir(t),seen=[];
  const raw=await readFile(new URL('./fixtures/assignment/ranges.html',import.meta.url),'utf8');
  const fetchImpl=sequence([json([{error:false,data:{courses:[{id:41,shortname:'MGM3782',fullname:'Synthetic',viewurl:`${baseUrl}/course/view.php?id=41`}],nextoffset:-1}}]),json([{error:false,data:{section:[{id:8,sectionnumber:1,cmlist:[71]}],cm:[{id:71,sectionid:8,modname:'assign',name:'A2',url:`${baseUrl}/mod/assign/view.php?id=71`}]}}]),html(raw)],seen);
  const value=await handleRequest(request('bundle',{assignment_ref:ref('course_module',71)}),{authStateRef,baseUrl,exportDir,fetchImpl,...scope});
  check(value,'partial');assert.ok(value.data.bundle_ref);assert.equal(value.data.manifest.assignment_ref.object_id,901);
  assert.equal(seen.length,3);assert.equal(seen[2].url,`${baseUrl}/mod/assign/view.php?id=71`);
  assert.ok(value.coverage_gaps.some(g=>g.name.includes('asset')));
});
test('RW-G3 first component read failure still builds the next assign component',async t=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic({noInstance:true,twoAssign:true}),exportDir=await privateDir(t),read=s.transport.read;
  s.transport.read=async(route,args)=>{
    if(route==='object'&&args.object_ref.object_id===71){s.calls.push({route,args});throw Error('Synthetic first-component failure');}
    return read(route,args);
  };
  const value=await handleRequest(request('bundle',{query:'MGM3782 A2'}),{...s.host,exportDir});check(value,'partial');
  assert.equal(value.data.components.length,2);assert.equal(value.data.components[1].status,'fetched');assert.ok(value.data.components[1].bundle_ref);
  assert.equal(value.data.complete_within_scope,false);assert.equal(s.calls.filter(c=>c.route==='object').length,2);
});
test('RW-G3 one inaccessible component attachment preserves the other complete component',async t=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic({noInstance:true,twoAssign:true}),exportDir=await privateDir(t),read=s.transport.read;
  s.transport.read=async(route,args)=>route==='asset'&&args.asset_ref.module_instance_id===102?{outcome:'ok',data:{status:403,headers:{},body:Buffer.from('denied')}}:read(route,args);
  const value=await handleRequest(request('bundle',{query:'MGM3782 A2'}),{...s.host,exportDir});check(value,'partial');
  assert.equal(value.data.complete_within_scope,false);assert.equal(value.data.components[0].status,'fetched');assert.equal(value.data.components[1].status,'not_checked');
  assert.ok(value.data.components.every(c=>c.bundle_ref));
});
test('RW-G3 CLI exports unresolved cmid manifest and informational identity',async t=>{
  const rawAssignmentHtml=(await readFile(new URL('./fixtures/assignment/ranges.html',import.meta.url),'utf8')).replace(' data-assignmentid="901"','').replace('<input type="hidden" name="id" value="901">','');
  const {value}=await exported(t,{noInstance:true,rawAssignmentHtml});check(value,'ok');
  assert.ok(value.data.bundle_ref);assert.deepEqual(value.data.manifest.assignment_ref,ref('course_module',71));
  assert.ok(!value.data.manifest.missing_items.some(g=>g.name==='module_instance_id_unresolved'));assert.equal(value.data.complete_within_scope,true);
  assert.ok(!value.coverage_gaps.some(g=>g.name==='module_instance_id_unresolved'));
});

for(const related of [true,false])test(`RW-G3b CLI checks same-section related bodies, reverse links only; related=${related}`,async t=>{
  const {s,exportDir,value}=await exported(t,{related});check(value,'ok');
  const out=join(exportDir,value.data.bundle_ref),bundle=JSON.parse(await readFile(join(out,'derived/bundle.json'),'utf8'));
  assert.equal(bundle.components.find(c=>c.name==='catalog').status,'fetched');
  assert.equal(bundle.components.find(c=>c.name==='related_discovery').status,related?'fetched':'explicitly_absent');
  assert.equal(bundle.related_notices.length,related?1:0);
  assert.ok(s.calls.some(c=>c.route==='object'&&c.args.object_ref.object_id===74));
  assert.ok(!bundle.components.some(c=>c.data?.text?.includes('UNRELATED_SYNTHETIC_NOTICE')));
  if(related)assert.match(bundle.related_notices[0].text,/Linked synthetic announcement/);
});
test('RW-G3b related candidate read failure remains not_checked and incomplete',async t=>{
  const {value}=await exported(t,{related:true,relatedBlocked:true});check(value,'partial');
  assert.ok(value.coverage_gaps.some(g=>g.name==='related_discovery'&&g.status==='not_checked'));
  assert.equal(value.data.complete_within_scope,false);
});
test('RW-G3b incomplete catalog never asserts related absence',async t=>{
  const {value}=await exported(t,{related:true,unlistedModule:true},{assignment_ref:ref()});check(value,'partial');
  assert.ok(value.coverage_gaps.some(g=>g.name==='catalog'&&g.status==='not_checked'));
  assert.ok(value.coverage_gaps.some(g=>g.name==='related_discovery'&&g.status==='not_checked'));
});

test('RW-G3b exact assignment title reference in notice body establishes relation',async t=>{
  const {exportDir,value}=await exported(t,{related:'reference'});check(value,'ok');
  const bundle=JSON.parse(await readFile(join(exportDir,value.data.bundle_ref,'derived/bundle.json'),'utf8'));
  assert.equal(bundle.related_notices.length,1);assert.equal(bundle.related_notices[0].relationship.type,'verified_title');
  assert.match(bundle.related_notices[0].text,/explicitly referenced synthetic instructions/);
});
test('RW-G3b default G1 bridge inspects forum discussions before related absence',async t=>{
  const {handleRequest}=await import('../cli.mjs'),{ref:authStateRef}=await privateFixture(t),exportDir=await privateDir(t),seen=[];
  const raw=(await readFile(new URL('./fixtures/assignment/ranges.html',import.meta.url),'utf8')).replace(/<div class="fileuploadsubmission">.*?<\/div>/,'');
  const assignmentUrl=`${baseUrl}/mod/assign/view.php?id=71`;
  const fetchImpl=sequence([
    json([{error:false,data:{courses:[{id:41,shortname:'MGM3782',fullname:'Synthetic',viewurl:`${baseUrl}/course/view.php?id=41`}],nextoffset:-1}}]),
    json([{error:false,data:{section:[{id:8,sectionnumber:1,cmlist:[71,74]}],cm:[{id:71,sectionid:8,modname:'assign',name:'A2',url:assignmentUrl},{id:74,sectionid:8,modname:'forum',name:'Synthetic announcements',url:`${baseUrl}/mod/forum/view.php?id=74`}]}}]),
    html(raw),
    html(`<div id="region-main"><div class="forumheaderlist"><a href="${baseUrl}/mod/forum/discuss.php?d=12">Announcement</a></div></div>`),
    json([{error:false,data:[{id:900,cmid:74}]}]),
    json([{error:false,data:{discussions:[{discussion:12,name:'Announcement'}]}}]),
    html(`<div id="region-main"><div class="forumpost"><div class="posting">Linked discussion: <a href="${assignmentUrl}">A2</a> teacher amendment.</div></div></div>`),
  ],seen);
  const value=await handleRequest(request('bundle',{assignment_ref:ref('course_module',71)}),{authStateRef,baseUrl,exportDir,fetchImpl,...scope});
  check(value,'ok');assert.equal(seen.length,7);
  assert.equal(seen[6].url,`${baseUrl}/mod/forum/discuss.php?d=12`);
  const bundle=JSON.parse(await readFile(join(exportDir,value.data.bundle_ref,'derived/bundle.json'),'utf8'));
  assert.equal(bundle.related_notices.length,1);assert.match(bundle.related_notices[0].text,/Linked discussion/);
});

test('RW-G3b explicit A2 body reference uses unique catalog assessment identity',async t=>{
  const {exportDir,value}=await exported(t,{related:'alias'});check(value,'ok');
  const bundle=JSON.parse(await readFile(join(exportDir,value.data.bundle_ref,'derived/bundle.json'),'utf8'));
  assert.equal(bundle.related_notices.length,1);assert.match(bundle.related_notices[0].text,/For A2/);
});
test('RW-G3b ambiguous A2 body reference stays unchecked across multiple assignment parts',async t=>{
  const {value}=await exported(t,{related:'alias',twoAssign:true});check(value,'partial');
  assert.equal(value.data.complete_within_scope,false);
  assert.ok(value.coverage_gaps.some(g=>g.name.endsWith('related_discovery')&&g.status==='not_checked'));
});

async function defaultAssetBundle(t,{status=200,external=false}={}) {
  const {handleRequest}=await import('../cli.mjs'),{ref:authStateRef}=await privateFixture(t),exportDir=await privateDir(t),seen=[],resolved=[];
  let raw=await readFile(new URL('./fixtures/assignment/ranges-descending.html',import.meta.url),'utf8');
  if(external)raw=raw.replace('href="/pluginfile.php/8/mod_assign/intro/0/descending-data.pdf"','href="https://external.example.test/pluginfile.php/8/mod_assign/intro/0/descending-data.pdf"');
  const assetResponse=()=>new Response(status===200?pdf:'Synthetic denied file',{status,headers:{'content-type':'application/pdf'}});
  const fetchImpl=sequence([
    json([{error:false,data:{courses:[{id:41,shortname:'MGM3782',fullname:'Synthetic',viewurl:`${baseUrl}/course/view.php?id=41`}],nextoffset:-1}}]),
    json([{error:false,data:{section:[{id:8,sectionnumber:1,cmlist:[71]}],cm:[{id:71,sectionid:8,modname:'assign',name:'A2',url:`${baseUrl}/mod/assign/view.php?id=71`}]}}]),
    html(raw),assetResponse(),...(!external?[assetResponse()]:[]),
  ],seen);
  const value=await handleRequest(request('bundle',{query:'MGM3782 A2'}),{authStateRef,baseUrl,exportDir,fetchImpl,...scope,policy:{resolveHost:async host=>{resolved.push(host);return ['93.184.216.34'];}}});
  assert.ok(value.data?.bundle_ref,JSON.stringify(value));
  const out=join(exportDir,value.data.bundle_ref),bundle=JSON.parse(await readFile(join(out,'derived/bundle.json'),'utf8'));
  return {value,bundle,out,seen,resolved};
}
test('RW-G3c default CLI delegates DNS and both asset reads, exports unchanged bytes and hashes',async t=>{
  const {value,bundle,out,seen,resolved}=await defaultAssetBundle(t);check(value,'ok');
  assert.equal(value.data.complete_within_scope,true);
  assert.equal(bundle.components.find(c=>c.name==='rubric').status,'fetched');
  assert.equal(bundle.components.find(c=>c.name==='introattachment:asset:1').status,'fetched');
  assert.equal(bundle.components.find(c=>c.name==='body:asset:2').status,'fetched');
  assert.equal(bundle.attachments.length,2);assert.ok(bundle.attachments.every(a=>a.sha256===hash(pdf)));
  const manifest=JSON.parse(await readFile(join(out,'manifest.json'),'utf8'));
  const originals=manifest.files.filter(f=>f.evidence_ref?.kind==='original');
  assert.equal(originals.length,2);
  for(const file of originals){assert.deepEqual(await readFile(join(out,file.path)),pdf);assert.equal(file.sha256,hash(pdf));}
  assert.equal(seen.length,5);assert.equal(resolved.length,4);
  assert.ok(resolved.every(host=>host==='moodle.example.test'));
  assert.ok(seen.slice(3).every(call=>new URL(call.url).origin===baseUrl));
});
for(const [status,expected] of [[403,'inaccessible'],[404,'external_handoff']])test(`RW-G3c default transport refusal ${status} leaves honest ${expected} assets`,async t=>{
  const {value,bundle,seen}=await defaultAssetBundle(t,{status});check(value,'partial');
  assert.equal(value.data.complete_within_scope,false);assert.equal(bundle.attachments.length,0);
  const assets=bundle.components.filter(c=>c.name.includes(':asset:'));
  assert.equal(assets.length,2);assert.ok(assets.every(c=>c.status===expected));assert.equal(seen.length,5);
});
test('RW-G3c default CLI retains transport same-origin rejection without fetching external bytes',async t=>{
  const {value,bundle,seen}=await defaultAssetBundle(t,{external:true});check(value,'partial');
  assert.equal(bundle.components.find(c=>c.name==='introattachment:asset:1').status,'fetched');
  assert.equal(bundle.components.find(c=>c.name==='body:asset:2').status,'inaccessible');
  assert.equal(bundle.attachments.length,1);assert.equal(seen.length,4);
  assert.ok(seen.every(call=>new URL(call.url).origin===baseUrl));
});
test('RW-G3c orphan cm keeps its object gap while catalog and related discovery complete',async t=>{
  const {handleRequest}=await import('../cli.mjs'),s=synthetic({orphanModule:true,related:true});
  const catalog=await handleRequest(request('catalog',{scope}),s.host);check(catalog,'partial');
  assert.ok(catalog.coverage_gaps.some(g=>g.name==='cm:41:73:section_not_listed'));
  assert.equal(catalog.data.objects.find(o=>o.cmid===73).section_listed,false);
  const {value,exportDir,s:built}=await exported(t,{orphanModule:true,related:true});check(value,'ok');
  const bundle=JSON.parse(await readFile(join(exportDir,value.data.bundle_ref,'derived/bundle.json'),'utf8'));
  assert.equal(bundle.components.find(c=>c.name==='catalog').status,'fetched');
  assert.equal(bundle.components.find(c=>c.name==='related_discovery').status,'fetched');
  assert.equal(bundle.related_notices.length,1);assert.equal(value.data.complete_within_scope,true);
  assert.ok(built.calls.some(c=>c.route==='object'&&c.args.object_ref.object_id===74));
});
for(const enumerationFailure of ['state','state_parse','timeline'])test(`RW-G3c enumeration failure ${enumerationFailure} leaves catalog and related discovery incomplete`,async t=>{
  const {value}=await exported(t,{related:true,enumerationFailure},{assignment_ref:ref()});check(value,'partial');
  assert.equal(value.data.complete_within_scope,false);
  assert.ok(value.coverage_gaps.some(g=>g.name==='catalog'&&g.status==='not_checked'));
  assert.ok(value.coverage_gaps.some(g=>g.name==='related_discovery'&&g.status==='not_checked'));
});
