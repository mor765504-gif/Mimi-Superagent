import json
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pytest

from deploy.mimi_cli.mimi_onboarding import Onboarding


@pytest.fixture
def setup(tmp_path):
    tmp_path.chmod(0o700)
    (tmp_path / 'authority').mkdir(mode=0o700)
    (tmp_path / 'mimi-setup.json').write_text('{}')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps(dict(version=1, model='', provider='', provider_key_file='', workspace='', kernel_commit='pin')))
    config.chmod(0o600)
    workspace = tmp_path / 'workspace'; workspace.mkdir()
    return Onboarding(tmp_path, config), config, workspace


def test_configuration_is_private_persistent_and_one_time(setup):
    service, config, workspace = setup
    values = dict(model='sample-model', provider='sample-provider', credential='sample-private-key', workspace=str(workspace))
    assert service.status() == {'configured': False}
    assert service.configure(values) == {'configured': True}
    saved = json.loads(config.read_text())
    assert saved['kernel_commit'] == 'pin'
    assert 'sample-private-key' not in config.read_text()
    key = __import__('pathlib').Path(saved['provider_key_file'])
    assert key.read_text() == values['credential']
    assert key.stat().st_mode & 0o077 == 0
    assert Onboarding(service.root, config).status() == {'configured': True}
    with pytest.raises(ValueError, match='configuration_already_started'):
        service.configure(values)
    assert key.read_text() == values['credential']


def test_concurrent_setup_commits_once(setup):
    service, config, workspace = setup
    def configure(key):
        try:
            return service.configure(dict(model='m', provider='p', credential=key, workspace=str(workspace)))
        except ValueError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(configure, ['first', 'second']))
    assert outcomes.count({'configured': True}) == 1
    assert outcomes.count('configuration_already_started') == 1
    assert len(list((service.root / 'authority').glob('provider-*'))) == 1


def test_invalid_configuration_has_no_side_effect(setup):
    service, config, workspace = setup
    original = config.read_bytes()
    with pytest.raises(ValueError):
        service.configure(dict(model='m', provider='p', credential='', workspace=str(workspace)))
    assert config.read_bytes() == original
    assert not list((service.root / 'authority').glob('provider-*'))


def test_partial_configuration_recovers_without_destroying_original(setup):
    service, config, workspace = setup
    original = json.loads(config.read_text()); original['model'] = 'old'
    config.write_text(json.dumps(original))
    assert not service.status()['configured']
    service.configure(dict(model='new', provider='p', credential='secret', workspace=str(workspace)))
    backups = list(config.parent.glob('config.json.recovery-*'))
    assert len(backups) == 1 and json.loads(backups[0].read_text()) == original
    assert json.loads(config.read_text())['model'] == 'new'


def test_invalid_json_recovery_preserves_original(setup):
    service, config, workspace = setup
    config.write_text('{broken')
    assert not service.status()['configured']
    service.configure(dict(model='new', provider='p', credential='secret', workspace=str(workspace)))
    assert list(config.parent.glob('config.json.recovery-*'))[0].read_text() == '{broken'


def test_missing_config_can_be_recreated(setup):
    service, config, workspace = setup
    config.unlink()
    assert not service.status()['configured']
    service.configure(dict(model='m', provider='p', credential='secret', workspace=str(workspace)))
    assert service.status()['configured'] and config.stat().st_mode & 0o077 == 0


def test_update_retains_key_and_recovers_prior_config(setup):
    service, config, workspace = setup
    first = dict(model='old', provider='openai', credential='old-key', workspace=str(workspace))
    service.configure(first)
    previous = json.loads(config.read_text()); key = Path(previous['provider_key_file'])
    updated = dict(model='new', provider='openai', credential='', workspace=str(workspace))
    assert service.update(updated)['restart_required']
    assert json.loads(config.read_text())['provider_key_file'] == str(key)
    assert key.read_text() == 'old-key'
    assert json.loads(list(config.parent.glob('config.json.recovery-*'))[0].read_text()) == previous
    updated['credential'] = 'new-key'
    service.update(updated)
    assert key.read_text() == 'old-key'
    assert Path(json.loads(config.read_text())['provider_key_file']).read_text() == 'new-key'


def test_update_rejects_bad_workspace_and_empty_existing_key(setup):
    service, config, workspace = setup
    values = dict(model='m', provider='openai', credential='key', workspace=str(workspace))
    service.configure(values); before = config.read_bytes()
    values.update(credential='', workspace=str(workspace/'missing'))
    with pytest.raises((ValueError, OSError)): service.update(values)
    assert config.read_bytes() == before
    values['workspace'] = str(workspace)
    Path(json.loads(before)['provider_key_file']).write_text('')
    with pytest.raises(ValueError, match='existing_credential_invalid'): service.update(values)
    assert config.read_bytes() == before


def test_update_failure_keeps_old_config_and_key(setup, monkeypatch):
    service, config, workspace = setup
    values = dict(model='old', provider='openai', credential='first', workspace=str(workspace))
    service.configure(values)
    before = config.read_bytes(); old_key = Path(json.loads(before)['provider_key_file'])
    def fail(*args): raise OSError('injected replace failure')
    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(OSError, match='injected'):
        service.update(dict(model='new', provider='openai', credential='second', workspace=str(workspace)))
    assert config.read_bytes() == before and old_key.read_text() == 'first'
    assert list((service.root/'authority').glob('provider-*')) == [old_key]
    assert list(config.parent.glob('config.json.recovery-*'))[0].read_bytes() == before
