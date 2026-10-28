import {sourcedMinutes} from './minutes.js';

// Host contract: scope identifies the same overlapping proposal across transcript
// revisions and controllers. recoveryStore.getItem(key) returns string or null;
// compareAndSet(key, expected, replacement) atomically compares exact strings
// (null means absent), writes replacement (null deletes), and returns a boolean.
// It must be durable and shared by every controller for this scope until resolved.
// The host must generate a unique idempotency key for every new intent.
// Port: createTask(request), readReceipt(id), optionally findReceiptByKey(key).
export function createMeetingActions({transcript, minutes, port, scope, newId = () => crypto.randomUUID(), recoveryStore: storage}) {
  const sourced = sourcedMinutes(transcript, minutes);
  if (!port || typeof port.createTask !== 'function' || typeof port.readReceipt !== 'function') throw new Error('Fixture port required');
  if (!scope || !['session', 'domain', 'proposal'].every(k => typeof scope[k] === 'string' && scope[k].trim())) throw new Error('Stable session, domain and proposal scope required');
  if (!storage || typeof storage.getItem !== 'function' || typeof storage.compareAndSet !== 'function') throw new Error('Atomic recovery storage required');
  const storageKey = `meeting-action:v2:${JSON.stringify([scope.session, scope.domain, scope.proposal])}`;
  let draft = null, draftBase = null, pending = false, receipt = null;
  const validDate = d => typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d + 'T00:00:00Z')) && new Date(d + 'T00:00:00Z').toISOString().slice(0, 10) === d;
  const read = () => {
    const raw = storage.getItem(storageKey);
    if (raw === null) return {raw, state: null};
    let state;
    try { state = JSON.parse(raw); } catch { throw new Error('Invalid recovery record; reconcile before proceeding'); }
    if (state?.resolved === true && typeof state.idempotency_key === 'string' && state.idempotency_key && typeof state.receipt_id === 'string' && state.receipt_id) return {raw, state: null};
    const d = state?.draft, m = d?.minute;
    if (!d || typeof d.idempotency_key !== 'string' || !d.idempotency_key.trim() || typeof d.assignee !== 'string' || !d.assignee.trim() || !validDate(d.deadline) || !m || typeof m.text !== 'string' || !m.text.trim() || !Array.isArray(m.sources) || !m.sources.length || m.sources.some(s => !s || typeof s.transcript_id !== 'string' || !s.transcript_id.trim() || !Number.isInteger(s.revision) || s.revision < 1 || typeof s.text !== 'string' || !s.text.trim() || !Number.isInteger(s.start_ms) || !Number.isInteger(s.end_ms) || s.start_ms < 0 || s.end_ms < s.start_ms) || (state.receipt_id !== null && (typeof state.receipt_id !== 'string' || !state.receipt_id))) throw new Error('Invalid recovery record; reconcile before proceeding');
    return {raw, state};
  };
  const update = (expected, state) => {
    const next = state === null ? null : JSON.stringify(state);
    if (storage.compareAndSet(storageKey, expected, next) !== true) throw new Error('Recovery record changed; reconcile before proceeding');
    return next;
  };
  const stillCurrent = (raw) => { if (read().raw !== raw) throw new Error('Recovery record changed; reconcile before proceeding'); };
  return {
    get minutes() { return structuredClone(sourced); },
    recovery() { return structuredClone(read().state); },
    startAnother() {
      if (pending || !receipt) throw new Error('Verify the receipt before starting another task');
      const {raw, state} = read();
      if (!state || state.draft.idempotency_key !== receipt.idempotency_key || state.receipt_id !== receipt.receipt_id) throw new Error('Recovery record changed; reconcile before proceeding');
      update(raw, {resolved: true, idempotency_key: receipt.idempotency_key, receipt_id: receipt.receipt_id});
      receipt = null; draft = null; draftBase = null;
    },
    prepare({minuteIndex, assignee, deadline}) {
      const snapshot = read();
      if (pending || receipt || snapshot.state) throw new Error('Resolve the existing confirmation first');
      if (!Number.isInteger(minuteIndex) || !sourced[minuteIndex] || typeof assignee !== 'string' || !assignee.trim() || !validDate(deadline)) throw new Error('Select a minute, assignee and valid deadline');
      const key = newId();
      if (typeof key !== 'string' || !key.trim()) throw new Error('Invalid confirmation key');
      draftBase = snapshot.raw;
      draft = {idempotency_key: key, minute: structuredClone(sourced[minuteIndex]), assignee: assignee.trim(), deadline};
      return structuredClone(draft);
    },
    async confirm() {
      if (pending) throw new Error('Confirmation already in progress');
      if (receipt) { const current = read().state; if (!current || current.draft.idempotency_key !== receipt.idempotency_key || current.receipt_id !== receipt.receipt_id) throw new Error('Recovery record changed; reconcile before proceeding'); return structuredClone(receipt); }
      let {raw, state} = read();
      if (state && draft && JSON.stringify(state.draft) !== JSON.stringify(draft)) throw new Error('Recovery record changed; reconcile before proceeding');
      if (!state && !draft) throw new Error('Prepare a task before confirmation');
      pending = true;
      try {
        if (!state) {
          state = {draft: structuredClone(draft), receipt_id: null};
          raw = update(draftBase, state);
          draft = null; draftBase = null;
          try {
            const result = await port.createTask(structuredClone(state.draft));
            if (!result || typeof result.receipt_id !== 'string' || !result.receipt_id) throw new Error('Invalid receipt');
            const next = {...state, receipt_id: result.receipt_id};
            raw = update(raw, next); state = next;
          } catch (cause) { throw new Error('Result unknown; reconcile using the original confirmation key', {cause}); }
        }
        try {
          if (!state.receipt_id) {
            if (typeof port.findReceiptByKey !== 'function') throw new Error('Receipt lookup by key unavailable');
            const found = await port.findReceiptByKey(state.draft.idempotency_key);
            if (!found || typeof found.receipt_id !== 'string' || !found.receipt_id) throw new Error('Receipt not found');
            const next = {...state, receipt_id: found.receipt_id};
            raw = update(raw, next); state = next;
          }
          const readback = await port.readReceipt(state.receipt_id);
          if (!readback || readback.receipt_id !== state.receipt_id || readback.idempotency_key !== state.draft.idempotency_key || readback.status !== 'created') throw new Error('Receipt readback mismatch');
          stillCurrent(raw);
          receipt = structuredClone(readback);
          return structuredClone(receipt);
        } catch (cause) { throw new Error('Result unknown; check the receipt and retry reconciliation', {cause}); }
      } finally { pending = false; }
    }
  };
}

