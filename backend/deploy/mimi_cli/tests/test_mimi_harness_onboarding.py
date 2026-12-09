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
    with pytest.raises(ValueError, match='configuration_not_ready'): service.update(values)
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


from deploy.mimi_cli.mimi_onboarding import OFFICIAL_ENDPOINT
import yaml


def official(setup):
    service, config, workspace = setup
    service.configure(dict(model='deepseek-flash', provider='deepseek', credential='fixture-key', workspace=str(workspace)))
    return service, json.loads(config.read_text())


def test_first_install_official_projection_and_retry(setup):
    service, saved = official(setup)
    service.project_provider(saved, 'fixture-key', 'fixture-bearer')
    files = list((service.root/'hermes-home').rglob('config.yaml')) + list((service.root/'hermes-home').rglob('.env'))
    before = {p:p.read_bytes() for p in files}
    service.project_provider(saved, 'fixture-key', 'fixture-bearer')
    assert before == {p:p.read_bytes() for p in files}
    assert len(files) == 4
    for path in files:
        assert path.stat().st_mode & 0o077 == 0
        if path.name == 'config.yaml':
            route = yaml.safe_load(path.read_text())
            assert route['model'] == dict(provider='deepseek', default='deepseek-flash', base_url=OFFICIAL_ENDPOINT)
            assert route['delegation'] == dict(provider='deepseek', model='deepseek-flash', base_url=OFFICIAL_ENDPOINT, fallback_providers=[], max_concurrent_children=1)
            assert route['fallback_providers'] == []


def test_key_rotation_reconciles_only_owned_values(setup):
    service, saved = official(setup)
    service.project_provider(saved, 'fixture-key', 'bearer')
    service.update(dict(provider='deepseek', model='deepseek-flash', credential='rotated', workspace=saved['workspace']))
    new = json.loads(service.path.read_text())
    service.project_provider(new, 'rotated', 'bearer')
    assert 'rotated' in (service.root/'hermes-home/.env').read_text()
    assert list((service.root/'hermes-home/mimi-provider-backups').iterdir())
    env = service.root/'hermes-home/.env'
    env.write_text(env.read_text().replace('rotated', 'user-edit'))
    with pytest.raises(ValueError, match='profile_env_credential_conflict'):
        service.project_provider(new, 'rotated-again', 'bearer')
    assert 'user-edit' in env.read_text()


def test_migrate_selected_profiles_preserves_explicit_byok(setup):
    service, config, workspace = setup
    service.configure(dict(provider='openrouter', model='old', credential='old', workspace=str(workspace)))
    home = service.root/'hermes-home'; daily = home/'profiles/ai-daily'; daily.mkdir(parents=True, mode=0o700); home.chmod(0o700); (home/'profiles').chmod(0o700)
    (home/'config.yaml').write_text('model: {provider: openrouter, default: old, base_url: "https://old.invalid"}\ndelegation: {provider: openrouter}\nfallback_providers: [openrouter]\n')
    (home/'.env').write_text('DEEPSEEK_API_KEY="stale"\nDEEPSEEK_BASE_URL="https://old.invalid"\nOTHER_KEY="preserve"\n'); (home/'.env').chmod(0o600)
    (daily/'config.yaml').write_text('model: {provider: openai, default: explicit}\n')
    (daily/'.env').write_text('OPENAI_API_KEY="explicit"\n'); (daily/'.env').chmod(0o600)
    before_daily = {p:p.read_bytes() for p in daily.iterdir()}
    key = service.root/'migration-key'; key.write_text('official-fixture'); key.chmod(0o600)
    old_config = config.read_bytes()
    old_projection = (home/'config.yaml').read_bytes()
    old_env = (home/'.env').read_bytes()
    service.migrate_official(key, 'openrouter', 'old', ['default'])
    saved = json.loads(config.read_text())
    service.project_provider(saved, 'official-fixture', 'bearer')
    assert before_daily == {p:p.read_bytes() for p in daily.iterdir()}
    assert 'OTHER_KEY="preserve"' in (home/'.env').read_text()
    assert OFFICIAL_ENDPOINT in (home/'.env').read_text()
    assert service.migrate_official(key, 'openrouter', 'old', ['default'])['unchanged']
    assert old_config in [p.read_bytes() for p in config.parent.glob('config.json.recovery-*')]
    assert b'https://old.invalid' in b''.join(p.read_bytes() for p in (home/'mimi-provider-backups').iterdir())
    # Restore configuration only. Business state is outside this write set.
    import hashlib
    for path, original in ((home/'config.yaml', old_projection), (home/'.env', old_env)):
        backup = home/'mimi-provider-backups'/(path.name + '-' + hashlib.sha256(original).hexdigest())
        service._atomic_private(path, backup.read_bytes())
        assert path.read_bytes() == original
    recovery = next(p for p in config.parent.glob('config.json.recovery-*') if p.read_bytes() == old_config)
    service._atomic_private(config, recovery.read_bytes())
    assert config.read_bytes() == old_config
    assert service.status()['configured']
    assert before_daily == {p:p.read_bytes() for p in daily.iterdir()}


