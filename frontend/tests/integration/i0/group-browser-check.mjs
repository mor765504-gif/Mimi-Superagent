// Reuse U02's assertions/isolated Core host with I0-owned ports and evidence.
// Add the actual U15 browser producer and rendering assertions, never a bot patch.
import {readFile, writeFile, mkdir} from 'node:fs/promises';
import {spawn} from 'node:child_process';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
import net from 'node:net';
import path from 'node:path';

const root=process.cwd(), u02=path.resolve(process.env.UI26_U02_ROOT||root), u15=path.resolve(process.env.UI26_U15_ROOT||root);
const phase=process.argv[2];
assert.ok(['before','after'].includes(phase),'pass before or after');
const stop=path.resolve(root,'../../control/STOP_REQUESTED');
const python=process.env.UI26_PYTHON||'python3';
const backend=path.resolve(process.env.UI26_BACKEND||'../backend');
async function checkStop(){try{await readFile(stop);throw Error('STOP_REQUESTED');}catch(e){if(e.code!=='ENOENT')throw e;}}
await checkStop();
// Never connect to a previously running U02 host or shared browser.
for(const port of [18260,18261,18262])await new Promise((resolve,reject)=>{
  const server=net.createServer();server.once('error',reject);
  server.listen(port,'127.0.0.1',()=>server.close(resolve));
});
const out=path.join(root,'.local/i0-attempt4',phase);
await mkdir(out,{recursive:true});
const hostPath=path.join(u02,'tests/features/groups/isolated_host.py');
const browserPath=path.join(u02,'tests/features/groups/browser-check.mjs');
const inputs=[
  'web/shell/prototype.js','web/shell/runtime.js','web/shell/action-map.js',
  'web/shared/ui/events.js','web/shared/http.js','web/shell/main.js',
  'server/app.py','server/shared/transport.py','index.html','web/styles/base.css',
  'tests/integration/i0/group-browser-check.mjs',
  ...['tests/features/groups/browser-check.mjs','tests/features/groups/isolated_host.py',
    'tests/features/groups/test_adapter.py','tests/features/groups/i0-bot-lookup.patch',
    'tests/features/groups/U02-a1.md','web/features/groups/feature.js',
    'web/shared/chat/sides.js','server/features/groups/feature.py','server/features/groups/adapter.py',
    path.join(backend,'core/assisthub_core/groups.py'),path.join(backend,'core/assisthub_core/store.py'),
    path.join(backend,'core/assisthub_core/ui26_schema_groups.sql')].map(p=>path.isAbsolute(p)?p:path.join(u02,p)),
  ...['web/features/org_formal/feature.js','server/features/org_formal/feature.py',
    'server/features/org_formal/registry.py','contracts/seats.json'].map(p=>path.join(u15,p)),
];
async function hashes(){const result={};for(const p of inputs){const file=path.resolve(root,p);try{result[file]=createHash('sha256').update(await readFile(file)).digest('hex');}catch(e){if(e.code!=='ENOENT')throw e;result[file]='ABSENT';}}return result;}
const before=await hashes();
await writeFile(path.join(out,'source-before.json'),JSON.stringify(before,null,2));
await writeFile(path.join(out,'prototype-before.js'),await readFile(path.join(root,'web/shell/prototype.js')));
let host=await readFile(hostPath,'utf8');
// Relocate only the legacy fixture migration; real Store/GroupsService remain.
host=host.replace("ROOT/'.local/backend/core/assisthub_core/ui26_schema_groups.sql'", `Path(${JSON.stringify(backend)})/'core/assisthub_core/ui26_schema_groups.sql'`);
for(const [a,b] of [['18320','18260'],['18328','18261'],['18329','18262']])host=host.replaceAll(a,b);
const anchor='        if args.apply_i0_bot_patch:';
assert.equal(host.split(anchor).length,2);
host=host.replace(anchor,`        shutil.copytree(Path(${JSON.stringify(u15)})/'web/features/org_formal',work/'web/features/org_formal')
        (work/'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'groups',owner:'U02',load:()=>import('../features/groups/feature.js')},{id:'org_formal',owner:'U15',load:()=>import('../features/org_formal/feature.js')}];\\n")
${anchor}`);
const generatedHost=path.join(out,'host.py');
await writeFile(generatedHost,`# Original __file__ retains U02 imports and source ownership. Ports only remapped; U15 frontend mounted.\nexec(compile(${JSON.stringify(host)}, ${JSON.stringify(hostPath)}, 'exec'), {'__name__':'__main__','__file__':${JSON.stringify(hostPath)}})\n`);
let browser=await readFile(browserPath,'utf8');
assert.ok(browser.includes("const patch=process.argv.includes('--apply-i0-bot-patch');"));
browser=browser.replace("const patch=process.argv.includes('--apply-i0-bot-patch');",'const patch=false;');
browser=browser.replace("path.resolve('tests/features/groups/evidence',patch?'browser-with-i0-patch':'browser-unpatched')",JSON.stringify(out));
browser=browser.replace("'python3',['tests/features/groups/isolated_host.py'",`${JSON.stringify(python)},[${JSON.stringify(generatedHost)}`);
for(const [a,b] of [['18320','18260'],['18328','18261'],['18329','18262']])browser=browser.replaceAll(a,b);
// Dismiss the product overview using its actual user control before existing interactions.
browser=browser.replaceAll("await until('window.ui26?.ready===true');","await until('window.ui26?.ready===true');await evaluate(\"document.querySelector('#mimi-overview')?.open && document.querySelector('#overview-enter').click()\");");
// All browser traffic is local. Chrome also receives a loopback-only DNS rule.
browser=browser.replace("'--headless=new',","'--headless=new','--disable-gpu','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',");
browser=browser.replaceAll('fetch(', 'boundedFetch(');
browser="const boundedFetch=(url,options={})=>fetch(url,{...options,signal:AbortSignal.timeout(20000)});\n"+browser;
browser=browser.replace("await boundedFetch('http://127.0.0.1:18261/json/list')", "await waitFor('http://127.0.0.1:18261/json/list')");
browser=browser.replace('pending.set(key,{resolve,reject});',"const timer=setTimeout(()=>{pending.delete(key);reject(Error('CDP timeout: '+method));},30000);pending.set(key,{resolve:v=>{clearTimeout(timer);resolve(v)},reject:e=>{clearTimeout(timer);reject(e)}});");
browser=browser.replace("child.kill('SIGTERM');", "{child.kill('SIGTERM');child.stdout.destroy();child.stderr.destroy();child.unref();}");
// Use the existing CDP blocking form; Fetch intercepts every page request so
// even a literal external IP cannot escape the local-only test boundary.
browser=browser.replace("else if(m.method==='Runtime.exceptionThrown')",`else if(m.method==='Fetch.requestPaused'){
    const url=new URL(m.params.request.url),local=url.protocol==='http:'&&url.hostname==='127.0.0.1'&&url.port==='18260';
    void cdp(local?'Fetch.continueRequest':'Fetch.failRequest',{requestId:m.params.requestId,...(local?{}:{errorReason:'BlockedByClient'})});
  }else if(m.method==='Runtime.exceptionThrown')`);
