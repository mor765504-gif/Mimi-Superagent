import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createTranscriptController} from '../../../../web/features/enterprise_meetings/transcripts.js';
const version='c-m/test';
const data={transcript_id:'t',revision:1,segments:[{text:'one',start_ms:12345,end_ms:15000}]};
const ok=payload=>({version,outcome:'success',payload,reason:null});
test('fixture seek, edit, revision conflict and explicit reload',async()=>{
  const audio={currentTime:0}; let request;
  const port={load:async()=>ok(data),save:async r=>{request=r;return {version,outcome:'conflict',payload:null,reason:'changed'};}};
  const c=createTranscriptController({port,audio,version,mode:'fixture'});
  await c.load('t'); c.seek(0); assert.equal(audio.currentTime,12.345); c.edit(0,'changed'); await c.save();
  assert.equal(c.state().status,'conflict'); assert.equal(c.state().draft[0].text,'changed');
  assert.deepEqual(request,{transcript_id:'t',expected_revision:1,segments:[{...data.segments[0],text:'changed'}]});
  await c.load('t'); assert.equal(c.state().draft[0].text,'one');
});
test('waiting, failure and disposal suppress late results',async()=>{
  let resolve; const seen=[]; const port={load:()=>new Promise(r=>resolve=r),save:async()=>{throw Error('offline');}};
  const c=createTranscriptController({port,audio:{currentTime:0},version,mode:'fixture',onChange:s=>seen.push(s.status)});
  const pending=c.load('t'); assert.equal(c.state().status,'waiting'); resolve(ok(data)); await pending;
  await c.save(); assert.equal(c.state().status,'failure'); assert.equal(c.state().error,'offline');
  const late=c.load('t'); c.dispose(); resolve(ok(data)); await late; assert.deepEqual(seen,['waiting','ready','waiting','failure','waiting']);
});
test('requires explicit mode and rejects malformed results',async()=>{
  const port={load:async()=>ok({...data,segments:[{text:'x',start_ms:-1,end_ms:0}]}),save:async()=>{}};
  assert.throws(()=>createTranscriptController({port,audio:{currentTime:0},version}));
  const c=createTranscriptController({port,audio:{currentTime:0},version,mode:'fixture'}); await c.load('t'); assert.equal(c.state().status,'failure');
});
