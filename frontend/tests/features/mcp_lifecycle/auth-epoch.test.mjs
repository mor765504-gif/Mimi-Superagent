import test from 'node:test';import assert from 'node:assert/strict';import {createRuntime} from '../../../web/shell/runtime.js';
const identity=(principal='A',profile='pA')=>({authenticated:true,principal,profile,allowed_sessions:['s']});
function make(http,entries=[]){let reload=0,cleared=0;const app=createRuntime({http,entries,auth:identity(),root:{querySelectorAll:()=>[],replaceChildren(){cleared++}},ui:{toast(){}},onAuthRetired(){reload++}});return {app,get reload(){return reload},get cleared(){return cleared}};}
test('queued A write cannot execute after B subject; retirement clears UI and old auth',async()=>{let release,effects=0;const gate=new Promise(r=>release=r);const x=make(async()=>({auth:identity('B','pB')}),[{id:'write',actions:['save'],load:async()=>{await gate;return {default:{id:'write',actions:{save(){effects++}}}}}}]);const pending=x.app.ctx.dispatch('save');await assert.rejects(x.app.refreshAuth(),{code:'AUTH_RETIRED'});release();await assert.rejects(pending);assert.equal(effects,0);assert.equal(x.reload,1);assert.equal(x.cleared,1);assert.equal(x.app.ctx.auth.authenticated,false);});
test('401 clears A and rejects a late HTTP response; same subject grants additions stay usable',async()=>{let release,deny=false;const x=make(async path=>{if(path==='/late')return new Promise(r=>release=r);if(deny)throw Object.assign(Error('401'),{status:401});return {auth:{...identity(),allowed_sessions:['s','new']}};});await x.app.refreshAuth();assert.equal(x.reload,0);const late=x.app.ctx.http('/late');deny=true;await assert.rejects(x.app.refreshAuth(),{status:401});release({private:'A'});await assert.rejects(late,{code:'AUTH_RETIRED'});assert.equal(x.app.ctx.auth.authenticated,false);assert.equal(x.reload,1);});
test('professional 401 with still-valid context does not retire basic chat',async()=>{const x=make(async path=>{if(path==='/professional')throw Object.assign(Error('unbound professional scope'),{status:401});return {auth:identity()};});await assert.rejects(x.app.ctx.http('/professional'),{status:401});assert.equal(x.reload,0);assert.equal(x.app.ctx.auth.principal,'A');assert.equal(x.app.inspect().retired,false);});

const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b});return {promise,resolve,reject};};
for(const retirement of ['401','subject']){
 test(`out-of-order refresh: late A cannot restore identity after newer ${retirement} retirement`,async()=>{
  const r1=deferred(),r2=deferred();let calls=0;const x=make(()=>++calls===1?r1.promise:r2.promise);
  const late=x.app.refreshAuth(),lateRejected=assert.rejects(late,{code:'AUTH_RETIRED'});
  const newer=x.app.refreshAuth();
  if(retirement==='401'){const rejected=assert.rejects(newer,{status:401});r2.reject(Object.assign(Error('401'),{status:401}));await rejected;}
  else{const rejected=assert.rejects(newer,{code:'AUTH_RETIRED'});r2.resolve({auth:identity('B','pB')});await rejected;}
  const cleared=x.app.ctx.auth;assert.equal(cleared.authenticated,false);
  r1.resolve({auth:identity()});await lateRejected;
  assert.equal(x.app.ctx.auth,cleared);assert.equal(x.app.inspect().retired,true);assert.equal(x.reload,1);assert.equal(x.cleared,1);
  await assert.rejects(x.app.refreshAuth(),{code:'AUTH_RETIRED'});assert.equal(calls,2);assert.equal(x.reload,1);
 });
}
test('late refresh rejection after retirement cannot trigger another retirement/reload',async()=>{
 const r1=deferred(),r2=deferred();let calls=0;const x=make(()=>++calls===1?r1.promise:r2.promise);
 const late=x.app.refreshAuth(),lateRejected=assert.rejects(late,{code:'AUTH_RETIRED'});
 const newer=x.app.refreshAuth(),newerRejected=assert.rejects(newer,{code:'AUTH_RETIRED'});r2.resolve({auth:identity('B','pB')});await newerRejected;
 r1.reject(Object.assign(Error('late 401'),{status:401}));await lateRejected;assert.equal(x.app.ctx.auth.authenticated,false);assert.equal(x.reload,1);
});
test('context arriving after explicit disposal cannot write identity',async()=>{
 const response=deferred();const x=make(()=>response.promise),original=x.app.ctx.auth;
 const pending=x.app.refreshAuth(),rejected=assert.rejects(pending,{code:'AUTH_RETIRED'});x.app.dispose();response.resolve({auth:{...identity(),allowed_sessions:['s','new']}});await rejected;assert.equal(x.app.ctx.auth,original);assert.equal(x.reload,0);
});
test('non-retiring same-subject refreshes retain session additions and permit new-session flow',async()=>{
 const r1=deferred(),r2=deferred();let calls=0;const x=make(()=>++calls===1?r1.promise:r2.promise);
 const first=x.app.refreshAuth(),second=x.app.refreshAuth();r2.resolve({auth:{...identity(),allowed_sessions:['s','new']}});await second;
 r1.resolve({auth:{...identity(),allowed_sessions:['s','new']}});await first;
 assert.deepEqual(x.app.ctx.auth.allowed_sessions,['s','new']);assert.equal(x.app.inspect().authEpoch,0);assert.equal(x.reload,0);
});
