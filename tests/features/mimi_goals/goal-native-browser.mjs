#!/usr/bin/env node
// Reuses I0 native-browser-check.mjs CDP mechanics; no chat send substitute.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {readSync, closeSync} from 'node:fs';
import {mkdir, mkdtemp, readFile, writeFile} from 'node:fs/promises';
import {parseArgs} from 'node:util';
import path from 'node:path';
const {values:a}=parseArgs({options:{'base-url':{type:'string'},'token-fd':{type:'string'},out:{type:'string'},'model-mode':{type:'string'},'ui-input':{type:'string'},'backend-input':{type:'string'},'timeout-ms':{type:'string',default:'120000'}}});
const base=new URL(a['base-url']);
assert(['http:','https:'].includes(base.protocol)&&base.pathname==='/'&&!base.username&&!base.password&&!base.search&&!base.hash);
assert(['LOCAL_MODEL_HTTP_FIXTURE','C0_SELECTED_LIVE_MODEL'].includes(a['model-mode']));
assert(a['ui-input']&&a['backend-input']&&a.out);
const fd=Number(a['token-fd']);assert(Number.isInteger(fd)&&fd>=3);
let token;const bytes=Buffer.alloc(129);let n=0;
try{while(n<bytes.length){assert.equal(readSync(fd,bytes,n,1,null),1);if(bytes[n++]===10)break;}assert.equal(bytes[n-1],10);token=bytes.subarray(0,n-1).toString();}finally{bytes.fill(0);closeSync(fd);}
assert(/^[A-Za-z0-9_-]{24,128}$/.test(token));
const out=path.resolve(a.out);await mkdir(out,{recursive:true});
const profile=await mkdtemp('/tmp/u23-a2-chrome-');
const env=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));
const chrome=spawn(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',[
 '--headless=new','--incognito','--no-first-run','--no-default-browser-check','--disable-background-networking',
 '--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints',
 '--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=0',
 '--user-data-dir='+profile,'--proxy-server=http://127.0.0.1:9','--proxy-bypass-list=127.0.0.1;localhost','about:blank'],
 {env,stdio:'ignore'});
