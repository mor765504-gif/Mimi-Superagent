"""Pinned real source lifecycle patch preflight and idempotence."""
import importlib.util
import os
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location('gateway_patch',Path(__file__).with_name('patch_hermes_orchestration_gateway.py'))
patcher=importlib.util.module_from_spec(spec);spec.loader.exec_module(patcher)

@pytest.fixture
def source(tmp_path):
    root=os.getenv('HERMES_SOURCE')
    if not root:pytest.skip('HERMES_SOURCE required')
    for relative in patcher.CHANGES:
        target=tmp_path/relative;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text((Path(root)/relative).read_text())
    return tmp_path

def test_actual_lifecycle_and_turn_hooks_are_idempotent(source):
    assert len(patcher.apply_patch(source))==3
    assert patcher.apply_patch(source)==[]
    for relative in patcher.CHANGES:
        compile((source/relative).read_text(),relative,'exec')

def test_source_drift_leaves_all_gateway_files_unmodified(source):
    (source/'gateway/run_shutdown.py').write_text('# drift\n')
    before={p:p.read_bytes() for p in source.rglob('*.py')}
    with pytest.raises(ValueError):patcher.apply_patch(source)
    assert before=={p:p.read_bytes() for p in source.rglob('*.py')}
