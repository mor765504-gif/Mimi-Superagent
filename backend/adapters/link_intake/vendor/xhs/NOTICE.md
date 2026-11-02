# XHS-Downloader pure media slice

Upstream: https://github.com/JoeanAmier/XHS-Downloader
Commit: `3261312721f0b37c705ba6515885bc7f34349f2f`
Author: JoeanAmier and upstream contributors. License: GPL-3.0; full LICENSE included.

`image.py`, `video.py`, `namespace.py` are upstream source/application/image.py,
source/application/video.py, source/expansion/namespace.py. Only the imports in
image.py/video.py changed: Namespace imports .namespace and Html imports .url.
`url.py` contains the unchanged Html.format_url method from source/application/request.py.
The rest of request.py, curl_cffi, cookie management, logging, retry and network
code is excluded. Our xhs_backend validates the inputs and generated source URLs
before the host SecureFetcher can acquire anything.

Converter is excluded: its global string replacement and last-entry selection
do not meet exact-note identity and lexical JSON requirements. Existing bounded
SSR envelope/JSON parsing is retained for that boundary.
