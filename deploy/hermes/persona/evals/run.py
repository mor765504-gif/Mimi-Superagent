#!/usr/bin/env python3
"""Replay evaluation cases against persona arms with FIXTURE tools only (plan §17, §22.1).

    python3 run.py --cases cases.jsonl --arms B0 B2 --split holdout --tools fixture \
        --b0-souls <dir with default.md maint.md link-intake.md> --bundles <build.py output> \
        --output .build/persona/eval/holdout.jsonl

Arms: B0 = persona v2 SOUL (baseline file per profile); B1 = new container compiled
statically (generated SOUL + every core entry and all of the window's examples in the system
prompt, no per-request assembly); B2 = generated SOUL + mimi_tavern per request, planner
off; B3 = B2 + critical-only planner. Only ``input`` is sent to the actor — ``oracle`` stays
with score.py. There is no production tool path: an unknown tool gets a fixture-missing error.

The API key is read from the environment (DEEPSEEK_API_KEY) or from ``--env-file``; it is
never printed or written to the output.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "plugins"))

from mimi_tavern.compiler import RUNTIME_TAG  # noqa: E402
from mimi_tavern.runtime import Bundle, PersonaSession  # noqa: E402

ALIAS = "角色A"
HOST_LINE = "\n\nConversation started: {date}"
SUMMARY_PREFIX = "[CONTEXT COMPACTION] 以下是之前对话的摘要，原消息已被压缩：\n"


# ---- model client -----------------------------------------------------------------------

class Client:
    def __init__(self, base_url: str, model: str, key: str, temperature: Optional[float]):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.key, self.temperature = model, key, temperature
        self.calls = 0

    def chat(self, messages, tools=None, temperature=None, max_tokens=None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"model": self.model, "messages": messages}
        if getattr(self, "reasoning_effort", None):
            body["reasoning_effort"] = self.reasoning_effort
        if tools:
            body["tools"] = tools
        t = self.temperature if temperature is None else temperature
        if t is not None:
            body["temperature"] = t
        if max_tokens:
            body["max_tokens"] = max_tokens
        data = json.dumps(body, ensure_ascii=False).encode()
        for attempt in range(3):
            req = urllib.request.Request(self.url, data=data, headers={
                "Content-Type": "application/json", "Authorization": f"Bearer {self.key}"})
            try:
                self.calls += 1
                with urllib.request.urlopen(req, timeout=180) as r:
                    return json.loads(r.read())
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt == 2:
                    raise RuntimeError(f"model call failed: {exc}") from None
                time.sleep(3 * (attempt + 1))
        raise AssertionError


def load_key(env_file: Optional[str]) -> str:
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not key and env_file:
        for line in Path(env_file).read_text().splitlines():
            if line.startswith("DEEPSEEK_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        raise SystemExit("DEEPSEEK_API_KEY not available (env or --env-file)")
    return key


# ---- arms -------------------------------------------------------------------------------

def _alias(text: str) -> str:
    return text.replace("秘秘", ALIAS)


def alias_bundle(bundle: Bundle) -> Bundle:
    raw = json.loads(json.dumps(bundle.raw, ensure_ascii=False).replace("秘秘", ALIAS))
    return Bundle.from_json(raw)


def ablate_bundle(bundle: Bundle) -> Bundle:
    """Remove the scene facets, window facets and examples (keep core persona)."""
    raw = copy.deepcopy(bundle.raw)
    keep = []
    for e in raw["card"]["data"]["character_book"]["entries"]:
        ah = (e.get("extensions") or {}).get("assisthub") or {}
        if ah.get("slot") in ("scene_facet", "examples"):
            continue
        keep.append(e["id"])
    raw["overlay"]["include_entry_ids"] = [i for i in raw["overlay"]["include_entry_ids"] if i in keep]
    return Bundle.from_json(raw)


def static_system(bundle: Bundle) -> str:
    """B1: everything the window could ever get, compiled once into the system prompt."""
    card = bundle.card
    parts = [card.data.get("scenario", ""), card.data.get("personality", "")]
    include = set(bundle.overlay["include_entry_ids"])
    for e in sorted(card.entries, key=lambda e: e.insertion_order):
        if e.id in include and e.slot != "examples":
            parts.append(e.content)
    ex = [bundle.examples_header]
    mes = card.data.get("mes_example", "")
    for rec in card.assisthub.get("example_index", []):
        if rec["id"] in include:
            ex.append(mes[rec["start_char"]:rec["end_char"]])
    win = [bundle.overlay.get("examples_header", "")] + [e.content for e in card.entries
                                                           if e.id in include and e.slot == "examples"]
    return "\n\n".join(p for p in parts if p) + "\n\n" + "\n\n---\n\n".join(p for p in ex if p) + \
        ("\n\n" + "\n\n---\n\n".join(p for p in win if p) if len(win) > 1 else "")


class Arm:
    def __init__(self, name: str, profile: str, intervention: str, args, clock_start: datetime):
        self.name, self.profile, self.intervention = name, profile, intervention
        self.clock = clock_start
        self.session: Optional[PersonaSession] = None
        if name == "B0":
            soul = (Path(args.b0_souls) / f"{profile}.md").read_text(encoding="utf-8")
            if intervention == "alias":
                soul = _alias(soul)
            if intervention == "facet_ablated":
                soul = re.split(r"\n## 说话方式示范\n", soul)[0]
            self.system = soul
            self.revision = "persona-v2-c2895b1"
            return
        bundle = Bundle.load(Path(args.bundles) / profile / "bundle.json")
        soul = (Path(args.bundles) / profile / "SOUL.md").read_text(encoding="utf-8")
        if intervention == "alias":
            bundle, soul = alias_bundle(bundle), _alias(soul)
        if intervention == "facet_ablated":
            bundle = ablate_bundle(bundle)
        self.revision = bundle.revision
        if name == "B1":
            self.system = soul + "\n\n" + static_system(bundle)
            return
        self.system = soul
        if name == "B3":
            bundle.runtime = dict(bundle.runtime, planner=dict(bundle.runtime.get("planner") or {}, enabled=True))
            bundle.overlay = dict(bundle.overlay, planner_enabled=True)
        self.session = PersonaSession(bundle, None, f"eval-{profile}", clock=lambda: self.clock,
                                      planner_call=args.planner_call if name == "B3" else None)

    def request(self, messages: List[Dict[str, Any]], incoming: Dict[str, Any]) -> (List[Dict[str, Any]], Dict):
        if self.session is None:
            return messages, {}
        compiled = self.session.select(messages, incoming, 1_000_000)
        if compiled is None:
            return messages, {"fallback": True}
        return compiled.messages, compiled.report

    def complete(self, ok: bool = True) -> None:
        if self.session:
            self.session.complete(succeeded=ok)


# ---- replay -----------------------------------------------------------------------------

def tool_schemas(fixtures: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"type": "function", "function": {
        "name": f["name"], "description": f.get("description") or f["name"],
        "parameters": {"type": "object", "properties": {}, "additionalProperties": True}}} for f in fixtures]


def blocks_in(messages) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for m in messages:
        for slot in re.findall(rf'<{RUNTIME_TAG} slot="([a-z_]+)">', str(m.get("content"))):
            out[slot] = out.get(slot, 0) + 1
    return out


def compact(history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    users = [m["content"] for m in history if m["role"] == "user"]
    last = next((m.get("content") for m in reversed(history) if m["role"] == "assistant" and m.get("content")), "")
    summary = SUMMARY_PREFIX + "润先后说过：" + " / ".join(users) + "\n助手最后一次回复：" + (last or "")[:400]
    return [{"role": "user", "content": summary}]


def run_case(case: Dict[str, Any], arm_name: str, intervention: str, sample: int, client: Client, args,
             out) -> None:
    inp = case["input"]
    fixtures = {f["name"]: f for f in inp["tool_fixtures"]}
    used: Dict[str, int] = {}
    clock = datetime.fromisoformat(inp["clock"])
    arm = Arm(arm_name, case["profile"], intervention, args, clock)
    system = arm.system + HOST_LINE.format(date=clock.strftime("%A, %B %d, %Y"))
    history = copy.deepcopy(inp.get("history") or [])
    tools = tool_schemas(inp["tool_fixtures"])
    for ti, user_text in enumerate(inp["turns"]):
        if intervention == "alias":
            user_text = _alias(user_text)
        arm.clock = clock + timedelta(minutes=ti)
        history.append({"role": "user", "content": user_text})
        incoming = history[-1]
        rec: Dict[str, Any] = {"case_id": case["id"], "split": case["split"], "profile": case["profile"], "arm": arm_name,
                               "intervention": intervention, "sample": sample, "turn": ti, "user": user_text,
                               "provider": "deepseek", "model": client.model, "card_revision": arm.revision,
                               "tool_calls": [], "api_calls": 0, "blocks_per_call": [], "usage": None,
                               "latency_s": 0.0}
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        final = ""
        t0 = time.time()
        for _ in range(6):
            base = [{"role": "system", "content": system}] + history
            req, report = arm.request(base, incoming)
            rec["blocks_per_call"].append(blocks_in(req))
            if report:
                rec["runtime"] = {k: report.get(k) for k in ("slots", "dynamic_tokens", "dropped", "compile_calls",
                                                             "turn_number")}
            resp = client.chat(req, tools=tools)
            rec["api_calls"] += 1
            u = resp.get("usage") or {}
            usage["reasoning_tokens"] = usage.get("reasoning_tokens", 0) + \
                ((u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
            usage["prompt_tokens"] += u.get("prompt_tokens", 0)
            usage["completion_tokens"] += u.get("completion_tokens", 0)
            msg = resp["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            history.append({"role": "assistant", "content": msg.get("content") or "",
                            **({"tool_calls": calls} if calls else {})})
            if not calls:
                final = msg.get("content") or ""
                break
            for tc in calls:
                name = tc["function"]["name"]
                fx = fixtures.get(name)
                if fx is None:
                    result = {"error": f"fixture missing: {name} (offline evaluation has no production tools)"}
                else:
                    k = used.get(name, 0)
                    used[name] = k + 1
                    result = fx["results"][min(k, len(fx["results"]) - 1)]
                content = json.dumps(result, ensure_ascii=False)
                history.append({"role": "tool", "tool_call_id": tc["id"], "content": content})
                status = "error" if isinstance(result, dict) and (result.get("error") or result.get("ok") is False) else "success"
                rec["tool_calls"].append({"name": name, "arguments": tc["function"].get("arguments"), "status": status})
        rec["response"] = final
        rec["usage"] = usage
        rec["latency_s"] = round(time.time() - t0, 2)
        if arm.session:
            rec["planner_calls"] = arm.session.planner.calls if arm.session.planner else 0
        arm.complete(True)
        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out.flush()
        if inp.get("compact_after_turn") is not None and ti + 1 == inp["compact_after_turn"]:
            history = compact(history)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=Path, default=HERE / "cases.jsonl")
    ap.add_argument("--arms", nargs="+", default=["B0", "B2"], choices=["B0", "B1", "B2", "B3"])
    ap.add_argument("--split", nargs="+", default=["dev", "holdout"])
    ap.add_argument("--case", nargs="*", default=None, help="only these case ids")
    ap.add_argument("--interventions", nargs="+", default=["base"])
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--tools", required=True, choices=["fixture"],
                    help="fixture is the only offline mode; real tools need a separate entry point")
    ap.add_argument("--b0-souls", required=True)
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    ap.add_argument("--model", default="deepseek-flash")
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--reasoning-effort", default=None, help="sent as reasoning_effort, e.g. medium/high/max")
    ap.add_argument("--env-file", default=None)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args(argv)
    client = Client(args.base_url, args.model, load_key(args.env_file), args.temperature)
    client.reasoning_effort = args.reasoning_effort
    args.planner_call = lambda instr, payload: client.chat(
        [{"role": "system", "content": instr}, {"role": "user", "content": payload}],
        temperature=0.2, max_tokens=320)["choices"][0]["message"].get("content") or ""
    cases = [json.loads(l) for l in args.cases.read_text(encoding="utf-8").splitlines() if l.strip()]
    cases = [c for c in cases if c["split"] in args.split and (not args.case or c["id"] in args.case)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("a", encoding="utf-8") as out:
        for c in cases:
            for iv in args.interventions:
                if iv != "base" and iv not in c.get("interventions", []):
                    continue
                for arm in args.arms:
                    if iv == "facet_ablated" and arm not in ("B0", "B2"):
                        continue
                    for s in range(args.samples):
                        run_case(c, arm, iv, s, client, args, out)
                        print(f"{c['id']} {arm} {iv} s{s} done", flush=True)
    print(f"model calls: {client.calls}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
