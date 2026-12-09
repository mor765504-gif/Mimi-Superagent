"""Bounded public HTML leaf for the existing LinkIntakeService pipeline.

Resolution does not fetch. All network, representation and adoption checks
remain in SecureFetcher and LinkIntakeService. Register after platform leaves.
"""
from datetime import datetime, timedelta, timezone
import hashlib
from urllib.parse import urlsplit

from adapters.link_intake.contracts import Candidate, LinkResolution, safe_url


class GenericHTMLProvider:
    def __init__(self, locators, *, clock=None):
        self.locators = locators
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def can_handle(self, url):
        try:
            safe_url(url)
            return True
        except ValueError:
            return False

    def resolve(self, url, host_ctx):
        safe_url(url)
        now = self.clock()
        expiry = (now + timedelta(minutes=30)).isoformat()
        candidate = Candidate('original', 'web', 'text/html', 'page.html',
                              self.locators.issue(url, expiry), expiry)
        return LinkResolution('generic_html', hashlib.sha256(url.encode()).hexdigest(), url,
                              'web', urlsplit(url).hostname, None, None, 'public',
                              now.isoformat(), expiry, (candidate,))

    def validate_original(self, resolution, candidate, stage):
        # The fetcher verifies the HTML signature and declared response type,
        # then independently rechecks stage integrity before and after this hook.
        if (resolution.source != 'generic_html' or candidate.candidate_id != 'original'
                or candidate.mime != 'text/html' or stage.response_media_type != 'text/html'):
            raise ValueError('generic_html_representation_required')