def test_stale_official_route_requires_explicit_operation(setup):
    service, saved = official(setup)
    home = service.root/'hermes-home'; home.mkdir(mode=0o700)
    path = home/'config.yaml'; path.write_text('delegation: {provider: openrouter}\n')
    before = path.read_bytes()
    with pytest.raises(ValueError, match='requires_migration'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert path.read_bytes() == before and not (home/'.env').exists()


def test_compare_before_write_and_provider_switch_key_required(setup):
    service, saved = official(setup)
    with pytest.raises(ValueError, match='new_provider_credential_required'):
        service.update(dict(provider='openai', model='custom', credential='', workspace=saved['workspace']))
    service.update(dict(provider='deepseek', model='deepseek-flash', credential='rotated', workspace=saved['workspace']))
    with pytest.raises(ValueError, match='configuration_changed_retry'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert not (service.root/'hermes-home').exists()


def test_interrupted_projection_replays_and_backups_restore(setup, monkeypatch):
    service, saved = official(setup)
    original = service._atomic_private
    calls = []
    def interrupt(path, raw):
        calls.append(path)
        if len(calls) == 2: raise OSError('injected power loss')
        original(path, raw)
    monkeypatch.setattr(service, '_atomic_private', interrupt)
    with pytest.raises(OSError): service.project_provider(saved, 'fixture-key', 'bearer')
    monkeypatch.setattr(service, '_atomic_private', original)
    service.project_provider(saved, 'fixture-key', 'bearer')
    before = (service.root/'hermes-home/.env').read_bytes()
    service.update(dict(provider='deepseek', model='deepseek-flash', credential='rotated', workspace=saved['workspace']))
    service.project_provider(json.loads(service.path.read_text()), 'rotated', 'bearer')
    import hashlib
    backup = service.root/'hermes-home/mimi-provider-backups'/('.env-' + hashlib.sha256(before).hexdigest())
    service._atomic_private(service.root/'hermes-home/.env', backup.read_bytes())
    assert (service.root/'hermes-home/.env').read_bytes() == before


def test_missing_key_stays_unconfigured(setup):
    service, saved = official(setup)
    Path(saved['provider_key_file']).write_text('  ')
    assert not service.status()['configured']
    with pytest.raises(ValueError, match='credentials_required'):
        service.project_provider(saved, '', 'bearer')


def test_official_pool_rejected_without_rewriting_it(setup):
    service, saved = official(setup)
    home = service.root/'hermes-home'; home.mkdir(mode=0o700)
    auth = home/'auth.json'; raw = '{"credential_pool":{"deepseek":[{"base_url":"https://old.invalid"}]}}'; auth.write_text(raw); auth.chmod(0o600)
    with pytest.raises(ValueError, match='credential_pool_requires_operator_resolution'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert auth.read_text() == raw


def test_concurrent_projection_serializes_and_retry_is_stable(setup):
    service, saved = official(setup)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: service.project_provider(saved, 'fixture-key', 'bearer'), range(2)))
    assert results == [['default', 'ai-daily']] * 2
    assert (service.root/'hermes-home/.env').read_text().count('DEEPSEEK_API_KEY=') == 1


def test_migration_compare_rejects_changed_source(setup):
    service, saved = official(setup)
    key = service.root/'migration-key'; key.write_text('new-key'); key.chmod(0o600)
    before = service.path.read_bytes()
    with pytest.raises(ValueError, match='migration_source_changed'):
        service.migrate_official(key, 'openrouter', 'old', ['default'])
    assert service.path.read_bytes() == before


def test_new_byok_profile_inherits_and_saved_exception_is_preserved(setup):
    service, config, workspace = setup
    service.configure(dict(provider='openai', model='chosen-model', credential='byok', workspace=str(workspace)))
    saved = json.loads(config.read_text())
    service.project_provider(saved, 'byok', 'bearer')
    for path in (service.root/'hermes-home').rglob('config.yaml'):
        assert yaml.safe_load(path.read_text())['model']['provider'] == 'openai'
    assert json.loads(config.read_text())['provider'] == 'openai'


def test_cli_migration_applies_derived_state(setup):
    import subprocess, sys
    service, config, workspace = setup
    service.configure(dict(provider='openrouter', model='old', credential='old-key', workspace=str(workspace)))
    bearer = service.root/'authority/native-bearer'; bearer.write_text('fixture-bearer'); bearer.chmod(0o600)
    key = service.root/'migration-key'; key.write_text('official-key'); key.chmod(0o600)
    args = [sys.executable, '-m', 'deploy.mimi_cli.mimi_harness', 'migrate-official',
            '--state-root', str(service.root), '--config', str(config), '--credential-file', str(key),
            '--expected-provider', 'openrouter', '--expected-model', 'old', '--profiles', 'default', 'ai-daily']
    for _ in range(2):
        result = subprocess.run(args, text=True, capture_output=True)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)['projected_profiles'] == ['default', 'ai-daily']
    assert yaml.safe_load((service.root/'hermes-home/config.yaml').read_text())['model']['base_url'] == OFFICIAL_ENDPOINT
    assert 'official-key' not in result.stdout



