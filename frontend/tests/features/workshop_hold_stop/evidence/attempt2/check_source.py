"""Source hashes/syntax; --original-failure replays archived 400 and exits 1."""
import ast
import hashlib
import json
from pathlib import Path
import sys
import types

EVIDENCE = Path(__file__).resolve().parent
ROOT = EVIDENCE.parents[4]


def main():
    if '--original-failure' in sys.argv:
        sys.path.insert(0, str(ROOT / 'tests/features/workshop_hold_stop'))
        from test_companion_routes import WorkshopTests, load_route, IDENTITY
        from server.app import Request
        from server.shared.transport import ApiError
        module = types.ModuleType('u17_attempt2_archived_original')
        sys.modules[module.__name__] = module
        original = EVIDENCE / 'workshop_control.py.original'
        exec(compile(original.read_text(), str(original), 'exec'), module.__dict__)
        case = WorkshopTests('test_missing_identity_host_and_companion_never_return_sample_success')
        try:
            case.setUp()
            case.app.services['workshop_control'] = module.WorkshopControl({('operator', 'r'):
                module.HostBinding(case.client, case.supervisor, 'cancel-test', case.authority.confirm_exit)})
            case.app.services['workshop_redo_repo_id'] = 'r'
            load_route('U18', 'workshop_redo').register(case.app)
            try:
                case.app.handle(Request('GET', '/api/features/workshop_redo/tasks', {}, {}))
            except ApiError as error:
                print('Archived baseline observed:', error.status, error.code)
                assert (error.status, error.code) == (400, 'UNKNOWN_CONTROL_OPERATION')
                return 1
            raise AssertionError('archived baseline unexpectedly succeeded')
        finally:
            case.doCleanups()
    inputs = json.loads((EVIDENCE / 'inputs.json').read_text())
    changed = {str(ROOT / 'server/shared/workshop_control.py'),
               str(ROOT / 'server/features/workshop_hold_stop/CONTRACT.md')}
    for path, digest in inputs['files'].items():
        if path not in changed:
            assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest, path
    for name in ('server/shared/workshop_control.py',
                 'tests/features/workshop_hold_stop/test_companion_routes.py',
                 'tests/features/workshop_hold_stop/real_candidate_gate.py'):
        ast.parse((ROOT / name).read_text(), filename=name)
        print('syntax PASS', name)
    print('PASS: all recorded external producer inputs and U17 backend unchanged')
    return 0


if __name__ == '__main__':
    sys.exit(main())
