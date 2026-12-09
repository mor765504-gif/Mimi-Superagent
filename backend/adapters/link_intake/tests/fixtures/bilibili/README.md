Synthetic offline examples, not recordings or live/auth success.

Reference inspected read-only: https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/bilibili.py (Unlicense; no copied implementation or added dependency).
Supported fields: window.__INITIAL_STATE__.videoData/upData/error; window.__playinfo__.data.dash.video/audio and durl; /x/player/wbi/v2 data.subtitle.subtitles[].subtitle_url.
DASH tracks are separate originals; durl entries are separate ordered fragments, never claimed as a merged video. Subtitle original is JSON, not fabricated SRT/plain text.
The synthetic deadline/expiry URLs contain only dummy signatures; they test conservative host TTL handling, not a live signing protocol.
