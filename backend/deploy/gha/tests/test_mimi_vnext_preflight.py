"""Execute the same isolated staged-plugin check used before production drain."""
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import venv

import pytest


GHA = Path(__file__).resolve().parents[1]
PLUGIN = GHA.parent / 'hermes/plugins/mimi_orchestration'
CHECK = GHA / 'mimi-vnext-preflight.py'


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    stage = tmp_path / 'stage'
    stage.mkdir(mode=0o755)
    payload = stage / 'payload'
    package = payload / 'deploy/hermes/plugins/mimi_orchestration'
    prior = os.umask(0o077)
    try:
        shutil.copytree(PLUGIN, package, ignore=shutil.ignore_patterns('tests', '__pycache__', '*.pyc'))
        checker = payload / 'deploy/gha/mimi-vnext-preflight.py'
        checker.parent.mkdir(parents=True)
        shutil.copy2(CHECK, checker)
    finally:
        os.umask(prior)
    spec = importlib.util.spec_from_file_location('staged_preflight', checker)
    module = importlib.util.module_from_spec(spec)
    # The deployment's parent interpreter also uses -B.
    with monkeypatch.context() as context:
        context.setattr(sys, 'dont_write_bytecode', True)
        spec.loader.exec_module(module)
    return stage, payload, package, module


def check(candidate, python=sys.executable):
    stage, payload, package, module = candidate
    return module.run_staged_preflight(payload, python=Path(python), stage=stage)


def test_staged_candidate_runs_before_any_live_service_is_needed(candidate):
    result = check(candidate)
    assert result['stage'] == 'staged_plugin_runtime_pass'
    assert result['native_callback_calls'] == 1
    assert result['events'] == ['execution_started', 'execution_finished', 'execution_quiet']
    assert result['model'] == 'controlled_callback'
    assert result['isolated'] and result['no_site'] and result['no_bytecode']
    package = candidate[2].resolve()
    assert Path(result['native_bridge']) == package / 'native_bridge.py'
    assert Path(result['approval_runtime']) == package / 'approval_runtime.py'
    # Source readability is explicit even when root's umask is restrictive.
    for directory in [candidate[1], *[p for p in candidate[1].rglob('*') if p.is_dir()]]:
        assert directory.stat().st_mode & 0o777 == 0o755
    assert not list(candidate[1].rglob('__pycache__'))


def test_missing_runtime_cannot_borrow_the_source_checkout(candidate, monkeypatch):
    monkeypatch.setenv('PYTHONPATH', str(GHA.parents[1]))
    (candidate[2] / 'approval_runtime.py').unlink()
    with pytest.raises(RuntimeError, match='StagedPluginRuntimeFailed'):
        check(candidate)


def test_service_user_launcher_is_resolved_before_environment_is_cleared(candidate, tmp_path, monkeypatch):
    import pwd
    launcher = tmp_path / 'sbin/runuser'
    launcher.parent.mkdir()
    launcher.write_text('#!/bin/sh\n[ "$1" = "-u" ] && [ "$3" = "--" ] || exit 64\nshift 3\nexec "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv('PATH', str(launcher.parent) + os.pathsep + os.defpath)
    user = pwd.getpwuid(os.getuid()).pw_name
    stage, payload, package, module = candidate
    # The fixture forwards the real command without requiring a root runner.
    result = module.run_staged_preflight(payload, python=Path(sys.executable), stage=stage, user=user)
    assert result['stage'] == 'staged_plugin_runtime_pass'
    assert (stage / 'import-preflight').stat().st_mode & 0o777 == 0o700


def test_original_lazy_deploy_import_is_rejected(candidate):
    bridge = candidate[2] / 'native_bridge.py'
    text = bridge.read_text()
    assert text.count('from mimi_orchestration.approval_runtime import ') == 2
    bridge.write_text(text.replace('from mimi_orchestration.approval_runtime import ',
                                  'from deploy.hermes.patch_hermes_approval import '))
    with pytest.raises(RuntimeError, match="No module named 'deploy'"):
        check(candidate)


def test_venv_pth_is_not_executed_by_the_preflight(candidate, tmp_path):
    environment = tmp_path / 'venv'
    venv.EnvBuilder(with_pip=False).create(environment)
    marker = tmp_path / 'pth-was-executed'
    site = next((environment / 'lib').glob('python*/site-packages'))
    (site / 'polluted.pth').write_text(
        'import pathlib; pathlib.Path(' + repr(str(marker)) + ').touch()\n')
    result = check(candidate, environment / 'bin/python')
    assert result['stage'] == 'staged_plugin_runtime_pass'
    assert not marker.exists()


def test_accidental_registry_database_import_is_rejected(candidate, tmp_path):
    marker = tmp_path / 'business.sqlite'
    bridge = candidate[2] / 'native_bridge.py'
    bridge.write_text('import sqlite3\nsqlite3.connect(' + repr(str(marker)) + ')\n' + bridge.read_text())
    with pytest.raises(RuntimeError, match='PreflightExternalEffectForbidden:sqlite3.connect'):
        check(candidate)
    assert not marker.exists()
