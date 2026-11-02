# P3 general web search transport

This component supplies host-side public read search, not an OpenRouter web
plugin. The `e949810` P3 baseline has no WebSearchPort Protocol; its existing
`public_tools` factory is the integration seam. This package does not modify P3,
change tool permissions, deploy, read credentials or send model requests.

DuckDuckGo HTML is the single provider. It needs no key or arbitrary public
SearXNG instance, and uses Python's HTMLParser without ddgs or a browser.
DuckDuckGo documents a [non-JavaScript HTML interface](https://duckduckgo.com/duckduckgo-help-pages/features/non-javascript).
The coordinator checked that help page; a successful live search from the Hong
Kong VPS remains unverified. There is no keyed fallback or provider failover.

## Runtime dependencies and limits

- Python **3.9+**, the repository's `adapters.public_research.evidence` module;
  the optional tool helper also imports `adapters.intelligence.policy`.
- `curl` executable on PATH, HTTPS/TLS support and the system CA certificate
  bundle. No new Python packages, keys or configuration files. For Debian/Ubuntu,
  the coordinator can install/verify `python3`, `curl`, `ca-certificates` during
  the separately authorized deployment. No credentials/environment files change.
- `timeout_s` defaults to 10 seconds, maximum 30. Curl `--max-time` covers DNS,
  connection, headers and body; async `wait_for` bounds the entire invocation.
  Timeout/cancellation kills the child, drains finite remaining pipe data in
  bounded chunks, then reaps it (avoiding wait-on-paused-stdout deadlock). Process cleanup adds a small
  scheduling/reaping overhead; no worker thread remains reading a slow response.
- Body maximum 200,000 bytes, headers maximum 32,768 bytes; a bounded pipe reader
  additionally enforces limits without trusting Content-Length or the installed
  curl version's `--max-filesize` streaming behavior. Compressed bodies and
  non-UTF-8 HTML are rejected. No retries, sleeps, next-page calls or result fetches.
- Result default 5, maximum 10; URL 4,096 characters, title 300, snippet 1,000;
  query maximum 8,000 characters, up to 20 host domains. Invalid arguments return
  `unavailable/search_invalid_arguments` without HTTP. Domains are ASCII hostname
  or public IP strings; host and subdomains match after case/trailing-dot normalization.
  All `!` and query control characters are rejected to prevent DDG bang redirects.

Only `https://html.duckduckgo.com/html/` receives the form POST. Curl `-q` ignores
`.curlrc`; proxy settings are explicitly disabled and child environment excludes
host variables. No cookies, authorization, netrc, referer, redirect following or
page scripts. Query is passed on stdin, not in curl argv or a request URL.
Result DDG `/l/?uddg=...` wrappers are decoded locally and never requested.
Result URLs must satisfy P3 public-URL policy before optional domain filtering and
source creation. These are syntactic URL checks, not DNS verification of result
hosts: no result host is contacted. Later page fetch must use P3's separate
DNS/redirect-checking PublicTextPort. Allowlisted domains filter output locally;
they do not constrain DDG's actual search index. The query itself is sent to DDG;
do not use this public tool for private conversation, tokens or owned-only data.

Curl's documented flags are [`--max-time`](https://curl.se/docs/manpage.html#--max-time)
and [`--disable` / first-position `-q`](https://curl.se/docs/manpage.html#--disable).

## Contract

```python
from adapters.web_search import DuckDuckGoSearch

search = DuckDuckGoSearch()  # no I/O until search()
result = await search.search("Python release", allowed_domains=["python.org"],
                             max_results=5, timeout_s=10, max_bytes=200000)
```

Returns a dict containing `status`, `results`, `sources`, `coverage_gaps`.
Each result has `url`, `title`, `snippet`, `source_id`. Each source is generated
from the actual search response, with `origin=duckduckgo_html_search`,
`locator=search_result`, `verification_level=source_linked`, `excerpt_hash=None`.
The snippet is untrusted search text and never verifies target-page content.
P3's current normalize step conservatively emits `provider_annotation` origin
and keeps sources linked; it does not preserve this search origin/locator as a
matched page. A model-supplied link cannot add a remembered source.

| Status | Meaning / coverage gap |
| --- | --- |
| `ok` | Recognized HTML results; bounded and filtered, never exhaustive |
| `ok`, empty | Explicit no-results marker: `search_no_results`; valid result rows all rejected by URL/domain policy: `search_results_filtered` |
| `rate_limited` | HTTP 429: `search_rate_limited`; HTTP 202 or recognized HTML challenge: `search_challenge` |
| `unavailable` | Timeout, missing curl, connection/TLS/process failure, rejected redirect, HTTP failure, oversized or invalid response |

Operational errors carry fixed codes only, no raw exceptions, stderr, bodies,
locations or headers. Unknown 200 HTML and incomplete result containers return
`search_response_unrecognized`, not a successful empty search. Task cancellation
propagates `asyncio.CancelledError`. No automatic CAPTCHA solving or bypass.
Empty results do not establish that information is absent.

## Host integration after P34W merge (coordinator-owned)

Use `search_tool` inside P3's existing per-execution `public_tools(...).build`.
That helper records transport sources/gaps after filtering, deduplicates evidence,
and exposes only `query` to the model. It uses the existing P2 ReadTool API.

```python
# adapters/public_research/intelligence.py (example; not changed in this package)
from adapters.web_search.tools import search_tool

# Add web_search=None to public_tools(...) and make_execution_port(...).
# Inside build(collected, gaps, domains), before returning ReadToolRegistry(tools):
if web_search is not None:
    tools.append(search_tool(web_search, collected, gaps, domains))
# Pass web_search=web_search into public_tools(...) from make_execution_port.
```

The trusted host constructs `DuckDuckGoSearch()`, supplies it via `web_search`,
and adds `search_web` to its `ExecutionContext.allowed_tools`. Retain existing
GitHub and public_text transports. No model authority fields, keys, private
context or output links are used as HTTP configuration. Every invocation uses
one `local_calls` allowance; the baseline P3 `web_calls` budget maps to that
counter through RunnerPort. Do not add provider plugins or another budget debit.
Reconcile these illustrative lines with P34W's final factory signatures before
connecting it. The helper uses a maximum of five results per model tool call.

## Offline verification

From the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters/web_search/tests -v
```

All search data is fixture/fake HTTP; curl-process tests replace process creation
with consuming short-chunk fake pipes. One cleanup check launches a local Python
writer into stdout to exercise a full pipe; it performs no HTTP/DNS/socket operation.
No test executes curl. The
boundary tests use the real ReadToolRegistry, RunnerPort and P3 WebAdapter with
a fake model client: source links come from HTTP fixtures, output claims reference
those sources, and zero local budget prevents both model and HTTP calls. No
socket bind is needed. The coordinator's local `.private/P3-WEB/RETURN.md`
records the observed red/green commands, results and deployment handoff.

## Manual production smoke (not executed here)

The coordinator first verifies dependencies and the host's direct HTTPS egress;
then, from the deployed repository root, runs one public query:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m adapters.web_search.smoke "Python documentation" --domain python.org --max-results 3 --timeout 10
```

Summary JSON includes status, result/source counts, gaps and verification levels;
it excludes query, URLs, titles, snippets and raw HTML. Exit 0 requires at least
one result, exit 2 means unavailable/empty, exit 3 means rate limited/challenged.
This command reaches DDG and the query may remain in shell history/CLI argv.
After integrating the host, separately check a real P3 tool turn, domain policy,
local budget and receipt/usage path; standalone smoke does not prove integration.

Rollback: remove the host's `web_search` argument and `search_web` permission;
existing GitHub/known-URL tools remain the baseline. No schema migration or state
cleanup is needed. HTML layout drift, IP throttling/challenges and upstream terms
may make DDG unavailable; this implementation reports those states without a
fallback. Network/TLS/process behavior and live Hong Kong egress need production
verification; local fixture success is not live acceptance.
