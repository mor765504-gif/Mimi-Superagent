"""Share Intake: one shared ChatGPT link -> Markdown snapshot -> proposals -> confirmed writes.

create(url)
  1. check the link (allowlist), fetch and convert it          -> failure: say why, no snapshot
  2. store the Markdown once; sign a 60-minute download link    -> download card goes out first
  3. the analyzer reads those same bytes (hash checked)         -> proposals card, or "analysis failed"
     A conversion that succeeded stays a success when the analysis fails.
apply(snapshot_id, proposal_set_hash, proposal_ids)
  Only after the user confirmed. The set must be the one shown (hash), unexpired and
  unmodified on disk. Each chosen proposal becomes one existing Core command with
  request_key share-intake:<snapshot>:<proposal>, so a second confirmation creates nothing.
  Every line of the answer comes from a Core receipt.

Channels: the same service answers more than one Lark window. "secretary" is 秘秘's chat
(her app); "link" is the dedicated 「转链接」 bot (its own app). A snapshot remembers the
channel it came from, so its cards, and the result that replaces them, go back to the
window where the link was sent, and the buttons are answered by that window's bot.

What Hermes gets back is metadata, the link, proposal summaries and receipts -- never the
Markdown itself.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from assisthub_core.core_protocol import CoreError, CoreUnavailable

from . import analyzer, cards, contracts, extractor, signer
from .cache import SnapshotMissing, SnapshotStore

FAIL_WORDS = {
    "invalid_url": "这不是一个 ChatGPT 分享链接（只支持 https://chatgpt.com/share/…）。",
    "deleted": "这个分享链接没能读取：对话已删除或链接已失效。",
    "private": "这个分享链接没能读取：它不是公开分享，或者 ChatGPT 拒绝了访问。",
    "rate_limited": "这个分享链接没能读取：ChatGPT 暂时限流了，稍后再发一次。",
    "network_error": "这个分享链接没能读取：网络出错了。",
    "unsupported_page": "这个分享链接没能读取：页面里找不到能识别的对话内容。",
}
HEALTH_COMPONENT = "share-intake"
DEFAULT_CHANNEL = "secretary"
# said by 秘秘 when a link reaches her although the dedicated window exists
LINK_WINDOW_HINT = "下次可以直接把分享链接发给「转链接」，那边专门处理这类链接。"


def _now():
    return datetime.now(timezone.utc)


def url_hash(url):
    return "sha256:" + hashlib.sha256(url.encode("utf-8")).hexdigest()


class ShareIntake:
    """channels: {name: (lark client, chat_id)}; a missing or unconfigured channel just
    means no cards are delivered there (Hermes then writes the answer itself)."""

    def __init__(self, store, secret, public_base, core, chat=None, channels=None,
                 fetch=extractor.fetch_share, proxy=None, now=_now):
        self.store, self.secret, self.public_base = store, secret, public_base
        self.core, self.chat = core, chat
        self.channels = {k: v for k, v in (channels or {}).items() if v and v[0] and v[1]}
        self._fetch, self._proxy, self._now = fetch, proxy, now
        self._health = ("healthy", "no_gc_yet", "running, first gc pending")

    # ---- delivery ---------------------------------------------------------------
    def _send(self, channel, card, uuid):
        lark, chat_id = self.channels.get(channel, (None, None))
        if not lark:
            return None
        try:
            return lark.send_card(chat_id, card, uuid)
        except Exception:  # noqa: BLE001 - a card that did not go out is reported, not fatal
            return None

    def _replace(self, channel, message_id, card):
        lark, _ = self.channels.get(channel, (None, None))
        if not (lark and message_id):
            return False
        try:
            lark.update_card(message_id, card)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _record_usage(self, usage):
        try:
            self.core.record_usage(usage)
        except Exception:  # noqa: BLE001 - the ledger must never break the analysis
            pass

    # ---- create -----------------------------------------------------------------
    def _live_duplicate(self, source_hash, content_sha256, now):
        """A snapshot of the same share with the same content, still alive: reuse it
        rather than analysing (and paying for) the same conversation twice."""
        if not self.store.root.is_dir():
            return None
        for path in self.store.root.iterdir():
            try:
                meta = self.store.read_json(path.name, "meta.json")
            except (SnapshotMissing, ValueError, OSError):
                continue
            if meta.get("source_url_hash") == source_hash and meta.get("content_sha256") == content_sha256 \
                    and not self.store.expired(meta, now) and meta.get("analysis_status") == "ready":
                return meta
        return None

    def create(self, url, channel=DEFAULT_CHANNEL):
        now = self._now()
        channel = channel or DEFAULT_CHANNEL
        try:
            url = extractor.check_share_url(url)
            html = self._fetch(url, self._proxy)
            conversation = extractor.parse_share_html(html)
        except extractor.ShareError as exc:
            return {"status": "failed", "reason": exc.reason, "message": FAIL_WORDS[exc.reason]}

        markdown = extractor.to_markdown(conversation).encode("utf-8")
        source_hash = url_hash(url)
        existing = self._live_duplicate(source_hash, hashlib.sha256(markdown).hexdigest(), now)
        if existing is not None:
            return self._result(dict(existing, channel=channel),
                                self.store.read_json(existing["snapshot_id"], "proposals.json"), now, reused=True)

        meta = self.store.create(markdown, {
            "source_type": "chatgpt_share", "source_url": url, "source_url_hash": source_hash,
            "title": conversation["title"], "display_filename": extractor.filename_for(conversation["title"]),
            "turns": len(conversation["turns"]), "analysis_status": "pending", "channel": channel}, now)
        snapshot_id = meta["snapshot_id"]
        link, exp = signer.download_url(self.public_base, self.secret, snapshot_id, now)
        download_msg = self._send(channel, cards.download_card(meta, link, exp), "si-dl-" + snapshot_id)

        pset, error = None, None
        if self.chat is None:
            error = "analyzer not configured"
        else:
            try:
                data, stored = self.store.markdown(snapshot_id)  # exactly the bytes the link serves
                pset = analyzer.analyze(self.chat, data, snapshot_id, stored["content_sha256"],
                                        now.astimezone(cards.LOCAL_TZ).date().isoformat(), self._record_usage)
            except (analyzer.AnalyzerError, SnapshotMissing, ValueError) as exc:
                error = str(exc)
        if pset is not None:
            self.store.write_json(snapshot_id, "proposals.json", pset)
            card = cards.proposals_card(pset)
        else:
            card = cards.analysis_failed_card()
        proposals_msg = self._send(channel, card, "si-pr-" + snapshot_id)
        meta = self.store.update_meta(snapshot_id, analysis_status="ready" if pset else "failed",
                                      analysis_error=error, download_message_id=download_msg,
                                      proposals_message_id=proposals_msg)
        return self._result(meta, pset, now, link=link, exp=exp)

    def _result(self, meta, pset, now, link=None, exp=None, reused=False):
        channel = meta.get("channel") or DEFAULT_CHANNEL
        receipts = [meta.get("download_message_id"), meta.get("proposals_message_id")]
        if link is None:  # a reused snapshot gets a fresh link and its cards again, in this window
            link, exp = signer.download_url(self.public_base, self.secret, meta["snapshot_id"], now)
            receipts = [self._send(channel, cards.download_card(meta, link, exp),
                                   "si-dl-%s-%d" % (meta["snapshot_id"], exp))]
            if pset is not None:
                message_id = self._send(channel, cards.proposals_card(pset),
                                        "si-pr-%s-%d" % (meta["snapshot_id"], exp))
                receipts.append(message_id)
                if message_id:
                    self.store.update_meta(meta["snapshot_id"], proposals_message_id=message_id, channel=channel)
        out = {"status": "ok", "reused_earlier_snapshot": reused,
               "snapshot": {"snapshot_id": meta["snapshot_id"], "title": meta["title"],
                            "filename": meta["display_filename"], "size_bytes": meta["size_bytes"],
                            "content_sha256": meta["content_sha256"], "download_url": link,
                            "download_expires_at": datetime.fromtimestamp(exp, timezone.utc).isoformat()},
               "cards_delivered": all(receipts)}
        if channel == DEFAULT_CHANNEL and "link" in self.channels:
            out["hint"] = LINK_WINDOW_HINT
        if pset is None:
            out["analysis"] = {"status": "failed",
                               "message": "内容判断这一步失败了，所以没有生成任何待办或近况建议。"}
            return out
        out["analysis"] = {
            "status": "ok" if pset["proposals"] else "empty",
            "proposal_set_hash": pset["proposal_set_hash"],
            "recommended_ids": [p["proposal_id"] for p in pset["proposals"] if p["recommended"]],
            "proposals": [{k: p.get(k) for k in ("proposal_id", "type", "title", "summary", "recommended",
                                                  "explicitness", "evidence", "due", "starts_at", "counterparty")}
                          for p in pset["proposals"]],
            "more_low_priority": pset.get("dropped_count", 0)}
        return out

    # ---- apply ------------------------------------------------------------------
    def _load_set(self, snapshot_id, proposal_set_hash, now):
        try:
            meta = self.store.read_json(snapshot_id, "meta.json")
            pset = self.store.read_json(snapshot_id, "proposals.json")
        except SnapshotMissing:
            return None, None, "expired"  # gone after 24 h, or never existed
        if self.store.expired(meta, now):
            return None, None, "expired"
        if contracts.proposal_set_hash(pset) != pset.get("proposal_set_hash"):
            return None, None, "modified"
        if proposal_set_hash != pset["proposal_set_hash"]:
            return None, None, "hash_mismatch"
        return meta, pset, None

    REFUSALS = {"expired": "这批建议已经过期（超过 24 小时），需要的话请重新分享链接。",
                "modified": "这批建议在服务器上被改动过，为安全起见没有写入任何内容。",
                "hash_mismatch": "确认的内容和我给出的建议对不上，没有写入任何内容。请按最新的卡片确认。",
                "unknown_ids": "有些编号不在这批建议里，没有写入任何内容。",
                "not_applicable": "选中的事项里有不能写入的（例如没有明确时间的日程），没有写入任何内容。"}

    def apply(self, snapshot_id, proposal_set_hash, proposal_ids=None):
        now = self._now()
        meta, pset, refusal = self._load_set(snapshot_id, proposal_set_hash, now)
        if refusal:
            return {"status": "refused", "reason": refusal, "message": self.REFUSALS[refusal], "results": []}
        by_id = {p["proposal_id"]: p for p in pset["proposals"]}
        ids = list(proposal_ids) if proposal_ids else [p["proposal_id"] for p in pset["proposals"] if p["recommended"]]
        if any(i not in by_id for i in ids):
            return {"status": "refused", "reason": "unknown_ids", "message": self.REFUSALS["unknown_ids"], "results": []}
        if any(not by_id[i]["applicable"] for i in ids):
            return {"status": "refused", "reason": "not_applicable", "message": self.REFUSALS["not_applicable"],
                    "results": []}
        if not ids:
            return {"status": "ok", "message": "没有选中任何事项，所以什么都没有写入。", "results": []}

        results = []
        for pid in ids:
            p = by_id[pid]
            tool, args = contracts.core_write(p, snapshot_id)
            results.append(dict(self._write(tool, args), proposal_id=pid, title=p["title"], type=p["type"]))
        applied = {}
        try:
            applied = self.store.read_json(snapshot_id, "applied.json")
        except SnapshotMissing:
            pass
        for r in results:
            applied[r["proposal_id"]] = {"outcome": r["outcome"], "at": now.isoformat(), "core_id": r.get("core_id")}
        self.store.write_json(snapshot_id, "applied.json", applied)
        self._replace(meta.get("channel") or DEFAULT_CHANNEL, meta.get("proposals_message_id"),
                      cards.result_card(results))

        ok = [r for r in results if r["outcome"] != "failed"]
        status = "ok" if len(ok) == len(results) else ("partial" if ok else "failed")
        return {"status": status, "results": [{k: r.get(k) for k in ("proposal_id", "title", "type", "outcome",
                                                                     "detail", "core_id")} for r in results]}

    def _write(self, tool, args):
        """One Core command -> {"outcome": created|duplicate|failed, "detail", "core_id"}."""
        try:
            resp = self.core.tool(tool, args)
        except CoreUnavailable:
            return {"outcome": "failed", "detail": "Core 暂时不可用"}
        except CoreError as exc:
            return {"outcome": "failed", "detail": "Core 拒绝了请求（%s）" % exc.code}
        if resp["status"] != "ok":
            return {"outcome": "failed", "detail": resp.get("error") or resp["status"]}
        receipt = resp["data"] or {}
        obj = next((receipt[k] for k in ("task", "waiting", "event", "context") if receipt.get(k)), None) or {}
        core_id = obj.get("task_id") or obj.get("waiting_id") or obj.get("event_id") or obj.get("context_id")
        if receipt.get("applied"):
            return {"outcome": "created", "detail": None, "core_id": core_id}
        if receipt.get("reason") in ("already_recorded", "duplicate_within_window", "unchanged"):
            return {"outcome": "duplicate", "detail": receipt["reason"], "core_id": core_id}
        return {"outcome": "failed", "detail": receipt.get("reason") or "not applied", "core_id": core_id}

    def dismiss(self, snapshot_id, proposal_set_hash):
        now = self._now()
        meta, _pset, refusal = self._load_set(snapshot_id, proposal_set_hash, now)
        if refusal:
            return {"status": "refused", "reason": refusal, "message": self.REFUSALS[refusal]}
        self.store.update_meta(snapshot_id, dismissed_at=now.isoformat())
        self._replace(meta.get("channel") or DEFAULT_CHANNEL, meta.get("proposals_message_id"),
                      cards.dismissed_card())
        return {"status": "ok", "message": "已忽略，这次什么都没有记录。"}

    # ---- upkeep -----------------------------------------------------------------
    def gc(self):
        """Delete expired snapshots; a deletion that fails degrades this adapter's health
        (an optional component), it never turns Core red."""
        now = self._now()
        deleted, failed = self.store.gc(now)
        self._health = (("degraded", "gc_failed", "could not delete %d expired snapshot(s)" % len(failed)) if failed
                        else ("healthy", "ok", "gc ok, %d deleted" % deleted))
        self._report_health(now)
        return {"deleted": deleted, "failed": failed}

    def heartbeat(self):
        """Re-report the last GC outcome with a fresh timestamp: Core reads an observation older
        than 180 s as stale, and GC only runs hourly."""
        self._report_health(self._now())

    def _report_health(self, now):
        health, reason_code, summary = self._health
        observation = {"component_id": HEALTH_COMPONENT, "source": None, "observed_at": now.isoformat(),
                       "health": health, "reason_code": reason_code, "summary": summary}
        try:
            self.core.report_health([observation])
        except Exception:  # noqa: BLE001 - health reporting is best effort
            pass

def build(env, core, channels=None):
    store = SnapshotStore(env["SHARE_INTAKE_ROOT"])
    secret = bytes.fromhex(env["SHARE_INTAKE_SIGNING_SECRET"])
    if len(secret) < 32:
        raise ValueError("SHARE_INTAKE_SIGNING_SECRET must be at least 32 bytes of hex")
    chat = None
    if env.get("DEEPSEEK_API_KEY") and env.get("SHARE_INTAKE_MODEL"):
        chat = analyzer.DeepSeekChat(env["DEEPSEEK_API_KEY"], env["SHARE_INTAKE_MODEL"], env.get("DEEPSEEK_BASE_URL"))
    return ShareIntake(store, secret, env["SHARE_INTAKE_PUBLIC_BASE"], core, chat=chat, channels=channels,
                       proxy=env.get("SHARE_INTAKE_HTTPS_PROXY") or None)
