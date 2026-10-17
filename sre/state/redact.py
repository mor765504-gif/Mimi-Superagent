"""Masking and the last-line secret guard for the VPS state mirror.

Two layers, because either alone fails open:
- redaction: values under secret-looking keys become ``<redacted:xxxxxxxx>``
  (a salted HMAC prefix, so a change shows up in a diff without the value);
- the guard: every secret value the server holds is loaded, and the snapshot is
  refused if any of them, or known key material, appears anywhere in it.
Diagnostics name the file only, never the value.
"""
import hashlib
import hmac
import json
import re

SECRET_KEY = re.compile(r'(?i)(key|secret|token|passw|pwd|uuid|short_id|private|credential|auth|cookie|session|dsn|salt)')
URL_CREDENTIAL = re.compile(r'(?P<scheme>[a-z][a-z0-9+.-]*://)(?P<cred>[^/@\s:]+:[^/@\s]+)@')
# Settings whose names only look secret: a switch under any such name, or a count
# under a ``*_tokens`` name (``threshold_tokens``, ``PrivateTmp=true``).
SWITCH = re.compile(r'(?i)^(true|false|yes|no|on|off)$')
# Env names that hold a setting, not a credential: a model id such as
# ``deepseek/deepseek-v4-flash`` looks high-entropy, and once loaded as a secret
# it masked every Hermes config that names the same model.
SETTING_NAME = re.compile(r'(?i)(^|_)(MODEL|BASE_URL)$')
TOKEN_COUNT_KEY = re.compile(r'(?i)tokens$')
KEY_MATERIAL = [
    re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
    re.compile(r'\bgh[pousr]_[A-Za-z0-9]{30,}'),
    re.compile(r'\bgithub_pat_[A-Za-z0-9_]{20,}'),
    re.compile(r'\bsk-[A-Za-z0-9_-]{20,}'),
    re.compile(r'\bGOCSPX-[A-Za-z0-9_-]{10,}'),
    re.compile(r'\bAKIA[0-9A-Z]{16}\b'),
]


def plain_setting(key, value):
    """True when ``value`` under a secret-looking ``key`` is a switch or a token count."""
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return bool(TOKEN_COUNT_KEY.search(str(key)))
    value = str(value).strip()
    return bool(SWITCH.match(value)) or (value.isdigit() and bool(TOKEN_COUNT_KEY.search(str(key))))


def mask(value, salt):
    digest = hmac.new(salt, str(value).encode(), hashlib.sha256).hexdigest()[:8]
    return '<redacted:' + digest + '>'


def redact_json(node, salt, secret=False):
    """Mask every scalar under a secret-looking key, at any depth."""
    if isinstance(node, dict):
        return {k: v if plain_setting(k, v) else redact_json(v, salt, secret or bool(SECRET_KEY.search(str(k))))
                for k, v in node.items()}
    if isinstance(node, list):
        return [redact_json(v, salt, secret) for v in node]
    if secret and isinstance(node, (str, int, float)) and not isinstance(node, bool):
        return mask(node, salt)
    if isinstance(node, str):
        return URL_CREDENTIAL.sub(lambda m: m.group('scheme') + mask(m.group('cred'), salt) + '@', node)
    return node


def env_names(text):
    names = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        name = line.split('=', 1)[0].strip()
        if name.startswith('export '):
            name = name[len('export '):].strip()
        names.append(name)
    return ''.join(n + '\n' for n in names)


_ASSIGN = re.compile(r'^(?P<lead>\s*(?:-\s+)?(?:Environment=)?"?)(?P<key>[A-Za-z_][\w.-]*)(?P<sep>\s*[:=]\s*)(?P<value>.+?)(?P<tail>"?\s*)$')


def redact_lines(text, salt):
    """YAML-ish / INI-ish / systemd text: mask values of secret-looking keys."""
    out = []
    for line in text.splitlines():
        line = URL_CREDENTIAL.sub(lambda m: m.group('scheme') + mask(m.group('cred'), salt) + '@', line)
        m = _ASSIGN.match(line)
        if (m and SECRET_KEY.search(m.group('key')) and m.group('value').strip() not in ('', '|', '>', '{}', '[]', 'null', '~')
                and not plain_setting(m.group('key'), m.group('value'))):
            line = m.group('lead') + m.group('key') + m.group('sep') + mask(m.group('value').strip(), salt) + m.group('tail')
        elif line.lstrip().startswith('Environment='):
            # systemd: Environment=A=1 "B=secret"
            def one(item):
                k, _, v = item.partition('=')
                return k + '=' + (mask(v, salt) if SECRET_KEY.search(k) and not plain_setting(k, v) else v)
            prefix, _, rest = line.partition('Environment=')
            quoted = rest.startswith('"') and rest.endswith('"')
            body = rest.strip('"')
            line = prefix + 'Environment=' + ('"' if quoted else '') + ' '.join(one(i) for i in body.split(' ')) + ('"' if quoted else '')
        out.append(line)
    return '\n'.join(out) + ('\n' if text.endswith('\n') else '')


