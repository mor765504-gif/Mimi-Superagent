# C0 Wiring Note — W01 Frontend Convergence

Date: 2026-11-25  
Seat: W01 (`feat/vnext16-w01-frontend-convergence`)  
Write-set owner note for C0-exclusive files (`frontend/index.html`, `frontend/web/styles/vnext15.css`).

---

## 1. Required Edit in `frontend/index.html` (C0 Exclusive)

1. Update `<meta name="theme-color">` in `<head>` from `#F1F2F4` to `#F2F3F7` to match the converged Liquid Glass light-mode canvas.
2. Link `/web/styles/mimi-rebuild.css` **last** among the shell stylesheets (immediately after `activity.css`) so it converges `base.css`, `vnext15.css`, `capability-center.css`, and `activity.css` cleanly by normal cascade order without brute-force `!important`:

```html
<meta name="theme-color" content="#F2F3F7">
...
<link rel="stylesheet" href="/web/styles/base.css">
<link rel="stylesheet" href="/web/styles/vnext15.css">
<link rel="stylesheet" href="/web/shared/capabilities/capability-center.css">
<link rel="stylesheet" href="/web/shared/activity/activity.css">
<link rel="stylesheet" href="/web/styles/mimi-rebuild.css">
```

> **Note on `import.test.mjs`:** This change edits only `<head>` and leaves `<body>` untouched, so `import-manifest.json`'s `reviewed_body_sha256` remains unchanged and passing.

---

## 2. Optional Cleanup in `frontend/web/styles/vnext15.css` (C0 Exclusive)

Loading `mimi-rebuild.css` after `vnext15.css` already resolves the following issues via standard cascade specificity. If C0 wants `vnext15.css` to also stay self-consistent when inspected standalone:

1. **`.head .cap-trigger .cap-badge`** (`vnext15.css:18-31`): Currently sets `background: var(--busy); color: #fff;`, which loses contrast in OLED dark mode when `--busy` shifts to cool silver (`#C5CCD6`). Recommend aligning to `background: var(--solid); color: var(--on-solid);` (already applied by `mimi-rebuild.css`).
2. **`.cap-presets`** (`vnext15.css:121-140`): Currently lacks `flex-wrap: wrap` and `max-width: 100%`, causing horizontal pill overflow at `520px` and `390px` when `mimi-rebuild.css` is not loaded. Recommend mirroring the responsive wrap / `<= 640px` full-width pill rules from `mimi-rebuild.css` Section 6.
3. **`.rs-tiles.slim-tiles`** (`vnext15.css:59-61`): Uses `grid-template-columns: 1fr 1fr;`. `mimi-rebuild.css` converges `.rs-tiles.slim-tiles` to the frameless vertical smart-nav stack (`display: flex; flex-direction: column;`). Keeping or removing this in `vnext15.css` has no adverse effect once `mimi-rebuild.css` is linked last.

---

## 3. Compatibility & Preserved Contracts

- **Frozen `base.css` prefix (`0..86998` bytes):** Unmodified; `import.test.mjs` SHA-256 check passes.
- **All 86 original `data-act` switch actions:** Unmodified in `prototype.js`.
- **VNext15-UI Slim Home & Capability Center:** `applyCalm()` retains `slim-home` in non-fixture mode; `renderList()` retains `data-open-capabilities` and `data-slim-more` in non-fixture mode with zero static fake org/department fallback rows.
- **Real Org Data (`org_formal` / `org_actual`):** Untouched; `prototype.js` clears sample `SEATS` / `CALLS` / `PROPOSALS` in non-fixture mode and delegates rendering to mounted `org_formal` / `org_actual` features.
- **VNext15-UI01/UI02/UI03 Icons & Activity Cards:** Brand icons, dark-mode monochrome filter, CUHK purple active accents, and all 6 activity status distinctions (`running`, `waiting_user`, `completed`, `failed`, `cancelled`, `unknown`) are preserved under Liquid Glass and OLED `#000000` dark mode.
- **Prototype Host (`shell_prototype_host.py`):** Exports both `featureEntries` and `bootstrap`, maps `chat:restore-selection` to `"I0"` in fixture mode, and adds an opt-in `--with-rebuild-css` flag so standalone W01 browser verification can test the converged stylesheet stack before C0 lands the `index.html` link.
