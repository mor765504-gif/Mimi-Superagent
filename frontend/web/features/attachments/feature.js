import {language, translator} from '../../shared/i18n.js';
const displayText=(zh,en)=>language()==='en'?en:zh;
import {createMaterialsClient, assertMaterialRef as validateMaterial, bytesBase64, materialEnvelope, originalBlob as decodeOriginal} from '../../shared/materials/client.js';
import {createLinks,signedPreview} from '../../shared/materials/links.js';
import {mountMimiResourceHost, getMimiResourceController} from '../../shared/dsh_resources/mimi-router.js';
import {buildStaticHtmlSrcdoc} from '../../shared/dsh_resources/document-preview.js';

const DSH_RESOURCES_CSS_PATH = '/web/shared/dsh_resources/dsh-resources.css';
const STATIC_HTML_TAGS = new Set((
  'a article aside b blockquote br caption code dd details div dl dt em figcaption figure footer h1 h2 h3 h4 h5 h6 ' +
  'header hr i kbd li main mark ol p pre s samp section small span strong style sub summary sup table tbody td th thead tr ul'
).split(' '));
const STATIC_HTML_ATTRS = new Set(['class', 'colspan', 'dir', 'id', 'lang', 'open', 'rowspan', 'scope', 'style', 'title']);

function markupKind(name,mime) {
  if (mime==='image/svg+xml'||/\.svgz?$/i.test(name)) return 'svg';
  if (mime==='text/html'||mime==='application/xhtml+xml'||/\.(?:html?|xhtml|xht)$/i.test(name)) return 'html';
  return null;
}

function attachmentMarkupFrame(doc,name,kind,bytes) {
  let markup;
  if (kind==='svg') {
    // SVG image mode prevents document scripting and external SVG references.
    markup=`<img alt="${escape(name)}" style="max-width:100%" src="data:image/svg+xml;base64,${bytesBase64(bytes)}">`;
  } else {
    const template=doc.createElement('template');
    const encoding=bytes[0]===0xff&&bytes[1]===0xfe?'utf-16le':bytes[0]===0xfe&&bytes[1]===0xff?'utf-16be':'utf-8';
    template.innerHTML=new TextDecoder(encoding).decode(bytes);
    // Template nodes are inert. Keep static HTML only and discard all URL and
    // event attributes before reserializing into the opaque-origin frame.
    for (const element of template.content.querySelectorAll('*')) {
      if (element.namespaceURI!=='http://www.w3.org/1999/xhtml'||!STATIC_HTML_TAGS.has(element.localName)) {
        element.remove();
        continue;
      }
      for (const attribute of element.getAttributeNames()) {
        if (!STATIC_HTML_ATTRS.has(attribute)) element.removeAttribute(attribute);
      }
    }
    markup=template.innerHTML;
  }
  const srcdoc=buildStaticHtmlSrcdoc(markup);
  return `<iframe class="gu-art-html-frame" data-attachment-markup-frame sandbox="" referrerpolicy="no-referrer" title="${escape(name)}" srcdoc="${escape(srcdoc)}"></iframe>`;
}

function localError(error){if(knownErrors.has(error.message))error.message=errors(error.message);return error;}
function assertMaterialRef(value){try{return validateMaterial(value);}catch(error){throw localError(error);}}
function originalBlob(value){try{return decodeOriginal(value);}catch(error){throw localError(error);}}

const controllers=new WeakMap();
const t=translator({selected:['已选择','Selected'],uploading:['上传中','Uploading'],registered:['待发送','Ready to send'],failed:['失败','Failed'],unknown:['回执待恢复','Receipt needs recovery'],cancelling:['取消中','Cancelling'],cancel_failed:['取消失败','Cancellation failed'],cancelled:['已取消','Cancelled'],sending:['发送中','Sending'],binding_unknown:['绑定待恢复','Binding needs recovery'],bound:['已发送','Sent'],retryCancel:['重试取消','Retry cancellation'],recoverBinding:['恢复绑定','Recover binding'],retry:['重试','Retry'],preview:['预览','Preview'],remove:['移除','Remove'],quote:['引用到对话','Quote in conversation'],link:['收取链接','Collect link'],original:['原件','Original'],apply:['采纳','Apply'],dismiss:['忽略','Dismiss'],linkTitle:['链接收取','Collect link'],delivered:['下载卡片已投递','Download cards delivered'],receipt:['查看回执','View receipt'],session:['绑定会话','Bound session'],ok:['成功','Successful'],refused:['未采纳','Refused'],proposed:['待处理','Pending'],ready:['就绪','Ready'],pending:['待处理','Pending'],completed:['已完成','Completed'],unavailable:['不可用','Unavailable'],rejected:['已拒绝','Rejected'],
 type:['文件类型不受支持','File type not supported'],size:['文件大小不符合要求','File size is not allowed'],binding:['材料会话绑定不匹配','Material session binding mismatch'],registration:['材料登记失败','Material registration failed'],name:['文件名无效','Invalid file name'],notFound:['材料原件不存在','Original material not found'],integrity:['材料完整性校验失败','Material integrity check failed'],hostUnavailable:['附件服务暂不可用','Attachment service temporarily unavailable']});
const errorCopy={"请先连接获授权的真实会话": ["请先连接获授权的真实会话", "Connect an authorized session first"], "附件不存在": ["附件不存在", "Attachment not found"], "发送结果尚未确认，请先恢复消息绑定": ["发送结果尚未确认，请先恢复消息绑定", "Send outcome is unconfirmed; recover the message binding first"], "已发送材料保留在原消息": ["已发送材料保留在原消息", "Sent material remains in its original message"], "取消回执无效": ["取消回执无效", "Invalid cancellation receipt"], "附件状态不允许重试": ["附件状态不允许重试", "This attachment state cannot be retried"], "附件尚未登记，或上次发送结果待恢复": ["附件尚未登记，或上次发送结果待恢复", "Attachment is not registered or the previous send needs recovery"], "发送凭据不存在": ["发送凭据不存在", "Send token not found"], "消息附件绑定回执不完整": ["消息附件绑定回执不完整", "Message attachment binding receipt is incomplete"], "未知发送结果需查回原生消息，不能重发": ["未知发送结果需查回原生消息，不能重发", "Check the native message for the unknown send outcome before retrying"], "引用缺少真实来源身份": ["引用缺少真实来源身份", "Quote is missing its source identity"], "原件引用不匹配": ["原件引用不匹配", "Original material reference does not match"], "原件校验失败": ["原件校验失败", "Original material verification failed"], "历史附件绑定不匹配": ["历史附件绑定不匹配", "History attachment binding mismatch"], "历史材料尚未绑定": ["历史材料尚未绑定", "History material is not bound"], "附件尚未挂载": ["附件尚未挂载", "Attachments are not mounted"], "引用来源不可用": ["引用来源不可用", "Quote source is unavailable"], "引用缺少原生消息身份": ["引用缺少原生消息身份", "Quote is missing the native message identity"], "链接回执缺少原始会话": ["链接回执缺少原始会话", "Link receipt is missing its original session"]};
const errors=translator(errorCopy);
const labels={selected:1,uploading:1,registered:1,failed:1,unknown:1,cancelling:1,cancel_failed:1,cancelled:1,sending:1,binding_unknown:1,bound:1,ok:1,refused:1,proposed:1,ready:1,pending:1,completed:1,unavailable:1,rejected:1};
const label=value=>labels[value]?t(value):value;
const diagnostics={material_type_rejected:'type',material_size_limit:'size',material_binding_mismatch:'binding',material_registration_failed:'registration',invalid_original_name:'name',original_not_found:'notFound',original_integrity_failed:'integrity',materials_host_unavailable:'hostUnavailable',upload_not_found:'registration'};
const knownErrors=new Set(['无效的 MaterialRef','原件长度不匹配','链接回执会话不匹配或缺失','链接操作缺少原始会话','预览地址无效','签名预览已过期或缺少有效期']);
const diagnostic=value=>{if(diagnostics[value])return `${t(diagnostics[value])} (${value})`;const key=Object.keys(errorCopy).find(k=>errorCopy[k].includes(value));return key?errors(key):value;};
async function linkCall(operation) { try{return await operation();}catch(error){if(knownErrors.has(error.message))error.message=errors(error.message);throw error;} }
const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

