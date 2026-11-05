import asyncio
import errno
import json
import os
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch
import pytest
from assisthub_core.server import CoreServer
from assisthub_core.ui26_owned_socket_recovery import OwnedSocketRecovery
from assisthub_core.ui26_native_turn_transport import NativeTurnServer


@pytest.fixture
def owned():
    with tempfile.TemporaryDirectory(prefix='msr-',dir='/tmp') as d:
        root=Path(d).resolve();root.chmod(0o700);(root/'authority').mkdir(mode=0o700)
        marker=root/'mimi-setup.json';marker.write_text(json.dumps({'version':1}));marker.chmod(0o600)
        core=CoreServer(root/'core.db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock')
        core.start()
        try: yield root,core,OwnedSocketRecovery(core,root)
        finally: core.stop()


def make_socket(path):
    sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);sock.bind(str(path));os.chmod(path,0o600);sock.listen()
    return sock


def test_owned_socket_only_reclaims_recorded_refused_endpoint(owned):
    root,core,recovery=owned;p=root/'turn.sock';s=make_socket(p)
    recovery.record(p)
    with pytest.raises(ValueError,match='listener_live'): recovery.reclaim(p)
    assert p.is_socket()
    s.close();recovery.reclaim(p);assert not p.exists()


def test_unrecorded_replaced_symlink_and_regular_file_are_preserved(owned):
    root,core,recovery=owned;p=root/'turn.sock';s=make_socket(p);s.close()
    with pytest.raises(ValueError,match='unproven'): recovery.reclaim(p)
    assert p.is_socket();p.unlink();p.write_text('keep')
    with pytest.raises(ValueError,match='endpoint_invalid'):recovery.reclaim(p)
    assert p.read_text()=='keep';p.unlink();target=root/'sentinel';target.write_text('keep');p.symlink_to(target)
    with pytest.raises(ValueError,match='endpoint_invalid'):recovery.reclaim(p)
    assert p.is_symlink() and target.read_text()=='keep'


def test_changed_inode_and_ambiguous_probe_are_preserved(owned):
    root,core,recovery=owned;p=root/'turn.sock';a=make_socket(p);recovery.record(p);a.close()
    p.unlink();b=make_socket(p);b.close()
    with pytest.raises(ValueError,match='unproven'):recovery.reclaim(p)
    assert p.is_socket();p.unlink();a=make_socket(p);recovery.record(p);a.close()
    class BadProbe:
        def settimeout(self,seconds):pass
        def connect(self,path):raise OSError(errno.EACCES,'denied')
        def close(self):pass
    with patch('assisthub_core.ui26_owned_socket_recovery.socket.socket',return_value=BadProbe()):
        with pytest.raises(ValueError,match='ambiguous'):recovery.reclaim(p)
    assert p.is_socket()


def test_closed_store_or_unapproved_path_refused(owned):
    root,core,recovery=owned
    with pytest.raises(ValueError,match='path_not_authorized'):recovery.reclaim(root/'foreign.sock')
    core.store.close()
    with pytest.raises(ValueError,match='writer_required'):recovery.reclaim(root/'turn.sock')


def test_generic_endpoint_still_refuses_stale_without_opt_in(owned):
    root,core,_=owned;p=root/'turn.sock';s=make_socket(p);s.close()
    server=NativeTurnServer.__new__(NativeTurnServer)
    server._configure_endpoint(path=p,gateway_uid=os.getuid(),group_gid=None)
    with pytest.raises(ValueError,match='native_turn_endpoint_exists'):asyncio.run(server.start())
    assert p.is_socket()


def test_endpoint_replaced_during_probe_is_not_unlinked(owned):
    root,core,recovery=owned;p=root/'turn.sock';original=make_socket(p)
    recovery.record(p);original.close()
    new_path=root/'replacement';replacement=make_socket(new_path)
    class RaceProbe:
        def settimeout(self,seconds):pass
        def connect(self,path):
            os.replace(new_path,p)
            raise OSError(errno.ECONNREFUSED,'old endpoint refused')
        def close(self):pass
    try:
        with patch('assisthub_core.ui26_owned_socket_recovery.socket.socket',return_value=RaceProbe()):
            with pytest.raises(ValueError,match='endpoint_changed'):recovery.reclaim(p)
        assert p.is_socket()
    finally:replacement.close()


def test_partial_start_cleans_only_its_own_socket(owned):
    root,core,recovery=owned;p=root/'turn.sock';other=root/'lineage.sock'
    sibling=make_socket(other)
    server=NativeTurnServer.__new__(NativeTurnServer)
    server._configure_endpoint(path=p,gateway_uid=os.getuid(),group_gid=None)
    server.socket_recovery=recovery
    async def fail(*args,**kwargs):raise RuntimeError('injected_start_failure')
    try:
        with patch('assisthub_core.ui26_native_turn_transport.asyncio.start_unix_server',fail):
            with pytest.raises(RuntimeError,match='injected_start_failure'):asyncio.run(server.start())
        assert not p.exists() and other.is_socket()
    finally:sibling.close()


def test_foreign_uid_socket_is_left_intact(owned, monkeypatch):
    root,core,recovery=owned;p=root/'turn.sock';listener=make_socket(p)
    recovery.record(p);listener.close()
    original=Path.lstat
    def foreign(self):
        info=original(self)
        if self == p:
            values=list(info);values[4]=info.st_uid+1
            return os.stat_result(values)
        return info
    monkeypatch.setattr(Path,'lstat',foreign)
    with pytest.raises(ValueError,match='endpoint_invalid'):recovery.reclaim(p)
    monkeypatch.setattr(Path,'lstat',original)
    assert p.is_socket()
