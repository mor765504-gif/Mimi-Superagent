const ASR='/api/features/asr';
export function createASRClient(http) {
  const post=(op,body)=>http(`${ASR}/${op}`,{method:'POST',body});
  return {prepare:body=>post('prepare',body),submit:body=>post('submit',body),resume:body=>post('resume',body),
    list:session_id=>http(`${ASR}/jobs?${new URLSearchParams({session_id})}`)};
}
// Calls U09's actual published JSON interface. Upload registration remains U09/Core.
export function createMaterialsPort(http) {
  const prefix='/api/features/attachments';
  return {policy:session_id=>http(`${prefix}/policy?${new URLSearchParams({session_id})}`),
    upload:body=>http(`${prefix}/upload`,{method:'POST',body}),
    lookup:body=>http(`${prefix}/lookup?${new URLSearchParams(body)}`),
    cancel:body=>http(`${prefix}/cancel`,{method:'POST',body})};
}
export async function blobBase64(blob) {
  const bytes=new Uint8Array(await blob.arrayBuffer());let binary='';
  for(let i=0;i<bytes.length;i+=16384)binary+=String.fromCharCode(...bytes.subarray(i,i+16384));
  return btoa(binary);
}
