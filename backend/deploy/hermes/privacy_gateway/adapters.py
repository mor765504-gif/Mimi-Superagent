"""Optional upstream adapters; callers inject local NLP engines and host policy."""
from __future__ import annotations

from datetime import date
import re
from typing import Callable, Iterable

from .gateway import Hit, PREFIX, PrivacyRefusal, TOKEN

DEFAULT_REGEX_PATTERNS = {
    "EMAIL": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    "CN_PHONE": r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d{9}(?!\d)",
    "PHONE": r"(?<!\d)(?:\+\d{1,3}[ -]?)?(?:\(\d{2,4}\)|\d{2,4})[ -]\d{3,4}[ -]\d{4}(?!\d)",
    "CN_ID": r"(?<![A-Za-z0-9])\d{17}[\dXx](?![A-Za-z0-9])",
    "API_KEY": (
        r"\b(?:sk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}"
        r"|gh[pous]_[A-Za-z0-9]{20,}"
        r"|github_pat_[A-Za-z0-9_]{20,}"
        r"|AKIA[0-9A-Z]{16}"
        r"|xox[baprs]-[A-Za-z0-9-]{10,}"
        r"|AIza[0-9A-Za-z_-]{30,})\b"
    ),
    "SECRET": (
        r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret"
        r"|private[_-]?key|password|passwd)\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{8,}['\"]?"
    ),
    "PRIVATE_KEY": r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    "JWT": r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b",
    "BEARER_TOKEN": r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*",
}

DEFAULT_PRESIDIO_LABELS = {
    "EMAIL": "EMAIL_ADDRESS",
    "PHONE": "PHONE_NUMBER",
    "PERSON": "PERSON",
    "CN_NAME": "CN_NAME",
    "CN_ID": "CN_ID",
    "CN_ADDRESS": "CN_ADDRESS",
    "ADDRESS": "ADDRESS",
    "BANK_CARD": "BANK_CARD",
    "CREDIT_CARD": "CREDIT_CARD",
    "IBAN_CODE": "IBAN_CODE",
    "US_BANK_NUMBER": "US_BANK_NUMBER",
    "US_SSN": "US_SSN",
    "IP_ADDRESS": "IP_ADDRESS",
    "API_KEY": "API_KEY",
    "SECRET": "SECRET",
    "PRIVATE_KEY": "PRIVATE_KEY",
    "JWT": "JWT",
    "BEARER_TOKEN": "BEARER_TOKEN",
}

TOKEN_INNER_PATTERN = r"[A-Z][A-Z0-9_]{0,31}:[a-f0-9]{32}"
_PARTIAL_TOKEN_RE_STR = r"[A-Z][A-Z0-9_]{0,31}(?::[a-f0-9]{0,32}>?)?"

_CN_ID_PROVINCE_CODES = frozenset({
    "11", "12", "13", "14", "15",
    "21", "22", "23",
    "31", "32", "33", "34", "35", "36", "37",
    "41", "42", "43", "44", "45", "46",
    "50", "51", "52", "53", "54",
    "61", "62", "63", "64", "65",
    "71", "81", "82",
})
_CN_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CN_ID_CHECK_CHARS = "10X98765432"

_CN_NAME_STOPWORDS = frozenset({
    "姓名", "联系人", "收件人", "寄件人", "户名", "持卡人", "法人", "代表",
    "客户", "患者", "学生", "员工", "同事", "朋友", "我们", "你们", "他们",
    "自己", "这个", "那个", "所有", "每位", "各位", "相关", "负责", "先生",
    "女士", "小姐", "老师", "同学", "经理", "医生", "主任", "教授", "地址",
    "电话", "邮箱", "身份证", "银行卡", "公司", "部门", "信息", "通知", "回复",
})

_CN_SURNAME_CHARS = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐"
    "费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
    "和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁"
    "杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
    "虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚"
    "程嵇邢滑裴陆荣翁荀羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓"
    "牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武符刘景詹束龙"
    "叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴鬱胥能苍双"
    "闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍卻璩桑桂濮牛寿通边扈燕冀郏浦尚农"
    "温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘"
    "匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空"
    "曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公"
)


