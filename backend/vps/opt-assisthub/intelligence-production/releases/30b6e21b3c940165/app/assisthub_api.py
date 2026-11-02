#!/usr/bin/env python3
import hashlib
import json
import os
import secrets
import urllib.error
import urllib.request
from ai_transport import open_model_request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import psycopg
from psycopg.rows import dict_row


DATABASE_URL = os.environ["DATABASE_URL"]
QUERY_DATABASE_URL = os.environ.get("QUERY_DATABASE_URL", DATABASE_URL)
INGEST_TOKEN = os.environ["ASSISTHUB_INGEST_TOKEN"]
QUERY_TOKEN = os.environ["ASSISTHUB_QUERY_TOKEN"]
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com").rstrip("/")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5.6-terra")
OPENAI_FALLBACK_MODEL = os.environ.get("OPENAI_FALLBACK_MODEL", "gpt-5.6-sol")
ALLOWED_MODELS = {"gpt-5.6-terra", "gpt-5.6-sol"}
PUBLIC_BASE_URL = os.environ.get(
    "ASSISTHUB_PUBLIC_BASE_URL", "https://23-27-96-23.sslip.io/assisthub"
).rstrip("/")

if {OPENAI_MODEL, OPENAI_FALLBACK_MODEL} - ALLOWED_MODELS:
    raise RuntimeError("OpenAI models must be gpt-5.6-terra or gpt-5.6-sol")


def db():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def query_db():
    return psycopg.connect(QUERY_DATABASE_URL, row_factory=dict_row)


def upsert_test_message(payload):
    required = ("external_message_id", "chat_id", "chat_name", "sent_at", "text")
    missing = [key for key in required if not payload.get(key)]
    if missing:
        raise ValueError("missing fields: " + ", ".join(missing))
    sent_at = datetime.fromisoformat(payload["sent_at"].replace("Z", "+00:00"))
    if sent_at.tzinfo is None:
        raise ValueError("sent_at must include a timezone")
    content_hash = hashlib.sha256(payload["text"].encode()).hexdigest()
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO sources(kind, account_label, external_account_id)
                   VALUES ('whatsapp', 'integration-test', 'integration-test')
                   ON CONFLICT(kind, account_label) DO UPDATE SET enabled = true
                   RETURNING id"""
            )
            source_id = cur.fetchone()["id"]
            cur.execute(
                """INSERT INTO wa_chats(source_id, external_chat_id, name, chat_type, allowlisted)
                   VALUES (%s, %s, %s, 'test', true)
                   ON CONFLICT(source_id, external_chat_id)
                   DO UPDATE SET name = EXCLUDED.name
                   RETURNING id""",
                (source_id, payload["chat_id"], payload["chat_name"]),
            )
            chat_id = cur.fetchone()["id"]
            cur.execute(
                """INSERT INTO wa_messages(
                       source_id, chat_id, external_message_id, sender_external_id,
                       sender_name, sent_at, text_body, content_hash, raw_json)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(source_id, external_message_id) DO NOTHING
                   RETURNING id""",
                (
                    source_id,
                    chat_id,
                    payload["external_message_id"],
                    payload.get("sender_id", "integration-test"),
                    payload.get("sender_name", "Integration Test"),
                    sent_at,
                    payload["text"],
                    content_hash,
                    json.dumps({"test": True}),
                ),
            )
            row = cur.fetchone()
    return {"inserted": bool(row), "message_id": str(row["id"]) if row else None}


def secretary_brief(limit=20):
    limit = min(max(int(limit), 1), 100)
    with query_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT m.external_message_id, c.name AS chat_name, m.sender_name,
                          m.sent_at, m.text_body
                   FROM wa_messages m
                   JOIN wa_chats c ON c.id = m.chat_id AND c.source_id = m.source_id
                   JOIN sources s ON s.id = m.source_id
                   WHERE c.allowlisted = true AND s.enabled = true
                   ORDER BY m.sent_at DESC LIMIT %s""",
                (limit,),
            )
            messages = cur.fetchall()
            cur.execute(
                """SELECT id, title, status, due_at, confidence, source_kind
                   FROM tasks WHERE status IN ('candidate','confirmed','active')
                   ORDER BY due_at NULLS LAST, created_at DESC LIMIT %s""",
                (limit,),
            )
            tasks = cur.fetchall()
            cur.execute(
                """SELECT c.external_course_id, c.name, c.url, c.term, c.updated_at
                   FROM courses c JOIN sources s ON s.id = c.source_id
                   WHERE s.enabled = true ORDER BY c.updated_at DESC, c.name LIMIT %s""",
                (limit,),
            )
            courses = cur.fetchall()
            cur.execute(
                """SELECT a.id AS assignment_id, a.external_assignment_id, a.title, a.due_at,
                          a.submission_status, a.updated_at, c.name AS course_name,
                          a.raw_json->>'url' AS url
                   FROM assignments a JOIN courses c ON c.id = a.course_id AND c.source_id = a.source_id
                   JOIN sources s ON s.id = a.source_id
                   WHERE s.enabled = true
                   ORDER BY a.due_at NULLS LAST, a.updated_at DESC LIMIT %s""",
                (limit,),
            )
            assignments = cur.fetchall()
    return {
        "generated_at": datetime.now(timezone.utc),
        "messages": messages,
        "tasks": tasks,
        "courses": courses,
        "assignments": assignments,
    }


