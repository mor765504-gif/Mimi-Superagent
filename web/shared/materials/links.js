export function createLinks(client,session) {
  function scopedReceipt(receipt,id) {
    if(!receipt||receipt.session_id!==id)throw new Error('链接回执会话不匹配或缺失');
    return receipt;
  }
  function receiptSession(id) {
    if(typeof id!=='string'||!id)throw new Error('链接操作缺少原始会话');
    return session(id);
  }
  return {
    create: async(text,requested_outputs=[]) => {
      const session_id=session();
      return scopedReceipt(await client.link('create',{session_id,text,requested_outputs}),session_id);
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
