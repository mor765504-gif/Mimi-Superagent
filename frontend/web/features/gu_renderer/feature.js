import { createBlockStore } from '../../shared/genui-state.js';
import { guMorph, guMorphWork, guWorkCounters, clearRenderStamps, trackControlInteraction, esc, setGenuiLeaves, getGenuiLeaves, getGenuiResolveRef } from '../../shared/genui/renderer.js';
import { renderMarkdown } from '../../shared/genui/markdown.js';
import { projectMessagePlainText } from '../../shared/genui/plain-projector.js';
import { applyGenuiCardTransition } from '../../shared/activity/index.js';
import {translator, mapUserError, language} from '../../shared/i18n.js';
import { SIGNED_LIFE_TAGS } from '../../shared/genui/blocks.js';
import { mapRegionLabel } from '../../shared/genui/templates/apple-maps-client.js';
import { buildLifeAppleCloudActionPayload } from '../../shared/genui/templates/life-apple-cloud.js';

const copy={src:['秘秘写的','Mimi’s source'],plain:['企业微信里','Plain text'],diag:['诊断','Diagnostics']};

export const GENUI_V17M_STYLESHEET_PATH = '/web/shared/genui/genui-v17m.css';
export const GENUI_V2_STYLESHEET_PATH = '/web/shared/genui/genui-v2.css';

const instances=new WeakMap();
const activeStores=[];
const same=(b,d)=>b.session_id===d.sessionId && b.message_id===d.messageId && b.block_id===d.blockId;
export { setGenuiLeaves, getGenuiLeaves };
export function blockHTML(b) {
 const key=encodeURIComponent(JSON.stringify([b.presentation_key||[b.session_id,b.message_id],b.block_id]));
 return `<div data-k="${key}" data-gu-block="${key}" data-status="${esc(b.status)}" data-lac-actions-enabled="${b.actions_enabled===true}" data-lac-block-id="${esc(b.block_id)}">${b.html}</div>`;
}
export function getRenderer(ctx) { return instances.get(ctx.root); }

function resolvePortStore(firstArg) {
 if (firstArg && typeof firstArg === 'object') {
  if (typeof firstArg.getBlockState === 'function') return firstArg;
  if (firstArg.root && instances.has(firstArg.root)) return instances.get(firstArg.root);
  if (instances.has(firstArg)) return instances.get(firstArg);
 }
 return null;
}

// W05 read-only state port: supports both (messageId, blockId, options) and (ctxOrStore, messageId, blockId, options).
export function getBlockState(a, b, c, d) {
 const explicitStore = resolvePortStore(a);
 if (explicitStore) return explicitStore.getBlockState(b, c, d);
 const fallbackStore = activeStores[activeStores.length - 1];
 return fallbackStore ? fallbackStore.getBlockState(a, b, c) : null;
}

