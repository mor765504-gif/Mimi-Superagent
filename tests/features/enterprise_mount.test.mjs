import test from 'node:test';
import assert from 'node:assert/strict';
import {enterpriseFeature} from '../../web/shell/enterprise.js';
import {featureEntries} from '../../web/shell/feature-registry.generated.js';
class Element {
 constructor(doc) { this.ownerDocument=doc; this.children=[]; this.dataset={}; this.textContent=''; }
 append(...nodes) { for (const n of nodes) {n.parent=this; this.children.push(n);} }
 setAttribute() {}
 remove() { if (this.parent) this.parent.children=this.parent.children.filter(x=>x!==this); }
}
const setup=()=>{const doc={}; const root=new Element(doc); doc.createElement=()=>new Element(doc); return {root,fixture:false};};
const texts=n=>[n.textContent,...n.children.flatMap(texts)];
test('registration and live unavailable without implicit fixtures or HTTP', async()=>{
 for(const id of ['enterprise_finance','enterprise_meetings','browser_runtime']) {
  assert.equal(featureEntries.filter(x=>x.id===id).length,1);
  const ctx=setup(); ctx.http=()=>{throw Error('unexpected HTTP');};
  const dispose=await enterpriseFeature(id).mount(ctx);
  assert.ok(texts(ctx.root).some(s=>s.includes('不可用'))); dispose(); assert.equal(ctx.root.children.length,0);
 }
});
test('injected domain mounts receive ports and cleanup; failed module is visible',async()=>{
 const ctx=setup(), calls=[], port={};
 const config={mode:'fixture',materials:port,answers:port,revision:'r1',newKey:()=> 'key',loader:async path=> path.includes('materials') ? {mountMaterials:(root,options)=>{calls.push(options);return {dispose(){calls.push('disposed');}};}} : Promise.reject(Error('missing module'))};
 const dispose=await enterpriseFeature('enterprise_finance',config).mount(ctx);
 assert.deepEqual(calls[0],{mode:'fixture',api:port});
 assert.ok(texts(ctx.root).some(s=>s.includes('missing module')));
 dispose(); assert.equal(calls[1],'disposed'); assert.equal(ctx.root.children.length,0);
});
test('meeting mount forwards the explicit transcript contract and action options',async()=>{
 const ctx=setup(), calls=[], audio={currentTime:0}, port={};
 const config={mode:'fixture',transcripts:port,audio,version:'v1',transcriptId:'t1',actions:port,transcript:{},minutes:[],loader:async path=>path.includes('transcripts')?{mountTranscripts:o=>{calls.push(o);return {dispose(){calls.push('transcript disposed')}}}}:{mountMeetingActions:(root,o)=>{calls.push(o);return {dispose(){calls.push('actions disposed')}}}}};
 const dispose=await enterpriseFeature('enterprise_meetings',config).mount(ctx);
 assert.equal(calls[0].port,port); assert.equal(calls[0].transcriptId,'t1'); assert.equal(calls[1].port,port);
 dispose(); assert.deepEqual(calls.slice(2),['actions disposed','transcript disposed']);
});
