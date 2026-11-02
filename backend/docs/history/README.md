# 历史档案

只读。这里的内容记录过去的架构、基线、方案和观测，用于追溯来源和复用思路，**不是现行施工依据**。现行入口见 [../../README.md](../../README.md)。

| 路径 | 内容 | 时间 |
|---|---|---|
| `v4-architecture/` | v4.0 架构包（PostgreSQL 路线、工作包、验收用例）；已被 Lean Core 取代。原始需求条款已移到 [`../architecture/CAPABILITY_COVERAGE.md`](../architecture/CAPABILITY_COVERAGE.md) | 2026-09-16 |
| `baseline/` | B0 证据基线与 v3.1 施工蓝图 | 2026-09-14 |
| `superpowers-specs/` | ops-probe phase 0 设计（已落地为 `ops/`）、本地 PostgreSQL 迁移设计（被 SQLite Lean Core 取代） | 2026-09-14/16 |
| `REPO_MAP-2026-09-16.md`、`DATA_BASELINE-2026-09-16.json` | Neon 配额事故当日的仓库与生产实测 | 2026-09-16 |
| `REPOSITORY_CLEANUP_V1.1.md` | 仓库 canonicalization 方案，已于 2026-09-22 执行 | 2026-09-22 |
| `RUNCAIHUB_README-B0.md` | 早期 RuncaiHub 仓库说明 | 2026-09-14 |
| `2026-09-29-mimi-upgrade/` | 秘秘升级 P0–P9 施工计划、P9 交付说明及 2026-09-30 交接；已部署并于 2026-10-01 冻结。有效决定和未验收项迁至 [NEXT §9](../program/NEXT.md#9-carried-over-from-the-2026-09-29-programme) | 2026-09-29/10-01 |

搬迁后，历史文档之间的个别相对链接可能失效；需要时按上表找到新位置即可。其中的哈希清单描述的是当时的源版本，不代表当前工作树。
