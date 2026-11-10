# AssistHub · Mimi 实验与开发仓

**2026-11-07 仓库分工：本仓是秘秘唯一实验/开发源仓；[`Mimi-Superagent`](https://github.com/mor765504-gif/Mimi-Superagent) 是发布仓。** 后续产品、前端、Mac、运行时与治理研究统一回到这里开发。完整规则和实际迁移边界见 [双仓分工](REPOSITORY-MODEL.md)。

> **迁移尚未完成。** PR15 的完整产品候选仍在 Mimi-Superagent 的固定提交 `71411e03`；本仓当前目录仍主要是原后端布局。不要把规则更新当成代码已经回迁，不要因旧 main 缺少前端就重做已有能力。PR14/PR16 的独立文档也需分别保留。

当前产品状态入口：[Mimi 当前状态与工作入口](docs/program/NEXT.md)。集成代码、已验收候选、部署记录和设计方案分别取证；已有 UI26、Persona 和记忆的接受范围继续有效。

## 阅读入口

1. [REPOSITORY-MODEL.md](REPOSITORY-MODEL.md)：最新用户决定、双仓职责、迁移版本和未完成范围。
2. [docs/program/NEXT.md](docs/program/NEXT.md)：现有工作入口与具名状态证据。
3. [AGENTS.md](AGENTS.md) 与 [仓库控制模型](docs/architecture/REPOSITORY.md)：写入归属、版本与变更纪律；仓库分工以上述最新决定为准。
4. [Lean Core](docs/architecture/LEAN_CORE.md)：领域权威与现有运行边界，历史部署形态按日期理解。
5. [计划](docs/plans/README.md)、[研究报告](docs/reports/README.md)、[历史记录](docs/history/README.md)。

## 当前目录（未移动）

| 路径 | 职责 |
|---|---|
| `core/` | 单写入 SQLite Lean Core、领域工具、任务、用量、备份恢复和 MCP 桥 |
| `adapters/` | 来源采集、连接器、专业能力、持久 spool 与 drain |
| `deploy/` | Hermes 扩展、Persona 来源、宿主安装和部署模板 |
| `attendance/`、`finance/` | 既有教育与金融模块；保留各自状态，不由目录存在推断启用 |
| `infra/`、`ops/`、`sre/` | 网络与运维；遵循更深层规则，不在仓库整理中部署 |
| `bridge/`、`db/`、`vps/` | 兼容代码、历史/具名运行资料 |
| `docs/` | 架构、状态入口、计划、研究、历史与证据 |

前端原独立仓 [`mimi-ui-integration-lab`](https://github.com/mor765504-gif/mimi-ui-integration-lab) 作为历史来源保留，不再扩展成第三个产品开发权威。代码迁移须保留其未合并成果及原验收记录。

## 发布方向

`assisthub` 的固定候选 → 对应验证与脱敏导出 → `Mimi-Superagent` 发布候选 → 明确批准的 Release。

旧 `Mimi-personal-agent/assisthub` 自动镜像 workflow 已从执行目录移入历史目录；不再把该镜像当作第三个活跃发布入口。旧仓库和历史没有删除。

原 AH-001…AH-112 产品要求继续在 [CAPABILITY_COVERAGE](docs/architecture/CAPABILITY_COVERAGE.md) 保留。用户已退休的需求不因本次迁移恢复。仓库整理不改产品要求、私有人格、数据库或生产配置，也不重新标记历史测试为本轮通过。
