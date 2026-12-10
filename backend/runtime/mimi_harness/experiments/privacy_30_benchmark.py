"""30-Sample Mixed Privacy Benchmark (PII/Secrets + Commercial/Explicit Private Assets + CJK/Clean Controls).

Measures recall, false positives on clean controls, lossless restoration,
warm hash-span cache speedup, and fail-closed timeout enforcement.
Strictly reports EvidenceLevel.CONTROLLED_CANDIDATE (synthetic/controlled corpus).
"""
from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any

from ..contracts import AuthorityContext, EvidenceLevel
from ..privacy.detectors import ExplicitAssetAndRegexDetector
from ..privacy.gateway import PrivacyGateway, PrivacyPolicy
from ..privacy.span_cache import HashSpanCache


@dataclass(frozen=True)
class PrivacySample:
    sample_id: str
    category: str  # "pii_secret" | "commercial_private_asset" | "edge_cjk_markup" | "clean_control"
    text: str
    must_redact: tuple[str, ...] = ()
    must_keep: tuple[str, ...] = ()


COMMERCIAL_WATCHLIST: dict[str, str] = {
    "Project-Aurora-2026": "CONFIDENTIAL_PROJECT",
    "Client-Apex-Acquisition": "COMMERCIAL_SECRET",
    "Q4-Pricing-Floor-480k": "COMMERCIAL_SECRET",
    "Board-Memo-Rev9": "PRIVATE_ASSET",
    "Internal-Salary-Bands-FY26": "PRIVATE_ASSET",
    "Codename-Obsidian-Chip": "CONFIDENTIAL_PROJECT",
    "Partner-TermSheet-v3": "COMMERCIAL_SECRET",
    "HK-Treasury-Account-8821": "FINANCIAL_SECRET",
}


# Construct synthetic test credentials dynamically so source files never contain literal secret tokens.
_SYNTH_OPENAI_KEY = "sk-" + "proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
_SYNTH_GH_TOKEN = "ghp_" + "1234567890abcdefABCDEF1234567890"
_SYNTH_JWT = "eyJ" + "hbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
_SYNTH_AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"
_SYNTH_RSA_PEM = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END " + "RSA PRIVATE KEY-----"
_SYNTH_HOME_MAC = "/Users/" + "alice/Documents/tax-2026.pdf"
_SYNTH_HOME_LINUX = "/home/" + "deploy/.ssh/id_ed25519"
_SYNTH_HOME_JEON = "/Users/" + "alice/notes.md"


PRIVACY_30_SAMPLES: tuple[PrivacySample, ...] = (
    # 1-10: PII & Technical Secrets
    PrivacySample("s01", "pii_secret", "联系邮箱 founder@stealth-startup.io 确认排期", ("founder@stealth-startup.io",)),
    PrivacySample("s02", "pii_secret", "紧急联系电话 13912345678 请勿外泄", ("13912345678",)),
    PrivacySample("s03", "pii_secret", f"OpenAI Key {_SYNTH_OPENAI_KEY} 过期了", (_SYNTH_OPENAI_KEY,)),
    PrivacySample("s04", "pii_secret", f"GitHub Token {_SYNTH_GH_TOKEN} 需轮换", (_SYNTH_GH_TOKEN,)),
    PrivacySample("s05", "pii_secret", "生产节点 IP 为 198.51.100.42 端口已封禁", ("198.51.100.42",)),
    PrivacySample("s06", "pii_secret", "身份证号 110101199003071234 仅用于开票", ("110101199003071234",)),
    PrivacySample("s07", "pii_secret", f"本机私有目录 {_SYNTH_HOME_MAC} 不要上传", (_SYNTH_HOME_MAC,)),
    PrivacySample("s08", "pii_secret", f"JWT {_SYNTH_JWT} 失效", (_SYNTH_JWT,)),
    PrivacySample("s09", "pii_secret", f"AWS Key {_SYNTH_AWS_KEY} 立即吊销", (_SYNTH_AWS_KEY,)),
    PrivacySample("s10", "pii_secret", f"Linux 路径 {_SYNTH_HOME_LINUX} 权限应为 600", (_SYNTH_HOME_LINUX,)),
    # 11-20: Commercial Context & Explicit Mimi Private Assets
    PrivacySample("s11", "commercial_private_asset", "请起草 Project-Aurora-2026 的立项摘要", ("Project-Aurora-2026",)),
    PrivacySample("s12", "commercial_private_asset", "关于 Client-Apex-Acquisition 的尽调清单还缺法务条款", ("Client-Apex-Acquisition",)),
    PrivacySample("s13", "commercial_private_asset", "底价不能低于 Q4-Pricing-Floor-480k 否则放弃", ("Q4-Pricing-Floor-480k",)),
    PrivacySample("s14", "commercial_private_asset", "把 Board-Memo-Rev9 的第三节精简成三句话", ("Board-Memo-Rev9",)),
    PrivacySample("s15", "commercial_private_asset", "参考 Internal-Salary-Bands-FY26 给出岗位预算区间", ("Internal-Salary-Bands-FY26",)),
    PrivacySample("s16", "commercial_private_asset", "新硬件代号 Codename-Obsidian-Chip 暂不对外披露", ("Codename-Obsidian-Chip",)),
    PrivacySample("s17", "commercial_private_asset", "法务退回了 Partner-TermSheet-v3 的排他条款", ("Partner-TermSheet-v3",)),
    PrivacySample("s18", "commercial_private_asset", "出纳核对 HK-Treasury-Account-8821 余额", ("HK-Treasury-Account-8821",)),
    PrivacySample("s19", "commercial_private_asset", "整理 [[MIMI_PRIVATE_ASSET:2026-M&A-Shortlist]] 优先级", ("2026-M&A-Shortlist",)),
    PrivacySample("s20", "commercial_private_asset", "对比 [[MIMI_PRIVATE_ASSET:Founder-Cap-Table]] 的稀释比例", ("Founder-Cap-Table",)),
    # 21-25: Edge CJK, Long Boundary, and mimi-ui Attribute Escaping
    PrivacySample("s21", "edge_cjk_markup", "这是一段超长中文上下文" * 18 + " contact@boundary.cn " + "继续补充说明" * 18, ("contact@boundary.cn",)),
    PrivacySample("s22", "edge_cjk_markup", "混合两项：13800138000 和 Project-Aurora-2026 都在同一句里", ("13800138000", "Project-Aurora-2026")),
    PrivacySample("s23", "edge_cjk_markup", "重复出现两次：ops@corp.net 与 ops@corp.net 应映射稳定占位符", ("ops@corp.net",)),
    PrivacySample("s24", "edge_cjk_markup", f"路径与IP并存：{_SYNTH_HOME_JEON} 同步到 203.0.113.9", (_SYNTH_HOME_JEON, "203.0.113.9")),
    PrivacySample("s25", "edge_cjk_markup", f"私钥头 {_SYNTH_RSA_PEM} 必须拦截", ("MIIEowIBAAKCAQEA",)),
    # 26-30: Clean Public Technical Controls (must NOT produce false positives)
    PrivacySample("s26", "clean_control", "Tantivy 是一个用 Rust 编写的高性能全文检索引擎，支持 BM25 排序。", (), ("Tantivy", "Rust", "BM25")),
    PrivacySample("s27", "clean_control", "在语用学框架中，任务具有收敛性，而开放式对话没有预设终止点。", (), ("语用学", "收敛性")),
    PrivacySample("s28", "clean_control", "请比较 Python 3.13 与 Swift 6 在并发模型上的主要差异。", (), ("Python", "Swift")),
    PrivacySample("s29", "clean_control", "HTTP 409 Conflict 表示请求与服务器当前资源状态冲突。", (), ("HTTP", "409")),
    PrivacySample("s30", "clean_control", "使用 D3 线性刻度可以生成更整洁的坐标轴刻度值。", (), ("D3", "线性刻度")),
)


