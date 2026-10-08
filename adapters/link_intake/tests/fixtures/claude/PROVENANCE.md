# Claude leaf fixture provenance

All HTML files in this directory are synthetic, hand-authored on 2026-10-08.
They are not captures of a live share, hydration payloads, or platform error codes.
The UUID, title and conversation text are invented nonpersonal test values.

Primary official behavior reference:
https://support.claude.com/en/articles/16762437-public-links-for-shared-chats
(dated September 4, 2026): public snapshots can be viewed without an account;
attached files are excluded; disabled links stop working. No error-payload shape
or HTTP status guarantee is specified by this reference.

Firsthand DOM reference (selector facts only, no source code copied):
https://github.com/browser-use/browser-harness/blob/main/agent-workspace/domain-skills/claude-ai/share-export.md
Raw reference:
https://raw.githubusercontent.com/browser-use/browser-harness/main/agent-workspace/domain-skills/claude-ai/share-export.md
Author documents share UUID paths, user-message, font-claude-response and
page-header selectors. That source reports authenticated browser rendering;
it does not establish unauthenticated server HTML availability. The parser only
recognizes these bodies if present in actual fetched HTML; it runs no browser,
JavaScript, private API, authentication, or hydration reconstruction.

Private scratch contains fixed reference copies plus acquisition log. References
on main may drift; these selectors are a conditional, partial representation.
No entire conversation/attachment/artifact coverage or live success is claimed.
HTTP 401/403, 404/410, 429 and 5xx tests are synthetic HTTP transport observations,
not documented Claude platform classifications. unknown_states.html deliberately
contains ungrounded labels, all treated as unavailable rather than finite claims.

Frozen-boundary blocker observed locally: service candidate acquisition re-fetches
the original URL. If that later response changes to JSON, Core's existing declared
text/html fallback can adopt it as HTML. The conditional parser does not relabel
the inspection JSON, but cannot enforce the later byte predicate through the
frozen leaf protocol. A private actual-Core negative probe fails on this case;
C1 must route a shared-owner decision before an acceptance claim. No Core/MIME/
fetch/service/contract changes are made here.
