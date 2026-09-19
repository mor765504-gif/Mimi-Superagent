#!/usr/bin/env python3
"""Refresh credentials in an existing supported config; preserve all policy.

This is deliberately NOT a bootstrap/reconstruction or protocol migration tool.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
from infra_io import locked, staged_file, sync_directory
from infra_validation import credentials, require


def update_config(current, cred):
    users = credentials(cred)
    result = copy.deepcopy(current)
    for tag, kind in (('hy2-in', 'hysteria2'), ('reality-in', 'vless')):
        matches = [i for i in result['inbounds'] if i.get('tag') == tag]
        require(len(matches) == 1 and matches[0].get('type') == kind,
                'unsupported existing inbound; migration requires separate review')
        inbound = matches[0]
        if kind == 'hysteria2':
            inbound['users'] = [{'name': u['name'], 'password': u['hy2_password']} for u in users]
        else:
            reality = inbound['tls']['reality']
            require(inbound['tls']['server_name'] == cred['reality']['server_name']
                    and reality['handshake']['server'] == cred['reality']['server_name'],
                    'server name change requires separate review')
            inbound['users'] = [{'name': u['name'], 'uuid': u['uuid'], 'flow': 'xtls-rprx-vision'} for u in users]
            reality['private_key'] = cred['reality']['private_key']
            reality['short_id'] = [cred['reality']['short_id']]
    return result


def publish(cred_path, config_path):
    config_path = Path(config_path).absolute()
    with locked(str(cred_path) + '.lock'):
        with open(cred_path) as source:
            cred = json.load(source)
        with open(config_path) as source:
            current = json.load(source)
        result = update_config(current, cred)
        info = config_path.stat()
        with staged_file(config_path, json.dumps(result, indent=2) + '\n',
                         owner=(info.st_uid, info.st_gid)) as candidate:
            checked = subprocess.run(['sing-box', 'check', '-c', str(candidate)],
                                     cwd=config_path.parent, capture_output=True, timeout=60)
            require(checked.returncode == 0, 'sing-box check failed; original retained')
            os.replace(candidate, config_path)
        try:
            sync_directory(config_path.parent)
        except OSError:
            print('WARNING: config published; directory durability sync failed', file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', default='/root/.runcaihub-cred.json')
    parser.add_argument('--config', default='/etc/sing-box/config.json')
    args = parser.parse_args()
    try:
        publish(args.credentials, args.config)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print('ERROR: config not published; check credentials, supported inbounds and sing-box validation locally', file=sys.stderr)
        return 1
    print('OK: validated config atomically published; service was not restarted')
    return 0


if __name__ == '__main__':
    sys.exit(main())
