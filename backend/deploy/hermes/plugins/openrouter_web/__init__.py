"""OpenRouter aggregated web search (Exa + Perplexity) for the school profile."""
from __future__ import annotations


def register(ctx) -> None:
    from .provider import OpenRouterWebSearchProvider
    ctx.register_web_search_provider(OpenRouterWebSearchProvider())
