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
from urllib.parse import urlsplit, parse_qsl, unquote, quote

BUILTIN = {'DIRECT', 'REJECT', 'PROXY'}
EXTENSIONS = ('yaml', 'txt', 'conf', 'conf-safe', 'rules.conf')
# Shadowrocket rules-only config: nodes come from the .txt subscription and are
# picked by name, so the file holds no node and no credential.
RULES_GROUP_OPTIONS = 'url=http://www.gstatic.com/generate_204, interval=600, tolerance=100, timeout=5'
RULES_FILTERS = {'HK': '^HK-', 'AI': {'legacy': '^KR-AI$', 'v2': '^AI-'}}
# Server facts for the independent subscription contract (deliberately not imported from subs.py).
SERVER_IP = '103.69.128.18'
SERVER_DOMAIN = '103-69-128-18.sslip.io'
REALITY_SNI = 'www.cathaypacific.com'
HY2_HOP_PORTS = '20000-40000'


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
    if result.returncode != 0 or len(result.stdout) != len(public_prefix) + 32 or not result.stdout.startswith(public_prefix):
        import shutil
        if shutil.which('openssl') == '/usr/bin/openssl':
            try:
                from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
                from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
                k = X25519PrivateKey.from_private_bytes(private)
                return k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            except Exception:
                pass
        raise ValueError('OpenSSL X25519 derivation failed')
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


def validate_rules_conf(text):
    """Syntax subset for the rules-only Shadowrocket config (no [Proxy])."""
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
    require(set(sections) == {'General', 'Proxy Group', 'Rule'}, 'rules config must hold only General, Proxy Group and Rule')
    for name in sections:
        require(bool(sections[name]), 'required section missing or empty: ' + name)
    groups = {}
    for line in sections['Proxy Group']:
        name, sep, value = line.partition('=')
        name = name.strip()
        require(bool(sep and name) and name not in groups, 'invalid or duplicate assignment')
        parts = [p.strip() for p in value.split(',')]
        require(parts[0] in {'select', 'url-test', 'fallback'}, 'unsupported group type')
        options = dict(p.split('=', 1) for p in parts[1:] if '=' in p)
        require(set(options) <= {'url', 'interval', 'timeout', 'tolerance', 'policy-regex-filter'}, 'invalid group option')
        require(all('=' in p for p in parts[1:]) and 'policy-regex-filter' in options, 'group must pick nodes by name only')
        re.compile(options['policy-regex-filter'])
        groups[name] = parts
    defined = set(groups) | BUILTIN
    for line in sections['Rule']:
        require(rule_target(line) in defined, 'undefined Rule target')
    return groups

def validate_yaml(text):
    # JSON is a YAML 1.2 subset, accepted by Mihomo. Generated .yaml uses JSON
    # serialization so syntax validation requires no optional YAML dependency.
    data = json.loads(text, object_pairs_hook=_unique_pairs)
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


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'duplicate configuration field')
        result[key] = value
    return result


LEGACY_NODES = {'HK-REALITY-V4', 'HK-REALITY-V6', 'HK-HY2', 'KR-AI'}
V2_NODES = {'HK-REALITY-V4', 'HK-HY2', 'AI-REALITY-V4', 'AI-HY2'}   # no IPv6 entries, no SS2022 8444


def validate_uri_list(text):
    """Compatibility hook: exact known sets, never a permissive node count."""
    try:
        lines = base64.b64decode(text, validate=True).decode().splitlines()
        names = set()
        for line in lines:
            uri = urlsplit(line)
            require(uri.scheme in {'vless', 'hysteria2', 'ss'} and uri.hostname and uri.port
                    and uri.username and uri.fragment, 'invalid node URI')
            require(uri.fragment not in names, 'duplicate URI node')
            names.add(uri.fragment)
        require(names in (LEGACY_NODES, V2_NODES), 'unexpected URI node set')
    except (ValueError, UnicodeError, TypeError):
        raise ValueError('invalid subscription URI list') from None


def subscription_identities(cred):
    """Require every V2 user's provisioned AI role, without creating secrets."""
    if subscription_mode(cred) == 'legacy':
        return {}
    from identity_model import expand_identities
    identities = {identity['name']: identity for identity in expand_identities(cred['users'])}
    require(all(user['name'] + '-ai' in identities
                and identities[user['name'] + '-ai']['purpose'] == 'ai'
                for user in cred['users']), 'missing V2 AI identity')
    return identities


