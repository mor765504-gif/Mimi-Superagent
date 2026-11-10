import io
import json
import os
from pathlib import Path
import tarfile
import pytest
from deploy.mimi_cli import mimi_maintenance as m

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(m, 'listeners', lambda port=18260: set())
    h=tmp_path/'home'; h.mkdir(mode=0o700); (h/'state').mkdir(mode=0o700)
    (h/'state'/'authority').mkdir(mode=0o700)
    (h/'state'/'kernel').mkdir(mode=0o700); (h/'state'/'kernel'/'run_agent.py').write_text('# fixture')
    (h/'state'/'native-tools').mkdir(mode=0o700); (h/'state'/'native-tools'/'native-prepared.json').write_text('{}')
    (h/'state'/'mimi-setup.json').write_text('{}')
    for name in ('local-password','issuer.key','native-bearer'):
        f=h/'state'/'authority'/name; f.write_text('fixture'); f.chmod(0o600)
    key=h/'state'/'authority'/'provider'; key.write_text('private'); key.chmod(0o600)
    cfg=h/'config.json'; cfg.write_text(json.dumps({'version':1,'provider_key_file':str(key)})); cfg.chmod(0o600)
    (h/'state'/'data').write_text('original')
    return h

def test_private_backup_restore_retains_previous(home,tmp_path):
    out=tmp_path/'backup.tar.gz'
    m.backup(home,out)
    assert out.stat().st_mode & 0o077 == 0
    (home/'state'/'data').write_text('new')
    with pytest.raises(ValueError,match='destination_exists'): m.restore(home,out)
    result=m.restore(home,out,True)
    assert (home/'state'/'data').read_text() == 'original'
    assert (home/'state').stat().st_mode & 0o077 == 0
    assert (Path(result['previous_state'])/'data').read_text() == 'new'
    assert Path(json.loads((home/'config.json').read_text())['provider_key_file']).read_text() == 'private'

def test_bad_archive_does_not_mutate(home,tmp_path):
    archive=tmp_path/'bad.tgz'
    with tarfile.open(archive,'w:gz') as tar:
        raw=json.dumps({'version':1,'original_home':str(home),'files':{}}).encode()
        entry=tarfile.TarInfo('manifest.json'); entry.size=len(raw); tar.addfile(entry,io.BytesIO(raw))
        entry=tarfile.TarInfo('../escape'); entry.size=1; tar.addfile(entry,io.BytesIO(b'x'))
    archive.chmod(0o600)
    with pytest.raises(ValueError): m.restore(home,archive,True)
    assert (home/'state'/'data').read_text()=='original'

def test_refuses_external_key_and_symlink(home,tmp_path):
    cfg=home/'config.json'; original=cfg.read_text()
    outside=tmp_path/'external'; outside.write_text('private')
    cfg.write_text(json.dumps({'provider_key_file':str(outside)}))
    with pytest.raises(ValueError,match='outside_state'): m.backup(home,tmp_path/'bad.tar.gz')
    cfg.write_text(original); (home/'state'/'link').symlink_to(outside)
    with pytest.raises(ValueError,match='symlink'): m.backup(home,tmp_path/'bad.tar.gz')

def test_failed_restore_rolls_back(home,tmp_path,monkeypatch):
    archive=tmp_path/'backup.tgz'; m.backup(home,archive)
    (home/'state'/'data').write_text('current')
    old_rename=os.rename
    def fail(source,destination):
        if Path(source).name == 'config.json' and '.mimi-restore-' in str(source): raise OSError('injected')
        return old_rename(source,destination)
    monkeypatch.setattr(m.os,'rename',fail)
    with pytest.raises(OSError,match='injected'): m.restore(home,archive,True)
    assert (home/'state'/'data').read_text()=='current'
    assert Path(json.loads((home/'config.json').read_text())['provider_key_file']).read_text()=='private'


