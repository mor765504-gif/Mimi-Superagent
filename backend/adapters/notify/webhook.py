"""Direct sender for a WeCom group-bot webhook.

Unlike the gateway outbox this adapter performs an HTTP request. It never prints,
logs, or includes the webhook URL in result or exception text.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
import hashlib
import json
import os
import re
import threading
import time
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

WEBHOOK_ENV = "ASSISTHUB_WECOM_GROUP_WEBHOOK_URL"
MARKDOWN_LIMIT_BYTES = 4096
NEWS_ARTICLES_PER_MESSAGE = 8
_LIMITERS: dict[str, "RateLimiter"] = {}
_LIMITERS_LOCK = threading.Lock()


@dataclass(frozen=True)
class WebhookResult:
    outcome: str
    http_status: int | None
    errcode: int | None
    errmsg: str | None
    sent: int
    total: int

    def as_dict(self) -> dict:
        return asdict(self)


class RateLimiter:
    """A thread-safe sliding-window limiter for one webhook robot."""

    def __init__(self, limit: int = 20, window: float = 60.0, *,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.limit, self.window = limit, window
        self.clock, self.sleep = clock, sleep
        self._sent: deque[float] = deque()
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self.clock()
            while self._sent and now - self._sent[0] >= self.window:
                self._sent.popleft()
            while len(self._sent) >= self.limit:
                delay = max(0.0, self._sent[0] + self.window - now)
                if delay:
                    self.sleep(delay)
                now = self.clock()
                while self._sent and now - self._sent[0] >= self.window:
                    self._sent.popleft()
            self._sent.append(now)


def _chunks_utf8(content: str, limit: int = MARKDOWN_LIMIT_BYTES) -> list[str]:
    if not isinstance(content, str):
        raise ValueError("markdown content must be text")
    if limit <= 0:
        raise ValueError("markdown byte limit must be positive")

    # Treat fenced blocks separately so every transmitted piece is independently
    # renderable. Synthetic fences are added only when a block needs splitting.
    fenced = re.compile(r"(?ms)^(`{3,}[^\n]*)\n(.*?)(?:^(`{3,})[ \t]*(?:\n|$)|\Z)")
    chunks = []
    cursor = 0
    for match in fenced.finditer(content):
        chunks.extend(_split_markdown_text(content[cursor:match.start()], limit))
        opener, body = match.group(1), match.group(2)
        closer = match.group(3) or opener.split(None, 1)[0]
        original = match.group(0)
        if len(original.encode("utf-8")) <= limit:
            chunks.append(original)
        else:
            capacity = limit - len((opener + "\n\n" + closer).encode("utf-8"))
            if capacity <= 0:
                raise ValueError("markdown fence leaves no room for code content")
            for part in _split_markdown_text(body, capacity, protect_inline=False):
                if not part:
                    continue
                if not part.endswith("\n"):
                    part += "\n"
                chunks.append(opener + "\n" + part + closer)
        cursor = match.end()
    chunks.extend(_split_markdown_text(content[cursor:], limit))
    return chunks or [""]


def _split_markdown_text(text: str, limit: int, *, protect_inline: bool = True) -> list[str]:
    if not text:
        return []
    if len(text.encode("utf-8")) <= limit:
        return [text]

    protected = []
    if protect_inline:
        patterns = (r"\[[^\]\n]*\]\([^\)\n]*\)", r"(`+)(.+?)\1")
        for pattern in patterns:
            protected.extend((m.start(), m.end()) for m in re.finditer(pattern, text, re.DOTALL))

    chunks = []
    start = 0
    while start < len(text):
        used = 0
        end = start
        while end < len(text):
            size = len(text[end].encode("utf-8"))
            if used + size > limit:
                break
            used += size
            end += 1
        if end == len(text):
            chunks.append(text[start:end])
            break

        safe_ends = [pos for pos in range(start + 1, end + 1)
                     if not any(left < pos < right for left, right in protected)]
        if not safe_ends:
            raise ValueError("markdown link or inline code exceeds the byte limit")
        hard_end = safe_ends[-1]
        # Prefer paragraph, line, then whitespace boundaries; otherwise use the
        # last UTF-8 character boundary that does not cut a protected construct.
        candidates = [pos for pos in safe_ends if text[start:pos].endswith("\n\n")]
        if not candidates:
            candidates = [pos for pos in safe_ends if text[start:pos].endswith("\n")]
        if not candidates:
            candidates = [pos for pos in safe_ends if text[start:pos].endswith((" ", "\t"))]
        split_at = candidates[-1] if candidates else hard_end
        chunks.append(text[start:split_at])
        start = split_at
    return chunks


class WecomGroupWebhook:
    """Send markdown/news to a WeCom group bot without exposing its URL."""

    def __init__(self, url: str | None = None, *, timeout: float = 10.0,
                 rate_limiter: RateLimiter | None = None):
        url = url if url is not None else os.environ.get(WEBHOOK_ENV)
        if not url:
            raise ValueError(f"missing setting: {WEBHOOK_ENV}")
        try:
            parsed = urlsplit(url)
            valid = parsed.scheme in ("http", "https") and bool(parsed.hostname)
        except Exception:
            valid = False
        if not valid:
            raise ValueError(f"invalid setting: {WEBHOOK_ENV}")
        self._url = url
        self.timeout = timeout
        if rate_limiter is None:
            # Share the robot's limiter among client instances without retaining
            # the secret URL as a registry key.
            key = hashlib.sha256(url.encode("utf-8")).hexdigest()
            with _LIMITERS_LOCK:
                rate_limiter = _LIMITERS.setdefault(key, RateLimiter())
        self.rate_limiter = rate_limiter

    def send_markdown(self, content: str) -> WebhookResult:
        return self._send_many([{"msgtype": "markdown", "markdown": {"content": part}}
                                for part in _chunks_utf8(content)])

    def send_news(self, articles: list[dict]) -> WebhookResult:
        if not isinstance(articles, list) or not articles:
            raise ValueError("news articles must be a non-empty list")
        normalized = []
        for article in articles:
            if not isinstance(article, dict) or not article.get("title") or not article.get("url"):
                raise ValueError("each news article requires title and url")
            item = {key: article[key] for key in ("title", "description", "url", "picurl")
                    if article.get(key) is not None}
            normalized.append(item)
        payloads = [{"msgtype": "news", "news": {"articles": normalized[i:i + NEWS_ARTICLES_PER_MESSAGE]}}
                    for i in range(0, len(normalized), NEWS_ARTICLES_PER_MESSAGE)]
        return self._send_many(payloads)

    def _send_one(self, payload: dict) -> WebhookResult:
        self.rate_limiter.wait()
        try:
            request = Request(self._url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                              headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
            with urlopen(request, timeout=self.timeout) as response:
                status = response.getcode()
                raw = response.read()
        except HTTPError as exc:
            status = exc.code
            try:
                raw = exc.read()
            except Exception:
                raw = b""
            info = _parse_response(raw)
            outcome = "unknown" if status >= 500 else "rejected"
            return WebhookResult(outcome, status, info[0], _safe_message(info[1], self._url), 0, 1)
        except Exception as exc:
            # Transport failures can happen after the server accepted the message.
            # Do not retry: the caller receives a terminal unknown result.
            return WebhookResult("unknown", None, None, type(exc).__name__, 0, 1)
        errcode, errmsg = _parse_response(raw)
        outcome = ("ok" if status < 400 and errcode == 0 else
                   "unknown" if status >= 500 or errcode is None else "rejected")
        return WebhookResult(outcome, status, errcode, _safe_message(errmsg, self._url),
                             1 if outcome == "ok" else 0, 1)

    def _send_many(self, payloads: list[dict]) -> WebhookResult:
        confirmed = 0
        last = None
        for payload in payloads:
            result = self._send_one(payload)
            confirmed += result.sent
            last = result
            if result.outcome != "ok":
                return WebhookResult(result.outcome, result.http_status, result.errcode,
                                     result.errmsg, confirmed, len(payloads))
        return WebhookResult("ok", last.http_status if last else None,
                             last.errcode if last else 0, last.errmsg if last else None,
                             confirmed, len(payloads))


def _parse_response(raw: bytes) -> tuple[int | None, str | None]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        return None, "invalid response body"
    if not isinstance(value, dict):
        return None, "invalid response body"
    errcode = value.get("errcode")
    if isinstance(errcode, bool) or not isinstance(errcode, int):
        errcode = None
    errmsg = value.get("errmsg")
    return errcode, errmsg if isinstance(errmsg, str) else None


def _safe_message(message: str | None, url: str) -> str | None:
    return message.replace(url, "[redacted]") if message else message
