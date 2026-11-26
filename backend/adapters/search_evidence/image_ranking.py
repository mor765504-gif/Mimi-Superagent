"""Explainable image ranking, RRF fusion, deduplication, and visual diversity.

Host authorization is enforced before normalization, clustering, or scoring.
Exact byte_sha256 deduplication is strictly separated from decoded 64-bit phash
near-duplicate clustering; ALL occurrence provenance is preserved across merged
candidates; distinct angles and different product versions/entities never merge.
"""
from collections.abc import Mapping
from copy import deepcopy
import hashlib
import math
import re
from urllib.parse import urlsplit

from .evidence import canonical_url, normalized_text
from .occurrence import append_unique
from .ranking import (
    _terms,
    assess_entity_alignment,
    authorized,
    entity_signatures_conflict,
    extract_entity_signatures,
    score_lexical_fields,
)

_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_PHASH_HEX_RE = re.compile(r'^(?:0x)?([0-9a-fA-F]{16})$')

_KNOWN_CATEGORIES = frozenset({
    'exterior', 'interior', 'common_area', 'product', 'diagram', 'screenshot', 'other',
})

# Mutually exclusive viewpoint axes so different angles/views never collapse in pHash clusters.
_ANGLE_GROUPS = {
    'orientation': {
        'front': ('front', 'frontal', 'facade', '正面', '前视', '前脸', '正立面'),
        'back': ('back', 'rear', 'verso', '背面', '后视', '机背', '尾部', '背板'),
        'side': ('side', 'profile', 'lateral', '侧面', '侧视', '侧边'),
        'top': ('top', 'overhead', 'aerial', 'birdseye', "bird's-eye", '俯视', '顶部', '航拍', '鸟瞰'),
        'bottom': ('bottom', 'underside', '底部', '仰视', '底面'),
    },
    'space': {
        'exterior': ('exterior', 'outdoor', 'outside', 'facade', '外观', '外景', '室外', '大楼外景'),
        'interior': ('interior', 'indoor', 'inside', 'bedroom', 'dorm room', '室内', '内景', '内部', '房间', '寝室', '内饰'),
        'common_area': ('common area', 'lobby', 'lounge', 'corridor', 'pantry', 'kitchen', '公共空间', '交谊厅', '大堂', '走廊', '茶水间', '自习室', '活动室'),
    },
    'state': {
        'folded': ('folded', 'closed', 'collapsed', '折叠', '合上', '收纳'),
        'unfolded': ('unfolded', 'open', 'opened', '展开', '打开'),
    },
    'lighting': {
        'day': ('daytime', 'daylight', '日景', '白昼', '白天'),
        'night': ('night', 'nighttime', '夜景', '夜间'),
    },
    'detail': {
        'closeup': ('closeup', 'close-up', 'macro', 'ports', 'connector', 'hinge', '特写', '细节', '接口', '局部', '镜头模组'),
        'diagram': ('diagram', 'schematic', 'blueprint', 'floorplan', 'floor plan', 'teardown', '架构图', '示意图', '平面图', '户型图', '拆解', '结构图'),
    },
}

_NUMBERED_VIEW_RE = re.compile(
    r'(?:\b(?:angle|view|shot|fig|figure|photo)\s*#?\s*(\d{1,2})\b|图\s*(\d{1,2})|角度\s*(\d{1,2}))',
    re.IGNORECASE,
)

_CATEGORY_CUES = (
    ('diagram', ('diagram', 'schematic', 'blueprint', 'floorplan', 'floor plan', 'architecture', 'chart', '架构图', '流程图', '示意图', '平面图', '户型图', '结构图')),
    ('screenshot', ('screenshot', 'screen shot', 'ui capture', '截图', '界面截图', '屏幕截图')),
    ('common_area', ('common area', 'lobby', 'lounge', 'pantry', 'shared kitchen', 'study room', '公共空间', '交谊厅', '公共厨房', '茶水间', '自习室', '活动室', '大堂')),
    ('interior', ('interior', 'indoor', 'bedroom', 'twin room', 'single room', 'dorm room', 'inside', '室内', '内景', '房间', '寝室', '双人间', '单人间', '三人间', '宿生房间', '内部环境')),
    ('exterior', ('exterior', 'facade', 'outdoor', 'building view', 'campus view', '外观', '外景', '大楼外观', '正立面', '建筑外景')),
)

_DECORATIVE_CUES = (
    'logo', 'favicon', 'avatar', 'icon', 'badge', 'sprite', 'banner-ad', 'tracking-pixel',
    'site-logo', 'brand-mark', '头像', '图标', '台标',
)


def _clean_sha256(value):
    if not isinstance(value, str):
        return None
    lowered = value.strip().lower()
    return lowered if _SHA256_RE.match(lowered) else None


