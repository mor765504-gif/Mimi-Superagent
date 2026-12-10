"""DeepSeek chat completions over urllib, JSON mode. The key comes from the environment
(DEEPSEEK_API_KEY, from the existing /etc/runcaihub/secrets file via systemd) and is
never logged. Every call returns its usage so the caller can put it in Core's ledger."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from assisthub_core.usage import normalize as _normalize
from assisthub_core.usage import pricing as _pricing

DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"


def _attempt_id(response_id):
    """Core dedupes usage by attempt_id, so a response without a usable id gets a fresh
    local one rather than a shared "deepseek:None" that would swallow later calls."""
    if isinstance(response_id, str) and response_id.strip():
        return "deepseek:%s" % response_id
    return "deepseek:local:%s" % uuid.uuid4()


class ModelError(Exception):
    pass


def urllib_post(url, headers, body, timeout_s):
    try:
        with urlopen(Request(url, data=body, headers=headers, method="POST"), timeout=timeout_s) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except (URLError, TimeoutError, OSError) as exc:
        raise ModelError("network: %s" % type(exc).__name__) from None


class DeepSeek:
    def __init__(self, api_key=None, base=None, model=None, post=urllib_post, timeout_s=90.0):
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        if not self.api_key:
            raise ValueError("DEEPSEEK_API_KEY is not set")
        self.base = (base or os.environ.get("DEEPSEEK_BASE_URL") or DEFAULT_BASE).rstrip("/")
        self.model = model or os.environ.get("DEEPSEEK_MODEL") or DEFAULT_MODEL
        self.provider, self._route = _normalize.openai_compatible_route(self.base)
        self._post, self._timeout_s = post, timeout_s

    def json_chat(self, system, user, subsystem):
        """-> (parsed JSON object, usage record for Core's ledger)."""
        started_at = datetime.now(timezone.utc).isoformat()
        body = json.dumps({"model": self.model, "temperature": 0,
                           "response_format": {"type": "json_object"},
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": user}], **self._route}).encode()
        status, raw = self._post(self.base + "/chat/completions",
                                 {"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"},
                                 body, self._timeout_s)
        if status != 200:
            raise ModelError("deepseek http %d" % status)  # the body is not echoed
        data = json.loads(raw)
        usage = _pricing.price(_normalize.from_deepseek_usage(
            data.get("usage"), attempt_id=_attempt_id(data.get("id")), subsystem=subsystem,
            provider=self.provider, requested_model=self.model, response_model=data.get("model"), request_id=data.get("id") or None,
            started_at=started_at))
        try:
            content = json.loads(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError):
            raise ModelError("deepseek returned no JSON object") from None
        return content, usage
