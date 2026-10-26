"""Local-only fixed-commit replay. Raw logs and the archive stay in /private/tmp."""
import difflib
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
OWNER = HERE.parents[3]
I0 = OWNER.parent / 'I0'
BACKEND = I0 / '.local/backend'
SHA = '69edf9acf227a06d71524c08fd9bda4fc797f785'
UI = '0c7fcbe05e6fb4e14ee777009762355f338faf02'
FILE = 'adapters/p34_host/tests/test_g2_identity_boundary.py'
PYTHON = '/private/tmp/ui26-i0-a5-runtime/bin/python'
STOP = Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED')
MODULE = 'adapters.p34_host.tests.test_g2_identity_boundary'
CASES = [MODULE + '.G2IdentityBoundaryTests.' + name for name in (
    'test_schema18_real_ebook_pipeline_outbox_reconcile_and_no_resend',
    'test_wecom_turn_enqueues_owner_and_receipt_translates_only_after_matching_channel')]
PREFIX = 'deploy.hermes.plugins.wecom_outbox.tests.test_consumer.'
BOUNDARIES = [PREFIX + name for name in (
    'ConsumerTests.test_ambiguous_acks_are_unknown_and_never_retried_after_reconstruction',
    'ConsumerTests.test_three_retries_then_failed_with_durable_attempts',
    'ConsumerTests.test_dedupe_survives_restart_and_expires_after_24h',
    'RecoveryTests.test_send_exception_is_unknown_without_retry_and_has_no_secrets')]


def stop():
    assert not STOP.exists(), 'STOP_REQUESTED'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(name, data):
    (HERE / name).write_text(json.dumps(data, indent=2) + '\n')


def git(*args):
    return subprocess.check_output(['git', '-C', str(BACKEND), *args])


def inventory(root):
    return {str(p.relative_to(root)): ('link:' + os.readlink(p) if p.is_symlink()
            else sha(p.read_bytes())) for p in root.rglob('*') if p.is_symlink() or p.is_file()}


def archive_filter(member, destination):
    # Preserve tracked deployment symlinks as inert links, never follow their
    # targets while extracting or hashing this private test snapshot.
    target = Path(destination) / member.name
    assert target.parent.resolve().is_relative_to(Path(destination).resolve())
    if member.issym():
        return member
    return tarfile.data_filter(member, destination)


def prepare():
    stop()
    assert git('rev-parse', 'HEAD').decode().strip() == SHA
    assert subprocess.check_output(['git', '-C', str(I0), 'rev-parse', 'HEAD']).decode().strip() == UI
    private = Path(tempfile.mkdtemp(prefix='ui26-u12-ci-p34-ack-', dir='/private/tmp'))
    snapshot = private / 'backend'
    snapshot.mkdir()
    argv = ['git', '-C', str(BACKEND), 'archive', SHA]
    with (private / 'backend.tar').open('xb') as out:
        result = subprocess.run(argv, stdout=out, check=True)
    with tarfile.open(private / 'backend.tar') as archive:
        archive.extractall(snapshot, filter=archive_filter)
    before = git('show', SHA + ':' + FILE)
    after = (OWNER / '.local/backend' / FILE).read_bytes()
    owner_base = subprocess.check_output(['git', '-C', str(OWNER / '.local/backend'),
        'show', '059ed3494f6c655e0214fa5da61623f594d7fa7c:' + FILE])
    assert owner_base == before
    assert (snapshot / FILE).read_bytes() == before
    expected = before.replace(b"return {'errcode':0}\n", b"return {'errcode':0, 'headers':{'req_id':'FIXTURE-ONLY-G2-ACK'}}\n")
    expected = expected.replace(b"'dedupe_key','source'})\n", b"'dedupe_key','source','remote_receipt_id'})\n        self.assertEqual(receipt['remote_receipt_id'], 'FIXTURE-ONLY-G2-ACK')\n")
    assert after == expected, 'overlay exceeds the exact owned ACK fixture delta'
    (HERE / 'backend.patch').write_text(''.join(difflib.unified_diff(
        before.decode().splitlines(True), after.decode().splitlines(True),
        fromfile='a/' + FILE, tofile='b/' + FILE)))
    save('inputs.json', dict(ui=UI, backend=SHA,
        source_merge_baselines=dict(ui='9f2cf3c557120845dfb63f5417c866c744c520a3', backend='6f143bb16ac6865a4e261a20edd49982d9d282e2'),
        owner_heads=dict(ui='b9990610c231ab294c2204c7a5ada87bcf363630', backend='059ed3494f6c655e0214fa5da61623f594d7fa7c'),
        archive_command=argv, archive_exit=result.returncode, private=str(private),
        baseline_file_sha256=sha(before), overlay_file_sha256=sha(after),
        owner_head_file_sha256=sha(owner_base), overlay_state='pre-existing uncommitted owner worktree delta',
        patch_sha256=sha((HERE / 'backend.patch').read_bytes()), platform=platform.platform(),
        python_realpath=str(Path(PYTHON).resolve()),
        fixed_code_sha256={name: sha((snapshot / name).read_bytes()) for name in (
            'core/tests/test_integration_migrations.py',
            'deploy/hermes/plugins/wecom_outbox/consumer.py',
            'deploy/hermes/plugins/wecom_outbox/tests/test_consumer.py')}))
    (private / 'baseline-inventory.json').write_text(json.dumps(inventory(snapshot)))
    original = json.loads((I0 / 'tests/features/i0_ci_closure/i0-attempt21-commands.json').read_text())
    rows = [row for row in original['runs'] if row['name'] in ('required', 'environment-affected-required')]
    for row in rows:
        assert sha((I0 / row['log']).read_bytes()) == row['log_sha256']
    rows = [{key: row[key] for key in ('name', 'argv', 'cwd', 'environment', 'exit', 'log', 'log_sha256')}
            for row in rows]
    save('original-failures.json', dict(source_report=str(I0 / 'tests/features/i0_ci_closure/i0-attempt21-REPORT.md'),
        report_sha256=sha((I0 / 'tests/features/i0_ci_closure/i0-attempt21-REPORT.md').read_bytes()),
        original_commands=rows, original_error='FileNotFoundError: sent/*.receipt.json absent in both exact G2 cases',
        original_log_lines=dict(required=[3317, 3349], environment_affected_required=[253, 285])))
    print(private)