def _clean_phash(value):
    if not isinstance(value, str):
        return None
    m = _PHASH_HEX_RE.match(value.strip())
    return m.group(1).lower() if m else None


def phash_distance(hash_a, hash_b):
    """Exact 64-bit Hamming distance between two validated 16-hex pHashes."""
    return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()


def _positive_int(value):
    return value if type(value) is int and value > 0 else None


def _extract_angles(text, visual_category=None):
    """Return structured viewpoint tags across orthogonal angle/space/state axes."""
    lower = str(text or '').casefold()
    axes = {}
    if visual_category in ('exterior', 'interior', 'common_area'):
        axes.setdefault('space', set()).add(visual_category)
    elif visual_category == 'diagram':
        axes.setdefault('detail', set()).add('diagram')

    for axis, mapping in _ANGLE_GROUPS.items():
        for tag, cues in mapping.items():
            for cue in cues:
                if cue.isascii():
                    if re.search(r'\b' + re.escape(cue) + r'\b', lower):
                        axes.setdefault(axis, set()).add(tag)
                        break
                elif cue in lower:
                    axes.setdefault(axis, set()).add(tag)
                    break

    nums = set()
    for match in _NUMBERED_VIEW_RE.finditer(lower):
        num = match.group(1) or match.group(2) or match.group(3)
        if num:
            nums.add(num)
    if nums:
        axes['numbered_view'] = nums
    return axes


def _angles_conflict(cand_a, cand_b):
    """True when two candidates represent distinct angles, spaces, or visual categories."""
    cat_a = cand_a.get('visual_category')
    cat_b = cand_b.get('visual_category')
    if (cat_a and cat_b and cat_a != 'other' and cat_b != 'other' and cat_a != cat_b):
        return True
    # Check primary labels (title + alt) first so shared gallery captions never mask distinct views.
    prim_a, prim_b = cand_a['_prim_angles'], cand_b['_prim_angles']
    for axis in set(prim_a) & set(prim_b):
        va, vb = prim_a[axis], prim_b[axis]
        if va and vb and va != vb:
            return True
    axes_a = cand_a['_angles']
    axes_b = cand_b['_angles']
    for axis in set(axes_a) & set(axes_b):
        va, vb = axes_a[axis], axes_b[axis]
        if va and vb and not (va & vb):
            return True
    # Also separate explicit special detail/diagram/interior shots from generic shots
    for axis in ('detail', 'state'):
        va, vb = axes_a.get(axis, set()), axes_b.get(axis, set())
        if bool(va) != bool(vb):
            return True
    return False


def _infer_visual_category(explicit_cat, meta_text):
    if isinstance(explicit_cat, str) and explicit_cat.strip():
        cleaned = explicit_cat.strip().lower()
        if cleaned in _KNOWN_CATEGORIES:
            return cleaned
        return explicit_cat.strip()
    lower = str(meta_text or '').casefold()
    for category, cues in _CATEGORY_CUES:
        for cue in cues:
            if cue.isascii():
                if re.search(r'\b' + re.escape(cue) + r'\b', lower):
                    return category
            elif cue in lower:
                return category
    return None


def _build_occurrences(row, canon_source_url, default_query):
    """Preserve all observed occurrence provenance without inventing unobserved fields."""
    occurrences = []
    seen = set()

    raw_occs = row.get('occurrences')
    if isinstance(raw_occs, (list, tuple)):
        for item in raw_occs:
            if not isinstance(item, Mapping):
                continue
            occ_source = item.get('source_url') or canon_source_url
            if isinstance(occ_source, str) and occ_source.strip():
                try:
                    occ_source = canonical_url(occ_source)
                except ValueError:
                    occ_source = canon_source_url
            else:
                occ_source = canon_source_url
            rank_val = _positive_int(item.get('provider_rank', item.get('rank')))
            occ = {
                'provider': str(item.get('provider') or row.get('provider') or 'unknown'),
                'engine': item.get('engine') if isinstance(item.get('engine'), str) and item.get('engine').strip() else None,
                'query': str(item.get('query') if item.get('query') is not None else row.get('query') or default_query),
                'source_url': occ_source,
                'provider_rank': rank_val if rank_val is not None else (_positive_int(row.get('provider_rank')) or 1),
                'retrieved_at': str(item.get('retrieved_at') or row.get('retrieved_at') or ''),
            }
            append_unique(occurrences, seen, occ)

    # Synthesize top-level sighting only when explicit occurrences were not already populated.
    if not occurrences:
        top_rank = _positive_int(row.get('provider_rank', row.get('rank')))
        top_occ = {
            'provider': str(row.get('provider') or 'unknown'),
            'engine': row.get('engine') if isinstance(row.get('engine'), str) and row.get('engine').strip() else None,
            'query': str(row.get('query') if row.get('query') is not None else default_query),
            'source_url': canon_source_url,
            'provider_rank': top_rank if top_rank is not None else 1,
            'retrieved_at': str(row.get('retrieved_at') or ''),
        }
        append_unique(occurrences, seen, top_occ)

    return occurrences


