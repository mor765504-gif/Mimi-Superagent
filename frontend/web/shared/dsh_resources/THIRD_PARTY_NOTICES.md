# Third-Party Notices — DeepSeek Harness (DSH) Ported Modules

This directory (`frontend/web/shared/dsh_resources/`) contains clean ESM JavaScript and CSS adaptations of seven MIT-licensed packages from **DeepSeek Harness** (`deepseek-ai/deepseek-harness`), adapted for Mimi's zero-dependency browser ES module runtime and host security model.

## Pinned Upstream Provenance

- **Upstream Repository**: `https://github.com/deepseek-ai/deepseek-harness`
- **Pinned Upstream Commit SHA**: `841f76d3c51966375ebed9b25512ebce4ac02079`
- **Local Installed Reference Version**: `@deepseek-ai/dsh@0.2.1-rc.5`
- **Upstream License**: MIT License (`Copyright (c) 2026 DeepSeek` — see `LICENSE.DSH`)

## Ported Modules

1. `packages/util/workspace-path` -> `workspace-path.js`
2. `packages/api/workspace-files` -> `workspace-files.js`
3. `packages/client/resources` -> `resources.js`
4. `packages/client/ui-dockkit` -> `dockkit.js`
5. `packages/client/ui-sidebar-right` -> `sidebar-right.js`
6. `packages/client/ui-sidebar-files` -> `sidebar-files.js`
7. `packages/client/ui-sidebar-documentpreview` -> `document-preview.js`

## Architectural & Security Boundaries in Mimi

- **Not Imported**: DSH's Electron client, React runtime, Cordis/Typert plugin loop, and DSH's agent loop are deliberately **not** imported.
- **Mimi Authority**: All file reads, session scopes, and workspace roots remain strictly governed by Mimi Core and MGRS server-side path validation + symlink-escape checks (`frontend/server/features/attachments/`).
- **Resource Protocol**: `mimi-resource://` (`file/...`, `concept/...`, `paper/...`, `task/...`, `device/...`, `connector/...`, `artifact/...`) is resolved exclusively by the Mimi host controller after session/permission verification.

## Documented Preview Limits (Aligned with DSH)

- **Excel / Spreadsheets (`.xlsx`, `.xls`, `.csv`, `.tsv`)**:
  - `maxBytes`: `16777216` (16 MiB)
  - `maxCells`: `250000`
  - `timeoutMs`: `15000`
  - **Unsupported features**: Charts, DrawingML drawings/images, shapes, pivot tables, conditional formatting, editing, formula recalculation, and export. Saved cached formula results are displayed literally; missing cached values remain blank with an explicit formula warning.
- **Office Documents (`.doc`, `.docx`, `.ppt`, `.pptx`)**:
  - `maxCachedEntries`: `8`, `maxCachedBytes`: `67108864` (64 MiB), `maxPending`: `8`, `maxReaders`: `32`.
  - Previews never launch external native editors or download unverified engines. Word/PowerPoint previews expose OOXML extracted structure/text + explicit native Quick Look / system-app open handoff when authorized.
- **PDF**:
  - Single-page raster allocation cap: `16777216` pixels (`16,777,216 px`), paged zoom & selectable text shell.
- **HTML**:
  - Sandboxed static mode enforces strict `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:`.
  - Isolated interactive mode uses `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">` without `allow-same-origin` and without parent bridge exposure.
