// Hermes Session SSE only. Never interpret Runs API data as Session events.
export async function* parseSSE(response) {
  if (!response.body) throw new Error('Streaming response has no body');
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = '', name = 'message', data = [], id;
  function line(value) {
    if (value === '') {
      const payload = data.length ? JSON.parse(data.join('\n')) : null;
      const event = data.length ? { name, data:payload, payload, ...(id === undefined ? {} : {id}) } : null;
      name = 'message'; data = []; id = undefined;
      return event;
    }
    if (value.startsWith(':')) return null;
    const at = value.indexOf(':'), key = at < 0 ? value : value.slice(0, at);
    let text = at < 0 ? '' : value.slice(at + 1); if (text.startsWith(' ')) text = text.slice(1);
    if (key === 'event') name = text;
    if (key === 'data') data.push(text);
    if (key === 'id') id = text;
    return null;
  }
  let ended = false;
  try {
    while (!ended) {
      const {value, done} = await reader.read(); ended = done;
      buffer += done ? decoder.decode() : decoder.decode(value, {stream: true});
      let match;
      while ((match = /\r\n|\r|\n/.exec(buffer))) {
        if (!ended && match[0] === '\r' && match.index === buffer.length - 1) break;
        const event = line(buffer.slice(0, match.index)); buffer = buffer.slice(match.index + match[0].length);
        if (event) yield event;
      }
    }
    // An incomplete frame is not a terminal event.
  } finally { if (!ended) await reader.cancel(); reader.releaseLock(); }
}

export async function sessionStream(path, body, {fetch: fetcher = globalThis.fetch, signal} = {}) {
  const response = await fetcher(path, {method: 'POST', credentials: 'same-origin',
    headers: {'Content-Type': 'application/json', Accept: 'text/event-stream'}, body: JSON.stringify(body), signal});
  if (!response.ok) {
    let payload; try { payload = await response.json(); } catch { payload = {}; }
    const error = new Error(payload.error?.message || `Chat rejected (${response.status})`);
    Object.assign(error, {status: response.status, code: payload.error?.code || 'CHAT_REJECTED', details: payload.error?.details});
    throw error;
  }
  if (!response.headers.get('content-type')?.startsWith('text/event-stream')) throw new Error('Expected Session SSE');
  return response;
}
