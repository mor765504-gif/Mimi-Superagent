// Presentation only: reconstruct the exact suffix emitted by U01's native
// adapter (json.dumps(..., ensure_ascii=False)), using U09's bound receipts.
// Never parse user text or use a marker as evidence of a material binding.
const start='\n\n```mimi-materials\n';
function nativeJSON(value) {
  if(Array.isArray(value))return '['+value.map(nativeJSON).join(', ')+']';
  if(value && typeof value==='object')return '{'+Object.entries(value).map(([k,v])=>JSON.stringify(k)+': '+nativeJSON(v)).join(', ')+'}';
  return JSON.stringify(value);
}
export function materialPrefix(content,receipt,session_id,message_id) {
  if(typeof content!=='string'||receipt?.session_id!==session_id||String(receipt?.message_id)!==String(message_id)||
      !Array.isArray(receipt.attachments)||!receipt.attachments.length)return content;
  if(receipt.attachments.some(a=>a.status!=='bound'||a.session_id!==session_id||String(a.message_id)!==String(message_id)||!a.material_ref))return content;
  // History order is Core's request-key order, not necessarily send order.
  // Match only whole canonical serialized refs, then compare the entire suffix.
  const tail=content.slice(content.lastIndexOf(start));
  const refs=receipt.attachments.map(a=>nativeJSON(a.material_ref));
  refs.sort((a,b)=>tail.indexOf(a)-tail.indexOf(b));
  const suffix=start+'['+refs.join(', ')+']\n```';
  return content.endsWith(suffix)?content.slice(0,-suffix.length):content;
}

export function createMaterialPresentation(ctx) {
  const generations=new WeakMap();
  return function present({node,text,message,content,session_id,current}) {
    const generation={};generations.set(node,generation);
    const message_id=String(message.message_id),key=message.presentation_key;
    const valid=()=>generations.get(node)===generation&&!message.ui?.record&&current()&&node.isConnected&&text.isConnected&&
      text.parentElement===node&&text.textContent===content&&node.querySelector('[data-chat-text]')===text&&
      node.dataset.sessionId===session_id&&node.dataset.messageId===message_id&&node.dataset.presentationKey===key;
    if(message.ui?.record||message.role!=='user'||message.native_identity!=='verified'||message.message_id==null||
        message.session_id!==session_id||typeof content!=='string'||!content.endsWith('\n```')||!content.includes(start))return;
    // Called after chat:projection so U09's own phase invalidation runs first.
    // The public port shares the same canonical-key request with that subscriber.
    return ctx.dispatch('attachments:history-render',{session_id,message_id,element:node}).then(receipt=>{
      if(valid())text.textContent=materialPrefix(content,receipt,session_id,message_id);
    }).catch(async error=>{
      if(!valid()||error.code==='FEATURE_UNAVAILABLE')return;
      try {
        // Share U09's error deduplication with its projection subscriber too.
        const {getAttachments}=await import('../attachments/feature.js');
        if(valid())getAttachments(ctx).historyError(error);
      } catch {
        if(valid()){ctx.ui.toast(error.message);ctx.emit('chat:error',{error});}
      }
    });
  };
}
