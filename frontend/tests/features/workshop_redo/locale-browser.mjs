import {spawn} from 'node:child_process';
import {mkdtemp,writeFile,mkdir} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const repo=fileURLToPath(new URL('../../../../',import.meta.url));
const out=path.join(repo,'.local/workshop-copy-browser');await mkdir(out,{recursive:true});
const temp=await mkdtemp(path.join(tmpdir(),'c2-browser-'));
const python=process.env.UI26_PYTHON || 'python3';
const childEnv=Object.fromEntries(['PATH','LANG','LC_ALL','TZ','TMPDIR','UI26_PROFILE_RUNTIME_ROOT'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));childEnv.HOME=temp;childEnv.PYTHONDONTWRITEBYTECODE='1';
const host=spawn(python,[path.join(repo,'frontend/tests/features/workspace_profiles/browser_host.py')],{env:childEnv,stdio:['ignore','pipe','pipe']});
let logs='';host.stderr.on('data',x=>logs+=x);
const delay=ms=>new Promise(r=>setTimeout(r,ms));
let chrome,socket;const checks=[];
try{
 const config=await new Promise((resolve,reject)=>{host.stdout.once('data',x=>resolve(JSON.parse(x.toString().trim())));host.once('exit',c=>reject(Error('host exit '+c+' '+logs)));});
 await writeFile(path.join(out,'fixture-source.json'),JSON.stringify(config,null,2)+'\n');
 const chromeBin=process.env.CHROME_BIN || (process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':'chromium');
 chrome=spawn(chromeBin,['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--password-store=basic','--use-mock-keychain','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','--remote-debugging-port=18439','--user-data-dir='+path.join(temp,'chrome'),'about:blank'],{stdio:'ignore'});
 let pages;for(let i=0;i<100;i++){try{pages=await(await fetch('http://127.0.0.1:18439/json/list')).json();break;}catch{}await delay(100);}
 socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);await new Promise(r=>socket.addEventListener('open',r,{once:true}));
 let id=0;const pending=new Map();socket.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}});
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;pending.set(key,{resolve,reject});socket.send(JSON.stringify({id:key,method,params}));});
 const ev=async expression=>{const r=await cdp('Runtime.evaluate',{expression:'(async()=>{'+expression+'})()',returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 const check=async(name,expr)=>{const result=await ev("return "+expr);checks.push({name,result});if(result!==true)throw Error(name+': '+JSON.stringify(result));};
 const ready=async()=>{for(let i=0;i<160;i++){if(await ev('return Boolean(window.ui26?.ready)'))return;await delay(100);}throw Error('UI not ready');};
 const origin=`http://127.0.0.1:${config.port}`;
 await cdp('Network.enable');await cdp('Network.setCookie',{name:'synthetic',value:'yes',url:origin});
 await cdp('Page.enable');await cdp('Page.navigate',{url:origin});await ready();
 await ev("document.querySelector('#overview-close')?.click()");

 await ev(`window.wsModule=await import('/web/features/workshop_redo/feature.js');window.wsWrites=[];window.wsSnapshot={revision:8,tasks:[{spec:{task_id:'t',goal:'Original goal',dependencies:['dep']},state:'BLOCKED',current_attempt_id:'a'}],attempts:[{task_id:'t',attempt_id:'a',generation:1,state:'UNKNOWN',runner_ref:'runner',result_refs:[]}],events:[],links:[]};window.wsCtx={...ui26.ctx,http:async(url,options)=>{if(options?.method==='POST'){wsWrites.push(options.body);return await new Promise(r=>window.wsResolve=r)}return wsSnapshot}};window.wsCleanup=await wsModule.default.mount(wsCtx);wsCtx.prototype.set('panelSub','tk:t');wsCtx.emit('shell:render-panel',{panelSub:'tk:t',element:document.querySelector('#p-body')})`);
 await ev("document.querySelector('[data-redo-editor]').open=true;window.wsField=document.querySelector('[data-redo-goal]');wsField.value='新的 draft';wsField.focus();wsField.setSelectionRange(1,3);window.pendingRedo=wsModule.default.actions['workshop:redo-revised']({id:'t',element:document.querySelector('[data-redo-editor] .primary')},wsCtx)");
 await check('pending redo and draft are active',"wsWrites.length===1 && document.activeElement===wsField && wsField.value==='新的 draft'");
 await ev("document.querySelector('#overview-entry').click();document.querySelector('#overview-language').click();document.querySelector('#overview-close').click()");
 await check('real language switch updates redo copy without replay or draft loss',"document.documentElement.lang==='en' && wsCtx.prototype.get('panelSub')==='tk:t' && wsWrites.length===1 && document.querySelector('[data-redo-goal]')===wsField && wsField.value==='新的 draft' && wsField.selectionStart===1 && wsField.selectionEnd===3 && document.activeElement===wsField && document.querySelector('[data-redo-editor] summary').textContent==='Redo with a revised approach'");
 await ev("document.querySelector('#overview-entry').click();document.querySelector('#overview-language').click();document.querySelector('#overview-close').click()");
 await check('return to Chinese preserves the pending request and draft',"document.documentElement.lang==='zh-CN' && wsCtx.prototype.get('panelSub')==='tk:t' && wsWrites.length===1 && document.querySelector('[data-redo-goal]')===wsField && wsField.value==='新的 draft' && wsField.selectionStart===1 && wsField.selectionEnd===3 && document.querySelector('[data-redo-editor] summary').textContent==='换思路重派'");
 await ev("wsResolve({status:'pending'});await pendingRedo;wsCleanup()");
 await writeFile(path.join(out,'checks.json'),JSON.stringify({status:'PASS',scope:'actual App/Core with synthetic workshop protocol',checks},null,2));console.log(JSON.stringify({checks}));
}finally{await writeFile(path.join(out,'host.log'),logs);socket?.close();chrome?.kill('SIGTERM');host.kill('SIGTERM');}
