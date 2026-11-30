# Mimi VNext18 — Optical motion visual authority (V4.1 / V4.2)

Status: executable visual reference for T0 implementation and acceptance. Not a claim that production integration or native performance acceptance is complete. Scope: Workshop dispatch beam and Computer Use agent pointer only. Earlier V5/V6/V7 variants and the earlier moving-focus / threshold-swap pointer concepts are superseded for this scope; retain history but do not use them as current construction targets. All unrelated approved UI and functionality remain unchanged.

## Authoritative executable files

- `mimi-beam-v4-refine.html`: V4 vs V4.1 side-by-side comparison. The **right-hand V4.1** is the dispatch visual reference; V4 is comparison-only. Git blob `fbdf41c462ce9f16ea34b19aa1f89530e4f13746`.
- `mimi-pointer-v42.html`: V4.2 standalone SVG reference, with live movement, rest, click and morph slider. Git blob `fcdd8f1acc099be795e44ba52a5f41f8e9d2fa7f`.
- `mimi-pointer-v42-renderer.js`: extracted SVG prototype, including fixed-topology contour and palette interpolation. Git blob `2595a0648bca3dbba72b3763c592e98a5d2beb4d`. Demo DOM dependencies must be decoupled in production; do not import the whole demo UI.

Visual parameters are defined by the actual executable references; avoid substituting text-only approximations. V4.1: length 112 CSS px in the reference, upper/lower peak geometry parameters 3.9/7.2, taper skew 1.16, 48 optical shells plus two halos and one caustic path, 128 arc-length samples and 64 subdivisions for each contour side, Gaussian blur 3.22/1.28 px for the two halos. Preserve blue/violet and light/dark palettes, continuous color/white-core gradient, two tapered ends, clean asymmetric lower body.

V4.2: same optical material. q=0 is a precise circular rest point (nominal diameter 6.5 px); q=1 is the extended double-taper beam. Interpolate corresponding cubic control points on the same SVG paths, not a hard threshold, a crossfade between independent shapes, or a beam with an extra dot. Moving has **no separate focus dot**. On rest, contract continuously into one circular dot centered on the actual hotspot; reverse smoothly on motion. Click uses the same optical body, without ripple or extra ring, and must only indicate a confirmed real click. Keep coordinate authority and visual feedback distinct. Demo 160 ms expansion / 320 ms contraction / 170 ms click are reference timings, not a mandate to delay actual input. Production input must never be delayed by decorative transitions. Rapid reversals and interruptions must remain continuous.

## Production integration

1. Locate active Workshop beam and Computer Use pointer renderers and their owning event contracts; update current source implementation, not the demo, stale copies, or fixtures. Share optical geometry/palette code where feasible; use platform-equivalent native implementation if required.
2. Preserve event confirmation, dedupe, ownership, viewport/zoom/DPR mappings, cancellation, hidden/disconnected lifecycle, performance and reduced-motion policies. Human takeover must clear agent visuals immediately and restore the native pointer. Never infer a click or move from a fabricated event. Avoid duplicate overlays between web, native shell and guest cursor. The rest point must be centered at the real hotspot; any presentation smoothing must not affect actual input coordinates.
3. SVG fidelity is the default. Reuse nodes and precompute contours; avoid per-frame node allocation and idle RAF; namespace SVG IDs per instance; scope overlays to their view. Do not remove optical layers or replace the reference with a simple stroke merely on assumed performance grounds. Profile on WPE WebKit and applicable native clients; any alternative implementation requires demonstrated visual equivalence and measured benefit.
4. Regenerate the paired Mimi-Superagent release from the integrated source using the existing sync process; verify source lock and production renderer identity. Do not create parallel authoritative design branches. Mark older conflicting beam/pointer guidance as superseded only for this scope.

## Acceptance gates

- Run the standalone HTMLs locally. Deterministic screenshot hooks: dispatch `window.setPreview(theme, dark, t)` with `theme='blue'|'violet'`, boolean dark and t in [0,1]; pointer `window.setPreview(theme, dark, q)` with q in [0,1]. Suggested frames: dispatch t=.25,.51,.75,.92; pointer q=0,.25,.5,.75,1. Compare reference and actual production at matching coordinates, background, scale, color theme, DPR and progress. Capture both actual size and magnification. Reference comparison panel is not product UI.
- All four theme/surface combinations. Capture real move→stop→click→move, rapid reversal, drag, manual takeover, disconnect/reconnect, viewport resize, reduced motion, performance mode and multiple sessions. Verify no focus dot during movement, no discontinuous morph, exact rest hotspot, no false clicks, no lingering SVG, and no duplicate cursor.
- Provide production screenshots, actual animation video, raw pixel-diff metrics with explained antialiasing tolerances, measured frame timing and permanent geometry/lifecycle/contract regression tests. Demonstrate real production event delivery; fixture/demo results alone are not acceptance.
- Reference screenshots from the design conversation were not copied as PNGs into this repository. Regenerate them using the executable references; do not claim prior screenshots or native tests were run by this commit.

Keep the actual source reference files byte-identical. Any later visual change requires separate explicit approval.
