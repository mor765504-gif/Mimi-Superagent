"""Pure WeCom template-card builders. No transport, environment or business writes.

Card dictionaries are the inner template_card payload (outbox: body={"template_card": card}).
Only text_notice and button_interaction are emitted: vote/multiple need a
separate selected_items contract, which the frozen B3 button contract lacks.

Official 101032 text budgets count characters: main title 26, description 30,
subtitle 112 and button label 10. task_id is 1–128 ASCII bytes from
[0-9A-Za-z_@-]; key is at most 1024 UTF-8 bytes. Identifiers, JSON values,
decision text, titles and button labels are never silently truncated. ``share_card``
returns ``(companion_markdown, card)``; send a nonempty companion as a text message
before its card. ``approval_card`` returns a card dictionary when all details fit,
otherwise the same tuple shape. Companions are complete and capped at 4000
characters; over-budget content is rejected. Other builders return a card and
reject over-budget text.
Official field reference (not fetched by this module):
https://developer.work.weixin.qq.com/document/path/101032
"""
from __future__ import annotations

import base64
import json
import re
from typing import Any, TypeAlias
from urllib.parse import urlsplit

Card: TypeAlias = dict[str, Any]
CompanionCard: TypeAlias = tuple[str, Card]

_KEY = re.compile(r'([a-z][a-z0-9_-]*):([a-z][a-z0-9_-]*):([A-Za-z0-9_-]+)\Z')


def _display(value, budget):
    value = str(value or '')
    if len(value) > budget:
        raise ValueError('text_would_be_truncated')
    return value


def _identifier(value, budget, name):
    if not isinstance(value, str) or not value or len(value.encode('utf8')) > budget or any(ord(c) < 33 for c in value):
        raise ValueError(f'invalid_{name}')
    return value


def parse_button_key(key):
    """Validate a wire key and restore the original button value dictionary."""
    _identifier(key, 1024, 'button_key')
    matched = _KEY.fullmatch(key)
    if not matched:
        raise ValueError('invalid_button_key')
    namespace, action, token = matched.groups()
    try:
        raw = base64.b64decode(token + '=' * (-len(token) % 4), altchars=b'-_', validate=True)
        if base64.urlsafe_b64encode(raw).decode().rstrip('=') != token:
            raise ValueError('noncanonical_base64url')
        value = json.loads(raw.decode('utf8'))
        if not isinstance(value, dict):
            raise ValueError('button_value_object_required')
        # Also reject non-JSON NaN/Infinity and unencodable Unicode.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf8')
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError('invalid_button_value') from exc
    return namespace, action, value


def encode_button_key(namespace, action, value):
    """Carry the existing Lark JSON value without a registry or truncation."""
    raw = json.dumps(value, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('utf8')
    token = base64.urlsafe_b64encode(raw).decode().rstrip('=')
    key = f'{namespace}:{action}:{token}'
    parse_button_key(key)
    return key


def _main(title, description=''):
    title = _display(title, 26)
    if not title.strip():
        raise ValueError('title_required')
    result = {'title': title}
    if description:
        if len(str(description)) > 30:
            raise ValueError('description_would_be_truncated')
        result['desc'] = str(description)
    return result


def result_card(title, text, *, url) -> Card:
    """Noninteractive result notice; navigation must be a real caller-supplied URL."""
    if not isinstance(url, str) or urlsplit(url).scheme not in ('http', 'https') or not urlsplit(url).netloc or len(url.encode()) > 1024:
        raise ValueError('http_url_required')
    return {'card_type': 'text_notice', 'main_title': _main(title),
            'sub_title_text': _display(text, 112), 'card_action': {'type': 1, 'url': url}}


def selection_card(title, text, buttons, *, task_id, description='') -> Card:
    """One to six independently keyed buttons, suitable for results or choices."""
    _identifier(task_id, 128, 'task_id')
    if not re.fullmatch(r'[0-9A-Za-z_@-]+', task_id):
        raise ValueError('invalid_task_id')
    if not 1 <= len(buttons) <= 6:
        raise ValueError('button_count_1_to_6_required')
    rendered = []
    seen = set()
    for button in buttons:
        key = button['key']
        parse_button_key(key)
        label = _display(button['text'], 10)
        style = button.get('style', 1)
        if not label.strip() or key in seen or type(style) is not int or style not in (1, 2, 3, 4):
            raise ValueError('invalid_button')
        seen.add(key)
        rendered.append({'text': label, 'key': key, 'style': style})
    return {'card_type': 'button_interaction', 'task_id': task_id,
            'main_title': _main(title, description), 'sub_title_text': _display(text, 112),
            'button_list': rendered}


def approval_card(command, description, actions, *, token) -> Card | CompanionCard:
    """Preserve the full command/reason, returning a companion if one is needed.

    Result is ``card`` or ``(companion_markdown, card)``. Send a companion
    before its card so details remain visible before the action buttons.
    """
    command, description = str(command or ''), str(description or '')
    companion = ''
    subtitle, card_description = command, description
    if len(command) > 112 or len(description) > 30:
        companion = f'### 待审批命令\n\n{command}\n\n### 审批原因\n\n{description}'
        if len(companion) > 4000:
            raise ValueError('approval_companion_over_4000_characters')
        subtitle, card_description = '详情见上一条', ''
    labels = {'once': '同意一次', 'session': '本次对话', 'always': '以后同意', 'deny': '拒绝'}
    buttons = []
    for _label, choice, style in actions:
        if choice not in labels:
            raise ValueError('unknown_approval_choice')
        buttons.append({'text': labels[choice], 'key': encode_button_key('approval', choice, {'approval': choice, 'token': token}),
                        'style': 4 if style == 'danger' else 1})
    card = selection_card('请确认', subtitle, buttons, task_id=token, description=card_description)
    return (companion, card) if companion else card


def share_card(pset) -> CompanionCard:
    """Return ``(complete companion Markdown, card)``; send text before the card.

    Every proposal and ID is included in the companion, capped at 4000 chars.
    The apply button keeps every recommended proposal ID.
    """
    value = {k: _identifier(pset[k], 1024, k) for k in ('snapshot_id', 'proposal_set_hash')}
    proposals = pset['proposals']
    chosen = [p['proposal_id'] for p in proposals if p['recommended']]
    buttons = []
    if chosen:
        buttons.append({'text': '确认', 'key': encode_button_key('share', 'apply', dict(value, share_intake='apply', proposal_ids=chosen))})
    buttons.extend({'text': label, 'key': encode_button_key('share', action, dict(value, share_intake=action))} for label, action in (('调整', 'adjust'), ('忽略', 'ignore')))
    companion = '\n'.join(
        f"- {str(p['title'])} (ID: {_identifier(p['proposal_id'], 1024, 'proposal_id')})"
        for p in proposals)
    if len(companion) > 4000:
        raise ValueError('proposal_companion_over_4000_characters')
    subtitle = (f'共 {len(proposals)} 项，完整清单见上一条'
                if proposals else '没有建议直接加入的事项。')
    # snapshot_id is context, not necessarily a valid 128-byte WeCom task id.
    # Deterministic digest is only used as the wire card identity.
    import hashlib
    task_id = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    card = selection_card('我看完了', subtitle, buttons, task_id=task_id)
    return companion, card
