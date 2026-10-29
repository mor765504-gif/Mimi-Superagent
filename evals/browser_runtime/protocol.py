from __future__ import annotations
"""Synthetic browser acceptance driver; no browser or network access.

The port is provisional until I0 publishes the authoritative contract.
"""
from dataclasses import dataclass
from typing import Protocol


class BrowserPort(Protocol):
    def open(self, fixture_id: str) -> None: ...
    def read(self, selector: str) -> str: ...
    def click(self, selector: str) -> None: ...


@dataclass(frozen=True)
class Case:
    name: str
    fixture: str
    selector: str
    expected: str
    click: str | None = None


CASES = (
    Case('static', 'static', '#message', 'synthetic content'),
    Case('interaction', 'interaction', '#result', 'completed', '#submit'),
)


def run(port: BrowserPort, cases=CASES):
    """Return per-case outcomes; exceptions are failures, never skipped passes."""
    results = []
    for case in cases:
        try:
            port.open(case.fixture)
            if case.click:
                port.click(case.click)
            actual = port.read(case.selector)
            results.append({'case': case.name, 'status': 'PASS' if actual == case.expected else 'FAIL',
                            'actual': actual})
        except Exception as exc:
            results.append({'case': case.name, 'status': 'FAIL', 'error': type(exc).__name__})
    return results


class FakeBrowser:
    """Deterministic synthetic port; deliberately cannot access URLs or files."""
    def __init__(self):
        self.page = None
        self.submitted = False

    def open(self, fixture_id):
        if fixture_id not in ('static', 'interaction'):
            raise ValueError('unknown fixture')
        self.page = fixture_id
        self.submitted = False

    def click(self, selector):
        if (self.page, selector) != ('interaction', '#submit'):
            raise ValueError('unknown action')
        self.submitted = True

    def read(self, selector):
        if (self.page, selector) == ('static', '#message'):
            return 'synthetic content'
        if (self.page, selector) == ('interaction', '#result'):
            return 'completed' if self.submitted else 'pending'
        raise ValueError('unknown selector')
