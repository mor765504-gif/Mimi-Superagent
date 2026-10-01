"""One DeepSeek call over one Markdown snapshot -> a validated proposal set.

No agent loop, no self-critique, no second judge. The model reads the snapshot bytes the
download link serves (the caller passes them in, with their hash) and answers in JSON.
If that JSON does not fit the contract, one repair call is allowed; a second failure is
an analysis failure, not a retry loop. Every call's usage goes to Core's ledger under
subsystem share_intake, priced by Core's table (DeepSeek stays "estimated").

The model id comes from SHARE_INTAKE_MODEL; nothing here guesses a name.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from assisthub_core.usage import normalize as _normalize
from assisthub_core.usage import pricing as _pricing

from . import contracts

SUBSYSTEM = "share_intake"
MAX_INPUT_CHARS = 120_000
DEFAULT_BASE = "https://api.deepseek.com"

SYSTEM_PROMPT = """你是一个私人秘书系统的"收件分析器"。用户把一段 ChatGPT 对话分享给你，你只做一件事：
找出其中值得进入秘书系统的少数事项。宁可少收，不可乱记。

只有这五种类型：
- context_update：已经发生的重要现实状态变化、明确做出的长期决定、影响后续安排的现实状态。
  例："CUHK 网申已经提交"、"iPhone 已卖掉"、"长期方向转向博士申请"、"目前已回国"。
- task：用户自己明确要做的未来行动，最好有截止时间。例："10 月 2 日前提交 CUHK 材料"。
- waiting：下一步掌握在别人手里，用户在等对方。例："等 Monash endorsement"、"等医院报告"。
- event：有明确时间的真实安排或承诺（预约、会议、考试）。讨论中的旅行计划不是 event。
- ignore：值得指出、但不该记录的内容（仍在讨论、只是想法）。

判断规则（最重要）：
1. 出现 可能/考虑/也许/如果/假如/设想/建议/举例/反事实/方案讨论/尚未决定 的内容，explicitness 必须是
   tentative、hypothetical、suggestion 或 example，recommended 必须是 false——除非原文明确表示用户已经采纳。
2. ChatGPT（助手）提出的建议不是用户的决定。只有用户自己说出的事实、决定、承诺才算 explicit_*。
3. 不要为了凑数而提取。没有值得记的就返回空列表。最多 8 项。
4. evidence 必须是原文中的一句短引用（不超过 200 字），用来让用户核对你没看错；不要复制大段内容。
5. 日期换算以"今天"为准；event 的 starts_at/ends_at 必须是带时区偏移的 ISO-8601（用户在 UTC+8）。
   没有明确时间的安排不能是 event。
6. title、summary、reason 用中文，简短。