def test_portable_preflight_blocks_without_core_handoff_and_keeps_target_empty(home,tmp_path):
    cfg=home/'config.json'; data=json.loads(cfg.read_text()); data['workspace']=str(home/'state'); cfg.write_text(json.dumps(data))
    archive=tmp_path/'portable.tgz'; m.backup(home,archive)
    target=tmp_path/'target';target.mkdir(mode=0o700)
    result=m.portable_preflight(target,archive)
    assert result['state']=='blocked' and result['reason']=='core_authority_relocation_hook_required'
    assert result['workspace']==str(target/'state')
    assert list(target.iterdir())==[]


def test_portable_preflight_requires_external_workspace_mapping(home,tmp_path):
    external=tmp_path/'outside';external.mkdir()
    cfg=home/'config.json';data=json.loads(cfg.read_text());data['workspace']=str(external);cfg.write_text(json.dumps(data))
    archive=tmp_path/'portable.tgz';m.backup(home,archive)
    target=tmp_path/'target';target.mkdir(mode=0o700)
    result=m.portable_preflight(target,archive)
    assert result['state']=='needs_input' and result['reason']=='workspace_mapping_required'
    result=m.portable_preflight(target,archive,workspace=str(external))
    assert result['state']=='blocked' and result['workspace']==str(external.resolve())
    assert list(target.iterdir())==[]


def test_portable_preflight_rejects_hash_mismatch(home,tmp_path):
    cfg=home/'config.json';data=json.loads(cfg.read_text());data['workspace']=str(home/'state');cfg.write_text(json.dumps(data))
    archive=tmp_path/'portable.tgz';m.backup(home,archive)
    altered=tmp_path/'altered.tgz'
    with tarfile.open(archive,'r:gz') as original, tarfile.open(altered,'w:gz') as out:
        for item in original.getmembers():
            if item.isfile():
                raw=original.extractfile(item).read()
                if item.name=='state/data': raw=b'X'+raw[1:]
                out.addfile(item,io.BytesIO(raw))
            else: out.addfile(item)
    altered.chmod(0o600)
    target=tmp_path/'target';target.mkdir(mode=0o700)
    with pytest.raises(ValueError,match='archive_hash_mismatch'): m.portable_preflight(target,altered)
    assert list(target.iterdir())==[]


def test_restore_readonly_nested_directory_and_preserve_modes(home,tmp_path):
    locked=home/'state'/'plugin'; nested=locked/'tests';nested.mkdir(parents=True)
    (nested/'fixture.txt').write_text('kept');nested.chmod(0o555);locked.chmod(0o555)
    archive=tmp_path/'readonly.tgz'; result=None
    try:
        m.backup(home,archive)
        result=m.restore(home,archive,True)
        restored=home/'state'/'plugin'
        assert (restored/'tests'/'fixture.txt').read_text()=='kept'
        assert restored.stat().st_mode & 0o777 == 0o500
        assert (restored/'tests').stat().st_mode & 0o777 == 0o500
    finally:
        for p in [home/'state'/'plugin', Path(result['previous_state'])/'plugin' if result else locked]:
            if p.exists():
                p.chmod(0o700)
                if (p/'tests').exists(): (p/'tests').chmod(0o700)


def test_mode_application_failure_keeps_previous_state_and_cleans_stage(home,tmp_path,monkeypatch):
    locked=home/'state'/'plugin';locked.mkdir();(locked/'fixture').write_text('old');locked.chmod(0o500)
    archive=tmp_path/'readonly-fail.tgz';m.backup(home,archive)
    original=Path.chmod
    def fail(self, mode, *args, **kwargs):
        if '.mimi-restore-' in str(self) and self.name=='plugin' and mode==0o500:
            raise OSError('injected mode failure')
        return original(self,mode,*args,**kwargs)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(Path,'chmod',fail)
            with pytest.raises(OSError,match='injected mode failure'):m.restore(home,archive,True)
        assert (home/'state'/'plugin'/'fixture').read_text()=='old'
        assert (home/'state'/'data').read_text()=='original'
        assert not list(home.glob('.mimi-restore-*'))
    finally:locked.chmod(0o700)
