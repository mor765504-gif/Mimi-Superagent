// The host supplies domain ports and identifiers explicitly. No endpoint is assumed.
export function mountEnterprise(ctx, id, config = {}) {
  const doc = ctx.root.ownerDocument;
  const container = doc.createElement('section');
  container.dataset.enterpriseFeature = id;
  const heading = doc.createElement('h2');
  heading.textContent = ({enterprise_finance:'企业财务', enterprise_meetings:'企业会议', browser_runtime:'浏览器运行'})[id];
  container.append(heading);
  (ctx.slots?.enterprise || ctx.root).append(container);
  const cleanups = [];
  let disposed = false;
  const unavailable = (name, error) => {
    const p = doc.createElement('p'); p.setAttribute('role', 'status');
    p.textContent = `${name}不可用${error?.message ? ': ' + error.message : ''}`;
    container.append(p);
  };
  const area = () => { const node = doc.createElement('div'); container.append(node); return node; };
  const load = config.loader || (path => import(path));
  const mode = config.mode || (ctx.fixture ? 'fixture' : 'live');
  const mount = async (name, path, fn, port, invoke) => {
    if (disposed) return;
    if (!port) { unavailable(name); return; }
    const root = area();
    try {
      const module = path === null ? {mountBrowser: config.mountBrowser} : await load(path);
      if (disposed) return;
      if (typeof module[fn] !== 'function') throw Error('挂载函数缺失');
      const result = await invoke(module[fn], root);
      const cleanup = typeof result === 'function' ? result : result?.dispose?.bind(result);
      if (disposed) cleanup?.(); else if (cleanup) cleanups.push(cleanup);
    } catch (error) {
      root.remove();
      if (!disposed) unavailable(name, error);
      else if (ctx.emit) ctx.emit('shell:error', {action:'enterprise:cleanup', error});
      else throw error;
    }
  };
  const ready = (async () => { if (id === 'enterprise_finance') {
    let selectedRevision = config.revision || null, answerController;
    const onSelection = item => { if (config.followSelection) { selectedRevision = item?.revision || null; answerController?.setRevision(selectedRevision); } config.onSelection?.(item); };
    await mount('财务资料', '../features/enterprise_finance/materials.js', 'mountMaterials', config.materials, (fn, root) => fn(root, {mode, api:config.materials, operationStore:config.operationStore, operationScope:config.operationScope, onSelection}));
    await mount('财务问答', '../features/enterprise_finance/answers.js', 'mountAnswers', config.answers && config.newKey, (fn, root) => { answerController = fn(root, config.answers, {revision:selectedRevision, newKey:config.newKey}); return answerController; });
  } else if (id === 'enterprise_meetings') {
    await mount('会议转录', '../features/enterprise_meetings/transcripts.js', 'mountTranscripts', config.transcripts && config.audio && config.version && config.transcriptId, (fn, root) => fn({root, audio:config.audio, port:config.transcripts, version:config.version, mode, transcriptId:config.transcriptId}));
    if (config.loadMeetingActions) {
      const root = area(), button = doc.createElement('button'), status = doc.createElement('p'), content = doc.createElement('div');
      button.type = 'button'; button.textContent = '加载会议纪要'; status.setAttribute('role', 'status'); root.append(button, status, content);
      let current, generation = 0;
      cleanups.push(() => { generation++; current?.dispose?.(); });
      button.addEventListener('click', async () => {
        const token = ++generation; button.disabled = true; status.textContent = '正在加载纪要…';
        try {
          const options = await config.loadMeetingActions();
          const module = await load('../features/enterprise_meetings/actions.js');
          if (disposed || token !== generation) return;
          current?.dispose?.(); content.replaceChildren();
          current = await module.mountMeetingActions(content, options);
          if (disposed || token !== generation) { current?.dispose?.(); current = null; return; }
          status.textContent = '纪要已加载';
        } catch (error) { if (!disposed && token === generation) status.textContent = `会议纪要不可用：${error.message}`; }
        finally { if (!disposed && token === generation) button.disabled = false; }
      });
    } else await mount('会议纪要', '../features/enterprise_meetings/actions.js', 'mountMeetingActions', config.actions && config.transcript && config.minutes, (fn, root) => fn(root, {transcript:config.transcript, minutes:config.minutes, port:config.actions, newId:config.newId, scope:config.scope, recoveryStore:config.recoveryStore}));
  } else if (id === 'browser_runtime') {
    if (!config.browser || typeof config.mountBrowser !== 'function') unavailable('浏览器服务');
    else await mount('浏览器服务', null, 'mountBrowser', config.browser,
      (fn, root) => fn(root, {port: config.browser, mode}));
  } })();
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    const errors = [];
    for (const cleanup of cleanups.reverse()) {
      try { cleanup(); } catch (error) { errors.push(error); }
    }
    container.remove();
    if (errors.length) throw new AggregateError(errors, 'Enterprise cleanup failed');
  };
  dispose.ready = ready;
  return dispose;
}

