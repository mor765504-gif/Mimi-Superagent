#!/usr/bin/env python3
"""Validate required sections, group references and rule targets without secrets."""
import argparse
import json
from pathlib import Path
import sys
from infra_validation import subscription_users, validate_conf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', default='/root/.runcaihub-cred.json')
    parser.add_argument('--directory', default='/srv/runcaihub-subscriptions')
    parser.add_argument('files', nargs='*', help='validate explicit staged files instead')
    args = parser.parse_args()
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
