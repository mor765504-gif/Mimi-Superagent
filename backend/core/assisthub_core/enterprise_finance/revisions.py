"""Revision guards for provisional financial processing fixtures."""

class StaleRevision(ValueError):
    """The caller did not observe the current document revision."""


def require_current(actual, expected):
    if actual != expected:
        raise StaleRevision('document revision changed')
