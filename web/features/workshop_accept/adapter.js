export const PREFIX = '/api/features/workshop_accept';
export const readAcceptance = (ctx, taskId, attemptId) => ctx.http(`${PREFIX}/current?task_id=${encodeURIComponent(taskId)}${attemptId ? `&attempt_id=${encodeURIComponent(attemptId)}` : ''}`);
export const dispatchAcceptance = (ctx, body) => ctx.http(`${PREFIX}/dispatch`, {method:'POST', body});
export function requestFrom(view, key) {
  return Object.fromEntries(['task_id','attempt_id','expected_revision','base_sha','candidate_sha','acceptance_refs']
    .map(k => [k,view[k]]).concat([['request_key',key]]));
}
