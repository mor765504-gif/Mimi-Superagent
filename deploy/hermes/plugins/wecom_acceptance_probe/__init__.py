"""Opt-in, one-shot owner-DM approval protocol probe. No execution capability.

The only live operation is the existing adapter's approval prompt. Decisions
terminate here as simulation data; this module never invokes an approval gate.
"""
import asyncio
import fcntl
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import threading
import time
import uuid

MARKER_NAME = "wecom-acceptance-probe.json"
RESULT_NAME = "wecom-acceptance-probe-result.json"
WAIT_SECONDS = 600
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_MAX_FILE_BYTES = 65536


def _valid_id(value):
    return isinstance(value, str) and _RUN_ID.fullmatch(value) is not None


def _private_fd(path, *, create=False):
    """Refuse symlinks, devices/FIFOs, foreign owners and shared writable files.

    Keep the receipt inode locked for the entire attempt, including unload.
    NOFOLLOW + fstat avoid a pathname-only security check; NONBLOCK avoids FIFOs.
    """
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    if create:
        flags |= os.O_CREAT
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o022):
            raise ValueError("unsafe probe file")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # All subsequent writes retain 0600, including an existing receipt.
        os.fchmod(fd, 0o600)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read(fd):
    if os.fstat(fd).st_size > _MAX_FILE_BYTES:
        raise ValueError("oversized probe file")
    os.lseek(fd, 0, os.SEEK_SET)
    raw = os.read(fd, _MAX_FILE_BYTES + 1)
    if len(raw) > _MAX_FILE_BYTES:
        raise ValueError("oversized probe file")
    return json.loads(raw) if raw else None


def _write(fd, data):
    payload = (json.dumps(data, ensure_ascii=True, allow_nan=False) + "\n").encode()
    if len(payload) > _MAX_FILE_BYTES:
        raise ValueError("probe history full; retain receipt and audit manually")
    os.lseek(fd, 0, os.SEEK_SET)
    view = memoryview(payload)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("probe write failed")
        view = view[written:]
    os.ftruncate(fd, len(payload))
    os.fchmod(fd, 0o600)
    os.fsync(fd)


def _claim(home):
    """Persist replay protection BEFORE any runtime lookup or external send.

    Consumed marker plus retained receipt history survive plugin reload/process
    restart. A corrupt receipt fails closed; deleting it deliberately loses the
    cross-run history. No retries, recovery sends or arbitrary output paths.
    """
    marker_fd = receipt_fd = None
    try:
        marker_fd = _private_fd(home / MARKER_NAME)
        marker = _read(marker_fd)
        if (not isinstance(marker, dict)
                or set(marker) - {"run_id", "expires_at", "consumed"}
                or not _valid_id(marker.get("run_id"))
                or marker.get("consumed", False) is not False):
            return None
        expires = marker.get("expires_at")
        if (type(expires) not in (int, float) or not math.isfinite(expires)
                or expires <= time.time()):
            return None
        receipt_fd = _private_fd(home / RESULT_NAME, create=True)
        old = _read(receipt_fd)
        history = []
        if old is not None:
            if not isinstance(old, dict) or not _valid_id(old.get("run_id")):
                return None
            history = old.get("consumed_run_ids")
            if (not isinstance(history, list) or not all(_valid_id(r) for r in history)
                    or old["run_id"] not in history):
                return None
        run_id = marker["run_id"]
        if run_id in history:
            return None
        result = {
            "run_id": run_id, "request_id": uuid.uuid4().hex,
            "send_success": False, "resolved": False, "choice": None,
            "simulation_only": True, "real_executor_called": False,
            "status": "FAIL", "outcome": "claimed",
            "evidence_scope": "approval_protocol_simulation",
            "consumed_run_ids": [*history, run_id],
            "timestamps": {"claimed_at": time.time(), "send_started_at": None,
                           "sent_at": None, "resolved_at": None, "finished_at": None},
        }
        _write(receipt_fd, result)
        _write(marker_fd, {**marker, "consumed": True})
        service = _Probe(home, expires, receipt_fd, result)
        receipt_fd = None  # service now owns the descriptor and exclusive lock
        return service
    except (OSError, ValueError, TypeError, OverflowError):
        # Never print marker contents, secret values, card tokens or exceptions.
        return None
    finally:
        if marker_fd is not None:
            os.close(marker_fd)
        if receipt_fd is not None:
            os.close(receipt_fd)


