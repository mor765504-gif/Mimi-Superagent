import {language} from '../../shared/i18n.js';
import {ui, status} from './copy.js';
import {projectionStatus} from '../../shared/tracking/schedule.js';
export const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function localTime(value, zone = '+08:00') {
  if (!value) return ui('未知');
  if (/^\d{4}-\d\d-\d\d$/.test(value)) return value;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return String(value);
  const offset = /^([+-])(\d\d):(\d\d)$/.exec(zone || '');
  if (offset) {
    const minutes = (Number(offset[2])*60+Number(offset[3]))*(offset[1] === '+' ? 1 : -1);
    return new Date(date.getTime()+minutes*60000).toISOString().slice(0,16).replace('T',' ')+' '+zone;
  }
  try { return new Intl.DateTimeFormat('zh-CN',{timeZone:zone,dateStyle:'short',timeStyle:'short',hourCycle:'h23'}).format(date)+' '+zone; }
  catch { return date.toISOString().slice(0,16).replace('T',' ')+' UTC'; }
}
const weekdayText=value=>{const names={周一:'Monday',周二:'Tuesday',周三:'Wednesday',周四:'Thursday',周五:'Friday',周六:'Saturday',周日:'Sunday',周天:'Sunday'};if(language()==='en')return names[value] || value;return Object.entries(names).find(([,en])=>en===value)?.[0] || value;};
const known = s => s && ['ok', 'empty'].includes(s.status);
const stamp = (s, zone = '+08:00') => `${ui("更新于")} ${esc(s?.as_of ? localTime(s.as_of, zone) : ui('未同步'))}${s?.version != null ? ui(' · 版本 ') + esc(s.version) : ''}`;
const shortStatus = value => status(value || 'unknown').replace(/ \((?:ok|empty|unknown|unavailable|stale|overdue|today|quiet|waiting|needs_more|received|done|cancelled|confirmed|tentative|planned|rejected|conflict|readback_mismatch|ready)\)$/, '');
function label(title, source, zone, extraFacts = []) {
  const code = source?.status || 'unknown';
  const showStatus = !['ok', 'empty', 'unavailable', 'unknown'].includes(code);
  return `<div class="today-label"><div class="label"><span>${title}</span>${showStatus ? `<span class="today-status">${esc(shortStatus(code))}</span>` : ''}</div></div>`;
}
function sourceFact(title, source, zone, extraFacts = []) {
  const code = source?.status || 'unknown';
  const updated = source?.as_of ? localTime(source.as_of, zone) : ui('未同步');
  return `${title}: ${shortStatus(code)} · ${updated}${source?.error ? ' · ' + source.error : ''}${extraFacts.length ? ' · ' + extraFacts.join('；') : ''}`;
}
function missing(s, fallbackText = '') {
  if (fallbackText) return `<p class="empty-line">${esc(fallbackText)}</p>`;
  const detail = s?.error || (s?.gaps || []).join('；');
  return `<p class="empty-line">${esc(detail || ui('暂未启用此数据源。'))}</p>`;
}
const button = (kind, id, title, sub) => `<button class="item" data-act="today-open" data-kind="${esc(kind)}" data-id="${esc(id)}"><span class="t"><b>${esc(title)}</b><span>${esc(sub)}</span></span></button>`;
export function todayHTML(model = {}, state = {}, ring) {
  const {tasks, waiting, schedule, feed, goals, morning} = model;
  const taskRows = ['overdue', 'today'].flatMap(group => (tasks?.[group] || []).map(t => ({...t, group})));
  const nTodo = known(tasks) && ['upcoming_count','undated_count','snoozed_count'].every(k=>Number.isInteger(tasks[k])) ? taskRows.length + ['upcoming_count','undated_count','snoozed_count'].reduce((n,k) => n + (Number.isInteger(tasks[k]) ? tasks[k] : 0),0) : null;
  const feedBrief = known(feed) && Number.isInteger(feed.unread_count) && feed.unread_count > 0
    ? `${feed.unread_count}${ui(' 条新内容')}`
    : ui('暂无新内容');
  const todoBrief = nTodo != null && nTodo > 0
    ? `${nTodo}${ui(' 件待办')}`
    : ui('今日暂无待办');
  let h = `<div class="date">${esc(model.date || '')}${model.weekday ? ' ' + esc(weekdayText(model.weekday)) : ''}</div><p class="brief">${feedBrief} · ${todoBrief}</p>`;
  h += label(ui('昨夜刷到'), feed, model.timezone);
  if (!known(feed)) h += missing(feed, ui('暂未开启资讯订阅。'));
  else {
    h += (feed.items || []).map(f => `<button class="item" data-act="feed" data-id="${esc(f.content_id)}">${f.unread ? ui('<i class="unread" aria-label="未读"></i>') : '<i class="unread read"></i>'}<span class="t"><b>${esc(f.title)}</b><span>${esc(f.provider || f.src)} · ${esc(localTime(f.published_at,model.timezone))}</span></span></button>`).join('') || `<p class="empty-line">${feed.unread_count ? ui('未读 ') + esc(feed.unread_count) + ui(' 条') : ui('暂无新内容。')}</p>`;
    if (feed.items?.length) h += ui('<button class="linkish" data-act="mark-read">全部已读</button>');
  }
  h += label(ui('要盯着的'), tasks, model.timezone);
  if (!known(tasks)) h += missing(tasks, ui('暂无待办任务。'));
  else {
    h += (state.allTasks ? taskRows : taskRows.slice(0,3)).map(t => button('task',t.task_id,t.title,`${t.group === 'overdue' ? ui('逾期') : ui('今天到期')} · ${localTime(t.due_at,model.timezone)} · ${shortStatus(t.status)}`)).join('') || ui('<p class="empty-line">今天没有到期或逾期任务。</p>');
    const extraTaskParts = [
      tasks.upcoming_count > 0 ? `${ui("未来")} ${tasks.upcoming_count}` : '',
      tasks.undated_count > 0 ? `${ui("无日期")} ${tasks.undated_count}` : '',
      tasks.snoozed_count > 0 ? `${ui("暂缓")} ${tasks.snoozed_count}` : '',
    ].filter(Boolean);
    if (extraTaskParts.length) h += `<p class="d-meta">${esc(extraTaskParts.join(' · '))}</p>`;
    if (taskRows.length > 3) h += `<button class="linkish" data-act="today-more-tasks">${state.allTasks ? ui('收起') : ui('还有 ') + (taskRows.length-3) + ui(' 件')}</button>`;
  }
  const waitingItems = known(waiting) ? ['overdue','quiet','received'].flatMap(group => (waiting[group] || []).map(w => ({...w, group}))) : [];
  const waitingCounts = known(waiting) ? (waiting.waiting_count || 0) + (waiting.needs_more_count || 0) : 0;
  if (waitingItems.length || waitingCounts > 0) {
    h += label(ui('等待回复'), waiting, model.timezone);
    h += waitingItems.map(w => button('waiting',w.waiting_id,w.subject,`${w.counterparty || ''} · ${shortStatus(w.status)} · ${localTime(w.expect_by,model.timezone)} · ${shortStatus(w.group)}`)).join('') || ui('<p class="empty-line">没有需关注的回复。</p>');
    const extraWait = [
      waiting.waiting_count > 0 ? `${ui("等待")} ${waiting.waiting_count}` : '',
      waiting.needs_more_count > 0 ? `${ui("待补充")} ${waiting.needs_more_count}` : '',
    ].filter(Boolean);
    if (extraWait.length) h += `<p class="d-meta">${esc(extraWait.join(' · '))}</p>`;
  } else {
    h += `<div class="today-label" data-waiting-empty hidden><div class="label"><span>${ui('等待回复')}</span></div></div>`;
  }
  h += label(ui('日程与每日计划'), schedule, model.timezone);
  if (!known(schedule)) h += missing(schedule, ui('今天暂无固定日程。'));
  const schedItems = (schedule?.today_commitments || []).map(e => button('event',e.event_id,e.title,`${localTime(e.starts_at,model.timezone)} → ${localTime(e.ends_at,model.timezone)} · ${shortStatus(e.status)}`)).join('') +
    (schedule?.today_work || []).map(p => button('day_plan',p.plan_id,p.title,`${p.plan_date} · ${p.minutes ?? 0} ${ui("分钟")}${p.estimate_assumed ? ui('（默认估时）') : ''} · ${shortStatus(p.status)}`)).join('');
  h += schedItems || (known(schedule) ? ui('<p class="empty-line">今天暂无固定日程。</p>') : '');
  h += scheduleNotices(schedule);
  h += ui('<button class="linkish" data-act="today-schedule">管理日程与计划</button>');
  h += label(ui('在推进的'), goals, model.timezone);
  if (!known(goals)) h += missing(goals, ui('暂无进行中的目标。'));
  else {
    const items = goals.items || [];
    h += (state.allGoals ? items : items.slice(0,2)).map(g => `<button class="item" data-act="goal" data-id="${esc(g.goal_id)}">${ring && Array.isArray(g.steps) && g.steps.length ? ring({steps:g.steps.map(s => [s.title,s.done === true])}) : ''}<span class="t"><b>${esc(g.title)}</b><span>${g.remaining_steps != null ? `${ui("还差")} ${esc(g.remaining_steps)} ${ui("步")}` : ''}${g.sub ? (g.remaining_steps != null ? ' · ' : '') + esc(g.sub) : ''}</span></span></button>`).join('') || ui('<p class="empty-line">暂无进行中的目标。</p>');
    if (items.length > 2) h += `<button class="linkish" data-act="today-more-goals">${state.allGoals ? ui('收起') : ui('还有 ') + (items.length-2) + ui(' 个')}</button>`;
  }
  h += ui('<button class="linkish" data-act="new-goal">新建目标</button>');
  if (known(morning)) {
    h += label(ui('早报'), morning, model.timezone);
    const job = morning.job || {};
    const sched = typeof job.schedule === 'object' ? (job.schedule?.cron || job.schedule?.expr || '') : (job.schedule || '');
    const parts = [
      sched || ui('未设置排程'),
      job.timezone || '',
      job.enabled == null ? '' : (job.enabled ? ui('已启用') : ui('已停用')),
      (job.next_run_at || job.next_run) ? `${ui("下次")} ${localTime(job.next_run_at || job.next_run, model.timezone)}` : '',
    ].filter(Boolean);
    h += button('job',morning.job_id,job.name || ui('早报'),parts.join(' · '));
    if (job.last_output != null) h += `<p class="d-p">${esc(job.last_output)}</p>`;
  }
  const allFacts = [
    sourceFact(ui('资讯'), feed, model.timezone),
    sourceFact(ui('待办'), tasks, model.timezone),
    sourceFact(ui('日程'), schedule, model.timezone),
    sourceFact(ui('目标'), goals, model.timezone),
    ...(morning?.error ? [sourceFact(ui('早报'), morning, model.timezone)] : []),
  ];
  return h + `<details class="today-source today-source-foot"><summary>${ui('数据同步详情')}</summary><p>${allFacts.map(esc).join('<br>')}</p></details>` + ui('<button class="linkish" data-act="today-refresh">刷新今天</button>');
}

