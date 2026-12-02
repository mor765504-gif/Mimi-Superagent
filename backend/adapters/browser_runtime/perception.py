"""Structured AT-SPI2 / WPE Accessibility perception & secret-redaction helpers."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import re
import time
from typing import Any, Mapping, Sequence

from .takeover import REDACTED_VALUE as LEGACY_REDACTED_VALUE, redact_sensitive_value

REDACTED_VALUE = '***REDACTED***'

SENSITIVE_AX_ROLES = frozenset({
    'password text', 'password', 'secret', 'ats pi role password text',
    'atspi role password text', 'ax secure text field', 'secure text field',
    'axsecuretextfield', 'axsecure text field',
})

_SENSITIVE_METADATA = re.compile(
    r'password|passwd|passcode|credential|api ?key|card ?number|'
    r'\b(?:pwd|pin|otp|totp|mfa|verification code|one time code|'
    r'cvv|cvc|csc|cc (?:number|csc|exp)|secret|token)\b'
)
_FIELD_METADATA = (
    'type', 'input type', 'input purpose', 'autocomplete', 'name', 'label',
    'id', 'placeholder', 'aria label',
)
_VALUE_FIELDS = frozenset({
    'value', 'text', 'text content', 'inner text', 'inner html', 'default value',
    'current value', 'selected text', 'aria value now', 'aria value text',
    'aria valuenow', 'aria valuetext', 'valuetext', 'valuenow',
})
_LABEL_FIELDS = frozenset({'name', 'label', 'description', 'title', 'placeholder'})
_PROTECTED_STATES = frozenset({'protected', 'password', 'atspi state protected'})
_STRUCTURE_FIELDS = frozenset({
    'ref', 'index', 'role', 'bounds', 'extents', 'frame', 'enabled', 'visible',
    'focused', 'states', 'element_token', 'is_password', 'sensitive', 'redacted',
})


def _normalize_metadata(value: Any) -> str:
    words = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(value or ''))
    return re.sub(r'[^a-z0-9]+', ' ', words.lower()).strip()


def _sequence(value: Any) -> Sequence[Any]:
    return value if isinstance(value, Sequence) and not isinstance(value, (str, bytes)) else ()


def _states(node: Mapping[str, Any]) -> Sequence[Any]:
    states = node.get('states')
    return (states,) if isinstance(states, str) else _sequence(states)


def is_sensitive_ax_node(node: Mapping[str, Any]) -> bool:
    """Identify protected fields in both AT-SPI and DOM observations."""
    if _normalize_metadata(node.get('role')) in SENSITIVE_AX_ROLES:
        return True
    metadata = {_normalize_metadata(key): value for key, value in node.items()}
    if any(metadata.get(flag) is True for flag in ('sensitive', 'is password', 'protected')):
        return True
    if any(_normalize_metadata(state) in _PROTECTED_STATES for state in _states(node)):
        return True
    attributes = node.get('attributes')
    attribute_hints = (
        {_normalize_metadata(key): value for key, value in attributes.items()}
        if isinstance(attributes, Mapping) else {}
    )
    return any(
        _SENSITIVE_METADATA.search(_normalize_metadata(hints.get(key)))
        for hints in (metadata, attribute_hints) for key in _FIELD_METADATA
    )


def _typed_values(node: Mapping[str, Any]) -> set[str]:
    attributes = node.get('attributes')
    sources = (node, attributes) if isinstance(attributes, Mapping) else (node,)
    return {
        str(value) for source in sources for key, value in source.items()
        if _normalize_metadata(key) in _VALUE_FIELDS
        and isinstance(value, (str, int, float))
        and value not in ('', REDACTED_VALUE, LEGACY_REDACTED_VALUE)
    }


def _redact_tree(
    nodes: Sequence[Mapping[str, Any]],
    *,
    url: str = '',
    title: str = '',
) -> tuple[list[dict[str, Any]], str, str]:
    private_values: set[str] = set()

    def collect(branch: Sequence[Any], inherited: bool = False) -> None:
        for node in branch:
            if isinstance(node, Mapping):
                sensitive = inherited or is_sensitive_ax_node(node)
                if sensitive:
                    private_values.update(_typed_values(node))
                collect(_sequence(node.get('children')), sensitive)

    collect(nodes)
    # Match longer values first when one private value is a prefix of another.
    pattern = None
    if private_values:
        pattern = re.compile('|'.join(re.escape(value) for value in sorted(private_values, key=len, reverse=True)))

    def scrub(value: Any) -> Any:
        if isinstance(value, str):
            if value in (REDACTED_VALUE, LEGACY_REDACTED_VALUE):
                return value
            if pattern is not None:
                value = pattern.sub(REDACTED_VALUE, value)
            return redact_sensitive_value(value)
        if isinstance(value, Mapping):
            return {key: scrub(item) for key, item in value.items()}
        if isinstance(value, (int, float)) and str(value) in private_values:
            return REDACTED_VALUE
        if isinstance(value, tuple):
            return tuple(scrub(item) for item in value)
        if _sequence(value):
            return [scrub(item) for item in value]
        return value

    def visit(branch: Sequence[Any], inherited: bool = False) -> list[dict[str, Any]]:
        result = []
        for node in branch:
            if not isinstance(node, Mapping):
                continue
            sensitive = inherited or is_sensitive_ax_node(node)
            has_typed_value = sensitive and bool(_typed_values(node))
            item = {}
            for key, value in node.items():
                if key == 'children':
                    item[key] = visit(_sequence(value), sensitive)
                elif key in _STRUCTURE_FIELDS:
                    item[key] = scrub(value) if key == 'ref' else value
                elif sensitive and key == 'attributes' and isinstance(value, Mapping):
                    item[key] = {scrub(attr): REDACTED_VALUE for attr in value}
                elif sensitive and value not in (None, '') and (
                    inherited or key not in _LABEL_FIELDS or not has_typed_value
                ):
                    item[key] = REDACTED_VALUE
                else:
                    item[key] = scrub(value)
            if sensitive:
                item['sensitive'] = True
                if not item.get('value') and has_typed_value:
                    item['value'] = REDACTED_VALUE
            item['redacted'] = bool(node.get('redacted')) or sensitive or any(
                item.get(key) != node.get(key) for key in ('value', 'text', *_LABEL_FIELDS)
            )
            result.append(item)
        return result

    return visit(nodes), scrub(url), scrub(title)


def redact_sensitive_element(node: Mapping[str, Any]) -> dict[str, Any]:
    """Redact a single AT-SPI or DOM element and its descendants."""
    return redact_ax_tree([node])[0]


def redact_ax_tree(nodes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Redact field payloads and known value echoes while preserving tree order and bounds."""
    return _redact_tree(nodes)[0]