def kr_password(cfg):
    relay = [i for i in cfg['inbounds'] if i.get('tag') == 'kr-test-in']
    require(len(relay) == 1 and relay[0].get('type') == 'shadowsocks'
            and type(relay[0].get('listen_port')) is int and relay[0]['listen_port'] == 8444
            and relay[0].get('network', 'tcp') == 'tcp'
            and relay[0].get('method', '2022-blake3-aes-256-gcm') == '2022-blake3-aes-256-gcm',
            'unsupported KR-AI inbound')
    password = relay[0]['password']
    require(token(password), 'invalid KR-AI password')
    return password


def hy2_obfs_password(cred):
    """V2 HY2 Salamander password from the private credentials file."""
    obfs = cred.get('hy2_obfs')
    require(isinstance(obfs, dict) and set(obfs) == {'type', 'password'}
            and obfs['type'] == 'salamander' and token(obfs['password'])
            and len(obfs['password']) >= 16, 'missing or unsafe HY2 obfuscation credential')
    return obfs['password']


def optional_kr_password(cfg):
    """The legacy 8444 password when that inbound still exists (V2 servers may have closed it)."""
    if not any(i.get('tag') == 'kr-test-in' for i in cfg['inbounds']):
        return None
    return kr_password(cfg)


def _expected_subscription(cred, cfg, user, safe):
    # Independent client contract, deliberately not obtained by rerendering an
    # output: corrupt renderer fields must fail at the publication boundary.
    users = credentials(cred)
    require(user in users, 'unknown subscription user')
    mode = subscription_mode(cred)
    identities = subscription_identities(cred)
    reality = cred['reality']
    require(reality['server_name'] == REALITY_SNI, 'unsupported subscription REALITY server name')
    nodes = {}
    roles = [('HK', user)]
    if mode == 'v2':
        roles.append(('AI', identities[user['name'] + '-ai']))
    for role, identity in roles:
        if not safe:
            families = [('V4', SERVER_IP)] + ([('V6', user['v6'])] if mode == 'legacy' else [])
            for family, endpoint in families:
                name = role + '-REALITY-' + family
                nodes[name] = {'name': name, 'type': 'vless', 'server': endpoint, 'port': 8445,
                               'uuid': identity['uuid'], 'network': 'tcp', 'tls': True, 'udp': True,
                               'flow': 'xtls-rprx-vision', 'servername': reality['server_name'],
                               'client-fingerprint': 'chrome',
                               'reality-opts': {'public-key': reality['public_key'], 'short-id': reality['short_id']}}
        name = role + '-HY2'
        nodes[name] = {'name': name, 'type': 'hysteria2', 'server': SERVER_DOMAIN,
                       'port': 443, 'password': identity['hy2_password'],
                       'sni': SERVER_DOMAIN, 'skip-cert-verify': False}
        if mode == 'v2':
            # Mihomo field order; the share-link and conf formats carry no port range.
            nodes[name] = {'name': name, 'type': 'hysteria2', 'server': SERVER_DOMAIN, 'port': 443,
                           'ports': HY2_HOP_PORTS, 'password': identity['hy2_password'],
                           'obfs': 'salamander', 'obfs-password': hy2_obfs_password(cred),
                           'sni': SERVER_DOMAIN, 'skip-cert-verify': False}
    if mode == 'legacy':
        nodes['KR-AI'] = {'name': 'KR-AI', 'type': 'ss', 'server': SERVER_IP, 'port': 8444,
                          'cipher': '2022-blake3-aes-256-gcm', 'password': kr_password(cfg), 'udp': False}
    return mode, nodes


def _same(actual, expected):
    # JSON encodings distinguish bool from int (Python dict equality does not).
    require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
            'subscription differs from expected role and format contract')


