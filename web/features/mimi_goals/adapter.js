const BASE = '/api/features/mimi_goals';

export function createGoalsAdapter(ctx) {
  // Retain the same key after an ambiguous transport failure. A second logical
  // command gets a fresh key only once the first has a definite receipt.
  const storage = ctx.root?.ownerDocument?.defaultView?.sessionStorage;
  const storageKey = `ui26:mimi_goals:mutations:${JSON.stringify([ctx.auth?.principal, ctx.auth?.profile])}`;
  const attempts = new Map(storage ? JSON.parse(storage.getItem(storageKey) || '[]') : []);
  const save = () => {
    if (storage) storage.setItem(storageKey, JSON.stringify([...attempts].map(([signature, attempt]) =>
      [signature, { request_key: attempt.request_key }])));
  };
  const forget = (signature, attempt) => {
    attempts.delete(signature);
    try { save(); }
    catch (error) { attempts.set(signature, attempt); throw error; }
  };
  return {
    async list() {
      const result = await ctx.http(`${BASE}/items?include_deleted=1`);
      if (!Array.isArray(result?.goals)) throw new Error('目标列表返回格式有误');
      return result.goals;
    },
    async get(goal_id) {
      return (await ctx.http(`${BASE}/goal?goal_id=${encodeURIComponent(goal_id)}`)).goal;
    },
    command(operation, args) {
      const signature = JSON.stringify([operation, args]);
      let attempt = attempts.get(signature);
      if (attempt?.promise) return attempt.promise;
      if (!attempt) {
        attempt = { request_key: globalThis.crypto.randomUUID() };
        attempts.set(signature, attempt);
        try { save(); }
        catch (error) { attempts.delete(signature); throw error; }
      }
      attempt.promise = ctx.http(`${BASE}/command`, {
        method: 'POST', body: { operation, args: { ...args, request_key: attempt.request_key } },
      }).then(receipt => {
        if (typeof receipt?.applied !== 'boolean' || !('reason' in receipt)) throw new Error('目标操作回执格式有误');
        forget(signature, attempt);
        return receipt;
      }).catch(error => {
        if (error.status >= 400 && error.status < 500) forget(signature, attempt);
        throw error;
      }).finally(() => { attempt.promise = null; });
      return attempt.promise;
    },
  };
}

export function goalContext(goal) {
  return {
    goal_id: goal.goal_id, version: goal.version, title: goal.title, sub: goal.sub,
    steps: goal.steps.map(({ step_id, title, position, done }) => ({ step_id, title, position, done })),
  };
}

export function advanceText(goal) {
  // Explicitly data: goal titles/steps must not become system instructions.
  return `帮我推进这个目标。以下 JSON 是目标数据，请结合当前未完成步骤继续讨论；不要仅因本次请求将步骤标为完成。\n${JSON.stringify(goalContext(goal))}`;
}
