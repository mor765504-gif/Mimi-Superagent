"""Product assembly and pinned native plugin contract for the existing P6 owner."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import sys
import tempfile
from types import SimpleNamespace

import pytest
import yaml

from assisthub_core.store import Store
from deploy.mimi_cli import mimi_skill_features as feature


BACKEND = Path(__file__).resolve().parents[1]
_FRONTEND = (BACKEND.parent / 'frontend') if (BACKEND.name == 'backend' and not (BACKEND / 'frontend').is_dir() and (BACKEND.parent / 'frontend').is_dir()) else (BACKEND / 'frontend')
if _FRONTEND.is_dir() and str(_FRONTEND) not in sys.path:
    sys.path.insert(0, str(_FRONTEND))
GRANT = dict(owner_ref='owner', scope='shared', read=True, write=True)


def runtime_type():
    assert hasattr(feature, 'SkillRuntime'), 'Product has no real P6 composition'
    return feature.SkillRuntime


@pytest.fixture
def trusted_probe():
    # System executables can have aliases or untrusted ancestors on CI hosts.
    # Exercise the real trust check with an owned private executable instead.
    with tempfile.TemporaryDirectory(prefix='mimi-skill-probe-', dir=Path.home()) as directory:
        probe = Path(directory).resolve() / 'probe'
        probe.write_text('#!/bin/sh\nexit 0\n')
        probe.chmod(0o700)
        yield probe


def private_config(root, trusted_probe, **changes):
    # A real private executable and real OS identity. This probe
    # returns no scenario evidence, so it cannot authorize a publication.
    user = next(p.pw_name for p in pwd.getpwall() if p.pw_uid not in (0, os.geteuid()))
    data = dict(version=1, school_user=user, profiles=['default', 'ai-daily'],
                tools=['read_calendar'], scenario_command=[str(trusted_probe)])
    data.update(changes)
    path = root / 'skills-release.json'
    path.write_text(json.dumps(data)); path.chmod(0o600)
    return path, data


def test_missing_release_config_is_explicitly_disabled(tmp_path):
    Runtime = runtime_type()
    runtime = Runtime.load(tmp_path, tmp_path / 'home', tmp_path / 'kernel')
    assert runtime.enabled is False
    assert runtime.status == {'enabled': False, 'reason': 'skills_release_not_configured'}
    assert runtime.views == {}
    assert runtime.release_factory(object()) is None
    assert not (tmp_path / 'skill-releases').exists()


def test_real_config_builds_same_store_service_and_host_ports(tmp_path, trusted_probe):
    Runtime = runtime_type(); path, data = private_config(tmp_path, trusted_probe)
    runtime = Runtime.load(tmp_path, tmp_path / 'home', tmp_path / 'kernel')
    assert runtime.enabled
    assert all(path.is_dir() for path in runtime.views.values())
    verifier = object()
    with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
        service = runtime.release_factory(verifier)(store)
        from assisthub_core.skills_release.runtime import LearningRecords, TrustedScenarioCommand, BoundConfirmations
        from adapters.secretary_school.discovery import HermesDiscovery
        assert service.store is store and service.records.store is store
        assert isinstance(service.records, LearningRecords)
        assert isinstance(service.scenarios, TrustedScenarioCommand)
        assert isinstance(service.confirmations, BoundConfirmations)
        assert service.confirmations.verifier is verifier
        assert isinstance(service.publisher.discovery, HermesDiscovery)
        assert service.publisher.discovery.hermes_source == str(tmp_path / 'kernel')
        assert service.publisher.school_uid == pwd.getpwnam(data['school_user']).pw_uid
        assert service.profiles == {'default', 'ai-daily'}
        assert store._school_learning_visibility_lock is service._executor_lock


@pytest.mark.parametrize('change,error', [
    ({'school_user': pwd.getpwuid(os.geteuid()).pw_name}, 'distinct'),
    ({'school_user': 'mimi-missing-fixture-user-349f'}, 'identity'),
    ({'scenario_command': ['/bin/sh', '-c', 'true']}, 'executable'),
    ({'profiles': ['unknown']}, 'profiles'),
])
def test_release_config_rejects_unreal_or_widened_ports(tmp_path, trusted_probe, change, error):
    Runtime = runtime_type(); private_config(tmp_path, trusted_probe, **change)
    with pytest.raises((ValueError, PermissionError), match=error):
        Runtime.load(tmp_path, tmp_path / 'home', tmp_path / 'kernel')


def test_release_config_requires_private_regular_file(tmp_path, trusted_probe):
    Runtime = runtime_type(); path, _ = private_config(tmp_path, trusted_probe)
    path.chmod(0o644)
    with pytest.raises(ValueError, match='private'):
        Runtime.load(tmp_path, tmp_path / 'home', tmp_path / 'kernel')
    path.chmod(0o600); alternate = tmp_path / 'other.json'; path.rename(alternate); path.symlink_to(alternate)
    with pytest.raises(ValueError, match='private'):
        Runtime.load(tmp_path, tmp_path / 'home', tmp_path / 'kernel')


def test_profile_views_are_prepared_and_override_consent_is_explicit(tmp_path, trusted_probe):
    from deploy.mimi_cli.mimi_context_features import prepare_profiles
    Runtime = runtime_type(); private_config(tmp_path, trusted_probe)
    home = tmp_path / 'home'; home.mkdir()
    local = tmp_path / 'ordinary'; local.mkdir()
    (home / 'config.yaml').write_text(yaml.safe_dump({'skills': {'external_dirs': [str(local)]}}))
    runtime = Runtime.load(tmp_path, home, tmp_path / 'kernel')
    prepare_profiles(home, BACKEND, tmp_path / 'host.sock', GRANT, skill_views=runtime.views)
    for profile, profile_home in runtime.homes.items():
        config = yaml.safe_load((profile_home / 'config.yaml').read_text())
        assert str(runtime.views[profile]) in config['skills']['external_dirs']
        assert config['plugins']['entries']['mimi_skills']['allow_tool_override'] is True
        assert 'mimi_skills' in config['plugins']['enabled']
        assert 'default_ingress' not in config['plugins']['enabled']
        assert 'skill_manage' not in config.get('toolsets', [])
        assert (profile_home / 'plugins/mimi_skills/__init__.py').is_file()
    # Removing host configuration removes only the managed view/plugin selection.
    prepare_profiles(home, BACKEND, tmp_path / 'host.sock', GRANT)
    config = yaml.safe_load((home / 'config.yaml').read_text())
    assert config['skills']['external_dirs'] == [str(local)]
    assert 'mimi_skills' not in config['plugins']['enabled']


@pytest.mark.parametrize('enabled', [False, True])
def test_existing_native_scalar_external_directory_remains_searchable(tmp_path, trusted_probe, enabled):
    from deploy.mimi_cli.mimi_context_features import prepare_profiles
    from hermes_constants import set_hermes_home_override, reset_hermes_home_override
    from agent.skill_utils import get_external_skills_dirs
    home = tmp_path / 'home'; home.mkdir()
    ordinary = tmp_path / 'ordinary'; ordinary.mkdir()
    (home / 'config.yaml').write_text(yaml.safe_dump({'skills': {'external_dirs': str(ordinary)}}))
    views = None
    if enabled:
        private_config(tmp_path, trusted_probe)
        views = runtime_type().load(tmp_path, home, tmp_path / 'kernel').views
    prepare_profiles(home, BACKEND, tmp_path / 'host.sock', GRANT, skill_views=views)
    token = set_hermes_home_override(home)
    try:
        assert ordinary in get_external_skills_dirs()
    finally:
        reset_hermes_home_override(token)


def test_p6_changes_notify_consumer_after_transaction(release):
    # Imported fixture in conftest is deliberately avoided; reuse the real P6
    # fixture explicitly below via pytest's public fixture mechanism.
    assert hasattr(release.service, 'consumer_changed'), 'P6 changes cannot invalidate hot native indexes'
    observations = []
    release.service.consumer_changed = lambda: observations.append(
        (release.store.conn.in_transaction, release.service.consumer_snapshot('default')))
    release.publish()
    assert any(s.get('meeting-brief', {}).get('status') == 'unknown' for _, s in observations)
    assert observations[-1][1]['meeting-brief']['status'] == 'ok'
    from test_mimi_skills import NOW
    release.service.revoke_source('source-1', NOW)
    assert observations[-1][1]['meeting-brief']['status'] == 'needs_review'
    assert all(in_tx is False for in_tx, _ in observations)


def test_product_start_passes_factory_to_its_core_constructor(tmp_path, trusted_probe, monkeypatch):
    """Real pre-listener startup; stop at the Core construction seam, no sockets."""
    from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
    from deploy.mimi_cli.native_prepare import COMMIT
    from deploy.mimi_cli.tests.test_iphone_window_turn_scope import write_owned_kernel
    import assisthub_core.server as server
    tmp_path.chmod(0o700)
    # Match mimi_harness.setup's completed-state contract before real Onboarding.
    setup = tmp_path / 'mimi-setup.json'
    setup.write_text(json.dumps(dict(version=1, kernel_commit=COMMIT,
                                     frontend_root=str(tmp_path))) + '\n')
    setup.chmod(0o600)
    with monkeypatch.context() as fixture:
        fixture.chdir(BACKEND)
        kernel = write_owned_kernel(tmp_path)
    (kernel / 'run_agent.py').touch()
    (tmp_path / 'native-tools').mkdir(); (tmp_path / 'native-tools/native-prepared.json').write_text('{}')
    auth = tmp_path / 'authority'; auth.mkdir(mode=0o700)
    for name in ('native-bearer', 'issuer.key', 'local-password'):
        (auth / name).write_text('fixture-only-' * 4); (auth / name).chmod(0o600)
    key = tmp_path / 'provider-key'; key.write_text('fixture-only-provider-key'); key.chmod(0o600)
    config = tmp_path / 'product.json'
    config.write_text(json.dumps(dict(version=1, kernel_commit=COMMIT, provider='openai',
        model='fixture-model', provider_key_file=str(key), workspace=str(tmp_path))))
    config.chmod(0o600); private_config(tmp_path, trusted_probe)
    product = ProductRuntime(tmp_path, tmp_path, config)
    class ObservedBeforeListeners(Exception): pass
    seen = []
    def core_constructor(db_path, blobs, socket_path, **kwargs):
        factory = kwargs.get('release_factory')
        assert callable(factory), 'ProductRuntime left the existing P6 service disconnected'
        with Store(db_path, blobs) as store:
            service = factory(store)
            assert service.store is store
            assert service.confirmations.verifier is product.enterprise.material_turn_verifier
            seen.append(service.profiles)
        raise ObservedBeforeListeners()
    monkeypatch.setattr(server, 'CoreServer', core_constructor)
    with pytest.raises(ObservedBeforeListeners):
        product.start()
    assert seen == [{'default', 'ai-daily'}]
    assert product.core is None


from test_mimi_skills import release  # one real Store/publisher fixture, no second authority
