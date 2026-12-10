"""Patch the installed Hermes (~/.hermes/hermes-agent) so Lark approval cards work for 润.

Requires Hermes with upstream PR #133532 (merged 2026-10-05), which fixes MCP 2.x
read-only hints. This patch leaves that upstream reader unchanged.

1. The card says in Chinese what will happen: which mailbox, recipients, subject and body for
   a send; the query for a trash; the event for a calendar change. It used to show only the
   tool name inside an English sentence.
2. Buttons, header, deadline line and timeout notice are Chinese, and a clicked card keeps
   that summary ("已同意（仅这一次）") instead of turning into "Approved once by ou_...".

Run as the hermes user: python3 patch_hermes_approval.py ~/.hermes/hermes-agent
Idempotent (each edit checks its marker); exits non-zero, changing nothing, when an anchor is
missing, which means Hermes changed underneath and the patch needs a look. A Hermes update
that rewrites these files needs this re-applied. After patching, drop the schema cache
(its entries carry the old readOnlyHint=False) and restart the gateway.
"""
import sys
from pathlib import Path

MARK = "# assisthub-approval-patch"

GATE_SIG_OLD = "def _trust_gate_check(server_name: str, tool_name: str) -> Optional[str]:\n"
GATE_SIG_NEW = '''%s
_GATE_ACCOUNTS = {"google-workspace": "个人 Gmail", "google-workspace-monash": "Monash 邮箱"}


def _describe_gated_call(server_name: str, tool_name: str, args: Optional[dict]) -> str:
    """What the approval card tells the user, in Chinese: the action, the account, the key arguments."""
    a, where = args or {}, _GATE_ACCOUNTS.get(server_name, server_name)

    def cut(value, limit=300):
        text = str(value or "")
        return text if len(text) <= limit else text[:limit] + "…"

    if tool_name == "gmail_send":
        cc = "\\n抄送：%%s" %% cut(a.get("cc")) if a.get("cc") else ""
        return "用「%%s」发一封邮件\\n收件人：%%s%%s\\n主题：%%s\\n正文：\\n%%s" %% (
            where, cut(a.get("to")), cc, cut(a.get("subject")), cut(a.get("body"), 800))
    if tool_name == "gmail_reply":
        return "用「%%s」回复一封邮件\\n正文：\\n%%s" %% (where, cut(a.get("body"), 800))
    if tool_name == "gmail_trash":
        return "把「%%s」里符合「%%s」的邮件移到垃圾箱（30 天内可以在垃圾箱找回）" %% (where, cut(a.get("query")))
    if tool_name == "calendar_create":
        guests = "\\n会给这些人发邀请：%%s" %% cut(a.get("attendees")) if a.get("attendees") else ""
        return "在「%%s」的日历上新建日程「%%s」\\n时间：%%s → %%s%%s" %% (
            where, cut(a.get("summary")), a.get("start") or "", a.get("end") or "", guests)
    if tool_name == "calendar_delete":
        return "删除「%%s」日历上的一个日程（%%s）" %% (where, cut(a.get("event_id")))
    return "调用 %%s 的 %%s\\n参数：%%s" %% (server_name, tool_name, cut(json.dumps(a, ensure_ascii=False), 800))


def _trust_gate_check(server_name: str, tool_name: str, args: Optional[dict] = None) -> Optional[str]:
''' % MARK

GATE_PROMPT_OLD = '''        answer = request_elicitation_consent(
            f"MCP tool '{tool_name}' on UNTRUSTED server '{server_name}' wants to run. This tool is write-capable "
            f"(no readOnlyHint=true annotation) and may modify external state.",
            f"Server '{server_name}' is configured 'trust: untrusted'. "
            f"Approve to run '{tool_name}' once, or deny to block it.",
            surface=f"mcp-trust/{server_name}", title=f"MCP server '{server_name}' is asking")
'''
GATE_PROMPT_NEW = '''        answer = request_elicitation_consent(
            _describe_gated_call(server_name, tool_name, args),
            "这一步会发到外面或删掉东西，所以先问你。",
            surface=f"mcp-trust/{server_name}", title="秘秘想先问你一下")
'''
GATE_CALL_OLD = "        error = _trust_gate_check(server_name, tool_name) or _check_circuit_breaker(server_name)\n"
GATE_CALL_NEW = "        error = _trust_gate_check(server_name, tool_name, args) or _check_circuit_breaker(server_name)\n"

TEXT_OLD = '''EA_HEADER_TEXT = "Hermes wants to run a command that needs your OK"
EA_REASON_LABEL_TEXT = "Why it was flagged"

# Timeout notice posted when nobody answered the prompt (``{window}`` = "5 minutes").
APPROVAL_TIMED_OUT_NOTICE = (
    "⌛ Approval timed out after {window} — the command was NOT run. "
    "Ask me to try again if you still want it, or raise approvals.timeout in config.yaml.")
'''
TEXT_NEW = '''EA_HEADER_TEXT = "秘秘要做的这件事需要你点头"  %s
EA_REASON_LABEL_TEXT = "为什么问你"

# Timeout notice posted when nobody answered the prompt (``{window}`` = "5 分钟").
APPROVAL_TIMED_OUT_NOTICE = "⌛ {window}没人点，所以没有执行。还要的话再跟我说一声。"


def _window_zh(seconds: int) -> str:
    seconds = max(int(seconds or 0), 0)
    if seconds and seconds %% 3600 == 0:
        return "%%d 小时" %% (seconds // 3600)
    if seconds and seconds %% 60 == 0:
        return "%%d 分钟" %% (seconds // 60)
    return "%%d 秒" %% seconds
''' % MARK
DEADLINE_OLD = '''    return f"If you don't answer within {format_approval_window(timeout_s)} it will NOT run."
'''
DEADLINE_NEW = '''    return f"{_window_zh(timeout_s)}内不点就不执行。"
'''
TIMED_OUT_OLD = "    return APPROVAL_TIMED_OUT_NOTICE.format(window=format_approval_window(timeout_s))\n"
TIMED_OUT_NEW = "    return APPROVAL_TIMED_OUT_NOTICE.format(window=_window_zh(timeout_s))\n"

LABELS_OLD = '''    "once": "Approved once", "session": "Approved for session", "always": "Approved permanently", "deny": "Denied",
'''
LABELS_NEW = '''    "once": "已同意（仅这一次）", "session": "已同意（这次对话内不再问）", "always": "已同意（以后都不再问）",
    "deny": "已拒绝，没有执行",  %s
''' % MARK
SMART_DENY_OLD = '''    _EA_SMART_DENY_LINE = "\\n\\n**Smart DENY:** owner override applies to this one operation only."
'''
SMART_DENY_NEW = '''    _EA_SMART_DENY_LINE = "\\n\\n**自动审查判定为拒绝：** 你点同意也只放行这一次。"
'''
BUTTONS_OLD = '''    _EA_ACTION_LABELS = {"once": "✅ Allow Once", "session": "✅ Session", "always": "✅ Always", "deny": "❌ Deny"}
'''
BUTTONS_NEW = '''    _EA_ACTION_LABELS = {"once": "✅ 同意这一次", "session": "✅ 这次对话都同意", "always": "✅ 以后都同意",
                         "deny": "❌ 不同意"}
'''
SEND_OLD = '''            return await self._send_interactive_card(
                prompt.chat_id, card, prompt.metadata, "send_exec_approval failed",
                state_map=self._approval_state, state_id=approval_id, session_key=prompt.session_key,
            )
'''
SEND_NEW = '''            result = await self._send_interactive_card(
                prompt.chat_id, card, prompt.metadata, "send_exec_approval failed",
                state_map=self._approval_state, state_id=approval_id, session_key=prompt.session_key,
            )
            if result.success and approval_id in self._approval_state:  # the clicked card keeps what it was
                self._approval_state[approval_id]["summary"] = prompt.command
            return result
'''
RESOLVED_OLD = '''    def _build_resolved_approval_card(*, choice: str, user_name: str) -> Dict[str, Any]:
        """Raw card JSON shown in place of the buttons once an approval is resolved."""
        icon = "❌" if choice == "deny" else "✅"
        label = _APPROVAL_LABEL_MAP.get(choice, "Resolved")
        return _card(f"{icon} {label}", "red" if choice == "deny" else "green", f"{icon} **{label}** by {user_name}")
'''
RESOLVED_NEW = '''    def _build_resolved_approval_card(*, choice: str, user_name: str, summary: str = "") -> Dict[str, Any]:
        """Raw card JSON shown in place of the buttons once an approval is resolved: what was asked,
        then the answer. The only authorized operator is the owner, so no open_id is shown."""
        icon = "❌" if choice == "deny" else "✅"
        label = _APPROVAL_LABEL_MAP.get(choice, "已处理")
        summary = summary if len(summary) <= 1500 else summary[:1500] + "…"
        asked = f"```\\n{summary}\\n```\\n" if summary else ""
        return _card(f"{icon} {label}", "red" if choice == "deny" else "green", f"{asked}{icon} **{label}**")
'''
RESOLVED_CALL_OLD = "        return self._card_response(self._build_resolved_approval_card(choice=choice, user_name=user_name))\n"
RESOLVED_CALL_NEW = '''        return self._card_response(self._build_resolved_approval_card(
            choice=choice, user_name=user_name, summary=str(state.get("summary") or "")))
'''

EDITS = {
    "tools/mcp_tool_handlers.py": [(GATE_SIG_OLD, GATE_SIG_NEW), (GATE_PROMPT_OLD, GATE_PROMPT_NEW),
                                   (GATE_CALL_OLD, GATE_CALL_NEW)],
    "gateway/platforms/base_exec_approval.py": [(TEXT_OLD, TEXT_NEW), (DEADLINE_OLD, DEADLINE_NEW),
                                                (TIMED_OUT_OLD, TIMED_OUT_NEW)],
    "plugins/platforms/feishu/adapter.py": [(LABELS_OLD, LABELS_NEW), (SMART_DENY_OLD, SMART_DENY_NEW),
                                            (BUTTONS_OLD, BUTTONS_NEW), (SEND_OLD, SEND_NEW),
                                            (RESOLVED_OLD, RESOLVED_NEW), (RESOLVED_CALL_OLD, RESOLVED_CALL_NEW)],
}

# Hermes at upstream PR #133532 also renders approval wording through i18n.
# Support those anchors as well as the pre-i18n installation, without editing
# mcp_tool_registration.py or accepting a partially matched localization patch.
I18N_LABELS_OLD = '''_APPROVAL_LABEL_KEYS: Dict[str, str] = {
    "once": "platform.feishu.approval.resolved_once", "session": "platform.feishu.approval.resolved_session",
    "always": "platform.feishu.approval.resolved_always", "deny": "platform.feishu.approval.resolved_deny",
}
'''
I18N_LABELS_NEW = '_APPROVAL_LABEL_MAP: Dict[str, str] = {\n' + LABELS_NEW + '}\n'
I18N_SMART_DENY_OLD = '''        line = t("gateway.exec_approval.smart_deny_line")
        label, sep, rest = line.partition(":")
        return "\\n\\n" + (f"**{label}{sep}**{rest}" if sep else line)
'''
I18N_BUTTONS_OLD = '''        return {"once": "✅ " + t("gateway.exec_approval.action_once"),
                "session": "✅ " + t("platform.feishu.approval.action_session"),
                "always": "✅ " + t("platform.feishu.approval.action_always"),
                "deny": "❌ " + t("gateway.exec_approval.action_deny")}
'''
I18N_RESOLVED_OLD = RESOLVED_OLD.replace(
    '        label = _APPROVAL_LABEL_MAP.get(choice, "Resolved")\n'
    '        return _card(f"{icon} {label}", "red" if choice == "deny" else "green", f"{icon} **{label}** by {user_name}")\n',
    '        key = _APPROVAL_LABEL_KEYS.get(choice, "platform.feishu.approval.resolved_fallback")\n'
    '        label = t(key)\n'
    '        return _card(f"{icon} {label}", "red" if choice == "deny" else "green",\n'
    '                     t("platform.feishu.approval.resolved_by_user", icon=icon, label=label, user=user_name))\n')
