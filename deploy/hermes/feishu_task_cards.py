"""Feishu/Lark tool-progress card for the Hermes gateway (assisthub patch).

Installed next to the Feishu adapter as ``assisthub_task_cards.py`` by
``patch_hermes_feishu_task_cards.py``. The gateway's native task-card lane (built
for Slack) hands the adapter the turn's task list on every tool start/finish;
this module turns it into ONE interactive card per turn, edited in place:

    header   ⏳ 正在：读取服务日志（第 2 步）  →  ✅ 完成 · 3 步 · 12 秒
    body     a collapsed panel: icon + Chinese name + ✓/✗ + duration per step

Tool-discovery steps (tool_describe, skill_view, ...) are hidden; ``tool_call``
shows the tool it actually ran. Pure rendering is separate from the async send
path so it can be tested without lark_oapi.
"""
import asyncio
import json
import os
import re
import time

HIDDEN = {'tool_describe', 'tool_search', 'skills_list', 'skill_view', 'clarify'}

TOOL_ZH = {
    # Core (秘书)
    'get_schedule': ('📅', '查看日程'), 'plan_schedule': ('📅', '排日程'),
    'record_event': ('📅', '记下日程'), 'cancel_event': ('📅', '取消日程'),
    'get_tasks': ('📋', '查看待办'), 'record_task': ('📝', '记下待办'),
    'update_task': ('📝', '更新待办'), 'complete_task': ('✅', '完成待办'),
    'get_waiting': ('🕰', '查看等待事项'), 'record_waiting': ('🕰', '记下等待事项'),
    'update_waiting': ('🕰', '更新等待事项'), 'get_brief': ('📰', '整理早报'),
    'get_inbox': ('📥', '查看收件箱'), 'get_email_thread': ('✉️', '读取邮件往来'),
    'get_moodle_assignments': ('🎓', '查看 Moodle 作业'), 'get_attendance': ('🎫', '查看签到码'),
    'get_context': ('🗂', '读取背景信息'), 'upsert_context': ('🗂', '更新背景信息'),
    'get_source_health': ('🩺', '检查数据来源'), 'get_system_overview': ('🖥', '查看系统概况'),
    'get_actions': ('📋', '查看行动项'), 'get_ai_cost': ('💰', '查看 AI 用量'),
    'snooze': ('⏰', '推迟提醒'), 'sync_source_tasks': ('🔄', '同步来源任务'),
    # Google Workspace
    'gmail_search': ('🔍', '搜索邮件'), 'gmail_get': ('✉️', '读取邮件'),
    'gmail_bulk_modify': ('🗂', '整理邮件'), 'gmail_send': ('📤', '发送邮件'),
    'gmail_reply': ('📤', '回复邮件'), 'gmail_trash': ('🗑', '删除邮件'),
    'drive_search': ('📁', '搜索云盘'), 'calendar_create': ('📅', '新建日历事件'),
    'calendar_list': ('📅', '查看日历'), 'calendar_delete': ('📅', '删除日历事件'),
    # GitHub
    'get_file_contents': ('📄', '读取仓库文件'), 'search_code': ('🔎', '搜索代码'),
    'list_commits': ('🧾', '查看提交记录'), 'inspect_github': ('📄', '查看 GitHub 项目'),
    # 维秘 (SRE)
    'ops_overview': ('🖥', '查看服务器总览'), 'ops_logs': ('📜', '读取服务日志'),
    'ops_service_status': ('🩺', '查看服务状态'), 'ops_inspect': ('🔬', '运行只读检查'),
    'ops_read_file': ('📄', '读取服务器文件'), 'ops_list_dir': ('📁', '查看服务器目录'),
    'ops_vpn_check': ('📡', '节点自测'), 'ops_netlog': ('📈', '查看网络延迟'),
    'ops_changes': ('🧾', '查看配置变更'), 'ops_drift': ('🔀', '对比服务器与仓库'),
    'ops_subscription_check': ('🔗', '检查订阅'), 'ops_pending': ('🔐', '查看待批申请'),
    'ops_request_action': ('🔐', '提交操作申请'), 'ops_confirm_action': ('🔐', '执行已批准的操作'),
    # Built-in
    'web_search': ('🌐', '网页搜索'), 'web_extract': ('🌐', '读取网页'),
    'terminal': ('💻', '运行命令'), 'memory': ('📒', '翻看记忆'),
    'session_search': ('🗂', '翻看历史对话'), 'delegate_task': ('🤝', '交给助手处理'),
    # Others
    'study_book': ('📚', '学习书籍'), 'get_learning_progress': ('📚', '查看学习进度'),
    'query_learned_material': ('📚', '查学过的内容'), 'enroll_learning_book': ('📚', '登记新书'),
    'search_ai_daily': ('📰', '搜索 AI 日报'), 'get_ai_daily': ('📰', '读取 AI 日报'),
    'get_ebook_request': ('📚', '查看电子书请求'), 'find_ebooks': ('📚', '找电子书'),
    'acquire_ebook': ('📚', '获取电子书'), 'deliver_ebook': ('📚', '发送电子书'),
    'get_flight_comparison': ('✈️', '查看机票比价'), 'compare_flights': ('✈️', '比较机票'),
    'share_intake_create': ('🔗', '转存链接'),
    'binance_balance': ('💰', '查看币安余额'), 'binance_activity': ('💰', '查看币安记录'),
    'binance_status': ('💰', '查看币安状态'), 'binance_spot_order': ('💱', '币安下单'),
    'dca_plan': ('💰', '定投计划'),
}


