"""whatsapp message -> ingest envelope.

Field assumptions are taken from the actual INSERT bound in
``vps/opt-assisthub/collector/collector.mjs``'s ``storeMessage()``::

    INSERT INTO wa_messages(
       source_id, chat_id, external_message_id, sender_external_id,
       sender_name, sent_at, text_body, content_hash, raw_json)

``chat_id``/``source_id`` are collector-local foreign keys into Postgres and
have no meaning outside that process, so they are not part of the envelope.
The Baileys chat JID (``message.key.remoteJid``) and message id
(``message.key.id``) are what is globally stable, hence
``source_event_id = chat_jid + ":" + external_message_id`` per the brief.
``sent_at`` is Baileys' epoch-seconds ``messageTimestamp``, already converted
by the caller (collector or a replay tool) to a tz-aware ISO-8601 string
before this function ever sees the row -- this module does no time parsing.
"""
from assisthub_core import contracts


def map_whatsapp_message(row, observed_at, occurred_at=None):
    """row: {chat_jid, external_message_id, sender_external_id, sender_name,
    text_body, sent_at, message_type, has_media}. Extra keys are ignored."""
    source_event_id = "%s:%s" % (row["chat_jid"], row["external_message_id"])
    payload = {
        "chat_jid": row["chat_jid"],
        "external_message_id": row["external_message_id"],
        "sender_external_id": row.get("sender_external_id"),
        "sender_name": row.get("sender_name"),
        "text_body": row.get("text_body", ""),
        "message_type": row.get("message_type"),
        "has_media": bool(row.get("has_media", False)),
    }
    if occurred_at is None:
        occurred_at = row.get("sent_at")  # null when unknown; never substitute observed_at
    return contracts.make_envelope(
        "whatsapp", source_event_id, "message", payload, observed_at, occurred_at=occurred_at
    )
