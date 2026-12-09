"""Bounded offline iCalendar observations, never calendar/Core writes.

UID identifies a single event or series. Recurring instances use the ORIGINAL
RECURRENCE-ID even when moved. SEQUENCE and LAST-MODIFIED/DTSTAMP select source
revisions; equal-version conflicts remain unresolved. Duplicate input is pure
and idempotent. Expansion supports daily/weekly/monthly/yearly rules with finite
COUNT/UNTIL or an explicit half-open date window. Unsupported rules are gaps.
"""
import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from assisthub_core.contracts import canonical_json, content_hash
from .identity import SchoolObjectRef
from .provider import SchoolObservation, SchoolRead

_WEEKDAYS = dict(MO=0,TU=1,WE=2,TH=3,FR=4,SA=5,SU=6)
_MAX_DAYS = 36600
_MAX_OCCURRENCES = 1000
# Strict host intake scans at most ~27 calendar years across ALL series. This
# permits ordinary term timetables while bounding non-emitting ancient rules.
_STRICT_MAX_SCAN_STEPS = 10_000


class _RecurrenceBudget:
    def __init__(self): self.used=0

    def step(self):
        if self.used>=_STRICT_MAX_SCAN_STEPS:
            raise ValueError('ics_recurrence_scan_budget')
        self.used+=1


def _split_unquoted(text, separator, maxsplit=-1):
    """RFC content-line separators inside quoted parameter values are data."""
    parts=[];start=0;quoted=False
    for index,char in enumerate(text):
        if char=='"': quoted=not quoted
        elif char==separator and not quoted:
            parts.append(text[start:index]);start=index+1
            if len(parts)==maxsplit: break
    parts.append(text[start:])
    return parts


def _content_line(line):
    parts=_split_unquoted(line,':',1)
    return (parts[0],':',parts[1]) if len(parts)==2 else (line,'','')


def validate_ics_structure(text):
    """Opt-in fail-closed content-line and component validation.

    The compatibility parser intentionally ignores non-VEVENT components. Native
    intake must validate those too before an ignored component can mean empty.
    This is structural validation, not a claim to support every RFC property.
    """
    import re
    lines=[]
    for line in text.replace('\r\n','\n').replace('\r','\n').split('\n'):
        if line.startswith((' ','\t')):
            if not lines: raise ValueError('ics_bad_folding')
            lines[-1]+=line[1:]
        elif line: lines.append(line)
    stack=[]
    for index,line in enumerate(lines):
        name,sep,value=_content_line(line)
        if (not sep or any(ord(c)<32 and c!='\t' for c in line) or
                not re.fullmatch(r'[A-Za-z0-9-]+(?:;[A-Za-z0-9-]+=(?:"[^"\r\n]*"|[^;:"\r\n]+))*',name)):
            raise ValueError('ics_property_required')
        if name=='BEGIN':
            if not re.fullmatch(r'[A-Za-z0-9-]+',value): raise ValueError('ics_bad_component')
            if not stack:
                if index!=0 or value!='VCALENDAR': raise ValueError('ics_calendar_required')
            elif value=='VCALENDAR' or (value=='VEVENT' and stack!=['VCALENDAR']):
                raise ValueError('ics_nested_event')
            stack.append(value)
        elif name=='END':
            if not stack or stack.pop()!=value: raise ValueError('ics_unbalanced_component')
            if not stack and index!=len(lines)-1: raise ValueError('ics_calendar_required')
        elif not stack:
            raise ValueError('ics_calendar_required')
    if not lines or stack or lines[-1]!='END:VCALENDAR': raise ValueError('ics_unclosed_component')


