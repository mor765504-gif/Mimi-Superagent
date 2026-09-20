"""Fail-closed validation for this repository's generated configuration subset.

Errors deliberately omit values: subscription filenames and credential fields
must never be copied into diagnostics.
"""
import base64
import hmac
import ipaddress
import json
import re
import subprocess
import sys
from urllib.parse import urlsplit

BUILTIN = {'DIRECT', 'REJECT', 'PROXY'}
EXTENSIONS = ('yaml', 'txt', 'conf', 'conf-safe')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def token(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[A-Za-z0-9_+:/=.-]+', value))


def subscription_users(cred):
    users = cred['users']
    require(isinstance(users, list) and users, 'users must be a nonempty list')
    for field in ('name', 'sub_tag', 'v6'):
        values = [u.get(field) for u in users]
        require(all(isinstance(v, str) and v for v in values), 'missing user identity field')
        require(len(set(values)) == len(values), 'duplicate user identity field')
    for user in users:
        require(bool(re.fullmatch(r'[A-Za-z0-9_-]+', user['sub_tag'])), 'unsafe subscription tag')
        require(bool(re.fullmatch(r'[A-Za-z0-9_-]+', user['name'])), 'unsafe user name')
        ipaddress.IPv6Address(user['v6'])
    return users


def decode_reality_key(value):
    require(isinstance(value, str) and bool(re.fullmatch(r'[A-Za-z0-9_-]{43}=?', value)),
            'REALITY keys must encode 32 bytes using base64url')
    decoded = base64.b64decode(value.rstrip('=') + '=', altchars=b'-_', validate=True)
    require(len(decoded) == 32 and base64.urlsafe_b64encode(decoded).decode().rstrip('=') == value.rstrip('='),
            'noncanonical REALITY key encoding')
    return decoded


def derive_x25519_public(private):
    # RFC 8410 PKCS#8 / SubjectPublicKeyInfo wrappers, not a crypto algorithm.
    # The private bytes travel only through stdin; child output stays captured.
    private_der = bytes.fromhex('302e020100300506032b656e04220420') + private
    public_prefix = bytes.fromhex('302a300506032b656e032100')
    try:
        result = subprocess.run(['openssl', 'pkey', '-inform', 'DER', '-pubout', '-outform', 'DER'],
                                input=private_der, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('OpenSSL with X25519 DER support is required') from None
    require(result.returncode == 0 and len(result.stdout) == len(public_prefix) + 32
            and result.stdout.startswith(public_prefix), 'OpenSSL X25519 derivation failed')
    return result.stdout[len(public_prefix):]


def check_crypto_dependency():
    # Public deterministic capability probe; never loaded from credentials.
    derive_x25519_public(bytes(range(32)))


def validate_reality(reality):
    private = decode_reality_key(reality.get('private_key'))
    public = decode_reality_key(reality.get('public_key'))
    sid = reality.get('short_id')
    require(isinstance(sid, str) and bool(re.fullmatch(r'(?:[0-9a-fA-F]{2}){1,8}', sid)),
            'REALITY short_id must contain 2 to 16 hex characters in byte pairs')
    require(hmac.compare_digest(derive_x25519_public(private), public), 'REALITY private/public key mismatch')


def subscription_mode(cred):
    """Validate private release metadata; omission keeps legacy behavior."""
    if 'subscription_policy' not in cred:
        return 'legacy'
    policy = cred['subscription_policy']
    require(isinstance(policy, dict), 'subscription policy must be an object')
    mode = policy.get('ai_mode', 'legacy')
    require(isinstance(mode, str) and mode in ('legacy', 'v2'), 'invalid subscription mode')
    return mode


def credentials(cred):
    subscription_mode(cred)
    users = subscription_users(cred)
    for user in users:
        require(all(token(user.get(k)) for k in ('uuid', 'hy2_password')), 'missing or unsafe user credential')
    if any('roles' in user for user in users):
        from identity_model import expand_identities
        expand_identities(users)
    reality = cred['reality']
    require(all(token(reality.get(k)) for k in ('private_key', 'public_key', 'short_id', 'server_name')),
            'missing or unsafe REALITY credential')
    validate_reality(reality)
    return users


def rule_target(line):
    parts = [p.strip() for p in line.split(',')]
    require(all(parts), 'empty rule field')
    if parts[0] in ('FINAL', 'MATCH'):
        require(len(parts) == 2, 'invalid terminal rule')
        return parts[1]
    supported = {'DOMAIN', 'DOMAIN-SUFFIX', 'DOMAIN-KEYWORD', 'IP-CIDR', 'IP-CIDR6',
                 'IP6-CIDR', 'GEOIP', 'RULE-SET', 'DST-PORT', 'SRC-IP', 'USER-AGENT',
                 'PROCESS-NAME', 'PROCESS-PATH'}
    require(parts[0] in supported, 'unsupported rule type')
    require(len(parts) == 3 or (len(parts) == 4 and parts[3] == 'no-resolve'), 'invalid rule fields')
    return parts[2]


def check_graph(groups, nodes):
    require(not (set(groups) & nodes), 'duplicate proxy/group name')
    defined = set(groups) | nodes | BUILTIN
    for members in groups.values():
        require(bool(members), 'empty proxy group')
        require(all(member in defined for member in members), 'undefined proxy group member')
    active, done = set(), set()
    def visit(name):
        require(name not in active, 'cyclic proxy group reference')
        if name in done or name not in groups:
            return
        active.add(name)
        for member in groups[name]:
            visit(member)
        active.remove(name)
        done.add(name)
    for name in groups:
        visit(name)
    return defined


def validate_conf(text):
    sections, current = {}, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(('#', ';', '//')):
            continue
        if line.startswith('[') and line.endswith(']'):
            current = line[1:-1]
            require(current not in sections, 'duplicate section')
            sections[current] = []
        else:
            require(current is not None, 'content outside section')
            sections[current].append(line)
    for name in ('General', 'Proxy', 'Proxy Group', 'Rule'):
        require(bool(sections.get(name)), 'required section missing or empty: ' + name)
    def assignments(name):
        values = {}
        for line in sections[name]:
            key, sep, value = line.partition('=')
            key, value = key.strip(), value.strip()
            require(bool(sep and key and value) and key not in values, 'invalid or duplicate assignment')
            values[key] = value
        return values
    assignments('General')
    nodes = assignments('Proxy')
    groups = {}
    options = {'url', 'interval', 'timeout', 'tolerance', 'lazy', 'policy-path', 'update-interval'}
    for name, value in assignments('Proxy Group').items():
        parts = [p.strip() for p in value.split(',')]
        require(parts[0] in {'select', 'url-test', 'fallback', 'load-balance'}, 'unsupported group type')
        members = []
        for part in parts[1:]:
            if '=' in part:
                key, val = part.split('=', 1)
                require(key.strip() in options and bool(val.strip()), 'invalid group option')
            else:
                members.append(part)
        groups[name] = members
    defined = check_graph(groups, set(nodes))
    for line in sections['Rule']:
        require(rule_target(line) in defined, 'undefined Rule target')


def validate_yaml(text):
    # JSON is a YAML 1.2 subset, accepted by Mihomo. Generated .yaml uses JSON
    # serialization so syntax validation requires no optional YAML dependency.
    data = json.loads(text)
    require(isinstance(data, dict), 'invalid YAML document')
    proxies = data['proxies']
    require(isinstance(proxies, list) and bool(proxies), 'empty YAML proxies')
    names = [p['name'] for p in proxies]
    require(len(set(names)) == len(names), 'duplicate YAML proxy')
    for proxy in proxies:
        require(all(proxy.get(k) for k in ('type', 'server', 'port')), 'incomplete YAML proxy')
    groups = {}
    for group in data['proxy-groups']:
        require(group['name'] not in groups, 'duplicate YAML group')
        groups[group['name']] = group['proxies']
    require(bool(groups) and bool(data['rules']), 'empty YAML groups/rules')
    defined = check_graph(groups, set(names))
    for rule in data['rules']:
        require(rule_target(rule) in defined, 'undefined YAML Rule target')
        if rule.startswith('RULE-SET,'):
            require(rule.split(',')[1] in data['rule-providers'], 'undefined rule provider')


def validate_uri_list(text):
    lines = base64.b64decode(text, validate=True).decode().splitlines()
    require(len(lines) == 4, 'incomplete URI list')
    for line in lines:
        uri = urlsplit(line)
        require(uri.scheme in {'vless', 'hysteria2', 'ss'} and uri.hostname and uri.port
                and uri.username and uri.fragment, 'invalid node URI')


def validate_output(extension, text):
    if extension in ('conf', 'conf-safe'):
        validate_conf(text)
    elif extension == 'yaml':
        validate_yaml(text)
    elif extension == 'txt':
        validate_uri_list(text)
    else:
        raise ValueError('unknown subscription format')


if __name__ == '__main__':
    if sys.argv[1:] != ['--check-dependencies']:
        sys.exit('usage: infra_validation.py --check-dependencies')
    try:
        check_crypto_dependency()
    except ValueError:
        sys.exit('ERROR: openssl on PATH must support X25519 DER (OpenSSL 1.1.1+/3.x); no dependencies installed automatically')
    print('OK: native OpenSSL X25519 capability verified')
