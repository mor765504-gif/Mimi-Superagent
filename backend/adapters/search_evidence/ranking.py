"""Explainable local fusion. Host grants are checked before any scorer sees data."""
from collections.abc import Mapping
from datetime import datetime
from urllib.parse import urlsplit
import math
import re
import unicodedata


_CJK_CHAR = (
    r'\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff'
    r'\u3040-\u309f\u30a0-\u30ff'
    r'\uac00-\ud7af\u1100-\u11ff\u3130-\u318f'
)
_CJK_RUN_RE = re.compile(f'[{_CJK_CHAR}]+')
_CJK_PARTICLE_SPLIT_RE = re.compile(r'[的了着过与及或跟暨]')
_ASCII_TOKEN_RE = re.compile(r'[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*')
_CAMEL_BOUNDARY_RE = re.compile(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')
_HEX_HASH_RE = re.compile(r'^[0-9a-f]{12,}$')
_RESOLUTION_TOKEN_RE = re.compile(
    r'^(?:\d{2,5}x\d{2,5}|\d{3,4}[pi]|[248]k|\d{2,3}(?:fps|hz|mm|cm|px|mp))$'
)

_STOPWORDS = frozenset({
    'a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'for', 'from', 'in', 'into',
    'is', 'it', 'of', 'on', 'or', 'that', 'the', 'their', 'this', 'to', 'vs',
    'versus', 'with',
})

_NON_PRODUCT_ANCHORS = _STOPWORDS | frozenset({
    'about', 'after', 'all', 'angle', 'april', 'aug', 'august', 'before', 'best',
    'between', 'built', 'chapter', 'code', 'compare', 'comparison', 'copyright',
    'day', 'days', 'dec', 'december', 'early', 'edition', 'fall', 'feb',
    'february', 'fig', 'figure', 'first', 'floor', 'free', 'full', 'guide',
    'hour', 'hours', 'image', 'images', 'item', 'jan', 'january', 'jul', 'july',
    'jun', 'june', 'late', 'level', 'line', 'list', 'mar', 'march', 'may',
    'month', 'months', 'more', 'new', 'next', 'no', 'nov', 'november', 'number',
    'oct', 'october', 'official', 'old', 'only', 'open', 'over', 'overview',
    'page', 'pages', 'part', 'photo', 'photos', 'pic', 'picture', 'published',
    'rank', 'release', 'released', 'report', 'result', 'results', 'review',
    'reviews', 'room', 'rooms', 'rule', 'rules', 'score', 'sec', 'section',
    'sep', 'sept', 'september', 'shot', 'since', 'size', 'source', 'spec',
    'specs', 'spring', 'step', 'steps', 'summer', 'table', 'test', 'than',
    'tier', 'time', 'top', 'total', 'type', 'under', 'unit', 'until', 'update',
    'updated', 'used', 'user', 'users', 'view', 'views', 'week', 'weeks',
    'width', 'winter', 'year', 'years',
})

_PRODUCT_TIERS = frozenset({
    'pro', 'max', 'ultra', 'plus', 'mini', 'air', 'se', 'lite', 'fe', 'ti',
    'super', 'xt', 'xtx', 'slim', 'fold', 'flip', 'gt', 'gts', 'youth',
    '青春版', '至尊版', '标准版', '探索版', '旗舰版',
})

_VERSION_KEYWORDS = frozenset({'gen', 'generation', 'series', 'mark', 'mk', 'ver', 'version'})

_ROMAN_TO_INT = {
    'i': '1', 'ii': '2', 'iii': '3', 'iv': '4', 'v': '5',
    'vi': '6', 'vii': '7', 'viii': '8', 'ix': '9', 'x': '10',
}

_CJK_HEAD_NOUNS = (
    '书院', '学院', '大学', '校区', '医院', '车站', '机场', '酒店', '博物馆', '图书馆', '体育馆',
    '大厦', '大楼', '广场', '公园', '宿舍', '楼', '堂', '斋', '苑', '馆',
)

_GENERIC_CJK_MODIFIERS = frozenset({
    '一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '百', '零',
    '一楼', '二楼', '三楼', '四楼', '五楼', '六楼', '七楼', '八楼', '九楼', '十楼',
    '大', '小', '新', '旧', '高', '低', '主', '副', '顶', '底', '本', '该', '某',
    '各', '全', '前', '后', '左', '右', '东', '西', '南', '北', '中', '内', '外',
    '上', '下', '同', '异', '他', '其', '此', '每', '多', '少', '双', '单',
    '学生', '男生', '女生', '男女', '男女生', '本科', '本科生', '研究生', '博士', '博士生',
    '宿生', '教职', '员工', '国际', '公立', '私立', '国立', '市立', '省立',
    '教学', '办公', '实验', '行政', '综合', '科研', '学术', '附属', '第一', '第二', '第三',
    '宿舍', '住宅', '居民', '写字', '商业', '商住', '公共', '室内', '室外', '不同', '其他',
    '学校', '校园', '香港', '中国', '大学', '书院', '学院', '大楼', '高楼', '阁楼', '门楼',
    '钟楼', '鼓楼', '塔楼', '裙楼', '主楼', '副楼', '顶楼', '底楼', '整栋', '整座',
    '图书', '体育', '博物', '展览', '美术', '科技', '文化', '艺术', '纪念', '场馆',
    '分馆', '总馆', '新馆', '旧馆', '宾馆', '旅馆', '餐馆', '茶馆', '食堂', '礼堂',
    '讲堂', '会堂', '祠堂', '课堂', '大堂', '书斋', '公寓', '园区', '花园',
})

_EN_ENTITY_HEADS = frozenset({
    'hall', 'college', 'hostel', 'dorm', 'dormitory', 'building', 'tower',
    'house', 'campus', 'pavilion', 'wing',
})

_GENERIC_EN_MODIFIERS = _STOPWORDS | frozenset({
    'student', 'students', 'undergraduate', 'postgraduate', 'graduate', 'men',
    'mens', 'women', 'womens', 'male', 'female', 'main', 'new', 'old', 'north',
    'south', 'east', 'west', 'central', 'upper', 'lower', 'academic', 'admin',
    'administration', 'science', 'arts', 'engineering', 'medical', 'research',
    'residential', 'university', 'campus', 'public', 'private', 'common',
    'dining', 'lecture', 'assembly', 'city', 'town', 'state', 'national',
    'international', 'different', 'other', 'another', 'each', 'every', 'all',
})


def _material_source(candidate):
    material = candidate.get('material_ref')
    if isinstance(material, Mapping):
        return material.get('source_ref', {})
    source = getattr(material, 'source_ref', None)
    if isinstance(source, Mapping):
        return source
    direct = candidate.get('source_ref')
    return direct if isinstance(direct, Mapping) else {}


def authorized(candidate, host_ctx):
    """Input is a trusted adapter/index row, never a model grant.

    S1 rows without an access field are public by its candidate-only contract.
    Private index rows must carry owner_ref and access_scope explicitly.
    """
    if not isinstance(candidate, Mapping) or not isinstance(host_ctx, Mapping):
        return False
    if not isinstance(host_ctx.get('owner_ref'), str) or not host_ctx['owner_ref'].strip():
        return False
    nested = _material_source(candidate)
    if nested.get('access', 'public') != 'public' and not authorized(nested, host_ctx):
        return False
    access = candidate.get('access', 'public')
    if access == 'private':
        return (candidate.get('owner_ref') == host_ctx['owner_ref']
                and isinstance(candidate.get('access_scope'), str)
                and candidate['access_scope'] in host_ctx.get('allowed_access_scopes', ()))
    return access == 'public'


def _normalize_text(text):
    return unicodedata.normalize('NFKC', str(text or ''))


def extract_cjk_features(text):
    """Extract contiguous CJK runs, particle-split phrases, and character 2/3-grams."""
    norm = _normalize_text(text)
    runs = _CJK_RUN_RE.findall(norm)
    phrases = []
    ngrams = []
    for run in runs:
        if len(run) == 1:
            ngrams.append(run)
            phrases.append(run)
            continue
        sub_runs = [seg for seg in _CJK_PARTICLE_SPLIT_RE.split(run) if seg]
        for seg in sub_runs:
            if len(seg) >= 2:
                phrases.append(seg)
            elif len(seg) == 1 and len(sub_runs) == 1:
                phrases.append(seg)
        # Emit character 2-grams, 3-grams, and 4-grams across each contiguous run
        # (and particle-free sub-runs) for compound-word recall without external dict files.
        for source in ({run} | {s for s in sub_runs if len(s) >= 2}):
            n = len(source)
            if n == 2:
                ngrams.append(source)
            else:
                for width in (2, 3, 4):
                    if n >= width:
                        for idx in range(n - width + 1):
                            ngrams.append(source[idx:idx + width])
    return {'runs': runs, 'phrases': phrases, 'ngrams': ngrams}


def _compact_alnum(token):
    return re.sub(r'[-_.]', '', token)


def _is_model_like(compact):
    if len(compact) < 2 or len(compact) > 24:
        return False
    if _HEX_HASH_RE.match(compact) or _RESOLUTION_TOKEN_RE.match(compact):
        return False
    has_alpha = any('a' <= c <= 'z' for c in compact)
    has_digit = any('0' <= c <= '9' for c in compact)
    return has_alpha and has_digit


def _expand_aliases_map(aliases):
    expanded = {}
    if not isinstance(aliases, Mapping):
        return expanded
    for key, values in aliases.items():
        if not isinstance(key, str) or not key.strip():
            continue
        group = { _normalize_text(key).casefold().strip() }
        if isinstance(values, str):
            values = (values,)
        if isinstance(values, (list, tuple, set, frozenset)):
            for val in values:
                if isinstance(val, str) and val.strip():
                    group.add(_normalize_text(val).casefold().strip())
        for member in group:
            expanded.setdefault(member, set()).update(group)
    return expanded


def _extract_acronyms(raw_text):
    """Derive acronym forms from Title-Case phrases (e.g. Chinese University of Hong Kong -> cuhk)."""
    acronyms = set()
    # Match sequences of 3+ Title-Case words optionally bridged by lowercase connectors.
    pattern = re.compile(
        r'\b([A-Z][a-z]+(?:\s+(?:(?:of|the|and|for|in|at|on|to)\s+)*[A-Z][a-z]+){1,6})\b'
    )
    for match in pattern.finditer(_normalize_text(raw_text)):
        words = re.findall(r'[A-Za-z]+', match.group(1))
        content_words = [w for w in words if w.casefold() not in _STOPWORDS]
        if len(content_words) >= 3:
            acronyms.add(''.join(w[0].casefold() for w in content_words))
    return acronyms


def extract_english_features(text, *, aliases=None):
    """Extract casefolded words, model-number aliases, CamelCase splits, and acronyms."""
    norm = _normalize_text(text)
    # Separate CJK from adjacent ASCII so 'iPhone16评测' splits cleanly at script boundary.
    separated = _CJK_RUN_RE.sub(' ', norm)
    raw_tokens = _ASCII_TOKEN_RE.findall(separated)
    words = []
    expanded = []
    model_tokens = set()

    for raw in raw_tokens:
        lower = raw.casefold()
        compact = _compact_alnum(lower)
        parts = [p for p in re.split(r'[-_.]', lower) if p]
        words.extend(parts)
        expanded.extend(parts)
        if compact and compact != lower:
            expanded.append(compact)
        if _is_model_like(compact):
            model_tokens.add(compact)
            expanded.append(compact)
        # Split CamelCase boundaries (e.g. MacBook -> mac, book; GitHub -> github).
        for raw_part in re.split(r'[-_.]', raw):
            camel_parts = [cp.casefold() for cp in _CAMEL_BOUNDARY_RE.split(raw_part) if cp]
            if len(camel_parts) > 1:
                for cp in camel_parts:
                    if len(cp) >= 2:
                        expanded.append(cp)

    # Join adjacent alpha + digit/alnum pairs for spaced vs concatenated model aliases
    # (e.g. 'WH 1000XM5' <-> 'wh1000xm5', 'RTX 4090' <-> 'rtx4090', 'iPhone 16' <-> 'iphone16').
    clean_parts = [p.casefold() for p in re.findall(r'[A-Za-z0-9]+', separated)]
    for idx in range(len(clean_parts) - 1):
        left, right = clean_parts[idx], clean_parts[idx + 1]
        if left in _NON_PRODUCT_ANCHORS:
            continue
        if ((left.isalpha() or _is_model_like(left)) and any(c.isdigit() for c in right)
                and not (len(right) == 4 and right.isdigit() and 1970 <= int(right) <= 2099
                         and left not in ('rtx', 'gtx', 'rx', 'uhd', 'hd'))):
            joined = left + right
            if _is_model_like(joined):
                expanded.append(joined)
                model_tokens.add(joined)
                if idx + 2 < len(clean_parts) and clean_parts[idx + 2] in ('d', 'ti', 'xt', 'xtx', 'k', 'kf', 'ks', 'fe', 'se'):
                    joined_suffix = joined + clean_parts[idx + 2]
                    expanded.append(joined_suffix)
                    model_tokens.add(joined_suffix)

    acronyms = _extract_acronyms(norm)
    expanded.extend(acronyms)

    alias_map = _expand_aliases_map(aliases)
    if alias_map:
        lower_full = norm.casefold()
        for phrase, equivalents in alias_map.items():
            if phrase in lower_full or phrase in expanded:
                for eq in equivalents:
                    for eq_tok in re.findall(r'[a-z0-9]+', eq):
                        expanded.append(eq_tok)

    return {'words': words, 'expanded': expanded, 'models': model_tokens, 'acronyms': acronyms}


def _terms(text, *, aliases=None):
    """Backward-compatible lexical token list enriched with CJK n-grams & model aliases."""
    eng = extract_english_features(text, aliases=aliases)
    cjk = extract_cjk_features(text)
    if not cjk['runs']:
        return eng['expanded'] if eng['expanded'] else re.findall(r'\w+', _normalize_text(text).casefold())
    tokens = list(eng['expanded'])
    tokens.extend(cjk['phrases'])
    tokens.extend(cjk['ngrams'])
    return tokens


def _bounded_edit_distance(a, b, limit=2):
    """Exact Levenshtein distance capped at limit + 1."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        row_min = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr.append(val)
            if val < row_min:
                row_min = val
        if row_min > limit:
            return limit + 1
        prev = curr
    return prev[-1]


def _is_calendar_year(num_str, anchor=''):
    if len(num_str) == 4 and num_str.isdigit():
        val = int(num_str)
        if 1970 <= val <= 2099 and anchor not in ('rtx', 'gtx', 'rx'):
            return True
    return False


def extract_entity_signatures(text, *, entity_hint=None, aliases=None):
    """Extract structured model codes, product generations/tiers, and named entities."""
    combined_parts = []
    if isinstance(entity_hint, str) and entity_hint.strip():
        combined_parts.append(entity_hint)
    if isinstance(text, str) and text.strip():
        combined_parts.append(text)
    raw = ' | '.join(combined_parts)
    norm = _normalize_text(raw)
    lower = norm.casefold()

    alias_map = _expand_aliases_map(aliases)
    if alias_map:
        extra_phrases = []
        for phrase, equivalents in alias_map.items():
            if phrase in lower:
                extra_phrases.extend(equivalents)
        if extra_phrases:
            norm = norm + ' | ' + ' | '.join(extra_phrases)
            lower = norm.casefold()

    # 1. Alphanumeric model codes (e.g. wh1000xm5, rtx4090d, m3, a17, stm32f407vet6).
    eng = extract_english_features(norm)
    model_codes = set()
    for code in eng['models']:
        m = re.match(r'^([a-z]+)(\d+.*)$', code)
        if not m:
            continue
        prefix, rest = m.group(1), m.group(2)
        if prefix in _NON_PRODUCT_ANCHORS:
            continue
        digits_only = re.match(r'^\d+$', rest)
        if digits_only and _is_calendar_year(rest, prefix):
            continue
        # Single-letter prefixes (e.g. 'm3', 'v1', 'x1') need either >=2 chars or explicit context
        if len(prefix) == 1 and prefix not in ('m', 'v', 'x', 'a', 's', 'z', 'i', 'r', 'q', 'h', 'b'):
            continue
        model_codes.add(code)

    # 2. Product / chip / series version + variant tier tuples: (anchor, version, frozenset(tiers))
    product_specs = {}
    # Tokenize keeping CJK words & ASCII tokens in sequence
    seq_tokens = re.findall(f'[{_CJK_CHAR}]+|[A-Za-z0-9]+(?:\\.[0-9]+)?', lower)
    idx = 0
    while idx < len(seq_tokens):
        tok = seq_tokens[idx]
        # Handle "12th gen" / "4th generation"
        ord_m = re.match(r'^(\d{1,2})(?:st|nd|rd|th)$', tok)
        if ord_m and idx + 1 < len(seq_tokens) and seq_tokens[idx + 1] in ('gen', 'generation'):
            product_specs.setdefault('gen', set()).add((ord_m.group(1), frozenset()))
            idx += 2
            continue

        # Handle "<anchor> [gen/series/mark/v] <number|roman> [<tiers...>]"
        anchor = None
        ver = None
        next_idx = idx + 1

        # Case A: Single token like "iphone16", "m3", "rtx4090", "v1.1"
        inline_m = re.match(r'^([a-z]{1,16})(\d{1,4}(?:\.\d{1,2})?[a-z]{0,3})$', tok)
        if inline_m and inline_m.group(1) not in _NON_PRODUCT_ANCHORS:
            cand_anchor, cand_ver = inline_m.group(1), inline_m.group(2)
            if not _is_calendar_year(cand_ver, cand_anchor) and not _RESOLUTION_TOKEN_RE.match(tok):
                if len(cand_anchor) >= 2 or (idx + 1 < len(seq_tokens) and seq_tokens[idx + 1] in _PRODUCT_TIERS) or cand_anchor in ('v', 'm'):
                    anchor, ver = cand_anchor, cand_ver

        # Case B: Separate tokens "<anchor> <number>" or "<anchor> gen <number>"
        if anchor is None and tok not in _NON_PRODUCT_ANCHORS and not tok.isdigit():
            is_cjk_anchor = bool(_CJK_RUN_RE.fullmatch(tok))
            if is_cjk_anchor:
                # For CJK brand/model anchors (e.g. 小米 14 Ultra, 华为 Mate 60 Pro), take trailing 2-4 chars
                clean_sub = [s for s in _CJK_PARTICLE_SPLIT_RE.split(tok) if s]
                cand_anchor = clean_sub[-1][-4:] if clean_sub else tok[-4:]
            else:
                cand_anchor = tok

            if idx + 1 < len(seq_tokens):
                nxt = seq_tokens[idx + 1]
                if nxt in _VERSION_KEYWORDS and idx + 2 < len(seq_tokens):
                    ver_tok = seq_tokens[idx + 2]
                    ver_norm = _ROMAN_TO_INT.get(ver_tok, ver_tok)
                    if re.match(r'^\d{1,4}(?:\.\d{1,2})?[a-z]{0,2}$', ver_norm) and not _is_calendar_year(ver_norm, nxt):
                        anchor = nxt if cand_anchor in _STOPWORDS else f'{cand_anchor}_{nxt}'
                        ver = ver_norm
                        next_idx = idx + 3
                        # Also register under 'gen' / version keyword for cross-phrasing match
                        product_specs.setdefault(nxt, set()).add((ver_norm, frozenset()))
                else:
                    ver_norm = _ROMAN_TO_INT.get(nxt) if cand_anchor in _VERSION_KEYWORDS else nxt
                    if (ver_norm and re.match(r'^\d{1,4}(?:\.\d{1,2})?[a-z]{0,3}$', ver_norm)
                            and not _is_calendar_year(ver_norm, cand_anchor)
                            and not _RESOLUTION_TOKEN_RE.match(ver_norm)):
                        if is_cjk_anchor or cand_anchor.isalpha():
                            anchor = cand_anchor
                            ver = ver_norm
                            next_idx = idx + 2

        if anchor is not None and ver is not None:
            # Separate trailing tier letters stuck to digits (e.g. '4090d' -> ver='4090', tier='d'; '16pro' -> '16', 'pro')
            ver_split = re.match(r'^(\d+(?:\.\d+)?)([a-z]+)$', ver)
            tiers = set()
            if ver_split:
                base_num, suffix_alpha = ver_split.group(1), ver_split.group(2)
                if suffix_alpha in _PRODUCT_TIERS or suffix_alpha in ('d', 'k', 'kf', 'ks', 'x', 's', 'e', 'u', 'h'):
                    ver = base_num
                    tiers.add(suffix_alpha)
            scan = next_idx
            while scan < len(seq_tokens) and seq_tokens[scan] in _PRODUCT_TIERS:
                tiers.add(seq_tokens[scan])
                scan += 1
            product_specs.setdefault(anchor, set()).add((ver, frozenset(tiers)))

        idx += 1

    # 3. CJK & English proper named entities (e.g. 新亚书院 vs 逸夫书院, 知行楼 vs 学思楼, Chih Hsing Hall vs Xuesi Hall)
    named_entities = {}
    for run in _CJK_RUN_RE.findall(norm):
        for seg in _CJK_PARTICLE_SPLIT_RE.split(run):
            if len(seg) < 3:
                continue
            covered_head_spans = []
            for head in _CJK_HEAD_NOUNS:
                for match in re.finditer(re.escape(head), seg):
                    end_pos = match.start()
                    finish_pos = match.end()
                    if any(hs <= end_pos and finish_pos <= he for hs, he in covered_head_spans):
                        continue
                    covered_head_spans.append((end_pos, finish_pos))
                    if end_pos < 2:
                        continue
                    # Avoid matching single-char '楼' inside '大楼'/'宿舍楼' when '宿舍' was the modifier
                    raw_prefix = seg[max(0, end_pos - 4):end_pos]
                    # Strip leading/adjacent head nouns or generic qualifiers
                    # (e.g. '香港中文大学新亚' -> '新亚', '知行楼' before '宿舍' -> '')
                    for prev_head in _CJK_HEAD_NOUNS + ('学生', '宿生', '本科', '研究'):
                        pos = raw_prefix.rfind(prev_head)
                        if pos != -1:
                            raw_prefix = raw_prefix[pos + len(prev_head):]
                    # Take 2-3 char proper name stem immediately preceding head noun
                    stem = raw_prefix[-2:] if len(raw_prefix) >= 2 else raw_prefix
                    if (len(stem) >= 2
                            and stem not in _GENERIC_CJK_MODIFIERS
                            and raw_prefix not in _GENERIC_CJK_MODIFIERS):
                        if not re.search(r'^[第各本该某全一二三四五六七八九十百零\d]', stem):
                            if head == '大楼':
                                canon_head = 'hall_building'
                            elif head in ('楼', '堂', '斋', '苑'):
                                canon_head = 'hall_building'
                            else:
                                canon_head = head
                            named_entities.setdefault(canon_head, set()).add(stem + ('楼' if head == '大楼' else head))

    # English proper named entities: "<Capitalized Modifier(s)> <Hall|College|Hostel|Building|Tower>"
    en_pattern = re.compile(
        r'\b([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,3})\s+'
        r'(Hall|College|Hostel|Dormitory|Building|Tower|Pavilion)\b'
    )
    for match in en_pattern.finditer(norm):
        mod_words = [w.casefold() for w in match.group(1).split() if w.casefold() not in _GENERIC_EN_MODIFIERS]
        head_word = match.group(2).casefold()
        if mod_words:
            canon_en_head = (
                '书院' if head_word == 'college' else
                'hall_building' if head_word in ('hall', 'building', 'tower', 'pavilion', 'hostel', 'dormitory') else
                head_word
            )
            named_entities.setdefault('en_' + canon_en_head, set()).add(' '.join(mod_words))

    return {
        'model_codes': model_codes,
        'product_specs': product_specs,
        'named_entities': named_entities,
    }


def _model_codes_conflict(q_code, c_code):
    """True when two distinct model codes are sibling generations/variants of the same line."""
    if q_code == c_code:
        return False
    m1 = re.match(r'^([a-z]+)(\d+)([a-z0-9]*)$', q_code)
    m2 = re.match(r'^([a-z]+)(\d+)([a-z0-9]*)$', c_code)
    if not m1 or not m2:
        return False
    p1, d1, s1 = m1.group(1), m1.group(2), m1.group(3)
    p2, d2, s2 = m2.group(1), m2.group(2), m2.group(3)
    if p1 == p2 and len(p1) >= 2:
        # Same family prefix (e.g. rtx4090 vs rtx4080, rtx4090 vs rtx4090d, wh1000xm5 vs wh1000xm4)
        if len(d1) == len(d2) or d1 == d2:
            return True
    # Near-homograph sibling model codes (e.g. wh1000xm5 vs wf1000xm5, stm32f407vet6 vs stm32f407zgt6)
    if len(q_code) >= 5 and len(c_code) >= 5 and (d1 == d2 or p1 == p2):
        dist_limit = 1 if min(len(q_code), len(c_code)) < 7 else 2
        if _bounded_edit_distance(q_code, c_code, limit=dist_limit) <= dist_limit:
            return True
    return False


def assess_entity_alignment(query_sig, candidate_sig, *, primary_sig=None):
    """Compare query entity/model signatures against candidate signatures.

    Returns (match_score in [0, 1], mismatch_score in [0, 1], reasons: list[str]).
    If primary_sig (from entity_hint/title/alt) explicitly conflicts while missing
    the queried entity, mismatch is still flagged even if surrounding caption mentions both.
    """
    matches = 0
    total_constraints = 0
    mismatches = []

    check_sigs = [candidate_sig]
    if primary_sig is not None:
        check_sigs.append(primary_sig)

    # 1. Check product specs (anchor -> {(version, tiers)})
    for anchor, q_variants in query_sig['product_specs'].items():
        total_constraints += 1
        c_variants = candidate_sig['product_specs'].get(anchor, set())
        p_variants = primary_sig['product_specs'].get(anchor, set()) if primary_sig else set()

        exact_in_cand = bool(q_variants & c_variants)
        exact_in_prim = bool(q_variants & p_variants) if primary_sig else exact_in_cand

        if exact_in_cand and (not p_variants or exact_in_prim):
            matches += 1
        else:
            # Check primary conflict first, then overall candidate conflict
            active_variants = p_variants if (p_variants and not exact_in_prim) else c_variants
            if active_variants and not (q_variants & active_variants):
                q_vers = {v for v, _ in q_variants}
                c_vers = {v for v, _ in active_variants}
                if not (q_vers & c_vers):
                    mismatches.append(f'version_mismatch:{anchor}')
                else:
                    mismatches.append(f'variant_tier_mismatch:{anchor}')

    # 2. Check alphanumeric model codes
    q_codes = query_sig['model_codes']
    if q_codes:
        total_constraints += 1
        c_codes = candidate_sig['model_codes']
        p_codes = primary_sig['model_codes'] if primary_sig else set()
        matched_codes = q_codes & c_codes
        prim_matched = (q_codes & p_codes) if primary_sig else matched_codes

        if matched_codes and (not p_codes or prim_matched):
            matches += 1
        else:
            active_codes = p_codes if (p_codes and not prim_matched) else c_codes
            conflict_found = any(
                _model_codes_conflict(qc, cc)
                for qc in q_codes for cc in active_codes
                if cc not in q_codes
            )
            if conflict_found:
                mismatches.append('model_code_mismatch')

    # 3. Check CJK & English proper named entities
    for ent_class, q_names in query_sig['named_entities'].items():
        total_constraints += 1
        c_names = candidate_sig['named_entities'].get(ent_class, set())
        p_names = primary_sig['named_entities'].get(ent_class, set()) if primary_sig else set()

        matched_names = q_names & c_names
        prim_matched = (q_names & p_names) if primary_sig else matched_names

        if matched_names and (not p_names or prim_matched):
            matches += 1
        else:
            active_names = p_names if (p_names and not prim_matched) else c_names
            if active_names and not (q_names & active_names):
                mismatches.append(f'entity_mismatch:{ent_class}')

    match_score = matches / total_constraints if total_constraints > 0 else 0.0
    mismatch_score = 1.0 if mismatches else 0.0
    return match_score, mismatch_score, mismatches


def entity_signatures_conflict(sig_a, sig_b):
    """Return True if two candidates explicitly identify different models/versions/entities."""
    for anchor in set(sig_a['product_specs']) & set(sig_b['product_specs']):
        va = sig_a['product_specs'][anchor]
        vb = sig_b['product_specs'][anchor]
        if va and vb and not (va & vb):
            return True
    if sig_a['model_codes'] and sig_b['model_codes'] and not (sig_a['model_codes'] & sig_b['model_codes']):
        for ca in sig_a['model_codes']:
            for cb in sig_b['model_codes']:
                if _model_codes_conflict(ca, cb):
                    return True
    for ent_class in set(sig_a['named_entities']) & set(sig_b['named_entities']):
        na = sig_a['named_entities'][ent_class]
        nb = sig_b['named_entities'][ent_class]
        if na and nb and not (na & nb):
            return True
    return False


def _contiguous_cjk_coverage(query_cjk, target_text):
    """Measure how much of the query's CJK content appears as contiguous multi-char spans."""
    phrases = query_cjk['phrases']
    if not phrases:
        return 0.0
    norm_target = _normalize_text(target_text)
    total_chars = 0
    matched_chars = 0
    for phrase in phrases:
        plen = len(phrase)
        total_chars += plen
        if plen == 1:
            if phrase in norm_target:
                matched_chars += 1
            continue
        if phrase in norm_target:
            matched_chars += plen
            continue
        # Greedy longest contiguous >=2-char substring cover within phrase
        covered = [False] * plen
        for width in range(min(plen, 6), 1, -1):
            for start in range(plen - width + 1):
                if any(covered[start:start + width]):
                    continue
                if phrase[start:start + width] in norm_target:
                    for k in range(start, start + width):
                        covered[k] = True
        matched_chars += sum(covered)
    return matched_chars / max(total_chars, 1)


def _augment_with_aliases(text, aliases):
    raw = str(text or '')
    alias_map = _expand_aliases_map(aliases)
    if not alias_map or not raw:
        return raw
    lower = _normalize_text(raw).casefold()
    extras = []
    for phrase, equivalents in alias_map.items():
        if phrase in lower:
            for eq in sorted(equivalents):
                if eq != phrase and eq not in lower:
                    extras.append(eq)
    return raw + (' ' + ' '.join(extras) if extras else '')


def score_lexical_fields(query, structure_text, body_text, *, aliases=None):
    """Compute (structure_score, fulltext_score) in [0, 1] with CJK & alias/model awareness."""
    aug_query = _augment_with_aliases(query, aliases)
    aug_struct = _augment_with_aliases(structure_text, aliases)
    aug_body = _augment_with_aliases(body_text, aliases)
    q_cjk = extract_cjk_features(aug_query)
    q_eng = extract_english_features(aug_query, aliases=aliases)
    has_cjk = bool(q_cjk['runs'])
    has_eng = bool(q_eng['words'] or q_eng['models'])

    if not has_cjk and not has_eng:
        return 0.0, 0.0

    # Pure ASCII / non-CJK fast path preserves exact existing term semantics + alias/model expansion
    if not has_cjk:
        q_terms = set(_terms(aug_query, aliases=aliases))
        s_terms = set(_terms(aug_struct, aliases=aliases))
        b_tokens = _terms(aug_body, aliases=aliases)
        struct_score = len(q_terms & s_terms) / max(len(q_terms), 1)
        count = sum(t in q_terms for t in b_tokens)
        full_score = count / (count + 1)
        return struct_score, full_score

    # Mixed CJK + optional English/model scoring
    q_ngrams = set(q_cjk['ngrams'])
    s_cjk = extract_cjk_features(aug_struct)
    b_cjk = extract_cjk_features(aug_body)

    s_ngram_overlap = len(q_ngrams & set(s_cjk['ngrams'])) / max(len(q_ngrams), 1)
    s_contig = _contiguous_cjk_coverage(q_cjk, aug_struct)
    cjk_struct = 0.45 * s_ngram_overlap + 0.55 * s_contig

    b_ngram_hits = sum(ng in q_ngrams for ng in b_cjk['ngrams'])
    b_ngram_sat = b_ngram_hits / (b_ngram_hits + max(len(q_ngrams) * 0.5, 1.0))
    b_contig = _contiguous_cjk_coverage(q_cjk, aug_body)
    cjk_full = 0.45 * b_ngram_sat + 0.55 * b_contig

    if not has_eng:
        return min(1.0, cjk_struct), min(1.0, cjk_full)

    q_eng_set = set(q_eng['expanded'])
    s_eng_set = set(extract_english_features(aug_struct, aliases=aliases)['expanded'])
    b_eng_list = extract_english_features(aug_body, aliases=aliases)['expanded']
    eng_struct = len(q_eng_set & s_eng_set) / max(len(q_eng_set), 1)
    eng_hits = sum(t in q_eng_set for t in b_eng_list)
    eng_full = eng_hits / (eng_hits + 1)

    cjk_weight = sum(len(r) for r in q_cjk['runs'])
    eng_weight = len(q_eng['words']) * 2
    cjk_share = cjk_weight / max(cjk_weight + eng_weight, 1)
    struct_score = cjk_share * cjk_struct + (1.0 - cjk_share) * eng_struct
    full_score = cjk_share * cjk_full + (1.0 - cjk_share) * eng_full
    return min(1.0, struct_score), min(1.0, full_score)


def _date(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.utcoffset() is not None else None
    except (ValueError, AttributeError, TypeError):
        return None


def rank_candidates(query, candidates, *, host_ctx, policy=None,
                    embedding=None, reranker=None):
    """Return [{candidate, score, components, contributions, plugin_gaps}].

    Optional synchronous plugins: (query, authorized_rows) -> scores in [0,1].
    They require host allow_external_ranking for private queries/rows. Missing,
    failed or malformed plugins leave the local score intact. Nothing in this
    module calls an external service or resolves a credential.
    """
    policy = policy or {}
    rows = [dict(row) for row in candidates if authorized(row, host_ctx)]
    aliases = policy.get('aliases')
    query_sig = extract_entity_signatures(str(query or ''), aliases=aliases)
    now = _date(host_ctx.get('as_of')) if isinstance(host_ctx, Mapping) else None
    authority = policy.get('authority_by_domain', {})
    weights = dict(structure=0.3, fulltext=0.4, authority=0.2, freshness=0.1,
                   embedding=0.1, reranker=0.1)
    weights.update(policy.get('weights', {}))
    if any(k not in ('structure', 'fulltext', 'authority', 'freshness', 'embedding', 'reranker')
           or type(v) not in (int, float) or not math.isfinite(v) or v < 0
           for k, v in weights.items()):
        raise ValueError('invalid_ranking_weights')
    components = []
    for row in rows:
        title_text = str(row.get('title') or '')
        headings_val = row.get('headings')
        if isinstance(headings_val, (list, tuple)):
            headings_text = ' '.join(str(h) for h in headings_val if h)
        else:
            headings_text = str(headings_val or '')
        structure_text = (title_text + ' ' + headings_text).strip()
        body_text = str(row.get('text') or row.get('snippet') or '')

        struct_score, full_score = score_lexical_fields(
            query, structure_text, body_text, aliases=aliases
        )

        # Apply model/entity alignment bonus & explicit conflict damping within [0, 1]
        cand_sig = extract_entity_signatures(
            structure_text + ' | ' + body_text,
            entity_hint=row.get('entity_hint'),
            aliases=aliases,
        )
        prim_sig = extract_entity_signatures(
            title_text, entity_hint=row.get('entity_hint'), aliases=aliases
        )
        ent_match, ent_mismatch, _ = assess_entity_alignment(
            query_sig, cand_sig, primary_sig=prim_sig
        )
        if ent_mismatch > 0:
            struct_score *= 0.12
            full_score *= 0.12
        elif ent_match > 0:
            struct_score = min(1.0, struct_score + 0.15 * ent_match)

        domain = urlsplit(row.get('url', '')).hostname
        auth = authority.get(domain, 0)
        if type(auth) not in (int, float) or not math.isfinite(auth) or not 0 <= auth <= 1:
            raise ValueError('invalid_source_authority')
        # Never use retrieved_at as the age of a publication/effective rule.
        date = _date(row.get('published_at'))
        age = (now - date).total_seconds() / 86400 if now and date else None
        fresh = 1 / (1 + age / 365) if age is not None and age >= 0 else 0
        components.append(dict(structure=struct_score, fulltext=full_score,
                               authority=auth, freshness=fresh,
                               embedding=0., reranker=0.))
    gaps = []
    private = (host_ctx.get('query_access') == 'private'
               or host_ctx.get('scope', {}).get('access') == 'private'
               or any(r.get('access') == 'private'
                      or _material_source(r).get('access') == 'private' for r in rows))
    for name, plugin in (('embedding', embedding), ('reranker', reranker)):
        if plugin is None or not rows:
            continue
        if private and host_ctx.get('allow_external_ranking') is not True:
            gaps.append(name + '_not_authorized')
            continue
        try:
            scores = plugin(query, [dict(row) for row in rows])
            if (not isinstance(scores, (list, tuple)) or len(scores) != len(rows)
                    or any(type(s) not in (int, float) or not math.isfinite(s) or not 0 <= s <= 1 for s in scores)):
                raise ValueError('invalid_plugin_scores')
            for comp, score in zip(components, scores):
                comp[name] = score
        except Exception:
            gaps.append(name + '_unavailable')
    ranked = []
    for row, comp in zip(rows, components):
        contributions = {name: value * weights[name] for name, value in comp.items()}
        ranked.append(dict(candidate=row, score=sum(contributions.values()), components=comp,
                           contributions=contributions, plugin_gaps=list(gaps)))
    return sorted(ranked, key=lambda row: -row['score'])
