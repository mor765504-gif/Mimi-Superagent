// The host supplies domain ports and identifiers explicitly. No endpoint is assumed.
export function mountEnterprise(ctx, id, config = {}) {
  const doc = ctx.root.ownerDocument;
  const container = doc.createElement('section');
  container.dataset.enterpriseFeature = id;
  const heading = doc.createElement('h2');
  heading.textContent = ({enterprise_finance:'企业财务', enterprise_meetings:'企业会议', browser_runtime:'浏览器运行'})[id];
  container.append(heading);
  ctx.root.append(container);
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
    await mount('财务资料', '../features/enterprise_finance/materials.js', 'mountMaterials', config.materials, (fn, root) => fn(root, {mode, api:config.materials}));
    await mount('财务问答', '../features/enterprise_finance/answers.js', 'mountAnswers', config.answers && config.revision && config.newKey, (fn, root) => fn(root, config.answers, {revision:config.revision, newKey:config.newKey}));
  } else if (id === 'enterprise_meetings') {
    await mount('会议转录', '../features/enterprise_meetings/transcripts.js', 'mountTranscripts', config.transcripts && config.audio && config.version && config.transcriptId, (fn, root) => fn({root, audio:config.audio, port:config.transcripts, version:config.version, mode, transcriptId:config.transcriptId}));
    await mount('会议纪要', '../features/enterprise_meetings/actions.js', 'mountMeetingActions', config.actions && config.transcript && config.minutes, (fn, root) => fn(root, {transcript:config.transcript, minutes:config.minutes, port:config.actions, newId:config.newId}));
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