const MIME_ALIASES={
  'image/jpg':'image/jpeg',
  'image/pjpeg':'image/jpeg',
  'image/x-png':'image/png',
  'audio/x-wav':'audio/wav',
  'audio/wave':'audio/wav',
  'audio/mp3':'audio/mpeg',
  'text/x-markdown':'text/markdown',
  'application/x-pdf':'application/pdf',
};
const EXT_MIMES={
  pdf:'application/pdf',
  png:'image/png',
  jpg:'image/jpeg',
  jpeg:'image/jpeg',
  gif:'image/gif',
  webp:'image/webp',
  txt:'text/plain',
  log:'text/plain',
  md:'text/markdown',
  markdown:'text/markdown',
  csv:'text/csv',
  json:'application/json',
  html:'text/html',
  htm:'text/html',
  wav:'audio/wav',
  mp3:'audio/mpeg',
  m4a:'audio/mp4',
  webm:'audio/webm',
  mp4:'video/mp4',
  docx:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  xlsx:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  pptx:'application/vnd.openxmlformats-officedocument.presentationml.presentation',
};
const MIME_DEFAULT_EXT={
  'application/pdf':'.pdf',
  'image/png':'.png',
  'image/jpeg':'.jpg',
  'image/gif':'.gif',
  'image/webp':'.webp',
  'text/plain':'.txt',
  'text/markdown':'.md',
  'text/csv':'.csv',
  'application/json':'.json',
  'text/html':'.html',
  'audio/wav':'.wav',
  'audio/mpeg':'.mp3',
  'audio/mp4':'.m4a',
  'audio/webm':'.webm',
  'video/mp4':'.mp4',
};
const TEXT_FALLBACK_MIMES=new Set(['text/markdown','text/csv','application/json']);

function normalizeMime(rawType,fileName='') {
  const base=typeof rawType==='string'?rawType.split(';',1)[0].trim().toLowerCase():'';
  if(base)return MIME_ALIASES[base]||base;
  const cleanName=typeof fileName==='string'?fileName.trim():'';
  const dot=cleanName.lastIndexOf('.');
  if(dot>0&&dot<cleanName.length-1) {
    const ext=cleanName.slice(dot+1).toLowerCase();
    if(EXT_MIMES[ext])return EXT_MIMES[ext];
  }
  return '';
}

function splitNameAndExt(name) {
  const compound=name.match(/^(.*?)(\.(?:tar\.gz|tar\.bz2|tar\.xz))$/i);
  if(compound&&compound[1])return {stem:compound[1],ext:compound[2]};
  const dot=name.lastIndexOf('.');
  if(dot>0&&dot<name.length-1)return {stem:name.slice(0,dot),ext:name.slice(dot)};
  return {stem:name,ext:''};
}

function sanitizeFileName(rawName,mime) {
  const leaf=String(rawName??'').split(/[\\/]/).pop().replace(/[\u0000-\u001f\u007f]/g,'').trim();
  const safe=(leaf&&leaf!=='.'&&leaf!=='..')?leaf:`${mime.startsWith('image/')?'pasted-image':'attachment'}${MIME_DEFAULT_EXT[mime]||'.bin'}`;
  if(safe.length<=255)return safe;
  const {stem,ext}=splitNameAndExt(safe);
  const keepExt=ext.slice(0,63);
  return `${stem.slice(0,Math.max(1,255-keepExt.length))}${keepExt}`;
}

function disambiguateFileName(baseName,existingItems) {
  const used=new Set(existingItems
    .filter(x=>!x.quote&&!['cancelled','bound'].includes(x.status))
    .map(x=>String(x.original_name||x.file?.name||'').toLowerCase())
    .filter(Boolean));
  if(!used.has(baseName.toLowerCase()))return baseName;
  const {stem,ext}=splitNameAndExt(baseName);
  let seq=2;
  while(true) {
    const suffix=` (${seq})${ext}`;
    const candidate=`${stem.slice(0,Math.max(1,255-suffix.length))}${suffix}`;
    if(!used.has(candidate.toLowerCase()))return candidate;
    seq++;
  }
}

function createAbortableClient(http) {
  const base=createMaterialsClient(http);
  return {
    ...base,
    upload:(body,opts)=>opts?.signal
      ?http('/api/features/attachments/upload',{method:'POST',body,signal:opts.signal})
      :base.upload(body),
  };
}

function isAbortFailure(error,item) {
  return Boolean(item?.cancelRequested||item?.abortController?.signal?.aborted||error?.name==='AbortError'||error?.code==='ABORT_ERR');
}

function extractEnvelopeRefs(message) {
  const raw=typeof message?.text==='string'&&message.text?message.text:(typeof message?.content==='string'?message.content:'');
  if(!raw)return null;
  const match=raw.match(/```mimi-materials\s*\n([\s\S]*?)\n```/);
  if(!match)return null;
  try {
    const parsed=JSON.parse(match[1]);
    return Array.isArray(parsed)?parsed:null;
  } catch {
    return null;
  }
}

function refsMatchFiles(envelopeRefs,files) {
  if(!Array.isArray(envelopeRefs)||envelopeRefs.length!==files.length)return false;
  return files.every((file,idx)=>{
    const cand=envelopeRefs[idx], target=file.material_ref;
    if(!cand||!target)return false;
    return cand.sha256===target.sha256&&cand.blob_ref===target.blob_ref&&(
      !cand.source_ref?.request_key||cand.source_ref.request_key===file.request_key||cand.revision===target.revision
    );
  });
}