def _parse(text, *, strict_structure=False):
    lines=[]
    for line in text.replace('\r\n','\n').replace('\r','\n').split('\n'):
        if line.startswith((' ','\t')):
            if not lines: raise ValueError('ics_bad_folding')
            lines[-1]+=line[1:]
        elif line: lines.append(line)
    if not lines or lines[0]!='BEGIN:VCALENDAR' or lines[-1]!='END:VCALENDAR':
        raise ValueError('ics_calendar_required')
    events=[]; event=None; nested=0
    for line in lines[1:-1]:
        if line=='BEGIN:VEVENT':
            if event is not None: raise ValueError('ics_nested_event')
            event={}; continue
        if line=='END:VEVENT':
            if event is None or nested: raise ValueError('ics_unbalanced_event')
            events.append(event);event=None;continue
        if event is None: continue
        if line.startswith('BEGIN:'): nested+=1;continue
        if line.startswith('END:'):
            nested-=1
            if nested<0: raise ValueError('ics_unbalanced_component')
            continue
        if nested: continue  # VALARM is not a school commitment.
        name,sep,value=_content_line(line) if strict_structure else line.partition(':')
        if not sep: raise ValueError('ics_property_required')
        parts=_split_unquoted(name,';') if strict_structure else name.split(';')
        key=parts[0].upper(); params={}
        for part in parts[1:]:
            k,eq,v=part.partition('=')
            if not eq or k.upper() in params: raise ValueError('ics_bad_parameter')
            params[k.upper()]=v.strip('"')
        event.setdefault(key,[]).append((params,value))
    if event is not None: raise ValueError('ics_unclosed_event')
    return events


def _one(event,key,default=None):
    values=event.get(key,())
    if len(values)>1: raise ValueError('ics_duplicate_property')
    return values[0] if values else default


