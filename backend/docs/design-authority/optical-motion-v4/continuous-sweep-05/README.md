# Mimi V4.5 Continuous Sweep 05 — Computer Use visual authority

Status: construction baseline requested by user, 2026-12-02. Scope: Computer Use pointer ONLY. The V4.1 Workshop dispatch visual authority and other R2/native/mobile UI decisions are unchanged. Existing V4.2 artifacts are historical for the pointer's visual geometry; retain non-conflicting input confirmation, permissions, ownership, cancellation and viewport mapping contracts. No product implementation, real device acceptance, release authorization or merge is implied by this design commit.

## Single reference

- [reference.py](reference.py) is the executable numeric reference, flattened from the exact final preview rendering chain without changing its output. Git blob ac1bb69c07dc4fec5dfa7218bfbf10c533b18cc1.
- [parameters.json](parameters.json) is the original final preview parameter record, Git blob 9bcd9e77829edffe0d808d95e6469cef837c1106. Both palettes are identical to the original numerical render. Retained candidate/texture metadata documents earlier render stages; do not treat those fields as a requirement to render multiple simultaneous implementations.
- [runtime-contract.json](runtime-contract.json) states active numerical constants, integration and acceptance conditions, including the distinctions between observed input and visual interpolation.
- [evidence.json](evidence.json) records measured offline results and SHA-256 fingerprints of the original assets. The actual source/video archive is not included in this Git commit. Original bytes are available in the conversation handoff; regenerate via the executable reference, compare decoded RGB frames, and import original binary assets with hash verification if needed for the existing evidence system. Encoded video hashes are NOT expected to be reproducible across FFmpeg versions.
- [HANDOFF.md](HANDOFF.md) is the scoped T0 work package, not a second status ledger. T0 updates existing NEXT/acceptance rows and integrates this commit onto the live worktree after reconciliation.

Precedence: for visible pixels on the approved dark background, reference.py wins over descriptive approximations, earlier candidate images, V4.2 SVG and historical implementation parameters. The parameter record is a companion to that code, not a replacement for it. The 6.5px rest diameter is nominal, not a clipping radius; the radiance field has 11px support radius. The latest reference uses analytic radiance and an asymmetric swept field, not 48 opaque shells, no separate caustic line, and no independent bright dot during movement. There is one optical body. Dark background is #19171E. Light background was not approved: known earlier bright-core ring issue; preserve the actual shared palette/geometry, obtain new visual approval for any light-specific corrections. Do not silently call light mode PASS.

## Reproduce

In an isolated reference-only Python environment (tested Python 3.13.5, numpy 2.3.5, numba 0.65.1, Pillow 12.3.0; ffmpeg available), run:

```sh
python reference.py --theme violet --fps 60 --output /tmp/mimi-violet.mp4
python reference.py --theme blue --fps 60 --output /tmp/mimi-blue.mp4
python reference.py --theme blue --time-ms 650 --output /tmp/mimi-blue-650.png
```

For the exact synthetic preview, 620×300 RGB, t=0..2400ms exclusive, 144 frames per theme at 60fps. The 288 flattened frames were compared to the original render pipeline directly, before encoding: maximum RGB channel delta 0 in every frame. Reference contains a synthetic figure-eight, not actual input and not production runtime code. Never inject the synthetic route into live Computer Use. For source/palette verification render at 1x; for production compare identical coordinates, scale, theme, background, input samples, DPR and time. Export a lossless reference when doing pixel comparisons; MP4 is lossy, GIF timing is not a presentation timing measurement.

## Parameter interpretation

All distances in CSS px, times in ms, speed in px/ms, curvature in px^-1. Gamma 2.2 approximation; source-over contribution weights are a, b(1-a), c(1-a)(1-b), where a,b,c are Gaussian alpha values. Alpha = sum of weights × clamp((11-r)/2.5,0,1); RGB = weighted gamma-linear mix normalized by sum of weights, then gamma encoded. Do NOT simply add peak intensities. This preserves approved soft hover and micro-motion without plastic shell. No white-core or independent focus overlay.

High-speed rear arc follows recent confirmed/executed samples, rather than a fixed arc, straight stamp or persistent canvas accumulation. Optical bend compression is relaxed as speed reaches full long-swipe activation. Keep the forward head joined using the final quintic speed blend, 6px bounded local addition and 32px decay. Rear curve cap is min(target, available recent arc, 330px), with 220ms horizon and 2.35rad accumulated turn cutoff. The 1ms reference sample interval is synthetic resampling, not a mandatory network event rate. Render the latest input position immediately; display refresh determines update cadence, not physical speed or time window. Never delay actual input for visual effects.

## Acceptance and implementation

See runtime-contract.json and HANDOFF.md. Separate original reference identity, numerical equivalence, actual presentation timing, real input path, and product acceptance. Existing 60Hz reference has all 144 frames per palette within the full 16.67ms offline budget, but P95 4.299/4.241ms exceeds the earlier 2ms internal optimization objective. Do not claim this design passed real-time hardware, full product, light surface or new click appearance. Use actual WPE WebKit, macOS native/app shell and applicable mobile/remote presentation paths; test 60Hz first, then supported higher/variable refresh. Existing native Workshop rendering issue may be fixed as a separate nonvisual performance delta without modifying V4.1 visual parameters. No new architecture, no parallel authoritative runtime, no fake real product receipts.
