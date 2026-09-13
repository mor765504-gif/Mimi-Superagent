"""Deterministic validation of extracted attendance rows. No model calls."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence

CODE_RE = re.compile(r'^[A-Z0-9?]{4,10}$')
VERIFIED_CONFIDENCE = 0.99
MONTHS = {m: i for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
ACTIVITIES = [('tutorial', 'Tutorial'), ('tut', 'Tutorial'), ('workshop', 'Workshop'), ('seminar', 'Seminar'),
              ('lecture', 'Lecture'), ('applied', 'Applied'), ('lab', 'Laboratory'), ('practical', 'Practical')]


@dataclass
class TeachingWeek:
    week: int
    starts_on: date
    ends_on: date
    source: str


@dataclass
class Candidate:
    course_code: str
    week: int
    activity_type: str
    tutorial_group: str
    tutorial_group_raw: Optional[str]
    class_date: Optional[date]
    class_time: Optional[str]
    attendance_code: str
    confidence: float
    status: str               # verified | ambiguous
    notes: List[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)

    @property
    def key(self):
        return (self.course_code, self.week, self.activity_type, self.tutorial_group)


@dataclass
class Validation:
    candidates: List[Candidate]
    notes: List[str]
    structural_error: Optional[str] = None
    is_attendance: bool = True

    @property
    def has_uncertain_code(self) -> bool:
        return any('?' in c.attendance_code for c in self.candidates)

    @property
    def needs_retry(self) -> bool:
        return self.structural_error is not None or self.has_uncertain_code


def normalize_group(value) -> Optional[str]:
    """'03', 'T3', 'Tutorial 3', 'TG 03', 'Group 3' -> '3'. Non-numeric kept upper-cased."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r'(\d{1,3})', text)
    if match:
        return str(int(match.group(1)))
    return re.sub(r'\s+', ' ', text).upper()


def normalize_activity(value) -> str:
    text = str(value or '').strip().lower()
    for needle, label in ACTIVITIES:
        if text.startswith(needle) or needle in text.split():
            return label
    return 'Tutorial' if not text else text.title()


def normalize_code(value) -> str:
    return re.sub(r'\s+', '', str(value or '')).upper()


