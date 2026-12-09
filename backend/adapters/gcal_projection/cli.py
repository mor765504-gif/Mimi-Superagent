"""`python -m adapters.gcal_projection`: one reconcile pass of the Google Calendar projection.

Default is a dry run: read the schedule from Core and the state file, print what would
be created, updated or deleted. Nothing is sent to Google.

  --apply          call Google and update the state file
  --adopt KEY ...  take ownership back of events marked as drift (the user said the
                   phone edit can be overwritten); combine with --apply
  --adopt-binding  one-time host onboarding of unbound v1 state; no Core/Calendar calls

Environment:
  ASSISTHUB_CORE_SOCKET          Core socket (get_schedule)
  ASSISTHUB_GCAL_CALENDAR_ID     the dedicated calendar (never the primary one by default)
  ASSISTHUB_GCAL_CREDENTIALS     authorized-user JSON (client_id, client_secret, refresh_token)
  ASSISTHUB_GCAL_STATE           mapping/etag/drift state file (no secrets)
  ASSISTHUB_GCAL_IDENTITY        private current host configuration, outside state/backup

The host (not a model or restored snapshot) provisions IDENTITY as a regular file
owned by root or the service uid, mode 0600 or 0640, outside the state directory:
  {"version": 1, "binding": {"host_ref": "installation-id", "account_ref": "subject-id",
    "calendar_id": "concrete-secondary-calendar-id"},
   "credentials_path": "/etc/assisthub-core/gcal-credentials.json",
   "credentials_sha256": "<sha256 of canonical credential JSON>"}
Canonical JSON is json.dumps(credentials, sort_keys=True, separators=(',', ':')).
The account assertion must describe the credentials actually selected; the digest
only verifies that selection, never infers an account. Host credential replacement
requires the host to update this metadata. No new Google grant or identity API is used.
This current host configuration must be provisioned independently of recovery
snapshots; a different installation must receive its own host_ref from the host.

First use creates v2 state from current host context. An existing v1 file requires
`python -m adapters.gcal_projection --adopt-binding` with the same environment.
It durably preserves original bytes at STATE.pre-binding-v1 before adding binding
and version; events, drift, pending and unknown are untouched. Then run --apply.
Neither --adopt-binding nor --adopt can rebind a mismatched v2 file.

Every apply loads the sidecar behind a GET-only recovery barrier. Old unknown
effects remain quarantined, including with --adopt; incomplete GET coverage
blocks the entire write phase. The recovery observation lives in the same file.

Exit: 0 ok (drift/unknown quarantine is reported), 1 a write was rejected,
2 configuration, Core, incompatible sidecar or incomplete recovery coverage.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from . import projection
from .google import CalendarClient, GoogleRejected, GoogleUnknown


def credential_fingerprint(client):
    """Private host selection check; never use this digest as account identity."""
    credentials = getattr(client, '_creds', None)
    if not isinstance(credentials, dict):
        raise projection.BindingError('unavailable')
    return hashlib.sha256(json.dumps(credentials, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def read_host_identity(path, client, *, credentials_path, state_path):
    """Executable trusted-host port; never loads metadata out of recovery state."""
    if not path:
        raise projection.BindingError('unavailable')
    source = Path(path).absolute()
    if source.is_symlink():
        raise projection.BindingError('unavailable')
    resolved = source.resolve()
    state_dir = Path(state_path).resolve().parent
    if resolved.is_relative_to(state_dir) or resolved == Path(credentials_path).resolve():
        raise projection.BindingError('unavailable')
    # Pin the resolved parent so the opened file has a known directory identity.
    # Recheck both path and inode before reading any identity assertion.
    try:
        parent = os.open(resolved.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open(resolved.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, 'r', encoding='utf-8') as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid())
                        or stat.S_IMODE(info.st_mode) not in (0o400, 0o440, 0o600, 0o640)):
                    raise projection.BindingError('unavailable')
                named = os.stat(resolved, follow_symlinks=False)
                if (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino):
                    raise projection.BindingError('unavailable')
                parent_info = os.fstat(parent)
                parent_id = (parent_info.st_dev, parent_info.st_ino)
                for directory, follow in ((source.parent, True), (resolved.parent, False)):
                    current = os.stat(directory, follow_symlinks=follow)
                    if parent_id != (current.st_dev, current.st_ino):
                        raise projection.BindingError('unavailable')
                # Check actual ancestors as well as the resolved lexical location.
                try:
                    state_info = os.stat(state_dir)
                    state_id = (state_info.st_dev, state_info.st_ino)
                except FileNotFoundError:
                    state_id = None  # First use may create this directory after identity validation.
                ancestor = os.dup(parent)
                try:
                    while True:
                        current = os.fstat(ancestor)
                        current_id = (current.st_dev, current.st_ino)
                        if current_id == state_id:
                            raise projection.BindingError('unavailable')
                        above = os.open('..', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=ancestor)
                        os.close(ancestor)
                        ancestor = above
                        current = os.fstat(ancestor)
                        if (current.st_dev, current.st_ino) == current_id:
                            break
                finally:
                    os.close(ancestor)
                metadata = json.load(stream)
        finally:
            os.close(parent)
    except OSError:
        raise projection.BindingError('unavailable') from None
    if (not isinstance(metadata, dict) or type(metadata.get('version')) is not int or metadata['version'] != 1
            or not isinstance(metadata.get('credentials_path'), str)
            or Path(metadata['credentials_path']).resolve() != Path(credentials_path).resolve()
            or metadata.get('credentials_sha256') != credential_fingerprint(client)):
        raise projection.BindingError('unavailable')
    return metadata.get('binding')


def preserve_legacy(path, raw):
    """Durable, exclusive original-byte backup. Never replace an older backup."""
    backup = Path(str(path) + '.pre-binding-v1')
    fd, tmp = tempfile.mkstemp(prefix=backup.name + '.', suffix='.tmp', dir=backup.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(tmp, backup)
        except FileExistsError:
            fd = os.open(backup, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode) or stream.read() != raw:
                    raise OSError('legacy backup already exists with different contents') from None
                os.fsync(stream.fileno())
    finally:
        Path(tmp).unlink(missing_ok=True)
    directory = os.open(backup.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def save_state(path, state):
    """Atomic, durable checkpoint while the caller holds the sidecar lock."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(state, stream, ensure_ascii=False, indent=1, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def locked_state(path, *, binding, adopt_binding=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            try:
                raw = path.read_bytes()
                state = json.loads(raw)
            except FileNotFoundError:
                state = projection.new_state(binding)
            except (ValueError, UnicodeError):
                raise projection.IncompatibleState('unreadable sidecar') from None
            projection.validate_state(state)
            if state.get('version', 1) == 1 and adopt_binding:
                preserve_legacy(path, raw)
                state.update(version=2, binding=dict(binding))
            projection.require_binding(state, binding)
            yield state
            save_state(path, state)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def fetch_wanted(core):
    response = core.tool("get_schedule", {"days": projection.WINDOW_DAYS})
    if response["status"] != "ok":
        raise CoreError('incomplete_schedule', "get_schedule incomplete: %s" % response['status'])
    return projection.desired_events(response["data"] or {})