def validate_cn_id_checksum(value: str) -> bool:
    """Validate an 18-digit Chinese Resident ID using province, date, and ISO 7064 Mod 11-2."""
    if not isinstance(value, str) or len(value) != 18:
        return False
    if not value[:17].isdigit() or value[17] not in "0123456789Xx":
        return False
    if value[:2] not in _CN_ID_PROVINCE_CODES:
        return False
    try:
        year = int(value[6:10])
        month = int(value[10:12])
        day = int(value[12:14])
        if not (1900 <= year <= 2099):
            return False
        date(year, month, day)
    except ValueError:
        return False
    total = sum(int(value[i]) * _CN_ID_WEIGHTS[i] for i in range(17))
    expected = _CN_ID_CHECK_CHARS[total % 11]
    return value[17].upper() == expected


def validate_luhn(value: str) -> bool:
    """Validate a bank/payment card digit sequence using the Luhn Mod-10 checksum."""
    if not isinstance(value, str):
        return False
    digits = re.sub(r"[\s-]+", "", value)
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    if len(set(digits)) == 1:
        return False
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        n = ord(ch) - 48
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _build_offline_recognizers(*, strict_cn_id_checksum: bool = False, include_chinese: bool = True) -> list:
    """Build local offline Presidio EntityRecognizers (zero external downloads)."""
    from presidio_analyzer import EntityRecognizer, Pattern, PatternRecognizer, RecognizerResult

    class CnIdRecognizer(EntityRecognizer):
        _CANDIDATE_RE = re.compile(
            r"(?<![A-Za-z0-9])([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?![A-Za-z0-9])"
        )

        def __init__(self, *, require_checksum: bool = False, supported_language: str = "en"):
            self.require_checksum = require_checksum
            super().__init__(
                supported_entities=["CN_ID"],
                supported_language=supported_language,
                name="MimiCnIdRecognizer",
            )

        def load(self) -> None:
            return None

        def analyze(self, text: str, entities: list[str], nlp_artifacts=None):
            if "CN_ID" not in entities:
                return []
            results = []
            for m in self._CANDIDATE_RE.finditer(text):
                cand = m.group(1)
                if validate_cn_id_checksum(cand):
                    results.append(RecognizerResult("CN_ID", m.start(1), m.end(1), 0.98))
                elif not self.require_checksum and cand[:2] in _CN_ID_PROVINCE_CODES:
                    results.append(RecognizerResult("CN_ID", m.start(1), m.end(1), 0.65))
            return results

    class BankCardRecognizer(EntityRecognizer):
        _CARD_RE = re.compile(
            r"(?<!\d)(?:\d{4}(?:[ -]\d{4}){3}(?:[ -]\d{1,3})?|62\d{14,17}|\d{16,19})(?!\d)"
        )

        def __init__(self, *, supported_language: str = "en"):
            super().__init__(
                supported_entities=["BANK_CARD"],
                supported_language=supported_language,
                name="MimiBankCardRecognizer",
            )

        def load(self) -> None:
            return None

        def analyze(self, text: str, entities: list[str], nlp_artifacts=None):
            if "BANK_CARD" not in entities:
                return []
            results = []
            for m in self._CARD_RE.finditer(text):
                raw = m.group(0)
                digits = re.sub(r"[\s-]+", "", raw)
                # Keep 16-digit Visa/MC/Amex cards eligible for Presidio CREDIT_CARD refusal,
                # while masking UnionPay (62...) and 17-19 digit bank cards via BANK_CARD.
                if not (digits.startswith("62") or len(digits) >= 17):
                    continue
                if validate_luhn(digits):
                    results.append(RecognizerResult("BANK_CARD", m.start(), m.end(), 0.92))
            return results

    class CnNameRecognizer(EntityRecognizer):
        _PREFIX_RE = re.compile(
            r"(?:姓名|联系人|收件人|寄件人|户名|持卡人|法人|客户|患者|学生|员工|我叫|名字是|叫我)\s*[:：]?\s*([\u4e00-\u9fff]{2,4})"
        )
        _HONORIFIC_RE = re.compile(
            rf"([{_CN_SURNAME_CHARS}][\u4e00-\u9fff]{{1,2}})(?:先生|女士|小姐|老师|同学|经理|医生|主任|教授|工程师)"
        )

        def __init__(self, *, supported_language: str = "en"):
            super().__init__(
                supported_entities=["CN_NAME"],
                supported_language=supported_language,
                name="MimiCnNameRecognizer",
            )

        def load(self) -> None:
            return None

        def analyze(self, text: str, entities: list[str], nlp_artifacts=None):
            if "CN_NAME" not in entities:
                return []
            results = []
            seen: set[tuple[int, int]] = set()
            for pattern, score in ((self._PREFIX_RE, 0.88), (self._HONORIFIC_RE, 0.82)):
                for m in pattern.finditer(text):
                    name = m.group(1)
                    if name in _CN_NAME_STOPWORDS:
                        continue
                    span = (m.start(1), m.end(1))
                    if span not in seen:
                        seen.add(span)
                        results.append(RecognizerResult("CN_NAME", span[0], span[1], score))
            return results

    class CnAddressRecognizer(EntityRecognizer):
        _ADDR_RE = re.compile(
            r"(?:[\u4e00-\u9fff]{2,6}(?:省|自治区)|北京|上海|天津|重庆)?"
            r"(?:[\u4e00-\u9fff]{2,8}(?:市|自治州|盟|地区))?"
            r"(?:[\u4e00-\u9fff]{1,8}(?:区|县|旗))?"
            r"(?:[\u4e00-\u9fff0-9A-Za-z]{1,16}(?:街道|镇|乡|路|街|大道|巷|弄|胡同|园区|社区|广场))"
            r"[\u4e00-\u9fff0-9A-Za-z\-]{1,28}(?:号院?|栋|幢|座|单元|楼|层|室)"
        )

        def __init__(self, *, supported_language: str = "en"):
            super().__init__(
                supported_entities=["CN_ADDRESS"],
                supported_language=supported_language,
                name="MimiCnAddressRecognizer",
            )

        def load(self) -> None:
            return None

        def analyze(self, text: str, entities: list[str], nlp_artifacts=None):
            if "CN_ADDRESS" not in entities:
                return []
            return [
                RecognizerResult("CN_ADDRESS", m.start(), m.end(), 0.85)
                for m in self._ADDR_RE.finditer(text)
            ]

    class EnContextPersonRecognizer(EntityRecognizer):
        _EN_NAME_RE = re.compile(
            r"(?i:name|contact|recipient|patient|student|mr\.?|ms\.?|mrs\.?|dr\.?)[ \t]*[: ][ \t]*"
            r"([A-Z][a-z]{1,20}(?:[ \t]+[A-Z][a-z]{1,20}){1,2})\b"
        )

        def __init__(self, *, supported_language: str = "en"):
            super().__init__(
                supported_entities=["PERSON"],
                supported_language=supported_language,
                name="MimiEnContextPersonRecognizer",
            )

        def load(self) -> None:
            return None

        def analyze(self, text: str, entities: list[str], nlp_artifacts=None):
            if "PERSON" not in entities:
                return []
            return [
                RecognizerResult("PERSON", m.start(1), m.end(1), 0.80)
                for m in self._EN_NAME_RE.finditer(text)
            ]

    class EnAddressRecognizer(EntityRecognizer):
        """Case-sensitive English street address recognizer (avoids code/ID false positives like ST-C1)."""

        _TITLE_SUFFIX = (
            r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln"
            r"|Way|Court|Ct|Place|Pl|Terrace|Ter|Parkway|Pkwy|Highway|Hwy|Circle|Cir)"
        )
        _UPPER_SUFFIX = (
            r"(?:STREET|ST|AVENUE|AVE|ROAD|RD|BOULEVARD|BLVD|DRIVE|DR|LANE|LN"
            r"|WAY|COURT|CT|PLACE|PL|TERRACE|TER|PARKWAY|PKWY|HIGHWAY|HWY|CIRCLE|CIR)"
        )
        _HYPHEN_DIR = (
            r"(?:North|South|East|West|Northeast|Northwest|Southeast|Southwest"
            r"|NORTH|SOUTH|EAST|WEST|NORTHEAST|NORTHWEST|SOUTHEAST|SOUTHWEST"
            r"|NE|NW|SE|SW)"
        )
        _SPACE_DIR = (
            r"(?:North|South|East|West|Northeast|Northwest|Southeast|Southwest"
            r"|NORTH|SOUTH|EAST|WEST|NORTHEAST|NORTHWEST|SOUTHEAST|SOUTHWEST"
            r"|NE|NW|SE|SW|N\.?|S\.?|E\.?|W\.?)"
        )
        _WORD = r"(?:[A-Z][A-Za-z']*(?:-[A-Za-z][A-Za-z']*)*\.?|\d{1,3}(?:st|nd|rd|th|ST|ND|RD|TH))"
        _CONN = r"(?:of|the|de|la|du|des|and|&)"
        _UNIT = (
            r"(?:[ \t]*,?[ \t]*(?:(?:Apt\.?|APT\.?|Suite|SUITE|Ste\.?|STE\.?|Unit|UNIT)[ \t]*#?[ \t]*[A-Za-z0-9-]+"
            r"|#[ \t]*[A-Za-z0-9-]+))"
        )
        _ADDR_RE = re.compile(
            r"(?<![A-Za-z0-9._/-])"
            r"(?P<num>\d{1,5})"
            r"[ \t]+"
            rf"(?P<street>{_WORD}(?:[ \t]+(?:{_WORD}|{_CONN})){{0,4}})"
            r"[ \t]+"
            rf"(?P<suffix>{_TITLE_SUFFIX}|{_UPPER_SUFFIX})"
            r"(?P<dot>\.(?![A-Za-z0-9]))?"
            rf"(?P<dir>(?:-{_HYPHEN_DIR}|[ \t]+{_SPACE_DIR})(?![A-Za-z0-9/_-]|\.[A-Za-z0-9]))?"
            rf"(?P<unit>{_UNIT})?"
            r"(?![A-Za-z0-9/_-]|\.[A-Za-z0-9])"
        )

        def __init__(self, *, supported_language: str = "en"):
            super().__init__(
                supported_entities=["ADDRESS"],
                supported_language=supported_language,
                name="MimiEnAddressRecognizer",
            )

        def load(self) -> None:
            return None

        def analyze(self, text: str, entities: list[str], nlp_artifacts=None):
            if "ADDRESS" not in entities:
                return []
            results = []
            for m in self._ADDR_RE.finditer(text):
                street = m.group("street")
                if len(street) > 64:
                    continue
                suffix = m.group("suffix")
                direction = m.group("dir") or ""
                if suffix.isupper():
                    # ALL-CAPS suffixes (e.g. ST, RD, AVE) require an ALL-CAPS street name
                    # so technical identifiers like "3 Objects ST-C1" or "3 items ST" never match.
                    letters = [ch for ch in street if ch.isalpha()]
                    if not letters or not all(ch.isupper() for ch in letters):
                        continue
                    if direction:
                        dir_letters = [ch for ch in direction if ch.isalpha()]
                        if dir_letters and not all(ch.isupper() for ch in dir_letters):
                            continue
                elif direction.startswith("-"):
                    dir_core = direction[1:]
                    if dir_core.isupper() and dir_core not in {"NE", "NW", "SE", "SW"}:
                        continue
                results.append(RecognizerResult("ADDRESS", m.start(), m.end(), 0.82))
            return results

    recognizers = [
        PatternRecognizer(
            supported_entity="API_KEY",
            supported_language="en",
            patterns=[Pattern("openai_sk", DEFAULT_REGEX_PATTERNS["API_KEY"], 0.95)],
        ),
        PatternRecognizer(
            supported_entity="SECRET",
            supported_language="en",
            patterns=[Pattern("kv_secret", DEFAULT_REGEX_PATTERNS["SECRET"], 0.90)],
        ),
        PatternRecognizer(
            supported_entity="PRIVATE_KEY",
            supported_language="en",
            patterns=[Pattern("pem_private_key", DEFAULT_REGEX_PATTERNS["PRIVATE_KEY"], 0.98)],
        ),
        PatternRecognizer(
            supported_entity="JWT",
            supported_language="en",
            patterns=[Pattern("jwt_token", DEFAULT_REGEX_PATTERNS["JWT"], 0.95)],
        ),
        PatternRecognizer(
            supported_entity="BEARER_TOKEN",
            supported_language="en",
            patterns=[Pattern("bearer_token", DEFAULT_REGEX_PATTERNS["BEARER_TOKEN"], 0.92)],
        ),
        EnAddressRecognizer(supported_language="en"),
        EnContextPersonRecognizer(supported_language="en"),
        BankCardRecognizer(supported_language="en"),
        CnIdRecognizer(require_checksum=strict_cn_id_checksum, supported_language="en"),
    ]
    if include_chinese:
        recognizers.extend([
            CnNameRecognizer(supported_language="en"),
            CnAddressRecognizer(supported_language="en"),
        ])
    return recognizers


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
    strict_cn_id_checksum: bool = False,
    include_chinese: bool = True,
):
    """Build an offline Presidio AnalyzerEngine without triggering external model downloads."""
    from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
    from presidio_analyzer.nlp_engine import NoOpNlpEngine

    langs = [language] if language == "en" else ["en", language]
    if nlp_engine is None:
        nlp_engine = NoOpNlpEngine(models=[{"lang_code": code, "model_name": "noop"} for code in langs])
        nlp_engine.load()
    registry = RecognizerRegistry(supported_languages=langs)
    registry.load_predefined_recognizers(languages=["en"], nlp_engine=nlp_engine)
    for rec in _build_offline_recognizers(
        strict_cn_id_checksum=strict_cn_id_checksum,
        include_chinese=include_chinese,
    ):
        registry.add_recognizer(rec)
        if language != "en":
            # Clone/register same offline pattern recognizers under non-en language code when requested.
            rec_lang = type(rec).__name__
            if hasattr(rec, "patterns"):
                from presidio_analyzer import PatternRecognizer
                registry.add_recognizer(
                    PatternRecognizer(
                        supported_entity=rec.supported_entities[0],
                        supported_language=language,
                        patterns=list(rec.patterns),
                    )
                )
            elif hasattr(rec, "require_checksum"):
                registry.add_recognizer(type(rec)(require_checksum=rec.require_checksum, supported_language=language))
            elif rec_lang in {"BankCardRecognizer", "CnNameRecognizer", "CnAddressRecognizer", "EnContextPersonRecognizer", "EnAddressRecognizer"}:
                registry.add_recognizer(type(rec)(supported_language=language))
    for recognizer in extra_recognizers:
        registry.add_recognizer(recognizer)
    return AnalyzerEngine(registry=registry, nlp_engine=nlp_engine, supported_languages=langs)


