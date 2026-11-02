# TikTok fixture provenance

All page fixtures and locally generated media are synthetic, not saved TikTok
responses or evidence of current public availability. No Douyin shape is reused.

Grounding read on 2026-10-08:
- Official documentation: https://developers.tiktok.com/docs/en/embed-videos
  documents embedding and thumbnails, not a public raw-video download guarantee.
- Firsthand extractor author observations:
  https://raw.githubusercontent.com/yt-dlp/yt-dlp/master/yt_dlp/extractor/tiktok.py
  `_get_universal_data`, `_extract_web_data_and_status`, `_extract_web_formats`,
  `_parse_aweme_video_web`, and `TikTokIE._real_extract` identify the universal
  script/default-scope/video-detail/itemStruct, string or src-list playAddr,
  downloadAddr, cover fields and private codes 10216/10222. No implementation
  source was copied; this is an independent stdlib parser, no new dependency.

Only the universal page state is supported. No app endpoints/signatures,
challenge cookies, login, DRM, oEmbed fallback, SIGI, galleries or Douyin support.
Malformed/unknown payloads, including status 10204, are unavailable. No payload
code is claimed to mean deleted or rate limited; observed HTTP 404/410/429 tests
prove only the frozen HTTP mapping. Missing or extensionless image MIME is OPEN;
unsupported optional covers do not discard available video candidates. Covers
alone represent cover bytes, never a complete playable original. Signed URLs stay
only in EphemeralLocators; explicit expires/x-expires deadlines shorten candidates.
The synthetic MP4 test body is deliberately invalid and used only for transport
and rejection tests. The PNG fixture is a real decodable 1x1 PNG for Core adoption.
Local HTTP transport maps checked public fixture hosts to a trusted local socket
only after SecureFetcher checks policy. Production transport remains unchanged.
