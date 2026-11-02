# Q native search checkpoint — 2026-10-07

Fixed tested source: `58f63da1f16be2bab89de1d99e5daff1a1bea4f1`.
Base: released I0 `65414e32dd88bee795e66dfcf41f739ab5394aea`.
Census checkpoint: `e0773dfd88afc7d56bc9ffbec3e8968f8726b9be`.
Later documentation commits do not change these tested baselines.

## Accepted scope

Q1–4 native lookup/coverage checkpoint only. Default MCP factory constructs
actual bounded OpenAlex/Crossref HTTP ports; explicit injected ports remain
supported. Real local HTTP probes use deterministic public DNS/peer and socket
transport seams. They exercise the actual provider, HTTP parser, service and MCP
factory, without external provider/authentication or production activation.
Lookup stops after usable results; trusted coverage can continue. Duplicate works
retain provider/page/rank/query/time occurrences and unread discovery status.
Continuation remains query-bound. Missing authority, partial results, cancellation,
byte limits, deadlines and private destination denial remain explicit. No paid
fallback was introduced.

P0 reviewed the existing research-service-census.md and accepted preservation of
all maintained consumers and delegated lifecycle/results/attempt usage. There is
zero justified shrink: no ResearchService/public_research deletion or migration,
and no ResearchOS scholarly-state change. Acceptance reused this census.

## Verification

| Role | Requested model / runtime | Fixed candidate | Observed result |
|---|---|---|---|
| Q implementer | Sol6.1 high CLI; session 01a11598-1129-78e0-a55b-18df6b0909eb | source above | 91 directly affected native HTTP checks pass |
| Fresh independent acceptance | Luna high CLI; session 01a115be-a81c-7d72-9867-ed205f9d4d06 | read-only archive of source above | 142 search package tests and 8 independently authored local HTTP probe groups pass, no skips |
| C1 coordination/Git | fixed archive binding | source above | archived regular files and symlinks compared after acceptance, unchanged; source branch pushed and remote commit verified |

Independent groups cover default-factory lookup/coverage, duplicate page
provenance, continuation rejection/resume, authorization and malformed partial
results, cancellation, byte/private-DNS/route limits, and absolute deadlines.
Fourteen synthetic local GETs were observed. Raw process logs and synthetic
scratch remain private; no credentials, databases or raw sessions are published.
The reviewer mistakenly attempted read-only Git identity commands in the archive;
these failed without changes. C1 supplies and verifies the archive/commit binding.
A repeated synthetic fixture cursor was corrected in the private probe; no product
repair was needed.

## Open gates and ownership

At this native checkpoint D16 and XG3 were open; their subsequent bounded
acceptance is recorded below. Native external availability/recall,
real provider TLS/authentication, deployed/autonomous ResearchOS activation and
production/user acceptance are unverified.

Q retains exclusive extraction/ranking/cache and associated test ownership until
a concrete consumer/API/path/test freeze is explicitly handed to L. Shared Core
remains I0-only. P0 retains integration and merge authority.


## 2026-10-08 D16, actual ROS consumer and final composition

D16 fixed source `d28e6f6e8571ab64f268e5ff7083e4c1277434d4` adds the bounded
search_evidence/host_web.py port and approved P34 EventExecution/SignedResearch
wiring. Existing injected ports remain supported. Trusted lookup is default;
coverage requires explicit trusted policy. Native provider/page attempts share the
same ExecutionRequest web_calls budget, including failures; missing/invalid budget
fails closed. Canonical query digest is reused. Detached discovery-export/v1 retains
actual capability data and every occurrence without fetching or evidence promotion.
Execution/turn/current authority, domain intersection and cancellation remain bound.

Same Sol passed17 focused +62 affected +9 actual signed-boundary checks. Fresh
Luna CLI/high `01a11bc0-d5b3-7402-a6bc-015a8b81a883` initially passed9 independent
probes and stopped one revocation probe at its incorrect success expectation.
P0 disposition retained that original FAIL as TEST_HARNESS_EXPECTATION. The same
Luna checked only the failed probe's remaining assertions plus one negative
control: both passed without product change or rerunning9. Revoked authority
correctly returns JSONRPC -32000/SERVICE_REJECTED; zero result rows and a running
request are not reported as cancellation. One actual provider attempt retained
one matching durable usage ledger row and handoff usage_ref; ACK emptied spool.
Attempt usage_refs_json remains NULL and revoked read/recovery unavailable. These
are explicit limitations, not lost ledger accounting; no grant bypass or new Core
accounting interface was introduced. Private fixture path errors are retained.

P0-approved XG3 uses the REAL existing ResearchOS-led ordered API, without ROS
product edits or a retrospective importer. AssistHub source remains d28 above;
ROS checkout source was verified as `ed1aa0fd3fef7c54f694f02cb94297a5511b848d`.
Existing environments were initially incompatible, so an authorized private
Python3.12 venv used exact declared ROS roots pypdf6.10.0, mcp1.30.0 and
websocket-client1.8.0 with declared transitives. Shared runtimes were not changed.
Same Sol ran one scenario; fresh Luna CLI/high
`01a11bf0-1e12-7ba1-8703-883813126986` independently ran it once in fresh state:
35 checks,18 real MCP business calls,2 ROS-owned queries,3 stable candidates,
6 occurrences and6 local native fixture HTTP requests, exit0. Query registration
preceded discovery; exact replay added no query/HTTP or duplicate rows. Explicit
synthetic ROS decisions/reasons were preserved. Duplicate capture keys and changed
metadata/observations were rejected atomically; changed observations required a
new ROS-owned query. Private reading/literature/effect tables stayed empty.
The first Luna invocation wrongly tried to delegate itself and ran no probe;
that zero-run error is retained. C1 verified CLI and turn_context model/effort,
corrected the same executor's role, and the actual acceptance followed. This is
local real SDK/API acceptance only, not deployed/autonomous retrieval, real provider
availability, MaterialRef resolution, reading/adoption/Zotero or a library run.

Final reconciliation preserves historical29958 merge8134472a and explicitly merges
P0-released D17 `e900cb8173ced5e323eefe3bdae442f5e7ee98d7` into exact tested
composition `b112cc77eea5d9a49a25a70b304d406ddaec0cf9`. Fresh fetch matched released
main. Additional D17 source changed Core/P/Google boundaries; Q product bytes
remained unchanged. Same Sol ran ONE existing signed happy-path probe on this
composition: actual AF_UNIX Core→signed P34→native HTTP→saved result/read/replay/
usage, exit0. Three HTTP pages, one saved result and two usage rows/refs persisted;
replay and detached-result mutation caused no extra HTTP and no persisted mutation.
The first setup attempt failed on0755 private state before any Core/native calls;
correcting only scratch to0700 yielded the pass. The earlier813447 preparation was
interrupted before test execution, not counted as PASS. No9/native/Core/ROS suite
repeat or additional Luna was needed for unchanged Q product.

The final difference against released D17 contains only24 Q-owned source/test/doc
paths: Search package, the three approved P34 files, this note and accepted census.
No Core/public_research/ResearchOS/P/L/E product edits. C1 prepares a Draft PR and
standard CI; this note is not CI acceptance and later upload commit does not
retag tested b112cc77 or earlier independent baselines. P0 alone integrates/merges.
Q extraction/ranking/cache ownership remains Q pending explicit L consumer handoff.
Raw traces, synthetic research DBs, fixture service keys and runtime state stay
private. Rollback is scoped Q code reversal before activation; preserve delegated
jobs/results/attempt usage, ResearchOS scholarly authority and all existing data.
