import crypto from "node:crypto";
import fs from "node:fs/promises";
import process from "node:process";
import qrcode from "qrcode-terminal";
import pino from "pino";
import pkg from "pg";
import makeWASocket, {
  DisconnectReason,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} from "@whiskeysockets/baileys";

const { Pool } = pkg;
const pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 3 });
// Lean Core spool append, flag-guarded: loaded only when ASSISTHUB_SPOOL_DIR is
// set, so the default (Postgres-only) image never needs adapters/ on disk.
// See adapters/spool-node/spool.mjs and adapters/spool/spool.py.
const spoolDir = process.env.ASSISTHUB_SPOOL_DIR || null;
const spoolModule = spoolDir
  ? import(new URL("../../../adapters/spool-node/spool.mjs", import.meta.url).href)
  : null;
// Keep a load failure from crashing the process; it surfaces (and is logged)
// at the first append instead.
spoolModule?.catch(() => {});
const allowedChats = new Set(
  (process.env.WA_ALLOWLIST_IDS || "")
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean),
);
const statePath = process.env.WA_HEALTH_PATH || "/data/health.json";
const logger = pino({ level: process.env.LOG_LEVEL || "warn" });

async function health(status, detail = {}) {
  const value = { status, at: new Date().toISOString(), ...detail };
  await fs.writeFile(statePath + ".tmp", JSON.stringify(value));
  await fs.rename(statePath + ".tmp", statePath);
}

function messageText(message) {
  const body = message.message || {};
  return (
    body.conversation ||
    body.extendedTextMessage?.text ||
    body.imageMessage?.caption ||
    body.videoMessage?.caption ||
    ""
  );
}

async function ensureSource(db) {
  const result = await db.query(
    `INSERT INTO sources(kind, account_label, external_account_id)
     VALUES ('whatsapp', 'primary-web', 'primary-web')
     ON CONFLICT(kind, account_label) DO UPDATE SET enabled = true
     RETURNING id`,
  );
  return result.rows[0].id;
}

async function discoverCourseGroups(socket) {
  const groups = await socket.groupFetchAllParticipating();
  const db = await pool.connect();
  try {
    await db.query("BEGIN");
    const sourceId = await ensureSource(db);
    const courseResult = await db.query(
      `SELECT name FROM courses c
       JOIN sources s ON s.id = c.source_id
       WHERE s.kind = 'moodle' AND s.enabled = true`,
    );
    const courseCodes = new Set(
      courseResult.rows.flatMap(({ name }) => (name.toUpperCase().match(/\b[A-Z]{3,4}\d{4}\b/g) || [])),
    );
    let matched = 0;
    for (const [jid, metadata] of Object.entries(groups)) {
      const subject = metadata.subject || jid;
      const upper = subject.toUpperCase();
      const allowlisted = [...courseCodes].some((code) => upper.includes(code));
      if (allowlisted) {
        allowedChats.add(jid);
        matched += 1;
      }
      await db.query(
        `INSERT INTO wa_chats(source_id, external_chat_id, name, chat_type, allowlisted)
         VALUES ($1, $2, $3, 'group', $4)
         ON CONFLICT(source_id, external_chat_id) DO UPDATE SET
           name = EXCLUDED.name,
           allowlisted = wa_chats.allowlisted OR EXCLUDED.allowlisted`,
        [sourceId, jid, subject, allowlisted],
      );
    }
    await db.query("COMMIT");
    return { discoveredGroups: Object.keys(groups).length, matchedCourseGroups: matched };
  } catch (error) {
    await db.query("ROLLBACK");
    throw error;
  } finally {
    db.release();
  }
}

