import {guMorph,guDoc,trackControlInteraction} from '../../web/shared/genui/renderer.js';
const host=document.querySelector('#host'),history=document.querySelector('#history');
for(let i=0;i<200;i++){const p=document.createElement('p');p.textContent=`历史 ${i+1}`;history.append(p);}
const release=trackControlInteraction(host);
const reports=[],loads=[],mutations=[];
const historyObserver=new MutationObserver(rows=>mutations.push(...rows));historyObserver.observe(history,{subtree:true,childList:true,attributes:true,characterData:true});
const frame=document.createElement('iframe');frame.className='gu-app';frame.setAttribute('sandbox','allow-scripts');frame.setAttribute('title','文档连续性夹具');
frame.addEventListener('load',()=>loads.push(performance.now()));
// Fixture reports only its own document instance and local counter through the opaque-origin sandbox.
frame.srcdoc=guDoc(`<button id="counter">App 局部计数 0</button><script>
const nonce=crypto.randomUUID();let state=0;const report=()=>parent.postMessage({type:'genui-d-instance',nonce,starts:1,state},'*');
document.querySelector('button').onclick=()=>{state++;document.querySelector('button').textContent='App 局部计数 '+state;report()};
addEventListener('message',e=>{if(e.source===parent&&e.data?.type==='genui-d-ping')report()});report();<\/script>`);
window.addEventListener('message',e=>{const d=e.data;if(e.source===frame.contentWindow&&d?.type==='genui-d-instance'&&typeof d.nonce==='string'&&d.starts===1&&Number.isInteger(d.state))reports.push({nonce:d.nonce,starts:d.starts,state:d.state});});
document.querySelector('#app-slot').append(frame);
const originalWindow=frame.contentWindow;
function patch(text){
 const desired=host.cloneNode(true);desired.querySelector('#tail').textContent=text;
 const ops={};const samples=[];const start=performance.now();guMorph(host,desired,ops,s=>samples.push(s));
 return {ops,ms:performance.now()-start,samples};
}
document.querySelector('#range').addEventListener('input',e=>document.querySelector('output').value=e.target.value);
document.querySelector('#choice').onclick=e=>e.currentTarget.setAttribute('aria-pressed',e.currentTarget.getAttribute('aria-pressed')!=='true');
document.querySelector('#check').onclick=e=>e.currentTarget.setAttribute('aria-checked',e.currentTarget.getAttribute('aria-checked')!=='true');
window.genuiD={ready:true,patch,ping:()=>frame.contentWindow.postMessage({type:'genui-d-ping'},'*'),
 snapshot:()=>({scope:'module fixture, not normal-entry/provider acceptance',historyCount:history.children.length,historyMutations:mutations.length,sameNode:document.querySelector('iframe')===frame,sameWindow:frame.contentWindow===originalWindow,loads:loads.length,reports:[...reports],sandbox:frame.getAttribute('sandbox'),active:document.activeElement?.id,range:document.querySelector('#range').value,editor:document.querySelector('#editor').value}),
 dispose:()=>{release();historyObserver.disconnect();}};
