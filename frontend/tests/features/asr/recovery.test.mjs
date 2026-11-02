import test from 'node:test';
import assert from 'node:assert/strict';
import {createASRController} from '../../../web/features/asr/feature.js';
import {encodeWav} from '../../../web/features/asr/capture.js';

const clone=value=>structuredClone(value);
const missing=()=>Object.assign(Error('upload_not_found'),{status:404,code:'upload_not_found'});
function environment({fault='prepare-before',source=true}={}) {
  const storageData=new Map(), uploads=new Map(), jobs=new Map(), calls=[];
  const storage={getItem:k=>storageData.get(k)??null,setItem:(k,v)=>storageData.set(k,v),removeItem:k=>storageData.delete(k)};
  const material={source_ref:{session_id:'s1',request_key:'original-key'},blob_ref:'blob:original',sha256:'a'.repeat(64)};
  let failure=fault, attempts=0, paid=0;
  const client={list:async session_id=>{calls.push(['list',session_id]);return {jobs:clone([...jobs.values()].filter(j=>j.session_id===session_id))};},
    prepare:async body=>{calls.push(['prepare',clone(body)]);
      if(failure==='prepare-before'){failure=null;throw Error('prepare reply ambiguous without job');}
      let row=jobs.get(body.request_key);
      if(!row){row={...clone(body),state:'prepared',attempt_id:'attempt-'+(++attempts),job_ref:'attempt-'+attempts};jobs.set(body.request_key,row);}
      if(failure==='prepare-after'){failure=null;throw Error('prepare response lost after commit');}
      return clone(row);},
    submit:async body=>{calls.push(['submit',clone(body)]);const row=jobs.get(body.request_key);
      if(row.state==='prepared')paid++;row.state='unknown';return clone(row);},
    resume:async body=>{calls.push(['resume',clone(body)]);return clone(jobs.get(body.request_key));}};
  const materials={policy:async()=>({allowed_mimes:['audio/wav'],max_bytes:200000}),
    upload:async body=>{calls.push(['upload',clone(body)]);
      if(source)uploads.set(body.request_key,{session_id:body.session_id,request_key:body.request_key,status:'registered',material_ref:clone(material)});
      if(failure==='upload'){throw Error('upload acknowledgement ambiguous');}
      return clone(uploads.get(body.request_key));},
    lookup:async body=>{calls.push(['lookup',clone(body)]);
      if(failure==='upload')throw Error('lookup unavailable');
      if(!uploads.has(body.request_key))throw missing();return clone(uploads.get(body.request_key));}};
  function page({profile='profile'}={}) {
    let session_id='s1',draft_id='d1',revision=7;
    const insertions=[],events=[];
    const ctx={auth:{authenticated:true,principal:'p',profile,allowed_sessions:['s1','s2']},
      root:{querySelector:()=>null},prototype:{call(){}},ui:{toast(){}},emit:(...e)=>events.push(e),
      dispatch:async(name,p)=>{if(name==='chat:draft-capture')return {session_id,draft_id,revision};
        if(name==='chat:draft-insert'){if(p.session_id!==session_id||p.draft_id!==draft_id||p.expected_revision!==revision)return {inserted:false};insertions.push(p);return {inserted:true};}throw Error(name);}};
    const api=createASRController(ctx,{client,materials,storage,key:()=> 'original-key',pollInterval:0,
      capture:{start:async()=>{},cancel:async()=>{},stop:async()=>({blob:encodeWav([new Float32Array([.2,.4])],48000),duration_s:1})},
      url:{createObjectURL:()=> 'blob:ephemeral',revokeObjectURL(){}}});
    return {api,insertions,events,switchSession:()=>{session_id='s2';draft_id='d2';revision=1;},edit:()=>revision++};
  }
  return {page,calls,material,storageData,uploads,jobs,stats:()=>({attempts,paid}),setFailure:value=>{failure=value;},setSource:value=>{source=value;}};
}

test('no-job prepare ambiguity recovers original registration/binding without a paid submission',async()=>{
  const e=environment(),p=e.page();
  try {
    await p.api.start();await assert.rejects(p.api.stop(),/ambiguous without job/);
    assert.equal(e.jobs.size,0);await p.api.restore('s1');
    assert.equal(p.api.jobs()[0].state,'unknown');
    // The original visible action called restore only; it still has no attempt.
    assert.equal(p.api.jobs()[0].attempt_id,undefined);
    await p.api.recover('original-key');
    assert.equal(p.api.jobs()[0].state,'prepared');
    assert.deepEqual(e.stats(),{attempts:1,paid:0});
    const prepares=e.calls.filter(([op])=>op==='prepare').map(([,body])=>body);
    assert.equal(prepares.length,2);assert.deepEqual(prepares[0],prepares[1]);
    assert.ok(e.calls.some(([op])=>op==='lookup'));
    assert.equal(e.calls.filter(([op])=>op==='upload').length,1);
  } finally {p.api.dispose();}
});

