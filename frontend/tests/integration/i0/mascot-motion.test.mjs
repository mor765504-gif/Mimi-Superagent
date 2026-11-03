import test from 'node:test';
import assert from 'node:assert/strict';
import { mountMascotMotion } from '../../../web/shell/mascot-motion.js';
test('motion follows runtime media/visibility, limits target and releases listeners',()=>{
 const keys=['matchMedia','document','IntersectionObserver','MutationObserver','requestAnimationFrame','cancelAnimationFrame','innerHeight','innerWidth'];
 const saved=new Map(keys.map(k=>[k,Object.getOwnPropertyDescriptor(globalThis,k)]));
 const classes=()=>{const s=new Set();return {toggle(k,on){on?s.add(k):s.delete(k)},remove(k){s.delete(k)},contains:k=>s.has(k)}};
 const media=new EventTarget();media.matches=false;
 const doc=new EventTarget();doc.hidden=false;
 const root=new EventTarget();root.inert=false;root.classList=classes();
 let cancels=0,jumps=0,offscreen=false,frame,intersection;
 const styles=new Map(),target={};
 const mascot={classList:classes(),style:{setProperty:(k,v)=>styles.set(k,v),removeProperty:k=>styles.delete(k)},getBoundingClientRect:()=>({width:100,height:96,left:10,right:110,top:offscreen?-200:10,bottom:offscreen?-104:106}),contains:t=>t===target,querySelector:()=>({animate(){jumps++;return {cancel(){cancels++}}}})};
 root.querySelector=selector=>selector==='#thread .hero .mimi'?mascot:null;
 try{
  Object.assign(globalThis,{matchMedia:()=>media,document:doc,innerHeight:800,innerWidth:1200,requestAnimationFrame:fn=>{frame=fn;return 1},cancelAnimationFrame:()=>{frame=null},IntersectionObserver:class{constructor(fn){intersection=fn}observe(){}unobserve(){}disconnect(){}},MutationObserver:class{observe(){}disconnect(){}}});
  const stop=mountMascotMotion(root);
  intersection([{target:mascot,isIntersecting:true,intersectionRatio:1}]);
  const move=()=>{const e=new Event('pointermove');Object.assign(e,{clientX:300,clientY:200});root.dispatchEvent(e);frame?.();};
  move();assert.ok(styles.has('--lx'));
  root.dispatchEvent(new Event('click'));assert.equal(jumps,0);
  const click=new Event('click');Object.defineProperty(click,'target',{value:target});root.dispatchEvent(click);assert.equal(jumps,1);
  media.matches=true;media.dispatchEvent(new Event('change'));assert.equal(cancels,1);assert.equal(styles.size,0);assert.ok(root.classList.contains('motion-paused'));move();assert.equal(styles.size,0);
  media.matches=false;media.dispatchEvent(new Event('change'));move();assert.ok(styles.size>0);
  doc.hidden=true;doc.dispatchEvent(new Event('visibilitychange'));assert.equal(styles.size,0);assert.ok(root.classList.contains('motion-paused'));
  doc.hidden=false;doc.dispatchEvent(new Event('visibilitychange'));root.dispatchEvent(click);move();assert.equal(jumps,2);assert.equal(mascot.getBoundingClientRect().top,10);offscreen=false;intersection([{target:mascot,isIntersecting:false,intersectionRatio:0}]);assert.equal(mascot.classList.contains('motion-active'),false);move();assert.equal(styles.size,0);assert.equal(cancels,2);
  offscreen=false;intersection([{target:mascot,isIntersecting:true,intersectionRatio:1}]);stop();move();assert.equal(styles.size,0);root.dispatchEvent(click);assert.equal(jumps,2);
 }finally{for(const [k,d]of saved)d?Object.defineProperty(globalThis,k,d):delete globalThis[k];}
});
