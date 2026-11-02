"""Signed, expiring download links: HMAC-SHA256(secret, snapshot_id + "\\n" + exp).

The link names only the random snapshot id and the expiry; the signature binds both, so
neither can be changed without the secret. Expiry is checked after the signature, so an
old link reads "gone" rather than "forbidden".
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta
from urllib.parse import urlencode

LINK_TTL = timedelta(minutes=60)
PATH_PREFIX = "/share-intake/download/"


def signature(secret, snapshot_id, exp):
    return hmac.new(secret, ("%s\n%d" % (snapshot_id, exp)).encode("utf-8"), hashlib.sha256).hexdigest()


def sign(secret, snapshot_id, now, ttl=LINK_TTL):
    exp = int((now + ttl).timestamp())
    return exp, signature(secret, snapshot_id, exp)


def download_url(base_url, secret, snapshot_id, now, ttl=LINK_TTL):
    exp, sig = sign(secret, snapshot_id, now, ttl)
    return "%s%s%s?%s" % (base_url.rstrip("/"), PATH_PREFIX, snapshot_id, urlencode({"exp": exp, "sig": sig})), exp


def verify(secret, snapshot_id, exp, sig, now):
    """-> "ok" | "forbidden" (malformed or wrong signature) | "expired"."""
    try:
        exp = int(exp)
    except (TypeError, ValueError):
        return "forbidden"
    if not isinstance(sig, str) or not hmac.compare_digest(signature(secret, snapshot_id, exp), sig):
        return "forbidden"
    if now.timestamp() >= exp:
        return "expired"
    return "ok"
