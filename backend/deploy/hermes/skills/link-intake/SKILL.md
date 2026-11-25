---
name: link-intake
description: "Acquire originals and bounded derived outputs from links or Chinese share prose across 12 supported platforms (Bilibili, Douyin, YouTube, X, Reddit, Xiaohongshu, Instagram, TikTok, WeChat, ChatGPT, Claude, Gemini) via existing link_intake_create and LinkIntakeService."
version: 1.0.0
triggers:
  - bilibili
  - douyin
  - youtube
  - x
  - reddit
  - xiaohongshu
  - instagram
  - tiktok
  - wechat
  - chatgpt
  - claude
  - gemini
safety_flags:
  - no_default_external_send
  - explicit_external_action_required
metadata:
  hermes:
    tags: [AssistHub, link-intake, media, share]
---

# Link Intake (12-Platform Wrapper Skill)

Acquire verified original files, signed download links, persistent references, and bounded derived outputs for links or Chinese share prose from the 12 supported platforms by wrapping the existing `adapters/link_intake/` pipeline and `adapters/share_intake/mcp_server.py` (`link_intake_create`).

Do not rewrite platform parsers, do not fall back to generic web fetch for supported platforms, and do not guess or fabricate content when a phase fails or returns `unknown`.

## Supported Platforms (12)

Each platform maps directly to its existing provider in `adapters/link_intake/providers/`:

| Platform | Provider Class | Notes |
|---|---|---|
| `bilibili` | `BilibiliProvider` | Video, opus/article, danmaku/subtitle metadata where available |
| `douyin` | `DouyinProvider` | Share text / short links (`v.douyin.com`, `iesdouyin.com`, `douyin.com`) |
| `youtube` | `YouTubeProvider` | Watch / shorts / `youtu.be` links, native subtitles where available |
| `x` | `XProvider` | `x.com` / `twitter.com` status/media links |
| `reddit` | `RedditProvider` | `reddit.com` / `redd.it` posts & media |
| `xiaohongshu` | `XiaohongshuProvider` | `xiaohongshu.com` / `xhslink.com` / `xhslink.cn` notes |
| `instagram` | `InstagramProvider` | `instagram.com` posts/reels |
| `tiktok` | `TikTokProvider` | `tiktok.com` / `vm.tiktok.com` / `vt.tiktok.com` |
| `wechat` | `WeChatProvider` | `mp.weixin.qq.com` articles |
| `chatgpt` | `ChatGPTProvider` | `chatgpt.com/share/...` conversations |
| `claude` | `ClaudeProvider`, `ClaudePublishedArtifactProvider` | `claude.ai` shares and `claude.site` published artifacts (original source only, unrendered) |
| `gemini` | `GeminiProvider` | `gemini.google.com` / `g.co` / `share.gemini.google` shares |

(`GenericHTMLProvider` is only a last-resort host fallback in `mimi_link_features.build_link_intake` and never overrides a matching platform provider.)

## Calling the Existing Tools

1. **MCP path**: Call `link_intake_create` (from `adapters/share_intake/mcp_server.py`) with `text` (full link or Chinese share prose) and optional `requested_outputs` (subset of `document`, `transcript`, `summary`, `translation`, `ocr`, `evidence`, `frames`).
2. **Python / CLI wrapper**: Use `deploy/hermes/skills/link-intake/intake.py` (`run_link_intake`, `intake_via_mcp`, `intake_via_service`), which wraps `link_intake_create` or `LinkIntakeService` without duplicating parser logic.

## Honesty & Safety Invariants

- **Original vs. Derived Honesty**:
  - Acquiring an original file (`text/html`, `application/json`, `text/plain`, `video/mp4`, `image/*`, `audio/*`) is **never** proof of transcript, translation, OCR, or video analysis success.
  - Only report a derived output as succeeded when a real `derive` receipt or derived artifact exists with `ok` status (for example, `requested_outputs=["document"]` via `NativeDocumentDeriver` or native subtitle conversion).
  - `translation` is not implemented; `transcript` and `ocr` lack share-channel durable jobs unless explicitly wired. Report returned blockers verbatim.
- **Safe Download & Auth Boundaries**:
  - Network resolution and downloads stay inside `SecureFetcher` (per-hop DNS/IP pinning, no environment proxy fallback, no automatic redirects, private mode-0700 staging) and `EphemeralLocators` (60-minute signed download URLs).
  - Never bypass login walls, paywalls, or anti-bot challenges. Report `needs_authorization` (`private`, `http_access_denied`) as returned.
- **`unknown`, Cancellation, and Persistent Refs**:
  - Report `unknown`, `partial`, `unavailable`, and `request_cancelled` states accurately. Never retry an `unknown` adoption or delivery automatically.
  - Preserve and surface persistent references (`material_ref`, `snapshot_id`, `opaque_ref`) separately from ephemeral 60-minute `download_url` links.
- **No Hardcoded Targets & No Default External Upload**:
  - Never hardcode Lark channel names or private GitHub repositories.
  - External send/publish flags (`auto_send_lark`, `auto_send_private_github`, `default_lark_send`, `default_private_github_publish`, `external_*`) are blocked by `check_skill_external_action_guard` unless explicitly confirmed by the user (`user_confirmed=True`).
- **Card Delivery**:
  - When `cards_delivered=true`, report that the download card was delivered to the current chat; otherwise list each file's `filename`, `mime`, and signed `download_url` (noting 1-hour expiry).