export function scheduleNotices(schedule) {
  if (!schedule) return '';
  const notices = ['unfinished_yesterday','unplaced','lock_conflicts','changed_locked_days'].map(key => {
    const names = {unfinished_yesterday:ui('过去未完成'),unplaced:ui('未安排'),lock_conflicts:ui('锁定冲突'),changed_locked_days:ui('重排日期')};
    const rows = schedule[key];
    return rows?.length ? `<div class="d-h">${names[key]}</div>${rows.map(r => `<p class="d-p">${esc(typeof r === 'string' ? r : JSON.stringify(r))}</p>`).join('')}` : '';
  }).join('');
  const lastRun = schedule.last_plan_run?.started_at
    ? `<p class="d-meta" data-plan-run-id="${esc(schedule.last_plan_run?.plan_run_id)}">${ui("最近规划")} ${esc(localTime(schedule.last_plan_run.started_at))}</p>`
    : '';
  return notices + lastRun;
}
const field = (name, title, value = '', type = 'text', placeholder = '') => `<div class="field"><label>${title}<input name="${name}" type="${type}" value="${esc(value)}"${placeholder ? ` placeholder="${esc(placeholder)}"` : ''} required></label></div>`;
export function scheduleHTML(response, calendar, error, zone) {
  const data = response?.data || {};
  let h = `<div class="d-title">${ui("日程与每日计划")}</div><p class="d-meta">${stamp(response, zone)}</p>`;
  if (error) h += `<p class="err" role="alert">${esc(error)}</p>`;
  if (!response || !known(response)) h += missing(response);
  h += (data.commitments || []).map(e => `${button('event',e.event_id,e.title,`${localTime(e.starts_at,zone)} → ${localTime(e.ends_at,zone)} · ${shortStatus(e.status)}`)}<div class="today-actions"><button class="linkish" data-act="today-confirm" data-id="${esc(e.event_id)}" data-version="${esc(e.version)}">${ui("确认")}</button><button class="linkish" data-act="today-cancel" data-id="${esc(e.event_id)}" data-version="${esc(e.version)}">${ui("取消")}</button></div>`).join('');
  for (const [date, plans] of Object.entries(data.day_plans || {})) {
    h += `<div class="d-h">${esc(date)} · ${ui("分钟预算")}</div>` + plans.map(p => `${button('day_plan',p.plan_id,p.title,`${p.minutes} ${ui("分钟")} · ${shortStatus(p.status)}${p.due_at ? ` · ${ui("截止")} ${p.due_at}` : ''}`)}<button class="linkish" data-act="today-move-form" data-id="${esc(p.task_id)}" data-date="${esc(p.plan_date)}">${ui("移动到其他日期")}</button>`).join('');
  }
  h += scheduleNotices(data);
  for (const p of data.unfinished_yesterday || []) h += `<button class="linkish" data-act="today-move-form" data-id="${esc(p.task_id)}" data-date="${esc(p.plan_date)}">${ui("移动")} ${esc(p.title)}${ui("（")}${esc(p.plan_date)}${ui("）")}</button>`;
  h += `<div class="d-h">${ui("记录固定日程")}</div><form class="today-form" data-today-form="record_event">${field('title',ui('事项'),'','text',ui('例如：项目周会'))}${field('starts_at',ui('开始时间'),'','text','2026-12-08T10:00+08:00')}${field('ends_at',ui('结束时间'),'','text','2026-12-08T11:00+08:00')}<div class="field"><label>${ui("类型")}<select name="kind"><option value="FIXED">${ui("固定")}</option><option value="SEMI_FIXED">${ui("半固定")}</option></select></label></div><button class="primary" type="submit">${ui("记录")}</button></form><div class="d-h">${ui("规划每日分钟预算")}</div><form class="today-form" data-today-form="plan_schedule">${field('horizon_days',ui('规划天数'),14,'number')}<button class="primary" type="submit">${ui("规划")}</button></form>`;
  const calSummary = !calendar
    ? ui('尚未读取日历同步状态')
    : [
        calendar.synced_at ? `${ui('最近同步')} ${localTime(calendar.synced_at, zone)}` : '',
        Array.isArray(calendar.events) ? `${calendar.events.length} ${ui('条日程')}` : '',
        calendar.message || calendar.summary || '',
      ].filter(Boolean).join(' · ') || ui('已连接日历投影');
  const calState = projectionStatus(calendar);
  const calStateLabel = calState === 'unknown' && !calendar ? ui('未同步') : shortStatus(calState);
  h += `<div class="d-h">${ui("日历投影")} · ${esc(calStateLabel)}</div><p class="d-p">${esc(calSummary)}</p><div class="today-actions"><button class="linkish" data-act="today-calendar-read">${ui("读取状态")}</button><button class="primary" data-act="today-calendar-reconcile">${ui("同步日历")}</button></div>`;
  return h;
}
export function moveHTML(taskId, date) {
  return `<div class="d-title">${ui("移动每日计划")}</div><p class="d-meta">${ui("任务")} ${esc(taskId)}</p><form data-today-form="move_day_plan">${field('task_id',ui('任务 ID'),taskId)}${field('from_date',ui('原日期'),date,'date')}${field('to_date',ui('目标日期'),'','date')}<button class="primary" type="submit">${ui("移动")}</button></form>`;
}