def enabled():
    return os.environ.get('HERMES_FEISHU_TASK_CARDS', '1').strip().lower() not in {'0', 'false', 'off', 'no'}


def _base(name):
    m = re.match(r'^mcp__[A-Za-z0-9_-]+?__(.+)$', name)
    return m.group(1) if m else name


def step_view(task):
    """task: {'id', 'title': '<tool> - <preview>' or '<tool>', 'status'} -> (icon, label, detail) or None."""
    title = str(task.get('title') or '')
    tool, _, preview = title.partition(' - ')
    tool, preview = tool.strip(), preview.strip()
    if tool == 'tool_call':
        # build_tool_preview renders it as "<Server Title> · <tool words>".
        inner = preview.rsplit(' · ', 1)[-1] if preview else ''
        tool, preview = (inner.strip().lower().replace(' ', '_') or 'tool_call'), ''
    base = _base(tool)
    if base in HIDDEN:
        return None
    icon, label = TOOL_ZH.get(base, ('🔧', base.replace('_', ' ')))
    return icon, label, preview


def _seconds(value):
    return ('%.1f 秒' % value) if value < 10 else ('%d 秒' % round(value))


def build_card(steps, finished, elapsed):
    """steps: [(icon, label, detail, status, seconds-or-None)] in order. -> Lark card JSON 2.0."""
    errors = sum(1 for s in steps if s[3] == 'error')
    if finished:
        head = '完成 · %d 步 · %s' % (len(steps), _seconds(elapsed))
        if errors:
            title, template = '⚠️ %s · %d 步出错' % (head, errors), 'orange'
        else:
            title, template = '✅ ' + head, 'green'
    else:
        current = next((i for i in range(len(steps) - 1, -1, -1) if steps[i][3] == 'in_progress'), len(steps) - 1)
        title, template = '⏳ 正在：%s（第 %d 步）' % (steps[current][1], current + 1), 'wathet'
    lines = []
    for icon, label, detail, status, secs in steps:
        mark = {'complete': '✓', 'error': '✗'}.get(status, '…')
        line = '%s **%s**　%s%s' % (icon, label, mark, (' ' + _seconds(secs)) if secs is not None else '')
        if detail:
            line += "\n<font color='grey'>%s</font>" % detail.replace('<', '‹').replace('>', '›')
        lines.append(line)
    return {
        'schema': '2.0',
        'config': {'update_multi': True, 'summary': {'content': title}},
        'header': {'template': template, 'title': {'tag': 'plain_text', 'content': title}},
        'body': {'elements': [{
            'tag': 'collapsible_panel', 'expanded': False,
            'header': {'title': {'tag': 'markdown', 'content': '查看步骤（%d）' % len(steps)}},
            'elements': [{'tag': 'markdown', 'content': '\n'.join(lines)}],
        }]},
    }


