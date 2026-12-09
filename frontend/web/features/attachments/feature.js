import {language, translator} from '../../shared/i18n.js';
const displayText=(zh,en)=>language()==='en'?en:zh;
import {createMaterialsClient, assertMaterialRef as validateMaterial, bytesBase64, materialEnvelope, originalBlob as decodeOriginal} from '../../shared/materials/client.js';
import {createLinks,signedPreview} from '../../shared/materials/links.js';

function localError(error){if(knownErrors.has(error.message))error.message=errors(error.message);return error;}
function assertMaterialRef(value){try{return validateMaterial(value);}catch(error){throw localError(error);}}
function originalBlob(value){try{return decodeOriginal(value);}catch(error){throw localError(error);}}

const controllers=new WeakMap();
const t=translator({selected:['已选择','Selected'],uploading:['上传中','Uploading'],registered:['待发送','Ready to send'],failed:['失败','Failed'],unknown:['回执待恢复','Receipt needs recovery'],cancelling:['取消中','Cancelling'],cancel_failed:['取消失败','Cancellation failed'],cancelled:['已取消','Cancelled'],sending:['发送中','Sending'],binding_unknown:['绑定待恢复','Binding needs recovery'],bound:['已发送','Sent'],retryCancel:['重试取消','Retry cancellation'],retry:['重试','Retry'],preview:['预览','Preview'],remove:['移除','Remove'],quote:['引用到对话','Quote in conversation'],link:['收取链接','Collect link'],original:['原件','Original'],apply:['采纳','Apply'],dismiss:['忽略','Dismiss'],linkTitle:['链接收取','Collect link'],delivered:['下载卡片已投递','Download cards delivered'],receipt:['查看回执','View receipt'],session:['绑定会话','Bound session'],ok:['成功','Successful'],refused:['未采纳','Refused'],proposed:['待处理','Pending'],ready:['就绪','Ready'],pending:['待处理','Pending'],completed:['已完成','Completed'],unavailable:['不可用','Unavailable'],rejected:['已拒绝','Rejected'],
 type:['文件类型不受支持','File type not supported'],size:['文件大小不符合要求','File size is not allowed'],binding:['材料会话绑定不匹配','Material session binding mismatch'],registration:['材料登记失败','Material registration failed']});
const errorCopy={"请先连接获授权的真实会话": ["请先连接获授权的真实会话", "Connect an authorized session first"], "附件不存在": ["附件不存在", "Attachment not found"], "发送结果尚未确认，请先恢复消息绑定": ["发送结果尚未确认，请先恢复消息绑定", "Send outcome is unconfirmed; recover the message binding first"], "已发送材料保留在原消息": ["已发送材料保留在原消息", "Sent material remains in its original message"], "取消回执无效": ["取消回执无效", "Invalid cancellation receipt"], "附件状态不允许重试": ["附件状态不允许重试", "This attachment state cannot be retried"], "附件尚未登记，或上次发送结果待恢复": ["附件尚未登记，或上次发送结果待恢复", "Attachment is not registered or the previous send needs recovery"], "发送凭据不存在": ["发送凭据不存在", "Send token not found"], "消息附件绑定回执不完整": ["消息附件绑定回执不完整", "Message attachment binding receipt is incomplete"], "未知发送结果需查回原生消息，不能重发": ["未知发送结果需查回原生消息，不能重发", "Check the native message for the unknown send outcome before retrying"], "引用缺少真实来源身份": ["引用缺少真实来源身份", "Quote is missing its source identity"], "原件引用不匹配": ["原件引用不匹配", "Original material reference does not match"], "原件校验失败": ["原件校验失败", "Original material verification failed"], "历史附件绑定不匹配": ["历史附件绑定不匹配", "History attachment binding mismatch"], "历史材料尚未绑定": ["历史材料尚未绑定", "History material is not bound"], "附件尚未挂载": ["附件尚未挂载", "Attachments are not mounted"], "引用来源不可用": ["引用来源不可用", "Quote source is unavailable"], "引用缺少原生消息身份": ["引用缺少原生消息身份", "Quote is missing the native message identity"], "链接回执缺少原始会话": ["链接回执缺少原始会话", "Link receipt is missing its original session"]};
const errors=translator(errorCopy);
const labels={selected:1,uploading:1,registered:1,failed:1,unknown:1,cancelling:1,cancel_failed:1,cancelled:1,sending:1,binding_unknown:1,bound:1,ok:1,refused:1,proposed:1,ready:1,pending:1,completed:1,unavailable:1,rejected:1};
const label=value=>labels[value]?t(value):value;
const diagnostics={material_type_rejected:'type',material_size_limit:'size',material_binding_mismatch:'binding',material_registration_failed:'registration'};
const knownErrors=new Set(['无效的 MaterialRef','原件长度不匹配','链接回执会话不匹配或缺失','链接操作缺少原始会话','预览地址无效','签名预览已过期或缺少有效期']);
const diagnostic=value=>{if(diagnostics[value])return `${t(diagnostics[value])} (${value})`;const key=Object.keys(errorCopy).find(k=>errorCopy[k].includes(value));return key?errors(key):value;};
async function linkCall(operation) { try{return await operation();}catch(error){if(knownErrors.has(error.message))error.message=errors(error.message);throw error;} }
const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

