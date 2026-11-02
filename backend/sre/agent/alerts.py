"""When 维秘 pushes to Lark, and what the push looks like.

The mirror's health list changes every minute; most of those changes are noise
(a unit restarting during a deploy, the disk hovering on a threshold). Rules:
- a problem is pushed once it has lasted SUSTAIN minutes, once per incident;
- "recovered" is pushed only for a pushed problem, after SUSTAIN stable minutes;
- transient unit states (activating, deactivating, reloading) are ignored;
- while the server is being worked on (a state/ change in the last QUIET minutes)
  ordinary problems wait; urgent ones (VPN nodes, the Hermes gateway) do not;
- drift is never pushed on change; it goes into the 09:00 digest, which is sent
  only when something is open or drifting.
Pure functions over a JSON-able state dict, so the daemon loop stays trivial.
"""
import copy
import re
from datetime import datetime, timedelta

SUSTAIN = timedelta(minutes=10)
QUIET = timedelta(minutes=20)
DIGEST_HOUR = 9
TRANSIENT = re.compile(r'^unit not active: .+ \((activating|deactivating|reloading)\)$')

CORE_NAMES = {
    'host': '主机资源（磁盘 / 内存）',
    'moodle-full-sync': 'Moodle 全量同步',
    'attendance-watcher': '签到监视',
    'attendance-extractor': '签到码提取',
    'api-healthcheck': '秘书 API 定时自检',
    'secretary-api': '秘书 API',
    'drain': 'Core 数据导入',
    'share-intake': '链接转存',
    'ra-monitor': 'RA 监控',
    'whatsapp-collector': 'WhatsApp 采集',
    'spool:attendance': '签到数据队列',
    'spool:moodle': 'Moodle 数据队列',
}
CORE_IMPACT = {
    'host': '磁盘或内存紧张，严重时服务会写不进数据。',
    'moodle-full-sync': '课程和作业的更新会延迟。',
    'attendance-watcher': '新的签到码可能抓不到。',
    'attendance-extractor': '新的签到码可能抓不到。',
    'api-healthcheck': '秘书 API 出问题时没人发现。',
    'secretary-api': '早报和秘书查询可能拿不到数据。',
    'drain': 'Moodle 和签到数据进不了 Core。',
    'share-intake': '转发的链接暂时转存不了。',
}
HEALTH_WORDS = {'failed': '故障', 'degraded': '降级'}
UNIT_NAMES = {
    'hermes-gateway': '秘秘的飞书网关',
    'assisthub-core': 'Core 主服务',
    'assisthub-drain': 'Core 数据导入',
    'sing-box': 'VPN 服务（sing-box）',
}


def problem_key(problem):
    if problem.startswith('disk '):
        return 'disk'
    m = re.match(r'^node (\S+) ', problem)
    return 'node ' + m.group(1) if m else problem


def is_urgent(problem):
    return (problem.startswith(('node ', 'runcaihub-healthcheck'))
            or bool(re.match(r'^unit (failed|not active): (hermes-gateway|sing-box)', problem)))


def _health_rows(health_text):
    rows = {}
    for line in (health_text or '').splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 2:
            rows[parts[0]] = {'health': parts[1], 'reason': parts[2] if len(parts) > 2 else '',
                              'summary': parts[3].strip() if len(parts) > 3 else ''}
    return rows


def _unit_label(unit):
    for prefix, name in UNIT_NAMES.items():
        if unit.startswith(prefix):
            return '%s（`%s`）' % (name, unit)
    return '`%s`' % unit


def describe(problem, health_text=''):
    """-> {title, detail, impact, urgent}: plain Chinese for one mirror problem string."""
    d = {'title': '', 'detail': '', 'impact': '', 'urgent': is_urgent(problem)}
    m = re.match(r'^core (\S+) (degraded|failed)$', problem)
    if m:
        comp, health = m.groups()
        row = _health_rows(health_text).get(comp, {})
        d['title'] = '%s%s' % (CORE_NAMES.get(comp, comp), HEALTH_WORDS[health])
        d['detail'] = row.get('summary') or row.get('reason') or ''
        d['impact'] = CORE_IMPACT.get(comp, '')
        return d
    m = re.match(r'^unit failed: (\S+)$', problem)
    if m:
        d['title'] = '服务失败：' + _unit_label(m.group(1))
        d['impact'] = '这个服务现在没在工作。'
        return d
    m = re.match(r'^unit not active: (\S+) \((.*)\)$', problem)
    if m:
        d['title'] = '服务没在运行：' + _unit_label(m.group(1))
        d['detail'] = '当前状态：' + m.group(2)
        d['impact'] = '秘秘和维秘可能不回消息。' if 'hermes-gateway' in m.group(1) else '依赖它的功能会停。'
        return d
    m = re.match(r'^node (\S+) (.*)$', problem)
    if m:
        d['title'] = '节点自测失败：' + m.group(1)
        d['detail'] = m.group(2)
        d['impact'] = '用这个节点的设备可能连不上。服务器回环测不通，多半是服务器这边的问题。'
        return d
    m = re.match(r'^disk (\d+)%$', problem)
    if m:
        d['title'] = '磁盘用了 %s%%' % m.group(1)
        d['impact'] = '再涨下去服务会写不进数据。'
        return d
    if problem == 'runcaihub-healthcheck not success':
        d['title'] = 'VPN 健康检查没通过'
        d['impact'] = '某个节点可能连不上。'
        return d
    if problem == 'core health unreadable':
        d['title'] = '读不到 Core 的健康表'
        d['impact'] = 'Core 数据库可能出了问题，各项健康状态都看不到。'
        return d
    if problem.startswith('core schema') or problem.startswith('core quick_check'):
        d['title'] = 'Core 数据库自检异常'
        d['detail'] = problem
        d['impact'] = 'Core 的数据可能有损坏或版本不匹配。'
        return d
    d['title'] = '其他问题'
    d['detail'] = problem
    return d