@dataclass(frozen=True)
class PerceptionElement:
    """Normalized interactive/readable element from AT-SPI2 + WPE accessibility tree."""

    ref: str
    index: int
    role: str
    label: str
    bounds: tuple[int, int, int, int]
    value: str | None = None
    sensitive: bool = False
    redacted: bool = False
    enabled: bool = True
    focused: bool = False
    visible: bool = True
    states: tuple[str, ...] = ()
    element_token: str = ''

    def to_dict(self) -> dict[str, Any]:
        return {
            'ref': self.ref,
            'index': self.index,
            'role': self.role,
            'label': self.label,
            'bounds': list(self.bounds),
            'value': self.value,
            'sensitive': self.sensitive,
            'redacted': self.redacted,
            'enabled': self.enabled,
            'focused': self.focused,
            'visible': self.visible,
            'states': list(self.states),
            'element_token': self.element_token,
        }


@dataclass(frozen=True)
class PerceptionSnapshot:
    """Versioned observation snapshot fusing AT-SPI/AX tree and frame metadata."""

    session_id: str
    environment_id: str | None
    url: str
    title: str
    scene_generation: int
    window_generation: int
    elements: tuple[PerceptionElement, ...]
    frame_sha256: str | None = None
    frame_width: int = 0
    frame_height: int = 0
    atspi_available: bool = False
    engine_family: str = 'wpe-webkit'
    captured_at: float = field(default_factory=time.time)
    observation_source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            'session_id': self.session_id,
            'environment_id': self.environment_id,
            'url': self.url,
            'title': self.title,
            'scene_generation': self.scene_generation,
            'window_generation': self.window_generation,
            'elements': [el.to_dict() for el in self.elements],
            'element_count': len(self.elements),
            'frame_sha256': self.frame_sha256,
            'frame_width': self.frame_width,
            'frame_height': self.frame_height,
            'atspi_available': self.atspi_available,
            'observation_source': self.observation_source,
            'engine_family': self.engine_family,
            'captured_at': self.captured_at,
        }