// Meeting action consumers take payloads, while the HTTP routes return C-M envelopes.
export function meetingPayload(result) {
  if (!result || Object.keys(result).sort().join() !== 'outcome,payload,reason,version' || result.version !== 'c-m/1.0' || !['success','denial','failure','unknown','conflict'].includes(result.outcome)) throw Error('invalid_meeting_result');
  if (result.outcome === 'success' && result.reason === null) return result.payload;
  if (result.outcome !== 'success' && result.payload === null && typeof result.reason === 'string' && result.reason.trim()) throw Object.assign(Error(result.reason), {outcome:result.outcome});
  throw Error('invalid_meeting_result');
}

export function createMeetingActionPorts(post, invoke) {
  const call = (operation, route, request) => invoke(operation, async () => meetingPayload(await post('enterprise_meetings', route, request)))();
  // The meeting adapter validates and returns flat receipts, unlike minutes.
  const receipt = (operation, route, request) => invoke(operation, async () => {
    const value = await post('enterprise_meetings', route, request);
    if (value === null && operation !== 'confirm_action') return null;
    if (!value || Object.keys(value).sort().join() !== 'idempotency_key,receipt_id,status,task_id'
        || !['created', 'unknown'].includes(value.status)
        || !['receipt_id', 'idempotency_key'].every(k => typeof value[k] === 'string' && value[k].trim() && value[k] === value[k].trim())
        || (value.status === 'created' ? typeof value.task_id !== 'string' || !value.task_id.trim() : value.task_id !== null)
        || (request.idempotency_key && request.idempotency_key !== value.idempotency_key)
        || (request.receipt_id && request.receipt_id !== value.receipt_id)) throw Error('invalid_meeting_receipt');
    return value;
  })();
  return {
    minutes: request => call('get_minutes', 'minutes', request),
    actions: {
      createTask: request => receipt('confirm_action', 'confirm', request),
      readReceipt: receipt_id => receipt('receipt', 'receipt', {receipt_id}),
      findReceiptByKey: idempotency_key => receipt('receipt_by_key', 'receipt-by-key', {idempotency_key}),
    },
  };
}

export function createMeetingActionsLoader({transcriptId, transcripts, ports, scope, openStore}) {
  return async () => {
    const transcript=meetingPayload(await transcripts.load({transcript_id:transcriptId}));
    if (!transcript || transcript.transcript_id !== transcriptId || !Number.isSafeInteger(transcript.revision) || transcript.revision < 1) throw Error('invalid_transcript');
    const data=await ports.minutes({transcript_id:transcriptId,revision:transcript.revision});
    const selected=data?.transcript;
    if (!selected || selected.transcript_id !== transcript.transcript_id || selected.revision !== transcript.revision || !Array.isArray(selected.segments) || !Array.isArray(transcript.segments) || selected.segments.length !== transcript.segments.length || selected.segments.some((s,i) => s.text !== transcript.segments[i].text || s.start_ms !== transcript.segments[i].start_ms || s.end_ms !== transcript.segments[i].end_ms) || !Array.isArray(data.sections?.actions)) throw Error('invalid_minutes');
    return {transcript:selected,minutes:data.sections.actions,port:ports.actions,recoveryStore:await openStore(),scope};
  };
}
export function enterpriseFeature(id, config) {
  return {id, mount: ctx => {
    let disposed = false;
    let current = mountEnterprise(ctx, id, config || {});
    let processing = false;
    const pending = [];
    // The existing runtime exposes events to registered features and producers.
    // A producer emits {id, config} after registration; no endpoint is implied.
    const off = ctx.on?.('enterprise:configure', detail => {
      if (disposed || detail?.id !== id || !detail.config) return;
      pending.push(detail.config);
      if (processing) return;
      processing = true;
      try {
        while (!disposed && pending.length) {
          const next = pending.shift();
          const previous = current;
          current = null;
          try { previous?.(); } catch (error) {
            if (ctx.emit) ctx.emit('shell:error', {action:'enterprise:configure', error});
            else throw error;
          }
          if (disposed) break;
          const mounted = mountEnterprise(ctx, id, next);
          if (disposed) mounted(); else current = mounted;
        }
      } finally { processing = false; }
    });
    const cleanup = () => {
      if (disposed) return;
      disposed = true;
      pending.length = 0;
      const previous = current;
      current = null;
      try { off?.(); } finally { previous?.(); }
    };
    cleanup.ready = current.ready;
    return cleanup;
  }};
}