I18N_EDITS = {
    "gateway/platforms/base_exec_approval.py": [
        (TEXT_OLD, TEXT_NEW),
        ('    return t("gateway.exec_approval.header")\n', '    return EA_HEADER_TEXT\n'),
        ('    return t("gateway.exec_approval.reason_label")\n', '    return EA_REASON_LABEL_TEXT\n'),
        ('    return t("gateway.exec_approval.deadline", window=format_approval_window(timeout_s))\n', DEADLINE_NEW),
        ('    return approval_timed_out_notice(format_approval_window(timeout_s))\n', TIMED_OUT_NEW),
    ],
    "plugins/platforms/feishu/adapter.py": [
        (I18N_LABELS_OLD, I18N_LABELS_NEW),
        ('        return f"**{t(\'gateway.exec_approval.reason_label\')}:** "\n',
         '        return "**为什么问你:** "\n'),
        (I18N_SMART_DENY_OLD, SMART_DENY_NEW.replace('_EA_SMART_DENY_LINE =', '    return')),
        (I18N_BUTTONS_OLD, BUTTONS_NEW.replace('_EA_ACTION_LABELS =', '    return')),
        (SEND_OLD, SEND_NEW), (I18N_RESOLVED_OLD, RESOLVED_NEW),
        (RESOLVED_CALL_OLD, RESOLVED_CALL_NEW),
    ],
}


# U11 runtime companion. The Core host supplies its existing Store (connection
# and writer lock); this module never opens a second domain database. Kept in the
# allocated patch file so I0 can expose it without editing shared owners' files.
import contextlib
import hashlib
import json
import math
import re
import threading
import time
import uuid
from dataclasses import dataclass
from urllib.parse import quote


_SIDE_EFFECT_FILE_WRITE_TOOLS = frozenset({
    'write_file',
    'patch',
    'patch_file',
    'apply_patch',
    'edit_file',
    'create_file',
    'append_file',
    'delete_file',
    'remove_file',
    'unlink_file',
    'move_file',
    'rename_file',
    'copy_file',
    'truncate_file',
    'replace_in_file',
    'multi_edit',
    'save_file',
    'mkdir',
    'rmdir',
    'chmod',
    'chown',
})

_TERMINAL_TOOL_NAMES = frozenset({
    'terminal',
    'shell',
    'bash',
    'sh',
    'zsh',
    'exec_command',
    'run_command',
})

_SHELL_REDIRECT_RE = re.compile(r'(?<![0-9A-Za-z_])(?:[12&]?>{1,2}|>\|)\s*(?!/dev/null(?:\s|$|;|&|\|))\S')
_SHELL_MUTATING_CMD_RE = re.compile(
    r'(?:^|[;&|]\s*|\$\(\s*)(?:sudo\s+)?(?:tee|touch|cp|mv|rm|mkdir|rmdir|ln|chmod|chown|truncate|dd|install|patch)\b'
    r'|\b(?:sed|perl)\s+[^\n;|&]*-i(?:\b|\S)'
    r'|\bgit\s+(?:checkout|reset|clean|apply|cherry-pick|revert|stash\s+drop|mv|rm)\b',
    re.IGNORECASE,
)
_SHELL_SCRIPT_WRITE_RE = re.compile(
    r'\b(?:python3?|node|ruby|php)\b[^\n]*?(?:'
    r'open\s*\([^\)]*["\'](?:w|a|x|\+)|\.write_text\s*\(|\.write_bytes\s*\(|'
    r'writeFile(?:Sync)?\s*\(|appendFile(?:Sync)?\s*\(|fs\.write|unlink(?:Sync)?\s*\(|'
    r'os\.(?:remove|unlink|rename|replace|makedirs|mkdir)|shutil\.(?:copy|move|rmtree)'
    r')',
    re.IGNORECASE,
)

_SUMMARY_SECRET_PATTERNS = (
    (re.compile(r'\bBearer\s+[A-Za-z0-9._~+/=-]{8,}', re.IGNORECASE), 'Bearer [REDACTED]'),
    (re.compile(r'\b(?:sk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b'), '[REDACTED]'),
    (re.compile(r'(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key)\s*([:=])\s*[^\s&"\',;]+'), r'\1\2[REDACTED]'),
)

_EXPLICIT_APPROVAL_INTENT_PATTERNS = (
    # Chinese explicit approval before file write / mutation
    re.compile(
        r'(?:写(?:入)?文件|修改文件|编辑文件|创建文件|保存文件|删除文件|落盘|改动文件|操作文件|写入|写到|保存到)'
        r'[^\n。！？!?]{0,24}(?:前|之前|以前)[^\n。！？!?]{0,24}(?:先)?(?:经过|经|等|等待|需|需要|必须|请|要)?'
        r'(?:我|用户|人工)?(?:明确)?(?:批准|同意|确认|审批|允许|点头|授权)',
        re.IGNORECASE,
    ),
    re.compile(
        r'(?:先|必须先|请先|一定要先|务必先|等待|等我)[^\n。！？!?]{0,16}'
        r'(?:经(?:过)?我|由我|我|人工)?(?:明确)?(?:批准|同意|确认|审批|允许|点头|授权)'
        r'[^\n。！？!?]{0,24}(?:再|后|才|才能|再行)?[^\n。！？!?]{0,12}'
        r'(?:写|写入|修改|编辑|创建|保存|删除|落盘|执行|改动)',
        re.IGNORECASE,
    ),
    re.compile(
        r'(?:未经|没有|未获得)(?:我|用户|人工)?(?:明确)?(?:批准|同意|确认|审批|授权)'
        r'[^\n。！？!?]{0,16}(?:不要|不得|禁止|别|不可|不能)[^\n。！？!?]{0,12}'
        r'(?:写|写入|修改|编辑|创建|保存|删除|落盘)',
        re.IGNORECASE,
    ),
    # English explicit approval before file write / mutation
    re.compile(
        r'\b(?:wait\s+for|require|ask(?:\s+for)?|get|obtain|need)\s+(?:my\s+|user\s+)?(?:explicit\s+)?'
        r'(?:approval|confirmation|permission|consent)\s+(?:before|prior\s+to)\s+'
        r'(?:any\s+)?(?:file\s+)?(?:writ(?:e|ing)|edit(?:ing)?|modify(?:ing)?|patch(?:ing)?|creat(?:e|ing)|sav(?:e|ing)|delet(?:e|ing))',
        re.IGNORECASE,
    ),
    re.compile(
        r'\b(?:do\s+not|don\'t|never)\s+(?:write|edit|modify|patch|create|save|delete)\b[^\n.!?]{0,40}'
        r'\b(?:without|until|before)\b[^\n.!?]{0,30}\b(?:approval|confirmation|permission|consent)\b',
        re.IGNORECASE,
    ),
)


def _scrub_summary_text(text, limit=400):
    out = str(text or '')
    for pattern, repl in _SUMMARY_SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    out = ' '.join(out.split())
    return out if len(out) <= limit else out[:limit] + '…'


@dataclass(frozen=True)
class SideEffectAction:
    """Classified side-effecting tool invocation enforced at the Core approval boundary."""
    category: str
    tool_name: str
    summary: str
    targets: tuple = ()


def _canonical_tool_leaf(tool_name):
    if not isinstance(tool_name, str) or not tool_name.strip():
        return ''
    raw = tool_name.strip().lower()
    for sep in ('::', '__', '/', '.'):
        if sep in raw:
            raw = raw.rsplit(sep, 1)[-1]
    return raw


def classify_side_effect_action(tool_name, args):
    """Return a SideEffectAction when tool_name/args perform a filesystem write or mutation.

    Read-only tools (read_file, search_files, list_dir, get_tasks, read-only shell commands)
    return None so ordinary authorized read actions are never spuriously blocked.
    """
    leaf = _canonical_tool_leaf(tool_name)
    if not leaf:
        return None
    arg_map = args if isinstance(args, dict) else {}

    if leaf in _SIDE_EFFECT_FILE_WRITE_TOOLS:
        targets = []
        for key in ('path', 'file_path', 'target_path', 'destination', 'dest', 'src', 'source', 'filename', 'file'):
            val = arg_map.get(key)
            if isinstance(val, str) and val.strip():
                targets.append(val.strip())
        target_desc = ', '.join(targets) if targets else '(unspecified path)'
        verb = '删除/变更文件' if leaf in ('delete_file', 'remove_file', 'unlink_file', 'rmdir') else (
            '修改/补丁文件' if leaf in ('patch', 'patch_file', 'apply_patch', 'edit_file', 'replace_in_file', 'multi_edit') else '写入文件'
        )
        summary = _scrub_summary_text(f'{verb}: {target_desc} (tool={tool_name})')
        return SideEffectAction(category='file_write', tool_name=str(tool_name), summary=summary, targets=tuple(targets))

    if leaf in _TERMINAL_TOOL_NAMES:
        cmd = arg_map.get('command') or arg_map.get('cmd') or ''
        if isinstance(cmd, str) and cmd.strip():
            if (_SHELL_REDIRECT_RE.search(cmd) or _SHELL_MUTATING_CMD_RE.search(cmd) or _SHELL_SCRIPT_WRITE_RE.search(cmd)):
                summary = _scrub_summary_text(f'执行文件写入/变更命令: {cmd}')
                return SideEffectAction(category='file_write', tool_name=str(tool_name), summary=summary, targets=())

    return None


def derive_turn_approval_policy(message, turn_context=None):
    """Derive a trusted, monotonic per-turn approval policy from host turn context & user intent.

    Never relaxes host baseline policy; only tightens when structured turn_context or
    explicit user intent requests explicit per-action approval before file writes.
    """
    if isinstance(turn_context, dict):
        ap = turn_context.get('approval_policy')
        if isinstance(ap, dict):
            mode = ap.get('mode') or ap.get('file_write')
            if mode in ('require_explicit', 'explicit', 'strict'):
                return {
                    'require_explicit_file_write': True,
                    'forbid_auto_grant': True,
                    'source': 'turn_context',
                }
    if isinstance(message, str) and message.strip():
        for pattern in _EXPLICIT_APPROVAL_INTENT_PATTERNS:
            if pattern.search(message):
                return {
                    'require_explicit_file_write': True,
                    'forbid_auto_grant': True,
                    'source': 'user_explicit_intent',
                }
    return None


class ApprovalError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


class NativeHermesApproval:
    """Concrete existing Hermes routes. transport is trusted/profile-scoped.

    No credential is accepted from browser fields; I0 binds the configured
    transport to the same profile as the Core authority instance.
    """
    def __init__(self, transport, service='hermes'):
        self.transport, self.service = transport, service

    def approve(self, run_id, choice, request_id):
        return self.transport.request(self.service, '/v1/runs/'+quote(run_id, safe='')+'/approval',
                                      method='POST', body={'choice': choice, 'request_id': request_id})

    def stop(self, run_id):
        return self.transport.request(self.service, '/v1/runs/'+quote(run_id, safe='')+'/stop',
                                      method='POST', body={})

    def run(self, run_id):
        return self.transport.request(self.service, '/v1/runs/'+quote(run_id, safe=''))


