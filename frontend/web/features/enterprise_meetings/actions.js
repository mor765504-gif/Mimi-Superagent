import {sourcedMinutes} from './minutes.js';
import {language} from '../../shared/i18n.js';
const errorCopy={"Invalid transcript or minutes":["转录或纪要无效","Invalid transcript or minutes"],"Invalid segment":["转录片段无效","Invalid segment"],"Minutes require valid sources":["纪要需要有效来源","Minutes require valid sources"],"Fixture port required":["需要会议服务接口","Fixture port required"],"Stable session, domain and proposal scope required":["需要稳定的会话、领域和提案范围","Stable session, domain and proposal scope required"],"Atomic recovery storage required":["需要原子回执恢复存储","Atomic recovery storage required"],"Invalid recovery record; reconcile before proceeding":["恢复记录无效，请先核对","Invalid recovery record; reconcile before proceeding"],"Recovery record changed; reconcile before proceeding":["恢复记录已改变，请先核对","Recovery record changed; reconcile before proceeding"],"Verify the receipt before starting another task":["请先核实回执，再创建另一任务","Verify the receipt before starting another task"],"Select a minute, assignee and valid deadline":["请选择纪要、负责人及有效截止日期","Select a minute, assignee and valid deadline"],"Resolve the existing confirmation first":["请先处理现有确认","Resolve the existing confirmation first"],"Invalid confirmation key":["确认键无效","Invalid confirmation key"],"Confirmation already in progress":["确认正在进行","Confirmation already in progress"],"Prepare a task before confirmation":["请先复核任务","Prepare a task before confirmation"],"Invalid receipt":["回执无效","Invalid receipt"],"Result unknown; reconcile using the original confirmation key":["结果未知，请使用原确认键核对","Result unknown; reconcile using the original confirmation key"],"Receipt lookup by key unavailable":["按键查询回执不可用","Receipt lookup by key unavailable"],"Receipt not found":["未找到回执","Receipt not found"],"Receipt readback mismatch":["回执回读不匹配","Receipt readback mismatch"],"Result unknown; check the receipt and retry reconciliation":["结果未知，请查询回执并重新核对","Result unknown; check the receipt and retry reconciliation"],"Current profile required":["需要当前身份配置","Current profile required"],"Meeting confirmation unavailable":["当前不可确认会议任务","Meeting confirmation unavailable"],"Meeting view closed":["会议视图已关闭","Meeting view closed"],"No saved confirmation; receipt recovery only":["没有已保存的确认记录；此入口仅查询回执","No saved confirmation; receipt recovery only"]};
const known=(key,options)=>Object.assign(new Error(key,options),{meetingCopyKey:key});

