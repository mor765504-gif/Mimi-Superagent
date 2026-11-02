"""Codes published directly in post text or HTML tables (no model call).

Produces the same payload shape as the vision extractor so both paths share
validate.validate_extraction. Only explicit structures are accepted: a table
with a code column, or a line that names both a group and a "code".
"""
from __future__ import annotations

import re
from typing import List

CODE_TOKEN = r'([A-Z0-9]{4,10})'
LINE_RE = re.compile(
    r'(?P<activity>tutorial|tut|workshop|seminar|lecture|group|tg|class)\s*(?:group\s*)?[-#:]?\s*(?P<group>\d{1,3})\b'
    r'.*?\bcode\b\s*(?:is\s*)?[:=\-]?\s*' + CODE_TOKEN,
    re.I)


STOPWORDS = {'CODE', 'CODES', 'WEEK', 'TUTORIAL', 'ROOM', 'DATE', 'TIME', 'GROUP', 'CLASS', 'BELOW', 'ABOVE'}


def _looks_like_code(token: str) -> bool:
    if not re.fullmatch(r'[A-Z0-9]{4,10}', token) or token.isdigit():
        return False
    return token not in STOPWORDS


def parse_tables(tables: List[List[List[str]]]) -> List[dict]:
    rows = []
    for table in tables or []:
        if not table:
            continue
        header = [c.lower() for c in table[0]]
        code_col = next((i for i, h in enumerate(header) if 'code' in h), None)
        group_col = next((i for i, h in enumerate(header) if any(k in h for k in ('group', 'tutorial', 'class', 'tg'))), None)
        if code_col is None or group_col is None:
            continue
        date_col = next((i for i, h in enumerate(header) if 'date' in h or 'day' in h), None)
        time_col = next((i for i, h in enumerate(header) if 'time' in h), None)
        type_col = next((i for i, h in enumerate(header) if 'type' in h or 'activity' in h), None)
        for cells in table[1:]:
            if len(cells) <= max(code_col, group_col):
                continue
            code = re.sub(r'\s+', '', cells[code_col]).upper()
            if not _looks_like_code(code):
                continue
            rows.append({'course_code': None, 'week': None,
                         'date': cells[date_col] if date_col is not None and date_col < len(cells) else None,
                         'activity_type': cells[type_col] if type_col is not None and type_col < len(cells) else header[group_col],
                         'tutorial_group': cells[group_col],
                         'class_time': cells[time_col] if time_col is not None and time_col < len(cells) else None,
                         'attendance_code': code, 'confidence': 1.0})
    return rows


def parse_lines(text: str) -> List[dict]:
    rows = []
    for line in (text or '').splitlines():
        m = LINE_RE.search(line)
        if not m or not _looks_like_code(m.group(3).upper()):
            continue
        rows.append({'course_code': None, 'week': None, 'date': None, 'activity_type': m.group('activity'),
                     'tutorial_group': m.group('group'), 'class_time': None,
                     'attendance_code': m.group(3).upper(), 'confidence': 1.0})
    return rows


def parse_post_text(text: str, tables) -> dict:
    rows = parse_tables(tables) or parse_lines(text)
    return {'is_attendance_table': bool(rows), 'rows': rows, 'notes': 'text_parser'}
