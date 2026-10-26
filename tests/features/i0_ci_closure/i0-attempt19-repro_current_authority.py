"""Bounded diagnostic: real installed fixture, actual product refusal, no overrides."""
import hashlib,json,sys
from pathlib import Path
from deploy.mimi_cli.tests.test_update import UpdateTests

case=UpdateTests('test_actual_installed_cli_synthetic_core_update')
try:
    case.setUp()
    from assisthub_core.memory_service import host_memory_paths, preflight_host_memory
    db=case.root/'data/core.sqlite3'; blobs=case.root/'data/blobs'
    assert preflight_host_memory(db,blobs) is False
    paths=(db,*host_memory_paths(db),case.receipt)
    before={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    # Same installed backup.snapshot entry used by update._snapshot_core; let the
    # actual exception and traceback escape this child for exact root-cause evidence.
    direct=case.process([sys.executable,'-c',
        'import sys; from assisthub_core.backup import snapshot; snapshot(*sys.argv[1:])',
        str(db),str(blobs),str(case.base/'direct-backup')],installed=True)
    result=case.cli('update','--synthetic-core',installed=True)
    print('DIRECT_INSTALLED_SNAPSHOT_EXIT='+str(direct.returncode),flush=True)
    print(direct.stdout+direct.stderr,flush=True)
    print('ACTUAL_INSTALLED_UPDATE_EXIT='+str(result.returncode),flush=True)
    print(result.stdout+result.stderr,flush=True)
    after={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    report=json.loads(result.stdout)
    assert direct.returncode==1 and 'memory_current_authority_unavailable' in direct.stderr
    assert result.returncode==1 and report['phase']=='backup'
    assert report['reason']=='declared_runtime_api_failed' and report['switched'] is False
    assert before==after
    evidence=dict(finding='installed synthetic update has no current-authority snapshot port',
        fixture='current host-memory provision before test data; no adopt/patch/control fabrication',
        preflight_provision=False,direct_exit=direct.returncode,update_exit=result.returncode,
        phase=report['phase'],reason=report['reason'],switched=report['switched'],
        database_controls_receipt_unchanged=before==after,hashes=before,
        installed_backup_sha256=hashlib.sha256((case.root/'app/core/assisthub_core/backup.py').read_bytes()).hexdigest(),
        installed_update_sha256=hashlib.sha256((case.root/'app/deploy/mimi_cli/update.py').read_bytes()).hexdigest())
    print(json.dumps(evidence,sort_keys=True),flush=True)
finally:
    case.doCleanups()
# Preserve the observed product-gate failure as a nonzero diagnostic result.
raise SystemExit(result.returncode)