def _normalize_bounds(raw_bounds: Any) -> tuple[int, int, int, int]:
    if isinstance(raw_bounds, Mapping):
        return (
            int(raw_bounds.get('x', 0)),
            int(raw_bounds.get('y', 0)),
            int(raw_bounds.get('w', raw_bounds.get('width', 0))),
            int(raw_bounds.get('h', raw_bounds.get('height', 0))),
        )
    if isinstance(raw_bounds, (list, tuple)) and len(raw_bounds) == 4:
        return (int(raw_bounds[0]), int(raw_bounds[1]), int(raw_bounds[2]), int(raw_bounds[3]))
    return (0, 0, 0, 0)


def normalize_atspi_tree(
    raw_nodes: Sequence[Mapping[str, Any]],
    *,
    session_id: str,
    environment_id: str | None,
    url: str = 'about:blank',
    title: str = '',
    scene_generation: int = 1,
    window_generation: int = 1,
    frame_bytes: bytes | None = None,
    frame_width: int = 0,
    frame_height: int = 0,
    atspi_available: bool = True,
    observation_source: str | None = None,
    engine_family: str = 'wpe-webkit',
) -> PerceptionSnapshot:
    """Flatten & redact raw AT-SPI2 / WPE accessibility nodes into a PerceptionSnapshot."""
    flat: list[PerceptionElement] = []

    def _visit(nodes: Sequence[dict[str, Any]]) -> None:
        for clean in nodes:
            idx = len(flat) + 1
            ref = str(clean.get('ref') or f'e{idx}')
            if REDACTED_VALUE in ref:
                ref = f'e{idx}'
            role = str(clean.get('role') or 'unknown').strip()
            label = str(clean.get('label') or clean.get('name') or '').strip()
            bounds = _normalize_bounds(clean.get('bounds') or clean.get('extents') or clean.get('frame'))
            raw_val = clean.get('value') if clean.get('value') is not None else clean.get('text')
            val = str(raw_val) if raw_val is not None else None
            states = tuple(str(s) for s in _states(clean) if str(s))
            state_set = {s.lower() for s in states}
            sensitive = bool(clean.get('sensitive'))
            redacted = bool(clean.get('redacted'))
            token_src = f'{session_id}:{scene_generation}:{idx}:{role}:{label}:{bounds}'
            token = hashlib.sha256(token_src.encode('utf-8')).hexdigest()[:16]
            flat.append(PerceptionElement(
                ref=ref,
                index=idx,
                role=role,
                label=label[:160],
                bounds=bounds,
                value=val,
                sensitive=sensitive,
                redacted=redacted,
                enabled=bool(clean.get('enabled', 'disabled' not in state_set)),
                focused=bool(clean.get('focused', 'focused' in state_set)),
                visible=bool(clean.get('visible', 'hidden' not in state_set)),
                states=states,
                element_token=token,
            ))
            _visit(clean.get('children', ()))

    nodes, url, title = _redact_tree(raw_nodes, url=url, title=title)
    _visit(nodes)
    frame_sha = hashlib.sha256(frame_bytes).hexdigest() if frame_bytes else None
    return PerceptionSnapshot(
        session_id=session_id,
        environment_id=environment_id,
        url=url,
        title=title,
        scene_generation=scene_generation,
        window_generation=window_generation,
        elements=tuple(flat),
        frame_sha256=frame_sha,
        frame_width=frame_width,
        frame_height=frame_height,
        atspi_available=atspi_available,
        observation_source=observation_source,
        engine_family=engine_family,
    )


def diff_perception_snapshots(
    before: PerceptionSnapshot | None,
    after: PerceptionSnapshot,
) -> dict[str, Any]:
    """Compute structural/frame delta between two perception snapshots."""
    if before is None:
        return {
            'changed': True,
            'url_changed': True,
            'frame_changed': bool(after.frame_sha256),
            'scene_generation_delta': after.scene_generation,
            'element_count_delta': len(after.elements),
        }
    before_sig = [(e.ref, e.role, e.label, e.value) for e in before.elements]
    after_sig = [(e.ref, e.role, e.label, e.value) for e in after.elements]
    url_changed = before.url != after.url
    frame_changed = before.frame_sha256 != after.frame_sha256
    tree_changed = before_sig != after_sig
    return {
        'changed': url_changed or frame_changed or tree_changed,
        'url_changed': url_changed,
        'frame_changed': frame_changed,
        'tree_changed': tree_changed,
        'scene_generation_delta': after.scene_generation - before.scene_generation,
        'element_count_delta': len(after.elements) - len(before.elements),
    }
