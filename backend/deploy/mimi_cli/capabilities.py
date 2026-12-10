"""Finite recovery declarations; path references confer no permission/readiness."""
from pathlib import Path
from dataclasses import dataclass

from .config import validate_config
from .native_service_registry import ChannelRegistry, NativeServiceRegistry
from .native_service_registry import PROVENANCES as NS01_PROVENANCES
from .native_service_registry import TIERS as NS01_TIERS

FULL_DOMAINS = ('Core', 'Lark', 'Google', 'Memory', 'Search', 'Student', 'Intake')


LIFECYCLE_DOMAINS = ('mail', 'spool', 'memory', 'multimodal', 'calendar', 'product', 'delivery')
COVERAGE_CONTRACT = 'b15-coverage/1'


@dataclass(frozen=True)
class RecoveryOperations:
    """B14 callable trio, separate from lifecycle ports and host evidence."""
    backup: object
    restore: object
    verify: object


def coverage_evidence(value):
    """Host supplied coverage, never inferred from domain or capability aliases."""
    import copy
    if (not isinstance(value, dict) or set(value) != {'version', 'capabilities', 'contract_only'}
            or value['version'] != COVERAGE_CONTRACT or type(value['contract_only']) is not bool
            or not isinstance(value['capabilities'], dict)
            or set(value['capabilities']) != set(FULL_DOMAINS)):
        raise ValueError('full_capability_coverage_required')
    for row in value['capabilities'].values():
        if (not isinstance(row, dict) or set(row) != {'owner', 'evidence'}
                or any(not isinstance(row[k], str) or not row[k].strip() for k in row)):
            raise ValueError('full_capability_coverage_required')
    return copy.deepcopy(value)


def full_operation_succeeded(report, operation):
    expected = {'backup': 'backed_up_full', 'restore': 'restored_full_local',
                'verify': 'verified_full_snapshot'}
    if (not isinstance(report, dict) or operation not in expected
            or report.get('state') != expected[operation] or report.get('scope') != 'full'
            or type(report.get('full_ready')) is not bool
            or report.get('runtime_activated') is not False):
        return False
    if operation == 'restore':
        return report.get('activation_status') in ('blocked', 'ready_for_host')
    if report['full_ready'] or report.get('activation_status') != 'blocked':
        return False
    from .recovery import _domain_manifest
    domains = report.get('domains')
    if not isinstance(domains, dict) or set(domains) != set(LIFECYCLE_DOMAINS):
        return False
    try:
        for name, row in domains.items():
            _domain_manifest(row, name)
    except (ValueError, TypeError):
        return False
    fingerprint = report.get('fingerprint')
    return isinstance(fingerprint, dict) and bool(fingerprint)


def recovery_operation(operation, *, operations=None, lifecycle_ports=None,
                       composition_evidence=None, root=None, destination=None,
                       snapshot_dir=None, target_root=None, fence=None,
                       mode='reject', deadline=None):
    """Exact B14 signatures; full closure never falls back to narrow recovery."""
    blocked = dict(state='blocked', scope='full', full_ready=False,
                   runtime_activated=False, activation_status='blocked')
    if operation not in ('backup', 'restore', 'verify'):
        raise ValueError('full_recovery_operation_invalid')
    try:
        from . import recovery
        if operations is None:
            operations = RecoveryOperations(recovery.backup_full,
                recovery.restore_full_isolated, recovery.verify_full_snapshot)
        if (not isinstance(operations, RecoveryOperations)
                or not all(callable(getattr(operations, name)) for name in ('backup', 'restore', 'verify'))):
            return dict(blocked, reason='full_recovery_operations_invalid')
        evidence = None
        if operation != 'verify':
            _, blockers = recovery._host_ports(lifecycle_ports)
            if blockers:
                return dict(blocked, reason='full_ports_required', domain_blockers=blockers)
            evidence = coverage_evidence(composition_evidence)
        if operation == 'backup':
            result = operations.backup(root, destination, ports=lifecycle_ports,
                                       fence=fence, mode=mode, deadline=deadline)
        elif operation == 'restore':
            result = operations.restore(snapshot_dir, target_root,
                                        ports=lifecycle_ports, deadline=deadline)
        else:
            result = operations.verify(snapshot_dir)
    except (OSError, ValueError, TypeError, RuntimeError, ImportError) as exc:
        reason = ('full_recovery_port_unavailable' if isinstance(exc, ImportError) else
                  str(exc) if isinstance(exc, ValueError) and str(exc).replace('_', '').isalnum()
                  else 'full_recovery_port_failed')
        return dict(blocked, reason=reason, error_type=type(exc).__name__)
    if (evidence is not None and evidence['contract_only']
            and isinstance(result, dict) and result.get('full_ready') is True):
        return dict(blocked, reason='full_recovery_closure_unverified', operation=operation)
    if not full_operation_succeeded(result, operation):
        if isinstance(result, dict) and result.get('state') in ('blocked', 'failed'):
            return result  # Preserve B14 blockers, readback and activation facts.
        return dict(blocked, reason='full_recovery_closure_unverified', operation=operation)
    return dict(result, composition_evidence=evidence) if evidence is not None else result