export function createAttachmentController(ctx,{client=createMaterialsClient(ctx.http),url=globalThis.URL}={}) {
  const drafts=new Map(), tokens=new Map(), originalURLs=new Set();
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
  function session(explicit) {
    const id=explicit??active;
    if(!ctx.auth.authenticated||typeof id!=='string'||!ctx.auth.allowed_sessions.includes(id))
      throw new Error(errors('请先连接获授权的真实会话'));
    return id;
  }
  function list(id=active) {return drafts.get(id)||[];}
  function revoke(item) {if(item.preview){url.revokeObjectURL(item.preview);item.preview=null;}}
  function render() {
    const items=list().filter(x=>x.status!=='cancelled'&&x.status!=='bound');
    const projected=items.map(item=>({...item,name:item.quote?item.name:
      `${item.file.name} · ${label(item.status)}${item.error?'：'+diagnostic(item.error):''}`}));
    ctx.prototype.set('attached',projected);
    ctx.prototype.call('renderAttach');
    const attach=ctx.root.querySelector('#attach');
    if(attach) [...attach.querySelectorAll('.chip')].forEach((chip,i)=>{
      const item=items[i];
      if(!item||item.quote)return;
      chip.dataset.attachmentState=item.status;
      chip.setAttribute('title',item.error?diagnostic(item.error):label(item.status));
      if(['failed','unknown','cancel_failed'].includes(item.status)) {
        const button=attach.ownerDocument.createElement('button');
        button.type='button';button.dataset.act=item.status==='cancel_failed'?'attachment-cancel':'attachment-retry';
        button.dataset.key=item.request_key;button.textContent=t(item.status==='cancel_failed'?'retryCancel':'retry');chip.append(button);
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
    const projected=items.map(item=>({...item,name:item.quote?item.name:`${item.file.name} · ${label(item.status)}${item.error?'：'+diagnostic(item.error):''}`}));
    ctx.prototype.set('attached',projected);
    const attach=ctx.root.querySelector('#attach');
    for (const [i,chip] of [...(attach?.querySelectorAll('.chip')||[])].entries()) {
      const item=items[i];if(!item)continue;
      if(!item.quote) { const text=[...chip.childNodes].find(n=>n.nodeType===3);if(text)text.data=projected[i].name;chip.setAttribute('title',item.error?diagnostic(item.error):label(item.status)); }
      const remove=chip.querySelector('[data-act="unattach"]');if(remove)remove.setAttribute('aria-label',`${t('remove')} ${projected[i].name}`);
      const retry=chip.querySelector('[data-act="attachment-retry"], [data-act="attachment-cancel"]');if(retry)retry.textContent=t(item.status==='cancel_failed'?'retryCancel':'retry');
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
    const item=list(id).find(x=>x.request_key===key);
    if(!item)throw new Error(errors('附件不存在'));
    return item;
  }
  async function upload(item) {
    item.status='uploading';item.error=null;render();
    try {
      const policy=await client.policy(item.session_id);
      if(!policy.allowed_mimes.includes(item.file.type)) throw new Error('material_type_rejected');
      if(!item.file.size||item.file.size>policy.max_bytes) throw new Error('material_size_limit');
      const body={session_id:item.session_id,request_key:item.request_key,original_name:item.file.name,
        declared_mime:item.file.type,content_base64:bytesBase64(new Uint8Array(await item.file.arrayBuffer()))};
      let receipt;
      try { receipt=await client.upload(body); }
      catch(error) {
        // Query the same Core request key; never infer success from local bytes.
        try {receipt=await client.lookup({session_id:item.session_id,request_key:item.request_key});}
        catch {item.status='unknown';throw error;}
      }
      if(receipt.session_id!==item.session_id||receipt.request_key!==item.request_key) throw new Error('material_binding_mismatch');
      item.receipt=receipt;
      if(receipt.status==='cancelled'){item.status='cancelled';revoke(item);return receipt;}
      if(receipt.status!=='registered') throw new Error(receipt.error||'material_registration_failed');
      item.material_ref=assertMaterialRef(receipt.material_ref);item.status='registered';return receipt;
    } catch(error) {
      if(item.status!=='unknown')item.status='failed';
      item.error=error.message;return null;
    } finally {render();}
  }
  async function select(files,session_id) {
    const id=session(session_id);
    if(active===null)active=id;
    if(!drafts.has(id))drafts.set(id,[]);
    const selected=[...files].map(file=>{
      const item={session_id:id,request_key:crypto.randomUUID(),file,status:'selected',error:null};
      if(file.type.startsWith('image/'))item.preview=url.createObjectURL(file);
      list(id).push(item);return item;
    });
    render();
    await Promise.all(selected.map(item=>(item.inflight=upload(item))));
    return selected;
  }
  async function cancel(item) {
    if(['sending','binding_unknown'].includes(item.status))throw new Error(errors('发送结果尚未确认，请先恢复消息绑定'));
    if(item.status==='bound')throw new Error(errors('已发送材料保留在原消息'));
    if(item.quote){item.status='cancelled';render();return;}
    const pending=item.inflight;
    item.status='cancelling';render();
    if(pending)await pending;
    item.status='cancelling';render();
    try {
      let result;
      if(!item.receipt&&item.status!=='registered') {
        try {result=await client.lookup({session_id:item.session_id,request_key:item.request_key});}
        catch(error) {if(error.status!==404)throw error;}
      }
      if(item.receipt||result) result=await client.cancel({session_id:item.session_id,request_key:item.request_key});
      if(result&&result.status!=='cancelled')throw new Error(result.error||errors('取消回执无效'));
      item.status='cancelled';item.error=null;revoke(item);render();return result;
    } catch(error){item.status='cancel_failed';item.error=error.message;render();throw error;}
  }
  async function retry(key) {const item=find(key);if(['sending','binding_unknown','bound','cancelling'].includes(item.status))throw new Error(errors('附件状态不允许重试'));return item.inflight=upload(item);}
  function prepareSend({session_id}={}) {
    const id=session(session_id), items=list(id).filter(x=>!['cancelled','bound'].includes(x.status));
    if(items.some(x=>x.status!=='registered'))throw new Error(errors('附件尚未登记，或上次发送结果待恢复'));
    const files=items.filter(x=>!x.quote), refs=files.map(x=>assertMaterialRef(x.material_ref));
    const token=crypto.randomUUID();tokens.set(token,{id,items,files});
    items.forEach(x=>x.status='sending');render();
    return Object.freeze({token,session_id:id,attachments:files.map(x=>({request_key:x.request_key,material_ref:x.material_ref})),
      quotes:items.filter(x=>x.quote).map(x=>({text:x.quote,content_id:x.content_id??null,message_id:x.message_id??null})),
      text_suffix:refs.length?materialEnvelope(refs):''});
  }
  async function commitSend(token,message_id) {
    const state=tokens.get(token);if(!state)throw new Error(errors('发送凭据不存在'));
    try {
      const receipt=state.files.length?await client.bind({session_id:state.id,
        request_keys:state.files.map(x=>x.request_key),message_id}):{session_id:state.id,message_id,attachments:[]};
      if(receipt.session_id!==state.id||String(receipt.message_id)!==String(message_id)||
          state.files.some(x=>!receipt.attachments.some(a=>a.request_key===x.request_key&&a.status==='bound')))
        throw new Error(errors('消息附件绑定回执不完整'));
      state.items.forEach(x=>{x.status='bound';x.message_id=String(message_id);revoke(x);});
      tokens.delete(token);render();
      // A projection can precede Core's binding commit. Never retain that
      // initial empty history after our actual successful commit.
      historyRequests.delete(historyKey(state.id,message_id));
      if(projection?.session_id===state.id)void projectHistory(projection).catch(historyError);
      return receipt;
    } catch(error){state.items.forEach(x=>{x.status='binding_unknown';x.error=error.message;});render();throw error;}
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
    list(id).push({name,quote:text,content_id,message_id,session_id:id,status:'registered'});render();get('input')?.focus();
  }
  async function preview(item) {
    const result=originalBlob(await client.original({session_id:item.session_id,request_key:item.request_key}));
    if(item.material_ref&&result.ref.sha256!==item.material_ref.sha256)throw new Error(errors('原件引用不匹配'));
    const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',result.bytes)),x=>x.toString(16).padStart(2,'0')).join('');
    if(digest!==result.ref.sha256)throw new Error(errors('原件校验失败'));
    const objectURL=url.createObjectURL(result.blob);originalURLs.add(objectURL);
    // HTML is delivered as a download to avoid running original source markup.
    if(result.ref.mime.startsWith('image/')) {
      // The shell positions the menu synchronously. Reserve decoded dimensions
      // before opening it so a late image load cannot grow below the viewport.
      const image=ctx.root.ownerDocument.createElement('img');image.src=objectURL;
      await image.decode();
      ctx.prototype.call('openMenu',ctx.root.querySelector('.comp .add'),
        `<h6>${escape(result.ref.original_name)}</h6><img src="${escape(objectURL)}" alt="${escape(result.ref.original_name)}" width="${image.naturalWidth}" height="${image.naturalHeight}" style="max-width:80vw;max-height:60vh;object-fit:contain">`);
      return result.ref;
    }
    const anchor=ctx.root.ownerDocument.createElement('a');anchor.href=objectURL;
    anchor.download=result.ref.original_name||'original';anchor.rel='noopener';anchor.click();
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
  async function projectHistory(event) {
    if(disposed||event.session_id!==active)return;
    const epoch=historyEpoch;
    // Streaming deltas reuse history. Only a terminal phase transition, own
    // commit, or a session change refreshes a canonical message's receipt.
    if(projection?.status!==event.status&&['completed','failed','cancelled','rejected'].includes(event.status)) {
      for(const message of event.messages)historyRequests.delete(historyKey(event.session_id,message.message_id));
    }
    projection=event;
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
    if(!list(id).some(item=>item.request_key===key))list(id).push({session_id:id,request_key:key,
      file:{name:receipt.filename||ref.original_name||'link'},status:'registered',material_ref:ref,receipt:{status:'registered'}});
    render();return ref;
  }
  return {attachLink,client,setSession,select,retry,cancel,find,render,localize,quote,prepareSend,commitSend,releaseSend,renderHistory,projectHistory,historyError,
    openOriginal:(session_id,request_key)=>preview({session_id:session(session_id),request_key}),
    remove: index=>cancel(list().filter(x=>!['cancelled','bound'].includes(x.status))[index]),
    preview: key=>preview(find(key)),history:(session_id,message_id)=>client.history({session_id:session(session_id),message_id}),
    original:(session_id,request_key)=>client.original({session_id:session(session_id),request_key}),
    links,items:()=>list(),
    dispose(){disposed=true;historyEpoch++;linkEpoch++;projection=null;historyRequests.clear();historyErrors.clear();
      for(const values of drafts.values())values.forEach(revoke);originalURLs.forEach(x=>url.revokeObjectURL(x));},
  };
}

export function getAttachments(ctx) {const value=controllers.get(ctx.runtimeKey??ctx);if(!value)throw new Error(errors('附件尚未挂载'));return value;}
const control=getAttachments;
function choose(payload,ctx,id){ctx.prototype.call('closeMenu');const input=ctx.root.querySelector(id);input.click();}
function quoteMenu(payload,ctx){
  const rows=ctx.prototype.get('FEED').filter(x=>x.content_id);
  ctx.prototype.call('openMenu',payload.element||ctx.root.querySelector('.comp .add'),`<h6 data-attachment-copy="quote">${t('quote')}</h6>`+rows.map(x=>
    `<button role="menuitem" data-act="quote-one" data-id="${escape(x.content_id)}">${escape(x.title)}</button>`).join('')+
    `<button role="menuitem" data-act="attachment-link" data-attachment-copy="link">${t('link')}</button>`);
}
export default {
  id:'attachments',
  mount(ctx){
    const api=createAttachmentController(ctx);controllers.set(ctx.runtimeKey??ctx,api);
    const off=ctx.on('chat:session',event=>api.setSession(event.session_id));
    const offProjection=ctx.on('chat:projection',event=>{void api.projectHistory(event).catch(api.historyError);});
    // Native view identifiers are usable only if they ARE authorized native IDs.
    const view=ctx.prototype.get('view');
    if(ctx.auth.allowed_sessions.includes(view))api.setSession(view);
    else if(ctx.auth.allowed_sessions.length===1)api.setSession(ctx.auth.allowed_sessions[0]);
    const doc=ctx.root.ownerDocument,onLanguage=()=>api.localize();
    doc?.addEventListener?.('mimi:language',onLanguage);
    return ()=>{doc?.removeEventListener?.('mimi:language',onLanguage);offProjection();off();api.dispose();controllers.delete(ctx.runtimeKey??ctx);};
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
    'unattach':(p,c)=>control(c).remove(Number(p.dataset?.i??p.args?.[0]??p.id)),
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
      return control(c).quote({name:source.text.slice(0,18),text:source.text,message_id:source.message_id});},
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
