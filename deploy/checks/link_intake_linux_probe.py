#!/usr/bin/env python3
"""Opt-in cross-UID probe; isolated Core, fixture bytes and temporary sockets only.

Default --plan creates nothing. --run requires Linux/root and existing accounts.
It never reads production configuration or connects to production sockets. This
tests the Linux UID/FD boundary, not systemd confinement or platform acceptance.
"""
import argparse
import array
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import pwd
import socket
import stat
import sys
import tempfile
import threading
from urllib.parse import urlsplit
import uuid


def plan(core_uid, worker_uid, gid):
    return dict(status='not_run', requires=['Linux', 'root_for_temporary_chown_and_setuid_setgid',
        'existing_distinct_nonroot_accounts', 'readable_reviewed_repository'],
        identities=dict(core_uid=core_uid, worker_uid=worker_uid, primary_gid=gid,
                        supplementary_groups=[]),
        changes=['one_new_temporary_directory', 'temporary_private_Core_DB_blobs_and_staging',
                 'temporary_worker_stage_and_snapshot', 'temporary_AF_UNIX_sockets',
                 'three_bounded_child_processes'],
        production_changes=[], external_calls=0, platform_acceptance=False, actual_user_delivery=False,
        checks=['SO_PEERCRED_wrong_UID_rejection', 'writable_FD_rejection', 'arbitrary_operation_rejection',
                'readonly_FD_Core_adoption', 'Core_blob_owner_0600', 'worker_denied_Core_blob_and_host_socket',
                'worker_stage_snapshot_signed_download_bytes', 'native_document_from_exact_worker_stage'])


def _drop(uid, gid, stage=None):
    os.environ.clear()
    os.environ.update(PATH='/usr/bin:/bin', PYTHONDONTWRITEBYTECODE='1')
    if stage is not None:
        os.environ['ASSISTHUB_MATERIAL_STAGING_DIR'] = str(stage)
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    os.umask(0o077)
    os.chdir('/')