def run(phase):
    stop()
    data = json.loads((HERE / 'inputs.json').read_text())
    private = Path(data['private'])
    backend = private / 'backend'
    if phase == 'green':
        overlay = (OWNER / '.local/backend' / FILE).read_bytes()
        assert sha(overlay) == data['overlay_file_sha256']
        (backend / FILE).write_bytes(overlay)
    elif phase == 'red':
        assert sha((backend / FILE).read_bytes()) == data['baseline_file_sha256']
    else:
        assert phase == 'boundaries'
        assert sha((backend / FILE).read_bytes()) == data['overlay_file_sha256']
    home = private / 'home'
    home.mkdir(exist_ok=True, mode=0o700)
    env = {'PATH':'/private/tmp/ui26-i0-a5-runtime/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
        'HOME':str(home), 'TMPDIR':str(private), 'LANG':'en_US.UTF-8', 'PYTHONDONTWRITEBYTECODE':'1',
        'PYTHONPATH':str(backend) + ':' + str(backend / 'core'),
        'UI26_LAB_ROOT':str(I0), 'UI26_U13_ROOT':str(I0), 'UI26_I0_ROOT':str(I0),
        'NO_PROXY':'127.0.0.1,localhost', 'HERMES_TELEMETRY_ENABLED':'false', 'PIP_NO_INDEX':'1',
        'GIT_TERMINAL_PROMPT':'0', 'npm_config_update_notifier':'false', 'npm_config_offline':'true'}
    names = CASES if phase == 'red' else ([MODULE] if phase == 'green' else BOUNDARIES)
    code = """import json,socket,sys,unittest
from pathlib import Path
from unittest.mock import patch
with patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')), patch.object(socket,'getaddrinfo',side_effect=AssertionError('DNS forbidden')):
    suite=unittest.defaultTestLoader.loadTestsFromNames(sys.argv[2:])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
Path(sys.argv[1]).write_text(json.dumps(dict(run=result.testsRun,failed=len(result.failures),errors=len(result.errors),skipped=len(result.skipped))))
sys.exit(0 if result.wasSuccessful() and result.testsRun and not result.skipped else 1)
"""
    argv = [PYTHON, '-B', '-c', code, str(private / (phase + '-counts.json')), *names]
    log = private / (phase + '.log')
    with log.open('x') as out:
        result = subprocess.run(argv, cwd=backend, env=env, stdout=out, stderr=subprocess.STDOUT, timeout=180)
    counts = json.loads((private / (phase + '-counts.json')).read_text())
    baseline = json.loads((private / 'baseline-inventory.json').read_text())
    current = inventory(backend)
    changed = {name for name in baseline.keys() | current.keys()
               if baseline.get(name) != current.get(name)}
    assert changed == (set() if phase == 'red' else {FILE}), changed
    save(phase + '.json', dict(command=argv, cwd=str(backend), environment=env,
        exit=result.returncode, counts=counts, log=str(log), log_sha256=sha(log.read_bytes()),
        changed_snapshot_paths=sorted(changed)))
    stop()
    print(phase, result.returncode, counts)
    print(log.read_text()[-2400:])
    return result.returncode


if __name__ == '__main__':
    if sys.argv[1] == 'prepare':
        prepare()
    else:
        sys.exit(run(sys.argv[1]))
