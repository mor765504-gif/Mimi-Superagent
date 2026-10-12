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
    main(Path(sys.argv[1]).expanduser())
