"""Only Html.format_url from upstream request.py; intentionally no HTTP client.

GPL-3.0, JoeanAmier/XHS-Downloader at the commit in NOTICE.md.
"""
class Html:
    @staticmethod
    def format_url(url: str) -> str:
        return bytes(url, "utf-8").decode("unicode_escape")
