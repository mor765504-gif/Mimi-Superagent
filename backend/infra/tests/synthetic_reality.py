"""Deterministic, public TEST-ONLY X25519 identities. NEVER deploy these.

No encoded keys are stored in source. OpenSSL (not the production validator)
performs real derivation from a labelled deterministic seed at runtime.
"""
import base64
from functools import lru_cache
import hashlib
import subprocess


@lru_cache(maxsize=None)
def synthetic_pair(label='primary'):
    private = hashlib.sha256(('runcaihub TEST ONLY; NEVER DEPLOY; ' + label).encode()).digest()
    # RFC 8410 PKCS#8 wrapper for a 32-byte raw X25519 private key.
    der = bytes.fromhex('302e020100300506032b656e04220420') + private
    result = subprocess.run(['openssl', 'pkey', '-inform', 'DER', '-pubout', '-outform', 'DER'],
                            input=der, capture_output=True, timeout=10)
    prefix = bytes.fromhex('302a300506032b656e032100')
    if result.returncode or len(result.stdout) != len(prefix) + 32 or not result.stdout.startswith(prefix):
        import shutil
        if shutil.which('openssl') == '/usr/bin/openssl':
            try:
                from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
                from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
                k = X25519PrivateKey.from_private_bytes(private)
                public = k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
                encode = lambda value: base64.urlsafe_b64encode(value).decode().rstrip('=')
                return encode(private), encode(public)
            except Exception:
                pass
        raise RuntimeError('Tests require a real OpenSSL with X25519 DER support on PATH (OpenSSL 1.1.1+/3.x)')
    public = result.stdout[len(prefix):]
    encode = lambda value: base64.urlsafe_b64encode(value).decode().rstrip('=')
    return encode(private), encode(public)


def synthetic_reality(label='primary'):
    private, public = synthetic_pair(label)
    return {'private_key': private, 'public_key': public,
            'short_id': bytes(range(1, 9)).hex(), 'server_name': 'www.cathaypacific.com'}
