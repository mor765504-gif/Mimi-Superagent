"""Task-local search guidance over Hermes' existing web and media-evidence tools.

No network I/O, provider selection, credentials, model calls or persistent state.
The hook returns ephemeral context; it does not replace the native tool loop.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

STRATEGY_VERSION = '1.1'

_LOG = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parent
_MAX_GUIDES = 2
_MAX_MESSAGE_CHARS = 24000
_MAX_POLICY_CHARS = 9000

_SCOPED_REF_RE = re.compile(
    r'(?<![a-z0-9_-])(?:src|img|evd):[a-z0-9][a-z0-9_-]{3,63}(?!\.[a-z0-9]|[a-z0-9_:/-])',
    re.IGNORECASE,
)

_NO_WEB_RE = re.compile(
    r'(?:'
    r'(?:不要|无需|不用|禁止|切勿|不得|别|無需)\s*(?:联网|上网|搜索网络|网络搜索|网页搜索|调用搜索|聯網|上網|搜索網絡|網絡搜索|網頁搜索|調用搜索)'
    r'|不联网|不聯網'
    r'|(?:仅|只|僅)(?:根据|基于|依据|使用|根據|基於|依據)(?:下文|上文|以下材料|给定材料|提供材料|本文|上述文本|給定材料)'
    r'|\b(?:do\s+not|don\'t|never|without)\s+(?:use\s+)?'
    r'(?:web\s+search|search\s+the\s+web|browse\s+the\s+web|internet\s+search|online\s+search)\b'
    r'|\bno\s+(?:web|internet|online)\s+search\b'
    r'|\boffline\s+only\b'
    r')',
    re.IGNORECASE,
)

_NO_CHINESE_SOURCES_RE = re.compile(
    r'(?:'
    r'(?:禁止|不要|不用|不使用|排除|不得使用|切勿使用|拒绝|拒絕)\s*(?:任何\s*)?'
    r'(?:中文|国内|内地|简体|簡體|內地|國內)(?:来源|信源|网站|资料|材料|媒体|网页|來源|網站|資料|媒體|網頁)'
    r'|(?:仅限|只用|只允许|仅使用|只查|仅查|限定|僅限|只允許|僅使用|僅查)\s*'
    r'(?:英文|外文|非中文)(?:来源|信源|网站|资料|材料|文献|网页|來源|網站|資料|文獻|網頁)'
    r'|\b(?:no|without|exclude|avoid|forbid|do\s+not\s+use|don\'t\s+use)\s+(?:any\s+)?'
    r'chinese(?:-language)?\s+(?:sources?|websites?|pages?|materials?|media|results?)\b'
    r'|\b(?:only\s+(?:use\s+)?english(?:-language)?\s+(?:sources?|websites?|materials?|papers?)'
    r'|english(?:-language)?\s+(?:sources?|websites?|materials?|papers?)\s+only'
    r'|use\s+english(?:-language)?\s+sources?\s+only)\b'
    r')',
    re.IGNORECASE,
)

_NO_IMAGES_RE = re.compile(
    r'(?:'
    r'(?:不要|无需|不用|禁止|不展示|不附|無需|不顯示)\s*(?:任何\s*)?'
    r'(?:图片|配图|图像|照片|搜图|图搜|圖片|配圖|圖像|搜圖|圖搜)'
    r'|(?:纯文字|纯文本|仅文字|純文字|純文本|僅文字)(?:回答|输出|回复|即可|輸出|回覆)?'
    r'|\b(?:no\s+(?:images?|photos?|pictures?)'
    r'|without\s+(?:any\s+)?(?:images?|photos?|pictures?)'
    r'|do\s+not\s+(?:include|search|use|show)\s+(?:any\s+)?(?:images?|photos?|pictures?)'
    r'|text[- ]only(?:\s+(?:response|reply|output|mode))?)\b'
    r')',
    re.IGNORECASE,
)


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


def _extract_text_parts(value: Any, *, _depth: int = 0) -> list[str]:
    if _depth > 4:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        # Text blocks only; never stringify attachments or private media handles.
        parts: list[str] = []
        for block in value:
            parts.extend(_extract_text_parts(block, _depth=_depth + 1))
        return parts
    if isinstance(value, Mapping):
        block_type = value.get('type')
        if block_type in ('text', 'input_text') and isinstance(value.get('text'), str):
            return [value['text']]
        if block_type is None:
            parts = []
            if value.get('role') in (None, 'user') and 'content' in value:
                parts.extend(_extract_text_parts(value['content'], _depth=_depth + 1))
            if isinstance(value.get('prompt_hint'), str):
                parts.append(value['prompt_hint'])
            return parts
    return []


def _message_text(value: Any) -> str:
    parts = _extract_text_parts(value)
    if not parts:
        return ''
    return '\n'.join(parts)[-_MAX_MESSAGE_CHARS:]


def _has_scoped_refs(value: Any, text: str | None = None) -> bool:
    haystack = _message_text(value) if text is None else text
    if haystack and _SCOPED_REF_RE.search(haystack):
        return True
    if isinstance(value, Mapping):
        refs = value.get('selected_refs')
        if isinstance(refs, (list, tuple)):
            return any(isinstance(r, str) and _SCOPED_REF_RE.fullmatch(r.strip()) for r in refs)
    return False


def inspect_turn_signals(message: Any) -> dict[str, bool]:
    """Deterministic local turn flags; never replaces model task/modality judgment."""
    text = _message_text(message).casefold()
    if not text and not isinstance(message, Mapping):
        return {
            'no_web': False,
            'no_chinese_sources': False,
            'no_images': False,
            'has_scoped_refs': False,
        }
    return {
        'no_web': bool(text and _NO_WEB_RE.search(text)),
        'no_chinese_sources': bool(text and _NO_CHINESE_SOURCES_RE.search(text)),
        'no_images': bool(text and _NO_IMAGES_RE.search(text)),
        'has_scoped_refs': _has_scoped_refs(message, text),
    }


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
    signals = inspect_turn_signals(message)
    if signals['no_web'] or signals['no_chinese_sources']:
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
    signals = inspect_turn_signals(message)
    selected = () if (signals['no_web'] or signals['no_chinese_sources']) else select_guides(message)
    if selected:
        parts.append('\n可选中文来源导航（仅在问题涉及对应地区/主体且用户允许中文来源时使用；关键词命中不决定地区）：')
        for guide in selected:
            domains = '、'.join(guide['domains']) or '以目标机构、作者或原始发布者实际域名为准'
            parts.append(f"{guide['label']}：候选域名 {domains}。{guide['advice']}")
    notes = []
    if signals['no_web']:
        notes.append('当前轮约束：用户已要求不联网或仅基于给定材料作答；不要调用 web_search、web_extract、search_sources、read_source 或 image_search。')
    else:
        if signals['no_chinese_sources']:
            notes.append('当前轮约束：用户已排除中文来源或限定英文信源；文字与图片检索均须遵守该来源限制，不启用中文来源候选域名。')
        if signals['no_images']:
            notes.append('当前轮约束：用户已要求纯文字或不配图；不要调用 image_search，也不输出图片组件。')
        if signals['has_scoped_refs']:
            notes.append('当前轮追问提示：输入已关联会话内可信引用（src:/img:/evd:）；优先复用已绑定来源、已读证据与已选图片，仅针对未覆盖的新缺口或时效变化补查。')
    if notes:
        parts.append('\n' + '\n'.join(notes))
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
