import {sourcedMinutes} from './minutes.js';

// Local fixture interface: createTask(request) and readReceipt(receipt_id).
// The port is injected; this module performs no network or production effects.
export function createMeetingActions({transcript, minutes, port, newId = () => crypto.randomUUID()}) {
  const sourced = sourcedMinutes(transcript, minutes);
  if (!port || typeof port.createTask !== 'function' || typeof port.readReceipt !== 'function') throw new Error('Fixture port required');
  let draft = null, pending = false, receipt = null, attempted = false;
  return {
    minutes: sourced,
    prepare({minuteIndex, assignee, deadline}) {
      if (pending || receipt || attempted) throw new Error('Resolve the existing confirmation first');
      if (!Number.isInteger(minuteIndex) || !sourced[minuteIndex] || typeof assignee !== 'string' || !assignee.trim() || typeof deadline !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(deadline) || !Number.isFinite(Date.parse(deadline + 'T00:00:00Z')) || new Date(deadline + 'T00:00:00Z').toISOString().slice(0, 10) !== deadline) throw new Error('Select a minute, assignee and valid deadline');
      draft = {idempotency_key: newId(), minute: structuredClone(sourced[minuteIndex]), assignee: assignee.trim(), deadline};
      return structuredClone(draft);
    },
    async confirm() {
      if (pending) throw new Error('Confirmation already in progress');
      if (receipt) return structuredClone(receipt);
      if (!draft) throw new Error('Prepare a task before confirmation');
      pending = true; attempted = true;
      try {
        const result = await port.createTask(structuredClone(draft));
        if (!result || typeof result.receipt_id !== 'string' || !result.receipt_id) throw new Error('Invalid receipt');
        const readback = await port.readReceipt(result.receipt_id);
        if (!readback || readback.receipt_id !== result.receipt_id || readback.idempotency_key !== draft.idempotency_key || readback.status !== 'created') throw new Error('Receipt readback mismatch');
        receipt = structuredClone(readback);
        return structuredClone(receipt);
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
  const status = doc.createElement('p'); status.setAttribute('role', 'status');
  const invalidate = () => { confirm.disabled = true; status.textContent = 'Review changes before confirming.'; };
  for (const element of [select, assignee, deadline]) element.addEventListener('change', invalidate);
  assignee.addEventListener('input', invalidate); deadline.addEventListener('input', invalidate);
  prepare.addEventListener('click', () => { try { const d = actions.prepare({minuteIndex: Number(select.value), assignee: assignee.value, deadline: deadline.value}); status.textContent = `Review: ${d.minute.text}, ${d.assignee}, ${d.deadline}`; confirm.disabled = false; } catch (e) { status.textContent = e.message; confirm.disabled = true; } });
  confirm.addEventListener('click', async () => { confirm.disabled = true; prepare.disabled = true; select.disabled = true; assignee.disabled = true; deadline.disabled = true; try { const r = await actions.confirm(); status.textContent = `Task created. Receipt: ${r.receipt_id}`; } catch (e) { status.textContent = `Confirmation failed: ${e.message}. Retry confirmation.`; confirm.disabled = false; } finally { prepare.disabled = true; } });
  root.append(select, assignee, deadline, prepare, confirm, status);
  return {dispose() { root.replaceChildren(); }};
}
