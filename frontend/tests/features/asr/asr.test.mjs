import test from 'node:test';
import assert from 'node:assert/strict';
import {encodeWav, createMicrophoneCapture} from '../../../web/features/asr/capture.js';
import {createASRController} from '../../../web/features/asr/feature.js';

test('PCM recording is real WAV bytes at actual sample rate, with clipping', async()=>{
  const blob=encodeWav([new Float32Array([-2,-.5,0,.5,2])],48000);
  assert.equal(blob.type,'audio/wav');
  const raw=await blob.arrayBuffer(),v=new DataView(raw);
  assert.equal(new TextDecoder().decode(raw.slice(0,4)),'RIFF');
  assert.equal(new TextDecoder().decode(raw.slice(8,12)),'WAVE');
  assert.equal(v.getUint32(24,true),48000);
  assert.equal(v.getUint16(22,true),1);
  assert.equal(v.getUint32(40,true),10);
  assert.equal(v.getInt16(44,true),-32768);
  assert.equal(v.getInt16(52,true),32767);
});

test('microphone stop/cancel closes graph and every track, permission race also stops',async()=>{
  let stops=0,closed=0,process;
  const stream={getTracks:()=>[{stop:()=>stops++}]};
  class Audio {
    sampleRate=48000;destination={};state='running';
    createMediaStreamSource(){return {connect(){},disconnect(){}};}
    createScriptProcessor(){return {connect(){},disconnect(){},set onaudioprocess(fn){process=fn;}};}
    createGain(){return {gain:{value:1},connect(){},disconnect(){}};}
    async close(){closed++;} async resume(){}
  }
  const capture=createMicrophoneCapture({mediaDevices:{getUserMedia:async()=>stream},AudioContext:Audio});
  await capture.start();process({inputBuffer:{getChannelData:()=>new Float32Array([.2,.3])}});
  const result=await capture.stop();assert.equal(result.blob.size,48);assert.equal(stops,1);assert.equal(closed,1);
  let grant;const pending=createMicrophoneCapture({mediaDevices:{getUserMedia:()=>new Promise(r=>grant=r)},AudioContext:Audio});
  const starting=pending.start();await pending.cancel();grant(stream);await assert.rejects(starting,/cancelled/);assert.equal(stops,2);
});

function harness(overrides={}) {
  const events=new Map(), rows=[], statuses=[],input={value:'before',dispatchEvent(){},focus(){}};
  let session='s1', draft='d1',revision=1,insertions=0,submits=0,resumes=0;
  const binding=()=>({session_id:session,draft_id:draft,revision});
  const ctx={auth:{authenticated:true,principal:'p',profile:'profile',allowed_sessions:['s1','s2']},
    root:{querySelector:()=>null},prototype:{get:name=>{if(name==='input')return input;throw Error(name);},call(){}},
    emit:(name,data)=>{statuses.push([name,data]);},on:(name,fn)=>{events.set(name,fn);return()=>events.delete(name);},ui:{toast(){}},
    dispatch:async(name,p)=>{if(name==='chat:draft-capture')return binding();if(name==='chat:draft-insert'){
      if(p.session_id!==session||p.draft_id!==draft||p.expected_revision!==revision)return {inserted:false};
      input.value+=' '+p.text;insertions++;revision++;return {inserted:true};}throw Error(name);}};
  const client={prepare:async body=>{const row={...body,job_ref:'a1',attempt_id:'a1',state:'prepared'};rows.push(row);return row;},
    submit:async()=>{submits++;Object.assign(rows[0],{state:'unknown',capability_result:{status:'unknown',job_ref:'a1',data:null,gaps:['submission_unknown']}});return {...rows[0]};},
    resume:async()=>{resumes++;Object.assign(rows[0],{state:'completed',capability_result:{status:'ok',job_ref:'a1',data:{transcript_raw:'real response'},gaps:[],evidence_refs:['e1']}});return {...rows[0]};},
    list:async()=>({jobs:rows}),...overrides.client};
  const materials={policy:async()=>({allowed_mimes:['audio/wav'],max_bytes:200000}),
    upload:async p=>({session_id:p.session_id,request_key:p.request_key,status:'registered',material_ref:{blob_ref:'blob:1'}}),
    lookup:async()=>{throw Error('not found');},cancel:async()=>({status:'cancelled'})};
  const capture={start:async()=>{},stop:async()=>({blob:encodeWav([new Float32Array([.2])],48000),duration_s:1}),cancel:async()=>{}};
  const data=new Map(),storage={getItem:k=>data.get(k)??null,setItem:(k,v)=>data.set(k,v),removeItem:k=>data.delete(k)};
  const api=createASRController(ctx,{storage,...overrides,client,materials:overrides.materials??materials,capture:overrides.capture??capture,key:()=> 'req1',pollInterval:0});
  return {api,ctx,events,input,rows,statuses,stats:()=>({submits,resumes,insertions}),switchSession:()=>{session='s2';draft='d2';revision=1;},edit:()=>revision++};
}