// The existing detail panel owns the scrollable surface and its normal controls.
export function createEnterpriseSurface(ctx) {
  const body = ctx.slots['p-body'], panel = ctx.slots.panel;
  if (!body || !panel) throw Error('enterprise panel slots unavailable');
  const doc = ctx.root.ownerDocument, header = panel.querySelector('.t-head');
  if (!header || !body.parentElement) throw Error('enterprise panel layout unavailable');
  const button = doc.createElement('button');
  button.type = 'button'; button.className = 'ghost enterprise-nav'; button.textContent = '企业';
  button.setAttribute('aria-pressed', 'false');
  const surface = doc.createElement('div'); surface.className = 'enterprise-surface';
  surface.hidden = true; surface.setAttribute('aria-label', '企业服务');
  header.append(button); body.parentElement.append(surface); ctx.slots.enterprise = surface;
  const toggle = () => {
    const show = surface.hidden;
    surface.hidden = !show; body.hidden = show;
    button.setAttribute('aria-pressed', String(show));
  };
  button.addEventListener('click', toggle);
  return () => { button.removeEventListener('click', toggle); body.hidden = false; delete ctx.slots.enterprise; surface.remove(); button.remove(); };
}

// Comparison is useful only when the host publishes a fenced generation.
export function sameEnterpriseScope(a, b) {
  return Number.isSafeInteger(a?.generation) && a.generation > 0 &&
    Number.isSafeInteger(b?.generation) && b.generation > 0 &&
    ['customer_id','principal_id','session_id','generation'].every(k => a[k] === b[k]);
}

