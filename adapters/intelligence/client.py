"""Explicit process-environment provider selection, without fallback or file I/O."""
import os

from .azure_client import AzureClient, AzureClientConfig
from .openrouter_client import ClientConfig, OpenRouterClient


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
    raise ValueError('unsupported LUNA_PROVIDER')