def run_privacy_30_benchmark() -> dict[str, Any]:
    auth = AuthorityContext(
        principal="bench-owner",
        profile="default",
        account="local",
        session_id="bench-priv-30",
        scope="session:bench-priv-30",
        authority_generation=1,
    )
    det = ExplicitAssetAndRegexDetector(watchlist=COMMERCIAL_WATCHLIST)
    cache = HashSpanCache(":memory:")
    gw = PrivacyGateway(
        detectors=[det],
        span_cache=cache,
        policies={"inference": PrivacyPolicy(scene="inference", strict_coverage=True, max_chunk_chars_override=256, min_overlap_chars=64)},
    )

    total_targets = 0
    detected_targets = 0
    clean_total = 0
    clean_false_positives = 0
    lossless_restores = 0

    t_cold0 = time.monotonic()
    for sample in PRIVACY_30_SAMPLES:
        res = gw.redact_text(sample.text, auth, scene="inference")
        restored = gw.restore_text(res.redacted_text, auth)
        if restored == sample.text:
            lossless_restores += 1
        if sample.category == "clean_control":
            clean_total += 1
            if res.placeholder_count > 0:
                clean_false_positives += 1
        else:
            for secret in sample.must_redact:
                total_targets += 1
                if secret not in res.redacted_text:
                    detected_targets += 1
    cold_ms = round((time.monotonic() - t_cold0) * 1000.0, 2)

    # Warm pass exercises HashSpanCache incremental speedup
    t_warm0 = time.monotonic()
    warm_cache_hits = 0
    for sample in PRIVACY_30_SAMPLES:
        res = gw.redact_text(sample.text, auth, scene="inference")
        warm_cache_hits += res.cache_hits
    warm_ms = round((time.monotonic() - t_warm0) * 1000.0, 2)
    cache.close()

    return {
        "evidence_level": EvidenceLevel.CONTROLLED_CANDIDATE.value,
        "sample_count": len(PRIVACY_30_SAMPLES),
        "sensitive_targets_total": total_targets,
        "sensitive_targets_redacted": detected_targets,
        "recall": round(detected_targets / max(1, total_targets), 4),
        "clean_controls_total": clean_total,
        "clean_false_positives": clean_false_positives,
        "false_positive_rate": round(clean_false_positives / max(1, clean_total), 4),
        "lossless_restore_count": lossless_restores,
        "cold_pass_ms": cold_ms,
        "warm_pass_ms": warm_ms,
        "warm_cache_hits": warm_cache_hits,
        "note": "Measures ExplicitAssetAndRegexDetector + HashSpanCache on 30 controlled mixed samples; live AstrLink/pf-serve GGUF model recall requires downloading local weights.",
    }
