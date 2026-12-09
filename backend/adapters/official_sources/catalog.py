"""Host-loaded declarative packs; catalog entries are not fetched materials."""
import json
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from adapters.capability_contracts import (
    CapabilityResult, SourceProfile, HOST_BINDING_FIELDS, strip_model_supplied_bindings,
)
from adapters.capability_contracts.models import timestamp, text
from adapters.public_research.evidence import public_url

PACK_DIR = Path(__file__).parent / 'packs'
SCOPE_FIELDS = frozenset(('region', 'institution', 'campus', 'course', 'academic_year', 'topic'))
ENTRY_FIELDS = frozenset(('profile', 'scope', 'status', 'empty_reason', 'verification',
                          'update_mechanism', 'coverage_class'))
COVERAGE_CLASSES = ('public_school', 'authorized_account', 'e2e_transaction')
PACK_FIELDS = frozenset(('pack_id', 'version', 'reviewed_at', 'valid_from', 'valid_to', 'entries'))


def _copy(value):
    return json.loads(json.dumps(value))


def _date(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def _active(value, now):
    return ((value['valid_from'] is None or _date(value['valid_from']) <= now)
            and (value['valid_to'] is None or now <= _date(value['valid_to'])))


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def reject_bindings(payload):
    """Reject (rather than silently trust) recursively injected host bindings."""
    cleaned = strip_model_supplied_bindings(payload)

    def inspect(value):
        if isinstance(value, Mapping):
            if set(value) & HOST_BINDING_FIELDS:
                raise ValueError('host bindings must come exclusively from host_ctx')
            for child in value.values():
                inspect(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                inspect(child)
    inspect(payload)
    return cleaned


def _keys(value, expected, name):
    if not isinstance(value, Mapping) or set(value) != set(expected):
        raise ValueError(name + ' fields mismatch')


def _validate_entry(entry):
    _keys(entry, ENTRY_FIELDS, 'entry')
    _keys(entry['scope'], SCOPE_FIELDS, 'scope')
    p = SourceProfile.from_dict(entry['profile'])
    scope = entry['scope']
    for name, value in scope.items():
        text(value, 'scope.' + name)
    if entry['status'] not in ('verified', 'unverified', 'pending_c0', 'not_applicable'):
        raise ValueError('unknown entry status')
    if entry['coverage_class'] not in COVERAGE_CLASSES:
        raise ValueError('unknown coverage_class')
    _keys(entry['update_mechanism'], ('method', 'notes'), 'update_mechanism')
    if entry['update_mechanism']['method'] not in ('page_diff', 'feed', 'manual', 'none'):
        raise ValueError('unknown update method')
    text(entry['update_mechanism']['notes'], 'update notes')
    verification = entry['verification']
    if verification is not None:
        _keys(verification, ('checked_by', 'checked_at', 'evidence_note'), 'verification')
        text(verification['checked_by'], 'checked_by', nullable=False)
        text(verification['evidence_note'], 'evidence_note', nullable=False)
        timestamp(verification['checked_at'], 'checked_at', nullable=False)
    verified = entry['status'] == 'verified'
    if verified:
        if not p.official_urls or p.reviewed_at is None or verification is None:
            raise ValueError('verified requires URL, reviewed_at and verification')
        if entry['empty_reason'] is not None:
            raise ValueError('verified entry must not claim an empty reason')
    else:
        if p.official_urls or p.reviewed_at is not None or verification is not None:
            raise ValueError('unverified entry must not carry verified fields')
        text(entry['empty_reason'], 'empty_reason', nullable=False)
    if any(not public_url(url) for url in p.official_urls):
        raise ValueError('official URL rejected by public URL policy')
    if scope['campus'] != p.campus:
        raise ValueError('profile/scope campus mismatch')
    if scope['course'] is not None and scope['academic_year'] is not None:
        raise ValueError('course and academic_year entries must be separate')
    # Explicit topic designation is required to identify an otherwise missing year.
    if scope['topic'] == 'academic_year_rules' and scope['academic_year'] is None:
        raise ValueError('year-specific rules require academic_year')
    if scope['institution'] == 'University':
        expected = {'Malaysia': 'MY', 'Australia': 'AU'}
        if scope['campus'] not in expected or p.jurisdiction != expected[scope['campus']]:
            raise ValueError('University entries must declare one MY/AU campus and jurisdiction')
    return entry


def _validate_regions(regions):
    regions = reject_bindings(regions)
    fields = ('status', 'regions', 'note')
    if isinstance(regions, Mapping) and 'entries' in regions:
        fields += ('entries',)
    _keys(regions, fields, 'regions manifest')
    if regions['status'] not in ('pending_c0_confirmation', 'confirmed'):
        raise ValueError('unknown regions manifest status')
    text(regions['note'], 'regions note', nullable=False)
    rows = regions['regions']
    if not isinstance(rows, list) or len(rows) > 9:
        raise ValueError('at most nine regions')
    ids = set()
    for row in rows:
        _keys(row, ('region_id', 'name', 'status', 'empty_reason'), 'region')
        text(row['region_id'], 'region_id', nullable=False)
        text(row['name'], 'region name', nullable=False)
        if row['region_id'] in ids:
            raise ValueError('duplicate region_id')
        ids.add(row['region_id'])
        if row['status'] not in ('confirmed', 'pending_confirmation', 'unverified', 'pending_c0', 'not_applicable'):
            raise ValueError('unknown region status')
        text(row['empty_reason'], 'region empty_reason', nullable=row['status'] == 'confirmed')
    if regions['status'] == 'confirmed' and any(row['status'] != 'confirmed' for row in rows):
        raise ValueError('confirmed manifest contains unconfirmed region')
    entries = regions.get('entries', [])
    if not isinstance(entries, list):
        raise ValueError('region entries must be an array')
    for entry in entries:
        _validate_entry(entry)
        if regions['status'] != 'confirmed' or entry['status'] != 'verified':
            raise ValueError('region profiles require a confirmed manifest and verified entries')
        scope, profile = entry['scope'], entry['profile']
        if (scope['region'] not in ids or scope['region'] != profile['jurisdiction']
                or scope['topic'] is None or scope['topic'] != profile['topic']
                or profile['campus'] is not None
                or any(scope[key] is not None for key in
                       ('institution', 'campus', 'course', 'academic_year'))):
            raise ValueError('region profile must match its declared national region/topic scope')
    return regions


class Catalog:
    def __init__(self, pack_dir, entries, regions, *, packs=(), history=(), changes=(), clock=None):
        self.pack_dir = pack_dir
        self._entries = _copy(entries)
        self._regions = _copy(regions)
        self._packs = _copy(packs)
        self._history = _copy(history)
        self._pack_changes = _copy(changes)
        self._clock = clock if clock is not None else _utc_now

    @property
    def entries(self):
        now = self._clock()
        timestamp(now, 'catalog as_of', nullable=False)
        now = _date(now)
        entries = self._entries if not self._packs else [entry for pack in self._packs
            if _active(pack, now) for entry in pack['entries']]
        return _copy([entry for entry in entries if _active(entry['profile'], now)])

    @property
    def history(self):
        """All accepted pack snapshots, including superseded/expired/removed rows."""
        return _copy(self._history)

    @property
    def pack_changes(self):
        """Readable transitions accepted by this load; never semantic overrides."""
        return _copy(self._pack_changes)

    def resolve(self, query_scope: dict) -> CapabilityResult:
        query = reject_bindings(query_scope)
        if not isinstance(query, dict) or set(query) - SCOPE_FIELDS:
            raise ValueError('query must contain only scope fields')
        for key, value in query.items():
            text(value, 'query.' + key)
        candidates = [e for e in self.entries if all(value is None or e['scope'][key] == value
                      for key, value in query.items())]
        if not candidates:
            return CapabilityResult('unavailable', {'entries': []}, (), ('no_catalog_entry',), (), None)
        needs = [key for key in ('campus', 'academic_year') if query.get(key) is None
                 and len({e['scope'][key] for e in candidates}) > 1]
        if needs:
            return CapabilityResult('unknown', {'needs_clarification': needs,
                'candidates': [e['profile']['source_id'] for e in candidates]}, (), (), (), None)
        return CapabilityResult('ok', {'entries': candidates}, (), (), (), None)

    def coverage_report(self):
        entries = self.entries
        region_ids = {e['profile']['source_id'] for pack in self._packs
                      if pack['pack_id'] == 'legacy:regions' for e in pack['entries']}
        counts = {key: sum(e['coverage_class'] == key for e in entries) for key in COVERAGE_CLASSES}
        confirmed = (sum(r['status'] == 'confirmed' for r in self._regions['regions'])
                     if self._regions['status'] == 'confirmed' else 0)
        return dict(coverage_classes=counts, verified=sum(e['status'] == 'verified' for e in entries),
            unverified=sum(e['status'] == 'unverified' for e in entries),
            pending=sum(e['status'] == 'pending_c0' for e in entries),
            not_applicable=sum(e['status'] == 'not_applicable' for e in entries),
            regions_confirmed=confirmed, regions_expected=9,
            profiles=sum(e['profile']['source_id'] in region_ids for e in entries),
            unverified_urls=sum(len(e['profile']['official_urls']) for e in entries
                                if e['status'] != 'verified' or e['verification'] is None
                                or e['profile']['reviewed_at'] is None),
            regions_note=f'regions_confirmed: {confirmed} / 9' + ('（待 C0）' if confirmed < 9 else ''),
            entries_are_not_service_completeness=True)


def _validate_pack(payload, path):
    payload = reject_bindings(payload)
    if isinstance(payload, list):
        # Legacy arrays remain accepted but cannot be silently rewritten on reload.
        pack = dict(pack_id='legacy:' + path.stem, version=None, reviewed_at=None,
                    valid_from=None, valid_to=None, entries=payload)
    else:
        _keys(payload, PACK_FIELDS, 'source pack')
        pack = payload
        text(pack['pack_id'], 'pack_id', nullable=False)
        if pack['pack_id'].startswith('legacy:'):
            raise ValueError('reserved legacy pack_id')
        text(pack['version'], 'pack version', nullable=False)
        timestamp(pack['reviewed_at'], 'pack reviewed_at', nullable=False)
        for name in ('valid_from', 'valid_to'):
            timestamp(pack[name], 'pack ' + name)
        if pack['valid_from'] is not None and pack['valid_to'] is not None:
            if _date(pack['valid_from']) > _date(pack['valid_to']):
                raise ValueError('pack valid_to precedes valid_from')
    if not isinstance(pack['entries'], list):
        raise ValueError('source pack entries must be an array')
    ids = set()
    for row in pack['entries']:
        item = _validate_entry(row)
        source_id = item['profile']['source_id']
        if source_id in ids:
            raise ValueError('duplicate source_id within pack')
        ids.add(source_id)
    return pack


def _field_changes(before, after):
    return {key: dict(before=before[key], after=after[key]) for key in sorted(before)
            if before[key] != after[key]}


def _pack_diff(old, new):
    before = {e['profile']['source_id']: e for e in old['entries']}
    after = {e['profile']['source_id']: e for e in new['entries']}
    changed = []
    for source_id in sorted(before.keys() & after.keys()):
        a, b = before[source_id], after[source_id]
        if a != b:
            changed.append(dict(source_id=source_id,
                scope=_field_changes(a['scope'], b['scope']),
                profile=_field_changes(a['profile'], b['profile']),
                entry=_field_changes({k: v for k, v in a.items() if k not in ('scope', 'profile')},
                                     {k: v for k, v in b.items() if k not in ('scope', 'profile')})))
    return dict(pack_id=new['pack_id'], previous_version=old['version'], version=new['version'],
                metadata=_field_changes({k: v for k, v in old.items() if k != 'entries'},
                                        {k: v for k, v in new.items() if k != 'entries'}),
                entries_added=sorted(after.keys() - before.keys()),
                entries_removed=sorted(before.keys() - after.keys()), entries_changed=changed)


def load_catalog(pack_dir=None, *, previous=None, clock=None) -> Catalog:
    """Host supplies path, prior Catalog and clock; old snapshots are retained."""
    if previous is not None and not isinstance(previous, Catalog):
        raise ValueError('previous must be a host-owned Catalog')
    root = Path(pack_dir) if pack_dir is not None else PACK_DIR
    regions = _validate_regions(json.loads((root / 'regions.json').read_text(encoding='utf-8')))
    history = previous.history if previous is not None else []
    known = {(p['pack_id'], p['version']): p for p in history}
    prior_ids = set(known)
    loaded = set()
    for path in sorted(root.glob('*.json')):
        if path.name == 'regions.json':
            if 'entries' not in regions:
                continue
            # Reuse legacy snapshot identity, validation and retention semantics.
            pack = _validate_pack(regions['entries'], path)
        else:
            pack = _validate_pack(json.loads(path.read_text(encoding='utf-8')), path)
        identity = (pack['pack_id'], pack['version'])
        if identity in loaded:
            raise ValueError('duplicate pack_id/version')
        loaded.add(identity)
        if identity in known:
            if pack != known[identity]:
                raise ValueError('pack version is immutable; publish a new version')
        else:
            known[identity] = pack
    groups = {}
    for pack in known.values():
        groups.setdefault(pack['pack_id'], []).append(pack)
    history, current, changes, entries, ids = [], [], [], [], set()
    for pack_id in sorted(groups):
        versions = sorted(groups[pack_id], key=lambda p: _date(p['reviewed_at'])
                          if p['reviewed_at'] is not None else datetime.min.replace(tzinfo=timezone.utc))
        for old, new in zip(versions, versions[1:]):
            if _date(old['reviewed_at']) == _date(new['reviewed_at']):
                raise ValueError('ambiguous pack version review time')
            if (new['pack_id'], new['version']) not in prior_ids:
                changes.append(_pack_diff(old, new))
        history.extend(versions)
        current.append(versions[-1])
        for item in versions[-1]['entries']:
            source_id = item['profile']['source_id']
            if source_id in ids:
                raise ValueError('duplicate source_id across scopes/packs')
            ids.add(source_id)
            entries.append(item)
    return Catalog(root, entries, regions, packs=current, history=history, changes=changes, clock=clock)
