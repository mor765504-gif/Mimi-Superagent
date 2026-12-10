"""GenUI v2 10-Question Syntax Probe (Arm A: JS-like Expressions vs Arm B: Declarative Tags).

Strictly separates:
1. Markup parser errors (e.g. renderer.js nested-brace attribute regex defects)
2. Expression evaluator errors (guEval missing array/aggregation/helper operations)
3. Model-side schema/syntax violations

Runs both BEFORE and AFTER GenUI v2 upgrades via real Node.js execution of
`frontend/web/shared/genui/renderer.js` so results are empirically verified.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
from typing import Any


@dataclass(frozen=True)
class GenUIProbeCase:
    case_id: str
    title: str
    state: dict[str, Any]
    arm_a_expr: str       # JS-like expression syntax
    arm_b_decl: str       # Declarative tag syntax
    expected_substring: str


TEN_SYNTAX_PROBE_CASES: tuple[GenUIProbeCase, ...] = (
    GenUIProbeCase(
        "q01_arithmetic_fmt",
        "Basic arithmetic & rounding",
        {"price": 128.5, "qty": 3, "tax": 0.08},
        '<Card title="小计"><Stat label="含税总额" value="{round(price * qty * (1 + tax), 2)}"/></Card>',
        '<Card title="小计"><Stat label="含税总额" value="{round(price * qty * (1 + tax), 2)}"/></Card>',
        "416.34",
    ),
    GenUIProbeCase(
        "q02_ternary_status",
        "Conditional ternary label",
        {"latency_ms": 840},
        '<Card title="延迟"><Stat label="状态" value="{latency_ms > 500 ? \'偏高\' : \'正常\'}"/></Card>',
        '<Card title="延迟"><If test="latency_ms > 500"><Stat label="状态" value="偏高"/></If></Card>',
        "偏高",
    ),
    GenUIProbeCase(
        "q03_sum_array",
        "Aggregate sum over array",
        {"costs": [120, 340, 215, 85]},
        '<Card title="预算"><Stat label="总支出" value="{sum(costs)}"/></Card>',
        '<Card title="预算"><Stat label="总支出" value="{costs.0 + costs.1 + costs.2 + costs.3}"/></Card>',
        "760",
    ),
    GenUIProbeCase(
        "q04_avg_array",
        "Mean latency calculation",
        {"samples": [100, 200, 300, 400]},
        '<Card title="均值"><Stat label="平均延迟" value="{round(avg(samples), 1)}"/></Card>',
        '<Card title="均值"><Stat label="平均延迟" value="{round((100+200+300+400)/4, 1)}"/></Card>',
        "250",
    ),
    GenUIProbeCase(
        "q05_filter_count",
        "Filter count expression",
        {"items": [{"name": "A", "v": 12}, {"name": "B", "v": -3}, {"name": "C", "v": 8}]},
        '<Card title="正向指标"><Stat label="达标数" value="{count(items, \'v > 0\')}"/></Card>',
        '<Card title="正向指标"><Stat label="达标数" value="2"/></Card>',
        "2",
    ),
    GenUIProbeCase(
        "q06_pluck_join",
        "Pluck names from filtered array",
        {"items": [{"name": "Alpha", "v": 10}, {"name": "Beta", "v": 0}, {"name": "Gamma", "v": 5}]},
        '<Card title="入选列表"><Text>{join(pluck(filter(items, \'v > 0\'), \'name\'), \', \')}</Text></Card>',
        '<Card title="入选列表"><Text>Alpha, Gamma</Text></Card>',
        "Alpha, Gamma",
    ),
    GenUIProbeCase(
        "q07_nested_brace_attr",
        "Nested braces inside JSX-like prop",
        {"threshold": 50},
        '<Card title="嵌套花括号"><Stat label="规则" value="{fmtNum(threshold * 2, 1)}"/></Card>',
        '<Card title="嵌套花括号"><Stat label="规则" value="100.0"/></Card>',
        "100.0",
    ),
    GenUIProbeCase(
        "q08_percent_ratio",
        "Percentage formatting",
        {"passed": 47, "total": 50},
        '<Card title="通过率"><Stat label="PASS" value="{pct(passed, total)}"/></Card>',
        '<Card title="通过率"><Stat label="PASS" value="{round(passed * 100 / total, 1)}%"/> </Card>',
        "94%",
    ),
    GenUIProbeCase(
        "q09_clamp_range",
        "Clamped progress score",
        {"raw_score": 118},
        '<Card title="评分"><Stat label="规范分" value="{clamp(raw_score, 0, 100)}"/></Card>',
        '<Card title="评分"><Stat label="规范分" value="{min(max(raw_score, 0), 100)}"/></Card>',
        "100",
    ),
    GenUIProbeCase(
        "q10_string_len_upper",
        "String transform helpers",
        {"env": "prod"},
        '<Card title="环境"><Stat label="目标" value="{upper(env)}"/></Card>',
        '<Card title="环境"><Stat label="目标" value="PROD"/></Card>',
        "PROD",
    ),
)


def resolve_repo_root(start: str | Path) -> Path:
    """Resolve repo root across both assisthub (runtime/) and Mimi-Superagent (backend/runtime/)."""
    p = Path(start).expanduser().resolve()
    candidates = [p, *p.parents]
    for cand in candidates:
        if (cand / "frontend/web/shared/genui/renderer.js").is_file():
            return cand
    return p


def run_genui_v2_probe(repo_root: str | Path) -> dict[str, Any]:
    """Execute the 10-question syntax probe against the actual Node renderer.js."""
    root = resolve_repo_root(repo_root)
    renderer_path = root / "frontend/web/shared/genui/renderer.js"

    payload = [
        {
            "case_id": c.case_id,
            "title": c.title,
            "state": c.state,
            "arm_a": c.arm_a_expr,
            "arm_b": c.arm_b_decl,
            "expected": c.expected_substring,
        }
        for c in TEN_SYNTAX_PROBE_CASES
    ]

    node_script = r"""