def _metadata_richness(cand):
    """Score metadata completeness so exact/cluster merges prefer primary rich records."""
    score = 0.0
    score += min(len(cand.get('caption') or ''), 200) * 0.02
    score += min(len(cand.get('title') or ''), 120) * 0.015
    score += min(len(cand.get('alt') or ''), 100) * 0.01
    if cand.get('entity_hint'):
        score += 1.5
    if cand.get('visual_category') and cand.get('visual_category') != 'other':
        score += 1.0
    if cand.get('license'):
        score += 0.5
    w, h = cand.get('width'), cand.get('height')
    if w and h:
        score += min(math.log10(max(w * h, 1)), 7.0) * 0.5
    best_rank = min((o['provider_rank'] for o in cand['occurrences'] if _positive_int(o.get('provider_rank'))), default=50)
    score += 1.0 / (10 + best_rank)
    return score


def _merge_exact_pair(primary, secondary):
    """Merge two exact duplicates (same canonical image_url or identical byte_sha256)."""
    if _metadata_richness(secondary) > _metadata_richness(primary):
        primary, secondary = deepcopy(secondary), primary
    else:
        primary = deepcopy(primary)

    seen = set()
    merged_occs = []
    for occ in primary['occurrences'] + secondary['occurrences']:
        append_unique(merged_occs, seen, occ)
    primary['occurrences'] = merged_occs

    for text_field in ('title', 'caption', 'alt'):
        if not primary.get(text_field) and secondary.get(text_field):
            primary[text_field] = secondary[text_field]
        elif (secondary.get(text_field)
              and len(secondary[text_field]) > len(primary.get(text_field) or '') * 1.5
              and len(primary.get(text_field) or '') < 16):
            primary[text_field] = secondary[text_field]

    for opt_field in ('thumbnail_url', 'entity_hint', 'visual_category', 'license', 'byte_sha256', 'phash'):
        if primary.get(opt_field) is None and secondary.get(opt_field) is not None:
            primary[opt_field] = secondary[opt_field]

    if (primary.get('width') is None or primary.get('height') is None) and secondary.get('width') and secondary.get('height'):
        primary['width'] = secondary['width']
        primary['height'] = secondary['height']

    # Best (lowest) upstream rank across merged sightings
    ranks = [o['provider_rank'] for o in merged_occs if _positive_int(o.get('provider_rank'))]
    if ranks:
        primary['provider_rank'] = min(ranks)

    primary['visual_verified'] = bool(primary.get('visual_verified') or secondary.get('visual_verified'))
    return primary


def _compute_rrf(occurrences, *, rrf_k=60, engine_weights=None):
    """Explainable RRF inspired by metasearch-rust over distinct (provider, engine) streams.

    Syndicated reposts within the same (provider, engine) stream take only the
    best observed rank so syndication never multiplies evidence as independent votes.
    """
    engine_weights = engine_weights or {}
    best_by_stream = {}
    queries_by_stream = {}
    for occ in occurrences:
        rank = _positive_int(occ.get('provider_rank'))
        if rank is None:
            continue
        provider = str(occ.get('provider') or 'unknown')
        engine = str(occ.get('engine') or '')
        stream_key = f'{provider}:{engine}' if engine else provider
        if stream_key not in best_by_stream or rank < best_by_stream[stream_key]:
            best_by_stream[stream_key] = rank
        q_str = str(occ.get('query') or '').strip()
        if q_str:
            queries_by_stream.setdefault(stream_key, set()).add(q_str)

    if not best_by_stream:
        return 0.0, 0.0, {}

    raw_rrf = 0.0
    stream_scores = {}
    for stream_key, rank in best_by_stream.items():
        base_engine = stream_key.split(':', 1)[-1]
        weight = engine_weights.get(stream_key, engine_weights.get(base_engine, 1.0))
        if type(weight) not in (int, float) or not math.isfinite(weight) or weight < 0:
            weight = 1.0
        contrib = weight / (rrf_k + rank)
        raw_rrf += contrib
        stream_scores[stream_key] = round(contrib, 6)

    # Smooth monotonic normalization in [0, 1): 1 stream @ rank 1 -> 0.5, 2 streams @ rank 2 -> ~0.663
    pivot = 1.0 / (rrf_k + 1.0)
    norm_rrf = raw_rrf / (raw_rrf + pivot) if raw_rrf > 0 else 0.0
    return norm_rrf, raw_rrf, stream_scores


