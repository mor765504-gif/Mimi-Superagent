"""Web search via OpenRouter's ``web`` plugin.

Each engine in ``OPENROUTER_WEB_ENGINES`` (default ``exa,perplexity``) runs in parallel
against a cheap model; the ``url_citation`` annotations are the search hits. Results are
merged in engine order and de-duplicated by URL. Extraction is left to another backend.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List

from plugins.web._common import BaseWebSearchProvider, provider_env, run_search, search_ok, setup_schema, web_hit

logger = logging.getLogger(__name__)

_URL = "https://openrouter.ai/api/v1/chat/completions"
_MODEL = os.environ.get("OPENROUTER_WEB_MODEL", "deepseek/deepseek-v4-flash")


def _engines() -> List[str]:
    raw = os.environ.get("OPENROUTER_WEB_ENGINES", "exa,perplexity")
    return [e.strip() for e in raw.split(",") if e.strip()]


def _one_engine(engine: str, query: str, limit: int) -> List[Dict[str, str]]:
    body = {
        "model": _MODEL,
        "max_tokens": 16,
        "messages": [{"role": "user", "content": f"Reply ok. Search query: {query}"}],
        "plugins": [{"id": "web", "engine": engine, "max_results": limit}],
        "provider": {"data_collection": "deny"},
    }
    req = urllib.request.Request(_URL, json.dumps(body).encode(), {
        "Authorization": "Bearer " + provider_env("OPENROUTER_API_KEY"),
        "Content-Type": "application/json",
        "X-Title": "hermes-school-web",
    })
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.load(resp)
    hits = []
    for ann in data["choices"][0]["message"].get("annotations") or []:
        cite = ann.get("url_citation") or {}
        if cite.get("url"):
            hits.append({"url": cite["url"], "title": cite.get("title") or "", "content": cite.get("content") or "", "engine": engine})
    return hits


class OpenRouterWebSearchProvider(BaseWebSearchProvider):
    NAME = "openrouter_web"
    DISPLAY_NAME = "OpenRouter (Exa + Perplexity)"
    KEY_ENV = "OPENROUTER_API_KEY"
    EXTRACT = False

    def search(self, query: str, limit: int = 5) -> Dict[str, Any]:
        def _body() -> Dict[str, Any]:
            engines = _engines()
            logger.info("OpenRouter web search: '%s' engines=%s limit=%d", query, engines, limit)
            with ThreadPoolExecutor(max_workers=len(engines)) as pool:
                futures = [pool.submit(_one_engine, e, query, limit) for e in engines]
            merged: List[Dict[str, str]] = []
            seen = set()
            errors = []
            for engine, fut in zip(engines, futures):
                try:
                    rows = fut.result()
                except Exception as exc:  # one engine failing must not sink the other
                    errors.append(f"{engine}: {exc}")
                    continue
                for row in rows:
                    key = row["url"].rstrip("/")
                    if key not in seen:
                        seen.add(key)
                        merged.append(row)
            if not merged and errors:
                raise RuntimeError("; ".join(errors))
            return search_ok([
                web_hit(r["url"], r["title"], f"[{r['engine']}] {r['content'][:1500]}", i + 1)
                for i, r in enumerate(merged)
            ])

        return run_search("OpenRouter", logger, _body)

    def get_setup_schema(self) -> Dict[str, Any]:
        return setup_schema("openrouter_web", "paid", "Exa + Perplexity search through OpenRouter's web plugin.",
                            key_env="OPENROUTER_API_KEY", url="https://openrouter.ai/keys")
