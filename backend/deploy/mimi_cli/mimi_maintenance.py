"""Explicit private Mimi maintenance. No command transmits data."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import socket
import stat
import shutil
import uuid
import subprocess
import sys
import tarfile
import tempfile
import time


def home_dir(path):
    home = Path(path).expanduser().resolve(strict=True)
    st = home.stat()
    if not home.is_dir() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError('home_must_be_private_and_owned')
    return home


def stamp(pid):
    p = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'lstart='], capture_output=True, text=True)
    if p.returncode != 0: return ''
    state = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'stat='], capture_output=True, text=True)
    return '' if state.returncode != 0 or state.stdout.strip().startswith('Z') else p.stdout.strip()


def identity(home):
    path = home/'host-identity.json'
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError('invalid_identity_permissions')
        item = json.loads(path.read_text())
        pid = item['pid']; started = item['started']
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1 or not isinstance(started, str) or not started:
            raise ValueError('invalid_identity')
        return pid if stamp(pid) == started else None
    except FileNotFoundError:
        return None


def listeners(port=18260):
    p = subprocess.run(['/usr/sbin/lsof','-nP',f'-iTCP:{port}','-sTCP:LISTEN','-t'],capture_output=True,text=True)
    if p.returncode not in (0, 1) or (p.returncode == 1 and p.stderr.strip()):
        raise ValueError('listener_check_failed')
    return {int(s) for s in p.stdout.split()}


def diagnose(home):
    pid = identity(home); owners = listeners()
    return {'home': str(home), 'state_present': (home/'state').is_dir(),
            'config_present': (home/'config.json').is_file(), 'owned_process_running': pid is not None,
            'owned_listener_verified': pid is not None and owners == {pid},
            'port_occupied': bool(owners), 'log': str(home/'logs'/'host.log')}


def stop(home):
    pid = identity(home)
    if pid is None:
        if listeners(): raise ValueError('port_in_use_by_unverified_process')
        return {'stopped': True, 'already_stopped': True}
    if listeners() != {pid} or identity(home) != pid:
        raise ValueError('owned_listener_not_verified')
    os.kill(pid, signal.SIGTERM)
    for _ in range(200):
        if identity(home) != pid:
            if pid in listeners(): raise ValueError('listener_still_active')
            return {'stopped': True, 'already_stopped': False}
        time.sleep(.1)
    raise ValueError('stop_timeout_check_logs')


def _assert_offline(home):
    if identity(home) is not None: raise ValueError('stop_mimi_before_backup')
    # Refuse an unverified listener as it may be this home's host.
    if listeners(): raise ValueError('local_port_in_use_cannot_verify_offline')
    state = home/'state'
    if not state.is_dir() or state.is_symlink(): raise ValueError('state_missing')
    info = state.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077: raise ValueError('state_must_be_private_and_owned')
    p = subprocess.run(['/usr/sbin/lsof','-nP','+D',str(state)], capture_output=True, text=True)
    if p.returncode == 0 and p.stdout.strip(): raise ValueError('state_open_by_process')
    if p.returncode not in (0,1) or p.stderr.strip(): raise ValueError('state_open_check_failed')


def backup(home, destination):
    """Archive a stopped home; no external workspace or interpreter included."""
    destination = Path(destination).expanduser().absolute()
    if destination.exists() or destination.is_symlink(): raise ValueError('archive_already_exists')
    if home == destination or home in destination.parents: raise ValueError('archive_must_be_outside_home')
    parent = destination.parent.resolve(strict=True)
    if parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o077:
        raise ValueError('archive_directory_must_be_private_and_owned')
    lock = os.open(str(home/'.host-launch.lock'), os.O_CREAT|os.O_RDWR|getattr(os,'O_NOFOLLOW',0),0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _assert_offline(home)
        config = home/'config.json'
        cs = config.lstat()
        if not stat.S_ISREG(cs.st_mode) or cs.st_uid != os.getuid() or cs.st_mode & 0o077: raise ValueError('private_config_required')
        cfg = json.loads(config.read_text())
        key = cfg.get('provider_key_file')
        if key:
            kp = Path(key).resolve(strict=True)
            if home/'state' not in kp.parents: raise ValueError('provider_key_outside_state_not_backed_up')
        entries = [config, home/'state']
        for directory, dirs, files in os.walk(home/'state', followlinks=False):
            for name in dirs + files:
                p = Path(directory)/name; st = p.lstat()
                if stat.S_ISLNK(st.st_mode): raise ValueError('state_contains_symlink')
                if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)): raise ValueError('state_contains_special_file')
                entries.append(p)
        manifest = {'version': 1, 'original_home': str(home), 'files': {}}
        for p in entries:
            if p.is_file():
                h = hashlib.sha256()
                with p.open('rb') as stream:
                    for data in iter(lambda: stream.read(1024*1024), b''): h.update(data)
                manifest['files'][str(p.relative_to(home))] = {'size': p.stat().st_size, 'sha256': h.hexdigest()}
        fd = os.open(str(destination), os.O_CREAT|os.O_EXCL|os.O_WRONLY|getattr(os,'O_NOFOLLOW',0),0o600)
        try:
            with os.fdopen(fd,'wb') as stream, tarfile.open(fileobj=stream,mode='w:gz') as archive:
                import io
                raw = json.dumps(manifest,sort_keys=True).encode()
                meta = tarfile.TarInfo('manifest.json'); meta.size = len(raw); meta.mode = 0o600
                archive.addfile(meta, io.BytesIO(raw))
                for p in entries: archive.add(p,arcname=str(p.relative_to(home)),recursive=False)
            with tarfile.open(destination, 'r:gz') as check:
                seen = {}
                for member in check:
                    if member.name == 'manifest.json' or member.isdir(): continue
                    if not member.isfile() or member.name not in manifest['files']: raise ValueError('archive_verification_failed')
                    digest = hashlib.sha256(); size = 0
                    with check.extractfile(member) as stream:
                        for chunk in iter(lambda: stream.read(1024*1024), b''):
                            digest.update(chunk); size += len(chunk)
                    seen[member.name] = {'size': size, 'sha256': digest.hexdigest()}
                if seen != manifest['files']: raise ValueError('archive_verification_failed')
            _assert_offline(home)
        except BaseException:
            destination.unlink(missing_ok=True); raise
        return {'archive': str(destination), 'files': len(manifest['files']), 'external_workspace_included': False}
    finally:
        os.close(lock)


def portable_preflight(home, archive_path, workspace=None):
    """Verify archive member paths and hashes and report prerequisites, without writing."""
    archive_path = Path(archive_path).expanduser().resolve(strict=True)
    info = archive_path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('private_archive_required')
    if workspace is not None:
        mapped = Path(workspace).expanduser()
        if not mapped.is_absolute() or not mapped.is_dir(): raise ValueError('mapped_workspace_must_be_existing_absolute_directory')
        mapped = mapped.resolve(strict=True)
    else:
        mapped = None
    with tarfile.open(archive_path, 'r:gz') as tar:
        members = tar.getmembers(); names = [m.name for m in members]
        if len(names) != len(set(names)) or 'manifest.json' not in names: raise ValueError('invalid_archive_entries')
        meta = tar.getmember('manifest.json')
        if not meta.isfile() or meta.size > 8*1024*1024: raise ValueError('invalid_manifest')
        manifest = json.load(tar.extractfile(meta))
        if not isinstance(manifest, dict) or manifest.get('version') != 1: raise ValueError('invalid_manifest')
        old_value = manifest.get('original_home')
        if not isinstance(old_value, str) or not Path(old_value).is_absolute() or '..' in Path(old_value).parts: raise ValueError('invalid_archive_home')
        old = Path(os.path.realpath(old_value)); expected = manifest.get('files')
        if not isinstance(expected, dict) or 'config.json' not in expected: raise ValueError('invalid_manifest')
        seen = {}; config_bytes = None
        for member in members:
            if member.name == 'manifest.json': continue
            parts = Path(member.name).parts
            if not parts or Path(member.name).is_absolute() or any(x in ('.','..') for x in parts) or parts[0] not in ('state','config.json') or (parts[0] == 'config.json' and len(parts) != 1): raise ValueError('invalid_archive_path')
            if not (member.isfile() or member.isdir()): raise ValueError('archive_special_file')
            if member.isdir(): continue
            if member.name not in expected or member.size > 20*1024**3: raise ValueError('archive_file_not_manifested')
            if member.name == 'config.json' and member.size > 1024*1024: raise ValueError('archive_config_too_large')
            digest = hashlib.sha256(); size = 0; chunks = []
            with tar.extractfile(member) as stream:
                for chunk in iter(lambda: stream.read(1024*1024),b''):
                    digest.update(chunk); size += len(chunk)
                    if member.name == 'config.json': chunks.append(chunk)
            actual = {'size':size,'sha256':digest.hexdigest()}
            if expected[member.name] != actual: raise ValueError('archive_hash_mismatch')
            seen[member.name] = actual
            if member.name == 'config.json': config_bytes = b''.join(chunks)
        if set(seen) != set(expected) or 'state' not in names: raise ValueError('archive_files_missing')
        required = ['state/mimi-setup.json', 'state/authority/local-password', 'state/authority/issuer.key', 'state/authority/native-bearer', 'state/kernel/run_agent.py', 'state/native-tools/native-prepared.json']
        if any(name not in seen for name in required): raise ValueError('archive_mimi_components_missing')
        config = json.loads(config_bytes)
        if not isinstance(config, dict) or config.get('version') != 1: raise ValueError('archive_config_invalid')
        key = config.get('provider_key_file')
        if key:
            if not isinstance(key,str) or not Path(key).is_absolute(): raise ValueError('archive_key_invalid')
            try: key_relative = Path(os.path.realpath(key)).relative_to(old)
            except ValueError: raise ValueError('archive_key_outside_home')
            if not key_relative.parts or key_relative.parts[0] != 'state' or str(key_relative) not in seen: raise ValueError('archive_key_missing')
        old_workspace = config.get('workspace')
        if not isinstance(old_workspace,str) or not Path(old_workspace).is_absolute(): raise ValueError('archive_workspace_invalid')
        try:
            rel = Path(os.path.realpath(old_workspace)).relative_to(old/'state')
            internal = True
        except ValueError:
            internal = False; rel = None
        if mapped is None and not internal:
            return {'state':'needs_input','reason':'workspace_mapping_required', 'target_home':str(home), 'files_verified':len(seen)}
        if mapped is None and str(Path('state')/rel) not in names: raise ValueError('archive_workspace_directory_missing')
        target_workspace = mapped if mapped is not None else home/'state'/rel
        controls = {'state/core.db.memory-control.json', 'state/core.db.memory-authority.json'}
        if 'state/core.db' in seen and not controls.issubset(seen): raise ValueError('archive_core_continuity_missing')
        return {'state':'blocked', 'reason':'core_authority_relocation_hook_required',
                'target_home':str(home), 'target_has_existing_data':(home/'state').exists() or (home/'config.json').exists(), 'workspace':str(target_workspace), 'files_verified':len(seen), 'source_currentness':'not_compared',
                'next':'A trusted Core host must reconcile and transfer current authority before activation.'}


def restore(home, archive_path, replace=False):
    """Restore only to the archive's original home; retain replaced data."""
    archive_path = Path(archive_path).expanduser().resolve(strict=True)
    st = archive_path.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError('private_archive_required')
    lock = os.open(str(home/'.host-launch.lock'), os.O_CREAT|os.O_RDWR|getattr(os,'O_NOFOLLOW',0),0o600)
    stage = None
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (home/'state').is_symlink() or (home/'config.json').is_symlink(): raise ValueError('destination_symlink_refused')
        if (home/'state').exists(): _assert_offline(home)
        elif identity(home) is not None or listeners(): raise ValueError('stop_mimi_before_restore')
        if ((home/'state').exists() or (home/'config.json').exists()) and not replace:
            raise ValueError('destination_exists_use_explicit_replace')
        stage = Path(tempfile.mkdtemp(prefix='.mimi-restore-', dir=home)); stage.chmod(0o700)
        with tarfile.open(archive_path, 'r:gz') as tar:
            members = tar.getmembers(); names = [m.name for m in members]
            if len(names) != len(set(names)) or 'manifest.json' not in names: raise ValueError('invalid_archive_entries')
            manifest_member = tar.getmember('manifest.json')
            if not manifest_member.isfile() or manifest_member.size > 8*1024*1024: raise ValueError('invalid_manifest')
            manifest = json.load(tar.extractfile(manifest_member))
            if not isinstance(manifest, dict): raise ValueError('invalid_manifest')
            if manifest.get('version') != 1 or manifest.get('original_home') != str(home):
                raise ValueError('archive_home_mismatch_relocation_unsupported')
            expected = manifest.get('files')
            if not isinstance(expected, dict) or 'config.json' not in expected: raise ValueError('invalid_manifest')
            seen = set()
            directory_modes = []
            for member in members:
                if member.name == 'manifest.json': continue
                parts = Path(member.name).parts
                if not parts or Path(member.name).is_absolute() or any(x in ('.', '..') for x in parts) or parts[0] not in ('state','config.json') or (parts[0] == 'config.json' and len(parts) != 1): raise ValueError('invalid_archive_path')
                if not (member.isfile() or member.isdir()): raise ValueError('archive_special_file')
                target = stage.joinpath(*parts)
                if member.isdir():
                    # Keep only our private staging directories writable until
                    # all descendants and integrity checks are complete.
                    target.mkdir(parents=True,exist_ok=True,mode=0o700)
                    directory_modes.append((target, member.mode & 0o700))
                    continue
                if member.name not in expected or member.size > 20*1024**3: raise ValueError('archive_file_not_manifested')
                target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                digest=hashlib.sha256(); size=0
                with tar.extractfile(member) as source, target.open('xb') as dest:
                    for chunk in iter(lambda: source.read(1024*1024), b''):
                        size+=len(chunk); digest.update(chunk); dest.write(chunk)
                target.chmod(member.mode & 0o700)
                if expected[member.name] != {'size':size,'sha256':digest.hexdigest()}: raise ValueError('archive_hash_mismatch')
                seen.add(member.name)
            if seen != set(expected) or not (stage/'state').is_dir() or 'state' not in names: raise ValueError('archive_files_missing')
            if (stage/'state').stat().st_mode & 0o077: raise ValueError('archive_state_not_private')
            required = ['state/mimi-setup.json', 'state/authority/local-password', 'state/authority/issuer.key', 'state/authority/native-bearer', 'state/kernel/run_agent.py', 'state/native-tools/native-prepared.json']
            if any(name not in seen for name in required): raise ValueError('archive_mimi_components_missing')
            config = json.loads((stage/'config.json').read_text())
            if not isinstance(config, dict) or config.get('version') != 1: raise ValueError('archive_config_invalid')
            key = config.get('provider_key_file')
            if key:
                try: relative = Path(key).relative_to(home)
                except (TypeError, ValueError): raise ValueError('archive_key_outside_home')
                if str(relative) not in seen or not relative.parts or relative.parts[0] != 'state': raise ValueError('archive_key_missing')
            for db in [stage/'state/core.db', *list((stage/'state/hermes-home').glob('*.db'))]:
                if not db.exists(): continue
                try:
                    conn = sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True)
                    try: ok = conn.execute('PRAGMA integrity_check').fetchone()
                    finally: conn.close()
                    if ok != ('ok',): raise ValueError('archive_database_corrupt')
                except sqlite3.DatabaseError as error: raise ValueError('archive_database_corrupt') from error
        if (home/'state').exists(): _assert_offline(home)
        elif identity(home) is not None or listeners(): raise ValueError('stop_mimi_before_restore')
        # Apply the archived private modes only after successful extraction and
        # validation, children before parents so read-only parents do not block.
        for directory, mode in sorted(directory_modes, key=lambda item: len(item[0].parts), reverse=True):
            directory.chmod(mode)
        suffix=uuid.uuid4().hex
        old_state=home/('state.pre-restore-'+suffix); old_config=home/('config.pre-restore-'+suffix+'.json')
        moved_state=moved_config=published_state=published_config=False
        try:
            if (home/'state').exists(): os.rename(home/'state',old_state); moved_state=True
            if (home/'config.json').exists(): os.rename(home/'config.json',old_config); moved_config=True
            os.rename(stage/'state',home/'state'); published_state=True
            os.rename(stage/'config.json',home/'config.json'); published_config=True
        except BaseException:
            if published_config: os.rename(home/'config.json',stage/'config.json')
            if published_state: os.rename(home/'state',stage/'state')
            if moved_config: os.rename(old_config,home/'config.json')
            if moved_state: os.rename(old_state,home/'state')
            raise
        return {'restored':True,'previous_state':str(old_state) if moved_state else None,
                'previous_config':str(old_config) if moved_config else None}
    finally:
        try:
            if stage is not None:
                # Only our private staging directories are adjusted. Cleanup
                # remains best effort and never masks the restore outcome.
                for directory, dirs, _ in os.walk(stage, topdown=True, followlinks=False):
                    try: os.chmod(directory, 0o700, follow_symlinks=False)
                    except OSError: pass
                    for name in dirs:
                        child = Path(directory) / name
                        if not child.is_symlink():
                            try: os.chmod(child, 0o700, follow_symlinks=False)
                            except OSError: pass
                shutil.rmtree(stage,ignore_errors=True)
        finally:
            os.close(lock)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home',required=True)
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('diagnose'); sub.add_parser('stop')
    b=sub.add_parser('backup'); b.add_argument('--output',required=True)
    r=sub.add_parser('restore'); r.add_argument('--archive',required=True); r.add_argument('--replace',action='store_true')
    p=sub.add_parser('portable-preflight'); p.add_argument('--archive',required=True); p.add_argument('--workspace')
    args=parser.parse_args()
    try:
        home=home_dir(args.home)
        result=diagnose(home) if args.command=='diagnose' else stop(home) if args.command=='stop' else backup(home,args.output) if args.command=='backup' else portable_preflight(home,args.archive,args.workspace) if args.command=='portable-preflight' else restore(home,args.archive,args.replace)
        print(json.dumps(result)); return 2 if result.get('state') in ('blocked', 'needs_input') else 0
    except (ValueError, OSError, KeyError, TypeError, EOFError, UnicodeDecodeError, sqlite3.Error, tarfile.TarError) as error:
        print('Mimi maintenance: '+str(error),file=sys.stderr); return 1

if __name__ == '__main__': sys.exit(main())
