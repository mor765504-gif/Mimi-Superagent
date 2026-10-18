# HTML to Markdown dependency

Upstream: https://github.com/Alir3z4/html2text
Release: `2025.4.15`; commit `92c191e6abac90957cffabcec316915032d22d9f`.
Copyright Aaron Swartz and html2text contributors, as retained in upstream sources.
License GPL-3.0; full COPYING included alongside the package.

Vendored runtime modules are unchanged. `_version.py` is the upstream build-time
generated file recreated from the pinned release tag; there is no HTTP code or
runtime installation. CLI/tests/packaging are excluded. WeChat content extraction
uses the js_content/section semantics documented in fengxxc/wechatmp2markdown;
no Go code or upstream network downloader is copied or executed.
