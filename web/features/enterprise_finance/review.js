// Provisional consumer port: list(), read({document_id, revision}),
// revise({document_id, revision, cell, text, request_key}). Responses use
// {version, outcome, payload, reason}; C-F cell fields come from I-D.
export function unwrap(result) {
  if (!result || result.version !== 'c-f/1.0' || !['success', 'denial', 'failure', 'unknown', 'conflict', 'processing'].includes(result.outcome)) throw new Error('无效的 C-F 响应');
  if (result.outcome !== 'success') throw new Error(`${result.outcome}: ${result.reason || '状态未确认'}`);
  if (result.reason !== null || result.payload == null) throw new Error('无效的 C-F 成功响应');
  return result.payload;
}
export function validCell(cell, id, revision) {
  return cell && cell.document_id === id && cell.revision === revision && typeof cell.text === 'string' && cell.verification_status === 'unverified' && ['page','table','row','column'].every(k => Number.isInteger(cell[k]) && cell[k] > 0);
}
export function createReview(api) {
  let pending = false;
  return {
    async read(document_id, revision) {
      const data = unwrap(await api.read({document_id, revision}));
      if (!data || data.document_id !== document_id || data.revision !== revision || !Array.isArray(data.cells) || !data.cells.every(c => validCell(c, document_id, revision))) throw new Error('来源或修订不匹配');
      return data;
    },
    async revise(request) {
      if (pending) throw new Error('修订正在提交');
      pending = true;
      try { return unwrap(await api.revise(request)); } finally { pending = false; }
    }
  };
}
