# Third-Party Protocol & Reference Notice (`frontend/web/shared/genui/artifacts`)

No third-party source code is copied or vendored into this directory (`copied_lines: 0`).

## Assessed External Specifications & UX References (VNext17 W06 / Seam-3)

1. **MCP Apps (`@modelcontextprotocol/ext-apps`, Extension `io.modelcontextprotocol/ui`)**
   - Upstream repository: `https://github.com/modelcontextprotocol/ext-apps`
   - Specification: SEP-1865 (`2026-01-26`), `ui://` resource URI scheme and `text/html;profile=mcp-app`
   - Upstream code license: Apache-2.0 (documentation CC-BY-4.0)
   - Usage in AssistHub / Mimi: Clean-room compatibility boundary assessment and minimal read-only adapter (`mcp-apps-adapter.js`) into Mimi's authoritative `mimi-ui/1` native GenUI primitives. Bidirectional JSON-RPC host tool bridges and `allow-same-origin` iframes are intentionally excluded.

2. **Open WebUI Artifacts (`open-webui/open-webui`)**
   - Upstream reference: `src/lib/components/chat/Artifacts.svelte`
   - Usage in AssistHub / Mimi: UX pattern reference only (non-destructive iterative revision stepping and sandboxed preview vs. source toggle). Implemented clean-room in vanilla ES modules + CSS within Mimi's `mimi-ui/1` architecture.