def _expected_groups(mode, extension):
    if extension == 'conf-safe':
        hk = ['HK-HY2']
    elif mode == 'v2':
        hk = ['HK-REALITY-V4', 'HK-HY2']
    else:
        hk = ['HK-REALITY-V4', 'HK-REALITY-V6', 'HK-HY2']
    if extension == 'yaml':
        groups = {'HK': {'name': 'HK', 'type': 'fallback', 'proxies': hk,
                         'url': 'https://www.gstatic.com/generate_204', 'interval': 300},
                  'AI': {'name': 'AI', 'type': 'select', 'proxies': ['KR-AI']}}
        if mode == 'v2':
            groups['AI']['proxies'] = ['AI-AUTO']
            groups['AI-AUTO'] = {'name': 'AI-AUTO', 'type': 'fallback',
                                 'proxies': ['AI-REALITY-V4', 'AI-HY2'],
                                 'url': 'https://www.gstatic.com/generate_204', 'interval': 60,
                                 'timeout': 5000, 'max-failed-times': 2, 'lazy': True}
        return groups
    ai = []
    if mode == 'v2':
        ai = ['AI-HY2'] if extension == 'conf-safe' else ['AI-REALITY-V4', 'AI-HY2']
    return {'HK': ['select'] + hk, 'AI': ['select'] + (ai if mode == 'v2' else ['KR-AI'])}


def _validate_contextual_uri(text, nodes, mode):
    actual = {}
    for line in base64.b64decode(text, validate=True).decode().splitlines():
        uri = urlsplit(line)
        require(uri.fragment in nodes and uri.fragment not in actual, 'unexpected or duplicate URI node')
        node = nodes[uri.fragment]
        params = _unique_pairs(parse_qsl(uri.query, keep_blank_values=True, strict_parsing=True)) if uri.query else {}
        auth, sep, host = uri.netloc.rpartition('@')
        require(bool(sep and host), 'invalid URI authority')
        expected_params, path = {}, ''
        if node['type'] == 'vless':
            expected_auth = node['uuid']
            if mode == 'v2':
                require(auth == quote(expected_auth, safe=''), 'invalid V2 URI identity encoding')
            expected_params = {'encryption': 'none', 'security': 'reality', 'sni': node['servername'],
                               'fp': 'chrome', 'pbk': node['reality-opts']['public-key'],
                               'sid': node['reality-opts']['short-id'], 'type': 'tcp', 'flow': 'xtls-rprx-vision'}
        elif node['type'] == 'hysteria2':
            expected_auth, path = node['password'], '/'
            expected_params = {'sni': node['sni']}
            if 'obfs' in node:
                expected_params.update({'obfs': node['obfs'], 'obfs-password': node['obfs-password']})
        else:
            expected_auth = base64.b64encode((node['cipher'] + ':' + node['password']).encode()).decode()
        endpoint = '[' + node['server'] + ']' if ':' in node['server'] else node['server']
        # urlsplit.hostname alone ignores text after an IPv6 closing bracket.
        # Bind the complete authority so parser differences cannot add behavior.
        _same([uri.scheme, host, uri.port, unquote(auth), uri.path, params],
              [node['type'], endpoint + ':' + str(node['port']), node['port'],
               expected_auth, path, expected_params])
        actual[uri.fragment] = True
    require(set(actual) == set(nodes), 'incomplete URI node set')
    # SIP002 has no portable TCP-only switch. Preserve the legacy TW URI;
    # the supported server inbound is TCP-only and YAML/conf disable UDP.


def _conf_assignments(text, wanted):
    result, current = {}, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(('#', ';', '//')):
            continue
        if line.startswith('[') and line.endswith(']'):
            current = line[1:-1]
        elif current == wanted:
            name, sep, value = line.partition('=')
            require(bool(sep) and name.strip() not in result, 'invalid or duplicate assignment')
            result[name.strip()] = [part.strip() for part in value.split(',')]
    return result


def _validate_contextual_conf(extension, text, nodes, mode):
    expected = {}
    for name, node in nodes.items():
        params = {'password': node.get('uuid', node.get('password'))}
        if node['type'] == 'vless':
            params.update({'obfs': 'none', 'tls': 'true', 'peer': node['servername'],
                           'public-key': node['reality-opts']['public-key'],
                           'short-id': node['reality-opts']['short-id'],
                           'flow': 'xtls-rprx-vision', 'udp-relay': 'true'})
        elif node['type'] == 'hysteria2':
            params.update({'sni': node['sni'], 'skip-cert-verify': 'false'})
            if 'obfs' in node:
                params.update({'obfs': node['obfs'], 'obfs-password': node['obfs-password']})
        else:
            params.update({'encrypt-method': node['cipher'], 'udp-relay': 'false'})
        expected[name] = [node['type'], node['server'], str(node['port']), params]
    actual = {}
    for name, parts in _conf_assignments(text, 'Proxy').items():
        require(len(parts) >= 4, 'incomplete proxy definition')
        pairs = []
        for part in parts[3:]:
            key, sep, value = part.partition('=')
            require(bool(sep), 'invalid proxy option')
            pairs.append((key.strip(), value.strip()))
        actual[name] = parts[:3] + [_unique_pairs(pairs)]
    _same(actual, expected)
    _same(_conf_assignments(text, 'Proxy Group'), _expected_groups(mode, extension))
    if extension == 'conf-safe':
        require(all('REALITY' not in name.upper() for name in actual), 'REALITY forbidden in safe format')