test('reload preserves only metadata and recovers original options/draft despite session switch',async()=>{
  const e=environment(),first=e.page();await first.api.start();first.api.jobs()[0].options={language:'zh'};
  await assert.rejects(first.api.stop());first.api.dispose();
  const stored=[...e.storageData.values()].join('');
  assert.ok(stored.includes('original-key'));assert.ok(stored.includes('d1'));assert.ok(stored.includes('blob:original'));
  for(const forbidden of ['content_base64','RIFF','blob:ephemeral','transcript_raw','duration_s'])assert.ok(!stored.includes(forbidden));
  const other=e.page({profile:'other'});await other.api.restore('s1');assert.equal(other.api.jobs().length,0);other.api.dispose();
  const p=e.page();
  try {
    p.switchSession();await p.api.restore('s1');await p.api.restore('s2');
    assert.equal(p.api.jobs()[0].state,'unknown');assert.equal(p.api.jobs()[0].blob,undefined);
    await Promise.all([p.api.recover('original-key'),p.api.recover('original-key')]);
    const row=p.api.jobs()[0];assert.equal(row.session_id,'s1');assert.equal(row.draft_id,'d1');assert.equal(row.draft_revision,7);
    assert.deepEqual(row.options,{language:'zh'});assert.deepEqual(row.material_ref,e.material);
    assert.deepEqual(p.events.at(-1)[1],{session_id:'s2',jobs:[]});
    assert.deepEqual(e.stats(),{attempts:1,paid:0});
    assert.equal([...e.storageData.values()].join(''),'');
    row.state='completed';row.capability_result={status:'ok',data:{transcript_raw:'fixture transcript'}};
    await p.api.insert('original-key');assert.equal(p.insertions.length,0);
  } finally {p.api.dispose();}
});

test('persisted prepare response loss restores original attempt; recovery does not dispatch it',async()=>{
  const e=environment({fault:'prepare-after'}),first=e.page();await first.api.start();await assert.rejects(first.api.stop(),/after commit/);
  const attempt=e.jobs.get('original-key').attempt_id;first.api.dispose();
  const p=e.page();
  try {
    await p.api.restore('s1');assert.equal(p.api.jobs()[0].attempt_id,attempt);
    await p.api.recover('original-key');assert.equal(e.calls.filter(([op])=>op==='prepare').length,1);
    assert.deepEqual(e.stats(),{attempts:1,paid:0});
    await p.api.submit('original-key');assert.equal(e.stats().paid,1);
    await p.api.recover('original-key');await p.api.recover('original-key');
    assert.equal(p.api.jobs()[0].attempt_id,attempt);assert.deepEqual(e.stats(),{attempts:1,paid:1});
    assert.equal(e.calls.filter(([op])=>op==='submit').length,1);
  } finally {p.api.dispose();}
});

test('lost upload acknowledgement with no job recovers U09 source after reload without raw bytes',async()=>{
  const e=environment({fault:'upload'}),first=e.page();await first.api.start();await assert.rejects(first.api.stop(),/ambiguous/);first.api.dispose();
  assert.equal(e.jobs.size,0);e.setFailure(null);const p=e.page();
  try {await p.api.restore('s1');await p.api.recover('original-key');
    assert.equal(p.api.jobs()[0].state,'prepared');assert.deepEqual(e.stats(),{attempts:1,paid:0});
    assert.equal(e.calls.filter(([op])=>op==='upload').length,1);
  } finally {p.api.dispose();}
});

test('bytes never reaching authority cannot become registered after reload',async()=>{
  const e=environment({fault:'upload',source:false}),first=e.page();await first.api.start();await assert.rejects(first.api.stop());first.api.dispose();
  e.setFailure(null);const p=e.page();
  try {await p.api.restore('s1');await assert.rejects(p.api.recover('original-key'),/audio_source_not_registered/);
    assert.equal(p.api.jobs()[0].state,'unknown');assert.equal(p.api.jobs()[0].material_ref,undefined);
    assert.deepEqual(e.stats(),{attempts:0,paid:0});assert.equal(e.calls.filter(([op])=>op==='prepare').length,0);
  } finally {p.api.dispose();}
});

test('explicit recovery may register still-local bytes under the same upload key, never auto-submit',async()=>{
  const e=environment({fault:'upload',source:false}),p=e.page();
  try {await p.api.start();await assert.rejects(p.api.stop());e.setFailure(null);
    // The original upload reached no authority; the still-open tab has its bytes.
    const originalUpload=e.calls.find(([op])=>op==='upload')[1];
    e.setSource(true);
    await p.api.recover('original-key');assert.equal(p.api.jobs()[0].state,'prepared');
    assert.equal(originalUpload.request_key,p.api.jobs()[0].request_key);assert.deepEqual(e.stats(),{attempts:1,paid:0});
    const uploadCalls=e.calls.filter(([op])=>op==='upload');assert.equal(uploadCalls.length,2);
    assert.deepEqual(uploadCalls[0][1],uploadCalls[1][1]);
  } finally {p.api.dispose();}
});

test('ambiguous lookup never resends upload or prepare and failed storage prevents all upload effects',async()=>{
  const e=environment({fault:'upload'}),p=e.page();
  try {await p.api.start();await assert.rejects(p.api.stop());
    await assert.rejects(p.api.recover('original-key'),/lookup unavailable/);
    assert.equal(e.calls.filter(([op])=>op==='upload').length,1);
    assert.equal(e.calls.filter(([op])=>op==='prepare').length,0);assert.equal(e.stats().paid,0);
  } finally {p.api.dispose();}
  const failed=environment(),page=failed.page();
  failed.storageData.set('mimi:asr:pending:v1:'+JSON.stringify(['p','profile']),'invalid json');
  try {await page.api.start();await assert.rejects(page.api.stop());assert.equal(failed.calls.length,0);}
  finally {page.api.dispose();}
});

test('recovery refuses changed source material and retains unknown original binding',async()=>{
  const e=environment(),p=e.page();
  try {await p.api.start();await assert.rejects(p.api.stop());
    e.uploads.get('original-key').material_ref={...e.material,sha256:'b'.repeat(64)};
    await assert.rejects(p.api.recover('original-key'),/audio_registration_binding_mismatch/);
    assert.equal(p.api.jobs()[0].state,'unknown');assert.deepEqual(p.api.jobs()[0].material_ref,e.material);
    assert.deepEqual(e.stats(),{attempts:0,paid:0});
  } finally {p.api.dispose();}
});
