"""Host-loaded declarative packs; catalog entries are not fetched materials."""
import json
from collections.abc import Mapping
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
    if scope['institution'] == 'Monash':
        expected = {'Malaysia': 'MY', 'Australia': 'AU'}
        if scope['campus'] not in expected or p.jurisdiction != expected[scope['campus']]:
            raise ValueError('Monash entries must declare one MY/AU campus and jurisdiction')
    return entry


def _validate_regions(regions):
    _keys(regions, ('status', 'regions', 'note'), 'regions manifest')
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
    return regions


class Catalog:
    def __init__(self, pack_dir, entries, regions):
        self.pack_dir = pack_dir
        self._entries = json.loads(json.dumps(entries))
        self._regions = json.loads(json.dumps(regions))

    @property
    def entries(self):
        return json.loads(json.dumps(self._entries))

    def resolve(self, query_scope: dict) -> CapabilityResult:
        query = reject_bindings(query_scope)
        if not isinstance(query, dict) or set(query) - SCOPE_FIELDS:
            raise ValueError('query must contain only scope fields')
        for key, value in query.items():
            text(value, 'query.' + key)
        candidates = [e for e in self._entries if all(value is None or e['scope'][key] == value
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
        counts = {key: sum(e['coverage_class'] == key for e in self._entries) for key in COVERAGE_CLASSES}
        confirmed = (sum(r['status'] == 'confirmed' for r in self._regions['regions'])
                     if self._regions['status'] == 'confirmed' else 0)
        return dict(coverage_classes=counts, verified=sum(e['status'] == 'verified' for e in self._entries),
            unverified=sum(e['status'] == 'unverified' for e in self._entries),
            pending=sum(e['status'] == 'pending_c0' for e in self._entries),
            not_applicable=sum(e['status'] == 'not_applicable' for e in self._entries),
            regions_confirmed=confirmed, regions_expected=9,
            regions_note=f'regions_confirmed: {confirmed} / 9' + ('（待 C0）' if confirmed < 9 else ''),
            entries_are_not_service_completeness=True)


def load_catalog(pack_dir=None) -> Catalog:
    """pack_dir is supplied by host code, never by model tool arguments."""
    root = Path(pack_dir) if pack_dir is not None else PACK_DIR
    regions = _validate_regions(json.loads((root / 'regions.json').read_text(encoding='utf-8')))
    entries, ids = [], set()
    for path in sorted(root.glob('*.json')):
        if path.name == 'regions.json':
            continue
        rows = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(rows, list):
            raise ValueError('source pack must be an array of entries')
        for row in rows:
            item = _validate_entry(row)
            source_id = item['profile']['source_id']
            if source_id in ids:
                raise ValueError('duplicate source_id across scopes/packs')
            ids.add(source_id)
            entries.append(item)
    return Catalog(root, entries, regions)