def test_explicit_provider_change_updates_inherited_profiles(setup):
    service, saved = official(setup)
    service.project_provider(saved, 'fixture-key', 'bearer')
    service.update(dict(provider='openai', model='chosen-model', credential='byok-key', workspace=saved['workspace']))
    updated = json.loads(service.path.read_text())
    assert updated['provider_route']['profiles'] == ['default', 'ai-daily']
    service.project_provider(updated, 'byok-key', 'bearer')
    for path in (service.root/'hermes-home').rglob('config.yaml'):
        projection = yaml.safe_load(path.read_text())
        assert projection['model'] == dict(provider='openai', default='chosen-model')
        assert projection['delegation'] == dict(max_concurrent_children=1)
    from dotenv import dotenv_values
    assert dotenv_values(service.root/'hermes-home/.env')['HERMES_INFERENCE_PROVIDER'] == ''


@pytest.mark.parametrize('component', ['hermes-home', 'hermes-home/profiles', 'hermes-home/profiles/ai-daily', 'hermes-home/mimi-provider-backups'])
def test_profile_ancestor_symlink_rejected_before_writes(setup, component):
    service, saved = official(setup)
    outside = service.root/'outside'; outside.mkdir(mode=0o755)
    sentinel = outside/'keep'; sentinel.write_text('unchanged')
    path = service.root/component
    path.parent.mkdir(parents=True, exist_ok=True)
    for parent in path.parents:
        if parent == service.root: break
        parent.chmod(0o700)
    path.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match='private_profile_directory_required'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert list(outside.iterdir()) == [sentinel]
    assert sentinel.read_text() == 'unchanged'
    assert not list((service.root/'hermes-home').glob('.env'))


