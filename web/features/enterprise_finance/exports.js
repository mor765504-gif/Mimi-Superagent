// Provisional fixture port: exportRevision({revision, idempotencyKey}).
// A success payload is {revision, export_id}; non-success uses the C-F envelope.
export async function exportRevision(port, revision, idempotencyKey) {
  if (!revision || !idempotencyKey) throw new Error('Revision and idempotency key required');
  const result = await port.exportRevision({revision, idempotencyKey});
  if (!result || result.outcome !== 'success') return result;
  if (result.payload?.revision !== revision || !result.payload?.export_id) throw new Error('Export response does not match revision');
  return result;
}
