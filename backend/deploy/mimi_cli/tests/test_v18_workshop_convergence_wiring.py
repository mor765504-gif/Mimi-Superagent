"""Workshop HTTP mandate through the formal T0 adapter and real convergence Store."""

import json
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory
import sys
from threading import Thread
from time import monotonic, sleep, time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from deploy.mimi_cli.t0_unified_controller import ContinuousT0Controller
from engineering.parallel_control.convergence_loop import (
    ContinuousConvergenceController, DenominatorMap, HostPool, RequirementEntry, VerificationOutcome,
)
from engineering.parallel_control.contracts import HostClockSample, ProcessRef
from engineering.parallel_control.runners import ProcessObservation, RunnerBinding
from engineering.parallel_control.service import ConvergenceDriver
from engineering.parallel_control.store import Store
from engineering.parallel_control.t0_unified_controller import build_unified_authority

from deploy.mimi_cli.tests.test_v18_rc01_rc03_runtime_closure import _init_git_repo, _workshop_host_deps
from deploy.mimi_cli.mimi_workshop import build
from server.app import App, create_server
from server.features.custom_agents.feature import BASE as AGENTS, register as register_agents
from server.features.workshop.feature import BASE, register


class InlineSupervisor:
    """Run the actual fixture argv without the macOS boot/process identity APIs."""

    def __init__(self):
        self.bindings = {}
        self.results = {}

    def start(self, attempt, binding):
        result = subprocess.run(binding.argv, cwd=binding.cwd, check=True, timeout=5)
        ref = ProcessRef(pid=os.getpid(), start_identity='fixture', boot_identity='fixture',
                         runner_ref=binding.runner_ref, start_token=attempt.attempt_id)
        self.results[attempt.attempt_id] = ProcessObservation(
            state='EXITED', process_ref=ref, exit_code=result.returncode,
            result_refs=(f'exit:{attempt.attempt_id}:rc0',),
        )
        return ref

    def reconcile(self, attempt_id):
        return self.results[attempt_id]


@pytest.fixture
def short_root():
    with TemporaryDirectory(prefix='rc45-', dir='/tmp') as root:
        yield Path(root).resolve()


def _loop_fixture(*, state_dir, repo_id, workspace):
    repo = workspace
    principal = 't0:workshop'
    authority = build_unified_authority(
        repo_id=repo_id, repo_root=repo, unified_principal=principal, unified_epoch=1,
    )
    authority._clock = lambda: HostClockSample(wall_time=time(), monotonic_time=monotonic(), boot_id='fixture')
    authority.bootstrap(principal, 1)
    store = Store(state_dir / 'control', authority)
    artifact = repo / 'artifact.txt'

    def worker(_spec, _generation, _strategy, _feedback, _host):
        return RunnerBinding(
            runner_ref='worker:codex:gpt', argv=(sys.executable, '-c',
                "from pathlib import Path; Path('artifact.txt').write_text('observed')"),
            cwd=repo, model_id='synthetic', effort='standard', environment=(('PATH', '/usr/bin:/bin'),),
            kind='synthetic',
        )

    def verify(_spec, _attempt, _results):
        passed = artifact.exists() and artifact.read_text() == 'observed'
        return VerificationOutcome(passed=passed, summary='Read worker output',
                                   output_refs=('artifact:verified',) if passed else (),
                                   failure_signature=None if passed else 'artifact_missing')

    loop = ContinuousConvergenceController(
        store=store, authority=authority, supervisor=InlineSupervisor(), repo_id=repo_id,
        controller_principal=principal, worker_principal='worker:codex:gpt', reviewer_principal='reviewer:t01:readonly',
        denominator_map=DenominatorMap((RequirementEntry('REQ-1', 'ALPHA', 'Mandate', ('TASK-1',), ('ACC-1',)),)),
        host_pools=(HostPool('local', 1),), binding_factory=worker, verifier_fn=verify,
    )
    return loop, store.close


