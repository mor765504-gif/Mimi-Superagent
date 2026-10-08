# Gemini fixture provenance and boundaries

All HTML here is independently authored **synthetic** data, not a captured live
Gemini response. No personal conversation, account, session or token is included.

- Official public-share URLs and snapshot semantics:
  https://support.google.com/gemini/answer/13743730?hl=en
- Firsthand DOM observations: Aiuanyu, Gemini to Markdown v0.9 (MIT),
  https://greasyfork.org/en/scripts/560007-gemini-to-markdown/code
  (`h1 strong`, `.chat-history share-turn-viewer`, `user-query`,
  `.model-response-text` / `.message-content`; source lines 139, 302, 361, 367
  inspected 2026-10-08). Only selector facts are used; no source code copied.

`public.html` models those rendered native elements with two synthetic turns.
`shell.html` models absent conversation bytes, not proof of private/deleted state.
`unknown.html` models unknown HTTP200 semantics. None establishes that an anonymous
initial GET currently contains those rendered elements. The author waits for DOM
mutation; pages requiring JS/internal RPC stay unavailable. Live availability OPEN.

HTTP 401/403/404/410/429 tests use actual local HTTP statuses, not invented Gemini
JSON codes. Google documents deletion but not the exact response shape here;
private/deleted/rate-limit HTTP200 payload coverage stays OPEN. Arbitrary payload
codes or user conversation text must never classify access or deletion.

Only the original HTML is offered, with text/html MIME. Canvas, uploaded images,
video, complete transcripts and script-only payloads are not extracted; there is
no claim of complete conversation/artifact coverage. Local HTTP uses a test-only
trusted transport AFTER real SecureFetcher address checks, leaving production
resolver, pinning, redirects, proxies and byte limits unchanged.

## Final-stage semantic handoff (2026-10-09)

The class-declared `GeminiProvider.validate_original(resolution, candidate, stage)`
uses the same bounded stage reader and native parser on actual final staged bytes.
It validates the trusted Gemini source/source_id/canonical identity and returns
literal None only after parsing supported content. It performs no network/refetch,
credential operation, mutation or deletion. The frozen host gates representation,
exact owner/candidate membership, integrity, current authority and cleanup at both
fetch and pre-adopt. This is not inspected-byte equality or full conversation proof.

`login.html`, `private.html` and `deleted.html` are synthetic prose-only negative
pages. They do NOT establish exact Gemini HTTP200 error semantics: all remain
unavailable, not guessed private/deleted. Actual local HTTP responses use truthful
text/html headers; the JSON representation negative uses application/json.

Tests preserve the earlier refetch concern as concrete final-byte negatives: a
supported inspection followed by an HTTP200 login/shell, other identity, missing
roles, empty article, malformed/unbalanced or truncated payload cannot yield a
fetch token, material, Core RPC or retention write. The pre-adopt negative fixture
host replaces an entry with independently SecureFetcher-acquired verified staging;
that local test preparation is outside the leaf validator. Positive Core evidence
allows different supported final HTML rather than requiring inspection-byte equality.

A narrow parser repair rejects multiple HTML documents, non-whitespace outside
one document and buffered unfinished tag/comment tails which HTMLParser.close()
otherwise discards. This is bounded structural validation, not a complete browser
HTML validator, original-turn count/completeness guarantee or live availability claim.
All six HTML leaf gates and whole-L integration remain C1/fresh-Luna responsibilities.
