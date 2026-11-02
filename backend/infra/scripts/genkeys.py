#!/usr/bin/env python3
"""Initialize explicitly selected users; existing credentials are never replaced."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from infra_io import locked, staged_file, sync_directory
from infra_validation import credentials, require, subscription_users, token


def generate(*args):
    # Only public command arguments enter argv. Secret results remain in memory.
    result = subprocess.run(['sing-box', 'generate', *args], capture_output=True, text=True, timeout=30)
    require(result.returncode == 0 and bool(result.stdout.strip()), 'key generation failed')
    return result.stdout.strip()


def initialize(output, user_specs):
    output = Path(output).absolute()
    with locked(str(output) + '.lock'):
        require(not os.path.lexists(output), 'credentials already exist; refusing overwrite')
        users = []
        for spec in user_specs:
            name, sep, address = spec.partition('=')
            require(bool(sep), 'user must be NAME=IPv6')
            users.append({'name': name, 'v6': address, 'sub_tag': 'pending-' + str(len(users))})
        # Validate user identities before invoking the generator.
        subscription_users({'users': users})
        pair = generate('reality-keypair')
        private, public = None, None
        for line in pair.splitlines():
            label, sep, value = line.partition(':')
            if label.strip() in ('PrivateKey', 'Private key') and sep:
                private = value.strip()
            elif label.strip() in ('PublicKey', 'Public key') and sep:
                public = value.strip()
        require(token(private) and token(public), 'could not parse REALITY keypair')
        cred = {'reality': {'private_key': private, 'public_key': public,
                           'short_id': generate('rand', '--hex', '8'),
                           'server_name': 'www.microsoft.com'}, 'users': users}
        for user in users:
            user.update(uuid=generate('uuid'), hy2_password=generate('rand', '--base64', '24'),
                        ss2022_key=generate('rand', '--base64', '32'),
                        sub_tag=generate('rand', '--hex', '20'))
        credentials(cred)
        with staged_file(output, json.dumps(cred, indent=2) + '\n') as candidate:
            with candidate.open() as source:
                credentials(json.load(source))
            # Atomic no-clobber publication also defeats a non-cooperating
            # writer creating the destination after our initial existence check.
            os.link(candidate, output)
        try:
            sync_directory(output.parent)
        except OSError:
            print('WARNING: credentials created; directory durability sync failed', file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='/root/.runcaihub-cred.json')
    parser.add_argument('--user', action='append', required=True, metavar='NAME=IPv6')
    args = parser.parse_args()
    try:
        initialize(args.output, args.user)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print('ERROR: credentials not created; existing files are never overwritten; check users and generator locally', file=sys.stderr)
        return 1
    print('OK: credentials created with mode 0600; no secret values logged')
    return 0


if __name__ == '__main__':
    sys.exit(main())
