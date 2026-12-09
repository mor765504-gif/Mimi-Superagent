"""Actual kernel socket and temporary Store checks; no network providers."""
import asyncio
import base64
import os
from pathlib import Path
import pytest
from assisthub_core.store import Store
from assisthub_core.ui26_profiles import ProfilesService, NativeReadback, ProfileError
from assisthub_core.ui26_native_turn_transport import NativeTurnServer, NativeTurnClient


@pytest.mark.asyncio
async def test_actual_peer_replay_revoke_offline(tmp_path):
    import tempfile
    short = tempfile.TemporaryDirectory(prefix='c3-', dir='/tmp')
    tmp_path = Path(short.name).resolve()
    tmp_path.chmod(0o700)
    store = Store(tmp_path/'core.db', tmp_path/'blobs')
    port = object()
    svc = ProfilesService(store, principal='fixture', core_profile='default', bindings={'mimi':'default'},
        config_revision='v1', native_port=port, issuer_id='core', issuer_key=b'x'*32)
    r = svc.reserve('mimi','create')
    a = svc.mark_native_attempt(port, r['route_id'], r['revision'])
    r = svc.complete_native(port, NativeReadback(a['route_id'], a['attempt_id'], a['native_sid'], 'default','created'), a['revision'])
    sid = r['native_sid']; path = '/api/sessions/'+sid+'/chat'; body = b'{ "message": "fixture" }'
    e = svc.issue_turn(port,'once',sid,'POST',path,body)
    server = NativeTurnServer(store, {('fixture','default'):(svc,port)},path=tmp_path/'turn.sock',gateway_uid=os.getuid())
    await server.start()
    collision = NativeTurnServer(store, {('fixture','default'):(svc,port)},path=server.path,gateway_uid=os.getuid())
    with pytest.raises(ValueError,match='endpoint_exists'):await collision.start()
    client = NativeTurnClient(path=server.path, core_uid=os.getuid())
    async def call(op, **args):return await asyncio.to_thread(client.call, ('fixture','default'),op,**args)
    args=dict(envelope=e,native_sid=sid,hermes_profile='default',method='POST',path=path,body=base64.b64encode(body).decode())
    try:
        with pytest.raises(ProfileError):await call('admit', **dict(args,body=base64.b64encode(body+b' ').decode()))
        d = await call('admit', **args)
        assert d['event_id'] == e['claims']['operation_id']
        with pytest.raises(ProfileError,match='TURN_REPLAY'):await call('admit', **args)
        assert (await call('validate', operation_id=d['operation_id']))['effective_native_sid'] == sid
        bad = NativeTurnClient(path=server.path,core_uid=os.getuid()+123)
        with pytest.raises(ProfileError,match='NATIVE_PEER_DENIED'):
            await asyncio.to_thread(bad.call, ('fixture','default'),'validate',operation_id=d['operation_id'])
        server.gateway_uid = os.getuid()+123
        with pytest.raises(ProfileError):await call('validate',operation_id=d['operation_id'])
        server.gateway_uid = os.getuid()
        svc.revoke(port,r['route_id'],r['revision'])
        with pytest.raises(ProfileError):await call('validate',operation_id=d['operation_id'])
        assert (await call('outcome',operation_id=d['operation_id'],state='unknown',result_ref=None))['state']=='unknown'
    finally:
        await server.close()
        store.close()
    assert not server.path.exists()
    with pytest.raises(ProfileError,match='NATIVE_TURN_UNKNOWN'):await call('validate',operation_id=d['operation_id'])


@pytest.mark.asyncio
async def test_absolute_deadline_against_authenticated_drip_peer():
    import tempfile, time
    with tempfile.TemporaryDirectory(prefix='c3-drip-',dir='/tmp') as directory:
        base=Path(directory).resolve();base.chmod(0o700);path=base/'drip.sock'
        active=[]
        async def drip(reader,writer):
            active.append(asyncio.current_task())
            try:
                await reader.readline()
                for byte in b'{"result":{"slow":"valid-peer"}}\n':
                    writer.write(bytes([byte]));await writer.drain();await asyncio.sleep(.04)
            except (ConnectionError, asyncio.CancelledError):pass
            finally:writer.close();await writer.wait_closed()
        server=await asyncio.start_unix_server(drip,str(path));path.chmod(0o600)
        client=NativeTurnClient(path=path,core_uid=os.getuid(),timeout=.18)
        started=time.monotonic()
        try:
            with pytest.raises(ProfileError,match='NATIVE_TURN_UNKNOWN'):
                await asyncio.to_thread(client.call,('fixture','default'),'validate',operation_id='fixture')
            assert .15 <= time.monotonic()-started < .65
        finally:
            server.close();await server.wait_closed()
            for task in active:task.cancel()
            await asyncio.gather(*active,return_exceptions=True)


@pytest.mark.asyncio
async def test_close_reports_pending_without_cancelling_owned_store_write(monkeypatch):
    import tempfile, threading
    import assisthub_core.ui26_native_turn_transport as transport
    with tempfile.TemporaryDirectory(prefix='c3-drain-',dir='/tmp') as directory:
        base=Path(directory).resolve();base.chmod(0o700)
        store=Store(base/'core',base/'blobs');entered,release=threading.Event(),threading.Event()
        class OwnedWrite(transport.NativeTurnServer):
            def __init__(self):self._configure_endpoint(path=base/'s',gateway_uid=os.getuid(),group_gid=None)
            def dispatch(self,req):
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    try:
                        store.conn.execute("INSERT INTO schema_meta VALUES ('c3-drain-fixture','committed')")
                        entered.set();assert release.wait(2)
                        store.conn.execute('COMMIT')
                    except BaseException:
                        store.conn.execute('ROLLBACK');raise
                return {'internal':'committed'}
        server=await OwnedWrite().start()
        client=transport.NativeTurnClient(path=base/'s',core_uid=os.getuid(),timeout=2)
        pending=asyncio.create_task(asyncio.to_thread(client.call,('fixture','default'),'fixture'))
        try:
            assert await asyncio.to_thread(entered.wait,1)
            monkeypatch.setattr(transport,'TIMEOUT',.02)
            with pytest.raises(ProfileError,match='NATIVE_DRAIN_PENDING'):await server.close()
            assert store.conn.in_transaction and server._handlers
            release.set();assert (await pending)['internal']=='committed'
            await server.close()
            assert store.conn.execute("SELECT value FROM schema_meta WHERE key='c3-drain-fixture'").fetchone()[0]=='committed'
        finally:
            release.set();await server.close();store.close()