只输出一个 JSON 对象，不要输出任何其他文字：
{"proposals": [{
  "type": "context_update|task|waiting|event|ignore",
  "title": "一行标题",
  "summary": "一句话说明",
  "subject_key": "仅 context_update：稳定的英文小写下划线标识，如 cuhk_exchange",
  "lifecycle": "仅 context_update：stable|active|temporary",
  "domain": "仅 context_update：study|work|health|money|life 等",
  "due": "仅 task：YYYY-MM-DD 或带偏移的 ISO-8601，没有就 null",
  "counterparty": "仅 waiting：在等谁",
  "expect_by": "仅 waiting：YYYY-MM-DD 或 null",
  "starts_at": "仅 event", "ends_at": "仅 event",
  "importance": "high|medium|low",
  "explicitness": "explicit_fact|explicit_decision|explicit_commitment|explicit_waiting|tentative|hypothetical|suggestion|example",
  "recommended": true,
  "confidence": 0.0,
  "evidence": "原文短引用",
  "reason": "为什么这样分类"
}]}"""

REPAIR_PROMPT = ("你上一次的输出不符合要求的 JSON 格式：%s\n只修正格式，不要改变你的判断，也不要增加新的事项。"
                 "只输出一个 JSON 对象。\n\n你上一次的输出：\n%s")


def _attempt_id(response_id):
    """Core dedupes usage by attempt_id, so a response without a usable id gets a fresh
    local one rather than a shared "deepseek:None" that would swallow later calls."""
    if isinstance(response_id, str) and response_id.strip():
        return "deepseek:%s" % response_id
    return "deepseek:local:%s" % uuid.uuid4()


class AnalyzerError(Exception):
    pass


def urllib_post(url, headers, body, timeout_s):
    try:
        with urlopen(Request(url, data=body, headers=headers, method="POST"), timeout=timeout_s) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except (URLError, TimeoutError, OSError) as exc:
        raise AnalyzerError("network: %s" % type(exc).__name__) from None


class DeepSeekChat:
    """Chat completions in JSON mode. The key is never logged or put in an error."""

    def __init__(self, api_key, model, base=None, post=urllib_post, timeout_s=90.0):
        if not api_key:
            raise ValueError("DEEPSEEK_API_KEY is not set")
        if not model:
            raise ValueError("SHARE_INTAKE_MODEL is not set")
        self.api_key, self.model = api_key, model
        self.base = (base or DEFAULT_BASE).rstrip("/")
        self.provider, self._route = _normalize.openai_compatible_route(self.base)
        self._post, self._timeout_s = post, timeout_s

    def complete(self, messages):
        """-> (content text, usage record)."""
        started_at = datetime.now(timezone.utc).isoformat()
        body = json.dumps({"model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                           "messages": messages, **self._route}).encode("utf-8")
        status, raw = self._post(self.base + "/chat/completions",
                                 {"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"},
                                 body, self._timeout_s)
        if status != 200:
            raise AnalyzerError("deepseek http %d" % status)  # the body is not echoed
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise AnalyzerError("deepseek returned an unreadable response") from None
        usage = _pricing.price(_normalize.from_deepseek_usage(
            data.get("usage"), attempt_id=_attempt_id(data.get("id")), subsystem=SUBSYSTEM,
            provider=self.provider, requested_model=self.model, response_model=data.get("model"), request_id=data.get("id") or None,
            started_at=started_at))
        return content, usage


def _user_message(markdown, today):
    truncated = len(markdown) > MAX_INPUT_CHARS
    text = markdown[:MAX_INPUT_CHARS]
    note = "\n\n（对话过长，只提供了前 %d 字。）" % MAX_INPUT_CHARS if truncated else ""
    return "今天是 %s（UTC+8）。以下是用户分享的 ChatGPT 对话：\n\n%s%s" % (today, text, note), truncated


def _parse(content, snapshot_id, content_sha256):
    try:
        raw = json.loads(content)
    except (TypeError, ValueError):
        raise contracts.ProposalSchemaError("not valid JSON") from None
    return contracts.normalize(raw, snapshot_id, content_sha256)


def analyze(chat, markdown_bytes, snapshot_id, content_sha256, today, record_usage=lambda usage: None):
    """-> proposal set (contracts.normalize), with "analysis_truncated". Usage records are
    handed to record_usage as they happen, so a failed repair still counts its cost."""
    user, truncated = _user_message(markdown_bytes.decode("utf-8"), today)
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]
    content, usage = chat.complete(messages)
    record_usage(usage)
    try:
        result = _parse(content, snapshot_id, content_sha256)
    except contracts.ProposalSchemaError as first:
        repair = messages + [{"role": "assistant", "content": content},
                             {"role": "user", "content": REPAIR_PROMPT % (first, str(content)[:4000])}]
        content, usage = chat.complete(repair)
        record_usage(usage)
        try:
            result = _parse(content, snapshot_id, content_sha256)
        except contracts.ProposalSchemaError as second:
            raise AnalyzerError("proposal JSON still invalid after one repair: %s" % second) from None
    result["analysis_truncated"] = truncated
    return result
