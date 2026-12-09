// Isolated native Chrome + existing PR4 shell host. No provider/model/runtime execution.
// Synthetic DOM states cover decoration; snapshot fixtures are not live run evidence.
import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,writeFile,readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import path from 'node:path';
const out=path.resolve(process.env.UI26_EVIDENCE_DIR || await mkdtemp('/tmp/mimi-motion-evidence-'));
await mkdir(out,{recursive:true});
for(const file of ['../../../STOP_REQUESTED','../../../control/STOP_REQUESTED','../../control/STOP_REQUESTED',`${process.env.HOME}/.control-plane/failover/STOP_REQUESTED`,`${process.env.HOME}/.control-plane/STOP_REQUESTED`]) {
 try {await readFile(file);throw Error('STOP_REQUESTED: '+file);} catch(e){if(e.code!=='ENOENT')throw e;}
}
const inertOnly=process.argv.includes('--inert-only');
const children=[],logs=[],checks=[];let socket, frameSession;
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const start=(cmd,args)=>{const p=spawn(cmd,args,{stdio:['ignore','pipe','pipe']});children.push(p);const log={cmd,output:''};logs.push(log);p.stdout.on('data',b=>log.output+=b);p.stderr.on('data',b=>log.output+=b);p.on('error',e=>log.output+=e);return p;};
const waitURL=async url=>{for(let n=0;n<120;n++){try{const r=await fetch(url);if(r.ok)return await r.json();}catch{}await delay(100);}throw Error('timeout '+url);};
let seq=0;const pending=new Map();
const cdp=(method,params={},sessionId)=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})}));});
const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression:expression.includes('await ')?`(async()=>{${expression}})()`:expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
const check=async(name,expression)=>{const observed=await evaluate(expression);checks.push({name,observed});assert.equal(observed,true,name);};
const until=async expression=>{for(let n=0;n<120;n++){if(await evaluate(expression))return;await delay(50);}throw Error('timeout '+expression);};
const media=async reduced=>{await cdp('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:reduced?'reduce':'no-preference'}]});if(frameSession)await cdp('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:reduced?'reduce':'no-preference'}]},frameSession);await delay(120);};
try {
 start(process.env.UI26_PYTHON||'python3',['tests/integration/i0/shell_prototype_host.py','--port','18264']);
 await waitURL('http://127.0.0.1:18264/api/health');
 const profile=await mkdtemp('/tmp/mimi-motion-chrome-');
 start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','--remote-debugging-port=18269',`--user-data-dir=${profile}`,'about:blank']);
 await waitURL('http://127.0.0.1:18269/json/version');
 const tabs=await waitURL('http://127.0.0.1:18269/json/list');socket=new WebSocket(tabs.find(t=>t.type==='page').webSocketDebuggerUrl);
 await new Promise((r,j)=>{socket.addEventListener('open',r,{once:true});socket.addEventListener('error',j,{once:true});});
 socket.addEventListener('message',e=>{const m=JSON.parse(e.data),p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}});
 await cdp('Page.enable');await cdp('Runtime.enable');
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.addScriptToEvaluateOnNewDocument',{source:`
 window.motionFrames={pending:new Set(),count:0};
 const raf=window.requestAnimationFrame.bind(window),caf=window.cancelAnimationFrame.bind(window);
 window.requestAnimationFrame=fn=>{let id;id=raf(t=>{motionFrames.pending.delete(id);if(fn.name==='step')motionFrames.count++;fn(t);});if(fn.name==='step')motionFrames.pending.add(id);return id;};
 window.cancelAnimationFrame=id=>{motionFrames.pending.delete(id);caf(id);};
 window.motionListeners=[];
 const add=EventTarget.prototype.addEventListener,remove=EventTarget.prototype.removeEventListener;
 const tracked=(target,type)=>type==='visibilitychange'||(type==='change'&&target instanceof MediaQueryList);
 EventTarget.prototype.addEventListener=function(type,fn,opts){if(tracked(this,type))motionListeners.push({target:this,type,fn});return add.call(this,type,fn,opts);};
 EventTarget.prototype.removeEventListener=function(type,fn,opts){if(tracked(this,type)){const i=motionListeners.findIndex(x=>x.target===this&&x.type===type&&x.fn===fn);if(i>=0)motionListeners.splice(i,1);}return remove.call(this,type,fn,opts);};
 window.motionObserved=new Set();const IO=IntersectionObserver;
 window.IntersectionObserver=class extends IO{targets=new Set();observe(el){this.targets.add(el);motionObserved.add(this);return super.observe(el)}unobserve(el){this.targets.delete(el);if(!this.targets.size)motionObserved.delete(this);return super.unobserve(el)}disconnect(){this.targets.clear();motionObserved.delete(this);return super.disconnect()}};
 window.scrollCalls=[];const scroll=Element.prototype.scrollIntoView;
 Element.prototype.scrollIntoView=function(options){scrollCalls.push({id:this.id,options});return scroll.call(this,options);};
 `});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18264/'});await until('window.ui26?.ready');
 await evaluate("document.querySelector('#overview-enter')?.click()");await media(false);
 // The real overview makes the already-visible workspace inert without changing IO.
 await evaluate(`window.p=ui26.ctx.prototype;p.set('orgView','graph');p.call('go','org');window.inertLoop=document.createElement('div');inertLoop.className='gu-pend';inertLoop.style='position:fixed;left:20px;top:20px;width:160px';document.querySelector('#app').append(inertLoop);`);
 await until("motionFrames.pending.size===1 && inertLoop.getAnimations()[0]?.playState==='running'");
 // Let the host's initial debounced resize/graph fit settle before comparing state.
 await delay(400);
 await evaluate(`window.inertGraph=document.querySelector('#ograph');window.loopAnimation=inertLoop.getAnimations()[0];window.readMotionState=()=>JSON.stringify({view:p.get('view'),orgView:p.get('orgView'),orgMode:p.get('orgMode'),orgSel:p.get('orgSel'),k:p.get('GR').k,tx:p.get('GR').tx,ty:p.get('GR').ty,draft:document.querySelector('#input').value});window.inertStateBefore=readMotionState();window.inertListenersBefore=motionListeners.length;`);
 await check('inert scenario starts with actual visible graph and running known loop', `!document.hidden && !document.querySelector('#app').inert && inertGraph.getBoundingClientRect().height>0 && motionFrames.pending.size===1 && loopAnimation.playState==='running'`);
 for(let cycle=1;cycle<=2;cycle++) {
  await evaluate(`document.querySelector('#overview-entry').focus();document.querySelector('#overview-entry').click()`);
  await until("document.querySelector('#mimi-overview').open && document.querySelector('#app').inert");
  await delay(120);
  await check(`overview cycle ${cycle} pauses graph scheduling and known loop while document stays visible`, `!document.hidden && document.querySelector('#app').inert && document.querySelector('#mimi-overview').open && motionFrames.pending.size===0 && loopAnimation.playState==='paused'`);
  await evaluate(`window.inertFrameCount=motionFrames.count;window.inertLoopTime=loopAnimation.currentTime`);await delay(150);
  await check(`overview cycle ${cycle} keeps graph callbacks and animation time stopped`, `motionFrames.count===inertFrameCount && loopAnimation.currentTime===inertLoopTime`);
  await evaluate(`document.querySelector('#overview-close').click()`);
  await until("!document.querySelector('#app').inert && motionFrames.pending.size===1 && loopAnimation.playState==='running'");
  await delay(150);
  await check(`overview cycle ${cycle} restores eligible motion, graph/view/draft and focus with no duplicate listener or RAF`, `!document.querySelector('#mimi-overview').open && document.querySelector('#ograph')===inertGraph && readMotionState()===inertStateBefore && document.activeElement===document.querySelector('#overview-entry') && motionFrames.pending.size===1 && motionFrames.count>inertFrameCount && loopAnimation.currentTime>inertLoopTime && motionListeners.length===inertListenersBefore`);
 }
 // A real inert ancestor outside #app must also pause the existing targets.
 await evaluate(`document.body.inert=true`);await delay(100);
 await check('ancestor inert pauses existing graph and known loop', `document.body.inert && !document.querySelector('#app').inert && motionFrames.pending.size===0 && loopAnimation.playState==='paused'`);
 await evaluate(`document.body.inert=false`);await until("motionFrames.pending.size===1 && loopAnimation.playState==='running'");
 await check('ancestor inert removal resumes one graph RAF without adding listeners', `motionFrames.pending.size===1 && motionListeners.length===inertListenersBefore && readMotionState()===inertStateBefore`);
 // Inert inside the watched subtree affects that loop without pausing the graph.
 await evaluate(`inertLoop.inert=true`);await delay(100);
 await check('target inert pauses only its own animation', `loopAnimation.playState==='paused' && motionFrames.pending.size===1`);
 await evaluate(`inertLoop.inert=false`);await until("loopAnimation.playState==='running'");
 await evaluate(`inertLoop.remove()`);
 if(!inertOnly) {
 // Actual legacy proposal action path, preserving the selected proposal and focus.
 await evaluate(`window.p=ui26.ctx.prototype;p.call('go','org');p.set('orgView','list');p.call('renderThread');window.propId=p.get('PROPOSALS')[0].id;document.querySelector('#input').focus();window.focusBefore=document.activeElement;`);
 for(const reduced of [false,true]) {
  await media(reduced);await evaluate(`p.action ? p.action('org-prop',{id:propId}) : ui26.ctx.dispatch('org-prop',{id:propId})`);
  await check(`shell proposal scroll ${reduced?'instant':'smooth'} with destination/focus`, `scrollCalls.at(-1).id==='prop-'+propId && scrollCalls.at(-1).options.behavior==='${reduced?'instant':'smooth'}' && scrollCalls.at(-1).options.block==='center' && document.activeElement===focusBefore`);
 }
 await media(false);
 await evaluate(`p.set('orgView','graph');p.call('renderThread')`);await until('motionFrames.pending.size===1');
 await delay(150);await check('graph flow runs, directed links and keyboard nodes retained',`motionFrames.count>1 && document.querySelectorAll('#ogflow .gp').length>0 && document.querySelectorAll('.gn2[tabindex]').length>0 && document.querySelectorAll('.gl').length>0`);
 await evaluate(`window.graphNode=document.querySelector('#ograph .gn2');p.set('orgSel',null);graphNode.focus();graphNode.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));`);
 await check('graph keyboard navigation still selects its node',`p.get('orgSel')===graphNode.dataset.id`);
 await media(true);await check('live media change cancels graph RAF', 'motionFrames.pending.size===0');
 await media(false);await until('motionFrames.pending.size===1');
 await evaluate(`window.graph=document.querySelector('#ograph');graph.style.transform='translateY(20000px)'`);await delay(180);
 await check('offscreen graph cancels scheduling', 'motionFrames.pending.size===0');
 await evaluate(`graph.style.transform=''`);await until('motionFrames.pending.size===1');
 await cdp('Page.setWebLifecycleState',{state:'frozen'});await cdp('Page.setWebLifecycleState',{state:'active'});await delay(100);
 await check('actual hidden document cancels graph RAF','document.hidden && motionFrames.pending.size===0');
 await cdp('Page.bringToFront');await cdp('Emulation.setFocusEmulationEnabled',{enabled:true});await until('!document.hidden && motionFrames.pending.size===1');
 await evaluate(`graph.remove()`);await delay(120);await check('disconnected graph stops scheduling','motionFrames.pending.size===0');
 // Known CSS loop families and pseudo-elements, isolated from any real recording/run state.
 await evaluate(`window.fixture=document.createElement('section');fixture.id='motion-fixture';fixture.style='position:fixed;inset:20px;z-index:99999;background:white';fixture.innerHTML='<div class="comp recording"><button class="round recb">recording fixture</button></div><button class="switch">toggle fixture</button><img class="role busy" style="width:30px;height:30px"><span class="av mark" data-mood="working"><i class="mark-dot"></i></span><svg class="conductor" width="40" height="40"><g class="orbit"><circle r="4" cx="10" cy="10"/></g></svg><span class="working"><i></i></span><div class="gu-pend"></div><div class="lanes"><div class="lane" data-born="1"><span class="nd now"></span><span class="sg flow fresh" style="width:120px;flex:none"></span></div></div>';document.querySelector('#app').append(fixture);window.styleOf=(sel,pseudo)=>getComputedStyle(fixture.querySelector(sel),pseudo);`);
 await evaluate(`window.sheet=document.createElement('link');sheet.rel='stylesheet';sheet.href='/web/shared/workshop/lanes.css';document.head.append(sheet)`);await delay(180);
 await check('normal recording and lane pseudo loops animate', `fixture.querySelector('.recb').getBoundingClientRect().width>0 && styleOf('.recb','::before').animationName==='ripple' && styleOf('.nd','::after').animationName==='lpulse' && styleOf('.sg','::before').animationName==='lgrow' && styleOf('.switch','::after').transitionDuration!=='0s'`);
 await media(true);
 await check('running pseudo animations and toggle transition stop on reduced motion', `['::before','::after'].every(x=>styleOf('.recb',x).animationName==='none') && styleOf('.nd','::after').animationName==='none' && styleOf('.sg','::after').animationName==='none' && styleOf('.sg','::before').animationName==='none' && styleOf('.lane').animationName==='none' && styleOf('.switch','::after').transitionDuration==='0s'`);
 await media(false);await delay(150);
 const loops=['.role','.mark-dot','.orbit','.working i','.gu-pend','.nd','.sg'];
 await check('representative autonomous families run onscreen',`${JSON.stringify(loops)}.every(s=>styleOf(s).animationPlayState==='running') && styleOf('.nd','::after').animationPlayState==='running'`);
 await evaluate(`fixture.style.transform='translateY(20000px)'`);await delay(180);
 await check('representative autonomous families pause offscreen including lane pseudos',`${JSON.stringify(loops)}.every(s=>styleOf(s).animationPlayState==='paused') && styleOf('.nd','::after').animationPlayState==='paused' && styleOf('.sg','::after').animationPlayState==='paused'`);
 await evaluate(`fixture.querySelector('.working').append('state still updates');fixture.style.transform=''`);await delay(150);
 await check('onscreen motion resumes and text updates continue',`styleOf('.gu-pend').animationPlayState==='running' && fixture.textContent.includes('state still updates')`);
 await cdp('Emulation.setFocusEmulationEnabled',{enabled:false});await cdp('Page.setWebLifecycleState',{state:'frozen'});await cdp('Page.setWebLifecycleState',{state:'active'});await delay(100);
 await check('known CSS loops pause in actual hidden document',`document.hidden && ${JSON.stringify(loops)}.every(s=>styleOf(s).animationPlayState==='paused')`);
 await cdp('Emulation.setFocusEmulationEnabled',{enabled:true});await delay(150);
 // Beam cleanup: direct utility plus the actual owning feature/event subscription.
 await evaluate(`window.beamModule=await import('/web/shared/workshop/beam.js');window.from=fixture.querySelector('.recb');window.to=fixture.querySelector('.switch');window.makeBeam=(delay=0)=>beamModule.beam(from,to,delay);window.b=makeBeam(1500)`);
 await check('delayed beam exists before cancellation','b?.isConnected===true');await media(true);
 await check('reduced-motion change removes beam immediately','!b.isConnected && !document.querySelector(".beam")');await media(false);
 await evaluate(`b=makeBeam();b.dispatchEvent(new AnimationEvent('animationcancel'))`);await check('animationcancel cleans beam','!b.isConnected');
 await evaluate(`b=makeBeam();from.remove()`);await delay(60);await check('origin removal cleans beam','!b.isConnected');
 await evaluate(`fixture.querySelector('.comp').prepend(from);b=makeBeam();to.remove()`);await delay(60);await check('target removal cleans beam','!b.isConnected');
 await evaluate(`fixture.prepend(to);b=makeBeam();b.addEventListener('animationcancel',e=>e.stopImmediatePropagation(),{capture:true});b.addEventListener('animationend',e=>e.stopImmediatePropagation(),{capture:true});b.style.animation='none'`);await delay(100);await check('event-suppressed beam remains until fallback deadline','b.isConnected');await delay(1250);await check('lost animation event still bounded by lifetime','!b.isConnected');
 await evaluate(`fixture.innerHTML+='<div id="thread"><div class="mine">accepted fixture</div></div>';fixture.querySelector('.lanes').insertAdjacentHTML('afterbegin','<div class="lhead"><i></i></div>');window.workshop=(await import('/web/features/workshop_redo/feature.js')).default;window.listeners=new Map();window.wp={TASKS:[],view:'c0',panelSub:null};window.wctx={auth:{authenticated:true,principal:'motion-fixture'},slots:{'p-body':fixture},prototype:{get:k=>wp[k],set:(k,v)=>wp[k]=v},http:async()=>({tasks:[],attempts:[],events:[],revision:1}),ui:{refresh(){},toast(){}},emit(){},on:(n,f)=>{listeners.set(n,f);return()=>listeners.delete(n)}};window.disposeWorkshop=await workshop.mount(wctx);`);
 // mount refresh renders panel, so supply visible origins/target outside that panel.
 await evaluate(`document.querySelector('#thread').insertAdjacentHTML('beforeend','<div class="mine">isolated accepted message</div>');document.querySelector('#p-body').innerHTML='<div class="lanes"><div class="lhead"><i></i></div></div>';listeners.get('chat:accepted')()`);
 await check('accepted-message event still creates beam','!!document.querySelector(".beam")');
 await evaluate(`disposeWorkshop()`);await check('owning feature disposal removes active beams and subscriptions','!document.querySelector(".beam") && listeners.size===0');
 // Generated srcdoc stays opaque. A fixture-only script reports its own computed CSS.
 await evaluate(`window.renderer=await import('/web/shared/genui/renderer.js');window.frameStyles=[];window.appFrame=document.createElement('iframe');appFrame.sandbox='allow-scripts';window.frameListener=e=>{if(e.source===appFrame.contentWindow&&e.data?.motionFixture)frameStyles.push(e.data.motionFixture)};addEventListener('message',frameListener);appFrame.srcdoc=renderer.guDoc('<style>@keyframes fixtureSpin{to{transform:rotate(360deg)}}.spinner::after{content:"loop";animation:fixtureSpin 2s linear infinite;transition:opacity 2s}</style><p class="spinner">Generated App fixture</p><script>const report=()=>{const s=getComputedStyle(document.querySelector(".spinner"),"::after");parent.postMessage({motionFixture:{animation:s.animationName,transition:s.transitionDuration}},"*")};addEventListener("load",report);matchMedia("(prefers-reduced-motion:reduce)").addEventListener("change",report)</script>');document.body.append(appFrame)`);
 await until('frameStyles.length>0');
 const frameTarget=(await cdp('Target.getTargets')).targetInfos.find(t=>t.type==='iframe' && t.url==='about:srcdoc');
 if(frameTarget)frameSession=(await cdp('Target.attachToTarget',{targetId:frameTarget.targetId,flatten:true})).sessionId;
 await check('generated App pseudo animation runs with normal preference',`frameStyles.at(-1).animation==='fixtureSpin'`);
 await media(true);await until("frameStyles.at(-1).animation==='none'");
 await check('generated App live reduced motion includes pseudo transition',`frameStyles.at(-1).animation==='none' && frameStyles.at(-1).transition==='0s'`);
 await check('iframe sandbox and existing height bridge unchanged',`appFrame.getAttribute('sandbox')==='allow-scripts' && appFrame.srcdoc.includes("gu:'h'") && appFrame.srcdoc.includes('ResizeObserver')`);
 await evaluate(`removeEventListener("message",frameListener);fixture.remove();appFrame.remove()`);frameSession=null;await media(false);
 // Actual org feature mount/action with an explicitly isolated snapshot fixture.
 await evaluate(`window.orgFeature=(await import('/web/features/org_actual/feature.js')).default;window.snapshot={contract_version:'org_actual.v1',source:{kind:'fixture'},registry_version:'fixture-v1',seats:[],proposals:[{proposal_id:'motion-proposal',kind:'fixture',text:'scroll target fixture',operations:[],status:'open'}],decisions:[],history:{source:{kind:'fixture'},counts:[],coverage:{complete:false,status:'partial',ratio:null,intervals:[]},current:{runs:[]},unassigned:[],diagnostics:[]}};window.rt=(await import('/web/shell/runtime.js')).createRuntime({root:document.querySelector('#app'),fixture:true,http:async()=>snapshot,auth:{authenticated:true,principal:'fixture'},ui:{toast(){},refresh(){}}});rt.attachPrototype(p);p.set('orgMode','actual');p.set('view','org');await rt.mount(orgFeature,'org_actual');`);
 for(const reduced of [false,true]) {
  await media(reduced);await evaluate(`document.querySelector('#input').focus();window.orgFocus=document.activeElement;await rt.ctx.dispatch('org-prop',{id:'motion-proposal'})`);
  await check(`actual org proposal action scroll ${reduced?'instant':'smooth'} preserves destination/focus`,`scrollCalls.at(-1).id==='prop-motion-proposal' && scrollCalls.at(-1).options.behavior==='${reduced?'instant':'smooth'}' && scrollCalls.at(-1).options.block==='center' && document.activeElement===orgFocus`);
 }
 await evaluate('rt.dispose()');
 }
 await evaluate('window.dispatchEvent(new Event("pagehide"))');await delay(100);
 await check('shell teardown leaves no graph frame requests','motionFrames.pending.size===0');
 await check('motion media/visibility listeners and intersection targets released','motionListeners.length===0 && motionObserved.size===0');
 await writeFile(path.join(out,'report.json'),JSON.stringify({status:'PASS',scope:inertOnly?'focused inert eligibility; actual overview + existing graph/known loop lifecycle':'isolated native Chrome CSS/DOM motion; no live provider or recording',checks},null,2));console.log(JSON.stringify({status:'PASS',checks:checks.length,out}));
} catch(e) {try{console.error('DOM diagnostics',await evaluate(`JSON.stringify({hidden:document.hidden,frames:motionFrames.pending.size,body:document.body.innerText.slice(-500),inertBefore:window.inertStateBefore,inertAfter:window.readMotionState?.(),focus:document.activeElement?.id,listenersBefore:window.inertListenersBefore,listenersAfter:motionListeners.length,loopTime:window.loopAnimation?.currentTime,pausedTime:window.inertLoopTime,frameCount:motionFrames.count,pausedCount:window.inertFrameCount,graphSame:document.querySelector('#ograph')===window.inertGraph})`));}catch{} await writeFile(path.join(out,'report.json'),JSON.stringify({status:'FAIL',checks,error:e.stack},null,2));console.error(e);process.exitCode=1;}
finally {
 socket?.close();for(const p of children.reverse()) {if(p.exitCode===null){p.kill('SIGTERM');await Promise.race([new Promise(r=>p.once('exit',r)),delay(3000)]);if(p.exitCode===null)p.kill('SIGKILL');}p.stdout.destroy();p.stderr.destroy();}
 await writeFile(path.join(out,'host-logs.json'),JSON.stringify(logs,null,2));
}