_BENIGN = [
    re.compile(r'^/[\w./@-]*$'),                                   # file path
    re.compile(r'^(?=.*[a-z])[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(:\d+)?$'),  # host name
    re.compile(r'^\d{1,3}(\.\d{1,3}){3}(/\d+)?(:\d+)?$'),               # IPv4 address
    re.compile(r'^\[?[0-9a-fA-F]{0,4}(:[0-9a-fA-F]{0,4}){2,7}\]?(/\d+)?$'),  # IPv6 address
    re.compile(r'^[A-Z][A-Z0-9_]*$'),                              # a variable name, not a value
    re.compile(r'^(2022-blake3-)?(aes|chacha20)[\w-]*$'),          # cipher name
    re.compile(r'^salamander$'),                                   # Hysteria2 obfs type
]


def _benign(value):
    return any(p.match(value) for p in _BENIGN)


def _high_entropy(value, minimum):
    return (len(value) >= minimum and ' ' not in value
            and any(c.isdigit() for c in value) and any(c.isalpha() for c in value))


class SecretGuard:
    """Holds the server's secret values; ``find`` reports only labels."""

    def __init__(self):
        self._values = set()

    def __len__(self):
        return len(self._values)

    def add_raw(self, value):
        value = (value or '').strip()
        if len(value) < 8:
            return
        url = re.match(r'^[a-z][a-z0-9+.-]*://[^/\s]+(?P<rest>\S*)$', value)
        if url:
            # A URL is not the secret; a token inside it is (webhooks, signed links),
            # and so is an embedded password.
            for cred in URL_CREDENTIAL.findall(value):
                self._values.add(cred[1].split(':', 1)[1])
            for part in re.split(r'[/?&=#]', url.group('rest')):
                if _high_entropy(part, 16):
                    self._values.add(part)
            return
        if not _benign(value):
            self._values.add(value)

    def add_env_text(self, text):
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            value = value.strip().strip('"').strip("'")
            if SETTING_NAME.search(key.strip()) and not SECRET_KEY.search(key):
                if '://' in value:
                    self.add_raw(value)  # a URL is not kept; credentials or tokens inside it are
                continue
            if SECRET_KEY.search(key) or _high_entropy(value, 16):
                self.add_raw(value)
                for part in URL_CREDENTIAL.findall(value):
                    self.add_raw(part[1].split(':', 1)[1])

    def add_json(self, node, secret=False):
        if isinstance(node, dict):
            for k, v in node.items():
                # Display names are not credentials, even in secret files or
                # when high-entropy. Secret-looking keys retain priority.
                if (isinstance(v, str) and str(k).lower() in ('label', 'name')
                        and not SECRET_KEY.search(str(k))):
                    continue
                if (not secret and isinstance(v, str) and SETTING_NAME.search(str(k))
                        and not SECRET_KEY.search(str(k))):
                    if '://' in v:
                        self.add_raw(v)
                    continue
                self.add_json(v, secret or bool(SECRET_KEY.search(str(k))))
        elif isinstance(node, list):
            for v in node:
                self.add_json(v, secret)
        elif isinstance(node, str) and (secret or _high_entropy(node, 12)):
            self.add_raw(node)

    def scrub(self, text):
        """Replace every known secret value and key-material match with ``<secret>``.
        For free text such as chat transcripts, where refusing the whole mirror
        over one pasted token would hide everything else."""
        for value in sorted(self._values, key=len, reverse=True):
            text = text.replace(value, '<secret>')
        for pattern in KEY_MATERIAL:
            text = pattern.sub('<secret>', text)
        return text

    def find(self, text):
        hits = []
        for value in self._values:
            if value in text:
                hits.append('known secret value (len %d)' % len(value))
        for pattern in KEY_MATERIAL:
            if pattern.search(text):
                hits.append('key material pattern ' + pattern.pattern[:20])
        return hits


def load_json_text(text):
    try:
        return json.loads(text)
    except ValueError:
        return None
