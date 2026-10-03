"""Feishu/Lark tool-progress card for the Hermes gateway (assisthub patch).

Installed next to the Feishu adapter as ``assisthub_task_cards.py`` by
``patch_hermes_feishu_task_cards.py``. The gateway's native task-card lane (built
for Slack) hands the adapter the turn's task list on every tool start/finish;
this module turns it into ONE interactive card per turn, edited in place:

    header   正在：读取服务日志（第 2 步）  →  完成 · 3 步 · 12 秒
    body     a collapsed panel: Lark standard icon + Chinese name + status + duration per step

No emoji: every icon is a Lark ``standard_icon`` token.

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

# base tool name -> (Lark standard_icon token, Chinese name). Tokens are from the official
# icon enumeration (open.larksuite.com .../feishu-cards/enumerations-for-icons); an unknown
# token makes Lark reject the whole card, so test_feishu_task_cards checks every one.
TOOL_ZH = {
    # Core (秘书)
    'get_schedule': ('calendar_outlined', '查看日程'), 'plan_schedule': ('calendar-edit_outlined', '排日程'),
    'record_event': ('calendar-add_outlined', '记下日程'), 'cancel_event': ('calendar_outlined', '取消日程'),
    'get_tasks': ('todo_outlined', '查看待办'), 'record_task': ('new-item_outlined', '记下待办'),
    'update_task': ('edit_outlined', '更新待办'), 'complete_task': ('done_outlined', '完成待办'),
    'get_waiting': ('waiting_outlined', '查看等待事项'), 'record_waiting': ('waiting_outlined', '记下等待事项'),
    'update_waiting': ('waiting_outlined', '更新等待事项'), 'get_brief': ('chat-news_outlined', '整理早报'),
    'get_inbox': ('inbox_outlined', '查看收件箱'), 'get_email_thread': ('mail_outlined', '读取邮件往来'),
    'get_moodle_assignments': ('education_outlined', '查看 Moodle 作业'), 'get_attendance': ('qr_outlined', '查看签到码'),
    'get_context': ('details_outlined', '读取背景信息'), 'upsert_context': ('edit_outlined', '更新背景信息'),
    'get_source_health': ('connect_outlined', '检查数据来源'), 'get_system_overview': ('platform_outlined', '查看系统概况'),
    'get_actions': ('list-check_outlined', '查看行动项'), 'get_ai_cost': ('wallet_outlined', '查看 AI 用量'),
    'snooze': ('alarm-clock_outlined', '推迟提醒'), 'sync_source_tasks': ('refresh_outlined', '同步来源任务'),
    # Google Workspace
    'gmail_search': ('search_outlined', '搜索邮件'), 'gmail_get': ('mail_outlined', '读取邮件'),
    'gmail_bulk_modify': ('archive_outlined', '整理邮件'), 'gmail_send': ('send_outlined', '发送邮件'),
    'gmail_reply': ('reply_outlined', '回复邮件'), 'gmail_trash': ('delete-trash_outlined', '删除邮件'),
    'drive_search': ('folder_outlined', '搜索云盘'), 'calendar_create': ('calendar-add_outlined', '新建日历事件'),
    'calendar_list': ('calendar_outlined', '查看日历'), 'calendar_delete': ('delete_outlined', '删除日历事件'),
    # GitHub
    'get_file_contents': ('code_outlined', '读取仓库文件'), 'search_code': ('doc-search_outlined', '搜索代码'),
    'list_commits': ('history_outlined', '查看提交记录'), 'inspect_github': ('code_outlined', '查看 GitHub 项目'),
    # 维秘 (SRE)
    'ops_overview': ('computer_outlined', '查看服务器总览'), 'ops_logs': ('file-link-text_outlined', '读取服务日志'),
    'ops_service_status': ('safe-pass_outlined', '查看服务状态'), 'ops_inspect': ('magnify_outlined', '运行只读检查'),
    'ops_read_file': ('doc_outlined', '读取服务器文件'), 'ops_list_dir': ('folder_outlined', '查看服务器目录'),
    'ops_vpn_check': ('signal_outlined', '节点自测'), 'ops_netlog': ('sheet-line_outlined', '查看网络延迟'),
    'ops_changes': ('history_outlined', '查看配置变更'), 'ops_drift': ('switch_outlined', '对比服务器与仓库'),
    'ops_subscription_check': ('sharelink_outlined', '检查订阅'), 'ops_pending': ('approval_outlined', '查看待批申请'),
    'ops_request_action': ('approval_outlined', '提交操作申请'), 'ops_confirm_action': ('safe_outlined', '执行已批准的操作'),
    # Built-in
    'web_search': ('internet_outlined', '网页搜索'), 'web_extract': ('web-card_outlined', '读取网页'),
    'terminal': ('command_outlined', '运行命令'), 'memory': ('wiki-book_outlined', '翻看记忆'),
    'session_search': ('history-search_outlined', '翻看历史对话'), 'delegate_task': ('robot_outlined', '交给助手处理'),
    'vision_analyze': ('image_outlined', '看图'), 'todo_list': ('todo_outlined', '查看待办'),
    # Others
    'study_book': ('wiki-book_outlined', '学习书籍'), 'get_learning_progress': ('graduation_outlined', '查看学习进度'),
    'query_learned_material': ('doc-search_outlined', '查学过的内容'), 'enroll_learning_book': ('add-doc_outlined', '登记新书'),
    'search_ai_daily': ('chat-news_outlined', '搜索 AI 日报'), 'get_ai_daily': ('chat-news_outlined', '读取 AI 日报'),
    'get_ebook_request': ('wiki-book_outlined', '查看电子书请求'), 'find_ebooks': ('doc-search_outlined', '找电子书'),
    'acquire_ebook': ('download_outlined', '获取电子书'), 'deliver_ebook': ('send_outlined', '发送电子书'),
    'get_flight_comparison': ('status-trip_outlined', '查看机票比价'), 'compare_flights': ('status-trip_outlined', '比较机票'),
    'share_intake_create': ('sharelink_outlined', '转存链接'),
    'binance_balance': ('wallet_outlined', '查看币安余额'), 'binance_activity': ('history_outlined', '查看币安记录'),
    'binance_status': ('wallet_outlined', '查看币安状态'), 'binance_spot_order': ('sheet-currency_outlined', '币安下单'),
    'dca_plan': ('sheet-line_outlined', '定投计划'),
}
DEFAULT_ICON = 'app-default_outlined'
# status -> (step icon colour, Chinese status, font colour); header icons per card state.
STATUS = {'in_progress': ('blue', '进行中', 'blue'), 'complete': ('grey', '完成', 'grey'),
          'error': ('red', '出错', 'red')}
HEADER_ICON = {'running': ('loading_outlined', 'blue'), 'done': ('succeed_filled', 'green'),
               'error': ('warning_filled', 'orange')}
PANEL_ICON = 'list-check_outlined'

# Colour brand logos (deploy/hermes/feishu_icons/<brand>.png, installed next to this module):
# Gmail / Google Calendar / Google Drive / GitHub from gilbarbara/logos (CC0, full colour),
# Moodle / Binance from Simple Icons (CC0, brand colour), each on a white rounded tile.
# Uploaded once per Lark app; the img_key is cached. Without a key the step keeps its
# standard_icon, so a failed upload never breaks a card.
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assisthub_card_icons')
BRAND_BY_SERVER = {'github': 'github', 'binance': 'binance'}
BRAND_BY_PREFIX = (('gmail_', 'gmail'), ('calendar_', 'google-calendar'), ('drive_', 'google-drive'),
                   ('binance_', 'binance'))
BRAND_BY_TOOL = {'get_moodle_assignments': 'moodle', 'inspect_github': 'github'}


def brand_of(server, base):
    server = (server or '').lower().replace(' ', '_')
    if server in BRAND_BY_SERVER:
        return BRAND_BY_SERVER[server]
    if base in BRAND_BY_TOOL:
        return BRAND_BY_TOOL[base]
    return next((b for p, b in BRAND_BY_PREFIX if base.startswith(p)), None)


def enabled():
    return os.environ.get('HERMES_FEISHU_TASK_CARDS', '1').strip().lower() not in {'0', 'false', 'off', 'no'}


def _base(name):
    m = re.match(r'^mcp__[A-Za-z0-9_-]+?__(.+)$', name)
    return m.group(1) if m else name


def step_view(task):
    """task: {'id', 'title': '<tool> - <preview>' or '<tool>', 'status'}
    -> (icon token, label, detail, brand or None), or None for a hidden step."""
    title = str(task.get('title') or '')
    tool, _, preview = title.partition(' - ')
    tool, preview = tool.strip(), preview.strip()
    server = ''
    if tool == 'tool_call':
        # build_tool_preview renders it as "<Server Title> · <tool words>".
        server, _, inner = preview.rpartition(' · ')
        tool, preview = (inner.strip().lower().replace(' ', '_') or 'tool_call'), ''
    else:
        m = re.match(r'^mcp__([A-Za-z0-9_-]+?)__', tool)
        server = m.group(1) if m else ''
    base = _base(tool)
    if base in HIDDEN:
        return None
    icon, label = TOOL_ZH.get(base, (DEFAULT_ICON, base.replace('_', ' ')))
    return icon, label, preview, brand_of(server, base)


def _seconds(value):
    return ('%.1f 秒' % value) if value < 10 else ('%d 秒' % round(value))


def _icon(token, color):
    return {'tag': 'standard_icon', 'token': token, 'color': color}


def build_card(steps, finished, elapsed, icon_keys=None):
    """steps: [(icon token, label, detail, brand, status, seconds-or-None)] in order;
    icon_keys: {brand: img_key}. -> Lark card JSON 2.0."""
    icon_keys = icon_keys or {}
    errors = sum(1 for s in steps if s[4] == 'error')
    if finished:
        title = '完成 · %d 步 · %s' % (len(steps), _seconds(elapsed))
        state, template = ('error', 'orange') if errors else ('done', 'green')
        if errors:
            title += ' · %d 步出错' % errors
    else:
        current = next((i for i in range(len(steps) - 1, -1, -1) if steps[i][4] == 'in_progress'), len(steps) - 1)
        title = '正在：%s（第 %d 步）' % (steps[current][1], current + 1)
        state, template = 'running', 'wathet'
    elements = []
    for token, label, detail, brand, status, secs in steps:
        icon_color, word, font = STATUS.get(status, STATUS['in_progress'])
        tail = word + ((' · ' + _seconds(secs)) if secs is not None and status != 'in_progress' else '')
        content = "%s　<font color='%s'>%s</font>" % (label, font, tail)
        if detail:
            content += "\n<font color='grey'>%s</font>" % detail.replace('<', '‹').replace('>', '›')
        icon = ({'tag': 'custom_icon', 'img_key': icon_keys[brand]} if brand in icon_keys
                else _icon(token, icon_color))
        elements.append({'tag': 'markdown', 'content': content, 'icon': icon})
    head_token, head_color = HEADER_ICON[state]
    return {
        'schema': '2.0',
        'config': {'update_multi': True, 'summary': {'content': title}},
        'header': {'template': template, 'title': {'tag': 'plain_text', 'content': title},
                   'icon': _icon(head_token, head_color)},
        'body': {'elements': [{
            'tag': 'collapsible_panel', 'expanded': False,
            'header': {'title': {'tag': 'markdown', 'content': '查看步骤（%d）' % len(steps)},
                       'icon': _icon(PANEL_ICON, 'grey')},
            'elements': elements,
        }]},
    }


class Turn:
    """One turn's card: remembers every step it has seen, with timing, across updates
    (the gateway only passes the last eight tasks)."""

    def __init__(self, clock=time.monotonic, *, ui=False):
        self.clock = clock
        self.ui, self.finished, self.outcome = ui, False, None
        self.t0 = clock()
        self.order, self.steps = [], {}
        self.message_id = None
        self.lock = None  # created on first use, inside the gateway's event loop

    def update(self, tasks):
        if self.ui and self.finished:
            return
        now = self.clock()
        for task in tasks:
            if self.ui and (task.get('tool_name') == 'present_result'
                            or str(task.get('title') or '').partition(' - ')[0].strip() == 'present_result'):
                continue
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

    def finish(self, outcome="complete"):
        if self.ui and not self.finished:
            self.finished, self.outcome = True, outcome
            self.ended_at = self.clock()

    def brands(self):
        return {self.steps[t]['view'][3] for t in self.order} - {None}

    def card(self, finished=False, icon_keys=None):
        now = self.ended_at if self.ui and self.finished else self.clock()
        finished = finished or (self.ui and self.finished)
        steps = []
        for tid in self.order:
            s = self.steps[tid]
            status = s['status'] if self.ui or not (finished and s['status'] == 'in_progress') else 'complete'
            secs = (s['end'] if s['end'] is not None else (now if finished else None))
            steps.append(s['view'] + (status, None if secs is None else secs - s['start']))
        if self.ui:
            return build_ui_card(steps, finished, now - self.t0, icon_keys, outcome=self.outcome)
        return build_card(steps, finished, now - self.t0, icon_keys) if steps else None


# ── adapter glue (lark_oapi only imported here) ──────────────────────────────────────────

def _turns(adapter):
    return adapter.__dict__.setdefault('_assisthub_task_card_turns', {})


def _cache_path():
    return os.path.join(os.path.expanduser('~'), '.hermes', 'cache', 'assisthub_card_icons.json')


def _load_cache():
    try:
        with open(_cache_path(), encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(data):
    path = _cache_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass  # the in-memory copy still serves this process


async def icon_keys(adapter, brands):
    """{brand: img_key} for this adapter's Lark app; uploads a missing logo once."""
    app = str(getattr(adapter, '_app_id', '') or '')
    state = adapter.__dict__.setdefault('_assisthub_icon_state', {'keys': None, 'failed': set()})
    if state['keys'] is None:
        state['keys'] = _load_cache().get(app, {})
    keys = state['keys']
    for brand in sorted(brands):
        if brand in keys or brand in state['failed']:
            continue
        path = os.path.join(ICON_DIR, brand + '.png')
        try:
            import io
            with open(path, 'rb') as f:
                image = io.BytesIO(f.read())
            image.name = brand + '.png'
            body = adapter._build_image_upload_body(image_type='message', image=image)
            response = await adapter._run_blocking(adapter._client.im.v1.image.create,
                                                   adapter._build_image_upload_request(body))
            key = adapter._extract_response_field(response, 'image_key')
        except Exception:  # noqa: BLE001 - a logo must never cost the card
            key = None
        if key:
            keys[brand] = key
            cache = _load_cache()
            cache[app] = dict(cache.get(app, {}), **{brand: key})
            _save_cache(cache)
        else:
            state['failed'].add(brand)  # retried after the next gateway restart
    return {b: keys[b] for b in brands if b in keys}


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
    turn.lock = turn.lock or asyncio.Lock()
    async with turn.lock:
        turn.update(tasks or [])
        card = turn.card(icon_keys=await icon_keys(adapter, turn.brands()))
        if card is None:  # only hidden discovery steps so far
            return SendResult(success=True, message_id=turn.message_id)
        return await _publish(adapter, chat_id, turn, card, reply_to, metadata)