async function storeMessage(message) {
  const jid = message.key.remoteJid;
  if (!jid || message.key.fromMe || !allowedChats.has(jid)) return;
  const db = await pool.connect();
  try {
    await db.query("BEGIN");
    const sourceId = await ensureSource(db);
    const chatResult = await db.query(
      `INSERT INTO wa_chats(source_id, external_chat_id, name, chat_type, allowlisted)
       VALUES ($1, $2, $3, $4, true)
       ON CONFLICT(source_id, external_chat_id)
       DO UPDATE SET name = EXCLUDED.name, allowlisted = true
       RETURNING id`,
      [sourceId, jid, jid, jid.endsWith("@g.us") ? "group" : "direct"],
    );
    const text = messageText(message);
    const hash = crypto.createHash("sha256").update(text).digest("hex");
    const timestamp = Number(message.messageTimestamp || 0);
    await db.query(
      `INSERT INTO wa_messages(
         source_id, chat_id, external_message_id, sender_external_id,
         sender_name, sent_at, text_body, content_hash, raw_json)
       VALUES ($1,$2,$3,$4,$5,to_timestamp($6),$7,$8,$9)
       ON CONFLICT(source_id, external_message_id) DO NOTHING`,
      [
        sourceId,
        chatResult.rows[0].id,
        message.key.id,
        message.key.participant || jid,
        message.pushName || null,
        timestamp,
        text,
        hash,
        JSON.stringify({ type: Object.keys(message.message || {})[0] || "unknown", hasMedia: !text }),
      ],
    );
    await db.query("COMMIT");
    if (spoolDir) {
      try {
        const { appendEnvelope, makeEnvelope } = await spoolModule;
        const envelope = makeEnvelope({
          source: "whatsapp",
          sourceEventId: `${jid}:${message.key.id}`,
          kind: "message",
          payload: {
            chat_jid: jid,
            external_message_id: message.key.id,
            sender_external_id: message.key.participant || jid,
            sender_name: message.pushName || null,
            text_body: text,
            message_type: Object.keys(message.message || {})[0] || "unknown",
            has_media: !text,
          },
          observedAt: new Date().toISOString(),
          occurredAt: timestamp ? new Date(timestamp * 1000).toISOString() : null,
        });
        await appendEnvelope(spoolDir, "whatsapp", envelope);
      } catch (spoolError) {
        logger.error({ err: spoolError }, "spool_append_failed");
      }
    }
    await health("ready", { lastMessageAt: new Date().toISOString() });
  } catch (error) {
    await db.query("ROLLBACK");
    await health("degraded", { reason: "database_write_failed" });
    logger.error({ err: error }, "database_write_failed");
  } finally {
    db.release();
  }
}

async function connect() {
  let heartbeat;
  const { state, saveCreds } = await useMultiFileAuthState("/data/auth");
  const { version } = await fetchLatestBaileysVersion();
  const socket = makeWASocket({
    auth: state,
    version,
    logger,
    markOnlineOnConnect: false,
    syncFullHistory: false,
    generateHighQualityLinkPreview: false,
  });

  socket.ev.on("creds.update", saveCreds);
  socket.ev.on("messages.upsert", ({ messages }) => {
    for (const message of messages) storeMessage(message);
  });
  socket.ev.on("connection.update", async ({ connection, lastDisconnect, qr }) => {
    if (qr) {
      await health("awaiting_qr", { allowlistedChats: allowedChats.size });
      await fs.writeFile(process.env.WA_QR_PATH || "/data/whatsapp-qr.txt", qr, { mode: 0o600 });
      console.log("Scan this QR from WhatsApp > Linked devices:");
      qrcode.generate(qr, { small: true });
    }
    if (connection === "open") {
      await fs.rm(process.env.WA_QR_PATH || "/data/whatsapp-qr.txt", { force: true });
      await pool.query("SELECT 1");
      const discovery = await discoverCourseGroups(socket);
      await health("ready", { allowlistedChats: allowedChats.size, ...discovery });
      clearInterval(heartbeat);
      heartbeat = setInterval(() => health("ready", { allowlistedChats: allowedChats.size }), 5 * 60_000);
      console.log(`collector_ready allowlisted_chats=${allowedChats.size}`);
    }
    if (connection === "close") {
      clearInterval(heartbeat);
      const status = lastDisconnect?.error?.output?.statusCode;
      if (status === DisconnectReason.loggedOut) {
        await health("auth_failure");
        process.exit(1);
      }
      await health("reconnecting", { reason: String(status || "unknown") });
      setTimeout(connect, 5000);
    }
  });
}

await health("starting", { allowlistedChats: allowedChats.size });
await connect();
