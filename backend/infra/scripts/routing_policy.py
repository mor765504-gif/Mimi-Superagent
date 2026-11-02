"""Offline, fail-closed inline routing. No network or credential access.

load_gfw_snapshot is the file-reading boundary; all other public functions are
pure. The source pin, not adjacent provenance metadata, authorizes the bundled
snapshot. Callers supply AI domains and forced-HK rules and retain ownership of
proxy groups.
"""
import hashlib
import ipaddress
from pathlib import Path
import re

GFW_SHA256 = '72d5f97cb3adedd7ef632962effda4aa3b9953da20427cd6050d55d1184de5ea'
GFW_COUNT = 6986
GFW_BYTES = 191112
GFW_PATH = Path(__file__).resolve().parents[1] / 'data' / 'gfw.list'
SUPPORTED_TYPES = frozenset({'DOMAIN', 'DOMAIN-SUFFIX', 'DOMAIN-KEYWORD',
                             'IP-CIDR', 'IP-CIDR6'})
_PRIVATE = (
    'IP-CIDR,10.0.0.0/8', 'IP-CIDR,172.16.0.0/12',
    'IP-CIDR,192.168.0.0/16', 'IP-CIDR,127.0.0.0/8',
    'IP-CIDR,169.254.0.0/16', 'IP-CIDR6,::1/128',
    'IP-CIDR6,fc00::/7', 'IP-CIDR6,fe80::/10',
)
_LABEL = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?')


class RoutingPolicyError(ValueError):
    """Input cannot safely produce a complete routing policy."""


def _require(condition, message):
    if not condition:
        raise RoutingPolicyError(message)


def _domain(value, *, bare_host=False):
    _require(isinstance(value, str) and 0 < len(value) <= 253,
             'invalid domain')
    labels = value.split('.')
    _require(all(_LABEL.fullmatch(label) for label in labels), 'invalid domain')
    if bare_host:
        _require(len(labels) >= 2 and re.search(r'[A-Za-z]', labels[-1]),
                 'subscription host must be a bare domain')
        try:
            ipaddress.ip_address(value)
        except ValueError:
            pass
        else:
            raise RoutingPolicyError('subscription host must be a domain')


def _rule(line):
    _require(isinstance(line, str) and line and
             all(33 <= ord(c) <= 126 for c in line), 'invalid rule text')
    fields = line.split(',')
    _require(len(fields) in (2, 3) and fields[0] in SUPPORTED_TYPES,
             'unsupported rule type or fields')
    kind, value = fields[:2]
    is_ip = kind in ('IP-CIDR', 'IP-CIDR6')
    _require(len(fields) == 2 or (is_ip and fields[2] == 'no-resolve'),
             'unsupported rule option')
    if is_ip:
        _require('/' in value and value.rsplit('/', 1)[1].isdigit(), 'invalid CIDR')
        try:
            # Upstream contains host bits in four IPv4 CIDRs. Validate while
            # preserving their spelling and original network semantics.
            network = ipaddress.ip_network(value, strict=False)
        except ValueError:
            raise RoutingPolicyError('invalid CIDR') from None
        _require(network.version == (4 if kind == 'IP-CIDR' else 6),
                 'CIDR address family mismatch')
    elif kind == 'DOMAIN-KEYWORD':
        _require(bool(re.fullmatch(r'[A-Za-z0-9_.-]+', value)), 'invalid domain keyword')
    else:
        _domain(value)
    return tuple(fields)


def parse_gfw_snapshot(raw, *, expected_sha256, expected_count, expected_bytes=None):
    """Verify raw bytes and parse supported target-free rules, or raise.

    Explicit expectations allow independent synthetic fixtures. Production
    callers should use load_gfw_snapshot, which always enforces the source pin.
    """
    _require(isinstance(raw, bytes), 'snapshot must be bytes')
    _require(isinstance(expected_sha256, str) and
             re.fullmatch(r'[0-9a-f]{64}', expected_sha256), 'invalid expected hash')
    _require(type(expected_count) is int and expected_count > 0, 'invalid expected count')
    if expected_bytes is not None:
        _require(type(expected_bytes) is int and expected_bytes > 0 and
                 len(raw) == expected_bytes, 'snapshot byte count mismatch')
    _require(hashlib.sha256(raw).hexdigest() == expected_sha256, 'snapshot hash mismatch')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise RoutingPolicyError('snapshot is not UTF-8') from None
    rules = []
    for line in text.splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        _rule(line)
        rules.append(line)
    _require(len(rules) == expected_count, 'snapshot rule count mismatch')
    return tuple(rules)