// Host contract: scope identifies the same overlapping proposal across transcript
// revisions and controllers. recoveryStore.getItem(key) returns string or null;
// Both methods may return values synchronously or promises.
// compareAndSet(key, expected, replacement) atomically compares exact strings
// (null means absent), writes replacement (null deletes), and returns a boolean.
// It must be durable and shared by every controller for this scope until resolved.
// The host must generate a unique idempotency key for every new intent.
// Port: createTask(request), readReceipt(id), optionally findReceiptByKey(key).
export function createMeetingActions({transcript, minutes, port, scope, newId = () => crypto.randomUUID(), recoveryStore: storage, recoveryOnly=false, preferKeyReceipt=false, canConfirm=true}) {
  const sourced = recoveryOnly ? [] : sourcedMinutes(transcript, minutes);
  if (!port || typeof port.createTask !== 'function' || typeof port.readReceipt !== 'function') throw known("Fixture port required");
  if (!scope || !['session', 'domain', 'proposal'].every(k => typeof scope[k] === 'string' && scope[k].trim())) throw known("Stable session, domain and proposal scope required");
  if (!storage || typeof storage.getItem !== 'function' || typeof storage.compareAndSet !== 'function') throw known("Atomic recovery storage required");
  const legacyKey = `meeting-action:v2:${JSON.stringify([scope.session, scope.domain, scope.proposal])}`;
  if(Object.hasOwn(scope,'profile') && (typeof scope.profile!=='string'||!scope.profile.trim()||scope.profile!==scope.profile.trim()))throw known("Current profile required");
  const storageKey = scope.profile ? `meeting-action:v3:${JSON.stringify([scope.session,scope.domain,scope.profile,scope.proposal])}` : legacyKey;
  let disposed=false;
  let draft = null, draftBase = null, pending = false, receipt = null;
  const validDate = d => typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d + 'T00:00:00Z')) && new Date(d + 'T00:00:00Z').toISOString().slice(0, 10) === d;
  const map = (value, fn) => value && typeof value.then === 'function' ? Promise.resolve(value).then(fn) : fn(value);
  const read = () => map(storage.getItem(storageKey), raw => {
    if (raw === null) return {raw, state: null};
    let state;
    try { state = JSON.parse(raw); } catch { throw known("Invalid recovery record; reconcile before proceeding"); }
    if (state?.resolved === true && typeof state.idempotency_key === 'string' && state.idempotency_key && typeof state.receipt_id === 'string' && state.receipt_id) return {raw, state: null};
    const d = state?.draft, m = d?.minute;
    if (!d || typeof d.idempotency_key !== 'string' || !d.idempotency_key.trim() || typeof d.assignee !== 'string' || !d.assignee.trim() || !validDate(d.deadline) || !m || typeof m.text !== 'string' || !m.text.trim() || !Array.isArray(m.sources) || !m.sources.length || m.sources.some(s => !s || typeof s.transcript_id !== 'string' || !s.transcript_id.trim() || !Number.isInteger(s.revision) || s.revision < 1 || typeof s.text !== 'string' || !s.text.trim() || !Number.isInteger(s.start_ms) || !Number.isInteger(s.end_ms) || s.start_ms < 0 || s.end_ms < s.start_ms) || (state.receipt_id !== null && (typeof state.receipt_id !== 'string' || !state.receipt_id))) throw known("Invalid recovery record; reconcile before proceeding");
    return {raw, state};
  });
  const update = (expected, state) => {
    const next = state === null ? null : JSON.stringify(state);
    return map(storage.compareAndSet(storageKey, expected, next), success => {
      if (success !== true) throw known("Recovery record changed; reconcile before proceeding");
      return next;
    });
  };
  const stillCurrent = (raw) => map(read(), current => { if (current.raw !== raw) throw known("Recovery record changed; reconcile before proceeding"); });
  return {
    get minutes() { return structuredClone(sourced); },
    dispose(){disposed=true;storage.close?.();},
    legacyRecovery(){return scope.profile ? map(storage.getItem(legacyKey),raw=>raw!==null) : false;},
    recovery() { return map(read(), snapshot => structuredClone(snapshot.state)); },
    startAnother() {
      if(disposed || recoveryOnly || !canConfirm)throw known("Meeting confirmation unavailable");
      if (pending || !receipt) throw known("Verify the receipt before starting another task");
      const finish = snapshot => {
        const {raw, state} = snapshot;
        if (!state || state.draft.idempotency_key !== receipt.idempotency_key || state.receipt_id !== receipt.receipt_id) throw known("Recovery record changed; reconcile before proceeding");
        return map(update(raw, {resolved: true, idempotency_key: receipt.idempotency_key, receipt_id: receipt.receipt_id}), () => {
          receipt = null; draft = null; draftBase = null;
        });
      };
      return map(read(), finish);
    },
    prepare({minuteIndex, assignee, deadline}) {
      if(disposed || recoveryOnly || !canConfirm)throw known("Meeting confirmation unavailable");
      if (!Number.isInteger(minuteIndex) || !sourced[minuteIndex] || typeof assignee !== 'string' || !assignee.trim() || !validDate(deadline)) throw known("Select a minute, assignee and valid deadline");
      return map(read(), snapshot => {
        if (pending || receipt || snapshot.state) throw known("Resolve the existing confirmation first");
        const key = newId();
        if (typeof key !== 'string' || !key.trim()) throw known("Invalid confirmation key");
        draftBase = snapshot.raw;
        draft = {idempotency_key: key, minute: structuredClone(sourced[minuteIndex]), assignee: assignee.trim(), deadline};
        return structuredClone(draft);
      });
    },
    async confirm() {
      if(disposed)throw known("Meeting view closed");
      if (pending) throw known("Confirmation already in progress");
      const release=storage.retain?.() || (()=>{});
      pending = true;
      try {
        if (receipt) { const current = (await read()).state; if (!current || current.draft.idempotency_key !== receipt.idempotency_key || current.receipt_id !== receipt.receipt_id) throw known("Recovery record changed; reconcile before proceeding"); return structuredClone(receipt); }
        const readResult = read();
        let {raw, state} = readResult && typeof readResult.then === 'function' ? await readResult : readResult;
        if (state && draft && JSON.stringify(state.draft) !== JSON.stringify(draft)) throw known("Recovery record changed; reconcile before proceeding");
        if(recoveryOnly && !state)throw known("No saved confirmation; receipt recovery only");
        if (!state && !draft) throw known("Prepare a task before confirmation");
        if (!state) {
          state = {draft: structuredClone(draft), receipt_id: null};
          const saved = update(draftBase, state);
          raw = saved && typeof saved.then === 'function' ? await saved : saved;
          draft = null; draftBase = null;
          try {
            const result = await port.createTask(structuredClone(state.draft));
            if (!result || typeof result.receipt_id !== 'string' || !result.receipt_id) throw known("Invalid receipt");
            const next = {...state, receipt_id: result.receipt_id};
            raw = await update(raw, next); state = next;
          } catch (cause) { throw known("Result unknown; reconcile using the original confirmation key", {cause}); }
        }
        try {
          if (!state.receipt_id) {
            if (typeof port.findReceiptByKey !== 'function') throw known("Receipt lookup by key unavailable");
            const found = await port.findReceiptByKey(state.draft.idempotency_key);
            if (!found || typeof found.receipt_id !== 'string' || !found.receipt_id) throw known("Receipt not found");
            const next = {...state, receipt_id: found.receipt_id};
            raw = await update(raw, next); state = next;
          }
          const readback = await (preferKeyReceipt ? port.findReceiptByKey(state.draft.idempotency_key) : port.readReceipt(state.receipt_id));
          if (!readback || readback.receipt_id !== state.receipt_id || readback.idempotency_key !== state.draft.idempotency_key || readback.status !== 'created') throw known("Receipt readback mismatch");
          await stillCurrent(raw);
          receipt = structuredClone(readback);
          return structuredClone(receipt);
        } catch (cause) { throw known("Result unknown; check the receipt and retry reconciliation", {cause}); }
      } finally { pending = false;release(); }
    }
  };
}