// Default host producer. All authority comes from the authenticated context and
// feature routes; a caller's explicit enterprise configuration takes precedence.
export function startEnterpriseProducer(ctx) {
  const doc = ctx.root.ownerDocument, panel = doc.createElement('section');
  panel.dataset.enterpriseProducer = '';
  const status = doc.createElement('p'); status.setAttribute('role','status');
  status.textContent = '企业服务连接中…'; panel.append(status); (ctx.slots?.enterprise || ctx.root).append(panel);
  const controller = new AbortController(), configured = new Set(), operationScope = {};
  let disposed = false, ownEvent = false, watch = null;
  const off = ctx.on('enterprise:configure', detail => { if (!ownEvent && detail?.id) configured.add(detail.id); });
  const emit = (id, config) => {
    if (disposed || configured.has(id)) return;
    ownEvent = true;
    try { ctx.emit('enterprise:configure', {id, config}); } finally { ownEvent = false; }
  };
  const post = (base, action, body) => ctx.http(`/api/features/${base}/${action}`, {method:'POST', body, signal:controller.signal});
  const releaseWatch = () => { const closing = watch; watch = null; if (closing) void ctx.http('/api/features/enterprise_access/watch/close', {method:'POST', body:closing, keepalive:true}).catch(() => {}); };
  const work = async () => {
    try {
      const access = await ctx.http('/api/features/enterprise_access/context', {signal:controller.signal});
      if (disposed) return;
      const states = ['available','unconfigured','paused','retired','failed'];
      if (access?.version !== 'enterprise-context/1' || !['session_id','customer_id','principal_id'].every(k => typeof access[k] === 'string' && access[k].trim() && access[k] === access[k].trim()) || !access.capabilities || !['finance','meetings','browser'].every(k => states.includes(access.capabilities[k]))) throw Error('企业上下文格式无效');
      const operations = access.operations;
      if (operations !== undefined && (!operations || typeof operations !== 'object' || Array.isArray(operations) || Object.entries(operations).some(([k,v]) => !k || !states.includes(v)))) throw Error('企业操作状态格式无效');
      if (access.generation !== undefined && (!Number.isSafeInteger(access.generation) || access.generation < 1)) throw Error('企业代际格式无效');
      if (access.watch_available !== undefined && typeof access.watch_available !== 'boolean') throw Error('企业观察状态格式无效');
      if (access.watch_available === true) {
        const first = await ctx.http('/api/features/enterprise_access/watch/open', {method:'POST', body:{}, signal:controller.signal});
        if (first && typeof first.watch_id === 'string' && /^[0-9a-f]{32}$/.test(first.watch_id) && typeof first.stream_epoch === 'string' && first.stream_epoch.trim()) watch = {watch_id:first.watch_id, stream_epoch:first.stream_epoch, sequence:0};
        if (disposed) { releaseWatch(); return; }
        if (!first || Object.keys(first).sort().join() !== 'context,sequence,stream_epoch,type,version,watch_id' || first.version !== 'enterprise-watch/1' || first.type !== 'snapshot' || first.sequence !== 0 || typeof first.watch_id !== 'string' || !/^[0-9a-f]{32}$/.test(first.watch_id) || typeof first.stream_epoch !== 'string' || !first.stream_epoch.trim() || first.stream_epoch.length > 128 || !sameEnterpriseScope(access, first.context)) throw Error('企业观察快照无效');
        const currentWatch = watch;
        const loop = async () => {
          try {
            while (!disposed && watch === currentWatch) {
              const frame = await ctx.http('/api/features/enterprise_access/watch/poll', {method:'POST', body:currentWatch, signal:controller.signal});
              if (disposed || watch !== currentWatch) return;
              const pending = frame && Object.keys(frame).sort().join() === 'sequence,stream_epoch,type,version' && frame.type === 'pending' && frame.sequence === 0;
              const terminal = frame && Object.keys(frame).sort().join() === 'reason,sequence,stream_epoch,type,version' && frame.type === 'invalidate' && frame.sequence === 1 && ['binding_changed','authority_changed','revoked','expired','source_eof','stopped','server_closing','overflow'].includes(frame.reason);
              if (frame?.version !== 'enterprise-watch/1' || frame.stream_epoch !== currentWatch.stream_epoch || (!pending && !terminal)) throw Error('企业观察帧无效');
              if (terminal) { releaseWatch(); ctx.emit('enterprise:scope-changed', {}); return; }
            }
          } catch (error) {
            if (!disposed && watch === currentWatch) { releaseWatch(); ctx.emit('enterprise:scope-changed', {}); }
          }
        };
        void loop();
      }
      const opState = name => operations === undefined ? 'available' : (operations[name] ?? 'unknown');
      let invalidated = false;
      const verifyScope = async () => {
        if (access.generation === undefined) return; // legacy host cannot prove generation fencing
        let fresh;
        try { fresh = await ctx.http('/api/features/enterprise_access/context', {signal:controller.signal}); }
        catch (error) { if (!disposed && !invalidated) { invalidated = true; ctx.emit('enterprise:scope-changed', {}); } throw error; }
        if (disposed || !sameEnterpriseScope(access, fresh)) {
          if (!disposed && !invalidated) { invalidated = true; ctx.emit('enterprise:scope-changed', {}); }
          throw Error('企业身份已改变');
        }
      };
      const invoke = (name, call) => async (...args) => {
        const state = opState(name);
        if (state !== 'available') throw Error(`${name}: ${state}`);
        await verifyScope();
        if (disposed) throw Error('企业身份已改变');
        const value = await call(...args);
        await verifyScope();
        if (disposed) throw Error('企业身份已改变');
        return value;
      };
      const operationNote = (label, names) => {
        if (operations === undefined) return;
        const note = doc.createElement('p'); note.setAttribute('role','status');
        note.textContent = label + '：' + names.map(([name, title]) => `${title} ${opState(name)}`).join(' · ');
        panel.append(note);
      };
      status.textContent = `企业服务：财务 ${access.capabilities.finance} · 会议 ${access.capabilities.meetings} · 浏览器 ${access.capabilities.browser}`;
      if (access.generation === undefined || access.watch_available !== true) { const note = doc.createElement('p'); note.setAttribute('role','status'); note.textContent = '当前宿主未提供可信代际观察；身份切换隔离未验证'; panel.append(note); }
      operationNote('财务操作', [['list_materials','列表'],['get_revision','读取'],['revise','修订'],['answer','问答'],['export','导出']]);
      operationNote('会议操作', [['load_transcript','加载'],['save_transcript','保存'],['get_minutes','纪要'],['confirm_action','任务确认']]);
      if (access.capabilities.finance === 'available' && !configured.has('enterprise_finance')) try {
        // Per-session namespace; tab storage is not a cross-tab lock.
        const storage = doc.defaultView.sessionStorage;
        const prefix = 'enterprise-finance:' + JSON.stringify([access.customer_id,access.principal_id,access.session_id]) + ':';
        const operationStore = {getItem:k=>storage.getItem(prefix+k),setItem:(k,v)=>storage.setItem(prefix+k,v),removeItem:k=>storage.removeItem(prefix+k)};
        let selectionGeneration = 0;
        emit('enterprise_finance', {mode:ctx.fixture?'fixture':'live', operationStore, operationScope, followSelection:true,
          onSelection: () => { selectionGeneration++; },
          materials:{list:invoke('list_materials',()=>ctx.http('/api/features/enterprise_finance/materials',{signal:controller.signal})),read:invoke('get_revision',r=>post('enterprise_finance','revision',r)),revise:invoke('revise',r=>post('enterprise_finance','revise',r))},
          answers:{ask:invoke('answer',r=>post('enterprise_finance','answer',r)),exportRevision:async r=>{
            const generation = selectionGeneration;
            const result = await invoke('export',r=>post('enterprise_finance','export',r))(r);
            if (!disposed && !controller.signal.aborted && generation === selectionGeneration && result?.outcome === 'success' && result.payload?.revision === r.revision && /^[A-Za-z0-9_-]{1,128}$/.test(result.payload?.export_id || ''))
              doc.defaultView.location.assign('/api/features/enterprise_finance/download?export_id=' + encodeURIComponent(result.payload.export_id));
            return result;
          }},newKey:()=>crypto.randomUUID()});
      } catch (error) { const p=doc.createElement('p'); p.setAttribute('role','status'); p.textContent='财务存储不可用：'+error.message; panel.append(p); }
      if (access.capabilities.meetings === 'available' && !configured.has('enterprise_meetings')) {
        const form=doc.createElement('form'), label=doc.createElement('label'), input=doc.createElement('input'), button=doc.createElement('button');
        label.textContent='转录 ID'; input.required=true; input.setAttribute('aria-label','转录 ID'); label.append(input); button.type='submit'; button.textContent='打开转录'; form.append(label,button); panel.append(form);
        let audio;
        form.addEventListener('submit', event => {
          event.preventDefault(); const transcriptId=input.value.trim(); if (!transcriptId || disposed || configured.has('enterprise_meetings')) return;
          audio?.remove(); audio=doc.createElement('audio'); audio.controls=true; panel.append(audio);
          const transcripts={load:invoke('load_transcript',r=>post('enterprise_meetings','load',r)),save:invoke('save_transcript',r=>post('enterprise_meetings','save',r))};
          const ports=createMeetingActionPorts(post, invoke);
          const loadMeetingActions=createMeetingActionsLoader({transcriptId,transcripts,ports,scope:{session:access.session_id,domain:JSON.stringify([access.customer_id,access.principal_id]),proposal:transcriptId},openStore:async()=>{
            const {createMeetingIntentStore}=await import('../features/enterprise_meetings/intent_store.js');
            return createMeetingIntentStore();
          }});
          emit('enterprise_meetings',{mode:ctx.fixture?'fixture':'live',transcriptId,audio,version:'c-m/1.0',transcripts,loadMeetingActions});
        });
      }
    } catch (error) {
      releaseWatch();
      if (!disposed) status.textContent = `企业上下文不可用：${error.message}`;
    }
  };
  void work();
  return (options = {}) => { if (disposed) return; disposed=true; releaseWatch(); if (options.abort === false) { const timer = setTimeout(() => controller.abort(), 30000); timer?.unref?.(); } else controller.abort(); off(); panel.remove(); };
}
