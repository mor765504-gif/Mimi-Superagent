// U06 owns content identity/projection; U24 owns read/rating state.
export const CONTENT_ID_VERSION = 1;
export function contentId(provider, nativeKey) {
  if (!['ai_daily', 'bilibili'].includes(provider) || typeof nativeKey !== 'string' || !nativeKey.trim()) throw new Error('Invalid source identity');
  const encoded = encodeURIComponent(nativeKey).replace(/[!'()*]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
  return `feed:${provider}:${encoded}`;
}
export function sourceURL(value) {
  if (typeof value !== 'string' || /[\u0000-\u0020]/.test(value)) throw new Error('Invalid source URL');
  const url = new URL(value);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('Invalid source URL');
  return value;
}
export function feedItem(raw) {
  if (raw.content_id !== contentId(raw.provider, raw.native_key)) throw new Error('Invalid content identity');
  sourceURL(raw.url);
  if (!['fresh', 'stale', 'unknown', 'unavailable'].includes(raw.freshness)) throw new Error('Invalid source freshness');
  return { ...raw, points: [...(raw.points || [])], provenance: { ...raw.provenance } };
}
export const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const names = { ai_daily: 'AI 日报', bilibili: 'B站' };
const freshness = { fresh: '已抓取', stale: '旧缓存 · 来源当前不可用或已过期', unknown: '新鲜度未知', unavailable: '来源不可用' };
const freshnessBadge = { fresh: '已抓取', stale: '旧缓存', unknown: '未知', unavailable: '不可用' };
export function freshnessText(item) {
  return `${freshness[item.freshness] || freshness.unknown} · ${item.fetched_at || item.as_of || '采集时间未知'}`;
}
export function prototypeItem(raw, previous = {}) {
  const item = feedItem(raw);
  return { ...item, id: item.content_id, kind: names[item.provider], src: names[item.provider],
    time: freshnessBadge[item.freshness], use: '来源未提供个性化建议',
    // Decoration is copied only from the state owner; source sync never resets it.
    unread: previous.unread, rate: previous.rate ?? null };
}
export function listHTML(items, sources = [], error = '') {
  const e = escapeHTML;
  return `<div class="label"><span>来源内容</span><span><button data-act="feed-refresh">刷新</button>${items.length ? '<button data-act="mark-read">全部已读</button>' : ''}</span></div>` +
    (error ? `<p class="ro" role="status">${e(error)}</p>` : '') +
    sources.map(s => `<p class="d-meta" data-source="${e(s.provider)}">${e(names[s.provider] || s.provider)} · ${e(s.status === 'unavailable' ? '来源不可用' : freshness[s.freshness] || freshness.unknown)} · ${e(s.fetched_at || s.as_of || '采集时间未知')}</p>`).join('') +
    items.map(f => `<button class="item" data-act="feed" data-id="${e(f.content_id)}">${f.unread === true ? '<i class="unread" role="img" aria-label="未读"></i>' : f.unread === false ? '<i class="unread read" role="img" aria-label="已读"></i>' : ''}<span class="t"><b>${e(f.title || '来源未提供标题')}</b><span>${e(names[f.provider])} · ${e(f.author || '作者未知')}</span><span>${e(freshnessText(f))}</span>${typeof f.unread === 'boolean' ? '' : '<span data-read-state="unknown" role="img" aria-label="已读状态未知">已读状态未知</span>'}</span><span class="time">${e(freshnessBadge[f.freshness])}</span></button>`).join('') +
    (!items.length ? '<p class="empty-line">没有可用来源内容</p>' : '');
}
export function detailHTML(f, { pending = false, error = '' } = {}) {
  const e = escapeHTML;
  sourceURL(f.url);
  return `<div class="d-meta">${e(names[f.provider])} · ${e(f.author || '作者未知')} · ${e(f.published_at || '发布时间未知')}</div>` +
    `<div class="d-meta">${e(freshnessText(f))}</div><div class="d-title">${e(f.title || '来源未提供标题')}</div><p class="d-p">${e(f.summary || '来源未提供摘要')}</p>` +
    `<div class="d-h">要点</div><ul class="d-list">${f.points.map((p, i) => `<li><em>${i + 1}</em><span>${e(p)}</span></li>`).join('')}</ul>` +
    (!f.points.length ? '<p class="d-p">来源未提供要点</p>' : '') +
    '<div class="d-h">对你有什么用</div><p class="d-p">来源未提供个性化建议</p>' +
    `<a class="src" href="${e(f.url)}" target="_blank" rel="noopener noreferrer">${f.provider === 'bilibili' ? '在 B 站打开原视频' : '打开原来源'}</a>` +
    (error ? `<p class="ro" role="alert">${e(error)}</p>` : '') +
    `<div class="t-foot three-foot"><button data-act="rate" data-id="${e(f.content_id)}" data-v="up" aria-pressed="${f.rate === 'up'}">有用</button><button data-act="rate" data-id="${e(f.content_id)}" data-v="down" aria-pressed="${f.rate === 'down'}">没用</button><button class="primary" data-act="share" data-id="${e(f.content_id)}" ${pending ? 'disabled aria-busy="true"' : ''}>${pending ? '发送中…' : '发到对话'}</button></div>`;
}
export function conversationReference(raw) {
  const item = feedItem(raw);
  return { content_id: item.content_id, provider: item.provider, native_key: item.native_key,
    title: item.title, url: item.url, provenance: { ...item.provenance } };
}
export function shareText(item) {
  return `请看看这条内容：${item.title || '来源未提供标题'}\n${item.summary || ''}\n来源：${sourceURL(item.url)}\ncontent_id: ${item.content_id}`;
}