def parse_class_date(value, period_year: int) -> Optional[date]:
    text = str(value or '').strip()
    if not text:
        return None
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})$', text)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r'(\d{1,2})\s*(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})', text)  # "Tuesday, 8 Sep"
    if m and m.group(2)[:3].lower() in MONTHS:
        return _safe_date(period_year, MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    m = re.search(r'([A-Za-z]{3,9})\s+(\d{1,2})', text)  # "Sep 8"
    if m and m.group(1)[:3].lower() in MONTHS:
        return _safe_date(period_year, MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    m = re.search(r'(\d{1,2})[./](\d{1,2})[./](\d{2,4})', text)  # 8.9.2026 (day first, Malaysia)
    if m:
        year = int(m.group(3)); year = year + 2000 if year < 100 else year
        return _safe_date(year, int(m.group(2)), int(m.group(1)))
    return None


def _safe_date(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def week_of_date(day: date, calendar: Sequence[TeachingWeek]) -> Optional[TeachingWeek]:
    for tw in calendar:
        if tw.starts_on <= day <= tw.ends_on:
            return tw
    return None


def validate_extraction(payload, *, course_code: str, week_hint: Optional[int], week_hint_source: Optional[str],
                        period_year: int, calendar: Sequence[TeachingWeek], min_confidence: float = VERIFIED_CONFIDENCE) -> Validation:
    notes: List[str] = []
    if not isinstance(payload, dict) or not isinstance(payload.get('rows'), list):
        return Validation([], notes, structural_error='rows_missing')
    if payload.get('is_attendance_table') is False and not payload['rows']:
        return Validation([], notes, is_attendance=False)

    parsed = []
    for i, row in enumerate(payload['rows']):
        if not isinstance(row, dict):
            return Validation([], notes, structural_error=f'row_{i}_not_object')
        code = normalize_code(row.get('attendance_code'))
        if not code:
            notes.append(f'row_{i}_without_code_skipped')
            continue
        if not CODE_RE.match(code):
            return Validation([], notes, structural_error=f'row_{i}_code_malformed')
        group_raw = row.get('tutorial_group')
        group = normalize_group(group_raw)
        if group is None:
            return Validation([], notes, structural_error=f'row_{i}_group_missing')
        try:
            confidence = float(row.get('confidence'))
        except (TypeError, ValueError):
            return Validation([], notes, structural_error=f'row_{i}_confidence_invalid')
        row_course = normalize_code(row.get('course_code')) or course_code
        row_notes = []
        if row_course != course_code:
            row_notes.append(f'image_course_{row_course}_differs_from_post_course')
        parsed.append((row, code, group, group_raw, confidence, parse_class_date(row.get('date'), period_year), row_notes))

    if not parsed:
        return Validation([], notes, is_attendance=bool(payload.get('is_attendance_table')))

    # Week: heading/title hint is authoritative; visible dates cross-check it.
    dated = [(p[5], week_of_date(p[5], calendar)) for p in parsed if p[5]]
    date_weeks = [tw.week for _, tw in dated if tw]
    week = week_hint
    week_conflict = False
    if week is None:
        visible = [normalize_week(p[0].get('week')) for p in parsed]
        visible = [w for w in visible if w]
        if visible and len(set(visible)) == 1:
            week, week_source = visible[0], 'image_text'
        elif date_weeks:
            week = max(set(date_weeks), key=date_weeks.count)
            week_source = 'image_dates'
        else:
            return Validation([], notes, structural_error='week_undetermined')
        notes.append(f'week_from_{week_source}')
    else:
        if date_weeks and all(abs(w - week) > 1 for w in date_weeks):
            reliable = all(tw.source != 'assumed_contiguous' for _, tw in dated if tw)
            notes.append(f'visible_dates_suggest_week_{max(set(date_weeks), key=date_weeks.count)}_not_{week}')
            week_conflict = reliable

    candidates: Dict[tuple, Candidate] = {}
    for row, code, group, group_raw, confidence, class_date, row_notes in parsed:
        activity = normalize_activity(row.get('activity_type'))
        status = 'verified'
        reasons = list(row_notes)
        if '?' in code:
            status = 'ambiguous'; reasons.append('uncertain_characters')
        if confidence < min_confidence:
            status = 'ambiguous'; reasons.append(f'confidence_{confidence:.2f}')
        if week_conflict:
            status = 'ambiguous'; reasons.append('week_conflict')
        row_week = week
        if class_date and week is not None:
            tw = week_of_date(class_date, calendar)
            if tw and tw.week != week:
                if not week_conflict and week in date_weeks:
                    # Table spills into an adjacent week (e.g. MGM3782 lists next
                    # Monday's classes): the row's own date decides its week.
                    row_week = tw.week
                    reasons.append(f'row_week_from_class_date_{tw.week}')
                else:
                    reasons.append(f'class_date_in_week_{tw.week}')
        cand = Candidate(course_code, row_week, activity, group, None if group_raw is None else str(group_raw), class_date,
                         (str(row.get('class_time')).strip() or None) if row.get('class_time') is not None else None,
                         code, confidence, status, reasons, raw=row)
        prev = candidates.get(cand.key)
        if prev is None:
            candidates[cand.key] = cand
        elif prev.attendance_code != cand.attendance_code:
            prev.status = 'ambiguous'
            prev.notes.append(f'conflicting_duplicate_code_{cand.attendance_code}')
    return Validation(list(candidates.values()), notes)


def normalize_week(value) -> Optional[int]:
    try:
        week = int(str(value).strip())
    except (TypeError, ValueError):
        m = re.search(r'(\d{1,2})', str(value or ''))
        week = int(m.group(1)) if m else 0
    return week if 1 <= week <= 20 else None


def contiguous_calendar(week1: date, weeks: int = 12, reliable_through: int = 8) -> List[TeachingWeek]:
    return [TeachingWeek(w, week1 + timedelta(days=7 * (w - 1)), week1 + timedelta(days=7 * (w - 1) + 6),
                         'derived_from_announcements' if w <= reliable_through else 'assumed_contiguous')
            for w in range(1, weeks + 1)]


def decide_code_write(existing: Optional[dict], new: Candidate, *, existing_asset_live: bool) -> tuple:
    """Return (action, previous_code). action in insert|update|keep.

    - never downgrade a verified code to ambiguous while its evidence is live;
    - a changed verified code records previous_code (drives code_changed).
    """
    if existing is None:
        return 'insert', None
    same = existing['attendance_code'] == new.attendance_code and existing['status'] == new.status
    if same:
        return 'touch', existing.get('previous_code')
    if existing['status'] == 'verified' and new.status == 'ambiguous' and existing_asset_live:
        return 'keep', existing.get('previous_code')
    previous = existing['attendance_code'] if existing['status'] == 'verified' and existing['attendance_code'] != new.attendance_code else existing.get('previous_code')
    return 'update', previous
