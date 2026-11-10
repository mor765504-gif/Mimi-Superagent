# Jeon Version1

## 当前任务覆盖：2026-10-10，5090 单卡 16 小时一次交接

最新用户目标：由一个 Codex 总控完成剩余施工、GitHub 整合、所选 RTX 5090 服务器部署、已有数据整理、真实秘秘实验孪生体、Qwen3.8-27B QLoRA/SFT、恢复、评估、回传及停费。当前入口为 [5090/16h 执行包](plans/rtx5090-16h-20261010/README.md) 和 [唯一总控指令](plans/rtx5090-16h-20261010/CONTROLLER.md)。

本入口覆盖下文历史 Mac-only、PRO6000/4小时建议、两边人工交接与仅20步机械结束安排。原有训练宪法、事实外置、数据证据、单卡互斥和生产隔离继续适用。正式训练/完整恢复/真实模型评测/完整秘秘孪生体尚有明确施工缺口；本包发布只证明设计与任务交接，不授予 GPU 或能力 PASS。后续实际运行承接用户总控指令的明确授权，最长累计计费57600秒，不因恢复重置，不自动增加费用或替换生产。

旧 PR15 的 native/pilot 收据代码按实际差异接续，PR11数据修复单独核对。不得复制旧证据冒充本轮验证，也不得让过时阶段限制触发反复许可请求。以下历史内容保留为来源与既有工作记录。

## 当前执行覆盖：MacBook 开练前 24 小时

用户于2026-10-09明确改为MacBook本地准备、不用VPS。当前施工入口为 [Mac24](plans/mac24/README.md)，包含技术/数据选型、逐任务计划、服务器交接和 [GPT](plans/mac24/GPT_CONTROLLER.md) / [Gemini](plans/mac24/GEMINI_CONTROLLER.md) 两边总控词。GPT/I0唯一负责公共接口和最终合并；Gemini负责数据域。先交可用机械包，同时扩大资料库存，不等全量整理才准备训练。

本轮已在 Mac 实际执行：真实 Hermes 请求录制、实际 tokenizer/labels、32 条机械数据冻结、CPU 微型更新和新进程重载已通过验收。同一 107 文件清单的交接包、无网 Linux 演练、406 项完整 CPU 回归和独立审查已通过，实际聚合器返回 [MAC_PREP_READY](docs/mac24/MAC_PREP_READY.json)。MAC_PREP_READY与GPU_RUNTIME_PENDING分开；真实GPU验证仍未完成。F0的公共运行时验证函数实现文件固定为 `src/jeon/contracts.py`，与其公共schema一起由GPT/I0维护。旧Day-0的VPS安排和租卡前必须实际通过GPU检查的表述由Mac24替代。以下内容保留既有设计背景；本轮宿主和首张实验卡按Mac24执行。

私有仓库：`mor765504-gif/Jeon-version1`。研究基线与实际源码并存；当前证据见 [交付状态](DELIVERY.md) 和 [控制面](CONTROL.md)。CPU 微型模型只证明训练机制，尚未验证目标 Qwen3.8-27B 的 NF4/GPU 训练或能力提升。

## 当前入口

先读 [Mac24 当前施工](plans/mac24/README.md) 与验收收据，再参考 [最终收敛 v2](plans/CONVERGENCE_V2.md)、 [实施计划](plans/IMPLEMENTATION_V2.md)、[CONTROL](CONTROL.md) 和 [总控提示词](MASTER_PROMPT.md)。[训练宪法](TRAINING_CONSTITUTION.md) 与 [方向 v2](plans/DIRECTION_V2.md) 的基本原则不变；本次对窗口、验证、对照和恢复范围的细化以最终收敛为准。

一个 Jeon；主候选沿用 Qwen3.8-27B 后训练权重，目标 RTX5090 32GB，QLoRA/SFT起步。这是当前选择，不是已完成的模型或GPU兼容性验证。复用自有 Core/Hermes/学院/Research OS，外部项目只作研究参照。

首轮执行顺序：真实Hermes对记录型mock → 长度普查与渲染金样 → 原始Qwen隔离宿主 → 合成短训与重载 → 已审核数据A/B/C → 同条件当前冠军比较。正式训练窗口不默认2048，reasoning模式不静默关掉；二者由实际接线证据锁定。

## 研究与审计

[B1-B7资料库](research/library/CATALOG.md) 保留原文；[GPT v1](research/convergence/2026-10-04/README.md) 保留历史；[最终裁定](research/convergence/2026-10-04-v2/DECISIONS.md)、[共享探针](research/convergence/2026-10-04-v2/PROBES.md) 与 [输入审计](research/convergence/2026-10-04-v2/AUDIT.md) 是当前接续依据。

117条分支记录、旧59条及9项细化有中央映射；42个分类节点不是42个已证实Jeon故障。执行层只保留8条不变量、5组共享验证及1组条件验证。原始ZIP与完整双路registry的哈希见输入锁，未声称所有原包已重新归档Git。

## 当前可运行检查

```sh
prep_python="$HOME/JeonLab/envs/prep/bin/python"
"$prep_python" scripts/verify.py
"$prep_python" scripts/verify_convergence.py
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 "$prep_python" -m unittest discover -s tests -v
"$prep_python" scripts/doctor.py --evidence "$JEON_READINESS_INPUTS"
```

先按 [环境说明](env/README.md) 准备隔离 Python 3.12 CPU 环境及固定模型元数据；不修改系统 Python。`JEON_READINESS_INPUTS` 是 I0 生成的可信外部收据清单，不能填虚构 PASS。doctor 缺证据时退出 2；不给 --evidence 时保留 seed-only 行为。完整回归不跳过必需 ML 依赖。GPU 预算未批准，本次 GitHub 集成不启动 GPU、私人数据上传或生产接线。

## 2026-10-09：选型与首次短训接续

本轮对话已编排为 [启动补充](plans/STARTUP_2026-10-09.md)、[Hermes 源码普查](research/library/runtime/HERMES-2026-10-09/REPORT.md)、[来源记录](research/library/runtime/HERMES-2026-10-09/SOURCES.json) 和 [机器可读工作包](research/library/runtime/HERMES-2026-10-09/LAUNCH_MANIFEST.json)。这些是研发输入，不是 SFT 数据或已执行任务。

以 Hermes v0.21.6 固定源码和 Axolotl v0.20.0 官方配方作为本轮验证候选。Hermes 完整能力普查、Computer Use 自愈闭环和生产升级不阻塞 F0/T0 与训练环境准备；首次短训仍保留输入、监督、真实前反向、保存重载和隔离宿主验证。此补充不改写 Convergence v2 的能力验收门，也不启用任何运行或费用标志。
