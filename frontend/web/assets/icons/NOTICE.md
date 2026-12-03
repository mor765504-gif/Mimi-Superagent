# Third-Party Icon Assets Notice

This directory contains strictly sanitized static SVG icon assets fetched from pinned upstream commits.
No `<script>`, `on*` event handlers, `<foreignObject>`, or external references are permitted.

## Pinned Upstreams
- **Lobe Icons** (`lobehub/lobe-icons`, commit `05260484d9f4de68f90cc87a634ae68fa4043efd`, License: MIT) — AI models, providers, external agents.
- **TheSVG** (`glincker/thesvg`, commit `926287a24607a7e814514e2b99dc6742551a3cf1`, License: MIT) — MCP, apps, and service brands (including `slack` and `twilio`).
- **Simple Icons** (`simple-icons/simple-icons`, commit `43ae128a54f326a1f3a5dd64e0b2a18ce14b5e48`, License: CC0-1.0) — Monochrome MCP, cloud, dev, and search brand marks (`fill="currentColor"`).
- **VSCode Icons** (`vscode-icons/vscode-icons`, commit `2d4a25b81f6447e3ba471f1b158bd04b8a0fb465`, License: MIT) — File type and folder icons under `filetype/`.
- **Lucide** (`lucide-icons/lucide`, commit `d912cb423d7822204e40ecd9f1d043c870fb8676`, License: ISC) — System functional icons and generic fallbacks (including `file.svg`, `folder.svg`, `folder-open.svg`).

Third-party trademarks remain the property of their respective owners. Domestic brands missing from the pinned upstream packs (`wecom`, `tencent_docs`) use clean local static geometric marks.

See `manifest.json` and `import-receipt-unified-20261201.json` for exact per-icon source URLs, commit SHAs, SHA-256 digests, and licenses. Complete upstream license texts are stored under `licenses/` (`lobe-icons-LICENSE.txt`, `lucide-LICENSE.txt`, `simple-icons-LICENSE.txt`, `vscode-icons-LICENSE.txt`).

## 2026-12-01 pinned additions

Seven Lobe brand SVGs and six Lucide functional SVGs were directly copied from the existing pinned upstream commits; see the two import receipts and the per-icon manifest. Complete upstream license texts are under `licenses/`. Lucide's LICENSE also includes MIT notices for Feather-derived icons. TheSVG's repository MIT license covers the codebase; brand assets may have individual licenses and trademark requirements. Check each asset's upstream metadata and brand guidelines before expanding or publishing the pack; do not infer a blanket MIT license for every brand. No complete upstream pack import is claimed here. Exact `codex` alias compatibility is retained; `codex-agent` selects the new dedicated Codex SVG. No UI or packaged-product test has been run for this import.

## Payment Card Network PNGs (`payment/`)

- **Elepay Payment Logos** (`elestyle/elepay-payment-logos`, commit `1d2caa44bc7782034959552f8c016e64c92953da`) — `creditcard_visa.png`, `creditcard_mastercard.png`, `unionpay.png`. No formal OSI `LICENSE` file in upstream; upstream README grants commercial use with third-party trademark disclaimer. See `payment/THIRD_PARTY_NOTICES.md` for exact SHA-256 digests and full upstream notice text.