export function createAttachmentController(ctx,{client=createAbortableClient(ctx.http),url=globalThis.URL}={}) {
  const drafts=new Map(), tokens=new Map(), committedTokens=new Map(), originalURLs=new Set();
  const historyRequests=new Map(), historyErrors=new Set();
  let active=null, disposed=false, historyEpoch=0, projection=null, linkEpoch=0;
  const links=createLinks(client,id=>session(id));
  const historyKey=(session_id,message_id)=>JSON.stringify([session_id,String(message_id)]);
  function historyError(error) {
    if(disposed||historyErrors.has(error))return;
    historyErrors.add(error);
    ctx.ui?.toast(error.message);
    ctx.emit('shell:error',{action:'attachments:history-render',error});
  }
  const get=name=>ctx.prototype.get(name);
  function resolveFallbackSession() {
    const allowed=ctx.auth?.allowed_sessions;
    if(!ctx.auth?.authenticated||!Array.isArray(allowed)||!allowed.length)return null;
    const view=ctx.prototype?.get?.('view');
    if(typeof view==='string'&&allowed.includes(view))return view;
    if(allowed.length===1)return allowed[0];
    try {
      const storageKey=`ui26-drafts:v1:${JSON.stringify([ctx.auth.principal||'local',ctx.auth.profile||'default'])}`;
      const saved=JSON.parse(globalThis.sessionStorage?.getItem?.(storageKey)||'null');
      if(typeof saved?.active==='string'&&allowed.includes(saved.active))return saved.active;
    } catch {}
    const domSid=ctx.root?.querySelector?.('#thread [data-session-id]')?.dataset?.sessionId;
    if(typeof domSid==='string'&&allowed.includes(domSid))return domSid;
    return null;
  }
  function session(explicit) {
    const id=explicit??active??resolveFallbackSession();
    if(!ctx.auth.authenticated||typeof id!=='string'||!ctx.auth.allowed_sessions.includes(id))
      throw new Error(errors('请先连接获授权的真实会话'));
    return id;
  }
  function list(id=active) {return drafts.get(id)||[];}
  function revoke(item) {if(item?.preview){url.revokeObjectURL(item.preview);item.preview=null;}}
  function displayName(item) {return item.original_name||item.file?.name||'attachment';}
  function actionLabelKey(item) {
    if(item.status==='cancel_failed')return 'retryCancel';
    if(item.status==='binding_unknown')return 'recoverBinding';
    return 'retry';
  }
  function render() {
    const items=list().filter(x=>x.status!=='cancelled'&&x.status!=='bound');
    const projected=items.map(item=>({...item,name:item.quote?item.name:
      `${displayName(item)} · ${label(item.status)}${item.error?'：'+diagnostic(item.error):''}`}));
    ctx.prototype.set('attached',projected);
    ctx.prototype.call('renderAttach');
    const attach=ctx.root.querySelector('#attach');
    if(attach) [...attach.querySelectorAll('.chip')].forEach((chip,i)=>{
      const item=items[i];
      if(!item)return;
      const removeBtn=chip.querySelector?.('[data-act="unattach"]');
      if(removeBtn&&item.request_key)removeBtn.dataset.key=item.request_key;
      if(item.quote)return;
      chip.dataset.attachmentState=item.status;
      chip.setAttribute('title',item.error?diagnostic(item.error):label(item.status));
      if(['failed','unknown','cancel_failed','binding_unknown'].includes(item.status)) {
        const button=attach.ownerDocument.createElement('button');
        button.type='button';button.dataset.act=item.status==='cancel_failed'?'attachment-cancel':'attachment-retry';
        button.dataset.key=item.request_key;button.textContent=t(actionLabelKey(item));chip.append(button);
      }
      if(item.status==='registered') {
        const button=attach.ownerDocument.createElement('button');button.type='button';
        button.dataset.act='attachment-preview';button.dataset.key=item.request_key;button.textContent=t('preview');chip.append(button);
      }
    });
    localize();
    ctx.emit('attachments:changed',{session_id:active,attachments:projected});
  }
  function localize() {
    const items=list().filter(x=>x.status!=='cancelled'&&x.status!=='bound');
    const projected=items.map(item=>({...item,name:item.quote?item.name:`${displayName(item)} · ${label(item.status)}${item.error?'：'+diagnostic(item.error):''}`}));
    ctx.prototype.set('attached',projected);
    const attach=ctx.root.querySelector('#attach');
    for (const [i,chip] of [...(attach?.querySelectorAll('.chip')||[])].entries()) {
      const item=items[i];if(!item)continue;
      if(!item.quote) { const text=[...chip.childNodes].find(n=>n.nodeType===3);if(text)text.data=projected[i].name;chip.setAttribute('title',item.error?diagnostic(item.error):label(item.status)); }
      const remove=chip.querySelector('[data-act="unattach"]');if(remove)remove.setAttribute('aria-label',`${t('remove')} ${projected[i].name}`);
      const retry=chip.querySelector('[data-act="attachment-retry"], [data-act="attachment-cancel"]');if(retry)retry.textContent=t(actionLabelKey(item));
      const preview=chip.querySelector('[data-act="attachment-preview"]');if(preview)preview.textContent=t('preview');
    }
    for(const el of ctx.root.ownerDocument?.querySelectorAll?.('[data-attachment-copy]')||[])el.textContent=t(el.dataset.attachmentCopy);
    for(const el of ctx.root.ownerDocument?.querySelectorAll?.('[data-link-status]')||[])el.textContent=label(el.dataset.linkStatus);
    for(const el of ctx.root.ownerDocument?.querySelectorAll?.('[data-link-error]')||[])el.textContent=diagnostic(el.dataset.linkError);
  }
  function setSession(session_id) {
    const id=session(session_id);
    if(active!==id){historyEpoch++;historyRequests.clear();historyErrors.clear();projection=null;}
    active=id;render();
    const epoch=++linkEpoch;
    void links.restore(id).then(async receipts=>{
      if(disposed||active!==id||linkEpoch!==epoch)return;
      for(const receipt of receipts) {
        if(receipt.status==='applied'&&receipt.material_ref) {
          const upload=await client.lookup({session_id:id,request_key:receipt.upload_request_key});
          if(disposed||active!==id||linkEpoch!==epoch)return;
          if(upload.status==='registered'&&JSON.stringify(upload.material_ref)===JSON.stringify(receipt.material_ref))attachLink(receipt);
        } else if(receipt.status==='preview'&&receipt.delivery==='local')renderLinkReceipt(ctx,receipt);
      }
    }).catch(error=>ctx.emit('shell:error',{action:'attachments:link-restore',error}));
    return active;
  }
  function find(key,id=active) {
    const sid=id??resolveFallbackSession();
    const item=list(sid).find(x=>x.request_key===key);
    if(!item)throw new Error(errors('附件不存在'));
    return item;
  }
  function adoptLookupReceipt(item,receipt) {
    if(receipt.session_id!==item.session_id||receipt.request_key!==item.request_key) throw new Error('material_binding_mismatch');
    item.receipt=receipt;
    if(item.cancelRequested||item.status==='cancelling') {
      if(receipt.status==='registered')item.material_ref=assertMaterialRef(receipt.material_ref);
      return receipt;
    }
    if(receipt.status==='cancelled'){item.status='cancelled';item.error=null;revoke(item);return receipt;}
    if(receipt.status!=='registered') throw new Error(receipt.error||'material_registration_failed');
    item.material_ref=assertMaterialRef(receipt.material_ref);item.status='registered';item.error=null;return receipt;
  }
  async function upload(item) {
    if(item.cancelRequested||item.status==='cancelling'||item.status==='cancelled')return null;
    const abortController=new AbortController();
    item.abortController=abortController;
    item.status='uploading';item.error=null;render();
    try {
      const policy=await client.policy(item.session_id);
      if(isAbortFailure(null,item))throw new DOMException('Upload aborted','AbortError');
      const allowedMimes=Array.isArray(policy?.allowed_mimes)?policy.allowed_mimes:[];
      let declaredMime=item.declared_mime||normalizeMime(item.file?.type,displayName(item));
      if(!allowedMimes.includes(declaredMime)&&TEXT_FALLBACK_MIMES.has(declaredMime)&&allowedMimes.includes('text/plain')) {
        declaredMime='text/plain';
      }
      if(!declaredMime||!allowedMimes.includes(declaredMime)) throw new Error('material_type_rejected');
      if(!item.file.size||item.file.size>policy.max_bytes) throw new Error('material_size_limit');
      const bytes=new Uint8Array(await item.file.arrayBuffer());
      if(isAbortFailure(null,item))throw new DOMException('Upload aborted','AbortError');
      const body={session_id:item.session_id,request_key:item.request_key,original_name:displayName(item),
        declared_mime:declaredMime,content_base64:bytesBase64(bytes)};
      let receipt;
      try { receipt=await client.upload(body,{signal:abortController.signal}); }
      catch(error) {
        if(isAbortFailure(error,item))throw error;
        if(typeof error?.status==='number'&&error.status>=400&&error.status<500) {
          throw new Error(error.code||error.message||'material_registration_failed');
        }
        // Query the same Core request key; never infer success from local bytes.
        try {receipt=await client.lookup({session_id:item.session_id,request_key:item.request_key});}
        catch(lookupErr) {
          if(isAbortFailure(lookupErr,item))throw lookupErr;
          if(lookupErr?.status===404||lookupErr?.code==='upload_not_found') {
            throw new Error(error?.code||error?.message||'material_registration_failed');
          }
          item.status='unknown';
          throw new Error(error?.code||error?.message||'materials_host_unavailable');
        }
      }
      return adoptLookupReceipt(item,receipt);
    } catch(error) {
      if(isAbortFailure(error,item)||item.status==='cancelling'||item.status==='cancelled')return null;
      if(item.status!=='unknown')item.status='failed';
      item.error=error?.code||error?.message||'material_registration_failed';
      return null;
    } finally {
      if(item.abortController===abortController)item.abortController=null;
      render();
    }
  }
  async function select(files,session_id) {
    const rawFiles=files?[...files]:[];
    if(!rawFiles.length)return [];
    const id=session(session_id);
    if(active===null)active=id;
    if(!drafts.has(id))drafts.set(id,[]);
    const bucket=list(id);
    const selected=rawFiles.map(file=>{
      const declaredMime=normalizeMime(file?.type,file?.name);
      const cleanName=sanitizeFileName(file?.name,declaredMime);
      const originalName=disambiguateFileName(cleanName,bucket);
      const item={session_id:id,request_key:crypto.randomUUID(),file,original_name:originalName,declared_mime:declaredMime,status:'selected',error:null,cancelRequested:false};
      if(declaredMime.startsWith('image/'))item.preview=url.createObjectURL(file);
      bucket.push(item);return item;
    });
    render();
    await Promise.all(selected.map(item=>(item.inflight=upload(item))));
    return selected;
  }
  async function cancel(item) {
    if(!item)return null;
    if(['sending','binding_unknown'].includes(item.status))throw new Error(errors('发送结果尚未确认，请先恢复消息绑定'));
    if(item.status==='bound')throw new Error(errors('已发送材料保留在原消息'));
    if(item.status==='cancelled')return item.receipt??null;
    if(item.cancelInflight)return item.cancelInflight;
    if(item.quote){item.status='cancelled';render();return null;}
    const runCancel=(async()=>{
      item.cancelRequested=true;
      item.abortController?.abort?.();
      const pending=item.inflight;
      item.status='cancelling';render();
      if(pending) {
        try {await pending;} catch {}
      }
      item.status='cancelling';render();
      try {
        let result;
        if(!item.receipt) {
          try {result=await client.lookup({session_id:item.session_id,request_key:item.request_key});}
          catch(error) {if(error?.status!==404&&error?.code!=='upload_not_found')throw error;}
        }
        const knownReceipt=item.receipt||result;
        if(knownReceipt&&knownReceipt.status!=='cancelled') {
          result=await client.cancel({session_id:item.session_id,request_key:item.request_key});
        } else if(knownReceipt?.status==='cancelled') {
          result=knownReceipt;
        }
        if(result&&result.status!=='cancelled')throw new Error(result.error||errors('取消回执无效'));
        item.status='cancelled';item.error=null;revoke(item);render();return result;
      } catch(error){item.status='cancel_failed';item.error=error?.code||error?.message;render();throw error;}
      finally {item.cancelInflight=null;}
    })();
    item.cancelInflight=runCancel;
    return runCancel;
  }
  function findRecoveryMessageId(state) {
    if(state.last_message_id)return state.last_message_id;
    if(!projection||projection.session_id!==state.id||!Array.isArray(projection.messages))return null;
    for(const m of projection.messages) {
      if(m?.message_id==null||m.session_id!==state.id||m.native_identity!=='verified'||m.role!=='user')continue;
      const envRefs=extractEnvelopeRefs(m);
      if(envRefs&&refsMatchFiles(envRefs,state.files))return String(m.message_id);
    }
    return null;
  }
  async function retry(key) {
    const item=find(key);
    if(item.status==='uploading'&&item.inflight)return item.inflight;
    if(item.status==='registered')return item.receipt;
    if(item.status==='binding_unknown') {
      const entry=[...tokens.entries()].find(([,state])=>state.items.includes(item));
      const candidateMid=entry?findRecoveryMessageId(entry[1]):null;
      if(!entry||!candidateMid)throw new Error(errors('发送结果尚未确认，请先恢复消息绑定'));
      return commitSend(entry[0],candidateMid);
    }
    if(['sending','bound','cancelling','cancelled'].includes(item.status))throw new Error(errors('附件状态不允许重试'));
    item.cancelRequested=false;
    if(item.status==='unknown') {
      try {
        const existing=await client.lookup({session_id:item.session_id,request_key:item.request_key});
        const adopted=adoptLookupReceipt(item,existing);
        render();
        return adopted;
      } catch(lookupErr) {
        if(lookupErr?.status!==404&&lookupErr?.code!=='upload_not_found') {
          item.status='unknown';item.error=lookupErr?.code||lookupErr?.message||'materials_host_unavailable';render();return null;
        }
      }
    }
    return item.inflight=upload(item);
  }
  function prepareSend({session_id,request_keys}={}) {
    const id=session(session_id), activeItems=list(id).filter(x=>!['cancelled','bound'].includes(x.status));
    let items=activeItems;
    if(Array.isArray(request_keys)&&request_keys.length) {
      const wanted=new Set(request_keys);
      if(activeItems.some(x=>['sending','binding_unknown'].includes(x.status))) {
        throw new Error(errors('附件尚未登记，或上次发送结果待恢复'));
      }
      items=activeItems.filter(x=>x.quote||wanted.has(x.request_key));
      if(wanted.size!==items.filter(x=>!x.quote).length)throw new Error(errors('附件尚未登记，或上次发送结果待恢复'));
    }
    if(items.some(x=>x.status!=='registered'))throw new Error(errors('附件尚未登记，或上次发送结果待恢复'));
    const files=items.filter(x=>!x.quote), refs=files.map(x=>assertMaterialRef({...x.material_ref,original_name:displayName(x)}));
    const token=crypto.randomUUID();tokens.set(token,{id,items,files,last_message_id:null});
    items.forEach(x=>x.status='sending');render();
    return Object.freeze({token,session_id:id,attachments:files.map((x,i)=>({request_key:x.request_key,material_ref:refs[i]})),
      quotes:items.filter(x=>x.quote).map(x=>({text:x.quote,content_id:x.content_id??null,message_id:x.message_id??null})),
      text_suffix:refs.length?materialEnvelope(refs):''});
  }
  async function commitSend(token,message_id) {
    const prior=committedTokens.get(token);
    if(prior&&String(prior.message_id)===String(message_id))return prior.receipt;
    const state=tokens.get(token);if(!state)throw new Error(errors('发送凭据不存在'));
    try {
      if(message_id==null||String(message_id).trim()==='')throw new Error(errors('消息附件绑定回执不完整'));
      const canonicalMid=String(message_id).trim();
      state.last_message_id=canonicalMid;
      const receipt=state.files.length?await client.bind({session_id:state.id,
        request_keys:state.files.map(x=>x.request_key),message_id:canonicalMid}):{session_id:state.id,message_id:canonicalMid,attachments:[]};
      if(receipt.session_id!==state.id||String(receipt.message_id)!==canonicalMid||
          state.files.some(x=>!receipt.attachments.some(a=>a.request_key===x.request_key&&a.status==='bound')))
        throw new Error(errors('消息附件绑定回执不完整'));
      state.items.forEach(x=>{x.status='bound';x.error=null;x.message_id=canonicalMid;revoke(x);});
      committedTokens.set(token,{id:state.id,message_id:canonicalMid,receipt});
      tokens.delete(token);render();
      // A projection can precede Core's binding commit. Never retain that
      // initial empty history after our actual successful commit.
      historyRequests.delete(historyKey(state.id,canonicalMid));
      if(projection?.session_id===state.id)void projectHistory(projection).catch(historyError);
      return receipt;
    } catch(error){state.items.forEach(x=>{x.status='binding_unknown';x.error=error?.code||error?.message;});render();throw error;}
  }
  function releaseSend(token,{rejected=false}={}) {
    const state=tokens.get(token);if(!state)return;
    if(!rejected)throw new Error(errors('未知发送结果需查回原生消息，不能重发'));
    state.items.forEach(x=>{x.status='registered';x.error=null;});tokens.delete(token);render();
  }
  function quote({name,text,content_id,message_id,session_id}) {
    const id=session(session_id);
    if(!content_id&&!message_id)throw new Error(errors('引用缺少真实来源身份'));
    if(!drafts.has(id))drafts.set(id,[]);
    const duplicate=list(id).find(x=>x.quote&&!['cancelled','bound'].includes(x.status)&&
      String(x.content_id??'')===String(content_id??'')&&String(x.message_id??'')===String(message_id??'')&&x.quote===text);
    if(duplicate){get('input')?.focus();return duplicate;}
    const entry={request_key:crypto.randomUUID(),name,quote:text,content_id,message_id,session_id:id,status:'registered'};
    list(id).push(entry);render();get('input')?.focus();return entry;
  }
  async function preview(item) {
    const response=await client.original({session_id:item.session_id,request_key:item.request_key,preview:'1'});
    const result=originalBlob(response);
    if(item.material_ref&&result.ref.sha256!==item.material_ref.sha256)throw new Error(errors('原件引用不匹配'));
    const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',result.bytes)),x=>x.toString(16).padStart(2,'0')).join('');
    if(digest!==result.ref.sha256)throw new Error(errors('原件校验失败'));
    const shownName=result.ref.original_name||item.original_name||'original';
    const mime=String(result.ref.mime).split(';',1)[0].trim().toLowerCase();
    const markup=markupKind(shownName,mime);
    if (markup||response.preview_error!==null) {
      const downloadURL=url.createObjectURL(new Blob([result.bytes],{type:'application/octet-stream'}));
      originalURLs.add(downloadURL);
      const body=response.preview_error===null
        ? attachmentMarkupFrame(ctx.root.ownerDocument,shownName,markup,result.bytes)
        : `<p role="status">${escape(displayText('此文件不符合预览要求。','This file could not be previewed.'))}</p>`;
      ctx.prototype.call('openMenu',ctx.root.querySelector('.comp .add'),
        `<h6>${escape(shownName)}</h6>${body}<a href="${escape(downloadURL)}" download="${escape(shownName)}" rel="noopener">${escape(t('original'))}</a>`);
      return result.ref;
    }
    const resourceCtrl=getMimiResourceController(ctx);
    const hasDetailViewport=Boolean(ctx.root?.querySelector?.('#p-body'));
    const passive=mime==='application/pdf'||/^(?:image|audio|video|font)\/[a-z0-9.+-]+$/.test(mime);
    const objectURL=url.createObjectURL(passive?result.blob:new Blob([result.bytes],{type:'application/octet-stream'}));
    originalURLs.add(objectURL);
    if(resourceCtrl&&hasDetailViewport) {
      const uri=resourceCtrl.registerArtifact({
        id:`att:${item.session_id}:${item.request_key}`,
        session_id:item.session_id,
        name:shownName,
        mime,
        bytes:result.bytes.length,
        bytesData:result.bytes,
        preview_url:objectURL,
        sha256:result.ref.sha256,
        material_ref:result.ref,
      });
      if(uri) {
        await resourceCtrl.openResource(uri,{sessionId:item.session_id});
        return result.ref;
      }
    }
    if(mime.startsWith('image/')) {
      // The shell positions the menu synchronously. Reserve decoded dimensions
      // before opening it so a late image load cannot grow below the viewport.
      const image=ctx.root.ownerDocument.createElement('img');image.src=objectURL;
      try {await image.decode?.();} catch {}
      ctx.prototype.call('openMenu',ctx.root.querySelector('.comp .add'),
        `<h6>${escape(shownName)}</h6><img src="${escape(objectURL)}" alt="${escape(shownName)}" width="${image.naturalWidth||320}" height="${image.naturalHeight||240}" style="max-width:80vw;max-height:60vh;object-fit:contain">`);
      return result.ref;
    }
    const anchor=ctx.root.ownerDocument.createElement('a');anchor.href=objectURL;
    anchor.download=shownName;anchor.rel='noopener';anchor.click();
    return result.ref;
  }
  async function renderHistory({session_id,message_id,element}) {
    const id=session(session_id), key=historyKey(id,message_id), epoch=historyEpoch;
    if(disposed)return;
    let request=historyRequests.get(key);
    if(!request){
      request=Promise.resolve().then(()=>client.history({session_id:id,message_id})).then(receipt=>{
        if(receipt.session_id!==id||String(receipt.message_id)!==String(message_id))throw new Error(errors('历史附件绑定不匹配'));
        for(const attachment of receipt.attachments) {
          if(attachment.status!=='bound'||attachment.session_id!==id||String(attachment.message_id)!==String(message_id))throw new Error(errors('历史材料尚未绑定'));
          assertMaterialRef(attachment.material_ref);
        }
        return receipt;
      });
      historyRequests.set(key,request);
    }
    const receipt=await request;
    if(disposed||epoch!==historyEpoch||historyRequests.get(key)!==request||!element?.isConnected||active!==id||
        (element.dataset.sessionId!=null&&element.dataset.sessionId!==id)||
        (element.dataset.messageId!=null&&element.dataset.messageId!==String(message_id)))return receipt;
    const container=element.ownerDocument.createElement('span');container.dataset.materialHistory=String(message_id);
    for(const attachment of receipt.attachments) {
      const ref=attachment.material_ref,button=element.ownerDocument.createElement('button');
      button.type='button';button.className='chip';button.textContent=ref.original_name||ref.mime;
      button.dataset.act='attachment-original';button.dataset.session=id;button.dataset.key=attachment.request_key;
      container.append(button);
    }
    element.querySelector('[data-material-history]')?.remove();
    element.append(container);return receipt;
  }
  async function reconcilePendingTokens(event) {
    if(!Array.isArray(event?.messages)||!tokens.size)return;
    const isTerminal=['completed','failed','cancelled','rejected','idle'].includes(event.status);
    const verifiedUsers=event.messages.filter(m=>m?.message_id!=null&&m.session_id===event.session_id&&
      m.native_identity==='verified'&&m.role==='user');
    if(!verifiedUsers.length)return;
    for(const [tok,state] of [...tokens.entries()]) {
      if(state.id!==event.session_id||!state.files.length||state.reconciling)continue;
      const needsReconcile=isTerminal||state.items.some(x=>x.status==='binding_unknown');
      if(!needsReconcile)continue;
      const matched=verifiedUsers.find(m=>{
        if(state.last_message_id&&String(m.message_id)===state.last_message_id)return true;
        const envRefs=extractEnvelopeRefs(m);
        return Boolean(envRefs&&refsMatchFiles(envRefs,state.files));
      });
      if(!matched)continue;
      state.reconciling=true;
      try {
        await commitSend(tok,String(matched.message_id));
      } catch {
        // Keep binding_unknown visible so user or next projection can retry.
      } finally {
        state.reconciling=false;
      }
    }
  }
  async function projectHistory(event) {
    if(disposed||event.session_id!==active)return;
    const epoch=historyEpoch;
    // Streaming deltas reuse history. Only a terminal phase transition, own
    // commit, or a session change refreshes a canonical message's receipt.
    if(projection?.status!==event.status&&['completed','failed','cancelled','rejected'].includes(event.status)) {
      for(const message of event.messages)historyRequests.delete(historyKey(event.session_id,message.message_id));
    }
    projection=event;
    await reconcilePendingTokens(event);
    if(disposed||epoch!==historyEpoch||active!==event.session_id)return;
    const messages=new Set(event.messages.filter(m=>m.message_id!=null&&m.session_id===event.session_id&&
      m.native_identity==='verified'&&m.role==='user').map(m=>String(m.message_id)));
    const nodes=[...ctx.root.querySelectorAll('[data-session-id][data-message-id]')];
    try {
      await Promise.all(nodes.filter(node=>node.dataset.sessionId===event.session_id&&messages.has(node.dataset.messageId))
        .map(element=>renderHistory({session_id:event.session_id,message_id:element.dataset.messageId,element})));
    } catch(error) {
      // A late failure belongs to its old session as much as a late receipt.
      if(!disposed&&epoch===historyEpoch&&active===event.session_id)throw error;
    }
  }
  function attachLink(receipt) {
    const id=session(receipt.session_id), ref=assertMaterialRef(receipt.material_ref), key=receipt.upload_request_key;
    if(typeof key!=='string'||ref.source_ref?.session_id!==id||ref.source_ref?.request_key!==key) throw new Error(errors('原件引用不匹配'));
    if(!drafts.has(id))drafts.set(id,[]);
    if(!list(id).some(item=>item.request_key===key)) {
      const baseName=sanitizeFileName(receipt.filename||ref.original_name||'link',ref.mime||'');
      const originalName=disambiguateFileName(baseName,list(id));
      list(id).push({session_id:id,request_key:key,original_name:originalName,
        file:{name:originalName},status:'registered',material_ref:ref,receipt:{status:'registered'}});
    }
    render();return ref;
  }
  function remove(target) {
    const visible=list().filter(x=>!['cancelled','bound'].includes(x.status));
    const item=(typeof target==='string'&&visible.find(x=>x.request_key===target))||
      (Number.isInteger(Number(target))&&Number(target)>=0?visible[Number(target)]:null);
    if(!item)return Promise.resolve(null);
    return cancel(item);
  }
  return {attachLink,client,setSession,select,retry,cancel,find,render,localize,quote,prepareSend,commitSend,releaseSend,renderHistory,projectHistory,historyError,
    invalidateAuth(retired=false){historyEpoch++;linkEpoch++;historyRequests.clear();if(retired){active=null;projection=null;drafts.clear();tokens.clear();committedTokens.clear();render();}},
    openOriginal:(session_id,request_key)=>preview({session_id:session(session_id),request_key}),
    remove,
    preview: key=>preview(find(key)),history:(session_id,message_id)=>client.history({session_id:session(session_id),message_id}),
    original:(session_id,request_key)=>client.original({session_id:session(session_id),request_key}),
    links,items:()=>list(),
    dispose(){disposed=true;historyEpoch++;linkEpoch++;projection=null;historyRequests.clear();historyErrors.clear();
      for(const values of drafts.values()){values.forEach(item=>{item.cancelRequested=true;item.abortController?.abort?.();revoke(item);});}
      originalURLs.forEach(x=>url.revokeObjectURL(x));},
  };
}