def build_detector(
    *,
    analyzer=None,
    language: str = "en",
    threshold: float = 0.4,
    use_presidio: bool = True,
    extra_patterns: dict[str, str] | None = None,
    presidio_labels: list[str] | dict[str, str] | None = None,
    strict_cn_id_checksum: bool = False,
    include_chinese: bool = True,
):
    """Build combined piighost RegexDetector + PresidioDetector using local/offline engines."""
    from piighost.components.detector.regex import RegexDetector

    patterns = dict(DEFAULT_REGEX_PATTERNS)
    if strict_cn_id_checksum:
        # Defer CN_ID detection to CnIdRecognizer with ISO 7064 Mod 11-2 verification.
        patterns.pop("CN_ID", None)
    if extra_patterns:
        patterns.update(extra_patterns)
    detectors = [RegexDetector(patterns)]
    if analyzer is not None or use_presidio:
        from piighost.components.detector.ner.presidio import PresidioDetector

        if analyzer is None:
            analyzer = build_presidio_analyzer(
                language=language,
                strict_cn_id_checksum=strict_cn_id_checksum,
                include_chinese=include_chinese,
            )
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


def build_bilingual_detector(
    *,
    strict_cn_id_checksum: bool = True,
    threshold: float = 0.4,
    extra_patterns: dict[str, str] | None = None,
    extra_recognizers: tuple = (),
):
    """Build offline bilingual (Chinese/English/mixed) detector with strict ID & Luhn checksums."""
    analyzer = build_presidio_analyzer(
        language="en",
        extra_recognizers=extra_recognizers,
        strict_cn_id_checksum=strict_cn_id_checksum,
        include_chinese=True,
    )
    return build_detector(
        analyzer=analyzer,
        language="en",
        threshold=threshold,
        extra_patterns=extra_patterns,
        presidio_labels=DEFAULT_PRESIDIO_LABELS,
        strict_cn_id_checksum=strict_cn_id_checksum,
        include_chinese=True,
    )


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
