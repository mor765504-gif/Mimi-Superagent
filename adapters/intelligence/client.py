"""Explicit process-environment provider selection.

The only fallbacks are codex/agy -> LUNA_FALLBACK_MODEL on OpenRouter, and only
for an explicit quota/unavailability response; runner owns per-execution fallback.
Neutral INTELLIGENCE_* names are accepted alongside the legacy LUNA_* names.
"""
import os

from .agy_client import AgyClient, AgyClientConfig
from .azure_client import AzureClient, AzureClientConfig
from .codex_client import CodexClient, CodexClientConfig, is_hard_quota
from .openrouter_client import ClientConfig, OpenRouterClient


NEUTRAL = {'INTELLIGENCE_PROVIDER': 'LUNA_PROVIDER', 'INTELLIGENCE_MODEL': 'LUNA_MODEL',
           'INTELLIGENCE_REASONING_EFFORT': 'LUNA_REASONING_EFFORT',
           'INTELLIGENCE_FALLBACK_MODEL': 'LUNA_FALLBACK_MODEL',
           'INTELLIGENCE_FALLBACK_REASONING_EFFORT': 'LUNA_FALLBACK_REASONING_EFFORT'}


def normalize_env(env):
    """Map INTELLIGENCE_* onto LUNA_*; a conflicting pair is a configuration error."""
    result = dict(env)
    for neutral, legacy in NEUTRAL.items():
        if neutral in result:
            value = result.pop(neutral)
            if legacy in result and result[legacy] != value:
                raise ValueError('conflicting ' + neutral + ' and ' + legacy)
            result[legacy] = value
    return result


class QuotaFallbackClient:
    def __init__(self, primary, fallback, name='codex'):
        self.primary, self.fallback, self.name = primary, fallback, name

    async def call(self, *args, **options):
        return await self.primary.call(*args, **options)

    def fallback_reason(self, attempt, *, retries_exhausted=False):
        if attempt.accounting_failed or attempt.uncertain:
            return None
        if attempt.unavailable:
            return self.name + '_auth_unavailable'
        response = attempt.response
        if response is None:
            return None
        if (is_hard_quota(response) or response.status in (401, 403, 404)
                or (retries_exhausted and response.status in (502, 503))):
            return self.name + '_http_' + str(response.status)
        return None


def client_from_env(env=None, **options):
    """Build one client; invalid/missing configuration raises ValueError.

    make_port translates that error to unavailable. Synthetic env/transport
    injection supports offline tests; production defaults to process variables.
    """
    env = normalize_env(os.environ if env is None else env)
    provider = env.get('LUNA_PROVIDER', 'openrouter')
    if provider == 'openrouter':
        return OpenRouterClient(ClientConfig.from_env(env), **{k: v for k, v in options.items() if k != 'connect'})
    if provider == 'azure':
        return AzureClient(AzureClientConfig.from_env(env), **{k: v for k, v in options.items() if k != 'connect'})
    if provider in ('codex', 'agy'):
        # `connect` (agy socket) and `transport` (HTTP) are offline-test injections.
        http_options = {k: v for k, v in options.items() if k != 'connect'}
        if provider == 'codex':
            primary = CodexClient(CodexClientConfig.from_env(env), **http_options)
        else:
            primary = AgyClient(AgyClientConfig.from_env(env),
                                **{k: v for k, v in options.items() if k == 'connect'})
        if not env.get('LUNA_FALLBACK_MODEL'):
            return primary
        fallback_env = dict(env, LUNA_MODEL=env['LUNA_FALLBACK_MODEL'],
                            LUNA_REASONING_EFFORT=env.get('LUNA_FALLBACK_REASONING_EFFORT', 'low'))
        return QuotaFallbackClient(primary, OpenRouterClient(ClientConfig.from_env(fallback_env),
                                                             **http_options), name=provider)
    raise ValueError('unsupported LUNA_PROVIDER')
