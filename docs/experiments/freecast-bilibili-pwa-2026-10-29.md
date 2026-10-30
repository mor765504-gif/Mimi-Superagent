# FreeCast Bilibili dual-stream PWA (2026-10-29)

> Status: deployed prototype indexed here. **The implementation source has NOT yet been imported into this GitHub repository.** This file is a durable pointer, not a source-code handoff.

## Private deployment

- App: [FreeCast · B站双路](https://freecast-bili-dual-rd.dusky-shark-2942.chatgpt.site)
- Site project ID: `appgprj_6ae32f0f0644819183022b69dcfb9d00`
- Private deployment ID: `appgdep_6ae3337c96a08191bbbe1d6965dfc8f1`
- Saved version: `appgver_f045c77bb2d88191a36929d000add17d`
- Previous implementation commit (Sites source repository, not a GitHub commit): `f2823118eb6abd4d4af1722f36a34b2719b68c65`

## Base project

- Upstream repository: https://github.com/Sur4lis/FreeCast
- Audited upstream baseline: `968801be8fc167a05e6874756dc6ed209b4a57b6` (v1.24)

## Scope of deployed prototype

Bilibili-only, mobile/iPad PWA, two room inputs, dual playback, selectable main video, audio controls, delay calibration, chat protocol, saved combinations, and native HLS path. The auxiliary audio-only-looking mode is a **compatibility mode that can still download video**; it is not verified pure audio delivery.

## Verification boundaries

Previous build reported 34 passing behavior tests, typecheck and production build. Media playlist and chat-config retrieval were observed, but live playback, chat authentication, 60-minute stability and iPad hardware tests were **not** confirmed. The private site may require ChatGPT authentication.

## Source recovery / GitHub import TODO

The previous task's source lived at `/workspace/scratch/35accaa800e8/freecast-bilibili/` with build archive `/workspace/scratch/35accaa800e8/freecast-bilibili-build.tar.gz` in a separate Sites execution environment. These paths are **not mounted in the current session**. Do not assume source is archived here. Before claiming migration complete, export the saved Sites project source (project ID above), import it into a separate private GitHub repository, exclude credentials/build outputs, and verify the GitHub tree matches the deployed version. Keep this pointer until that repository link is available.
