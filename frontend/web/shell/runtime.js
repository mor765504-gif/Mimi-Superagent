import { navigationOwners } from './action-map.js';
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

export function createRuntime({ http, auth, fixture = false, root, ui, entries = [], hostFeatures = [], genuiFlags = {}, onAuthRetired = () => {} }) {
  const handlers = new Map(), mounted = new Set(), scopes = new Set(), scopeStats = new Map(), events = createEvents();
  let currentAuth = auth, authEpoch = 0, retired = false;
  const initialSubject = {principal:auth?.principal, profile:auth?.profile};
  const stale = () => Object.assign(new Error('身份已改变，请重新打开工作区'), {code:'AUTH_RETIRED'});
  function checkEpoch(epoch){if(retired || disposed || epoch!==authEpoch)throw stale();}
  function retireAuth(reason){
    if(retired)return;retired=true;authEpoch++;
    currentAuth=freeze({authenticated:false,allowed_sessions:[],allowed_seats:[]});
    try{events.emit('auth:retired',{reason});}finally{try{api.dispose();}finally{root.replaceChildren?.();onAuthRetired(reason);}}
  }
  function markStale(){if(!currentAuth?.authenticated)return;currentAuth=freeze({authenticated:false,allowed_sessions:[],allowed_seats:[]});events.emit('auth:stale',{});}
  async function refreshAuth(){
    const epoch=authEpoch;checkEpoch(epoch);
    let context;
    try{context=await http('/api/context');}
    catch(error){checkEpoch(epoch);if(error.status===401)retireAuth('unauthenticated');else markStale();throw error;}
    checkEpoch(epoch);
    return applyAuth(context.auth);
  }
  function applyAuth(next){
    checkEpoch(authEpoch);
    if(!next?.authenticated){retireAuth('unauthenticated');throw stale();}
    if((initialSubject.principal!==undefined || initialSubject.profile!==undefined) && (next.principal!==initialSubject.principal || next.profile!==initialSubject.profile)){retireAuth('subject_changed');throw stale();}
    const wasStale=!currentAuth?.authenticated; currentAuth=freeze(next);if(wasStale)events.emit('auth:restored',{});return currentAuth;
  }
  const pendingDispatch = new Map();
  const descriptors = new Map(), flights = new Map(), releases = new Map(), activeViews = new Set();
  for (const entry of entries) for (const id of [entry.id, ...(entry.aliases || [])]) descriptors.set(id, entry);
  const entryOwners = new Map();
  for (const entry of entries) for (const action of entry.actions || []) {
    const owners = entryOwners.get(action) || []; owners.push(entry.id); entryOwners.set(action, owners);
  }
  function owners(action, payload) { return [...new Set([...(entryOwners.get(resolveAction(action,payload)) || []), ...navigationOwners(action,payload)])].filter(id=>descriptors.has(id)); }
  function capture(payload = {}, action) {
    const result={...payload,dataset:{...payload.dataset},files:payload.files?[...payload.files]:undefined};
    const doc=root.ownerDocument;
    if(action==='save-goal'){result.title??=doc?.querySelector('#g-name')?.value;result.first_step??=doc?.querySelector('#g-step')?.value;}
    if(['create-group','create-side'].includes(action))result.name??=doc?.querySelector('#mf-name')?.value;
    if(['rename-group','rename-side','groups:rename'].includes(action))result.name??=doc?.querySelector('#groups-name')?.value;
    if(!result.shellTarget && payload.element?.cloneNode){
      result.shellTarget=payload.element.cloneNode(true);
      const rect=payload.element.getBoundingClientRect?.();if(rect)result.shellTarget.getBoundingClientRect=()=>rect;
    }
    return result;
  }
  function claim(action,payload){
    payload=capture(payload,action);
    const loading=owners(action,payload).some(id=>!mounted.has(id)||flights.has(id));
    if(!loading)return ctx.dispatch(action,payload);
    const key=JSON.stringify([action,payload.id,payload.value,payload.dataset]);
    if(pendingDispatch.has(key))return pendingDispatch.get(key);
    const promise=ctx.dispatch(action,payload);pendingDispatch.set(key,promise);
    void promise.finally(()=>{if(pendingDispatch.get(key)===promise)pendingDispatch.delete(key);}).catch(()=>{});return promise;
  }
  async function ensure(id) {
    if(disposed) throw Error('Runtime disposed');
    const entry=descriptors.get(id); if(!entry || !entry.load) throw new FeatureUnavailable(id);
    id=entry.id;
    if(flights.has(id)) return flights.get(id);
    if(mounted.has(id)) return;
    const flight=(async()=>{for(const dep of entry.dependencies || [])await ensure(dep);const module=await entry.load();if(disposed)throw Error('Runtime disposed');await api.mount(module.default,id);})();
    flights.set(id,flight);try {await flight;} finally {if(flights.get(id)===flight)flights.delete(id);}
  }
  async function activate(id) {const canonical=descriptors.get(id)?.id;if(!canonical)throw new FeatureUnavailable(id);activeViews.add(canonical);try{await ensure(id);if(!activeViews.has(canonical))unmount(canonical);}catch(error){activeViews.delete(canonical);throw error;}}
  function unmount(id, force=false) {
    const entry=descriptors.get(id);id=entry?.id || id;
    if(!force && entry && entry.lifetime!=='view')return {released:false,retained:entry.lifetime,reason:entry.retention};
    activeViews.delete(id);releases.get(id)?.();return {released:!mounted.has(id) && !flights.has(id),pending:flights.has(id)};
  }
  function deactivate(id) {return unmount(id);}

  function freeze(value) {
    if (value && typeof value === 'object') { Object.values(value).forEach(freeze); Object.freeze(value); }
    return value;
  }
  async function boundHttp(path, options = {}) {
    const cleanup=['/api/features/enterprise_access/watch/close','/api/features/enterprise_finance/viewer/close'].includes(path);
    const settlement=path==='/api/features/enterprise_access/watch/open' && options.settleAfterRetirement===true;
    const epoch=authEpoch;if(!cleanup)checkEpoch(epoch);
    const method = (options.method || 'GET').toUpperCase();
    if(!cleanup && !settlement && path!=='/api/context' && method!=='GET' && method!=='HEAD' && !currentAuth?.authenticated) throw Object.assign(new Error('身份状态需要重新确认'),{code:'AUTH_STALE'});
    let result;
    try{result=await http(path,options);}catch(error){if(error.status===401){if(path==='/api/context')retireAuth('unauthenticated');else if(!retired)await refreshAuth();}else if(path==='/api/context')markStale();throw error;}
    if(!cleanup && !settlement)checkEpoch(epoch);
    if(path==='/api/context')applyAuth(result.auth);
    // These actual owners change native/Core session scope. Refresh BEFORE
    // returning to their consumers (chat:session is a synchronous event).
    // Only /api/context supplies grants; returned IDs never authorize access.
    const changesScope = (method === 'POST' && /^\/api\/features\/mimi_profiles\/(bootstrap|(?:mimi|a3)\/sessions)$/.test(path)) ||
      (method === 'POST' && path === '/api/features/target_role/sessions') ||
      (method === 'POST' && ['/api/features/groups/items', '/api/features/groups/sides'].includes(path)) ||
      (['PATCH', 'DELETE'].includes(method) && /^\/api\/features\/groups\/items\/[^/?]+$/.test(path));
    if (changesScope) {
      await refreshAuth();
    }
    return result;
  }
  const actionOwners = new Map(), actionBuckets = new Map();
  // Both owners export a refresh action for their own real read models.
  const jointActions = { 'workshop:refresh': new Set(['workshop_hold_stop', 'workshop_redo']) };
  let pendingPanel, panelQueued = false;
  function emit(name, detail) {
    if(retired)return;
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
    root, fixture, genuiFlags:Object.freeze({incremental_rendering:genuiFlags.incremental_rendering===true,local_streaming_interaction:genuiFlags.local_streaming_interaction===true,motion:genuiFlags.motion===true}), hostFeatures:Object.freeze([...hostFeatures]), get auth() { return currentAuth; }, http: boundHttp, ...events, emit, ui, runtimeKey,
    slots: Object.fromEntries([...root.querySelectorAll('[id]'), root].map(el => [el.id, el])),
    prototype: {
      get: name => prototype?.get?.(name), set: (name, value) => prototype?.set?.(name, value),
      call: (name, ...args) => prototype?.call?.(name, ...args),
      wrap: (name, factory) => wrappers.add('shell', name, factory),
    },
    async dispatch(action, payload = {}) {
      if(disposed)throw new FeatureUnavailable(action);
      const epoch=authEpoch;checkEpoch(epoch);
      payload=capture(payload,action);
      await Promise.all(owners(action,payload).map(ensure));
      checkEpoch(epoch);
      const handler = handlers.get(resolveAction(action, payload)) || handlers.get(action);
      if (!handler) { if (prototype && actionMap[action] === 'I0') return prototype.action(action, {...payload,event:undefined,element:payload.shellTarget}); throw new FeatureUnavailable(action); }
      const result = await handler(payload, ctx);
      if (['orgmode', 'orgview', 'og-collab'].includes(action)) events.emit('org:controls', { mode: prototype.get('orgMode') });
      return result;
    },
    async route(action, payload = {}) {
      const epoch=authEpoch;checkEpoch(epoch);
      payload=capture(payload,action);
      const lazy=owners(action,payload);
      if(lazy.length || handlers.has(resolveAction(action,payload)) || handlers.has(action)) {
        // I0 navigation with no handler returns to the frozen shell after ensure.
        if(lazy.length && !entryOwners.has(resolveAction(action,payload))){try{await Promise.all(lazy.map(ensure));checkEpoch(epoch);}catch(error){report(error,action);return true;}return false;}
        try {await claim(action,payload);}catch(error){report(error,action);}return true;
      }
      if(actionMap[action]==='I0')return false;
      report(new FeatureUnavailable(action),action);return true;
    },
    routeSync(action,payload = {}) {
      payload=capture(payload,action);
      // Claim synchronously, including known I0 lazy navigation. Never run fixture fallback.
      void claim(action,payload).catch(error=>report(error,action));return true;
    },
  };
  function report(error, action) {
    ui.toast(error.message); events.emit('shell:error', { action, error });
    console.error(`[UI26 ${action}]`, error.code || 'ACTION_FAILED', error.message);
  }
  const wrappers = createWrapperRegistry(() => prototype);
  const api = {
    ensure, activate, deactivate, unmount,
    resolve:id=>descriptors.get(id),
    refreshAuth, retireAuth,
    inspect: () => ({authEpoch,retired,mounted:[...mounted],pending:[...flights.keys()],active:[...activeViews],subscriptions:Object.fromEntries([...scopeStats].map(([id,set])=>[id,set.size])),retained:[...mounted].filter(id=>descriptors.get(id)?.lifetime!=='view')}),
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
      const rawWrites = [];
      const subscriptions = new Set();
      scopeStats.set(feature.id,subscriptions);
      let active = true, cleanup;
      const featureCtx = Object.freeze({ ...ctx, get auth() { return currentAuth; }, prototype:Object.freeze({...ctx.prototype, set:(name,value)=>{if(typeof value==='function')rawWrites.push({name,before:prototype.get(name),after:value});return prototype.set(name,value);}, wrap:(name,factory)=>wrappers.add(feature.id,name,factory)}), on(name, fn) {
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
        try { cleanup?.(); } finally {
          wrappers.release(feature.id);
          for(const [action] of entries) {const bucket=actionBuckets.get(action);bucket?.delete(feature.id);if(!bucket?.size){actionBuckets.delete(action);handlers.delete(action);actionOwners.delete(action);} }
          mounted.delete(feature.id);releases.delete(feature.id);scopeStats.delete(feature.id);
        }
      };
      scopes.add(release);
      entries.forEach(([action, handler]) => {
        let bucket=actionBuckets.get(action);if(!bucket){bucket=new Map();actionBuckets.set(action,bucket);}
        bucket.set(feature.id,payload=>{if(!active)throw new FeatureUnavailable(action);return handler(payload,featureCtx);});
        handlers.set(action,async payload=>{const current=[...(actionBuckets.get(action)?.values() || [])];const results=await Promise.allSettled(current.map(fn=>Promise.resolve().then(()=>fn(payload))));const errors=results.filter(x=>x.status==='rejected').map(x=>x.reason);if(errors.length)throw errors.length===1?errors[0]:new AggregateError(errors,errors.map(x=>x.message).join('; '));return results.length===1?results[0].value:results.map(x=>x.value);});
        actionOwners.set(action,feature.id);
      });
      releases.set(feature.id,release);
      mounted.add(feature.id);
      try {
        const result = await feature.mount?.(featureCtx);
        if (typeof result === 'function') {
          if (active) cleanup = result;
          else result(); // dispose may have run while the async mount was pending.
        }
      } catch (error) {
        release();
        for(const write of rawWrites.reverse())if(prototype.get(write.name)===write.after)prototype.set(write.name,write.before);
        throw error;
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
      handlers.clear(); actionOwners.clear(); actionBuckets.clear(); mounted.clear();
      if (errors.length) throw new AggregateError(errors, 'Feature cleanup failed');
    },
    mounted,
  };
  return api;
}

// Converted wrappers call the current predecessor, so removing A beneath B cannot
// leave B closing over a released A. Legacy prototype.set owners remain session retained.
export function createWrapperRegistry(getPrototype) {
 const ports=new Map();
 function publish(name,port){let fn=port.base;for(const layer of port.layers){const next=fn;fn=(...args)=>layer.factory(next)(...args);}getPrototype().set(name,fn);}
 function release(owner){for(const [name,port] of ports){port.layers=port.layers.filter(x=>x.owner!==owner);publish(name,port);if(!port.layers.length)ports.delete(name);}}
 return {add(owner,name,factory){let port=ports.get(name);if(!port){port={base:getPrototype().get(name),layers:[]};ports.set(name,port);}const layer={owner,factory};port.layers.push(layer);publish(name,port);return ()=>{port.layers=port.layers.filter(x=>x!==layer);publish(name,port);if(!port.layers.length)ports.delete(name);};},release};
}