test('UNKNOWN is never resubmitted; same attempt resume inserts once in captured draft',async()=>{
  const h=harness();await h.api.start();await h.api.stop();assert.equal(h.stats().submits,1);
  assert.equal(h.api.jobs()[0].state,'unknown');await h.api.resume('req1');await h.api.resume('req1');
  assert.deepEqual(h.stats(),{submits:1,resumes:2,insertions:1});assert.equal(h.input.value,'before real response');h.api.dispose();
});

test('session switch or draft edit preserves result for explicit insertion, never overwrites new draft',async()=>{
  for(const mutate of ['switchSession','edit']) {
    const h=harness();await h.api.start();await h.api.stop();h[mutate]();await h.api.resume('req1');
    assert.equal(h.stats().insertions,0);assert.equal(h.input.value,'before');assert.equal(h.api.jobs()[0].insertion,'pending');h.api.dispose();
  }
});

test('cancel does not upload or submit; permission denial produces no fake success',async()=>{
  const h=harness();await h.api.start();await h.api.cancel();assert.equal(h.rows.length,0);assert.equal(h.stats().submits,0);h.api.dispose();
  const denied=harness({capture:{start:async()=>{throw Error('NotAllowedError');},cancel:async()=>{}}});
  await assert.rejects(denied.api.start(),/NotAllowedError/);assert.equal(denied.rows.length,0);denied.api.dispose();
});

test('refresh lists durable jobs and resumes original attempt without prepare/submit',async()=>{
  const h=harness();await h.api.start();await h.api.stop();await h.api.restore('s1');
  assert.equal(h.rows.length,1);assert.equal(h.stats().submits,1);assert.equal(h.stats().resumes,1);h.api.dispose();
});

test('explicit insertion into edited original draft appends only after renewed ownership capture',async()=>{
  const h=harness();await h.api.start();await h.api.stop();h.edit();await h.api.resume('req1');
  assert.equal(h.stats().insertions,0);await h.api.insert('req1');assert.equal(h.stats().insertions,1);h.api.dispose();
});

test('upload policy rejection stops capture and cannot create ASR job',async()=>{
  const h=harness({materials:{policy:async()=>({allowed_mimes:['audio/ogg'],max_bytes:1})}});
  await h.api.start();await assert.rejects(h.api.stop(),/audio_upload_policy_rejected/);
  assert.equal(h.rows.length,0);assert.equal(h.api.jobs()[0].state,'failed');h.api.dispose();
});

test('lost prepare response is unknown and refresh recovers the stored original attempt',async()=>{
  const h=harness({client:{prepare:async body=>{h.rows.push({...body,job_ref:'a1',attempt_id:'a1',state:'prepared'});throw Error('response lost');}}});
  await h.api.start();await assert.rejects(h.api.stop(),/response lost/);assert.equal(h.api.jobs()[0].state,'unknown');
  await h.api.restore('s1');assert.equal(h.api.jobs()[0].attempt_id,'a1');assert.equal(h.api.jobs()[0].state,'prepared');
  assert.equal(h.stats().submits,0);await h.api.submit('req1');assert.equal(h.stats().submits,1);h.api.dispose();
});

test('explicit authorization refusal is shown as authorization gap with original attempt retained',async()=>{
  const error=Object.assign(Error('processing forbidden'),{status:403});
  const h=harness({client:{submit:async()=>{throw error;}}});
  await h.api.start();await assert.rejects(h.api.stop(),/processing forbidden/);
  assert.equal(h.api.jobs()[0].state,'needs_authorization');assert.equal(h.api.jobs()[0].attempt_id,'a1');h.api.dispose();
});
