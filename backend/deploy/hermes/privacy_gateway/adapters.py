"""Optional upstream adapters; callers inject local NLP engines and host policy."""
from __future__ import annotations

from typing import Callable
from .gateway import Hit, PREFIX, PrivacyRefusal, TOKEN

DEFAULT_REGEX_PATTERNS = {
    "EMAIL": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    "CN_PHONE": r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d{9}(?!\d)",
    "PHONE": r"(?<!\d)(?:\+\d{1,3}[ -]?)?(?:\(\d{2,4}\)|\d{2,4})[ -]\d{3,4}[ -]\d{4}(?!\d)",
    "CN_ID": r"(?<![A-Za-z0-9])\d{17}[\dXx](?![A-Za-z0-9])",
    "API_KEY": r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b",
    "SECRET": r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|password|passwd)\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{8,}['\"]?",
}

DEFAULT_PRESIDIO_LABELS = {
    "EMAIL": "EMAIL_ADDRESS",
    "PHONE": "PHONE_NUMBER",
    "PERSON": "PERSON",
    "CREDIT_CARD": "CREDIT_CARD",
    "IBAN_CODE": "IBAN_CODE",
    "US_BANK_NUMBER": "US_BANK_NUMBER",
    "US_SSN": "US_SSN",
    "IP_ADDRESS": "IP_ADDRESS",
    "API_KEY": "API_KEY",
    "SECRET": "SECRET",
}

TOKEN_INNER_PATTERN = r"[A-Z][A-Z0-9_]{0,31}:[a-f0-9]{32}"
_PARTIAL_TOKEN_RE_STR = r"[A-Z][A-Z0-9_]{0,31}(?::[a-f0-9]{0,32}>?)?"


class PiighostDetector:
    """Adapter bridging piighost detectors into Gateway Hit spans with offset validation."""

    def __init__(self, *detectors):
        if not detectors:
            raise PrivacyRefusal("no detector configured")
        self.detectors = detectors

    async def __call__(self, text):
        hits = []
        for detector in self.detectors:
            for result in await detector.detect(text):
                if text[result.span.start:result.span.end] != result.text:
                    raise PrivacyRefusal("detector offset mismatch")
                hits.append(Hit(result.span.start, result.span.end, result.label))
        return hits


def build_presidio_analyzer(
    *,
    language: str = "en",
    nlp_engine=None,
    extra_recognizers: tuple = (),
):
    """Build an offline Presidio AnalyzerEngine without triggering external model downloads."""
    from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerRegistry
    from presidio_analyzer.nlp_engine import NoOpNlpEngine

    if nlp_engine is None:
        nlp_engine = NoOpNlpEngine(models=[{"lang_code": language, "model_name": "noop"}])
        nlp_engine.load()
    registry = RecognizerRegistry()
    registry.load_predefined_recognizers(languages=[language], nlp_engine=nlp_engine)
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="API_KEY",
            supported_language=language,
            patterns=[
                Pattern("openai_sk", DEFAULT_REGEX_PATTERNS["API_KEY"], 0.95),
            ],
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="SECRET",
            supported_language=language,
            patterns=[
                Pattern("kv_secret", DEFAULT_REGEX_PATTERNS["SECRET"], 0.90),
            ],
        )
    )
    for recognizer in extra_recognizers:
        registry.add_recognizer(recognizer)
    return AnalyzerEngine(registry=registry, nlp_engine=nlp_engine, supported_languages=[language])


def build_detector(
    *,
    analyzer=None,
    language: str = "en",
    threshold: float = 0.4,
    use_presidio: bool = True,
    extra_patterns: dict[str, str] | None = None,
    presidio_labels: list[str] | dict[str, str] | None = None,
):
    """Build combined piighost RegexDetector + PresidioDetector using local/offline engines."""
    from piighost.components.detector.regex import RegexDetector

    patterns = dict(DEFAULT_REGEX_PATTERNS)
    if extra_patterns:
        patterns.update(extra_patterns)
    detectors = [RegexDetector(patterns)]
    if analyzer is not None or use_presidio:
        from piighost.components.detector.ner.presidio import PresidioDetector

        if analyzer is None:
            analyzer = build_presidio_analyzer(language=language)
            labels = DEFAULT_PRESIDIO_LABELS if presidio_labels is None else presidio_labels
        else:
            labels = presidio_labels
        detectors.append(
            PresidioDetector(
                analyzer=analyzer,
                labels=labels,
                language=language,
                threshold=threshold,
            )
        )
    return PiighostDetector(*detectors)


class SafeStreamDecoder:
    """Fail-closed wrapper around piighost PlaceholderStreamDecoder for display text only."""

    def __init__(self, resolve: Callable[[str], str], *, inner_decoder=None):
        if inner_decoder is None:
            from piighost.components.placeholder.streaming import PlaceholderStreamDecoder

            inner_decoder = PlaceholderStreamDecoder(
                resolve,
                prefix=PREFIX,
                suffix=">>",
                inner=TOKEN_INNER_PATTERN,
            )
        self._inner = inner_decoder
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True
        self._inner._buffer = ""

    def feed(self, chunk: str) -> str:
        if self._cancelled:
            raise PrivacyRefusal("stream cancelled")
        if not isinstance(chunk, str):
            raise PrivacyRefusal("invalid stream chunk")
        out = self._inner.feed(chunk)
        # Never emit malformed or unclosed Mimi placeholder tokens in safe output.
        if PREFIX in out:
            self._inner._buffer = ""
            raise PrivacyRefusal("malformed placeholder")
        buf = getattr(self._inner, "_buffer", "")
        if PREFIX in buf:
            idx = buf.find(PREFIX)
            tail = buf[idx + len(PREFIX):]
            if len(buf[idx:]) > 77:
                self._inner._buffer = ""
                raise PrivacyRefusal("malformed placeholder")
            import re

            if tail and not re.fullmatch(_PARTIAL_TOKEN_RE_STR, tail):
                self._inner._buffer = ""
                raise PrivacyRefusal("malformed placeholder")
        return out

    def flush(self) -> str:
        if self._cancelled:
            raise PrivacyRefusal("stream cancelled")
        tail = self._inner.flush()
        if PREFIX in tail or (len(tail) >= 3 and PREFIX.startswith(tail)):
            raise PrivacyRefusal("malformed placeholder")
        if TOKEN.search(tail):
            raise PrivacyRefusal("malformed placeholder")
        return tail


def stream_decoder(gateway, scope, allow):
    """Build a fail-closed piighost PlaceholderStreamDecoder for authorized display text only."""
    return SafeStreamDecoder(lambda token: gateway.vault.resolve(scope, token, allow))