_PATHS = frozenset(('lark_state', 'gcal_state', 'mail_state', 'multimodal_root',
                    'export_root', 'student_release_root', 'usage_spool',
                    'intake_root', 'ingest_spool'))


def _reference(value):
    path = Path(value)
    if (not path.is_absolute() or path == Path(path.anchor) or '..' in path.parts
            or any(ord(c) < 32 for c in str(path))):
        raise ValueError('declared_path_invalid')
    return str(path)  # Lexical only: deliberately no stat, resolve or environment.


def capability_state_list(root, desired, *, declared_paths=None, ownership_inventory=None):
    """Describe existing capabilities without loading any consumer or credential.

    The existing desired config has no accepted pack-to-capability mapping.
    Consequently even a pack called 'student' cannot enable Student by alias.
    Lark has a bounded Core+StateStore snapshot/consumer guard contract. A path
    reference does not enable Lark, attest file existence or authorize effects.
    """
    root = Path(_reference(root))
    desired = validate_config(desired)
    refs = {} if declared_paths is None else declared_paths
    if not isinstance(refs, dict) or set(refs) - _PATHS:
        raise ValueError('declared_path_fields_invalid')
    refs = {key: _reference(value) for key, value in refs.items()}
    # Only a current, external, exact ownership receipt proves installed bytes.
    # This does not establish domain bindings, consumer coverage or permission.
    members = set()
    if ownership_inventory is not None:
        from .uninstall import _inventory, _prepare, _verify_install_projections
        inventory, _, _ = _inventory(root, Path(ownership_inventory))
        _verify_install_projections(root, inventory)
        if len(_prepare(root, inventory)) != len(inventory['files']):
            raise ValueError('owned_install_path_missing')
        members = {n for n, item in inventory['files'].items() if item['kind'] == 'bytes'}
    required_members = {
        'Core': ('app/core/assisthub_core/server.py', 'app/core/assisthub_core/store.py'),
        'Student': ('app/adapters/secretary_school/core_runtime.py',
                    'app/adapters/secretary_school/ics_provider.py',
                    'app/adapters/secretary_school/manual_provider.py',
                    'profiles/'+desired['profile']+'/plugins/school_ingress/__init__.py',
                    'profiles/'+desired['profile']+'/plugins/school_ingress/plugin.yaml'),
    }
    profile = desired['profile']
    paths = {
        'Core': [str(root/'data/core.sqlite3'), str(root/'data/blobs')],
        'Lark': [], 'Google': [],
        'Memory': [str(root/'config/core-memory.json'),
                   str(root/'profiles'/profile/'mimi_memory.json'),
                   str(root/'profiles'/profile/'mimi_memory_transport.json')],
        'Search': [], 'Student': [], 'Intake': [],
    }
    for key, names in (
            ('lark_state', ('Lark',)), ('gcal_state', ('Google',)),
            ('mail_state', ('Google',)), ('multimodal_root', ('Memory',)),
            ('export_root', ('Memory', 'Search')), ('student_release_root', ('Student',)),
            ('usage_spool', ('Student',)), ('intake_root', ('Intake',)),
            ('ingest_spool', ('Core',))):
        if key in refs:
            for name in names:
                paths[name].append(refs[key])
    # No runtime directory existence, credential or fallback provider enables a row.
    enabled = dict(Core=True, Lark=desired['lark']['enabled'],
                   Google=bool(desired['google_accounts']), Memory=bool(desired['memory']['bindings']),
                   Search=desired['search_backend'] != 'disabled', Student=None, Intake=None)
    owners = dict(Core='I0', Lark='P', Google='Google adapter owners via C1',
                  Memory='I0 context / Memory owner via C1', Search='Q',
                  Student='learning/release owners via C1', Intake='L')
    dependencies = dict(Core=[], Lark=['Core'], Google=['Core'], Memory=['Core'],
                        Search=[], Student=['Core'], Intake=['Core'])
    rows = []
    for name in paths:
        blockers = [] if name == 'Core' else ['current_authority_contract_missing',
                                              'writer_closure_contract_missing',
                                              'consumer_quarantine_contract_missing']
        if name == 'Lark':
            blockers = ([] if enabled[name] and 'lark_state' in refs else
                        ['lark_state_or_enablement_missing', 'current_host_authority_unverified'])
        if name in ('Student', 'Intake'):
            blockers += ['pack_enablement_mapping_missing']
        if name != 'Core':
            blockers += ['unknown_pack:' + pack for pack in desired['packs']]
        if name == 'Core' and 'ingest_spool' in refs:
            blockers += ['ingest_spool_writer_contract_missing']
        rows.append(dict(capability=name, owner=owners[name],
                         evidence_source='desired_config_and_explicit_path_declarations', enabled=enabled[name],
                         state_paths=paths[name], dependencies=dependencies[name],
                         declaration_status='blocked' if blockers else 'ready',
                         blockers=blockers, snapshot_scope=('core_only' if name == 'Core' else
                             'core_lark' if name == 'Lark' else 'unavailable'),
                         current_authority_required=name != 'Core',
                         installed_members_verified=bool(required_members.get(name)) and
                             set(required_members[name]) <= members,
                         binding_status='unverified', consumer_status='unverified',
                         activation_status='blocked', full_ready=False))
    return tuple(rows)