def _compute_quality(cand):
    """Bounded usability/resolution score that never overrides wrong entity or penalizes unknown size."""
    meta = ' '.join(str(cand.get(k) or '') for k in ('image_url', 'title', 'alt', 'caption')).casefold()
    is_decorative = any(cue in meta for cue in _DECORATIVE_CUES)

    w, h = cand.get('width'), cand.get('height')
    if w is None or h is None:
        return 0.15 if is_decorative else 0.5, is_decorative

    area = w * h
    aspect = max(w / h, h / w)
    if w < 64 or h < 64 or area < 4096 or aspect > 6.0:
        return 0.0, True
    if is_decorative and area < 90000:
        return 0.1, True

    # Smooth saturation: 300x200 (~60k) -> ~0.55, 800x600 (480k) -> ~0.82, 1600x1200 (1.92M) -> ~0.95
    # Ultra-high 8K gets at most 1.0 (only +0.05 over 1600x1200) so resolution never dominates relevance.
    log_area = math.log10(max(area, 4096))
    norm = (log_area - math.log10(4096)) / (math.log10(2400000) - math.log10(4096))
    res_score = max(0.0, min(1.0, norm))
    if aspect > 3.2:
        res_score *= 0.7
    return res_score, False


def _syndication_signature(cand):
    """Identify syndicated copies sharing identical image filename + caption/title text."""
    path = urlsplit(cand['image_url']).path.rsplit('/', 1)[-1].casefold()
    text_norm = normalized_text((cand.get('title') or '') + ' ' + (cand.get('caption') or '')).casefold()
    if len(text_norm) >= 12 and path and path not in ('image.jpg', 'photo.jpg', 'index.jpg', '/'):
        raw = f'{path}\n{text_norm}'
        return 'syn:' + hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]
    if len(text_norm) >= 28:
        return 'txt:' + hashlib.sha256(text_norm.encode('utf-8')).hexdigest()[:12]
    return None