def _time(prop, default_zone=None):
    params,value=prop
    if params.get('VALUE')=='DATE' or len(value)==8:
        if params.get('TZID'): raise ValueError('ics_date_timezone_invalid')
        return datetime.strptime(value,'%Y%m%d').date()
    if params.get('VALUE','DATE-TIME')!='DATE-TIME': raise ValueError('ics_time_type_unsupported')
    if value.endswith('Z'):
        if params.get('TZID'): raise ValueError('ics_utc_timezone_invalid')
        return datetime.strptime(value,'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    zone=params.get('TZID') or default_zone
    if not zone: raise ValueError('ics_floating_timezone_unresolved')
    local=datetime.strptime(value,'%Y%m%dT%H%M%S').replace(tzinfo=ZoneInfo(zone))
    if local.utcoffset()!=local.replace(fold=1).utcoffset():
        raise ValueError('ics_local_time_ambiguous_or_nonexistent')
    return local


def _stamp(value):
    if value is None: return None
    return value.astimezone(timezone.utc).isoformat() if isinstance(value,datetime) else value.isoformat()


def _day(value): return value.date() if isinstance(value,datetime) else value


def _rule_dates(start, event, window_start, window_end, zone, budget=None):
    rule=_one(event,'RRULE')
    if not rule:
        values=[start]
    else:
        if rule[0]: raise ValueError('ics_rrule_parameters_unsupported')
        opts={}
        for pair in rule[1].split(';'):
            key,sep,value=pair.partition('=')
            if not sep or key in opts: raise ValueError('ics_rrule_invalid')
            opts[key]=value
        if set(opts)-{'FREQ','INTERVAL','COUNT','UNTIL','BYDAY','BYMONTHDAY','WKST'}:
            raise ValueError('ics_rrule_unsupported')
        freq=opts.get('FREQ'); interval=int(opts.get('INTERVAL','1'))
        if freq not in ('DAILY','WEEKLY','MONTHLY','YEARLY') or interval<1:
            raise ValueError('ics_rrule_unsupported')
        count=int(opts['COUNT']) if 'COUNT' in opts else None
        if count is not None and not 0<count<=_MAX_OCCURRENCES: raise ValueError('ics_recurrence_bound')
        until=_time(({},opts['UNTIL']),zone) if 'UNTIL' in opts else None
        if count is not None and until is not None: raise ValueError('ics_rrule_count_until_conflict')
        if until is not None and isinstance(until,datetime)!=isinstance(start,datetime):
            raise ValueError('ics_recurrence_time_type_mismatch')
        if count is None and until is None and window_end is None:
            raise ValueError('ics_recurrence_window_required')
        byday=opts.get('BYDAY','').split(',') if 'BYDAY' in opts else None
        if byday and (freq not in ('DAILY','WEEKLY') or any(d not in _WEEKDAYS for d in byday)):
            raise ValueError('ics_byday_unsupported')
        monthdays=[int(d) for d in opts['BYMONTHDAY'].split(',')] if 'BYMONTHDAY' in opts else None
        if monthdays and (freq!='MONTHLY' or any(d==0 or abs(d)>31 for d in monthdays)):
            raise ValueError('ics_bymonthday_unsupported')
        wkst=opts.get('WKST','MO')
        if wkst not in _WEEKDAYS: raise ValueError('ics_week_start_invalid')
        values=[]; emitted=0; current=start
        anchor=_day(start)-timedelta(days=(_day(start).weekday()-_WEEKDAYS[wkst])%7)
        for elapsed in range(_MAX_DAYS):
            if budget is not None: budget.step()
            if until is not None and current>until: break
            if window_end is not None and _day(current)>=window_end: break
            day=_day(current); month_delta=(day.year-_day(start).year)*12+day.month-_day(start).month
            if freq=='DAILY': matches=elapsed%interval==0
            elif freq=='WEEKLY':
                week=(day-anchor).days//7
                matches=week%interval==0 and day.weekday() in (
                    [_WEEKDAYS[x] for x in byday] if byday else [_day(start).weekday()])
            elif freq=='MONTHLY':
                last=calendar.monthrange(day.year,day.month)[1]
                days=[d if d>0 else last+1+d for d in monthdays] if monthdays else [_day(start).day]
                matches=month_delta%interval==0 and day.day in days
            else:
                matches=(day.year-_day(start).year)%interval==0 and (day.month,day.day)==(_day(start).month,_day(start).day)
            if freq=='DAILY' and byday: matches=matches and day.weekday() in [_WEEKDAYS[x] for x in byday]
            if matches:
                emitted+=1; values.append(current)
                if count is not None and emitted>=count: break
            # Calendar-day stepping preserves local wall-clock time over DST.
            current+=timedelta(days=1)
        else: raise ValueError('ics_recurrence_scan_bound')
        if len(values)>_MAX_OCCURRENCES: raise ValueError('ics_recurrence_bound')
    for params,value in event.get('RDATE',()):
        if params.get('VALUE')=='PERIOD': raise ValueError('ics_rdate_period_unsupported')
        values.extend(_time((params,part),zone) for part in value.split(','))
    excluded_values=[_time((params,part),zone) for params,value in event.get('EXDATE',()) for part in value.split(',')]
    excluded={_stamp(value) for value in excluded_values}
    # Explicit EXDATE is a source cancellation, not silence. Keep a tombstone
    # with the original recurrence identity so an existing consumer can cancel
    # a previously observed instance without a second provider database.
    values.extend(excluded_values)
    if any(isinstance(x,datetime)!=isinstance(start,datetime) for x in values):
        raise ValueError('ics_recurrence_time_type_mismatch')
    selected={_stamp(x):x for x in values if
              (window_start is None or _day(x)>=window_start) and (window_end is None or _day(x)<window_end)}
    if len(selected)>_MAX_OCCURRENCES: raise ValueError('ics_recurrence_bound')
    return selected,excluded


class ICSProvider:
    def __init__(self, text, *, site_ref, account_ref, term_ref, course_ref,
                 cohort_ref=None, window_start=None, window_end=None, timezone_ref=None,
                 strict_structure=False, observation_guard=None):
        SchoolObjectRef(site_ref,account_ref,term_ref,course_ref,'ics_event','config',cohort_ref)
        if not isinstance(text,str): raise ValueError('ics_text_required')
        self.text=text
        self.binding=dict(site_ref=site_ref,account_ref=account_ref,term_ref=term_ref,
                          course_ref=course_ref,cohort_ref=cohort_ref)
        self.start=date.fromisoformat(window_start) if window_start is not None else None
        self.end=date.fromisoformat(window_end) if window_end is not None else None
        if self.start and self.end and self.end<=self.start: raise ValueError('ics_window_reversed')
        if timezone_ref: ZoneInfo(timezone_ref)
        self.zone=timezone_ref
        self.strict_structure=strict_structure
        # Optional host budget: called before constructing/copying each observation.
        # False aborts the WHOLE read immediately, including prior series.
        self.observation_guard=observation_guard

    def read_timetable(self, course_ref=None):
        if course_ref is not None and course_ref!=self.binding['course_ref']:
            return SchoolRead('unavailable',gaps=('ics_course_not_supplied',))
        gaps=[]; grouped=defaultdict(dict); conflicted=set()
        try:
            if self.strict_structure: validate_ics_structure(self.text)
            events=_parse(self.text,strict_structure=self.strict_structure)
        except ValueError as exc: return SchoolRead('partial',gaps=(str(exc),))
        for event in events:
            uid=None
            try:
                uid=_one(event,'UID')[1]
                if not uid.strip(): raise ValueError('ics_uid_required')
                rec=_one(event,'RECURRENCE-ID')
                if rec and rec[0].get('RANGE'): raise ValueError('ics_range_unsupported')
                rec_key=_stamp(_time(rec,self.zone)) if rec else None
                sequence=_one(event,'SEQUENCE',({},'0'))[1]
                if not sequence.isdecimal(): raise ValueError('ics_sequence_invalid')
                modified=_one(event,'LAST-MODIFIED') or _one(event,'DTSTAMP')
                version=(int(sequence),_stamp(_time(modified,self.zone)) if modified else '')
                # Order properties and repeated values independently of input order.
                normalized={key:sorted(vals,key=canonical_json) for key,vals in event.items()}
                digest=content_hash(normalized)
                prior=grouped[uid].get(rec_key)
                if prior is None or version>prior[0]:
                    grouped[uid][rec_key]=(version,digest,event)
                    conflicted.discard((uid,rec_key))
                elif version==prior[0] and digest!=prior[1]: conflicted.add((uid,rec_key))
            except (ValueError,TypeError,KeyError) as exc:
                gap=str(exc) if isinstance(exc,ValueError) else 'ics_identity_unresolved'
                if self.strict_structure: return SchoolRead('partial',gaps=(gap,))
                gaps.append(gap)
                if uid: conflicted.add((uid,None))
        observations=[]
        budget=_RecurrenceBudget() if self.strict_structure else None
        for uid, entries in sorted(grouped.items()):
            if any(key[0]==uid for key in conflicted):
                if self.strict_structure: return SchoolRead('partial',gaps=('ics_revision_conflict:'+uid,))
                gaps.append('ics_revision_conflict:'+uid);continue
            try:
                master=entries.get(None)
                excluded=set()
                if master:
                    event=master[2]
                    dtstart=_one(event,'DTSTART')
                    uid_only_cancel=(dtstart is None and _one(event,'STATUS',({},'CONFIRMED'))[1].upper()=='CANCELLED'
                                     and len(entries)==1 and not any(event.get(k) for k in ('RRULE','RDATE','EXDATE')))
                    if uid_only_cancel:
                        start=None;starts={None:None}
                    else:
                        start=_time(dtstart,self.zone)
                        starts,excluded=_rule_dates(start,event,self.start,self.end,self.zone,budget)
                    recurring=bool(_one(event,'RRULE') or event.get('RDATE') or event.get('EXDATE') or len(entries)>1)
                    originals={key:(value,master) for key,value in starts.items()}
                else:
                    originals={};recurring=True
                for rec_key,revision in entries.items():
                    if rec_key is None: continue
                    event=revision[2]
                    original=_time(_one(event,'RECURRENCE-ID'),self.zone)
                    if master and isinstance(original,datetime)!=isinstance(start,datetime):
                        raise ValueError('ics_recurrence_time_type_mismatch')
                    if (self.start is None or _day(original)>=self.start) and (self.end is None or _day(original)<self.end):
                        originals[rec_key]=(original,revision)
                for rec_key,(original,revision) in sorted(originals.items()):
                    version,digest,event=revision
                    status=_one(event,'STATUS',({},'CONFIRMED'))[1].upper()
                    if status not in ('CONFIRMED','TENTATIVE','CANCELLED'): raise ValueError('ics_status_unsupported')
                    if _one(event,'DURATION'): raise ValueError('ics_duration_unsupported')
                    dtstart=_one(event,'DTSTART')
                    actual=_time(dtstart,self.zone) if dtstart else original
                    if dtstart is None and status!='CANCELLED': raise ValueError('ics_start_required')
                    # Master duration applies at each occurrence; exceptions have
                    # their own interval, and cancellation may omit it entirely.
                    end=_time(_one(event,'DTEND'),self.zone) if _one(event,'DTEND') else None
                    if end is not None:
                        source_start=_time(dtstart,self.zone)
                        if isinstance(end,datetime)!=isinstance(source_start,datetime) or end<=source_start:
                            raise ValueError('ics_interval_invalid')
                        if revision is master:
                            actual=original;end=original+(end-source_start)
                    elif revision is master: actual=original
                    if master and _one(master[2],'STATUS',({},'CONFIRMED'))[1].upper()=='CANCELLED': status='CANCELLED'
                    if rec_key in excluded: status='CANCELLED'
                    identity=canonical_json([uid,rec_key if recurring else None])
                    ref=SchoolObjectRef(kind='ics_event',object_id=identity,**self.binding)
                    source=dict(provider='ics',uid=uid,recurrence_id=rec_key if recurring else None,
                                **ref.to_dict())
                    summary=_one(event,'SUMMARY',({},''))[1]
                    summary=summary.replace('\\n','\n').replace('\\N','\n').replace('\\,',',').replace('\\;', ';').replace('\\\\','\\')
                    data=dict(uid=uid,recurrence_id=rec_key if recurring else None,
                        start_at=_stamp(actual),end_at=_stamp(end) if end is not None else None,
                        all_day=None if actual is None else not isinstance(actual,datetime),status=status.lower(),sequence=version[0],
                        modified_at=version[1] or None,summary=summary,official_compliance=False)
                    if self.observation_guard is not None and not self.observation_guard(ref,source,digest,data):
                        return SchoolRead('partial',gaps=('ics_expansion_budget',))
                    observations.append(SchoolObservation(ref,'timetable',source,digest,data))
            except (ValueError,TypeError,KeyError) as exc:
                gap=str(exc) if isinstance(exc,ValueError) else 'ics_event_unresolved'
                if self.strict_structure: return SchoolRead('partial',gaps=(gap,))
                # An incomplete series cannot emit a misleading partial set.
                observations=[o for o in observations if o.data['uid']!=uid]
                gaps.append(str(exc) if isinstance(exc,ValueError) else 'ics_event_unresolved')
        observations.sort(key=lambda o:o.ref.identity_key)
        status='partial' if gaps else ('ok' if observations else 'empty')
        return SchoolRead(status,tuple(observations),tuple(sorted(set(gaps))))

    def read_courses(self): return SchoolRead('unavailable',gaps=('ics_course_catalog_not_supplied',))
    def read_assignments(self, course_ref=None): return SchoolRead('unavailable',gaps=('ics_deadlines_not_interpreted',))
    def read_deadlines(self, course_ref=None): return self.read_assignments(course_ref)
    def read_attendance(self, course_ref=None): return SchoolRead('unavailable',gaps=('ics_attendance_not_supplied',))