def _reply(path, request=None, fd=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(5)
        conn.connect(str(path))
        if request is not None:
            body = (json.dumps(request) + '\n').encode()
            sent = conn.sendmsg([body], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', [fd]))])
            if sent < len(body):
                conn.sendall(body[sent:])
        body = b''
        while not body.endswith(b'\n') and len(body) <= 8192:
            chunk = conn.recv(4096)
            if not chunk:
                break
            body += chunk
        return json.loads(body)


def execute(repo, core_uid, worker_uid, gid):
    # Import reviewed implementation before dropping identities; no host config
    # factory, credential reader, network fetch or provider client is invoked.
    sys.dont_write_bytecode = True
    os.environ.clear()
    os.environ.update(PATH='/usr/bin:/bin', PYTHONDONTWRITEBYTECODE='1')
    sys.path[:0] = [str(repo / 'core'), str(repo)]
    from assisthub_core.server import CoreServer
    from assisthub_core.core_protocol import CoreClient
    from adapters.share_intake.original_adopter import AdoptionBroker, AdoptionServer, AdoptionClient
    from adapters.share_intake.cache import SnapshotStore
    from adapters.share_intake.download_server import download_response
    from adapters.share_intake import signer
    from adapters.share_intake.document_deriver import NativeDocumentDeriver
    from adapters.link_intake.fetch import VerifiedStage, SecureFetcher, fingerprint
    from adapters.link_intake.retention import HostBinding
    from adapters.capability_contracts import MaterialRef

    context = multiprocessing.get_context('fork')
    children = []
    pipes = []
    result = plan(core_uid, worker_uid, gid)
    result['status'] = 'failed'
    with tempfile.TemporaryDirectory(prefix='ah-li-', dir='/tmp') as raw:
        root = Path(raw)
        os.chmod(root, 0o711)
        core_dir, worker_dir, runtime = root/'core', root/'worker', root/'run'
        for directory, owner, mode in ((core_dir, core_uid, 0o700), (worker_dir, worker_uid, 0o700),
                                       (runtime, core_uid, 0o750)):
            directory.mkdir(mode=mode)
            os.chown(directory, owner, gid)
        core_stage = core_dir/'stage'
        core_stage.mkdir(mode=0o700)
        os.chown(core_stage, core_uid, gid)
        helper_path = runtime/'adopt.sock'

        def core_child(pipe):
            server = None
            try:
                _drop(core_uid, gid, core_stage)
                server = CoreServer(core_dir/'db', core_dir/'blobs', core_dir/'public.sock',
                                    host_socket_path=core_dir/'host.sock', service_scopes={})
                server.start()
                pipe.send('ready')
                if pipe.poll(45):
                    pipe.recv()
            except Exception as error:
                pipe.send(dict(error=type(error).__name__))
            finally:
                if server is not None:
                    server.stop()

        def helper_child(pipe):
            server = None
            try:
                _drop(core_uid, gid)
                server = AdoptionServer(str(helper_path), AdoptionBroker(CoreClient(core_dir/'host.sock'),
                    core_stage, allowed_uid=worker_uid))
                threading.Thread(target=server.serve_forever, daemon=True).start()
                pipe.send('ready')
                if pipe.poll(45):
                    pipe.recv()
            except Exception as error:
                pipe.send(dict(error=type(error).__name__))
            finally:
                if server is not None:
                    server.shutdown()
                    server.server_close()

        def worker_child(pipe):
            try:
                _drop(worker_uid, gid)
                checks = {}
                stage_root = worker_dir/'stage'
                stage_root.mkdir(mode=0o700)
                content = b'Linux UID isolation fixture.\nSecond paragraph.'
                digest = hashlib.sha256(content).hexdigest()
                name = 'stage-' + uuid.uuid4().hex
                stage_path = stage_root/name
                stage_path.write_bytes(content)
                stage_path.chmod(0o600)
                now = datetime.now(timezone.utc)
                stage = VerifiedStage(name, digest, len(content), fingerprint(stage_path.stat()),
                                      now.isoformat(), 'text/plain')
                source = dict(source='wechat', source_id='local-linux-fixture',
                              url='https://mp.weixin.qq.com/s/local-linux-fixture', access='public')
                request = dict(sha256=digest, bytes=len(content), declared_mime='text/plain',
                               original_name='linux-fixture.txt', source_ref=source)
                for check, flags, body in (
                    ('writable_FD_rejection', os.O_RDWR, request),
                    ('arbitrary_operation_rejection', os.O_RDONLY, dict(request, operation='memory.write'))):
                    fd = os.open(stage_path, flags)
                    try:
                        assert _reply(helper_path, body, fd)['status'] == 'rejected', check
                    finally:
                        os.close(fd)
                    checks[check] = True
                receipt = AdoptionClient(helper_path, stage_root).adopt_staged(stage, dict(
                    staged_name=name, declared_mime='text/plain', original_name='linux-fixture.txt', source_ref=source))
                assert receipt['sha256'] == digest and receipt['bytes'] == len(content), 'adoption_bytes'
                checks['readonly_FD_Core_adoption'] = True
                for check, target, connect in (
                    ('worker_denied_Core_blob', core_dir/'blobs'/digest, False),
                    ('worker_denied_Core_host_socket', core_dir/'host.sock', True)):
                    try:
                        if connect:
                            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                                conn.settimeout(2)
                                conn.connect(str(target))
                        else:
                            target.read_bytes()
                    except PermissionError:
                        checks[check] = True
                    else:
                        raise AssertionError(check)
                fetcher = SecureFetcher(stage_root)
                fetcher.verify(stage)  # No fetch call; this is a local fixture.
                store = SnapshotStore(worker_dir/'cache')
                meta = store.create_file(stage_path, dict(content_type='text/plain',
                    display_filename='linux-fixture.txt'), now, expected_sha256=digest)
                secret = os.urandom(32)
                url, _ = signer.download_url('https://fixture.invalid', secret, meta['snapshot_id'], now)
                parts = urlsplit(url)
                status, headers, output = download_response(store, secret, parts.path+'?'+parts.query, now)
                assert status == 200 and headers['Content-Type'] == 'text/plain' and output == content, 'snapshot_bytes'
                checks['worker_stage_snapshot_signed_download_bytes'] = True
                material = MaterialRef(source, None, digest, 'text/plain', 'linux-fixture.txt', digest,
                                       now.isoformat(), (), 'original')
                binding = HostBinding('linux-fixture-owner', 'linux-fixture-task', 'linux-fixture-selector')
                deriver = NativeDocumentDeriver(stage_root, binding, 'linux-fixture-chat',
                    resolve_original=lambda exact: stage_path if exact == material else None)
                derived = deriver.derive(material, ('document',), opaque_ref='share-original:linux-fixture',
                                         binding=binding, authorize=lambda: True)
                assert derived.status == 'ok' and derived.data['text'] == content.decode(), 'document_bytes'
                checks['native_document_from_exact_worker_stage'] = True
                fetcher.discard(stage)
                assert not list(stage_root.iterdir()), 'worker_stage_cleanup'
                pipe.send(dict(checks=checks, digest=digest, bytes=len(content)))
            except Exception as error:
                pipe.send(dict(error=type(error).__name__, reason=str(error)[:80]
                               if isinstance(error, AssertionError) else 'worker_probe_failed'))

        def start(target):
            parent, child = context.Pipe()
            process = context.Process(target=target, args=(child,), daemon=True)
            process.start()
            child.close()
            children.append(process)
            pipes.append(parent)
            return parent

        try:
            for target in (core_child, helper_child):
                pipe = start(target)
                if not pipe.poll(10) or pipe.recv() != 'ready':
                    raise RuntimeError('child_start_failed')
            assert _reply(helper_path)['status'] == 'rejected', 'wrong_UID_rejection'
            pipe = start(worker_child)
            if not pipe.poll(20):
                raise RuntimeError('worker_timeout')
            worker = pipe.recv()
            if 'error' in worker:
                raise RuntimeError('worker_failed_' + worker.get('reason', worker['error']))
            blob = core_dir/'blobs'/worker['digest']
            info = blob.stat()
            assert info.st_uid == core_uid and stat.S_IMODE(info.st_mode) == 0o600, 'Core_blob_owner_mode'
            assert hashlib.sha256(blob.read_bytes()).hexdigest() == worker['digest'], 'Core_blob_bytes'
            assert not list(core_stage.iterdir()), 'helper_stage_cleanup'
            assert len(list((core_dir/'blobs').iterdir())) == 1, 'rejected_requests_created_blob'
            assert stat.S_IMODE((core_dir/'host.sock').stat().st_mode) == 0o600, 'Core_host_socket_mode'
            result.update(status='passed', checks=dict(worker['checks'],
                SO_PEERCRED_wrong_UID_rejection=True, Core_blob_owner_0600=True,
                rejected_requests_no_Core_blob=True, helper_stage_cleanup=True),
                fixture_bytes=worker['bytes'], fixture_sha256=worker['digest'])
        except Exception as error:
            result.update(error=type(error).__name__, reason=str(error)[:120]
                          if isinstance(error, (AssertionError, RuntimeError)) else 'probe_failed')
        finally:
            for pipe in pipes[:2]:
                try:
                    pipe.send('stop')
                except (OSError, BrokenPipeError):
                    pass
            for process in children:
                process.join(3)
                if process.is_alive():
                    process.kill()
                    process.join(3)
            for pipe in pipes:
                pipe.close()
    result['temporary_directory_removed'] = True
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan', action='store_true')
    mode.add_argument('--run', action='store_true')
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--core-uid', type=int, default=994)
    parser.add_argument('--worker-uid', type=int, default=995)
    parser.add_argument('--gid', type=int, default=984)
    args = parser.parse_args(argv)
    if not args.run:
        result = plan(args.core_uid, args.worker_uid, args.gid)
    elif not sys.platform.startswith('linux'):
        result = dict(status='not_run', reason='Linux_required')
    elif os.geteuid() != 0:
        result = dict(status='not_run', reason='root_required_for_temporary_ID_isolation')
    elif sys.flags.optimize:
        result = dict(status='not_run', reason='validation_requires_assertions_enabled')
    elif args.core_uid <= 0 or args.worker_uid <= 0 or args.core_uid == args.worker_uid or args.gid < 0:
        result = dict(status='not_run', reason='distinct_existing_nonroot_IDs_required')
    else:
        try:
            pwd.getpwuid(args.core_uid)
            pwd.getpwuid(args.worker_uid)
            import grp
            grp.getgrgid(args.gid)
        except KeyError:
            result = dict(status='not_run', reason='account_or_group_missing_no_accounts_created')
        else:
            result = execute(args.repo.resolve(), args.core_uid, args.worker_uid, args.gid)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result['status'] == 'passed' or not args.run else 1


if __name__ == '__main__':
    raise SystemExit(main())