# Lark standard_icon tokens (official enumeration, checked 2026-10-02); no emoji in cards.
ICON_URGENT, ICON_PROBLEM, ICON_OK, ICON_INFO = 'error_filled', 'warning_outlined', 'succeed_filled', 'info_outlined'


def _icon(token, color):
    return {'tag': 'standard_icon', 'token': token, 'color': color}


def _item(d, recovered=False):
    """-> (markdown content, icon token, icon colour) for one problem."""
    if recovered:
        return d['title'], ICON_OK, 'green'
    lines = ['**%s**' % d['title']]
    if d['detail']:
        lines.append("<font color='grey'>情况：%s</font>" % d['detail'])
    if d['impact']:
        lines.append("<font color='grey'>影响：%s</font>" % d['impact'])
    token, color = (ICON_URGENT, 'red') if d['urgent'] else (ICON_PROBLEM, 'orange')
    return '\n'.join(lines), token, color


def _card(template, header_icon, title, items, note):
    """items: [(content, icon token, colour)] -> Lark card JSON 2.0."""
    elements = []
    for i, (content, token, color) in enumerate(items):
        if i:
            elements.append({'tag': 'hr'})
        elements.append({'tag': 'markdown', 'content': content, 'icon': _icon(token, color)})
    elements.append({'tag': 'markdown', 'content': "<font color='grey'>%s</font>" % note, 'text_size': 'notation'})
    return {'schema': '2.0',
            'config': {'summary': {'content': title}},
            'header': {'template': template, 'title': {'tag': 'plain_text', 'content': title},
                       'icon': _icon(*header_icon)},
            'body': {'elements': elements}}


def alert_card(problems, recovered, now):
    """problems / recovered: lists of describe() dicts."""
    stamp = now.strftime('%m-%d %H:%M')
    if problems:
        urgent = any(d['urgent'] for d in problems)
        title = ('服务器有 %d 个问题' % len(problems)) + ('，影响上网' if urgent else '')
        items = [_item(d) for d in problems]
        if recovered:
            items.append(('同时已恢复：' + '、'.join(d['title'] for d in recovered), ICON_OK, 'green'))
        return _card('red' if urgent else 'orange', (ICON_URGENT, 'red') if urgent else (ICON_PROBLEM, 'orange'),
                     title, items, '已持续 10 分钟以上 · %s · 想看细节就在这里问我' % stamp)
    return _card('green', (ICON_OK, 'green'), '%d 个问题已恢复' % len(recovered),
                 [_item(d, True) for d in recovered], '已稳定 10 分钟 · %s' % stamp)


def digest_card(items, drift, now):
    blocks = []
    for d, since in items:
        blocks.append(('**%s**\n<font color=\'grey\'>%s 起，仍未解决</font>' % (d['title'], since),
                       ICON_URGENT if d['urgent'] else ICON_PROBLEM, 'red' if d['urgent'] else 'orange'))
    if drift:
        blocks.append(('**服务器与 GitHub main 不一致：%d 个文件**\n'
                       "<font color='grey'>多半是部署了还没合并的分支。问我「看看 drift」可以看是哪些。</font>" % drift,
                       ICON_INFO, 'blue'))
    return _card('blue', (ICON_INFO, 'blue'), '维秘日报 · %s' % now.strftime('%m-%d'), blocks,
                 '一切正常的日子不发日报 · %s' % now.strftime('%H:%M'))


def _t(s):
    return datetime.fromisoformat(s)


def plan(state, problems, now, last_change=None, drift=0, health_text=''):
    """-> (cards to send, new state). ``state`` is not modified."""
    state = copy.deepcopy(state) if isinstance(state, dict) and 'open' in state else {'open': {}}
    open_ = state['open']
    current = {}
    for p in problems:
        if not TRANSIENT.match(p):
            current[problem_key(p)] = p
    quiet = last_change is not None and now - last_change < QUIET
    new_alerts, recovered = [], []

    for key, p in current.items():
        e = open_.get(key)
        if e is None:
            e = open_[key] = {'first': now.isoformat(), 'pushed': False}
        e['problem'], e['cleared'] = p, None
        if not e['pushed'] and now - _t(e['first']) >= SUSTAIN and (is_urgent(p) or not quiet):
            e['pushed'] = True
            new_alerts.append(describe(p, health_text))

    for key in [k for k in open_ if k not in current]:
        e = open_[key]
        if not e['pushed']:
            del open_[key]
            continue
        e['cleared'] = e.get('cleared') or now.isoformat()
        if now - _t(e['cleared']) >= SUSTAIN:
            recovered.append(describe(e['problem'], ''))
            del open_[key]

    cards = []
    if new_alerts or recovered:
        cards.append(alert_card(new_alerts, recovered, now))

    today = now.date().isoformat()
    if now.hour == DIGEST_HOUR and state.get('digest_day') != today:
        state['digest_day'] = today
        items = [(describe(e['problem'], health_text), _t(e['first']).strftime('%m-%d %H:%M'))
                 for e in open_.values() if not e.get('cleared') and now - _t(e['first']) >= SUSTAIN]
        if items or drift:
            cards.append(digest_card(items, drift, now))
    return cards, state