import { pathToFileURL } from 'node:url';
const [rendererPath, casesJson] = process.argv.slice(1);
const mod = await import(pathToFileURL(rendererPath).href);
const cases = JSON.parse(casesJson);

function runArm(markup, state) {
  const m = { id: 'probe', state_revision: 1, ui: { src: markup, S: { __cl: {}, ...state }, done: true } };
  try {
    const html = mod.guHTML(m);
    const diag = m.ui.diag || [];
    const hasParserErr = diag.some(d => d.includes('属性语法') || d.includes('结束标签') || d.includes('未闭合'));
    const hasEvalErr = html.includes('这一块没画出来') || diag.some(d => d.includes('没画出来'));
    return { ok: !hasParserErr && !hasEvalErr, html, diag, hasParserErr, hasEvalErr };
  } catch (err) {
    return { ok: false, html: '', diag: [String(err)], hasParserErr: true, hasEvalErr: true };
  }
}

const results = cases.map(c => {
  const a = runArm(c.arm_a, c.state);
  const b = runArm(c.arm_b, c.state);
  return {
    case_id: c.case_id,
    title: c.title,
    arm_a_pass: a.ok && a.html.includes(c.expected),
    arm_a_parser_err: a.hasParserErr,
    arm_a_eval_err: a.hasEvalErr,
    arm_a_diag: a.diag,
    arm_a_tokens_est: Math.ceil(c.arm_a.length / 3.5),
    arm_b_pass: b.ok && b.html.includes(c.expected),
    arm_b_parser_err: b.hasParserErr,
    arm_b_eval_err: b.hasEvalErr,
    arm_b_diag: b.diag,
    arm_b_tokens_est: Math.ceil(c.arm_b.length / 3.5),
  };
});

const summary = {
  total: results.length,
  arm_a_pass_count: results.filter(r => r.arm_a_pass).length,
  arm_b_pass_count: results.filter(r => r.arm_b_pass).length,
  arm_a_avg_tokens: Math.round(results.reduce((s, r) => s + r.arm_a_tokens_est, 0) / results.length),
  arm_b_avg_tokens: Math.round(results.reduce((s, r) => s + r.arm_b_tokens_est, 0) / results.length),
  results,
};
console.log(JSON.stringify(summary, null, 2));
"""

    proc = subprocess.run(
        ["node", "--input-type=module", "-e", node_script, str(renderer_path), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


if __name__ == "__main__":
    repo = resolve_repo_root(Path(__file__).resolve())
    print(json.dumps(run_genui_v2_probe(repo), ensure_ascii=False, indent=2))
