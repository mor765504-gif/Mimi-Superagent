# ChatGPT leaf fixtures

Top-level pages, URL/status cases and `semantic/` are historical synthetic
inputs. `captured/` contains three public share responses fetched on 2026-10-12
through SecureFetcher and its default pinned transport without cookies or an
account. See `captured/provenance.json` for response sizes, original hashes and
the reduction/redaction procedure. Capture provenance stays tied to that original
response timestamp. Fresh live acceptance is recorded separately in the delivery
report; fixture availability alone does not prove current network access.

- `modern.html`: React Flight loaderData routes/share.* serverResponse.data,
  mapping messages selected by linear_conversation IDs.
- `legacy.html`: __NEXT_DATA__ props.pageProps.serverResponse.data with inline
  linear_conversation message nodes.
- `deleted.html`, `private.html`: existing modern serverResponse.type=error shape.
- `empty.html`, `malformed.html`: no visible conversation / invalid page structure.
- `cases.json`: canonical alias and HTTP deleted/private/access-denied/rate-limit
  cases, plus the actual original HTML representation and unavailable exports.

The leaf reuses the MIT `chatgpt-share-reader` decoder at commit
`e23dc9fd617f227dc169ec19f3028d5a4e670f6f`, with source/license in the provider
header. Historical null-root Flight hydration and `__NEXT_DATA__` remain covered;
direct `__reactRouterContext` JSON is also tested. Explicitly hidden/internal
records are excluded with an omission count; visible system/tool roles remain.
Image/audio/file/video parts have explicit placeholders and a partial transcript
receipt, never a multimodal-original claim. HTML remains the acquisition original.

Captured sample discovery sources:

- `77155c53-1a0f-4c66-a5c5-522a09f95c75`: Japanese Google Sheets guide,
  [publisher support page](https://gihyo.jp/book/2024/978-4-297-14295-7/support),
  prompt collection marked updated 2024-08-27; contains code blocks.
- `66e6ce92-d844-8013-ba02-6907eb708caf`: Lean tic-tac-toe DSL,
  [author's public post](https://community.openai.com/t/seen-anything-novel-by-o1-preview/939797/11),
  dated 2024-09-15; contains Lean code.
- `680b42e5-09b0-8007-b1ba-9425db0caed8`: user-supplied sample; includes an image.

Negative tests mutate decoded real captures in memory and explicitly re-encode
them as adversarial input. Those mutations are not saved or claimed as fetched
fixtures. Fixtures prove parser behavior, not current provider availability.