@pytest.mark.parametrize('component', ['hermes-home', 'hermes-home/profiles', 'hermes-home/profiles/ai-daily'])
def test_profile_ancestor_mode_rejected(setup, component):
    service, saved = official(setup)
    path = service.root/component; path.mkdir(parents=True, mode=0o700)
    for parent in path.parents:
        if parent == service.root: break
        parent.chmod(0o700)
    path.chmod(0o755)
    with pytest.raises(ValueError, match='private_profile_directory_required'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert not (service.root/'hermes-home/.env').exists()


@pytest.mark.parametrize('declaration', [
    {'providers': {'legacy': {'name': ' DeepSeek ', 'base_url': 'https://third.invalid'}, 'keep': {'name':'other'}}},
    {'providers': {' DeepSeek ': {'base_url': 'https://third.invalid'}, 'keep': {'name':'other'}}},
    {'custom_providers': [{'name': ' DEEPSEEK ', 'base_url':'https://third.invalid'}, {'name':'other'}]},
])
def test_alias_collision_requires_explicit_migration(setup, declaration):
    service, saved = official(setup)
    home = service.root/'hermes-home'; home.mkdir(mode=0o700)
    path = home/'config.yaml'; path.write_text(json.dumps(declaration))
    before = path.read_bytes()
    with pytest.raises(ValueError, match='alias_requires_migration'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert path.read_bytes() == before and not (home/'.env').exists()
    key = service.root/'official-key'; key.write_text('fixture-key'); key.chmod(0o600)
    service.migrate_official(key, 'deepseek', 'deepseek-flash', ['default'])
    service.project_provider(service._read(), 'fixture-key', 'bearer')
    after = yaml.safe_load(path.read_text())
    if 'providers' in declaration:
        assert after['providers'] == {'keep': {'name':'other'}}
    else:
        assert after['custom_providers'] == [{'name':'other'}]


def resolve_native(home, key):
    """Run the pinned resolver with profile-scoped synthetic secrets, no sockets."""
    import subprocess, sys
    source = os.environ.get('MIMI_TEST_HERMES_SOURCE')
    if not source:
        pytest.skip('pinned native source required')
    code = r'''
import os, pathlib, socket
from unittest.mock import patch
from hermes_constants import set_hermes_home_override
from agent.secret_scope import set_secret_scope, load_env_file
import hermes_cli.runtime_provider as native
assert pathlib.Path(native.__file__).resolve().is_relative_to(pathlib.Path(os.environ['MIMI_TEST_HERMES_SOURCE']).resolve())
set_hermes_home_override(os.environ['HERMES_HOME'])
set_secret_scope(load_env_file(pathlib.Path(os.environ['HERMES_HOME'])/'.env'))
with patch.object(socket.socket, 'connect', side_effect=AssertionError('provider connections forbidden')):
    route = native.resolve_runtime_provider(requested='deepseek', target_model='deepseek-flash')
    assert route['base_url'].rstrip('/') == 'https://api.deepseek.com/v1'
    assert route['api_key'] == os.environ['EXPECTED_SYNTHETIC_KEY']
print('PINNED NATIVE OFFICIAL RESOLUTION PASSED')
'''
    env = dict(os.environ, HOME=str(home), HERMES_HOME=str(home), PYTHONDONTWRITEBYTECODE='1',
               PYTHONPATH=source, EXPECTED_SYNTHETIC_KEY=key)
    result = subprocess.run([sys.executable, '-c', code], env=env, cwd=home, text=True, capture_output=True, timeout=40)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize('failure_position', range(1, 9))
def test_actual_native_use_restart_rotation_replay_rollback(setup, monkeypatch, failure_position):
    service, saved = official(setup)
    service.project_provider(saved, 'fixture-key', 'bearer')
    homes = [service.root/'hermes-home', service.root/'hermes-home/profiles/ai-daily']
    # Seed child first so native cannot simply borrow an identical global row.
    for home in reversed(homes):
        resolve_native(home, 'fixture-key')
        assert json.loads((home/'auth.json').read_text())['credential_pool']['deepseek'][0]['source'] == 'env:DEEPSEEK_API_KEY'
    service.project_provider(saved, 'fixture-key', 'bearer')
    before = {p:p.read_bytes() for home in homes for p in (home/'auth.json',home/'.env',home/'config.yaml')}
    intent = service.path.read_bytes()
    service.project_provider(saved, 'fixture-key', 'bearer')
    assert before == {p:p.read_bytes() for p in before}
    service.update(dict(provider='deepseek', model='deepseek-flash', credential='rotated-key', workspace=saved['workspace']))
    current = service._read()
    atomic = service._atomic_private
    calls = []
    def interrupt(path, raw):
        calls.append(path)
        if len(calls) == failure_position: raise OSError('rotation interrupted')
        atomic(path, raw)
    with monkeypatch.context() as scoped:
        scoped.setattr(service, '_atomic_private', interrupt)
        with pytest.raises(OSError, match='interrupted'):
            service.project_provider(current, 'rotated-key', 'bearer')
    service.project_provider(current, 'rotated-key', 'bearer')
    # Restart before native reseeding must also allow the prior proven reference.
    service.project_provider(current, 'rotated-key', 'bearer')
    for home in homes: resolve_native(home, 'rotated-key')
    service.project_provider(current, 'rotated-key', 'bearer')
    for path, raw in before.items(): atomic(path, raw)
    atomic(service.path, intent)
    service.project_provider(saved, 'fixture-key', 'bearer')
    for home in homes: resolve_native(home, 'fixture-key')


@pytest.mark.parametrize('mutation', ['manual', 'unknown-key', 'thirdparty', 'mixed', 'unmanaged'])
def test_actual_native_pool_negative_preserves_auth(setup, mutation):
    service, saved = official(setup)
    service.project_provider(saved, 'fixture-key', 'bearer')
    home = service.root/'hermes-home'; resolve_native(home, 'fixture-key')
    path = home/'auth.json'; auth = json.loads(path.read_text()); entry = auth['credential_pool']['deepseek'][0]
    if mutation == 'manual': entry['source'] = 'manual'
    if mutation == 'unknown-key': entry['secret_fingerprint'] = 'sha256:0000000000000000'
    if mutation == 'thirdparty': entry['base_url'] = 'https://third.invalid/v1'
    if mutation == 'mixed': auth['credential_pool']['deepseek'].append(dict(entry, source='manual', id='independent'))
    if mutation == 'unmanaged':
        config = yaml.safe_load((home/'config.yaml').read_text()); config.pop('mimi_provider_projection')
        (home/'config.yaml').write_text(json.dumps(config))
    path.write_text(json.dumps(auth)); before = path.read_bytes()
    with pytest.raises(ValueError, match='credential_pool_requires_operator_resolution'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert path.read_bytes() == before



def test_profile_ancestor_wrong_owner_rejected(setup, monkeypatch):
    import types
    service, saved = official(setup)
    home = service.root/'hermes-home'; home.mkdir(mode=0o700)
    original = Path.lstat
    def different_owner(path):
        info = original(path)
        if path == home:
            return types.SimpleNamespace(st_mode=info.st_mode, st_uid=os.getuid()+1)
        return info
    monkeypatch.setattr(Path, 'lstat', different_owner)
    with pytest.raises(ValueError, match='private_profile_directory_required'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert not (home/'.env').exists()



def test_profile_directory_containment_and_root_mode(setup):
    service, saved = official(setup)
    with pytest.raises(ValueError, match='private_profile_directory_required'):
        service._private_profile_dir(service.root/'..'/'outside')
    service.root.chmod(0o755)
    with pytest.raises(ValueError, match='private_profile_directory_required'):
        service.project_provider(saved, 'fixture-key', 'bearer')
    assert not (service.root/'hermes-home/.env').exists()



def native_declaration_match(home, declaration):
    """Ask the actual pinned alias normalizer and custom name resolver."""
    import subprocess, sys
    source = os.environ.get('MIMI_TEST_HERMES_SOURCE')
    if not source:
        pytest.skip('pinned native source required')
    code = r'''
import json, os, pathlib, socket, sys
from unittest.mock import patch
with patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')), patch.object(socket.socket, 'connect_ex', side_effect=AssertionError('network forbidden')):
    from hermes_cli import providers
    from hermes_cli.config_providers import get_compatible_custom_providers
    assert pathlib.Path(providers.__file__).resolve().is_relative_to(pathlib.Path(os.environ['MIMI_TEST_HERMES_SOURCE']).resolve())
    declaration = json.load(sys.stdin)
    entries = get_compatible_custom_providers(declaration)
    aliases = set()
    for entry in entries:
        aliases.update(providers.custom_provider_aliases(entry['name'], entry.get('provider_key', '')))
    resolved = providers.resolve_custom_provider('deepseek', entries)
    assert bool(resolved) == ('deepseek' in aliases)
    print(json.dumps({'matches': bool(resolved), 'aliases': sorted(aliases)}))
'''
    env = dict(os.environ, HOME=str(home), HERMES_HOME=str(home), PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=source)
    result = subprocess.run([sys.executable, '-c', code], input=json.dumps(declaration), cwd=home,
                            env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize('identity', [
    'deepseek', 'custom:deepseek', ' custom:deepseek ', 'CUSTOM:DeepSeek',
    'custom:deepseek-lab', 'DeepSeek lab', 'custom:other',
    'custom:custom:deepseek', 'custom: deepseek', 'other:deepseek',
])
@pytest.mark.parametrize('location', ['key', 'name', 'legacy'])
def test_official_declaration_matches_pinned_native_aliases(setup, identity, location):
    from deploy.mimi_cli.mimi_onboarding import _official_name
    service, saved = official(setup)
    entry = dict(name='Private alias', base_url='https://declaration.invalid/v1')
    if location == 'key':
        declaration = {'providers': {identity: entry}}
    elif location == 'name':
        entry['name'] = identity
        declaration = {'providers': {'private-route': entry}}
    else:
        entry['name'] = identity
        declaration = {'custom_providers': [entry]}
    native = native_declaration_match(service.root, declaration)
    assert _official_name(identity) == native['matches']
    home = service.root/'hermes-home'; home.mkdir(mode=0o700)
    path = home/'config.yaml'; path.write_text(json.dumps(declaration))
    original = path.read_bytes()
    if native['matches']:
        with pytest.raises(ValueError, match='alias_requires_migration'):
            service.project_provider(saved, 'fixture-key', 'bearer')
        assert path.read_bytes() == original and not (home/'.env').exists()
        unrelated = dict(name='DeepSeek lab', base_url='https://independent.invalid/v1')
        declaration.setdefault('providers', {})['custom:unrelated'] = unrelated
        path.write_text(json.dumps(declaration))
        key = service.root/'official-key'; key.write_text('fixture-key'); key.chmod(0o600)
        service.migrate_official(key, 'deepseek', 'deepseek-flash', ['default'])
        service.project_provider(service._read(), 'fixture-key', 'bearer')
        after = yaml.safe_load(path.read_text())
        assert after['providers'] == {'custom:unrelated': unrelated}
        assert not after.get('custom_providers')
    else:
        service.project_provider(saved, 'fixture-key', 'bearer')
        after = yaml.safe_load(path.read_text())
        for field, value in declaration.items():
            assert after[field] == value
        # An unrelated declaration leaves the actual official route intact.
        resolve_native(home, 'fixture-key')