export function getAttachments(ctx) {const value=controllers.get(ctx.runtimeKey??ctx);if(!value)throw new Error(errors('附件尚未挂载'));return value;}
const control=getAttachments;
function choose(payload,ctx,id){ctx.prototype.call('closeMenu');const input=ctx.root.querySelector(id);input?.click?.();}
function quoteMenu(payload,ctx){
  const rows=ctx.prototype.get('FEED').filter(x=>x.content_id);
  ctx.prototype.call('openMenu',payload.element||ctx.root.querySelector('.comp .add'),`<h6 data-attachment-copy="quote">${t('quote')}</h6>`+rows.map(x=>
    `<button role="menuitem" data-act="quote-one" data-id="${escape(x.content_id)}">${escape(x.title)}</button>`).join('')+
    `<button role="menuitem" data-act="attachment-link" data-attachment-copy="link">${t('link')}</button>`);
}
export default {
  id:'attachments',
  mount(ctx){
    const doc=ctx.root?.ownerDocument;
    if(doc?.head&&typeof doc.createElement==='function'&&!doc.head.querySelector?.('[data-dsh-resources-css]')) {
      const link=doc.createElement('link');
      link.rel='stylesheet';
      link.setAttribute?.('data-dsh-resources-css','true');
      link.href=DSH_RESOURCES_CSS_PATH;
      if(typeof doc.head.append==='function')doc.head.append(link);
      else doc.head.appendChild?.(link);
    }
    const resourceHost=mountMimiResourceHost(ctx,{doc});
    const api=createAttachmentController(ctx);controllers.set(ctx.runtimeKey??ctx,api);
    let libraryEpoch=0;
    async function hydrateLibraryView(){
      if(ctx.prototype?.get?.('view')!=='a2')return;
      const host=ctx.root?.querySelector?.('[data-r2-library-view="true"]');
      if(!host)return;
      const myEpoch=++libraryEpoch;
      try {
        const res=await ctx.http('/api/features/attachments/library');
        if(myEpoch!==libraryEpoch||ctx.prototype?.get?.('view')!=='a2')return;
        const freshHost=ctx.root?.querySelector?.('[data-r2-library-view="true"]');
        if(!freshHost)return;
        const rows=(res?.attachments||[]).filter(a=>a&&a.material_ref&&a.session_id&&a.request_key);
        freshHost.querySelector('[data-library-live-list]')?.remove();
        if(!rows.length)return;
        const emptyEl=freshHost.querySelector('[data-r2-library-empty="true"]');
        if(emptyEl)emptyEl.remove();
        const wrap=doc.createElement('div');
        wrap.dataset.libraryLiveList='true';
        wrap.innerHTML=rows.map(att=>{
          const ref=att.material_ref||{};
          const name=ref.original_name||att.request_key||'attachment';
          const mime=ref.mime||'application/octet-stream';
          const bytes=Number(att.bytes||ref.size||0);
          const sizeStr=bytes>=1048576?`${(bytes/1048576).toFixed(2)} MB`:`${Math.max(1,Math.round(bytes/1024))} KB`;
          const shaShort=ref.sha256?` · sha256:${String(ref.sha256).slice(0,12)}`:'';
          const statusLabel=label(att.status||'registered');
          return `<button type="button" class="plain-row" data-act="attachment-original" data-library-item="true" data-status="${escape(att.status||'')}" data-message-id="${escape(att.message_id||'')}" data-session="${escape(att.session_id)}" data-key="${escape(att.request_key)}" data-material-id="${escape(ref.material_id||'')}" data-sha256="${escape(ref.sha256||'')}"><span class="row-icon" aria-hidden="true">${mime==='application/pdf'?'PDF':'DOC'}</span><span class="row-body"><b>${escape(name)}</b><small>${escape(`${mime} · ${sizeStr}${shaShort}`)}</small></span><span class="row-spacer"></span><span class="row-end">${escape(statusLabel)}</span></button>`;
        }).join('');
        freshHost.append(wrap);
      } catch {
        // Keep honest empty state if library endpoint is unavailable.
      }
    }
    const off=ctx.on('chat:session',event=>{api.setSession(event.session_id);resourceHost.setSession(event.session_id);});
    const offView=ctx.on('shell:view',event=>{if(event?.id==='a2')void hydrateLibraryView();});
    const offRenderThread=ctx.on('shell:render-thread',event=>{if(event?.view==='a2')void hydrateLibraryView();});
    const offProjection=ctx.on('chat:projection',event=>{void api.projectHistory(event).catch(api.historyError);});
    const offStale=ctx.on('auth:stale',()=>api.invalidateAuth(false));
    const offRetired=ctx.on('auth:retired',()=>api.invalidateAuth(true));
    // Native view identifiers are usable only if they ARE authorized native IDs.
    const view=ctx.prototype.get('view');
    if(ctx.auth.allowed_sessions.includes(view))api.setSession(view);
    else if(ctx.auth.allowed_sessions.length===1)api.setSession(ctx.auth.allowed_sessions[0]);
    else {
      try {
        const storageKey=`ui26-drafts:v1:${JSON.stringify([ctx.auth.principal||'local',ctx.auth.profile||'default'])}`;
        const saved=JSON.parse(globalThis.sessionStorage?.getItem?.(storageKey)||'null');
        if(typeof saved?.active==='string'&&ctx.auth.allowed_sessions.includes(saved.active))api.setSession(saved.active);
      } catch {}
    }
    const composer=ctx.root?.querySelector?.('#composer');
    const handleIntakeError=action=>error=>{ctx.ui?.toast?.(error.message);ctx.emit('shell:error',{action,error});};
    function onPaste(event) {
      const itemFiles=[...(event?.clipboardData?.items||[])].filter(x=>x.kind==='file').map(x=>x.getAsFile?.()).filter(Boolean);
      const files=itemFiles.length?itemFiles:[...(event?.clipboardData?.files||[])];
      if(!files.length)return;
      event.preventDefault?.();
      void api.select(files).catch(handleIntakeError('attachments:paste'));
    }
    function onDragOver(event) {
      if(event?.dataTransfer?.types&&[...event.dataTransfer.types].includes('Files'))event.preventDefault?.();
    }
    function onDrop(event) {
      const files=[...(event?.dataTransfer?.files||[])];
      if(!files.length)return;
      event.preventDefault?.();
      void api.select(files).catch(handleIntakeError('attachments:drop'));
    }
    composer?.addEventListener?.('paste',onPaste);
    composer?.addEventListener?.('dragover',onDragOver);
    composer?.addEventListener?.('drop',onDrop);
    const onLanguage=()=>api.localize();
    doc?.addEventListener?.('mimi:language',onLanguage);
    return ()=>{
      composer?.removeEventListener?.('paste',onPaste);
      composer?.removeEventListener?.('dragover',onDragOver);
      composer?.removeEventListener?.('drop',onDrop);
      doc?.removeEventListener?.('mimi:language',onLanguage);
      offRetired?.();offStale?.();offProjection();offRenderThread?.();offView?.();off();resourceHost?.dispose?.();api.dispose();controllers.delete(ctx.runtimeKey??ctx);
    };
  },
  actions:{
    'attachment-original':(p,c)=>control(c).openOriginal(p.dataset.session,p.dataset.key),
    'attachments:history-render':(p,c)=>control(c).renderHistory(p),
    'attachments:set-session':(p,c)=>control(c).setSession(p.session_id),
    'attachments:prepare-send':(p,c)=>control(c).prepareSend(p),
    'attachments:commit-send':(p,c)=>control(c).commitSend(p.token,p.message_id),
    'attachments:release-send':(p,c)=>control(c).releaseSend(p.token,{rejected:p.rejected}),
    'pick-file':(p,c)=>choose(p,c,'#file-in'),'pick-img':(p,c)=>choose(p,c,'#img-in'),
    'attachments:file':async(p,c)=>{try{return await control(c).select(p.files??p.event?.target.files,p.session_id);}finally{if(p.element)p.element.value='';}},
    'attachments:image':async(p,c)=>{try{return await control(c).select(p.files??p.event?.target.files,p.session_id);}finally{if(p.element)p.element.value='';}},
    'unattach':(p,c)=>control(c).remove(p.dataset?.key??Number(p.dataset?.i??p.args?.[0]??p.id)),
    'attachment-retry':(p,c)=>control(c).retry(p.dataset?.key??p.id),
    'attachment-cancel':(p,c)=>control(c).cancel(control(c).find(p.dataset?.key??p.id)),
    'attachment-preview':(p,c)=>control(c).preview(p.dataset?.key??p.id),
    'quote':quoteMenu,
    'quote-one':(p,c)=>{c.prototype.call('closeMenu');const content_id=p.id??p.dataset?.id;
      const source=c.prototype.get('FEED').find(x=>x.content_id===content_id);
      if(!source)throw new Error(errors('引用来源不可用'));return control(c).quote({name:source.title,text:source.title,content_id});},
    'm-quote':(p,c)=>{const view=c.prototype.get('view'),id=p.id??p.dataset?.id;
      const source=(c.prototype.get('THREADS')[view]||[]).find(x=>String(x.message_id??x.id)===String(id));
      if(!source?.message_id)throw new Error(errors('引用缺少原生消息身份'));
      const rawText=typeof source.text==='string' && source.text.trim()
        ? source.text
        : (typeof source.content==='string' ? source.content : '');
      const labelName=rawText.replace(/\s+/g,' ').trim().slice(0,18) || String(source.message_id);
      return control(c).quote({name:labelName,text:rawText,message_id:source.message_id});},
    'attachment-link':async(p,c)=>{
      const text=p.value??globalThis.prompt(displayText('粘贴需要收取的链接','Paste a link to collect'));if(!text)return;
      const receipt=await linkCall(()=>control(c).links.create(text,p.requested_outputs||[]));
      renderLinkReceipt(c,receipt);return receipt;
    },
    'attachment-link-apply':async(p,c)=>{const receipt=await linkCall(()=>p.dataset.linkKey
      ?control(c).links.localAction('apply',p.dataset.linkKey,p.dataset.session)
      :control(c).links.apply(p.dataset.snapshot,p.dataset.hash,p.dataset.session));
      if(receipt.status==='applied'&&receipt.material_ref)control(c).attachLink(receipt);
      c.ui.toast(`${label(receipt.status||'')} ${JSON.stringify(receipt)}`.trim());return receipt;},
    'attachment-link-dismiss':async(p,c)=>{const receipt=await linkCall(()=>p.dataset.linkKey
      ?control(c).links.localAction('dismiss',p.dataset.linkKey,p.dataset.session)
      :control(c).links.dismiss(p.dataset.snapshot,p.dataset.hash,p.dataset.session));
      c.ui.toast(`${label(receipt.status||'')} ${JSON.stringify(receipt)}`.trim());return receipt;},
  },
};

