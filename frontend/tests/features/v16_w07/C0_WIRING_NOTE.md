# C0 Wiring Note · Seat W07 (Mixed Markdown / GenUI Streaming)

## 1. Additive Catalog Registration (`frontend/web/shared/genui/catalog.js`)

Per `SEAM-V16.md` §S3.1, W07 did **not** modify `catalog.js` or `validate.mjs`.
`renderer.js` exports `V16_FALLBACK_TAGS` and merges `{ ...V16_FALLBACK_TAGS, ...GU_CAT, ...(customCatalog || {}) }` inside `guCheck` / `guPrepareSyntax` / `guBuild`.

When C0 promotes the 9 additive tags into `GU_CAT` (keeping `CATALOG_VERSION = "mimi-ui/1"` and all 16 existing tags unchanged), `GU_CAT` definitions automatically take precedence over `V16_FALLBACK_TAGS`:
- `Image`
- `MediaList`
- `MediaItem`
- `Gallery`
- `Cite`
- `Sources`
- `Artifact`
- `GithubCard`
- `ToolCard`

## 2. Leaf Renderer & `resolveRef` Wiring (`W08 / W09 / W10 / W11 / W06`)

`gu_renderer` accepts leaves and `resolveRef` through any of three equivalent paths:

1. **Shell / runtime context** (recommended in `frontend/web/shell/main.js` or `runtime.js`):
   - `ctx.leaves` (or `ctx.genuiLeaves` / `ctx.ui.genuiLeaves`): `{ media, artifacts, templates, research }`
   - `ctx.resolveRef` (or `ctx.ui.resolveRef`): `(refId, scope) => resolvedBinding | null`
   - `ctx.catalog` (optional custom catalog override)
2. **Module registry helper** (exported by both `renderer.js` and `gu_renderer/feature.js`):
   - `setGenuiLeaves({ media, artifacts, templates, research }, resolveRef)`
3. **Runtime events** (for lazy-loaded leaves or async W06 ref hydration):
   - `ctx.emit('genui:leaves', { leaves, resolveRef })`
   - `ctx.emit('genui:refs', { session_id, message_id, presentation_key, refs })`
   - `ctx.emit('genui:media-slot', { ref, render_key, state: 'loaded' | 'error' })` (updates only the target `[data-media-slot]` without `renderThread()`)

### Expected Leaf Exports (per `SEAM-V16.md` §S3.3)
- `leaves.media`: `{ renderImage(props, ctx), renderMediaList(items, props, ctx), renderGallery(items, props, ctx), bindMediaInteractions(root, ctx) }`
- `leaves.artifacts`: `{ renderArtifactCard(props, ctx), renderGithubCard(props, ctx), bindArtifactActions(root, ctx) }`
- `leaves.templates`: `{ renderToolTemplate(props, ctx) }`
- `leaves.research`: `{ renderInlineCite(props, ctx), renderSourcesPanel(props, ctx), openImageLightbox(item, ctx), bindResearchInteractions(root, ctx) }`

### Shared Viewer / Follow-up Events
`gu_renderer` dispatches both `ctx.emit(name, detail)` and bubbling DOM `CustomEvent(name, { detail })`:
- `mimi:media-open`
- `mimi:sources-open`
- `mimi:evidence-followup` (C0 routes to existing U14/U01 composer/turn path)

## 3. Styling Coordination (`vnext15.css` / `index.html`)

Safe Markdown and built-in degraded fallbacks emit semantic classes without inline `<style>` tags:
- Markdown: `.gu-md`, `.md-h`, `.md-h1`..`.md-h6`, `.md-p`, `.md-code`, `.md-inline-code`, `.md-list`, `.md-task`, `.md-task-box`, `.md-table-wrap`, `.md-table`, `.md-quote`, `.md-hr`, `.md-link`
- Media / Research / Artifact / Tool fallbacks: `.gu-image`, `.gu-img-slot`, `.gu-img-trigger`, `.gu-img-el`, `.gu-img-cap`, `.gu-img-err-msg`, `.gu-img-unverified`, `.gu-img-unavailable`, `.gu-media-list`, `.gu-media-item`, `.gu-gallery`, `.gu-gallery-grid`, `.gu-cite`, `.gu-cite-unverified`, `.gu-sources`, `.gu-artifact`, `.gu-github-card`, `.gu-tool-card`, `.gu-tool-kv`

When C0 loads W08/W09/W10/W11 stylesheets in `index.html` and adds base Markdown typography rules in `vnext15.css`, all streamed and restored messages style cleanly in both light and dark themes.
