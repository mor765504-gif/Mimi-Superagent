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
  let currentAuth = auth;
  function freeze(value) {
    if (value && typeof value === 'object') { Object.values(value).forEach(freeze); Object.freeze(value); }
    return value;
  }
  async function boundHttp(path, options = {}) {
    const result = await http(path, options);
    const method = (options.method || 'GET').toUpperCase();
    // These actual owners change native/Core session scope. Refresh BEFORE
    // returning to their consumers (chat:session is a synchronous event).
    // Only /api/context supplies grants; returned IDs never authorize access.
    const changesScope = (method === 'POST' && /^\/api\/features\/mimi_profiles\/(bootstrap|(?:mimi|a3)\/sessions)$/.test(path)) ||
      (method === 'POST' && path === '/api/features/target_role/sessions') ||
      (method === 'POST' && ['/api/features/groups/items', '/api/features/groups/sides'].includes(path)) ||
      (['PATCH', 'DELETE'].includes(method) && /^\/api\/features\/groups\/items\/[^/?]+$/.test(path));
    if (changesScope) {
      try { currentAuth = freeze((await http('/api/context')).auth); }
      catch (error) {
        currentAuth = freeze({ authenticated: false, allowed_sessions: [], allowed_seats: [] });
        throw error;
      }
    }
    return result;
  }
  const actionOwners = new Map();
  // Both owners export a refresh action for their own real read models.
  const jointActions = { 'workshop:refresh': new Set(['workshop_hold_stop', 'workshop_redo']) };
  let pendingPanel, panelQueued = false;
  function emit(name, detail) {
    if (name !== 'shell:render-panel') return events.emit(name, detail);
    // Owner renderers can wrap each other. Decorate their FINAL synchronous
    // result without replacing function identities used by owner teardown.
    pendingPanel = detail;
    if (panelQueued) return;
    panelQueued = true;
    queueMicrotask(() => {
      panelQueued = false;
      const latest = pendingPanel; pendingPanel = undefined;
      if (!disposed && latest) events.emit(name, latest);
    });
  }
  const runtimeKey = Object.freeze({});
  let disposed = false;
  let prototype;
  const ctx = {
    root, fixture, get auth() { return currentAuth; }, http: boundHttp, ...events, emit, ui, runtimeKey,
    slots: Object.fromEntries([...root.querySelectorAll('[id]'), root].map(el => [el.id, el])),
    prototype: {
      get: name => prototype.get(name), set: (name, value) => prototype.set(name, value),
      call: (name, ...args) => prototype.call(name, ...args),
    },
    async dispatch(action, payload = {}) {
      const handler = handlers.get(resolveAction(action, payload)) || handlers.get(action);
      if (!handler) { if (prototype && actionMap[action] === 'I0') return prototype.action(action, payload); throw new FeatureUnavailable(action); }
      const result = await handler(payload, ctx);
      if (['orgmode', 'orgview', 'og-collab'].includes(action)) events.emit('org:controls', { mode: prototype.get('orgMode') });
      return result;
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
        if (handlers.has(action) && (!jointActions[action]?.has(feature.id) ||
            !jointActions[action]?.has(actionOwners.get(action)))) throw new Error(`Duplicate action: ${action}`);
      }
      const subscriptions = new Set();
      let active = true, cleanup;
      const featureCtx = Object.freeze({ ...ctx, get auth() { return currentAuth; }, on(name, fn) {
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
      const previousHandlers = new Map(entries.map(([action]) => [action, handlers.get(action)]));
      const previousOwners = new Map(entries.map(([action]) => [action, actionOwners.get(action)]));
      entries.forEach(([action, handler]) => {
        const previous = handlers.get(action);
        handlers.set(action, previous ? async payload => {
          const results = await Promise.allSettled([
            Promise.resolve().then(() => previous(payload)),
            Promise.resolve().then(() => handler(payload, featureCtx)),
          ]);
          const errors = results.filter(result => result.status === 'rejected').map(result => result.reason);
          if (errors.length) throw new AggregateError(errors, errors.map(error => error.message).join('; '));
          return results.map(result => result.value);
        } : payload => handler(payload, featureCtx));
        actionOwners.set(action, feature.id);
      });
      mounted.add(feature.id);
      try {
        const result = await feature.mount?.(featureCtx);
        if (typeof result === 'function') {
          if (active) cleanup = result;
          else result(); // dispose may have run while the async mount was pending.
        }
      } catch (error) {
        release();
        entries.forEach(([action]) => {
          if (previousHandlers.get(action)) { handlers.set(action, previousHandlers.get(action)); actionOwners.set(action, previousOwners.get(action)); }
          else { handlers.delete(action); actionOwners.delete(action); }
        }); mounted.delete(feature.id); throw error;
      }
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      pendingPanel = undefined;
      const errors = [];
      try { prototype?.dispose?.(); } catch (error) { errors.push(error); }
      for (const release of [...scopes].reverse()) {
        try { release(); } catch (error) { errors.push(error); }
      }
      handlers.clear(); actionOwners.clear(); mounted.clear();
      if (errors.length) throw new AggregateError(errors, 'Feature cleanup failed');
    },
    mounted,
  };
}
