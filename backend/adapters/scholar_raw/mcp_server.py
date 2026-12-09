#!/usr/bin/env python3
"""Stdio MCP server: raw scholarly databases (OpenAlex, Crossref, arXiv, Semantic Scholar, Europe PMC).

Stdlib only. Every tool returns compact JSON records straight from the source API so the
model can cite the database record, not a summary of it.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import signal
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

UA = "assisthub-scholar-raw/0.1"
TIMEOUT = 30
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024


def _response_timeout(signum, frame):
    raise TimeoutError("response_deadline_exceeded")


@contextmanager
def _deadline():
    """The POSIX stdio server owns the main thread, including blocking open/read.

    Nested calls retain the earlier deadline, so citation chaining shares one
    tool budget. Restore the host's alarm handler/timer after every outcome.
    """
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("response_deadline_requires_main_thread")
    previous_handler = signal.getsignal(signal.SIGALRM)
    if previous_handler is _response_timeout:
        # The outer tool call already owns the absolute budget.
        yield
        return
    previous_delay, interval = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()
    signal.signal(signal.SIGALRM, _response_timeout)
    signal.setitimer(signal.ITIMER_REAL, min(TIMEOUT, previous_delay) if previous_delay else TIMEOUT)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_delay:
            signal.setitimer(signal.ITIMER_REAL,
                             max(0.000001, previous_delay - (time.monotonic() - started)), interval)


def _get(url: str, params: dict, accept: str = "application/json") -> bytes:
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    req = urllib.request.Request(f"{url}?{q}" if q else url, headers={"User-Agent": UA, "Accept": accept})
    with _deadline(), urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        body = bytearray()
        while True:
            chunk = r.read1(min(READ_CHUNK_BYTES, MAX_RESPONSE_BYTES + 1 - len(body)))
            if not chunk:
                return bytes(body)
            body.extend(chunk)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ValueError("response_too_large")


def _abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = sorted((i, w) for w, idx in inv.items() for i in idx)
    return " ".join(w for _, w in pos)


def _oa_work(w: dict) -> dict:
    loc = w.get("primary_location") or {}
    return {
        "openalex_id": w.get("id"), "doi": w.get("doi"), "title": w.get("title"),
        "year": w.get("publication_year"), "type": w.get("type"),
        "venue": (loc.get("source") or {}).get("display_name"),
        "authors": [a["author"]["display_name"] for a in (w.get("authorships") or [])[:8]],
        "cited_by": w.get("cited_by_count"),
        "oa_url": (w.get("open_access") or {}).get("oa_url"),
        "abstract": _abstract(w.get("abstract_inverted_index"))[:2500],
    }


def openalex_search(query: str, limit: int = 10, from_year: int | None = None, to_year: int | None = None,
                    sort: str = "relevance") -> list:
    flt = []
    if from_year:
        flt.append(f"from_publication_date:{from_year}-01-01")
    if to_year:
        flt.append(f"to_publication_date:{to_year}-12-31")
    params = {"search": query, "per-page": min(int(limit), 50), "filter": ",".join(flt)}
    if sort == "cited":
        params["sort"] = "cited_by_count:desc"
    data = json.loads(_get("https://api.openalex.org/works", params))
    return [_oa_work(w) for w in data.get("results", [])]


def openalex_citations(work: str, direction: str = "cited_by", limit: int = 20) -> list:
    """work: OpenAlex id (W...) or DOI. direction: cited_by | references."""
    key = work if work.startswith("W") or work.startswith("https://openalex") else f"doi:{work.replace('https://doi.org/', '')}"
    w = json.loads(_get(f"https://api.openalex.org/works/{urllib.parse.quote(key, safe=':/')}", {}))
    wid = w["id"].rsplit("/", 1)[-1]
    flt = f"cites:{wid}" if direction == "cited_by" else f"cited_by:{wid}"
    data = json.loads(_get("https://api.openalex.org/works", {"filter": flt, "per-page": min(int(limit), 50),
                                                              "sort": "cited_by_count:desc"}))
    return [_oa_work(x) for x in data.get("results", [])]


def crossref_lookup(doi: str = "", query: str = "", limit: int = 5) -> list:
    if doi:
        items = [json.loads(_get(f"https://api.crossref.org/works/{urllib.parse.quote(doi.replace('https://doi.org/', ''))}", {}))["message"]]
    else:
        items = json.loads(_get("https://api.crossref.org/works", {"query.bibliographic": query, "rows": min(int(limit), 20)}))["message"]["items"]
    out = []
    for m in items:
        out.append({
            "doi": m.get("DOI"), "title": (m.get("title") or [""])[0], "type": m.get("type"),
            "container": (m.get("container-title") or [""])[0], "publisher": m.get("publisher"),
            "issued": (m.get("issued") or {}).get("date-parts", [[None]])[0],
            "authors": [f"{a.get('family', '')}, {a.get('given', '')}" for a in (m.get("author") or [])[:8]],
            "references": m.get("references-count"), "cited_by": m.get("is-referenced-by-count"),
            "url": m.get("URL"), "abstract": (m.get("abstract") or "")[:2500],
        })
    return out


def arxiv_search(query: str, limit: int = 10) -> list:
    raw = _get("https://export.arxiv.org/api/query", {"search_query": f"all:{query}", "max_results": min(int(limit), 50)},
               accept="application/atom+xml")
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ET.fromstring(raw).findall("a:entry", ns):
        out.append({
            "id": e.findtext("a:id", "", ns), "title": " ".join(e.findtext("a:title", "", ns).split()),
            "published": e.findtext("a:published", "", ns)[:10],
            "authors": [a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)][:8],
            "summary": " ".join(e.findtext("a:summary", "", ns).split())[:2500],
        })
    return out


def semantic_scholar_search(query: str, limit: int = 10) -> list:
    fields = "title,year,venue,authors,citationCount,externalIds,openAccessPdf,tldr,abstract"
    data = json.loads(_get("https://api.semanticscholar.org/graph/v1/paper/search",
                           {"query": query, "limit": min(int(limit), 50), "fields": fields}))
    out = []
    for p in data.get("data", []):
        out.append({
            "paper_id": p.get("paperId"), "title": p.get("title"), "year": p.get("year"), "venue": p.get("venue"),
            "authors": [a.get("name") for a in (p.get("authors") or [])[:8]], "cited_by": p.get("citationCount"),
            "doi": (p.get("externalIds") or {}).get("DOI"), "pdf": (p.get("openAccessPdf") or {}).get("url"),
            "tldr": (p.get("tldr") or {}).get("text"), "abstract": (p.get("abstract") or "")[:2500],
        })
    return out


def europepmc_search(query: str, limit: int = 10) -> list:
    data = json.loads(_get("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                           {"query": query, "format": "json", "resultType": "core", "pageSize": min(int(limit), 50)}))
    out = []
    for r in data.get("resultList", {}).get("result", []):
        out.append({
            "source": r.get("source"), "id": r.get("id"), "pmid": r.get("pmid"), "doi": r.get("doi"),
            "title": r.get("title"), "journal": (r.get("journalInfo") or {}).get("journal", {}).get("title"),
            "year": r.get("pubYear"), "authors": r.get("authorString"), "cited_by": r.get("citedByCount"),
            "abstract": (r.get("abstractText") or "")[:2500],
        })
    return out


def _schema(props: dict, required: list) -> dict:
    return {"type": "object", "properties": props, "required": required}


S, I = {"type": "string"}, {"type": "integer"}
TOOLS = {
    "openalex_search": (openalex_search, "Search OpenAlex (250M+ scholarly works, all disciplines incl. social science). sort: relevance | cited.",
                        _schema({"query": S, "limit": I, "from_year": I, "to_year": I, "sort": S}, ["query"])),
    "openalex_citations": (openalex_citations, "Citation chaining on OpenAlex. work = OpenAlex id or DOI; direction = cited_by | references.",
                           _schema({"work": S, "direction": S, "limit": I}, ["work"])),
    "crossref_lookup": (crossref_lookup, "Crossref metadata: exact DOI lookup, or bibliographic query to verify a citation.",
                        _schema({"doi": S, "query": S, "limit": I}, [])),
    "arxiv_search": (arxiv_search, "Search arXiv preprints.", _schema({"query": S, "limit": I}, ["query"])),
    "semantic_scholar_search": (semantic_scholar_search, "Search Semantic Scholar (TLDRs, citation counts, open PDFs). Rate-limited.",
                                _schema({"query": S, "limit": I}, ["query"])),
    "europepmc_search": (europepmc_search, "Search Europe PMC (includes all of PubMed) for biomedical/health literature.",
                         _schema({"query": S, "limit": I}, ["query"])),
}


def _reply(mid, result=None, error=None) -> None:
    msg = {"jsonrpc": "2.0", "id": mid}
    msg["error" if error else "result"] = error or result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


MAX_REQUEST_CHARS = 1024 * 1024


def main() -> None:
    while True:
        line = sys.stdin.readline(MAX_REQUEST_CHARS + 1)
        if not line:
            break
        if len(line) > MAX_REQUEST_CHARS:
            while line and not line.endswith('\n'):
                line = sys.stdin.readline(MAX_REQUEST_CHARS + 1)
            _reply(None, error={"code": -32600, "message": "request too large"})
            continue
        if not line.strip():
            continue
        try:
            req = json.loads(line)
        except (ValueError, RecursionError):
            _reply(None, error={"code": -32700, "message": "parse error"})
            continue
        if (not isinstance(req, dict) or not isinstance(req.get("method"), str)
                or ("jsonrpc" in req and req["jsonrpc"] != "2.0")
                or ("id" in req and (type(req["id"]) not in (str, int) and req["id"] is not None))):
            _reply(None, error={"code": -32600, "message": "invalid request"})
            continue
        mid, method = req.get("id"), req.get("method")
        params = req.get("params", {})
        if (not isinstance(params, dict)
                or (method == "tools/call" and
                    (not isinstance(params.get("name"), str)
                     or not isinstance(params.get("arguments", {}), dict)))):
            if mid is not None:
                _reply(mid, error={"code": -32602, "message": "invalid params"})
            continue
        if mid is None:
            continue  # notification
        if method == "initialize":
            _reply(mid, {"protocolVersion": req.get("params", {}).get("protocolVersion", "2025-06-18"),
                         "capabilities": {"tools": {}}, "serverInfo": {"name": "scholar-raw", "version": "0.1"}})
        elif method == "tools/list":
            _reply(mid, {"tools": [{"name": n, "description": d, "inputSchema": s,
                                    "annotations": {"readOnlyHint": True, "openWorldHint": True}}
                                   for n, (_, d, s) in TOOLS.items()]})
        elif method == "tools/call":
            p = req.get("params", {})
            fn = TOOLS.get(p.get("name"), (None,))[0]
            if fn is None:
                _reply(mid, error={"code": -32602, "message": f"unknown tool {p.get('name')}"})
                continue
            try:
                with _deadline():
                    text, err = json.dumps(fn(**(p.get("arguments") or {})), ensure_ascii=False), False
            except Exception as exc:
                text, err = f"{type(exc).__name__}: {exc}", True
            _reply(mid, {"content": [{"type": "text", "text": text}], "isError": err})
        elif method == "ping":
            _reply(mid, {})
        else:
            _reply(mid, error={"code": -32601, "message": f"method not found: {method}"})


if __name__ == "__main__":
    main()
