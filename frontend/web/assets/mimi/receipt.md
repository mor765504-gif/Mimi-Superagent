# Mimi asset derivative receipt

Status: PASS for scoped image conversion and verification.

Changed files:
- `frontend/tools/mimi-assets.py`
- `frontend/web/assets/mimi/default.png`
- `frontend/web/assets/mimi/law.png`
- `frontend/web/assets/mimi/sec.png`
- `frontend/web/assets/mimi/body.png`
- `frontend/web/assets/mimi/manifest.json`
- `frontend/web/assets/mimi/receipt.md`

The six inherited PNGs (`search`, `lit`, `fix`, `finance`, `report`, `workshop`) were preserved byte-for-byte. Their actual hashes are in the manifest with source kind `existing-ui`; original artwork mapping is unknown.

## Byte comparison

Body input bytes refer to the decoded inherited data URI PNG, excluding JavaScript/base64 overhead. Other inputs refer to the provided original PNGs.

| File | Input bytes | Output bytes | Reduction |
| --- | ---: | ---: | ---: |
| default.png | 1,208,642 | 122,345 | 89.88% |
| law.png | 1,494,912 | 34,646 | 97.68% |
| sec.png | 1,513,369 | 33,877 | 97.76% |
| body.png | 108,462 | 81,569 | 24.79% |

The four new PNGs total 272,437 bytes versus 4,325,385 input bytes (93.70% smaller). All ten PNGs total 460,417 bytes (449.63 KiB); manifest is 9,004 bytes. Largest output is default.png at 122,345 bytes (119.48 KiB). These are measured sizes, not a full-app transfer budget or deployment result. No palette quantization or artistic changes were used.

## Actual validation

- Used existing Pillow 13.0.0; zlib runtime version is recorded in the manifest. No environment or source files were modified.
- Ran `python frontend/tools/mimi-assets.py --source-root SOURCE_ROOT --body-source INHERITED_BODY_PNG` twice. All ten PNGs and manifest had identical SHA-256 values across reruns. `INHERITED_BODY_PNG` was decoded directly from the inherited `MIMI_BODY` data URI before shell replacement.
- Default is 512×400; law and sec are 256×171; body is 360×273. Longest-side caps and proportions within integer-pixel rounding passed.
- Decoded all ten outputs; every output is RGBA and retains fully transparent pixels. New outputs contain only IHDR/IDAT/IEND chunks and no ancillary metadata.
- Compared body dimensions and every decoded RGBA pixel against the inherited source: identical. No resize was applied to body.
- Snapshotted all 36 original PNG SHA-256 hashes before conversion and compared them afterward: all unchanged. Compared the six pre-existing UI PNG hashes before/after: all unchanged.
- Rendered and visually inspected a contact sheet of default/law/sec/body against a gray background. Expressions, role props, edges and proportions are intact.
- Manifest records stable IDs, bilingual names, intended usage, relative source names, original/output dimensions, bytes, hashes and conversion parameters. Verified output metadata values against decoded files. No absolute user paths, private host IDs or user config included in deliverables.
- No wallpapers or launch posters were added. No shell/style/index files, docs or tests were edited. No git, deployment, model/provider calls or messages were performed.

## Handoff boundary

Shell integration and browser acceptance remain with the coordinator/shell worker. This receipt establishes image conversion only; it does not claim a full release privacy or rights audit.

The designated receipt path is `work/control/receipts/assets.md`, outside this worker's writable roots. This in-scope receipt is provided for the coordinator to copy there; no write outside the sandbox was attempted.