const delay=ms=>new Promise(r=>setTimeout(r,ms));
let socket,cdp,evaluate,failure;const checks=[],exceptions=[],turns=[],sends=[];
const timeout=Number(a['timeout-ms']);assert(Number.isInteger(timeout)&&timeout>=1000&&timeout<=300000);
async function wait(test,label){const end=Date.now()+timeout;while(Date.now()<end){if(await test())return;await delay(100);}throw Error('timeout: '+label);}
function check(name,actual){checks.push({name,status:actual?'PASS':'FAIL'});assert(actual,name);}
async function api(route,body){return evaluate(`(async()=>{const r=await fetch(${JSON.stringify(route)},${body?JSON.stringify({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}):'{}'});const j=await r.json();if(!r.ok)throw Error('API '+r.status+' '+JSON.stringify(j));return j})()`);}
try{
 let port;await wait(async()=>{try{port=(await readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0];return !!port;}catch{return false;}},'isolated Chrome');
 const pages=await(await fetch('http://127.0.0.1:'+port+'/json/list')).json();
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 let id=0;const pending=new Map();
 socket.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(Error('CDP '+m.error.code)):p.resolve(m.result);}
  else if(m.method==='Runtime.exceptionThrown')exceptions.push({text:m.params.exceptionDetails.text});
  else if(m.method==='Network.requestWillBeSent'){const r=m.params.request,u=new URL(r.url);if(r.method==='POST'&&u.origin===base.origin&&/\/chat\/stream$/.test(u.pathname))sends.push({path:u.pathname});}
  else if(m.method==='Fetch.requestPaused'){const {requestId,request}=m.params,allowed=new URL(request.url).origin===base.origin;cdp(allowed?'Fetch.continueRequest':'Fetch.failRequest',allowed?{requestId}:{requestId,errorReason:'BlockedByClient'}).catch(()=>{});}
 });
 cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
 evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;};
 await cdp('Runtime.enable');await cdp('Page.enable');await cdp('Network.enable');
 await cdp('Fetch.enable',{patterns:[{urlPattern:'http://*'},{urlPattern:'https://*'}]});
 const cookie=await cdp('Network.setCookie',{name:'ui26_test_session',value:token,url:base.origin+'/',httpOnly:true,secure:base.protocol==='https:',sameSite:'Strict'});assert(cookie.success);token=undefined;
 await cdp('Page.navigate',{url:base.origin+'/'});
 await wait(()=>evaluate('window.ui26?.ready===true'),'initial app readiness');
 check('actual app mounts all 25 frontend features',await evaluate('window.ui26.mounted.length===25&&window.ui26.failed.length===0'));
 for(const [index,sid] of ['session-a','session-b'].entries()){
  const supports=index===0;
  const beforeHistory=await api('/api/features/target_role/sessions/'+sid+'/messages');
  check(sid+' begins empty',beforeHistory.data.length===0);
  const caps=await api('/api/features/gu_injection/sessions/'+sid+'/capabilities');
  check(sid+' actual trusted UI capability',caps.capabilities.supports_ui===supports);
  const title=supports?'U23 synthetic goal: discuss two hours':'U23 synthetic text-only goal: choose two hours';
  const step=supports?'Generate one valid mimi-ui block using the supplied catalog: Slider named hours, label Hours, integer range 1 to 8, initial value 2; Button turn text exactly Use {hours} hours. Discuss only; do not call tools.':'Discuss Hours=2 with range 1 to 8 and current checklist progress in ordinary text. Offer an explicit suggested reply Use 2 hours, text to copy, and explain interactive controls require the panel. No pretend buttons, markup, scripts, or external actions.';
  let receipt=await api('/api/features/mimi_goals/command',{operation:'create_goal',args:{title,first_step:'Synthetic preparation already done',request_key:'u23-a2-create-'+sid}});
  assert(receipt.applied);let goal=receipt.goal;
  receipt=await api('/api/features/mimi_goals/command',{operation:'set_step_done',args:{goal_id:goal.goal_id,step_id:goal.steps[0].step_id,done:true,expected_version:goal.version,request_key:'u23-a2-done-'+sid}});assert(receipt.applied);goal=receipt.goal;
  receipt=await api('/api/features/mimi_goals/command',{operation:'append_step',args:{goal_id:goal.goal_id,title:step,expected_version:goal.version,request_key:'u23-a2-step-'+sid}});assert(receipt.applied);goal=receipt.goal;
  await evaluate(`window.ui26.ctx.dispatch('goals:refresh',{}).then(()=>true)`);
  await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:${JSON.stringify(sid)}}).then(()=>true)`);
  await evaluate(`window.ui26.ctx.dispatch('goal',{id:${JSON.stringify(goal.goal_id)}}).then(()=>true)`);
  await evaluate(`window.__u23Events=[];window.__u23Errors=[];window.ui26.ctx.on('goals:advanced',e=>window.__u23Events.push({goal_id:e.goal_id,version:e.version,session_id:e.session_id,run_id:e.run_id,status:e.status}));window.ui26.ctx.on('shell:error',e=>window.__u23Errors.push({action:e.action,code:e.error.code,message:e.error.message}));true`);
  const countBefore=sends.length;
  // The ONLY send trigger: the actual rendered production push-goal button.
  check(sid+' actual push-goal button present',await evaluate(`!!document.querySelector('[data-act="push-goal"][data-id="${goal.goal_id}"]')`));
  await evaluate(`document.querySelector('[data-act="push-goal"][data-id="${goal.goal_id}"]').click();true`);
  await wait(()=>evaluate('window.__u23Events.length>0||window.__u23Errors.length>0'),'goal native receipt');
  const events=await evaluate('window.__u23Events'),errors=await evaluate('window.__u23Errors');
  assert.deepEqual(errors,[]);check(sid+' U23 receipt has original native session and run',events.length===1&&events[0].session_id===sid&&!!events[0].run_id);
  const history=await api('/api/features/target_role/sessions/'+sid+'/messages');
  const users=history.data.filter(m=>m.role==='user'),assistants=history.data.filter(m=>m.role==='assistant');
  check(sid+' exactly one saved native user plus assistant',users.length===1&&assistants.length===1&&history.data.length===2);
  check(sid+' canonical native assistant identity',assistants[0].native_message_identity?.session_id===sid&&String(assistants[0].native_message_identity?.message_id)===String(assistants[0].id));
  check(sid+' both native identities bind original session and completed receipt run',history.data.every(m=>m.session_id===sid&&m.native_message_identity?.origin_session_id===sid&&m.native_message_identity?.session_id===sid&&m.native_message_identity?.run_id===events[0].run_id&&m.native_message_identity?.run_status==='completed'&&String(m.native_message_identity?.message_id)===String(m.id)));
  const snapshot=JSON.parse(users[0].content.split('\n').slice(1).join('\n'));
  const expected={goal_id:goal.goal_id,version:goal.version,title:goal.title,sub:goal.sub,steps:goal.steps.map(({step_id,title,position,done})=>({step_id,title,position,done}))};
  check(sid+' actual native user contains complete exact goal snapshot',JSON.stringify(snapshot)===JSON.stringify(expected));
  const after=(await api('/api/features/mimi_goals/goal?goal_id='+goal.goal_id)).goal;
  check(sid+' goal aggregate/version/completion unchanged',JSON.stringify(after)===JSON.stringify(goal)&&after.steps[0].done&&!after.steps[1].done);
  const record=(await api('/api/features/gu_renderer/blocks?session_id='+sid+'&message_id='+assistants[0].id)).record;
  if(supports){
   check('production U13 accepts native model block',record.native_identity==='verified'&&record.blocks.length>0&&record.blocks.every(b=>b.valid&&b.actions_enabled));
   check('actual browser Slider/Button render',await evaluate('!!document.querySelector("[data-gu-slider]:not(:disabled)")&&!!document.querySelector("[data-act=gu-btn]:not(:disabled)")'));
  }else{
   const text=assistants[0].content;
   check('unsupported UI output is meaningful ordinary text',!text.includes('```')&&!/<\/?(?:Card|Slider|Button|App|script)\b/i.test(text)&&/2/.test(text)&&/1/.test(text)&&/8/.test(text)&&/reply|回复|答复/i.test(text)&&/panel|面板/i.test(text));
   check('unsupported UI creates no actionable U13 blocks',record.blocks.length===0);
  }
  const journal=await evaluate(`JSON.parse(sessionStorage.getItem('ui26:mimi_goals:advances:'+JSON.stringify([window.ui26.ctx.auth.principal,window.ui26.ctx.auth.profile])))`);
  check(sid+' journal contains native receipt',journal.some(([k,v])=>JSON.parse(k)[2]===goal.goal_id&&v.receipt?.session_id===sid&&v.receipt?.run_id===events[0].run_id));
  const other=index===0?'session-b':'session-a';const otherBefore=await api('/api/features/target_role/sessions/'+other+'/messages');
  check(sid+' other session unchanged by this send',otherBefore.data.length===(index===0?0:2));
  const shot=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(path.join(out,sid+'.png'),Buffer.from(shot.data,'base64'));
  await cdp('Page.reload');await wait(()=>evaluate('window.ui26?.ready===true'),'journal reload');
  await evaluate(`window.ui26.ctx.dispatch('chat:open',{session_id:${JSON.stringify(sid)}}).then(()=>true)`);
  await evaluate(`window.ui26.ctx.dispatch('goal',{id:${JSON.stringify(goal.goal_id)}}).then(()=>true)`);
  await evaluate(`document.querySelector('[data-act="push-goal"][data-id="${goal.goal_id}"]').click();true`);
  await delay(1000);
  const reread=await api('/api/features/target_role/sessions/'+sid+'/messages');
  check(sid+' reload and same snapshot click do not send another turn',sends.length===countBefore+1&&JSON.stringify(reread)===JSON.stringify(history));
  const final=(await api('/api/features/mimi_goals/goal?goal_id='+goal.goal_id)).goal;
  check(sid+' reload Core readback unchanged',JSON.stringify(final)===JSON.stringify(goal));
  turns.push({session_id:sid,goal_before:goal,goal_after:final,native_history:history,receipt:events[0],capabilities:caps,record});
 }
 check('no browser runtime exceptions',exceptions.length===0);
}catch(e){failure=e.message;}
finally{
 token=undefined;if(socket)socket.close();
 if(chrome.exitCode===null){chrome.kill('SIGINT');await Promise.race([new Promise(r=>chrome.once('exit',r)),delay(3000)]);if(chrome.exitCode===null)chrome.kill('SIGTERM');}
 const report={status:failure?'FAIL':'PASS',boundary:a['model-mode'],inputs:{ui:a['ui-input'],backend:a['backend-input']},checks,turns,sends,exceptions,failure,profile};
 await writeFile(path.join(out,'browser-report.json'),JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({status:report.status,checks:checks.length,failure,out}));
 if(failure)process.exitCode=1;
}