def main(argv=None, env=None, core=None, client=None, now=None, *, identity_provider=None, binding_ref=None):
    # Only trusted host assembly supplies binding_ref; Core rechecks it per call.
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="python -m adapters.gcal_projection", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--adopt", nargs="*", default=[])
    parser.add_argument("--adopt-binding", action="store_true")
    args = parser.parse_args(argv)
    if args.adopt_binding and (args.apply or args.adopt):
        parser.error('--adopt-binding is a separate host operation; do not combine with --apply/--adopt')
    now = now or datetime.now(timezone.utc)

    state_path = env.get("ASSISTHUB_GCAL_STATE")
    if not args.adopt_binding:
        if core is None:
            if not env.get("ASSISTHUB_CORE_SOCKET"):
                print("ASSISTHUB_CORE_SOCKET is not set", file=sys.stderr)
                return 2
            core = CoreClient(env["ASSISTHUB_CORE_SOCKET"], binding_ref=binding_ref)
        try:
            wanted = fetch_wanted(core)
        except (CoreUnavailable, CoreError) as exc:
            print("core: %s" % exc, file=sys.stderr)
            return 2

    missing = [k for k in ("ASSISTHUB_GCAL_CALENDAR_ID", "ASSISTHUB_GCAL_CREDENTIALS", "ASSISTHUB_GCAL_STATE")
               if not env.get(k)]
    if missing:
        print("missing settings: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    if client is None:
        try:
            credentials = json.loads(Path(env["ASSISTHUB_GCAL_CREDENTIALS"]).read_text(encoding="utf-8"))
            client = CalendarClient(credentials, env["ASSISTHUB_GCAL_CALENDAR_ID"])
        except (OSError, ValueError) as exc:
            print("credentials: %s" % type(exc).__name__, file=sys.stderr)  # never print the file
            return 2
    try:
        if getattr(client, 'calendar_id', None) != env['ASSISTHUB_GCAL_CALENDAR_ID']:
            raise projection.BindingError('mismatch')
        if identity_provider is None:
            identity_provider = lambda selected: read_host_identity(
                env.get('ASSISTHUB_GCAL_IDENTITY'), selected,
                credentials_path=env['ASSISTHUB_GCAL_CREDENTIALS'], state_path=state_path)
        try:
            binding = projection.current_identity(client, identity_provider)
        except projection.BindingError:
            raise
        except (OSError, ValueError):
            raise projection.BindingError('unavailable') from None
        if not args.apply and not args.adopt_binding:
            try:
                state = json.loads(Path(state_path).read_bytes())
            except FileNotFoundError:
                state = projection.new_state(binding)
            except (ValueError, UnicodeError):
                raise projection.IncompatibleState('unreadable sidecar') from None
            projection.validate_state(state)
            projection.require_binding(state, binding)
            ops = projection.plan_ops(state, wanted, now)
            print(json.dumps({'dry_run': True, 'desired': len(wanted),
                              'ops': [{'op': op, 'key': key, 'summary': wanted.get(key, {}).get('summary')}
                                      for op, key in ops]}, ensure_ascii=False, indent=1))
            return 0
        with locked_state(state_path, binding=binding, adopt_binding=args.adopt_binding) as state:
            if args.adopt_binding:
                summary = {'binding': {'status': 'bound'}, 'calendar_writes': 0}
            else:
                summary = projection.reconcile(
                    state, wanted, client, now, recovery=True, adopt=args.adopt,
                    identity_provider=lambda selected: binding,
                    persist=lambda current: save_state(state_path, current))
    except projection.BindingError as exc:
        action = ('configure ASSISTHUB_GCAL_IDENTITY with current private host/credential metadata; '
                  'for unbound v1 state run --adopt-binding separately, then --apply; '
                  'a v2 mismatch requires the matching host/account/target, never rebinding')
        print(json.dumps({'binding': {'status': exc.status, 'action': action}}))
        return 2
    except projection.IncompatibleState:
        print(json.dumps({'recovery': {'status': 'incompatible', 'coverage': {'complete': False}}}))
        return 2
    except (GoogleUnknown, GoogleRejected) as exc:  # token refresh failed before any op
        print("google: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    if args.adopt_binding:
        return 0
    if not summary['recovery']['coverage']['complete']:
        return 2
    return 1 if summary["rejected"] else 0
