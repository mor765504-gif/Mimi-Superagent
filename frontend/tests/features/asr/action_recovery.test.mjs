// Runs the identical visible-action assertion on the preserved fixed source or a2.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

test('recover action rechecks registration and prepares a no-job UNKNOWN with the captured binding',async()=>{
  let moduleURL=new URL('../../../web/features/asr/feature.js',import.meta.url).href;
  if(process.env.U10_FIXED_SOURCE==='1'){
    let code=await readFile(new URL('./evidence/attempt2/original-source/web/features/asr/feature.js',import.meta.url),'utf8');
    for(const name of ['capture.js','client.js'])code=code.replace("'./"+name+"'",JSON.stringify(new URL('../../../web/features/asr/'+name,import.meta.url).href));
    moduleURL='data:text/javascript;base64,'+Buffer.from(code).toString('base64');
  }
  const feature=(await import(moduleURL)).default,originals={};
  for(const name of ['navigator','AudioContext','sessionStorage'])originals[name]=Object.getOwnPropertyDescriptor(globalThis,name);
  let processPCM,prepares=0,submits=0,last,lookups=0,stops=0;
  const seen=[],storage=new Map(),material_ref={blob_ref:'blob:original'};
  class Audio {
    sampleRate=48000;destination={};
    resume(){} close(){}
    createMediaStreamSource(){return {connect(){},disconnect(){}};}
    createScriptProcessor(){return {connect(){},disconnect(){},set onaudioprocess(fn){processPCM=fn;}};}
    createGain(){return {gain:{value:1},connect(){},disconnect(){}};}
  }
  Object.defineProperty(globalThis,'navigator',{configurable:true,value:{mediaDevices:{getUserMedia:async()=>({getTracks:()=>[{stop:()=>stops++}]})}}});
  Object.defineProperty(globalThis,'AudioContext',{configurable:true,value:Audio});
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)}});
  const ctx={auth:{authenticated:true,principal:'p',profile:'profile',allowed_sessions:['s1','s2']},
    root:{querySelector:()=>null,addEventListener(){},removeEventListener(){}},prototype:{call(){}},ui:{toast(){}},
    on:()=>()=>{},emit:(name,data)=>{if(name==='asr:changed')last=data.jobs[0];},
    dispatch:async()=>({session_id:'s1',draft_id:'captured-draft',revision:4}),
    http:async(path,options)=>{
      if(path.includes('/policy?'))return {allowed_mimes:['audio/wav'],max_bytes:200000};
      if(path.endsWith('/upload'))return {session_id:'s1',request_key:options.body.request_key,status:'registered',material_ref};
      if(path.includes('/lookup?')){lookups++;return {session_id:'s1',request_key:last.request_key,status:'registered',material_ref};}
      if(path.includes('/jobs?'))return {jobs:[]};
      if(path.endsWith('/prepare')){prepares++;seen.push(structuredClone(options.body));if(prepares===1)throw Error('no-job ambiguous prepare');return {...options.body,state:'prepared',attempt_id:'original-attempt',job_ref:'original-attempt'};}
      if(path.endsWith('/submit')){submits++;throw Error('recovery must not submit');}throw Error(path);
    }};
  let cleanup;
  try {
    cleanup=await feature.mount(ctx);await feature.actions.mic({},ctx);
    processPCM({inputBuffer:{getChannelData:()=>new Float32Array([.2,.4])}});
    await assert.rejects(feature.actions['stop-rec']({},ctx),/no-job ambiguous prepare/);
    assert.equal(last.state,'unknown');assert.equal(last.attempt_id,undefined);
    await feature.actions['asr:recover']({dataset:{key:last.request_key}},ctx);
    assert.equal(last.state,'prepared');assert.equal(prepares,2);assert.equal(lookups,1);
    assert.deepEqual(seen[0],seen[1]);assert.equal(submits,0);assert.equal(stops,1);
  } finally {
    cleanup?.();
    for(const [name,descriptor] of Object.entries(originals)){if(descriptor)Object.defineProperty(globalThis,name,descriptor);else delete globalThis[name];}
  }
});
