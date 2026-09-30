# P9 交付说明（2026-09-30）

分支 `area/mimi-upgrade`（相对 main：P0–P8、INT-1/2/3、P9 评审修复）。本文件只写事实：代码、部署、用户端验收分开记录。

## 1. 各包状态

| 包 | 代码 | 运行 |
|---|---|---|
| P1 Frugal 旧链恢复（分页、追问提示、/card 路由与回复目标） | LOCAL_VERIFIED | LIVE_PENDING：2026-09-30 02:10 +08 已部署 release `7326c7269b6b-frugal-19b1b816ece2`，插件启用、`/card` 注册、五工具注册、五窗口重连；等待用户在 Lark 真实查询 + 卡片核价 |
| P2 intelligence（OpenRouter） | LOCAL_VERIFIED；VPS 真实 smoke：结构化输出、强制工具调用、429/超时语义、usage 成本 | NOT_DEPLOYED（无常驻服务，被 P3–P8 调用） |
| P3 公网/GitHub 调查 | LOCAL_VERIFIED | NOT_DEPLOYED；通用网页搜索 transport 尚无生产实现 |
| P4 电子书 | LOCAL_VERIFIED | NOT_DEPLOYED |
| P5 学习窗口 | LOCAL_VERIFIED | NOT_DEPLOYED；需新 Lark 应用 + profile |
| P6 技能候选/发布 | LOCAL_VERIFIED | NOT_DEPLOYED |
| P7 机票活动（条款抽取） | LOCAL_VERIFIED；公开活动发现保持 unavailable | NOT_DEPLOYED |
| P8 订阅资产 | LOCAL_VERIFIED | NOT_DEPLOYED |

生产另有两项本轮变更（非计划包，用户决定）：
- 2026-09-30 02:22 +08 秘秘五个 Hermes profile 改走 OpenRouter `deepseek/deepseek-v4-flash`（固定上游、data_collection deny），CLI 与网关实测通过。
- 2026-09-30 02:5x +08 记账桥价格表加入 OpenRouter DeepSeek（release `…-pricing0930`），待下一条真实用量验证 `estimated`。

## 2. 评审

P9 三个只读评审（R1 迁移/单写者/取消，R2 可信入口/隔离，R3 模型输出提升）共 15 条（13 Important、2 Minor），均有复现。修复组 FIX-T/S/R/Q/T2 每条先写失败测试再修复，逐条可回退。残余风险见 FIX-T2 RETURN（同 UID 进程伪造 turn，需网关专用凭据）。

验证（2026-09-30 03:3x +08，集成分支，本机沙箱外）：core 502、legacy adapters 222、flight 112、school 30、intelligence 57、public_research 20、resources 61、ebook 18 + run_local 全部通过。

## 3. 部署顺序

**第 1 步已执行（2026-09-30 13:28 +08，经 GitHub Actions `vps-run`，run 36673582359）**：release `513d8b4f4861-mimi`（`area/mimi-upgrade` + 合入 `main` 至 #106）；Core 停机约 1 秒；快照 `/var/lib/assisthub-core/backups/pre-v14-20260930T0528Z`（用旧代码生成）；离线迁移后 schema 14、integrity ok、既有 27 表行数不变、新增 33 表；ping 返回 schema 14；drain 与 Hermes 网关已重启并 active。事前在生产数据一致副本上演练同样结果。服务器 python 缺 `pypdf`（P4 部署前需安装）。回滚：见 §4，上一 release `7326c7269b6b-frugal-19b1b816ece2-pricing0930`。第 2–6 步未执行。


前置：Core 一致备份（`backup.snapshot`）→ 确认生产 schema 仍为 8。

1. **Core v8→v14**：新 Lean release 以集成分支 core 为准；停 Core → 迁移在启动时执行 → 检查 schema_meta=14、integrity ok、既有表行数不变 → 启动。Core 与 adapters 必须同一 release（旧 adapter 不对新 Core 以外的 op 发请求，新 op 对旧 adapter 不可见）。
2. **Frugal（含 P9 travel 修复、P7 条款抽取）**：同 P1 流程切 frugal release 与插件软链，重启网关，重复 P1 真实验收。
3. **P2 运行时**：各使用方 unit 以 `EnvironmentFile=/etc/assisthub-core/luna.env`，`LUNA_MODEL=deepseek/deepseek-v4-flash`。
4. **P8 订阅**：MCP 挂到秘秘主 profile；提醒投影随 secretary tick。
5. **P3/P4**：MCP 挂到对应 profile；P3 网页搜索 transport 未实现前只开放 GitHub 与已知 URL 抓取。
6. **P5/P6**：需用户新建 Lark 应用「准备读博的秘秘」、提供 app 凭据位置；新 profile + school_ingress；技能发布目录与账号隔离按 deploy/hermes/secretary-school。

## 4. 回滚

- 代码：软链/Lean current 指回上一 release（P1 前为 `7326c7269b6b-frugal-9829c09efe90`，P1 后为 `7326c7269b6b-frugal-19b1b816ece2`）。
- 数据：v14 迁移只加表；回退代码时 **不能** 用 schema 8 Core 打开 v14 库（会被拒绝）。回退需恢复迁移前快照，且会丢失迁移后写入——因此 v14 上线后优先前向修复。
- Hermes 模型：各 profile `config.yaml.bak-openrouter-20260930T022142`，`DEEPSEEK_API_KEY` 仍在。

## 5. 未覆盖

- 所有新功能无真实用户端验收。
- P3 通用网页搜索、P7 公开活动发现未接生产数据源。
- gpt-6-luna 暂不可用（OpenRouter 账号限制闭源模型、Azure 学生订阅配额为 0，见 REVISIONS 第 6 条），当前以 DeepSeek 替代。
