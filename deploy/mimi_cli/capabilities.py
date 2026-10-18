"""Finite recovery declarations; path references confer no permission/readiness."""
from pathlib import Path
from dataclasses import dataclass

from .config import validate_config

FULL_DOMAINS = ('Core', 'Lark', 'Google', 'Memory', 'Search', 'Student', 'Intake')


@dataclass(frozen=True)
class RecoveryPorts:
    """Host composition only; never import a caller-selected module or command.

    B14 owns the implementations. Injection proves this boundary in contract
    tests, not actual seven-domain recovery or current execution authority.
    """
    backup: object
    restore: object
    verify: object


def full_operation_succeeded(report, operation):
    expected = {'backup':'backed_up_full', 'restore':'restored_offline_full',
                'verify':'verified_full_snapshot'}
    if (not isinstance(report, dict) or operation not in expected
            or report.get('state') != expected[operation] or report.get('scope') != 'full'
            or report.get('full_ready') is not False or report.get('runtime_activated') is not False
            or report.get('activation_status') != 'blocked'):
        return False
    domains = report.get('domains')
    return (isinstance(domains, dict) and set(domains) == set(FULL_DOMAINS)
            and all(isinstance(row, dict) and row.get('state') == 'verified'
                    for row in domains.values()))


def recovery_operation(operation, *, ports=None, **kwargs):
    """Finite full route; missing/incompatible B14 ports never use narrow backup."""
    blocked = dict(state='blocked', scope='full', full_ready=False,
                   runtime_activated=False, activation_status='blocked')
    if operation not in ('backup', 'restore', 'verify'):
        raise ValueError('full_recovery_operation_invalid')
    if ports is None:
        try:
            from . import recovery
        except ImportError:
            # A standalone CLI may not have B14's dependencies. This is a
            # missing full port, not permission to fall back to Core-only I/O.
            return dict(blocked, reason='full_recovery_port_unavailable', operation=operation)
        ports = RecoveryPorts(getattr(recovery, 'backup_full', None),
                              getattr(recovery, 'restore_full_isolated', None),
                              getattr(recovery, 'verify_full_snapshot', None))
    if not isinstance(ports, RecoveryPorts):
        return dict(blocked, reason='full_recovery_ports_invalid', operation=operation)
    function = getattr(ports, operation)
    if not callable(function):
        return dict(blocked, reason='full_recovery_port_unavailable', operation=operation)
    try:
        result = function(**kwargs)
    except (OSError, ValueError, TypeError, RuntimeError, ImportError) as exc:
        # Never include arbitrary domain errors, paths or values in CLI output.
        return dict(blocked, reason='full_recovery_port_failed', error_type=type(exc).__name__)
    if not full_operation_succeeded(result, operation):
        return dict(blocked, reason='full_recovery_closure_unverified', operation=operation)
    return result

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
        rows.append(dict(capability=name, owner=owners[name], enabled=enabled[name],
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
