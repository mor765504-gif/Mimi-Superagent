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
const stamp = s => `${ui("来源")} ${esc(s?.as_of || 'unknown')}${s?.version != null ? ui(' · 版本 ') + esc(s.version) : ''}`;
const shortStatus = value => status(value || 'unknown').replace(/ \((?:ok|empty|unknown|unavailable|stale|overdue|today|quiet|waiting|needs_more|received|done|cancelled|confirmed|tentative|planned|rejected|conflict|readback_mismatch|ready)\)$/, '');
function label(title, source, zone, extraFacts = []) {
  const code = source?.status || 'unknown';
  const updated = source?.as_of ? localTime(source.as_of, zone) : ui('未知');
  const facts = `${ui('状态')}: ${code} · ${ui('来源')}: ${source?.as_of || 'unknown'}${source?.version != null ? ' · '+ui('版本')+': '+source.version : ''}${source?.error ? ' · '+ui('错误原因')+': '+source.error : ''}${source?.gaps?.length ? ' · '+ui('缺失信息')+': '+source.gaps.join('；') : ''}${extraFacts.length ? ' · '+ui('条目状态')+': '+extraFacts.join('；') : ''}`;
  return `<div class="today-label"><div class="label"><span>${title}</span><span class="today-status">${esc(shortStatus(code))}</span></div><details class="today-source"><summary>${ui('来源详情')} · ${ui('更新')} ${esc(updated)}</summary><p>${esc(facts)}</p></details></div>`;
}
function missing(s) { return `<p class="empty-line">${esc(shortStatus(s?.status || 'unknown'))} · ${esc(s?.error || (s?.gaps || []).join('；') || ui('来源状态未知'))}</p>`; }
const button = (kind, id, title, sub) => `<button class="item" data-act="today-open" data-kind="${esc(kind)}" data-id="${esc(id)}"><span class="t"><b>${esc(title)}</b><span>${esc(sub)}</span></span></button>`;
export function todayHTML(model = {}, state = {}, ring) {
  const {tasks, waiting, schedule, feed, goals, morning} = model;
  const taskRows = ['overdue', 'today'].flatMap(group => (tasks?.[group] || []).map(t => ({...t, group})));
  const nTodo = known(tasks) && ['upcoming_count','undated_count','snoozed_count'].every(k=>Number.isInteger(tasks[k])) ? taskRows.length + ['upcoming_count','undated_count','snoozed_count'].reduce((n,k) => n + (Number.isInteger(tasks[k]) ? tasks[k] : 0),0) : null;
  let h = `<div class="date">${esc(model.date || ui('日期未知'))} ${esc(weekdayText(model.weekday))} · ${esc(model.timezone || ui('时区未知'))}</div><p class="brief">${known(feed) && Number.isInteger(feed.unread_count) ? feed.unread_count + ui(' 条新内容') : ui('新内容未知')} · ${nTodo == null ? ui('待办未知') : nTodo + ui(' 件要盯')}</p>`;
  h += label(ui('昨夜刷到'), feed, model.timezone);
  if (!known(feed)) h += missing(feed);
  else {
    h += (feed.items || []).map(f => `<button class="item" data-act="feed" data-id="${esc(f.content_id)}">${f.unread ? ui('<i class="unread" aria-label="未读"></i>') : '<i class="unread read"></i>'}<span class="t"><b>${esc(f.title)}</b><span>${esc(f.provider || f.src)} · ${esc(localTime(f.published_at,model.timezone))}</span></span></button>`).join('') || `<p class="empty-line">${feed.unread_count === 0 ? ui('没有新内容。') : ui('未读 ') + esc(feed.unread_count ?? ui('未知')) + ui(' 条 · 内容列表未提供')}</p>`;
    if (feed.items?.length) h += ui('<button class="linkish" data-act="mark-read">全部已读</button>');
  }
  h += label(ui('要盯着的'), tasks, model.timezone);
  if (!known(tasks)) h += missing(tasks);
  else {
    h += (state.allTasks ? taskRows : taskRows.slice(0,3)).map(t => button('task',t.task_id,t.title,`${t.group === 'overdue' ? ui('逾期') : ui('今天到期')} · ${localTime(t.due_at,model.timezone)} · ${shortStatus(t.status)}`)).join('') || ui('<p class="empty-line">今天没有到期或逾期任务。</p>');
    h += `<p class="d-meta">${ui("未来")} ${esc(tasks.upcoming_count ?? ui('未知'))} · ${ui("无日期")} ${esc(tasks.undated_count ?? ui('未知'))} · ${ui("暂缓")} ${esc(tasks.snoozed_count ?? ui('未知'))}</p>`;
    if (taskRows.length > 3) h += `<button class="linkish" data-act="today-more-tasks">${state.allTasks ? ui('收起') : ui('还有 ') + (taskRows.length-3) + ui(' 件')}</button>`;
  }
  h += label(ui('等待回复'), waiting, model.timezone, ['overdue','quiet','received'].flatMap(group => (waiting?.[group] || []).map(item => `${item.waiting_id}: ${item.status || 'unknown'} (${group})`)));
  if (!known(waiting)) h += missing(waiting);
  else {
    h += ['overdue','quiet','received'].flatMap(group => (waiting[group] || []).map(w => button('waiting',w.waiting_id,w.subject,`${w.counterparty || ''} · ${shortStatus(w.status)} · ${localTime(w.expect_by,model.timezone)} · ${shortStatus(group)}`))).join('') || ui('<p class="empty-line">没有需关注的回复。</p>');
    h += `<p class="d-meta">${ui("等待")} ${esc(waiting.waiting_count ?? ui('未知'))} · ${ui("待补充")} ${esc(waiting.needs_more_count ?? ui('未知'))}</p>`;
  }
  h += label(ui('固定安排与每日计划'), schedule, model.timezone);
  if (!known(schedule)) h += missing(schedule);
  h += (schedule?.today_commitments || []).map(e => button('event',e.event_id,e.title,`${localTime(e.starts_at,model.timezone)} → ${localTime(e.ends_at,model.timezone)} · ${shortStatus(e.status)}`)).join('');
  h += (schedule?.today_work || []).map(p => button('day_plan',p.plan_id,p.title,`${p.plan_date} · ${p.minutes ?? ui('未知')} ${ui("分钟")}${p.estimate_assumed ? ui('（默认估时）') : ''} · ${shortStatus(p.status)}`)).join('');
  h += scheduleNotices(schedule);
  h += ui('<button class="linkish" data-act="today-schedule">日程与每日计划</button>');
  h += label(ui('在推进的'), goals, model.timezone) + ui('<button class="linkish" data-act="new-goal">新建</button>');
  if (!known(goals)) h += missing(goals);
  else {
    const items = goals.items || [];
    h += (state.allGoals ? items : items.slice(0,2)).map(g => `<button class="item" data-act="goal" data-id="${esc(g.goal_id)}">${ring && Array.isArray(g.steps) && g.steps.length ? ring({steps:g.steps.map(s => [s.title,s.done === true])}) : ''}<span class="t"><b>${esc(g.title)}</b><span>${ui("还差")} ${esc(g.remaining_steps ?? ui('未知'))} ${ui("步")} · ${esc(g.sub || '')}</span></span></button>`).join('') || ui('<p class="empty-line">没有进行中的目标。</p>');
    if (items.length > 2) h += `<button class="linkish" data-act="today-more-goals">${state.allGoals ? ui('收起') : ui('还有 ') + (items.length-2) + ui(' 个')}</button>`;
  }
  h += label(ui('早报'), morning, model.timezone);
  if (!known(morning)) h += missing(morning);
  else {
    const job = morning.job || {};
    h += button('job',morning.job_id,job.name || ui('早报'),`${typeof job.schedule === 'object' ? JSON.stringify(job.schedule) : job.schedule || ui('排程未知')} · ${job.timezone || ui('时区未知')} · ${job.enabled == null ? ui('启停未知') : job.enabled ? ui('已启用') : ui('已停用')} · ${ui("下次")} ${localTime(job.next_run_at || job.next_run, model.timezone)}`);
    if (job.last_output != null) h += `<p class="d-p">${esc(job.last_output)}</p>`;
  }
  return h + ui('<button class="linkish" data-act="today-refresh">刷新今天</button>');
}

