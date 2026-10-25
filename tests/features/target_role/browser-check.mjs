import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,writeFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
const out='tests/features/target_role/evidence';await mkdir(out,{recursive:true});
const processes=[],checks=[],exceptions=[];let ws;
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const start=(bin,args)=>{const p=spawn(bin,args,{stdio:['ignore','pipe','pipe'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});processes.push(p);let log='';p.stdout.on('data',b=>log+=b);p.stderr.on('data',b=>log+=b);p.on('error',e=>log+=e.stack);return ()=>log;};
async function ready(url){for(let i=0;i<300;i++){try{if((await fetch(url)).ok)return;}catch{}await delay(200);}throw Error('Not ready: '+url);}
let hostLog,chromeLog;
try{
 hostLog=start('python3.11',['tests/features/target_role/browser_host.py']);await ready('http://127.0.0.1:18310/api/health');
 const profile=await mkdtemp('/tmp/u01-chrome-');
 chromeLog=start(process.env.CHROME_BIN||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless=new','--no-first-run','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--remote-debugging-port=18319','--user-data-dir='+profile,'about:blank']);
 await ready('http://127.0.0.1:18319/json/version');
 const tabs=await(await fetch('http://127.0.0.1:18319/json/list')).json();ws=new WebSocket(tabs.find(x=>x.type==='page').webSocketDebuggerUrl);
 await new Promise((res,rej)=>{ws.onopen=res;ws.onerror=rej;});
 let id=0;const pending=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);};
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});ws.send(JSON.stringify({id:key,method,params}));});
 const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 const check=async(name,expression)=>{let result;for(let i=0;i<40;i++){result=await evaluate(expression);if(result===true)break;await delay(50);}if(result!==true)await writeFile(out+'/failed-dom.txt',await evaluate('document.body.innerText'));assert.equal(result,true,name);checks.push({name,status:'PASS'});};
 const screenshot=async name=>{const r=await cdp('Page.captureScreenshot',{format:'png'});await writeFile(out+'/'+name,Buffer.from(r.data,'base64'));};
 await cdp('Runtime.enable');await cdp('Network.enable');await cdp('Network.setBlockedURLs',{urls:['https://*']});
 await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp('Page.navigate',{url:'http://127.0.0.1:18310/'});
 for(let i=0;i<100;i++){if(await evaluate('window.ui26?.ready===true'))break;await delay(50);}
 await check('actual default feature mounts in native shell',`window.ui26.mounted.includes('target_role') && window.ui26.failed.length===0 && !!document.querySelector('#atlas-img')`);
 await check('native history uses authoritative message IDs',`document.querySelector('[data-message-id="32"]')?.textContent.includes('全文')`);
 await evaluate(`document.querySelector('[data-act="mention-menu"]').click();true`);await delay(80);
 await check('same-name menu retains two distinct stable IDs',`document.querySelector('#menu [data-id="seat-a"]')?.textContent.includes('同名') && document.querySelector('#menu [data-id="seat-b"]')?.textContent.includes('同名')`);
 await evaluate(`document.querySelector('#menu [data-id="seat-b"]').click();document.querySelector('#input').value='browser target test';document.querySelector('#composer').requestSubmit();true`);
 for(let i=0;i<100;i++){if(await evaluate(`document.querySelector('[data-chat-toolbar]')?.textContent.includes('已完成')`))break;await delay(50);}
 await check('real action carries selected seat and run receipt, accepted draft clears',`document.querySelector('#input').value==='' && document.querySelector('[data-chat-toolbar]').textContent.includes('seat-b') && document.querySelector('[data-chat-toolbar]').textContent.includes('run-1') && document.querySelector('[data-message-id="msg-1"]')?.textContent==='全文'`);
 await check('speaker avatar is selected stable seat',`document.querySelector('#thread .grp:last-of-type .who')?.textContent.includes('同名') && document.querySelector('#thread .seatmini use')?.getAttribute('href')==='#d-research'`);
 await screenshot('desktop-target.png');
 await cdp('Page.reload');await delay(100);
 await check('reload restores native history and P1-confirmed target avatar',`window.ui26?.ready===true && document.querySelector('[data-message-id="34"]')?.textContent.includes('全文') && document.querySelector('#thread .grp:last-of-type .who')?.textContent.includes('同名')`);
 await evaluate(`document.querySelector('[data-act="mention-menu"]').click();true`);await delay(60);
 await evaluate(`document.querySelector('#menu [data-id="seat-paused"]').click();document.querySelector('#input').value='retain rejected draft';document.querySelector('#composer').requestSubmit();true`);await delay(180);
 await check('unavailable seat rejection keeps draft and exposes reason',`document.querySelector('#input').value==='retain rejected draft' && document.querySelector('[data-chat-toolbar]').textContent.includes('未派出') && document.querySelector('#shell-status').textContent.includes('paused')`);
 await evaluate(`window.ui26.ctx.dispatch('chat:open-seat',{seat_id:'seat-a'}).then(()=>true)`);await delay(50);
 await check('seat navigation binds stable identity',`window.ui26.ctx.prototype.get('view')==='seat-a'`);
 await cdp('Emulation.setDeviceMetricsOverride',{width:820,height:1180,deviceScaleFactor:1,mobile:false});await delay(60);await screenshot('ipad-target.png');
 await check('iPad native layout remains within viewport',`document.documentElement.scrollWidth<=innerWidth+1`);
 await evaluate(`fetch('/api/features/target_role/test-empty',{method:'POST'}).then(r=>r.json())`);
 await cdp('Page.reload');await delay(100);
 await check('empty native session list keeps creation visible',`window.ui26?.ready===true && document.querySelector('[data-chat-toolbar]')?.textContent.includes('请创建或选择会话') && !!document.querySelector('[data-act="chat:new"]')`);
 await evaluate(`document.querySelector('[data-act="chat:new"]').click();true`);
 await check('new-session action binds actual returned native ID',`document.querySelector('#ident small')?.textContent.includes('snew') && !document.querySelector('#thread').textContent.includes('导师')`);
 assert.deepEqual(exceptions,[]);checks.push({name:'no uncaught browser exceptions',status:'PASS'});
 await writeFile(out+'/browser.json',JSON.stringify({status:'PASS',stage:'actual_I0_host_browser_with_Hermes_fixture_and_real_P1',checks,exceptions},null,2));console.log(JSON.stringify(checks,null,2));
}catch(error){await writeFile(out+'/browser.json',JSON.stringify({status:'FAIL',checks,exceptions,error:error.stack},null,2));console.error(error);process.exitCode=1;}
finally{ws?.close();for(const p of processes.reverse())p.kill('SIGTERM');if(hostLog)await writeFile(out+'/browser-host.log',hostLog());if(chromeLog)await writeFile(out+'/browser-chrome.log',chromeLog());}
