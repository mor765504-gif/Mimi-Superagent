# AssistHub 增量安全加固：总控入口

日期：2026-10-09。状态：PREPARED，未开始产品施工，未部署。

用户要求：保留原本可靠的代理设施，按「设计施工方案 → 仓库提前量 → 总控词」交付。安全目标是主人保留完整管理权、指定业务防止出站绕行、内部资源不被普通代理身份触达、CI 不继承任意生产 root 权限。本计划不替代 D0.2，也不把全面隐身作为本轮交付承诺。

## 入口与基线

先读 [DESIGN](DESIGN.md)，再读 [IMPLEMENTATION](IMPLEMENTATION.md)；执行入口是 [MASTER_PROMPT](MASTER_PROMPT.txt)。本目录是本项目唯一规格源，Issue 只记录分工、状态、证据和阻塞，不复制另一份设计。

- 仓库：`mor765504-gif/assisthub`。
- main 基线：`cabc17e3d85e3dd3a1f1513999365227bde7e91f`。
- 已读取服务器镜像：`state/vps@8d382a823439ff4d438345a6f1aca9ee9f8679f4`；STATUS 标注 2026-10-09 15:23 +08。是服务器提交的镜像，不是本轮 SSH 现场验收。HK/AI 四条回环探针成功，不代表 Mac 端到端或故障断流验证通过；另有失败 unit，不能宣称全机健康。
- 既有部署分支上轮已核对基线：`ops/mimi-deploy@5b1b6a6a15e624b767539deca3584a86c1b9b14d`。开工必须重新读取，本项目不写该分支。
- 必须接续的现成工作：[PR #249](https://github.com/mor765504-gif/assisthub/pull/249)，head `fix/agy-remote-acceptance@6bb4d1d7305cad5d47efc524dfbae8e51c90e4a3`。读取时 open、未合并，API mergeable=false。先重新核实再处置，不把缓存 mergeable 当成已定位的冲突原因。已阅读其 diff；本轮没有复跑其测试，不采信报告中的测试数量为本轮结果。

纠正此前范围：main 中旧 AGY 验收缺陷仍在，但 #249 已有修复候选，所以 S1 是接续评审和补缺，不从零重写。它的安装器仍有整段环境输出，采集失败吞并、缺少目录放行等路径需要反例验证；报告中的生产成功与回滚断言需回到实际证据核实。

## 三包与双 DAG

| 包 | 责任 | 施工入口分支 | 必需验收 |
|---|---|---|---|
| S1 | 接续 #249，修真实验收和脱敏 | `codex/security-s1-acceptance-20261009` | A1 离线反例、A0 非干扰 |
| S2 | 代理内部目的地址隔离、严格出口、加密上游候选 | `codex/security-s2-network-20261009` | A2 配置兼容、A3 Linux 隔离实验、A0 |
| S3 | 主人/CI 身份分离、受控发布入口 | `codex/security-s3-owner-deploy-20261009` | A4 权限与发布反例、A0 |

准备分支：`plan/security-incremental-20261009`。三条施工入口初始均只携带本目录文档，没有产品修改或部署效果。

Build DAG：C0 核对基线/并发写集 → S1、S2、S3 独立离线施工 → I0 集成候选。S2 内的纯策略与实验可以并行，但同一配置生成器由 S2 唯一 owner 修改；S3 的真实网络切换依赖 S2 的实际管理通路验收。

Acceptance DAG：A0 静态非干扰先行；A1/A2/A4 可独立离线执行；A3 在 A2 后使用隔离 Linux。每包所需节点通过才能报该包 CODE_VERIFIED；I0 汇总为 RC_READY。生产阶段 G1 仓库发布、G2 受控 canary、G3 切换分别授权，不能由上一阶段状态自动推导。

## 总控及写集

沿用 C0/C1、I0 唯一集成者与 Build/Acceptance DAG。C0 负责范围、风险和许可；C1 调度证据与任务；S1/S2/S3 是三个主要施工 owner；两个独立 reviewer 分别核验网络/兼容与身份/发布，I0 综合。并行数量随实际工具能力，不虚报 Subagent。没有 Subagent 时串行执行相同任务契约，不再设计第二套控制器。

- S1 不写 `infra/`、工作流和运行态镜像；先获得 #249 对应路径 ownership 后再改同名文件。
- S2 不写 `.github/`、Core、Moodle、人物卡及 Mac 私有配置。
- S3 不写 S1 验收脚本、S2 配置生成器或 D0.2 产品路径。`.github/workflows/` 需要与正在施工的 CI owner 明确交接。
- I0 独占本目录规格更新和跨包接线；不重写别人的分支，不自动合并 #249 全部内容。
- `state/vps` 只由 VPS 写。不得把该分支的会话、真实凭据、订阅 URL 或配置值复制到本计划。

## 权限与完成标准

本次只发布设计、计划、总控词和远程任务入口。不建立/修改生产服务，不变更账户、密钥、防火墙、SSH、上游、订阅、IP、DNS，不采购机器、不新增付费 API。不开 PR，避免 docs-only 准备触发目前所有 PR 都会启动的自托管测试。后续产品 PR 需要先核对触发范围和 runner 身份。

用户将总控词交给执行 Agent 后，授权范围为离线代码施工、隔离测试、各自分支提交、集成候选与待审 PR。推 main、推部署分支、真实 VPS/Mac 变更、切换密钥或关闭公网 SSH 不在这个默认授权内。

验收回执沿用仓库 [验证与回执规则](../../../AGENTS.md#verification-and-receipts) 的 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact。未执行检查记 NOT_RUN，证据不足记 UNVERIFIED，实际执行后断言不成立记 FAIL。必需检查缺失时整体验收未完成。相同失败两轮无新证据只停止该局部重试 lane，独立包继续，goal blocked 工具遵循自身阈值。

最低交付：可定位的 scoped diff、真实测试退出码、精确代码/环境基线、未覆盖项、逐包回滚。PREPARED、CODE_VERIFIED、RC_READY、CANARY_VERIFIED、PRODUCTION_ACCEPTED 分开报告。
