import {translator} from '../../shared/i18n.js';
import {createMicrophoneCapture} from './capture.js';
import {createASRClient,createMaterialsPort,blobBase64} from './client.js';
import {createRecoveryBindings,browserRecoveryStorage,sameBinding} from './recovery.js';
export const FIRST_RELEASE_ASR_DEFERRED = true;
const deferredAsrResult = () => ({ ok: false, status: 'DEFERRED_BY_USER' });
const controllers=new WeakMap();
const errorState=error=>[401,403].includes(error.status)||error.name==='NotAllowedError'?'needs_authorization':
  ['asr_host_unconfigured','asr_host_capability_unavailable','current_processing_authority_unavailable'].includes(error.code)?'unavailable':'unknown';
const t=translator({requesting:['等待麦克风授权','Waiting for microphone permission'],recording:['录制中','Recording'],encoding:['整理音频','Preparing audio'],uploading:['上传中','Uploading'],prepared:['已登记，待提交','Registered; ready to submit'],processing:['处理中','Processing'],completed:['完成','Completed'],partial:['结果不完整','Partial result'],failed:['失败','Failed'],unknown:['未知 · 仅续查原任务','Unknown · check the original job only'],unknownRegistration:['未知 · 待恢复登记','Unknown · registration needs recovery'],needs_authorization:['需要处理授权','Authorization required'],unavailable:['处理服务不可用','Processing service unavailable'],cancelled:['已取消','Cancelled'],preview:['录音预览','Recording preview'],cancel:['取消录音','Cancel recording'],submit:['提交转写','Submit transcription'],resume:['续查原任务','Check original job'],recover:['恢复登记','Recover registration'],insert:['插入原草稿','Insert into original draft'],stop:['停止录音','Stop recording'],mic:['语音输入','Voice input'],interrupted:['麦克风采集中断','Microphone capture interrupted'],
 session_forbidden:['会话未获授权','Session is not authorized'],recording_busy:['录音正在进行','Recording is already in progress'],draft_binding_required:['需要绑定当前草稿','Current draft binding is required'],recording_cancelled:['录音已取消','Recording cancelled'],not_recording:['当前没有录音','No recording is active'],microphone_api_unavailable:['麦克风接口不可用','Microphone API unavailable'],audio_empty_or_invalid:['音频为空或无效','Audio is empty or invalid'],audio_upload_policy_rejected:['音频不符合上传策略','Audio does not meet upload policy'],audio_registration_failed:['音频登记失败','Audio registration failed'],audio_registration_binding_mismatch:['音频登记绑定不匹配','Audio registration binding mismatch'],asr_receipt_binding_mismatch:['转写回执绑定不匹配','Transcription receipt binding mismatch'],asr_job_not_found:['转写任务不存在','Transcription job not found'],asr_attempt_not_registered:['原任务尚未登记','Original job is not registered'],asr_jobs_invalid:['转写任务列表无效','Invalid transcription job list'],asr_session_mismatch:['转写会话不匹配','Transcription session mismatch'],asr_host_unconfigured:['转写服务未配置','Transcription service is not configured'],asr_host_capability_unavailable:['转写能力不可用','Transcription capability unavailable'],current_processing_authority_unavailable:['处理权限当前不可用','Processing authority unavailable'],asr_recovery_binding_invalid:['恢复绑定无效','Invalid recovery binding'],asr_recovery_storage_unavailable:['恢复存储不可用','Recovery storage unavailable'],sourceMissing:['原音频未登记，此页面已无录音字节；可稍后再查或重新录音','Original audio was not registered and its bytes are no longer in this page; check later or record again'],sourceIncomplete:['原音频尚未完成登记，此页面已无录音字节','Original audio registration is incomplete and its bytes are no longer in this page']});
const errors=new Set(['session_forbidden','recording_busy','draft_binding_required','recording_cancelled','not_recording','microphone_api_unavailable','audio_empty_or_invalid','audio_upload_policy_rejected','audio_registration_failed','audio_registration_binding_mismatch','asr_receipt_binding_mismatch','asr_job_not_found','asr_attempt_not_registered','asr_jobs_invalid','asr_session_mismatch','asr_host_unconfigured','asr_host_capability_unavailable','current_processing_authority_unavailable','asr_recovery_binding_invalid','asr_recovery_storage_unavailable']);
function errorText(value){if(errors.has(value))return `${t(value)} (${value})`;if(value==='audio_source_not_registered: 原音频未登记，此页面已无录音字节；可稍后再查或重新录音')return `${t('sourceMissing')} (audio_source_not_registered)`;if(value==='audio_source_not_registered: 原音频尚未完成登记，此页面已无录音字节')return `${t('sourceIncomplete')} (audio_source_not_registered)`;return value;}
const actionCopy={'asr:cancel':'cancel','asr:submit':'submit','asr:resume':'resume','asr:recover':'recover','asr:insert':'insert'};

