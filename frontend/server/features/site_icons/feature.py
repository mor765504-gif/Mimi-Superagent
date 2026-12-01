"""UI26 feature boundary for authenticated site-icon resolution and private PNG cache."""
from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any
from urllib.parse import urlsplit

from adapters.search_evidence.ref_binding import RefScope
from adapters.search_evidence.site_icons import (
    MAX_PNG,
    PublicSiteIconResolver,
    https_origin,
)

MAX_BATCH_ITEMS = 16
_CACHE_FILENAME_RE = re.compile(r'^[a-f0-9]{64}\.png$')


def _import_server_primitives():
    try:
        from server.app import Response
        from server.shared.transport import ApiError
        return Response, ApiError
    except ImportError:
        from frontend.server.app import Response
        from frontend.server.shared.transport import ApiError
        return Response, ApiError


class _NullRefRegistry:
    """Fallback read-only registry when no scoped ref registry is mounted."""

    def resolve_ref(self, ref, *, scope, return_unverified=True):
        return None


def _infer_state_root(app) -> Path:
    explicit = app.services.get('v18_state_root') or app.services.get('state_root')
    if explicit:
        root = Path(explicit).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        return root
    root = Path(tempfile.mkdtemp(prefix='mimi-v18-site-icons-')).resolve()
    os.chmod(root, 0o700)
    app.services['v18_state_root'] = root
    return root


def _build_default_resolver(app) -> PublicSiteIconResolver:
    state_root = _infer_state_root(app)
    cache_dir = (state_root / 'cache' / 'site-icons').resolve()
    staging_root = (state_root / 'staging' / 'site-icons').resolve()
    registry = app.services.get('search_ref_registry') or _NullRefRegistry()
    authority = app.services.get('public_web_authority')
    if not callable(authority):
        def authority(scope, origin):
            return isinstance(origin, str) and origin.startswith('https://')
    return PublicSiteIconResolver(
        registry=registry,
        staging_root=staging_root,
        current_public_authority=authority,
        cache_dir=cache_dir,
        cache_url_prefix='/cache/site-icons',
    )


def register(app):
    """Register `GET /cache/site-icons/<filename>` and `POST /api/features/site_icons/resolve`."""
    Response, ApiError = _import_server_primitives()
    init_lock = threading.RLock()

    def _authenticate(request) -> str:
        if request.fixture:
            return str((request.auth or {}).get('principal') or 'fixture-owner')
        auth = request.auth
        if (
            not isinstance(auth, dict)
            or auth.get('authenticated') is not True
            or not isinstance(auth.get('principal'), str)
            or not auth['principal'].strip()
        ):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        return auth['principal'].strip()

    def _get_resolver() -> PublicSiteIconResolver:
        with init_lock:
            configured = app.services.get('site_icons')
            if isinstance(configured, PublicSiteIconResolver):
                return configured
            if isinstance(configured, Mapping):
                existing = configured.get('resolver')
                if isinstance(existing, PublicSiteIconResolver):
                    return existing
                state_root = _infer_state_root(app)
                cache_dir = Path(configured.get('cache_dir') or (state_root / 'cache' / 'site-icons')).resolve()
                staging_root = Path(configured.get('staging_root') or (state_root / 'staging' / 'site-icons')).resolve()
                authority = configured.get('authority') or app.services.get('public_web_authority')
                if not callable(authority):
                    authority = lambda scope, origin: isinstance(origin, str) and origin.startswith('https://')
                resolver = PublicSiteIconResolver(
                    registry=configured.get('registry') or app.services.get('search_ref_registry') or _NullRefRegistry(),
                    staging_root=staging_root,
                    current_public_authority=authority,
                    cache_dir=cache_dir,
                    cache_url_prefix=configured.get('cache_url_prefix', '/cache/site-icons'),
                )
                app.services['site_icons'] = resolver
                return resolver
            resolver = _build_default_resolver(app)
            app.services['site_icons'] = resolver
            return resolver

    @app.cache_route('GET', '/cache/site-icons/<filename>')
    def get_cached_site_icon(request):
        _authenticate(request)
        filename = str((request.params or {}).get('filename') or '')
        if not _CACHE_FILENAME_RE.fullmatch(filename):
            raise ApiError(400, 'INVALID_ICON_NAME', 'Invalid cached site icon filename')
        resolver = _get_resolver()
        cache_dir = resolver.cache_dir
        if cache_dir is None:
            raise ApiError(404, 'NOT_FOUND', 'Cached site icon not found')
        cache_root = cache_dir.resolve()
        target = (cache_root / filename).resolve()
        if target.parent != cache_root or target.is_symlink() or not target.is_file():
            raise ApiError(404, 'NOT_FOUND', 'Cached site icon not found')
        try:
            fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as fh:
                data = fh.read(MAX_PNG + 1)
        except OSError:
            raise ApiError(404, 'NOT_FOUND', 'Cached site icon not found')
        if not 0 < len(data) <= MAX_PNG:
            raise ApiError(404, 'NOT_FOUND', 'Cached site icon not found')
        return Response(
            data,
            'image/png',
            200,
            {
                'X-Content-Type-Options': 'nosniff',
                'Cache-Control': 'private, max-age=3600',
            },
        )

    @app.route('POST', '/api/features/site_icons/resolve')
    def resolve_site_icons(request):
        principal = _authenticate(request)
        body = request.json
        if not isinstance(body, Mapping):
            raise ApiError(400, 'INVALID_JSON', 'JSON object body required')
        raw_items = body.get('items')
        if not isinstance(raw_items, list):
            raise ApiError(400, 'INVALID_ITEMS', 'items array is required')
        if len(raw_items) > MAX_BATCH_ITEMS:
            raise ApiError(400, 'TOO_MANY_ITEMS', f'At most {MAX_BATCH_ITEMS} items per batch')

        profile = str((request.auth or {}).get('profile') or 'default')
        session_id = str(body.get('session_id') or 'web-session').strip() or 'web-session'
        scope = RefScope(owner_ref=principal, profile_id=profile, session_id=session_id)
        resolver = _get_resolver()

        results: list[dict[str, Any]] = []
        for entry in raw_items:
            if not isinstance(entry, Mapping):
                results.append({'host': '', 'favicon_host': None, 'cached_favicon_url': None, 'source': 'system_fallback'})
                continue
            source_ref = entry.get('source_ref')
            source_url = entry.get('source_url')
            origin = https_origin(source_url) if isinstance(source_url, str) else None
            host = urlsplit(origin).hostname if origin else ''

            resolved = None
            if isinstance(source_ref, str) and source_ref.strip():
                resolved = resolver.resolve(source_ref.strip(), scope=scope)
            if resolved is None and origin:
                resolved = resolver.resolve_url(source_url, scope=scope)

            if isinstance(resolved, Mapping) and resolved.get('cached_favicon_url') and resolved.get('favicon_host'):
                results.append({
                    'host': host or resolved['favicon_host'],
                    'favicon_host': resolved['favicon_host'],
                    'cached_favicon_url': resolved['cached_favicon_url'],
                    'source': 'cached_favicon',
                })
            else:
                results.append({
                    'host': host,
                    'favicon_host': None,
                    'cached_favicon_url': None,
                    'source': 'system_fallback',
                })
        return {'items': results}
