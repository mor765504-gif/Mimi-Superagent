export function createLinks(client,session) {
  return {
    create: (text,requested_outputs=[]) => client.link('create',{session_id:session(),text,requested_outputs}),
    apply: (snapshot_id,proposal_set_hash,proposal_ids=null) => client.link('apply',{
      session_id:session(),snapshot_id,proposal_set_hash,proposal_ids}),
    dismiss: (snapshot_id,proposal_set_hash) => client.link('dismiss',{
      session_id:session(),snapshot_id,proposal_set_hash}),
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