def _validate_contextual_rules(text, nodes, mode, cred, cfg, user):
    groups = validate_rules_conf(text)
    expected = {name: ['url-test'] + RULES_GROUP_OPTIONS.split(', ')
                + ['policy-regex-filter=' + (f if isinstance(f, str) else f[mode])]
                for name, f in RULES_FILTERS.items()}
    _same(groups, expected)
    # v2 keeps the SS2022 KR-AI node out of the Shadowrocket AI group, as AI-AUTO does on Mihomo.
    ai = {n for n in nodes if n.startswith('AI-')} if mode == 'v2' else {'KR-AI'}
    wanted = {'HK': {n for n in nodes if n.startswith('HK-')}, 'AI': ai}
    for name, parts in groups.items():
        pattern = re.compile(parts[-1].split('=', 1)[1])
        require({n for n in nodes if pattern.search(n)} == wanted[name], 'group filter does not select its nodes')
    secrets = {cred['reality'][k] for k in ('private_key', 'public_key', 'short_id')}
    for u in cred['users']:
        secrets |= {u['uuid'], u['hy2_password'], u['sub_tag']}
        for role in (u.get('roles') or {}).values():
            secrets |= {v for k, v in role.items() if k in ('uuid', 'hy2_password')}
    secrets.add(optional_kr_password(cfg))
    secrets.add((cred.get('hy2_obfs') or {}).get('password'))
    require(not any(v and v in text for v in secrets), 'rules config contains a credential')


def validate_subscription(extension, text, *, cred, cfg, user):
    """Exact source-bound checks; diagnostics never contain supplied values."""
    try:
        mode, nodes = _expected_subscription(cred, cfg, user, extension == 'conf-safe')
        if extension == 'yaml':
            data = json.loads(text, object_pairs_hook=_unique_pairs)
            actual = _unique_pairs([(node['name'], node) for node in data['proxies']])
            _same(actual, nodes)
            groups = _unique_pairs([(group['name'], group) for group in data['proxy-groups']])
            _same(groups, _expected_groups(mode, extension))
        elif extension == 'txt':
            _validate_contextual_uri(text, nodes, mode)
        elif extension in ('conf', 'conf-safe'):
            _validate_contextual_conf(extension, text, nodes, mode)
        elif extension == 'rules.conf':
            _validate_contextual_rules(text, nodes, mode, cred, cfg, user)
        else:
            raise ValueError('unknown subscription format')
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
        raise ValueError('subscription context validation failed') from None


def validate_output(extension, text, *, cred=None, cfg=None, user=None):
    if extension == 'rules.conf':
        validate_rules_conf(text)
    elif extension in ('conf', 'conf-safe'):
        validate_conf(text)
    elif extension == 'yaml':
        validate_yaml(text)
    elif extension == 'txt':
        validate_uri_list(text)
    else:
        raise ValueError('unknown subscription format')
    if any(value is not None for value in (cred, cfg, user)):
        require(all(value is not None for value in (cred, cfg, user)), 'incomplete subscription context')
        validate_subscription(extension, text, cred=cred, cfg=cfg, user=user)


if __name__ == '__main__':
    if sys.argv[1:] != ['--check-dependencies']:
        sys.exit('usage: infra_validation.py --check-dependencies')
    try:
        check_crypto_dependency()
    except ValueError:
        sys.exit('ERROR: openssl on PATH must support X25519 DER (OpenSSL 1.1.1+/3.x); no dependencies installed automatically')
    print('OK: native OpenSSL X25519 capability verified')
