import hashlib
import json
import stat

import pytest

from adapters.browser_runtime.profiles import EnvironmentProfileStore, ProfileError, ProfileManager


class Credentials:
    def resolve(self, reference, identity):
        return object()


class Engine:
    def start(self, directory, handle):
        self.directory = directory
        return 'instance'

    def stop(self, instance):
        pass


def test_browser_storage_is_private_and_scoped_to_the_profile_owner(tmp_path):
    root = tmp_path / 'profiles'
    root.mkdir(mode=0o755)
    engine = Engine()
    manager = ProfileManager(root, Credentials(), engine)
    with manager.open('../personal', 'alice', 'ref'):
        alice_dir = engine.directory
        assert alice_dir.parent == root
        (alice_dir / 'cookies.sqlite').write_bytes(b'alice-session-cookie')
        with manager.open('/work', 'bob', 'ref'):
            bob_dir = engine.directory
            assert bob_dir.parent == root
            assert bob_dir != alice_dir
            assert not (bob_dir / 'cookies.sqlite').exists()
    with pytest.raises(ProfileError, match='another identity'):
        manager.open('../personal', 'bob', 'ref')
    with manager.open('../personal', 'alice', 'ref'):
        assert (engine.directory / 'cookies.sqlite').read_bytes() == b'alice-session-cookie'
    for directory in (root, alice_dir, bob_dir):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_environment_storage_and_cookies_persist_only_within_their_scope(tmp_path):
    store = EnvironmentProfileStore(tmp_path / 'profiles')
    with (
        store.acquire('../principal-a', 'personal') as a,
        store.acquire('../principal-a', '../work') as b,
        store.acquire('../principal-b', 'personal') as c,
    ):
        directories = [lease.user_data_dir for lease in (a, b, c)]
        assert len(set(directories)) == 3
        (a.user_data_dir / 'cookies.sqlite').write_bytes(b'personal-session-cookie')
        assert all(not (directory / 'cookies.sqlite').exists() for directory in directories[1:])
        (store.root / 'envs').chmod(0o755)
        a.user_data_dir.chmod(0o755)

    with store.acquire('../principal-a', 'personal') as reopened:
        assert reopened.user_data_dir == directories[0]
        assert (reopened.user_data_dir / 'cookies.sqlite').read_bytes() == b'personal-session-cookie'
    for directory in [store.root, *store.root.glob('**/')]:
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700


@pytest.mark.parametrize('component', ['root', 'profile', '.lock', '.profile-state.json'])
def test_profile_manager_rejects_symlinked_storage_and_metadata(tmp_path, component):
    root = tmp_path / 'profiles'
    profile = root / hashlib.sha256(b'profile').hexdigest()
    link = {'root': root, 'profile': profile}.get(component, profile / component)
    link.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / 'other-owner'
    if component in ('root', 'profile'):
        outside.mkdir()
        marker = outside / 'cookies.sqlite'
    else:
        marker = outside
    marker.write_bytes(b'other-owner-data')
    link.symlink_to(outside)

    engine = Engine()
    with pytest.raises(ProfileError, match='unsafe profile'):
        ProfileManager(root, Credentials(), engine).open('profile', 'alice', 'ref')
    assert not hasattr(engine, 'directory')
    assert marker.read_bytes() == b'other-owner-data'


@pytest.mark.parametrize('component', ['envs', 'sessions', 'profile', 'user_data'])
def test_environment_store_rejects_linked_profile_components(tmp_path, component):
    store = EnvironmentProfileStore(tmp_path / 'profiles')
    profile = store.profile_dir_for('principal', 'profile')
    link = {
        'envs': store.root / 'envs', 'sessions': profile.parent,
        'profile': profile, 'user_data': profile / 'user_data',
    }[component]
    link.parent.mkdir(parents=True)
    outside = tmp_path / 'other-owner'
    outside.mkdir(mode=0o755)
    link.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ProfileError, match='unsafe profile directory'):
        store.acquire('principal', 'profile')
    assert store.list_profiles() == []
    assert store.reap_stale_profiles() == []
    assert list(outside.iterdir()) == []
    assert stat.S_IMODE(outside.stat().st_mode) == 0o755


def test_reaper_never_removes_browser_locks_from_linked_user_data(tmp_path):
    store = EnvironmentProfileStore(tmp_path / 'profiles')
    lease = store.acquire('principal', 'profile')
    lease.close(clean=False)
    lease.user_data_dir.rmdir()
    outside = tmp_path / 'other-owner'
    outside.mkdir()
    marker = outside / 'MiniBrowser.lock'
    marker.write_bytes(b'live-browser')
    lease.user_data_dir.symlink_to(outside, target_is_directory=True)

    assert store.reap_stale_profiles() == []
    assert marker.read_bytes() == b'live-browser'


def test_lease_close_writes_only_to_the_original_profile_directory(tmp_path):
    store = EnvironmentProfileStore(tmp_path / 'profiles')
    lease = store.acquire('principal', 'profile')
    original = lease.profile_dir.rename(lease.profile_dir.with_name('original'))
    outside = tmp_path / 'other-owner'
    outside.mkdir()
    marker = outside / '.profile-state.json'
    marker.write_text('other-owner-state')
    lease.profile_dir.symlink_to(outside, target_is_directory=True)

    lease.close()
    assert json.loads((original / marker.name).read_text())['status'] == 'closed'
    assert marker.read_text() == 'other-owner-state'
