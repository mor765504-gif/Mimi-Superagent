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
import threading
import time
from datetime import datetime, timezone

from assisthub_core.core_protocol import CoreError, CoreUnavailable
from assisthub_core.contracts import ContractError, validate_tool_response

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
    """channels: {name: (Lark client or Notifier, target)}; a missing channel means
    no cards are delivered there (Hermes then writes the answer itself)."""

    def __init__(self, store, secret, public_base, core, chat=None, channels=None,
                 fetch=extractor.fetch_share, proxy=None, now=_now, link_host=None, *, revocation_query=None,
                 authority=None):
        self.store, self.secret, self.public_base = store, secret, public_base
        self.core, self.chat = core, chat
        self.channels = {k: v for k, v in (channels or {}).items() if v and v[0] and v[1]}
        self._fetch, self._proxy, self._now = fetch, proxy, now
        self.revocation_query = revocation_query
        self.authority = authority
        self._health = ("healthy", "no_gc_yet", "running, first gc pending")
        # The threaded daemon shares this instance. Serialize the entire apply
        # read/validate/Core/persist sequence, including the store's fixed temp
        # filename. Different snapshots also queue; no keyed-lock lifecycle.
        self._apply_lock = threading.Lock()
        self.link_host = link_host
        self._link_lock = threading.Lock()

    def manual_selection(self, selection, *, authority=None):
        """Host-only typed evidence selection; no import, publication or send.

        The caller supplies its dedicated current manual-authority adapter.
        This is intentionally separate from legacy proposal apply/read paths.
        """
        from .manual_selection import select_manual_evidence
        return select_manual_evidence(selection, authority=authority)

    # ---- delivery ---------------------------------------------------------------
    @staticmethod
    def _is_wecom(sender):
        from adapters.notify import WecomOutboxNotifier
        return isinstance(sender, WecomOutboxNotifier)

    @staticmethod
    def _card_markdown(card):
        title = card.get("header", {}).get("title", {}).get("content", "")
        lines = [title] if title else []
        for element in card.get("elements", []):
            if element.get("tag") == "markdown" and element.get("content"):
                lines.append(element["content"])
        return "\n\n".join(lines)

    def _send_proposals(self, channel, pset, uuid, *, release=None):
        sender, target = self.channels.get(channel, (None, None))
        if not sender:
            return None
        if not self._is_wecom(sender):
            return self._send(channel, cards.proposals_card(pset), uuid)
        if release is not None:
            sender = sender.with_release(*release)
        from deploy.hermes.wecom_cards import share_card
        try:
            try:
                companion, card = share_card(pset)
            except ValueError:
                return sender.send_markdown("方案太长，无法做成卡片，请回复 确认/调整/忽略",
                                            to=target, dedupe_key=uuid + ":text")
            companion_id = sender.send_markdown(companion, to=target, dedupe_key=uuid + ":companion")
            if not isinstance(companion_id, str) or not companion_id.strip():
                return None
            return sender.send_card(card, to=target, dedupe_key=uuid + ":card", after=companion_id)
        except Exception:  # noqa: BLE001 - notification failure does not undo saved analysis
            return None

    def _send(self, channel, card, uuid, *, release=None):
        sender, target = self.channels.get(channel, (None, None))
        if not sender:
            return None
        try:
            if self._is_wecom(sender):
                if release is not None:
                    sender = sender.with_release(*release)
                return sender.send_markdown(self._card_markdown(card), to=target, dedupe_key=uuid)
            return sender.send_card(target, card, uuid)
        except Exception:  # noqa: BLE001 - a card that did not go out is reported, not fatal
            return None

    def _publish(self, channel, card, snapshot_id, request_uuid, *, pset=None):
        """Use LinkHost's canonical dispatch with the service's exact authority.

        Standalone intake opens the same canonical journal path as daemon
        assembly. A composed intake must share that assembly's authority and
        journal. No receipt or metadata field can grant dispatch permission.
        """
        from types import SimpleNamespace
        from .link_host import LinkHost
        from .release_authority import ShareReceiptJournal, ShareReleaseAuthority

        try:
            if (self.authority is None or self.authority.store is not self.store
                    or self.authority.channels[channel] != self.channels[channel][1]):
                raise PermissionError('current_release_authority_unavailable')
            if self.link_host is not None:
                if self.link_host.release_authority is not self.authority:
                    raise PermissionError('delivery_authority_mismatch')
                journal = self.link_host.receipt_journal
            else:
                if not isinstance(self.authority, ShareReleaseAuthority):
                    raise PermissionError('canonical_receipt_journal_required')
                journal = ShareReceiptJournal(self.store.root.parent / 'receipts')
            ports = SimpleNamespace(release_authority=self.authority, receipt_journal=journal)
            # Bind only trusted local values; model/query input cannot provide
            # a callback, destination or request key.
            dispatch = (None if pset is None else
                        lambda **kwargs: self._send_proposals(channel, pset, request_uuid, **kwargs))
            plan = LinkHost._deliver(ports, self, channel, card, snapshot_id,
                                     request_uuid, dispatch=dispatch)
            if plan['action'] == 'report_confirmed':
                return plan['receipt']['receipt_id']
        except Exception:
            pass  # No fallback send: missing/unknown authority or journal closes publication.
        return None

    def _replace(self, channel, message_id, card):
        sender, target = self.channels.get(channel, (None, None))
        if not (sender and message_id):
            return False
        try:
            if self._is_wecom(sender):
                if not sender.send_markdown(self._card_markdown(card), to=target,
                                            dedupe_key="si-update-" + message_id):
                    return False
            else:
                sender.update_card(message_id, card)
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

    def create(self, url, channel=DEFAULT_CHANNEL, *, requested_outputs=None):
        from .link_host import extract_url
        from adapters.link_intake.service import OUTPUTS
        if (requested_outputs is not None and (not isinstance(requested_outputs,list)
                or len(requested_outputs)>7 or any(type(x) is not str or x not in OUTPUTS for x in requested_outputs)
                or len(set(requested_outputs))!=len(requested_outputs))):
            return {'status':'failed','reason':'outputs_invalid','message':'转换输出类型无效，尚未调用平台。'}
        try:
            url = extract_url(url)
        except ValueError as exc:
            return {"status": "failed", "reason": str(exc), "message": "请发送一个链接；多个链接请分别发送。"}
        try:
            extractor.check_share_url(url)
        except extractor.ShareError:
            from .link_host import supported_url
            if not supported_url(url):
                return {"status": "failed", "reason": "invalid_url", "message": "这个链接尚无对应的平台工具。"}
            if self.link_host is None:
                return {"status": "unavailable", "reason": "link_host_unconfigured",
                        "message": "多平台转链接宿主未配置，尚未调用平台。"}
            if not self._link_lock.acquire(blocking=False):
                return {"status":"unavailable","reason":"link_busy","message":"另一个链接正在处理，请稍后再试。"}
            try:
                if requested_outputs:
                    return self.link_host.create(url,channel,self,requested_outputs=requested_outputs)
                return self.link_host.create(url, channel, self)
            finally:
                self._link_lock.release()
        if requested_outputs and requested_outputs!=['document']:
            return {'status':'needs_authorization','reason':'share_derivation_unconfigured',
                'message':'现有ChatGPT入口只转换可见对话Markdown；所请求的其他转换未配置，尚未调用模型。'}
        if self.link_host is not None:
            if not self._link_lock.acquire(blocking=False):
                return {'status':'unavailable','reason':'link_busy','message':'另一个链接正在处理，请稍后再试。'}
            try:
                return self._create_captured_share(url,channel or DEFAULT_CHANNEL)
            finally:
                self._link_lock.release()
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
        try:
            link, exp = self._download_url(snapshot_id, now)
        except Exception:
            return {"status": "refused", "reason": "current_release_authority_unavailable",
                    "message": "当前下载授权无法确认，暂时无法提供下载。", "cards_delivered": False}
        download_msg = self._publish(channel, cards.download_card(meta, link, exp),
                                     snapshot_id, "si-dl-" + snapshot_id)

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
        proposals_msg = self._publish(channel, card, snapshot_id, "si-pr-" + snapshot_id, pset=pset)
        meta = self.store.update_meta(snapshot_id, analysis_status="ready" if pset else "failed",
                                      analysis_error=error, download_message_id=download_msg,
                                      proposals_message_id=proposals_msg)
        return self._result(meta, pset, now, link=link, exp=exp)

    def _create_captured_share(self,url,channel):
        """Keep proposal/apply semantics over the exact Markdown returned by LinkHost."""
        deadline=time.monotonic()+210
        out=self.link_host.create(url,channel,self,requested_outputs=('document',),deadline=deadline)
        document=next((f for f in out.get('files',()) if f.get('mime')=='text/markdown'),None)
        if document is None:return out
        now=self._now()
        sid=document['snapshot_id']
        markdown,meta=self.store.markdown(sid)
        canonical=next((f.get('material_ref',{}).get('source_ref',{}).get('url')
                        for f in out['files'] if f.get('material_ref')),url) or url
        existing=self._live_duplicate(url_hash(canonical),meta['content_sha256'],now)
        if existing is not None:
            reused=self._result(dict(existing,channel=channel),
                self.store.read_json(existing['snapshot_id'],'proposals.json'),now,reused=True)
            out.update({k:v for k,v in reused.items() if k not in ('status','cards_delivered')})
            out['cards_delivered']=out.get('cards_delivered',False) and reused['cards_delivered']
            return out
        meta=self.store.update_meta(sid,source_type='chatgpt_share',source_url=canonical,source_url_hash=url_hash(canonical),
            turns=out.get('completeness',{}).get('text',{}).get('observed'),
            analysis_status='pending',download_message_id=document.get('delivery_message_id'))
        pset,error=None,None
        if self.chat is None:error='analyzer not configured'
        else:
            try:
                pset=analyzer.analyze(self.chat,markdown,sid,meta['content_sha256'],
                    now.astimezone(cards.LOCAL_TZ).date().isoformat(),self._record_usage,deadline=deadline)
            except (analyzer.AnalyzerError,SnapshotMissing,ValueError) as exc:error=str(exc)
        if pset is not None:self.store.write_json(sid,'proposals.json',pset)
        card=cards.proposals_card(pset) if pset else cards.analysis_failed_card()
        message_id=self._publish(channel,card,sid,'si-pr-'+sid,pset=pset)
        meta=self.store.update_meta(sid,analysis_status='ready' if pset else 'failed',
            analysis_error=error,proposals_message_id=message_id)
        result=self._result(meta,pset,now,link=document['download_url'],
            exp=int(datetime.fromisoformat(document['download_expires_at']).timestamp()))
        out.update({k:v for k,v in result.items() if k not in ('status','cards_delivered')})
        out['cards_delivered']=out.get('cards_delivered',False) and bool(message_id)
        return out

    def _download_url(self, snapshot_id, now):
        from copy import copy

        if self.authority is None:
            raise PermissionError('current_release_authority_unavailable')
        # Register and sign at the caller's single instant without changing the
        # shared authority clock used by concurrent HTTP requests.
        authority = copy(self.authority)
        authority.clock = lambda: now.timestamp()
        binding = authority.binding_for(snapshot_id, operation='download')
        from .delivery_recovery import require_current
        # Binding/signing establish identity only. Use the live authority clock
        # for permission, while registration and signing share the fixed instant.
        if authority.store is not self.store:
            raise PermissionError('download_authority_store_mismatch')
        require_current(self.authority, binding, operation='download', snapshot_id=snapshot_id)
        return signer.download_url(self.public_base, self.secret, snapshot_id, now)

    def _result(self, meta, pset, now, link=None, exp=None, reused=False):
        channel = meta.get("channel") or DEFAULT_CHANNEL
        receipts = [meta.get("download_message_id"), meta.get("proposals_message_id")]
        if link is None:  # Refresh the locator while preserving uncertain transport intents.
            try:
                link, exp = self._download_url(meta["snapshot_id"], now)
            except Exception:
                return {"status": "refused", "reason": "current_release_authority_unavailable",
                        "message": "当前下载授权无法确认，暂时无法提供下载。", "cards_delivered": False}
            sender = self.channels.get(channel, (None, None))[0]
            # A refreshed locator cannot turn a pending WeCom dispatch into a
            # new intent. Reconcile its original ids even after this window.
            suffix = '' if self._is_wecom(sender) else '-%d' % exp
            receipts = [self._publish(channel, cards.download_card(meta, link, exp), meta["snapshot_id"],
                                      "si-dl-" + meta["snapshot_id"] + suffix)]
            if pset is not None:
                message_id = self._publish(channel, cards.proposals_card(pset), meta["snapshot_id"],
                                           "si-pr-" + meta["snapshot_id"] + suffix, pset=pset)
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
                "not_applicable": "选中的事项里有不能写入的（例如没有明确时间的日程），没有写入任何内容。",
                "invalid_applied_receipt": "先前的写入回执无法核实，为安全起见没有重试任何内容。",
                "applied_receipt_mismatch": "确认的请求与先前写入回执不一致，没有重试任何内容。"}

    def apply(self, snapshot_id, proposal_set_hash, proposal_ids=None):
        with self._apply_lock:
            return self._apply(snapshot_id, proposal_set_hash, proposal_ids)

    def _apply(self, snapshot_id, proposal_set_hash, proposal_ids):
        now = self._now()
        meta, pset, refusal = self._load_set(snapshot_id, proposal_set_hash, now)
        if refusal:
            return {"status": "refused", "reason": refusal, "message": self.REFUSALS[refusal], "results": []}
        by_id = {p["proposal_id"]: p for p in pset["proposals"]}
        ids = (list(proposal_ids) if proposal_ids is not None else
               [p["proposal_id"] for p in pset["proposals"] if p["recommended"]])
        if any(i not in by_id for i in ids):
            return {"status": "refused", "reason": "unknown_ids", "message": self.REFUSALS["unknown_ids"], "results": []}
        if any(not by_id[i]["applicable"] for i in ids):
            return {"status": "refused", "reason": "not_applicable", "message": self.REFUSALS["not_applicable"],
                    "results": []}
        if not ids:
            return {"status": "ok", "message": "没有选中任何事项，所以什么都没有写入。", "results": []}

        applied = {}
        try:
            applied = self.store.read_json(snapshot_id, "applied.json")
        except SnapshotMissing:
            pass
        except (ValueError, OSError):
            return {"status": "refused", "reason": "invalid_applied_receipt",
                    "message": self.REFUSALS["invalid_applied_receipt"], "results": []}
        if not isinstance(applied, dict):
            return {"status": "refused", "reason": "invalid_applied_receipt",
                    "message": self.REFUSALS["invalid_applied_receipt"], "results": []}

        # Check every selected binding before making any effects. A valid receipt
        # proves this exact request, not merely the per-proposal request_key.
        requests = {}
        for pid in ids:
            tool, args = contracts.core_write(by_id[pid], snapshot_id)
            request = {"snapshot_id": snapshot_id, "proposal_set_hash": proposal_set_hash,
                       "tool": tool, "args": args}
            requests[pid] = request
            if pid not in applied:
                continue
            previous = applied[pid]
            refusal = None
            if not self._valid_applied(previous):
                refusal = "invalid_applied_receipt"
            elif previous["request"] != request:
                refusal = "applied_receipt_mismatch"
            if refusal:
                return {"status": "refused", "reason": refusal, "message": self.REFUSALS[refusal], "results": []}

        results = []
        for pid in ids:
            p, request, previous = by_id[pid], requests[pid], applied.get(pid)
            if previous and previous["outcome"] in ("created", "duplicate"):
                result = {"outcome": "duplicate", "detail": "already_recorded", "core_id": previous["core_id"]}
            else:
                result = self._write(request["tool"], request["args"])
                record = dict(result, at=now.isoformat(), request=request)
                if previous:
                    # Keep known failed attempts when a subsequent attempt succeeds.
                    record["failures"] = previous.get("failures", []) + [
                        {k: v for k, v in previous.items() if k != "failures"}]
                applied[pid] = record
                # A later batch failure must not erase earlier Core receipts.
                self.store.write_json(snapshot_id, "applied.json", applied)
            results.append(dict(result, proposal_id=pid, title=p["title"], type=p["type"]))
        self._replace(meta.get("channel") or DEFAULT_CHANNEL, meta.get("proposals_message_id"),
                      cards.result_card(results))

        ok = [r for r in results if r["outcome"] != "failed"]
        status = "ok" if len(ok) == len(results) else ("partial" if ok else "failed")
        return {"status": status, "results": [{k: r.get(k) for k in ("proposal_id", "title", "type", "outcome",
                                                                     "detail", "core_id")} for r in results]}

    @staticmethod
    def _receipt_result(tool, resp):
        """Only an explicit Core result with the expected object id proves success."""
        if not isinstance(resp, dict):
            return {"outcome": "failed", "detail": "invalid Core receipt", "core_id": None}
        try:
            validate_tool_response(resp)
        except (ContractError, TypeError, ValueError):
            return {"outcome": "failed", "detail": "invalid Core receipt", "core_id": None}
        if resp.get("tool") != tool:
            return {"outcome": "failed", "detail": "invalid Core receipt", "core_id": None}
        if resp.get("status") != "ok":
            return {"outcome": "failed", "detail": resp.get("error") or resp.get("status") or "invalid Core receipt",
                    "core_id": None}
        receipt = resp.get("data")
        if not isinstance(receipt, dict):
            return {"outcome": "failed", "detail": "invalid Core receipt", "core_id": None}
        kind = {"record_task": "task", "record_waiting": "waiting", "record_event": "event",
                "upsert_context": "context"}.get(tool)
        obj = receipt.get(kind)
        core_id = obj.get(kind + "_id") if kind and isinstance(obj, dict) else None
        if not isinstance(core_id, str) or not core_id.strip():
            return {"outcome": "failed", "detail": receipt.get("reason") or "invalid Core receipt", "core_id": None}
        if receipt.get("applied") is True and receipt.get("reason") is None:
            return {"outcome": "created", "detail": None, "core_id": core_id}
        if receipt.get("applied") is False and receipt.get("reason") in (
                "already_recorded", "duplicate_within_window", "unchanged"):
            return {"outcome": "duplicate", "detail": receipt["reason"], "core_id": core_id}
        return {"outcome": "failed", "detail": receipt.get("reason") or "not applied", "core_id": core_id}

    def _valid_applied(self, record):
        if not isinstance(record, dict) or not isinstance(record.get("request"), dict):
            return False
        request = record["request"]
        if set(request) != {"snapshot_id", "proposal_set_hash", "tool", "args"} or \
                not isinstance(request["args"], dict) or not isinstance(request["tool"], str):
            return False
        if not isinstance(record.get("at"), str) or "core_receipt" not in record:
            return False
        failures = record.get("failures", [])
        if not isinstance(failures, list) or any(
                not isinstance(f, dict) or "failures" in f or f.get("outcome") != "failed" or
                f.get("request") != request or not self._valid_applied(f) for f in failures):
            return False
        if record["core_receipt"] is None:
            return record.get("outcome") == "failed" and bool(record.get("detail")) and not record.get("core_id")
        expected = self._receipt_result(request["tool"], record["core_receipt"])
        return all(record.get(k) == expected[k] for k in ("outcome", "detail", "core_id"))

    def _write(self, tool, args):
        """Keep the original Core response alongside the result used by the card."""
        try:
            resp = self.core.tool(tool, args)
        except CoreUnavailable:
            return {"outcome": "failed", "detail": "Core 暂时不可用", "core_id": None, "core_receipt": None}
        except CoreError as exc:
            return {"outcome": "failed", "detail": "Core 拒绝了请求（%s）" % exc.code,
                    "core_id": None, "core_receipt": None}
        return dict(self._receipt_result(tool, resp), core_receipt=resp)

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
        deleted, failed = result = self.store.gc(now, revocation_query=self.revocation_query)
        if failed:
            self._health = ("degraded", "gc_failed", "could not delete %d snapshot(s)" % len(failed))
        elif result.revocation_unwired:
            self._health = ("degraded", "gc_revocation_unwired",
                            "gc ok, %d deleted; revocation_query_missing=1" % deleted)
        elif result.coverage_gaps:
            self._health = ("healthy", "gc_coverage_gap", result.coverage_summary)
        else:
            self._health = ("healthy", "ok", "gc ok, %d deleted" % deleted)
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
    from .link_host import build_link_host
    return ShareIntake(store, secret, env["SHARE_INTAKE_PUBLIC_BASE"], core, chat=chat, channels=channels,
                       proxy=env.get("SHARE_INTAKE_HTTPS_PROXY") or None, link_host=build_link_host(env, store))