export function scheduleNotices(schedule) {
  if (!schedule) return '';
  return ['unfinished_yesterday','unplaced','lock_conflicts','changed_locked_days'].map(key => {
    const names = {unfinished_yesterday:ui('过去未完成'),unplaced:ui('未安排'),lock_conflicts:ui('锁定冲突'),changed_locked_days:ui('重排日期')};
    const rows = schedule[key];
    return rows?.length ? `<div class="d-h">${names[key]}</div>${rows.map(r => `<p class="d-p">${esc(typeof r === 'string' ? r : JSON.stringify(r))}</p>`).join('')}` : '';
  }).join('') + `<p class="d-meta" data-plan-run-id="${esc(schedule.last_plan_run?.plan_run_id)}">${ui("最近规划")} ${esc(localTime(schedule.last_plan_run?.started_at))}</p>`;
}
const field = (name, title, value = '', type = 'text') => `<div class="field"><label>${title}<input name="${name}" type="${type}" value="${esc(value)}" required></label></div>`;
export function scheduleHTML(response, calendar, error, zone) {
  const data = response?.data || {};
  let h = `<div class="d-title">${ui("日程与每日计划")}</div><p class="d-meta">${stamp(response)}</p>`;
  if (error) h += `<p class="err" role="alert">${esc(error)}</p>`;
  if (!response || !known(response)) h += missing(response);
  h += (data.commitments || []).map(e => `${button('event',e.event_id,e.title,`${localTime(e.starts_at,zone)} → ${localTime(e.ends_at,zone)} · ${shortStatus(e.status)}`)}<button class="linkish" data-act="today-confirm" data-id="${esc(e.event_id)}" data-version="${esc(e.version)}">${ui("确认")}</button><button class="linkish" data-act="today-cancel" data-id="${esc(e.event_id)}" data-version="${esc(e.version)}">${ui("取消")}</button>`).join('');
  for (const [date, plans] of Object.entries(data.day_plans || {})) {
    h += `<div class="d-h">${esc(date)} · ${ui("分钟预算")}</div>` + plans.map(p => `${button('day_plan',p.plan_id,p.title,`${p.minutes} ${ui("分钟")} · ${shortStatus(p.status)} · ${ui("截止")} ${p.due_at || 'unknown'}`)}<button class="linkish" data-act="today-move-form" data-id="${esc(p.task_id)}" data-date="${esc(p.plan_date)}">${ui("移动到其他日期")}</button>`).join('');
  }
  h += scheduleNotices(data);
  for (const p of data.unfinished_yesterday || []) h += `<button class="linkish" data-act="today-move-form" data-id="${esc(p.task_id)}" data-date="${esc(p.plan_date)}">${ui("移动")} ${esc(p.title)}${ui("（")}${esc(p.plan_date)}${ui("）")}</button>`;
  h += `<div class="d-h">${ui("记录固定日程")}</div><form data-today-form="record_event">${field('title',ui('事项'))}${field('starts_at',ui('开始（带时区的 ISO 日期时间）'))}${field('ends_at',ui('结束（带时区的 ISO 日期时间）'))}<div class="field"><label>${ui("类型")}<select name="kind"><option value="FIXED">${ui("固定")}</option><option value="SEMI_FIXED">${ui("半固定")}</option></select></label></div><button class="primary" type="submit">${ui("记录")}</button></form><div class="d-h">${ui("规划每日分钟预算")}</div><form data-today-form="plan_schedule">${field('horizon_days',ui('规划天数'),14,'number')}<button class="primary" type="submit">${ui("规划")}</button></form>`;
  h += `<div class="d-h">${ui("日历投影")} · ${esc(status(projectionStatus(calendar)))}</div><p class="d-p">${esc(calendar ? JSON.stringify(calendar) : ui('unknown · 尚未读取'))}</p><button class="linkish" data-act="today-calendar-read">${ui("读取投影回执")}</button><button class="primary" data-act="today-calendar-reconcile">${ui("更新日历投影")}</button>`;
  return h;
}
export function moveHTML(taskId, date) {
  return `<div class="d-title">${ui("移动每日计划")}</div><p class="d-meta">${ui("任务")} ${esc(taskId)}</p><form data-today-form="move_day_plan">${field('task_id',ui('任务 ID'),taskId)}${field('from_date',ui('原日期'),date,'date')}${field('to_date',ui('目标日期'),'','date')}<button class="primary" type="submit">${ui("移动")}</button></form>`;
}
