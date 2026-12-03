import test from 'node:test';
import assert from 'node:assert/strict';
import { mountMascotMotion } from '../../../web/shell/mascot-motion.js';
test('motion-pause hook follows reduced-motion, visibility and inert without dango face or eye-tracking',()=>{
 const keys=['matchMedia','document','MutationObserver'];
 const saved=new Map(keys.map(k=>[k,Object.getOwnPropertyDescriptor(globalThis,k)]));
 const classes=()=>{const s=new Set();return {toggle(k,on){on?s.add(k):s.delete(k)},remove(k){s.delete(k)},contains:k=>s.has(k)}};
 const media=new EventTarget();media.matches=false;
 const doc=new EventTarget();doc.hidden=false;
 const root=new EventTarget();root.inert=false;root.classList=classes();
 const styles=new Map();
 const emblem={classList:classes(),style:{setProperty:(k,v)=>styles.set(k,v),removeProperty:k=>styles.delete(k)}};
 root.querySelector=selector=>selector==='#thread .hero .mimi'?emblem:null;
 try{
  Object.assign(globalThis,{matchMedia:()=>media,document:doc,MutationObserver:class{observe(){}disconnect(){}}});
  const stop=mountMascotMotion(root);
  assert.equal(root.classList.contains('motion-paused'),false);
  media.matches=true;media.dispatchEvent(new Event('change'));
  assert.equal(root.classList.contains('motion-paused'),true);
  assert.equal(styles.has('--lx'),false);
  media.matches=false;media.dispatchEvent(new Event('change'));
  assert.equal(root.classList.contains('motion-paused'),false);
  doc.hidden=true;doc.dispatchEvent(new Event('visibilitychange'));
  assert.equal(root.classList.contains('motion-paused'),true);
  doc.hidden=false;doc.dispatchEvent(new Event('visibilitychange'));
  assert.equal(root.classList.contains('motion-paused'),false);
  stop();
  media.matches=true;media.dispatchEvent(new Event('change'));
  assert.equal(root.classList.contains('motion-paused'),false);
 }finally{for(const [k,d]of saved)d?Object.defineProperty(globalThis,k,d):delete globalThis[k];}
});
