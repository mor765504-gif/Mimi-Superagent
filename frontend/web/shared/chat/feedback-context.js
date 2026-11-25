// Per-session user feedback queue delivered into the next model turn.
// Ratings toggled back to null before the next turn are removed; queued items
// are cleared only when the outbound turn is accepted (`run.started`/`turn.started`),
// so rejected or busy sends never drop user feedback.

export function createFeedbackTurnQueue() {
  const sessions = new Map();
  let tokenSeq = 0;

  function bucket(sessionId) {
    if (!sessions.has(sessionId)) {
      sessions.set(sessionId, { ratings: new Map(), notes: [] });
    }
    return sessions.get(sessionId);
  }

  function recordRatingReceipt(receipt) {
    const current = receipt?.current_feedback || receipt?.feedback;
    if (!receipt || receipt.applied !== true || !current) return false;
    const sid = String(current.session_id || '').trim();
    const mid = String(current.message_id ?? '').trim();
    if (!sid || !mid) return false;
    const b = bucket(sid);
    if (current.rating === 'up' || current.rating === 'down') {
      b.ratings.set(mid, {
        message_id: mid,
        rating: current.rating,
        version: Number.isSafeInteger(current.version) ? current.version : 0,
      });
    } else {
      b.ratings.delete(mid);
    }
    return true;
  }

  function recordNote({ session_id, message_id = null, summary }) {
    const sid = String(session_id || '').trim();
    const text = String(summary || '').trim();
    if (!sid || !text) return false;
    bucket(sid).notes.push({
      id: ++tokenSeq,
      message_id: message_id != null ? String(message_id) : null,
      summary: text.slice(0, 400),
    });
    return true;
  }

  function pendingFor(sessionId) {
    const b = sessions.get(sessionId);
    if (!b) return [];
    const items = [];
    for (const r of b.ratings.values()) {
      items.push({ kind: 'rating', message_id: r.message_id, rating: r.rating, version: r.version });
    }
    for (const n of b.notes) {
      items.push({ kind: 'note', id: n.id, message_id: n.message_id, summary: n.summary });
    }
    return items;
  }

  function captureForNextTurn(sessionId, explicitQuote = '') {
    const items = pendingFor(sessionId);
    if (!items.length) {
      return { token: null, quote: explicitQuote || '', count: 0, formatted: '' };
    }
    const lines = items.map(item => {
      if (item.kind === 'rating') {
        const label = item.rating === 'up' ? 'helpful (up)' : 'not_helpful (down)';
        return `[用户上轮反馈 / User feedback on message ${item.message_id}: ${label}]`;
      }
      return `[界面反馈 / UI feedback${item.message_id ? ` (${item.message_id})` : ''}: ${item.summary}]`;
    });
    const formatted = lines.join('\n');
    const combined = [formatted, explicitQuote].filter(Boolean).join('\n\n');
    return {
      token: { sessionId, snapshot: items },
      quote: combined,
      count: items.length,
      formatted,
    };
  }

  function commitAccepted(token) {
    if (!token || !token.sessionId) return;
    const b = sessions.get(token.sessionId);
    if (!b) return;
    for (const item of token.snapshot || []) {
      if (item.kind === 'rating') {
        const current = b.ratings.get(item.message_id);
        if (current && current.rating === item.rating && current.version === item.version) {
          b.ratings.delete(item.message_id);
        }
      } else if (item.kind === 'note') {
        b.notes = b.notes.filter(n => n.id !== item.id);
      }
    }
    if (!b.ratings.size && !b.notes.length) sessions.delete(token.sessionId);
  }

  function clear() {
    sessions.clear();
  }

  return {
    recordRatingReceipt,
    recordNote,
    pendingFor,
    captureForNextTurn,
    commitAccepted,
    clear,
  };
}
