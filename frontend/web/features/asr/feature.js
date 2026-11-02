import {createMicrophoneCapture} from './capture.js';
import {createASRClient,createMaterialsPort,blobBase64} from './client.js';
import {createRecoveryBindings,browserRecoveryStorage,sameBinding} from './recovery.js';
const controllers=new WeakMap();
const errorState=error=>[401,403].includes(error.status)||error.name==='NotAllowedError'?'needs_authorization':
  ['asr_host_unconfigured','asr_host_capability_unavailable','current_processing_authority_unavailable'].includes(error.code)?'unavailable':'unknown';
const labels={requesting:'等待麦克风授权',recording:'录制中',encoding:'整理音频',uploading:'上传中',prepared:'已登记，待提交',
  processing:'处理中',completed:'完成',partial:'结果不完整',failed:'失败',unknown:'未知 · 仅续查原任务',
  needs_authorization:'需要处理授权',unavailable:'处理服务不可用',cancelled:'已取消'};

export function createASRController(ctx,{client=createASRClient(ctx.http),materials=createMaterialsPort(ctx.http),
  capture,key=()=>crypto.randomUUID(),pollInterval=3000,url=globalThis.URL,storage=browserRecoveryStorage()}={}) {
  let active=null,recording=null,disposed=false,timer=null,poll=null,epoch=0,starting=null;
  const jobs=new Map(),inflight=new Map(),inserted=new Set();
  const pending=createRecoveryBindings(ctx.auth,storage);
  capture??=createMicrophoneCapture({onInterrupted:()=>{void cancel();ctx.ui.toast('麦克风采集中断');}});
  const el=id=>ctx.root.querySelector('#'+id);
  const authorize=id=>{if(!ctx.auth.authenticated||!ctx.auth.principal||!ctx.auth.allowed_sessions.includes(id))throw Error('session_forbidden');return id;};
  function mood(value){ctx.prototype.call('setMood',value);}
  let panel=el('asr-status');
  if(!panel&&el('composer')) {
    panel=el('composer').ownerDocument.createElement('div');panel.id='asr-status';panel.className='asr-status';
    panel.setAttribute('aria-live','polite');el('composer').append(panel);
  }
  const stylesheet=panel?.ownerDocument.createElement('link');
  if(stylesheet){stylesheet.rel='stylesheet';stylesheet.href=new URL('./style.css',import.meta.url).href;panel.ownerDocument.head.append(stylesheet);}
  function render() {
    const showing=[...jobs.values()].filter(row=>row.session_id===active);
    if(panel){panel.replaceChildren();for(const row of showing){
      const box=panel.ownerDocument.createElement('div');box.className='chip';box.dataset.asrState=row.state;
      const text=panel.ownerDocument.createElement('span');text.textContent=`${row.state==='unknown'&&!row.attempt_id?'未知 · 待恢复登记':labels[row.state]??row.state}${row.error?'：'+row.error:''}`;box.append(text);
      const button=(act,label)=>{const b=panel.ownerDocument.createElement('button');b.type='button';b.dataset.act=act;b.dataset.key=row.request_key;b.textContent=label;box.append(b);};
      if(row.preview){const audio=panel.ownerDocument.createElement('audio');audio.controls=true;audio.src=row.preview;audio.setAttribute('aria-label','录音预览');box.append(audio);}
      if(row.state==='recording'||row.state==='requesting')button('asr:cancel','取消录音');
      if(row.state==='prepared')button('asr:submit','提交转写');
      if(row.attempt_id&&row.state!=='prepared')button('asr:resume','续查原任务');
      if(!row.attempt_id&&['unknown','needs_authorization','unavailable'].includes(row.state))button('asr:recover','恢复登记');
      if(row.transcript&&row.insertion!=='inserted')button('asr:insert','插入原草稿');
      panel.append(box);
    }}
    ctx.emit('asr:changed',{session_id:active,jobs:showing.map(({blob,preview,...row})=>row)});
  }
  function recordingUI(value){el('comp')?.classList.toggle('recording',value);mood(value?'listening':'idle');}
  function stopTimer(){clearInterval(timer);timer=null;}
  function schedule(){
    clearTimeout(poll);if(!pollInterval||disposed)return;
    if([...jobs.values()].some(x=>x.state==='processing'))poll=setTimeout(async()=>{
      for(const row of jobs.values())if(row.state==='processing')await resume(row.request_key).catch(e=>ctx.ui.toast(e.message));schedule();
    },pollInterval);
  }
  async function applyTranscript(row,explicit=false) {
    if(disposed)return;
    const text=row.capability_result?.data?.transcript_raw;
    if(typeof text!=='string'||!text.trim()||!['ok','partial'].includes(row.capability_result?.status))return;
    row.transcript=text;
    if(inserted.has(row.attempt_id)||row.insertion==='inserted')return;
    row.insertion='pending';
    // U01 alone owns drafts. It must compare session, draft identity and revision atomically.
    try {
      let expected_revision=row.draft_revision;
      if(explicit){const current=await ctx.dispatch('chat:draft-capture',{});
        if(current?.session_id!==row.session_id||current?.draft_id!==row.draft_id)return;
        expected_revision=current.revision;}
      const result=await ctx.dispatch('chat:draft-insert',{session_id:row.session_id,draft_id:row.draft_id,
        expected_revision,text,request_key:row.attempt_id,explicit});
      if(result?.inserted===true){inserted.add(row.attempt_id);row.insertion='inserted';}
    } catch(error){row.insertion_error=error.message;}
  }
  function receipt(row,value) {
    if(!value||value.session_id!==row.session_id||value.request_key!==row.request_key||
      value.draft_id!==row.draft_id||value.draft_revision!==row.draft_revision||
      (row.upload_request_key&&value.upload_request_key!==row.upload_request_key)||
      (row.material_ref&&!sameBinding(value.material_ref,row.material_ref))||
      (row.options&&!sameBinding(value.options,row.options))||
      (row.attempt_id&&value.attempt_id!==row.attempt_id)||value.job_ref!==value.attempt_id||
      !value.attempt_id)throw Error('asr_receipt_binding_mismatch');
    pending.remove(row);delete row.error;Object.assign(row,value);
    if(value.capability_result?.gaps?.length)row.error=value.capability_result.gaps.join(' · ');
    return row;
  }
  async function processReceipt(row,value){receipt(row,value);await applyTranscript(row);render();schedule();return row;}
  async function start() {
    if(disposed||recording||starting)throw Error('recording_busy');
    const token=++epoch;
    starting=(async()=>{
      const bound=await ctx.dispatch('chat:draft-capture',{});authorize(bound?.session_id);
      if(typeof bound.draft_id!=='string'||!bound.draft_id||!Number.isInteger(bound.revision)||bound.revision<0)throw Error('draft_binding_required');
      if(disposed||token!==epoch)throw Error('recording_cancelled');
      active=bound.session_id;
      const request_key=key();
      const row={session_id:active,draft_id:bound.draft_id,draft_revision:bound.revision,request_key,
        upload_request_key:request_key,options:{},state:'requesting'};
      recording=row;jobs.set(row.request_key,row);render();
      try {
        await capture.start();if(disposed||token!==epoch){await capture.cancel();throw Error('recording_cancelled');}
        row.state='recording';recordingUI(true);const began=Date.now();
        if(el('rec-time'))el('rec-time').textContent='0:00';
        timer=setInterval(()=>{const seconds=Math.floor((Date.now()-began)/1000);if(el('rec-time'))el('rec-time').textContent=`${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,'0')}`;
          if(seconds>=30)void stop().catch(error=>ctx.ui.toast(error.message));},250);render();return row;
      }catch(error){row.state=token===epoch?(errorState(error)==='needs_authorization'?'needs_authorization':'failed'):'cancelled';row.error=error.message;recording=null;recordingUI(false);render();throw error;}
    })();
    try{return await starting;}finally{starting=null;}
  }
  async function uploadAudio(row) {
    const policy=await materials.policy(row.session_id);
    if(!policy.allowed_mimes.includes(row.blob.type)||row.blob.size>policy.max_bytes)throw Object.assign(Error('audio_upload_policy_rejected'),{code:'audio_upload_policy_rejected'});
    const body={session_id:row.session_id,request_key:row.upload_request_key,original_name:`recording-${row.upload_request_key}.wav`,
      declared_mime:'audio/wav',content_base64:await blobBase64(row.blob)};
    return materials.upload(body);
  }
  function registration(row,material) {
    if(material.session_id!==row.session_id||material.request_key!==row.upload_request_key||material.status!=='registered'||!material.material_ref)throw Error('audio_registration_failed');
    if(row.material_ref&&!sameBinding(row.material_ref,material.material_ref))throw Error('audio_registration_binding_mismatch');
    row.material_ref=structuredClone(material.material_ref);pending.save(row);
  }
  const prepareBody=row=>({session_id:row.session_id,request_key:row.request_key,upload_request_key:row.upload_request_key,
    draft_id:row.draft_id,draft_revision:row.draft_revision,material_ref:row.material_ref,options:row.options});
  async function uploadAndPrepare(row) {
    pending.save(row);row.state='uploading';render();
    let material;
    try {material=await uploadAudio(row);}
    catch(error){if(error.code==='audio_upload_policy_rejected'){pending.remove(row);throw error;}
      if(errorState(error)==='needs_authorization'){row.state='needs_authorization';throw error;}try{material=await materials.lookup({session_id:row.session_id,request_key:row.upload_request_key});}catch{row.state='unknown';throw error;}}
    registration(row,material);
    let value;
    try {value=await client.prepare(prepareBody(row));}
    catch(error){row.state='unknown';throw error;}
    receipt(row,value);render();return submit(row.request_key);
  }
  async function stop() {
    const row=recording;if(!row||row.state!=='recording')throw Error('not_recording');
    recording=null;const captured=capture.stop();stopTimer();row.state='encoding';recordingUI(false);render();
    try {
      const result=await captured;row.blob=result.blob;row.duration_s=result.duration_s;
      if(url?.createObjectURL)row.preview=url.createObjectURL(row.blob);
      return await uploadAndPrepare(row);
    }catch(error){if(!['unknown','needs_authorization','unavailable'].includes(row.state))row.state=errorState(error)==='needs_authorization'?'needs_authorization':'failed';row.error=error.message;render();throw error;}
  }
  async function cancel() {
    ++epoch;stopTimer();const row=recording;recording=null;
    await capture.cancel();recordingUI(false);
    if(row){row.state='cancelled';if(row.preview)url?.revokeObjectURL(row.preview);row.preview=null;}render();
  }
  function find(requestKey){const row=jobs.get(requestKey);if(!row)throw Error('asr_job_not_found');authorize(row.session_id);return row;}
  async function exclusive(requestKey,fn){if(inflight.has(requestKey))return inflight.get(requestKey);const pending=fn();inflight.set(requestKey,pending);try{return await pending;}finally{inflight.delete(requestKey);}}
  async function submit(requestKey) {return exclusive(requestKey,async()=>{
    const row=find(requestKey);if(row.state!=='prepared')return row;row.state='processing';render();
    try{return await processReceipt(row,await client.submit({session_id:row.session_id,request_key:row.request_key}));}
    catch(error){row.state=errorState(error);row.error=error.message;render();throw error;}
  });}
  async function resume(requestKey) {return exclusive(requestKey,async()=>{
    const row=find(requestKey);if(!row.attempt_id)throw Error('asr_attempt_not_registered');
    try{return await processReceipt(row,await client.resume({session_id:row.session_id,request_key:row.request_key}));}
    catch(error){row.state=errorState(error);row.error=error.message;render();throw error;}
  });}
  async function recover(requestKey) {return exclusive(requestKey,async()=>{
    const row=find(requestKey);
    try {
      if(!row.attempt_id){
        // A lost prepare response may already have committed the original job.
        const result=await client.list(row.session_id);
        if(!Array.isArray(result.jobs))throw Error('asr_jobs_invalid');
        const existing=result.jobs.find(value=>value.request_key===row.request_key);
        if(existing)receipt(row,existing);
        else {
          let material;
          try {material=await materials.lookup({session_id:row.session_id,request_key:row.upload_request_key});}
          catch(error){
            if(error.status!==404||error.code!=='upload_not_found')throw error;
            if(!row.blob)throw Error('audio_source_not_registered: 原音频未登记，此页面已无录音字节；可稍后再查或重新录音');
          }
          if(!material||['uploading','failed'].includes(material.status)){
            if(!row.blob)throw Error('audio_source_not_registered: 原音频尚未完成登记，此页面已无录音字节');
            material=await uploadAudio(row); // Original bytes/key only; never an ASR dispatch.
          }
          registration(row,material);
          receipt(row,await client.prepare(prepareBody(row)));
        }
      }
      // Recovery never submits, including a newly prepared or restored job.
      if(row.state!=='prepared')return await processReceipt(row,await client.resume({session_id:row.session_id,request_key:row.request_key}));
      render();return row;
    }catch(error){row.state=errorState(error);row.error=error.message;render();throw error;}
  });}
  async function restore(session_id) {
    authorize(session_id);active=session_id;
    for(const hint of pending.load())if(hint.session_id===session_id&&!jobs.has(hint.request_key))
      jobs.set(hint.request_key,{...hint,state:'unknown'});
    render();const result=await client.list(session_id);
    if(!Array.isArray(result.jobs))throw Error('asr_jobs_invalid');
    for(const value of result.jobs){if(value.session_id!==session_id)throw Error('asr_session_mismatch');const row=jobs.get(value.request_key)??{...value};receipt(row,value);jobs.set(row.request_key,row);
      if(row.state!=='prepared')await resume(row.request_key);}
    render();return [...jobs.values()];
  }
  function dispose(){disposed=true;++epoch;stopTimer();clearTimeout(poll);void capture.cancel();recordingUI(false);for(const row of jobs.values())if(row.preview)url?.revokeObjectURL(row.preview);panel?.remove();stylesheet?.remove();}
  return {start,stop,cancel,submit,resume,recover,restore,insert:async key=>{const row=find(key);await applyTranscript(row,true);render();return row;},
    jobs:()=>[...jobs.values()],dispose};
}
const control=ctx=>{const api=controllers.get(ctx);if(!api)throw Error('asr_not_mounted');return api;};
export default {id:'asr',async mount(ctx){
  const api=createASRController(ctx);controllers.set(ctx,api);
  const off=ctx.on('chat:session',event=>{void api.restore(event.session_id).catch(error=>ctx.ui.toast(error.message));});
  const keydown=event=>{if(event.key==='Escape')void api.cancel().catch(error=>ctx.ui.toast(error.message));};
  ctx.root.addEventListener('keydown',keydown);
  if(ctx.auth.authenticated&&ctx.auth.allowed_sessions.length===1)void api.restore(ctx.auth.allowed_sessions[0]).catch(error=>ctx.ui.toast(error.message));
  return ()=>{off();ctx.root.removeEventListener('keydown',keydown);api.dispose();controllers.delete(ctx);};
},actions:{mic:async(p,c)=>{c.prototype.call('closeMenu');return control(c).start();},'stop-rec':(p,c)=>control(c).stop(),
  'asr:cancel':(p,c)=>control(c).cancel(),'asr:submit':(p,c)=>control(c).submit(p.dataset?.key??p.request_key),
  'asr:recover':(p,c)=>control(c).recover(p.dataset?.key??p.request_key),
  'asr:resume':(p,c)=>control(c).resume(p.dataset?.key??p.request_key),'asr:insert':(p,c)=>control(c).insert(p.dataset?.key??p.request_key)}};
