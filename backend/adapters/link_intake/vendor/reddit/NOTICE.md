# gallery-dl pure Reddit gallery program

Source: https://github.com/mikf/gallery-dl
Version v1.32.16, commit ef30ea97c68d0d03ec49bd810ffe3fb4965559b7.
GPL-2.0-only, Copyright 2017-2026 Mike Faehrmann. Full LICENSE and upstream
copyright/license header are retained.

gallery.py contains the unchanged RedditExtractor._extract_gallery method from
gallery_dl/extractor/reddit.py, under the isolated GallerySlice containing class.
The remaining extractor, request/session/OAuth clients and built-in app ID are
excluded. driver.py is a small JSON-only standalone program with a silent logger;
host adapters validate schemas and safe source URLs before invoking it.

This program runs as an isolated subprocess rather than linking GPL-2-only code
into the host's GPL-3 HTML converter. It accepts/returns data; no PRAW, account,
OAuth or personal session is configured. No license compatibility claim for an
in-process combined derivative is made.
