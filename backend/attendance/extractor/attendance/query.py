"""get_my_attendance_codes(week): deterministic Neon lookup, zero model calls."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

STATES = ('not_published', 'candidate_found', 'resource_unreadable', 'extraction_ambiguous', 'group_unknown', 'code_verified')
MY_TZ = timezone(timedelta(hours=8))  # Monash Malaysia


def today_local(now: Optional[datetime] = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(MY_TZ).date()


def _code_view(row: dict) -> dict:
    return {
        'activity_type': row['activity_type'], 'tutorial_group': row['tutorial_group'],
        'tutorial_group_raw': row.get('tutorial_group_raw'), 'attendance_code': row['attendance_code'],
        'status': row['status'], 'confidence': float(row['confidence']),
        'class_date': row['class_date'].isoformat() if row.get('class_date') else None,
        'class_time': row.get('class_time'),
        'notes': row.get('validation_notes') or [],
        'evidence': {'source_kind': row['source_kind'], 'post_url': row.get('source_post_url'),
                     'asset_url': row.get('source_asset_url'), 'asset_sha256': row.get('source_asset_sha256'),
                     'extracted_at': row['extracted_at'].isoformat() if row.get('extracted_at') else None},
    }


def compute_course_view(course_code: str, week: int, my_classes: List[dict], codes: List[dict],
                        assets: List[dict], doc_checks: List[dict], posts: List[dict]) -> dict:
    """Pure state machine. Never turns unreadable/uncertain evidence into 'no code'."""
    view = {'course_code': course_code, 'week': week, 'state': 'not_published', 'attendance_code': None,
            'my_class': None, 'needs_group_mapping': False, 'candidates': [], 'reasons': []}
    stale_codes = any(not c.get('source_live', True) for c in codes)
    codes = [c for c in codes if c.get('source_live', True)]
    unreadable = [a for a in assets if a['fetch_status'] == 'unreadable' or a['extraction_status'] == 'resource_unreadable']
    pending = [a for a in assets if a['extraction_status'] == 'pending']
    uncertain = [a for a in assets if a['extraction_status'] in ('extraction_ambiguous', 'failed')]
    latest_doc = doc_checks[0] if doc_checks else None

    if my_classes:
        mine = None
        for cls in my_classes:
            mine = next((c for c in codes if c['activity_type'] == cls['activity_type'] and c['tutorial_group'] == cls['tutorial_group']), None)
            if mine:
                break
        view['my_class'] = {'activity_type': my_classes[0]['activity_type'], 'tutorial_group': my_classes[0]['tutorial_group']}
        if mine and mine['status'] == 'verified':
            view.update(state='code_verified', attendance_code=mine['attendance_code'], **{'detail': _code_view(mine)})
            return view
        if mine:
            view.update(state='extraction_ambiguous', candidates=[_code_view(mine)])
            view['reasons'].append('my_row_uncertain')
            return view
    elif codes:
        view.update(state='group_unknown', needs_group_mapping=True, candidates=[_code_view(c) for c in codes])
        return view

    if unreadable:
        view['state'] = 'resource_unreadable'
        view['reasons'] += [f"{a['source_kind']}:{a.get('fetch_error') or a.get('extraction_error') or 'unreadable'}" for a in unreadable][:5]
    elif pending:
        view['state'] = 'candidate_found'
        view['reasons'].append(f'{len(pending)}_resource(s)_awaiting_extraction')
        if any(a.get('extraction_error') == 'model_quota_exhausted' for a in pending):
            view['reasons'].append('vision_model_quota_exhausted_action_required')
    elif uncertain:
        view['state'] = 'extraction_ambiguous'
        view['reasons'] += [f"{a['source_kind']}:{a.get('extraction_error') or a['extraction_status']}" for a in uncertain][:5]
    elif codes:
        view['state'] = 'extraction_ambiguous'
        view['reasons'].append('my_group_row_missing_from_published_codes')
        view['candidates'] = [_code_view(c) for c in codes]
    elif latest_doc and latest_doc['status'] == 'unreadable':
        view['state'] = 'resource_unreadable'
        view['reasons'].append(f"linked_document:{latest_doc.get('error')}")
    elif stale_codes:
        view['state'] = 'extraction_ambiguous'
        view['reasons'].append('current_source_unverified')
    elif posts:
        view['state'] = 'extraction_ambiguous' if any(a['extraction_status'] == 'not_attendance' for a in assets) else 'candidate_found'
        view['reasons'].append('announcement_found_without_extracted_codes')
    elif latest_doc:
        view['reasons'].append(f"linked_document_checked_{latest_doc['checked_at'].isoformat()}_weeks_{latest_doc.get('weeks_found') or []}")
    return view


def open_moodle_login_alert(conn) -> Optional[dict]:
    """Unresolved login alert written by moodle/login_monitor.mjs, else None."""
    row = conn.execute(
        """SELECT message, payload->>'down_since' AS down_since, created_at FROM attendance_notifications
           WHERE dedupe_key LIKE %s AND NOT (payload ? 'resolved_at') ORDER BY id DESC LIMIT 1""",
        ('moodle_login_required:%',)).fetchone()
    if not row:
        return None
    return {'status': 'login_required', 'down_since': row['down_since'], 'message': row['message'],
            'alerted_at': row['created_at'].isoformat()}


def get_my_attendance_codes(conn, week: Optional[int] = None, teaching_period: str = 'S2 2026', now: Optional[datetime] = None) -> dict:
    login_alert = open_moodle_login_alert(conn)
    today = today_local(now)
    calendar = conn.execute('SELECT week, starts_on, ends_on, source FROM teaching_weeks WHERE teaching_period=%s ORDER BY week',
                            (teaching_period,)).fetchall()
    current = next((r['week'] for r in calendar if r['starts_on'] <= today <= r['ends_on']), None)
    if week is None:
        week = current
    if week is None:
        return {'teaching_period': teaching_period, 'week': None, 'error': 'week_not_in_calendar', 'courses': [],
                'moodle_login_alert': login_alert}
    tw = next((r for r in calendar if r['week'] == week), None)
    week_start = tw['starts_on'] if tw else None

    classes = conn.execute(
        '''SELECT course_code, activity_type, tutorial_group FROM student_class_map
           WHERE teaching_period=%s AND (valid_from IS NULL OR valid_from<=COALESCE(%s::date, valid_from))
             AND (valid_to IS NULL OR valid_to>=COALESCE(%s::date, valid_to))''',
        (teaching_period, week_start, week_start)).fetchall()
    codes = conn.execute('''SELECT c.*, (a.extraction_status='extracted' AND a.fetch_status='fetched'
                              AND a.sha256=c.source_asset_sha256
                              AND (a.parent_asset_id IS NULL OR p.extraction_status='container')) IS TRUE AS source_live
                           FROM attendance_codes c LEFT JOIN attendance_assets a ON a.id=c.source_asset_id
                           LEFT JOIN attendance_assets p ON p.id=a.parent_asset_id
                           WHERE c.teaching_period=%s AND c.week=%s ORDER BY c.course_code, c.tutorial_group''',
                         (teaching_period, week)).fetchall()
    assets = conn.execute(
        '''SELECT a.id, a.course_code, a.source_kind, a.fetch_status, a.fetch_error, a.extraction_status, a.extraction_error
           FROM attendance_assets a LEFT JOIN attendance_posts p ON p.id=a.post_id
           WHERE a.teaching_period=%s AND a.extraction_status NOT IN ('superseded','container') AND a.source_kind<>'linked_document'
             AND (a.week_hint=%s OR (a.week_hint IS NULL AND %s::date IS NOT NULL
                  AND p.posted_at >= (%s::date - 3) AND p.posted_at < (%s::date + 7)
                  AND a.extraction_status IN ('pending','resource_unreadable','extraction_ambiguous','failed')))''',
        (teaching_period, week, week_start, week_start, week_start)).fetchall()
    docs = conn.execute(
        '''SELECT DISTINCT ON (course_code, document_url) course_code, document_url, status, error, weeks_found, checked_at
           FROM attendance_document_checks WHERE teaching_period=%s ORDER BY course_code, document_url, checked_at DESC''',
        (teaching_period,)).fetchall()
    posts = conn.execute('SELECT course_code, post_url FROM attendance_posts WHERE teaching_period=%s AND week_hint=%s',
                         (teaching_period, week)).fetchall()
    known = conn.execute('SELECT DISTINCT course_code FROM attendance_posts WHERE teaching_period=%s', (teaching_period,)).fetchall()

    blocked = conn.execute('''SELECT 1 FROM attendance_assets WHERE teaching_period=%s AND extraction_status='pending'
                              AND extraction_error='model_quota_exhausted' LIMIT 1''', (teaching_period,)).fetchone()
    course_codes = sorted({c['course_code'] for c in classes} | {k['course_code'] for k in known})
    by: Dict[str, dict] = {}
    courses = []
    for code in course_codes:
        courses.append(compute_course_view(
            code, week,
            [c for c in classes if c['course_code'] == code],
            [c for c in codes if c['course_code'] == code],
            [a for a in assets if a['course_code'] == code],
            sorted([d for d in docs if d['course_code'] == code], key=lambda d: d['checked_at'], reverse=True),
            [p for p in posts if p['course_code'] == code]))
        if blocked and courses[-1]['state'] == 'candidate_found' and 'vision_model_quota_exhausted_action_required' not in courses[-1]['reasons']:
            courses[-1]['reasons'].append('vision_model_quota_exhausted_action_required')
    return {'teaching_period': teaching_period, 'week': week, 'current_week': current,
            'week_dates': {'starts_on': tw['starts_on'].isoformat(), 'ends_on': tw['ends_on'].isoformat(), 'source': tw['source']} if tw else None,
            'generated_at': datetime.now(timezone.utc).isoformat(), 'model_calls': 0, 'courses': courses,
            'moodle_login_alert': login_alert}


def render_table(result: dict) -> str:
    alert = result.get('moodle_login_alert')
    lines = [f"!! {alert['message']}"] if alert else []
    lines += [f"{result['teaching_period']} Week {result['week']}"
             + (f" ({result['week_dates']['starts_on']} – {result['week_dates']['ends_on']})" if result.get('week_dates') else '')]
    for c in result['courses']:
        group = c['my_class']['tutorial_group'] if c.get('my_class') else '?'
        if c['state'] == 'code_verified':
            d = c['detail']
            extra = ' '.join(x for x in [d.get('class_date') or '', d.get('class_time') or ''] if x)
            lines.append(f"{c['course_code']}  T{group}  {c['attendance_code']}  {extra}".rstrip())
        else:
            reason = '; '.join(c['reasons'][:2])
            cands = ', '.join(f"{x['tutorial_group']}={x['attendance_code']}" for x in c['candidates'][:8])
            lines.append(f"{c['course_code']}  T{group}  [{c['state']}] {reason} {('candidates: ' + cands) if cands else ''}".rstrip())
    return '\n'.join(lines)
