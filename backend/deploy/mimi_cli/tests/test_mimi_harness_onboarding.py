import json
import os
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