export function mountMeetingActions(root, options) {
  let actions;try{actions=createMeetingActions(options);}catch(error){const pair=errorCopy[error.meetingCopyKey];if(pair)throw new Error(language(root.ownerDocument)==='en'?pair[1]:pair[0]);throw error;}
  let disposed=false;
  const listenerCleanups=[];
  const on=(el,name,fn)=>{el.addEventListener(name,fn);listenerCleanups.push(()=>el.removeEventListener?.(name,fn));};
  const doc = root.ownerDocument;
  const t=(zh,enText)=>language(doc)==='en'?enText:zh;
  const title = doc.createElement('h2'); title.textContent = t('会议纪要与回执','Meeting minutes and receipts'); root.append(title);
  const select = doc.createElement('select');
  actions.minutes.forEach((minute, index) => { const option = doc.createElement('option'); option.value = String(index); option.textContent = minute.text; select.append(option); const p = doc.createElement('p'); p.textContent = `${minute.text} — ${minute.sources.map(s => `${s.transcript_id} r${s.revision} ${s.start_ms}–${s.end_ms}ms: ${s.text}`).join('; ')}`; root.append(p); });
  const assignee = doc.createElement('input'); assignee.placeholder = t('负责人','Assignee'); assignee.setAttribute('aria-label', 'Assignee');
  const deadline = doc.createElement('input'); deadline.type = 'date'; deadline.setAttribute('aria-label', 'Deadline');
  const prepare = doc.createElement('button'); prepare.textContent = t('复核任务','Review task');
  const confirm = doc.createElement('button'); confirm.textContent = t('确认创建任务','Confirm task'); confirm.disabled = true;
  const another = doc.createElement('button'); another.textContent = t('创建另一任务','Create another task'); another.disabled = true;
  const status = doc.createElement('p'); status.setAttribute('role', 'status');
  let receiptMode=false, statusRender=()=>'';
  const setStatus=fn=>{statusRender=fn;status.textContent=fn();};
  const setError=e=>{const key=e?.meetingCopyKey;setStatus(()=>key && errorCopy[key] ? t(...errorCopy[key]) : t('错误详情（原文）：','Error detail (original): ')+(e?.message||String(e)));};
  const onLanguage=()=>{title.textContent=t('会议纪要与回执','Meeting minutes and receipts');assignee.placeholder=t('负责人','Assignee');assignee.setAttribute('aria-label',t('负责人','Assignee'));deadline.setAttribute('aria-label',t('截止日期','Deadline'));prepare.textContent=t('复核任务','Review task');confirm.textContent=receiptMode?t('查询回执','Check receipt'):t('确认创建任务','Confirm task');another.textContent=t('创建另一任务','Create another task');status.textContent=statusRender();};
  onLanguage();doc.addEventListener?.('mimi:language',onLanguage);
  const lock = () => { prepare.disabled = true; select.disabled = true; assignee.disabled = true; deadline.disabled = true; };
  const invalidate = () => { confirm.disabled = true; setStatus(()=>t('确认前请重新复核。','Review changes before confirming.')); };
  for (const element of [select, assignee, deadline]) on(element,'change', invalidate);
  on(assignee,'input', invalidate); on(deadline,'input', invalidate);
  on(prepare,'click', async () => { lock(); try { const d = await actions.prepare({minuteIndex: Number(select.value), assignee: assignee.value, deadline: deadline.value}); if(disposed)return;setStatus(()=>t('复核：','Review: ')+`${d.minute.text}, ${d.assignee}, ${d.deadline}`); confirm.disabled = false; } catch (e) { if(disposed)return;setError(e); confirm.disabled = true; } finally { if(!disposed){prepare.disabled = false; select.disabled = false; assignee.disabled = false; deadline.disabled = false;} } });
  on(confirm,'click', async () => { confirm.disabled = true; lock();setStatus(()=>receiptMode?t('正在核对回执…','Checking receipt…'):t('正在提交确认，结果尚未核实…','Submitting confirmation; result not yet verified…')); try { const r = await actions.confirm(); if(disposed)return;setStatus(()=>`${t('任务已创建，回执：','Task created. Receipt: ')}${r.receipt_id}`); another.disabled = false; } catch (e) { if(disposed)return;setError(e); receiptMode=true;confirm.textContent = t('查询回执','Check receipt'); confirm.disabled = false; } });
  on(another,'click', async () => { another.disabled = true; try { await actions.startAnother(); if(disposed)return;another.disabled = true; prepare.disabled = false; select.disabled = false; assignee.disabled = false; deadline.disabled = false; receiptMode=false;confirm.textContent = t('确认创建任务','Confirm task'); setStatus(()=>t('请先复核新任务。','Review a new task before confirming.')); } catch (e) { if(disposed)return;setError(e); another.disabled = false; } });
  root.append(select, assignee, deadline, prepare, confirm, another, status);
  lock();
  try {
    const ready = actions.recovery();
    const show = saved => {
      if(disposed)return;
      if (saved) { receiptMode=true;confirm.textContent = t('查询回执','Check receipt'); confirm.disabled = options.canRecover===false; setStatus(()=>`${t('结果未知，请查询回执：','Result unknown; check receipt: ')}${saved.draft.minute.text}, ${saved.draft.assignee}, ${saved.draft.deadline}.`); }
      else if(options.canConfirm===false&&!options.recoveryOnly){setStatus(()=>t('可核对纪要，当前未获任务确认授权','Minutes available; task confirmation is not authorized'));}
      else if(options.recoveryOnly){setStatus(()=>options.canRecover===false?t('当前身份没有回执读取权限','Current identity cannot read receipts'):t('没有此身份的待恢复确认记录','No saved confirmation for this profile'));}
      else { prepare.disabled = false; select.disabled = false; assignee.disabled = false; deadline.disabled = false; }
    };
    if (ready && typeof ready.then === 'function') ready.then(show, e => { if(disposed)return;setError(e); }); else show(ready);
  } catch (e) { if(disposed)return;setError(e); }
  void Promise.resolve(actions.legacyRecovery()).then(found=>{if(found&&!disposed)setStatus(()=>t('存在旧版未归属记录；请在原身份下核对，不会自动迁移或重发。','Legacy records need original-profile reconciliation; no migration or resubmission.'));},()=>{});
  return {actions,dispose() { disposed=true;doc.removeEventListener?.('mimi:language',onLanguage);listenerCleanups.forEach(off=>off());actions.dispose();root.replaceChildren(); }};
}