# --- SEAM-04: Dual Preset Capability Catalog & Auth Coordination ---

CATALOG_PRESETS = ('cn', 'global')
ENTRY_PRESETS = ('cn', 'global', 'both')
AUTH_MODES = ('oauth', 'api_key', 'browser_handoff', 'native_cli', 'manual')
AVAILABILITY_STATES = ('UNVERIFIED', 'AUTH_REQUIRED', 'READY', 'DISABLED')
CATALOG_ENTRY_FIELDS = frozenset({
    'id', 'name', 'category', 'preset', 'official_mcp_verified',
    'priority_rank', 'alternatives', 'auth_mode', 'shared_auth_provider',
    'enabled', 'availability',
})

DEFAULT_CAPABILITY_CATALOG = (
    # Domestic ("cn"): prioritize Tencent mature offerings while keeping selectable alternatives.
    {
        'id': 'wecom',
        'name': 'WeCom (Tencent)',
        'category': 'messaging',
        'preset': 'cn',
        'official_mcp_verified': False,
        'priority_rank': 1,
        'alternatives': ['feishu'],
        'auth_mode': 'native_cli',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'tencent_docs',
        'name': 'Tencent Docs',
        'category': 'docs',
        'preset': 'cn',
        'official_mcp_verified': False,
        'priority_rank': 2,
        'alternatives': ['feishu'],
        'auth_mode': 'oauth',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'tencent_cos',
        'name': 'Tencent COS',
        'category': 'storage',
        'preset': 'cn',
        'official_mcp_verified': False,
        'priority_rank': 3,
        'alternatives': [],
        'auth_mode': 'api_key',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'bilibili',
        'name': 'Bilibili',
        'category': 'media',
        'preset': 'cn',
        'official_mcp_verified': False,
        'priority_rank': 4,
        'alternatives': ['youtube'],
        'auth_mode': 'browser_handoff',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'tencent_maps',
        'name': 'Tencent Maps',
        'category': 'maps',
        'preset': 'cn',
        'official_mcp_verified': False,
        'priority_rank': 7,
        'alternatives': ['google_maps'],
        'auth_mode': 'api_key',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'feishu',
        'name': 'Feishu / Lark',
        'category': 'messaging',
        'preset': 'cn',
        'official_mcp_verified': False,
        'priority_rank': 10,
        'alternatives': ['wecom', 'tencent_docs'],
        'auth_mode': 'oauth',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    # International ("global")
    {
        'id': 'gmail',
        'name': 'Gmail',
        'category': 'mail',
        'preset': 'global',
        'official_mcp_verified': False,
        'priority_rank': 1,
        'alternatives': ['wecom'],
        'auth_mode': 'oauth',
        'shared_auth_provider': 'google',
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'calendar',
        'name': 'Google Calendar',
        'category': 'calendar',
        'preset': 'global',
        'official_mcp_verified': False,
        'priority_rank': 2,
        'alternatives': [],
        'auth_mode': 'oauth',
        'shared_auth_provider': 'google',
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'github',
        'name': 'GitHub',
        'category': 'code',
        'preset': 'global',
        'official_mcp_verified': False,
        'priority_rank': 3,
        'alternatives': [],
        'auth_mode': 'oauth',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'youtube',
        'name': 'YouTube',
        'category': 'media',
        'preset': 'global',
        'official_mcp_verified': False,
        'priority_rank': 4,
        'alternatives': ['bilibili'],
        'auth_mode': 'api_key',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'google_maps',
        'name': 'Google Maps',
        'category': 'maps',
        'preset': 'global',
        'official_mcp_verified': False,
        'priority_rank': 7,
        'alternatives': ['tencent_maps'],
        'auth_mode': 'api_key',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    # Both presets ("both")
    {
        'id': 'zotero',
        'name': 'Zotero',
        'category': 'research',
        'preset': 'both',
        'official_mcp_verified': False,
        'priority_rank': 5,
        'alternatives': [],
        'auth_mode': 'manual',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
    {
        'id': 'web_search',
        'name': 'Web Search',
        'category': 'search',
        'preset': 'both',
        'official_mcp_verified': False,
        'priority_rank': 6,
        'alternatives': [],
        'auth_mode': 'api_key',
        'shared_auth_provider': None,
        'enabled': True,
        'availability': 'UNVERIFIED',
    },
)


def resolve_provider_availability(*, enabled: bool, official_mcp_verified: bool, auth_state: str) -> str:
    """Compute availability; unverified providers NEVER become READY."""
    if not enabled:
        return 'DISABLED'
    if not official_mcp_verified:
        return 'UNVERIFIED'
    if auth_state != 'AUTHORIZED':
        return 'AUTH_REQUIRED'
    return 'READY'


def validate_catalog_entry(entry: dict) -> dict:
    """Validate SEAM-04 catalog entry schema and unverified invariant."""
    if not isinstance(entry, dict) or set(entry) != CATALOG_ENTRY_FIELDS:
        raise ValueError('catalog_entry_schema_invalid')
    if not isinstance(entry['id'], str) or not entry['id'].strip():
        raise ValueError('catalog_entry_id_invalid')
    if not isinstance(entry['name'], str) or not entry['name'].strip():
        raise ValueError('catalog_entry_name_invalid')
    if not isinstance(entry['category'], str) or not entry['category'].strip():
        raise ValueError('catalog_entry_category_invalid')
    if entry['preset'] not in ENTRY_PRESETS:
        raise ValueError('catalog_entry_preset_invalid')
    if type(entry['official_mcp_verified']) is not bool:
        raise ValueError('catalog_entry_verified_invalid')
    if type(entry['priority_rank']) is not int or entry['priority_rank'] < 0:
        raise ValueError('catalog_entry_rank_invalid')
    if not isinstance(entry['alternatives'], list) or any(not isinstance(a, str) or not a.strip() for a in entry['alternatives']):
        raise ValueError('catalog_entry_alternatives_invalid')
    if entry['auth_mode'] not in AUTH_MODES:
        raise ValueError('catalog_entry_auth_mode_invalid')
    if entry['shared_auth_provider'] is not None and (not isinstance(entry['shared_auth_provider'], str) or not entry['shared_auth_provider'].strip()):
        raise ValueError('catalog_entry_shared_auth_invalid')
    if type(entry['enabled']) is not bool:
        raise ValueError('catalog_entry_enabled_invalid')
    if entry['availability'] not in AVAILABILITY_STATES:
        raise ValueError('catalog_entry_availability_invalid')
    if not entry['official_mcp_verified'] and entry['availability'] == 'READY':
        raise ValueError('unverified_provider_cannot_be_ready')
    if not entry['enabled'] and entry['availability'] == 'READY':
        raise ValueError('disabled_provider_cannot_be_ready')
    return {
        **entry,
        'alternatives': list(entry['alternatives']),
    }


def build_capability_catalog(
    preset: str,
    *,
    runtime_verifications: dict[str, bool] | None = None,
    auth_statuses: dict[str, dict] | None = None,
    disabled_ids: set[str] | frozenset[str] = frozenset(),
    custom_entries: list[dict] | None = None,
) -> list[dict]:
    """Return dual-preset ('cn' or 'global') catalog sorted by priority_rank.

    Static catalog entries never mark official_mcp_verified=True or availability='READY'
    without explicit runtime verification.
    """
    if preset not in CATALOG_PRESETS:
        raise ValueError('catalog_preset_invalid')
    verifications = runtime_verifications or {}
    statuses = auth_statuses or {}
    entries = list(DEFAULT_CAPABILITY_CATALOG) if custom_entries is None else list(custom_entries)
    catalog = []
    for raw in entries:
        entry = validate_catalog_entry(raw)
        if entry['preset'] not in (preset, 'both'):
            continue
        provider_id = entry['id']
        enabled = entry['enabled'] and provider_id not in disabled_ids
        # Runtime verification must be explicitly True; static catalog cannot self-verify.
        verified = bool(entry['official_mcp_verified'] and verifications.get(provider_id) is True) if custom_entries is not None else (verifications.get(provider_id) is True)
        status_rec = statuses.get(provider_id, {})
        auth_state = status_rec.get('state', 'UNCONFIGURED') if isinstance(status_rec, dict) else 'UNCONFIGURED'
        availability = resolve_provider_availability(
            enabled=enabled,
            official_mcp_verified=verified,
            auth_state=auth_state,
        )
        updated = {
            **entry,
            'official_mcp_verified': verified,
            'enabled': enabled,
            'availability': availability,
        }
        validate_catalog_entry(updated)
        catalog.append(updated)
    catalog.sort(key=lambda item: (item['priority_rank'], item['id']))
    return catalog


def get_connection_status(
    provider_id: str,
    *,
    service=None,
    identity=None,
    registry: dict | None = None,
    disabled_ids: set[str] | frozenset[str] = frozenset(),
    shared_auth_provider: str | None = None,
    manual_fallback_url: str | None = None,
) -> dict:
    """Shared SEAM-04 auth status query facade."""
    from adapters.ui26_connections import get_connection_status as _query
    return _query(
        provider_id,
        service=service,
        identity=identity,
        registry=registry,
        disabled=provider_id in disabled_ids,
        shared_auth_provider=shared_auth_provider,
        manual_fallback_url=manual_fallback_url,
    )


def check_skill_external_action_guard(
    skill_meta: dict, action: str, *, user_confirmed: bool = False
) -> dict | None:
    """Shared SEAM-04 external-send guard facade for skills (delegates to mimi_skill_features)."""
    from .mimi_skill_features import check_skill_external_action_guard as _guard
    return _guard(skill_meta, action, user_confirmed=user_confirmed)


# --- NS01: Canonical Native Service Registry & Orthogonal State Projection ---

NS01_ORTHOGONAL_STATES = ('discovery_state', 'auth_state', 'probe_state', 'readback_state')

_ISO_3166_ALPHA2 = frozenset('''
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ
CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR
GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP
KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT
MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG
UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
'''.split())


def resolve_native_service_availability(
    *,
    enabled: bool,
    excluded: bool,
    channel_only: bool,
    provenance: str,
    official_mcp_verified: bool,
    auth_state: str,
    probe_state: str,
    readback_state: str,
    execution_boundary: str = 'standard_mcp',
) -> str:
    """Honesty invariant: unverified, excluded, or channel-only providers NEVER report READY."""
    if excluded or channel_only or provenance == 'excluded':
        return 'EXCLUDED'
    if not enabled:
        return 'DISABLED'
    if execution_boundary != 'standard_mcp' or provenance == 'unverified_candidate':
        return 'UNVERIFIED'
    if probe_state != 'PROBED_OK' or readback_state != 'READBACK_OK':
        return 'UNVERIFIED'
    if provenance == 'official_mcp' and not official_mcp_verified:
        return 'UNVERIFIED'
    if auth_state not in ('AUTHORIZED', 'NOT_REQUIRED'):
        return 'AUTH_REQUIRED'
    return 'READY'


def get_native_service_registry(*, grant_manager=None, channel_registry=None, clock=None) -> NativeServiceRegistry:
    """Instantiate the native service registry with its base and incremental records."""
    return NativeServiceRegistry(
        grant_manager=grant_manager,
        channel_registry=channel_registry,
        clock=clock,
        include_incremental=True,
    )


def get_channel_registry() -> ChannelRegistry:
    """Return the separated NS01 ChannelRegistry projection."""
    return ChannelRegistry()


def build_native_service_catalog(
    *,
    tier: str | None = None,
    provenance: str | None = None,
    include_excluded: bool = True,
    country_code: str | None = None,
) -> list[dict]:
    """Project canonical records and optionally restrict them to a country."""
    records = get_native_service_registry().list_records(
        tier=tier,
        provenance=provenance,
        include_excluded=include_excluded,
    )
    if country_code is None:
        return records
    code = country_code.strip().upper() if isinstance(country_code, str) else ''
    if code not in _ISO_3166_ALPHA2:
        raise ValueError(f'invalid_iso_country_code:{country_code}')
    return [
        record for record in records
        if code not in record['blocked_regions']
        and (code in record['supported_regions'] or 'GLOBAL' in record['supported_regions'])
    ]


def filter_services_by_region(country_code: str) -> list[dict]:
    """Return non-excluded catalog records with documented coverage for an ISO country."""
    if country_code is None:
        raise ValueError('invalid_iso_country_code:None')
    return build_native_service_catalog(country_code=country_code, include_excluded=False)
