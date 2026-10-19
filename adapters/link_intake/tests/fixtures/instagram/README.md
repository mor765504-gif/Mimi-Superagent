Synthetic offline pages, not live Instagram captures. Field paths grounded in primary extractor source (inspected 2026-10-08):
https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/instagram.py (RelayPrefetchedStreamCache -> __bbox.result.data.xig_polaris_media.if_not_gated_logged_out; product media_type, code, user, caption, taken_at, carousel_media, video_versions, image_versions2).
https://github.com/yt-dlp/yt-dlp/blob/2023.03.04/yt_dlp/extractor/instagram.py (legacy _sharedData -> entry_data.PostPage.graphql.shortcode_media, GraphImage/GraphVideo/GraphSidecar).
No implementation copied or extractor dependency added. Explicit user/owner.is_private is required by this leaf even where the upstream extractor does not require it.
Deleted-page wording is ambiguous (broken link or removed); classification is unavailable, never proof of deletion. The few-minutes rate fixture also remains unavailable: primary repository issue https://github.com/instaloader/instaloader/issues/2487 documents this message with authentication failures. HTTP200 payload deleted/rate_limited semantics are NOT established. Private fixture carries explicit native is_private=true. Gated/login/unknown access fail closed.
original.png and poster.jpg are valid tiny synthetic images. original.mp4 is an ISO-BMFF container/signature fixture with no playable codec claim. JPEG generated once using existing Pillow; product/tests require stdlib only. MP4 stream byte identity, not audiovisual decoding, is tested.
Optional WEBP/DASH representations are deliberately present to check that supported originals survive. No JSON/HTML page is relabelled as a text material.
Privacy field reference: https://github.com/subzeroid/instagrapi/blob/master/instagrapi/types.py (native user is_private fields; this provider requires an explicit bool rather than borrowing upstream default values). Public primary source snapshots are private evidence only, not shipped/copied code. The leaf caps oe hex timestamp expiry where supplied; other CDN expiry/signing schemes and earlier server invalidation remain uncovered.

2026-10-13 D016 update: WEBP is now supported. `webp.html` preserves the old
unsupported-WEBP synthetic case, `original.webp` is a valid generated 2x2 lossless
image (no live provenance), and unsupported.html uses SVG instead. Carousel now
retains its third native WEBP position, followed by a cover-role video preview;
there is no URL-based collapse of different logical positions. These source/Core
byte fixtures still do not prove live Instagram access or audiovisual decode.
