"""Host-owned in-memory cache; no disk store, raw queries, or credential loader."""
from copy import deepcopy
import hashlib
import hmac
import json
from threading import RLock


def _scope(value):
    if not isinstance(value, (dict, list, tuple, str)) or not value:
        raise ValueError('authorization_scope_required')
    # Grant lists are sets. A mapping retains its explicitly named boundaries.
    if isinstance(value, (list, tuple)):
        value = sorted(set(value))
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


class EvidenceCache:
    """Keys include owner/grant, source/revision, parser/model/language and HMAC.

    Host constructs keys and passes CURRENT grants again on every get/put.
    invalidate increments fences, so a late in-flight put cannot resurrect old
    reads. Reauthorization/new revision requires a freshly generated key.
    log_port is an optional callable accepting only sanitized event dictionaries.
    """
    def __init__(self, *, hmac_key, log_port=None):
        if not isinstance(hmac_key, bytes) or not hmac_key:
            raise ValueError('host_hmac_key_required')
        self._secret = hmac_key
        self._log_port = log_port
        self._entries = {}
        self._owners = {}
        self._sources = {}
        self._lock = RLock()

    def make_key(self, *, owner, auth_scope, source, revision, parser_version,
                 model_version, language, query=None, private=False):
        for value in (owner, source, revision, parser_version, model_version, language):
            if not isinstance(value, str) or not value.strip():
                raise ValueError('cache_binding_required')
        if query is not None and not isinstance(query, str):
            raise ValueError('invalid_query')
        grant = _scope(auth_scope)
        # Domain separation binds identical private queries to their owner/grant.
        digest = hmac.new(self._secret, json.dumps([owner, grant, query],
            ensure_ascii=False, separators=(',', ':')).encode(), hashlib.sha256).hexdigest()
        with self._lock:
            return (owner, grant, source, revision, parser_version, model_version, language,
                    digest, self._owners.get(owner, 0), self._sources.get(source, 0))

    def _check(self, key, owner, auth_scope):
        if (not isinstance(key, tuple) or len(key) != 10
                or key[0] != owner or key[1] != _scope(auth_scope)):
            raise PermissionError('cache_owner_or_scope_mismatch')
        return key[8] == self._owners.get(owner, 0) and key[9] == self._sources.get(key[2], 0)

    def _log(self, action, key):
        if self._log_port is not None:
            # Never log source URLs, scopes, body, or raw query.
            self._log_port({'action': action, 'query_hmac': key[7]})

    def get(self, key, *, owner, auth_scope):
        with self._lock:
            if not self._check(key, owner, auth_scope):
                return None
            value = deepcopy(self._entries.get(key))
            self._log('hit' if key in self._entries else 'miss', key)
            return value

    def put(self, key, value, *, owner, auth_scope):
        with self._lock:
            if not self._check(key, owner, auth_scope):
                raise PermissionError('cache_generation_invalidated')
            self._entries[key] = deepcopy(value)
            self._log('put', key)

    def invalidate(self, *, owner=None, source=None):
        """Owner revocation OR source update removes affected entries immediately."""
        if owner is None and source is None:
            raise ValueError('owner_or_source_required')
        with self._lock:
            if owner is not None:
                self._owners[owner] = self._owners.get(owner, 0) + 1
            if source is not None:
                self._sources[source] = self._sources.get(source, 0) + 1
            for key in list(self._entries):
                if key[0] == owner or key[2] == source:
                    del self._entries[key]
