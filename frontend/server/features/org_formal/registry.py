"""Read-only projection of the host-owned seats registry; no domain store."""
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path

from server.shared.transport import ApiError

LAYERS = ('apex', 'middle', 'core', 'techno', 'support')
STATUSES = ('active', 'paused', 'archived')


class RegistryReader:
    def __init__(self, path, *, source_kind, source_id):
        if source_kind not in ('registry', 'fixture') or not isinstance(source_id, str) or not source_id:
            raise ValueError('Explicit host source_kind and source_id required')
        self.path = Path(path)
        self.kind = source_kind
        self.source_id = source_id

    def read(self):
        if self.kind == 'registry' and any(word in self.path.name.lower() for word in ('example', 'fixture', 'sample')):
            raise ApiError(422, 'EXAMPLE_NOT_REGISTRY', 'Example files cannot be a formal organization')
        try:
            with self.path.open('rb') as stream:
                raw = stream.read(2 * 1024 * 1024 + 1)
                stat = os.fstat(stream.fileno())
        except OSError as error:
            raise ApiError(503, 'REGISTRY_UNREADABLE', 'Configured organization registry is not readable') from error
        if len(raw) > 2 * 1024 * 1024:
            raise ApiError(422, 'REGISTRY_TOO_LARGE', 'Registry exceeds 2 MiB')
        try:
            text = raw.decode('utf-8')
            try:
                document = json.loads(text)
            except ValueError:
                try:
                    import yaml
                except ImportError as error:
                    raise ApiError(503, 'YAML_RUNTIME_REQUIRED', 'Host YAML runtime is required for this registry') from error
                try:
                    document = yaml.safe_load(text)
                except yaml.YAMLError as error:
                    raise ValueError('Invalid YAML') from error
        except (ValueError, UnicodeError, RecursionError) as error:
            raise ApiError(422, 'REGISTRY_INVALID', 'Registry is not valid UTF-8 JSON/YAML') from error
        seats, diagnostics = validate(document)
        if any(d['severity'] == 'error' for d in diagnostics):
            raise ApiError(422, 'REGISTRY_INVALID', 'Registry validation failed', diagnostics)
        return {'contract_version': 'seats.v1', 'source': {'kind': self.kind, 'id': self.source_id,
                'readable': True}, 'version': 'sha256:' + hashlib.sha256(raw).hexdigest(),
                'as_of': datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                'seats': seats, 'instances': None, 'diagnostics': diagnostics}


def validate(document):
    diagnostics, seats, ids = [], [], set()
    def issue(path, message, severity='error'):
        diagnostics.append({'path': path, 'message': message, 'severity': severity})
    if not isinstance(document, dict) or not isinstance(document.get('seats'), list):
        return [], [{'path': 'seats', 'message': 'Expected seats array', 'severity': 'error'}]
    for index, row in enumerate(document['seats']):
        p = 'seats[' + str(index) + ']'
        if not isinstance(row, dict):
            issue(p, 'Expected seat object')
            continue
        for key in ('id', 'name', 'layer', 'status'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                issue(p + '.' + key, 'Required nonempty string')
        sid = row.get('id')
        # IDs are used in the native graph's SVG and data attributes.
        if isinstance(sid, str):
            if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}', sid):
                issue(p + '.id', 'Invalid stable registry id')
            if sid in ids:
                issue(p + '.id', 'Duplicate stable registry id')
            ids.add(sid)
        if row.get('layer') not in LAYERS:
            issue(p + '.layer', 'Unknown organization layer')
        if row.get('status') not in STATUSES:
            issue(p + '.status', 'Expected active, paused or archived')
        if 'parent' not in row or (row['parent'] is not None and not isinstance(row['parent'], str)):
            issue(p + '.parent', 'Required parent id or null')
        via = row.get('called_via')
        if via is not None and (not isinstance(via, list) or any(not isinstance(x, str) for x in via)):
            issue(p + '.called_via', 'Expected array of seat ids')
        for key in ('entry', 'model', 'memory', 'permissions', 'spawn', 'budget'):
            if key not in row or row[key] is None:
                issue(p + '.' + key, 'Not configured', 'warning')
        try:
            json.dumps(row, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            issue(p, 'Seat configuration must contain JSON-compatible values')
        # Keep original schema fields verbatim; aliases never derive identity from name.
        seat = dict(row)
        seat['seat_id'] = sid
        seat['runtime_availability'] = 'unknown'
        seats.append(seat)
    if any(d['severity'] == 'error' for d in diagnostics):
        return seats, diagnostics
    by_id = {s['id']: s for s in seats if isinstance(s.get('id'), str)}
    for index, seat in enumerate(seats):
        for field, refs in (('parent', [seat.get('parent')]), ('called_via', seat.get('called_via') or [])):
            if not isinstance(refs, list):
                continue
            for ref in refs:
                if isinstance(ref, str) and ref not in ids:
                    issue('seats[' + str(index) + '].' + field, 'Referenced seat does not exist: ' + ref)
        visited, current = set(), seat
        while current and current.get('id') not in visited:
            visited.add(current.get('id'))
            parent = current.get('parent')
            current = by_id.get(parent) if isinstance(parent, str) else None
        if current:
            issue('seats[' + str(index) + '].parent', 'Parent cycle')
    return seats, diagnostics
