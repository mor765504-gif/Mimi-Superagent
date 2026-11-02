"""Read-only G0 TeachingCalendar, matching calendar.mjs; no DB client or writes.

query(sql, params) returns rows or {rows, timezone?, explicit_breaks?, evidence_refs?}.
Plain PG teaching_weeks supplies no structured break evidence: gaps are unknown.
Loader revisions bind PG source text as well as the canonical snapshot; reload to
recompute them. calendarRevision hashes a standalone G0 snapshot, excluding revision.
"""
import hashlib
import json
import re
from datetime import date as Date, datetime
from zoneinfo import ZoneInfo

from adapters.moodle_gateway.contract import validate_teaching_calendar

TIMEZONE = 'Asia/Kuala_Lumpur'
SQL = 'SELECT teaching_period, week, starts_on, ends_on, source FROM teaching_weeks WHERE teaching_period=%s ORDER BY week'


def _canonical(value):
    if isinstance(value, dict):
        return {k:_canonical(v) for k,v in value.items()}
    if isinstance(value, list):
        return [_canonical(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _encode(value):
    return json.dumps(_canonical(value), sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def _digest(value):
    return hashlib.sha256(_encode(value).encode('utf-8')).hexdigest()


def _snapshot(calendar):
    checked = validate_teaching_calendar(calendar)
    return {'period':checked['period'], 'timezone':checked['timezone'],
            'weeks':sorted(checked['weeks'],key=lambda row:row['start_date']),
            'explicit_breaks':sorted([{**row,'evidence_refs':sorted(row['evidence_refs'],key=_encode)}
                                      for row in checked['explicit_breaks']],key=lambda row:row['start_date']),
            'evidence_refs':sorted(checked['evidence_refs'],key=_encode)}


def calendarRevision(calendar):
    return _digest(_snapshot(calendar))


def loadTeachingCalendar(period, options=None, *, query=None):
    query = query if query is not None else (options or {}).get('query')
    if not callable(query):
        raise ValueError('calendar query is required')
    result = query(SQL, (period,))
    rows = result.get('rows') if isinstance(result, dict) else result
    if not isinstance(rows, (list, tuple)):
        raise ValueError('calendar query must return rows')
    metadata = result if isinstance(result, dict) else {}
    sources = []
    for row in rows:
        if row.get('teaching_period') is not None and row['teaching_period'] != period:
            raise ValueError('calendar period mismatch')
        def iso(value):
            return value.isoformat() if isinstance(value, Date) and not isinstance(value, datetime) else value
        sources.append({'week':row['week'], 'start_date':iso(row['starts_on']),
                        'end_date':iso(row['ends_on']), 'source':row.get('source')})
    sources.sort(key=lambda row:row['start_date'])
    calendar = {'period':period, 'timezone':metadata.get('timezone',TIMEZONE), 'revision':'pending',
                'weeks':[{k:row[k] for k in ('week','start_date','end_date')} for row in sources],
                'explicit_breaks':metadata.get('explicit_breaks',[]), 'evidence_refs':metadata.get('evidence_refs',[])}
    calendar['revision'] = _digest({'calendar':_snapshot(calendar), 'sources':sources})
    return validate_teaching_calendar(calendar)


def _local_date(value, timezone):
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError('timezone-aware timestamp required')
        return value.astimezone(ZoneInfo(timezone)).date().isoformat()
    if isinstance(value, Date):
        return value.isoformat()
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        return Date.fromisoformat(value).isoformat()
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})',value):
        if not value.endswith('Z') and (int(value[-5:-3]) > 23 or int(value[-2:]) > 59):
            raise ValueError('invalid timestamp offset')
        return _local_date(datetime.fromisoformat(value.replace('Z','+00:00')),timezone)
    raise ValueError('date or timezone-aware timestamp required')


def weekFor(date, calendar):
    checked = validate_teaching_calendar(calendar) if calendar is not None else None
    day = _local_date(date,checked['timezone'] if checked else TIMEZONE)
    result = {'week':None, 'reason':'unknown', 'calendar_revision':checked['revision'] if checked else None}
    if checked:
        for row in checked['weeks']:
            if row['start_date'] <= day <= row['end_date']:
                return {**result,'week':row['week'],'reason':'teaching'}
        for row in checked['explicit_breaks']:
            if row['start_date'] <= day <= row['end_date']:
                return {**result,'reason':'break'}
    return result
