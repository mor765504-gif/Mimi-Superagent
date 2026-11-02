#!/usr/bin/env python3
"""Refresh credentials in an existing supported config; preserve all policy.

This is deliberately NOT a bootstrap/reconstruction or protocol migration tool.
"""
import argparse
import copy
import json
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from identity_model import expand_identities
from infra_io import locked, staged_file, sync_directory
from infra_validation import credentials, hy2_obfs_password, require


def update_config(current, cred):
    users = credentials(cred)
    if any('roles' in user for user in users):
        return _update_roles(current, cred, expand_identities(users))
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


def _merge_users(inbound, identities):
    """Retain exact existing entries; append only explicitly provisioned identities."""
    key = 'password' if inbound['type'] == 'hysteria2' else 'uuid'
    source_key = 'hy2_password' if key == 'password' else 'uuid'
    managed = {identity['name']: identity for identity in identities}
    existing = inbound.get('users')
    require(isinstance(existing, list), 'unsupported existing authentication structure')
    seen = set()
    for entry in existing:
        require(isinstance(entry, dict) and isinstance(entry.get('name'), str),
                'unsupported existing authentication structure')
        name = entry['name']
        require(name in managed and name not in seen, 'unknown or duplicate existing authentication identity')
        require(entry.get(key) == managed[name][source_key], 'existing authentication credential differs')
        seen.add(name)
    require(all(identity['name'] in seen for identity in identities if identity['purpose'] == 'hk'),
            'missing existing HK identity; migration requires separate review')
    for identity in identities:
        if identity['name'] in seen:
            continue
        entry = {'name': identity['name'], key: identity[source_key]}
        if key == 'uuid':
            entry['flow'] = 'xtls-rprx-vision'
        existing.append(entry)


def _ai_routes(config, cred, identities, legacy_inbound=True):
    transport = cred.get('transport')
    require(isinstance(transport, dict) and isinstance(transport.get('ai_outbound'), str)
            and bool(transport['ai_outbound']), 'missing AI outbound selection')
    target = transport['ai_outbound']
    outbounds = config.get('outbounds')
    require(isinstance(outbounds, list) and all(isinstance(o, dict) for o in outbounds),
            'unsupported outbound structure')
    tags = [o.get('tag') for o in outbounds]
    require(all(isinstance(tag, str) and tag for tag in tags) and len(set(tags)) == len(tags),
            'missing or duplicate outbound tag')
    matches = [o for o in outbounds if o['tag'] == target]
    require(len(matches) == 1 and matches[0].get('type') == 'http',
            'AI outbound must be an existing HTTP CONNECT outbound')
    upstream = matches[0]
    require(isinstance(upstream.get('server'), str) and bool(upstream['server'])
            and type(upstream.get('server_port')) is int and 0 < upstream['server_port'] <= 65535,
            'incomplete HTTP CONNECT outbound')
    route = config.get('route')
    require(isinstance(route, dict) and isinstance(route.get('rules'), list),
            'unsupported route structure')
    rules = route['rules']
    require(all(isinstance(rule, dict) for rule in rules), 'unsupported route rule')
    base = {'inbound': ['reality-in', 'hy2-in'],
            'auth_user': [i['name'] for i in identities if i['purpose'] == 'ai']}
    block = [dict(base, network='udp', action='reject'),
             dict(base, network='tcp', action='route', outbound=target),
             dict(base, action='reject')]

    # An exact block at the boundary is the only supported generated signature.
    # In particular the generated UDP rejection is not an ordinary safety rule.
    boundary = 0
    while boundary < len(rules):
        rule = rules[boundary]
        if rule.get('_security_policy_v1'):
            boundary += 1
            continue
        if rule.get('action') != 'reject' or 'auth_user' in rule:
            break
        require('outbound' not in rule and rule.get('type', 'default') == 'default',
                'ambiguous leading rejection policy')
        boundary += 1
    if rules[boundary:boundary + 3] == block:
        del rules[boundary:boundary + 3]

    # Supported migration shape: leading safety rejects, one unconditional
    # legacy Korea inbound route (only while the 8444 inbound exists; without
    # it that traffic would leave through the default outbound), then ordinary
    # routes. Anything requiring policy interpretation needs review.
    ordinary = boundary
    if legacy_inbound:
        require(boundary < len(rules), 'missing legacy Korea route')
        legacy = rules[boundary]
        allowed = {'inbound', 'outbound', 'action', 'network'}
        require(set(legacy) <= allowed and legacy.get('inbound') in (['kr-test-in'], 'kr-test-in')
                and legacy.get('outbound') == target and legacy.get('action', 'route') == 'route'
                and legacy.get('network', 'tcp') in ('tcp', ['tcp']),
                'ambiguous or mismatched legacy Korea route')
        ordinary = boundary + 1
    for rule in rules[ordinary:]:
        if rule.get('_security_policy_v1'):
            continue
        require('auth_user' not in rule and rule.get('type', 'default') == 'default'
                and rule.get('action', 'route') == 'route'
                and isinstance(rule.get('outbound'), str) and rule['outbound'] in tags
                and 'rules' not in rule,
                'ambiguous existing route layout')
        inbound = rule.get('inbound', [])
        require(isinstance(inbound, (list, str)) and 'kr-test-in' not in inbound,
                'ambiguous legacy Korea route')
    rules[boundary:boundary] = block