browser=browser.replace("await cdp('Network.setBlockedURLs',{urls:['https://*']});", "await cdp('Network.setBlockedURLs',{urls:['https://*']});await cdp('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});");
// Preserve U02's authoritative-membership assertion; add assertions after it.
const memberCheck="  await check('member selection saves authoritative seat id',`document.querySelector('[data-act=\"member\"][data-id=\"seat.a\"]').getAttribute('aria-pressed')==='true'`);";
assert.equal(browser.split(memberCheck).length,2);
browser=browser.replace(memberCheck,memberCheck+`
  await check('actual U15 producer supplies stable seat name',\`window.ui26.mounted.includes('org_formal')&&window.ui26.ctx.prototype.get('SEATS').find(x=>x.seat_id==='seat.a')?.name==='Research A'\`);
  await check('persisted member renders trusted name in shared header',\`document.querySelector('#ident small').textContent==='Research A'\`);
  await click('[data-act="manage-members"]');
  await check('persisted member renders trusted name in panel',\`document.querySelector('#p-body .mline').textContent==='Research A'\`);
  await click('[data-act="mention-menu"]');
  await check('mention menu uses stable identity and name',\`[...document.querySelectorAll('[data-act="mention"]')].some(x=>x.dataset.id==='seat.a'&&x.textContent==='Research A')\`);
  await click('[data-act="mention"][data-id="seat.a"]');
  await check('mention insertion uses registry name',\`document.querySelector('#input').value==='@Research A '\`);
  await evaluate(\`document.querySelector('#input').value='';true\`);
  await check('lookup is display-only and does not mutate producer or auth',\`(()=>{
    const p=window.ui26.ctx.prototype,b=p.get('bot'),seats=p.get('SEATS'),bots=p.get('BOTS');
    const snapshot=JSON.stringify([seats,bots,window.ui26.ctx.auth,p.get('GROUPS')]);
    const active=b('seat.a'),unknown=b('seat.missing');
    return active.kind==='seat'&&active.st==='rest'&&active.face==='idle'&&active.ico==='file'
      &&unknown.name==='seat.missing'&&unknown.seat_id==='seat.missing'&&unknown.st==='rest'
      &&['permissions','perm','entry','allowed_seats','status','runtime_availability'].every(k=>!(k in active)&&!(k in unknown))
      &&b('mimi')===bots.find(x=>x.id==='mimi')
      &&snapshot===JSON.stringify([seats,bots,window.ui26.ctx.auth,p.get('GROUPS')]);
  })()\`);
  await check('paused archived and id-only projections stay neutral',\`(()=>{
    const p=window.ui26.ctx.prototype,original=[...p.get('SEATS')];
    try{
      p.set('SEATS',[{seat_id:'seat.paused',name:'Paused',status:'paused',permissions:['send'],entry:{role:'admin'}},{id:'seat.archived',name:'Archived',status:'archived'}]);
      const a=p.get('bot')('seat.paused'),b=p.get('bot')('seat.archived');
      return a.name==='Paused'&&a.st==='rest'&&!('permissions' in a)&&!('entry' in a)&&b.name==='Archived'&&b.st==='rest';
    }finally{p.set('SEATS',original)}
  })()\`);
  await check('temporary status fixtures restore actual U15 registry',\`window.ui26.ctx.prototype.get('SEATS').find(x=>x.seat_id==='seat.a')?.name==='Research A'\`);
`);
// Keep the original suite, including reload/history, removed-member gate, side
// deletion isolation and iPad bounds. No U01 gate or real dispatch is introduced.
const generatedBrowser=path.join(out,'browser-check.mjs');
await writeFile(generatedBrowser,browser);
await checkStop();
if(process.argv.includes('--prepare-only')) { console.log(JSON.stringify({scope:'legacy_group_host_preparation_only',generatedHost,generatedBrowser,python,backend})); process.exit(0); }
const child=spawn(process.execPath,[generatedBrowser],{cwd:root,stdio:['ignore','pipe','pipe'],env:{...process.env,UI26_I0_ROOT:root,UI26_U15_ROOT:u15,PYTHONPATH:[root,backend,path.join(backend,'core')].join(path.delimiter),PYTHONDONTWRITEBYTECODE:'1'}});
let stdout='',stderr='';child.stdout.on('data',b=>{stdout+=b;process.stdout.write(b)});child.stderr.on('data',b=>{stderr+=b;process.stderr.write(b)});
const code=await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',(code,signal)=>resolve(code??128));});
await writeFile(path.join(out,'command.log'),stdout+stderr+`\nEXIT=${code}\n`);
const after=await hashes();
await writeFile(path.join(out,'source-after.json'),JSON.stringify(after,null,2));
assert.deepEqual(after,before,'input sources remain unchanged during browser run');
await checkStop();
process.exitCode=code;
