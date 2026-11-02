# Douyin synthetic fixtures

No live capture, secrets, paid API response, copied extractor code or auth state.
Shapes only are grounded in these primary sources:
- https://raw.githubusercontent.com/yt-dlp/yt-dlp/master/yt_dlp/extractor/tiktok.py (Douyin web detail endpoint / aweme_detail; play_addr/download_addr/cover url_list).
- https://github.com/jiuhunwl/short_videos/blob/main/api/douyin/DouyinParser.php (window._ROUTER_DATA loaderData video_*/videoInfoRes/item_list).
- https://github.com/zbfzn/douyin-clear-php/issues/9 (firsthand historical detail payload with boolean status.is_private/is_delete and private_status).
All IDs, titles, local media URLs, state combinations and byte fixtures here are synthetic test inputs; current platform availability and error semantics are not established.
rate_limit_unknown.json is deliberately unclassified: code 9 has no asserted native meaning. It must produce unavailable, never rate_limited or private. Actual HTTP 429 is tested separately.
public.html and public.json describe the same item; JSON is diagnostic resolution data only and never a text candidate. MP4 is a minimal signature-bearing synthetic container, not a playable media/codec test. PNG is a valid single-pixel original.
Photo albums, live photos, audio/music, captions, DASH/HLS, alternate encodings/qualities, and RENDER_DATA are outside this bounded representation support.
