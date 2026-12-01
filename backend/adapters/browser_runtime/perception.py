"""Structured AT-SPI2 / WPE Accessibility perception & secret-redaction helpers."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import time
from typing import Any, Mapping, Sequence

from .takeover import REDACTED_VALUE, redact_sensitive_value

SENSITIVE_AX_ROLES = frozenset({
    'password text',
    'password',
    'password-text',
    'secret',
})

_SENSITIVE_ATTR_TOKENS = frozenset({
    'password',
    'passwd',
    'pwd',
    'pin',
    'otp',
    'totp',
    'passcode',
    'cvv',
    'cvc',
    'card_number',
    'cardnumber',
    'secret',
    'token',
    'api_key',
    'apikey',
    'credential',
})


def is_sensitive_ax_node(node: Mapping[str, Any]) -> bool:
    """Return True when an AT-SPI/WPE node represents a password or secret input."""
    role = str(node.get('role') or '').strip().lower()
    if role in SENSITIVE_AX_ROLES:
        return True
    input_type = str(node.get('input_type') or node.get('type') or '').strip().lower()
    if input_type == 'password':
        return True
    if node.get('sensitive') is True or node.get('is_password') is True:
        return True
    states = {str(s).strip().lower() for s in (node.get('states') or ())}
    if 'protected' in states or 'password' in states:
        return True
    attrs = node.get('attributes')
    if isinstance(attrs, Mapping):
        if str(attrs.get('type') or '').strip().lower() == 'password':
            return True
        if str(attrs.get('input-purpose') or '').strip().lower() == 'password':
            return True
    haystack = ' '.join([
        str(node.get('name') or ''),
        str(node.get('label') or ''),
        str(node.get('id') or ''),
        str(node.get('placeholder') or ''),
    ]).lower()
    return any(tok in haystack for tok in _SENSITIVE_ATTR_TOKENS)


def redact_sensitive_element(node: Mapping[str, Any]) -> dict[str, Any]:
    """Redact secret values from a single AT-SPI/WPE element node without hiding structure."""
    copy_node = deepcopy(dict(node))
    sensitive = is_sensitive_ax_node(copy_node)
    raw_value = copy_node.get('value')
    raw_text = copy_node.get('text')
    redacted = False

    if sensitive:
        if raw_value not in (None, ''):
            copy_node['value'] = REDACTED_VALUE
            redacted = True
        if raw_text not in (None, ''):
            copy_node['text'] = REDACTED_VALUE
            redacted = True
        copy_node['sensitive'] = True
    else:
        if isinstance(raw_value, str):
            cleaned_val = redact_sensitive_value(raw_value)
            if cleaned_val != raw_value:
                redacted = True
            copy_node['value'] = cleaned_val
        if isinstance(raw_text, str):
            cleaned_txt = redact_sensitive_value(raw_text)
            if cleaned_txt != raw_text:
                redacted = True
            copy_node['text'] = cleaned_txt

    for attr_key in ('name', 'label', 'description', 'title'):
        val = copy_node.get(attr_key)
        if isinstance(val, str):
            copy_node[attr_key] = redact_sensitive_value(val)

    copy_node['redacted'] = redacted or sensitive
    return copy_node


def redact_ax_tree(nodes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Redact all nodes in an AT-SPI/WPE tree while preserving element order and bounds."""
    out: list[dict[str, Any]] = []
    for node in nodes:
        if isinstance(node, Mapping):
            item = redact_sensitive_element(node)
            children = item.get('children')
            if isinstance(children, list):
                item['children'] = redact_ax_tree(children)
            out.append(item)
    return out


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

    def _visit(nodes: Sequence[Mapping[str, Any]]) -> None:
        for raw in nodes:
            if not isinstance(raw, Mapping):
                continue
            clean = redact_sensitive_element(raw)
            idx = len(flat) + 1
            ref = str(clean.get('ref') or f'e{idx}')
            role = str(clean.get('role') or 'unknown').strip()
            label = str(clean.get('label') or clean.get('name') or '').strip()
            bounds = _normalize_bounds(clean.get('bounds') or clean.get('extents') or clean.get('frame'))
            raw_val = clean.get('value') if clean.get('value') is not None else clean.get('text')
            val = str(raw_val) if raw_val is not None else None
            states = tuple(str(s) for s in (clean.get('states') or ()) if str(s))
            state_set = {s.lower() for s in states}
            sensitive = bool(clean.get('sensitive')) or is_sensitive_ax_node(clean)
            redacted = bool(clean.get('redacted')) or sensitive
            if sensitive and val is not None and val != '':
                val = REDACTED_VALUE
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
            children = clean.get('children')
            if isinstance(children, Sequence) and not isinstance(children, (str, bytes)):
                _visit(children)

    _visit(raw_nodes)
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
