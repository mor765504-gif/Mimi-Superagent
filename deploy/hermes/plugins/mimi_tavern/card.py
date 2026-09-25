"""Character Card V2/V3 import for the mimi_tavern runtime.

Text-subset compatibility: the known CCv3 fields are normalized, every unknown field
is kept verbatim for round-trip export, and nothing executable (regex scripts,
TavernHelper/MVU/EJS templates, JavaScript) is ever run. Features that need such
machinery are listed in ``unsupported`` so an import report can say so plainly.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

V3_FIELDS = (
    "name", "nickname", "description", "personality", "scenario", "first_mes", "mes_example",
    "creator_notes", "system_prompt", "post_history_instructions", "alternate_greetings",
    "group_only_greetings", "character_book", "tags", "creator", "character_version", "extensions",
)
_LIST_FIELDS = {"alternate_greetings", "group_only_greetings", "tags"}
_DICT_FIELDS = {"extensions"}

# Extension keys that carry executable or front-end-only behaviour in community cards.
_SCRIPT_EXTENSION_KEYS = {
    "regex_scripts": "regex scripts (SillyTavern Regex extension)",
    "TavernHelper_scripts": "TavernHelper scripts",
    "tavern_helper": "TavernHelper scripts",
    "mvu": "MVU variable templates",
    "ejs": "EJS templates",
    "scripts": "embedded scripts",
    "live2d": "Live2D assets",
}


@dataclass
class LoreEntry:
    """One world-info entry, normalized. ``raw`` keeps the original dict for export."""

    id: str
    keys: List[str]
    content: str
    enabled: bool = True
    constant: bool = False
    selective: bool = False
    secondary_keys: List[str] = field(default_factory=list)
    selective_logic: str = "AND_ANY"  # AND_ANY | AND_ALL | NOT_ANY | NOT_ALL
    insertion_order: int = 100
    priority: int = 0
    position: str = "after_char"
    case_sensitive: bool = False
    use_regex: bool = False
    probability: int = 100
    sticky: int = 0
    cooldown: int = 0
    delay: int = 0
    name: str = ""
    comment: str = ""
    assisthub: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def slot(self) -> str:
        return self.assisthub.get("slot") or self.position

    @property
    def profiles(self) -> Optional[List[str]]:
        return self.assisthub.get("profiles")


@dataclass
class CharacterCard:
    spec: str
    spec_version: str
    data: Dict[str, Any]
    entries: List[LoreEntry]
    book_meta: Dict[str, Any]
    unknown_root: Dict[str, Any]
    unsupported: List[str]

    @property
    def assisthub(self) -> Dict[str, Any]:
        return (self.data.get("extensions") or {}).get("assisthub") or {}

    def entry(self, entry_id: str) -> LoreEntry:
        for e in self.entries:
            if e.id == entry_id:
                return e
        raise KeyError(entry_id)


_ST_LOGIC = {0: "AND_ANY", 1: "NOT_ALL", 2: "NOT_ANY", 3: "AND_ALL"}


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    return [str(v) for v in value if str(v)]


def _normalize_entry(raw: Dict[str, Any], index: int, unsupported: List[str]) -> LoreEntry:
    ext = raw.get("extensions") or {}
    ah = copy.deepcopy(ext.get("assisthub") or {})
    entry_id = str(raw.get("id") if raw.get("id") not in (None, "") else ah.get("id") or f"entry-{index}")
    # Timing and logic: our own extension first, then the SillyTavern export keys.
    def pick(name: str, st_name: str, default: Any) -> Any:
        if name in ah:
            return ah[name]
        return ext.get(st_name, default)

    logic = ah.get("selective_logic")
    if logic is None:
        logic = _ST_LOGIC.get(ext.get("selectiveLogic"), "AND_ANY")
    use_regex = bool(raw.get("use_regex", False))
    if use_regex:
        unsupported.append(f"entry {entry_id}: use_regex=true is not executed (text subset only)")
    probability = pick("probability", "probability", 100)
    if ext.get("useProbability") is False:
        probability = 100
    if probability not in (None, 100):
        unsupported.append(f"entry {entry_id}: probability={probability} kept for export, applied as 100")
    return LoreEntry(
        id=entry_id,
        keys=_as_list(raw.get("keys")),
        content=str(raw.get("content") or ""),
        enabled=bool(raw.get("enabled", True)),
        constant=bool(raw.get("constant", False)),
        selective=bool(raw.get("selective", False)),
        secondary_keys=_as_list(raw.get("secondary_keys")),
        selective_logic=str(logic),
        insertion_order=int(raw.get("insertion_order", 100) or 0),
        priority=int(raw.get("priority", 0) or 0),
        position=str(raw.get("position") or "after_char"),
        case_sensitive=bool(raw.get("case_sensitive", False)),
        use_regex=use_regex,
        probability=int(probability if probability is not None else 100),
        sticky=int(pick("sticky", "sticky", 0) or 0),
        cooldown=int(pick("cooldown", "cooldown", 0) or 0),
        delay=int(pick("delay", "delay", 0) or 0),
        name=str(raw.get("name") or ""),
        comment=str(raw.get("comment") or ""),
        assisthub=ah,
        raw=copy.deepcopy(raw),
    )


def _scan_extensions(ext: Dict[str, Any], where: str, unsupported: List[str]) -> None:
    for key, label in _SCRIPT_EXTENSION_KEYS.items():
        if ext.get(key):
            unsupported.append(f"{where}: {label} present, not executed")


def parse_card(obj: Dict[str, Any]) -> CharacterCard:
    """Normalize a CCv2 or CCv3 card dict. Unknown fields survive in ``data``/``unknown_root``."""
    if not isinstance(obj, dict):
        raise ValueError("card must be a JSON object")
    spec = obj.get("spec")
    if spec not in ("chara_card_v2", "chara_card_v3"):
        raise ValueError(f"unsupported card spec: {spec!r}")
    data = copy.deepcopy(obj.get("data") or {})
    unsupported: List[str] = []
    for name in V3_FIELDS:
        if name in _LIST_FIELDS:
            data[name] = list(data.get(name) or [])
        elif name in _DICT_FIELDS:
            data[name] = dict(data.get(name) or {})
        elif name == "character_book":
            continue
        else:
            data.setdefault(name, "")
            if data[name] is None:
                data[name] = ""
    if spec == "chara_card_v2":
        data.setdefault("nickname", "")
        data.setdefault("group_only_greetings", [])
    _scan_extensions(data["extensions"], "card", unsupported)
    book = data.get("character_book") or {}
    book_meta = {k: copy.deepcopy(v) for k, v in book.items() if k != "entries"}
    _scan_extensions(book.get("extensions") or {}, "character_book", unsupported)
    entries = [_normalize_entry(e, i, unsupported) for i, e in enumerate(book.get("entries") or [])]
    for e in entries:
        _scan_extensions(e.raw.get("extensions") or {}, f"entry {e.id}", unsupported)
    ids = [e.id for e in entries]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise ValueError(f"duplicate lorebook entry ids: {dup}")
    unknown_root = {k: copy.deepcopy(v) for k, v in obj.items() if k not in ("spec", "spec_version", "data")}
    return CharacterCard(
        spec="chara_card_v3",
        spec_version="3.0",
        data=data,
        entries=entries,
        book_meta=book_meta,
        unknown_root=unknown_root,
        unsupported=unsupported,
    )


def load_card(path: Path) -> CharacterCard:
    return parse_card(json.loads(Path(path).read_text(encoding="utf-8")))


def export_card(card: CharacterCard) -> Dict[str, Any]:
    """Round-trip export as CCv3. Entry dicts are the originals; unknown fields are untouched."""
    data = copy.deepcopy(card.data)
    if card.entries or card.book_meta:
        book = copy.deepcopy(card.book_meta)
        book["entries"] = [copy.deepcopy(e.raw) for e in card.entries]
        data["character_book"] = book
    out = {"spec": "chara_card_v3", "spec_version": "3.0", "data": data}
    out.update(copy.deepcopy(card.unknown_root))
    return out
