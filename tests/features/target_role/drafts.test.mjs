import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createDrafts} from '../../../web/features/target_role/drafts.js';
const storage=()=>{const data=new Map();return {getItem:k=>data.get(k)??null,setItem:(k,v)=>data.set(k,v)}};
function setup(){let n=0;const disk=storage(),auth={principal:'alice',profile:'default'};return {disk,auth,open:()=>createDrafts(disk,auth,()=>`draft-${++n}`)}}
test('atomic original-attempt insertion survives refresh; explicit recapture cannot duplicate',()=>{
 const {open}=setup(),a=open();a.activate('native-sid');const p=a.capture('native-sid','');
 const request={...p,expected_revision:p.revision,text:'transcript',request_key:'original-asr-attempt',explicit:false};
 assert.equal(a.insert(request,'native-sid','').inserted,true);
 const b=open(),restored=b.activate('native-sid');assert.equal(restored.text,'transcript');assert.equal(restored.draft_id,p.draft_id);
 assert.equal(b.insert({...request,expected_revision:restored.revision,explicit:true},'native-sid',restored.text).inserted,false);
 assert.equal(b.activate('native-sid').text,'transcript');
});
test('editing (including edit then undo), replacing, wrong session and profile isolation refuse old draft',()=>{
 const {open,disk}=setup(),a=open();a.activate('s1');const p=a.capture('s1','seed');
 const req={...p,expected_revision:p.revision,text:'result',request_key:'attempt',explicit:false};
 a.sync('s1','edit');a.sync('s1','seed');assert.equal(a.insert(req,'s1','seed').inserted,false);
 const current=a.capture('s1','seed');assert.equal(a.insert({...req,expected_revision:current.revision},'s2','seed').inserted,false);
 assert.equal(a.accepted('s1',current.draft_id,current.revision,'seed'),true);
 assert.notEqual(a.capture('s1','').draft_id,p.draft_id);assert.equal(a.insert({...req,expected_revision:0},'s1','').inserted,false);
 const other=createDrafts(disk,{principal:'bob',profile:'default'},()=> 'bob-draft');assert.equal(other.activate('s1').text,'');
});
test('storage failure commits neither text nor dedup and retry uses the original key',()=>{
 const {open,disk}=setup(),a=open();a.activate('s1');const p=a.capture('s1','');
 const req={...p,expected_revision:p.revision,text:'result',request_key:'same-attempt',explicit:false};
 const save=disk.setItem;disk.setItem=()=>{throw Error('quota')};assert.throws(()=>a.insert(req,'s1',''),/quota/);
 disk.setItem=save;assert.equal(a.insert(req,'s1','').inserted,true);
 assert.equal(a.activate('s1').text,'result');
});
