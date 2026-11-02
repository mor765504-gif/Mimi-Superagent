"""Official source deadlines only. RFC 5545 calendar bytes; no writes or network."""
from datetime import date, datetime, timezone
import re
from urllib.parse import quote, urlsplit
from uuid import UUID


def _aware(value):
    if isinstance(value, str):
        try: value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError: return None
    return value if isinstance(value, datetime) and value.tzinfo is not None else None


def _date(value):
    if isinstance(value, date) and not isinstance(value, datetime): return value
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        try: return date.fromisoformat(value)
        except ValueError: pass
    return None


def _deadline(row):
    raw = row.get('raw_json') or {}
    # Only explicit source date precision is used; midnight is not proof of a
    # date-only deadline. The collector's original dueText can retain pure dates.
    original_date = _date(raw.get('dueText'))
    if original_date: return original_date
    if raw.get('due_precision') == 'date':
        return _date(raw.get('due_date'))
    return _date(row.get('due_at')) or _aware(row.get('due_at'))


def _cancelled(row):
    raw = row.get('raw_json') or {}
    return raw.get('cancelled') is True or str(raw.get('status', '')).lower() in ('cancelled', 'canceled') or str(raw.get('source_status', '')).lower() in ('cancelled', 'canceled')


def read_deadlines(conn):
    """Read every authorized official deadline, without a summary-row limit."""
    cursor = conn.execute('''SELECT a.id,a.title,a.due_at,a.submission_status,
      a.source_updated_at,a.updated_at,a.raw_json,c.name AS course_name,
      a.raw_json->>'url' AS url
      FROM assignments a
      JOIN courses c ON c.id=a.course_id AND c.source_id=a.source_id
      JOIN sources s ON s.id=a.source_id
      WHERE s.enabled=true ORDER BY a.due_at NULLS LAST,a.id''')
    rows = cursor.fetchall()
    if rows and not isinstance(rows[0], dict):
        names = [getattr(col, 'name', None) or col[0] for col in cursor.description]
        rows = [dict(zip(names, row)) for row in rows]
    return [row for row in rows if not _cancelled(row) and _deadline(row) is not None]


def _text(value):
    text = str(value or '').replace('\r\n', '\n').replace('\r', '\n')
    text = ''.join(char for char in text if char in ('\n', '\t') or (ord(char) >= 32 and ord(char) != 127))
    return text.replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\n', '\\n')


def _fold(line):
    # Fold on Unicode boundaries; continuation whitespace counts toward 75 bytes.
    parts, current, size = [], '', 0
    for char in line:
        width = len(char.encode('utf-8'))
        if size + width > 75:
            parts.append(current); current, size = ' ', 1
        current += char; size += width
    parts.append(current)
    return '\r\n'.join(parts)


def _utc(value):
    return value.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _url(value):
    if not isinstance(value, str) or re.search(r'[\x00-\x20\x7f\\]', value): return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None or parsed.password is not None: return None
        parsed.port
    except ValueError: return None
    return quote(value, safe=":/?#[]@!$&'()*+,;=%-._~")


def render_deadline_calendar(rows, *, calendar_name='AssistHub 正式截止', generated_at=None):
    """Render VEVENTs at source due times, with no invented duration or alarms.

    LAST-MODIFIED uses the source modification timestamp when present, otherwise
    the imported assignment update timestamp. Missing/naive dates are not guessed.
    Source submission status is informational and never a personal completion flag.
    """
    generated_at = generated_at or datetime.now(timezone.utc)
    if _aware(generated_at) is None: raise ValueError('generated_at_requires_timezone')
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//AssistHub//Official Deadlines//ZH',
             'CALSCALE:GREGORIAN', 'X-WR-CALNAME:' + _text(calendar_name)]
    seen = set()
    for row in sorted(rows, key=lambda value: str(value['id'])):
        due = _deadline(row)
        if due is None or _cancelled(row): continue
        uid = str(UUID(str(row['id'])))
        if uid in seen: raise ValueError('duplicate_assignment_uid')
        seen.add(uid)
        timestamps = [value for value in (_aware(row.get('source_updated_at')), _aware(row.get('updated_at'))) if value]
        modified = max(timestamps) if timestamps else None
        lines += ['BEGIN:VEVENT', 'UID:' + uid, 'DTSTAMP:' + _utc(modified or generated_at)]
        if modified: lines.append('LAST-MODIFIED:' + _utc(modified))
        lines.append('DTSTART:' + _utc(due) if isinstance(due, datetime) else 'DTSTART;VALUE=DATE:' + due.strftime('%Y%m%d'))
        summary = '正式截止：' + (str(row.get('course_name')) + ' · ' if row.get('course_name') else '') + str(row.get('title') or '未命名作业')
        description = '来源正式截止。\n源提交状态：' + str(row.get('submission_status') or '未知') + '\n个人完成状态：未在此订阅中判定；源提交状态不等于个人任务完成确认。'
        lines += ['SUMMARY:' + _text(summary), 'DESCRIPTION:' + _text(description), 'TRANSP:TRANSPARENT']
        url = _url(row.get('url'))
        if url: lines.append('URL:' + url)
        lines.append('END:VEVENT')
    lines.append('END:VCALENDAR')
    return ('\r\n'.join(_fold(line) for line in lines) + '\r\n').encode('utf-8')
