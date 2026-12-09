export function createLinks(client,session) {
  function scopedReceipt(receipt,id) {
    if(!receipt||receipt.session_id!==id)throw new Error('链接回执会话不匹配或缺失');
    return receipt;
  }
  function receiptSession(id) {
    if(typeof id!=='string'||!id)throw new Error('链接操作缺少原始会话');
    return session(id);
  }
  const pending=new Map();
  function requestKey(id,text) {
    const slot='mimi-link:'+JSON.stringify([id,text]);
    let key=pending.get(slot);
    try { key=key||globalThis.localStorage?.getItem(slot); } catch {}
    if(!key) { key=crypto.randomUUID(); pending.set(slot,key); try {globalThis.localStorage?.setItem(slot,key);} catch {} }
    try {
      const index='mimi-link-index:'+id;
      const keys=JSON.parse(globalThis.localStorage?.getItem(index)||'[]');
      if(Array.isArray(keys)&&!keys.includes(key))globalThis.localStorage?.setItem(index,JSON.stringify([...keys,key]));
    } catch {}
    return key;
  }
  return {
    restore: async(id) => {
      id=receiptSession(id);
      let keys=[];try {keys=JSON.parse(globalThis.localStorage?.getItem('mimi-link-index:'+id)||'[]');} catch {}
      if(!Array.isArray(keys))return [];
      const receipts=await Promise.allSettled(keys.filter(k=>typeof k==='string').map(request_key=>
        client.link('lookup',{session_id:id,request_key}).then(value=>scopedReceipt(value,id))));
      return receipts.filter(x=>x.status==='fulfilled').map(x=>x.value);
    },
    localAction: async(operation,request_key,id) => {
      id=receiptSession(id);
      return scopedReceipt(await client.link(operation,{session_id:id,request_key}),id);
    },
    create: async(text,requested_outputs=[]) => {
      const session_id=session();
      return scopedReceipt(await client.link('create',{session_id,request_key:requestKey(session_id,text),text,requested_outputs}),session_id);
    },
    apply: async(snapshot_id,proposal_set_hash,session_id,proposal_ids=null) => {
      session_id=receiptSession(session_id);
      return scopedReceipt(await client.link('apply',{
        session_id,snapshot_id,proposal_set_hash,proposal_ids}),session_id);
    },
    dismiss: async(snapshot_id,proposal_set_hash,session_id) => {
      session_id=receiptSession(session_id);
      return scopedReceipt(await client.link('dismiss',{
        session_id,snapshot_id,proposal_set_hash}),session_id);
    },
  };
}
// Signed source URLs are provided by the existing LinkHost. This does not fetch
// again, extend signatures, or mistake original success for derived processing.
export function signedPreview(file,now=Date.now()) {
  const raw=file.download_url||file.url||file.download_link;
  const url=new URL(raw,globalThis.location?.origin||'http://localhost');
  if(!['http:','https:'].includes(url.protocol)) throw new Error('预览地址无效');
  const expiry=file.download_expires_at??file.expires_at??file.expires??file.exp??url.searchParams.get('exp');
  const parsed=typeof expiry==='number'||/^\d+$/.test(String(expiry)) ? Number(expiry)*1000 : Date.parse(expiry);
  if(!Number.isFinite(parsed)||parsed<=now) throw new Error('签名预览已过期或缺少有效期');
  return url.href;
}
