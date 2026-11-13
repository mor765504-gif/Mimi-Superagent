"""The 08:00 (UTC+8) daily brief card, rendered from Core's get_brief.

The card only words what get_brief returned. A section Core could not read says so,
and the calendar gap is always shown, so an empty-looking morning is never an
unverified claim that nothing is happening.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from .card import ago

LOCAL_TZ = timezone(timedelta(hours=8))
SEND_FROM, SEND_UNTIL = time(7, 55), time(12, 0)  # a catch-up run after noon is too late to help

ATTENDANCE_WORDS = {
    "code_verified": "已确认", "not_published": "还没发布", "candidate_found": "已找到，识别中",
    "resource_unreadable": "资源读不了", "extraction_ambiguous": "识别有歧义，需要核对",
    "group_unknown": "不确定你的班组",
}


def _dt(ts):
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def in_send_window(now):
    return SEND_FROM <= now.astimezone(LOCAL_TZ).time() < SEND_UNTIL


def _due_words(due_iso, now):
    due = _dt(due_iso)
    if due is None:
        return "截止时间未知"
    local = due.astimezone(LOCAL_TZ)
    days = (local.date() - now.astimezone(LOCAL_TZ).date()).days
    when = {0: "今天", 1: "明天", 2: "后天"}.get(days) or ("%d天后" % days if days > 0 else "%d天前" % -days)
    return "%s %s" % (when, local.strftime("%m-%d %H:%M"))


def _status_words(text):
    lowered = (text or "").strip().lower()
    if not lowered:
        return "状态未知"
    if lowered.startswith(("no submission", "nothing has been submitted", "no attempt")):
        return "未提交"
    if lowered.startswith("draft"):
        return "草稿，未提交"
    return text  # unusual Moodle wording: show it as is rather than guess


def _unavailable(section, what):
    return "%s读不到（%s）" % (what, section.get("error") or "unavailable")


def _attendance_md(section):
    if section["status"] == "unavailable":
        return _unavailable(section, "签到码")
    items = section.get("items") or []
    if not items:
        note = "；".join(section.get("gaps") or []) or "本周没有记录"
        return "本周签到码：%s" % note
    lines = ["第 %s 周" % section.get("week") if section.get("week") else "本周"]
    for c in items:
        state = ATTENDANCE_WORDS.get(c.get("state"), c.get("state") or "未知")
        head = "**%s**" % c.get("course_code")
        if c.get("state") == "code_verified":
            when = " ".join(x for x in (c.get("class_date"), c.get("class_time")) if x)
            prefix = "👉 今天 " if c.get("is_today") else ""
            lines.append("%s%s　`%s`　%s" % (prefix, head, c.get("attendance_code"), when))
        else:
            lines.append("%s　%s" % (head, state))
    if section.get("gaps"):
        lines.append("<font color='grey'>%s</font>" % "；".join(section["gaps"]))
    return "\n".join(lines)


def _deadlines_md(section, now):
    if section["status"] == "unavailable":
        return _unavailable(section, "作业")
    lines = []
    if section.get("status") not in ("ok", "empty"):
        lines.append("作业数据未知，暂不能确认 7 天内是否有未交作业")
    for e in section.get("overdue") or []:
        lines.append("<font color='red'>已过截止</font>　%s\n<font color='grey'>%s · %s</font>" % (
            e.get("title"), _due_words(e.get("due_at"), now), _status_words(e.get("submission_status"))))
    for e in section.get("due_soon") or []:
        lines.append("%s\n<font color='grey'>%s · %s</font>" % (
            e.get("title"), _due_words(e.get("due_at"), now), _status_words(e.get("submission_status"))))
    if not lines:
        lines.append("7 天内没有未交的作业" if not section.get("undated_count")
                     else "已知截止时间的作业中，7 天内没有未交项")
    extra = []
    if section.get("later_count"):
        extra.append("更晚截止的还有 %d 项" % section["later_count"])
    if section.get("undated_count"):
        extra.append("%d 项没有截止时间" % section["undated_count"])
    if extra:
        lines.append("<font color='grey'>%s</font>" % "，".join(extra))
    if section.get("gaps"):
        lines.append("<font color='orange'>注意：%s</font>" % "；".join(section["gaps"]))
    return "\n".join(lines)


KIND_WORDS = {"FIXED": "", "SEMI_FIXED": "（可商量）", "WORK_BLOCK": "（安排的工作块）"}


def _clock(ts):
    dt = _dt(ts)
    return dt.astimezone(LOCAL_TZ).strftime("%H:%M") if dt else "??:??"


def _schedule_md(section, brief_date=None):
    if section["status"] == "unavailable":
        return _unavailable(section, "日程")
    lines = []
    if section.get("status") not in ("ok", "empty"):
        lines.append("日程数据未知，暂不能确认今天的安排")
    commitments = section.get("today_commitments", section.get("items")) or []
    for e in commitments:
        if brief_date is not None:
            start = _dt(e.get("starts_at"))
            if start is None or start.astimezone(LOCAL_TZ).date().isoformat() != brief_date:
                continue
        mark = "" if e.get("status") == "confirmed" else "（待确认）"
        lines.append("%s–%s　%s%s%s" % (_clock(e.get("starts_at")), _clock(e.get("ends_at")), e.get("title"),
                                       KIND_WORDS.get(e.get("kind"), ""), mark))
    for work in section.get("today_work") or []:
        due = _dt(work.get("due_at"))
        deadline = "　<font color='grey'>截止 %s</font>" % due.astimezone(LOCAL_TZ).strftime("%m-%d") if due else ""
        lines.append("工作　%s　%d 分钟%s" % (work.get("title"), work.get("minutes") or 0, deadline))
    unfinished = section.get("unfinished_yesterday") or []
    if unfinished:
        lines.append("<font color='orange'>昨天没做完 %d 项：%s</font>" % (
            len(unfinished), "、".join(w.get("title") or "（无标题）" for w in unfinished)))
    for u in section.get("unplaced") or []:
        lines.append("<font color='red'>排不下</font>　%s　<font color='grey'>还差 %d 分钟%s</font>" % (
            u.get("title"), u.get("missing_minutes") or 0,
            "，截止 %s" % u["due_at"][:10] if u.get("due_at") else ""))
    if not lines:
        lines.append("今天没有安排")
    lines.append("<font color='grey'>每 15 分钟同步到 Google 日历「秘书（AssistHub）」</font>")
    return "\n".join(lines)


ACTION_WORDS = {"move_event": "改时间", "followup_draft": "催办草稿"}


def _actions_md(section):
    if section["status"] == "unavailable":
        return _unavailable(section, "待你决定的事")
    lines = []
    for a in section.get("waiting_for_you") or []:
        lines.append("%s　%s\n<font color='grey'>%s · 还没执行，等你一句话</font>" % (
            ACTION_WORDS.get(a.get("action_type"), a.get("action_type")),
            a.get("summary") or a.get("target"), a.get("target")))
    if not lines:
        return ""
    if section.get("approved_count"):
        lines.append("<font color='grey'>已同意待执行 %d 项</font>" % section["approved_count"])
    return "\n".join(lines)


def _tasks_md(section, now):
    if section["status"] == "unavailable":
        return _unavailable(section, "待办")
    lines = []
    for t in section.get("overdue") or []:
        lines.append("<font color='red'>已逾期</font>　%s　<font color='grey'>%s</font>" % (
            t.get("title"), _task_due_words(t, now)))
    for t in section.get("today") or []:
        lines.append("今天　%s　<font color='grey'>%s</font>" % (t.get("title"), _task_due_words(t, now)))
    if not lines:
        lines.append("今天没有到期的待办")
    rest = [(section.get("upcoming_count"), "之后到期 %d 项"), (section.get("undated_count"), "没定时间 %d 项"),
            (section.get("snoozed_count"), "推迟中 %d 项")]
    rest = [fmt % n for n, fmt in rest if n]
    if rest:
        lines.append("<font color='grey'>%s</font>" % "，".join(rest))
    return "\n".join(lines)


def _task_due_words(task, now):
    if task.get("due_kind") == "date":
        return "截止 %s" % task.get("due_at")
    return _due_words(task.get("due_at"), now)


def _who(item):
    return "　<font color='grey'>对方：%s</font>" % item["counterparty"] if item.get("counterparty") else ""


def _waiting_md(section, now):
    if section["status"] == "unavailable":
        return _unavailable(section, "在等的事")
    lines = []
    for i in section.get("overdue") or []:
        lines.append("<font color='red'>过了期望时间</font>　%s%s\n<font color='grey'>期望 %s</font>" % (
            i.get("subject"), _who(i), _due_words(i.get("expect_by"), now)))
    for i in section.get("quiet") or []:
        lines.append("没动静　%s%s\n<font color='grey'>最后进展 %s，可以催一下</font>" % (
            i.get("subject"), _who(i), ago(i.get("last_event_at"), now)))
    for i in section.get("received") or []:
        lines.append("已回复　%s%s\n<font color='grey'>要不要算办完？</font>" % (i.get("subject"), _who(i)))
    if not lines:
        lines.append("没有需要盯的")
    rest = [(section.get("waiting_count"), "在等 %d 项"), (section.get("needs_more_count"), "还缺材料 %d 项")]
    rest = [fmt % n for n, fmt in rest if n]
    if rest:
        lines.append("<font color='grey'>%s</font>" % "，".join(rest))
    return "\n".join(lines)


def _clock_or_day(ts, now):
    dt = _dt(ts)
    if dt is None:
        return ""
    local = dt.astimezone(LOCAL_TZ)
    return local.strftime("%H:%M") if local.date() == now.astimezone(LOCAL_TZ).date() else local.strftime("%m-%d %H:%M")


def _course_title(item):
    title, course = item.get("title") or "", item.get("course")
    return "%s %s" % (course, title) if course and course not in title else title


def _mail_md(section, now):
    if section["status"] == "unavailable":
        return _unavailable(section, "邮件")
    if section["status"] == "unknown" and not section.get("unread") and not section.get("no_reply"):
        return "还没读到邮件（Gmail 读取还没跑过）"
    lines = []
    for m in section.get("unread") or []:
        flag = "⭐ " if m.get("important") else ""
        lines.append("%s**%s**　%s\n<font color='grey'>%s · %s</font>" % (
            flag, m.get("from") or "未知发件人", m.get("subject") or "（无主题）",
            _clock_or_day(m.get("at"), now), m.get("snippet") or ""))
    if not lines:
        lines.append("两天内没有未读的重要邮件")
    rest = [(section.get("unread_more"), "还有 %d 封未读"), (section.get("bulk_unread"), "推广/通知类未读 %d 封")]
    rest = [fmt % n for n, fmt in rest if n]
    if rest:
        lines.append("<font color='grey'>%s</font>" % "，".join(rest))
    for t in section.get("no_reply") or []:
        lines.append("没回音　%s　<font color='grey'>发给 %s，%s</font>" % (
            t.get("subject") or "（无主题）", t.get("to") or "对方", ago(t.get("last_at"), now)))
    if section.get("no_reply_more"):
        lines.append("<font color='grey'>另有 %d 个线程在等回复</font>" % section["no_reply_more"])
    for n in section.get("notices") or []:
        word = "取消" if n.get("kind") == "cancellation" else "变动"
        lines.append("<font color='orange'>邮件说有%s</font>　%s　%s\n<font color='grey'>“%s” · 没有自动改，确认后跟我说</font>" % (
            word, _course_title(n), _clock_or_day(n.get("when"), now), n.get("evidence") or ""))
    return "\n".join(lines)


def _drive_md(section, now):
    if section["status"] == "unavailable":
        return _unavailable(section, "Drive")
    if section["status"] == "unknown" and not section.get("items"):
        return "还没读到 Drive（读取还没跑过）"
    lines = []
    for f in section.get("items") or []:
        name = "[%s](%s)" % (f.get("name"), f["link"]) if f.get("link") else f.get("name")
        what = "分享给你" if f.get("newly_shared") else "改了"
        lines.append("%s　<font color='grey'>%s %s · %s</font>" % (
            name, f.get("by") or "有人", what, _clock_or_day(f.get("at"), now)))
    if not lines:
        return "一天内没有别人改动或分享给你的文件"
    if section.get("more"):
        lines.append("<font color='grey'>还有 %d 个</font>" % section["more"])
    return "\n".join(lines)


def _system_md(section):
    if section["status"] == "unavailable":
        return _unavailable(section, "系统状态")
    problems = section.get("problems") or []
    if not problems:
        return "各项正常" if section.get("status") in ("ok", "empty") else "系统状态未知"
    dots = {"yellow": "🟡", "red": "🔴"}
    return "\n".join("%s %s　%s" % (dots.get(p["color"], "⚪"), p["name"], p.get("reason") or "")
                     for p in problems)


def _cost_md(section):
    if section["status"] == "unavailable":
        return _unavailable(section, "成本")
    if not section.get("call_count"):
        if section.get("ledger_ever_used") is False:
            return "不知道。成本账本还没有接入任何调用记录，旧系统的 DeepSeek 调用不在里面，所以这不代表没花钱。"
        return "昨天没有记录到模型调用"
    text = "$%.4f（%d 条用量记录，估算）" % (section.get("cost_usd") or 0, section["call_count"])
    if section.get("unknown_cost_calls"):
        text += "，其中 %d 次费用未知，没算进去" % section["unknown_cost_calls"]
    return text


def render_brief(response, now, test=False):
    """``response`` is a get_brief tool response, or None/unavailable when Core could
    not produce one -- the card then says the brief could not be built."""
    local = now.astimezone(LOCAL_TZ)
    title = "早安 · %d月%d日" % (local.month, local.day)
    if test:
        title = "【测试】" + title
    if response is None or response.get("status") == "unavailable":
        body = ["今天的摘要生成失败：%s\n数据读不到，所以这里不列任何事项，不代表今天没事。"
                % ((response or {}).get("error") or "Core 不可达")]
        template = "red"
    else:
        d = response["data"]
        title += " %s" % d.get("weekday", "")
        overdue = any(bool((d.get(k) or {}).get("overdue")) for k in ("deadlines", "tasks", "waiting")) \
            or bool((d.get("schedule") or {}).get("unplaced"))
        template = "orange" if overdue else "blue"
        body = [
            "**📅 日程**\n" + _schedule_md(d["schedule"], d.get("date") or local.date().isoformat()),
        ]
        if d.get("tasks"):  # older Core builds have no tasks section
            body.append("**📌 待办**\n" + _tasks_md(d["tasks"], now))
        if d.get("waiting"):
            body.append("**⏳ 在等**\n" + _waiting_md(d["waiting"], now))
        actions_md = _actions_md(d["actions"]) if d.get("actions") else ""
        if actions_md:
            body.insert(0, "**🔔 等你决定**\n" + actions_md)
        if d.get("mail"):  # older Core builds have no mail/drive sections
            body.append("**📧 邮件**\n" + _mail_md(d["mail"], now))
        if d.get("drive"):
            body.append("**📁 Drive**\n" + _drive_md(d["drive"], now))
        body += [
            "**✅ 签到码**\n" + _attendance_md(d["attendance"]),
            "**📝 作业**\n" + _deadlines_md(d["deadlines"], now),
            "**🖥 系统**\n" + _system_md(d["system"]),
            "**💰 昨天的 AI 花费**\n" + _cost_md(d["ai_cost"]),
        ]
    elements = [{"tag": "markdown", "content": text} for text in body]
    elements += [{"tag": "hr"}, {"tag": "markdown", "content": "<font color='grey'>数据来自 Core · 生成于 %s</font>"
                                 % local.strftime("%m-%d %H:%M")}]
    return {"schema": "2.0", "config": {"summary": {"content": title}},
            "header": {"title": {"tag": "plain_text", "content": title}, "template": template},
            "body": {"elements": elements}}
