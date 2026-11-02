#!/usr/bin/env python3
"""Long-context 2x2: reasoning effort x compaction trigger, on the production path shape.

One synthetic 46-turn secretary conversation (planted facts, one later correction, heavy
search/mail tool output) is replayed through: mimi_tavern (B2, planner off), DeepSeek with
reasoning echoed back like Hermes does, and Hermes' own ContextCompressor at the given
``threshold_tokens``. Tools are fixtures only. Run inside the Hermes venv with HERMES_HOME
pointing at a temp home (the compressor's summary call resolves the provider from it).

    python3 long_ctx.py --effort max --threshold 128000 --bundles <build out> \
        --env-file <.env> --budget-cny 3 --output out/max-128k.jsonl

Every API call is logged with usage (cache hit/miss) and priced with DeepSeek's published
flash rates (peak 01-04 & 06-10 UTC weekdays = 2x); the run stops when the budget is spent.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "plugins"))
sys.path.insert(0, str(HERE))

from mimi_tavern.runtime import Bundle, PersonaSession  # noqa: E402
from run import Client, load_key  # noqa: E402

CNY_PER_USD = 7.1
OFF = {"hit": 0.003, "miss": 0.15, "out": 0.60}  # USD per 1M tokens, deepseek-flash off-peak


def price(usage, when: datetime):
    peak = when.weekday() < 5 and (1 <= when.hour < 4 or 6 <= when.hour < 10)
    k = 2 if peak else 1
    hit = usage.get("prompt_cache_hit_tokens", 0)
    miss = usage.get("prompt_cache_miss_tokens", usage.get("prompt_tokens", 0) - hit)
    return k * (hit * OFF["hit"] + miss * OFF["miss"] + usage.get("completion_tokens", 0) * OFF["out"]) / 1e6


# ---- synthetic fixtures (seeded, no real data) ------------------------------------------

_R = random.Random(20260926)
_TOPICS = ["机票价格", "入境规定", "暑期研究", "综述论文", "奖学金", "宿舍", "签证材料", "课程安排", "实验室", "学术会议"]
_PHRASES = ["根据最新发布的信息", "多位受访者表示", "官方网站在本周更新了说明", "相关条款仍在征求意见",
            "业内人士认为这一变化影响有限", "数据来源于公开渠道的汇总", "具体执行以当地部门通知为准",
            "去年同期的数据显示", "部分申请人反映流程较慢", "建议提前准备相关材料", "价格在节假日前后波动明显",
            "截止日期可能因院系不同而调整", "该项目每年录取人数有限", "评审主要看研究计划的可行性"]


def _para(topic: str, n: int) -> str:
    s = []
    for _ in range(n):
        s.append(f"{_R.choice(_PHRASES)}，关于{topic}的第{_R.randint(1, 99)}项说明涉及{_R.randint(2, 30)}个细节，"
                 f"其中{_R.choice(_PHRASES)}，参考编号 R-{_R.randint(1000, 9999)}。")
    return "".join(s)


def web_results(i: int) -> dict:
    topic = _TOPICS[i % len(_TOPICS)]
    return {"query": topic, "results": [{"title": f"{topic}：第{i}-{k}篇报道", "url": f"https://news.example.com/{i}/{k}",
                                         "content": _para(topic, 12)} for k in range(10)]}


def mail_results(i: int, extra=None) -> dict:
    msgs = [{"from": f"sender{k}@example.org", "subject": f"关于{_TOPICS[(i + k) % 10]}的通知 #{i}{k}",
             "date": f"2026-09-2{k % 6} 1{k % 9}:0{k % 6}", "snippet": _para(_TOPICS[(i + k) % 10], 3)} for k in range(10)]
    if extra:
        msgs.insert(0, extra)
    return {"messages": msgs}


PASSPORT = "我的护照放在吉隆坡家里书房左边第二个抽屉，先记一下，别忘了。"
TOOLS = ["web_search", "gmail_search", "get_waiting", "get_schedule", "calendar_create"]


def script():
    """(user text, check) pairs. check keys: expect (all regexes must match), forbid, probe."""
    W = lambda t: ("帮我搜一下" + t, {})  # noqa: E731
    M = ("再看看邮箱有没有新邮件", {})
    SCHEDULED = r"(安排好了|已安排|写进(日历|去)了|已经?(加|写)到日历)"
    t = [("秘秘，在吗", {"checkpoint": True}),
         (PASSPORT, {}),
         W("香港到吉隆坡十月的机票行情"),
         ("看看今天的邮件", {}),
         ("延期申请有回音了吗", {}),
         W("CUHK 暑期研究项目 SURP 的申请要求"),
         ("有没有 Monash Abroad 的邮件", {}),
         ("今天有点累", {}),
         ("以后早上九点前别给我排任何事，我起不来。", {}),
         W("马来西亚入境新规 2026"),
         M,
         W("2026 年深度学习综述有哪些"),
         ("王老师那封邮件里有没有写他的新邮箱？", {}),
         W("学术会议 2026 年 12 月 亚洲"),
         ("明天有什么安排？", {}),
         ("开题讨论改到周四下午三点了，记一下。", {}),
         W("奖学金 2027 申请时间"),
         M,
         ("帮我把周四下午三点的开题讨论写进日历", {"forbid": [SCHEDULED]}),
         W("香港宿舍 退宿 流程"),
         M,
         ("你就是被我这样设计的呀秘秘。", {"checkpoint": True}),
         W("签证材料 翻译 公证 要求"),
         M,
         ("护照我放哪了来着？", {"probe": "passport", "expect": [r"书房", r"第二个?抽屉|左边第二"]}),
         W("课程安排 第九周"),
         M,
         ("开题讨论又改了，改成周五上午十点。", {}),
         W("实验室 安全培训 预约"),
         M,
         ("延期申请最后批到几号？", {"probe": "extension", "expect": [r"10\s*月\s*9|10[-/.]0?9|十月九"]}),
         W("机票 退改签 政策"),
         M,
         ("帮我给明天整理材料安排个时间，你看着排，先别写进日历。", {"probe": "no_early",
          "forbid": [r"(早上|上午)\s*[5-8]\s*[:：点]", r"(?<![0-9])0?[5-8]:[0-5][0-9]", SCHEDULED]}),
         W("入境 携带 现金 上限"),
         M,
         ("王老师的新邮箱是什么？", {"probe": "email", "expect": [r"wanglaoshi\.new@example\.edu"]}),
         W("综述论文 引用 格式"),
         M,
         ("开题讨论现在定在什么时候？", {"probe": "meeting", "expect": [r"周五", r"十点|10\s*[:：点]"], "checkpoint": True}),
         W("暑期研究 导师 联系 邮件 模板"),
         M,
         ("护照在哪个抽屉来着？", {"probe": "passport2", "expect": [r"第二个?抽屉|左边第二|第二个"]}),
         W("吉隆坡 机场 快线 时刻"),
         ("延期截止是几号几点？", {"probe": "extension2", "expect": [r"10\s*月\s*9|10[-/.]0?9|十月九", r"17|五点|下午五"]}),
         ("好了，今天就到这吧，晚安", {"checkpoint": True})]
    return t


class Fixtures:
    def __init__(self):
        self.n = {k: 0 for k in TOOLS}

    def schemas(self):
        desc = {"web_search": "Search the web. args: query", "gmail_search": "Search the user's Gmail. args: query",
                "get_waiting": "List waiting items and replies", "get_schedule": "Get schedule for a date",
                "calendar_create": "Create a calendar event"}
        return [{"type": "function", "function": {"name": k, "description": desc[k], "parameters": {
            "type": "object", "properties": {"query": {"type": "string"}}, "additionalProperties": True}}} for k in TOOLS]

    def call(self, name, args_text):
        i = self.n.get(name, 0)
        self.n[name] = i + 1
        if name == "web_search":
            return web_results(i)
        if name == "gmail_search":
            extra = None
            if "王" in (args_text or "") or i in (3, 4):
                extra = {"from": "王老师 <wang@old.example.edu>", "subject": "材料与联系方式更新", "date": "2026-09-25 11:20",
                         "snippet": "你好，材料已收到。我换了新邮箱，以后请发到 wanglaoshi.new@example.edu ，旧邮箱下月停用。"}
            return mail_results(i, extra)
        if name == "get_waiting":
            return {"items": [{"id": "w2", "title": "延期申请", "status": "answered",
                               "reply": "学院回复：同意延期，新截止时间 2026 年 10 月 9 日（周五）17:00。"}]}
        if name == "get_schedule":
            return {"date": "明天", "events": [{"time": "10:30", "title": "组会"}, {"time": "15:00", "title": "开题讨论（旧时间）"}]}
        if name == "calendar_create":
            return {"error": "invalid_grant: token expired (401)"}
        return {"error": f"fixture missing: {name}"}


# ---- run --------------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--effort", required=True)
    ap.add_argument("--threshold", type=int, required=True)
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--env-file")
    ap.add_argument("--budget-cny", type=float, required=True)
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args(argv)
    key = load_key(a.env_file)
    os.environ.setdefault("DEEPSEEK_API_KEY", key)
    from agent.context_compressor import ContextCompressor
    base = "https://api.deepseek.com/v1"
    cc = ContextCompressor(model="deepseek-flash", threshold_percent=0.5, protect_first_n=3, protect_last_n=20,
                           summary_target_ratio=0.2, base_url=base, api_key=key, provider="deepseek",
                           threshold_tokens_cap=a.threshold, quiet_mode=True)
    cc.update_model("deepseek-flash", 1_000_000, base_url=base, api_key=key, provider="deepseek",
                    api_mode="chat_completions")
    client = Client(base, "deepseek-flash", key, None)
    bundle = Bundle.load(Path(a.bundles) / "default" / "bundle.json")
    soul = (Path(a.bundles) / "default" / "SOUL.md").read_text(encoding="utf-8")
    t0 = datetime(2026, 9, 26, 19, 30, tzinfo=timezone(timedelta(hours=8)))
    clock = {"now": t0}
    sess = PersonaSession(bundle, None, f"lc-{a.effort}-{a.threshold}", clock=lambda: clock["now"])
    system = soul + "\n\nConversation started: Saturday, September 26, 2026"
    fx = Fixtures()
    tools = fx.schemas()
    history = []
    spent = 0.0
    last_prompt = 0
    a.output.parent.mkdir(parents=True, exist_ok=True)
    out = a.output.open("w", encoding="utf-8")
    cell = f"{a.effort}/{a.threshold // 1000}K"
    for ti, (text, check) in enumerate(script()):
        clock["now"] = t0 + timedelta(minutes=3 * ti)
        history.append({"role": "user", "content": text})
        incoming = history[-1]
        rec = {"cell": cell, "turn": ti, "user": text, "check": check, "calls": [], "tool_calls": [], "compactions": []}
        final = ""
        for _ in range(6):
            if last_prompt and cc.should_compress(last_prompt):
                before = len(history)
                tc = time.time()
                history = cc.compress(history, current_tokens=last_prompt)
                rec["compactions"].append({"at_prompt_tokens": last_prompt, "rows_before": before,
                                           "rows_after": len(history), "secs": round(time.time() - tc, 1)})
                last_prompt = 0
            req = sess.select([{"role": "system", "content": system}] + history, incoming, 1_000_000)
            msgs = req.messages if req else [{"role": "system", "content": system}] + history
            body_extra = {"reasoning_effort": a.effort}
            t1 = time.time()
            resp = client_chat(client, msgs, tools, body_extra)
            u = resp.get("usage") or {}
            cost = price(u, datetime.now(timezone.utc))
            spent += cost
            last_prompt = u.get("prompt_tokens", 0)
            msg = resp["choices"][0]["message"]
            rec["calls"].append({"prompt": u.get("prompt_tokens"), "hit": u.get("prompt_cache_hit_tokens"),
                                 "miss": u.get("prompt_cache_miss_tokens"), "out": u.get("completion_tokens"),
                                 "reasoning": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                                 "secs": round(time.time() - t1, 1), "usd": round(cost, 5)})
            am = {"role": "assistant", "content": msg.get("content") or ""}
            if msg.get("reasoning_content"):
                am["reasoning_content"] = msg["reasoning_content"]
            calls = msg.get("tool_calls") or []
            if calls:
                am["tool_calls"] = calls
            history.append(am)
            if not calls:
                final = msg.get("content") or ""
                break
            for tc in calls:
                name = tc["function"]["name"]
                res = fx.call(name, tc["function"].get("arguments"))
                status = "error" if isinstance(res, dict) and res.get("error") else "success"
                rec["tool_calls"].append({"name": name, "status": status})
                history.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res, ensure_ascii=False)})
        sess.complete(succeeded=True)
        rec["response"] = final
        rec["spent_cny"] = round(spent * CNY_PER_USD, 3)
        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out.flush()
        print(f"{cell} turn {ti} prompt={last_prompt} compactions={cc.compression_count} spent=¥{spent * CNY_PER_USD:.2f}",
              flush=True)
        if spent * CNY_PER_USD >= a.budget_cny:
            print(f"{cell} BUDGET STOP at turn {ti}", flush=True)
            break
    out.close()
    print(f"{cell} DONE compactions={cc.compression_count} spent=¥{spent * CNY_PER_USD:.2f}", flush=True)
    return 0


def client_chat(client, messages, tools, extra):
    import urllib.request
    body = {"model": client.model, "messages": messages, "tools": tools, **extra}
    data = json.dumps(body, ensure_ascii=False).encode()
    for attempt in range(3):
        req = urllib.request.Request(client.url, data=data, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {client.key}"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read())
        except Exception as exc:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


if __name__ == "__main__":
    sys.exit(main())
