import { actionMap } from './action-map.js';
import { createEvents } from '../shared/ui/events.js';

export function resolveAction(action, payload = {}) {
  const value = payload.dataset?.v ?? payload.value;
  if (action === 'task' && ['redo', 'collect', 'accept', 'deliver', 'nudge'].includes(value)) return `task:${value}`;
  if (action === 'wredo') return 'task:redo';
  if (action === 'wcollect') return 'task:collect';
  return action;
}

export class FeatureUnavailable extends Error {
  constructor(action) { super('对应服务尚未连接，请稍后重试'); this.code = 'FEATURE_UNAVAILABLE'; this.action = action; }
}

export function createRuntime({ http, auth, fixture = false, root, ui }) {
  const handlers = new Map(), mounted = new Set(), scopes = new Set(), events = createEvents();
  const runtimeKey = Object.freeze({});
  let disposed = false;
  let prototype;
  const ctx = {
    root, fixture, auth, http, ...events, ui, runtimeKey,
    slots: Object.fromEntries([...root.querySelectorAll('[id]'), root].map(el => [el.id, el])),
    prototype: {
      get: name => prototype.get(name), set: (name, value) => prototype.set(name, value),
      call: (name, ...args) => prototype.call(name, ...args),
    },
    async dispatch(action, payload = {}) {
      const handler = handlers.get(resolveAction(action, payload)) || handlers.get(action);
      if (!handler) { if (prototype && actionMap[action] === 'I0') return prototype.action(action, payload); throw new FeatureUnavailable(action); }
      return handler(payload, ctx);
    },
    // Original local shell controls continue unless a feature claims the action.
    async route(action, payload) {
      if (handlers.has(resolveAction(action, payload)) || handlers.has(action)) {
        try { await ctx.dispatch(action, payload); }
        catch (error) { report(error, action); }
        return true;
      }
      if (actionMap[action] === 'I0' || (fixture && Object.hasOwn(actionMap, action))) return false;
      report(new FeatureUnavailable(action), action); return true;
    },
    routeSync(action, payload) {
      if (!handlers.has(resolveAction(action, payload)) && !handlers.has(action) && fixture && Object.hasOwn(actionMap, action)) return false;
      void ctx.dispatch(action, payload).catch(error => report(error, action));
      return true;
    },
  };
  function report(error, action) {
    ui.toast(error.message); events.emit('shell:error', { action, error });
    console.error(`[UI26 ${action}]`, error.code || 'ACTION_FAILED', error.message);
  }
  return {
    ctx: Object.freeze(ctx),
    attachPrototype(value) { prototype = value; },
    async mount(feature, expectedId) {
      if (disposed) throw new Error('Runtime disposed');
      if (!feature || feature.id !== expectedId || typeof feature.id !== 'string') throw new Error(`Feature ID mismatch: ${expectedId}`);
      if (mounted.has(feature.id)) throw new Error(`Duplicate feature ID: ${feature.id}`);
      const entries = Object.entries(feature.actions || {});
      for (const [action, handler] of entries) {
        if (typeof handler !== 'function') throw new Error(`Invalid action handler: ${action}`);
        if (handlers.has(action)) throw new Error(`Duplicate action: ${action}`);
      }
      const subscriptions = new Set();
      let active = true, cleanup;
      const featureCtx = Object.freeze({ ...ctx, on(name, fn) {
        if (!active) return () => {};
        // A unique wrapper keeps identical callbacks owned by separate mounts.
        const unsubscribe = events.on(name, detail => fn(detail));
        const off = () => { unsubscribe(); subscriptions.delete(off); };
        subscriptions.add(off); return off;
      } });
      const release = () => {
        if (!active) return;
        active = false;
        for (const off of subscriptions) off();
        scopes.delete(release);
        cleanup?.();
      };
      scopes.add(release);
      entries.forEach(([action, handler]) => handlers.set(action, payload => handler(payload, featureCtx)));
      mounted.add(feature.id);
      try {
        const result = await feature.mount?.(featureCtx);
        if (typeof result === 'function') {
          if (active) cleanup = result;
          else result(); // dispose may have run while the async mount was pending.
        }
      } catch (error) {
        release();
        entries.forEach(([action]) => handlers.delete(action)); mounted.delete(feature.id); throw error;
      }
    },
    dispose() {
      disposed = true;
      const errors = [];
      for (const release of [...scopes].reverse()) {
        try { release(); } catch (error) { errors.push(error); }
      }
      handlers.clear(); mounted.clear();
      if (errors.length) throw new AggregateError(errors, 'Feature cleanup failed');
    },
    mounted,
  };
}
