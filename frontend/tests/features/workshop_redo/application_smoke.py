"""Isolated real application smoke and optional browser host, no external I/O.

Run from U18: python3.11 -B tests/features/workshop_redo/application_smoke.py
Add --serve for the native I0 shell on 127.0.0.1:18480. A local copy of I0's
shell is composed with U18 and the exact proposed U17 patch, never edits I0/U17.
This tests that concrete candidate only; current shared wiring remains unmerged.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import types

ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent / 'I0'
U17 = ROOT.parent / 'U17'
BACKEND = ROOT / '.local/backend'
sys.path[:0] = [str(ROOT), str(I0), str(BACKEND), str(BACKEND / 'tests/ui26/workshop_redo')]
from test_redo import RedoTests
from server.app import App, Request, create_server


def compose_control(case):
    """Apply only the requested U17 extension in memory; keep owner source intact."""
    source = (U17 / 'server/shared/workshop_control.py').read_text()
    source = source.replace('    confirm_exit: object = None\n', '    confirm_exit: object = None\n    redo: object = None\n', 1)
    source = source.replace('        client = binding.client\n        try:\n',
        '        client = binding.client\n        try:\n'
        '            if operation.startswith("workshop_redo."):\n'
        '                if binding.redo is None:\n'
        '                    raise WorkshopError(503, "REDO_COMPANION_UNAVAILABLE", "U18 companion is not bound")\n'
        '                return binding.redo.call(operation, payload, identity)\n', 1)
    module = types.ModuleType('u18_u17_composed_candidate')
    sys.modules[module.__name__] = module
    exec(compile(source, str(U17 / 'server/shared/workshop_control.py') + ':proposed-U18-extension', 'exec'), module.__dict__)
    binding = module.HostBinding(client=case.client, supervisor=case.supervisor,
        cancel_grant='cancel', confirm_exit=case.auth.confirm_exit, redo=case.host)
    return module.WorkshopControl({('operator', 'r'):binding})


def app_for(case, root=I0):
    app = App(root=root, services={'workshop_control':compose_control(case),'workshop_redo_repo_id':'r'})
    app.set_auth_provider(lambda request: dict(case.identity,profile={'display_name':'U18 隔离验证'},
                                              allowed_sessions=[],allowed_seats=[]))
    spec = importlib.util.spec_from_file_location('u18_mounted_feature', ROOT / 'server/features/workshop_redo/feature.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.register(app)
    app.features = ['workshop_redo']
    return app


def browser_root(path):
    shutil.copyfile(I0 / 'index.html', path / 'index.html')
    for sub in ('web/shell','web/styles','web/shared/ui'):
        shutil.copytree(I0 / sub, path / sub)
    shutil.copyfile(I0 / 'web/shared/http.js', path / 'web/shared/http.js')
    shutil.copytree(ROOT / 'web/shared/workshop', path / 'web/shared/workshop')
    shutil.copytree(ROOT / 'web/features/workshop_redo', path / 'web/features/workshop_redo')
    (path / 'web/shell/feature-registry.generated.js').write_text(
        "export const featureEntries=[{id:'workshop_redo',owner:'U18',load:()=>import('../features/workshop_redo/feature.js')}];\n")


def run(serve=False):
    case = RedoTests('test_collect_durable_terminal_then_review_ready_without_acceptance')
    case.setUp()
    try:
        old, process = case.launch()
        if serve:
            with tempfile.TemporaryDirectory(prefix='u18-shell-',dir='/tmp') as directory:
                browser_root(Path(directory))
                app = app_for(case, Path(directory))
                server = create_server(app, 18480)
                print(json.dumps({'url':'http://127.0.0.1:18480','task_id':'task','attempt_id':old.attempt_id,
                                  'evidence_level':'isolated_real_application_with_proposed_U17_extension'}),flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    server.server_close()
            return
        app = app_for(case)
        def request(suffix, body=None):
            status, result = app.handle(Request('GET' if body is None else 'POST',
                '/api/features/workshop_redo/'+suffix, {}, {}, body))
            assert status == 200, (status,result)
            return result
        initial = request('tasks')
        body = dict(task_id='task', attempt_id=old.attempt_id, expected_version=initial['revision'], request_key='app-redo')
        result = request('redo',body)
        assert result['status'] == 'pending', result
        assert len(case.client.snapshot('r').attempts) == 1
        def started():
            nonlocal result
            result = request('redo',body)
            return result['status'] == 'started'
        case.until(started)
        assert result['attempt_id'] != old.attempt_id
        assert request('redo',body) == result
        snapshot = request('tasks')
        assert len(snapshot['attempts']) == 2
        assert next(a for a in snapshot['attempts'] if a['attempt_id'] == old.attempt_id)['result_refs']
        new = next(a for a in snapshot['attempts'] if a['attempt_id'] == result['attempt_id'])
        (case.repo / (str(new['process_ref']['pid'])+'.exit')).touch()
        collect = dict(task_id='task',attempt_id=result['attempt_id'],expected_version=snapshot['revision'],request_key='app-collect')
        def collected():
            nonlocal result
            result = request('collect',collect)
            return result['status'] == 'collected'
        case.until(collected)
        assert result['task_state'] == 'REVIEW_READY', result
        assert case.client.snapshot('r').claims == ()
        print(json.dumps(dict(status='PASS',stage='isolated_application_proposed_u17_candidate',
            expected='App→U17 candidate→companion→real Store/socket/Supervisor; redo+collect',
            actual={'old_attempt_id':old.attempt_id,'new_attempt_id':new['attempt_id'],
                    'new_process_ref':new['process_ref'],'collected':result,
                    'event_count':len(request('tasks')['events'])},
            evidence_level='isolated_real_application',suspected_class=None,reproducibility='single_run',
            downstream_impact=['U17 patch and I0 host binding still required']),ensure_ascii=False,indent=2))
    finally:
        case.tearDown()


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--serve',action='store_true')
    run(parser.parse_args().serve)
