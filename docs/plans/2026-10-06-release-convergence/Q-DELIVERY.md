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

Whole Q is not complete. D16 signed HostWeb integration and XG3 actual ordered
ResearchOS consumer capture remain required. Native external availability/recall,
real provider TLS/authentication, deployed/autonomous ResearchOS activation and
production/user acceptance are unverified.

Q retains exclusive extraction/ranking/cache and associated test ownership until
a concrete consumer/API/path/test freeze is explicitly handed to L. Shared Core
remains I0-only. P0 retains integration and merge authority.
