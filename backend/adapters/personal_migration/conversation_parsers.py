"""Conversation history & Quick Memory parsers for VNext18 Import and Migration.

Includes:
- LibreChat-derived ChatGPT & Claude conversation parsers (MIT, danny-avila/LibreChat @ b59574c6a)
- Google Takeout (Gemini Apps MyActivity JSON/HTML & Gemini JSON) parser
- Quick Memory Import (unstructured text extraction & 4-layer memory classification)

Produces sanitized, zero-secret `MigrationItem` records with explicit 4-way
destination routing (`chat_history`, `library` + DSH `mimi-resource://` refs,
`memory_management` 4-layer memory).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from html.parser import HTMLParser
from io import BytesIO
import json
import mimetypes
from pathlib import PurePosixPath
import re
import stat
from typing import Any
from zipfile import BadZipFile, ZipFile

from .hermes_importers import classify_memory_layer, extract_markdown_entries
from .models import (
    MigrationItem,
    Path_name_only,
    PersonalMigrationError,
    build_dsh_resource_ref,
    canonical_json_sha256,
    scrub_inline_secrets,
    slugify_plugin_segment,
)


def _iso_from_epoch_or_str(raw: Any) -> str | None:
    if isinstance(raw, (int, float)) and raw > 0:
        return datetime.fromtimestamp(float(raw), tz=timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(raw, str) and raw.strip():
        return scrub_inline_secrets(raw).strip()
    return None


def _link_chatgpt_citations(text: str, citations: Any) -> str:
    """Apply LibreChat-style citation linking for ChatGPT assistant text."""
    if not text or not isinstance(citations, list) or not citations:
        return text
    ordered = sorted(
        (c for c in citations if isinstance(c, Mapping) and isinstance(c.get("start_ix"), int) and isinstance(c.get("end_ix"), int)),
        key=lambda c: c["start_ix"],
        reverse=True,
    )
    out = text
    for cit in ordered:
        start, end = cit["start_ix"], cit["end_ix"]
        meta = cit.get("metadata") if isinstance(cit.get("metadata"), Mapping) else cit
        url = str(meta.get("url") or "").strip()
        title = str(meta.get("title") or url or "source").strip()
        if 0 <= start <= end <= len(out) and url.startswith(("http://", "https://")):
            out = out[:start] + f"[{title}]({url})" + out[end:]
    return out


def _format_chatgpt_message_text(msg: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """Port of LibreChat `formatMessageText` + attachment pointer extraction."""
    content = msg.get("content") if isinstance(msg.get("content"), Mapping) else {}
    ctype = str(content.get("content_type") or "text")
    parts = content.get("parts")
    extracted_attachments: list[dict[str, Any]] = []
    text = ""

    if ctype == "text" and isinstance(parts, list):
        chunks: list[str] = []
        for p in parts:
            if isinstance(p, str):
                chunks.append(p)
            elif isinstance(p, Mapping):
                if p.get("asset_pointer") or p.get("content_type") in ("image_asset_pointer", "file_asset_pointer"):
                    ptr = str(p.get("asset_pointer") or p.get("file_id") or "asset")
                    fname = str(p.get("name") or ptr.rsplit("/", 1)[-1] or "chatgpt-attachment.bin")
                    extracted_attachments.append({
                        "name": fname,
                        "mime_type": str(p.get("mime_type") or mimetypes.guess_type(fname)[0] or "application/octet-stream"),
                        "size_bytes": int(p.get("size_bytes") or 0),
                        "source_ref": ptr,
                    })
                else:
                    chunks.append(json.dumps(p, ensure_ascii=False))
        text = " ".join(c for c in chunks if c)
    elif ctype == "code":
        lang = str(content.get("language") or "")
        text = f"```{lang}\n{content.get('text') or ''}\n```"
    elif ctype == "execution_output":
        text = f"Execution Output:\n> {content.get('text') or ''}"
    elif isinstance(parts, list):
        buf: list[str] = []
        for p in parts:
            if isinstance(p, str):
                buf.append(p)
            elif isinstance(p, Mapping):
                if p.get("asset_pointer"):
                    ptr = str(p["asset_pointer"])
                    fname = str(p.get("name") or ptr.rsplit("/", 1)[-1] or "chatgpt-attachment.bin")
                    extracted_attachments.append({
                        "name": fname,
                        "mime_type": str(p.get("mime_type") or mimetypes.guess_type(fname)[0] or "application/octet-stream"),
                        "size_bytes": int(p.get("size_bytes") or 0),
                        "source_ref": ptr,
                    })
                else:
                    buf.append(f"```json\n{json.dumps(p, indent=2, ensure_ascii=False)}\n```")
        text = "\n".join(buf).strip()
    elif content.get("text"):
        text = str(content.get("text"))
    else:
        text = json.dumps(content, ensure_ascii=False)

    meta = msg.get("metadata") if isinstance(msg.get("metadata"), Mapping) else {}
    for att in meta.get("attachments") or ():
        if isinstance(att, Mapping):
            fname = str(att.get("name") or att.get("id") or "attachment")
            extracted_attachments.append({
                "name": fname,
                "mime_type": str(att.get("mimeType") or att.get("mime_type") or mimetypes.guess_type(fname)[0] or "application/octet-stream"),
                "size_bytes": int(att.get("size") or att.get("size_bytes") or 0),
                "source_ref": str(att.get("id") or fname),
            })

    role = (msg.get("author") or {}).get("role") if isinstance(msg.get("author"), Mapping) else None
    if ctype == "text" and role != "user":
        text = _link_chatgpt_citations(text, meta.get("citations"))

    return scrub_inline_secrets(text).strip(), extracted_attachments


def parse_chatgpt_export(raw_data: Any) -> list[dict[str, Any]]:
    """Parse a ChatGPT `conversations.json` export using LibreChat lineage logic."""
    if isinstance(raw_data, str):
        raw_data = json.loads(raw_data)
    if isinstance(raw_data, Mapping) and isinstance(raw_data.get("mapping"), Mapping):
        convs = [raw_data]
    elif isinstance(raw_data, list):
        convs = raw_data
    else:
        raise PersonalMigrationError("E_BAD_MANIFEST", "Invalid ChatGPT conversations.json structure")

    parsed: list[dict[str, Any]] = []
    for conv in convs:
        if not isinstance(conv, Mapping) or not isinstance(conv.get("mapping"), Mapping):
            continue
        mapping: Mapping[str, Any] = conv["mapping"]
        title = scrub_inline_secrets(str(conv.get("title") or "Imported ChatGPT Chat")).strip() or "Imported ChatGPT Chat"
        conv_id = str(conv.get("conversation_id") or conv.get("id") or canonical_json_sha256({"title": title, "c": conv.get("create_time")})[7:19])

        # Walk active lineage from current_node if available, else chronological mapping order
        ordered_nodes: list[tuple[str, Mapping[str, Any]]] = []
        current_node = conv.get("current_node")
        if isinstance(current_node, str) and current_node in mapping:
            chain: list[tuple[str, Mapping[str, Any]]] = []
            seen: set[str] = set()
            cur: str | None = current_node
            while cur and cur in mapping and cur not in seen:
                seen.add(cur)
                node = mapping[cur]
                if isinstance(node, Mapping):
                    chain.append((cur, node))
                    cur = node.get("parent")
                else:
                    break
            chain.reverse()
            ordered_nodes = chain
        else:
            ordered_nodes = [
                (nid, node)
                for nid, node in mapping.items()
                if isinstance(node, Mapping)
            ]

        messages: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []
        pending_thoughts: list[str] = []

        for nid, node in ordered_nodes:
            msg = node.get("message")
            if not isinstance(msg, Mapping):
                continue
            author = msg.get("author") if isinstance(msg.get("author"), Mapping) else {}
            role = str(author.get("role") or "assistant")
            if role not in ("user", "assistant"):
                continue
            content = msg.get("content") if isinstance(msg.get("content"), Mapping) else {}
            ctype = str(content.get("content_type") or "text")
            if ctype == "thoughts":
                for t in content.get("thoughts") or ():
                    if isinstance(t, Mapping) and t.get("content"):
                        pending_thoughts.append(scrub_inline_secrets(str(t["content"])))
                continue
            if ctype == "reasoning_recap":
                continue

            text, msg_atts = _format_chatgpt_message_text(msg)
            attachments.extend(msg_atts)
            if not text and not msg_atts:
                continue
            model_slug = (msg.get("metadata") or {}).get("model_slug") if isinstance(msg.get("metadata"), Mapping) else None
            msg_rec: dict[str, Any] = {
                "message_id": str(msg.get("id") or nid),
                "role": "user" if role == "user" else "assistant",
                "text": text,
                "created_at": _iso_from_epoch_or_str(msg.get("create_time") or conv.get("create_time")),
                "model": str(model_slug) if model_slug else None,
            }
            if pending_thoughts and msg_rec["role"] == "assistant":
                msg_rec["thinking"] = "\n".join(pending_thoughts)
                pending_thoughts.clear()
            messages.append(msg_rec)

        parsed.append({
            "source_client": "chatgpt",
            "external_id": conv_id,
            "title": title,
            "created_at": _iso_from_epoch_or_str(conv.get("create_time")),
            "messages": messages,
            "attachments": attachments,
        })
    return parsed


def parse_claude_export(raw_data: Any) -> list[dict[str, Any]]:
    """Parse a Claude `conversations.json` export using LibreChat `importClaudeConvo` logic."""
    if isinstance(raw_data, str):
        raw_data = json.loads(raw_data)
    if isinstance(raw_data, Mapping) and isinstance(raw_data.get("chat_messages"), list):
        convs = [raw_data]
    elif isinstance(raw_data, list):
        convs = raw_data
    else:
        raise PersonalMigrationError("E_BAD_MANIFEST", "Invalid Claude conversations.json structure")

    parsed: list[dict[str, Any]] = []
    for conv in convs:
        if not isinstance(conv, Mapping) or not isinstance(conv.get("chat_messages"), list):
            continue
        title = scrub_inline_secrets(str(conv.get("name") or "Imported Claude Chat")).strip() or "Imported Claude Chat"
        conv_id = str(conv.get("uuid") or canonical_json_sha256({"name": title, "c": conv.get("created_at")})[7:19])
        messages: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []

        for idx, msg in enumerate(conv.get("chat_messages") or ()):
            if not isinstance(msg, Mapping):
                continue
            sender = str(msg.get("sender") or "assistant")
            role = "user" if sender == "human" else "assistant"
            text_parts: list[str] = []
            think_parts: list[str] = []
            for part in msg.get("content") or ():
                if not isinstance(part, Mapping):
                    continue
                ptype = part.get("type")
                if ptype == "text" and part.get("text"):
                    text_parts.append(str(part["text"]))
                elif ptype == "thinking" and part.get("thinking"):
                    think_parts.append(str(part["thinking"]))
            text = "".join(text_parts) or str(msg.get("text") or "")
            text = scrub_inline_secrets(text).strip()
            thinking = scrub_inline_secrets("".join(think_parts)).strip()

            for att_list_key in ("attachments", "files"):
                for att in msg.get(att_list_key) or ():
                    if isinstance(att, Mapping):
                        fname = str(att.get("file_name") or att.get("name") or "claude-attachment")
                        attachments.append({
                            "name": fname,
                            "mime_type": str(att.get("file_type") or att.get("mime_type") or mimetypes.guess_type(fname)[0] or "application/octet-stream"),
                            "size_bytes": int(att.get("file_size") or att.get("size_bytes") or 0),
                            "source_ref": str(att.get("id") or fname),
                            "extracted_preview": scrub_inline_secrets(str(att.get("extracted_content") or ""))[:400],
                        })

            if not text and not thinking and not attachments:
                continue
            rec: dict[str, Any] = {
                "message_id": str(msg.get("uuid") or f"{conv_id}-m{idx}"),
                "role": role,
                "text": text,
                "created_at": _iso_from_epoch_or_str(msg.get("created_at") or conv.get("created_at")),
            }
            if thinking and role == "assistant":
                rec["thinking"] = thinking
            messages.append(rec)

        parsed.append({
            "source_client": "claude",
            "external_id": conv_id,
            "title": title,
            "created_at": _iso_from_epoch_or_str(conv.get("created_at")),
            "messages": messages,
            "attachments": attachments,
        })
    return parsed


class _TakeoutHtmlParser(HTMLParser):
    """Minimal safe stdlib HTML text extractor for Google Takeout Gemini MyActivity.html."""

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[str] = []
        self._buf: list[str] = []
        self._in_cell = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            txt = "".join(self._buf).strip()
            self._buf.clear()
            if txt:
                self.blocks.append(txt)
            return
        if tag == "div":
            attr_map = dict(attrs)
            cls = attr_map.get("class") or ""
            if "outer-cell" in cls or "content-cell" in cls:
                self._in_cell = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("p", "br", "div", "li"):
            txt = "".join(self._buf).strip()
            self._buf.clear()
            if txt:
                self.blocks.append(txt)
        if tag == "div":
            self._in_cell = False

    def handle_data(self, data: str) -> None:
        if data:
            self._buf.append(data)


def parse_gemini_takeout(raw_data: Any) -> list[dict[str, Any]]:
    """Parse Google Takeout Gemini exports (`MyActivity.json`, `MyActivity.html`, or structured Gemini JSON)."""
    if isinstance(raw_data, str):
        stripped = raw_data.strip()
        if stripped.startswith("<"):
            hp = _TakeoutHtmlParser()
            hp.feed(stripped)
            lines = [scrub_inline_secrets(b) for b in hp.blocks if b.strip()]
            messages: list[dict[str, Any]] = []
            for idx, line in enumerate(lines):
                if line.startswith("Prompted "):
                    messages.append({
                        "message_id": f"gem-html-{idx}",
                        "role": "user",
                        "text": line[len("Prompted "):].strip(),
                        "created_at": _iso_from_epoch_or_str(None),
                    })
                elif not any(line.startswith(pfx) for pfx in ("Gemini Apps", "Products:", "Why is this here?")):
                    messages.append({
                        "message_id": f"gem-html-{idx}",
                        "role": "assistant",
                        "text": line,
                        "created_at": _iso_from_epoch_or_str(None),
                    })
            if not messages:
                raise PersonalMigrationError("E_BAD_MANIFEST", "No Gemini conversation entries found in Takeout HTML")
            return [{
                "source_client": "gemini",
                "external_id": canonical_json_sha256(lines)[7:19],
                "title": "Gemini Takeout Activity",
                "created_at": _iso_from_epoch_or_str(None),
                "messages": messages,
                "attachments": [],
            }]
        raw_data = json.loads(stripped)

    # Case 1: Google Takeout MyActivity.json array
    if isinstance(raw_data, list):
        entries = [e for e in raw_data if isinstance(e, Mapping)]
        if not entries:
            return []
        messages: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []
        first_ts = None
        for idx, entry in enumerate(entries):
            raw_title = str(entry.get("title") or "")
            prompt_text = raw_title[len("Prompted "):].strip() if raw_title.startswith("Prompted ") else raw_title.strip()
            ts = _iso_from_epoch_or_str(entry.get("time"))
            if first_ts is None:
                first_ts = ts
            if prompt_text:
                messages.append({
                    "message_id": f"gem-act-u-{idx}",
                    "role": "user",
                    "text": scrub_inline_secrets(prompt_text),
                    "created_at": ts,
                })
            # Response text may live in safeHtmlItem or subtitles
            resp_chunks: list[str] = []
            for hi in entry.get("safeHtmlItem") or ():
                if isinstance(hi, Mapping) and hi.get("html"):
                    resp_chunks.append(re.sub(r"<[^>]+>", " ", str(hi["html"])).strip())
            for sub in entry.get("subtitles") or ():
                if isinstance(sub, Mapping) and sub.get("name"):
                    resp_chunks.append(str(sub["name"]).strip())
            if resp_chunks:
                messages.append({
                    "message_id": f"gem-act-a-{idx}",
                    "role": "assistant",
                    "text": scrub_inline_secrets(" ".join(resp_chunks)),
                    "created_at": ts,
                })
            for att in entry.get("attachedFiles") or ():
                if isinstance(att, Mapping):
                    fname = str(att.get("name") or att.get("fileName") or f"gemini-file-{idx}")
                    attachments.append({
                        "name": fname,
                        "mime_type": str(att.get("mimeType") or mimetypes.guess_type(fname)[0] or "application/octet-stream"),
                        "size_bytes": int(att.get("sizeBytes") or 0),
                        "source_ref": str(att.get("path") or fname),
                    })
                elif isinstance(att, str) and att.strip():
                    attachments.append({
                        "name": att.rsplit("/", 1)[-1],
                        "mime_type": mimetypes.guess_type(att)[0] or "application/octet-stream",
                        "size_bytes": 0,
                        "source_ref": att,
                    })
        return [{
            "source_client": "gemini",
            "external_id": canonical_json_sha256({"len": len(entries), "first": first_ts})[7:19],
            "title": "Gemini Takeout History",
            "created_at": first_ts or _iso_from_epoch_or_str(None),
            "messages": messages,
            "attachments": attachments,
        }]

    # Case 2: Structured Gemini Takeout JSON ({conversations: [...]})
    if isinstance(raw_data, Mapping):
        conv_list = raw_data.get("conversations") or ([raw_data] if raw_data.get("turns") or raw_data.get("messages") else None)
        if isinstance(conv_list, list):
            out: list[dict[str, Any]] = []
            for idx, conv in enumerate(conv_list):
                if not isinstance(conv, Mapping):
                    continue
                title = scrub_inline_secrets(str(conv.get("title") or f"Gemini Conversation {idx + 1}")).strip()
                msgs: list[dict[str, Any]] = []
                atts: list[dict[str, Any]] = []
                for tidx, turn in enumerate(conv.get("turns") or conv.get("messages") or ()):
                    if not isinstance(turn, Mapping):
                        continue
                    role_raw = str(turn.get("role") or turn.get("author") or "user").lower()
                    if role_raw not in ("user", "human", "assistant", "model", "gemini", "bot"):
                        continue
                    role = "user" if role_raw in ("user", "human") else "assistant"
                    text = scrub_inline_secrets(str(turn.get("text") or turn.get("content") or "")).strip()
                    if text:
                        msgs.append({
                            "message_id": str(turn.get("id") or f"gem-t-{idx}-{tidx}"),
                            "role": role,
                            "text": text,
                            "created_at": _iso_from_epoch_or_str(turn.get("created_at") or conv.get("create_time")),
                        })
                    for att in turn.get("attachments") or ():
                        if isinstance(att, Mapping):
                            fname = str(att.get("name") or f"gemini-att-{tidx}")
                            atts.append({
                                "name": fname,
                                "mime_type": str(att.get("mime_type") or mimetypes.guess_type(fname)[0] or "application/octet-stream"),
                                "size_bytes": int(att.get("size_bytes") or 0),
                                "source_ref": str(att.get("source_ref") or fname),
                            })
                out.append({
                    "source_client": "gemini",
                    "external_id": str(conv.get("id") or canonical_json_sha256({"title": title, "idx": idx})[7:19]),
                    "title": title,
                    "created_at": _iso_from_epoch_or_str(conv.get("created_at") or conv.get("create_time")),
                    "messages": msgs,
                    "attachments": atts,
                })
            return out

    raise PersonalMigrationError("E_BAD_MANIFEST", "Unsupported Google Takeout Gemini format")


def parse_quick_memory_text(
    raw_text: str,
    *,
    source_label: str = "quick-memory",
    scope: str = "user",
    account: str = "default",
) -> MigrationItem:
    """Extract & classify unstructured text into Mimi 4-layer memory entries (zero raw secrets)."""
    text = scrub_inline_secrets(str(raw_text or "")).strip()
    if not text:
        raise PersonalMigrationError("E_BAD_MANIFEST", "Quick memory text cannot be empty")
    entries = extract_markdown_entries(text)
    if not entries:
        entries = [scrub_inline_secrets(line.strip()) for line in text.splitlines() if line.strip()]
    classified = [
        {
            "summary": entry[:500],
            "layer": classify_memory_layer(entry, source_kind="memory"),
            "source_kind": "quick_memory_text",
        }
        for entry in entries
        if entry.strip()
    ]
    seed = canonical_json_sha256({"label": source_label, "entries": classified})
    return MigrationItem(
        item_id=f"item:quick-memory:{scope}:memory_entry:{slugify_plugin_segment(source_label)}:{seed[7:15]}",
        source_client="quick-memory",
        kind="memory_entry",
        name=f"Quick Memory ({len(classified)})",
        version="1.0.0",
        scope=scope,
        account=account,
        provider="mimi",
        capabilities=("memory.four_layer",),
        auth_requirement="none",
        migration_method="mimi_four_layer_memory",
        status="importable",
        target_plugin_id=None,
        sanitized_config={
            "destination_route": "memory_management",
            "source_kind": "quick_memory_text",
            "memory_entries": classified,
            "entry_count": len(classified),
        },
        source_locator="inline://quick-memory",
    )


def detect_and_parse_conversation_export(raw_data: Any, *, source_hint: str | None = None) -> list[dict[str, Any]]:
    """Auto-detect ChatGPT, Claude, or Google Takeout Gemini format and parse conversations."""
    hint = str(source_hint or "").strip().lower()
    if isinstance(raw_data, bytes):
        return _parse_conversation_archive(raw_data, hint)
    if hint == "gemini":
        return parse_gemini_takeout(raw_data)
    if hint == "claude":
        return parse_claude_export(raw_data)
    if hint == "chatgpt":
        return parse_chatgpt_export(raw_data)

    if isinstance(raw_data, str):
        stripped = raw_data.strip()
        if stripped.startswith("<"):
            return parse_gemini_takeout(stripped)
        raw_data = json.loads(stripped)

    if isinstance(raw_data, list):
        if raw_data and isinstance(raw_data[0], Mapping):
            first = raw_data[0]
            if "chat_messages" in first:
                return parse_claude_export(raw_data)
            if "mapping" in first:
                return parse_chatgpt_export(raw_data)
            if "header" in first or "time" in first or "safeHtmlItem" in first:
                return parse_gemini_takeout(raw_data)
        if len(raw_data) == 0:
            return []
    if isinstance(raw_data, Mapping):
        if "mapping" in raw_data:
            return parse_chatgpt_export(raw_data)
        if "chat_messages" in raw_data:
            return parse_claude_export(raw_data)
        if "conversations" in raw_data or "turns" in raw_data or "messages" in raw_data:
            return parse_gemini_takeout(raw_data)

    raise PersonalMigrationError("E_BAD_MANIFEST", "Unsupported conversation export format")


def _parse_conversation_archive(data: bytes, hint: str) -> list[dict[str, Any]]:
    """Read known export documents in place without extracting any archive members."""
    try:
        with ZipFile(BytesIO(data)) as bundle:
            entries = bundle.infolist()
            if len(entries) > 10_000:
                raise PersonalMigrationError("E_FILE_TOO_LARGE", "Too many archive members")
            selected = {}
            for entry in entries:
                path = PurePosixPath(entry.filename)
                if path.is_absolute() or ".." in path.parts or ":" in entry.filename or "\\" in entry.filename:
                    raise PersonalMigrationError("E_BAD_MANIFEST", "Unsafe conversation archive path")
                if entry.is_dir():
                    continue
                name = path.name.lower()
                if name == "conversations.json" or (
                    name in ("myactivity.json", "myactivity.html")
                    and any("gemini" in part.lower() for part in path.parts[:-1])
                    and hint in ("", "gemini")
                ):
                    if name in selected or stat.S_ISLNK(entry.external_attr >> 16):
                        raise PersonalMigrationError("E_BAD_MANIFEST", "Ambiguous or unsafe conversation archive member")
                    selected[name] = entry
            member = selected.get("conversations.json") or selected.get("myactivity.json") or selected.get("myactivity.html")
            if member is None:
                raise PersonalMigrationError("E_BAD_MANIFEST", "No supported conversation export document in archive")
            limit = 32 * 1024 * 1024
            if member.file_size > limit:
                raise PersonalMigrationError("E_FILE_TOO_LARGE", "Conversation document exceeds the import limit")
            with bundle.open(member) as stream:
                document = stream.read(limit + 1)
            if len(document) > limit:
                raise PersonalMigrationError("E_FILE_TOO_LARGE", "Conversation document exceeds the import limit")
            return detect_and_parse_conversation_export(document.decode("utf-8-sig"), source_hint=hint)
    except (BadZipFile, RuntimeError, UnicodeError):
        raise PersonalMigrationError("E_BAD_MANIFEST", "Unreadable conversation archive") from None


def conversations_to_migration_items(
    conversations: Sequence[Mapping[str, Any]],
    *,
    scope: str = "user",
    account: str = "default",
    locator: str = "export.json",
) -> list[MigrationItem]:
    """Convert parsed conversations & attachments into 4-way routed V17M `MigrationItem`s."""
    items: list[MigrationItem] = []
    for conv in conversations:
        client = str(conv.get("source_client") or "chatgpt")
        ext_id = scrub_inline_secrets(str(conv.get("external_id") or "conv"))
        title = scrub_inline_secrets(str(conv.get("title") or "Imported Conversation"))
        msgs = [
            {key: scrub_inline_secrets(value) if isinstance(value, str) else value for key, value in msg.items()}
            for msg in conv.get("messages") or ()
        ]
        conv_seed = canonical_json_sha256({"client": client, "ext_id": ext_id, "title": title})
        items.append(
            MigrationItem(
                item_id=f"item:{client}:{scope}:agent_history:{slugify_plugin_segment(ext_id)}:{conv_seed[7:15]}",
                source_client=client,
                kind="agent_history",
                name=title,
                version="1.0.0",
                scope=scope,
                account=account,
                provider=client,
                capabilities=("chat_history.import",),
                auth_requirement="none",
                migration_method="librechat_or_takeout_history_import",
                status="importable",
                history_mode="readonly_artifact_summary",
                target_plugin_id=None,
                sanitized_config={
                    "destination_route": "chat_history",
                    "external_id": ext_id,
                    "title": title,
                    "created_at": conv.get("created_at"),
                    "message_count": len(msgs),
                    "messages": msgs,
                },
                source_locator=locator,
            )
        )
        for idx, att in enumerate(conv.get("attachments") or ()):
            fname = scrub_inline_secrets(Path_name_only(str(att.get("name") or f"attachment-{idx}")))
            source_ref = scrub_inline_secrets(str(att.get("source_ref") or ""))
            if not source_ref or source_ref == fname or "://" in source_ref:
                source_ref = f"conversation:{ext_id}:{idx}"
            att_seed = canonical_json_sha256({"client": client, "ext_id": ext_id, "fname": fname, "idx": idx})
            dsh_ref = build_dsh_resource_ref("file", att_seed[7:19], fname)
            items.append(
                MigrationItem(
                    item_id=f"item:{client}:{scope}:attachment:{slugify_plugin_segment(fname)}:{att_seed[7:15]}",
                    source_client=client,
                    kind="attachment",
                    name=fname,
                    version="1.0.0",
                    scope=scope,
                    account=account,
                    provider=client,
                    capabilities=("library.attachment", "dsh.preview"),
                    auth_requirement="none",
                    migration_method="library_dsh_attachment_ref",
                    status="importable",
                    target_plugin_id=None,
                    sanitized_config={
                        "destination_route": "library",
                        "filename": fname,
                        "mime_type": scrub_inline_secrets(str(att.get("mime_type") or "application/octet-stream")),
                        "size_bytes": int(att.get("size_bytes") or 0),
                        "source_ref": source_ref,
                        "conversation_external_id": ext_id,
                        "dsh_preview_ref": dsh_ref,
                        "preview_component": "ui-sidebar-documentpreview",
                        "extracted_preview": scrub_inline_secrets(str(att.get("extracted_preview") or "")),
                    },
                    source_locator=locator,
                )
            )
    return items