export function renderLinkReceipt(ctx,receipt) {
  if(typeof receipt.session_id!=='string'||!receipt.session_id)throw new Error(errors('链接回执缺少原始会话'));
  const files=[...(receipt.files||[]),...(receipt.snapshot?.download_url?[receipt.snapshot]:[])], snapshot=receipt.snapshot?.snapshot_id||receipt.snapshot_id;
  const hash=receipt.analysis?.proposal_set_hash||receipt.proposal_set_hash;
  const links=files.map(file=>{try{return `<a href="${escape(signedPreview(file))}" target="_blank" rel="noopener noreferrer" ${file.filename?'':'data-attachment-copy="original"'}>${escape(file.filename||t('original'))}</a>`;}
    catch(error){return `<span>${escape(file.filename)}：<span data-link-error="${escape(error.message)}">${escape(diagnostic(error.message))}</span></span>`;}}).join(' · ');
  const local=receipt.delivery==='local'&&receipt.request_key;
  const controls=local?`<button data-attachment-copy="apply" data-act="attachment-link-apply" data-session="${escape(receipt.session_id)}" data-link-key="${escape(receipt.request_key)}">${t('apply')}</button><button data-attachment-copy="dismiss" data-act="attachment-link-dismiss" data-session="${escape(receipt.session_id)}" data-link-key="${escape(receipt.request_key)}">${t('dismiss')}</button>`:snapshot&&hash?`<button data-attachment-copy="apply" data-act="attachment-link-apply" data-session="${escape(receipt.session_id)}" data-snapshot="${escape(snapshot)}" data-hash="${escape(hash)}">${t('apply')}</button><button data-attachment-copy="dismiss" data-act="attachment-link-dismiss" data-session="${escape(receipt.session_id)}" data-snapshot="${escape(snapshot)}" data-hash="${escape(hash)}">${t('dismiss')}</button>`:'';
  const details=`<details><summary data-attachment-copy="receipt">${t('receipt')}</summary><div style="max-height:40vh;overflow:auto"><pre style="white-space:pre-wrap">${escape(JSON.stringify(receipt,null,2))}</pre></div></details>`;
  const content=`<p><span data-attachment-copy="session">${t('session')}</span>: ${escape(receipt.session_id)}</p><p data-link-status="${escape(receipt.status||'')}">${escape(label(receipt.status||''))}</p>${links}${local?`<p>${escape(receipt.source_url)}</p><p>${escape(receipt.preview)}</p>`:""}<p>${receipt.cards_delivered?`<span data-attachment-copy="delivered">${t('delivered')}</span>`:''}</p>${details}`;
  const body=local
    ? `<div style="width:min(560px,calc(100vw - 44px));max-height:min(65vh,600px);display:flex;flex-direction:column;overflow-wrap:anywhere"><h6 data-attachment-copy="linkTitle" style="flex-shrink:0">${t('linkTitle')}</h6><div data-link-preview-scroll style="min-height:0;overflow:auto;overscroll-behavior:contain">${content}</div><div style="flex-shrink:0">${controls}</div></div>`
    : `<div style="width:min(560px,calc(100vw - 44px));overflow-wrap:anywhere"><h6 data-attachment-copy="linkTitle">${t('linkTitle')}</h6>${content}${controls}</div>`;
  ctx.prototype.call('openMenu',ctx.root.querySelector('.comp .add'),body);
}
