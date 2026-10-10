"""Finite recovery declarations; path references confer no permission/readiness."""
from pathlib import Path

from .config import validate_config

_PATHS = frozenset(('lark_state', 'gcal_state', 'mail_state', 'multimodal_root',
                    'export_root', 'student_release_root', 'usage_spool',
                    'intake_root', 'ingest_spool'))


def _reference(value):
    path = Path(value)
    if (not path.is_absolute() or path == Path(path.anchor) or '..' in path.parts
            or any(ord(c) < 32 for c in str(path))):
        raise ValueError('declared_path_invalid')
    return str(path)  # Lexical only: deliberately no stat, resolve or environment.


def capability_state_list(root, desired, *, declared_paths=None):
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
                         activation_status='blocked', full_ready=False))
    return tuple(rows)
