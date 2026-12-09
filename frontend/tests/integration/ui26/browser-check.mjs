// Actual candidate UI + actual app/Core/P5, with explicitly synthetic native HTTP.
import { expectedFeatures, mountedExpression, registeredInventoryExpression, requiredMountedExpression } from './expected_features.mjs';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, writeFile, readdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
const root=process.cwd(),backend=path.resolve(process.env.UI26_BACKEND||'../backend'),out=path.resolve(process.env.UI26_EVIDENCE_DIR||'.local/i0-attempt5/browser');
await mkdir(out,{recursive:true});
const state=await mkdtemp(path.join('/tmp','u26-browser-'));
const profile=await mkdtemp(path.join('/tmp','u26-chrome-'));
const python=process.env.UI26_PYTHON||'/private/tmp/ui26-i0-a5-runtime/bin/python';
const chrome=process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const processes=[],logs={},checks=[],exceptions=[],consoleErrors=[],networkRequests=[];
const childEnv=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR'].filter(key=>process.env[key]).map(key=>[key,process.env[key]]));
Object.assign(childEnv,{HOME:path.join(state,'home'),HERMES_HOME:path.join(state,'hermes'),PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1'});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function start(name,cmd,args){const p=spawn(cmd,args,{cwd:root,env:childEnv,stdio:['ignore','pipe','pipe']});processes.push(p);logs[name]='';for(const stream of [p.stdout,p.stderr])stream.on('data',b=>logs[name]+=b);p.on('error',e=>logs[name]+=e.message);return p;}
async function waitFor(url){for(let i=0;i<150;i++){try{const r=await fetch(url);if(r.ok)return r;}catch{}await delay(100);}throw Error('startup timeout '+url);}
let socket,cdp,evaluate,failure;
// Hash actual paired inputs without relying on sibling worktrees or Git commands.
async function sources() {
 const result={};
 async function walk(base, relative, files) {
  for(const entry of await readdir(path.join(base,relative),{withFileTypes:true})) {
   if(entry.name.startsWith('.')||entry.name==='__pycache__'||entry.name==='node_modules')continue;
   const file=path.join(relative,entry.name);
   if(entry.isDirectory())await walk(base,file,files);
   else if(entry.isFile())files[file]=createHash('sha256').update(await readFile(path.join(base,file))).digest('hex');
  }
 }
 for(const [name,base,dirs] of [['frontend',root,['web','server','tools','tests/integration/ui26']],['backend',backend,['core','adapters','deploy','engineering']]]) {
  const files={};for(const dir of dirs)await walk(base,dir,files);
  result[name]={root:base,files};
 }
 return result;
}
async function checkStop(){try{await readFile(path.resolve(root,'../../control/STOP_REQUESTED'));throw Error('STOP_REQUESTED');}catch(e){if(e.code!=='ENOENT')throw e;}}
await checkStop();
const expected=await expectedFeatures(root);
const sourceBefore=await sources();
try{
 start('host',python,['tools/run-ui26.py','--python',python,'--backend',backend,'--state-root',state,'--factory','tests/integration/ui26/isolated_host.py','--test-config','--port','18265']);
 await waitFor('http://127.0.0.1:18265/api/health');
 start('chrome',chrome,['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18268',`--user-data-dir=${profile}`,'about:blank']);
 await waitFor('http://127.0.0.1:18268/json/version');
 const pages=await(await fetch('http://127.0.0.1:18268/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let id=0;const pending=new Map();
 socket.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Network.requestWillBeSent')networkRequests.push(m.params.request.url);else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);else if(m.method==='Runtime.consoleAPICalled'&&m.params.type==='error')consoleErrors.push(m.params.args.map(x=>x.value??x.description));});
 cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
 evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
 await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Network.setCookie',{name:'ui26_test_session',value:(await readFile(path.join(state,'browser-session-token'),'utf8')).trim(),url:'http://127.0.0.1:18265',httpOnly:true,sameSite:'Strict'});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18265/'});
 for(let i=0;i<200;i++){if(await evaluate('window.ui26?.ready===true'))break;await delay(100);}
 const check=async(name,expression)=>{await checkStop();try{const actual=await evaluate(expression);checks.push({name,status:actual===true?'PASS':'FAIL',actual});}catch(e){checks.push({name,status:'FAIL',error:e.message});}};
 const shot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,name),Buffer.from(r.data,'base64'));};
  if(await evaluate("document.querySelector('#mimi-overview')?.open===true")){
    const r=await evaluate("(()=>{const r=document.querySelector('#overview-enter').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...r});
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...r});
    if(!await evaluate("!document.querySelector('#mimi-overview').open && !document.querySelector('#app').inert"))throw Error('Overview did not release workspace');
  }

 await check('complete registered inventory: 28 browser / 30 server / 41 with aliases',registeredInventoryExpression(expected));
 await check('ordinary cold boot mounts eight modules including Today',mountedExpression(['approval','attachments','groups','gu_actions','gu_renderer','notifications','target_role','mimi_today_brief']));
 checks.push({name:'ordinary cold boot starts zero enterprise requests or bundles',status:networkRequests.some(url=>/\/api\/features\/enterprise_|\/web\/features\/enterprise_|\/web\/shell\/enterprise\.js/.test(url))?'FAIL':'PASS',actual:networkRequests.filter(url=>/\/api\/features\/enterprise_|\/web\/features\/enterprise_|\/web\/shell\/enterprise\.js/.test(url))});
 await check('original visual shell remains',`!!document.querySelector('#mimi-body') && !!document.querySelector('#composer')`);
 // Use existing panel/Today entries to demand the owners, never preload them.
 await evaluate(`window.ui26.ctx.dispatch('panel').then(()=>window.ui26.ctx.dispatch('nav-today')).then(()=>true)`);
 await check('Today navigation mounts its required owners',requiredMountedExpression(['mimi_today_brief','mimi_tasks','mimi_goals','mimi_feed_source','mimi_feed_state']));
 await check('Today feed/tasks/goals coexist after owner render wrappers',`!!document.querySelector('[data-feed-source]') && !!document.querySelector('[data-mimi-goals]') && !!document.querySelector('[data-act="tracking-refresh"]')`);
 await writeFile(path.join(out,'initial-dom.html'),await evaluate('document.documentElement.outerHTML'));
 await shot('desktop-today.png');
 await evaluate(`window.ui26.ctx.dispatch('settings').then(()=>true)`);
 await delay(400); // Existing grid-column transition is 300 ms.
 await check('settings navigation mounts its required owners',requiredMountedExpression(['connections','preferences']));
 await check('connections and preferences controls are jointly accessible',`!!document.querySelector('[data-act="connect"]') && !!document.querySelector('[data-act="pref"]')`);
 await check('expanded desktop settings panel is within the viewport',`(()=>{const r=document.querySelector('#panel').getBoundingClientRect();return r.width>200 && r.left>=0 && r.right<=innerWidth+1})()`);
 await shot('desktop-settings.png');
 await evaluate(`window.ui26.ctx.dispatch('view',{id:'org'}).then(()=>true)`);await delay(150);
 await check('organization navigation mounts its required owners',requiredMountedExpression(['org_formal','org_actual']));
 await check('formal and actual organization controls coexist',`!!document.querySelector('[data-act="orgmode"][data-id="formal"]') && !!document.querySelector('[data-act="orgmode"][data-id="actual"]')`);
 await evaluate(`window.ui26.ctx.dispatch('orgmode',{id:'actual'}).then(()=>true)`);await delay(80);
 await shot('desktop-actual-org.png');
 await cdp('Emulation.setDeviceMetricsOverride',{width:820,height:1180,deviceScaleFactor:1,mobile:false});await delay(100);
 await check('iPad viewport contains native layout',`document.documentElement.scrollWidth<=innerWidth+1`);await shot('ipad-org.png');
 await evaluate(`window.ui26.ctx.dispatch('view',{id:'mimi'}).then(()=>true)`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:'session-a'}).then(()=>true)`);
 await evaluate(`document.querySelector('#input').value='Browser isolated protocol turn';document.querySelector('#composer').requestSubmit();true`);
 for(let i=0;i<150;i++){if(await evaluate(`document.querySelector('[data-chat-toolbar]')?.textContent.includes('已完成')`))break;await delay(100);}
 await check('actual U01 stream and U13 UI compose in same thread',`!!document.querySelector('[data-chat-toolbar]') && !!document.querySelector('[data-gu-block]')`);
 await check('actual native user identity has one accepted projection',`(()=>{const rows=window.ui26.ctx.prototype.get('THREADS').mimi;return rows.filter(m=>m.role==='user'&&m.content==='Browser isolated protocol turn'&&m.native_identity==='verified').length===1 && document.querySelectorAll('#thread [data-native-identity="verified"]').length===2})()`);
 await check('notification decoration preserves GenUI action controls',`document.querySelectorAll('[data-gu-block] button button').length===0 && !document.querySelector('[data-gu-block] button [data-act="notification-compose"]')`);
 await shot('ipad-chat.png');
 await writeFile(path.join(out,'final-dom.html'),await evaluate('document.documentElement.outerHTML'));
}catch(error){failure=error.stack;}
finally{
 if(socket){try{socket.close();}catch{}}
 for(const p of processes.reverse()){if(p.exitCode===null&&p.signalCode===null){p.kill('SIGINT');await Promise.race([new Promise(r=>p.once('exit',r)),delay(3000)]);if(p.exitCode===null&&p.signalCode===null){p.kill('SIGKILL');await new Promise(r=>p.once('exit',r));}}p.stdout.destroy();p.stderr.destroy();}
 for(const [name,log]of Object.entries(logs))await writeFile(path.join(out,name+'.log'),log);
 const sourceAfter=await sources();
 if(JSON.stringify(sourceBefore)!==JSON.stringify(sourceAfter))failure=(failure||'')+' source changed during browser verification';
 const report={boundary:'REAL_APP_CORE_P5_WITH_EXTERNAL_PROTOCOL_FIXTURES',childEnvironmentKeys:Object.keys(childEnv),sourceBefore,sourceAfter,checks,exceptions,consoleErrors,networkRequests,failure,state,profile};
 await writeFile(path.join(out,'report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({checks,exceptions:exceptions.length,failure,out},null,2));
 if(failure||checks.some(x=>x.status==='FAIL')||exceptions.length||consoleErrors.length)process.exitCode=1;
}
