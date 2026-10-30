// Isolated scripted human-role client; real product DOM and actual host port.
import {spawn,execFileSync} from 'node:child_process';
import {writeFile,readFile,mkdir,realpath} from 'node:fs/promises';
import {setTimeout as delay} from 'node:timers/promises';
import assert from 'node:assert/strict';
import {join,isAbsolute,normalize} from 'node:path';
const desktopMetrics=Object.freeze({width:1280,height:900,deviceScaleFactor:1,mobile:false});
async function setDesktopViewport(cmd){await cmd('Emulation.setDeviceMetricsOverride',desktopMetrics)}
function assertDesktopViewport(v){if(!v || v.width!==1280 || v.height!==900 || v.deviceScaleFactor!==1)throw Error('desktop viewport mismatch');}
function parseLinuxStart(stat,pid){
 if(typeof stat!=='string'||!Number.isSafeInteger(pid)||pid<1||!stat.startsWith(String(pid)+' ('))throw Error('invalid proc stat');
 const end=stat.lastIndexOf(')');if(end<0)throw Error('invalid proc stat');const fields=stat.slice(end+1).trim().split(/\s+/);
 if(fields.length<20||!/^[A-Za-z]$/.test(fields[0])||['Z','X','x'].includes(fields[0])||!/^\d+$/.test(fields[19]))throw Error('invalid proc start ticks');const value=Number(fields[19]);if(!Number.isSafeInteger(value)||value<0)throw Error('invalid proc start ticks');return {kind:'linux-proc-start-ticks',value};
}
function validIdentity(v){
 if(!v||typeof v!=='object'||Array.isArray(v)||Object.keys(v).sort().join()!=='executable,pid,profile_path,start_id'||!Number.isSafeInteger(v.pid)||v.pid<1)return false;
 if(![v.profile_path,v.executable].every(p=>typeof p==='string'&&isAbsolute(p)&&normalize(p)===p&&!p.includes('\0')))return false;
 const s=v.start_id;if(!s||typeof s!=='object'||Object.keys(s).sort().join()!=='kind,value')return false;
 return s.kind==='linux-proc-start-ticks'?Number.isSafeInteger(s.value)&&s.value>=0:s.kind==='darwin-ps-lstart'?typeof s.value==='string'&&!!s.value.trim()&&s.value===s.value.trim():false;
}
async function startId(pid){
 if(!Number.isSafeInteger(pid)||pid<1)throw Error('invalid owned PID');
 if(process.platform==='linux')return parseLinuxStart(await readFile(`/proc/${pid}/stat`,'utf8'),pid);
 if(process.platform==='darwin'){const value=execFileSync('ps',['-p',String(pid),'-o','lstart='],{encoding:'utf8'}).trim();if(!value)throw Error('owned start identity unavailable');return {kind:'darwin-ps-lstart',value};}
 throw Error('unsupported process identity platform');
}
function normalClose(c){return !!c && c.closeSent===true && c.exitObserved===true && c.closeObserved===true && c.exitCode===0 && c.signal===null;}
function acceptableClose(c,transportError){return normalClose(c)&&transportError===false;}
// Called only for the owned child after its actual exit (or spawn failure).
function retireOwnedCdp(child,pending,reason){
 for(const p of pending.values()){clearTimeout(p.timer);p.reject(reason)}pending.clear();
 for(const index of [3,4,2]){const stream=child.stdio?.[index];if(stream && !stream.destroyed)stream.destroy()}
}
// This navigation helper is shared by the physical CDP path and pure probe.
async function enterEnterprise({visible,click,waitVisible}) {
 if (!await visible('enterprise')) { await click('panel'); await waitVisible('enterprise'); }
 await click('enterprise');
}
if (process.argv[2]==='--probe' && process.argv[3]==='entry') {
 const calls=[];let open=false;
 await enterEnterprise({visible:async name=>{calls.push(['visible',name]);return open},click:async name=>{calls.push(['click',name]);if(name==='panel')open=true},waitVisible:async name=>{calls.push(['wait',name]);assert.equal(open,true)}});
 assert.deepEqual(calls,[['visible','enterprise'],['click','panel'],['wait','enterprise'],['click','enterprise']]);
 calls.length=0;await enterEnterprise({visible:async()=>true,click:async name=>calls.push(['click',name]),waitVisible:async()=>{throw Error('unexpected wait')}});assert.deepEqual(calls,[['click','enterprise']]);
 calls.length=0;await assert.rejects(enterEnterprise({visible:async()=>false,click:async name=>{calls.push(name);throw Error('panel not hit-testable')},waitVisible:async()=>{throw Error('unexpected wait')}}),/hit-testable/);assert.deepEqual(calls,['panel']);
 calls.length=0;await assert.rejects(enterEnterprise({visible:async()=>false,click:async name=>calls.push(name),waitVisible:async()=>{throw Error('enterprise not hit-testable')}}),/enterprise not hit-testable/);assert.deepEqual(calls,['panel']);
 process.exit(0);
}
if (process.argv[2]==='--probe' && process.argv[3]==='identity') {
 const prefix='123 (name with ) parenthesis) S '+Array(18).fill('0').join(' ');
 assert.deepEqual(parseLinuxStart(prefix+' 987 0',123),{kind:'linux-proc-start-ticks',value:987});
 for(const [stat,pid] of [['124 (x) S '+Array(19).fill('0').join(' '),123],['123 (x) S 1',123],[prefix+' -1',123],[prefix+' 9007199254740992',123],['123 (x) Z '+Array(19).fill('0').join(' '),123]])assert.throws(()=>parseLinuxStart(stat,pid));
 const v={pid:123,start_id:{kind:'linux-proc-start-ticks',value:987},profile_path:'/private/tmp/p',executable:'/private/tmp/c'};assert.equal(validIdentity(v),true);
 for(const bad of [{...v,pid:0},{...v,pid:true},{...v,start_id:{kind:'linux-proc-start-ticks',value:-1}},{...v,profile_path:'relative'},{...v,extra:1}])assert.equal(validIdentity(bad),false);
 assert.equal(validIdentity({...v,start_id:{kind:'darwin-ps-lstart',value:'Fri Oct 30 20:00:00 2026'}}),true);
 assert.equal(normalClose({closeSent:true,exitObserved:true,closeObserved:true,exitCode:0,signal:null}),true);
 for(const bad of [{closeSent:false,exitObserved:true,closeObserved:true,exitCode:0,signal:null},{closeSent:true,exitObserved:true,closeObserved:false,exitCode:0,signal:null},{closeSent:true,exitObserved:true,closeObserved:true,exitCode:null,signal:'SIGTERM'}])assert.equal(normalClose(bad),false);
 process.exit(0);
}
if (process.argv[2]==='--probe' && process.argv[3]==='viewport') {
 let called;await setDesktopViewport(async(method,params)=>{called={method,params}});assert.deepEqual(called,{method:'Emulation.setDeviceMetricsOverride',params:desktopMetrics});assertDesktopViewport({width:1280,height:900,deviceScaleFactor:1});assert.throws(()=>assertDesktopViewport({width:756,height:469,deviceScaleFactor:1}));assert.throws(()=>assertDesktopViewport({width:1280,height:900,deviceScaleFactor:2}));process.exit(0);
}
const isPipeProbe=process.argv[2]==='--probe' && process.argv[3]==='pipes';
if (isPipeProbe) {
 const script=`const {spawn}=require('node:child_process');const c=spawn(process.execPath,['-e','setTimeout(()=>{},1800)'],{stdio:['ignore','ignore',2,3,4]});c.unref();process.stdout.write(String(c.pid),()=>process.exit(0))`;let descendantPid;
 async function exercise(source,expectedCode,expectedSignal){
  const owned=spawn(process.execPath,['-e',source],{stdio:['ignore','pipe','pipe','pipe','pipe']});const pending=new Map();let exit=false,closed=false,exitCode=null,signal=null,stdout='';
  owned.stdout.on('data',chunk=>stdout+=chunk.toString());
  owned.stderr.on('data',()=>{});owned.stdio[4].on('data',()=>{});owned.stdio[3].on('error',()=>{});owned.stdio[4].on('error',()=>{});
  const rejected=new Promise(resolve=>{const timer=setTimeout(()=>resolve('timer-fired'),30000);pending.set(1,{timer,reject:error=>resolve(error.message)})});
  owned.on('exit',(code,sig)=>{exit=true;exitCode=code;signal=sig;retireOwnedCdp(owned,pending,Error('owned child exited'))});
  owned.on('close',()=>{closed=true});
  for(let i=0;i<100&&!closed;i++)await delay(10);
  assert.equal(exit,true);assert.equal(closed,true);assert.equal(exitCode,expectedCode);assert.equal(signal,expectedSignal);assert.equal(await rejected,'owned child exited');assert.equal(pending.size,0);
  assert.equal(normalClose({closeSent:true,exitObserved:exit,closeObserved:closed,exitCode,signal}),expectedCode===0&&expectedSignal===null);
  assert.equal(acceptableClose({closeSent:true,exitObserved:exit,closeObserved:closed,exitCode,signal},true),false);
  for(const i of [2,3,4])assert.equal(owned.stdio[i].destroyed,true);
  if(source===script){descendantPid=Number(stdout);assert.ok(Number.isSafeInteger(descendantPid)&&descendantPid>0);assert.doesNotThrow(()=>process.kill(descendantPid,0),'owned descendant must still be alive when real close is observed');}
 }
 async function exerciseSpawnError(){
  const owned=spawn('/__d03_owned_probe_missing__/node',[],{stdio:['ignore','ignore','pipe','pipe','pipe']});const pending=new Map();let errorSeen=false,closeSeen=false,exitSeen=false;
  const rejected=new Promise(resolve=>{const timer=setTimeout(()=>resolve('timer-fired'),30000);pending.set(1,{timer,reject:error=>resolve(error.code)})});
  for(const i of [2,3,4])owned.stdio[i].on('error',()=>{});
  owned.on('error',error=>{errorSeen=true;retireOwnedCdp(owned,pending,error)});owned.on('exit',()=>{exitSeen=true});owned.on('close',()=>{closeSeen=true});
  for(let i=0;i<100&&!closeSeen;i++)await delay(10);assert.equal(errorSeen,true);assert.equal(closeSeen,true);assert.equal(exitSeen,false);assert.equal(await rejected,'ENOENT');assert.equal(pending.size,0);assert.equal(normalClose({closeSent:false,exitObserved:exitSeen,closeObserved:closeSeen,exitCode:null,signal:null}),false);
 }
 try{await exercise(script,0,null);await exercise('process.exit(7)',7,null);await exercise("process.kill(process.pid,'SIGTERM')",null,'SIGTERM');await exerciseSpawnError()}
 finally{ // The first owned descendant exits naturally; the probe never signals it.
  await delay(2100);
 }
 if(descendantPid){let status='';try{status=execFileSync('ps',['-p',String(descendantPid),'-o','stat='],{encoding:'utf8'}).trim()}catch{}assert.ok(!status||status.startsWith('Z'),'owned descendant must have exited naturally');}
 console.log('owned pipe close, exit failure and signal cases verified');
}
if (!isPipeProbe) {
const [port,out,chrome]=process.argv.slice(2);
if (!port || !out || !chrome) throw Error('explicit loopback port, owned output and Chrome executable required');
const base=`http://127.0.0.1:${port}`;
const outputDir=await realpath(out),executable=await realpath(chrome);await mkdir(join(outputDir,'ui-profile'),{mode:0o700});const profilePath=await realpath(join(outputDir,'ui-profile'));
const child=spawn(executable,['--headless=new','--no-first-run','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',`--user-data-dir=${profilePath}`,'--remote-debugging-pipe','about:blank'],{stdio:['ignore','ignore','pipe','pipe','pipe']});
let seq=0,buffer='',stderr='',exited=false,closed=false,exitCode=null,exitSignal=null,uiChromeIdentity=null,closeSent=false,transportError=false;const pending=new Map();child.stderr.on('data',x=>stderr+=x.toString());child.stderr.on('error',error=>{transportError=true;stderr+=error.message});child.on('exit',(code,signal)=>{exited=true;exitCode=code;exitSignal=signal;retireOwnedCdp(child,pending,Error('owned UI Chrome exited'))});child.on('close',()=>{closed=true});child.on('error',error=>{transportError=true;stderr+=error.message;retireOwnedCdp(child,pending,error)});
child.stdio[4].on('data',chunk=>{buffer+=chunk.toString();let end;while((end=buffer.indexOf('\0'))>=0){const message=JSON.parse(buffer.slice(0,end));buffer=buffer.slice(end+1);const p=pending.get(message.id);if(p){pending.delete(message.id);clearTimeout(p.timer);message.error?p.reject(Error(JSON.stringify(message.error))):p.resolve(message.result)}}});
child.stdio[3].on('error',error=>{transportError=true;stderr+=error.message;for(const p of pending.values()){clearTimeout(p.timer);p.reject(error)}pending.clear()});
child.stdio[4].on('error',error=>{transportError=true;stderr+=error.message;for(const p of pending.values()){clearTimeout(p.timer);p.reject(error)}pending.clear()});
const send=(method,params={},sessionId)=>new Promise((resolve,reject)=>{const id=++seq,timer=setTimeout(()=>{pending.delete(id);reject(Error('CDP timeout '+method))},10000);pending.set(id,{resolve,reject,timer});child.stdio[3].write(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})})+'\0',error=>{if(error){transportError=true;const p=pending.get(id);if(p){pending.delete(id);clearTimeout(p.timer);p.reject(error)}}else if(method==='Browser.close')closeSent=true})});
process.once('SIGTERM',()=>{process.exitCode=1;void send('Browser.close').catch(()=>{})});
let cmd,ev;
try {
 if(!Number.isSafeInteger(child.pid)||child.pid<1||exited)throw Error('owned UI Chrome PID unavailable');
 const start=await startId(child.pid);uiChromeIdentity={pid:child.pid,start_id:start,profile_path:profilePath,executable};
 if(!validIdentity(uiChromeIdentity)||exited||JSON.stringify(await startId(child.pid))!==JSON.stringify(start))throw Error('owned UI Chrome identity changed');
 await writeFile(join(outputDir,'ui-chrome-live.json'),JSON.stringify(uiChromeIdentity,null,2),{flag:'wx',mode:0o600});
 const browserVersion=await send('Browser.getVersion');const {targetId}=await send('Target.createTarget',{url:'about:blank'}),{sessionId}=await send('Target.attachToTarget',{targetId,flatten:true});cmd=(method,params={})=>send(method,params,sessionId);
 await setDesktopViewport(cmd);await cmd('Network.enable');await cmd('Network.setCookie',{name:'d03-fixture',value:'owner',url:base});await cmd('Page.enable');await cmd('Page.navigate',{url:base+'/'});
 ev=async expression=>{const x=await cmd('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(x.exceptionDetails)throw Error('evaluate failed '+JSON.stringify(x.exceptionDetails));return x.result.value};
 const wait=async(expr,label)=>{for(let i=0;i<300;i++){const v=await ev(expr);if(v)return v;await delay(100)}throw Error('timeout '+label)};
 const button=t=>`[...document.querySelectorAll('button')].find(x=>x.textContent===${JSON.stringify(t)})`;
 const rect=async expression=>ev(`(()=>{const e=${expression};if(!e||e.disabled)return null;e.scrollIntoView({block:'center',inline:'center'});const r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2,h=document.elementFromPoint(x,y);return h===e||e.contains(h)?{x,y}:null})()`);
 const click=async expression=>{let xy;for(let i=0;i<40&&!xy;i++){xy=await rect(expression);if(!xy)await delay(100)}if(!xy)throw Error('control not hit-testable '+expression);await cmd('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...xy});await cmd('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...xy})};
 const post=async(path,body)=>ev(`fetch(${JSON.stringify(base+'/api/features/'+path)},{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(${JSON.stringify(body)})}).then(async r=>({status:r.status,body:await r.json()}))`);
 const inspect=async()=>{const r=await post('browser_fixture/control',{operation:'inspect'});assert.equal(r.status,200);return r.body};
 const agent=async()=>{const r=await post('browser_fixture/control',{operation:'agent-key'});assert.equal(r.status,200);return r.body};
 const shot=async name=>{const r=await cmd('Page.captureScreenshot',{format:'png'});await writeFile(join(out,name+'.png'),Buffer.from(r.data,'base64'))};
 await wait('window.ui26?.ready','normal shell');const uiViewport=await ev('({width:innerWidth,height:innerHeight,deviceScaleFactor:devicePixelRatio})');assertDesktopViewport(uiViewport);const discovery=await ev(`fetch('/api/context').then(r=>r.json()).then(c=>({server:c.features,client:window.ui26.mounted,failed:window.ui26.failed,sessions:c.auth.allowed_sessions,generic:document.querySelector('#shell-status')?.textContent==='Feature route is not mounted'?1:0}))`);assert.ok(discovery.server.includes('browser_runtime'));assert.ok(discovery.client.includes('browser_runtime'));assert.deepEqual(discovery.failed,[]);assert.equal(discovery.generic,0);assert.equal(discovery.sessions.length,1);const fixtureSession=discovery.sessions[0];assert.ok(fixtureSession.startsWith('ui26_'));
 const initial=await inspect();assert.equal(initial.captures,0);
 const entrySelectors={panel:`document.querySelector('#pbtn')`,enterprise:button('企业')};
 const entryVisible=async name=>ev(`(()=>{const e=${entrySelectors[name]};if(!e||e.disabled)return false;const r=e.getBoundingClientRect(),x=(r.left+r.right)/2,y=(r.top+r.bottom)/2;if(r.width<=0||r.height<=0||x<0||x>=innerWidth||y<0||y>=innerHeight)return false;const h=document.elementFromPoint(x,y);return h===e||e.contains(h)})()`);
 await enterEnterprise({visible:entryVisible,click:name=>click(entrySelectors[name]),waitVisible:async name=>{for(let i=0;i<100;i++){if(await entryVisible(name))return;await delay(100)}throw Error('entry control not hit-testable '+name)}});
 await wait(`${button('打开预览')} != null`,'normal producer');assert.equal((await inspect()).captures,0);
 await click(button('打开预览'));await wait(`document.querySelector('img[alt="浏览器预览"]')?.src.startsWith('blob:')`,'actual preview');const image=`document.querySelector('img[alt="浏览器预览"]')`;
 await wait(`${image}?.naturalWidth===800 && ${image}?.naturalHeight===600`,'decoded PNG');const decoded=await ev(`(()=>{const i=${image};return {width:i.naturalWidth,height:i.naturalHeight}})()`);assert.deepEqual(decoded,{width:800,height:600});const opened=await inspect();assert.equal(opened.captures,1);
 const blob=await ev(`${image}.src`),digest=await ev(`fetch(${JSON.stringify(blob)}).then(r=>r.arrayBuffer()).then(async b=>[...new Uint8Array(await crypto.subtle.digest('SHA-256',b))].map(x=>x.toString(16).padStart(2,'0')).join(''))`);assert.equal(digest,opened.last_digest);await shot('actual-preview');
 await click(button('接管控制'));await wait(`document.body.innerText.includes('confirmed · self · 代际')`,'self control');const denied=await agent();assert.equal(denied.outcome,'denied');assert.equal(denied.code,'BROWSER_DENIED');assert.equal((await inspect()).input,'');await click(button('刷新画面'));await wait(`${image}?.src.startsWith('blob:')`,'post-takeover frame');
 const clickTarget=async box=>{const xy=await ev(`(()=>{const i=${image};i.scrollIntoView({block:'start'});const r=i.getBoundingClientRect(),x=r.x+(${box.x}+${box.width}/2)*r.width/800,y=r.y+(${box.y}+${box.height}/2)*r.height/600;return document.elementFromPoint(x,y)===i?{x,y}:null})()`);assert.ok(xy,'target preview point must be visible and hit-testable');await cmd('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...xy});await cmd('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...xy})};
 await clickTarget(opened.button_rect);for(let i=0;i<50&&(await inspect()).button!=='clicked';i++)await delay(100);assert.equal((await inspect()).button,'clicked');await wait(`!document.querySelector('[aria-label="浏览器按键"]')?.disabled`,'first input completion');await clickTarget(opened.input_rect);await wait(`!document.querySelector('[aria-label="浏览器按键"]')?.disabled`,'focus completion');await click(`document.querySelector('[aria-label="浏览器按键"]')`);await cmd('Input.insertText',{text:'A'});await click(button('发送按键'));for(let i=0;i<50&&(await inspect()).input!=='a';i++)await delay(100);assert.equal((await inspect()).input.toLowerCase(),'a');await shot('human-control');
 await click(button('释放控制'));await wait(`document.body.innerText.includes('confirmed · agent · 代际')`,'agent control');assert.equal((await agent()).outcome,'success');assert.equal((await inspect()).input.toLowerCase(),'ax');await click(button('关闭预览'));const closed=await inspect();await delay(11000);assert.equal((await inspect()).captures,closed.captures);assert.equal(await ev(`fetch(${JSON.stringify(blob)}).then(()=>true,()=>false)`),false);
 const a=(await post('browser_runtime/open',{session_id:fixtureSession})).body,b=(await post('browser_runtime/open',{session_id:fixtureSession})).body;const first=(await post('browser_runtime/takeover',{handle:a.handle,generation:a.generation})).body;const second=(await post('browser_runtime/takeover',{handle:b.handle,generation:first.generation})).body;assert.equal((await post('browser_runtime/disconnect',{handle:a.handle,generation:first.generation})).status,409);const other=await post('browser_runtime/status',{handle:b.handle});assert.equal(other.body.control,'self');assert.equal(other.body.generation,second.generation);assert.equal((await post('browser_runtime/disconnect',{handle:b.handle,generation:second.generation})).body.released,true);
 assert.equal((await post('browser_runtime/open',{session_id:'unapproved'})).status,403);assert.equal((await post('browser_runtime/open',{session_id:fixtureSession,actor:'forged'})).status,400);const beforeExpiry=await inspect();
 const exp=(await post('browser_runtime/open',{session_id:fixtureSession})).body,owner=(await post('browser_runtime/takeover',{handle:exp.handle,generation:exp.generation})).body;await delay(31500);const expired=await post('browser_runtime/status',{handle:exp.handle});assert.equal(expired.status,410);const afterExpiry=await inspect();assert.ok(afterExpiry.ref>owner.generation);assert.equal(afterExpiry.captures,beforeExpiry.captures);
 const anon=await fetch(base+'/api/features/browser_runtime/context',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:fixtureSession})});assert.equal(anon.status,401);const wrong=await fetch(base+'/api/features/browser_runtime/context',{method:'POST',headers:{'Content-Type':'application/json','Cookie':'d03-fixture=other'},body:JSON.stringify({session_id:fixtureSession})});assert.equal(wrong.status,403);const wrongProfile=await fetch(base+'/api/features/browser_runtime/context',{method:'POST',headers:{'Content-Type':'application/json','Cookie':'d03-fixture=profile-other'},body:JSON.stringify({session_id:fixtureSession})});assert.equal(wrongProfile.status,401);
 if(exited||!validIdentity(uiChromeIdentity)||JSON.stringify(await startId(child.pid))!==JSON.stringify(uiChromeIdentity.start_id))throw Error('owned UI Chrome identity changed before receipt');
 await writeFile(join(out,'browser-result.json'),JSON.stringify({status:'SCOPED_CONTROLLED_PASS',uiChromePid:child.pid,uiChromeIdentity,uiViewport,uiChromeVersion:browserVersion.product,nodeVersion:process.version,discovery,preview:{width:800,height:600,digest,capturesAtOpen:opened.captures},agentDenied:denied.code,staleDisconnect:409,expired:expired.status,anonymous:anon.status,wrongPrincipal:wrong.status,wrongProfile:wrongProfile.status,physicalInput:true,noCapturesAfterClose:true,capturesAfterClose:closed.captures,syntheticIdentity:true,humanVisualApproval:false},null,2));
} catch(error) {console.error(error.stack);process.exitCode=1;if(cmd)try{const x=await cmd('Page.captureScreenshot',{format:'png'});await writeFile(join(out,'failure.png'),Buffer.from(x.data,'base64'))}catch{}}
finally {
 if(!exited)try{await send('Browser.close')}catch{}
 if(!closed)await new Promise(resolve=>{const timer=setTimeout(()=>{child.removeListener('close',done);resolve()},15000);function done(){clearTimeout(timer);resolve()}child.once('close',done);if(closed)done()});
 const cleanup={identity:uiChromeIdentity,closeSent,exitObserved:exited,closeObserved:closed,exitCode,signal:exitSignal};cleanup.normal=acceptableClose(cleanup,transportError);
 await writeFile(join(outputDir,'ui-chrome-close.json'),JSON.stringify(cleanup,null,2),{mode:0o600});
 if(!cleanup.normal){console.error('owned UI Chrome close unconfirmed; profile retained',JSON.stringify(cleanup));process.exitCode=1}
 await writeFile(join(outputDir,'ui-chrome.stderr'),stderr);
}
}
