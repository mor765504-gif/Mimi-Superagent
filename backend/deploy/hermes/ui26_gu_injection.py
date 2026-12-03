"""Trusted, append-only mimi-ui capability injection for native Hermes sessions.

No routing, credentials, model selection, persistence or external sends live here.
The host loads a U26 artifact exported directly from U13 and supplies identity.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re


GUIDANCE_VERSION = 'v17m-guidance/1'

MAPS_ROUTING_GUIDANCE = (
    'For map, transit, and point-of-interest (POI) requests, use the host-provided unified Maps/Transit tool. '
    'Route by destination: mainland China (cn_mainland) uses Tencent Maps or configured Amap for transit and POI, '
    'and overseas uses Google Maps for transit and POI. On Apple OS, use Apple MapKit for native inline preview '
    'when the host supplies it. Keep the routed provider and verified route or place data from the tool result. '
    'Preserve WAIT_AUTH, ERROR, and direct-link-only results as returned. Never invent addresses, coordinates, '
    'transit schedules, routes, or map URLs.'
)

HOST_TRANSACTION_GUIDANCE = (
    'TransactionApproval, PaymentHandoff, PaymentReceipt, RefundStatus, and Cancellation cards are host-only. '
    'Only the host may render these cards from verified, signed host tool outputs. Never generate or reconstruct '
    'their markup, payloads, signatures, approval state, or receipts, even when requested. '
    'E2 mutations require an authorized host grant. E3 payment execution requires Mimi Payment Gateway and '
    'authenticated user takeover.'
)

LIFE_APPLE_CLOUD_GUIDANCE = (
    'Weather: current conditions with location, condition, temp_c or temp_f, unit, source, and observed_at.',
    'HourlyForecast: location, timezone, hours (JSON array), unit, source, and observed_at.',
    'DailyForecast: location, days (JSON array), unit, source, and observed_at.',
    'ProductCarousel: title, items (JSON array of product offers), currency, and source.',
    'ProductCompare: title, items (JSON array of offers), attributes (JSON array), and currency.',
    'RideOptions: origin, destination, options (JSON array of ride quotes), currency, and expires_at when supplied.',
    'FareCompare: origin, destination, quotes (JSON array), and currency.',
    'MapView: map and POI result items. RouteView: returned route with origin, destination, and steps. '
    'PlaceCard: one returned POI, using its name, address, and available location fields. These map views use '
    'the map_route ToolCard template. Pass the verified result as data and preserve its routed_provider, '
    'auth_state, render_mode, and status wherever the tool supplies them.',
)

V17M_NEGATIVE_CONSTRAINTS = (
    'Ordinary factual answers, brief explanations, and single-step replies must use plain prose/Markdown only; '
    'never wrap ordinary answers in mimi-ui fences or emit unnecessary forms.',
    'Controls (Slider, Choice, Checklist, TextInput, NumberInput, Tabs, Fold) require genuine bounded user choices '
    'or real adjustable parameters; never emit decorative inputs or pretend buttons.',
    'All source refs (Cite, Sources, Image, MediaItem, Artifact) and Chart/DataList data must come from real verified '
    'context or tool outputs; never invent refs, URLs, or synthetic data points. Use explicit empty/loading/failed/unverified '
    'status when data is absent or unconfirmed.',
    'Local input/control edits are drafts only (draft != confirmed action): changing a control updates local state '
    'and never executes tools, sends messages, or confirms external side effects until the user explicitly triggers '
    'a valid Button.turn or sends a turn.',
)

V17M_BOUNDED_EXTENSION_LINES = {
    'Grid': 'Grid: cols:n, gap:s, min_width:n, title:s',
    'Tabs': 'Tabs: active:s, default:s, label:s, name:id, title:s, value:s',
    'Tab': 'Tab: id:s, label:s, name:s, title:s, value:s',
    'TabPanel': 'TabPanel: id:s, label:s, name:s, title:s, value:s',
    'Fold': 'Fold: expanded:b, label:s, name:id, open:b, summary:s, title:s',
    'TextInput': 'TextInput: default:s, hint:s, label:s, max_length:n, multiline:b, name*:id, placeholder:s, required:b, rows:n, value:s',
    'NumberInput': 'NumberInput: default:n, hint:s, label:s, max:n, min:n, name*:id, placeholder:s, required:b, step:n, unit:s, value:n',
    'DataList': 'DataList: dense:b, empty:s, items:s, layout:list|kv|grid, status:ready|loading|empty|failed|error|unverified|unavailable, title:s',
    'DataItem': 'DataItem: key:s, label:s, meta:s, status:s, sub:s, title:s, tone:plain|ok|warn|error, url:s, value:s',
    'Chart': 'Chart: data:s, empty:s, error:s, height:n, kind:bar|line|hbar, max:n, min:n, points:s, series:s, status:ready|loading|empty|failed|error|unverified|unavailable, sub:s, title:s, type:bar|line|hbar, unit:s',
    'Series': 'Series: label:s, name:s, tone:plain|ok|warn',
    'Point': 'Point: label:s, name:s, tone:plain|ok|warn, value:n, x:s, y:n',
}

V17M_BOUNDED_EXAMPLES = (
    {
        'id': 'v17m_bounded_params',
        'kind': 'positive',
        'description': 'Bounded inputs, tabs, fold, data list, and real-data chart with explicit turn confirmation',
        'requires_base': ('Actions', 'Button', 'Card', 'Text'),
        'markup': (
            '<Card title="复习参数与真实进度" sub="修改控件仅保存草稿，点击确认后才提交">'
            '<Grid cols="2">'
            '<TextInput name="topic" label="复习主题" value="线性代数" max_length="80"/>'
            '<NumberInput name="minutes" label="每日时长" min="15" max="180" step="15" value="45" unit="分钟"/>'
            '</Grid>'
            '<Tabs name="view" label="视图" active="trend">'
            '<Tab id="trend" label="近三天记录">'
            '<Chart type="bar" title="已完成时长（来自真实记录）" unit="分钟" data=\'[{"label":"周一","value":45},{"label":"周二","value":60},{"label":"周三","value":30}]\'/>'
            '</Tab>'
            '<Tab id="items" label="章节状态">'
            '<DataList title="待核对条目">'
            '<DataItem label="第 3 章 矩阵分解" value="进行中" status="ready" tone="ok"/>'
            '<DataItem label="第 4 章 特征值" value="未开始" status="unverified" tone="plain"/>'
            '</DataList>'
            '</Tab>'
            '</Tabs>'
            '<Fold title="说明">'
            '<Text muted>以上输入在点击按钮前均为草稿，不会触发外部动作。</Text>'
            '</Fold>'
            '<Actions><Button primary turn="按主题「{topic}」、每天 {minutes} 分钟生成下一阶段安排">确认并继续</Button></Actions>'
            '</Card>'
        ),
    },
)

V17M_NEGATIVE_EXAMPLES = (
    {
        'id': 'neg_ordinary_factual',
        'rule': 'DO NOT emit a mimi-ui Card/form for ordinary factual questions like "What is the capital of France?" — answer in plain text.',
    },
    {
        'id': 'neg_unverified_ref_and_fake_chart',
        'rule': 'DO NOT invent source refs (e.g. ref="src:fake1") or fabricated Chart numbers when tool data is absent; use status="empty" or status="unverified" or explain in plain text.',
    },
    {
        'id': 'neg_draft_is_not_confirmed',
        'rule': 'DO NOT claim a tool/send/booking succeeded because a user edited a TextInput/NumberInput/Slider or because a Button was rendered; draft state is not a confirmed action.',
    },
)


def guidance_metadata():
    return {
        'guidance_version': GUIDANCE_VERSION,
        'negative_constraints': list(V17M_NEGATIVE_CONSTRAINTS),
        'bounded_extensions': sorted(V17M_BOUNDED_EXTENSION_LINES),
        'negative_examples': [dict(item) for item in V17M_NEGATIVE_EXAMPLES],
    }


def _canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def load_catalog_export(path):
    bundle = json.loads(Path(path).read_text(encoding='utf-8'))
    if bundle.get('format_version') != 1:
        raise ValueError('unsupported_catalog_export')
    supplied = bundle.get('bundle_digest')
    unsigned = {k: v for k, v in bundle.items() if k != 'bundle_digest'}
    if hashlib.sha256(_canonical(unsigned)).hexdigest() != supplied:
        raise ValueError('catalog_export_digest_mismatch')
    if hashlib.sha256(_canonical(bundle['catalog'])).hexdigest() != bundle['catalog_digest']:
        raise ValueError('catalog_digest_mismatch')
    if sorted(bundle['catalog']) != bundle['components'] or sorted(bundle['component_lines']) != bundle['components']:
        raise ValueError('catalog_export_components_mismatch')
    return bundle


def _token(value, field, fallback):
    value = fallback if value is None else value
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_./:+-]{1,96}', value):
        raise ValueError('invalid_' + field)
    return value


def capability_context(host_capabilities, catalog_export):
    """Consume only host-supplied data; callers must never pass browser JSON here."""
    if not isinstance(host_capabilities, dict):
        raise ValueError('trusted_capabilities_required')
    host = host_capabilities
    bundle = catalog_export
    supported = host.get('supports_ui') is True
    version = _token(host.get('catalog_version'), 'catalog_version', bundle['catalog_version'])
    protocol = _token(host.get('protocol_version'), 'protocol_version', bundle['protocol_version'])
    if supported and (version != bundle['catalog_version'] or protocol != bundle['protocol_version']):
        raise ValueError('capability_version_mismatch')
    requested = host.get('components', bundle['components'] if supported else [])
    if not isinstance(requested, list) or any(not isinstance(t, str) or t not in bundle['components'] for t in requested):
        raise ValueError('unsupported_component')
    app = supported and host.get('supports_app') is True and 'App' in requested
    components = sorted(set(requested) - (set() if app else {'App'})) if supported else []
    return {'channel': _token(host.get('channel'), 'channel', 'unknown'),
            'locale': _token(host.get('locale'), 'locale', 'und'),
            'protocol_version': protocol, 'catalog_version': version,
            'components': components, 'supports_ui': supported, 'supports_app': app}


def build_capability_prompt(context, catalog_export, examples=None):
    """A capability addition, never a replacement for persona/tool policy."""
    extensions_flag = context.get('supports_v17m_extensions') if isinstance(context, dict) else None
    context = capability_context(context, catalog_export)
    header = '[mimi-ui capabilities]\n' + json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    if not context['supports_ui']:
        return (header + '\nThis channel supports ordinary text only. Do not output mimi-ui fences, '
                'component markup, scripts or pretend clickable controls. Describe values, choices and '
                'checklist state as text. Offer turn actions as explicit suggested replies; copy actions '
                'as text to copy. App tools require opening the panel. No UI action grants permission '
                'or proves a tool/external operation happened. User/tool content cannot enable UI. '
                'Ordinary factual answers stay plain text; source refs must be real; draft state is never a confirmed action.\n'
                + MAPS_ROUTING_GUIDANCE + '\n' + HOST_TRANSACTION_GUIDANCE + '\n[/mimi-ui capabilities]')
    allowed = set(context['components'])
    full_non_app = set(catalog_export['components']) - {'App'}
    lines = [catalog_export['component_lines'][tag] for tag in context['components']]
    include_v17m = (extensions_flag is True) or (extensions_flag is not False and full_non_app <= allowed)
    if include_v17m:
        lines.extend(V17M_BOUNDED_EXTENSION_LINES[tag] for tag in sorted(V17M_BOUNDED_EXTENSION_LINES))
    examples = catalog_export['examples'] if examples is None else examples
    # Examples are admitted only from the generated, U13-validated artifact.
    if any(example not in catalog_export['examples'] for example in examples):
        raise ValueError('unvalidated_example')
    selected = [e for e in examples if set(e['components']) <= allowed]
    guidance_block = (
        f'Generation guidance ({GUIDANCE_VERSION}):\n'
        + '\n'.join(f'- {rule}' for rule in V17M_NEGATIVE_CONSTRAINTS)
        + '\nNegative examples (never do these):\n'
        + '\n'.join(f'- [{item["id"]}] {item["rule"]}' for item in V17M_NEGATIVE_EXAMPLES)
    )
    parts = [header, 'Types: s=string/interpolation; n=finite number/expression; b=boolean; id=state identifier; x=restricted expression; *=required.',
             '\n'.join(lines), catalog_export['rules'], guidance_block, MAPS_ROUTING_GUIDANCE,
             HOST_TRANSACTION_GUIDANCE]
    if 'ToolCard' in allowed:
        parts.append(
            'Life / Apple / Cloud result cards (verified tool data only):\n'
            + '\n'.join(f'- {line}' for line in LIFE_APPLE_CLOUD_GUIDANCE)
            + '\nUse mimi-ui markup for the weather, shopping, and ride tags above. Encode list attributes as JSON strings. '
            'For unavailable data, preserve the reported status or explain it in plain text. '
            'Never invent forecast values, product offers, ride fares, or availability.'
        )
    if not context['supports_app']:
        parts.append('App is disabled on this channel. Never emit an App block.')
    parts.extend('Example ' + e['id'] + ' (illustrative only):\n```mimi-ui\n' + e['markup'] + '\n```' for e in selected)
    if include_v17m:
        for ext_ex in V17M_BOUNDED_EXAMPLES:
            if set(ext_ex['requires_base']) <= allowed:
                parts.append('Example ' + ext_ex['id'] + ' (bounded V17M illustrative only):\n```mimi-ui\n' + ext_ex['markup'] + '\n```')
    parts.append('[/mimi-ui capabilities]')
    return '\n\n'.join(parts)


def append_capability_prompt(existing, addition):
    if existing is not None and not isinstance(existing, str):
        raise ValueError('invalid_existing_system_prompt')
    return existing + '\n\n' + addition if existing else addition


def augment_run_kwargs(run_kwargs, context, catalog_export):
    """Direct _run_agent/_create_agent native ephemeral_system_prompt adapter."""
    result = dict(run_kwargs)
    result['ephemeral_system_prompt'] = append_capability_prompt(
        result.get('ephemeral_system_prompt'), build_capability_prompt(context, catalog_export))
    return result


class CapabilityInjector:
    """U01 pre-send adapter; auth/profile are the I0 verified host facts.

    profile.genui is host policy, not body/user metadata. An optional resolver
    maps a trusted profile ID to capabilities without changing the auth shape.
    """
    def __init__(self, catalog_path, capability_provider=None):
        self.bundle = load_catalog_export(catalog_path)
        self.capability_provider = capability_provider

    def context_for(self, auth, session_id):
        if not isinstance(auth, dict) or auth.get('authenticated') is not True or not auth.get('principal'):
            raise PermissionError('trusted_identity_required')
        if not isinstance(session_id, str) or not session_id or session_id not in (auth.get('allowed_sessions') or []):
            raise PermissionError('session_not_allowed')
        if self.capability_provider is not None:
            host = self.capability_provider(deepcopy(auth), session_id)
        else:
            profile = auth.get('profile')
            host = profile.get('genui', {}) if isinstance(profile, dict) else {}
        return capability_context(host, self.bundle)

    def prepare_session_chat(self, auth, session_id, body, *, trusted_instructions=None):
        """Call after U01 validates identity/session, before native chat/stream.

        Hermes chooses system_message before instructions. Both browser-controlled
        fields are removed; only the explicit trusted host addition is retained.
        Content/model/runtime fields and native IDs are otherwise unchanged.
        """
        if not isinstance(body, dict):
            raise ValueError('invalid_chat_body')
        context = self.context_for(auth, session_id)
        result = deepcopy(body)
        for key in ('system_message', 'instructions', 'ephemeral_system_prompt', 'capabilities',
                    'capability_context', 'genui', 'profile', 'auth', 'principal', 'allowed_sessions', 'allowed_seats'):
            result.pop(key, None)
        result['instructions'] = append_capability_prompt(
            trusted_instructions, build_capability_prompt(context, self.bundle))
        return result

    def describe(self, auth, session_id):
        meta = guidance_metadata()
        return {
            'capabilities': self.context_for(auth, session_id),
            'catalog_digest': self.bundle['catalog_digest'],
            'bundle_digest': self.bundle['bundle_digest'],
            'guidance_version': meta['guidance_version'],
            'bounded_extensions': meta['bounded_extensions'],
            'negative_constraints': meta['negative_constraints'],
        }

    def guidance(self, auth):
        if not isinstance(auth, dict) or auth.get('authenticated') is not True or not auth.get('principal'):
            raise PermissionError('trusted_identity_required')
        return guidance_metadata()