def load_gfw_snapshot(path=None):
    """Load the pinned snapshot; metadata cannot override trust expectations."""
    try:
        raw = (GFW_PATH if path is None else Path(path)).read_bytes()
    except (OSError, TypeError, ValueError):
        raise RoutingPolicyError('snapshot cannot be read') from None
    return parse_gfw_snapshot(raw, expected_sha256=GFW_SHA256,
                              expected_count=GFW_COUNT, expected_bytes=GFW_BYTES)


def _build_rules(gfw_rules, ai_domains, subscription_host, hk_rules, terminal, direct_ips=()):
    _require(isinstance(gfw_rules, (list, tuple)) and gfw_rules,
             'GFW rules must be a nonempty list or tuple')
    _require(isinstance(ai_domains, (list, tuple)), 'AI domains must be a list or tuple')
    _require(isinstance(hk_rules, (list, tuple)), 'HK rules must be a list or tuple')
    parsed = [_rule(line) for line in gfw_rules]
    forced = [_rule(line) for line in hk_rules]
    for domain in ai_domains:
        _domain(domain)
    if subscription_host is not None:
        _domain(subscription_host, bare_host=True)
    _require(isinstance(direct_ips, (list, tuple)), 'direct IPs must be a list or tuple')
    for ip in direct_ips:
        _require(isinstance(ip, str) and isinstance(ipaddress.ip_address(ip), ipaddress.IPv4Address),
                 'direct IPs must be IPv4 addresses')
    result = [line + ',DIRECT,no-resolve' for line in _PRIVATE]
    # The proxy server itself: SSH and other IP-literal connections to it must not
    # loop through its own proxy (a sing-box restart would cut them off).
    result.extend('IP-CIDR,' + ip + '/32,DIRECT,no-resolve' for ip in direct_ips)
    result.extend('DOMAIN-SUFFIX,' + domain + ',AI' for domain in ai_domains)
    if subscription_host is not None:
        result.append('DOMAIN,' + subscription_host + ',HK')
    # Forced HK precedes the GFW snapshot and any client-side mainland
    # provider appended later, for overseas services that mainland lists
    # misclassify as domestic.
    result.extend(','.join(fields[:2] + ('HK',) + fields[2:])
                  for fields in forced + parsed)
    result.append(terminal + ',DIRECT')
    return result


def build_mihomo_rules(gfw_rules, ai_domains, subscription_host=None, hk_rules=(), direct_ips=()):
    """Private and server DIRECT, AI, optional subscription HK, forced HK, GFW HK, MATCH DIRECT."""
    return _build_rules(gfw_rules, ai_domains, subscription_host, hk_rules, 'MATCH', direct_ips)


def build_shadowrocket_rules(gfw_rules, ai_domains, subscription_host=None, hk_rules=(), direct_ips=()):
    """Same ordering, IP-CIDR6 spelling, and FINAL DIRECT for Shadowrocket."""
    return _build_rules(gfw_rules, ai_domains, subscription_host, hk_rules, 'FINAL', direct_ips)


def mihomo_dns():
    """Return fresh DNS settings with literal-IP bootstrap and HK-pinned DoH."""
    return {
        'enable': True,
        'nameserver': ['https://1.1.1.1/dns-query#HK', 'https://8.8.8.8/dns-query#HK'],
        'default-nameserver': ['223.5.5.5', '119.29.29.29'],
        'proxy-server-nameserver': ['223.5.5.5', '119.29.29.29'],
    }
