const PREFIX = '/api/features/attachments';
export function createMaterialsClient(http) {
  const post = (name,body) => http(`${PREFIX}/${name}`,{method:'POST',body});
  const get = (name,body) => http(`${PREFIX}/${name}?${new URLSearchParams(body)}`);
  return {
    policy: session_id => get('policy',{session_id}),
    upload: body => post('upload',body),
    lookup: body => get('lookup',body),
    cancel: body => post('cancel',body),
    bind: body => post('bind',body),
    history: body => get('history',body),
    original: body => get('original',body),
    link: (operation,body) => post(`links/${operation}`,body),
  };
}
export function materialEnvelope(refs) {
  return '\n\n```mimi-materials\n'+JSON.stringify(refs)+'\n```';
}
export function assertMaterialRef(ref) {
  const keys = ['source_ref','revision','sha256','mime','original_name','blob_ref','fetched_at','locators','kind'];
  if (!ref || Object.keys(ref).sort().join()!==keys.sort().join() || !ref.source_ref ||
      !Object.keys(ref.source_ref).length || !/^[a-f0-9]{64}$/i.test(ref.sha256) ||
      typeof ref.blob_ref!=='string' || !ref.blob_ref || !ref.mime ||
      !['original','web_snapshot'].includes(ref.kind) || !Array.isArray(ref.locators) ||
      !Number.isFinite(Date.parse(ref.fetched_at))) throw new Error('无效的 MaterialRef');
  return ref;
}
export function bytesBase64(bytes) {
  let binary='';
  for(let i=0;i<bytes.length;i+=16384) binary+=String.fromCharCode(...bytes.subarray(i,i+16384));
  return btoa(binary);
}
export function originalBlob(response) {
  const ref=assertMaterialRef(response.material_ref), raw=atob(response.content_base64);
  const bytes=Uint8Array.from(raw,c=>c.charCodeAt(0));
  if(bytes.length!==response.bytes) throw new Error('原件长度不匹配');
  return {ref,bytes,blob:new Blob([bytes],{type:ref.mime})};
}
