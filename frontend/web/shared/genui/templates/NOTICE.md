# Notices & Design Inspiration Attribution (`frontend/web/shared/genui/templates/`)

This directory (`index.js`, `mappers.js`, and `templates.css`) contains an original, dependency-free vanilla ES module and scoped CSS implementation authored for AssistHub VNext16 Seat W10 (Native Tool Templates).

- **Copied upstream runtime code**: **None (`0` lines copied)**.
- **Bundled third-party UI frameworks**: **None** (no React, Tailwind, Radix, or external runtime dependencies).

## Conceptual Design Inspiration Only

1. **Tool UI (`assistant-ui/tool-ui`)**
   - **Repository**: https://github.com/assistant-ui/tool-ui
   - **License**: MIT License
   - **Conceptual Reference**: Compact structured tool result card layout (header status badge, KPI summary strip, structured record list, and explicit follow-up action bar). All mappers, DOM markup, and CSS rules in this directory were written from scratch against real AssistHub backend/frontend contracts.

2. **Open Intelligent UI (`thesysdev/open-intelligent-ui`)** & **Morphic (`miurla/morphic`)**
   - **Repositories**: https://github.com/thesysdev/open-intelligent-ui (Apache-2.0), https://github.com/miurla/morphic (Apache-2.0)
   - **Conceptual Reference**: Structured generative UI leaf cards backed by deterministic tool payloads with plain-text fallback and zero render-time network or model invocations.

3. **Lucide Geometric Glyph Conventions (`lucide-icons/lucide`)**
   - **Repository**: https://github.com/lucide-icons/lucide (Pinned VNext15-UI baseline: `d912cb423d7822204e40ecd9f1d043c870fb8676`, License: ISC)
   - **Usage**: Six minimal hand-authored geometric `<svg>` header glyphs (`16x16` stroke icons) embedded in `index.js` with zero `<script>`, `<foreignObject>`, or external references.

## AssistHub Domain & Honesty Invariants

- Renders strictly from already-returned structured data (`get_schedule`, `mimi_calendar_features`, `mimi_tasks`, `mimi_inbox_features`, `get_inbox`, `get_email_thread`, `enterprise_finance` `c-f/1.0` & `calculate_with_lineage`, `get_ai_cost`, `get_system_overview`, and `github` repo/PR/check summaries).
- Preserves raw units, ISO-8601 timestamps with offsets, 28-digit `Decimal` strings (without float coercion), and explicit `UNKNOWN` / `unverified` / `applied=false` states without truncation.
- Unwired external providers (e.g., weather, maps) are never claimed in `supportedTemplates()` and never fabricate placeholder values.