@pytest.mark.parametrize('injected', [True, False], ids=['caller-owned', 'product-builder'])
def test_workshop_dispatch_enters_continuous_loop(short_root, monkeypatch, injected):
    repo = short_root / 'repo'
    _init_git_repo(repo)
    repo_id = 'repo:test'
    host_root = short_root / 'workshop'
    host_root.mkdir(mode=0o700)
    v18_root = host_root / 'v18-state'
    v18_root.mkdir(mode=0o700)
    plan = {'summary': 'Mandate plan', 'tasks': [{
        'task_id': 'TASK-1', 'goal': 'Produce evidence', 'write_set': ['artifact.txt'],
        'acceptance_refs': ['ACC-1'], 'verification_commands': [],
    }]}
    reply = {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(plan)}}
    terminal = {'type': 'turn.completed'}
    cli = short_root / 'codex'
    cli.write_text(
        '#!/bin/sh\n'
        'for prompt do :; done\n'
        'case "$prompt" in *TASK-1*ACC-1*) ;; *)\n'
        '    printf \'%s\\n\' \'{"type":"turn.failed","error":"missing host task mapping"}\'\n'
        '    exit 1 ;;\n'
        'esac\n'
        f'printf \'%s\\n\' {shlex.quote(json.dumps(reply))} {shlex.quote(json.dumps(terminal))}\n'
    )
    cli.chmod(0o700)
    monkeypatch.setenv('PATH', f"{short_root}{os.pathsep}{os.environ.get('PATH', os.defpath)}")

    driver = close_store = cleanup = server = None
    extra = {}
    if injected:
        loop, close_store = _loop_fixture(state_dir=host_root, repo_id=repo_id, workspace=repo)
        driver = ConvergenceDriver(loop, poll_interval=0.02)
        extra = dict(unified_controller=ContinuousT0Controller(
            convergence=driver, state_root=loop.store.root, repo_id=repo_id, repo_root=repo,
            authority=loop.authority, store=loop.store, controller_principal=loop.controller_principal,
        ), shared_store=loop.store)
    else:
        binding_path = host_root / 'workshop-convergence.py'
        binding_path.write_text(
            'from deploy.mimi_cli.tests.test_v18_workshop_convergence_wiring import _loop_fixture as bind\n'
        )
        binding_path.chmod(0o600)

    core, profiles, native, connection, identity = _workshop_host_deps(short_root)
    build_args = dict(
        core_host=core, profile_host=profiles, native=native, scope=('owner', 'default'),
        workspace=repo, repo_id=repo_id, state_dir=host_root,
        execution_profiles={'default': {}}, **extra,
    )
    try:
        # ProductRuntime can build its optional Workshop before closing the baseline.
        _, close_baseline = build(**build_args)
        try:
            options, cleanup = build(**build_args)
        finally:
            close_baseline()
        app = App(services={'v18_state_root': v18_root, 'state_root': host_root})
        app.set_auth_provider(lambda _: identity)
        register(app)
        register_agents(app)
        app.services.update(options['services'])
        server = create_server(app, port=0)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(method, path, body=None, *, base=BASE):
            data = None if body is None else json.dumps(body).encode()
            req = Request(f'http://127.0.0.1:{server.server_port}{base}{path}', data=data,
                          headers={'Content-Type': 'application/json'}, method=method)
            with urlopen(req, timeout=5) as response:
                return response.status, json.load(response)

        if not injected:
            assert not (host_root / 'control').exists()
            binding_path.chmod(0o644)
            with pytest.raises(HTTPError) as insecure:
                request('GET', '/status')
            assert insecure.value.code == 503
            with insecure.value as error:
                assert json.load(error)['error']['code'] == 'CONVERGENCE_UNAVAILABLE'
            assert not (host_root / 'control').exists()
            binding_path.chmod(0o600)

        assert request('GET', '/status')[1]['convergence']['denominator_total'] == 1
        created = request('POST', '', {'name': 'Research'}, base=AGENTS)
        assert created[0] == 201
        assert (v18_root / 'custom-agents.sqlite3').stat().st_mode & 0o777 == 0o600
        assert not (host_root / 'custom-agents.sqlite3').exists()
        with pytest.raises(HTTPError) as forged:
            request('POST', '/dispatch', {'goal': 'forged', 'request_key': 'bad', 'repo_id': 'foreign'})
        with forged.value as error:
            assert error.code == 400
        mandate = {'goal': 'Write output', 'request_key': 'mandate-1'}
        assert request('POST', '/dispatch', mandate)[1]['status'] == 'ACCEPTED'
        assert request('POST', '/dispatch', mandate)[1]['status'] == 'MANDATE_ALREADY_RECORDED'

        until = monotonic() + 10
        while monotonic() < until:
            if request('GET', '/status')[1]['convergence']['state'] == 'COMPLETE':
                break
            sleep(0.03)
        assert request('GET', '/status')[1]['convergence']['state'] == 'COMPLETE'
        assert request('POST', '/step')[1]['state'] == 'COMPLETE'
        assert (repo / 'artifact.txt').read_text() == 'observed'
        store = app.services['workshop_control'].shared_store
        assert len(store.snapshot(repo_id).attempts) == 1
        identity['principal'] = 'foreign'
        with pytest.raises(HTTPError) as forbidden:
            request('POST', '/step')
        with forbidden.value as error:
            assert error.code == 401
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
            thread.join()
        if cleanup is not None:
            cleanup()
        if driver is not None:
            driver.close()
        if close_store is not None:
            close_store()
        connection.close()
        core.store.close()

    if not injected:
        recovered, release = _loop_fixture(state_dir=host_root, repo_id=repo_id, workspace=repo)
        try:
            assert recovered.evaluate_termination().state == 'COMPLETE'
            assert len(recovered.store.snapshot(repo_id).attempts) == 1
        finally:
            release()


def test_ui26_control_service_starts_without_convergence():
    """Regression: UI26ControlService inherits ControlService.start() and must not fail when convergence is omitted."""
    from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding
    from engineering.parallel_control.ui26_host import UI26ControlService
    from engineering.parallel_control.ui26_workshop_hold import WorkshopStore

    with TemporaryDirectory(prefix='ui26c-', dir='/tmp') as td:
        root = Path(td)
        repo = root / 'r'
        repo.mkdir()
        authority = Authority(
            (RepoBinding(repo_id='r1', root=repo),),
            (PrincipalBinding(principal_ref='c0', role='C0', repo_id='r1'),),
            (),
            (),
        )
        authority.bootstrap('c0', controller_epoch=1)
        store = WorkshopStore(root / 'c', authority)
        service = UI26ControlService(store, store.root / 'c.sock', authority)
        try:
            assert service.convergence is None
            service.start()
        finally:
            service.close()
            store.close()
