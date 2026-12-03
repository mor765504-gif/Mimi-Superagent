import test from 'node:test';import assert from 'node:assert/strict';
import {deflateSync} from 'node:zlib';
import {createBrowserPort,frameBytes} from '../../../../web/shared/browser_runtime/port.js';
import {mountBrowser} from '../../../../web/shared/browser_runtime/preview.js';
const tick=()=>new Promise(r=>setImmediate(r));
const state=(generation=1,control='agent',status='confirmed')=>({version:'browser-ui/1',handle:'opaque',generation,control,status,viewport:{width:200,height:100}});
function fixture(){const calls=[],timers=new Map();let id=0;class E{constructor(doc){this.ownerDocument=doc;this.children=[];this.listeners={};this.style={};this.disabled=false;this.value=''}append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}setAttribute(){}removeAttribute(k){delete this[k]}addEventListener(k,f){this.listeners[k]=f}getBoundingClientRect(){return {left:10,top:20,width:100,height:50}}click(e={}){if(!this.disabled)this.listeners.click?.(e)}}const d={documentElement:{lang:'zh'},events:{},addEventListener(k,f){this.events[k]=f},removeEventListener(k){delete this.events[k]}};d.createElement=()=>new E(d);d.defaultView={Blob,URL:{createObjectURL:()=>{calls.push(['createURL']);return 'blob:test'},revokeObjectURL:u=>calls.push(['revoke',u])},setInterval:f=>{timers.set(++id,f);return id},clearInterval:i=>timers.delete(i)};const root=new E(d);let current=state();const port={open:async()=>{calls.push(['open']);return current},frame:async(h,g)=>{calls.push(['frame',h,g]);return {state:current,bytes:new Uint8Array([1])}},takeover:async()=>{calls.push(['takeover']);return current=state(2,'self')},release:async()=>{calls.push(['release']);return current=state(3,'agent')},status:async()=>current,renew:async()=>{calls.push(['renew']);return current},input:async(h,g,e)=>{calls.push(['input',h,g,e]);return current},disconnect:async(h,g)=>{calls.push(['disconnect',h,g]);return {released:true}}};const dispose=mountBrowser(root,{port});return {root,calls,timers,port,dispose};}
test('default closed, explicit frame, takeover, scaled input and disposal',async()=>{const f=fixture(),[,open,close,refresh,take,release,,input,key,img]=f.root.children;assert.deepEqual(f.calls,[]);assert.equal(f.timers.size,0);open.click();await tick();assert.deepEqual(f.calls.slice(0,2),[['open'],['frame','opaque',1]]);assert.equal(f.timers.size,1);assert.equal(key.disabled,true);take.click();await tick();assert.equal(key.disabled,false);img.click({clientX:60,clientY:45});await tick();assert.deepEqual(f.calls.find(c=>c[0]==='input'),['input','opaque',2,{kind:'click',x:100,y:50}]);input.value='Enter';key.click();await tick();assert.ok(f.calls.some(c=>c[3]?.key==='Enter'));release.click();await tick();assert.equal(key.disabled,true);close.click();await tick();assert.equal(f.timers.size,0);assert.ok(f.calls.some(c=>c[0]==='disconnect'&&c[2]===3));f.dispose()});
test('late open after disposal is disconnected without frames or timer',async()=>{const f=fixture();let done;f.port.open=()=>new Promise(r=>{done=r});f.root.children[1].click();f.dispose();done(state());await tick();assert.deepEqual(f.calls,[['disconnect','opaque',1]]);assert.equal(f.timers.size,0)});
test('late frame after disposal cannot resurrect image',async()=>{const f=fixture();let done;f.port.frame=()=>new Promise(r=>{done=r});f.root.children[1].click();await tick();f.dispose();done({state:state(),bytes:new Uint8Array([1])});await tick();assert.equal(f.root.children.length,0);assert.ok(f.calls.some(c=>c[0]==='disconnect'));assert.ok(!f.calls.some(c=>c[0]==='revoke'))});
test('failed control request disables input and never retries',async()=>{const f=fixture();f.root.children[1].click();await tick();f.port.takeover=async()=>{throw Error('denied')};f.root.children[4].click();await tick();assert.equal(f.root.children[8].disabled,true);assert.match(f.root.children[0].textContent,/未确认/g);f.dispose()});
test('port validates context, state and bounded PNG',async()=>{const calls=[],raw=new Uint8Array([137,80,78,71,13,10,26,10,0,0,0,13,73,72,68,82,0,0,0,200,0,0,0,100]),b64=btoa(String.fromCharCode(...raw));let response={state:state(),frame:{mime:'image/png',data_base64:b64,width:200,height:100}};const p=createBrowserPort(async(path,opts)=>{calls.push([path,opts.body]);return response},'s');assert.equal((await p.frame('opaque',1)).bytes.length,24);response.frame.width=201;await assert.rejects(p.frame('opaque',1));assert.throws(()=>frameBytes({}));assert.equal(calls[0][1].generation,1)});
test('late takeover after disposal disconnects returned generation and never restores controls',async()=>{const f=fixture();f.root.children[1].click();await tick();let finish;f.port.takeover=()=>new Promise(r=>{finish=r});f.root.children[4].click();f.dispose();finish(state(2,'self'));await tick();assert.deepEqual(f.calls.filter(c=>c[0]==='disconnect'),[['disconnect','opaque',1],['disconnect','opaque',2]]);assert.equal(f.root.children.length,0);assert.equal(f.timers.size,0)});
test('active lease renews without taking periodic frames',async()=>{const f=fixture();f.root.children[1].click();await tick();const timer=[...f.timers.values()][0];timer();await tick();assert.equal(f.calls.filter(c=>c[0]==='renew').length,1);assert.equal(f.calls.filter(c=>c[0]==='frame').length,1);f.dispose()});
test('incorrect generation or malformed image cannot restore a frame',async()=>{const raw=new Uint8Array([137,80,78,71,13,10,26,10,0,0,0,13,73,72,68,82,0,0,0,200,0,0,0,100]),b64=btoa(String.fromCharCode(...raw));let response={state:state(2),frame:{mime:'image/png',data_base64:b64,width:200,height:100}};const p=createBrowserPort(async()=>response,'s');await assert.rejects(p.frame('opaque',1),/失效/);response={state:state(),frame:{mime:'image/png',data_base64:b64+'=',width:200,height:100}};await assert.rejects(p.frame('opaque',1),/无效/)});
test('late status cannot reenable control after close',async()=>{const f=fixture();f.root.children[1].click();await tick();let finish;f.port.status=()=>new Promise(r=>{finish=r});f.root.children[6].click();f.root.children[2].click();finish(state(2,'self'));await tick();assert.equal(f.root.children[8].disabled,true);assert.equal(f.timers.size,0);assert.ok(f.calls.some(c=>c[0]==='disconnect'&&c[2]===2));f.dispose()});
test('old generation status cannot roll current control backward',async()=>{const f=fixture();f.root.children[1].click();await tick();f.root.children[4].click();await tick();f.port.status=async()=>state(1,'self');f.root.children[6].click();await tick();assert.equal(f.root.children[8].disabled,true);assert.match(f.root.children[0].textContent,/未确认/g);f.dispose()});
function namedViewportHTTP({frameWidth=200,frameHeight=100,statusWidth=200}={}) {
 const calls=[],opened={...state(1,'self'),viewport:{width:200,height:100}};
 const png=(width,height)=>{const chunk=(name,data)=>{const type=Buffer.from(name),header=Buffer.alloc(4),crc=Buffer.alloc(4);header.writeUInt32BE(data.length);let n=0xffffffff;for(const byte of Buffer.concat([type,data])){n^=byte;for(let i=0;i<8;i++)n=(n>>>1)^((n&1)?0xedb88320:0)}crc.writeUInt32BE((n^0xffffffff)>>>0);return Buffer.concat([header,type,data,crc])};const ihdr=Buffer.alloc(13);ihdr.writeUInt32BE(width,0);ihdr.writeUInt32BE(height,4);ihdr[8]=8;ihdr[9]=6;return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',ihdr),chunk('IDAT',deflateSync(Buffer.alloc((width*4+1)*height))),chunk('IEND',Buffer.alloc(0))]).toString('base64')};
 const port=createBrowserPort(async(path,opts)=>{calls.push([path,opts.body]);if(path.endsWith('/open'))return opened;if(path.endsWith('/frame'))return {state:{...opened,viewport:{width:frameWidth,height:frameHeight}},frame:{mime:'image/png',data_base64:png(frameWidth,frameHeight),width:frameWidth,height:frameHeight}};if(path.endsWith('/status'))return {...opened,viewport:{width:statusWidth,height:100}};if(path.endsWith('/input'))return opened;if(path.endsWith('/disconnect'))return {released:true};throw Error('unexpected')},'session');return {port,calls};
}
test('198 frame viewport mismatch rejects before URL or input and closes owned lease',async()=>{const f=fixture(),h=namedViewportHTTP({frameWidth:100});Object.assign(f.port,h.port);f.root.children[1].click();await tick();const img=f.root.children[9];assert.equal(img.src,undefined);assert.ok(!f.calls.some(c=>c[0]==='createURL'));img.click({clientX:60,clientY:45});await tick();assert.ok(!h.calls.some(c=>c[0].endsWith('/input')));assert.deepEqual(h.calls.filter(c=>c[0].endsWith('/disconnect')).map(c=>c[1]),[{handle:'opaque',generation:1}]);assert.equal(f.timers.size,0);f.dispose()});
test('198 changed state viewport clears image and blocks input',async()=>{const f=fixture(),h=namedViewportHTTP({statusWidth:100});Object.assign(f.port,h.port);f.root.children[1].click();await tick();const img=f.root.children[9];assert.equal(img.src,'blob:test');f.root.children[6].click();await tick();assert.equal(img.src,undefined);assert.equal(f.root.children[8].disabled,true);img.click({clientX:60,clientY:45});await tick();assert.ok(!h.calls.some(c=>c[0].endsWith('/input')));f.dispose();await tick();assert.deepEqual(h.calls.filter(c=>c[0].endsWith('/disconnect')).map(c=>c[1]),[{handle:'opaque',generation:1}])});
test('198 matching viewport through real client keeps exact scaled click',async()=>{const f=fixture(),h=namedViewportHTTP();Object.assign(f.port,h.port);f.root.children[1].click();await tick();assert.equal(f.root.children[9].src,'blob:test');f.root.children[9].click({clientX:60,clientY:45});await tick();assert.deepEqual(h.calls.find(c=>c[0].endsWith('/input'))[1],{handle:'opaque',generation:1,kind:'click',x:100,y:50});f.dispose()});
test('198 changed viewport on newer takeover retires exact returned lease',async()=>{const f=fixture();f.root.children[1].click();await tick();f.port.takeover=async()=>({...state(2,'self'),viewport:{width:100,height:100}});f.root.children[4].click();await tick();assert.equal(f.root.children[9].src,undefined);assert.equal(f.root.children[8].disabled,true);assert.ok(f.calls.some(c=>c[0]==='disconnect'&&c[2]===2));f.dispose()});
test('198 a new open can establish a different viewport',async()=>{const f=fixture();let opens=0;f.port.open=async()=>({...state(1,'agent'),handle:'handle'+(++opens),viewport:{width:opens===1?200:100,height:100}});f.port.frame=async(h,g)=>({state:{...state(g,'agent'),handle:h,viewport:{width:h==='handle1'?200:100,height:100}},bytes:new Uint8Array([1])});f.root.children[1].click();await tick();assert.equal(f.root.children[9].src,'blob:test');f.root.children[2].click();f.root.children[1].click();await tick();assert.equal(f.root.children[9].src,'blob:test');assert.equal(opens,2);f.dispose()});

test('198 height mismatch is rejected before any object URL',async()=>{const f=fixture(),h=namedViewportHTTP({frameHeight:99});Object.assign(f.port,h.port);f.root.children[1].click();await tick();assert.equal(f.root.children[9].src,undefined);assert.ok(!f.calls.some(c=>c[0]==='createURL'));assert.deepEqual(h.calls.filter(c=>c[0].endsWith('/disconnect')).map(c=>c[1]),[{handle:'opaque',generation:1}]);f.dispose()});
test('198 later mismatched frame removes old image and blocks clicks',async()=>{const f=fixture(),good=namedViewportHTTP(),bad=namedViewportHTTP({frameWidth:100});Object.assign(f.port,good.port);f.root.children[1].click();await tick();const img=f.root.children[9];assert.equal(img.src,'blob:test');f.port.frame=bad.port.frame;f.root.children[3].click();await tick();assert.equal(img.src,undefined);assert.ok(f.calls.some(c=>c[0]==='revoke'));assert.equal(f.root.children[8].disabled,true);img.click({clientX:60,clientY:45});await tick();assert.ok(!good.calls.some(c=>c[0].endsWith('/input')));f.dispose()});

test('language switch preserves key draft, controls and pending lease without requests',async()=>{const f=fixture();const d=f.root.ownerDocument;f.root.children[7].value='draft';const before=f.calls.length,input=f.root.children[7];d.documentElement.lang='en';d.events['mimi:language']();assert.equal(f.root.children[7],input);assert.equal(input.value,'draft');assert.equal(f.calls.length,before);assert.equal(f.root.children[1].textContent,'Open preview');d.documentElement.lang='zh';d.events['mimi:language']();assert.equal(f.root.children[1].textContent,'打开预览');f.dispose();assert.equal(d.events['mimi:language'],undefined)});
test('browser status failure is localized without changing backend diagnostic',async()=>{const f=fixture();f.root.children[1].click();await tick();f.port.status=async()=>{throw Error('synthetic backend detail')};f.root.children[6].click();await tick();const heading=f.root.children[0];assert.match(heading.textContent,/未确认/);assert.match(heading.textContent,/synthetic backend detail/);const before=f.calls.length;f.root.ownerDocument.documentElement.lang='en';f.root.ownerDocument.events['mimi:language']();assert.match(heading.textContent,/Unknown/);assert.match(heading.textContent,/Error detail \(original\): synthetic backend detail/);assert.equal(f.calls.length,before);f.dispose()});
test('WP-1E preserves root.children[0..10], sets semantic classes, brwState/brwMore datasets, and openBrowserPreview',async()=>{
 const {openBrowserPreview}=await import('../../../../web/shared/browser_runtime/preview.js');
 const calls=[];
 class RichEl{
  constructor(tag,doc){this.tagName=tag.toUpperCase();this.ownerDocument=doc;this.children=[];this.listeners={};this.style={};this.disabled=false;this.value='';this.dataset={};this.attributes={};this._classes=new Set();this.classList={add:(...xs)=>xs.forEach(x=>this._classes.add(x)),contains:x=>this._classes.has(x)};}
  set className(v){this._className=v;this._classes=new Set(String(v).split(/\s+/).filter(Boolean));}
  get className(){return [...this._classes].join(' ');}
  append(...x){this.children.push(...x)}
  replaceChildren(...x){this.children=x}
  setAttribute(k,v){this.attributes[k]=String(v)}
  getAttribute(k){return this.attributes[k]??null}
  removeAttribute(k){delete this[k];delete this.attributes[k]}
  addEventListener(k,f){this.listeners[k]=f}
  removeEventListener(k){delete this.listeners[k]}
  getBoundingClientRect(){return {left:0,top:0,width:200,height:100}}
  click(e={}){if(!this.disabled)this.listeners.click?.(e)}
 }
 const doc={documentElement:{lang:'zh'},events:{},addEventListener(k,f){this.events[k]=f},removeEventListener(k){delete this.events[k]}};
 doc.createElement=tag=>new RichEl(tag,doc);
 doc.createElementNS=(_ns,tag)=>new RichEl(tag,doc);
 doc.defaultView={Blob,URL:{createObjectURL:()=>'blob:wp1e',revokeObjectURL(){}},setInterval:()=>1,clearInterval(){}};
 const root=new RichEl('div',doc);
 let cur=state(1,'agent');
 const port={
  open:async()=>{calls.push('open');return cur},
  frame:async()=>({state:cur,bytes:new Uint8Array([1])}),
  takeover:async()=>cur=state(2,'self'),
  release:async()=>cur=state(3,'agent'),
  status:async()=>cur,
  renew:async()=>cur,
  input:async()=>cur,
  disconnect:async()=>({released:true}),
 };
 const dispose=mountBrowser(root,{port});
 assert.equal(root.classList.contains('brw-preview-root'),true);
 assert.deepEqual(root.children.slice(0,10).map(el=>el.className),[
  'brw-heading','brw-btn-open','brw-btn-close','brw-btn-refresh','brw-btn-take',
  'brw-btn-release','brw-btn-check','brw-key-input','brw-btn-key','brw-canvas'
 ]);
 assert.equal(root.children[10].tagName,'CANVAS');
 const more=root.children[11];
 assert.equal(more.className,'brw-btn-more');
 assert.equal(more.type,'button');
 assert.equal(more.textContent,'···');
 assert.equal(more.getAttribute('aria-expanded'),'false');
 assert.equal(more.getAttribute('aria-label'),'更多浏览器操作');
 doc.documentElement.lang='en';doc.events['mimi:language']();
 assert.equal(more.getAttribute('aria-label'),'More browser controls');
 assert.equal(root.dataset.brwState,'closed');
 assert.equal(root.dataset.brwMore,'false');
 more.click();
 assert.equal(root.dataset.brwMore,'true');
 assert.equal(more.getAttribute('aria-expanded'),'true');
 more.click();
 assert.equal(root.dataset.brwMore,'false');
 assert.equal(more.getAttribute('aria-expanded'),'false');
 assert.equal(openBrowserPreview(root),true);
 await tick();await tick();
 assert.deepEqual(calls,['open']);
 assert.equal(root.dataset.brwState,'agent');
 root.children[4].click();await tick();
 assert.equal(root.dataset.brwState,'self');
 root.children[5].click();await tick();
 assert.equal(root.dataset.brwState,'agent');
 root.children[2].click();await tick();
 assert.equal(root.dataset.brwState,'closed');
 dispose();
 assert.equal(root.__mimiBrowserOpen,undefined);
});

test('multi-char input sends type_text, named/chord keys send key, and bounded settle + autoRefreshMs polling work cleanly',async()=>{
 const calls=[],timeouts=new Map();let nextTimeout=0;
 class E{constructor(doc){this.ownerDocument=doc;this.children=[];this.listeners={};this.style={};this.disabled=false;this.value='';this.dataset={};this.attributes={};this._classes=new Set();this.classList={add:(...xs)=>xs.forEach(x=>this._classes.add(x)),contains:x=>this._classes.has(x)};}append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}setAttribute(k,v){this.attributes[k]=String(v)}removeAttribute(k){delete this[k];delete this.attributes[k]}addEventListener(k,f){this.listeners[k]=f}removeEventListener(k){delete this.listeners[k]}getBoundingClientRect(){return {left:0,top:0,width:200,height:100}}click(e={}){if(!this.disabled)this.listeners.click?.(e)}}
 const d={documentElement:{lang:'zh'},events:{},addEventListener(k,f){this.events[k]=f},removeEventListener(k){delete this.events[k]}};
 d.createElement=()=>new E(d);
 d.defaultView={Blob,URL:{createObjectURL:()=>'blob:t',revokeObjectURL(){}},setInterval:()=>1,clearInterval(){},setTimeout:(fn,ms)=>{const id=++nextTimeout;timeouts.set(id,{fn,ms});return id},clearTimeout:id=>timeouts.delete(id)};
 const root=new E(d);let current=state(1,'self');
 const port={
  open:async()=>{calls.push(['open']);return current},
  frame:async(h,g)=>{calls.push(['frame',h,g]);return {state:current,bytes:new Uint8Array([1])}},
  takeover:async()=>current,
  release:async()=>current,
  status:async()=>current,
  renew:async()=>current,
  input:async(h,g,e)=>{calls.push(['input',h,g,e]);return current},
  disconnect:async()=>({released:true}),
 };
 const dispose=mountBrowser(root,{port});
 const [,open,close,,,,,input,key,img]=root.children;
 open.click();await tick();await tick();
 assert.equal(calls.filter(c=>c[0]==='frame').length,1);
 // Periodic repaint polling scheduled at default 2000ms
 const periodic=[...timeouts.entries()].filter(([,v])=>v.ms===2000);
 assert.equal(periodic.length,1);
 const [periodicId,periodicEntry]=periodic[0];
 timeouts.delete(periodicId);
 await periodicEntry.fn();
 assert.equal(calls.filter(c=>c[0]==='frame').length,2);
 // Multi-char text uses type_text; chords/named keys use key
 input.value='北京国贸';key.click();await tick();await tick();
 assert.deepEqual(calls.find(c=>c[0]==='input'),['input','opaque',1,{kind:'type_text',text:'北京国贸'}]);
 input.value='Control+A';key.click();await tick();await tick();
 assert.deepEqual(calls.filter(c=>c[0]==='input')[1],['input','opaque',1,{kind:'key',key:'Control+A'}]);
 input.value='1+2';key.click();await tick();await tick();
 assert.deepEqual(calls.filter(c=>c[0]==='input')[2],['input','opaque',1,{kind:'type_text',text:'1+2'}]);
 // Post-action settle pulls scheduled at +650ms and +1600ms
 const settle650=[...timeouts.entries()].find(([,v])=>v.ms===650);
 const settle1600=[...timeouts.entries()].find(([,v])=>v.ms===1600);
 assert.ok(settle650);assert.ok(settle1600);
 const beforeSettleFrames=calls.filter(c=>c[0]==='frame').length;
 timeouts.delete(settle650[0]);await settle650[1].fn();
 timeouts.delete(settle1600[0]);await settle1600[1].fn();
 assert.equal(calls.filter(c=>c[0]==='frame').length,beforeSettleFrames+2);
 // Click schedules settle pulls and stop() cancels pending timers
 img.click({clientX:50,clientY:25});await tick();await tick();
 assert.ok([...timeouts.values()].some(v=>v.ms===650));
 close.click();await tick();
 assert.equal(timeouts.size,0);
 dispose();

 // autoRefreshMs: 0 disables periodic polling even when setTimeout exists
 const t2=new Map();let id2=0;
 d.defaultView.setTimeout=(fn,ms)=>{const id=++id2;t2.set(id,{fn,ms});return id};
 d.defaultView.clearTimeout=id=>t2.delete(id);
 const root2=new E(d);
 const dispose2=mountBrowser(root2,{port,pointerOptions:{autoRefreshMs:0}});
 root2.children[1].click();await tick();await tick();
 assert.equal([...t2.values()].filter(v=>v.ms===2000).length,0);
 dispose2();

 // port.navigate posts {session_id, url} to /api/features/browser_runtime/navigate
 const navCalls=[];
 const realPort=createBrowserPort(async(path,opts)=>{navCalls.push([path,opts.body]);return {ok:true};},'sess-nav');
 await realPort.navigate('https://map.qq.com/?type=search');
 assert.deepEqual(navCalls,[['/api/features/browser_runtime/navigate',{session_id:'sess-nav',url:'https://map.qq.com/?type=search'}]]);
});
