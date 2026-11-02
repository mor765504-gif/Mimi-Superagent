// Actual browser + full imported native Session host, only the model HTTP leaf is synthetic.
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
const root=process.cwd(),out=path.resolve(process.env.UI26_EVIDENCE_DIR||'.local/i0-attempt8/asr-browser');
await mkdir(out,{recursive:true});
const state=await mkdtemp(path.join('/tmp','u26-browser-'));
const profile=await mkdtemp(path.join(tmpdir(),'u26-chrome-'));
const python=process.env.UI26_PYTHON||'/private/tmp/ui26-i0-a5-runtime/bin/python';
const chrome=process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const processes=[],logs={},checks=[],exceptions=[],consoleErrors=[];
const childEnv=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR'].filter(key=>process.env[key]).map(key=>[key,process.env[key]]));
Object.assign(childEnv,{HOME:path.join(state,'home'),HERMES_HOME:path.join(state,'hermes'),PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1'});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function start(name,cmd,args){const p=spawn(cmd,args,{cwd:root,env:childEnv,stdio:['ignore','pipe','pipe']});processes.push(p);logs[name]='';for(const stream of [p.stdout,p.stderr])stream.on('data',b=>logs[name]+=b);p.on('error',e=>logs[name]+=e.message);return p;}
async function waitFor(url){for(let i=0;i<150;i++){try{const r=await fetch(url);if(r.ok)return r;}catch{}await delay(100);}throw Error('startup timeout '+url);}
let socket,cdp,evaluate,failure;
async function sources() {
 const result={};
 for(const [name,cwd] of [['lab',root],['backend',path.join(root,'.local/backend')]]) {
  const git=(...args)=>{const r=spawnSync('git',['-C',cwd,...args],{encoding:'utf8'});if(r.status)throw Error(r.stderr);return r.stdout.trim();};
  const files=git('ls-files','--modified','--others','--exclude-standard').split('\n').filter(Boolean)
   .filter(p=>!name.startsWith('lab')||/^(web\/|server\/|tools\/|tests\/integration\/ui26\/|package.json$|requirements.txt$)/.test(p));
  result[name]={head:git('rev-parse','HEAD'),files:{}};
  for(const file of files)result[name].files[file]=createHash('sha256').update(await readFile(path.join(cwd,file))).digest('hex');
 }
 return result;
}
const sourceBefore=await sources();
try{
 if(!process.env.UI26_NATIVE_ROOT)throw Error('UI26_NATIVE_ROOT must name the marked isolated source');
 start('host',python,['tools/run-ui26-model.py','--python',python,'--backend','.local/backend','--native',process.env.UI26_NATIVE_ROOT,'--state-root',state,'--fake-model','--fake-asr','--port','18265']);
 await waitFor('http://127.0.0.1:18265/api/health');
 start('chrome',chrome,['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18268',`--user-data-dir=${profile}`,'about:blank']);
 await waitFor('http://127.0.0.1:18268/json/version');
 const pages=await(await fetch('http://127.0.0.1:18268/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);else if(m.method==='Runtime.consoleAPICalled'&&m.params.type==='error')consoleErrors.push(m.params.args.map(x=>x.value??x.description));});
 cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
 evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
 await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Network.setCookie',{name:'ui26_test_session',value:(await readFile(path.join(state,'browser-session-token'),'utf8')).trim(),url:'http://127.0.0.1:18265',httpOnly:true,sameSite:'Strict'});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18265/'});
 for(let i=0;i<200;i++){if(await evaluate('window.ui26?.ready===true'))break;await delay(100);}
 const check=async(name,expression)=>{try{const actual=await evaluate(expression);checks.push({name,status:actual===true?'PASS':'FAIL',actual});}catch(e){checks.push({name,status:'FAIL',error:e.message});}};
 const shot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,name),Buffer.from(r.data,'base64'));};
 await check('all 25 features mount on collected native ASR host',`window.ui26?.mounted.length===25 && window.ui26.failed.length===0`);
 await evaluate(`window.ui26.ctx.dispatch('view',{id:'mimi'}).then(()=>true)`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);
 await evaluate(`(async()=>{
   const ctx=window.ui26.ctx;
   document.querySelector('#input').value='Original draft';document.querySelector('#input').dispatchEvent(new Event('input',{bubbles:true}));
   window.__originalDraft=await ctx.dispatch('chat:draft-capture',{});
   const bytes=new Uint8Array(1004),v=new DataView(bytes.buffer);
   const text=(offset,s)=>[...s].forEach((c,i)=>bytes[offset+i]=c.charCodeAt(0));
   text(0,'RIFF');v.setUint32(4,996,true);text(8,'WAVEfmt ');v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);
   v.setUint32(24,48000,true);v.setUint32(28,96000,true);v.setUint16(32,2,true);v.setUint16(34,16,true);text(36,'data');v.setUint32(40,960,true);
   const {createASRClient,createMaterialsPort}=await import('/web/features/asr/client.js');
   const materials=createMaterialsPort(ctx.http),client=createASRClient(ctx.http);
   const upload=await materials.upload({session_id:'session-a',request_key:'browser-audio',original_name:'recording.wav',declared_mime:'audio/wav',content_base64:btoa(String.fromCharCode(...bytes))});
   window.__prepared=await client.prepare({session_id:'session-a',request_key:'browser-asr',upload_request_key:'browser-audio',draft_id:window.__originalDraft.draft_id,draft_revision:window.__originalDraft.revision,material_ref:upload.material_ref,options:{}});
   window.__submitCalls=0;window.__release=new Promise(r=>window.__releaseASR=r);
   const {createASRController}=await import('/web/features/asr/feature.js');
   window.__asr=createASRController(ctx,{pollInterval:0,client:{...client,submit:async body=>{
     window.__submitCalls++;const result=await client.submit(body);window.__asrDone=true;await window.__release;return result;
   }}});
   await window.__asr.restore('session-a');return true;
 })()`);
 await check('upload and prepare do not submit or insert transcript',`window.__prepared.state==='prepared' && window.__submitCalls===0 && document.querySelector('#input').value==='Original draft'`);
 await evaluate(`window.__asrPromise=window.__asr.submit('browser-asr');true`);
 for(let i=0;i<150;i++){if(await evaluate('window.__asrDone===true'))break;await delay(100);}
 await check('explicit submit completes original attempt once',`window.__asrDone===true && window.__submitCalls===1`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-b'}).then(()=>true)`);
 await evaluate(`document.querySelector('#input').value='Other draft';document.querySelector('#input').dispatchEvent(new Event('input',{bubbles:true}));window.__releaseASR();window.__asrPromise.then(()=>true)`);
 await check('asynchronous transcript cannot enter another current draft',`document.querySelector('#input').value==='Other draft'`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);
 await evaluate(`window.__asr.resume('browser-asr').then(()=>true)`);
 await check('matching original U01 draft receives transcript',`document.querySelector('#input').value==='Original draft\\nSYNTHETIC PRIVATE TRANSCRIPT'`);
 await evaluate(`window.__asr.resume('browser-asr').then(()=>true)`);
 await check('repeated resume inserts original attempt only once',`document.querySelector('#input').value==='Original draft\\nSYNTHETIC PRIVATE TRANSCRIPT' && window.__submitCalls===1`);
 await shot('asr-original-draft.png');
 await cdp('Page.reload');
 for(let i=0;i<150;i++){if(await evaluate('window.ui26?.ready===true'))break;await delay(100);}
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);await delay(500);
 await check('actual refresh restores same U01 draft without duplicate insert',`document.querySelector('#input').value==='Original draft\\nSYNTHETIC PRIVATE TRANSCRIPT'`);
 await check('ASR never sends native chat on either session',`(async()=>{for(const sid of ['session-a','session-b']){const j=await window.ui26.ctx.http('/api/features/target_role/sessions/'+sid+'/messages');if(j.data.length)return false;}return true})()`);
 await shot('asr-restored-draft.png');
 await writeFile(path.join(out,'final-dom.html'),await evaluate('document.documentElement.outerHTML'));
}catch(error){failure=error.stack;}
finally{
 if(socket){try{socket.close();}catch{}}
 for(const p of processes.reverse()){if(p.exitCode===null){p.kill('SIGINT');await Promise.race([new Promise(r=>p.once('exit',r)),delay(3000)]);if(p.exitCode===null)p.kill('SIGTERM');}}
 for(const [name,log]of Object.entries(logs))await writeFile(path.join(out,name+'.log'),log);
 try {
  const leaf=JSON.parse(await readFile(path.join(state,'asr-leaf-report.json'),'utf8'));
  checks.push({name:'one provider dispatch and zero native messages on shutdown',status:leaf.provider_calls===1&&leaf.native_messages===0?'PASS':'FAIL',actual:leaf});
 } catch(error) { checks.push({name:'ASR shutdown evidence',status:'FAIL',error:error.message}); }
 const sourceAfter=await sources();
 if(JSON.stringify(sourceBefore)!==JSON.stringify(sourceAfter))failure=(failure||'')+' source changed during browser verification';
 const report={boundary:'FULL_NATIVE_ASR_WITH_FAKE_PROVIDER_LEAF',childEnvironmentKeys:Object.keys(childEnv),sourceBefore,sourceAfter,checks,exceptions,consoleErrors,failure,state,profile};
 await writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({checks,exceptions:exceptions.length,failure,out},null,2));
 if(failure||checks.some(x=>x.status==='FAIL')||exceptions.length)process.exitCode=1;
}
