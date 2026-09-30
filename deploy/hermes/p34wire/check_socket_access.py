#!/usr/bin/env python3
"""Read-only worker-socket checks. Run as the actual MCP runtime identity.

Optional connect sends zero protocol bytes; it does not prove Core scope binding.
os.access uses the effective ACL decisions but is not a complete ACL/group audit.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import stat


def metadata_checks(path):
    path = Path(os.path.abspath(path))
    failures, entries = [], []
    for candidate in [*reversed(path.parents), path]:
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            failures.append('socket_missing' if candidate == path else 'parent_missing')
            break
        entries.append({'path': str(candidate), 'uid': info.st_uid, 'gid': info.st_gid,
                        'mode': oct(stat.S_IMODE(info.st_mode))})
        if stat.S_ISLNK(info.st_mode):
            failures.append('symlink')
            break
        if candidate != path:
            if not stat.S_ISDIR(info.st_mode):
                failures.append('parent_not_directory')
                break
            if not os.access(candidate, os.X_OK):
                failures.append('parent_not_searchable')
            # /tmp and /run ancestors can have different owners, but a mutable
            # non-sticky shared directory may let peers replace the endpoint.
            if info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX:
                failures.append('parent_shared_writable')
        else:
            if not stat.S_ISSOCK(info.st_mode):
                failures.append('not_socket')
            if info.st_mode & 0o007:
                failures.append('socket_world_access')
            if not os.access(candidate, os.W_OK):
                failures.append('socket_not_writable')
    return failures, entries


def check_access(path, *, connect=False):
    failures, entries = metadata_checks(path)
    connected = False
    if connect and not failures:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                peer.settimeout(2)
                peer.connect(str(path))
            connected = True
        except PermissionError:
            failures.append('connect_permission_denied')
        except OSError as error:
            failures.append('connect_failed_errno_' + str(error.errno))
    return {'ok': not failures, 'uid': os.geteuid(), 'groups': os.getgroups(),
            'entries': entries, 'failures': failures, 'connected': connected,
            'acl_audited': False, 'core_scope_verified': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', required=True)
    parser.add_argument('--connect', action='store_true', help='connect only; no RPC sent')
    args = parser.parse_args(argv)
    result = check_access(Path(args.socket), connect=args.connect)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