def call_model(brief):
    if not OPENAI_API_KEY:
        raise RuntimeError("LLM is not configured")
    body = {
        "store": False,
        "input": [
            {
                "role": "system",
                "content": "You are a read-only secretary. Summarize facts, deadlines, ambiguities, and next actions. Never invent missing details. Respond in Chinese.",
            },
            {"role": "user", "content": json.dumps(brief, ensure_ascii=False, default=str)},
        ],
    }
    result = None
    used_model = None
    models = list(dict.fromkeys((OPENAI_MODEL, OPENAI_FALLBACK_MODEL)))
    for index, model in enumerate(models):
        body["model"] = model
        request = urllib.request.Request(
            OPENAI_BASE_URL + "/v1/responses",
            data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + OPENAI_API_KEY, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with open_model_request(request, timeout=60) as response:
                result = json.load(response)
            used_model = model
            break
        except urllib.error.HTTPError as exc:
            retryable = exc.code == 429 or 500 <= exc.code <= 599
            if not retryable or index == len(models) - 1:
                raise RuntimeError(f"model request failed with HTTP {exc.code}") from exc
        except (TimeoutError, urllib.error.URLError) as exc:
            is_timeout = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
            if not is_timeout:
                raise RuntimeError("model connection failed") from None
            if index == len(models) - 1:
                raise RuntimeError("model request timed out") from None
    text = result.get("output_text")
    if not text:
        parts = []
        for item in result.get("output", []):
            for content in item.get("content", []):
                if content.get("type") == "output_text":
                    parts.append(content.get("text", ""))
        text = "\n".join(parts)
    return {"model": used_model, "summary": text, "response_id": result.get("id")}


def openapi_document():
    return {
        "openapi": "3.1.0",
        "info": {"title": "AssistHub Secretary Query API", "version": "0.1.0"},
        "servers": [{"url": PUBLIC_BASE_URL}],
        "paths": {
            "/v1/secretary/brief": {
                "get": {
                    "operationId": "getSecretaryBrief",
                    "summary": "Get messages, course deadlines, background priorities, and RA coverage and selected followups",
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "integer", "minimum": 1, "maximum": 100},
                        },
                        {
                            "name": "llm",
                            "in": "query",
                            "schema": {"type": "boolean", "default": False},
                        },
                    ],
                    "security": [{"bearerAuth": []}],
                    "responses": {
                        "200": {"description": "Secretary brief"},
                        "401": {"description": "Unauthorized"},
                    },
                }
            }
        },
        "components": {
            "securitySchemes": {
                "bearerAuth": {"type": "http", "scheme": "bearer"}
            }
        },
    }


PRIVACY_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AssistHub Privacy</title></head><body>
<main><h1>AssistHub Privacy</h1>
<p>AssistHub is a private, read-only secretary service for its owner.</p>
<ul>
<li>Only explicitly allowlisted WhatsApp chats may be collected.</li>
<li>The collector cannot send, edit, delete, react to, archive, or administer WhatsApp content.</li>
<li>Media is not downloaded. Raw WhatsApp text has an initial retention target of 90 days.</li>
<li>Named query results may be sent to the configured language-model provider to produce a summary.</li>
<li>The GPT Action exposes a named read-only query and cannot execute arbitrary SQL.</li>
<li>Authentication tokens, database URLs, session state, and API keys are not included in responses.</li>
</ul></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "AssistHub/0.1"

    def log_message(self, fmt, *args):
        print(json.dumps({"time": datetime.now(timezone.utc).isoformat(), "message": fmt % args}))

    def send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_html(self, status, value):
        data = value.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def bearer_ok(self, expected):
        value = self.headers.get("Authorization", "")
        return value.startswith("Bearer ") and secrets.compare_digest(value[7:], expected)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 65536:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        route = urlparse(self.path)
        if route.path == "/privacy":
            return self.send_html(200, PRIVACY_HTML)
        if route.path == "/openapi.json":
            return self.send_json(200, openapi_document())
        if route.path == "/health":
            try:
                with db() as conn:
                    conn.execute("SELECT 1")
                with query_db() as conn:
                    conn.execute("SELECT 1")
                return self.send_json(200, {"status": "ok", "database": "ok", "query_database": "ok"})
            except Exception:
                return self.send_json(503, {"status": "degraded", "database": "error"})
        if route.path == "/v1/secretary/brief":
            if not self.bearer_ok(QUERY_TOKEN):
                return self.send_json(401, {"error": "unauthorized"})
            try:
                params = parse_qs(route.query)
                brief = secretary_brief(params.get("limit", [20])[0])
                if params.get("llm", ["false"])[0].lower() == "true":
                    brief["assistant"] = call_model(brief)
                return self.send_json(200, brief)
            except Exception as exc:
                return self.send_json(500, {"error": str(exc)[:500]})
        return self.send_json(404, {"error": "not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/v1/events/test":
            return self.send_json(404, {"error": "not found"})
        if not self.bearer_ok(INGEST_TOKEN):
            return self.send_json(401, {"error": "unauthorized"})
        try:
            return self.send_json(200, upsert_test_message(self.read_json()))
        except ValueError as exc:
            return self.send_json(400, {"error": str(exc)})
        except Exception:
            return self.send_json(500, {"error": "database write failed"})


if __name__ == "__main__":
    host = os.environ.get("ASSISTHUB_HOST", "127.0.0.1")
    port = int(os.environ.get("ASSISTHUB_PORT", "8787"))
    ThreadingHTTPServer((host, port), Handler).serve_forever()
