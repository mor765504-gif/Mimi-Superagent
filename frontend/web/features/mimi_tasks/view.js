import {translator} from '../../shared/i18n.js';
import {renderRuntimeConsole} from '../../shared/workshop/monitor.js';
export const copy = {
  "待办": [
    "待办",
    "Task"
  ],
  "等待回复": [
    "等待回复",
    "Waiting for reply"
  ],
  "日程追踪": [
    "日程追踪",
    "Schedule tracking"
  ],
  "续费提醒": [
    "续费提醒",
    "Renewal reminder"
  ],
  "无截止日期": [
    "无截止日期",
    "No due date"
  ],
  "稍后至 ": [
    "稍后至 ",
    "Snoozed until "
  ],
  "对方未记录": [
    "对方未记录",
    "No counterparty recorded"
  ],
  "渠道未记录": [
    "渠道未记录",
    "No channel recorded"
  ],
  "期待 ": [
    "期待 ",
    "Expected "
  ],
  "追踪已处理": [
    "追踪已处理",
    "Tracking handled"
  ],
  "待关注": [
    "待关注",
    "Needs attention"
  ],
  "续费日期未知": [
    "续费日期未知",
    "Renewal date unknown"
  ],
  "来源 ": [
    "来源 ",
    "Source "
  ],
  "正在读取待办": [
    "正在读取待办",
    "Loading tasks…"
  ],
  "都处理完了。": [
    "都处理完了。",
    "All handled."
  ],
  "恢复": [
    "恢复",
    "Restore"
  ],
  "处理": [
    "处理",
    "Handle"
  ],
  "操作与详情": [
    "操作与详情",
    "Actions and details"
  ],
  "收起": [
    "收起",
    "Show less"
  ],
  "刷新待办": [
    "刷新待办",
    "Refresh tasks"
  ],
  "记录等待回复": [
    "记录等待回复",
    "Record waiting reply"
  ],
  "等待事项": [
    "等待事项",
    "Subject"
  ],
  "对方": [
    "对方",
    "Counterparty"
  ],
  "渠道": [
    "渠道",
    "Channel"
  ],
  "期待日期（日期或带时区的时间）": [
    "期待日期（日期或带时区的时间）",
    "Expected date (date or time with timezone)"
  ],
  "记录": [
    "记录",
    "Record"
  ],
  "核对最新状态并结束上次重试": [
    "核对最新状态并结束上次重试",
    "Read latest state and end previous retry"
  ],
  "稍后至（日期或带时区的时间）": [
    "稍后至（日期或带时区的时间）",
    "Snooze until (date or time with timezone)"
  ],
  "稍后": [
    "稍后",
    "Snooze"
  ],
  "改期（留空清除截止日期）": [
    "改期（留空清除截止日期）",
    "Reschedule (leave empty to clear due date)"
  ],
  "改期": [
    "改期",
    "Reschedule"
  ],
  "继续等待": [
    "继续等待",
    "Keep waiting"
  ],
  "还需补充": [
    "还需补充",
    "Needs more information"
  ],
  "已收到": [
    "已收到",
    "Received"
  ],
  "勾选表示这条日程追踪已处理；会议安排保留。": [
    "勾选表示这条日程追踪已处理；会议安排保留。",
    "Checking marks this tracking item as handled. The meeting remains scheduled."
  ],
  "勾选会暂停这条提醒，取消勾选会恢复提醒。付款与续费事实需另行记录。": [
    "勾选会暂停这条提醒，取消勾选会恢复提醒。付款与续费事实需另行记录。",
    "Checking pauses this reminder; unchecking resumes it. Record payments and renewals separately."
  ],
  "waiting": [
    "等待中",
    "Waiting"
  ],
  "needs_more": [
    "还需补充",
    "Needs more information"
  ],
  "received": [
    "已收到",
    "Received"
  ],
  "done": [
    "已完成",
    "Done"
  ],
  "cancelled": [
    "已取消",
    "Cancelled"
  ],
  "open": [
    "未完成",
    "Open"
  ],
  "completed": [
    "已完成",
    "Completed"
  ],
  "overdue": [
    "已逾期",
    "Overdue"
  ],
  "quiet": [
    "暂无进展",
    "No recent activity"
  ],
  "confirmed": [
    "已确认",
    "Confirmed"
  ],
  "active": [
    "启用中",
    "Active"
  ],
  "paused": [
    "已暂停",
    "Paused"
  ]
};
copy.more = [n=>`还有 ${n} 件`,n=>`${n} more items`];
copy.reminderLead = [n=>`提前 ${n} 天`,n=>`${n} days in advance`];
copy.policyOnly = ['仅提醒策略','reminder policy only'];
copy.since = ['开始','Since'];
copy.lastEvent = ['最近进展','Latest update'];
copy["要盯着的"] = ["要盯着的", "Tasks to track"];
copy["已保存并回读"] = ["已保存并回读", "Saved and read back"];
copy["version_conflict"] = ["条目已在别处更新；已回读最新状态，请核对后重试。", "Item changed elsewhere. Latest state read back; review before retrying."];
copy["not_applied"] = ["未应用；已回读最新状态。", "Not applied; latest state read back."];
copy["already_recorded"] = ["已记录", "Already recorded"];
copy["先确认上次操作结果，再修改请求"] = ["先确认上次操作结果，再修改请求", "Confirm the previous result before changing this request."];
copy["条目已变化，请刷新"] = ["条目已变化，请刷新", "Item changed. Please refresh."];
copy["新建待办"] = ["新建待办", "New task"];
copy["任务名称"] = ["任务名称", "Task name"];
copy["保存"] = ["保存", "Save"];
copy["取消"] = ["取消", "Cancel"];
copy["输入任务名称"] = ["输入任务名称", "Enter task name"];
copy["等待回复的事项"] = ["等待回复的事项", "What are you waiting on?"];
copy["联系人或团队"] = ["联系人或团队（可选）", "Person or team (optional)"];
copy["如 微信 / 邮件 / 飞书"] = ["如 微信 / 邮件 / 飞书（可选）", "e.g. Email / WeChat (optional)"];
copy["期待日期（可选）"] = ["期待日期（可选）", "Expected date (optional)"];
copy["如 2026-12-10"] = ["如 2026-12-10", "e.g. 2026-12-10"];
copy["更新于 "] = ["更新于 ", "Updated "];
copy["request_conflict"] = ["请求与上次不同；请先核对最新状态。", "Request differs from the previous request. Read latest state before retrying."];
copy["not_found"] = ["条目已不存在。", "Item no longer exists."];
copy["deleted"] = ["条目已删除。", "Item was deleted."];
copy["invalid_title"] = ["请填写任务名称。", "Enter a task name."];
copy["unknownResult"] = ["操作结果未知；请核对最新状态，重试会复用原请求。", "Outcome unknown. Read latest state; retries reuse the original request."];
copy["Invalid tracking read"] = ["待办回读格式有误", "Invalid tracking read"];
copy["Invalid domain receipt"] = ["操作回执格式有误", "Invalid domain receipt"];
copy["Invalid task action"] = ["无效的待办操作", "Invalid task action"];
copy["Invalid waiting action"] = ["无效的等待操作", "Invalid waiting action"];
copy["Unsupported tracking action"] = ["不支持的追踪操作", "Unsupported tracking action"];
copy["Unknown task operation"] = ["未知的待办操作", "Unknown task operation"];
export const text = translator(copy);
export const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const time = value => {
  if (!value || /^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const parsed=new Date(value);
  if (!Number.isFinite(parsed.getTime())) return value;
  return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(parsed);
};
const names = {task:'待办',waiting:'等待回复',event:'日程追踪',subscription:'续费提醒'};
export function subtitle(item) {
  const r = item.record;
  if (item.domain === 'task') return [r.due_at || text("无截止日期"),r.snoozed_until && text("稍后至 ")+time(r.snoozed_until),text(r.status)].filter(Boolean).join(' · ');
  if (item.domain === 'waiting') return [r.counterparty || text("对方未记录"),r.channel || text("渠道未记录"),text(r.status),text(item.group),r.expect_by && text("期待 ")+time(r.expect_by)].filter(Boolean).join(' · ');
  if (item.domain === 'event') return `${time(r.starts_at)} · ${item.done ? text("追踪已处理") : text("待关注")} · ${text(r.status)}`;
  return [time(item.renewal_at) || text('续费日期未知'), r.lead_days != null ? text('reminderLead', r.lead_days) : null, `${text(r.status)} (${text('policyOnly')})`].filter(Boolean).join(' · ');
}
export function renderTracking(client, state) {
  const all = client.items, rows = state.expanded ? all : all.slice(0,3);
  let h = `<div data-mimi-tasks-content>`;
  if (client.asOf) h += `<p class="d-meta">${esc(text("更新于 ") + time(client.asOf))}</p>`;
  else if (!state.loaded) h += `<p class="d-meta">${esc(text("正在读取待办"))}</p>`;
  if (state.error) h += `<p class="err" role="alert">${esc(text(state.error))}</p>`;
  if (state.unknown) h += `<p class="err" role="status">${text("unknownResult")}</p>`;
  if (state.loaded && all.every(item=>item.done) && !state.error) h += `<p class="empty-line">${text("都处理完了。")}</p>`;
  h += rows.map(t => `<div class="item ${t.done?'done':''}" data-track-row="${esc(t.id)}"><button class="chk ${t.done?'on':''}" data-act="track" data-id="${esc(t.id)}" role="checkbox" aria-checked="${t.done}" aria-label="${t.done?text("恢复"):text("处理")} ${esc(t.title)}" ${client.isPending(t.id)?'disabled aria-busy="true"':''}>${t.done?'<svg class="ico s" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4 10-10" fill="none" stroke="currentColor" stroke-width="2"/></svg>':''}</button><span class="t"><b>${esc(t.title)}</b><span>${esc(text(names[t.domain]))} · ${esc(subtitle(t))}</span><button class="linkish" data-act="track-details" data-id="${esc(t.id)}">${text("操作与详情")}</button></span></div>${state.detail===t.id ? details(t,state) : ''}`).join('');
  h += `<div class="today-actions">`;
  if (all.length>3) h += `<button class="linkish" data-act="more-track">${state.expanded?text("收起"):text('more',all.length-3)}</button>`;
  h += `<button class="linkish" data-act="tracking-refresh">${text("刷新待办")}</button><button class="linkish" data-act="waiting-new">${text("记录等待回复")}</button>`;
  h += `<button class="linkish" data-act="task-new">${text('新建待办')}</button></div>`;
  const retryBtn = (intentId) => (state.unknown || state.error) ? `<button type="button" class="linkish" data-act="tracking-confirm-read" data-id="${esc(intentId)}">${text('核对最新状态并结束上次重试')}</button>` : '';
  if (state.newTask) h += `<form class="today-form" data-tracking-form="record_task"><div class="field"><label>${text('任务名称')}<input name="title" placeholder="${esc(text('输入任务名称'))}" value="${esc(state.taskDraft?.title || '')}" required></label></div><div class="today-actions"><button class="primary" type="submit">${text('保存')}</button><button type="button" class="linkish" data-act="task-new">${text('取消')}</button>${retryBtn('new-task')}</div></form>`;
  if (state.newWaiting) h += `<form class="today-form" data-tracking-form="record_waiting"><div class="field"><label>${text("等待事项")}<input name="subject" placeholder="${esc(text('等待回复的事项'))}" value="${esc(state.waitingDraft?.subject || '')}" required></label></div><div class="field"><label>${text("对方")}<input name="counterparty" placeholder="${esc(text('联系人或团队'))}" value="${esc(state.waitingDraft?.counterparty || '')}"></label></div><div class="field"><label>${text("渠道")}<input name="channel" placeholder="${esc(text('如 微信 / 邮件 / 飞书'))}" value="${esc(state.waitingDraft?.channel || '')}"></label></div><div class="field"><label>${text("期待日期（可选）")}<input name="expect_by" placeholder="${esc(text('如 2026-12-10'))}" value="${esc(state.waitingDraft?.expect_by || '')}"></label></div><div class="today-actions"><button class="primary" type="submit">${text("记录")}</button><button type="button" class="linkish" data-act="waiting-new">${text('取消')}</button>${retryBtn('new-waiting')}</div></form>`;
  h += renderRuntimeConsole(state.consoleSnapshot ?? null, {
    open: state.consoleOpen === true,
    actionMode: 'console',
    pending: state.consolePending ?? null,
    events: state.consoleEvents ?? [],
    unavailableReason: state.consoleReason ?? null,
    error: state.consoleError ?? null,
  });
  return h + '</div>';
}
function details(t,state) {
  let h = `<div class="d-meta">${esc(text(names[t.domain]))} · ${esc(text(t.record.status))}</div>`;
  if (t.domain === 'task' && !t.done) h += `<form data-tracking-form="snooze" data-id="${esc(t.id)}"><div class="field"><label>${text("稍后至（日期或带时区的时间）")}<input name="value" value="${esc(state.drafts[t.id+':snooze'] || '')}" required></label></div><button class="primary" type="submit">${text("稍后")}</button></form><form data-tracking-form="reschedule_task" data-id="${esc(t.id)}"><div class="field"><label>${text("改期（留空清除截止日期）")}<input name="value" value="${esc(state.drafts[t.id+':reschedule_task'] ?? t.record.due_at ?? '')}"></label></div><button class="primary" type="submit">${text("改期")}</button></form>`;
  if (t.domain === 'task') h += `<form data-tracking-form="update_task" data-id="${esc(t.id)}"><div class="field"><label>${text('任务名称')}<input name="value" value="${esc(state.drafts[t.id+':update_task'] ?? t.title)}" required></label></div><button class="primary" type="submit">${text('保存')}</button></form>`;
  if (t.domain === 'waiting') h += `<p class="d-meta">${text('since')} ${esc(time(t.record.since))} · ${text('lastEvent')} ${esc(time(t.record.last_event_at))}</p>`;
  if (t.domain === 'waiting') h += `<div class="d-meta">${['waiting','needs_more','received'].map(status=>`<button class="linkish" data-act="waiting-status" data-id="${esc(t.id)}" data-status="${status}">${({waiting:text("继续等待"),needs_more:text("还需补充"),received:text("已收到")})[status]}</button>`).join('')}</div>`;
  if (t.domain === 'event') h += `<p class="d-p">${text("勾选表示这条日程追踪已处理；会议安排保留。")}</p>`;
  if (t.domain === 'subscription') h += `<p class="d-p">${text("勾选会暂停这条提醒，取消勾选会恢复提醒。付款与续费事实需另行记录。")}</p>`;
  return h + `<button class="linkish" data-act="tracking-confirm-read" data-id="${esc(t.id)}">${text("核对最新状态并结束上次重试")}</button>`;
}