def _update_roles(current, cred, identities):
    result = copy.deepcopy(current)
    require(isinstance(result, dict) and isinstance(result.get('inbounds'), list)
            and all(isinstance(i, dict) for i in result['inbounds']), 'unsupported inbound structure')
    tags = [i.get('tag') for i in result['inbounds']]
    require(all(isinstance(tag, str) and tag for tag in tags) and len(set(tags)) == len(tags),
            'missing or duplicate inbound tag')
    by_tag = {i['tag']: i for i in result['inbounds']}
    # The SS2022 8444 inbound was closed on V2 servers (2026-09-26); when present it must be the known shape.
    legacy_inbound = 'kr-test-in' in by_tag
    require(not legacy_inbound or by_tag['kr-test-in'].get('type') == 'shadowsocks',
            'unsupported legacy Korea inbound')
    for tag, kind in (('hy2-in', 'hysteria2'), ('reality-in', 'vless')):
        inbound = by_tag.get(tag)
        require(isinstance(inbound, dict) and inbound.get('type') == kind,
                'unsupported existing inbound; migration requires separate review')
        if kind == 'vless':
            tls = inbound.get('tls')
            require(isinstance(tls, dict) and isinstance(tls.get('reality'), dict),
                    'unsupported existing REALITY structure')
            reality = tls['reality']
            require(tls.get('server_name') == cred['reality']['server_name']
                    and isinstance(reality.get('handshake'), dict)
                    and reality['handshake'].get('server') == cred['reality']['server_name']
                    and reality.get('private_key') == cred['reality']['private_key']
                    and reality.get('short_id') == [cred['reality']['short_id']],
                    'REALITY settings differ; migration requires separate review')
        elif 'hy2_obfs' in cred:
            # Clients take the obfuscation password from the credentials file; keep both sides equal.
            require(inbound.get('obfs') == {'type': 'salamander', 'password': hy2_obfs_password(cred)},
                    'HY2 obfuscation differs; migration requires separate review')
        _merge_users(inbound, identities)
    _ai_routes(result, cred, identities, legacy_inbound)
    return result


def baseline_hashes(cred_path, config_path):
    """Capture both inputs for a candidate. The caller owns any required lock."""
    return {name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
            for name, path in (('credentials', cred_path), ('config', config_path))}


def publish_unlocked(cred_path, config_path, *, expected_baseline):
    """Publish while the caller holds the credential lock; NEVER acquire it here.

    expected_baseline binds both source files to the reviewed candidate. This is
    a cooperative writer lock, not a cross-file transaction or protection against
    arbitrary writers: recheck immediately before replacement as well as at entry.
    """
    config_path = Path(config_path).absolute()
    require(isinstance(expected_baseline, dict)
            and set(expected_baseline) == {'credentials', 'config'}, 'missing publication baseline')
    cred_bytes, config_bytes = Path(cred_path).read_bytes(), config_path.read_bytes()
    actual = {'credentials': hashlib.sha256(cred_bytes).hexdigest(),
              'config': hashlib.sha256(config_bytes).hexdigest()}
    require(actual == expected_baseline, 'publication baseline changed; original retained')
    result = update_config(json.loads(config_bytes), json.loads(cred_bytes))
    info = config_path.stat()
    with staged_file(config_path, json.dumps(result, indent=2) + '\n',
                     owner=(info.st_uid, info.st_gid)) as candidate:
        checked = subprocess.run(['sing-box', 'check', '-c', str(candidate)],
                                 cwd=config_path.parent, capture_output=True, timeout=60)
        require(checked.returncode == 0, 'sing-box check failed; original retained')
        require(baseline_hashes(cred_path, config_path) == expected_baseline,
                'publication baseline changed during validation; original retained')
        os.replace(candidate, config_path)
    try:
        sync_directory(config_path.parent)
    except OSError:
        print('WARNING: config published; directory durability sync failed', file=sys.stderr)


def publish(cred_path, config_path, *, expected_baseline=None):
    """Public writer / CLI boundary: the unique owner of the credential lock."""
    with locked(str(cred_path) + '.lock'):
        baseline = (baseline_hashes(cred_path, config_path)
                    if expected_baseline is None else expected_baseline)
        publish_unlocked(cred_path, config_path, expected_baseline=baseline)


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
