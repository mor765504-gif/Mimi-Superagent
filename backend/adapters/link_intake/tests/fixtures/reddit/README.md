# Reddit synthetic fixtures

All bodies, IDs, people, URLs and tokens are synthetic. These fixtures establish
local parsing and secure staging only, not successful live/authenticated Reddit
acquisition. No captured sessions or upstream content are included.

Bounded primary references inspected 2026-10-07:
- https://www.reddit.com/dev/api/ : comments article/comment/context parameters,
  Listing envelopes and raw_json=1 response encoding.
- https://developers.reddit.com/docs/api/redditapi/models/type-aliases/RedditVideo :
  fallback video URL distinct from DASH/HLS playlist URLs.
- https://raw.githubusercontent.com/reddit/devvit/main/packages/reddit/src/models/Post.ts :
  post body, permalink, access/removal-related metadata, video and gallery models.

REST snake_case media/gallery fixtures exercise the supported shape; the Devvit
camelCase SDK shapes are not accepted as REST responses. Gallery/CDN fixture
coverage is offline and must be independently probed before live support claims.
Only URLs actually present in source payloads become media candidates. No guessed
audio URLs, manifest crawling, playlist assembly, HTML execution or pagination.