class _Probe:
    def __init__(self, home, expires, receipt_fd, result):
        self.home, self.expires, self.fd, self.result = home, expires, receipt_fd, result
        self.started_monotonic = time.monotonic()
        self.session = "wecom-acceptance:" + result["run_id"]
        self.request_id = result["request_id"]
        self.stop_event = threading.Event()
        self.loop = self.task = self.adapter = self.entry = self.approval = None
        self.tokens = set()

    def finish(self, outcome):
        if self.fd is None:
            return
        self.result["outcome"] = outcome
        passed = (outcome == "resolved" and self.result["send_success"]
                  and self.result["resolved"] and self.result["choice"] in ("once", "deny"))
        self.result["status"] = "PASS" if passed else "FAIL"
        if not passed:
            self.result["resolved"], self.result["choice"] = False, None
        self.result["timestamps"]["finished_at"] = time.time()
        try:
            _write(self.fd, self.result)
        except (OSError, ValueError):
            # Best-effort fail-closed readback if a final write/fsync failed
            # after writing some bytes. Never retry the external send.
            self.result.update(status="FAIL", outcome="receipt_error", resolved=False, choice=None)
            try:
                _write(self.fd, self.result)
            except (OSError, ValueError):
                pass
        finally:
            os.close(self.fd)
            self.fd = None

    def stop(self):
        self.stop_event.set()
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._cancel)

    def _cancel(self):
        if self.task is not None and not self.task.done():
            self.task.cancel()

    def launch(self, ctx, module, runner):
        if self.stop_event.is_set():
            self.finish("unloaded")
            return
        coro = self.run(module, runner)
        try:
            self.task = ctx.spawn_task(coro, name="plugin:wecom_acceptance_probe")
            self.task.add_done_callback(self._done)
        except Exception:
            coro.close()
            self.finish("runtime_unavailable")

    def _done(self, task):
        # A task cancelled before its first step never enters run's finally.
        # Also consume any task exception without leaking its text to logging.
        cancelled = task.cancelled()
        if not cancelled:
            task.exception()
        if self.fd is not None:
            self.cleanup()
            self.finish("unloaded" if cancelled or self.stop_event.is_set() else "runtime_error")

    def cleanup(self):
        # The lock protects only our identity-based queue removal. Never call
        # unregister_gateway_notify/clear_session or settle another entry.
        if self.approval is not None and self.entry is not None:
            with self.approval._lock:
                queue = self.approval._gateway_queues.get(self.session, [])
                if self.entry in queue:
                    queue.remove(self.entry)
                    if not queue:
                        self.approval._gateway_queues.pop(self.session, None)
                self.entry.cancelled = "acceptance probe finished"
                self.entry.event.set()
        if self.adapter is not None:
            cards = self.adapter._wecom_approval_cards
            for token, state in list(cards.items()):
                if (isinstance(state, dict) and state.get("session_key") == self.session
                        and state.get("request_id") == self.request_id):
                    self.tokens.add(token)
                    cards.pop(token, None)
            claims = getattr(self.adapter, "_wecom_card_claims", {})
            for claim in list(claims):
                if isinstance(claim, tuple) and len(claim) == 3 and claim[2] in self.tokens:
                    claims.pop(claim, None)

    async def run(self, module, runner):
        outcome = "runtime_error"
        try:
            now = time.time()
            budget = min(WAIT_SECONDS - (time.monotonic() - self.started_monotonic),
                         self.expires - now)
            self.deadline = asyncio.get_running_loop().time() + max(budget, 0)
            if budget <= 0:
                outcome = "expired"
            else:
                outcome = await asyncio.wait_for(self.roundtrip(module, runner), timeout=budget)
        except asyncio.TimeoutError:
            outcome = "timeout"
        except asyncio.CancelledError:
            outcome = "unloaded"
        except Exception:
            # No raw exception or remote SendResult.error enters logs/receipt.
            outcome = "runtime_error"
        finally:
            self.cleanup()
            self.finish("unloaded" if self.stop_event.is_set() else outcome)

    async def roundtrip(self, module, runner):
        if asyncio.get_running_loop() is not self.loop:
            return "runtime_unavailable"
        # Hydrate off-loop, then bind the ENTIRE send/wait to default's runtime
        # and secret scope. Never inherit credentials from registration context.
        secrets = await asyncio.to_thread(module._load_profile_secret_scope, self.home)
        with module._profile_runtime_scope(self.home, secrets):
            from agent.secret_scope import get_secret
            from gateway.config import Platform
            from gateway.platforms.base import ExecApprovalPrompt
            from tools import approval
            from tools.approval_gateway_wait import _ApprovalEntry

            # get_secret permits ambient-env fallback in non-multiplex mode.
            # Require the owner in default's prepared scope before using it.
            if not secrets.get("ASSISTHUB_WECOM_OWNER_USERID"):
                return "owner_unconfigured"
            owner = (get_secret("ASSISTHUB_WECOM_OWNER_USERID", "") or "").strip()
            adapter = runner._authorization_adapter(Platform.WECOM, "default")
            if (not owner or adapter is None or not getattr(adapter, "is_connected", False)
                    or not getattr(adapter, "_WECOM_TEMPLATE_CARDS", False)
                    or not isinstance(getattr(adapter, "_wecom_approval_cards", None), dict)):
                return "adapter_unavailable"
            self.adapter, self.approval = adapter, approval
            if self.stop_event.is_set():
                return "unloaded"
            if time.time() >= self.expires:
                return "expired"
            if self.loop.time() >= self.deadline:
                return "timeout"
            entry = _ApprovalEntry({"request_id": self.request_id,
                                    "command": "模拟审批：不执行交易",
                                    "description": "仅记录确认或拒绝，不调用交易或终端"})
            with approval._lock:
                if self.session in approval._gateway_queues:
                    return "session_collision"
                approval._gateway_queues[self.session] = [entry]
                self.entry = entry
            prompt = ExecApprovalPrompt(
                chat_id=owner, session_key=self.session, text="安全审批验收",
                command="模拟审批：不执行交易", description="仅记录确认或拒绝，不调用交易或终端",
                smart_denied=True, actions=[("确认", "once", "primary"), ("拒绝", "deny", "danger")],
                metadata={"_wecom_approval_request_id": self.request_id})
            self.result["timestamps"]["send_started_at"] = time.time()
            _write(self.fd, self.result)  # A failed write must prevent the send.
            sent = await adapter._send_exec_approval_prompt(prompt)
            if not sent.success:
                return "send_failed"
            if sent.message_id:
                self.tokens.add(sent.message_id)
            self.result["send_success"] = True
            self.result["timestamps"]["sent_at"] = time.time()
            self.result["outcome"] = "waiting"
            _write(self.fd, self.result)
            while not entry.event.is_set():
                await asyncio.sleep(0.05)
            with approval._lock:
                choice = entry.result
                # The real resolver commits the choice AND removes the entry
                # under this lock. An event/result alone is not that protocol.
                resolved = (choice in ("once", "deny") and not entry.cancelled
                            and entry not in approval._gateway_queues.get(self.session, []))
            if self.loop.time() >= self.deadline or time.time() >= self.expires:
                return "timeout"
            if not resolved:
                return "unresolved"
            self.result["resolved"], self.result["choice"] = True, choice
            self.result["timestamps"]["resolved_at"] = time.time()
            return "resolved"


def register(ctx):
    if ctx.profile_name != "default":
        return
    from hermes_constants import get_hermes_home, get_process_hermes_home
    home = Path(get_hermes_home())
    # Missing marker: no runtime lookup, hook, thread, task or result write.
    if not os.path.lexists(home / MARKER_NAME):
        return
    service = _claim(home)
    if service is None:
        return
    try:
        # Importing gateway.run outside its host has startup side effects.
        module = sys.modules.get("gateway.run")
        runner = getattr(module, "_gateway_runner_ref", lambda: None)()
        loop = getattr(runner, "_gateway_loop", None)
        served_home = (getattr(runner, "_served_profile_homes", {}) or {}).get("default")
        if (runner is None or getattr(runner, "_primary_profile_name", None) != "default"
                or home.resolve() != Path(served_home or get_process_hermes_home()).resolve()
                or loop is None or loop.is_closed() or not loop.is_running()):
            service.finish("runtime_unavailable")
            return
        service.loop = loop
        ctx.on_unload(service.stop)
        loop.call_soon_threadsafe(service.launch, ctx, module, runner)
    except Exception:
        service.finish("runtime_unavailable")
