export async function http(path, options = {}) {
  const url = new URL(path, location.origin);
  if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) {
    throw Object.assign(new Error('Only same-origin /api/ requests are allowed'), { code: 'INVALID_API_PATH' });
  }
  const { body, headers, ...rest } = options;
  const response = await fetch(url, {
    ...rest, credentials: 'same-origin',
    headers: { Accept: 'application/json', ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), ...headers },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });
  const contentType = response.headers.get('content-type') || '';
  if (!contentType.includes('application/json')) {
    throw Object.assign(new Error('Expected a JSON API response'), { status: response.status, code: 'INVALID_API_RESPONSE' });
  }
  const data = await response.json();
  if (!response.ok) {
    const detail = data.error || {};
    throw Object.assign(new Error(detail.message || `HTTP ${response.status}`), {
      status: response.status, code: detail.code || 'HTTP_ERROR', details: detail.details,
    });
  }
  return data;
}
