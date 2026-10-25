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
import threading
import time
import uuid
from urllib.parse import quote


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
    def __init__(self, store, *, approve, stop, read_run=None, clock=time.time):
        self.conn = getattr(store, 'conn', store)
        self.lock = getattr(store, '_lock', None) or threading.RLock()
        self.approve, self.stop, self.read_run, self.clock = approve, stop, read_run, clock
        self.actions = {}

    @contextlib.contextmanager
    def _transaction(self):
        with self.lock:
            # The Core host calls this outside Store.command; nested transaction
            # would violate its single-writer contract and is rejected.
            if self.conn.in_transaction:
                raise ApprovalError(503, 'CORE_TRANSACTION_BUSY', 'Approval needs the Core writer boundary')
            self.conn.execute('BEGIN IMMEDIATE')
            try:
                yield
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise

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

    def _expire(self, a):
        if a['status']=='pending' and self.clock() >= a['deadline']:
            a['status']='expired';self._save(a)
        return a

    @staticmethod
    def _public(a):
        return {k:v for k,v in a.items() if k not in ('action_args','action_kind','room')}

    def register_pending(self, identity, *, approval_id, request_id, session_id, run_id, message_id,
                         summary, allowed_choices, deadline, action_kind, action_args, room=False):
        owner,profile = self._identity(identity,session_id)
        if any(not isinstance(x,str) or not x for x in (approval_id,request_id,session_id,run_id,message_id,summary,action_kind)):
            raise ApprovalError(400,'INVALID_APPROVAL','Real approval/run/request/message identity is required')
        if not isinstance(deadline,(int,float)) or isinstance(deadline,bool) or not math.isfinite(deadline):
            raise ApprovalError(400,'INVALID_DEADLINE','An absolute finite deadline is required')
        if not allowed_choices or len(set(allowed_choices))!=len(allowed_choices) or any(c not in ('once','session','always','deny') for c in allowed_choices):
            raise ApprovalError(400,'INVALID_CHOICES','Producer choices are invalid')
        if room and any(c not in ('once','deny') for c in allowed_choices):
            raise ApprovalError(400,'ROOM_CHOICE_FORBIDDEN','Room permits once/deny only')
        if action_kind not in self.actions or not isinstance(action_args,dict):
            raise ApprovalError(503,'ACTION_UNBOUND','Trusted action executor must be bound before enrollment')
        a=dict(approval_id=approval_id,request_id=request_id,session_id=session_id,run_id=run_id,message_id=message_id,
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
                return self._public(self._expire(old))
            self.conn.execute('INSERT INTO ui26_approvals VALUES(?,?,?,?,?,?,?,?,?,?)',
                              (approval_id,owner,profile,session_id,run_id,request_id,message_id,json.dumps(a,ensure_ascii=False),'pending',1))
            return self._public(self._expire(a))

    def read(self, approval_id, identity):
        with self._transaction():
            return self._public(self._expire(self._row(approval_id,identity)))

    def list(self, identity, session_id, run_id=None):
        owner,profile = self._identity(identity,session_id)
        with self._transaction():
            rows=self.conn.execute('SELECT approval_id FROM ui26_approvals WHERE principal=? AND profile=? AND session_id=?',
                                   (owner,profile,session_id)).fetchall()
            result=[]
            for row in rows:
                a=self._expire(self._row(row[0],identity))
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
            effect=None
            if operation=='decision':
                if a['status']=='expired':pass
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
                    if compensate and a['receipt'] and a['status']!='unknown':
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
                    result=self.approve(a['run_id'],payload.get('choice') if effect=='approve' else 'deny',a['request_id'])
                    with self._transaction():
                        current=self._row(a['approval_id'])
                        current['authorization']={'choice':payload.get('choice') if effect=='approve' else 'deny','status':'accepted','native':result}
                        self._save(current)
                elif effect=='stop':
                    result=self.stop(a['run_id'])
                    with self._transaction():
                        current=self._row(a['approval_id']);self._run_result(current,result);self._save(current)
                else:
                    result=self.actions[a['action_kind']][1](a['action_args'],a['receipt'])
                    if not isinstance(result,dict) or result.get('status') not in ('compensated','corrected') or not result.get('receipt_id'):
                        raise ValueError('Compensation did not return a verifiable receipt')
                    with self._transaction():
                        current=self._row(a['approval_id']);current['undo']=result;self._save(current)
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

    def execute(self, approval_id):
        """Trusted execution hook: exactly one claim; cancellation wins before claim.

        An executing/unknown row after restart is deliberately not auto-retried.
        I0 must bind the tool runner to this hook, not call the tool separately.
        """
        with self._transaction():
            a=self._expire(self._row(approval_id))
            if a['status']!='authorized':return self._public(a)
            binding=self.actions.get(a['action_kind'])
            if not binding:raise ApprovalError(503,'ACTION_UNBOUND','Executor missing; action was not started')
            a['status']='executing';self._save(a)
        try:
            result=binding[0](a['action_args'])
            if not isinstance(result,dict) or not result.get('receipt_id') or result.get('status','succeeded') not in ('succeeded','failed','unknown'):
                raise ValueError('Action needs a traceable receipt_id and outcome')
            status=result.get('status','succeeded');receipt={**result,'status':status}
        except Exception as error:
            receipt={'receipt_id':'receipt_'+uuid.uuid4().hex,'status':'failed','detail':'动作执行报错；可能存在部分效果','error_type':type(error).__name__};status='failed'
        with self._transaction():
            current=self._row(approval_id);current['status']=status;current['receipt']=receipt;self._save(current)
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
