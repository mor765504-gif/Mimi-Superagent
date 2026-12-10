import {translator} from '../../shared/i18n.js';
import {escapeHTML as e, sourceURL} from '../../shared/feed/content.js';
const t=translator({
 source:['来源内容','Source content'], refresh:['刷新','Refresh'], all:['全部已读','Mark all read'], unavailable:['来源不可用','Source unavailable'], stale:['旧缓存 · 来源当前不可用或已过期','Cached · source unavailable or expired'], fresh:['已抓取','Fetched'], unknown:['新鲜度未知','Freshness unknown'], cache:['旧缓存','Cached'], shortUnknown:['未知','Unknown'], noTime:['采集时间未知','Fetch time unknown'], unread:['未读','Unread'], read:['已读','Read'], readUnknown:['已读状态未知','Read status unknown'], noTitle:['来源未提供标题','No title provided'], noAuthor:['作者未知','Author unknown'], empty:['没有可用来源内容','No source content available'], noPublished:['发布时间未知','Publication time unknown'], noSummary:['来源未提供摘要','No summary provided'], points:['要点','Key points'], noPoints:['来源未提供要点','No key points provided'], use:['对你有什么用','Why this matters'], noUse:['来源未提供个性化建议','No personalized guidance provided'], video:['在 B 站打开原视频','Open original video on Bilibili'], original:['打开原来源','Open original source'], up:['有用','Helpful'], down:['没用','Not helpful'], sending:['发送中…','Sending…'], share:['发到对话','Send to conversation']
});
const names={ai_daily:'AI 日报',bilibili:'B站'};
const freshness={fresh:'fresh',stale:'stale',unknown:'unknown',unavailable:'unavailable'};
const badge={fresh:'fresh',stale:'cache',unknown:'shortUnknown',unavailable:'unavailable'};
const time=f=>`${t(freshness[f.freshness]||'unknown')} · ${f.fetched_at||f.as_of||t('noTime')}`;
export function listHTML(items,sources=[],error='',{embeddedInToday=false}={}) {
 const allUnavailable = sources.length > 0 && sources.every(s => s.status === 'unavailable');
 if (embeddedInToday && !items.length && !error && allUnavailable) {
  const details = sources.map(s=>`${e(names[s.provider]||s.provider)} · ${e(t('unavailable'))}`).join(' / ');
  return `<p class="empty-line">${t('empty')} <button class="linkish" data-act="feed-refresh" style="margin-left:6px">${t('refresh')}</button></p>`+
   `<details class="today-source"><summary>${t('source')}</summary><p>${details}</p></details>`;
 }
 return `<div class="label"><span>${t('source')}</span><span><button data-act="feed-refresh">${t('refresh')}</button>${items.length?`<button data-act="mark-read">${t('all')}</button>`:''}</span></div>`+
 (error?`<p class="ro" role="status">${e(error)}</p>`:'')+
 sources.map(s=>`<p class="d-meta" data-source="${e(s.provider)}">${e(names[s.provider]||s.provider)} · ${e(t(s.status==='unavailable'?'unavailable':freshness[s.freshness]||'unknown'))} · ${e(s.fetched_at||s.as_of||t('noTime'))}</p>`).join('')+
 items.map(f=>`<button class="item" data-act="feed" data-id="${e(f.content_id)}">${f.unread===true?`<i class="unread" role="img" aria-label="${t('unread')}"></i>`:f.unread===false?`<i class="unread read" role="img" aria-label="${t('read')}"></i>`:''}<span class="t"><b>${e(f.title||t('noTitle'))}</b><span>${e(names[f.provider])} · ${e(f.author||t('noAuthor'))}</span><span>${e(time(f))}</span>${typeof f.unread==='boolean'?'':`<span data-read-state="unknown" role="img" aria-label="${t('readUnknown')}">${t('readUnknown')}</span>`}</span><span class="time">${e(t(badge[f.freshness]||'shortUnknown'))}</span></button>`).join('')+
 (!items.length?`<p class="empty-line">${t('empty')}</p>`:'');
}
export function detailHTML(f,{pending=false,error=''}={}) {
 sourceURL(f.url);
 return `<div class="d-meta">${e(names[f.provider])} · ${e(f.author||t('noAuthor'))} · ${e(f.published_at||t('noPublished'))}</div>`+
 `<div class="d-meta">${e(time(f))}</div><div class="d-title">${e(f.title||t('noTitle'))}</div><p class="d-p">${e(f.summary||t('noSummary'))}</p>`+
 `<div class="d-h">${t('points')}</div><ul class="d-list">${f.points.map((p,i)=>`<li><em>${i+1}</em><span>${e(p)}</span></li>`).join('')}</ul>`+
 (!f.points.length?`<p class="d-p">${t('noPoints')}</p>`:'')+`<div class="d-h">${t('use')}</div><p class="d-p">${t('noUse')}</p>`+
 `<a class="src" href="${e(f.url)}" target="_blank" rel="noopener noreferrer">${t(f.provider==='bilibili'?'video':'original')}</a>`+
 (error?`<p class="ro" role="alert">${e(error)}</p>`:'')+
 `<div class="t-foot three-foot"><button data-act="rate" data-id="${e(f.content_id)}" data-v="up" aria-pressed="${f.rate==='up'}">${t('up')}</button><button data-act="rate" data-id="${e(f.content_id)}" data-v="down" aria-pressed="${f.rate==='down'}">${t('down')}</button><button class="primary" data-act="share" data-id="${e(f.content_id)}" ${pending?'disabled aria-busy="true"':''}>${t(pending?'sending':'share')}</button></div>`;
}
