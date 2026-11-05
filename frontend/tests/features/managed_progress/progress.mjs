import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const code=await readFile(new URL('../../../web/features/mimi_profiles/progress.js',import.meta.url),'utf8');
const {installManagedProgress}=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'));
let doc;
class Element {
 constructor(tag=''){this.tag=tag;this.children=[];this.parentElement=null;this._text='';this.dataset={};}
 set textContent(v){this._text=v;this.children=[];} get textContent(){return this._text+this.children.map(x=>x.textContent).join('');}
 setAttribute(){} append(...items){for(const x of items){x.parentElement=this;this.children.push(x);}} replaceChildren(...a){this.children=[];this._text='';this.append(...a);}
 insertBefore(x){this.append(x);} remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(x=>x!==this);this.parentElement=null;}
 contains(x){return x===this || this.children.some(c=>c.contains(x));} focus(){doc.activeElement=this;}
 querySelectorAll(s){const found=[];function walk(e){for(const c of e.children){if(s==='details[data-progress-key]' && c.tag==='details' && c.dataset.progressKey)found.push(c);walk(c);}}walk(this);return found;}
 querySelector(s){return this.children.find(c=>c.tag===s)||null;}
}
const listeners=new Map(),docListeners=new Map();doc={head:new Element(),documentElement:{lang:'en'},createElement:t=>new Element(t),addEventListener:(n,f)=>docListeners.set(n,f),removeEventListener:n=>docListeners.delete(n)};
const parent=new Element(),thread=new Element();parent.append(thread);
let view='mimi',requests=[];const ctx={root:{ownerDocument:doc},slots:{thread},prototype:{get:()=>view},on:(name,fn)=>{listeners.set(name,fn);return()=>listeners.delete(name);},http:(url,options)=>new Promise((resolve,reject)=>requests.push({url,options,resolve,reject}))};
const dispose=installManagedProgress(ctx);const fire=(name,p)=>listeners.get(name)?.(p);const tick=()=>new Promise(r=>setImmediate(r));
fire('chat:session',{view:'mimi',session_id:'first'});assert.equal(requests.length,1);
fire('chat:session',{view:'mimi',session_id:'second'});assert.equal(requests.length,2);
const data={tasks:[{task_id:'second-task',goal:'用户目标 <b>原文</b>',state:'OPEN',waiting_reason:'WAIT_INPUT',results:[{result_id:'invalid-id',current:false,verification:'invalid',receipt_state:'available',summaries:['结果 <script> 原文']}]}]};
requests[1].resolve(data);await tick();
const panel=parent.children.find(x=>x.className==='mimi-progress'),button=panel.children.find(x=>x.tag==='button');
assert.match(parent.textContent,/用户目标 <b>原文<\/b>/);assert.match(parent.textContent,/结果 <script> 原文/);assert.match(parent.textContent,/Historical result · Invalid/);
let details=panel.querySelectorAll('details[data-progress-key]')[0];details.open=false;details.ontoggle();button.focus();button.onclick();requests[2].resolve(data);await tick();
assert.equal(doc.activeElement,button);assert.equal(panel.children.find(x=>x.tag==='button'),button);assert.equal(panel.querySelectorAll('details[data-progress-key]')[0],details);assert.equal(details.open,false);
const n=requests.length;doc.documentElement.lang='zh';docListeners.get('mimi:language')();assert.equal(requests.length,n);assert.equal(doc.activeElement,button);assert.equal(button.textContent,'刷新进度');assert.match(parent.textContent,/用户目标 <b>原文<\/b>/);assert.equal(panel.querySelectorAll('details[data-progress-key]')[0].open,false);
details=panel.querySelectorAll('details[data-progress-key]')[0];details.children[0].focus();doc.documentElement.lang='en';docListeners.get('mimi:language')();assert.equal(doc.activeElement,panel.querySelectorAll('details[data-progress-key]')[0].children[0]);
requests[0].resolve({tasks:[{task_id:'first-task',state:'verified',results:[]}]});await tick();assert.doesNotMatch(parent.textContent,/first-task/);
fire('chat:projection',{view:'a3',session_id:'background'});assert.equal(requests.length,n);
view='a3';fire('shell:view',{id:'a3'});fire('chat:projection',{view:'a3',session_id:'third'});assert.equal(requests.length,n+1);
requests[n].reject(Error('offline'));await tick();assert.match(parent.textContent,/Latest progress is unavailable/);assert.doesNotMatch(parent.textContent,/continues in the background/);
button.onclick();assert.equal(requests.length,n+2);dispose();requests[n+1].resolve({tasks:[{task_id:'late',state:'verified',results:[]}]});await tick();assert.doesNotMatch(parent.textContent,/late/);assert.equal(listeners.size,0);assert.ok(requests.every(x=>!x.options || !x.options.method || x.options.method==='GET'));
console.log('PASS: summaries, selection, unchanged poll focus, locale, errors, and disposal');
