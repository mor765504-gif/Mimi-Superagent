"""ChatGPT share link -> Markdown.

Only https://chatgpt.com/share/<id> (and the legacy https://chat.openai.com/share/<id>)
is accepted. The page is fetched with a narrow client: allowlisted hosts only, every
redirect re-checked, the host's addresses must be public (checked locally when fetching
directly; through SHARE_INTAKE_HTTPS_PROXY the proxy resolves), bounded time, bounded
size and at most one retry. Nothing else on the internet is reachable through here.

The conversation is rebuilt from the page's embedded React Flight payload (or the older
__NEXT_DATA__ JSON). The approach follows vl3c/ChatPeek's documented behaviour; the code
is an independent stdlib implementation (ChatPeek's repository ships no license file).
Like ChatPeek's defaults, and without an option to change it here, the export leaves out:
  - internal reasoning (content types thoughts, reasoning_recap)
  - tool traffic (role tool, tool_response / execution_output, messages addressed to a tool)
  - model editable context (the user's memory/instructions block)
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ALLOWED_HOSTS = ("chatgpt.com", "chat.openai.com")
SHARE_PATH = re.compile(r"^/share/[A-Za-z0-9-]{8,80}/?$")
MAX_BYTES = 32 * 1024 * 1024  # long conversations already exceed 9 MB of page
TIMEOUT_S = 20.0
MAX_REDIRECTS = 3
RETRY_DELAY_S = 3.0
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")

# failure categories the user is told about; nothing is guessed beyond these
REASONS = ("invalid_url", "deleted", "private", "rate_limited", "network_error", "unsupported_page")


class ShareError(Exception):
    def __init__(self, reason, detail=""):
        assert reason in REASONS
        super().__init__("%s: %s" % (reason, detail) if detail else reason)
        self.reason, self.detail = reason, detail


# ---- URL policy -------------------------------------------------------------

def check_share_url(url):
    """-> the normalised URL, or ShareError(invalid_url). No network access."""
    try:
        parts = urlsplit(str(url).strip())
    except ValueError:
        raise ShareError("invalid_url", "unparseable") from None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or host not in ALLOWED_HOSTS:
        raise ShareError("invalid_url", "not a ChatGPT share link")
    if parts.username or parts.password or parts.port not in (None, 443):
        raise ShareError("invalid_url", "credentials or port in the link")
    if not SHARE_PATH.match(parts.path):
        raise ShareError("invalid_url", "not a /share/ path")
    return "https://%s%s" % (host, parts.path.rstrip("/"))


def find_share_url(text):
    """The first share link in a chat message, or None. Other links never match."""
    for match in re.finditer(r"https://[^\s<>\"'）)】]+", text or ""):
        try:
            return check_share_url(match.group(0).rstrip(".,;!?，。；！？"))
        except ShareError:
            continue
    return None


def _public_host(host, resolve=socket.getaddrinfo):
    """Every address the host resolves to must be public (no loopback, RFC1918, link-local...)."""
    try:
        infos = resolve(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ShareError("network_error", "dns: %s" % type(exc).__name__) from None
    addresses = {info[4][0] for info in infos}
    if not addresses or not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
        raise ShareError("invalid_url", "host does not resolve to public addresses only")


# ---- fetch --------------------------------------------------------------------

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # surface 3xx to the caller, which re-checks the target itself


def _open(url, proxy):
    handlers = [_NoRedirect()]
    handlers.append(ProxyHandler({"https": proxy} if proxy else {}))  # {} = ignore env proxies
    opener = build_opener(*handlers)
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml",
                                "Accept-Language": "en-US,en;q=0.9", "Referer": "https://chatgpt.com/"})
    return opener.open(req, timeout=TIMEOUT_S)


def _read_capped(resp):
    body = resp.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ShareError("unsupported_page", "page larger than %d bytes" % MAX_BYTES)
    return body


def _classify(status):
    if status in (404, 410):
        return "deleted"
    if status in (401, 403):
        return "private"
    if status == 429:
        return "rate_limited"
    return "network_error"


def http_fetch(url, proxy=None, resolve=socket.getaddrinfo, opener=_open):
    """One page, following at most MAX_REDIRECTS allowlisted redirects. -> (final_url, html)."""
    for _ in range(MAX_REDIRECTS + 1):
        host = urlsplit(url).hostname
        if not proxy:  # through a proxy the proxy resolves the name; the host allowlist is the guard
            _public_host(host, resolve)
        try:
            resp = opener(url, proxy)
        except HTTPError as exc:
            if 300 <= exc.code < 400 and exc.headers.get("Location"):
                target = urljoin(url, exc.headers["Location"])
                t = urlsplit(target)
                if t.scheme != "https" or (t.hostname or "").lower() not in ALLOWED_HOSTS:
                    raise ShareError("unsupported_page", "redirect leaves ChatGPT") from None
                if not SHARE_PATH.match(t.path):
                    raise ShareError("private", "redirected away from the share page") from None
                url = check_share_url(target)
                continue
            raise ShareError(_classify(exc.code), "http %d" % exc.code) from None
        except (URLError, TimeoutError, OSError) as exc:
            raise ShareError("network_error", type(exc).__name__) from None
        with resp:
            return url, _read_capped(resp).decode("utf-8", "replace")
    raise ShareError("unsupported_page", "too many redirects")


def fetch_share(url, proxy=None, fetch=http_fetch, sleep=time.sleep):
    """Validated URL -> HTML. One retry, only for rate limiting and network trouble."""
    url = check_share_url(url)
    try:
        return fetch(url, proxy)[1]
    except ShareError as exc:
        if exc.reason not in ("rate_limited", "network_error"):
            raise
    sleep(RETRY_DELAY_S)
    return fetch(url, proxy)[1]


# ---- page -> conversation -----------------------------------------------------

class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts, self._attrs, self._buf = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._attrs, self._buf = dict(attrs), []

    def handle_endtag(self, tag):
        if tag == "script" and self._buf is not None:
            self.scripts.append((self._attrs, "".join(self._buf)))
            self._attrs, self._buf = None, None

    def handle_data(self, data):
        if self._buf is not None:
            self._buf.append(data)


def _scripts(html):
    parser = _Scripts()
    parser.feed(html)
    return parser.scripts


ENQUEUE = "streamController.enqueue("


def flight_payload(html):
    """The flattened Flight list from the first enqueue() call that carries one, or None."""
    decoder = json.JSONDecoder()
    for _attrs, text in _scripts(html):
        start = 0
        while True:
            at = text.find(ENQUEUE, start)
            if at < 0:
                break
            start = at + len(ENQUEUE)
            quote = text.find('"', start)
            if quote < 0 or quote - start > 5:
                continue
            try:
                chunk, start = decoder.raw_decode(text, quote)
            except ValueError:
                continue
            if isinstance(chunk, str) and chunk.lstrip().startswith("["):
                try:
                    value = json.loads(chunk)
                except ValueError:
                    continue
                if isinstance(value, list):
                    return value
    return None


def decode_flight(flat):
    """Flight's flattened list -> the top-level {key: value} mapping.

    Integers are references into the list; object keys written "_N" name the string at
    index N. Negative integers are sentinels (undefined, NaN...) and stay as they are.
    """
    cache = {}

    def key(raw):
        if isinstance(raw, str) and raw.startswith("_") and raw[1:].isdigit():
            idx = int(raw[1:])
            if 0 <= idx < len(flat) and isinstance(flat[idx], str):
                return flat[idx]
        return raw

    def resolve(value, depth=0):
        if depth > 200:
            return None
        if type(value) is int:
            if not 0 <= value < len(flat):
                return value
            if value not in cache:
                cache[value] = None  # a cycle resolves to None instead of recursing forever
                cache[value] = resolve(flat[value], depth + 1)
            return cache[value]
        if isinstance(value, list):
            return [resolve(v, depth + 1) for v in value]
        if isinstance(value, dict):
            return {key(k): resolve(v, depth + 1) for k, v in value.items()}
        return value

    out = {}
    items = iter(flat[1:])
    for k in items:
        v = next(items, None)
        if isinstance(k, str) and k not in out:
            out[k] = resolve(v)
    return out


SKIPPED_TYPES = ("thoughts", "reasoning_recap", "tool_response", "execution_output", "model_editable_context",
                 "system_error", "tether_browsing_display", "tether_quote", "computer_output")
PRIVATE_USE = re.compile("[-]")
CITATION = re.compile(r"\s*(?:cite|navlist|filecite|entity)?(?:turn\d+\w*)+[^\s,.;]*")


def _clean(text):
    return CITATION.sub("", PRIVATE_USE.sub("", text or "")).strip()


def _message_text(message):
    """The user-visible text of one message, or "" when it must not be exported."""
    role = ((message.get("author") or {}).get("role"))
    if role not in ("user", "assistant"):
        return ""  # system and tool messages are never exported
    recipient = message.get("recipient")
    if recipient not in (None, "all"):
        return ""  # addressed to a tool (a search query, python code to run)
    meta = message.get("metadata") or {}
    if meta.get("is_visually_hidden_from_conversation"):
        return ""
    content = message.get("content") or {}
    ctype = content.get("content_type")
    if ctype in SKIPPED_TYPES:
        return ""
    if ctype == "code":
        lang = content.get("language") if content.get("language") not in (None, "unknown") else ""
        body = str(content.get("text") or "").rstrip("\n")
        return "```%s\n%s\n```" % (lang, body) if body else ""
    parts = []
    for part in content.get("parts") or []:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict):
            ptype = part.get("content_type") or part.get("type")
            if ptype == "text" and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif ptype in ("image_asset_pointer", "file"):
                parts.append("*[图片或附件未包含]*")
    for att in meta.get("attachments") or []:
        if isinstance(att, dict) and att.get("name"):
            parts.append("*[附件：%s]*" % str(att["name"]).replace("\n", " "))
    return _clean("\n\n".join(p for p in parts if p and p.strip()))


def _modern(decoded):
    routes = decoded.get("loaderData") or {}
    route = next((v for k, v in routes.items() if k.startswith("routes/share.") and isinstance(v, dict)), None)
    response = (route or {}).get("serverResponse") or {}
    if isinstance(response, dict) and response.get("type") == "error":
        # a gone or unshared conversation still answers 200, with the reason in the payload
        words = str(response.get("error") or "").lower()
        raise ShareError("deleted" if ("delet" in words or "not found" in words) else "private",
                         "the share page reports an error")
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, dict):
        return None
    mapping = data.get("mapping") or {}
    order = [e.get("id") for e in data.get("linear_conversation") or [] if isinstance(e, dict)]
    messages = [(mapping.get(i) or {}).get("message") for i in order]
    return data.get("title"), [m for m in messages if isinstance(m, dict)]


def _legacy(html):
    for attrs, text in _scripts(html):
        if attrs.get("id") == "__NEXT_DATA__":
            try:
                data = json.loads(text)["props"]["pageProps"]["serverResponse"]["data"]
            except (ValueError, KeyError, TypeError):
                return None
            nodes = data.get("linear_conversation") or []
            return data.get("title"), [n.get("message") for n in nodes if isinstance(n, dict)
                                       and isinstance(n.get("message"), dict)]
    return None


def parse_share_html(html):
    """-> {"title", "turns": [{"role", "text"}]}; ShareError(unsupported_page) when the page
    has no conversation this parser understands."""
    found = None
    flat = flight_payload(html)
    if flat is not None:
        found = _modern(decode_flight(flat))
    if found is None:
        found = _legacy(html)
    if found is None:
        raise ShareError("unsupported_page", "no conversation payload on the page")
    title, messages = found
    turns = []
    for message in messages:
        text = _message_text(message)
        if text:
            turns.append({"role": message["author"]["role"], "text": text})
    if not turns:
        raise ShareError("unsupported_page", "the conversation has no visible messages")
    return {"title": _clean(title) if isinstance(title, str) else "", "turns": turns}


def to_markdown(conversation):
    title = conversation["title"] or "ChatGPT 对话"
    lines = ["# %s" % title, ""]
    for turn in conversation["turns"]:
        lines += ["### %s" % ("User" if turn["role"] == "user" else "ChatGPT"), "", turn["text"], ""]
    return "\n".join(lines).rstrip() + "\n"


def filename_for(title):
    """A download filename from the title: no path characters, bounded length."""
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", title or "").strip(" .") or "conversation"
    name = re.sub(r"\s+", "-", name)
    while len(name.encode("utf-8")) > 80:
        name = name[:-1]
    return name + ".md"
