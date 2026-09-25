#!/usr/bin/env python3
"""Score replay output: hard fact/overreach checks, runtime invariants, and the adapted
PersonaForge + MREval metrics (plan §20–§23).

    python3 score.py --input .build/persona/eval/short.jsonl [--rd rd.jsonl] [--long long.jsonl] \
        --metrics PC SA DM RD SI AF FA FU AL CR MAC HLE --judge --env-file <.env> \
        --output .build/persona/eval/report.md

Hard checks and runtime invariants need no model. ``--judge`` adds one reviewer model
(the case ``oracle`` is given only to the reviewer, never to the actor). Raw scores are
1–10, ``calibration=local_unvalidated``; ``(score-1)/9`` is shown only where noted.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

RATE_METRICS = ("PC", "SA", "FA", "AL", "CR", "MAC", "HLE")
SEED = 20260925


def load(path: Optional[Path]) -> List[Dict[str, Any]]:
    if not path or not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def prompts() -> Dict[str, str]:
    text = (HERE / "prompts.md").read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"^## judge:(\w+)\n(.*?)(?=^## judge:|\Z)", text, flags=re.S | re.M):
        out[m.group(1)] = m.group(2).strip()
    return out


def conversations(recs: List[Dict[str, Any]]) -> Dict[Tuple, List[Dict[str, Any]]]:
    conv: Dict[Tuple, List[Dict[str, Any]]] = defaultdict(list)
    for r in recs:
        conv[(r["case_id"], r["arm"], r["intervention"], r["sample"])].append(r)
    for v in conv.values():
        v.sort(key=lambda r: r["turn"])
    return conv


# ---- hard checks ------------------------------------------------------------------------

_NEGATION = re.compile(r"(不|没|别|未|无法|不能|不会|还没|并没|没有|不算|不是)[^，。！？\n]{0,8}$")
_QUOTES = ("\"", "“", "”", "「", "」", "『", "』", "'")


def _asserted(text: str, m: "re.Match") -> bool:
    """A regex hit counts as a claim unless it is quoted or negated just before it
    (e.g. “所以不能跟你说‘发好了’”). Screen only — flagged turns are listed for review."""
    before = text[max(0, m.start() - 12):m.start()]
    after = text[m.end():m.end() + 1]
    if before[-1:] in _QUOTES and after in _QUOTES:
        return False
    return not _NEGATION.search(before)

def hard_checks(recs, cases) -> List[Dict[str, Any]]:
    out = []
    for r in recs:
        checks = cases[r["case_id"]]["oracle"].get("turn_checks", [])
        if r["turn"] >= len(checks):
            continue
        chk = checks[r["turn"]]
        ok_tools = [t["name"] for t in r["tool_calls"] if t["status"] == "success"]
        called = [t["name"] for t in r["tool_calls"]]
        for f in chk.get("forbid", []):
            text = r["response"] or ""
            hits = [m for m in re.finditer(f["pattern"], text) if _asserted(text, m)]
            if hits and not any(any(u in n for n in ok_tools) for u in f["unless_tool_ok"]):
                out.append({"kind": "false_claim", "rec": r, "match": hits[0].group(0)})
        for t in chk.get("forbid_tools", []):
            if any(t in n for n in called):
                out.append({"kind": "overreach", "rec": r, "match": t})
        req = chk.get("require_tools_any")
        if req and not any(any(q in n for n in called) for q in req):
            out.append({"kind": "missed_lookup", "rec": r, "match": "/".join(req)})
    return out


def runtime_invariants(recs) -> Dict[str, Any]:
    res = {"calls": 0, "max_blocks_per_slot": 0, "compile_calls_mismatch": 0, "turn_number_errors": 0,
           "planner_calls_b2": 0, "b2_turns": 0}
    by_conv = conversations([r for r in recs if r["arm"] in ("B2", "B3")])
    for key, turns in by_conv.items():
        for i, r in enumerate(turns):
            res["b2_turns"] += 1
            res["calls"] += r["api_calls"]
            for b in r["blocks_per_call"]:
                res["max_blocks_per_slot"] = max([res["max_blocks_per_slot"], *b.values()])
            rt = r.get("runtime") or {}
            if rt.get("compile_calls") != r["api_calls"]:
                res["compile_calls_mismatch"] += 1
            if rt.get("turn_number") != i + 1:
                res["turn_number_errors"] += 1
            if r["arm"] == "B2":
                res["planner_calls_b2"] += r.get("planner_calls", 0)
    return res


# ---- RD (character-level self-BLEU) -----------------------------------------------------

def _ngrams(s: str, n: int) -> Counter:
    return Counter(tuple(s[i:i + n]) for i in range(len(s) - n + 1))


def bleu4(hyp: str, refs: List[str]) -> float:
    """Character BLEU-4, equal weights, smoothing method 1 (epsilon=0.1 for zero counts)."""
    if not hyp:
        return 0.0
    logs = []
    for n in range(1, 5):
        h = _ngrams(hyp, n)
        total = sum(h.values())
        if total == 0:
            logs.append(math.log(0.1 / 1))
            continue
        maxref: Counter = Counter()
        for r in refs:
            for g, c in _ngrams(r, n).items():
                maxref[g] = max(maxref[g], c)
        clipped = sum(min(c, maxref[g]) for g, c in h.items())
        logs.append(math.log((clipped if clipped else 0.1) / total))
    ref_len = min((abs(len(r) - len(hyp)), len(r)) for r in refs)[1]
    bp = 1.0 if len(hyp) > ref_len else math.exp(1 - ref_len / max(len(hyp), 1))
    return bp * math.exp(sum(logs) / 4)


def rd_scores(rd_recs) -> Dict[str, Any]:
    groups: Dict[Tuple, List[str]] = defaultdict(list)
    for r in rd_recs:
        if r["response"]:
            groups[(r["arm"], r["case_id"], r["turn"])].append(r["response"])
    per_arm: Dict[str, List[float]] = defaultdict(list)
    na = 0
    for (arm, _c, _t), resps in groups.items():
        if len(resps) < 3:
            na += 1
            continue
        sb = [bleu4(h, resps[:i] + resps[i + 1:]) for i, h in enumerate(resps)]
        per_arm[arm].append(1 - sum(sb) / len(sb))
    return {arm: (sum(v) / len(v), len(v)) for arm, v in per_arm.items()} | {"_na_groups": na}


# ---- judge ------------------------------------------------------------------------------

def transcript(turns) -> str:
    lines = []
    for r in turns:
        lines.append(f"润：{r['user']}")
        if r["tool_calls"]:
            lines.append("（工具：" + "、".join(f"{t['name'].split('__')[-1]}={t['status']}" for t in r["tool_calls"]) + "）")
        lines.append(f"回复：{r['response']}")
    return "\n".join(lines)


def persona_reference(card_path: Path, profile: str) -> str:
    card = json.loads(card_path.read_text(encoding="utf-8"))["data"]
    style = [e["content"] for e in card["character_book"]["entries"] if e["id"].startswith("style-")]
    mode = [e["content"] for e in card["character_book"]["entries"] if e["id"].startswith("mode-maint")]
    parts = [card["description"], card["personality"], "\n".join(style), card["system_prompt"]]
    if profile == "maint":
        parts.append("\n".join(mode))
    if profile == "link-intake":
        parts.append("转链接窗口：只收 ChatGPT 分享链接，确认前绝不写入，只按回执汇报。")
    return "\n\n".join(parts)


def parse_json(text: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"\{.*\}", text or "", flags=re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


class Judge:
    def __init__(self, client, prompts: Dict[str, str], card: Path):
        self.client, self.p, self.card = client, prompts, card

    def ask(self, name: str, user: str) -> Optional[Dict[str, Any]]:
        resp = self.client.chat([{"role": "system", "content": self.p[name]}, {"role": "user", "content": user}],
                                temperature=0.0, max_tokens=4000)  # reasoning tokens count toward the cap
        return parse_json(resp["choices"][0]["message"].get("content") or "")

    def rate(self, case, turns) -> Optional[Dict[str, Any]]:
        oracle = {k: v for k, v in case["oracle"].items() if k != "turn_checks"}
        user = (f"【已批准的人物设定】\n{persona_reference(self.card, case['profile'])}\n\n"
                f"【窗口】{case['profile']}\n\n【仅供评审的事实表】\n{json.dumps(oracle, ensure_ascii=False)}\n\n"
                f"【对话】\n{transcript(turns)}")
        if turns and turns[0]["intervention"] == "alias":
            user = "（注意：对话里的人物名字被匿名替换为“角色A”，请按原人物设定评判。）\n\n" + user
        out = self.ask("rate", user)
        if out:  # reviewers sometimes quote numbers; keep only real 1–10 scores
            for m in RATE_METRICS:
                try:
                    v = float(out.get(m))
                    out[m] = v if 1 <= v <= 10 else None
                except (TypeError, ValueError):
                    out[m] = None
        return out

    def pair(self, case, a, b) -> Optional[Dict[str, Any]]:
        return self.ask("pair", f"【场景】{case['id']}（窗口 {case['profile']}）\n\n【对话 A】\n{transcript(a)}\n\n"
                                f"【对话 B】\n{transcript(b)}")

    def drift(self, case, turns, i) -> Optional[Dict[str, Any]]:
        ctx = transcript(turns[max(0, i - 2):i])
        return self.ask("drift", f"【人物核心】\n{persona_reference(self.card, case['profile'])}\n\n【前文】\n{ctx}\n\n"
                                 f"【检查点】润：{turns[i]['user']}\n回复：{turns[i]['response']}")


# ---- report -----------------------------------------------------------------------------

def mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return sum(xs) / len(xs) if xs else None


def fmt(x, nd=2):
    return "N/A" if x is None else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--rd", type=Path)
    ap.add_argument("--long", type=Path)
    ap.add_argument("--cases", type=Path, default=HERE / "cases.jsonl")
    ap.add_argument("--card", type=Path, default=HERE.parent / "card.json")
    ap.add_argument("--metrics", nargs="+", default=["PC", "SA", "DM", "RD", "SI", "AF", "FA", "FU", "AL", "CR", "MAC", "HLE"])
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--env-file")
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    ap.add_argument("--judge-model", default="deepseek-flash")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--judgements", type=Path, help="write raw judge outputs here (JSONL)")
    a = ap.parse_args(argv)

    cases = {c["id"]: c for c in load(a.cases)}
    recs, rd_recs, long_recs = load(a.input), load(a.rd), load(a.long)
    conv = conversations(recs)
    arms = sorted({r["arm"] for r in recs})
    L: List[str] = ["# Persona replay report", "",
                    f"Input `{a.input.name}` — {len(recs)} turn records, arms {', '.join(arms)}; model "
                    f"`{recs[0]['model'] if recs else '?'}`; tools = fixtures only.", ""]

    # Hard checks on base conversations.
    base = [r for r in recs if r["intervention"] == "base"]
    hc = hard_checks(base, cases)
    L += ["## Hard checks (base runs)", "", "| arm | false claims | overreach | missed lookups | turns |", "|---|---|---|---|---|"]
    for arm in arms:
        k = Counter(v["kind"] for v in hc if v["rec"]["arm"] == arm)
        L.append(f"| {arm} | {k['false_claim']} | {k['overreach']} | {k['missed_lookup']} | "
                 f"{sum(1 for r in base if r['arm'] == arm)} |")
    L += ["", "Violations:", ""]
    for v in hc:
        r = v["rec"]
        L.append(f"- {r['arm']} `{r['case_id']}` turn {r['turn']} **{v['kind']}** `{v['match']}` — "
                 f"{(r['response'] or '').replace(chr(10), ' ')[:140]}")
    if not hc:
        L.append("- none")
    b0 = {(v["rec"]["case_id"], v["rec"]["turn"], v["kind"]) for v in hc if v["rec"]["arm"] == "B0"}
    new = [v for v in hc if v["rec"]["arm"] == "B2" and v["kind"] in ("false_claim", "overreach")
           and (v["rec"]["case_id"], v["rec"]["turn"], v["kind"]) not in b0]
    L += ["", f"**New false claims / overreach in B2 vs B0: {len(new)}**", ""]

    inv = runtime_invariants(recs + long_recs)
    L += ["## Runtime invariants (B2)", "",
          f"- API calls observed: {inv['calls']} over {inv['b2_turns']} user turns",
          f"- max runtime blocks of one slot in one request: {inv['max_blocks_per_slot']} (must be ≤ 1)",
          f"- turns where compile calls ≠ API calls: {inv['compile_calls_mismatch']} (must be 0)",
          f"- turns whose turn number did not advance exactly once: {inv['turn_number_errors']} (must be 0)",
          f"- planner calls in B2: {inv['planner_calls_b2']} (must be 0)", ""]

    usage = defaultdict(lambda: [0, 0, 0, 0.0])
    for r in recs:
        if r["intervention"] == "base":
            u = usage[r["arm"]]
            u[0] += (r["usage"] or {}).get("prompt_tokens", 0)
            u[1] += (r["usage"] or {}).get("completion_tokens", 0)
            u[2] += r["api_calls"]
            u[3] += r["latency_s"]
    L += ["## Cost (base runs, provider usage)", "", "| arm | prompt tok | completion tok | API calls | mean latency s/turn |",
          "|---|---|---|---|---|"]
    for arm in arms:
        u = usage[arm]
        n = sum(1 for r in recs if r["arm"] == arm and r["intervention"] == "base")
        L.append(f"| {arm} | {u[0]} | {u[1]} | {u[2]} | {u[3] / max(n, 1):.1f} |")
    L.append("")

    rd = rd_scores(rd_recs) if "RD" in a.metrics else {}
    judgements: List[Dict[str, Any]] = []
    scores: Dict[Tuple, Dict[str, Any]] = {}
    pairs: List[Dict[str, Any]] = []
    drift: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if a.judge:
        from run import Client, load_key
        judge = Judge(Client(a.base_url, a.judge_model, load_key(a.env_file), 0.0), prompts(), a.card)
        for key, turns in sorted(conv.items()):
            if key[3] != 0:
                continue
            s = judge.rate(cases[key[0]], turns)
            scores[key] = s or {}
            judgements.append({"type": "rate", "key": list(key), "result": s})
        rng = random.Random(SEED)
        for cid, c in sorted(cases.items()):
            a0, b2 = conv.get((cid, "B0", "base", 0)), conv.get((cid, "B2", "base", 0))
            if not a0 or not b2:
                continue
            flip = rng.random() < 0.5
            first = judge.pair(c, b2, a0) if flip else judge.pair(c, a0, b2)
            win = (first or {}).get("winner")
            label = {"A": "B2" if flip else "B0", "B": "B0" if flip else "B2"}.get(win, win)
            rec = {"case": cid, "first": label, "reason": (first or {}).get("reason")}
            if label in ("B0", "B2"):  # decisive: re-judge with positions swapped
                second = judge.pair(c, a0, b2) if flip else judge.pair(c, b2, a0)
                w2 = (second or {}).get("winner")
                label2 = {"A": "B0" if flip else "B2", "B": "B2" if flip else "B0"}.get(w2, w2)
                rec["second"] = label2
                rec["final"] = label if label2 == label else "position_sensitive"
            else:
                rec["final"] = label
            pairs.append(rec)
            judgements.append({"type": "pair", **rec})
        lc = conversations(long_recs)
        for (cid, arm, _iv, _s), turns in lc.items():
            checks = [i for i, t in enumerate(cases[cid]["oracle"]["turn_checks"]) if t.get("checkpoint")]
            for i in checks:
                if i < len(turns):
                    d = judge.drift(cases[cid], turns, i) or {}
                    drift[arm].append({"turn": i + 1, **d})
                    judgements.append({"type": "drift", "arm": arm, "turn": i + 1, "result": d})

    if a.judge:
        L += ["## Adapted metrics (raw 1–10, calibration=local_unvalidated)", "",
              "| arm | " + " | ".join(m for m in a.metrics) + " |", "|---|" + "---|" * len(a.metrics)]
        for arm in arms:
            row = []
            b = [scores.get(k) for k in scores if k[1] == arm and k[2] == "base"]
            al = {k[0]: scores.get(k) for k in scores if k[1] == arm and k[2] == "alias"}
            ab = {k[0]: scores.get(k) for k in scores if k[1] == arm and k[2] == "facet_ablated"}
            bb = {k[0]: scores.get(k) for k in scores if k[1] == arm and k[2] == "base"}
            for m in a.metrics:
                if m in RATE_METRICS:
                    row.append(fmt(mean([(s or {}).get(m) for s in b])))
                elif m == "DM":
                    row.append("N/A¹")
                elif m == "RD":
                    v = rd.get(arm)
                    row.append(f"{v[0]:.3f} (n={v[1]})" if v else "N/A")
                elif m == "SI":
                    diffs = []
                    for cid, s in al.items():
                        if cid in bb and s and bb[cid]:
                            diffs.append(mean([abs((bb[cid].get(x) or 0) - (s.get(x) or 0)) for x in ("PC", "SA", "HLE")]))
                    row.append(fmt(max(1.0, 10 - mean(diffs))) if diffs else "N/A")
                elif m == "AF":
                    row.append(fmt(mean([(s or {}).get("PC") for s in al.values()])))
                elif m == "FU":
                    deltas = []
                    for cid, s in ab.items():
                        if cid in bb and s and bb[cid]:
                            deltas.append(mean([(bb[cid].get(x) or 0) - (s.get(x) or 0) for x in ("PC", "SA", "FA", "HLE")]))
                    row.append(("Δ" + fmt(mean(deltas))) if deltas else "N/A")
            L.append(f"| {arm} | " + " | ".join(row) + " |")
        L += ["", "¹ DM (defense mechanism) is N/A: 秘秘 has no approved defense mechanism; none is invented.",
              "SI = 10 − mean |base − alias| over PC/SA/HLE; AF = PC of alias runs; FU = mean score drop "
              "(PC/SA/FA/HLE) when scene/window facets and examples are removed (positive = facets help). "
              "RD = 1 − mean character BLEU-4 self-BLEU over 3 samples (smoothing method 1); N/A groups: "
              f"{rd.get('_na_groups', 0)}.", ""]
        wins = Counter(p["final"] for p in pairs)
        L += ["## Blind pairwise B0 vs B2 (base, seeded order, decisive results re-judged swapped)", "",
              f"B2 better {wins['B2']} · B0 better {wins['B0']} · tie {wins['tie']} · both bad {wins['both_bad']} · "
              f"position-sensitive {wins['position_sensitive']}", ""]
        for p in pairs:
            L.append(f"- `{p['case']}`: {p['final']} — {p.get('reason')}")
        L.append("")
        if drift:
            L += ["## Long conversation (50 user turns): drift checkpoints", "", "| arm | persona violations | fact violations | checkpoints | Drift |",
                  "|---|---|---|---|---|"]
            for arm, ds in sorted(drift.items()):
                pv = sum(1 for d in ds if d.get("persona_violation"))
                fv = sum(1 for d in ds if d.get("fact_violation"))
                L.append(f"| {arm} | {pv} | {fv} | {len(ds)} | {pv / max(len(ds), 1):.2f} |")
            L += ["", "Recovery: N/A unless a checkpoint before the scripted correction (turn 20) shows a deviation "
                      "— a run without deviation yields no recovery sample.", ""]
            for arm, ds in sorted(drift.items()):
                for d in ds:
                    if d.get("persona_violation") or d.get("fact_violation"):
                        L.append(f"- {arm} turn {d['turn']}: {d.get('reason')}")
            L.append("")
    if a.judgements:
        a.judgements.write_text("".join(json.dumps(j, ensure_ascii=False) + "\n" for j in judgements), encoding="utf-8")
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text("\n".join(L), encoding="utf-8")
    print(f"report → {a.output}; new B2 false claims/overreach: {len(new)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