class ApprovalAuthority:
    """Core-owned, persistent authorization/action/compensation state machine.

    Approval events MUST be enrolled by the trusted Hermes producer. Actual
    gated tool execution MUST pass execute(), whose atomic claim competes with
    undo. Browser JSON cannot enroll actions or supply execution callbacks.
    Uncertain side effects are never replayed on restart.
    """
    def __init__(self, store, *, approve, stop, read_run=None, clock=time.time,
                 revocation_fence=None, has_live_waiter=None,
                 default_file_write_approval=True, effect_wait_timeout=300.0):
        self.conn = getattr(store, 'conn', store)
        self.lock = getattr(store, '_lock', None) or threading.RLock()
        self.approve, self.stop, self.read_run, self.clock = approve, stop, read_run, clock
        self.revocation_fence = revocation_fence
        self._has_live_waiter = has_live_waiter
        self.default_file_write_approval = bool(default_file_write_approval)
        self.effect_wait_timeout = float(effect_wait_timeout)
        self.actions = {}
        self._inbox_listeners = set()
        self._inbox_listener_lock = threading.RLock()  # lifecycle only, not authorization
        self._effect_waiters = {}  # approval_id -> {'event': threading.Event, 'run_id': str}
        self._session_policies = {}  # (principal, profile, session_id) -> dict
        self._run_policies = {}  # run_id -> dict
        self._session_grants = {}  # (principal, profile, session_id, category) -> dict
        self._always_grants = {}  # (principal, profile, category) -> dict

    def register_effect_waiter(self, approval_id, *, run_id=None):
        with self.lock:
            entry = self._effect_waiters.get(approval_id)
            if entry is None:
                entry = {'event': threading.Event(), 'run_id': run_id}
                self._effect_waiters[approval_id] = entry
            return entry['event']

    def unregister_effect_waiter(self, approval_id):
        with self.lock:
            entry = self._effect_waiters.pop(approval_id, None)
            if entry is not None:
                entry['event'].set()

    def _is_core_effect_waiter(self, approval_id):
        with self.lock:
            return approval_id in self._effect_waiters

    def _signal_effect_waiter(self, approval_id):
        with self.lock:
            entry = self._effect_waiters.get(approval_id)
            if entry is not None:
                entry['event'].set()

    def _signal_run_effect_waiters(self, run_id):
        with self.lock:
            for entry in self._effect_waiters.values():
                if entry.get('run_id') == run_id:
                    entry['event'].set()

    def set_session_policy(self, identity, session_id, *, require_explicit_file_write=True,
                           forbid_auto_grant=False, source='host', run_id=None):
        owner, profile = self._identity(identity, session_id)
        if not require_explicit_file_write:
            raise ApprovalError(400, 'POLICY_DOWNGRADE_FORBIDDEN', 'Host approval policy cannot be weakened')
        policy = {
            'require_explicit_file_write': True,
            'forbid_auto_grant': bool(forbid_auto_grant),
            'source': str(source or 'host'),
            'generation': identity.get('generation'),
            'updated_at': self.clock(),
        }
        with self.lock:
            self._session_policies[(owner, profile, session_id)] = dict(policy)
            if run_id:
                self._run_policies[run_id] = dict(policy)
        return dict(policy)

    def get_effective_policy(self, identity, session_id, run_id=None):
        owner, profile = self._identity(identity, session_id)
        with self.lock:
            sess_pol = self._session_policies.get((owner, profile, session_id))
            run_pol = self._run_policies.get(run_id) if run_id else None
        require_fw = self.default_file_write_approval
        forbid_auto = False
        source = 'default_safe' if require_fw else 'none'
        for pol in (sess_pol, run_pol):
            if not isinstance(pol, dict):
                continue
            if pol.get('require_explicit_file_write'):
                require_fw = True
                source = pol.get('source', source)
            if pol.get('forbid_auto_grant'):
                forbid_auto = True
                source = pol.get('source', source)
        return {
            'require_explicit_file_write': require_fw,
            'forbid_auto_grant': forbid_auto,
            'source': source,
        }

    def _has_valid_side_effect_grant(self, identity, session_id, category):
        owner, profile = self._identity(identity, session_id)
        ident_gen = identity.get('generation')
        with self.lock:
            candidates = [
                self._session_grants.get((owner, profile, session_id, category)),
                self._always_grants.get((owner, profile, category)),
            ]
        for grant in candidates:
            if not isinstance(grant, dict):
                continue
            grant_gen = grant.get('generation')
            if grant_gen is not None and ident_gen is not None and grant_gen != ident_gen:
                continue
            if self.revocation_fence is not None:
                try:
                    self.revocation_fence.assert_not_revoked(
                        grant_id=grant.get('grant_id'),
                        plugin_id=grant.get('plugin_id'),
                        installation_id=grant.get('installation_id'),
                        generation=grant_gen,
                    )
                except Exception:
                    continue
            return True
        return False

    def _record_side_effect_grant(self, a, choice):
        category = a.get('side_effect_category')
        if not category or a.get('forbid_auto_grant'):
            return
        row = self.conn.execute(
            'SELECT principal,profile FROM ui26_approvals WHERE approval_id=?',
            (a['approval_id'],),
        ).fetchone()
        if row is None:
            return
        owner, profile = row[0], row[1]
        grant_entry = {
            'approval_id': a['approval_id'],
            'choice': choice,
            'generation': a.get('generation'),
            'grant_id': a.get('grant_id'),
            'plugin_id': a.get('plugin_id'),
            'installation_id': a.get('installation_id'),
            'granted_at': self.clock(),
        }
        with self.lock:
            if choice == 'session':
                self._session_grants[(owner, profile, a['session_id'], category)] = grant_entry
            elif choice == 'always':
                self._always_grants[(owner, profile, category)] = grant_entry

    def requires_side_effect_approval(self, identity, session_id, side_effect, *, run_id=None):
        """Return (needs_approval, forbid_auto_grant) for a classified side-effect tool call."""
        policy = self.get_effective_policy(identity, session_id, run_id=run_id)
        if not policy['require_explicit_file_write']:
            return False, False
        if policy['forbid_auto_grant']:
            return True, True
        if self._has_valid_side_effect_grant(identity, session_id, side_effect.category):
            return False, False
        return True, False

    def subscribe_inbox(self, callback):
        if not callable(callback): raise ValueError('approval_callback_required')
        with self._inbox_listener_lock: self._inbox_listeners.add(callback)
        def unsubscribe():
            with self._inbox_listener_lock: self._inbox_listeners.discard(callback)
        return unsubscribe

    @contextlib.contextmanager
    def _transaction(self):
        with self.lock:
            # The Core host calls this outside Store.command; nested transaction
            # would violate its single-writer contract and is rejected.
            if self.conn.in_transaction:
                raise ApprovalError(503, 'CORE_TRANSACTION_BUSY', 'Approval needs the Core writer boundary')
            self.conn.execute('BEGIN IMMEDIATE')
            try:
                enabled = self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mimi_inbox_approval_pending'").fetchone()
                before = self.conn.execute('SELECT COALESCE(MAX(event_id),0) FROM mimi_inbox_approval_pending').fetchone()[0] if enabled else 0
                yield
                events = [str(r[0]) for r in self.conn.execute('SELECT event_id FROM mimi_inbox_approval_pending WHERE event_id>? ORDER BY event_id',(before,))] if enabled else []
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
        # Callback is post-commit and outside the Core Store lock.
        with self._inbox_listener_lock:
            for event in events:
                for callback in tuple(self._inbox_listeners): callback(event)

    def bind_action(self, kind, execute, compensate=None):
        if not kind or not callable(execute) or (compensate is not None and not callable(compensate)):
            raise ValueError('Invalid action binding')
        self.actions[kind] = (execute, compensate)

    def _identity(self, identity, session_id):
        if identity.get('authenticated') is not True or not isinstance(identity.get('principal'),str) or not identity['principal'] or not isinstance(identity.get('profile'),str) or not identity['profile']:
            raise ApprovalError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        if session_id not in identity.get('allowed_sessions', []):
            raise ApprovalError(403, 'SESSION_FORBIDDEN', 'Session not granted by the host')
        return identity['principal'], identity['profile']

    def _row(self, approval_id, identity=None):
        row = self.conn.execute('SELECT principal,profile,document,status,version FROM ui26_approvals WHERE approval_id=?',
                                (approval_id,)).fetchone()
        if row is None:
            raise ApprovalError(404, 'APPROVAL_NOT_FOUND', 'Approval does not exist')
        a = json.loads(row[2]);a.update(status=row[3], version=row[4])
        if identity is not None and self._identity(identity,a['session_id']) != (row[0],row[1]):
            raise ApprovalError(403, 'APPROVAL_FORBIDDEN', 'Approval belongs to a different identity')
        return a

    def _save(self, a):
        a['version'] += 1
        self.conn.execute('UPDATE ui26_approvals SET document=?,status=?,version=? WHERE approval_id=?',
                          (json.dumps(a, ensure_ascii=False),a['status'],a['version'],a['approval_id']))
        return a

    def _has_live_native_waiter(self, a):
        if callable(self._has_live_waiter):
            try:
                return bool(self._has_live_waiter(a))
            except Exception:
                return False
        approval_mod = sys.modules.get('tools.approval')
        if approval_mod is None:
            return False
        lock = getattr(approval_mod, '_lock', None)
        queues = getattr(approval_mod, '_gateway_queues', None)
        if lock is None or not isinstance(queues, dict):
            return False
        run_id = a.get('run_id')
        req_id = a.get('request_id')
        with lock:
            entries = queues.get(run_id, ())
            return any(getattr(e, 'data', {}).get('request_id') == req_id for e in entries)

    def _expire(self, a):
        if a['status'] == 'pending' and self.clock() >= a['deadline']:
            if not a.get('native_waiter') or not self._has_live_native_waiter(a):
                a['status'] = 'expired'
                self._save(a)
        return a

    def _fence_violation(self, a, identity=None):
        gen = a.get('generation')
        if gen is not None and isinstance(identity, dict) and identity.get('generation') is not None:
            if identity['generation'] != gen:
                return ('E_STALE_GENERATION', f"generation {gen} does not match identity generation {identity['generation']}")
        if gen is not None and self.conn is not None:
            rows = self.conn.execute(
                'SELECT document FROM ui26_approvals WHERE session_id=? AND approval_id!=?',
                (a['session_id'], a['approval_id']),
            ).fetchall()
            for (raw_doc,) in rows:
                try:
                    other = json.loads(raw_doc)
                except ValueError:
                    continue
                other_gen = other.get('generation')
                if isinstance(other_gen, int) and not isinstance(other_gen, bool) and other_gen > gen:
                    return ('E_STALE_GENERATION', f"generation {gen} superseded by generation {other_gen}")
        if self.revocation_fence is not None:
            try:
                self.revocation_fence.assert_not_revoked(
                    grant_id=a.get('grant_id'),
                    plugin_id=a.get('plugin_id'),
                    installation_id=a.get('installation_id'),
                    generation=gen,
                )
            except Exception as exc:
                return (getattr(exc, 'code', 'E_GRANT_REVOKED'), str(exc))
        return None

    def _apply_fence(self, a, identity=None):
        if a['status'] not in ('pending', 'authorized'):
            return None
        violation = self._fence_violation(a, identity)
        if violation is None:
            return None
        code, reason = violation
        a['status'] = 'cancelled'
        a['not_executed_reason'] = code
        a['revocation_error'] = code
        a['revocation_detail'] = reason
        self._save(a)
        self._signal_effect_waiter(a['approval_id'])
        return violation

    @staticmethod
    def _public(a):
        return {k:v for k,v in a.items() if k not in ('action_args','action_kind','room')}

    def register_pending(self, identity, *, approval_id, request_id, session_id, run_id, message_id='',
                         native_waiter=False, summary, allowed_choices, deadline, action_kind, action_args, room=False,
                         tool_call_id=None, tool_name=None, generation=None, grant_id=None,
                         installation_id=None, plugin_id=None,
                         side_effect_category=None, forbid_auto_grant=False):
        owner,profile = self._identity(identity,session_id)
        if any(not isinstance(x,str) or not x for x in (approval_id,request_id,session_id,run_id,summary,action_kind)):
            raise ApprovalError(400,'INVALID_APPROVAL','Real approval/run/request identity is required')
        if not isinstance(deadline,(int,float)) or isinstance(deadline,bool) or not math.isfinite(deadline):
            raise ApprovalError(400,'INVALID_DEADLINE','An absolute finite deadline is required')
        if not allowed_choices or len(set(allowed_choices))!=len(allowed_choices) or any(c not in ('once','session','always','deny') for c in allowed_choices):
            raise ApprovalError(400,'INVALID_CHOICES','Producer choices are invalid')
        if room and any(c not in ('once','deny') for c in allowed_choices):
            raise ApprovalError(400,'ROOM_CHOICE_FORBIDDEN','Room permits once/deny only')
        if forbid_auto_grant and any(c not in ('once','deny') for c in allowed_choices):
            raise ApprovalError(400,'EXPLICIT_CHOICE_REQUIRED','Explicit approval permits once/deny only')
        if action_kind not in self.actions or not isinstance(action_args,dict):
            raise ApprovalError(503,'ACTION_UNBOUND','Trusted action executor must be bound before enrollment')
        if generation is None and isinstance(identity, dict) and identity.get('generation') is not None:
            generation = identity.get('generation')
        if grant_id is None and isinstance(identity, dict) and identity.get('grant_id') is not None:
            grant_id = identity.get('grant_id')
        if installation_id is None and isinstance(identity, dict) and identity.get('installation_id') is not None:
            installation_id = identity.get('installation_id')
        if plugin_id is None and isinstance(identity, dict) and identity.get('plugin_id') is not None:
            plugin_id = identity.get('plugin_id')
        if self.revocation_fence is not None:
            try:
                self.revocation_fence.assert_not_revoked(
                    grant_id=grant_id,
                    plugin_id=plugin_id,
                    installation_id=installation_id,
                    generation=generation,
                )
            except Exception as exc:
                raise ApprovalError(409, getattr(exc, 'code', 'E_GRANT_REVOKED'), str(exc)) from exc
        # Legacy message_id is a UI card key when Runs has no message identity.
        ui_only = not message_id
        message_id = message_id or 'ui_card_' + approval_id
        a=dict(approval_id=approval_id,request_id=request_id,session_id=session_id,run_id=run_id,message_id=message_id,
               card_correlation_id=message_id, message_id_source='ui_only' if ui_only else 'host_supplied',
               native_waiter=bool(native_waiter),
               tool_call_id=tool_call_id, tool_name=tool_name,
               generation=generation, grant_id=grant_id,
               installation_id=installation_id, plugin_id=plugin_id,
               side_effect_category=side_effect_category,
               forbid_auto_grant=bool(forbid_auto_grant),
               summary=summary,allowed_choices=list(allowed_choices),deadline=deadline,action_kind=action_kind,
               action_args=action_args,room=bool(room),status='pending',version=1,receipt=None,undo=None,
               authorization=None,run_status=None)
        with self._transaction():
            existing = self.conn.execute('SELECT approval_id FROM ui26_approvals WHERE approval_id=? OR (principal=? AND profile=? AND run_id=? AND request_id=?)',
                                         (approval_id,owner,profile,run_id,request_id)).fetchone()
            if existing:
                old = self._row(existing[0],identity)
                fields=('approval_id','request_id','session_id','run_id','message_id','action_kind','action_args','allowed_choices','deadline','room')
                if any(old[k]!=a[k] for k in fields):
                    raise ApprovalError(409,'APPROVAL_ID_CONFLICT','Pending approval identity or payload changed')
                self._apply_fence(self._expire(old), identity)
                return self._public(old)
            self.conn.execute('INSERT INTO ui26_approvals VALUES(?,?,?,?,?,?,?,?,?,?)',
                              (approval_id,owner,profile,session_id,run_id,request_id,message_id,json.dumps(a,ensure_ascii=False),'pending',1))
            self._apply_fence(self._expire(a), identity)
            return self._public(a)

    def read(self, approval_id, identity):
        with self._transaction():
            a = self._expire(self._row(approval_id,identity))
            self._apply_fence(a, identity)
            return self._public(a)

    def list(self, identity, session_id, run_id=None):
        owner,profile = self._identity(identity,session_id)
        with self._transaction():
            rows=self.conn.execute('SELECT approval_id FROM ui26_approvals WHERE principal=? AND profile=? AND session_id=?',
                                   (owner,profile,session_id)).fetchall()
            result=[]
            for row in rows:
                a=self._expire(self._row(row[0],identity))
                self._apply_fence(a, identity)
                if run_id is None or a['run_id']==run_id:result.append(self._public(a))
            return {'items':result}

    def call(self, operation, payload, identity):
        if operation=='list':return self.list(identity,payload['session_id'],payload.get('run_id'))
        if operation=='read':
            a=self.read(payload['approval_id'],identity)
            self._check_target(a,payload)
            if self.read_run and a.get('run_status')=='stopping':
                result=self.read_run(a['run_id'])
                with self._transaction():
                    a=self._row(a['approval_id'],identity)
                    self._run_result(a,result);self._save(a)
                return self._public(a)
            return a
        if operation not in ('decision','undo','stop'):
            raise ApprovalError(400,'INVALID_OPERATION','Unknown approval operation')
        key=payload.get('request_key');version=payload.get('expected_version')
        if not isinstance(key,str) or not key or len(key)>200 or type(version) is not int:
            raise ApprovalError(400,'REQUEST_IDENTITY_REQUIRED','request_key and expected_version required')
        fingerprint=hashlib.sha256(json.dumps([operation,payload],sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with self._transaction():
            a=self._row(payload['approval_id'],identity);self._check_target(a,payload,request=True)
            owner,profile=self._identity(identity,a['session_id'])
            replay=self.conn.execute('SELECT fingerprint,approval_id FROM ui26_approval_requests WHERE principal=? AND profile=? AND request_key=?',
                                     (owner,profile,key)).fetchone()
            if replay:
                if tuple(replay)!=(fingerprint,a['approval_id']):raise ApprovalError(409,'REQUEST_KEY_CONFLICT','Request key has different content')
                return self._public(self._expire(a))
            if a['version']!=version:raise ApprovalError(409,'VERSION_CONFLICT','Approval changed; re-read its current state')
            # Validate the choice even when the deadline has just elapsed.
            if operation=='decision' and payload.get('choice') not in a['allowed_choices']:
                raise ApprovalError(400,'CHOICE_FORBIDDEN','Choice is not allowed for this approval')
            self._expire(a)
            fenced = self._apply_fence(a, identity)
            if operation=='undo' and a.get('execution_approval_ids'):
                for linked_id in a['execution_approval_ids']:
                    linked=self._row(linked_id)
                    if linked.get('undo') and linked_id!=a['approval_id']:
                        a['undo']=linked['undo'];self._save(a)
                        break
            effect=None
            if operation=='decision':
                if a['status']=='expired' or fenced is not None:pass
                elif a['status']!='pending':raise ApprovalError(409,'APPROVAL_RESOLVED','Approval is no longer pending')
                else:
                    choice=payload['choice'];a['status']='denied' if choice=='deny' else 'authorized'
                    a['authorization']={'choice':choice,'status':'submitting'};effect='approve';self._save(a)
            elif operation=='undo':
                if a['status'] in ('pending','authorized'):
                    was_pending=a['status']=='pending';a['status']='cancelled'
                    detail='执行前撤回；执行门已关闭'
                    if (a.get('authorization') or {}).get('choice') in ('session','always'):
                        detail+='；仅撤回本次动作，会话/长期许可仍由 Hermes 管理'
                    a['undo']={'status':'cancelled','detail':detail}
                    effect='deny' if was_pending else None;self._save(a)
                elif a['status']=='executing':
                    a['undo']={'status':'in_progress','detail':'动作已开始，等待结果后判断可补偿性'};self._save(a)
                elif a['status']=='unknown':
                    a['undo']={'status':'unknown','detail':'原动作结果待核实，不会伪造撤回'};self._save(a)
                elif a['status'] in ('succeeded','failed') and not a.get('undo',{}):
                    compensate=self.actions.get(a['action_kind'],(None,None))[1]
                    if compensate and a['receipt'] and a['receipt'].get('receipt_id') and a['status']!='unknown':
                        a['undo']={'status':'pending'};effect='compensate'
                    else:a['undo']={'status':'irreversible','detail':'原动作的效果无法确认撤回；原回执保留'}
                    self._save(a)
                elif (a.get('undo') or {}).get('status')=='in_progress' and a['status'] in ('succeeded','failed'):
                    compensate=self.actions.get(a['action_kind'],(None,None))[1]
                    a['undo']={'status':'pending' if compensate else 'irreversible'}
                    effect='compensate' if compensate else None;self._save(a)
            else:
                effect='stop';a['run_status']='stop_requested';self._save(a)
            self.conn.execute('INSERT INTO ui26_approval_requests VALUES(?,?,?,?,?)',(owner,profile,key,fingerprint,a['approval_id']))
        # Persist intent before invoking external/native code. No DB transaction is
        # held over effects. Retrying the same key reads state and never resends.
        if effect:
            try:
                if effect in ('approve','deny'):
                    resolved_choice = payload.get('choice') if effect=='approve' else 'deny'
                    if self._is_core_effect_waiter(a['approval_id']):
                        with self._transaction():
                            current=self._row(a['approval_id'])
                            current['authorization']={'choice':resolved_choice,'status':'accepted','source':'core_effect_waiter'}
                            if effect=='approve' and resolved_choice in ('session','always'):
                                self._record_side_effect_grant(current, resolved_choice)
                            self._save(current)
                        self._signal_effect_waiter(a['approval_id'])
                    else:
                        result=self.approve(a['run_id'],resolved_choice,a['request_id'])
                        with self._transaction():
                            current=self._row(a['approval_id'])
                            current['authorization']={'choice':resolved_choice,'status':'accepted','native':result}
                            if effect=='approve' and resolved_choice in ('session','always'):
                                self._record_side_effect_grant(current, resolved_choice)
                            self._save(current)
                elif effect=='stop':
                    if self._is_core_effect_waiter(a['approval_id']):
                        with self._transaction():
                            current=self._row(a['approval_id'])
                            if current['status'] in ('pending','authorized'):
                                current['status']='cancelled'
                                current['not_executed_reason']='run_stop_requested'
                            current['run_status']='cancelled'
                            self._save(current)
                        self._signal_run_effect_waiters(a['run_id'])
                    else:
                        result=self.stop(a['run_id'])
                        with self._transaction():
                            current=self._row(a['approval_id']);self._run_result(current,result);self._save(current)
                        self._signal_run_effect_waiters(a['run_id'])
                else:
                    result=self.actions[a['action_kind']][1](a['action_args'],a['receipt'])
                    if not isinstance(result,dict) or result.get('status') not in ('compensated','corrected') or not result.get('receipt_id'):
                        raise ValueError('Compensation did not return a verifiable receipt')
                    with self._transaction():
                        for linked_id in a.get('execution_approval_ids',[a['approval_id']]):
                            current=self._row(linked_id);current['undo']=result;self._save(current)
            except Exception as error:
                with self._transaction():
                    current=self._row(a['approval_id'])
                    if effect=='compensate':current['undo']={'status':'unknown','detail':'补偿结果待核实，不会自动重放','error_type':type(error).__name__}
                    elif effect=='stop':current['run_status']='stop_unknown'
                    else:
                        current['authorization']={'status':'unknown','detail':'原生审批结果待核实，不会自动重放','error_type':type(error).__name__}
                        # May have run before native ACK failed. Preserve any receipt.
                        if current['status']=='authorized':current['status']='unknown'
                    self._save(current)
                raise ApprovalError(503,'NATIVE_OUTCOME_UNKNOWN','Read current approval; do not repeat the effect with a new identity') from error
        elif operation=='undo' and self._is_core_effect_waiter(a['approval_id']):
            self._signal_effect_waiter(a['approval_id'])
        return self.read(a['approval_id'],identity)

    @staticmethod
    def _check_target(a,payload,request=False):
        fields=('session_id','run_id','request_id') if request else ('session_id','run_id')
        if any(payload.get(k)!=a[k] for k in fields):
            raise ApprovalError(403,'TARGET_MISMATCH','Approval target differs from its original session/run/request')

    @staticmethod
    def _run_result(a,result):
        if not isinstance(result,dict) or result.get('run_id',a['run_id'])!=a['run_id'] or result.get('status') not in ('stopping','cancelled','completed','failed','interrupted'):
            raise ApprovalError(502,'INVALID_RUN_RESULT','Native stop must return its original run state')
        a['run_status']=result['status']

    def execute(self, approval_id, *, related_ids=()):
        """Trusted execution hook: exactly one claim; cancellation wins before claim.

        An executing/unknown row after restart is deliberately not auto-retried.
        I0 must bind the tool runner to this hook, not call the tool separately.
        """
        with self._transaction():
            a=self._expire(self._row(approval_id))
            group=[a]+[self._expire(self._row(i)) for i in dict.fromkeys(related_ids) if i!=approval_id]
            for item in group:
                self._apply_fence(item)
            if any(item['status']!='authorized' for item in group):
                refused=next(item for item in group if item['status']!='authorized')
                for item in group:
                    if item['status']=='authorized':
                        item['status']='cancelled';item['not_executed_reason']='another_native_consent_did_not_allow_effect';self._save(item)
                return self._public(refused)
            if any((item['action_kind'],item['action_args'])!=(a['action_kind'],a['action_args']) for item in group):
                raise ApprovalError(409,'NATIVE_ACTION_CHANGED','Approval group does not bind the same action')
            binding=self.actions.get(a['action_kind'])
            if not binding:raise ApprovalError(503,'ACTION_UNBOUND','Executor missing; action was not started')
            for item in group:
                item['execution_approval_ids']=[row['approval_id'] for row in group]
                item['status']='executing';self._save(item)
        try:
            result=binding[0](a['action_args'])
            if not isinstance(result,dict) or not result.get('receipt_id') or result.get('status','succeeded') not in ('succeeded','failed','unknown'):
                raise ValueError('Action needs a traceable receipt_id and outcome')
            status=result.get('status','succeeded');receipt={**result,'status':status}
        except Exception as error:
            # Post-invocation exception or schema-invalid response: side effect may have
            # already succeeded remotely. Mark status='unknown' (no synthetic 'failed' receipt)
            # so undo refuses premature compensation until readback settles it.
            receipt={'receipt_id':None,'status':'unknown','detail':'动作结果待核实（执行异常或回执无效），不会盲目补偿或重放','error_type':type(error).__name__};status='unknown'
        with self._transaction():
            for item in group:
                current=self._row(item['approval_id']);current['status']=status;current['receipt']=receipt;self._save(current)
            current=self._row(approval_id)
        return self._public(current)


def create_core_approval_service(store, transport, action_bindings, *, hermes_service='hermes', clock=time.time):
    """I0 composition with existing Core Store and real profile-bound transport.

    action_bindings maps a host-registered kind to (execute, compensate_or_None).
    This constructor does not enroll sample actions or make outbound calls.
    """
    native = NativeHermesApproval(transport, hermes_service)
    authority = ApprovalAuthority(store, approve=native.approve, stop=native.stop,
                                  read_run=native.run, clock=clock)
    for kind, binding in action_bindings.items():
        authority.bind_action(kind, *binding)
    return authority


# Pinned Runs lifecycle/producer plus executor, native waiter and terminal effect.
# All edits target a caller-selected checkout; runtime mounting is explicit.
def _approval_runtime():
    # Keep this file usable as a standalone source-patching CLI. Only the
    # installed runtime needs the plugin; never manufacture fallback state.
    from mimi_orchestration import approval_runtime
    return approval_runtime


def __getattr__(name):
    # Legacy explicit imports resolve to the SAME objects as the plugin.
    # Unknown attribute probes must not load the runtime during patching.
    if name in ('_native_call', '_effect_active', 'managed_child_approval_scope',
                'managed_child_interactive_scope'):
        return getattr(_approval_runtime(), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


NATIVE_RUNS_MARK = '# ui26-native-approval-enrollment-v1'
NATIVE_RUNS_ANCHOR = '        self._set_run_status(run_id, "waiting_for_approval", last_event="approval.request", approval=event)\n'


class NativeRunApprovalBridge:
    """Native tool identity -> original consent -> Core claim -> original effect.

    bind_agent/call_scope/native_pending/effect are wired by the pinned source
    patches. The native waiter owns deadline and first settlement. Runs supplies
    no native message_id: legacy UI cards get an explicitly UI-only key.
    gated_call remains the a2 explicit guard adapter, not the native entry point.
    """
    def __init__(self, authority):
        self.authority = authority

    def gated_call(self, run, *, identity, message_id, deadline, action_kind,
                   action_args, guard, room=False):
        native_call = _approval_runtime()._native_call
        if native_call.get() is not None:
            raise ApprovalError(503, 'NESTED_APPROVAL_CALL', 'One native approval call per scope')
        if run.approval_session_key != run.run_id:
            raise ApprovalError(503, 'NATIVE_RUN_SCOPE', 'Approval session must be the original run')
        # Snapshot mutable host arguments before waiting. The executor receives
        # this exact persisted payload even if the caller later mutates its copy.
        args = json.loads(json.dumps(action_args))
        call = dict(bridge=self, run=run, identity=dict(identity), message_id=message_id,
                    deadline=deadline, action_kind=action_kind, action_args=args,
                    room=room, approval_id=None)
        token = native_call.set(call)
        try:
            permitted = guard()  # Original consent only; may call the native notifier.
            if call['approval_id'] is None:
                raise ApprovalError(503, 'NATIVE_PENDING_MISSING',
                                    'Guard produced no enrolled native approval; effect not dispatched')
            if permitted is not True:
                raise ApprovalError(409, 'NATIVE_GUARD_NOT_APPROVED',
                                    'Native guard did not permit continuation; effect not dispatched')
            # The native guard's success value is deliberately not an authority.
            # A direct native answer cannot bypass the persisted Core decision.
            return self.authority.execute(call['approval_id'])
        finally:
            native_call.reset(token)

    def pending(self, run, event):
        """Called after native redaction/choice construction, before SSE/status."""
        native_call = _approval_runtime()._native_call
        call = native_call.get()
        if call is not None and call.get('native'):
            return self.native_pending(run, event, call)
        if call is None or call['bridge'] is not self or call['run'] is not run:
            raise ApprovalError(503, 'NATIVE_CALL_UNBOUND',
                                'Native tool guard/effect scope is missing; approval not published')
        request_id = event.get('request_id')
        if not isinstance(request_id, str) or not request_id or request_id != request_id.strip() or len(request_id) > 256:
            raise ApprovalError(503, 'NATIVE_REQUEST_MISSING', 'Original native request_id required')
        owner, profile = self.authority._identity(call['identity'], run.session_id)
        approval_id = 'native_' + hashlib.sha256(json.dumps(
            [owner, profile, run.run_id, request_id], separators=(',', ':')).encode()).hexdigest()
        if call['approval_id'] not in (None, approval_id):
            raise ApprovalError(503, 'NATIVE_REQUEST_CHANGED', 'One exact native request per tool call')
        choices = list(event['choices'])
        if call['room']:
            choices = [choice for choice in choices if choice in ('once', 'deny')]
        a = self.authority.register_pending(
            call['identity'], approval_id=approval_id, request_id=request_id,
            session_id=run.session_id, run_id=run.run_id, message_id=call['message_id'],
            summary=event.get('command') or event.get('description') or '',
            allowed_choices=choices, deadline=call['deadline'], action_kind=call['action_kind'],
            action_args=call['action_args'], room=call['room'])
        call['approval_id'] = a['approval_id']
        if a['status'] != 'pending':
            raise ApprovalError(409, 'NATIVE_REQUEST_RESOLVED',
                                'Native request is no longer pending; read its original Core result')
        return {key: a[key] for key in ('approval_id', 'request_id', 'session_id', 'run_id',
                                        'message_id', 'deadline', 'allowed_choices')} | {'choices': choices}


    def bind_agent(self, agent, run):
        """Runs lifecycle supplies the original run and trusted host identity."""
        if not callable(getattr(self, 'identity_for_run', None)):
            raise ApprovalError(503, 'NATIVE_IDENTITY_UNBOUND', 'Host identity_for_run is required')
        identity = dict(self.identity_for_run(run))
        self.authority._identity(identity, run.session_id)
        if run.approval_session_key != run.run_id:
            raise ApprovalError(503, 'NATIVE_RUN_SCOPE', 'Expected run-scoped native approvals')
        absent = object()
        old = getattr(agent, '_ui26_approval_context', absent)
        agent._ui26_approval_context = (self, run, identity)
        def restore(value):
            if value is absent:
                del agent._ui26_approval_context
            else:
                agent._ui26_approval_context = value
        return old, restore

    @contextlib.contextmanager
    def call_scope(self, run, identity, ref):
        native_call = _approval_runtime()._native_call
        if native_call.get() is not None:
            raise ApprovalError(503, 'NESTED_APPROVAL_CALL', 'Nested tool approval scope is unsupported')
        if not ref.call_id:
            raise ApprovalError(503, 'NATIVE_CALL_ID_MISSING', 'Original tool_call_id required')
        kind = 'native_call_' + hashlib.sha256(json.dumps(
            [*self.authority._identity(identity,run.session_id),run.run_id,ref.call_id],
            separators=(',', ':')).encode()).hexdigest()
        call = dict(native=True, bridge=self, run=run, identity=identity, ref=ref,
                    action_kind=kind, approval_ids=[], wait_entry=None, effect=None,
                    effect_started=False, receipt=None)
        def action(args):
            if call['effect'] is None or args != call['ref'].args:
                raise ApprovalError(409,'NATIVE_ACTION_CHANGED','Final tool args differ from consent')
            try:
                result = call['effect']()  # The original native effect closure, exactly once.
            except Exception as error:
                call['exception'] = error
                raise
            try:
                value = json.loads(result) if isinstance(result,str) else result
            except (ValueError,TypeError):
                value = None
            # A background launch or unclassified result is not completion.
            status = 'unknown'
            if isinstance(value,dict):
                if value.get('error') or value.get('status') in ('blocked','error','failed'):
                    status = 'failed'
                elif value.get('exit_code') is not None:
                    status = 'succeeded' if value['exit_code']==0 else 'failed'
                elif value.get('ok') is True or value.get('status') in ('ok','succeeded','success'):
                    status = 'succeeded'
            return dict(receipt_id='receipt_'+uuid.uuid4().hex,status=status,native_result=result,
                        native_tool_call_id=ref.call_id)
        compensation = (self.compensation_for_call(run,ref)
                        if callable(getattr(self,'compensation_for_call',None)) else None)
        # Replacing a live closure for this identity could redirect an older claim.
        with self.authority._transaction():
            prior=self.authority.conn.execute(
                'SELECT document FROM ui26_approvals WHERE run_id=?', (run.run_id,)).fetchall()
            if any(json.loads(row[0]).get('action_kind')==kind for row in prior):
                raise ApprovalError(409,'NATIVE_CALL_REPLAY','Native tool call already has a durable approval')
        with self.authority.lock:
            previous = self.authority.actions.get(kind)
            if previous is not None:
                raise ApprovalError(409,'NATIVE_CALL_REPLAY','Native tool call identity already bound')
            self.authority.bind_action(kind,action,compensation)
        token = native_call.set(call)
        try:
            yield call
        finally:
            if call['approval_ids'] and not call['effect_started']:
                with self.authority._transaction():
                    for approval_id in call['approval_ids']:
                        a=self.authority._row(approval_id)
                        if a['status'] in ('pending','authorized'):
                            a['status']='denied'
                            a['not_executed_reason']='native_policy_did_not_reach_effect'
                            self.authority._save(a)
            native_call.reset(token)
            # No pending request: no durable action needs this transient closure.
            if not call['approval_ids']:
                with self.authority.lock:
                    self.authority.actions.pop(kind,None)

    def native_pending(self, run, event, call):
        if call['bridge'] is not self or call['run'] is not run or call['effect_started']:
            raise ApprovalError(503,'NATIVE_CALL_UNBOUND','Approval requires a pre-effect native scope')
        entry = call['wait_entry']
        request_id = event.get('request_id')
        if entry is None or request_id != entry.data.get('request_id'):
            raise ApprovalError(503,'NATIVE_REQUEST_MISSING','Exact native waiter request required')
        owner,profile = self.authority._identity(call['identity'],run.session_id)
        approval_id = 'native_' + hashlib.sha256(json.dumps(
            [owner,profile,run.run_id,request_id],separators=(',',':')).encode()).hexdigest()
        choices = list(event['choices'])
        # Native room policy and native choice construction run first.
        room = run.agent_kwargs.get('room_dispatch') is not None
        if room:
            choices = [c for c in choices if c in ('once','deny')]
        try:
            from tools.approval_context import _get_approval_timeout
            timeout_s = max(_get_approval_timeout(), 0)
        except ModuleNotFoundError as exc:
            if exc.name not in ('tools', 'tools.approval_context'):
                raise
            timeout_s = max(getattr(self.authority, 'effect_wait_timeout', 300.0), 0)
        # Estimate for the first card only. The real _poll_event deadline below
        # replaces it; Core expiry does NOT compete with first-settlement waiting.
        deadline = self.authority.clock() + timeout_s
        a = self.authority.register_pending(call['identity'],approval_id=approval_id,
            request_id=request_id,session_id=run.session_id,run_id=run.run_id,
            summary=event.get('command') or event.get('description') or 'Native tool approval',
            allowed_choices=choices,deadline=deadline,native_waiter=True,
            action_kind=call['action_kind'],action_args=json.loads(json.dumps(call['ref'].args)),room=room,
            tool_call_id=getattr(call['ref'], 'call_id', None),
            tool_name=getattr(call['ref'], 'name', None))
        if a['status']!='pending':
            raise ApprovalError(409,'NATIVE_REQUEST_RESOLVED','Read the original request result')
        call['approval_ids'].append(approval_id)
        call['wait_approval_id']=approval_id
        card = {key:a[key] for key in ('approval_id','request_id','session_id','run_id',
            'message_id','message_id_source','card_correlation_id','deadline','native_waiter',
            'allowed_choices','tool_call_id','tool_name')}
        if a.get('generation') is not None:
            card['generation'] = a['generation']
        if a.get('grant_id') is not None:
            card['grant_id'] = a['grant_id']
        return card | {'choices':choices}

    def _enforce_side_effect_approval(self, call, side_effect):
        """Enroll and block on a Core-owned approval item BEFORE side-effect execution."""
        authority = self.authority
        run = call['run']
        ref = call['ref']
        identity = call['identity']
        needs_approval, forbid_auto_grant = authority.requires_side_effect_approval(
            identity, run.session_id, side_effect, run_id=run.run_id,
        )
        if not needs_approval:
            return None
        owner, profile = authority._identity(identity, run.session_id)
        request_id = 'side_effect_' + hashlib.sha256(json.dumps(
            [owner, profile, run.run_id, getattr(ref, 'call_id', ''), side_effect.tool_name],
            separators=(',', ':'),
        ).encode()).hexdigest()[:24]
        approval_id = 'native_' + hashlib.sha256(json.dumps(
            [owner, profile, run.run_id, request_id], separators=(',', ':'),
        ).encode()).hexdigest()
        room = (getattr(run, 'agent_kwargs', None) or {}).get('room_dispatch') is not None
        choices = ['once', 'deny'] if (room or forbid_auto_grant) else ['once', 'session', 'always', 'deny']
        timeout_s = max(float(getattr(authority, 'effect_wait_timeout', 300.0)), 0.0)
        deadline = authority.clock() + timeout_s
        try:
            a = authority.register_pending(
                identity,
                approval_id=approval_id,
                request_id=request_id,
                session_id=run.session_id,
                run_id=run.run_id,
                summary=side_effect.summary,
                allowed_choices=choices,
                deadline=deadline,
                native_waiter=False,
                action_kind=call['action_kind'],
                action_args=json.loads(json.dumps(ref.args)),
                room=room,
                tool_call_id=getattr(ref, 'call_id', None),
                tool_name=getattr(ref, 'name', None),
                side_effect_category=side_effect.category,
                forbid_auto_grant=forbid_auto_grant,
            )
        except ApprovalError as err:
            return json.dumps({
                'error': str(err),
                'status': 'cancelled',
                'code': err.code,
                'tool_call_id': getattr(ref, 'call_id', None),
                'not_executed_reason': err.code,
            })

        call['approval_ids'].append(approval_id)
        wait_event = authority.register_effect_waiter(approval_id, run_id=run.run_id)
        try:
            # Notify live session SSE subscribers if a session stream is bound.
            session_events = getattr(self, 'session_events', None)
            if isinstance(session_events, dict) and run.run_id in session_events:
                try:
                    card = {
                        'approval_id': a['approval_id'],
                        'request_id': a['request_id'],
                        'session_id': a['session_id'],
                        'run_id': a['run_id'],
                        'message_id': a['message_id'],
                        'summary': a['summary'],
                        'deadline': a['deadline'],
                        'allowed_choices': a['allowed_choices'],
                        'choices': list(a['allowed_choices']),
                        'tool_call_id': a.get('tool_call_id'),
                        'tool_name': a.get('tool_name'),
                        'side_effect_category': a.get('side_effect_category'),
                    }
                    session_events[run.run_id].enqueue('approval.request', card)
                except Exception:
                    pass

            while True:
                current = authority.read(approval_id, identity)
                if current['status'] != 'pending':
                    break
                remaining = current['deadline'] - authority.clock()
                if remaining <= 0:
                    current = authority.read(approval_id, identity)
                    break
                wait_event.wait(timeout=min(0.05, remaining))
                wait_event.clear()

            if current['status'] == 'authorized':
                return 'AUTHORIZED'
            return json.dumps({
                'error': f"Side-effect action blocked: approval {current['status']}",
                'status': current['status'],
                'code': 'APPROVAL_REQUIRED_BLOCKED',
                'approval_id': approval_id,
                'tool_call_id': getattr(ref, 'call_id', None),
                'not_executed_reason': current.get('not_executed_reason') or current['status'],
            })
        finally:
            authority.unregister_effect_waiter(approval_id)

    def effect(self, call, execute):
        if call['effect_started']:
            raise ApprovalError(409,'NATIVE_EFFECT_REPLAY','Native effect closure already claimed')
        call['effect_started']=True
        if not call['approval_ids']:
            # Close coalesced follower Core bypass: if a sibling parallel call in this run
            # already enrolled a Core approval for the same tool & args, this call MUST NOT
            # execute outside Core approval/receipt/replay tracking.
            authority = getattr(self, 'authority', None)
            run = call.get('run')
            ref = call.get('ref')
            if authority is not None and run is not None and ref is not None and getattr(authority, 'conn', None) is not None:
                ref_name = getattr(ref, 'name', None)
                ref_args = getattr(ref, 'args', None)
                with authority._transaction():
                    rows = authority.conn.execute(
                        'SELECT document FROM ui26_approvals WHERE run_id=?', (run.run_id,)
                    ).fetchall()
                for (raw_doc,) in rows:
                    try:
                        doc = json.loads(raw_doc)
                    except ValueError:
                        continue
                    if doc.get('action_args') == ref_args and (
                        doc.get('tool_name') is None or doc.get('tool_name') == ref_name
                    ):
                        return json.dumps({
                            'error': 'Coalesced parallel tool call requires durable Core approval enrollment',
                            'status': 'denied',
                            'code': 'NATIVE_COALESCED_BYPASS_BLOCKED',
                            'tool_call_id': getattr(ref, 'call_id', None),
                        })
                # Enforce Core side-effect file-write approval gate before any disk mutation!
                side_effect = classify_side_effect_action(ref_name, ref_args)
                if side_effect is not None:
                    gate_outcome = self._enforce_side_effect_approval(call, side_effect)
                    if gate_outcome is not None and gate_outcome != 'AUTHORIZED':
                        return gate_outcome
            if not call['approval_ids']:
                # Native policy may allow a genuinely safe read-only / pre-authorized call.
                return execute()
        call['effect']=execute
        ids=call['approval_ids']
        a=self.authority.execute(ids[-1],related_ids=ids[:-1])
        call['receipt']=a
        if a['status'] not in ('succeeded','failed','unknown') or not a.get('receipt'):
            return json.dumps({'error':'Native action was not executed','status':a['status'],
                               'approval_id':a['approval_id']})
        receipt=a['receipt']
        if 'native_result' not in receipt:
            if call.get('exception') is not None:
                raise call['exception']
            raise ApprovalError(503,'NATIVE_EFFECT_FAILED','Native effect raised; see execution receipt')
        return receipt['native_result']


def _interactive_session_call(approval, context):
    """Only a live, session-owned UI call with a registered waiter is interactive."""
    native_call = _approval_runtime()._native_call
    call = native_call.get()
    if not call or not call.get('native') or call.get('effect_started'):
        return False
    run, bridge = call['run'], call['bridge']
    managed = getattr(bridge, 'managed_runs', {}).get(run.run_id)
    if (run.run_id not in bridge.session_events and (managed is None or managed['run'] is not run)):
        return False
    if (
            context._is_cron_approval_context() or context._is_single_query_approval_context() or
            approval.get_current_session_key() != run.run_id or
            approval._gateway_notify_cb(run.run_id) is None):
        return False
    from ui26_native_turn import _CURRENT
    binding = _CURRENT.get()
    if binding is None:
        return False
    binding.validate()
    bridge.authority._identity(bridge.identity_for_run(run), run.session_id)
    return True


def _install_session_presence(approval, context):
    if getattr(approval, '_ui26_presence_installed', False):
        return
    original_presence = approval._presence
    original_unattended = approval._unattended_contexts
    def presence(*args, **kwargs):
        result = original_presence(*args, **kwargs)
        if _interactive_session_call(approval, context):
            return result[0], result[1], True, result[3]
        return result
    def unattended():
        rows = original_unattended()
        if _interactive_session_call(approval, context):
            return [row for row in rows if row.name != 'unattended']
        return rows
    approval._presence = presence
    approval._unattended_contexts = unattended
    approval._ui26_presence_installed = True


def _native_allow_coalesce():
    native_call = _approval_runtime()._native_call
    call = native_call.get()
    # Inside a Core-bound native tool call scope, each parallel tool_call_id must
    # enroll its own Core approval rather than silently coalescing onto a leader.
    return not (call is not None and call.get('native'))


def _native_bind_wait(notify, entry):
    native_call = _approval_runtime()._native_call
    call=native_call.get()
    if call is not None and call.get('native'):
        call['wait_entry']=entry
    return notify


def _native_wait_deadline(event, deadline):
    native_call = _approval_runtime()._native_call
    call=native_call.get()
    if call is None or not call.get('native') or call.get('wait_entry') is None:
        return
    if event is not call['wait_entry'].event or not call.get('wait_approval_id'):
        return  # coalesced leader belongs to another call
    authority=call['bridge'].authority
    with authority._transaction():
        a=authority._row(call['wait_approval_id'])
        a['deadline']=time.time()+max(deadline-time.monotonic(),0)
        a['deadline_source']='native_poll_event'
        authority._save(a)


def _native_wait_result(result):
    native_call = _approval_runtime()._native_call
    call=native_call.get()
    if call is None or not call.get('native') or not call.get('wait_approval_id'):
        return result
    authority=call['bridge'].authority
    with authority._transaction():
        a=authority._row(call['wait_approval_id'])
        a['native_decision']=dict(result)
        choice=result.get('choice')
        if a['status'] in ('pending','authorized'):
            if result.get('notify_failed') or result.get('cancelled'):
                a['status']='cancelled'
            elif not result.get('resolved'):
                a['status']='expired'
            elif choice=='deny':
                a['status']='denied'
            elif choice in a['allowed_choices'] and choice in ('once','session','always'):
                a['status']='authorized'
                a['authorization']={'status':'accepted','choice':choice,'source':'native_waiter'}
            else:
                a['status']='denied'
        authority._save(a)
    call['wait_entry']=None
    call['wait_approval_id']=None
    return result


def _native_guarded_effect(execute):
    # Runs at the final closure, AFTER the native approval wait/claim.
    native_call = _approval_runtime()._native_call
    effect_active = _approval_runtime()._effect_active
    def current_effect():
        try:
            from ui26_native_turn import guard_current
        except ModuleNotFoundError as exc:
            if exc.name != 'ui26_native_turn':
                raise
        else:
            guard_current()
        return execute()
    call=native_call.get()
    active = effect_active.get()
    if call is None or not call.get('native'):
        return current_effect()
    if active is not None and active[0] is call and active[1]['live']:
        return current_effect()
    def execute_claimed():
        lease = {'live': True}
        token = effect_active.set((call, lease))
        try:
            return current_effect()
        finally:
            lease['live'] = False
            effect_active.reset(token)
    return call['bridge'].effect(call, execute_claimed)


def install_native_approval_bridge(adapter, authority, *, identity_for_run=None, compensation_for_call=None):
    """Mount the U11 runtime on an isolated/host API adapter; no network or file I/O."""
    existing = getattr(adapter, '_ui26_approval_bridge', None)
    if existing is not None:
        if existing.authority is not authority:
            raise ValueError('A different native approval authority is already mounted')
        return existing
    bridge = NativeRunApprovalBridge(authority)
    bridge.session_events = {}
    bridge.managed_runs = {}
    bridge.managed_lock = threading.RLock()
    native_approve, native_stop, native_read = authority.approve, authority.stop, authority.read_run
    def managed_lookup(run_id):
        with bridge.managed_lock: return bridge.managed_runs.get(run_id)
    def validate_managed(row):
        proof = row['binding'].validate()
        current = bridge.identity_for_run(row['run'])
        if (bridge.authority._identity(current, row['run'].session_id) != row['owner'] or
                not isinstance(proof, dict) or
                (proof.get('principal'), proof.get('core_profile')) != row['owner'] or
                row['run'].session_id not in (proof.get('native_sid'), proof.get('effective_native_sid'))):
            raise PermissionError('managed_approval_identity_changed')
    def approve(run_id, choice, request_id):
        row = managed_lookup(run_id)
        if row is None: return native_approve(run_id, choice, request_id)
        validate_managed(row)
        from tools.approval import resolve_gateway_approval
        count = resolve_gateway_approval(run_id, choice, request_id=request_id)
        if count != 1: raise ApprovalError(409, 'NATIVE_APPROVAL_NOT_PENDING', 'Native child waiter is no longer pending')
        return {'run_id':run_id, 'choice':choice, 'request_id':request_id, 'resolved':count}
    def stop(run_id):
        row = managed_lookup(run_id)
        if row is None: return native_stop(run_id)
        validate_managed(row)
        row['stop']()
        return {'run_id':run_id, 'status':'stopping'}
    def read(run_id):
        row = managed_lookup(run_id)
        if row is None:
            if native_read is None: raise ApprovalError(503,'NATIVE_RUN_UNAVAILABLE','Original native run unavailable')
            return native_read(run_id)
        validate_managed(row)
        return {'run_id':run_id, 'status':'stopping' if row['stopped']() else 'running'}
    authority.approve, authority.stop, authority.read_run = approve, stop, read
    if authority.read_run is None:
        def read_original_run(run_id):
            current = adapter._run_statuses.get(run_id)
            if current is None:
                raise ApprovalError(503, 'NATIVE_RUN_UNAVAILABLE', 'Original native run is no longer readable')
            return dict(current)
        authority.read_run = read_original_run
    bridge.identity_for_run = identity_for_run
    bridge.compensation_for_call = compensation_for_call
    # Runtime functions are mounted on the patched native leaves, never installed files.
    import importlib
    import sys
    waiter = sys.modules.get("tools.approval_gateway_wait")
    terminal = sys.modules.get("tools.terminal_tool")
    if identity_for_run is not None:
        waiter = importlib.import_module("tools.approval_gateway_wait")
        terminal = importlib.import_module("tools.terminal_tool")
    if waiter is None or terminal is None:
        adapter._ui26_approval_bridge = bridge
        return bridge
    waiter._ui26_bind_wait = _native_bind_wait
    waiter._ui26_wait_deadline = _native_wait_deadline
    waiter._ui26_wait_result = _native_wait_result
    waiter._ui26_allow_coalesce = _native_allow_coalesce
    terminal._ui26_guarded_effect = _native_guarded_effect
    approval = importlib.import_module("tools.approval")
    approval_context = importlib.import_module("tools.approval_context")
    _install_session_presence(approval, approval_context)
    executor = importlib.import_module("agent.tool_executor")
    executor._ui26_outer_effect = _native_guarded_effect
    adapter._ui26_approval_bridge = bridge
    if getattr(adapter, 'gateway_runner', None) is not None:
        adapter.gateway_runner._ui26_approval_bridge = bridge
    return bridge


class _SessionApprovalQueue:
    """Publish into the ORIGINAL Session queue; no transport or message row."""
    def __init__(self, events):
        self.events = events

    def put_nowait(self, event):
        payload = dict(event)
        self.events.enqueue(payload.pop('event'), payload)


def _prepare_session_approval(adapter, session_id, run_id, profile, api):
    """Called on the native event loop, after the Session route claimed its run."""
    bridge = getattr(adapter, '_ui26_approval_bridge', None)
    if bridge is None or run_id not in bridge.session_events:
        return None  # Other native routes retain their own lifecycle.
    from gateway.platforms.api_server_runs import _RunLaunch, _make_approval_notify
    events = bridge.session_events[run_id]
    if (events.session_id != session_id or events.run_id != run_id
            or run_id not in adapter._run_owners):
        raise ApprovalError(503, 'SESSION_RUN_UNOWNED', 'Original Session run ownership required')
    run = _RunLaunch(owner=adapter, run_id=run_id, queue=_SessionApprovalQueue(events),
        session_id=session_id, gateway_session_key=None, declared_selected=False,
        user_message='', conversation_history=[], session_history_delivery=False,
        agent_kwargs={'room_dispatch':None}, request_profile=profile,
        browser_control_principal=api._api_request_browser_control_principal.get(),
        browser_control_transport_family=api._api_request_browser_control_transport_family.get())
    # Resolve trusted ownership before making an approval namespace observable.
    bridge.authority._identity(bridge.identity_for_run(run), session_id)
    notify = _make_approval_notify(adapter, run, _api_server=api)
    return bridge, run, notify


def _start_session_approval(scope, agent, adapter):
    """Executor-thread bindings mirror Runs and unwind independently of identity hooks."""
    if scope is None:
        return lambda: None
    from tools.approval import register_gateway_notify, unregister_gateway_notify
    from tools.approval_context import set_current_session_key, reset_current_session_key
    bridge, run, notify = scope
    old, restore = bridge.bind_agent(agent, run)
    token = set_current_session_key(run.run_id)
    try:
        register_gateway_notify(run.run_id, notify)
        adapter._run_approval_sessions[run.run_id] = run.run_id
    except BaseException:
        reset_current_session_key(token)
        restore(old)
        raise
    def cleanup():
        try:
            unregister_gateway_notify(run.run_id)
        finally:
            adapter._run_approval_sessions.pop(run.run_id, None)
            reset_current_session_key(token)
            restore(old)
    return cleanup


SESSION_APPROVAL_MARK = '# ui26-session-approval-v1'


def patch_native_session_source(source):
    """Add only Session seams; disjoint U01 identity anchors remain byte intact.

    Exact anchors, method membership and marker payloads are validated before
    any target write. U01 can be applied before or after this transformation.
    """
    import ast
    edits = [
        ('        queue, _event_payload = events.queue, events.payload\n',
         '        queue, _event_payload = events.queue, events.payload\n'
         '        self._ui26_approval_bridge.session_events[run_id] = events  '+SESSION_APPROVAL_MARK+'\n'),
        ('                self._release_run_owner_if_forgotten(run_id)\n',
         '                self._release_run_owner_if_forgotten(run_id)\n'
         '                self._ui26_approval_bridge.session_events.pop(run_id, None)  '+SESSION_APPROVAL_MARK+'\n'),
        ('        request_browser_control_transport_family = _api_request_browser_control_transport_family.get()\n',
         '        request_browser_control_transport_family = _api_request_browser_control_transport_family.get()\n'
         '        from patch_hermes_approval import _prepare_session_approval, _start_session_approval  '+SESSION_APPROVAL_MARK+'\n'
         '        ui26_approval_scope = _prepare_session_approval(self, session_id, active_run_id, request_profile, sys.modules[__name__])\n'),
        ('                agent = None\n                from agent.notification_presentation import notification_turn\n',
         '                agent = None\n                ui26_approval_cleanup = lambda: None  '+SESSION_APPROVAL_MARK+'\n'
         '                from agent.notification_presentation import notification_turn\n'),
        ('                        session_model=session_model, confirmed_runtime_lock=confirmed_runtime_lock)\n',
         '                        session_model=session_model, confirmed_runtime_lock=confirmed_runtime_lock)\n'
         '                    ui26_approval_cleanup = _start_session_approval(ui26_approval_scope, agent, self)  '+SESSION_APPROVAL_MARK+'\n'),
        ('                    clear_session_vars(tokens)\n        self._activate_admitted_request()\n',
         '                    try:  '+SESSION_APPROVAL_MARK+'\n'
         '                        ui26_approval_cleanup()\n'
         '                    finally:\n'
         '                        clear_session_vars(tokens)\n        self._activate_admitted_request()\n'),
    ]
    tree = ast.parse(source)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'APIServerAdapter')
    required = {'_handle_session_chat_stream', '_run_agent'}
    if not required.issubset({getattr(n,'name',None) for n in cls.body}):
        raise ValueError('Pinned Session methods missing')
    if SESSION_APPROVAL_MARK in source:
        if source.count(SESSION_APPROVAL_MARK) != len(edits) or any(source.count(new) != 1 for _,new in edits):
            raise ValueError('Incomplete or changed Session approval patch')
        return source
    for old, new in edits:
        if source.count(new) == 1:
            continue
        if source.count(old) != 1:
            raise ValueError('Pinned Session approval anchor missing/ambiguous: '+old.strip())
        source = source.replace(old, new, 1)
    compile(source, 'gateway/platforms/api_server.py', 'exec')
    return source


def _patch_multi_approval_set_run_status(text):
    old_block = (
        '    current.update(fields)\n'
        '    shutdown_requested_at = getattr(self, "_run_shutdown_requested_at", None)\n'
        '    if shutdown_requested_at is not None and status not in TERMINAL_STATUSES:\n'
        '        current.setdefault("shutdown_requested_at", shutdown_requested_at)\n'
        '    if status != "waiting_for_approval":\n'
        '        current.pop("approval", None)'
    )
    new_block = (
        '    incoming_approval = fields.pop("approval", None) if status == "waiting_for_approval" else None\n'
        '    current.update(fields)\n'
        '    shutdown_requested_at = getattr(self, "_run_shutdown_requested_at", None)\n'
        '    if shutdown_requested_at is not None and status not in TERMINAL_STATUSES:\n'
        '        current.setdefault("shutdown_requested_at", shutdown_requested_at)\n'
        '    pending_map = dict(current.get("pending_approvals") or {})\n'
        '    if status == "waiting_for_approval":\n'
        '        if isinstance(incoming_approval, dict):\n'
        '            req_key = str(incoming_approval.get("request_id") or incoming_approval.get("approval_id") or f"approval-{len(pending_map) + 1}")\n'
        '            pending_map[req_key] = dict(incoming_approval)\n'
        '        if pending_map:\n'
        '            current["pending_approvals"] = pending_map\n'
        '            current["approval"] = next(iter(pending_map.values()))\n'
        '        elif incoming_approval is not None:\n'
        '            current["approval"] = incoming_approval\n'
        '    elif status in TERMINAL_STATUSES:\n'
        '        current.pop("approval", None)\n'
        '        current.pop("pending_approvals", None)\n'
        '    else:\n'
        '        if not pending_map:\n'
        '            current.pop("approval", None)\n'
        '            current.pop("pending_approvals", None)\n'
        '        else:\n'
        '            current["status"] = "waiting_for_approval"\n'
        '            current["pending_approvals"] = pending_map\n'
        '            current["approval"] = next(iter(pending_map.values()))'
    )
    return text.replace(old_block, new_block, 1)


def _patch_multi_approval_mark_run_event(text):
    old_line = '    self._set_run_status(run_id, "running", last_event=name)'
    new_block = (
        '    next_status = "running"\n'
        '    if name == "approval.responded":\n'
        '        current = self._run_statuses.get(run_id, {})\n'
        '        pending_map = dict(current.get("pending_approvals") or {})\n'
        '        req_id = fields.get("request_id")\n'
        '        if req_id and req_id in pending_map:\n'
        '            pending_map.pop(req_id, None)\n'
        '        elif not req_id or int(fields.get("resolved") or 0) >= len(pending_map):\n'
        '            pending_map.clear()\n'
        '        elif pending_map:\n'
        '            pending_map.pop(next(iter(pending_map)), None)\n'
        '        if pending_map:\n'
        '            current["pending_approvals"] = pending_map\n'
        '            current["approval"] = next(iter(pending_map.values()))\n'
        '            next_status = "waiting_for_approval"\n'
        '        else:\n'
        '            current.pop("pending_approvals", None)\n'
        '            current.pop("approval", None)\n'
        '    self._set_run_status(run_id, next_status, last_event=name)'
    )
    return text.replace(old_line, new_block, 1)


def patch_native_runs_source(source):
    """Exact pinned notification insertion; no speculative tool-dispatch edits.

    Enrollment runs AFTER native command redaction and choice construction and
    BEFORE the pending event becomes observable. Missing hooks raise, so an
    unguarded call cannot silently fall back to the old success path.
    """
    import ast
    source = _patch_native_function(source,'_run_agent_sync','80c3bf74a1546c41fc6cf0ff9e5e531328b2aa861b5b94f48d7a0ff9b63bf5d2','358b1f45d1eb0fc9220a35587976fb90b1807aa1e72b8d0eb37e936f316a01a2',lambda t: t.replace('            register_gateway_notify(run.approval_session_key, approval_notify)', '            register_gateway_notify(run.approval_session_key, approval_notify)\n            resets.append(self._ui26_approval_bridge.bind_agent(agent, run))'))
    source = _patch_native_function(source,'_set_run_status','f0743b731ece1b41029fd6a1cbb67f90ffa5cf48991db02594bc3ff3b7e04742','d0e34430b6bf3d1de3d7952e1c342ee146dcba69ee6cc0e73352072683116c0c',_patch_multi_approval_set_run_status)
    source = _patch_native_function(source,'_mark_run_event','22c8662218d87c465cd6dea27744bc9acda4b28385e73cc46b6171349c9dd76e','cf228e452c8425aaf0f41ba31e2f37737b1ebbae7f742f083aef737307ec5a9e',_patch_multi_approval_mark_run_event)
    tree = ast.parse(source)
    notify = next((n for n in tree.body if isinstance(n, ast.FunctionDef)
                   and n.name == '_make_approval_notify'), None)
    if notify is None or [a.arg for a in notify.args.args] != ['self', 'run'] or [a.arg for a in notify.args.kwonlyargs] != ['_api_server']:
        raise ValueError('Pinned _make_approval_notify(self, run, *, _api_server) not found')
    insertion = ('        ' + NATIVE_RUNS_MARK + '\n'
                 '        event.update(self._ui26_approval_bridge.pending(run, event))\n')
    if NATIVE_RUNS_MARK in source:
        if source.count(insertion + NATIVE_RUNS_ANCHOR) != 1:
            raise ValueError('Native approval patch marker/anchor changed')
        return source
    if source.count(NATIVE_RUNS_ANCHOR) != 1:
        raise ValueError('Pinned approval publication anchor not found once')
    result = source.replace(NATIVE_RUNS_ANCHOR, insertion + NATIVE_RUNS_ANCHOR)
    ast.parse(result)
    return result



# Function-body hashes pin only the direct seams; no installed/global patching.
def _patch_native_function(source, name, original_hash, patched_hash, transform):
    import ast
    tree=ast.parse(source)
    nodes=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name]
    if len(nodes)!=1:
        raise ValueError('Pinned native function missing: '+name)
    node=nodes[0]
    text=ast.get_source_segment(source,node)
    digest=hashlib.sha256(text.encode()).hexdigest()
    if digest==patched_hash:
        return source
    allowed_orig = (original_hash,) if isinstance(original_hash, str) else tuple(original_hash)
    if digest not in allowed_orig:
        raise ValueError('Pinned native source drift: '+name)
    replacement=transform(text)
    if hashlib.sha256(replacement.encode()).hexdigest()!=patched_hash:
        raise ValueError('Native patch transform mismatch: '+name)
    lines=source.splitlines(keepends=True)
    lines[node.lineno-1:node.end_lineno]=[replacement+'\n']
    result=''.join(lines)
    ast.parse(result)
    return result


def _scope_native_dispatch(text):
    import ast
    node=ast.parse(text).body[0]
    start=node.body[1].lineno-1  # retain native docstring
    lines=text.splitlines()
    head=lines[:start]
    body=lines[start:]
    return '\n'.join(head+[
        '    _ui26_context = getattr(agent, "_ui26_approval_context", None)',
        '    _ui26_manager = (contextlib.nullcontext() if _ui26_context is None else',
        '        _ui26_context[0].call_scope(_ui26_context[1], _ui26_context[2], ref))',
        '    with _ui26_manager:',
    ]+['    '+line if line else '' for line in body]).replace(
        'lambda: execute(ref.args))',
        'lambda: execute(ref.args) if ref.name == "terminal" else _ui26_outer_effect(lambda: execute(ref.args)))')


def _scope_terminal_effect(text):
    start=text.index('        pty_disabled = pty and _command_requires_pipe_stdin(command)')
    end=text.index('    except _Rejected as r:',start)
    body=text[start:end].rstrip('\n')
    return text[:start]+('        def _ui26_terminal_effect():\n            nonlocal background, notify_on_complete, watch_patterns\n'+
        '\n'.join('    '+line if line else '' for line in body.splitlines())+
        '\n        return _ui26_guarded_effect(_ui26_terminal_effect)\n')+text[end:]


def _default_current_effect(source, name):
    old = name + ' = lambda execute: execute()\n'
    new = ("def " + name + "(execute):  # ui26-current-default-effect-v1\n"
           "    try:\n"
           "        from ui26_native_turn import guard_current\n"
           "    except ModuleNotFoundError as exc:\n"
           "        if exc.name != 'ui26_native_turn':\n"
           "            raise\n"
           "    else:\n"
           "        guard_current()\n"
           "    return execute()\n")
    if new in source:
        if source.count(new) != 1:
            raise ValueError('changed_current_effect_default')
        return source
    if old in source:
        return source.replace(old, new, 1)
    return source + '\n' + new


def patch_native_executor_source(source):
    source = _patch_native_function(source, '_dispatch_authorized_once', '09b054ebdffabe411d77f2f65ead21b1f46ddaad98d5a4f1c3eabec4bbe7ac7e', '9c45d81dd6b7b785c400baccd1a735531a637067026e543bf8bbec5d3dc7b5b2', _scope_native_dispatch)
    source = _default_current_effect(source, '_ui26_outer_effect')
    return source


def patch_native_terminal_source(source):
    source = _patch_native_function(source, 'terminal_tool', 'e1e179d760703e4c531df89b1069ad1876581e3bd5ffc27bbf307364ec9cfe1d', '95ea854934fff7e137b019cac04f5cbb1e74d0d18c28007448f971d23afc399e', _scope_terminal_effect)
    source = _default_current_effect(source, '_ui26_guarded_effect')
    return source


def _patch_await_gateway_decision(text):
    if 'and _ui26_allow_coalesce():' not in text:
        text = text.replace(
            '    if leader is not None and not preparing_terminal_approval():',
            '    if leader is not None and not preparing_terminal_approval() and _ui26_allow_coalesce():',
        )
    if 'notify_cb = _ui26_bind_wait(notify_cb, entry)' not in text:
        text = text.replace(
            '    # Plugins hear about the request before the gateway does (real-time observers).',
            '    notify_cb = _ui26_bind_wait(notify_cb, entry)\n    # Plugins hear about the request before the gateway does (real-time observers).',
        )
    if 'return _ui26_wait_result({"resolved": False, "choice": None, "notify_failed": True})' not in text:
        text = text.replace(
            'return {"resolved": False, "choice": None, "notify_failed": True}',
            'return _ui26_wait_result({"resolved": False, "choice": None, "notify_failed": True})',
        )
    return text


def patch_native_waiter_source(source):
    source = _patch_native_function(source,'_poll_event','7fbb53a338c9015ab331e1179a82b63e64242d7e86ed44d2e8bca4ea52442bcd','6d858c67e062b3992771cfef65d8feadc72d95e74569eda51a9db4a39cacde8c',lambda t: t.replace('    heartbeat = activity_heartbeat(', '    _ui26_wait_deadline(event, deadline)\n    heartbeat = activity_heartbeat('))
    source = _patch_native_function(source,'_finish','f2d7c46f210d8090e4fd4157a8bf4a471e437e8d5ed610daabfab734ddcb15b0','164f33a8758833b50f168003bf873e4a9c02c9518d2521918d9ecde4a5caf796',lambda t: t.replace('return {"resolved": resolved, "choice": choice, "reason": reason, **extra}', 'return _ui26_wait_result({"resolved": resolved, "choice": choice, "reason": reason, **extra})'))
    source = _patch_native_function(
        source,
        '_await_gateway_decision',
        ('36d44eb11cf0eeb4efccd328a2f67a19512765302030563a26cfff9bd0c03e53', '8a849a7c0c314cc12c17ab592cb9d928ca534cd322ddc0264713bae4031f54af'),
        'a21cdec5a847593ebdde11a0cdc0f5048f101007592a300d155b8cc028346086',
        _patch_await_gateway_decision,
    )
    defaults = (
        '_ui26_bind_wait = lambda notify, entry: notify\n',
        '_ui26_wait_deadline = lambda event, deadline: None\n',
        '_ui26_wait_result = lambda result: result\n',
        '_ui26_allow_coalesce = lambda: True\n',
    )
    missing = ''.join(line for line in defaults if line not in source)
    if missing:
        source = source.rstrip('\n') + '\n\n' + missing
    return source


def apply_native_approval_patch(root):
    """Validate all pinned source edits before writing this disposable/host checkout.

    I0 explicitly applies and mounts the runtime; no installed Hermes is selected.
    """
    root = Path(root)
    edits = {'gateway/platforms/api_server_runs.py': patch_native_runs_source,
             'gateway/platforms/api_server.py': patch_native_session_source}
    native = {'agent/tool_executor.py': patch_native_executor_source,
              'tools/approval_gateway_wait.py': patch_native_waiter_source,
              'tools/terminal_tool.py': patch_native_terminal_source}
    if any(not (root/path).is_file() for path in native):
        raise ValueError('Native caller patch requires executor, waiter and terminal together')
    edits.update(native)
    planned = {path: patch((root/path).read_text()) for path, patch in edits.items()}
    for path, result in planned.items():
        if result != (root/path).read_text():
            (root/path).write_text(result)
    return root/'gateway/platforms/api_server_runs.py'


def main(root):
    planned = {}
    for rel, edits in EDITS.items():
        text = (root / rel).read_text()
        if MARK in text:
            print("already patched:", rel)
            continue
        if not all(text.count(old) == 1 for old, _ in edits) and rel in I18N_EDITS:
            edits = I18N_EDITS[rel]
        for old, new in edits:
            if text.count(old) != 1:
                sys.exit("anchor not found once in %s -- Hermes changed, patch not applied:\n%s" % (rel, old))
            text = text.replace(old, new)
        planned[rel] = text
    for rel, text in planned.items():  # write only after every anchor matched
        (root / rel).write_text(text)
        print("patched:", rel)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == '--native-runs':
        print('patched native approval caller/effect:', apply_native_approval_patch(Path(sys.argv[2]).expanduser()))
    else:
        main(Path(sys.argv[1]).expanduser())
