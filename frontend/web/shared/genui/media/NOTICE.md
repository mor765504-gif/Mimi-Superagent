# Notices & Design Inspiration Attribution (`frontend/web/shared/genui/media/`)

This module (`index.js` and `media.css`) is an original, dependency-free vanilla ES module and CSS implementation written from scratch for AssistHub VNext16 Seat W08 (Native Media UI).

- **Copied upstream runtime code**: **None (`0` lines copied)**.
- **External UI framework / bundler dependencies**: **None** (no React, Tailwind, Radix, Framer Motion, or third-party runtime packages).

## Design Pattern Inspiration (Conceptual Reference Only)

1. **Tool UI (`assistant-ui/tool-ui`)**
   - **Repository**: https://github.com/assistant-ui/tool-ui
   - **License**: MIT License
   - **Conceptual Reference**: Media card / gallery presentation rhythm (fixed aspect-ratio media frames, compact metadata badges, clean caption/source hierarchy). No source files or runtime components were copied.

2. **Open Intelligent UI (`thesysdev/open-intelligent-ui`)**
   - **Repository**: https://github.com/thesysdev/open-intelligent-ui
   - **License**: Apache License 2.0
   - **Conceptual Reference**: Interleaved rich media primitives (inline image, media list, and gallery cards) decoupled from chat streaming and backed by structured leaf props. No source files or runtime components were copied.

## Security & Trust Invariants (AssistHub Original)

- Strict host-bound `ctx.resolveRef(props.ref)` resolution; raw model-invented URLs are never rendered as verified media or verified source links.
- Strict `http:` / `https:` URL sanitization; zero network or search calls during component rendering.
- Fixed `aspect-ratio` + intrinsic `width`/`height` containers with `loading="lazy" decoding="async"`, thumbnail-first previews, and honest `onerror` degradation preserving caption and verified source links.
- Minimal inline geometric SVG glyphs (`expand`, `globe`, `external-link`, `broken-image`, `chevrons`) hand-authored directly in `index.js`.
