"""Host-issued scoped ref binding, provenance separation, and history recovery.

Implements SEAM-V16 S2 without creating a second SQLite database or altering Core
schema. All refs (`src:<12hex>`, `img:<12hex>`, `evd:<12hex>`) are issued by the
host, bound to `(owner_ref, profile_id, session_id, run_id, message_id)`, and
enforced on every resolve/export/restore operation.

Invariants:
- Unknown, malformed, model-fabricated, revoked, or cross-scope/cross-account
  refs NEVER resolve as verified.
- Image provenance (`img:`), source read depth (`src:` with
  `discovered|snippet|extracted|verified`), and factual claim citations (`evd:`
  or extracted/verified `src:`) are strictly separated.
- `material_ref` is attached ONLY when a validated `MaterialRef` with actual
  persisted bytes is present.
- `remote_unavailable` preserves original `image_url`, `source_url`, `source_ref`,
  `caption`, `alt`, `occurrences`, and any cached thumbnail/material preview
  without ever silently swapping to a different image.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import re
from threading import RLock
from typing import Any

from adapters.capability_contracts import (
    CapabilityResult,
    EvidenceItem,
    EvidencePack,
    MaterialRef,
    strip_model_supplied_bindings,
)
from adapters.public_research.evidence import public_url
from .evidence import canonical_url, normalized_text

BINDING_SCHEMA_VERSION = 'mimi_media_evidence_v1'

REF_KINDS = frozenset(('src', 'img', 'evd'))
REF_KIND_TO_TYPE = {'src': 'source', 'img': 'image', 'evd': 'evidence'}
REF_ID_RE = re.compile(r'^(src|img|evd):([0-9a-f]{12})$')

READ_DEPTHS = ('discovered', 'snippet', 'extracted', 'verified')
_READ_DEPTH_RANK = {name: idx for idx, name in enumerate(READ_DEPTHS)}
REF_STATUSES = frozenset(('active', 'remote_unavailable'))

_SHA256_RE = re.compile(r'^[0-9a-fA-F]{64}$')
_PHASH_RE = re.compile(r'^[0-9a-fA-F]{16}$')
_SAFE_PREVIEW_PATH_RE = re.compile(r'^/(?:api|web)/[A-Za-z0-9._~:/?#\[\]@!$&\'()*+,;=%-]+$')


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _revision_entry(rec: Mapping[str, Any]) -> dict[str, Any]:
    mat = rec.get('material_ref')
    return {
        'revision': rec.get('revision'),
        'content_fingerprint': rec.get('content_fingerprint'),
        'retrieved_at': rec.get('retrieved_at'),
        'sha256': mat.get('sha256') if isinstance(mat, Mapping) else None,
    }


def _clean_token(value: Any, name: str, *, required: bool = True, max_len: int = 256) -> str | None:
    if value is None:
        if required:
            raise ValueError(f'missing_{name}')
        return None
    if isinstance(value, int) and not isinstance(value, bool) and name == 'message_id' and value >= 0:
        value = str(value)
    if not isinstance(value, str):
        raise ValueError(f'invalid_{name}')
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise ValueError(f'missing_{name}')
        return None
    if len(cleaned) > max_len or any(ord(c) < 32 or ord(c) == 127 for c in cleaned):
        raise ValueError(f'invalid_{name}')
    return cleaned


def _clean_text(value: Any, max_len: int = 1000) -> str:
    if not isinstance(value, str):
        return ''
    sanitized = ''.join(ch if ord(ch) >= 32 and ord(ch) != 127 else ' ' for ch in value)
    return normalized_text(sanitized)[:max_len]


def _safe_public_url(value: Any, domains: Sequence[str] = ()) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or len(raw) > 4096 or '\\' in raw or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        return None
    try:
        canon = canonical_url(raw)
    except ValueError:
        return None
    if not public_url(canon, domains):
        return None
    return canon


def _safe_preview_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or len(raw) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        return None
    if raw.startswith('/'):
        if '..' in raw or '//' in raw or not _SAFE_PREVIEW_PATH_RE.fullmatch(raw):
            return None
        return raw
    return _safe_public_url(raw)


def _positive_int(value: Any) -> int | None:
    if type(value) is int and 0 < value <= 65535:
        return value
    return None


def _clean_license(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = _clean_text(value, 200)
    if not cleaned or cleaned.lower() in (
        '-', '--', 'n/a', 'na', 'none', 'null', 'unknown', 'unspecified', 'unverified', 'not specified',
    ):
        return None
    return cleaned


def parse_ref_id(ref_id: Any) -> tuple[str, str] | None:
    """Return `(prefix, hex12)` for canonical `src:|img:|evd:<12hex>`, else None."""
    if not isinstance(ref_id, str):
        return None
    match = REF_ID_RE.fullmatch(ref_id.strip())
    if not match:
        return None
    return match.group(1), match.group(2)


def is_valid_ref_id(ref_id: Any) -> bool:
    return parse_ref_id(ref_id) is not None


@dataclass(frozen=True)
class RefScope:
    """Trusted host execution scope binding every issued ref."""

    owner_ref: str
    profile_id: str
    session_id: str
    run_id: str | None = None
    message_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, 'owner_ref', _clean_token(self.owner_ref, 'owner_ref', required=True))
        object.__setattr__(self, 'profile_id', _clean_token(self.profile_id, 'profile_id', required=True))
        object.__setattr__(self, 'session_id', _clean_token(self.session_id, 'session_id', required=True))
        object.__setattr__(self, 'run_id', _clean_token(self.run_id, 'run_id', required=False))
        object.__setattr__(self, 'message_id', _clean_token(self.message_id, 'message_id', required=False))

    @property
    def session_key(self) -> tuple[str, str, str]:
        return (self.owner_ref, self.profile_id, self.session_id)

    @property
    def message_key(self) -> tuple[str, str, str, str]:
        if not self.message_id:
            raise ValueError('message_id_required')
        return (self.owner_ref, self.profile_id, self.session_id, self.message_id)

    def matches_session(self, other: RefScope) -> bool:
        return self.session_key == other.session_key

    def to_dict(self) -> dict[str, str | None]:
        return {
            'owner_ref': self.owner_ref,
            'profile_id': self.profile_id,
            'session_id': self.session_id,
            'run_id': self.run_id,
            'message_id': self.message_id,
        }


def normalize_scope(scope: RefScope | Mapping[str, Any]) -> RefScope:
    """Validate and normalize a host scope into an immutable `RefScope`."""
    if isinstance(scope, RefScope):
        return scope
    if not isinstance(scope, Mapping):
        raise ValueError('trusted_scope_required')
    return RefScope(
        owner_ref=scope.get('owner_ref'),
        profile_id=scope.get('profile_id', scope.get('profile')),
        session_id=scope.get('session_id'),
        run_id=scope.get('run_id'),
        message_id=scope.get('message_id'),
    )


def _normalize_read_depth(value: Any, *, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or value.strip().lower() not in _READ_DEPTH_RANK:
        raise ValueError('invalid_read_depth')
    return value.strip().lower()


def _max_read_depth(a: str, b: str) -> str:
    return a if _READ_DEPTH_RANK[a] >= _READ_DEPTH_RANK[b] else b


def _normalize_occurrences(raw_occurrences: Any, *, fallback: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(item: Mapping[str, Any]) -> None:
        prov = _clean_text(item.get('provider') or '', 64) or 'unknown'
        eng_raw = item.get('engine')
        eng = _clean_text(eng_raw, 64) if isinstance(eng_raw, str) and eng_raw.strip() else None
        q = _clean_text(item.get('query') or '', 2000)
        src_url = _safe_public_url(item.get('source_url') or item.get('url'))
        rank_raw = item.get('provider_rank', item.get('rank'))
        rank = rank_raw if type(rank_raw) is int and rank_raw >= 1 else None
        stamp = _clean_text(item.get('retrieved_at') or item.get('observed_at') or '', 64) or None
        occ = {
            'provider': prov,
            'engine': eng,
            'query': q,
            'source_url': src_url,
            'provider_rank': rank,
            'retrieved_at': stamp,
        }
        key = json.dumps(occ, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        if key not in seen:
            seen.add(key)
            result.append(occ)

    if isinstance(raw_occurrences, (list, tuple)):
        for entry in raw_occurrences:
            if isinstance(entry, Mapping):
                add(entry)
    if not result and isinstance(fallback, Mapping):
        add(fallback)
    return result


def _validate_material_ref(
    raw_material: Any,
    *,
    material_exists: Callable[[MaterialRef], bool] | None = None,
) -> dict[str, Any] | None:
    """Accept MaterialRef ONLY when contract-valid and backed by actual bytes."""
    if raw_material is None:
        return None
    try:
        mat = raw_material if isinstance(raw_material, MaterialRef) else MaterialRef.from_dict(raw_material)
    except Exception:
        return None
    if not mat.blob_ref or not _SHA256_RE.fullmatch(mat.sha256):
        return None
    if material_exists is not None:
        try:
            if material_exists(mat) is not True:
                return None
        except Exception:
            return None
    return mat.to_dict()


def _unverified_payload(ref_id: Any, reason: str) -> dict[str, Any]:
    parsed = parse_ref_id(ref_id)
    kind = REF_KIND_TO_TYPE[parsed[0]] if parsed else 'unknown'
    return {
        'ref': ref_id if isinstance(ref_id, str) else '',
        'kind': kind,
        'status': 'unverified',
        'verified': False,
        'unverified': True,
        'scope_mismatch': reason == 'scope_mismatch',
        'reason': reason,
        'read_depth': 'unknown',
    }


class ScopedRefRegistry:
    """Host-owned, in-memory scoped ref registry with export/restore recovery.

    Never creates a SQLite database or modifies Core schema. Each binding is
    scoped to `(owner_ref, profile_id, session_id)` plus originating
    `(run_id, message_id)` metadata.
    """

    def __init__(
        self,
        *,
        hmac_key: bytes | None = None,
        current_authority: Callable[[RefScope], bool] | None = None,
        material_exists: Callable[[MaterialRef], bool] | None = None,
        cache: Any = None,
    ) -> None:
        if hmac_key is not None and (not isinstance(hmac_key, bytes) or len(hmac_key) < 16):
            raise ValueError('hmac_key_must_be_at_least_16_bytes')
        self._secret = hmac_key if hmac_key is not None else os.urandom(32)
        self._current_authority = current_authority
        self._material_exists = material_exists
        self._cache = cache
        self._lock = RLock()
        # Keyed by (owner_ref, profile_id, session_id) -> {ref_id: record_dict}
        self._sessions: dict[tuple[str, str, str], dict[str, dict[str, Any]]] = {}
        # Message selections: (owner_ref, profile_id, session_id, message_id) -> selection dict
        self._message_selections: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        # Revoked scopes / sessions
        self._revoked_owners: set[str] = set()
        self._revoked_sessions: set[tuple[str, str, str]] = set()

    def _authorized(self, scope: RefScope) -> bool:
        if scope.owner_ref in self._revoked_owners or scope.session_key in self._revoked_sessions:
            return False
        if self._current_authority is None:
            return True
        try:
            return self._current_authority(scope) is True
        except Exception:
            return False

    def _mint_id(self, prefix: str, scope: RefScope, canonical_identity: str) -> str:
        if prefix not in REF_KINDS:
            raise ValueError('invalid_ref_prefix')
        payload = json.dumps(
            [prefix, scope.owner_ref, scope.profile_id, scope.session_id, canonical_identity],
            ensure_ascii=False,
            separators=(',', ':'),
        ).encode('utf-8')
        digest = hmac.new(self._secret, payload, hashlib.sha256).hexdigest()[:12]
        return f'{prefix}:{digest}'

    def _integrity_digest(self, payload: Mapping[str, Any]) -> str:
        unsigned = {k: v for k, v in payload.items() if k != 'binding_digest'}
        raw = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        return hmac.new(self._secret, raw, hashlib.sha256).hexdigest()

    def revoke_scope(
        self,
        *,
        owner_ref: str | None = None,
        profile_id: str | None = None,
        session_id: str | None = None,
    ) -> None:
        """Immediately fence an owner or specific session from resolving refs."""
        if owner_ref is None and session_id is None:
            raise ValueError('owner_or_session_required')
        with self._lock:
            if owner_ref is not None and profile_id is None and session_id is None:
                self._revoked_owners.add(owner_ref)
                for key in list(self._sessions):
                    if key[0] == owner_ref:
                        del self._sessions[key]
                for mkey in list(self._message_selections):
                    if mkey[0] == owner_ref:
                        del self._message_selections[mkey]
                if self._cache is not None and hasattr(self._cache, 'invalidate'):
                    try:
                        self._cache.invalidate(owner=owner_ref)
                    except Exception:
                        pass
            elif owner_ref is not None and profile_id is not None and session_id is not None:
                skey = (owner_ref, profile_id, session_id)
                self._revoked_sessions.add(skey)
                self._sessions.pop(skey, None)
                for mkey in list(self._message_selections):
                    if mkey[:3] == skey:
                        del self._message_selections[mkey]
            else:
                raise ValueError('full_session_scope_or_owner_required')

    def _store_record(self, scope: RefScope, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            bucket = self._sessions.setdefault(scope.session_key, {})
            ref_id = record['ref']
            existing = bucket.get(ref_id)
            if existing is None:
                bucket[ref_id] = deepcopy(record)
                return deepcopy(record)

            # Immutable canonical fields never change; read_depth upgrades monotonically,
            # occurrences merge without loss, and newer body reads update mutable
            # read-observation fields while preserving prior_revisions provenance.
            merged = deepcopy(existing)
            merged['read_depth'] = _max_read_depth(existing['read_depth'], record['read_depth'])
            merged['is_candidate'] = merged['read_depth'] in ('discovered', 'snippet')

            incoming_is_read = record.get('read_depth') in ('extracted', 'verified')
            existing_was_candidate = existing.get('read_depth') in ('discovered', 'snippet')
            old_ts = _parse_iso_ts(existing.get('retrieved_at'))
            new_ts = _parse_iso_ts(record.get('retrieved_at'))
            incoming_older = (old_ts is not None and new_ts is not None and new_ts < old_ts)

            old_entry = _revision_entry(existing)
            new_entry = _revision_entry(record)
            revision_changed = (
                (bool(new_entry['revision']) and old_entry['revision'] is not None
                 and new_entry['revision'] != old_entry['revision'])
                or (bool(new_entry['content_fingerprint']) and old_entry['content_fingerprint'] is not None
                    and new_entry['content_fingerprint'] != old_entry['content_fingerprint'])
                or (bool(new_entry['sha256']) and old_entry['sha256'] is not None
                    and new_entry['sha256'] != old_entry['sha256'])
            )

            # Preserve remote_unavailable unless a newer body read with persisted bytes recovers it.
            if existing.get('status') == 'remote_unavailable':
                if (incoming_is_read and record.get('material_ref') is not None
                        and record.get('status') == 'active' and not incoming_older):
                    merged['status'] = 'active'
                    merged.pop('unavailable_reason', None)
                else:
                    merged['status'] = 'remote_unavailable'

            if incoming_is_read and revision_changed:
                prior = list(merged.get('prior_revisions') or ())
                if incoming_older:
                    if any(new_entry.values()) and new_entry not in prior:
                        prior.append(new_entry)
                    merged['prior_revisions'] = prior
                else:
                    if any(old_entry.values()) and old_entry not in prior:
                        prior.append(old_entry)
                    merged['prior_revisions'] = prior
                    if record.get('material_ref') is not None:
                        merged['material_ref'] = deepcopy(record['material_ref'])
                    for field in ('revision', 'content_fingerprint', 'snippet', 'retrieved_at', 'title', 'excerpt'):
                        if record.get(field):
                            merged[field] = record[field]
            elif incoming_is_read and existing_was_candidate and not incoming_older:
                if record.get('material_ref') is not None:
                    merged['material_ref'] = deepcopy(record['material_ref'])
                for field in ('revision', 'content_fingerprint', 'snippet', 'retrieved_at', 'title', 'excerpt'):
                    if record.get(field):
                        merged[field] = record[field]
            else:
                if merged.get('material_ref') is None and record.get('material_ref') is not None:
                    merged['material_ref'] = deepcopy(record['material_ref'])

            if merged.get('cached_thumbnail_url') is None and record.get('cached_thumbnail_url') is not None:
                merged['cached_thumbnail_url'] = record['cached_thumbnail_url']

            for field in ('title', 'caption', 'alt', 'snippet', 'entity_hint', 'visual_category',
                          'license', 'thumbnail_url', 'content_fingerprint', 'revision', 'excerpt'):
                if not merged.get(field) and record.get(field):
                    merged[field] = record[field]
            for dim in ('width', 'height'):
                if merged.get(dim) is None and record.get(dim) is not None:
                    merged[dim] = record[dim]

            if record.get('claim_support') and record.get('claim_support') != merged.get('claim_support'):
                merged['claim_support'] = record['claim_support']

            if record.get('occurrences'):
                merged['occurrences'] = _normalize_occurrences(
                    list(merged.get('occurrences') or ()) + list(record.get('occurrences') or ())
                )
            if record.get('visual_verified') is True and merged.get('byte_sha256'):
                merged['visual_verified'] = True

            bucket[ref_id] = merged
            return deepcopy(merged)

    def issue_source_ref(
        self,
        candidate: Mapping[str, Any],
        *,
        scope: RefScope | Mapping[str, Any],
        read_depth: str | None = None,
        material_ref: Any = None,
    ) -> dict[str, Any]:
        """Issue a host-bound `src:<12hex>` ref for a public source URL."""
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            raise PermissionError('scope_authority_unavailable')
        if not isinstance(candidate, Mapping):
            raise ValueError('invalid_source_candidate')

        raw_url = candidate.get('source_url') or candidate.get('url')
        if raw_url is None and isinstance(candidate.get('material_ref'), Mapping):
            raw_url = (candidate['material_ref'].get('source_ref') or {}).get('url')
        canon_src = _safe_public_url(raw_url)
        if not canon_src:
            raise ValueError('unsafe_or_missing_source_url')

        inferred_depth = 'discovered'
        if candidate.get('body_read') is True:
            inferred_depth = 'extracted'
        elif isinstance(candidate.get('snippet'), str) and candidate['snippet'].strip():
            inferred_depth = 'snippet'
        depth = _normalize_read_depth(read_depth if read_depth is not None else candidate.get('read_depth'),
                                      default=inferred_depth)

        mat_dict = _validate_material_ref(
            material_ref if material_ref is not None else candidate.get('material_ref'),
            material_exists=self._material_exists,
        )
        # Cannot claim 'verified' without actual body read or validated material_ref.
        if depth == 'verified' and mat_dict is None and candidate.get('body_read') is not True:
            depth = 'extracted'

        occurrences = _normalize_occurrences(
            candidate.get('occurrences'),
            fallback={
                'provider': candidate.get('provider') or 'web',
                'engine': candidate.get('engine'),
                'query': candidate.get('query') or '',
                'source_url': canon_src,
                'provider_rank': candidate.get('provider_rank', candidate.get('rank')),
                'retrieved_at': candidate.get('retrieved_at') or candidate.get('observed_at') or _utc_now(),
            },
        )
        ref_id = self._mint_id('src', sc, canon_src)
        record = {
            'ref': ref_id,
            'kind': 'source',
            'scope': sc.to_dict(),
            'read_depth': depth,
            'is_candidate': depth in ('discovered', 'snippet'),
            'status': 'active',
            'verified': True,
            'unverified': False,
            'source_url': canon_src,
            'url': canon_src,
            'image_url': None,
            'thumbnail_url': None,
            'title': _clean_text(candidate.get('title') or '', 300),
            'snippet': _clean_text(candidate.get('snippet') or '', 1200),
            'caption': '',
            'alt': '',
            'license': _clean_license(candidate.get('license')),
            'provider': _clean_text(candidate.get('provider') or occurrences[0]['provider'], 64) or 'web',
            'engine': occurrences[0].get('engine'),
            'occurrences': occurrences,
            'content_fingerprint': (
                candidate['content_fingerprint'].lower()
                if isinstance(candidate.get('content_fingerprint'), str)
                and _SHA256_RE.fullmatch(candidate['content_fingerprint'])
                else None
            ),
            'revision': _clean_text(candidate.get('revision') or '', 128) or None,
            'material_ref': mat_dict,
            'retrieved_at': _clean_text(candidate.get('retrieved_at') or '', 64) or _utc_now(),
        }
        return self._store_record(sc, record)

    def issue_image_ref(
        self,
        candidate: Mapping[str, Any],
        *,
        scope: RefScope | Mapping[str, Any],
        read_depth: str | None = None,
        material_ref: Any = None,
        allow_visual_verified: bool = False,
    ) -> dict[str, Any]:
        """Issue a host-bound `img:<12hex>` ref with separate `source_ref` provenance."""
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            raise PermissionError('scope_authority_unavailable')
        if not isinstance(candidate, Mapping):
            raise ValueError('invalid_image_candidate')

        canon_img = _safe_public_url(candidate.get('image_url') or candidate.get('img_src') or candidate.get('src'))
        canon_src = _safe_public_url(candidate.get('source_url') or candidate.get('page_url') or candidate.get('url'))
        if not canon_img or not canon_src:
            raise ValueError('unsafe_or_missing_image_urls')

        canon_thumb = _safe_public_url(candidate.get('thumbnail_url') or candidate.get('thumb'))
        if canon_thumb == canon_img:
            canon_thumb = None

        mat_dict = _validate_material_ref(
            material_ref if material_ref is not None else candidate.get('material_ref'),
            material_exists=self._material_exists,
        )

        # Ensure hosting page has its own separate `src:` ref (image provenance != claim citation).
        hosting_source_depth = 'extracted' if candidate.get('provider') == 'page_extract' else 'discovered'
        hosting_src = self.issue_source_ref(
            {
                'source_url': canon_src,
                'title': candidate.get('title') or '',
                'provider': candidate.get('provider') or 'image_search',
                'engine': candidate.get('engine'),
                'query': candidate.get('query') or '',
                'provider_rank': candidate.get('provider_rank'),
                'retrieved_at': candidate.get('retrieved_at'),
                'occurrences': candidate.get('occurrences'),
            },
            scope=sc,
            read_depth=hosting_source_depth,
        )

        raw_sha = candidate.get('byte_sha256')
        byte_sha256 = raw_sha.lower() if isinstance(raw_sha, str) and _SHA256_RE.fullmatch(raw_sha) else None
        if byte_sha256 is None and mat_dict is not None:
            byte_sha256 = mat_dict['sha256'].lower()

        raw_phash = candidate.get('phash')
        phash = raw_phash.lower() if isinstance(raw_phash, str) and _PHASH_RE.fullmatch(raw_phash) else None

        # Never claim visual verification without an explicit host grant AND real downloaded bytes hash.
        visual_verified = bool(
            allow_visual_verified and byte_sha256 is not None and candidate.get('visual_verified') is True
        )

        default_depth = 'verified' if visual_verified else (
            'extracted' if candidate.get('provider') == 'page_extract' else 'discovered'
        )
        depth = _normalize_read_depth(read_depth if read_depth is not None else candidate.get('read_depth'),
                                      default=default_depth)
        if depth == 'verified' and not visual_verified:
            # Metadata discovery alone NEVER promotes an image to visually verified.
            depth = 'extracted' if candidate.get('provider') == 'page_extract' else 'discovered'

        occurrences = _normalize_occurrences(
            candidate.get('occurrences'),
            fallback={
                'provider': candidate.get('provider') or 'image_search',
                'engine': candidate.get('engine'),
                'query': candidate.get('query') or '',
                'source_url': canon_src,
                'provider_rank': candidate.get('provider_rank'),
                'retrieved_at': candidate.get('retrieved_at') or _utc_now(),
            },
        )

        identity = json.dumps([canon_img, canon_src], separators=(',', ':'))
        ref_id = self._mint_id('img', sc, identity)

        record = {
            'ref': ref_id,
            'kind': 'image',
            'scope': sc.to_dict(),
            'read_depth': depth,
            'is_candidate': depth in ('discovered', 'snippet'),
            'status': 'active',
            'verified': True,
            'unverified': False,
            'image_url': canon_img,
            'src': canon_img,
            'source_url': canon_src,
            'source_ref': hosting_src['ref'],
            'thumbnail_url': canon_thumb,
            'thumb': canon_thumb,
            'cached_thumbnail_url': None,
            'title': _clean_text(candidate.get('title') or '', 300),
            'caption': _clean_text(candidate.get('caption') or '', 1000),
            'alt': _clean_text(candidate.get('alt') or '', 500),
            'entity_hint': _clean_text(candidate.get('entity_hint') or '', 300) or None,
            'visual_category': _clean_text(candidate.get('visual_category') or '', 64) or None,
            'width': _positive_int(candidate.get('width')),
            'height': _positive_int(candidate.get('height')),
            'license': _clean_license(candidate.get('license')),
            'provider': _clean_text(candidate.get('provider') or occurrences[0]['provider'], 64) or 'image_search',
            'engine': occurrences[0].get('engine'),
            'occurrences': occurrences,
            'byte_sha256': byte_sha256,
            'phash': phash,
            'visual_verified': visual_verified,
            'cluster_id': _clean_text(candidate.get('cluster_id') or '', 128) or None,
            'is_representative': candidate.get('is_representative') if isinstance(candidate.get('is_representative'), bool) else True,
            'material_ref': mat_dict,
            'retrieved_at': _clean_text(candidate.get('retrieved_at') or '', 64) or _utc_now(),
        }
        return self._store_record(sc, record)

    def issue_evidence_ref(
        self,
        item: EvidenceItem | Mapping[str, Any],
        *,
        scope: RefScope | Mapping[str, Any],
        read_depth: str = 'verified',
        source_ref: str | None = None,
        claim_support: str | None = None,
    ) -> dict[str, Any]:
        """Issue a host-bound `evd:<12hex>` ref strictly from read/verified evidence."""
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            raise PermissionError('scope_authority_unavailable')

        ev_item = item if isinstance(item, EvidenceItem) else EvidenceItem.from_dict(item)
        mat_dict = _validate_material_ref(ev_item.material_ref, material_exists=self._material_exists)
        if mat_dict is None:
            raise ValueError('persisted_material_ref_required')

        canon_src = _safe_public_url(ev_item.material_ref.source_ref.get('url'))
        if not canon_src:
            raise ValueError('unsafe_or_missing_evidence_source_url')

        depth = _normalize_read_depth(read_depth, default='verified')
        if depth in ('discovered', 'snippet'):
            # Claim evidence must come from extracted/verified reads, never unread snippets.
            raise ValueError('evidence_requires_extracted_or_verified_read_depth')

        if source_ref is not None:
            resolved_src = self.resolve_ref(source_ref, scope=sc)
            if resolved_src is None or resolved_src['kind'] != 'source':
                raise ValueError('invalid_evidence_source_ref')
            bound_src_ref = resolved_src['ref']
        else:
            bound_src = self.issue_source_ref(
                {
                    'source_url': canon_src,
                    'provider': ev_item.evidence_kind,
                    'body_read': True,
                    'revision': ev_item.material_ref.revision,
                    'retrieved_at': ev_item.retrieved_at,
                },
                scope=sc,
                read_depth=depth,
                material_ref=ev_item.material_ref,
            )
            bound_src_ref = bound_src['ref']

        ref_id = self._mint_id('evd', sc, ev_item.evidence_id)
        locator = dict(ev_item.locator) if ev_item.locator is not None else None
        record = {
            'ref': ref_id,
            'kind': 'evidence',
            'scope': sc.to_dict(),
            'read_depth': depth,
            'is_candidate': False,
            'status': 'active',
            'verified': True,
            'unverified': False,
            'evidence_id': ev_item.evidence_id,
            'source_ref': bound_src_ref,
            'source_url': canon_src,
            'url': canon_src,
            'image_url': None,
            'thumbnail_url': None,
            'title': _clean_text(ev_item.material_ref.original_name or '', 300),
            'excerpt': _clean_text(ev_item.excerpt, 2000),
            'caption': '',
            'alt': '',
            'locator': locator,
            'evidence_kind': ev_item.evidence_kind,
            'claim_support': claim_support or ('verified_full' if depth == 'verified' else 'extracted'),
            'license': None,
            'provider': ev_item.evidence_kind,
            'engine': None,
            'occurrences': _normalize_occurrences(
                None,
                fallback={
                    'provider': ev_item.evidence_kind,
                    'engine': None,
                    'query': '',
                    'source_url': canon_src,
                    'provider_rank': 1,
                    'retrieved_at': ev_item.retrieved_at or ev_item.material_ref.fetched_at,
                },
            ),
            'material_ref': mat_dict,
            'published_at': ev_item.published_at,
            'effective_at': ev_item.effective_at,
            'retrieved_at': ev_item.retrieved_at or ev_item.material_ref.fetched_at,
        }
        return self._store_record(sc, record)

    def issue_refs(
        self,
        items: Sequence[Any] | Mapping[str, Any] | CapabilityResult | EvidencePack,
        *,
        scope: RefScope | Mapping[str, Any],
        kind: str | None = None,
        read_depth: str | None = None,
        allow_visual_verified: bool = False,
    ) -> list[dict[str, Any]]:
        """Issue scoped refs for candidates, images, read results, or an EvidencePack."""
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            raise PermissionError('scope_authority_unavailable')

        unpacked: list[Any] = []
        if isinstance(items, EvidencePack):
            unpacked = list(items.items)
        elif isinstance(items, CapabilityResult):
            data = items.to_dict().get('data')
            if isinstance(data, Mapping):
                if isinstance(data.get('candidates'), list):
                    unpacked.extend(data['candidates'])
                elif isinstance(data.get('items'), list):
                    unpacked.extend(data['items'])
                elif data.get('url') or data.get('source_url'):
                    unpacked.append(data)
        elif isinstance(items, Mapping):
            unpacked = [items]
        elif isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
            unpacked = list(items)
        else:
            raise ValueError('invalid_items_for_ref_issuance')

        issued: list[dict[str, Any]] = []
        for entry in unpacked:
            if isinstance(entry, EvidenceItem):
                issued.append(self.issue_evidence_ref(entry, scope=sc, read_depth=read_depth or 'verified'))
                continue
            if not isinstance(entry, Mapping):
                continue
            inferred_kind = kind
            if inferred_kind is None:
                if entry.get('kind') == 'image' or entry.get('image_url') or entry.get('img_src'):
                    inferred_kind = 'image'
                elif 'evidence_id' in entry and 'material_ref' in entry and 'excerpt' in entry:
                    inferred_kind = 'evidence'
                else:
                    inferred_kind = 'source'
            try:
                if inferred_kind in ('image', 'img'):
                    issued.append(
                        self.issue_image_ref(
                            entry,
                            scope=sc,
                            read_depth=read_depth,
                            allow_visual_verified=allow_visual_verified,
                        )
                    )
                elif inferred_kind in ('evidence', 'evd'):
                    issued.append(self.issue_evidence_ref(entry, scope=sc, read_depth=read_depth or 'verified'))
                elif inferred_kind in ('source', 'src'):
                    issued.append(self.issue_source_ref(entry, scope=sc, read_depth=read_depth))
            except (ValueError, KeyError, TypeError):
                # Reject unsafe/malformed individual candidates without crashing the batch.
                continue
        return issued

    def resolve_ref(
        self,
        ref_id: Any,
        *,
        scope: RefScope | Mapping[str, Any],
        strict_message: bool = False,
        return_unverified: bool = False,
    ) -> dict[str, Any] | None:
        """Strictly resolve a ref within `(owner_ref, profile_id, session_id)`.

        Unknown, malformed, model-fabricated, revoked, or cross-scope/cross-account
        refs NEVER resolve as verified.
        """
        try:
            sc = normalize_scope(scope)
        except ValueError:
            return _unverified_payload(ref_id, 'invalid_scope') if return_unverified else None

        if not self._authorized(sc):
            return _unverified_payload(ref_id, 'authority_unavailable') if return_unverified else None

        parsed = parse_ref_id(ref_id)
        if parsed is None:
            return _unverified_payload(ref_id, 'invalid_ref_format') if return_unverified else None
        canonical_ref = f'{parsed[0]}:{parsed[1]}'

        with self._lock:
            bucket = self._sessions.get(sc.session_key)
            record = bucket.get(canonical_ref) if bucket is not None else None
            if record is None:
                # Distinguish cross-scope access from unknown for diagnostics without leaking data.
                exists_elsewhere = any(
                    canonical_ref in other_bucket
                    for other_key, other_bucket in self._sessions.items()
                    if other_key != sc.session_key
                )
                reason = 'scope_mismatch' if exists_elsewhere else 'not_found'
                return _unverified_payload(canonical_ref, reason) if return_unverified else None

            rec_scope = record.get('scope') or {}
            if (
                rec_scope.get('owner_ref') != sc.owner_ref
                or rec_scope.get('profile_id') != sc.profile_id
                or rec_scope.get('session_id') != sc.session_id
            ):
                return _unverified_payload(canonical_ref, 'scope_mismatch') if return_unverified else None

            if strict_message and sc.message_id is not None and rec_scope.get('message_id') != sc.message_id:
                return _unverified_payload(canonical_ref, 'message_mismatch') if return_unverified else None

            return deepcopy(record)

    def mark_remote_unavailable(
        self,
        ref_id: str,
        *,
        scope: RefScope | Mapping[str, Any],
        reason: str = 'remote_fetch_failed',
        cached_thumbnail_url: str | None = None,
    ) -> dict[str, Any] | None:
        """Mark a bound ref as `remote_unavailable` while preserving all provenance.

        NEVER swaps `image_url` or `source_url` to a different resource.
        """
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            return None
        parsed = parse_ref_id(ref_id)
        if parsed is None:
            return None
        canonical_ref = f'{parsed[0]}:{parsed[1]}'
        clean_reason = _clean_text(reason, 128) or 'remote_fetch_failed'
        safe_cached = _safe_preview_url(cached_thumbnail_url) if cached_thumbnail_url is not None else None

        with self._lock:
            bucket = self._sessions.get(sc.session_key)
            if bucket is None or canonical_ref not in bucket:
                return None
            record = bucket[canonical_ref]
            record['status'] = 'remote_unavailable'
            record['unavailable_reason'] = clean_reason
            if safe_cached is not None and record['kind'] == 'image':
                record['cached_thumbnail_url'] = safe_cached
                if not record.get('thumbnail_url'):
                    record['thumbnail_url'] = safe_cached
                    record['thumb'] = safe_cached
            return deepcopy(record)

    def list_session_refs(
        self,
        scope: RefScope | Mapping[str, Any],
        *,
        kind: str | None = None,
    ) -> list[dict[str, Any]]:
        """List all bound refs in the authorized session scope."""
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            return []
        with self._lock:
            bucket = self._sessions.get(sc.session_key, {})
            rows = [
                deepcopy(rec)
                for rec in bucket.values()
                if kind is None or rec.get('kind') == kind or rec.get('ref', '').startswith(f'{kind}:')
            ]
        return rows

    def bind_message_selection(
        self,
        scope: RefScope | Mapping[str, Any],
        *,
        claim_citations: Sequence[str] = (),
        media_refs: Sequence[str] = (),
        candidate_refs: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Record separated claim citations, media refs, and candidates for a message.

        Strict separation:
        - `claim_citations`: accepts ONLY in-scope `src:` or `evd:` refs (NEVER `img:`).
        - `media_refs`: accepts ONLY in-scope `img:` refs (their hosting `source_ref`
          is preserved on the image record, never conflated with claim citations).
        - `candidate_refs`: process candidates, kept distinct from conclusion citations.
        - Unknown / cross-scope / fabricated / wrong-kind refs are rejected.
        """
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            raise PermissionError('scope_authority_unavailable')
        mkey = sc.message_key

        accepted_claims: list[str] = []
        accepted_media: list[str] = []
        accepted_candidates: list[str] = []
        rejected: list[dict[str, str]] = []

        def _check(ref_list: Sequence[str], allowed_kinds: tuple[str, ...], target: list[str]) -> None:
            for raw in ref_list:
                resolved = self.resolve_ref(raw, scope=sc)
                if resolved is None:
                    rejected.append({'ref': str(raw), 'reason': 'unverified_or_out_of_scope'})
                    continue
                if resolved['kind'] not in allowed_kinds:
                    rejected.append({'ref': resolved['ref'], 'reason': f"wrong_ref_kind:{resolved['kind']}"})
                    continue
                if resolved['ref'] not in target:
                    target.append(resolved['ref'])

        _check(claim_citations, ('source', 'evidence'), accepted_claims)
        _check(media_refs, ('image',), accepted_media)
        _check(candidate_refs, ('source', 'image'), accepted_candidates)

        selection = {
            'scope': sc.to_dict(),
            'claim_citations': accepted_claims,
            'media_refs': accepted_media,
            'candidate_refs': [r for r in accepted_candidates if r not in accepted_claims and r not in accepted_media],
            'rejected_refs': rejected,
        }
        with self._lock:
            self._message_selections[mkey] = deepcopy(selection)
        return deepcopy(selection)

    def export_message_bindings(
        self,
        scope: RefScope | Mapping[str, Any],
        *,
        selected_refs: Sequence[str] | None = None,
        claim_citations: Sequence[str] | None = None,
        media_refs: Sequence[str] | None = None,
        candidate_refs: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Export immutable scoped bindings keyed by canonical message identity.

        Designed to be stored inside existing native `messages.display_metadata`
        without creating a second database or re-running search on history restore.
        """
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            raise PermissionError('scope_authority_unavailable')

        with self._lock:
            bucket = self._sessions.get(sc.session_key, {})
            saved_sel = self._message_selections.get(sc.message_key) if sc.message_id else None

            if claim_citations is not None or media_refs is not None or candidate_refs is not None:
                claims = list(claim_citations or ())
                media = list(media_refs or ())
                cands = list(candidate_refs or ())
            elif saved_sel is not None:
                claims = list(saved_sel['claim_citations'])
                media = list(saved_sel['media_refs'])
                cands = list(saved_sel['candidate_refs'])
            elif selected_refs is not None:
                claims, media, cands = [], [], []
                for ref_id in selected_refs:
                    rec = bucket.get(ref_id)
                    if rec is None:
                        continue
                    if rec['kind'] == 'image':
                        media.append(ref_id)
                    elif rec['kind'] in ('source', 'evidence'):
                        claims.append(ref_id)
            else:
                claims = [
                    r for r, rec in bucket.items()
                    if rec['kind'] in ('source', 'evidence') and not rec.get('is_candidate')
                    and (sc.message_id is None or rec['scope'].get('message_id') in (None, sc.message_id))
                ]
                media = [
                    r for r, rec in bucket.items()
                    if rec['kind'] == 'image'
                    and (sc.message_id is None or rec['scope'].get('message_id') in (None, sc.message_id))
                ]
                cands = [
                    r for r, rec in bucket.items()
                    if rec.get('is_candidate') and r not in claims and r not in media
                    and (sc.message_id is None or rec['scope'].get('message_id') in (None, sc.message_id))
                ]

            # Collect every referenced binding plus linked hosting source_ref for images/evidence.
            export_ids: list[str] = []
            for group in (claims, media, cands):
                for ref_id in group:
                    rec = bucket.get(ref_id)
                    if rec is None:
                        continue
                    if ref_id not in export_ids:
                        export_ids.append(ref_id)
                    linked_src = rec.get('source_ref')
                    if isinstance(linked_src, str) and linked_src in bucket and linked_src not in export_ids:
                        export_ids.append(linked_src)

            bindings = {ref_id: deepcopy(bucket[ref_id]) for ref_id in sorted(export_ids)}
            # Filter lists strictly to exported in-scope refs of the right kind.
            valid_claims = [r for r in claims if r in bindings and bindings[r]['kind'] in ('source', 'evidence')]
            valid_media = [r for r in media if r in bindings and bindings[r]['kind'] == 'image']
            valid_cands = [r for r in cands if r in bindings and r not in valid_claims and r not in valid_media]

        payload = {
            'schema': BINDING_SCHEMA_VERSION,
            'scope': sc.to_dict(),
            'claim_citations': valid_claims,
            'media_refs': valid_media,
            'candidate_refs': valid_cands,
            'bindings': bindings,
            'exported_at': _utc_now(),
        }
        payload['binding_digest'] = self._integrity_digest(payload)
        return payload

    def restore_message_bindings(
        self,
        payload: Mapping[str, Any],
        *,
        scope: RefScope | Mapping[str, Any],
        verify_digest: bool = True,
    ) -> dict[str, Any]:
        """Restore exported message bindings into the active session scope.

        Enforces exact `(owner_ref, profile_id, session_id)` match and integrity
        digest verification. Preserves `remote_unavailable` status and original
        provenance without initiating any network search or image swap.
        """
        sc = normalize_scope(scope)
        if not self._authorized(sc):
            return {'ok': False, 'reason': 'authority_unavailable', 'restored_refs': [],
                    'claim_citations': [], 'media_refs': [], 'candidate_refs': []}

        if not isinstance(payload, Mapping) or payload.get('schema') != BINDING_SCHEMA_VERSION:
            return {'ok': False, 'reason': 'invalid_schema', 'restored_refs': [],
                    'claim_citations': [], 'media_refs': [], 'candidate_refs': []}

        raw_scope = payload.get('scope')
        try:
            payload_scope = normalize_scope(raw_scope)
        except ValueError:
            return {'ok': False, 'reason': 'invalid_payload_scope', 'restored_refs': [],
                    'claim_citations': [], 'media_refs': [], 'candidate_refs': []}

        if not payload_scope.matches_session(sc):
            return {'ok': False, 'reason': 'scope_mismatch', 'restored_refs': [],
                    'claim_citations': [], 'media_refs': [], 'candidate_refs': []}

        if verify_digest:
            supplied = payload.get('binding_digest')
            if not isinstance(supplied, str) or not hmac.compare_digest(supplied, self._integrity_digest(payload)):
                return {'ok': False, 'reason': 'integrity_mismatch', 'restored_refs': [],
                        'claim_citations': [], 'media_refs': [], 'candidate_refs': []}

        raw_bindings = payload.get('bindings')
        if not isinstance(raw_bindings, Mapping):
            return {'ok': False, 'reason': 'invalid_bindings', 'restored_refs': [],
                    'claim_citations': [], 'media_refs': [], 'candidate_refs': []}

        restored_refs: list[str] = []
        with self._lock:
            bucket = self._sessions.setdefault(sc.session_key, {})
            for ref_id, raw_rec in raw_bindings.items():
                parsed = parse_ref_id(ref_id)
                if parsed is None or not isinstance(raw_rec, Mapping) or raw_rec.get('ref') != ref_id:
                    continue
                rec_scope = raw_rec.get('scope')
                try:
                    item_scope = normalize_scope(rec_scope)
                except ValueError:
                    continue
                if not item_scope.matches_session(sc):
                    continue
                if raw_rec.get('status') not in REF_STATUSES:
                    continue
                if raw_rec.get('read_depth') not in _READ_DEPTH_RANK:
                    continue
                # Re-validate URLs on restore so tampered history can never inject javascript:/private URLs.
                if raw_rec.get('source_url') is not None and not _safe_public_url(raw_rec['source_url']):
                    continue
                if raw_rec.get('image_url') is not None and not _safe_public_url(raw_rec['image_url']):
                    continue
                if raw_rec.get('thumbnail_url') is not None and not _safe_preview_url(raw_rec['thumbnail_url']):
                    continue
                if raw_rec.get('material_ref') is not None:
                    mat = _validate_material_ref(raw_rec['material_ref'], material_exists=self._material_exists)
                    rec_copy = deepcopy(dict(raw_rec))
                    rec_copy['material_ref'] = mat
                else:
                    rec_copy = deepcopy(dict(raw_rec))
                rec_copy['verified'] = True
                rec_copy['unverified'] = False
                bucket[ref_id] = rec_copy
                restored_refs.append(ref_id)

            claims = [r for r in (payload.get('claim_citations') or ()) if r in bucket and bucket[r]['kind'] in ('source', 'evidence')]
            media = [r for r in (payload.get('media_refs') or ()) if r in bucket and bucket[r]['kind'] == 'image']
            cands = [r for r in (payload.get('candidate_refs') or ()) if r in bucket and r not in claims and r not in media]
            target_mid = sc.message_id or payload_scope.message_id
            if target_mid:
                mkey = (sc.owner_ref, sc.profile_id, sc.session_id, target_mid)
                self._message_selections[mkey] = {
                    'scope': payload_scope.to_dict(),
                    'claim_citations': claims,
                    'media_refs': media,
                    'candidate_refs': cands,
                    'rejected_refs': [],
                }

        return {
            'ok': True,
            'reason': None,
            'scope': payload_scope.to_dict(),
            'restored_refs': sorted(restored_refs),
            'claim_citations': claims,
            'media_refs': media,
            'candidate_refs': cands,
        }


# Process-local default registry for functional convenience API (SEAM-V16 S2).
# Every entry remains strictly fenced by (owner_ref, profile_id, session_id).
_DEFAULT_REGISTRY = ScopedRefRegistry()


def issue_refs(
    items: Sequence[Any] | Mapping[str, Any] | CapabilityResult | EvidencePack,
    *,
    scope: RefScope | Mapping[str, Any],
    kind: str | None = None,
    read_depth: str | None = None,
    allow_visual_verified: bool = False,
    registry: ScopedRefRegistry | None = None,
) -> list[dict[str, Any]]:
    target = _DEFAULT_REGISTRY if registry is None else registry
    return target.issue_refs(
        items,
        scope=scope,
        kind=kind,
        read_depth=read_depth,
        allow_visual_verified=allow_visual_verified,
    )


def resolve_ref(
    ref_id: Any,
    *,
    scope: RefScope | Mapping[str, Any],
    strict_message: bool = False,
    return_unverified: bool = False,
    registry: ScopedRefRegistry | None = None,
) -> dict[str, Any] | None:
    target = _DEFAULT_REGISTRY if registry is None else registry
    return target.resolve_ref(
        ref_id,
        scope=scope,
        strict_message=strict_message,
        return_unverified=return_unverified,
    )


def export_message_bindings(
    scope: RefScope | Mapping[str, Any],
    *,
    selected_refs: Sequence[str] | None = None,
    claim_citations: Sequence[str] | None = None,
    media_refs: Sequence[str] | None = None,
    candidate_refs: Sequence[str] | None = None,
    registry: ScopedRefRegistry | None = None,
) -> dict[str, Any]:
    target = _DEFAULT_REGISTRY if registry is None else registry
    return target.export_message_bindings(
        scope,
        selected_refs=selected_refs,
        claim_citations=claim_citations,
        media_refs=media_refs,
        candidate_refs=candidate_refs,
    )


def restore_message_bindings(
    payload: Mapping[str, Any],
    *,
    scope: RefScope | Mapping[str, Any],
    verify_digest: bool = True,
    registry: ScopedRefRegistry | None = None,
) -> dict[str, Any]:
    target = _DEFAULT_REGISTRY if registry is None else registry
    return target.restore_message_bindings(payload, scope=scope, verify_digest=verify_digest)


__all__ = [
    'BINDING_SCHEMA_VERSION',
    'READ_DEPTHS',
    'REF_ID_RE',
    'REF_KINDS',
    'REF_STATUSES',
    'RefScope',
    'ScopedRefRegistry',
    'export_message_bindings',
    'is_valid_ref_id',
    'issue_refs',
    'normalize_scope',
    'parse_ref_id',
    'resolve_ref',
    'restore_message_bindings',
]
