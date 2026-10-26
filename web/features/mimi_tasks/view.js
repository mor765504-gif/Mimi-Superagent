export const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const time = value => {
  if (!value || /^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const parsed=new Date(value);
  if (!Number.isFinite(parsed.getTime())) return value;
  return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(parsed)+' UTC+8';
};
const names = {task:'待办',waiting:'等待回复',event:'日程追踪',subscription:'续费提醒'};
export function subtitle(item) {
  const r = item.record;
  if (item.domain === 'task') return [r.due_at || '无截止日期',r.snoozed_until && '稍后至 '+time(r.snoozed_until),r.status].filter(Boolean).join(' · ');
  if (item.domain === 'waiting') return [r.counterparty || '对方未记录',r.channel || '渠道未记录',r.status,item.group,r.expect_by && '期待 '+time(r.expect_by)].filter(Boolean).join(' · ');
  if (item.domain === 'event') return `${time(r.starts_at)} · ${item.done ? '追踪已处理' : '待关注'} · ${r.status}`;
  return `${time(item.renewal_at) || '续费日期未知'} · 提前 ${r.lead_days} 天 · ${r.status}（仅提醒策略）`;
}
export function renderTracking(client, state) {
  const all = client.items, rows = state.expanded ? all : all.slice(0,3);
  let h = `<div data-mimi-tasks-content><p class="d-meta">${esc(client.asOf ? '来源 '+client.asOf : '正在读取待办')}</p>`;
  if (state.error) h += `<p class="err" role="alert">${esc(state.error)}</p>`;
  if (state.loaded && all.every(item=>item.done) && !state.error) h += '<p class="empty-line">都处理完了。</p>';
  h += rows.map(t => `<div class="item ${t.done?'done':''}" data-track-row="${esc(t.id)}"><button class="chk ${t.done?'on':''}" data-act="track" data-id="${esc(t.id)}" role="checkbox" aria-checked="${t.done}" aria-label="${t.done?'恢复':'处理'} ${esc(t.title)}" ${client.isPending(t.id)?'disabled aria-busy="true"':''}>${t.done?'<svg class="ico s" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4 10-10" fill="none" stroke="currentColor" stroke-width="2"/></svg>':''}</button><span class="t"><b>${esc(t.title)}</b><span>${esc(names[t.domain])} · ${esc(subtitle(t))}</span><button class="linkish" data-act="track-details" data-id="${esc(t.id)}">操作与详情</button></span></div>${state.detail===t.id ? details(t,state) : ''}`).join('');
  if (all.length>3) h += `<button class="linkish" data-act="more-track">${state.expanded?'收起':'还有 '+(all.length-3)+' 件'}</button>`;
  h += '<button class="linkish" data-act="tracking-refresh">刷新待办</button><button class="linkish" data-act="waiting-new">记录等待回复</button>';
  if (state.newWaiting) h += `<form data-tracking-form="record_waiting"><div class="field"><label>等待事项<input name="subject" value="${esc(state.waitingDraft?.subject || '')}" required></label></div><div class="field"><label>对方<input name="counterparty" value="${esc(state.waitingDraft?.counterparty || '')}"></label></div><div class="field"><label>渠道<input name="channel" value="${esc(state.waitingDraft?.channel || '')}"></label></div><div class="field"><label>期待日期（日期或带时区的时间）<input name="expect_by" value="${esc(state.waitingDraft?.expect_by || '')}"></label></div><button class="primary" type="submit">记录</button><button type="button" class="linkish" data-act="tracking-confirm-read" data-id="new-waiting">核对最新状态并结束上次重试</button></form>`;
  return h + '</div>';
}
function details(t,state) {
  let h = `<div class="d-meta">${esc(names[t.domain])} · ${esc(t.record.status)}</div>`;
  if (t.domain === 'task' && !t.done) h += `<form data-tracking-form="snooze" data-id="${esc(t.id)}"><div class="field"><label>稍后至（日期或带时区的时间）<input name="value" value="${esc(state.drafts[t.id+':snooze'] || '')}" required></label></div><button class="primary" type="submit">稍后</button></form><form data-tracking-form="reschedule_task" data-id="${esc(t.id)}"><div class="field"><label>改期（留空清除截止日期）<input name="value" value="${esc(state.drafts[t.id+':reschedule_task'] ?? t.record.due_at ?? '')}"></label></div><button class="primary" type="submit">改期</button></form>`;
  if (t.domain === 'waiting') h += `<p class="d-meta">开始 ${esc(time(t.record.since))} · 最近进展 ${esc(time(t.record.last_event_at))}</p>`;
  if (t.domain === 'waiting') h += `<div class="d-meta">${['waiting','needs_more','received'].map(status=>`<button class="linkish" data-act="waiting-status" data-id="${esc(t.id)}" data-status="${status}">${({waiting:'继续等待',needs_more:'还需补充',received:'已收到'})[status]}</button>`).join('')}</div>`;
  if (t.domain === 'event') h += '<p class="d-p">勾选表示这条日程追踪已处理；会议安排保留。</p>';
  if (t.domain === 'subscription') h += '<p class="d-p">勾选会暂停这条提醒，取消勾选会恢复提醒。付款与续费事实需另行记录。</p>';
  return h + `<button class="linkish" data-act="tracking-confirm-read" data-id="${esc(t.id)}">核对最新状态并结束上次重试</button>`;
}
