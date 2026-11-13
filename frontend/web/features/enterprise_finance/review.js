const uiError = key => Object.assign(new Error(key), {financeCopyKey:key});
// Provisional ports: list/read/revise and openSource. A revise success must
// echo the request identity and coordinates, with applied and resulting revision.
export function unwrap(result) {
  if (!result || result.version !== 'c-f/1.0' || !['success', 'denial', 'failure', 'unknown', 'conflict', 'processing'].includes(result.outcome)) throw uiError('无效的 C-F 响应');
  if (result.outcome !== 'success') throw Object.assign(new Error(`${result.outcome}: ${result.reason || '状态未确认'}`),{financeOutcome:result.outcome,financeDetail:result.reason || ''});
  if (result.reason !== null || result.payload == null) throw uiError('无效的 C-F 成功响应');
  return result.payload;
}
export function validCell(cell, id, revision) {
  return cell && cell.document_id === id && cell.revision === revision && typeof cell.text === 'string' && cell.verification_status === 'unverified' && ['page','table','row','column'].every(k => Number.isInteger(cell[k]) && cell[k] > 0);
}
export function validateReceipt(result, request) {
  const receipt = unwrap(result);
  const coords = ['page', 'table', 'row', 'column'];
  if (!receipt || receipt.request_key !== request.request_key || receipt.document_id !== request.document_id || receipt.base_revision !== request.revision || !receipt.cell || !coords.every(k => receipt.cell[k] === request.cell[k]) || typeof receipt.applied !== 'boolean') throw uiError('修订回执身份不匹配');
  if (receipt.applied && (typeof receipt.revision !== 'string' || !receipt.revision.trim() || receipt.revision === request.revision)) throw uiError('修订回执版本无效');
  if (!receipt.applied && receipt.revision !== request.revision) throw uiError('未应用回执版本无效');
  return receipt;
}
export function createReview(api) {
  return {
    async read(document_id, revision) {
      const data = unwrap(await api.read({document_id, revision}));
      if (!data || data.document_id !== document_id || data.revision !== revision || !Array.isArray(data.cells) || !data.cells.every(c => validCell(c, document_id, revision))) throw uiError('来源或修订不匹配');
      return data;
    },
    async revise(request) { return validateReceipt(await api.revise(request), request); },
    async openSource(cell) {
      if (typeof api.openSource !== 'function') throw uiError('原文查看器尚未接入');
      const {document_id, revision, page, table, row, column} = cell;
      const locator = {document_id, revision, page, table, row, column};
      const result = unwrap(await api.openSource(locator));
      if (!result || Object.keys(locator).some(k => result[k] !== locator[k])) throw uiError('原文定位回执不匹配');
      return result;
    }
  };
}

// Recovery success is a narrow, identity-bound C-F envelope.
export function validateRecovery(result, request) {
  if (!request || !['document_id','revision','request_key'].every(k=>typeof request[k]==='string' && request[k] && request[k]===request[k].trim() && Array.from(request[k]).length<=256)) throw uiError('修订恢复请求无效');
  if (result && Object.keys(result).sort().join() === 'outcome,payload,reason,version' && result.version === 'c-f/1.0' && ['denial','failure','unknown','conflict','processing'].includes(result.outcome) && result.payload === null) unwrap(result);
  if (!result || Object.keys(result).sort().join() !== 'outcome,payload,reason,version' || result.version !== 'c-f/1.0' || result.outcome !== 'success' || result.reason !== null) throw uiError('修订恢复响应无效');
  const p=result.payload;
  if (!p || Object.keys(p).sort().join() !== 'attempt,document_id,evidence_digest,request_key,revision,state' || !['document_id','revision','request_key'].every(k=>p[k]===request[k]) || p.attempt!==1 || !((p.state==='UNKNOWN' && p.evidence_digest===null)||(p.state==='COMPLETE' && typeof p.evidence_digest==='string' && /^[0-9a-f]{64}$/.test(p.evidence_digest)))) throw uiError('修订恢复身份或状态无效');
  return p;
}
