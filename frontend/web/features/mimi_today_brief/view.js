import {projectionStatus} from '../../shared/tracking/schedule.js';
export const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function localTime(value, zone = '+08:00') {
  if (!value) return 'unknown';
  if (/^\d{4}-\d\d-\d\d$/.test(value)) return value;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return String(value);
  const offset = /^([+-])(\d\d):(\d\d)$/.exec(zone || '');
  if (offset) {
    const minutes = (Number(offset[2])*60+Number(offset[3]))*(offset[1] === '+' ? 1 : -1);
    return new Date(date.getTime()+minutes*60000).toISOString().slice(0,16).replace('T',' ')+' '+zone;
  }
  try { return new Intl.DateTimeFormat('zh-CN',{timeZone:zone,dateStyle:'short',timeStyle:'short',hourCycle:'h23'}).format(date)+' '+zone; }
  catch { return String(value); }
}
const known = s => s && ['ok', 'empty'].includes(s.status);
const stamp = s => `来源 ${esc(s?.as_of || 'unknown')}${s?.version != null ? ' · 版本 ' + esc(s.version) : ''}`;
function label(title, source) { return `<div class="label"><span>${title}</span><small>${esc(source?.status || 'unknown')} · ${stamp(source)}</small></div>`; }
function missing(s) { return `<p class="empty-line">${esc(s?.status || 'unknown')} · ${esc(s?.error || (s?.gaps || []).join('；') || '来源状态未知')}</p>`; }
const button = (kind, id, title, sub) => `<button class="item" data-act="today-open" data-kind="${esc(kind)}" data-id="${esc(id)}"><span class="t"><b>${esc(title)}</b><span>${esc(sub)}</span></span></button>`;
export function todayHTML(model = {}, state = {}, ring) {
  const {tasks, waiting, schedule, feed, goals, morning} = model;
  const taskRows = ['overdue', 'today'].flatMap(group => (tasks?.[group] || []).map(t => ({...t, group})));
  const nTodo = known(tasks) && ['upcoming_count','undated_count','snoozed_count'].every(k=>Number.isInteger(tasks[k])) ? taskRows.length + ['upcoming_count','undated_count','snoozed_count'].reduce((n,k) => n + (Number.isInteger(tasks[k]) ? tasks[k] : 0),0) : null;
  let h = `<div class="date">${esc(model.date || '日期 unknown')} ${esc(model.weekday)} · ${esc(model.timezone || '时区 unknown')}</div><p class="brief">${known(feed) && Number.isInteger(feed.unread_count) ? feed.unread_count + ' 条新内容' : '新内容 unknown'} · ${nTodo == null ? '待办 unknown' : nTodo + ' 件要盯'}</p>`;
  h += label('昨夜刷到', feed);
  if (!known(feed)) h += missing(feed);
  else {
    h += (feed.items || []).map(f => `<button class="item" data-act="feed" data-id="${esc(f.content_id)}">${f.unread ? '<i class="unread" aria-label="未读"></i>' : '<i class="unread read"></i>'}<span class="t"><b>${esc(f.title)}</b><span>${esc(f.provider || f.src)} · ${esc(f.published_at)}</span></span></button>`).join('') || `<p class="empty-line">${feed.unread_count === 0 ? '没有新内容。' : '未读 ' + esc(feed.unread_count ?? 'unknown') + ' 条 · 内容列表未提供'}</p>`;
    if (feed.items?.length) h += '<button class="linkish" data-act="mark-read">全部已读</button>';
  }
  h += label('要盯着的', tasks);
  if (!known(tasks)) h += missing(tasks);
  else {
    h += (state.allTasks ? taskRows : taskRows.slice(0,3)).map(t => button('task',t.task_id,t.title,`${t.group === 'overdue' ? '逾期' : '今天到期'} · ${localTime(t.due_at,model.timezone)} · ${t.status || 'unknown'}`)).join('') || '<p class="empty-line">今天没有到期或逾期任务。</p>';
    h += `<p class="d-meta">未来 ${esc(tasks.upcoming_count ?? 'unknown')} · 无日期 ${esc(tasks.undated_count ?? 'unknown')} · 暂缓 ${esc(tasks.snoozed_count ?? 'unknown')}</p>`;
    if (taskRows.length > 3) h += `<button class="linkish" data-act="today-more-tasks">${state.allTasks ? '收起' : '还有 ' + (taskRows.length-3) + ' 件'}</button>`;
  }
  h += label('等待回复', waiting);
  if (!known(waiting)) h += missing(waiting);
  else {
    h += ['overdue','quiet','received'].flatMap(group => (waiting[group] || []).map(w => button('waiting',w.waiting_id,w.subject,`${w.counterparty || ''} · ${w.status || 'unknown'} · ${localTime(w.expect_by,model.timezone)} · ${group}`))).join('') || '<p class="empty-line">没有需关注的回复。</p>';
    h += `<p class="d-meta">等待 ${esc(waiting.waiting_count ?? 'unknown')} · 待补充 ${esc(waiting.needs_more_count ?? 'unknown')}</p>`;
  }
  h += label('固定安排与每日计划', schedule);
  if (!known(schedule)) h += missing(schedule);
  h += (schedule?.today_commitments || []).map(e => button('event',e.event_id,e.title,`${localTime(e.starts_at,model.timezone)} → ${localTime(e.ends_at,model.timezone)} · ${e.status}`)).join('');
  h += (schedule?.today_work || []).map(p => button('day_plan',p.plan_id,p.title,`${p.plan_date} · ${p.minutes ?? 'unknown'} 分钟${p.estimate_assumed ? '（默认估时）' : ''} · ${p.status}`)).join('');
  h += scheduleNotices(schedule);
  h += '<button class="linkish" data-act="today-schedule">日程与每日计划</button>';
  h += label('在推进的', goals) + '<button class="linkish" data-act="new-goal">新建</button>';
  if (!known(goals)) h += missing(goals);
  else {
    const items = goals.items || [];
    h += (state.allGoals ? items : items.slice(0,2)).map(g => `<button class="item" data-act="goal" data-id="${esc(g.goal_id)}">${ring && Array.isArray(g.steps) && g.steps.length ? ring({steps:g.steps.map(s => [s.title,s.done === true])}) : ''}<span class="t"><b>${esc(g.title)}</b><span>还差 ${esc(g.remaining_steps ?? 'unknown')} 步 · ${esc(g.sub || '')}</span></span></button>`).join('') || '<p class="empty-line">没有进行中的目标。</p>';
    if (items.length > 2) h += `<button class="linkish" data-act="today-more-goals">${state.allGoals ? '收起' : '还有 ' + (items.length-2) + ' 个'}</button>`;
  }
  h += label('早报', morning);
  if (!known(morning)) h += missing(morning);
  else {
    const job = morning.job || {};
    h += button('job',morning.job_id,job.name || '早报',`${typeof job.schedule === 'object' ? JSON.stringify(job.schedule) : job.schedule || '排程 unknown'} · ${job.timezone || '时区 unknown'} · ${job.enabled == null ? '启停 unknown' : job.enabled ? '已启用' : '已停用'} · 下次 ${job.next_run_at || job.next_run || 'unknown'}`);
    if (job.last_output != null) h += `<p class="d-p">${esc(job.last_output)}</p>`;
  }
  return h + '<button class="linkish" data-act="today-refresh">刷新今天</button>';
}

