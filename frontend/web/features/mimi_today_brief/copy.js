import {language} from '../../shared/i18n.js';
// Only fixed source-code literals are passed here; runtime data is not translated.
const words={
 '日期未知':'Date unknown','时区未知':'Time zone unknown','新内容未知':'New content unknown','待办未知':'Tasks unknown','排程未知':'Schedule unknown','启停未知':'Enabled state unknown','来源详情':'Source details','更新':'Updated','错误原因':'Error','缺失信息':'Gaps','条目状态':'Item statuses',
 '日程与每日计划':'Schedule and daily plans','固定安排与每日计划':'Commitments and daily plans','开始（带时区的':'Start (with time zone,','结束（带时区的':'End (with time zone,','日期时间）':'date and time)','开始时间':'Start time','结束时间':'End time','更新于':'Updated','未同步':'Not synced','读取状态':'Check status','同步日历':'Sync calendar','例如：项目周会':'e.g. Weekly sync',
 '今天没有到期或逾期任务。':'No tasks due or overdue today.','没有需关注的回复。':'No replies need attention.','没有进行中的目标。':'No active goals.','来源状态未知':'Source status unknown','来源未提供标题':'No title provided',
 '来源':'Source','版本':'Version','日期':'Date','时区':'Time zone','条新内容':' new items','新内容':'New content','待办':'Tasks','件要盯':' tasks to track','昨夜刷到':'Recent content','未读':'Unread','没有新内容。':'No new content.','条':' items','内容列表未提供':'content list unavailable','全部已读':'Mark all read','要盯着的':'Tasks to track','逾期':'Overdue','今天到期':'Due today','未来':'Upcoming','无日期':'Undated','暂缓':'Snoozed','收起':'Show less','还有':'More: ','件':' items','等待回复':'Waiting for replies','等待':'Waiting','待补充':'Needs more information','分钟预算':'Minute budget','分钟':' minutes','（默认估时）':' (estimated by default)','在推进的':'In progress','新建':'New','还差':'Remaining: ','步':' steps','个':' items','早报':'Morning brief','排程':'Schedule','启停':'Enabled state','已启用':'Enabled','已停用':'Disabled','下次':'Next','刷新今天':'Refresh today','过去未完成':'Previously unfinished','未安排':'Unplaced','锁定冲突':'Lock conflicts','重排日期':'Rescheduled dates','最近规划':'Latest plan','确认':'Confirm','取消':'Cancel','截止':'Due','移动到其他日期':'Move to another date','移动每日计划':'Move daily plan','移动':'Move','任务':'Task','记录固定日程':'Record commitment','事项':'Title','开始':'Start','结束':'End','类型':'Type','记录':'Record','规划每日分钟预算':'Plan daily minute budget','规划天数':'Planning days','规划':'Plan','日历投影':'Calendar projection','尚未读取':'Not yet read','读取投影回执':'Read projection receipt','更新日历投影':'Update calendar projection','原日期':'From date','目标日期':'To date',
 '日程与摘要':'Schedule and summary','今天':'Today','未应用':'Not applied','日程重叠：':'Schedule overlap: ','已返回操作回执':' returned an operation receipt','该事项已变化，请刷新摘要':'This item changed; refresh the summary','状态':'Status','期待回复':'Expected reply','计划日期':'Plan date','启用':'Enabled','下次运行':'Next run','完成任务':'Complete task','管理日程与每日计划':'Manage schedule and daily plans',
 '（':' (','）':')','半固定':'Semi-fixed','固定':'Fixed','加载中':'Loading','不可用':'Unavailable','未知':'Unknown','失败':'Failed'
};
const entries=Object.entries(words).sort((a,b)=>b[0].length-a[0].length);
export function ui(value) {
 if(language()!=='en') return value;
 for(const [zh,en] of entries) value=value.split(zh).join(en);
 return value;
}

const statuses={ok:['正常','Available'],empty:['空','Empty'],unknown:['未知','Unknown'],unavailable:['不可用','Unavailable'],stale:['已过期','Stale'],overdue:['逾期','Overdue'],today:['今天','Today'],quiet:['安静','Quiet'],waiting:['等待','Waiting'],needs_more:['待补充','Needs more information'],received:['已收到','Received'],done:['已完成','Done'],cancelled:['已取消','Cancelled'],confirmed:['已确认','Confirmed'],tentative:['待确认','Tentative'],planned:['已计划','Planned'],rejected:['已拒绝','Rejected'],conflict:['冲突','Conflict'],readback_mismatch:['读回不一致','Readback mismatch'],ready:['就绪','Ready']};
export function status(value) { const pair=statuses[value];return pair ? `${pair[language()==='en'?1:0]} (${value})` : String(value ?? 'unknown'); }
