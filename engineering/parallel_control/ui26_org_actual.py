"""U16 organization observations and durable decisions.

Host owns the Core SQLite connection (single writer), registry path, source paths
and principal allowlists. No implicit production paths, network calls or schema
creation. Apply the pending Core SQL fragment through the host migration owner.
The registry remains the U15-readable authority. A write-ahead decision bridges
Core and atomic file replacement; recover() never overwrites an unrelated edit.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid


class DomainError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.details = status, code, details


def wire(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def instant(value):
    if not isinstance(value, str):
        raise ValueError('Timezone-aware timestamp required')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Timezone-aware timestamp required')
    return result.astimezone(timezone.utc)


def iso(value):
    return value.astimezone(timezone.utc).isoformat()


def version(raw):
    return 'sha256:' + hashlib.sha256(raw).hexdigest()


def fail(code, message, status=422, details=None):
    raise DomainError(status, code, message, details)


def registry_validate(doc):
    # U15 seats.v1 fields; unknown optional fields are retained verbatim.
    if not isinstance(doc, dict) or not isinstance(doc.get('seats'), list):
        fail('REGISTRY_INVALID', 'Expected seats array')
    ids = set()
    for seat in doc['seats']:
        if not isinstance(seat, dict):
            fail('REGISTRY_INVALID', 'Expected seat object')
        sid = seat.get('id')
        if not isinstance(sid, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}', sid) or sid in ids:
            fail('REGISTRY_INVALID', 'Invalid or duplicate stable seat id')
        ids.add(sid)
        if (not isinstance(seat.get('name'), str) or not seat['name'].strip()
                or seat.get('layer') not in ('apex', 'middle', 'core', 'techno', 'support')
                or seat.get('status') not in ('active', 'paused', 'archived')
                or 'parent' not in seat):
            fail('REGISTRY_INVALID', 'Missing required seats.v1 fields')
        if 'called_via' in seat and (not isinstance(seat['called_via'], list)
                or any(not isinstance(x, str) for x in seat['called_via'])):
            fail('REGISTRY_INVALID', 'called_via must contain stable seat ids')
    by_id = {s['id']: s for s in doc['seats']}
    for seat in doc['seats']:
        parent = seat.get('parent')
        if parent is not None and (not isinstance(parent, str) or parent not in ids):
            fail('REGISTRY_INVALID', 'Unknown parent')
        if any(v not in ids for v in seat.get('called_via', [])):
            fail('REGISTRY_INVALID', 'Unknown called_via seat')
        seen, node = set(), seat
        while node is not None:
            if node['id'] in seen:
                fail('REGISTRY_INVALID', 'Parent cycle')
            seen.add(node['id'])
            node = by_id.get(node.get('parent'))
    return doc


class FileObservations:
    """Concrete append-only JSONL run/call reader; no current-count extrapolation.

    run records: run_id, seat (registry id OR temporary runtime id), spawned_by,
    kind ('temporary' for temporary agent), started, ended, calls (list of call
    records). Standalone call records also supported: event_id, run_id, call_id,
    occurred_at, caller_seat_id, seat_id and optional spawned_by/kind. A scalar
    calls counter has no individual call times and is reported as uncountable.
    coverage_path is an explicit host observation manifest, never inferred from
    first/last event. It contains source_id, synced_at, evidence_ref and intervals
    [{start,end,evidence_ref}]. Gaps remain partial; missing coverage is unknown.
    """
    def __init__(self, path, *, source_id, coverage_path=None, source_kind='registry'):
        if not source_id or source_kind not in ('registry', 'fixture'):
            raise ValueError('Explicit source id and kind required')
        self.path, self.source_id = Path(path), source_id
        self.coverage_path = Path(coverage_path) if coverage_path else None
        self.kind = source_kind

    def read(self, seats, now):
        try:
            with self.path.open('rb') as stream:
                raw = stream.read(32 * 1024 * 1024 + 1)
                stat = os.fstat(stream.fileno())
        except OSError as exc:
            raise DomainError(503, 'OBSERVATIONS_UNREADABLE', 'Configured observation log is unreadable') from exc
        if len(raw) > 32 * 1024 * 1024:
            fail('OBSERVATIONS_TOO_LARGE', 'Observation log exceeds bounded reader; rotate at host')
        rows, issues = [], []
        for line, data in enumerate(raw.splitlines(), 1):
            if not data.strip():
                continue
            try:
                row = json.loads(data)
                if not isinstance(row, dict):
                    raise ValueError()
                rows.append((row, self.source_id + ':' + str(line)))
            except (ValueError, UnicodeError):
                issues.append({'ref': self.source_id + ':' + str(line), 'reason': 'invalid_record'})
        known = {s['id'] for s in seats}
        start = now - timedelta(days=30)
        calls, running, seen = [], {}, {}
        excluded, unassigned = [], []
        for row, ref in rows:
            if 'started' in row:
                try:
                    begun = instant(row['started'])
                    ended = instant(row['ended']) if row.get('ended') else None
                    if ended is not None and ended < begun:
                        raise ValueError()
                    if begun <= now and (ended is None or now < ended) and row.get('run_id'):
                        running[row['run_id']] = {'run_id': row['run_id'], 'seat_id': row.get('seat'),
                            'spawned_by': row.get('spawned_by'), 'kind': row.get('kind'), 'started': iso(begun), 'evidence_ref': ref}
                    elif row.get('run_id'):
                        running.pop(row['run_id'], None)
                except (ValueError, TypeError):
                    issues.append({'ref': ref, 'reason': 'invalid_run_time'})
            completed_counter = False
            nested = row.get('calls')
            if isinstance(nested, list):
                candidates = [dict(c, run_id=row.get('run_id'),
                                   spawned_by=c.get('spawned_by', row.get('spawned_by')),
                                   kind=c.get('kind', row.get('kind')),
                                   seat_id=c.get('seat_id', row.get('seat'))) for c in nested if isinstance(c, dict)]
            elif 'calls' in row:
                candidates = []
                try:
                    lo, hi = instant(row['started']), instant(row['ended'])
                    if type(nested) is not int or nested < 0 or not start <= lo <= hi < now:
                        raise ValueError()
                    if nested:
                        completed_counter = True
                        candidates = [dict(row, call_id='@reported_run_total', seat_id=row.get('seat'),
                                           occurred_at=None, count=nested, interval_start=iso(lo), interval_end=iso(hi))]
                except (ValueError, TypeError, KeyError):
                    issues.append({'ref': ref, 'reason': 'untimed_scalar_calls_not_counted'})
            else:
                candidates = [row] if 'call_id' in row or 'event_id' in row else []
            for event in candidates:
                try:
                    interval = completed_counter
                    when = None if interval else instant(event.get('occurred_at'))
                    if not interval and not start <= when < now:
                        excluded.append({'ref': ref, 'reason': 'outside_half_open_window'})
                        continue
                    if not all(isinstance(event.get(k), str) and event[k] for k in ('call_id', 'run_id')):
                        raise ValueError()
                except (ValueError, TypeError):
                    issues.append({'ref': ref, 'reason': 'missing_identity_or_time'})
                    continue
                if any(event.get(k) is not None and not isinstance(event[k], str)
                       for k in ('caller_seat_id', 'seat_id', 'spawned_by', 'kind')):
                    issues.append({'ref': ref, 'reason': 'invalid_seat_identity'})
                    continue
                key = (event['run_id'], event['call_id'])
                normalized = {k: event.get(k) for k in ('run_id', 'call_id', 'caller_seat_id', 'seat_id', 'spawned_by', 'kind')}
                normalized.update(occurred_at=None if interval else iso(when), count=event.get('count', 1) if interval else 1,
                                  temporal_basis='completed_run_interval' if interval else 'call_event',
                                  interval_start=event.get('interval_start'), interval_end=event.get('interval_end'))
                if key in seen:
                    if seen[key] != normalized:
                        fail('CALL_IDENTITY_CONFLICT', 'Conflicting duplicate call identity', details={'run_id': key[0], 'call_id': key[1]})
                    continue
                seen[key] = normalized
                target = event.get('spawned_by') if event.get('kind') == 'temporary' else event.get('seat_id')
                # Unknown runtime ids with explicit spawned_by are temporary, never
                # derive a stable id from display names, process labels or UI indexes.
                if target not in known and event.get('spawned_by') in known:
                    target = event['spawned_by']
                value = dict(normalized, attributed_seat_id=target if target in known else None,
                             evidence_ref=ref, event_id=event.get('event_id'))
                if target not in known or event.get('caller_seat_id') not in known:
                    value['unassigned_reason'] = 'seat_unknown' if target not in known else 'caller_unknown'
                    unassigned.append(value)
                else:
                    calls.append(value)
        # A completed run counter and its atomic detail rows describe one
        # population. Keep the total with attached detail, never sum both.
        population = calls + unassigned
        aggregates = {c['run_id']: c for c in population if c['temporal_basis'] == 'completed_run_interval'}
        covered_details = set()
        for run_id, aggregate in aggregates.items():
            detail = [c for c in population if c['run_id'] == run_id and c['temporal_basis'] == 'call_event']
            if not detail:
                continue
            if (sum(c['count'] for c in detail) > aggregate['count']
                    or any(c['caller_seat_id'] != aggregate['caller_seat_id']
                           or c['attributed_seat_id'] != aggregate['attributed_seat_id']
                           or not instant(aggregate['interval_start']) <= instant(c['occurred_at']) <= instant(aggregate['interval_end'])
                           for c in detail)):
                fail('CALL_COUNTER_CONFLICT', 'Run counter and detailed calls disagree', details={'run_id': run_id})
            aggregate['detail_evidence'] = detail
            covered_details.update((c['run_id'], c['call_id']) for c in detail)
        calls = [c for c in calls if (c['run_id'], c['call_id']) not in covered_details]
        unassigned = [c for c in unassigned if (c['run_id'], c['call_id']) not in covered_details]
        seat_totals = {}
        for call in calls + unassigned:
            sid = call['attributed_seat_id']
            if sid is not None:
                seat_totals[sid] = seat_totals.get(sid, 0) + call['count']
        edges = {}
        for call in calls:
            key = (call['caller_seat_id'], call['attributed_seat_id'])
            edges.setdefault(key, []).append(call)
        coverage = self.coverage(start, now)
        if issues:
            coverage['complete'] = False
            coverage['data_quality'] = 'incomplete_records'
            coverage['status'] = 'partial' if coverage['ratio'] is not None else 'unknown'
        return {'window_start': iso(start), 'window_end': iso(now), 'as_of': iso(now), 'timezone': 'UTC',
            'source': {'id': self.source_id, 'kind': self.kind,
                       'file_updated_at': iso(datetime.fromtimestamp(stat.st_mtime, timezone.utc))},
            'coverage': coverage, 'calls': calls,
            'counts': [{'caller_seat_id': a, 'seat_id': b, 'count': sum(c['count'] for c in cs), 'evidence': cs} for (a, b), cs in sorted(edges.items())],
            'seat_totals': [{'seat_id': sid, 'count': n} for sid, n in sorted(seat_totals.items())],
            'unassigned': unassigned, 'excluded': excluded, 'diagnostics': issues,
            'current': {'source': self.source_id, 'as_of': iso(now),
                        'file_updated_at': iso(datetime.fromtimestamp(stat.st_mtime, timezone.utc)),
                        'window_start': None, 'window_end': iso(now),
                        'coverage': 'observed_running_records_only', 'runs': list(running.values())}}

    def coverage(self, start, end):
        result = {'status': 'unknown', 'complete': False, 'ratio': None, 'intervals': [], 'synced_at': None}
        if self.coverage_path is None:
            return result
        try:
            data = json.loads(self.coverage_path.read_text())
            if data['source_id'] != self.source_id or not data.get('evidence_ref'):
                raise ValueError()
            synced = instant(data['synced_at'])
            if synced > end:
                raise ValueError()
            intervals = []
            for part in data['intervals']:
                lo, hi = instant(part['start']), instant(part['end'])
                if not part.get('evidence_ref') or hi <= lo or hi > synced:
                    raise ValueError()
                lo, hi = max(lo, start), min(hi, end)
                if lo < hi:
                    intervals.append((lo, hi, part['evidence_ref']))
            merged = []
            for lo, hi, ref in sorted(intervals):
                if merged and lo <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
                else:
                    merged.append((lo, hi))
            seconds = sum((hi-lo).total_seconds() for lo, hi in merged)
            ratio = seconds / (end-start).total_seconds()
            return {'status': 'complete' if ratio == 1 else 'partial', 'complete': ratio == 1,
                    'ratio': ratio, 'intervals': [{'start': iso(lo), 'end': iso(hi), 'evidence_ref': ref} for lo, hi, ref in intervals],
                    'synced_at': iso(synced), 'evidence_ref': data['evidence_ref']}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise DomainError(422, 'COVERAGE_INVALID', 'Coverage manifest is invalid or not attributable to source') from exc


class OrgActual:
    """Host-bound real registry writer + Core decision journal.

    Host serializes use of its connection. readers/writers are trusted principal
    ids, never values supplied by browser JSON. The lab adapter calls call().
    Registry is JSON or YAML seats.v1, retaining every unrelated document field.
    """
    def __init__(self, connection, registry_path, observations, *, readers, writers, source_id,
                 source_kind='registry', clock=None):
        self.db, self.path, self.observations = connection, Path(registry_path), observations
        self.writer_lock = threading.RLock()
        self.readers, self.writers = frozenset(readers), frozenset(writers)
        self.source_id, self.kind = source_id, source_kind
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        if source_kind not in ('registry', 'fixture') or not source_id or observations.kind != source_kind:
            raise ValueError('Matching explicit source id and kind required')

    @classmethod
    def from_store(cls, store, registry_path, observations, **kwargs):
        """Bind the existing Core Store writer and its serialization lock."""
        service = cls(store.conn, registry_path, observations, **kwargs)
        service.writer_lock = store._lock
        return service

    @contextmanager
    def locked(self):
        # Cooperating org writers use this lock; expected_version still detects
        # out-of-band edits. No shared main or implicit production path.
        with self.writer_lock:
            with open(str(self.path) + '.ui26.lock', 'a+b') as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle, fcntl.LOCK_UN)

    def read_registry(self):
        try:
            raw = self.path.read_bytes()
        except OSError as exc:
            raise DomainError(503, 'REGISTRY_UNREADABLE', 'Registry cannot be read') from exc
        if len(raw) > 2 * 1024 * 1024:
            fail('REGISTRY_TOO_LARGE', 'Registry exceeds 2 MiB')
        try:
            text = raw.decode('utf-8')
            try:
                doc = json.loads(text)
            except ValueError:
                import yaml
                doc = yaml.safe_load(text)
        except (ValueError, UnicodeError, ImportError) as exc:
            raise DomainError(422, 'REGISTRY_INVALID', 'Expected valid JSON or host YAML runtime') from exc
        return raw, registry_validate(doc)

    def _write(self, raw, expected):
        if self.path.is_symlink():
            fail('REGISTRY_SYMLINK', 'Registry writer requires an explicit regular file')
        current = self.path.read_bytes()
        if version(current) != expected:
            fail('VERSION_CONFLICT', 'Registry changed', 409, {'registry_version': version(current)})
        mode = self.path.stat().st_mode & 0o777
        fd, name = tempfile.mkstemp(prefix='.' + self.path.name, dir=self.path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            # Check once more immediately before atomic replacement.
            if version(self.path.read_bytes()) != expected:
                fail('VERSION_CONFLICT', 'Registry changed during write', 409)
            os.replace(name, self.path)
            dfd = os.open(str(self.path.parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def publish(self, proposals):
        """Trusted producer only; immutable proposal content after publication."""
        with self.locked():
            self._publish(proposals)

    def _publish(self, proposals):
        with self.db:
            for proposal in proposals:
                if (not isinstance(proposal, dict) or not isinstance(proposal.get('proposal_id'), str)
                        or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}', proposal['proposal_id']) or not isinstance(proposal.get('operations'), list)
                        or not isinstance(proposal.get('text'), str)):
                    fail('PROPOSAL_INVALID', 'Expected immutable proposal id/text/operations')
                body = wire(proposal)
                row = self.db.execute('SELECT body FROM ui26_org_proposals WHERE proposal_id=?', (proposal['proposal_id'],)).fetchone()
                if row and row[0] != body:
                    fail('PROPOSAL_IMMUTABLE', 'Use a new id for changed proposal evidence', 409)
                if not row:
                    self.db.execute('INSERT INTO ui26_org_proposals(proposal_id,body) VALUES(?,?)', (proposal['proposal_id'], body))

    def _finish(self, ref, body):
        with self.db:
            self.db.execute("UPDATE ui26_org_decisions SET state='committed' WHERE decision_ref=?", (ref,))
            self.db.execute('UPDATE ui26_org_proposals SET revision=?,status=?,decision_ref=? WHERE proposal_id=?',
                            (body['revision'], body['proposal_status'], ref, body['proposal_id']))

    def recover(self):
        """Caller holds file lock. Resolve interrupted intents by exact bytes."""
        for ref, data in self.db.execute("SELECT decision_ref,body FROM ui26_org_decisions WHERE state='prepared' ORDER BY rowid").fetchall():
            body = json.loads(data)
            raw, _ = self.read_registry()
            current = version(raw)
            if current == body['after_version']:
                self._finish(ref, body)
            elif current == body['before_version']:
                # Write was not performed. Safe to resume the durable exact intent.
                self._write(body['after_raw'].encode(), current)
                self._finish(ref, body)
            else:
                with self.db:
                    self.db.execute("UPDATE ui26_org_decisions SET state='conflict' WHERE decision_ref=?", (ref,))
                    # Consume the failed revision so the next explicit decision
                    # can progress without deleting the original intent.
                    self.db.execute('UPDATE ui26_org_proposals SET revision=? WHERE proposal_id=?',
                                    (body['revision'], body['proposal_id']))

    def authorize(self, identity, write=False):
        if not isinstance(identity, dict) or not identity.get('authenticated') or not identity.get('principal'):
            fail('AUTH_REQUIRED', 'Trusted host identity required', 401)
        if identity['principal'] not in (self.writers if write else self.readers | self.writers):
            fail('ORG_ACCESS_DENIED', 'Host has not authorized organization access', 403)
        return identity['principal']

    def snapshot(self):
        raw, doc = self.read_registry()
        now = self.clock().astimezone(timezone.utc)
        history = self.observations.read(doc['seats'], now)
        suggestions = []
        for call in history['counts']:
            seat = next(s for s in doc['seats'] if s['id'] == call['seat_id'])
            caller = call['caller_seat_id']
            if call['count'] >= 5 and caller not in [seat.get('parent'), *seat.get('called_via', [])]:
                evidence = sorted((c['run_id'], c['call_id']) for c in call['evidence'])
                pid = 'caller-' + hashlib.sha256(wire([caller, seat['id'], evidence]).encode()).hexdigest()[:24]
                suggestions.append({'proposal_id': pid, 'seat_id': seat['id'], 'kind': '调整入口',
                    'text': f"已观察 {caller} 调用 {seat['id']} {call['count']} 次，登记表未列此入口。建议登记调用关系。",
                    'operations': [{'op': 'add_caller', 'seat_id': seat['id'], 'caller_seat_id': caller}],
                    'evidence_refs': [c['evidence_ref'] for c in call['evidence']],
                    'window_start': history['window_start'], 'window_end': history['window_end']})
        # The immutable proposal body is tied to its evidence, not the moving
        # as_of clock. Already published proposals keep their original window.
        for suggestion in suggestions:
            if self.db.execute('SELECT 1 FROM ui26_org_proposals WHERE proposal_id=?', (suggestion['proposal_id'],)).fetchone() is None:
                self._publish([suggestion])
        proposals = []
        for pid, body, revision, status, ref in self.db.execute('SELECT proposal_id,body,revision,status,decision_ref FROM ui26_org_proposals ORDER BY rowid'):
            proposals.append(dict(json.loads(body), proposal_id=pid, revision=revision, status=status, decision_ref=ref))
        decisions = []
        for ref, state, data in self.db.execute('SELECT decision_ref,state,body FROM ui26_org_decisions ORDER BY rowid'):
            value = json.loads(data)
            decisions.append({k: v for k, v in dict(value, decision_ref=ref, state=state).items() if k not in ('before_raw', 'after_raw')})
        return {'contract_version': 'org_actual.v1', 'source': {'id': self.source_id, 'kind': self.kind},
                'registry_version': version(raw), 'seats': [dict(s, seat_id=s['id']) for s in doc['seats']],
                'history': history, 'proposals': proposals, 'decisions': decisions}

    def _apply(self, doc, operations):
        result = copy.deepcopy(doc)
        for op in operations:
            if not isinstance(op, dict):
                fail('OPERATION_INVALID', 'Expected operation object')
            action = op.get('op')
            if action == 'add_caller':
                seat = next((s for s in result['seats'] if s['id'] == op.get('seat_id')), None)
                if seat is None or op.get('caller_seat_id') not in {s['id'] for s in result['seats']}:
                    fail('SEAT_NOT_FOUND', 'Stable proposal seat not in registry', 409)
                via = seat.setdefault('called_via', [])
                if op['caller_seat_id'] not in via:
                    via.append(op['caller_seat_id'])
            elif action == 'create_seat':
                seat = op.get('seat')
                if not isinstance(seat, dict) or any(s['id'] == seat.get('id') for s in result['seats']):
                    fail('SEAT_EXISTS', 'Seat id already exists or is invalid', 409)
                result['seats'].append(copy.deepcopy(seat))
            else:
                # Group membership remains U02 domain; do not clone it here.
                fail('OPERATION_UNSUPPORTED', 'Proposal requires its real domain writer: ' + str(action), 409)
        return registry_validate(result)

    def decide(self, payload, principal):
        if not isinstance(payload, dict) or set(payload) != {'proposal_id', 'choice', 'expected_version', 'expected_registry_version', 'request_key'}:
            fail('REQUEST_INVALID', 'Expected proposal/choice/versions/request_key only', 400)
        pid, choice, key = payload['proposal_id'], payload['choice'], payload['request_key']
        if choice not in ('accept', 'reject', 'undo') or type(payload['expected_version']) is not int:
            fail('REQUEST_INVALID', 'Invalid choice or version', 400)
        if not isinstance(key, str) or not 1 <= len(key) <= 160 or not isinstance(pid, str):
            fail('REQUEST_INVALID', 'Invalid request key or proposal id', 400)
        binding = wire(payload)
        replay = self.db.execute('SELECT request_body,state,body FROM ui26_org_decisions WHERE principal=? AND request_key=?', (principal, key)).fetchone()
        if replay:
            if replay[0] != binding:
                fail('REQUEST_KEY_CONFLICT', 'Request key reused with different payload', 409)
            if replay[1] != 'committed':
                fail('WRITE_CONFLICT', 'Pending decision conflicts with an unrelated registry edit', 409)
            return json.loads(replay[2])
        row = self.db.execute('SELECT body,revision,status,decision_ref FROM ui26_org_proposals WHERE proposal_id=?', (pid,)).fetchone()
        if not row:
            fail('PROPOSAL_NOT_FOUND', 'Unknown proposal', 404)
        proposal, revision, status, previous_ref = json.loads(row[0]), row[1], row[2], row[3]
        raw, doc = self.read_registry()
        current = version(raw)
        if revision != payload['expected_version'] or current != payload['expected_registry_version']:
            fail('VERSION_CONFLICT', 'Refresh proposal and registry before deciding', 409,
                 {'proposal_version': revision, 'registry_version': current})
        after, correction_of = raw, None
        if choice == 'undo':
            if status not in ('accepted', 'rejected', 'acknowledged'):
                fail('DECISION_STATE_CONFLICT', 'No current decision to undo', 409)
            old = json.loads(self.db.execute('SELECT body FROM ui26_org_decisions WHERE decision_ref=?', (previous_ref,)).fetchone()[0])
            if current != old['after_version']:
                fail('RESTORE_CONFLICT', 'Registry changed after decision; correction cannot overwrite it', 409,
                     {'registry_version': current, 'decision_registry_version': old['after_version']})
            after = old['before_raw'].encode('utf-8')
            correction_of, new_status = previous_ref, 'open'
        else:
            if status != 'open':
                fail('DECISION_STATE_CONFLICT', 'Proposal already decided', 409)
            if choice == 'accept':
                changed = self._apply(doc, proposal['operations'])
                after = (wire(changed) + '\n').encode() if changed != doc else raw
            new_status = 'rejected' if choice == 'reject' else 'accepted' if proposal['operations'] else 'acknowledged'
        ref = 'org-decision-' + uuid.uuid4().hex
        result = {'decision_ref': ref, 'proposal_id': pid, 'revision': revision + 1,
                  'choice': choice, 'proposal_status': new_status, 'principal': principal,
                  'correction_of': correction_of, 'before_version': current, 'after_version': version(after),
                  'before_raw': raw.decode('utf-8'), 'after_raw': after.decode('utf-8'),
                  'mutated': after != raw, 'created_at': iso(self.clock()),
                  'receipt': {'registry_source': self.source_id, 'readback_version': version(after)}}
        with self.db:
            self.db.execute('INSERT INTO ui26_org_decisions VALUES(?,?,?,?,?,?,?,?)',
                            (ref, pid, revision+1, principal, key, binding, 'prepared', wire(result)))
        if after != raw:
            self._write(after, current)
        reread, _ = self.read_registry()
        if reread != after:
            fail('READBACK_CONFLICT', 'Registry readback differs from prepared write', 409)
        self._finish(ref, result)
        return result

    def call(self, operation, payload, identity):
        principal = self.authorize(identity, write=operation == 'decide')
        if operation not in ('snapshot', 'decide'):
            fail('OPERATION_INVALID', 'Unknown organization operation', 400)
        # Always recover with the single-writer lock before reading or deciding.
        with self.locked():
            self.recover()
            if operation == 'decide':
                receipt = self.decide(payload, principal)
                result = self.snapshot()
                result['receipt'] = {k: v for k, v in receipt.items() if k not in ('before_raw', 'after_raw')}
                return result
            return self.snapshot()