export function scheduleNotices(schedule) {
  if (!schedule) return '';
  return ['unfinished_yesterday','unplaced','lock_conflicts','changed_locked_days'].map(key => {
    const names = {unfinished_yesterday:'过去未完成',unplaced:'未安排',lock_conflicts:'锁定冲突',changed_locked_days:'重排日期'};
    const rows = schedule[key];
    return rows?.length ? `<div class="d-h">${names[key]}</div>${rows.map(r => `<p class="d-p">${esc(typeof r === 'string' ? r : JSON.stringify(r))}</p>`).join('')}` : '';
  }).join('') + `<p class="d-meta" data-plan-run-id="${esc(schedule.last_plan_run?.plan_run_id)}">最近规划 ${esc(schedule.last_plan_run ? schedule.last_plan_run.started_at || 'unknown' : 'unknown')}</p>`;
}
const field = (name, title, value = '', type = 'text') => `<div class="field"><label>${title}<input name="${name}" type="${type}" value="${esc(value)}" required></label></div>`;
export function scheduleHTML(response, calendar, error, zone) {
  const data = response?.data || {};
  let h = `<div class="d-title">日程与每日计划</div><p class="d-meta">${stamp(response)}</p>`;
  if (error) h += `<p class="err" role="alert">${esc(error)}</p>`;
  if (!response || !known(response)) h += missing(response);
  h += (data.commitments || []).map(e => `${button('event',e.event_id,e.title,`${localTime(e.starts_at,zone)} → ${localTime(e.ends_at,zone)} · ${e.status}`)}<button class="linkish" data-act="today-confirm" data-id="${esc(e.event_id)}" data-version="${esc(e.version)}">确认</button><button class="linkish" data-act="today-cancel" data-id="${esc(e.event_id)}" data-version="${esc(e.version)}">取消</button>`).join('');
  for (const [date, plans] of Object.entries(data.day_plans || {})) {
    h += `<div class="d-h">${esc(date)} · 分钟预算</div>` + plans.map(p => `${button('day_plan',p.plan_id,p.title,`${p.minutes} 分钟 · ${p.status} · 截止 ${p.due_at || 'unknown'}`)}<button class="linkish" data-act="today-move-form" data-id="${esc(p.task_id)}" data-date="${esc(p.plan_date)}">移动到其他日期</button>`).join('');
  }
  h += scheduleNotices(data);
  for (const p of data.unfinished_yesterday || []) h += `<button class="linkish" data-act="today-move-form" data-id="${esc(p.task_id)}" data-date="${esc(p.plan_date)}">移动 ${esc(p.title)}（${esc(p.plan_date)}）</button>`;
  h += `<div class="d-h">记录固定日程</div><form data-today-form="record_event">${field('title','事项')}${field('starts_at','开始（带时区的 ISO 日期时间）')}${field('ends_at','结束（带时区的 ISO 日期时间）')}<div class="field"><label>类型<select name="kind"><option>FIXED</option><option>SEMI_FIXED</option></select></label></div><button class="primary" type="submit">记录</button></form><div class="d-h">规划每日分钟预算</div><form data-today-form="plan_schedule">${field('horizon_days','规划天数',14,'number')}<button class="primary" type="submit">规划</button></form>`;
  h += `<div class="d-h">日历投影 · ${esc(projectionStatus(calendar))}</div><p class="d-p">${esc(calendar ? JSON.stringify(calendar) : 'unknown · 尚未读取')}</p><button class="linkish" data-act="today-calendar-read">读取投影回执</button><button class="primary" data-act="today-calendar-reconcile">更新日历投影</button>`;
  return h;
}
export function moveHTML(taskId, date) {
  return `<div class="d-title">移动每日计划</div><p class="d-meta">任务 ${esc(taskId)}</p><form data-today-form="move_day_plan">${field('task_id','任务 ID',taskId)}${field('from_date','原日期',date,'date')}${field('to_date','目标日期','','date')}<button class="primary" type="submit">移动</button></form>`;
}
