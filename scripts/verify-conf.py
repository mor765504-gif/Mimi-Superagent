#!/usr/bin/env python3
"""Validate required sections, group references and rule targets without secrets."""
import argparse
import json
from pathlib import Path
import sys
from infra_validation import subscription_users, credentials, validate_conf, validate_output, EXTENSIONS


def verify_all(args):
    try:
        if args.files:
            raise ValueError('explicit files incompatible with all formats')
        cred = json.loads(Path(args.credentials).read_text())
        cfg = json.loads(Path(args.config).read_text())
        users = credentials(cred)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
        print('inputs/all-formats FAIL')
        return 1
    failed = False
    for user in users:
        for ext in EXTENSIONS:
            try:
                text = (Path(args.directory) / (user['sub_tag'] + '.' + ext)).read_text()
                validate_output(ext, text, cred=cred, cfg=cfg, user=user)
                status = 'PASS'
            except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
                status = 'FAIL'
                failed = True
            print(user['name'] + '/' + ext + ' ' + status)
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', default='/root/.runcaihub-cred.json')
    parser.add_argument('--all-formats', action='store_true', help='validate every user and format against private inputs')
    parser.add_argument('--config', default='/etc/sing-box/config.json')
    parser.add_argument('--directory', default='/srv/runcaihub-subscriptions')
    parser.add_argument('files', nargs='*', help='validate explicit staged files instead')
    args = parser.parse_args()
    if args.all_formats:
        return verify_all(args)
    try:
        files = list(map(Path, args.files))
        if not files:
            with open(args.credentials) as source:
                users = subscription_users(json.load(source))
            files = [Path(args.directory) / (u['sub_tag'] + '.' + ext)
                     for u in users for ext in ('conf', 'conf-safe')]
        for path in files:
            validate_conf(path.read_text())
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print('ERROR: config validation failed (missing file, section or invalid reference); no credential values logged', file=sys.stderr)
        return 1
    print('OK: validated {} configuration files'.format(len(files)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