def rank_images(query, candidates, *, host_ctx, policy=None) -> list[dict]:
    """Rank, deduplicate, cluster, and diversify authorized image candidates.

    Enforces `authorized(candidate, host_ctx)` before any URL normalization,
    clustering, or scoring. Strips only tracking query parameters (`utm_*`,
    `fbclid`, `gclid`, `msclkid`, `dclid`), strictly separates `byte_sha256`
    exact deduplication from decoded `phash` near-duplicate clustering, retains
    ALL `occurrences` provenance, preserves multi-angle and multi-version
    distinctions, and ensures resolution never overrides entity/model mismatches.
    """
    if not isinstance(host_ctx, Mapping) or not isinstance(host_ctx.get('owner_ref'), str) or not host_ctx['owner_ref'].strip():
        return []
    if candidates is None:
        return []

    policy = dict(policy) if isinstance(policy, Mapping) else {}
    keep_params = tuple(policy.get('keep_params', ()))
    aliases = policy.get('aliases')
    rrf_k = policy.get('rrf_k', 60)
    if type(rrf_k) not in (int, float) or not math.isfinite(rrf_k) or rrf_k <= 0:
        raise ValueError('invalid_rrf_k')
    phash_max_distance = policy.get('phash_max_distance', 6)
    if type(phash_max_distance) is not int or not 0 <= phash_max_distance <= 16:
        raise ValueError('invalid_phash_threshold')

    weights = dict(
        rrf=0.25,
        lexical=0.32,
        entity_match=0.22,
        quality=0.06,
        diversity=0.15,
        authority=0.10,
        mismatch_penalty=0.80,
        decorative_penalty=0.35,
        cluster_secondary_penalty=0.30,
    )
    allowed_weight_keys = frozenset(weights)
    custom_weights = policy.get('weights', {})
    if not isinstance(custom_weights, Mapping) or any(
        k not in allowed_weight_keys or type(v) not in (int, float) or not math.isfinite(v) or v < 0
        for k, v in custom_weights.items()
    ):
        raise ValueError('invalid_image_ranking_weights')
    weights.update(custom_weights)

    authority_by_domain = policy.get('authority_by_domain', {})
    if not isinstance(authority_by_domain, Mapping):
        raise ValueError('invalid_source_authority')
    for dom_val in authority_by_domain.values():
        if type(dom_val) not in (int, float) or not math.isfinite(dom_val) or not 0 <= dom_val <= 1:
            raise ValueError('invalid_source_authority')

    query_text = query.get('query', '') if isinstance(query, Mapping) else str(query or '')
    allow_visual = host_ctx.get('allow_visual_verification') is True
    vision_verifier = policy.get('vision_verifier') or host_ctx.get('vision_verifier')
    private_scope = (
        host_ctx.get('query_access') == 'private'
        or (isinstance(host_ctx.get('scope'), Mapping) and host_ctx['scope'].get('access') == 'private')
    )

    # Step 1: Enforce host authorization BEFORE touching URLs, hashes, or text.
    normalized_rows = []
    for raw_row in candidates:
        if not authorized(raw_row, host_ctx):
            continue
        raw_img_url = raw_row.get('image_url')
        if not isinstance(raw_img_url, str) or not raw_img_url.strip():
            continue
        try:
            canon_img_url = canonical_url(raw_img_url, keep_params=keep_params)
        except ValueError:
            continue

        raw_src_url = raw_row.get('source_url') if raw_row.get('source_url') is not None else raw_row.get('url')
        if isinstance(raw_src_url, str) and raw_src_url.strip():
            try:
                canon_src_url = canonical_url(raw_src_url, keep_params=keep_params)
            except ValueError:
                continue
        else:
            canon_src_url = canon_img_url

        raw_thumb = raw_row.get('thumbnail_url')
        canon_thumb = None
        if isinstance(raw_thumb, str) and raw_thumb.strip():
            try:
                canon_thumb = canonical_url(raw_thumb, keep_params=keep_params)
            except ValueError:
                canon_thumb = None

        title = str(raw_row.get('title') or '').strip()
        caption = str(raw_row.get('caption') or '').strip()
        alt = str(raw_row.get('alt') or '').strip()
        entity_hint = raw_row.get('entity_hint').strip() if isinstance(raw_row.get('entity_hint'), str) and raw_row.get('entity_hint').strip() else None
        meta_joined = ' | '.join(p for p in (entity_hint, title, caption, alt) if p)
        visual_category = _infer_visual_category(raw_row.get('visual_category'), meta_joined)

        license_val = raw_row.get('license').strip() if isinstance(raw_row.get('license'), str) and raw_row.get('license').strip() else None
        byte_sha = _clean_sha256(raw_row.get('byte_sha256'))
        phash_val = _clean_phash(raw_row.get('phash'))

        # Honest visual_verified: NEVER True unless explicitly verified under host grant.
        verified = bool(allow_visual and raw_row.get('visual_verified') is True)
        if (not verified and allow_visual and callable(vision_verifier)
                and (not private_scope or host_ctx.get('allow_external_ranking') is True)
                and (raw_row.get('access', 'public') != 'private' or host_ctx.get('allow_external_ranking') is True)):
            try:
                verified = vision_verifier(query_text, dict(raw_row)) is True
            except Exception:
                verified = False

        occs = _build_occurrences(raw_row, canon_src_url, query_text)
        best_rank = _positive_int(raw_row.get('provider_rank', raw_row.get('rank')))
        if best_rank is None:
            best_rank = min((o['provider_rank'] for o in occs if _positive_int(o.get('provider_rank'))), default=1)

        cand = {
            'kind': 'image',
            'image_url': canon_img_url,
            'source_url': canon_src_url,
            'thumbnail_url': canon_thumb,
            'title': title,
            'caption': caption,
            'alt': alt,
            'entity_hint': entity_hint,
            'visual_category': visual_category,
            'width': _positive_int(raw_row.get('width')),
            'height': _positive_int(raw_row.get('height')),
            'license': license_val,
            'provider': str(raw_row.get('provider') or occs[0]['provider']),
            'engine': raw_row.get('engine') if isinstance(raw_row.get('engine'), str) and raw_row.get('engine').strip() else occs[0]['engine'],
            'provider_rank': best_rank,
            'query': str(raw_row.get('query') if raw_row.get('query') is not None else query_text),
            'retrieved_at': str(raw_row.get('retrieved_at') or occs[0]['retrieved_at']),
            'occurrences': occs,
            'byte_sha256': byte_sha,
            'phash': phash_val,
            'visual_verified': verified,
            'cluster_id': None,
            'is_representative': True,
        }
        # Preserve explicit access metadata if private row was authorized
        for acl_key in ('access', 'owner_ref', 'access_scope'):
            if acl_key in raw_row:
                cand[acl_key] = raw_row[acl_key]
        normalized_rows.append(cand)

    if not normalized_rows:
        return []

    # Step 2A: Exact canonical image_url deduplication (unless conflicting byte_sha256 observed).
    url_deduped = []
    by_url = {}
    for cand in normalized_rows:
        u = cand['image_url']
        matched_idx = None
        for idx in by_url.get(u, ()):
            existing = url_deduped[idx]
            sha_a, sha_b = existing['byte_sha256'], cand['byte_sha256']
            if sha_a and sha_b and sha_a != sha_b:
                continue
            matched_idx = idx
            break
        if matched_idx is None:
            by_url.setdefault(u, []).append(len(url_deduped))
            cand['_dedup_kind'] = 'unique'
            url_deduped.append(cand)
        else:
            merged = _merge_exact_pair(url_deduped[matched_idx], cand)
            merged['_dedup_kind'] = 'exact_bytes' if (url_deduped[matched_idx]['byte_sha256'] and cand['byte_sha256']) else 'exact_url'
            url_deduped[matched_idx] = merged

    # Step 2B: Exact byte_sha256 deduplication across distinct URLs (strictly separate from phash!).
    exact_deduped = []
    by_sha256 = {}
    for cand in url_deduped:
        sha = cand['byte_sha256']
        if sha is None:
            exact_deduped.append(cand)
            continue
        if sha not in by_sha256:
            by_sha256[sha] = len(exact_deduped)
            exact_deduped.append(cand)
        else:
            target_idx = by_sha256[sha]
            merged = _merge_exact_pair(exact_deduped[target_idx], cand)
            merged['_dedup_kind'] = 'exact_bytes'
            exact_deduped[target_idx] = merged

    # Step 3: Intrinsic RRF, Lexical, Entity/Model Alignment & Quality Scoring (pre-cluster).
    query_sig = extract_entity_signatures(query_text, aliases=aliases)
    engine_weights = policy.get('engine_weights')

    for cand in exact_deduped:
        primary_label = ' | '.join(p for p in (cand['entity_hint'], cand['title'], cand['alt']) if p)
        context_text = ' | '.join(p for p in (cand['caption'], cand['alt']) if p)
        full_meta = ' | '.join(p for p in (cand['entity_hint'], cand['title'], cand['caption'], cand['alt']) if p)

        cand['_sig'] = extract_entity_signatures(full_meta, entity_hint=cand['entity_hint'], aliases=aliases)
        cand['_prim_sig'] = extract_entity_signatures(
            ' | '.join(p for p in (cand['entity_hint'], cand['title'], cand['alt']) if p),
            entity_hint=cand['entity_hint'],
            aliases=aliases,
        )
        cand['_angles'] = _extract_angles(full_meta, cand['visual_category'])
        cand['_prim_angles'] = _extract_angles(
            ' | '.join(p for p in (cand['title'], cand['alt']) if p),
            cand['visual_category'],
        )
        cand['_syn_group'] = _syndication_signature(cand)

        rrf_norm, rrf_raw, rrf_streams = _compute_rrf(
            cand['occurrences'], rrf_k=rrf_k, engine_weights=engine_weights
        )
        struct_lex, body_lex = score_lexical_fields(
            query_text, primary_label, context_text or primary_label, aliases=aliases
        )
        lexical_score = 0.6 * struct_lex + 0.4 * body_lex

        ent_match, ent_mismatch, mismatch_reasons = assess_entity_alignment(
            query_sig, cand['_sig'], primary_sig=cand['_prim_sig']
        )
        quality_score, is_decorative = _compute_quality(cand)
        # Resolution NEVER overrides wrong entity: zero out quality boost on entity mismatch.
        effective_quality = 0.0 if ent_mismatch > 0 else quality_score

        src_domain = (urlsplit(cand['source_url']).hostname or '').lower()
        auth_score = authority_by_domain.get(src_domain, 0.0)

        cand['_rrf_norm'] = rrf_norm
        cand['_rrf_raw'] = rrf_raw
        cand['_rrf_streams'] = rrf_streams
        cand['_lexical'] = lexical_score
        cand['_ent_match'] = ent_match
        cand['_ent_mismatch'] = ent_mismatch
        cand['_mismatch_reasons'] = mismatch_reasons
        cand['_quality'] = effective_quality
        cand['_raw_quality'] = quality_score
        cand['_decorative'] = 1.0 if is_decorative else 0.0
        cand['_authority'] = auth_score
        cand['_intrinsic'] = (
            weights['rrf'] * rrf_norm
            + weights['lexical'] * lexical_score
            + weights['entity_match'] * ent_match
            + weights['quality'] * effective_quality
            + weights['authority'] * auth_score
            - weights['mismatch_penalty'] * ent_mismatch
            - weights['decorative_penalty'] * cand['_decorative']
        )

    # Step 4: Decoded pHash Near-Duplicate Clustering (strictly separate from byte_sha256!).
    # Never merges distinct angles/categories or conflicting product versions/entities.
    clusters = []  # list of lists of candidate indices
    for idx, cand in enumerate(exact_deduped):
        ph = cand['phash']
        if ph is None:
            continue
        best_cluster = None
        best_dist = phash_max_distance + 1
        for clu in clusters:
            # Must be compatible (no entity/version conflict, no angle/category conflict) with ALL members
            compatible = True
            min_member_dist = phash_max_distance + 1
            for member_idx in clu:
                member = exact_deduped[member_idx]
                if entity_signatures_conflict(cand['_sig'], member['_sig']):
                    compatible = False
                    break
                if _angles_conflict(cand, member):
                    compatible = False
                    break
                dist = phash_distance(ph, member['phash'])
                if dist < min_member_dist:
                    min_member_dist = dist
            if compatible and min_member_dist <= phash_max_distance and min_member_dist < best_dist:
                best_dist = min_member_dist
                best_cluster = clu
        if best_cluster is None:
            clusters.append([idx])
        else:
            best_cluster.append(idx)

    for clu in clusters:
        # Pick representative: highest intrinsic relevance + metadata richness
        rep_idx = max(
            clu,
            key=lambda i: (
                exact_deduped[i]['_ent_mismatch'] == 0,
                exact_deduped[i]['_intrinsic'],
                _metadata_richness(exact_deduped[i]),
            ),
        )
        rep = exact_deduped[rep_idx]
        cluster_seed = f"{rep['phash']}:{','.join(sorted(exact_deduped[i]['phash'] for i in clu))}"
        cluster_id = 'phash:' + hashlib.sha256(cluster_seed.encode('utf-8')).hexdigest()[:12]

        if len(clu) == 1:
            rep['cluster_id'] = cluster_id
            rep['is_representative'] = True
            continue

        # Aggregate ALL occurrence provenance onto the cluster representative while keeping
        # secondary near-duplicate members distinct with their own image_url/byte_sha256/occurrences.
        seen_cluster_occs = set()
        combined_occs = []
        for occ in rep['occurrences']:
            append_unique(combined_occs, seen_cluster_occs, occ)
        for member_idx in clu:
            member = exact_deduped[member_idx]
            member['cluster_id'] = cluster_id
            if member_idx == rep_idx:
                member['is_representative'] = True
                if member['_dedup_kind'] == 'unique':
                    member['_dedup_kind'] = 'phash_representative'
            else:
                member['is_representative'] = False
                member['_dedup_kind'] = 'phash_near_duplicate'
                for occ in member['occurrences']:
                    append_unique(combined_occs, seen_cluster_occs, occ)
        rep['occurrences'] = combined_occs
        # Recompute RRF on representative across distinct engines (same-engine syndications still deduplicated!)
        rrf_norm, rrf_raw, rrf_streams = _compute_rrf(
            rep['occurrences'], rrf_k=rrf_k, engine_weights=engine_weights
        )
        rep['_rrf_norm'] = rrf_norm
        rep['_rrf_raw'] = rrf_raw
        rep['_rrf_streams'] = rrf_streams
        rep['_intrinsic'] = (
            weights['rrf'] * rrf_norm
            + weights['lexical'] * rep['_lexical']
            + weights['entity_match'] * rep['_ent_match']
            + weights['quality'] * rep['_quality']
            + weights['authority'] * rep['_authority']
            - weights['mismatch_penalty'] * rep['_ent_mismatch']
            - weights['decorative_penalty'] * rep['_decorative']
        )

    # Step 5: Submodular Greedy Diversity Reranking (visual category + multi-entity + angle + original content).
    # Zero hard domain caps: primary producers with distinct categories/angles/entities keep full novelty!
    for cand in exact_deduped:
        cand['_info_tokens'] = frozenset(_terms(
            ' '.join(p for p in (cand['title'], cand['caption'], cand['alt']) if p),
            aliases=aliases,
        ))
        matched_q_entities = set()
        for ent_class, q_names in query_sig['named_entities'].items():
            matched_q_entities.update(
                f'{ent_class}:{n}' for n in (q_names & cand['_sig']['named_entities'].get(ent_class, set()))
            )
        for anchor, q_vars in query_sig['product_specs'].items():
            matched_q_entities.update(
                f'{anchor}:{v}:{",".join(sorted(t))}'
                for v, t in (q_vars & cand['_sig']['product_specs'].get(anchor, set()))
            )
        for qc in (query_sig['model_codes'] & cand['_sig']['model_codes']):
            matched_q_entities.add(f'code:{qc}')
        cand['_matched_entities'] = frozenset(matched_q_entities)
        flat_angles = set()
        for axis, vals in cand['_angles'].items():
            for v in vals:
                flat_angles.add(f'{axis}:{v}')
        cand['_flat_angles'] = frozenset(flat_angles)

    covered_categories = set()
    covered_entities = set()
    covered_angles = set()
    covered_clusters = set()
    covered_syndications = set()
    covered_tokens = set()

    def _marginal_diversity(cand):
        # Wrong-entity candidates and non-representative near-duplicates never get diversity lift.
        if cand['_ent_mismatch'] > 0 or not cand['is_representative']:
            return 0.0
        if cand['cluster_id'] and cand['cluster_id'] in covered_clusters:
            return 0.0
        if cand['_syn_group'] and cand['_syn_group'] in covered_syndications:
            # Syndicated copy of already-selected content is NOT independent evidence.
            return 0.05

        cat = cand['visual_category']
        cat_novel = 1.0 if (cat is None or cat not in covered_categories) else 0.2

        ents = cand['_matched_entities']
        if ents:
            ent_novel = 1.0 if bool(ents - covered_entities) else 0.35
        else:
            ent_novel = 0.7 if not covered_entities else 0.45

        angs = cand['_flat_angles']
        ang_novel = 1.0 if (not angs or bool(angs - covered_angles)) else 0.25

        toks = cand['_info_tokens']
        if toks:
            tok_novel = len(toks - covered_tokens) / len(toks)
        else:
            tok_novel = 0.5 if not covered_tokens else 0.2

        return min(1.0, 0.35 * cat_novel + 0.30 * ent_novel + 0.20 * ang_novel + 0.15 * tok_novel)

    remaining = list(range(len(exact_deduped)))
    ordered = []
    while remaining:
        best_pos = 0
        best_idx = remaining[0]
        best_score = -math.inf
        best_div = 0.0
        for pos, idx in enumerate(remaining):
            cand = exact_deduped[idx]
            div = _marginal_diversity(cand)
            sec_pen = 0.0 if cand['is_representative'] else 1.0
            total = (
                cand['_intrinsic']
                + weights['diversity'] * div
                - weights['cluster_secondary_penalty'] * sec_pen
            )
            if total > best_score:
                best_score = total
                best_idx = idx
                best_pos = pos
                best_div = div

        remaining.pop(best_pos)
        chosen = exact_deduped[best_idx]
        chosen['_diversity'] = best_div
        chosen['_secondary_pen'] = 0.0 if chosen['is_representative'] else 1.0
        ordered.append(chosen)

        if chosen['_ent_mismatch'] == 0 and chosen['is_representative']:
            if chosen['visual_category']:
                covered_categories.add(chosen['visual_category'])
            covered_entities.update(chosen['_matched_entities'])
            covered_angles.update(chosen['_flat_angles'])
            if chosen['cluster_id']:
                covered_clusters.add(chosen['cluster_id'])
            if chosen['_syn_group']:
                covered_syndications.add(chosen['_syn_group'])
            covered_tokens.update(chosen['_info_tokens'])

    representatives_only = policy.get('representatives_only') is True
    results = []
    for cand in ordered:
        if representatives_only and not cand['is_representative']:
            continue
        components = {
            'rrf': cand['_rrf_norm'],
            'lexical': cand['_lexical'],
            'entity_match': cand['_ent_match'],
            'quality': cand['_quality'],
            'diversity': cand['_diversity'],
            'authority': cand['_authority'],
            'mismatch_penalty': cand['_ent_mismatch'],
            'decorative_penalty': cand['_decorative'],
            'cluster_secondary_penalty': cand['_secondary_pen'],
        }
        contributions = {
            'rrf': components['rrf'] * weights['rrf'],
            'lexical': components['lexical'] * weights['lexical'],
            'entity_match': components['entity_match'] * weights['entity_match'],
            'quality': components['quality'] * weights['quality'],
            'diversity': components['diversity'] * weights['diversity'],
            'authority': components['authority'] * weights['authority'],
            'mismatch_penalty': -components['mismatch_penalty'] * weights['mismatch_penalty'],
            'decorative_penalty': -components['decorative_penalty'] * weights['decorative_penalty'],
            'cluster_secondary_penalty': -components['cluster_secondary_penalty'] * weights['cluster_secondary_penalty'],
        }
        total_score = sum(contributions.values())

        out = {k: v for k, v in cand.items() if not k.startswith('_')}
        out['score'] = total_score
        out['components'] = components
        out['contributions'] = contributions
        out['explanation'] = {
            'rrf_raw': round(cand['_rrf_raw'], 6),
            'rrf_streams': dict(cand['_rrf_streams']),
            'dedup_kind': cand['_dedup_kind'],
            'syndication_group': cand['_syn_group'],
            'mismatch_reasons': list(cand['_mismatch_reasons']),
            'observed_quality': cand['_raw_quality'],
        }
        results.append(out)

    # Guarantee deterministic monotonic sort order if any numerical tie occurs.
    results.sort(key=lambda item: -item['score'])
    return results
