# Third-Party Notices & Pinned Upstream Attribution (`frontend/web/shared/activity/`)

This module is a pure vanilla HTML/CSS/JS implementation (zero React runtime, zero network/SSE imports) inspired by and adapted from the following pinned upstream open-source projects:

## 1. Vercel AI Elements (`vercel/ai-elements`)
- **Repository**: https://github.com/vercel/ai-elements
- **Pinned Commit SHA**: `ca8be600bfd01b3131f9bf6134b51602a71f4374`
- **License**: Apache License 2.0 (`Apache-2.0`)
- **Copyright**: Copyright 2023 Vercel, Inc.
- **Referenced Source Files**:
  - `packages/elements/src/shimmer.tsx` — gradient text sweep shimmer concept (`--spread`, 250% background sweep) ported to pure CSS keyframes with `prefers-reduced-motion` disablement.
  - `packages/elements/src/reasoning.tsx` — collapsible thinking trigger, real streaming elapsed duration tracking, and status-driven disclosure semantics ported to vanilla DOM + accessible `<button aria-expanded aria-controls>`.
  - `packages/elements/src/chain-of-thought.tsx` — step list layout, vertical timeline rail, active/complete/pending step visual hierarchy, and inline search-result pill styling ported to vanilla DOM.
  - `packages/elements/src/tool.tsx` — collapsible tool card header, status badge layout, parameters/result/error sections ported to XSS-safe vanilla DOM.
  - `packages/elements/src/sources.tsx` — collapsible source trigger/count, source list, and external link presentation ported to vanilla DOM with strict `http:`/`https:` URL sanitization and staggered domain pills.
- **Modifications**: Rewritten from React/TSX/Tailwind/Radix into dependency-free vanilla ES modules and scoped CSS custom properties aligned with AssistHub `base.css` light/dark themes and WKWebView motion bounds. No React, Framer Motion, Streamdown, or Radix runtime code is bundled.

## 2. SVG Spinners (`n3r4zzurr0/svg-spinners`)
- **Repository**: https://github.com/n3r4zzurr0/svg-spinners
- **Pinned Commit SHA**: `abfa05c49acf005b8b1e0ef8eb25a67a7057eb20`
- **License**: MIT License (`MIT`)
- **Copyright**: Copyright (c) Utkarsh Verma
- **Adapted Assets**:
  - `svg-css/90-ring-with-bg.svg` — ring execution spinner (`ring`)
  - `svg-css/180-ring-with-bg.svg` — dual-arc external agent spinner (`dual-ring`)
  - `svg-css/3-dots-fade.svg` — 3-dot fade spinner (`dots`)
  - `svg-css/ring-resize.svg` — expanding ring spinner (`resize`)
- **Modifications**: Converted embedded SVG `<style>` rules into external scoped CSS classes in `activity.css` with animation durations normalized to `0.9s–1.2s`, `currentColor` stroke/fill theming for light/dark modes, and full `prefers-reduced-motion: reduce` handling.

## 3. Lucide Icons (`lucide-icons/lucide`) — Geometric Fallback Glyphs
- **Repository**: https://github.com/lucide-icons/lucide
- **Pinned Commit SHA**: `d912cb423d7822204e40ecd9f1d043c870fb8676`
- **License**: ISC License (`ISC`)
- **Usage**: Minimal inline geometric SVG fallbacks (chevron, check/error/clock/slash/help status glyphs, wrench/globe/brain/bot type fallbacks) used only when `options.resolveIcon` is omitted or returns no icon.