class Turn:
    """One turn's card: remembers every step it has seen, with timing, across updates
    (the gateway only passes the last eight tasks)."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.t0 = clock()
        self.order, self.steps = [], {}
        self.message_id = None
        self.lock = asyncio.Lock()

    def update(self, tasks):
        now = self.clock()
        for task in tasks:
            view = step_view(task)
            if view is None:
                continue
            tid = str(task.get('id') or len(self.order))
            s = self.steps.get(tid)
            if s is None:
                self.order.append(tid)
                s = self.steps[tid] = {'view': view, 'start': now, 'end': None, 'status': 'in_progress'}
            status = task.get('status') or 'in_progress'
            if status != 'in_progress' and s['end'] is None:
                s['end'] = now
            s['status'] = status

    def card(self, finished=False):
        now = self.clock()
        steps = []
        for tid in self.order:
            s = self.steps[tid]
            status = s['status'] if not (finished and s['status'] == 'in_progress') else 'complete'
            secs = (s['end'] if s['end'] is not None else (now if finished else None))
            steps.append(s['view'] + (status, None if secs is None else secs - s['start']))
        return build_card(steps, finished, now - self.t0) if steps else None


# ── adapter glue (lark_oapi only imported here) ──────────────────────────────────────────

def _turns(adapter):
    return adapter.__dict__.setdefault('_assisthub_task_cards', {})


async def _publish(adapter, chat_id, turn, card, reply_to, metadata):
    from gateway.platforms.base import SendResult
    payload = json.dumps(card, ensure_ascii=False)
    if turn.message_id is None:
        response = await adapter._feishu_send_with_retry(
            chat_id=chat_id, msg_type='interactive', payload=payload, reply_to=reply_to, metadata=metadata)
        result = adapter._finalize_send_result(response, 'task card send failed')
        if result.success:
            turn.message_id = result.message_id
        return result
    from lark_oapi.api.im.v1 import PatchMessageRequest, PatchMessageRequestBody
    request = (PatchMessageRequest.builder().message_id(turn.message_id)
               .request_body(PatchMessageRequestBody.builder().content(payload).build()).build())
    response = await adapter._run_blocking(adapter._client.im.v1.message.patch, request)
    result = adapter._finalize_send_result(response, 'task card update failed')
    if result.success:
        result.message_id = turn.message_id
    return result if result.success else SendResult(success=False, error=result.error, retryable=True)


async def send_progress(adapter, chat_id, tasks, reply_to=None, metadata=None):
    from gateway.platforms.base import SendResult
    if not getattr(adapter, '_client', None):
        return SendResult(success=False, error='Not connected')
    key = (str(chat_id), str(reply_to or ''))
    turn = _turns(adapter).setdefault(key, Turn())
    async with turn.lock:
        turn.update(tasks or [])
        card = turn.card()
        if card is None:  # only hidden discovery steps so far
            return SendResult(success=True, message_id=turn.message_id)
        return await _publish(adapter, chat_id, turn, card, reply_to, metadata)


async def stop_progress(adapter, chat_id, reply_to=None, metadata=None):
    turn = _turns(adapter).pop((str(chat_id), str(reply_to or '')), None)
    if turn is None or turn.message_id is None:
        return
    async with turn.lock:
        card = turn.card(finished=True)
        if card is not None:
            await _publish(adapter, chat_id, turn, card, reply_to, metadata)