export function createASRController(ctx,{client=createASRClient(ctx.http),materials=createMaterialsPort(ctx.http),
  capture,key=()=>crypto.randomUUID(),pollInterval=3000,url=globalThis.URL,storage=browserRecoveryStorage()}={}) {
  const deferred=FIRST_RELEASE_ASR_DEFERRED&&!capture;
  if(deferred){
    return {
      start:async()=>deferredAsrResult(),
      stop:async()=>deferredAsrResult(),
      cancel:async()=>deferredAsrResult(),
      submit:async()=>deferredAsrResult(),
      resume:async()=>deferredAsrResult(),
      recover:async()=>deferredAsrResult(),
      restore:async()=>[],
      onAuthLost(){},
      insert:async()=>deferredAsrResult(),
      jobs:()=>[],
      dispose(){},
    };
  }
  let active=null,recording=null,disposed=false,timer=null,poll=null,epoch=0,starting=null;
  const jobs=new Map(),inflight=new Map(),inserted=new Set();
  const pending=createRecoveryBindings(ctx.auth,storage);
  capture??=createMicrophoneCapture({onInterrupted:()=>{void cancel();ctx.ui.toast(t('interrupted'));}});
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
      const text=panel.ownerDocument.createElement('span');text.dataset.asrText='';text.textContent=`${row.state==='unknown'&&!row.attempt_id?t('unknownRegistration'):t(row.state)}${row.error?'：'+errorText(row.error):''}`;box.append(text);
      const button=(act,label)=>{const b=panel.ownerDocument.createElement('button');b.type='button';b.dataset.act=act;b.dataset.key=row.request_key;b.textContent=label;box.append(b);};
      if(row.preview){const audio=panel.ownerDocument.createElement('audio');audio.controls=true;audio.src=row.preview;audio.setAttribute('aria-label',t('preview'));box.append(audio);}
      if(row.state==='recording'||row.state==='requesting')button('asr:cancel',t('cancel'));
      if(row.state==='prepared')button('asr:submit',t('submit'));
      if(row.attempt_id&&row.state!=='prepared')button('asr:resume',t('resume'));
      if(!row.attempt_id&&['unknown','needs_authorization','unavailable'].includes(row.state))button('asr:recover',t('recover'));
      if(row.transcript&&row.insertion!=='inserted')button('asr:insert',t('insert'));
      panel.append(box);
    }}
    ctx.emit('asr:changed',{session_id:active,jobs:showing.map(({blob,preview,...row})=>row)});
  }
  function localize() {
    const showing=[...jobs.values()].filter(row=>row.session_id===active);
    if(panel) for(const [i,box] of [...panel.children].entries()) {
      const row=showing[i];if(!row)continue;
      const text=box.querySelector('[data-asr-text]');if(text)text.textContent=`${row.state==='unknown'&&!row.attempt_id?t('unknownRegistration'):t(row.state)}${row.error?'：'+errorText(row.error):''}`;
      const audio=box.querySelector('audio');if(audio)audio.setAttribute('aria-label',t('preview'));
      for(const button of box.querySelectorAll('button[data-act]'))if(actionCopy[button.dataset.act])button.textContent=t(actionCopy[button.dataset.act]);
    }
    ctx.root.querySelector('[data-act="stop-rec"]')?.setAttribute('aria-label',t('stop'));
    const mic=ctx.root.ownerDocument?.querySelector?.('#menu [data-act="mic"]');
    const text=mic && [...mic.childNodes].find(n=>n.nodeType===3 && ['语音输入','Voice input'].includes(n.data.trim()));if(text)text.data=t('mic');
  }
  const doc=ctx.root.ownerDocument,onLanguage=()=>localize();doc?.addEventListener?.('mimi:language',onLanguage);
  const menu=doc?.querySelector?.('#menu'), Observer=doc?.defaultView?.MutationObserver;
  const menuObserver=menu&&Observer?new Observer(()=>localize()):null;menuObserver?.observe(menu,{childList:true,subtree:true});localize();
  function recordingUI(value){el('comp')?.classList.toggle('recording',value);mood(value?'listening':'idle');}
  function stopTimer(){clearInterval(timer);timer=null;}
  function schedule(){
    clearTimeout(poll);if(!pollInterval||disposed)return;
    if([...jobs.values()].some(x=>x.state==='processing'))poll=setTimeout(async()=>{
      for(const row of jobs.values())if(row.state==='processing')await resume(row.request_key).catch(e=>ctx.ui.toast(errorText(e.message)));schedule();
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
          if(seconds>=30)void stop().catch(error=>ctx.ui.toast(errorText(error.message)));},250);render();return row;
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
    if(disposed)return [];
    if(!Array.isArray(result.jobs))throw Error('asr_jobs_invalid');
    for(const value of result.jobs){if(disposed)return [];if(value.session_id!==session_id)throw Error('asr_session_mismatch');const row=jobs.get(value.request_key)??{...value};receipt(row,value);jobs.set(row.request_key,row);
      if(row.state!=='prepared')await resume(row.request_key);}
    if(!disposed)render();return [...jobs.values()];
  }
  function onAuthLost(retired=false){
    clearTimeout(poll);poll=null;
    if(recording)void cancel().catch(()=>{});
    if(retired){jobs.clear();active=null;render();}
  }
  function dispose(){menuObserver?.disconnect();doc?.removeEventListener?.('mimi:language',onLanguage);disposed=true;++epoch;stopTimer();clearTimeout(poll);void capture.cancel();recordingUI(false);for(const row of jobs.values())if(row.preview)url?.revokeObjectURL(row.preview);panel?.remove();stylesheet?.remove();}
  return {start,stop,cancel,submit,resume,recover,restore,onAuthLost,insert:async key=>{const row=find(key);await applyTranscript(row,true);render();return row;},
    jobs:()=>[...jobs.values()],dispose};
}
const control=ctx=>{const api=controllers.get(ctx);if(!api)throw Error('asr_not_mounted');return api;};
export default {id:'asr',async mount(ctx){
  if(FIRST_RELEASE_ASR_DEFERRED){return ()=>{};}
  const api=createASRController(ctx);controllers.set(ctx,api);
  const offs=[
    ctx.on('chat:session',event=>{void api.restore(event.session_id).catch(error=>ctx.ui.toast(errorText(error.message)));}),
    ctx.on('auth:stale',()=>api.onAuthLost(false)),
    ctx.on('auth:retired',()=>api.onAuthLost(true)),
  ];
  const keydown=event=>{if(event.key==='Escape')void api.cancel().catch(error=>ctx.ui.toast(errorText(error.message)));};
  ctx.root.addEventListener('keydown',keydown);
  if(ctx.auth.authenticated){
    if(ctx.auth.allowed_sessions.length===1)void api.restore(ctx.auth.allowed_sessions[0]).catch(error=>ctx.ui.toast(errorText(error.message)));
    else if(ctx.auth.allowed_sessions.length>1 && typeof ctx.dispatch==='function'){
      void Promise.resolve().then(()=>ctx.dispatch('chat:draft-capture',{})).then(bound=>{
        if(bound?.session_id && ctx.auth.allowed_sessions.includes(bound.session_id))return api.restore(bound.session_id);
      }).catch(()=>{});
    }
  }
  return ()=>{offs.forEach(fn=>fn?.());ctx.root.removeEventListener('keydown',keydown);api.dispose();controllers.delete(ctx);};
},actions:{mic:async(p,c)=>{c?.prototype?.call?.('closeMenu');if(FIRST_RELEASE_ASR_DEFERRED)return deferredAsrResult();return control(c).start();},
  'stop-rec':(p,c)=>FIRST_RELEASE_ASR_DEFERRED?deferredAsrResult():control(c).stop(),
  'asr:cancel':(p,c)=>FIRST_RELEASE_ASR_DEFERRED?deferredAsrResult():control(c).cancel(),
  'asr:submit':(p,c)=>FIRST_RELEASE_ASR_DEFERRED?deferredAsrResult():control(c).submit(p.dataset?.key??p.request_key),
  'asr:recover':(p,c)=>FIRST_RELEASE_ASR_DEFERRED?deferredAsrResult():control(c).recover(p.dataset?.key??p.request_key),
  'asr:resume':(p,c)=>FIRST_RELEASE_ASR_DEFERRED?deferredAsrResult():control(c).resume(p.dataset?.key??p.request_key),
  'asr:insert':(p,c)=>FIRST_RELEASE_ASR_DEFERRED?deferredAsrResult():control(c).insert(p.dataset?.key??p.request_key)}};
