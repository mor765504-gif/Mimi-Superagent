// Tab-local recovery hints only. U09/Core remain authoritative for bytes/jobs.
// Never store audio, object URLs, transcripts, grants or provider responses here.
export const sameBinding=(a,b)=>canonical(a)===canonical(b);
function canonical(value) {
  if(Array.isArray(value))return '['+value.map(canonical).join(',')+']';
  if(value&&typeof value==='object')return '{'+Object.keys(value).sort().map(k=>JSON.stringify(k)+':'+canonical(value[k])).join(',')+'}';
  return JSON.stringify(value);
}
export function browserRecoveryStorage(){try{return globalThis.sessionStorage;}catch{return undefined;}}
export function createRecoveryBindings(auth,storage) {
  const key='mimi:asr:pending:v1:'+JSON.stringify([auth.principal,auth.profile]);
  const fields=['session_id','request_key','upload_request_key','draft_id','draft_revision','options','material_ref'];
  function load() {
    const raw=storage?.getItem(key);if(!raw)return [];
    const rows=JSON.parse(raw);
    if(!Array.isArray(rows)||rows.some(row=>!row||
      ['session_id','request_key','upload_request_key','draft_id'].some(f=>typeof row[f]!=='string'||!row[f])||
      !Number.isInteger(row.draft_revision)||row.draft_revision<0||!row.options||typeof row.options!=='object'||Array.isArray(row.options)||
      Object.keys(row).some(f=>!fields.includes(f))))throw Error('asr_recovery_binding_invalid');
    return rows;
  }
  function save(row) {
    if(!storage)throw Error('asr_recovery_storage_unavailable');
    const rows=load().filter(r=>r.session_id!==row.session_id||r.request_key!==row.request_key);
    rows.push(Object.fromEntries(fields.filter(f=>row[f]!==undefined).map(f=>[f,row[f]])));
    storage.setItem(key,JSON.stringify(rows));
  }
  function remove(row) {
    if(!storage)return;
    const rows=load().filter(r=>r.session_id!==row.session_id||r.request_key!==row.request_key);
    if(rows.length)storage.setItem(key,JSON.stringify(rows));else storage.removeItem(key);
  }
  return {load,save,remove};
}