async def stop_progress(adapter, chat_id, reply_to=None, metadata=None):
    turn = _turns(adapter).pop((str(chat_id), str(reply_to or '')), None)
    if turn is None or turn.message_id is None:
        return
    turn.lock = turn.lock or asyncio.Lock()
    async with turn.lock:
        card = turn.card(finished=True, icon_keys=await icon_keys(adapter, turn.brands()))
        if card is not None:
            await _publish(adapter, chat_id, turn, card, reply_to, metadata)


# JSON 2.0 fields are from the official v2 plain-text/container/panel docs;
# the colour/title/mobile checks remain device acceptance, not fixture claims.
def build_ui_card(steps, finished, elapsed, icon_keys=None, *, outcome=None):
    from feishu_card_style import style_tokens, plain, container, icon, panel, source_label
    from feishu_result_cards import card_metrics, CardLimitExceeded
    icon_keys=icon_keys or {}
    errors=sum(s[4]=='error' for s in steps)
    if outcome in ('cancelled','failed'):
        title=('已停止' if outcome=='cancelled' else '处理未完成')+' · %d 步'%len(steps)
        token,color='warning_outlined','cus-maybe-fg'
    elif finished:
        title='完成 · %d 步 · '%len(steps)+('%d 步出错'%errors if errors else _seconds(elapsed))
        token,color=('warning_outlined','cus-maybe-fg') if errors else ('done_outlined','cus-text-3')
    else:
        current=next((i for i in range(len(steps)-1,-1,-1) if steps[i][4]=='in_progress'),len(steps)-1)
        title=('正在%s · 第 %d 步'%(steps[current][1],current+1)) if steps else '正在处理'
        token,color='loading_outlined','cus-text-3'
    elements=[]
    for i,(tool_token,label,detail,brand,status,secs) in enumerate(steps):
        if i:elements.append({'tag':'hr','margin':'0px 0px 0px 30px'})
        step_icon={'tag':'custom_icon','img_key':icon_keys[brand]} if brand in icon_keys else icon(tool_token)
        texts=[plain(label,icon=step_icon)]
        if detail:
            try:short=source_label(detail)
            except ValueError:short=detail.split('?',1)[0].split('#',1)[0][:80]
            texts.append(plain(short,'cus-sub','cus-text-2'))
        if status in ('error','in_progress'):
            cls='bad' if status=='error' else 'info'
            tail=container([plain('出错' if status=='error' else '进行中','cus-sub','cus-'+cls+'-fg',width='auto')],background='cus-'+cls+'-bg',radius='10px',padding='2px 9px',width='auto')
        else:tail=plain(_seconds(secs) if secs is not None else '完成','cus-sub','cus-text-3',width='auto')
        # Match result rows: full-card fill forces the status onto another line.
        elements.append(container([container(texts,spacing='2px',width='auto'),tail],direction='horizontal',padding='8px 0px',spacing='10px'))
    body=panel(title,[container(elements,background='cus-group',radius='12px',padding='4px 12px')],token=token,color=color)
    body['header']['icon_position']='left'
    card={'schema':'2.0','config':{'update_multi':True,'width_mode':'default','summary':{'content':title},'style':style_tokens()},'body':{'elements':[body]}}
    if card_metrics(card)['components']>200:raise CardLimitExceeded('progress_component_budget_exceeded')
    return card
