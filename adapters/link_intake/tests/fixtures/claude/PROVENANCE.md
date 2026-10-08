# Claude leaf fixture provenance

All HTML files in this directory are synthetic. public.html, shell.html and
unknown_states.html were hand-authored on 2026-10-08; login.html on 2026-10-09.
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

The 2026-10-08 JSON-on-refetch/Core adoption RED is retained in private evidence.
On the user-supplied 2026-10-09 representation/semantic foundation, JSON refetch is
refused before Core RPC. Claude's class-declared validate_original reuses the
bounded parser on actual verified staging at fetch and pre-adopt. Both nonempty
user/assistant bodies and matching page canonical identity are required. Missing
canonical is unknown/unavailable, even if inspection recognized conversation
bodies. Actual supported HTML can differ from inspection; no byte-equality or
full-transcript guarantee is added. The validator does not fetch, authenticate,
mutate or delete; host owns cleanup/integrity/current authority.

Semantic tests use the synthetic login HTML, the original shell/unknown labels,
and mutations of public.html: other/missing canonical, empty user/assistant,
mismatched close, truncated root/tag/comment and stray document-external text.
These are local negative inputs, not captured Claude private/deleted/rate states.
New JSON transport declares application/json accurately; HTML declares text/html.
Malformed/truncated HTML describes actual short response bytes with correct
Content-Length, not a fabricated transport interruption. The prior separate
Content-Length mismatch test remains an intentional interrupted-transport case.

Parser defect observed in the resumed RED: valid closed HTML with an unfinished
trailing tag/comment or stray text was accepted. The owned parser now rejects
pending incomplete tokenizer bytes and nonempty document-external text. This is
a bounded supported-subset check, not a general HTML conformance guarantee.

Worker local consumer evidence is not independent Luna acceptance. All six HTML
leaves remain integration gated by C1; live native HTML availability, actual
platform HTTP-200 state semantics, attachments/artifacts and completeness remain
OPEN. No shared foundation/Core/MIME changes are made by this owner.
