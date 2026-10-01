"""Explicit process-environment provider selection.

The only fallback is codex -> LUNA_FALLBACK_MODEL on OpenRouter, and only for an
explicit quota/unavailability response; runner owns per-execution fallback.
"""
import os

from .azure_client import AzureClient, AzureClientConfig
from .codex_client import CodexClient, CodexClientConfig, is_hard_quota
from .openrouter_client import ClientConfig, OpenRouterClient


class QuotaFallbackClient:
    def __init__(self, primary, fallback):
        self.primary, self.fallback = primary, fallback

    async def call(self, *args, **options):
        return await self.primary.call(*args, **options)

    def fallback_reason(self, attempt, *, retries_exhausted=False):
        if attempt.accounting_failed or attempt.uncertain:
            return None
        if attempt.unavailable:
            return 'codex_auth_unavailable'
        response = attempt.response
        if response is None:
            return None
        if (is_hard_quota(response) or response.status in (401, 403, 404)
                or (retries_exhausted and response.status in (502, 503))):
            return 'codex_http_' + str(response.status)
        return None


def client_from_env(env=None, **options):
    """Build one client; invalid/missing configuration raises ValueError.

    make_port translates that error to unavailable. Synthetic env/transport
    injection supports offline tests; production defaults to process variables.
    """
    env = os.environ if env is None else env
    provider = env.get('LUNA_PROVIDER', 'openrouter')
    if provider == 'openrouter':
        return OpenRouterClient(ClientConfig.from_env(env), **options)
    if provider == 'azure':
        return AzureClient(AzureClientConfig.from_env(env), **options)
    if provider == 'codex':
        primary = CodexClient(CodexClientConfig.from_env(env), **options)
        if not env.get('LUNA_FALLBACK_MODEL'):
            return primary
        fallback_env = dict(env, LUNA_MODEL=env['LUNA_FALLBACK_MODEL'],
                            LUNA_REASONING_EFFORT=env.get('LUNA_FALLBACK_REASONING_EFFORT', 'low'))
        return QuotaFallbackClient(primary, OpenRouterClient(ClientConfig.from_env(fallback_env), **options))
    raise ValueError('unsupported LUNA_PROVIDER')
