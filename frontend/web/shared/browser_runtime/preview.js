import {translator} from '../i18n.js';
import {drainPointerEvents} from './port.js';
import {mountPointerOverlay} from './pointer-beam.js';
const uiError=key=>Object.assign(Error(key),{browserCopyKey:key});
const NAMED_KEYS=new Set(['Enter','Return','Tab','Backspace','Escape','Delete','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End','PageUp','PageDown','Space','Plus']);
const MODIFIER_KEYS=new Set(['Control','Ctrl','Shift','Alt','Option','Meta','Command','Cmd']);
const isKeyChord=value=>{
 if(NAMED_KEYS.has(value)||MODIFIER_KEYS.has(value)||[...value].length===1)return true;
 if(!value.includes('+'))return false;
 const parts=value.split('+');
 if(parts.length<2)return false;
 const last=parts[parts.length-1];
 return parts.slice(0,-1).every(p=>MODIFIER_KEYS.has(p))&&(NAMED_KEYS.has(last)||MODIFIER_KEYS.has(last)||[...last].length===1);
};
function keyEventToInput(event){
 const raw=event?.key;
 if(typeof raw!=='string'||!raw||raw==='Unidentified'||raw==='Dead')return null;
 if(['Shift','Control','Alt','Meta','CapsLock','NumLock','ScrollLock'].includes(raw))return null;
 const mods=[];
 if(event.ctrlKey)mods.push('Control');
 if(event.altKey)mods.push('Alt');
 if(event.metaKey)mods.push('Meta');
 if(event.shiftKey&&(mods.length>0||NAMED_KEYS.has(raw)||raw===' '))mods.push('Shift');
 const mapped=raw===' '?'Space':(raw==='+'?'Plus':raw);
 if(mods.length>0){
  if(NAMED_KEYS.has(mapped)||[...mapped].length===1){
   const chord=[...mods,mapped].join('+');
   if(isKeyChord(chord))return {kind:'key',key:chord};
  }
  return null;
 }
 if(NAMED_KEYS.has(mapped))return {kind:'key',key:mapped};
 if([...raw].length===1&&!raw.includes('\0'))return {kind:'type_text',text:raw};
 return null;
}
const copy={
 detail:['错误详情（原文）','Error detail (original)'],
 '浏览器帧无效':['浏览器帧无效','Invalid browser frame'],
 '浏览器状态无效':['浏览器状态无效','Invalid browser state'],
 '浏览器上下文无效':['浏览器上下文无效','Invalid browser context'],
 '浏览器断开回执无效':['浏览器断开回执无效','Invalid browser disconnect receipt'],
 open:['打开预览','Open preview'],
 close:['关闭预览','Close preview'],
 refresh:['刷新画面','Refresh frame'],
 take:['接管控制','Take control'],
 release:['释放控制','Release control'],
 check:['检查状态','Check status'],
 key:['发送按键','Send key'],
 input:['浏览器按键','Browser key'],
 image:['浏览器预览','Browser preview'],
 video:['浏览器实时视频流','Live browser video stream'],
 more:['更多浏览器操作','More browser controls'],
 closed:['预览已关闭','Preview closed'],
 confirmed:['已确认','Confirmed'],
 unknown:['未确认','Unknown'],
 agent:['由助手控制','Controlled by agent'],
 stateClosed:['已关闭','Closed'],
 self:['由我控制','Controlled by you'],
 other:['由其他人控制','Controlled by another'],
 none:['无人控制','No controller'],
 opening:['正在打开预览','Opening preview'],
 browser:['浏览器','Browser'],
 generation:['代际','Generation'],
 modeNormal:['普通模式 (15fps)','Normal (15fps)'],
 modePerf:['性能模式 (60fps)','Performance (60fps)'],
 expand:['放大视图','Expand'],
 restore:['还原视图','Restore'],
 fullscreen:['全屏','Fullscreen'],
 exitFullscreen:['退出全屏','Exit fullscreen'],
 transportClosed:['未连接','Disconnected'],
 transportConnecting:['正在建立 Selkies WebRTC…','Connecting Selkies WebRTC…'],
 transportWebrtc:['Selkies WebRTC 连续流','Selkies WebRTC Live'],
 transportPng:['PNG 轮询 (2000ms)','PNG polling (2000ms)'],
 '浏览器帧已失效':['浏览器帧已失效','Browser frame expired'],
 '浏览器状态已失效':['浏览器状态已失效','Browser state expired'],
 '浏览器视口已改变':['浏览器视口已改变','Browser viewport changed'],
 '浏览器状态未确认':['浏览器状态未确认','Browser status unconfirmed'],
 '浏览器不可用':['浏览器不可用','Browser unavailable'],
};
export function openBrowserPreview(container) {
 if(!container)return false;
 const root=container.classList?.contains('brw-preview-root')?container:container.querySelector?.('.brw-preview-root')||container;
 if(typeof root?.__mimiBrowserOpen==='function'){void root.__mimiBrowserOpen();return true;}
 const btn=root?.querySelector?.('.brw-btn-open:not(:disabled)')||container.querySelector?.('.brw-btn-open:not(:disabled)');
 if(btn&&!btn.disabled){btn.click();return true;}
 return false;
}
export function mountBrowser(root,{port,onControlChange=null,pointerOptions={}}) {
 const doc=root.ownerDocument,win=doc.defaultView;
 let disposed=false,epoch=0,state=null,viewport=null,url=null,timer=null,autoRefreshTimer=null,frameInFlight=false,busy=false,moreOpen=false;
 let transportMode='closed',streamMode=pointerOptions.streamMode==='performance'?'performance':'normal';
 const defaultCaptureIntervalMs=m=>m==='performance'?55:180;
 let rtcPc=null,rtcDc=null,rtcPeerId=null,dcSeq=0,dcInputCount=0,dcTelemetryCount=0,pngFrameFetchCount=0;
 let expandMode='inline';
 let savedRootStyle=null;
 let rtcMeta={
  streamId:null,codec:null,mode:streamMode,targetFps:streamMode==='performance'?60:15,
  keyframeSeq:1,frameSeq:0,viewportKind:'wpe_browser_viewport',privacyRedacted:false,
  pipelineKind:'wpe_capture_aiortc_webrtc',isNativeGstreamerSelkies:false,
  captureIntervalMs:defaultCaptureIntervalMs(streamMode),
  totalFramesEmitted:0,uniqueVisualFrames:0,duplicateFrames:0,duplicateFrameRatio:0,
  effectiveVisualUpdateFps:0,privacySlateFrames:0,privacyFrameLeakCount:0,
  lastInputToVisualChangeMs:null,
 };
 let pointerDownInfo=null,lastMoveSentAt=0;
 const settleTimers=new Set();
 const autoRefreshMs=pointerOptions.autoRefreshMs===0?0:(Number(pointerOptions.autoRefreshMs)>0?Number(pointerOptions.autoRefreshMs):2000);
 const heading=doc.createElement('p'),open=doc.createElement('button'),close=doc.createElement('button'),refresh=doc.createElement('button'),take=doc.createElement('button'),release=doc.createElement('button'),check=doc.createElement('button'),input=doc.createElement('input'),key=doc.createElement('button'),img=doc.createElement('img'),more=doc.createElement('button');
 const video=doc.createElement('video'),transportBadge=doc.createElement('span'),modeBtn=doc.createElement('button'),expandBtn=doc.createElement('button'),fullscreenBtn=doc.createElement('button');
 const t=translator(copy,doc);let currentMessage='',currentDetail='';
 heading.className='brw-heading';
 open.type='button';open.className='brw-btn-open';
 close.type='button';close.className='brw-btn-close';
 refresh.type='button';refresh.className='brw-btn-refresh';
 take.type='button';take.className='brw-btn-take';
 release.type='button';release.className='brw-btn-release';
 check.type='button';check.className='brw-btn-check';
 input.className='brw-key-input';
 key.type='button';key.className='brw-btn-key';
 img.className='brw-canvas';img.style.maxWidth='100%';
 more.type='button';more.className='brw-btn-more';more.textContent='···';more.setAttribute('aria-expanded','false');
 video.className='brw-video';video.style.maxWidth='100%';video.autoplay=true;video.muted=true;video.playsInline=true;video.hidden=true;video.tabIndex=0;
 video.setAttribute('autoplay','');video.setAttribute('muted','');video.setAttribute('playsinline','');
 transportBadge.className='brw-transport-badge';transportBadge.setAttribute('role','status');
 modeBtn.type='button';modeBtn.className='brw-btn-mode';
 expandBtn.type='button';expandBtn.className='brw-btn-expand';expandBtn.setAttribute('aria-pressed','false');
 fullscreenBtn.type='button';fullscreenBtn.className='brw-btn-fullscreen';fullscreenBtn.setAttribute('aria-pressed','false');
 root.classList?.add('brw-preview-root');
 const setRootData=(k,v)=>{if(root.dataset)root.dataset[k]=v;else root.setAttribute?.(`data-${k.replace(/[A-Z]/g,m=>'-'+m.toLowerCase())}`,v);};
 setRootData('brwMore','false');
 setRootData('brwTransport','closed');
 setRootData('brwExpandMode','inline');
 // Strictly preserve root.children[0..14] DOM order (WP-1E & Selkies test invariants).
 root.append(heading,open,close,refresh,take,release,check,input,key,img);
 const pointerOverlay=mountPointerOverlay({root,img,win,doc,...pointerOptions});
 root.append(more,video,transportBadge,modeBtn,expandBtn,fullscreenBtn);
 root.__mimiPointerOverlay=pointerOverlay;
 const onImgLoad=()=>pointerOverlay.syncBounds();
 const onVideoResize=()=>pointerOverlay.syncBounds();
 img.addEventListener?.('load',onImgLoad);
 video.addEventListener?.('loadedmetadata',onVideoResize);
 video.addEventListener?.('resize',onVideoResize);
 const canUseWebRTC=()=>!pointerOptions.disableWebRTC && typeof win?.RTCPeerConnection==='function' && typeof port?.streamOffer==='function';
 const notifyControl=next=>{if(typeof onControlChange==='function'){try{onControlChange(next?{control:next.control,status:next.status,generation:next.generation,human_takeover_active:next.control!=='agent'}:{control:'agent',status:'closed',generation:null,human_takeover_active:false})}catch{}}};
 let pointerFrameFence=null,pointerFeed=null;
 function drawExpandControls(){
  expandBtn.textContent=expandMode==='expanded'?t('restore'):t('expand');
  expandBtn.setAttribute('aria-pressed',expandMode==='expanded'?'true':'false');
  fullscreenBtn.textContent=expandMode==='fullscreen'?t('exitFullscreen'):t('fullscreen');
  fullscreenBtn.setAttribute('aria-pressed',expandMode==='fullscreen'?'true':'false');
  setRootData('brwExpandMode',expandMode);
  root.classList?.toggle?.('brw-expanded',expandMode==='expanded');
  root.classList?.toggle?.('brw-fullscreen',expandMode==='fullscreen');
 }
 function applyRootExpandStyle(mode){
  if(!root.style)return;
  const keys=['position','inset','top','left','right','bottom','width','height','maxWidth','maxHeight','zIndex','background','padding','borderRadius','boxShadow','overflow','boxSizing'];
  if(mode==='inline'){
   if(savedRootStyle){
    for(const k of keys)root.style[k]=savedRootStyle[k]??'';
    savedRootStyle=null;
   }
   video.style.maxHeight='';
   video.style.width='';
   img.style.maxHeight='';
   return;
  }
  if(!savedRootStyle){
   savedRootStyle={};
   for(const k of keys)savedRootStyle[k]=root.style[k]??'';
  }
  const isFull=mode==='fullscreen';
  Object.assign(root.style,{
   position:'fixed',
   top:isFull?'0px':'16px',
   left:isFull?'0px':'16px',
   right:isFull?'0px':'16px',
   bottom:isFull?'0px':'16px',
   width:isFull?'100vw':'auto',
   height:isFull?'100vh':'auto',
   maxWidth:'none',
   maxHeight:'none',
   zIndex:isFull?'10000':'9999',
   background:'var(--sheet, var(--page, #111214))',
   padding:isFull?'12px':'16px',
   borderRadius:isFull?'0px':'20px',
   boxShadow:isFull?'none':'0 24px 64px rgba(0,0,0,0.42)',
   overflow:'auto',
   boxSizing:'border-box',
  });
  video.style.width='100%';
  video.style.maxHeight=isFull?'calc(100vh - 96px)':'calc(100vh - 128px)';
  img.style.maxHeight=isFull?'calc(100vh - 96px)':'calc(100vh - 128px)';
 }
 function syncPreviewAfterLayout(){
  pointerOverlay.syncBounds();
  if(transportMode==='selkies-webrtc')void video.play?.().catch?.(()=>{});
  if(typeof win?.requestAnimationFrame==='function'){
   win.requestAnimationFrame(()=>{if(!disposed)pointerOverlay.syncBounds();});
  }
 }
 function setExpandMode(nextMode){
  if(disposed)return expandMode;
  const target=nextMode==='fullscreen'?'fullscreen':(nextMode==='expanded'?'expanded':'inline');
  if(expandMode==='fullscreen'&&target!=='fullscreen'&&doc?.fullscreenElement===root){
   try{void doc.exitFullscreen?.()?.catch?.(()=>{});}catch{}
  }
  expandMode=target;
  applyRootExpandStyle(expandMode);
  drawExpandControls();
  syncPreviewAfterLayout();
  return expandMode;
 }
 async function toggleFullscreen(){
  if(disposed)return expandMode;
  if(expandMode==='fullscreen'||doc?.fullscreenElement===root){
   if(doc?.fullscreenElement===root){
    try{await doc.exitFullscreen?.();}catch{}
   }
   return setExpandMode('inline');
  }
  setExpandMode('fullscreen');
  if(typeof root.requestFullscreen==='function'){
   try{await root.requestFullscreen();}catch{}
   syncPreviewAfterLayout();
  }
  return expandMode;
 }
 const onFullscreenChange=()=>{
  if(disposed)return;
  if(doc?.fullscreenElement===root){
   expandMode='fullscreen';
   applyRootExpandStyle('fullscreen');
   drawExpandControls();
   syncPreviewAfterLayout();
  }else if(expandMode==='fullscreen'&&!doc?.fullscreenElement){
   expandMode='inline';
   applyRootExpandStyle('inline');
   drawExpandControls();
   syncPreviewAfterLayout();
  }
 };
 const onExpandKeydown=ev=>{
  if(disposed||ev?.key!=='Escape'||expandMode==='inline')return;
  ev.preventDefault?.();
  ev.stopPropagation?.();
  setExpandMode('inline');
 };
 doc.addEventListener?.('fullscreenchange',onFullscreenChange);
 doc.addEventListener?.('keydown',onExpandKeydown,true);
 function drawTransportBadge(){
  if(transportMode==='selkies-webrtc'){
   const codec=rtcMeta.codec||'VP8';
   const fps=rtcMeta.targetFps||(streamMode==='performance'?60:15);
   const intervalMs=rtcMeta.captureIntervalMs||defaultCaptureIntervalMs(streamMode);
   transportBadge.textContent=`${t('transportWebrtc')} · ${codec} · ${fps}fps (${intervalMs}ms)`;
  }else if(transportMode==='connecting'){
   transportBadge.textContent=t('transportConnecting');
  }else if(transportMode==='png-polling'){
   transportBadge.textContent=t('transportPng');
  }else{
   transportBadge.textContent=t('transportClosed');
  }
  transportBadge.setAttribute('data-brw-transport',transportMode);
  modeBtn.textContent=streamMode==='performance'?t('modePerf'):t('modeNormal');
  modeBtn.disabled=!state||busy||state.status!=='confirmed';
  drawExpandControls();
 }
 function setTransport(nextTransport){
  transportMode=nextTransport;
  setRootData('brwTransport',nextTransport);
  if(nextTransport==='selkies-webrtc'){
   video.hidden=false;
   img.hidden=true;
   pointerOverlay.setTarget?.(video);
  }else{
   video.hidden=true;
   img.hidden=false;
   pointerOverlay.setTarget?.(img);
  }
  drawTransportBadge();
  pointerOverlay.syncBounds();
 }
 function stopWebRTC(notifyServer=true){
  const pc=rtcPc,dc=rtcDc,peerId=rtcPeerId,handle=state?.handle;
  rtcPc=null;rtcDc=null;rtcPeerId=null;pointerDownInfo=null;
  if(dc){try{dc.onopen=dc.onmessage=dc.onclose=dc.onerror=null;dc.close?.();}catch{}}
  if(pc){try{pc.ontrack=pc.onicecandidate=pc.oniceconnectionstatechange=pc.onconnectionstatechange=null;pc.close?.();}catch{}}
  try{video.pause?.();}catch{}
  try{video.srcObject=null;}catch{}
  video.hidden=true;img.hidden=false;
  pointerOverlay.setTarget?.(img);
  if(notifyServer&&peerId&&handle&&typeof port?.streamClose==='function'){
   void port.streamClose(handle,peerId).catch(()=>{});
  }
 }
 async function waitForIceGathering(pc,timeoutMs=450){
  if(pc.iceGatheringState==='complete')return;
  await new Promise(resolve=>{
   let done=false;
   const finish=()=>{if(done)return;done=true;pc.removeEventListener?.('icegatheringstatechange',onChange);if(timerId!==null)win.clearTimeout?.(timerId);resolve();};
   const onChange=()=>{if(pc.iceGatheringState==='complete')finish();};
   pc.addEventListener?.('icegatheringstatechange',onChange);
   const timerId=typeof win.setTimeout==='function'?win.setTimeout(finish,timeoutMs):null;
  });
 }
 async function waitForFirstVideoFrame(token,pc,timeoutMs=4500){
  if((video.videoWidth||0)>0&&(video.videoHeight||0)>0)return true;
  return await new Promise(resolve=>{
   let done=false,pollId=null,timeoutId=null;
   const finish=ok=>{
    if(done)return;done=true;
    video.removeEventListener?.('loadeddata',check);
    video.removeEventListener?.('playing',check);
    video.removeEventListener?.('loadedmetadata',check);
    pc.removeEventListener?.('iceconnectionstatechange',onIce);
    if(pollId!==null)win.clearInterval?.(pollId);
    if(timeoutId!==null)win.clearTimeout?.(timeoutId);
    resolve(ok);
   };
   const check=()=>{
    if(disposed||token!==epoch||rtcPc!==pc){finish(false);return;}
    if((video.videoWidth||0)>0&&(video.videoHeight||0)>0){finish(true);return;}
    void video.play?.().catch?.(()=>{});
   };
   const onIce=()=>{
    if(pc.iceConnectionState==='failed'||pc.iceConnectionState==='closed')finish(false);
   };
   video.addEventListener?.('loadeddata',check);
   video.addEventListener?.('playing',check);
   video.addEventListener?.('loadedmetadata',check);
   pc.addEventListener?.('iceconnectionstatechange',onIce);
   if(typeof win.setInterval==='function')pollId=win.setInterval(check,60);
   if(typeof win.setTimeout==='function')timeoutId=win.setTimeout(()=>finish(false),timeoutMs);
  });
 }
 async function startWebRTC(token,s){
  if(!canUseWebRTC()||disposed||token!==epoch||!s||s.status!=='confirmed')return false;
  stopWebRTC(true);
  setTransport('connecting');
  let pc=null;
  try{
   pc=new win.RTCPeerConnection({iceServers:[]});
   rtcPc=pc;
   pc.addTransceiver?.('video',{direction:'recvonly'});
   const dc=pc.createDataChannel?.('selkies-control',{ordered:true})||null;
   rtcDc=dc;
   if(dc){
    dc.onmessage=ev=>{
     if(disposed||token!==epoch||rtcDc!==dc)return;
     try{
      const msg=JSON.parse(typeof ev.data==='string'?ev.data:'');
      if(msg?.type==='telemetry'){
       dcTelemetryCount++;
       const nextMode=msg.mode||rtcMeta.mode;
       rtcMeta={
        streamId:msg.stream_id||rtcMeta.streamId,
        codec:msg.codec||rtcMeta.codec,
        mode:nextMode,
        targetFps:Number(msg.target_fps)||rtcMeta.targetFps,
        keyframeSeq:Number(msg.keyframe_seq)||rtcMeta.keyframeSeq,
        frameSeq:Number(msg.frame_seq)||rtcMeta.frameSeq,
        viewportKind:msg.viewport_kind||rtcMeta.viewportKind,
        privacyRedacted:Boolean(msg.privacy_redacted),
        pipelineKind:typeof msg.pipeline_kind==='string'&&msg.pipeline_kind?msg.pipeline_kind:rtcMeta.pipelineKind,
        isNativeGstreamerSelkies:typeof msg.is_native_gstreamer_selkies==='boolean'?msg.is_native_gstreamer_selkies:rtcMeta.isNativeGstreamerSelkies,
        captureIntervalMs:Number.isFinite(Number(msg.capture_interval_ms))?Number(msg.capture_interval_ms):defaultCaptureIntervalMs(nextMode),
        totalFramesEmitted:Number.isFinite(Number(msg.total_frames_emitted))?Number(msg.total_frames_emitted):(Number.isFinite(Number(msg.encoded_frames))?Number(msg.encoded_frames):rtcMeta.totalFramesEmitted),
        uniqueVisualFrames:Number.isFinite(Number(msg.unique_visual_frames))?Number(msg.unique_visual_frames):rtcMeta.uniqueVisualFrames,
        duplicateFrames:Number.isFinite(Number(msg.duplicate_frames))?Number(msg.duplicate_frames):rtcMeta.duplicateFrames,
        duplicateFrameRatio:Number.isFinite(Number(msg.duplicate_frame_ratio))?Number(msg.duplicate_frame_ratio):rtcMeta.duplicateFrameRatio,
        effectiveVisualUpdateFps:Number.isFinite(Number(msg.effective_visual_update_fps))?Number(msg.effective_visual_update_fps):rtcMeta.effectiveVisualUpdateFps,
        privacySlateFrames:Number.isFinite(Number(msg.privacy_slate_frames))?Number(msg.privacy_slate_frames):rtcMeta.privacySlateFrames,
        privacyFrameLeakCount:Number.isFinite(Number(msg.privacy_frame_leak_count))?Number(msg.privacy_frame_leak_count):rtcMeta.privacyFrameLeakCount,
        lastInputToVisualChangeMs:msg.last_input_to_visual_change_ms===null||msg.last_input_to_visual_change_ms===undefined?rtcMeta.lastInputToVisualChangeMs:(Number.isFinite(Number(msg.last_input_to_visual_change_ms))?Number(msg.last_input_to_visual_change_ms):rtcMeta.lastInputToVisualChangeMs),
       };
       if(msg.mode==='normal'||msg.mode==='performance')streamMode=msg.mode;
       drawTransportBadge();
      }
     }catch{}
    };
   }
   pc.ontrack=ev=>{
    if(disposed||token!==epoch||rtcPc!==pc)return;
    const stream=(ev.streams&&ev.streams[0])||(typeof win.MediaStream==='function'&&ev.track?new win.MediaStream([ev.track]):null);
    if(stream)video.srcObject=stream;
    void video.play?.().catch?.(()=>{});
   };
   pc.onicecandidate=ev=>{
    if(disposed||token!==epoch||rtcPc!==pc||!ev?.candidate||!rtcPeerId||typeof port.streamIce!=='function')return;
    const cand=typeof ev.candidate.toJSON==='function'?ev.candidate.toJSON():{
     candidate:ev.candidate.candidate,sdpMid:ev.candidate.sdpMid,sdpMLineIndex:ev.candidate.sdpMLineIndex,
    };
    void port.streamIce(s.handle,rtcPeerId,cand).catch(()=>{});
   };
   const onDrop=()=>{
    if(disposed||token!==epoch||rtcPc!==pc)return;
    if(pc.iceConnectionState==='failed'||pc.iceConnectionState==='closed'||pc.connectionState==='failed'||pc.connectionState==='closed'){
     stopWebRTC(false);
     if(!disposed&&token===epoch&&state&&state.status==='confirmed'){
      setTransport('png-polling');
      void pullFrameSafe(token,state);
      scheduleAutoRefresh(token);
     }
    }
   };
   pc.oniceconnectionstatechange=onDrop;
   pc.onconnectionstatechange=onDrop;
   const offer=await pc.createOffer();
   if(disposed||token!==epoch||rtcPc!==pc){stopWebRTC(false);return false;}
   await pc.setLocalDescription(offer);
   await waitForIceGathering(pc,450);
   if(disposed||token!==epoch||rtcPc!==pc){stopWebRTC(false);return false;}
   const ans=await port.streamOffer(s.handle,s.generation,{
    type:'offer',sdp:pc.localDescription?.sdp||offer.sdp,mode:streamMode,
   });
   if(disposed||token!==epoch||rtcPc!==pc){
    if(ans?.peer_id&&typeof port.streamClose==='function')void port.streamClose(s.handle,ans.peer_id).catch(()=>{});
    stopWebRTC(false);return false;
   }
   if(!ans||typeof ans.sdp!=='string'||!ans.sdp||typeof ans.peer_id!=='string'){
    stopWebRTC(false);return false;
   }
   rtcPeerId=ans.peer_id;
   const ansMode=ans.mode||streamMode;
   rtcMeta={
    streamId:ans.stream_id||null,
    codec:ans.codec||'VP8',
    mode:ansMode,
    targetFps:Number(ans.target_fps)||(ansMode==='performance'?60:15),
    keyframeSeq:1,
    frameSeq:0,
    viewportKind:ans.viewport_kind||'wpe_browser_viewport',
    privacyRedacted:false,
    pipelineKind:typeof ans.pipeline_kind==='string'&&ans.pipeline_kind?ans.pipeline_kind:'wpe_capture_aiortc_webrtc',
    isNativeGstreamerSelkies:typeof ans.is_native_gstreamer_selkies==='boolean'?ans.is_native_gstreamer_selkies:false,
    captureIntervalMs:Number.isFinite(Number(ans.capture_interval_ms))?Number(ans.capture_interval_ms):defaultCaptureIntervalMs(ansMode),
    totalFramesEmitted:0,
    uniqueVisualFrames:0,
    duplicateFrames:0,
    duplicateFrameRatio:0,
    effectiveVisualUpdateFps:0,
    privacySlateFrames:0,
    privacyFrameLeakCount:0,
    lastInputToVisualChangeMs:null,
   };
   await pc.setRemoteDescription({type:ans.type||'answer',sdp:ans.sdp});
   const gotVideo=await waitForFirstVideoFrame(token,pc,4500);
   if(!gotVideo||disposed||token!==epoch||rtcPc!==pc){
    stopWebRTC(true);return false;
   }
   // Immediately stop all PNG polling once continuous WebRTC video frames are live!
   stopAutoRefreshTimer();clearSettleTimers();clearImage();
   setTransport('selkies-webrtc');
   return true;
  }catch{
   stopWebRTC(true);
   return false;
  }
 }
 async function setStreamMode(nextMode){
  const target=nextMode==='performance'?'performance':'normal';
  if(disposed)return null;
  streamMode=target;
  rtcMeta.mode=target;
  rtcMeta.targetFps=target==='performance'?60:15;
  rtcMeta.captureIntervalMs=defaultCaptureIntervalMs(target);
  drawTransportBadge();
  if(!state||state.status!=='confirmed')return {mode:target};
  if(typeof port?.streamMode==='function'){
   try{
    const res=await port.streamMode(state.handle,state.generation,target);
    if(res&&typeof res==='object'){
     rtcMeta.mode=res.mode||target;
     rtcMeta.targetFps=Number(res.target_fps)||(target==='performance'?60:15);
     rtcMeta.captureIntervalMs=Number.isFinite(Number(res.capture_interval_ms))?Number(res.capture_interval_ms):defaultCaptureIntervalMs(rtcMeta.mode);
     if(Number.isFinite(Number(res.keyframe_seq)))rtcMeta.keyframeSeq=Number(res.keyframe_seq);
     if(res.codec)rtcMeta.codec=res.codec;
     streamMode=rtcMeta.mode;
     drawTransportBadge();
    }
    return res;
   }catch{}
  }
  if(rtcDc?.readyState==='open'){
   try{rtcDc.send(JSON.stringify({type:'mode',generation:state.generation,mode:target}));}catch{}
  }
  return {mode:streamMode};
 }
 function stopPointerFeed(reason){
  const feed=pointerFeed;
  pointerFeed=null;
  pointerFrameFence=null;
  feed?.controller.abort();
  feed?.stop?.();
  if(reason)pointerOverlay.clear(reason);
 }
 function samePointerSource(feed) {
  return !disposed && pointerFeed===feed && feed.token===epoch && state?.handle===feed.handle &&
    state.generation===feed.generation && state.status==='confirmed' && state.control==='agent';
 }
 function flushPointerFrame() {
  if(transportMode==='selkies-webrtc')return;
  const feed=pointerFeed;
  if(!feed||!samePointerSource(feed)||!pointerFrameFence?.pending||busy||frameInFlight)return;
  pointerFrameFence.pending=false;
  void frame(feed.token,state,()=>samePointerSource(feed)&&!busy).catch(()=>{
   if(samePointerSource(feed))pointerOverlay.clear('paused');
  });
 }
 function acceptPointer(batch,feed) {
  if(!samePointerSource(feed))return;
  if(batch.handle!==state.handle||batch.generation!==state.generation||batch.owner!=='agent'||!batch.connected
     ||['paused','disconnected'].includes(batch.pointer?.state)){
   stopPointerFeed(batch.connected?'paused':'disconnected');
   return;
  }
  const fence={expectedHandle:state.handle,expectedGeneration:state.generation};
  if(Array.isArray(batch.events)&&typeof pointerOverlay.ingestEvents==='function')pointerOverlay.ingestEvents(batch,fence);
  else pointerOverlay.update(batch,fence);
  const events=batch.events??[{
   ...batch.pointer,seq:batch.event_seq,scene_generation:batch.scene_generation,
  }];
  if(!pointerFrameFence){
   // The initial latest-only snapshot may include a historical click.
   pointerFrameFence={seq:batch.events?0:batch.event_seq,
     scene:events[0]?.scene_generation??batch.scene_generation,pending:false};
  }
  for(const event of events){
   if(event.seq<=pointerFrameFence.seq)continue;
   if(event.scene_generation>pointerFrameFence.scene||
      (event.state==='click'&&event.confirmed===true))pointerFrameFence.pending=true;
   pointerFrameFence.seq=event.seq;
   pointerFrameFence.scene=event.scene_generation;
  }
  // An empty baseline has no action to replay, but establishes the scene fence.
  if(!events.length && batch.event_seq>pointerFrameFence.seq){
   pointerFrameFence.seq=batch.event_seq;
   pointerFrameFence.scene=batch.scene_generation;
  }
  flushPointerFrame();
 }
 function syncPointer(token,next) {
  if(!next||next.status!=='confirmed'||next.control!=='agent'){
   stopPointerFeed(next?.status==='closed'?'disconnected':'paused');
   return;
  }
  if(pointerFeed?.handle===next.handle&&pointerFeed.generation===next.generation)return;
  stopPointerFeed();
  const feed={token,handle:next.handle,generation:next.generation,controller:new AbortController(),stop:null};
  pointerFeed=feed;
  const onBatch=batch=>acceptPointer(batch,feed);
  const onError=error=>{if(samePointerSource(feed)){
   stopPointerFeed(error?.status===410?'disconnected':'paused');
  }};
  const options={sinceSeq:0,onBatch,onError,signal:feed.controller.signal};
  if(typeof port.subscribePointer==='function'){
   const stop=port.subscribePointer(feed.handle,feed.generation,options);
   if(typeof stop==='function'){
    if(feed.controller.signal.aborted)stop();
    else feed.stop=stop;
   }
  }else if(typeof port.pointerEvents==='function'){
   void drainPointerEvents((seq,signal)=>port.pointerEvents(feed.handle,feed.generation,seq,signal),
     {...options,pollMs:Number(pointerOptions.pollMs)||100});
  }else if(typeof port.pointer==='function'){
   // Older test ports only implement the legacy snapshot.
   let inFlight=false;
   const poll=async()=>{
    if(inFlight||!samePointerSource(feed))return;
    inFlight=true;
    try{onBatch(await port.pointer(feed.handle,feed.generation));}
    catch(error){onError(error);}
    finally{inFlight=false;}
   };
   const id=win.setInterval(poll,Number(pointerOptions.pollMs)||66);
   feed.stop=()=>win.clearInterval(id);
   void poll();
  }
 }
 function draw(message,detail=''){currentMessage=message||'';currentDetail=detail;if(currentMessage){heading.textContent=(state?.status==='unknown'?t('unknown')+' · ':'')+t(currentMessage)+(currentDetail?' · '+t('detail')+': '+currentDetail:'');heading.removeAttribute('title');}else if(!state){heading.textContent=t('closed');heading.removeAttribute('title');}else if(state.status==='confirmed'){heading.textContent=t(state.control);heading.dataset.generation=String(state.generation);heading.title=`${t('browser')} ${t(state.status)} · ${t(state.control)} · ${t('generation')} ${state.generation}`;}else{heading.textContent=`${t('browser')} ${t(state.status==='closed'?'stateClosed':state.status)} · ${t(state.control)}`;heading.dataset.generation=String(state.generation);heading.title=`${t('generation')} ${state.generation}`;}const active=!!state;setRootData('brwState',!state?'closed':(state.control==='self'?'self':'agent'));open.disabled=active||busy;close.disabled=!active;refresh.disabled=!active||busy||state.status!=='confirmed';take.disabled=!active||busy||state.status!=='confirmed'||state.control==='self';release.disabled=!active||busy||state.status!=='confirmed'||state.control!=='self';check.disabled=!active||busy;input.disabled=key.disabled=!active||busy||state.status!=='confirmed'||state.control!=='self';drawTransportBadge();}
 function onLanguage(){for(const [el,k] of [[open,'open'],[close,'close'],[refresh,'refresh'],[take,'take'],[release,'release'],[check,'check'],[key,'key']])el.textContent=t(k);input.setAttribute('aria-label',t('input'));more.setAttribute('aria-label',t('more'));img.alt=t('image');video.setAttribute('aria-label',t('video'));draw(currentMessage,currentDetail);}
 doc.addEventListener?.('mimi:language',onLanguage);
 function clearImage(){if(url){win.URL.revokeObjectURL(url);url=null}img.removeAttribute('src')}
 const sameViewport=v=>!!viewport && v?.width===viewport.width && v?.height===viewport.height;
 const clearSettleTimers=()=>{if(typeof win.clearTimeout==='function'){for(const id of settleTimers)win.clearTimeout(id);}settleTimers.clear();};
 const stopAutoRefreshTimer=()=>{if(autoRefreshTimer!==null){win.clearTimeout?.(autoRefreshTimer);autoRefreshTimer=null;}};
 function stop(){epoch++;pointerFrameFence=null;if(timer!==null){win.clearInterval(timer);timer=null}stopPointerFeed();stopAutoRefreshTimer();clearSettleTimers();stopWebRTC(true);pointerOverlay.clear('disconnected');const old=state;state=null;viewport=null;busy=false;clearImage();setTransport('closed');draw();notifyControl(null);if(old)void port.disconnect(old.handle,old.generation).catch(()=>{});}
 async function frame(token,s,canPresent=()=>true){frameInFlight=true;pngFrameFetchCount++;try{const r=await port.frame(s.handle,s.generation);if(disposed||token!==epoch||!state||state.handle!==s.handle||state.generation!==s.generation||!canPresent())return;if(r.state.handle!==s.handle||r.state.generation!==s.generation||r.state.control!==s.control||r.state.status!=='confirmed'||!sameViewport(s.viewport)||!sameViewport(r.state.viewport))throw uiError('浏览器帧已失效');clearImage();url=win.URL.createObjectURL(new win.Blob([r.bytes],{type:'image/png'}));img.src=url;pointerOverlay.syncBounds();}finally{frameInFlight=false;queueMicrotask(flushPointerFrame);}}
 async function pullFrameSafe(token,s){if(transportMode==='selkies-webrtc'||disposed||token!==epoch||!state||state.handle!==s.handle||state.generation!==s.generation||state.status!=='confirmed'||busy||frameInFlight)return;try{await frame(token,s,()=>!busy&&state?.status==='confirmed');}catch(e){if(e?.browserCopyKey&&!disposed&&token===epoch&&state?.handle===s.handle&&state?.generation===s.generation){clearImage();stopPointerFeed('paused');state={...state,status:'unknown'};draw(e.browserCopyKey,'');}}}
 function scheduleSettlePulls(token,s){clearSettleTimers();if(transportMode==='selkies-webrtc'||typeof win.setTimeout!=='function'||disposed||token!==epoch||!s||s.status!=='confirmed')return;for(const delay of [650,1600]){const id=win.setTimeout(()=>{settleTimers.delete(id);void pullFrameSafe(token,s);},delay);settleTimers.add(id);}}
 function scheduleAutoRefresh(token){stopAutoRefreshTimer();if(transportMode==='selkies-webrtc'||autoRefreshMs<=0||typeof win.setTimeout!=='function'||disposed||token!==epoch||!state)return;autoRefreshTimer=win.setTimeout(async()=>{autoRefreshTimer=null;if(disposed||token!==epoch||!state||transportMode==='selkies-webrtc')return;if(state.status==='confirmed'&&!busy){await pullFrameSafe(token,state);}if(!disposed&&token===epoch&&state&&transportMode!=='selkies-webrtc'){scheduleAutoRefresh(token);}},autoRefreshMs);}
 async function action(fn,confirm=false,{settle=false}={}){if(!state||busy||disposed)return;const old=state,token=epoch;busy=true;draw();try{const next=await fn(old);if(disposed||token!==epoch||!state||state.handle!==old.handle||state.generation!==old.generation){if(next?.handle===old.handle && Number.isSafeInteger(next.generation) && next.generation>=old.generation)void port.disconnect(next.handle,next.generation).catch(()=>{});return}if(next.handle!==old.handle||next.generation<old.generation)throw uiError('浏览器状态已失效');if(!sameViewport(next.viewport)){if(next.generation>old.generation)void port.disconnect(next.handle,next.generation).catch(()=>{});throw uiError('浏览器视口已改变')}const liveWebrtc=transportMode==='selkies-webrtc';if(next.generation!==old.generation){if(!liveWebrtc)clearImage();clearSettleTimers();stopPointerFeed('paused');}state=next;syncPointer(token,next);if(!liveWebrtc){if(confirm && next.status==='confirmed')await frame(token,next);if(settle && next.status==='confirmed')scheduleSettlePulls(token,next);}else if(next.control==='self'){video.focus?.({preventScroll:true});}draw();notifyControl(next);}catch(e){if(!disposed&&token===epoch){stopAutoRefreshTimer();clearSettleTimers();stopWebRTC(true);clearImage();stopPointerFeed('paused');state={...old,status:'unknown'};setTransport('closed');draw(e.browserCopyKey||'浏览器状态未确认',e.browserCopyKey?'':(e.message||''))}}finally{if(!disposed&&token===epoch){busy=false;draw(currentMessage,currentDetail);flushPointerFrame()}}}
 function sendInput(event,{confirmFallback=true}={}){
  if(!state||state.control!=='self'||state.status!=='confirmed'||!event)return false;
  if(transportMode==='selkies-webrtc'&&rtcDc?.readyState==='open'){
   try{
    rtcDc.send(JSON.stringify({type:'input',seq:++dcSeq,generation:state.generation,...event}));
    dcInputCount++;
    return true;
   }catch{}
  }
  void action(s=>port.input(s.handle,s.generation,event),confirmFallback,{settle:confirmFallback});
  return true;
 }
 function mapSurfaceCoords(el,clientX,clientY){
  if(!state||!state.viewport)return null;
  const r=el.getBoundingClientRect();
  if(!(r.width>0&&r.height>0))return null;
  const x=(clientX-r.left)*state.viewport.width/r.width;
  const y=(clientY-r.top)*state.viewport.height/r.height;
  if(!(x>=0&&x<state.viewport.width&&y>=0&&y<state.viewport.height))return null;
  return {x,y};
 }
 async function triggerOpen(){if(disposed||busy||state)return false;busy=true;const token=++epoch;draw('opening');let next;try{next=await port.open();if(disposed||token!==epoch){void port.disconnect(next.handle,next.generation).catch(()=>{});return false;}state=next;viewport={...next.viewport};timer=win.setInterval(()=>{if(state&&state.status==='confirmed'&&!busy&&!disposed)void action(s=>port.renew(s.handle,s.generation))},10500);syncPointer(token,next);let rtcOk=false;if(next.status==='confirmed'&&canUseWebRTC()){rtcOk=await startWebRTC(token,next);}if(disposed||token!==epoch){stopWebRTC(true);return false;}if(!rtcOk){setTransport('png-polling');if(next.status==='confirmed')await frame(token,next);scheduleAutoRefresh(token);}draw();notifyControl(next);return true;}catch(e){if(!disposed&&token===epoch){if(next)void port.disconnect(next.handle,next.generation).catch(()=>{});if(timer!==null){win.clearInterval(timer);timer=null}stopPointerFeed();stopAutoRefreshTimer();clearSettleTimers();stopWebRTC(true);pointerOverlay.clear('disconnected');state=null;viewport=null;clearImage();setTransport('closed');draw(e.browserCopyKey||'浏览器不可用',e.browserCopyKey?'':(e.message||''))}return false;}finally{if(!disposed&&token===epoch){busy=false;draw(currentMessage,currentDetail);flushPointerFrame()}}}
 open.addEventListener('click',()=>{void triggerOpen();});
 root.__mimiBrowserOpen=triggerOpen;
 root.__mimiBrowserSetStreamMode=setStreamMode;
 root.__mimiBrowserSetExpandMode=setExpandMode;
 root.__mimiBrowserToggleExpand=()=>setExpandMode(expandMode==='expanded'?'inline':'expanded');
 root.__mimiBrowserToggleFullscreen=toggleFullscreen;
 root.__mimiSelkiesDiagnostics=()=>({
  transport:transportMode,
  pipeline_kind:rtcMeta.pipelineKind,
  pipelineKind:rtcMeta.pipelineKind,
  is_native_gstreamer_selkies:rtcMeta.isNativeGstreamerSelkies,
  isNativeGstreamerSelkies:rtcMeta.isNativeGstreamerSelkies,
  capture_interval_ms:rtcMeta.captureIntervalMs,
  captureIntervalMs:rtcMeta.captureIntervalMs,
  peerId:rtcPeerId,
  streamId:rtcMeta.streamId,
  mode:streamMode,
  codec:rtcMeta.codec,
  targetFps:rtcMeta.targetFps,
  keyframeSeq:rtcMeta.keyframeSeq,
  frameSeq:rtcMeta.frameSeq,
  viewportKind:rtcMeta.viewportKind,
  privacyRedacted:rtcMeta.privacyRedacted,
  privacy_redacted:rtcMeta.privacyRedacted,
  total_frames_emitted:rtcMeta.totalFramesEmitted,
  totalFramesEmitted:rtcMeta.totalFramesEmitted,
  unique_visual_frames:rtcMeta.uniqueVisualFrames,
  uniqueVisualFrames:rtcMeta.uniqueVisualFrames,
  duplicate_frames:rtcMeta.duplicateFrames,
  duplicateFrames:rtcMeta.duplicateFrames,
  duplicate_frame_ratio:rtcMeta.duplicateFrameRatio,
  duplicateFrameRatio:rtcMeta.duplicateFrameRatio,
  effective_visual_update_fps:rtcMeta.effectiveVisualUpdateFps,
  effectiveVisualUpdateFps:rtcMeta.effectiveVisualUpdateFps,
  privacy_slate_frames:rtcMeta.privacySlateFrames,
  privacySlateFrames:rtcMeta.privacySlateFrames,
  privacy_frame_leak_count:rtcMeta.privacyFrameLeakCount,
  privacyFrameLeakCount:rtcMeta.privacyFrameLeakCount,
  last_input_to_visual_change_ms:rtcMeta.lastInputToVisualChangeMs,
  lastInputToVisualChangeMs:rtcMeta.lastInputToVisualChangeMs,
  expandMode,
  isFullscreen:expandMode==='fullscreen',
  pcConnectionState:rtcPc?.connectionState||null,
  iceConnectionState:rtcPc?.iceConnectionState||null,
  dcState:rtcDc?.readyState||null,
  dcInputCount,
  dcTelemetryCount,
  videoWidth:video.videoWidth||0,
  videoHeight:video.videoHeight||0,
  videoPaused:Boolean(video.paused),
  totalVideoFrames:video.getVideoPlaybackQuality?.()?.totalVideoFrames??null,
  droppedVideoFrames:video.getVideoPlaybackQuality?.()?.droppedVideoFrames??null,
  pngPollActive:autoRefreshTimer!==null,
  pngFrameFetchCount,
  control:state?.control||null,
  generation:state?.generation||null,
  status:state?.status||'closed',
 });
 root.__mimiSelkiesStats=async()=>{
  if(!rtcPc?.getStats)return null;
  const report=await rtcPc.getStats();
  const videoInbound=[];
  report.forEach(s=>{if(s.type==='inbound-rtp'&&s.kind==='video')videoInbound.push({framesDecoded:s.framesDecoded??0,framesReceived:s.framesReceived??0,bytesReceived:s.bytesReceived??0,framesPerSecond:s.framesPerSecond??null,frameWidth:s.frameWidth??null,frameHeight:s.frameHeight??null});});
  return {connectionState:rtcPc.connectionState,iceConnectionState:rtcPc.iceConnectionState,videoInbound};
 };
 more.addEventListener('click',()=>{if(disposed)return;moreOpen=!moreOpen;setRootData('brwMore',moreOpen?'true':'false');more.setAttribute('aria-expanded',moreOpen?'true':'false');});
 modeBtn.addEventListener('click',()=>{if(!state||busy||disposed||state.status!=='confirmed')return;void setStreamMode(streamMode==='performance'?'normal':'performance');});
 expandBtn.addEventListener('click',()=>{if(disposed)return;setExpandMode(expandMode==='expanded'?'inline':'expanded');});
 fullscreenBtn.addEventListener('click',()=>{if(disposed)return;void toggleFullscreen();});
 close.addEventListener('click',stop);
 refresh.addEventListener('click',()=>{
  if(transportMode==='selkies-webrtc'&&rtcDc?.readyState==='open'&&state?.status==='confirmed'){
   try{rtcDc.send(JSON.stringify({type:'keyframe',generation:state.generation}));return;}catch{}
  }
  void action(async s=>{await frame(epoch,s);return s});
 });
 take.addEventListener('click',()=>action(s=>port.takeover(s.handle,s.generation),true));
 release.addEventListener('click',()=>action(s=>port.release(s.handle,s.generation),true));
 check.addEventListener('click',()=>action(s=>port.status(s.handle)));
 key.addEventListener('click',()=>{const value=input.value;if(state?.control==='self'&&state.status==='confirmed'&&typeof value==='string'&&value.length&&!value.includes('\0')){const event=isKeyChord(value)?{kind:'key',key:value}:([...value].length<=4096?{kind:'type_text',text:value}:null);if(event)sendInput(event,{confirmFallback:true});}});
 img.addEventListener('click',event=>{if(!state||state.control!=='self'||state.status!=='confirmed')return;const pt=mapSurfaceCoords(img,event.clientX,event.clientY);if(pt)void action(s=>port.input(s.handle,s.generation,{kind:'click',x:pt.x,y:pt.y}),true,{settle:true})});
 img.addEventListener('wheel',event=>{if(!state||state.control!=='self'||state.status!=='confirmed')return;const dx=Math.max(-10000,Math.min(10000,Math.trunc(Number(event.deltaX)||0)));const dy=Math.max(-10000,Math.min(10000,Math.trunc(Number(event.deltaY)||0)));if(dx===0&&dy===0)return;event.preventDefault?.();void action(s=>port.input(s.handle,s.generation,{kind:'scroll',dx,dy}),true,{settle:true});},{passive:false});
 video.addEventListener('pointerdown',event=>{
  if(!state||state.control!=='self'||state.status!=='confirmed')return;
  if(typeof event.button==='number'&&event.button!==0)return;
  const pt=mapSurfaceCoords(video,event.clientX,event.clientY);
  if(!pt)return;
  video.focus?.({preventScroll:true});
  pointerDownInfo={x:pt.x,y:pt.y,moved:false,pointerId:event.pointerId};
  try{if(event.pointerId!=null)video.setPointerCapture?.(event.pointerId);}catch{}
 });
 video.addEventListener('pointermove',event=>{
  if(!pointerDownInfo||!state||state.control!=='self'||state.status!=='confirmed')return;
  const pt=mapSurfaceCoords(video,event.clientX,event.clientY);
  if(!pt)return;
  if(!pointerDownInfo.moved){
   if(Math.hypot(pt.x-pointerDownInfo.x,pt.y-pointerDownInfo.y)<6)return;
   pointerDownInfo.moved=true;
   sendInput({kind:'mouse_down',x:pointerDownInfo.x,y:pointerDownInfo.y,button:'left'},{confirmFallback:false});
  }
  const now=Date.now();
  if(now-lastMoveSentAt>=40){
   lastMoveSentAt=now;
   sendInput({kind:'move',x:pt.x,y:pt.y},{confirmFallback:false});
  }
 });
 const finishVideoPointer=event=>{
  if(!pointerDownInfo)return;
  const info=pointerDownInfo;
  pointerDownInfo=null;
  try{if(info.pointerId!=null)video.releasePointerCapture?.(info.pointerId);}catch{}
  if(!state||state.control!=='self'||state.status!=='confirmed')return;
  const pt=mapSurfaceCoords(video,event.clientX,event.clientY)||{x:info.x,y:info.y};
  if(info.moved){
   sendInput({kind:'mouse_up',x:pt.x,y:pt.y,button:'left'},{confirmFallback:true});
  }else{
   sendInput({kind:'click',x:pt.x,y:pt.y},{confirmFallback:true});
  }
 };
 video.addEventListener('pointerup',finishVideoPointer);
 video.addEventListener('pointercancel',()=>{pointerDownInfo=null;});
 video.addEventListener('wheel',event=>{
  if(!state||state.control!=='self'||state.status!=='confirmed')return;
  const dx=Math.max(-10000,Math.min(10000,Math.trunc(Number(event.deltaX)||0)));
  const dy=Math.max(-10000,Math.min(10000,Math.trunc(Number(event.deltaY)||0)));
  if(dx===0&&dy===0)return;
  event.preventDefault?.();
  sendInput({kind:'scroll',dx,dy},{confirmFallback:true});
 },{passive:false});
 video.addEventListener('keydown',event=>{
  if(!state||state.control!=='self'||state.status!=='confirmed')return;
  const mapped=keyEventToInput(event);
  if(!mapped)return;
  event.preventDefault?.();
  event.stopPropagation?.();
  sendInput(mapped,{confirmFallback:true});
 });
 onLanguage();
 const dispose=()=>{if(disposed)return;if(expandMode!=='inline')setExpandMode('inline');doc.removeEventListener?.('mimi:language',onLanguage);doc.removeEventListener?.('fullscreenchange',onFullscreenChange);doc.removeEventListener?.('keydown',onExpandKeydown,true);img.removeEventListener?.('load',onImgLoad);video.removeEventListener?.('loadedmetadata',onVideoResize);video.removeEventListener?.('resize',onVideoResize);stop();pointerOverlay.destroy();delete root.__mimiPointerOverlay;delete root.__mimiBrowserOpen;delete root.__mimiBrowserSetStreamMode;delete root.__mimiBrowserSetExpandMode;delete root.__mimiBrowserToggleExpand;delete root.__mimiBrowserToggleFullscreen;delete root.__mimiSelkiesDiagnostics;delete root.__mimiSelkiesStats;disposed=true;root.replaceChildren()};
 dispose.open=triggerOpen;
 dispose.setStreamMode=setStreamMode;
 dispose.setExpandMode=setExpandMode;
 dispose.toggleFullscreen=toggleFullscreen;
 return dispose;
}
