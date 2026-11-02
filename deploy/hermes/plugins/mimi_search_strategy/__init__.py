"""Task-local search guidance over Hermes' existing web tools.

No network I/O, provider selection, credentials, model calls or persistent state.
The hook returns ephemeral context; it does not replace the native tool loop.
"""
from __future__ import annotations

import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parent
_MAX_GUIDES = 2
_MAX_MESSAGE_CHARS = 24000
_MAX_POLICY_CHARS = 9000


@lru_cache(maxsize=1)
def _policy() -> str:
    text = (_ROOT / 'policy.md').read_text(encoding='utf-8').strip()
    if not text or len(text) > _MAX_POLICY_CHARS:
        raise ValueError('invalid_search_policy')
    return text


@lru_cache(maxsize=1)
def _guides() -> tuple[dict[str, Any], ...]:
    data = json.loads((_ROOT / 'source_guides.json').read_text(encoding='utf-8'))
    if data.get('version') != 1 or not isinstance(data.get('guides'), list):
        raise ValueError('invalid_source_guides')
    result = []
    seen = set()
    for item in data['guides']:
        if not isinstance(item, dict):
            raise ValueError('invalid_source_guide')
        for key in ('id', 'label', 'advice'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError('invalid_source_guide_text')
        for key in ('keywords', 'domains'):
            if (not isinstance(item.get(key), list)
                    or any(not isinstance(v, str) or not v.strip() for v in item[key])):
                raise ValueError('invalid_source_guide_list')
        if item['id'] in seen:
            raise ValueError('duplicate_source_guide')
        seen.add(item['id'])
        # A domain is a query hint, never an allowlist or a trust certificate.
        for domain in item['domains']:
            if not re.fullmatch(r'[a-z0-9]+(?:[a-z0-9.-]*[a-z0-9])?', domain):
                raise ValueError('invalid_source_domain')
        result.append(item)
    return tuple(result)


def _message_text(value: Any) -> str:
    if isinstance(value, str):
        return value[-_MAX_MESSAGE_CHARS:]
    if isinstance(value, list):
        # Text blocks only; never stringify attachments or private media handles.
        parts = []
        for block in value:
            if (isinstance(block, dict) and block.get('type') in ('text', 'input_text')
                    and isinstance(block.get('text'), str)):
                parts.append(block['text'])
        return '\n'.join(parts)[-_MAX_MESSAGE_CHARS:]
    return ''


def _keyword_matches(text: str, keyword: str) -> bool:
    keyword = keyword.casefold()
    if re.fullmatch(r'[a-z0-9 ]+', keyword):
        return re.search(r'(?<![a-z0-9])' + re.escape(keyword) + r'(?![a-z0-9])', text) is not None
    return keyword in text


def select_guides(message: Any) -> tuple[dict[str, Any], ...]:
    """Cheap topic hints, not source scoring or a replacement for model judgment."""
    text = _message_text(message).casefold()
    if not text:
        return ()
    matched = []
    for order, guide in enumerate(_guides()):
        count = sum(_keyword_matches(text, key) for key in guide['keywords'])
        if count:
            matched.append((-count, order, guide))
    matched.sort(key=lambda item: (item[0], item[1]))
    return tuple(item[2] for item in matched[:_MAX_GUIDES])


def build_context(message: Any = None) -> str:
    """Build local guidance without copying the user's message into it."""
    parts = [_policy()]
    selected = select_guides(message)
    if selected:
        parts.append('\n可选中文来源导航（仅在问题涉及对应地区/主体且用户允许中文来源时使用；关键词命中不决定地区）：')
        for guide in selected:
            domains = '、'.join(guide['domains']) or '以目标机构、作者或原始发布者实际域名为准'
            parts.append(f"{guide['label']}：候选域名 {domains}。{guide['advice']}")
    return '\n'.join(parts)


def pre_llm_call(user_message=None, **kwargs):
    """Hermes observer-hook contract: request-only context, no permission changes."""
    if os.environ.get('MIMI_SEARCH_STRATEGY_DISABLED', '').strip().lower() in ('1', 'true', 'yes'):
        return None
    try:
        return {'context': build_context(user_message)}
    except (OSError, ValueError, TypeError, KeyError):
        # Optional guidance must not take down an otherwise usable Hermes turn.
        # Never log user content, queries, credentials or raw file content.
        _LOG.warning('mimi_search_strategy unavailable: check local policy/catalog files')
        return None


def register(ctx):
    ctx.register_hook('pre_llm_call', pre_llm_call)