export function mountMeetingActions(root, options) {
  const actions = createMeetingActions(options);
  const doc = root.ownerDocument;
  const title = doc.createElement('h2'); title.textContent = 'Meeting minutes'; root.append(title);
  const select = doc.createElement('select');
  actions.minutes.forEach((minute, index) => { const option = doc.createElement('option'); option.value = String(index); option.textContent = minute.text; select.append(option); const p = doc.createElement('p'); p.textContent = `${minute.text} — ${minute.sources.map(s => `${s.transcript_id} r${s.revision} ${s.start_ms}–${s.end_ms}ms: ${s.text}`).join('; ')}`; root.append(p); });
  const assignee = doc.createElement('input'); assignee.placeholder = 'Assignee'; assignee.setAttribute('aria-label', 'Assignee');
  const deadline = doc.createElement('input'); deadline.type = 'date'; deadline.setAttribute('aria-label', 'Deadline');
  const prepare = doc.createElement('button'); prepare.textContent = 'Review task';
  const confirm = doc.createElement('button'); confirm.textContent = 'Confirm task'; confirm.disabled = true;
  const another = doc.createElement('button'); another.textContent = 'Create another task'; another.disabled = true;
  const status = doc.createElement('p'); status.setAttribute('role', 'status');
  const lock = () => { prepare.disabled = true; select.disabled = true; assignee.disabled = true; deadline.disabled = true; };
  const invalidate = () => { confirm.disabled = true; status.textContent = 'Review changes before confirming.'; };
  for (const element of [select, assignee, deadline]) element.addEventListener('change', invalidate);
  assignee.addEventListener('input', invalidate); deadline.addEventListener('input', invalidate);
  prepare.addEventListener('click', () => { try { const d = actions.prepare({minuteIndex: Number(select.value), assignee: assignee.value, deadline: deadline.value}); status.textContent = `Review: ${d.minute.text}, ${d.assignee}, ${d.deadline}`; confirm.disabled = false; } catch (e) { status.textContent = e.message; confirm.disabled = true; } });
  confirm.addEventListener('click', async () => { confirm.disabled = true; lock(); try { const r = await actions.confirm(); status.textContent = `Task created. Receipt: ${r.receipt_id}`; another.disabled = false; } catch (e) { status.textContent = e.message; confirm.textContent = 'Check receipt'; confirm.disabled = false; } });
  another.addEventListener('click', () => { try { actions.startAnother(); another.disabled = true; prepare.disabled = false; select.disabled = false; assignee.disabled = false; deadline.disabled = false; confirm.textContent = 'Confirm task'; status.textContent = 'Review a new task before confirming.'; } catch (e) { status.textContent = e.message; } });
  try {
    const saved = actions.recovery();
    if (saved) { lock(); confirm.textContent = 'Check receipt'; confirm.disabled = false; status.textContent = `Result unknown; check the receipt for ${saved.draft.minute.text}, ${saved.draft.assignee}, ${saved.draft.deadline}.`; }
  } catch (e) { lock(); status.textContent = e.message; }
  root.append(select, assignee, deadline, prepare, confirm, another, status);
  return {dispose() { root.replaceChildren(); }};
}