export async function flushPendingControlState(a, b, c, d) {
 const explicitStore = resolvePortStore(a);
 if (explicitStore) return explicitStore.flushPendingControlState(b, c, d);
 const fallbackStore = activeStores[activeStores.length - 1];
 return fallbackStore ? fallbackStore.flushPendingControlState(a, b, c) : null;
}
export function restoreNativeHistory(store,history) {
 for(const m of history.messages||[]) {
  const sid=m.session_id||history.session_id,mid=m.message_id??m.stream_message_id;
  if(m.role!=='assistant'||typeof m.content!=='string'||mid==null)continue;
  store.restore({session_id:sid,message_id:m.message_id??null,stream_message_id:m.stream_message_id,
   origin_session_id:history.origin_session_id||m.origin_session_id||sid,run_id:m.run_id||null,
   native_identity:m.native_identity,presentation_key:m.presentation_key||m.local_key,
   content:m.content,blocks:[],final_received:true,terminal:null,failure:null,
   ...(m.refs?{refs:m.refs}:{})},{provenance:'native-history'});
 }
}
export default {
 id:'gu_renderer',
 mount(ctx) {
  const doc=ctx.root.ownerDocument, t=translator(copy,doc);
  const originals={};
  let disposed=false;
  let injectedStylesheet=null;
  let injectedV2Stylesheet=null;
  if(doc?.head&&typeof doc.createElement==='function'&&!doc.head.querySelector?.('[data-genui-v17m-css]')){
   const link=doc.createElement('link');
   link.rel='stylesheet';
   link.dataset.genuiV17mCss='true';
   link.href=GENUI_V17M_STYLESHEET_PATH;
   doc.head.appendChild(link);
   injectedStylesheet=link;
  }
  if(doc?.head&&typeof doc.createElement==='function'&&!doc.head.querySelector?.('[data-genui-v2-css]')){
   const link2=doc.createElement('link');
   link2.rel='stylesheet';
   link2.dataset.genuiV2Css='true';
   link2.href=GENUI_V2_STYLESHEET_PATH;
   doc.head.appendChild(link2);
   injectedV2Stylesheet=link2;
  }
  const incremental=ctx.genuiFlags?.incremental_rendering===true;
  const nodesByKey=new Map(),indexed=new Map(),pending=new Map(),capabilityBySession=new Map(),materializing=new Map();
  const win=doc?.defaultView||globalThis;let frame=null,frameId=0,jobId=0,activeJob=null,authorityEpoch=0,renderingReason=null;
  const compileOwners=new Map(),received=new Map(),textCache=new Map(),patchJobs=new Map(),resizeJobs=new Map(),naturalHeights=new WeakMap(),sizeObservers=new Map(),boundLeafSlots=new WeakMap();
  const frameBudget=4;
  const preparedJobs=new Map(),lastCommitFrames=new Map();
  let inAnimationFrame=false,currentRafTimestamp=null;
  let lacAuthority=true;
  const attestedLifeBlocks=new Map();

  const initialLeaves=ctx.leaves||ctx.genuiLeaves||ctx.ui?.genuiLeaves||null;
  const initialResolveRef=ctx.resolveRef||ctx.ui?.resolveRef||null;
  const customCatalog=ctx.catalog||ctx.genuiCatalog||null;

  function activeLeaves(){
    const storeLeaves=store?.getLeaves?.()||{};
    return {...getGenuiLeaves(),...storeLeaves};
  }
  function activeResolveRef(ref,scope){
    const hit=store?.resolveRef?.(ref,scope);
    if(hit!==undefined&&hit!==null)return hit;
    const globalFn=getGenuiResolveRef();
    return typeof globalFn==='function'?globalFn(ref,scope):null;
  }
  function emitSeamlessEvent(name,detail,sourceEl){
    ctx.emit(name,detail);
    const CustomEvt=win?.CustomEvent||globalThis.CustomEvent;
    if(typeof CustomEvt==='function'&&sourceEl?.dispatchEvent){
      try{sourceEl.dispatchEvent(new CustomEvt(name,{detail,bubbles:true,composed:true}));}catch{}
    }
  }
  function collectSiblingMediaItems(trigger){
    const container=trigger?.closest?.('.gu-gallery,.gu-media-list,[data-genui-slot]')||ctx.root;
    const triggers=[...(container?.querySelectorAll?.('[data-mimi-media-open]')||[])];
    const items=triggers.map(el=>({
      ref:el.dataset?.ref||'',
      src:el.dataset?.src||'',
      thumb:el.dataset?.thumb||'',
      alt:el.dataset?.alt||'',
      caption:el.dataset?.caption||'',
      title:el.dataset?.title||'',
      source_ref:el.dataset?.sourceRef||'',
      source_url:el.dataset?.sourceUrl||'',
    }));
    const index=Math.max(0,triggers.indexOf(trigger));
    return {items,index};
  }
  function updateMediaSlotElement(slotEl,state){
    if(!slotEl||slotEl.dataset?.mediaSlot!=='true')return false;
    if(slotEl.dataset.mediaState!==state)slotEl.dataset.mediaState=state;
    if(state==='loaded'){
      if(slotEl.dataset.mediaLoaded!=='true')slotEl.dataset.mediaLoaded='true';
      if(slotEl.hasAttribute?.('data-media-error'))slotEl.removeAttribute('data-media-error');
      const errMsg=slotEl.querySelector?.('.gu-img-err-msg');
      if(errMsg&&!errMsg.hidden)errMsg.hidden=true;
    }else if(state==='error'){
      if(slotEl.dataset.mediaError!=='true')slotEl.dataset.mediaError='true';
      const img=slotEl.querySelector?.('img[data-gu-media-img]');
      if(img&&!img.hidden)img.hidden=true;
      const errMsg=slotEl.querySelector?.('.gu-img-err-msg');
      if(errMsg&&errMsg.hidden)errMsg.hidden=false;
    }
    return true;
  }
  function onMediaLoad(event){
    const img=event?.target;
    if(!img||img.tagName!=='IMG'||img.dataset?.guMediaImg!=='true')return;
    const slotEl=img.closest?.('[data-media-slot="true"]');
    if(slotEl)updateMediaSlotElement(slotEl,'loaded');
  }
  function onMediaError(event){
    const img=event?.target;
    if(!img||img.tagName!=='IMG'||img.dataset?.guMediaImg!=='true')return;
    const slotEl=img.closest?.('[data-media-slot="true"]');
    if(slotEl)updateMediaSlotElement(slotEl,'error');
  }
  function isSafeGoogleEmbedUrl(rawUrl){
    if(typeof rawUrl!=='string'||!rawUrl.trim())return false;
    try{
      const parsed=new URL(rawUrl.trim());
      return parsed.protocol==='https:'&&parsed.hostname.toLowerCase()==='maps.google.com'&&parsed.pathname.startsWith('/maps');
    }catch{return false;}
  }
  async function requestMapPreview(url){
    if(typeof ctx.http==='function'){
      return ctx.http('/api/features/browser_runtime/map-preview',{method:'POST',body:{url}});
    }
    const fetchFn=win?.fetch||globalThis.fetch;
    if(typeof fetchFn==='function'){
      const res=await fetchFn('/api/features/browser_runtime/map-preview',{
        method:'POST',
        credentials:'same-origin',
        headers:{Accept:'application/json','Content-Type':'application/json'},
        body:JSON.stringify({url}),
      });
      const data=await res.json();
      return res.ok?data:{ok:false,error:data?.error?.code||`HTTP_${res.status}`};
    }
    return {ok:false,error:'browser_preview_unavailable'};
  }
  async function hydrateMapViewport(viewportEl,force=false){
    if(!viewportEl||disposed)return;
    if(!force&&viewportEl.dataset?.mapHydrated)return;
    const cardEl=viewportEl.closest?.('[data-template="map_route"]');
    const previewUrl=viewportEl.dataset?.mapPreviewUrl||'';
    const embedUrl=viewportEl.dataset?.mapEmbedUrl||'';
    const provider=viewportEl.dataset?.mapProvider||cardEl?.dataset?.mapProvider||'';
    const renderMode=viewportEl.dataset?.mapRenderMode||cardEl?.dataset?.mapRenderMode||'';
    const isAppleNative=provider==='apple_maps'||renderMode==='native_mapkit';
    const queryText=viewportEl.dataset?.mapQuery||cardEl?.dataset?.mapQuery||cardEl?.querySelector?.('.gu-tpl-title')?.textContent||'';
    if(!previewUrl&&!(isAppleNative&&queryText))return;
    viewportEl.dataset.mapHydrated='pending';
    viewportEl.dataset.mapState='loading';
    const en=language(doc)==='en';
    const img=viewportEl.querySelector?.('.gu-map-preview-img');
    const statusEl=viewportEl.querySelector?.('[data-map-viewport-status="true"]');
    const hostAppleSnap=win?.__mimiHost?.appleMapsSnapshot;
    if(isAppleNative&&typeof hostAppleSnap==='function'){
      if(statusEl){
        statusEl.textContent=en?'Loading Apple Maps snapshot...':'正在加载 Apple 地图实时预览...';
        statusEl.hidden=false;
      }
      const rawLat=viewportEl.dataset?.mapLat;
      const rawLng=viewportEl.dataset?.mapLng;
      const lat=rawLat!=null&&rawLat!==''&&Number.isFinite(Number(rawLat))?Number(rawLat):undefined;
      const lng=rawLng!=null&&rawLng!==''&&Number.isFinite(Number(rawLng))?Number(rawLng):undefined;
      let snap=null;
      try{
        const req={
          query:queryText,
          spanMeters:1400,
          width:640,
          height:360,
          mapType:'standard',
          darkMode:doc?.documentElement?.dataset?.theme==='dark',
        };
        if(lat!==undefined&&lng!==undefined){req.lat=lat;req.lng=lng;}
        snap=await hostAppleSnap(req);
      }catch(err){
        snap={ok:false,error:err?.code||err?.message||'apple_maps_snapshot_unavailable'};
      }
      if(disposed)return;
      if(snap?.ok===true&&typeof snap.image_data_url==='string'&&/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(snap.image_data_url)){
        if(img){
          img.src=snap.image_data_url;
          img.hidden=false;
          img.removeAttribute?.('hidden');
        }
        if(cardEl?.dataset){
          if(snap.country_code)cardEl.dataset.mapCountryCode=String(snap.country_code);
          if(snap.region)cardEl.dataset.mapRegion=String(snap.region);
          if(snap.name)cardEl.dataset.mapName=String(snap.name);
          if(snap.lat!==undefined&&Number.isFinite(Number(snap.lat)))cardEl.dataset.mapLat=String(snap.lat);
          if(snap.lng!==undefined&&Number.isFinite(Number(snap.lng)))cardEl.dataset.mapLng=String(snap.lng);
        }
        if(viewportEl.dataset){
          if(snap.lat!==undefined&&Number.isFinite(Number(snap.lat)))viewportEl.dataset.mapLat=String(snap.lat);
          if(snap.lng!==undefined&&Number.isFinite(Number(snap.lng)))viewportEl.dataset.mapLng=String(snap.lng);
          if(snap.name)viewportEl.dataset.mapName=String(snap.name);
          if(snap.address)viewportEl.dataset.mapAddress=String(snap.address);
          if(snap.map_url)viewportEl.dataset.mapUrl=String(snap.map_url);
          if(snap.country_code)viewportEl.dataset.mapCountryCode=String(snap.country_code);
          if(snap.region)viewportEl.dataset.mapRegion=String(snap.region);
        }
        const placeMetaEl=cardEl?.querySelector?.('[data-map-place-meta="true"]');
        if(placeMetaEl){
          const coordText=(snap.lat!==undefined&&snap.lng!==undefined&&Number.isFinite(Number(snap.lat))&&Number.isFinite(Number(snap.lng)))
            ?`${Number(snap.lat).toFixed(4)}, ${Number(snap.lng).toFixed(4)}`
            :'';
          const metaBits=[snap.address,coordText,snap.country_code].filter(Boolean);
          if(metaBits.length){
            placeMetaEl.textContent=metaBits.join(' · ');
            placeMetaEl.hidden=false;
            placeMetaEl.removeAttribute?.('hidden');
          }
        }
        const titleEl=cardEl?.querySelector?.('.gu-tpl-title');
        if(titleEl&&snap.name)titleEl.textContent=String(snap.name);
        const regionEl=cardEl?.querySelector?.('[data-map-region-label="true"]');
        if(regionEl&&snap.region){
          regionEl.textContent=mapRegionLabel(snap.region,en?'en':'zh');
          regionEl.hidden=!regionEl.textContent;
        }
        const deepLinkEl=cardEl?.querySelector?.('[data-map-deep-link="true"]');
        if(deepLinkEl&&typeof snap.map_url==='string'&&/^https:\/\/maps\.apple\.com\//.test(snap.map_url)){
          deepLinkEl.href=snap.map_url;
          deepLinkEl.setAttribute?.('href',snap.map_url);
        }
        viewportEl.querySelector?.('.gu-map-embed-frame')?.remove?.();
        if(statusEl)statusEl.hidden=true;
        viewportEl.dataset.mapState='live';
        viewportEl.dataset.mapHydrated='true';
        return;
      }
      if(img)img.hidden=true;
      if(statusEl){
        statusEl.hidden=false;
        statusEl.textContent=en
          ?'Apple Maps snapshot unavailable; open in Apple Maps below.'
          :'Apple 地图实时预览暂不可用，可点击下方链接在 Apple 地图中打开。';
      }
      viewportEl.dataset.mapState='unavailable';
      viewportEl.dataset.mapHydrated='true';
      return;
    }
    if(statusEl){
      statusEl.textContent=en?'Loading live map via built-in browser...':'正在通过内置浏览器加载实时地图...';
      statusEl.hidden=false;
    }
    let data=null;
    try{
      data=await requestMapPreview(previewUrl);
    }catch(err){
      data={ok:false,error:err?.code||'browser_preview_unavailable'};
    }
    if(disposed)return;
    const b64=data?.frame?.data_base64||data?.data_base64;
    if(data?.ok!==false&&typeof b64==='string'&&/^[A-Za-z0-9+/=]+$/.test(b64)){
      if(img){
        img.src=`data:image/png;base64,${b64}`;
        img.hidden=false;
        img.removeAttribute?.('hidden');
      }
      viewportEl.querySelector?.('.gu-map-embed-frame')?.remove?.();
      if(statusEl)statusEl.hidden=true;
      viewportEl.dataset.mapState='live';
      viewportEl.dataset.mapHydrated='true';
      return;
    }
    if(provider==='google_maps'&&isSafeGoogleEmbedUrl(embedUrl)&&doc?.createElement){
      let iframe=viewportEl.querySelector?.('.gu-map-embed-frame');
      if(!iframe){
        iframe=doc.createElement('iframe');
        iframe.className='gu-map-embed-frame';
        iframe.setAttribute('sandbox','allow-scripts allow-same-origin');
        iframe.setAttribute('referrerpolicy','no-referrer');
        iframe.setAttribute('loading','lazy');
        iframe.setAttribute('title','Google Maps');
        iframe.style.cssText='width:100%;height:280px;border:0;border-radius:10px;';
        const actionsEl=viewportEl.querySelector?.('.gu-map-viewport-actions');
        if(actionsEl&&viewportEl.insertBefore)viewportEl.insertBefore(iframe,actionsEl);
        else viewportEl.append?.(iframe);
      }
      iframe.src=embedUrl;
      if(img)img.hidden=true;
      if(statusEl)statusEl.hidden=true;
      viewportEl.dataset.mapState='embed';
      viewportEl.dataset.mapHydrated='true';
      return;
    }
    if(img)img.hidden=true;
    if(statusEl){
      statusEl.hidden=false;
      statusEl.textContent=en
        ?'Built-in browser preview unavailable; open in built-in browser or external map.'
        :'内置浏览器实时预览暂不可用，请点击下方按钮在内置浏览器或外部地图中打开。';
    }
    viewportEl.dataset.mapState='unavailable';
    viewportEl.dataset.mapHydrated='true';
  }
  function hydrateMapViewports(scopeEl){
    const container=scopeEl||ctx.root;
    if(disposed||!container?.querySelectorAll)return;
    const found=new Set([
      ...container.querySelectorAll('.gu-map-viewport[data-map-preview-url]:not([data-map-hydrated])'),
      ...container.querySelectorAll('.gu-map-viewport[data-map-viewport="true"]:not([data-map-hydrated])'),
    ]);
    for(const vp of found){
      void hydrateMapViewport(vp,false);
    }
  }
  async function dispatchLacBusinessAction(payload, triggerEl){
    if(disposed||typeof ctx.http!=='function'||!payload?.action)return;
    const op=payload.action;
    const paymentOwned=new Set(['request_transaction_approval','select_payment_channel','open_payment_handoff','reconcile_payment','open_auth_handoff','reconnect_handoff','cancel_handoff','select_device']);
    if(paymentOwned.has(op))return;
    let endpoint=null, method='POST', body=null;
    if(op==='select_product'){
      endpoint='/api/features/mimi_life/cart';
      body={action:'add',item_id:payload.item_id||'item',quantity:1,session_id:payload.session_id||''};
    }else if(op==='submit_cart_review'){
      endpoint='/api/features/mimi_life/cart';
      method='GET';
    }else if(op==='select_place'||op==='select_ride_option'){
      endpoint='/api/features/mimi_life/search';
      body={domain:'ride_hailing',query:payload.item_id||payload.order_ref||'quote',session_id:payload.session_id||''};
    }else if(op==='select_menu_item'||op==='confirm_food_options'){
      endpoint='/api/features/mimi_life/search';
      body={domain:'food_delivery',query:payload.item_id||'menu',session_id:payload.session_id||''};
    }else if(op==='confirm_cancellation'&&payload.order_ref){
      endpoint=`/api/features/mimi_life/orders/${encodeURIComponent(payload.order_ref)}/cancel`;
      body={reason:'user_requested',confirmed:true};
    }else if(op==='select_server_plan'||op==='retry_environment_setup'){
      endpoint=op==='retry_environment_setup'?'/api/features/environments/local/probe':'/api/features/environments';
      method=op==='retry_environment_setup'?'POST':'GET';
      body=method==='POST'?{}:null;
    }
    if(!endpoint)return;
    try{
      const data=await ctx.http(endpoint,method==='GET'?undefined:{method,body});
      if(disposed)return;
      emitSeamlessEvent('mimi:lac-action-result',{action:op,ok:true,endpoint,data},triggerEl);
      if(data?.status==='DEFERRED_OFFICIAL_API_PENDING'){
        ctx.ui?.toast?.(data?.reason||'该类目暂未开放官方接入（保持诚实不可用）');
      }
    }catch(err){
      if(disposed)return;
      emitSeamlessEvent('mimi:lac-action-result',{action:op,ok:false,endpoint,error:err?.code||err?.message||'REQUEST_FAILED'},triggerEl);
    }
  }
  function onDelegatedClick(event){
    const target=event?.target;
    if(!target?.closest)return;
    const lacButton=target.closest('button[data-lac-action]');
    if(lacButton){
      const card=lacButton.closest('.gu-lac-card');
      const wrap=card?.closest('[data-lac-valid="true"]');
      const scope=wrap?.closest('[data-lac-actions-enabled]');
      const tag=card?.dataset.lacTag;
      if(disposed||!lacAuthority||!wrap||lacButton.disabled||!tag||tag!==lacButton.dataset.lacTag) return;
      if(scope&&scope.dataset.lacActionsEnabled!=='true') return;
      const row=scope?.closest('[data-session-id]')||wrap.closest('[data-session-id]');
      if(SIGNED_LIFE_TAGS.includes(tag)){
        const current=row?.dataset.messageId && store.snapshot(row.dataset.sessionId,row.dataset.messageId);
        const block=current?.blocks.find(item=>item.block_id===scope?.dataset.lacBlockId);
        if(!scope?.dataset.guBlock||!verifiedLifeBlock(block,current)?.actions_enabled)return;
      }
      const result=buildLifeAppleCloudActionPayload(lacButton.dataset.lacAction,{
        type:tag, order_ref:card.dataset.orderRef||lacButton.dataset.orderRef,
      },{
        session_id:row?.dataset.sessionId,
        message_id:row?.dataset.messageId,
        block_id:scope?.dataset.lacBlockId,
        item_id:lacButton.dataset.itemId,
      });
      if(result.valid){
        event.preventDefault?.();
        emitSeamlessEvent('mimi:lac-action',result.payload,lacButton);
        void dispatchLacBusinessAction(result.payload,lacButton);
      }
      return;
    }
    const mapRefreshBtn=target.closest('[data-map-refresh]');
    if(mapRefreshBtn){
      const viewportEl=mapRefreshBtn.closest?.('[data-map-viewport="true"]');
      if(viewportEl)void hydrateMapViewport(viewportEl,true);
      return;
    }
    const mapPanelBtn=target.closest('[data-map-open-panel]');
    if(mapPanelBtn){
      event.preventDefault?.();
      const cardEl=mapPanelBtn.closest?.('[data-template="map_route"]');
      const viewportEl=mapPanelBtn.closest?.('[data-map-viewport="true"]')||cardEl?.querySelector?.('[data-map-viewport="true"]');
      const imgEl=viewportEl?.querySelector?.('.gu-map-preview-img');
      const rawLat=viewportEl?.dataset?.mapLat??cardEl?.dataset?.mapLat;
      const rawLng=viewportEl?.dataset?.mapLng??cardEl?.dataset?.mapLng;
      const lat=rawLat!=null&&rawLat!==''&&Number.isFinite(Number(rawLat))?Number(rawLat):null;
      const lng=rawLng!=null&&rawLng!==''&&Number.isFinite(Number(rawLng))?Number(rawLng):null;
      const payload={
        id:mapPanelBtn.dataset?.mapPanelId||viewportEl?.dataset?.mapPanelId||cardEl?.dataset?.mapPanelId||'',
        query:mapPanelBtn.dataset?.mapQuery||viewportEl?.dataset?.mapQuery||cardEl?.dataset?.mapQuery||cardEl?.querySelector?.('.gu-tpl-title')?.textContent||'',
        name:viewportEl?.dataset?.mapName||cardEl?.querySelector?.('.gu-tpl-title')?.textContent||'',
        address:viewportEl?.dataset?.mapAddress||'',
        country_code:viewportEl?.dataset?.mapCountryCode||cardEl?.dataset?.mapCountryCode||'',
        region:viewportEl?.dataset?.mapRegion||cardEl?.dataset?.mapRegion||'',
        lat,
        lng,
        map_url:viewportEl?.dataset?.mapUrl||viewportEl?.dataset?.mapPreviewUrl||cardEl?.querySelector?.('[data-map-deep-link]')?.getAttribute?.('href')||'',
        image_data_url:imgEl&&!imgEl.hidden&&typeof imgEl.src==='string'&&imgEl.src.startsWith('data:image/')?imgEl.src:'',
        session_id:cardEl?.dataset?.sessionId||mapPanelBtn.closest?.('[data-session-id]')?.dataset?.sessionId||'',
      };
      try{win?.ui26?.openMapPanel?.(payload);}catch{}
      emitSeamlessEvent('mimi:map-open-panel',payload,mapPanelBtn);
      return;
    }
    const mapOpenBtn=target.closest('[data-map-open-browser]');
    if(mapOpenBtn){
      const url=mapOpenBtn.dataset?.mapOpenBrowser||mapOpenBtn.getAttribute?.('data-map-open-browser')||'';
      const viewportEl=mapOpenBtn.closest?.('[data-map-viewport="true"]');
      const provider=viewportEl?.dataset?.mapProvider||'';
      const cardEl=mapOpenBtn.closest?.('[data-template="map_route"]');
      const sessionId=cardEl?.dataset?.sessionId||mapOpenBtn.closest?.('[data-session-id]')?.dataset?.sessionId||'';
      emitSeamlessEvent('browser:action-receipt',{action:'map_open_browser',url,provider,session_id:sessionId},mapOpenBtn);
      return;
    }
    const mediaBtn=target.closest('[data-mimi-media-open]');
    if(mediaBtn){
      const d=mediaBtn.dataset||{};
      const {items,index}=collectSiblingMediaItems(mediaBtn);
      const detail={ref:d.ref||'',src:d.src||'',thumb:d.thumb||'',caption:d.caption||'',title:d.title||'',source_ref:d.sourceRef||'',source_url:d.sourceUrl||'',session_id:d.sessionId||'',message_id:d.messageId||'',items,index};
      const leaves=activeLeaves();
      if(typeof leaves.research?.openImageLightbox==='function'){
        try{leaves.research.openImageLightbox(detail,{emit:emitSeamlessEvent,resolveRef:activeResolveRef,session_id:detail.session_id,message_id:detail.message_id});}catch{}
      }
      emitSeamlessEvent('mimi:media-open',detail,mediaBtn);
      return;
    }
    const sourcesBtn=target.closest('[data-mimi-sources-open]');
    if(sourcesBtn){
      const d=sourcesBtn.dataset||{};
      const refs=(d.refs?d.refs.split(',').filter(Boolean):(d.ref?[d.ref]:[]));
      emitSeamlessEvent('mimi:sources-open',{refs,session_id:d.sessionId||'',message_id:d.messageId||'',focus_ref:d.ref||refs[0]||''},sourcesBtn);
      return;
    }
    const followBtn=target.closest('[data-mimi-evidence-followup]');
    if(followBtn){
      const d=followBtn.dataset||{};
      const selected_refs=(d.refs||d.ref||'').split(',').filter(Boolean);
      emitSeamlessEvent('mimi:evidence-followup',{prompt_hint:d.promptHint||'',selected_refs,entity:d.entity||'',session_id:d.sessionId||'',message_id:d.messageId||''},followBtn);
      return;
    }
    const tabBtn=target.closest('[data-gu-tab-btn="true"]');
    if(tabBtn&&!tabBtn.disabled){
      activateTabButton(tabBtn);
    }
  }
  function activateTabButton(tabBtn){
    const d=tabBtn.dataset||{};
    const tabId=d.v||d.tabId||'';
    const rootEl=tabBtn.closest?.('[data-tabs-root="true"]');
    if(d.name&&d.sessionId&&d.blockId){
      const locator=d.messageId||d.presentationKey||d.streamMessageId||d.mid;
      if(locator){
        try{
          store.editControl(d.sessionId,locator,d.blockId,d.name,tabId);
          return;
        }catch{}
      }
    }
    if(rootEl?.querySelectorAll){
      for(const btn of rootEl.querySelectorAll('[data-gu-tab-btn="true"]')){
        const active=(btn.dataset?.v||btn.dataset?.tabId)===tabId;
        btn.setAttribute('aria-selected',active?'true':'false');
        btn.setAttribute('tabindex',active?'0':'-1');
      }
      for(const panel of rootEl.querySelectorAll('[data-tab-panel-id]')){
        const active=panel.dataset?.tabPanelId===tabId;
        panel.hidden=!active;
      }
    }
  }
  function onTabKeydown(event){
    const btn=event?.target?.closest?.('[data-gu-tab-btn="true"]');
    if(!btn)return;
    const list=btn.closest?.('[role="tablist"]');
    if(!list?.querySelectorAll)return;
    const tabs=[...list.querySelectorAll('[data-gu-tab-btn="true"]:not([disabled])')];
    const idx=tabs.indexOf(btn);
    if(idx<0||tabs.length<2)return;
    let next=-1;
    if(event.key==='ArrowRight')next=(idx+1)%tabs.length;
    else if(event.key==='ArrowLeft')next=(idx-1+tabs.length)%tabs.length;
    else if(event.key==='Home')next=0;
    else if(event.key==='End')next=tabs.length-1;
    if(next<0)return;
    event.preventDefault?.();
    tabs[next].focus?.();
    activateTabButton(tabs[next]);
  }
  function onControlInput(event){
    const el=event?.target;
    if(!el?.dataset)return;
    const isText=el.hasAttribute?.('data-gu-text-input')||el.dataset.guTextInput!==undefined;
    const isNum=el.hasAttribute?.('data-gu-number-input')||el.dataset.guNumberInput!==undefined;
    if(!isText&&!isNum)return;
    el.dataset.guDirty='true';
    const d=el.dataset;
    const locator=d.messageId||d.presentationKey||d.streamMessageId||d.mid;
    if(!d.sessionId||!locator||!d.blockId||!d.name)return;
    const raw=el.value;
    const val=isNum?(raw===''?'':Number(raw)):String(raw??'');
    if(isNum&&val!==''&&!Number.isFinite(val))return;
    try{store.editControl(d.sessionId,locator,d.blockId,d.name,val);}catch{}
  }
  function onFoldToggle(event){
    const el=event?.target;
    if(!el||el.tagName!=='DETAILS'||el.dataset?.guFold!=='true')return;
    el.dataset.foldUserToggled='true';
    const d=el.dataset;
    const locator=d.messageId||d.presentationKey||d.streamMessageId||d.mid;
    if(!d.sessionId||!locator||!d.blockId||!d.name)return;
    try{store.editControl(d.sessionId,locator,d.blockId,d.name,Boolean(el.open));}catch{}
  }
  function syncLiveDomDrafts(sid,mid,presentationKey,bid){
    if(!ctx.root?.querySelectorAll)return;
    for(const el of ctx.root.querySelectorAll('[data-gu-text-input],[data-gu-number-input],[data-gu-slider]')){
      const d=el.dataset||{};
      if(d.blockId!==bid)continue;
      if(d.sessionId&&sid&&d.sessionId!==sid)continue;
      const matchMsg=(mid!=null&&d.messageId===String(mid))||(presentationKey&&d.presentationKey===presentationKey);
      if(!matchMsg||!d.name)continue;
      const isNum=el.hasAttribute?.('data-gu-number-input')||el.hasAttribute?.('data-gu-slider')||d.guNumberInput!==undefined||d.guSlider!==undefined;
      const raw=el.value;
      const val=isNum?(raw===''?'':Number(raw)):String(raw??'');
      if(isNum&&val!==''&&!Number.isFinite(val))continue;
      try{
        const view=store.controlView(sid,mid??presentationKey,bid);
        const cur=view.draft_state&&Object.prototype.hasOwnProperty.call(view.draft_state,d.name)
          ?view.draft_state[d.name]
          :view.committed_state?.[d.name];
        if(cur!==val)store.editControl(sid,mid??presentationKey,bid,d.name,val);
      }catch{}
    }
  }
  function bindLeavesToSlot(slot,record){
    const leaves=activeLeaves();
    const rev=store.getRenderRevision();
    if(boundLeafSlots.get(slot)===rev)return;
    const leafCtx={session_id:record.session_id||'',message_id:record.message_id||'',presentation_key:record.presentation_key||'',emit:(name,detail)=>emitSeamlessEvent(name,detail,slot),resolveRef:activeResolveRef,leaves};
    try{leaves.media?.bindMediaInteractions?.(slot,leafCtx);}catch{}
    try{leaves.artifacts?.bindArtifactActions?.(slot,leafCtx);}catch{}
    try{leaves.research?.bindResearchInteractions?.(slot,leafCtx);}catch{}
    hydrateMapViewports(slot);
    boundLeafSlots.set(slot,rev);
  }
  function observe(detail){
    if(detail.phase==='event_received'){
      const list=received.get(detail.presentation_key)||[];list.push(detail.event_id);received.set(detail.presentation_key,list);
    }
    if(detail.phase==='patch_start'){const job=patchJobs.get(detail.presentation_key);if(job)job.started=true;}
    if(detail.phase==='parse_start'&&!activeJob)activeJob=++jobId;
    if(detail.phase==='parse_start')compileOwners.set(detail.job_id,activeJob);
    const scheduler_job_id=compileOwners.get(detail.job_id)??activeJob;
    ctx.emit('genui:observe',{...detail,job_id:detail.job_id??activeJob,scheduler_job_id,frame_id:frameId});
    if(detail.phase==='parse_end'||detail.phase==='parse_cancel')compileOwners.delete(detail.job_id);
  }
  function schedule(change){
    const prior=pending.get(change.presentation_key);if(change.reason==='assistant.delta'&&prior?.job_id)change.job_id=prior.job_id;
    pending.set(change.presentation_key,change);
    if(change.reason!=='assistant.delta'){
      const cancelled=patchJobs.get(change.presentation_key);
      if(cancelled?.started)observe({phase:'patch_cancel',at:performance.now(),job_id:cancelled.jobId,presentation_key:change.presentation_key,content_generation:cancelled.prepared.record.content_generation,through_event_id:cancelled.prepared.record.render_event_cursor,reason:change.reason});
      patchJobs.delete(change.presentation_key);preparedJobs.delete(change.presentation_key);
    }
    if(change.reason==='restore'||change.reason==='ack'){const record=store.snapshot(change.session_id,change.presentation_key);if(record)ctx.emit('genui:message',record);}
    requestFrame();
  }
  function requestFrame(){
    if(disposed||doc?.hidden)return;
    if(frame===null){
      const ticket={queued:performance.now(),raf:null,timer:null};frame=ticket;
      // Keep this native request alive until it runs. Tasks never cancel its slot.
      if(win.requestAnimationFrame)ticket.raf=win.requestAnimationFrame(timestamp=>{
        if(frame!==ticket)return;
        if(ticket.timer!==null)win.clearTimeout(ticket.timer);
        observe({phase:'scheduler_callback',at:performance.now(),queued_at:ticket.queued,wait_ms:performance.now()-ticket.queued,source:'raf',raf_timestamp:timestamp,hidden:doc?.hidden===true});
        currentRafTimestamp=timestamp;inAnimationFrame=true;
        try{flush();}finally{inAnimationFrame=false;currentRafTimestamp=null;}
      });
      observe({phase:'schedule_requested',at:ticket.queued,hidden:doc?.hidden===true});
    }
    requestPreparation(frame);
  }
  function requestPreparation(ticket){
    if(ticket.timer!==null||disposed||doc?.hidden)return;
    const needsWork=[...pending].some(([key,change])=>!patchJobs.has(key)&&preparedJobs.get(key)?.change!==change);
    if(!needsWork)return;
    ticket.timer=win.setTimeout(()=>{
      ticket.timer=null;if(frame!==ticket||disposed||doc?.hidden)return;
      const deadline=performance.now()+frameBudget;
      for(const [key,change]of pending){
        if(patchJobs.has(key)||preparedJobs.get(key)?.change===change)continue;
        activeJob=change.job_id||=++jobId;
        const prepared=workSlice('compile',key,()=>store.prepare(change.session_id,key,deadline));
        if(!prepared.ready){pending.delete(key);pending.set(key,change);break;}
        const old=preparedJobs.get(key);
        if(old)observe({phase:'prepared_superseded',at:performance.now(),presentation_key:key,through_event_id:old.prepared.record?.render_event_cursor,reason:'newer_unpainted_prefix'});
        preparedJobs.set(key,{prepared,change:prepared.more?null:change,jobId:activeJob});
        observe({phase:'render_prepared',at:performance.now(),presentation_key:key,through_event_id:prepared.record?.render_event_cursor,awaiting:'native_raf'});
        if(performance.now()>=deadline)break;
      }
      activeJob=null;requestPreparation(ticket);
    },0);
  }
  function workSlice(stage,key,fn){
    const started=performance.now();try{return fn();}finally{const ended=performance.now();observe({phase:'work_slice',at:ended,started_at:started,active_js_ms:ended-started,stage,presentation_key:key});}
  }
  function flush(){
    const scroll=ctx.prototype.get('threadScroll');
    scroll?.beforeChange();
    const sliceStarted=performance.now();try{flushWork();}finally{scroll?.changed();const end=performance.now();observe({phase:'render_slice',at:end,started_at:sliceStarted,active_js_ms:end-sliceStarted});}
  }
  function flushWork(){
    frame=null;if(disposed||doc?.hidden)return;frameId=currentRafTimestamp;
    const deadline=performance.now()+frameBudget;
    // ResizeObserver supplies natural card sizes. Never force whole-message layout
    // before advancing an event's compiler/DOM job.
    for(const [element,job]of resizeJobs){
      resizeJobs.delete(element);
      if(job.epoch!==authorityEpoch||!element.isConnected)continue;
      element.dataset.guResize='true';element.style.overflow='clip';
      if(job.freeze){element.style.height=job.from+'px';resizeJobs.set(element,{...job,freeze:false});continue;}
      element.style.height=job.target+'px';
      const finish=()=>{if(element.style.height===job.target+'px'){element.style.height='';element.style.overflow='';delete element.dataset.guResize;}};
      element.addEventListener('transitionend',finish,{once:true});win.setTimeout(finish,220);
    }
    for(const [key,change]of pending){
      renderingReason=change.reason;
      let job=patchJobs.get(key);const staged=preparedJobs.get(key);activeJob=job?.jobId||staged?.jobId||(change.job_id||=++jobId);
      if(lastCommitFrames.get(key)===currentRafTimestamp)continue;
      const prepared=job?.prepared||staged?.prepared||workSlice('compile',key,()=>store.prepare(change.session_id,key,deadline));
      if(!prepared.ready){observe({phase:'yield',at:performance.now(),presentation_key:key,stage:'compile',work:guWorkCounters()});pending.delete(key);pending.set(key,change);break;}
      const record=prepared.record;
      if(!record){pending.delete(key);continue;}
      if(!job){project(record,false);job={work:patchMessageWork(key,{record}),prepared,change:staged?.change||change,jobId:activeJob};patchJobs.set(key,job);}
      let step;
      workSlice('dom',key,()=>{do{step=job.work.next();}while(!step.done&&performance.now()<deadline);});
      if(!step.done){observe({phase:'yield',at:performance.now(),presentation_key:key,stage:'dom',work:guWorkCounters()});pending.delete(key);pending.set(key,change);break;}
      patchJobs.delete(key);preparedJobs.delete(key);lastCommitFrames.set(key,currentRafTimestamp);if(pending.get(key)===job.change&&!prepared.more)pending.delete(key);else {const latest=pending.get(key)||change;delete latest.job_id;pending.set(key,latest);}ctx.emit('genui:message',record);maybeMaterialize(record);
      activeJob=null;if(pending.has(key)||performance.now()>=deadline)break;
    }
    activeJob=null;renderingReason=null;
    if(pending.size||resizeJobs.size)requestFrame();
  }
  function maybeMaterialize(record){
    if(disposed||!record.final_received||record.terminal!=='completed'||record.failure||record.native_identity!=='verified'||!record.blocks.some(b=>!b.core_confirmed))return;
    const version=JSON.stringify([record.presentation_key,record.content_generation]);
    if(materializing.has(version))return;
    materializing.set(version,true);
    void restoreControl(record).catch(error=>{if(!disposed)ctx.ui.toast(mapUserError(error,{lang:language(doc),fallbackZh:'界面状态确认未能完成，请稍后重试。',fallbackEn:'Could not confirm interactive view state. Please retry.'}));});
  }
  const store=createBlockStore(incremental?{observe,onDirty:schedule,authoritative:false,localInteraction:ctx.genuiFlags?.local_streaming_interaction===true,trustCoreCommerceHtml:true,leaves:initialLeaves,resolveRef:initialResolveRef,catalog:customCatalog,emit:emitSeamlessEvent}:{observe,authoritative:false,trustCoreCommerceHtml:true,leaves:initialLeaves,resolveRef:initialResolveRef,catalog:customCatalog,emit:emitSeamlessEvent,onChange:record=>{project(record);ctx.emit('genui:message',record);queueMicrotask(()=>{if(!disposed){const current=store.snapshot(record.session_id,record.presentation_key);if(current)maybeMaterialize(current);}});}});
  store.capabilities=sid=>Object.freeze({...capabilityBySession.get(sid)||{absoluteChecklist:false}});
  const acceptCapabilities=(sid,response)=>capabilityBySession.set(sid,{absoluteChecklist:response.capabilities?.absoluteChecklist===true});
  instances.set(ctx.root,store);
  activeStores.push(store);
  store.persistControl=payload=>persistControl(payload,ctx);
  store.reconcileControl=restoreControl;
  store.setFlushHandler(async({session_id:sid,message_id:mid,presentation_key:pkey,block_id:bid})=>{
    syncLiveDomDrafts(sid,mid,pkey,bid);
    const snap=store.snapshot(sid,mid??pkey);
    const b=snap?.blocks?.find(item=>item.block_id===bid);
    if(!b||!b.actions_enabled||snap.native_identity!=='verified'||!snap.message_id)return;
    const capture=store.captureDraft(sid,snap.message_id,bid);
    if(!capture.edits.length)return;
    for(const edit of capture.edits){
      const latest=store.snapshot(sid,snap.message_id)?.blocks?.find(item=>item.block_id===bid);
      if(!latest?.actions_enabled)return;
      if(latest.draft_conflicts?.includes(edit.name))continue;
      const targets=Array.isArray(edit.value)
        ?edit.value.map((checked,index)=>({index,checked})).filter(t=>latest.committed_state?.__cl?.[edit.name]?.[t.index]!==t.checked)
        :(latest.committed_state&&Object.prototype.hasOwnProperty.call(latest.committed_state,edit.name)&&latest.committed_state[edit.name]===edit.value?[]:[edit.value]);
      let expected=latest.state_revision;
      for(const wireValue of targets){
        const saved=await ctx.http('/api/features/gu_renderer/state',{method:'PUT',body:{session_id:sid,message_id:snap.message_id,block_id:bid,name:edit.name,value:wireValue,expected_version:expected}});
        if(!saved?.record)throw new Error('UI state record missing');
        await restoreControl({session_id:sid,message_id:snap.message_id});
        expected++;
      }
      const confirmedRecord=store.snapshot(sid,snap.message_id);
      if(confirmedRecord){
        const committed={...confirmedRecord,blocks:confirmedRecord.blocks.map(item=>({...item,state:item.committed_state||item.state}))};
        store.ackDraft(sid,snap.message_id,bid,{...capture,edits:[edit]},committed);
      }
    }
    if(ctx.root?.querySelectorAll){
      for(const el of ctx.root.querySelectorAll('[data-gu-dirty="true"]')){
        if(el.dataset?.blockId===bid&&(el.dataset?.messageId===String(snap.message_id)||el.dataset?.presentationKey===pkey)){
          delete el.dataset.guDirty;
        }
      }
    }
  });
  store.updateMediaSlot=(refOrKey,state)=>{
    if(!ctx.root?.querySelectorAll)return 0;
    let updated=0;
    for(const el of ctx.root.querySelectorAll('[data-media-slot="true"]')){
      if(el.dataset?.ref===refOrKey||el.dataset?.renderKey===refOrKey){
        if(updateMediaSlotElement(el,state))updated++;
      }
    }
    return updated;
  };
  async function restoreControl(record) {
    // Browser events are locators, never proof of Core identity or run success.
    const sid=record?.session_id,mid=record?.message_id;
    if(typeof sid!=='string'||mid==null||mid==='')throw new Error('UI state identity required');
    const prior=store.snapshot(sid,mid);
    if(prior?.native_identity!=='verified'||prior.message_id!==String(mid))throw new Error('Canonical UI state identity required');
    const epoch=authorityEpoch;
    const response=await ctx.http('/api/features/gu_renderer/blocks?session_id='+encodeURIComponent(sid)+'&message_id='+encodeURIComponent(mid));
    if(disposed||epoch!==authorityEpoch)throw Object.assign(new Error('UI renderer unmounted'),{code:'AUTH_RETIRED'});
    const current=store.snapshot(sid,mid);
    if(!current||current.content_generation!==prior.content_generation||current.content!==prior.content||current.run_id!==prior.run_id)throw new Error('UI content changed during readback');
    const canonical=response.record;acceptCapabilities(sid,response);
    if(!canonical||canonical.session_id!==sid||String(canonical.message_id)!==prior.message_id||canonical.run_id!==prior.run_id)
      throw new Error('UI state identity mismatch');
    observe({phase:'readback',at:performance.now(),presentation_key:prior.presentation_key,content_generation:prior.content_generation});
    return restoreCoreRecord(canonical);
  }
  function restoreCoreRecord(record){
    const key=JSON.stringify([record.session_id,String(record.message_id)]);
    const prior=attestedLifeBlocks.get(key);
    const blocks=(record.blocks||[]).filter(b=>b.valid===true&&b.life_host_attested===true);
    if(blocks.length)attestedLifeBlocks.set(key,{content:record.content,run_id:record.run_id,blocks});
    else attestedLifeBlocks.delete(key);
    try{
      return store.restore(record,{provenance:'core'});
    }catch(error){
      if(prior)attestedLifeBlocks.set(key,prior);
      else attestedLifeBlocks.delete(key);
      throw error;
    }
  }
  function verifiedLifeBlock(block,record){
    if(!lacAuthority||!block?.core_confirmed||!block.closed||record.native_identity!=='verified'
      ||record.terminal!=='completed'||!record.final_received||record.failure)return null;
    const proof=attestedLifeBlocks.get(JSON.stringify([record.session_id,record.message_id]));
    if(!proof||proof.run_id!==record.run_id||proof.content!==record.content)return null;
    return proof.blocks.find(b=>
      b.block_id===block.block_id&&b.raw_markup===block.raw_markup&&b.state_revision===block.state_revision);
  }
  function projectLifeBlock(block,record){
    const verified=verifiedLifeBlock(block,record);
    if(!verified)return block;
    const {html,plain_text,valid,actions_enabled,diagnostics,life_apple_cloud_blocks}=verified;
    return {...block,status:verified.status,html,plain_text,valid,actions_enabled,diagnostics,life_apple_cloud_blocks};
  }
  function remember(rows){for(const m of rows||[]){const key=m.presentation_key||m.local_key;if(key)indexed.set(key,m);else if(m.session_id&&m.message_id!=null)indexed.set(JSON.stringify([m.session_id,String(m.message_id)]),m);}}
  function project(record,redraw=true){
    let m=indexed.get(record.presentation_key);
    if(!m&&!incremental){
      for(const rows of Object.values(ctx.prototype.get('THREADS')||{}))remember(rows);
      m=indexed.get(record.presentation_key)||[...indexed.values()].find(m=>m.session_id===record.session_id&&String(m.message_id)===record.message_id);
    }
    if(!m)return;
    m.text='';m.content=record.content;
    m.ui={...(m.ui||{}),record,blocks:record.blocks,src:record.blocks.map(b=>b.raw_markup).join('\n'),S:record.blocks[0]?.state||{__cl:{}},done:record.blocks.every(b=>b.actions_enabled),diag:record.blocks.flatMap(b=>b.diagnostics),acts:record.blocks[0]?.actions||{}};
    if(redraw)patchMessage(record.presentation_key,{record});
  }
  function orderedHTML(record){
    const blocks=new Map(record.blocks.map(b=>[b.block_id,projectLifeBlock(b,record)]));
    const cache=textCache.get(record.presentation_key)||new Map();textCache.set(record.presentation_key,cache);
    const streaming=record.terminal===null&&!record.final_received;
    const rev=store.getRenderRevision();
    const leaves=activeLeaves();
    const segs=record.segments||[];
    return segs.map((segment,idx)=>{
      if(segment.kind==='ui')return blockHTML(blocks.get(segment.block_id));
      const text=record.content.slice(segment.start,segment.end),prior=cache.get(segment.start);
      const isTrailing=streaming&&idx===segs.length-1;
      if(prior?.text===text&&prior?.rev===rev&&prior?.isTrailing===isTrailing)return prior.html;
      const md=renderMarkdown(text,{
        renderPrefix:`${record.presentation_key||record.message_id||'msg'}:text:${segment.start}`,
        leaves,
        resolveRef:activeResolveRef,
        session_id:record.session_id||'',
        message_id:record.message_id||'',
        presentation_key:record.presentation_key||'',
        run_id:record.run_id||'',
        streaming:isTrailing,
        emit:emitSeamlessEvent,
      });
      const html=`<div class="gu-md" data-render-key="text:${segment.start}" data-chat-text>${md.html}</div>`;
      cache.set(segment.start,{text,rev,isTrailing,html});return html;
    }).join('');
  }
  function patchMessage(key,change={}){
    if(change.native_delta){const m=indexed.get(key);return !!m&&!!findMessageNode(key,m);}
    if(incremental&&!inAnimationFrame){const m=indexed.get(key);if(!m)return false;schedule({session_id:m.session_id,presentation_key:key,reason:'explicit_patch',content_generation:m.ui?.record?.content_generation||0});return true;}
    const work=patchMessageWork(key,change);let step;do{step=work.next();}while(!step.done);return step.value;
  }
  function findMessageNode(key,m){
    const thread=ctx.prototype.get('thread')||ctx.slots?.thread;
    let node=nodesByKey.get(key);
    if(!node?.isConnected){
      const escape=value=>String(value).replace(/["\\]/g,'\\$&');
      node=thread?.querySelector?.(`[data-presentation-key="${escape(key)}"]`)||thread?.querySelector?.(`[data-mid="${escape(m.id)}"]`);
      if(node)nodesByKey.set(key,node);
    }
    return node;
  }
  function* patchMessageWork(key,change={}){
    if(incremental&&!inAnimationFrame)throw new Error('GenUI DOM patch requires a native animation frame');
    const m=indexed.get(key);if(!m)return false;
    if(change.native_delta)return true;
    const node=findMessageNode(key,m);
    if(!node||!m.ui?.record)return false;
    if(node.classList.contains('bub')&&!node.classList.contains('gu-bub'))node.classList.add('gu-bub');
    if(node.classList.contains('bub'))node.dataset.genuiCardless='true';
    let slot=node.querySelector('[data-genui-slot]');
    if(!slot){slot=node.ownerDocument.createElement('div');slot.dataset.genuiSlot='';node.querySelector('[data-chat-text]')?.remove();node.prepend(slot);}
    const record=m.ui.record,event_ids=(received.get(key)||[]).filter(id=>record.render_event_cursor===undefined||id<=record.render_event_cursor);
    const isRecordStreaming=Boolean(record.terminal===null&&!record.final_received);
    if(node.dataset)node.dataset.streaming=isRecordStreaming?'true':'false';
    const correlation={presentation_key:key,content_generation:record.content_generation,event_ids,raf_timestamp:currentRafTimestamp,through_event_id:record.render_event_cursor??0,prefix_end_utf16:record.content.length};
    if(!activeJob)activeJob=++jobId;
    observe({phase:'patch_start',at:performance.now(),...correlation});
    yield;
    const target=slot.cloneNode(false);target.innerHTML=orderedHTML(record);
    yield;
    const perfMode=doc?.documentElement?.dataset?.presentationMode==='performance';
    const motionFlag=(ctx.genuiFlags?.motion===true&&!perfMode)?'true':'false';
    if(slot.dataset.genuiMotion!==motionFlag)slot.dataset.genuiMotion=motionFlag;
    const animate=incremental&&['assistant.delta','message.started'].includes(renderingReason)&&record.terminal===null;
    const before=new Set(slot.querySelectorAll('[data-render-key]'));
    const ops={create:0,set:0,place:0,remove:0};
    const reduced=win.matchMedia?.('(prefers-reduced-motion: reduce)').matches||perfMode;
    yield* guMorphWork(slot,target,ops,detail=>observe({...detail,...correlation}));
    bindLeavesToSlot(slot,record);
    hydrateMapViewports(slot);
    if(slot.querySelector?.('[data-commerce-tag],[data-order-ref]')){
      ctx.emit('payment_sandbox:hydrate',{session_id:record.session_id,message_id:record.message_id});
    }
    const source=node.querySelector?.('[data-act="m-src"]');
    if(source){
      const hidden=!m.ui.done;
      if('hidden' in source){if(source.hidden!==hidden)source.hidden=hidden;}
      else if(source.hasAttribute?.('hidden')!==hidden)source.toggleAttribute?.('hidden',hidden);
    }
    if(ctx.genuiFlags?.motion===true&&!reduced&&win.ResizeObserver){
      let observer=sizeObservers.get(slot);
      if(!observer){
        observer=new win.ResizeObserver(entries=>{
          for(const entry of entries){
            const wrapper=entry.target.closest('[data-gu-block]');if(!wrapper)continue;
            const box=entry.borderBoxSize?.[0]||entry.borderBoxSize;
            const target=Math.ceil(box?.blockSize??entry.contentRect.height);
            const previous=naturalHeights.get(wrapper);naturalHeights.set(wrapper,target);
            if(previous===undefined||previous===target)continue;
            // Animate the wrapper, while the observed card keeps its natural height.
            const inFlight=resizeJobs.get(wrapper);
            resizeJobs.set(wrapper,{from:inFlight?.from??previous,target,epoch:authorityEpoch,freeze:true});requestFrame();
          }
        });
        observer.targets=new Set();sizeObservers.set(slot,observer);
      }
      const targets=new Set(slot.querySelectorAll('[data-gu-block] > .gu > .gu-card'));
      for(const target of observer.targets)if(!targets.has(target))observer.unobserve(target);
      for(const target of targets)if(!observer.targets.has(target))observer.observe(target);
      observer.targets=targets;
    }
    if(animate&&ctx.genuiFlags?.motion===true&&!reduced)for(const node of slot.querySelectorAll('[data-render-key]')){
      if(before.has(node)||node.tagName==='IFRAME'||node.querySelector('iframe')||!node.matches('.gu-card,.gu-stat,.gu-choice,.gu-slider,.gu-check'))continue;
      const hasKeyedInputs=Boolean(node.querySelector?.('[data-gu-text-input],[data-gu-number-input],[data-gu-slider],input,textarea,select'));
      if(!hasKeyedInputs){
        node.dataset.motionClipReveal='true';
        node.addEventListener('animationend',()=>delete node.dataset.motionClipReveal,{once:true});
      }
      node.dataset.guEnter='true';node.addEventListener('animationend',()=>delete node.dataset.guEnter,{once:true});
      applyGenuiCardTransition(node,'enter');
    }
    received.set(key,(received.get(key)||[]).filter(id=>!event_ids.includes(id)));
    observe({phase:'patch_end',at:performance.now(),...correlation,ops,clone_chars:0,thread_html_calls:0,work:guWorkCounters()});return true;
  }
  originals.patchMessage=ctx.prototype.get('patchMessage');originals.releaseMessage=ctx.prototype.get('releaseMessage');
  ctx.prototype.set('patchMessage',patchMessage);
  ctx.prototype.set('releaseMessage',key=>{retireRendering('release',key);const slot=nodesByKey.get(key)?.querySelector('[data-genui-slot]');if(slot){sizeObservers.get(slot)?.disconnect();sizeObservers.delete(slot);resizeJobs.delete(slot);}pending.delete(key);indexed.delete(key);nodesByKey.delete(key);textCache.delete(key);received.delete(key);patchJobs.delete(key);preparedJobs.delete(key);lastCommitFrames.delete(key);return true;});
  originals.guPlainText=ctx.prototype.get('guPlainText');
  ctx.prototype.set('guPlainText',m=>{
    const record=m.ui?.record;
    if(!record)return originals.guPlainText?.(m);
    return projectMessagePlainText({...record,blocks:record.blocks.map(b=>projectLifeBlock(b,record))},{includeActions:false,resolveRef:activeResolveRef});
  });
  originals.getBlockState=ctx.prototype.get('getBlockState');
  ctx.prototype.set('getBlockState',(messageId,blockId,options)=>store.getBlockState(messageId,blockId,options));
  originals.flushPendingControlState=ctx.prototype.get('flushPendingControlState');
  ctx.prototype.set('flushPendingControlState',(messageId,blockId,options)=>store.flushPendingControlState(messageId,blockId,options));
  originals.guHTML=ctx.prototype.get('guHTML');
  ctx.prototype.set('guHTML',m=>m.ui?.record?`<div data-genui-slot>${orderedHTML(m.ui.record)}</div>`:originals.guHTML(m));
  // Existing source/diagnostic tabs stay native; show a selected block's exact raw data.
  originals.guSrcHTML=ctx.prototype.get('guSrcHTML');
  ctx.prototype.set('guSrcHTML',m=>{
    if(!m.ui?.blocks) return originals.guSrcHTML(m);
    const tab=m.ui.tab||'src';
    const blocks=m.ui.record ? m.ui.blocks.map(b=>projectLifeBlock(b,m.ui.record)) : m.ui.blocks;
    const body=blocks.map(b=>tab==='plain'?b.plain_text:tab==='diag'?b.diagnostics.join('\n'):b.raw_markup).join('\n');
    return `<div class="gu-src"><div class="gu-tabs" role="tablist">${['src','plain','diag'].map(v=>`<button type="button" role="tab" data-act="gu-tab" data-mid="${esc(m.id)}" data-session-id="${esc(m.session_id)}" data-message-id="${esc(m.message_id||m.id)}" data-v="${v}" aria-selected="${tab===v}">${t(v)}</button>`).join('')}</div><pre>${esc(body)}</pre></div>`;
  });
  function retireRendering(reason,onlyKey){
    for(const [key,job]of patchJobs)if((!onlyKey||key===onlyKey)&&job.started)observe({phase:'patch_cancel',at:performance.now(),job_id:job.jobId,presentation_key:key,through_event_id:job.prepared.record.render_event_cursor,reason});
    for(const [key,ids]of received)if((!onlyKey||key===onlyKey)&&ids.length)observe({phase:'events_retired',at:performance.now(),presentation_key:key,event_ids:[...ids],reason});
  }
  const untrack=ctx.root.addEventListener?trackControlInteraction(ctx.root):()=>{};
  if(ctx.root.addEventListener){
    ctx.root.addEventListener('load',onMediaLoad,true);
    ctx.root.addEventListener('error',onMediaError,true);
    ctx.root.addEventListener('click',onDelegatedClick);
    ctx.root.addEventListener('keydown',onTabKeydown);
    ctx.root.addEventListener('input',onControlInput);
    ctx.root.addEventListener('toggle',onFoldToggle,true);
  }
  const visible=()=>{if(!doc?.hidden&&pending.size&&frame===null)schedule([...pending.values()][0]);};
  doc?.addEventListener?.('visibilitychange',visible);
  function loadHistory(sid){
    const epoch=authorityEpoch;
    return ctx.http('/api/features/gu_renderer/blocks?session_id='+encodeURIComponent(sid)).then(response=>{
      if(disposed||epoch!==authorityEpoch)return;
      acceptCapabilities(sid,response);for(const record of response.records||[])restoreCoreRecord(record);
    }).catch(error=>{if(!disposed&&epoch===authorityEpoch)ctx.ui.toast(mapUserError(error,{lang:language(doc),fallbackZh:'历史界面恢复失败，请重试。',fallbackEn:'Could not restore view history. Please retry.'}));});
  }
  const off=[ctx.on('chat:event',e=>store.consume(e)),ctx.on('chat:identity',p=>store.bindIdentity(p)),ctx.on('chat:projection',p=>{remember(p?.messages);for(const m of p?.messages||[]){const record=store.snapshot(m.session_id,m.presentation_key);if(record)project(record,false);}}),ctx.on('chat:history',history=>{
    // Historical native text proves no run outcome. Restore trusted persisted blocks separately.
    restoreNativeHistory(store,history);
    if(history.session_id)void loadHistory(history.session_id);
  }),ctx.on('genui:restore',record=>restoreControl(record).catch(error=>{if(!disposed)ctx.ui.toast(mapUserError(error,{lang:language(doc),fallbackZh:'界面状态同步失败，请重试。',fallbackEn:'Could not sync view state. Please retry.'}))})),ctx.on('genui:leaves',payload=>{if(payload&&typeof payload==='object'){if(payload.leaves)store.setLeaves(payload.leaves);if(typeof payload.resolveRef==='function')store.setResolveRef(payload.resolveRef);textCache.clear();}}),ctx.on('genui:refs',payload=>{if(payload?.session_id&&(payload.message_id!=null||payload.presentation_key)&&payload.refs){store.bindRefs(payload.session_id,payload.message_id??payload.presentation_key,payload.refs);}}),ctx.on('genui:media-slot',payload=>{if(payload?.ref||payload?.render_key)store.updateMediaSlot(payload.ref||payload.render_key,payload.state||'loaded');}),ctx.on('mimi:hydrate-maps',payload=>{hydrateMapViewports(payload?.root||ctx.root);}),ctx.on('shell:view',()=>{for(const r of store.all())project(r)}),ctx.on('auth:stale',()=>{retireRendering('auth_stale');authorityEpoch++;for(const observer of sizeObservers.values())observer.disconnect();sizeObservers.clear();clearRenderStamps();store.invalidateAuthority();capabilityBySession.clear();pending.clear();indexed.clear();nodesByKey.clear();textCache.clear();received.clear();patchJobs.clear();preparedJobs.clear();lastCommitFrames.clear();resizeJobs.clear();}),ctx.on('auth:restored',()=>{authorityEpoch++;store.restoreAuthority();}),ctx.on('auth:retired',()=>{retireRendering('auth_retired');authorityEpoch++;for(const observer of sizeObservers.values())observer.disconnect();sizeObservers.clear();clearRenderStamps();store.invalidateAuthority();capabilityBySession.clear();pending.clear();indexed.clear();nodesByKey.clear();textCache.clear();received.clear();patchJobs.clear();preparedJobs.clear();lastCommitFrames.clear();resizeJobs.clear();})];
  const retireLifeAuthority=()=>{lacAuthority=false;attestedLifeBlocks.clear();};
  off.push(ctx.on('auth:stale',retireLifeAuthority),ctx.on('auth:retired',retireLifeAuthority),ctx.on('auth:restored',()=>{lacAuthority=true;}));
  let installedRefreshMaps=false;
  if(ctx.ui&&typeof ctx.ui==='object'&&!Object.isFrozen(ctx.ui)&&!ctx.ui.refreshMaps){
    try{ctx.ui.refreshMaps=scope=>hydrateMapViewports(scope||ctx.root);installedRefreshMaps=true;}catch{}
  }
  // U01 mounts first and may have loaded history before this subscriber existed.
  const initial=Object.values(ctx.prototype.get('THREADS')).flat();
  remember(initial);
  const sessions=new Set();
  for(const m of initial) {
    if(!m.session_id||m.role!=='assistant')continue;
    restoreNativeHistory(store,{session_id:m.session_id,messages:[{...m,content:m.content??m.text}]});
    sessions.add(m.session_id);
  }
  for(const sid of sessions)void loadHistory(sid);
  // U14 consumes this exact store and its revision-bound actions; no second catalog/state copy.
  ctx.emit('genui:ready',{
    store,
    getBlockState:(messageId,blockId,options)=>store.getBlockState(messageId,blockId,options),
    flushPendingControlState:(messageId,blockId,options)=>store.flushPendingControlState(messageId,blockId,options),
    stylesheetPath:GENUI_V17M_STYLESHEET_PATH,
  });
  const onLanguage=()=>{for(const button of ctx.root.querySelectorAll('.gu-tabs [data-act="gu-tab"]')) if(copy[button.dataset.v])button.textContent=t(button.dataset.v)};
  doc?.addEventListener?.('mimi:language',onLanguage);
  let mapSlotObserver=null;
  if(typeof win.MutationObserver==='function'&&ctx.root){
    mapSlotObserver=new win.MutationObserver(()=>{hydrateMapViewports(ctx.root);});
    try{mapSlotObserver.observe(ctx.root,{childList:true,subtree:true});}catch{mapSlotObserver=null;}
  }
  hydrateMapViewports(ctx.root);
  return ()=>{retireRendering('unmount');disposed=true;if(installedRefreshMaps&&ctx.ui)delete ctx.ui.refreshMaps;mapSlotObserver?.disconnect?.();for(const observer of sizeObservers.values())observer.disconnect();sizeObservers.clear();clearRenderStamps();untrack();if(ctx.root.removeEventListener){ctx.root.removeEventListener('load',onMediaLoad,true);ctx.root.removeEventListener('error',onMediaError,true);ctx.root.removeEventListener('click',onDelegatedClick);ctx.root.removeEventListener('keydown',onTabKeydown);ctx.root.removeEventListener('input',onControlInput);ctx.root.removeEventListener('toggle',onFoldToggle,true);}doc?.removeEventListener?.('visibilitychange',visible);if(frame!==null){win.cancelAnimationFrame?.(frame.raf);win.clearTimeout(frame.timer);}pending.clear();indexed.clear();nodesByKey.clear();textCache.clear();received.clear();patchJobs.clear();preparedJobs.clear();lastCommitFrames.clear();resizeJobs.clear();doc?.removeEventListener?.('mimi:language',onLanguage);off.forEach(fn=>fn());for(const [name,fn]of Object.entries(originals))ctx.prototype.set(name,fn);injectedStylesheet?.remove?.();injectedV2Stylesheet?.remove?.();const idx=activeStores.indexOf(store);if(idx>=0)activeStores.splice(idx,1);instances.delete(ctx.root)};
 },
 actions:{
  // Await this dispatch before a producer releases its control/action queue.
  'genui:restore':(record,ctx)=>{
    const store=instances.get(ctx.root);
    if(!store)throw new Error('UI renderer not mounted');
    return store.reconcileControl(record);
  },
  'genui:get-block-state':(payload,ctx)=>{
    const store=instances.get(ctx.root);
    if(!store)throw new Error('UI renderer not mounted');
    return store.getBlockState(payload?.message_id??payload?.messageId,payload?.block_id??payload?.blockId,{session_id:payload?.session_id??payload?.sessionId});
  },
  'genui:flush-control-state':(payload,ctx)=>{
    const store=instances.get(ctx.root);
    if(!store)throw new Error('UI renderer not mounted');
    return store.flushPendingControlState(payload?.message_id??payload?.messageId,payload?.block_id??payload?.blockId,{session_id:payload?.session_id??payload?.sessionId});
  },
  'gu-tab':(payload,ctx)=>{
    const d=payload.dataset||payload.element?.dataset||{}, mid=d.messageId||d.mid;
    const m=Object.values(ctx.prototype.get('THREADS')).flat().find(m=>(m.message_id||m.id)===mid&&(!d.sessionId||m.session_id===d.sessionId));
    if(!m?.ui)throw new Error('UI message not found');
    m.ui.tab=d.v||payload.value;ctx.prototype.call('renderThread');
  },
 }
};
export async function persistControl(payload,ctx) {
 const store=instances.get(ctx.root),d=payload.dataset||payload.element?.dataset||{};
 const b=store?.snapshot(d.sessionId,d.messageId)?.blocks.find(b=>same(b,d));
 if(!b)throw new Error('UI block not found');
 if(b.native_identity!=='verified'||!b.actions_enabled||!b.message_id)throw new Error('Canonical native identity and complete UI block required');
 const value=d.act==='gu-tick'?Number(d.i):d.act==='gu-fold'?Boolean(payload.value):d.act==='gu:number-input'?(payload.value===''?'':Number(payload.value)):payload.value??d.v;
 // State is persisted by Core first; local success is never invented on a failed adapter call.
 const saved=await ctx.http('/api/features/gu_renderer/state',{method:'PUT',body:{session_id:b.session_id,message_id:b.message_id,block_id:b.block_id,
   name:d.name,value,expected_version:Number(d.stateRevision)}});
 if(!saved.record)throw new Error('UI state record missing');
 const record=await store.reconcileControl({session_id:b.session_id,message_id:b.message_id});
 return {...saved,record};
}
