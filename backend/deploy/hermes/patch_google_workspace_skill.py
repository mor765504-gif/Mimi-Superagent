"""Patch Hermes's local google-workspace skill (~/.hermes/skills/productivity/google-workspace).

The bundled skill reads a message body only from the top-level MIME parts, so any mail
with attachments or nested multipart/alternative comes back with an empty body -- Hermes
then only sees snippets. This patch:
  - reads the body at any nesting depth (text/plain, else HTML as text),
  - adds an `attachments` list to `gmail get`,
  - adds `gmail attachment MESSAGE_ID FILENAME` (PDF via pdftotext, Word, text, .ics),
  - tells the agent in SKILL.md to open mail and attachments before answering.

Run as the hermes user: python3 patch_google_workspace_skill.py ~/.hermes/skills/productivity/google-workspace
Idempotent. Needs poppler-utils (pdftotext) for PDFs. A Hermes update that rewrites the
bundled skill copy needs this re-applied.
"""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
api = root / "scripts" / "google_api.py"
s = api.read_text()
if "def _walk_parts" in s:
    print("already patched"); sys.exit(0)

old_start = s.index("def _extract_message_body(msg: dict) -> str:")
old_end = s.index("def _extract_body_text(body: dict) -> str:")
new_body = '''def _walk_parts(part: dict):
    yield part
    for child in part.get("parts") or []:
        yield from _walk_parts(child)


def _html_to_text(html_text: str) -> str:
    import html as _html
    text = re.sub(r"(?is)<(script|style).*?</\\1>", " ", html_text)
    text = re.sub(r"(?i)<br\\s*/?>|</p>|</div>|</tr>|</li>|</h[1-6]>", "\\n", text)
    text = _html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"[ \\t\\u00a0\\u200b]+", " ", text)
    return re.sub(r"\\n\\s*\\n+", "\\n\\n", text).strip()


def _extract_message_body(msg: dict) -> str:
    """Full text of a message at any nesting depth (multipart/mixed > alternative > ...):
    text/plain when present, otherwise the HTML turned into text."""
    plain, rich = [], []
    for part in _walk_parts(msg.get("payload", {})):
        data = (part.get("body") or {}).get("data")
        if not data or part.get("filename"):
            continue
        decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")
        if part.get("mimeType") == "text/plain":
            plain.append(decoded)
        elif part.get("mimeType") == "text/html":
            rich.append(_html_to_text(decoded))
    return "\\n".join(plain) if plain else "\\n".join(rich)


def _list_attachments(msg: dict) -> list:
    return [{"filename": p["filename"], "mimeType": p.get("mimeType"), "size": (p.get("body") or {}).get("size")}
            for p in _walk_parts(msg.get("payload", {})) if p.get("filename")]


def _attachment_to_text(raw: bytes, mime: str, name: str) -> str | None:
    import io, subprocess, zipfile
    mime, name = (mime or "").lower(), (name or "").lower()
    if mime == "application/pdf" or name.endswith(".pdf"):
        try:
            done = subprocess.run(["pdftotext", "-layout", "-", "-"], input=raw, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None
    if "wordprocessingml" in mime or name.endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                return _html_to_text(z.read("word/document.xml").decode("utf-8", "replace").replace("</w:p>", "</p>"))
        except (zipfile.BadZipFile, KeyError):
            return None
    if mime == "text/html" or name.endswith((".htm", ".html")):
        return _html_to_text(raw.decode("utf-8", "replace"))
    if mime.startswith("text/") or name.endswith((".txt", ".csv", ".ics", ".md", ".json")):
        return raw.decode("utf-8", "replace")
    return None


def gmail_attachment(args):
    service = build_service("gmail", "v1")
    msg = service.users().messages().get(userId="me", id=args.message_id, format="full").execute()
    part = next((p for p in _walk_parts(msg.get("payload", {})) if p.get("filename") == args.filename), None)
    if part is None:
        print(json.dumps({"error": "no attachment named %r" % args.filename,
                          "attachments": _list_attachments(msg)}, indent=2, ensure_ascii=False))
        return
    body = part.get("body") or {}
    data = body.get("data")
    if not data and body.get("attachmentId"):
        data = service.users().messages().attachments().get(
            userId="me", messageId=args.message_id, id=body["attachmentId"]).execute().get("data", "")
    raw = base64.urlsafe_b64decode((data or "") + "=" * (-len(data or "") % 4))
    text = _attachment_to_text(raw, part.get("mimeType"), args.filename)
    print(json.dumps({"filename": args.filename, "mimeType": part.get("mimeType"), "size": len(raw),
                      "text": text if text is not None else None,
                      "note": None if text is not None else "no text could be extracted from this file type"},
                     indent=2, ensure_ascii=False))


'''
s = s[:old_start] + new_body + s[old_end:]
if not re.search(r"^import re\b", s, re.M):
    s = s.replace("import base64\n", "import base64\nimport re\n", 1)
count = s.count('"body": _extract_message_body(msg),\n')
s = s.replace('"body": _extract_message_body(msg),\n',
              '"body": _extract_message_body(msg),\n            "attachments": _list_attachments(msg),\n')
s = s.replace('''    p = gmail_sub.add_parser("send")''', '''    p = gmail_sub.add_parser("attachment", help="Text of one attachment (PDF, Word, text, .ics) by file name")
    p.add_argument("message_id")
    p.add_argument("filename")
    p.set_defaults(func=gmail_attachment)

    p = gmail_sub.add_parser("send")''', 1)
api.write_text(s)
print("patched; body sites:", count)

skill = root / "SKILL.md"
t = skill.read_text()
if "gmail attachment" not in t:
    t += '''

## Reading mail fully (local patch)

- `gmail get MESSAGE_ID` returns the full body at any MIME nesting depth and an
  `attachments` list.
- `gmail attachment MESSAGE_ID "FILENAME"` returns the text of a PDF, Word, text or
  .ics attachment. Offer letters, timelines and forms often live there.
- For questions about a topic (an application, an exchange, a deadline), search with
  several queries, open the relevant messages and their attachments, and answer from
  what they say; never answer a timeline question from search snippets alone.
'''
    skill.write_text(t)
    print("SKILL.md updated")
