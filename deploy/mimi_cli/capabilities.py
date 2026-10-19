"""Finite recovery declarations; path references confer no permission/readiness."""
from pathlib import Path
from dataclasses import dataclass

from .config import validate_config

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
