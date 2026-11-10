# Jeon 当前控制面

## 当前任务覆盖：2026-10-10，5090 单卡 16 小时一次交接

最新用户目标：由一个 Codex 总控完成剩余施工、GitHub 整合、所选 RTX 5090 服务器部署、已有数据整理、真实秘秘实验孪生体、Qwen3.8-27B QLoRA/SFT、恢复、评估、回传及停费。当前入口为 [5090/16h 执行包](plans/rtx5090-16h-20261010/README.md) 和 [唯一总控指令](plans/rtx5090-16h-20261010/CONTROLLER.md)。

本入口覆盖下文历史 Mac-only、PRO6000/4小时建议、两边人工交接与仅20步机械结束安排。原有训练宪法、事实外置、数据证据、单卡互斥和生产隔离继续适用。正式训练/完整恢复/真实模型评测/完整秘秘孪生体尚有明确施工缺口；本包发布只证明设计与任务交接，不授予 GPU 或能力 PASS。后续实际运行承接用户总控指令的明确授权，最长累计计费57600秒，不因恢复重置，不自动增加费用或替换生产。

旧 PR15 的 native/pilot 收据代码按实际差异接续，PR11数据修复单独核对。不得复制旧证据冒充本轮验证，也不得让过时阶段限制触发反复许可请求。以下历史内容保留为来源与既有工作记录。

现有 GitHub 仓库：[mor765504-gif/Jeon-version1](https://github.com/mor765504-gif/Jeon-version1)，状态 `REMOTE_PUBLISHED`。继续使用此仓库与正常 PR 集成流程。

MacBook 是本轮唯一准备宿主，不用 VPS。GPT/I0 是唯一公共契约、冻结数据与 main 合并 owner；Gemini 负责来源、下载、各来源解析、中文候选和语义审核。续接先 fetch 实际 main/PR，检查工作区差异，不重置新代码。入口：[Mac24 工作令](plans/mac24/GPT_CONTROLLER.md)。 基本原则遵循 [方向 v2](plans/DIRECTION_V2.md) 与 [收敛 v2](plans/CONVERGENCE_V2.md)；本轮宿主、准备顺序及执行证据以 Mac24 和实际收据为准。

## 实际已验收

- F0 公共契约支持来源观测、候选与审核分离、完整目标哈希、时间边界及未知值；合同提交 `0e492a954d37be39b33797786dae3ec0c8784645`。
- T0 实际运行固定 Hermes v0.21.6：4 个合成会话、8 个真实请求，包含 call-only、多调用和失败修复；生产 Hermes/秘秘未修改。
- M0 使用实际固定 tokenizer/template。显式 medium thinking、保留历史 thinking；原始 8 请求在 2048 下全部 overflow，未截断。2048 仅用于缩短 system 的合成机械样本，pilot 窗口未定。
- D1 机械 v1 已冻结（v0 保留）：32 条规则审核变体、4 个母情境、1,000 监督 token；外部摘要 `a18168883f37cb5062977a74c096e813d6f03dc51f9df2e00f1ade48ace217b1`。输入、来源、渲染和数组均有物理绑定。
- L0 随机 tiny Llama + PEFT 的 CPU 更新、冻结参数检查、保存及新进程重载通过；不等于 Qwen/NF4/GPU 验收。
- Mac ARM64 与 Linux/AMD64 CPU 环境分别锁定；GitHub 完整 CPU 回归在 `653fbbb12b8001e4a193e81979f1af610f383ae4` 通过 406 项（无跳过）。

各项精确源码哈希与边界见 [验收记录](docs/mac24/)。计划中的初始 NOT_RUN 保留为历史，不能覆盖这些执行收据。

## 当前集成门槛

107 文件候选已通过最终固定源码核验、无网 Linux 演练、406 项必需 CPU 回归与独立审查；实际聚合器返回 **MAC_PREP_READY**。精确基线和边界见 [报告](docs/mac24/MAC_PREP_READY.json)。最终 main SHA 在合并后回读并绑定外部交接包。只有带外部摘要的实际收据可以授予 MAC_PREP_READY。不得把文件存在、规则自评、旧 SHA 的绿灯或子 Agent 自述当作完成。

资料库存与机械包分开：全量来源观测不自动成为训练目标，来源行数不等于独立母情境数；未经实际语义审核的中文候选保留 needs_review。完整数据库不阻塞合格机械包。跨源谱系先合并再分区，官方 test/dev 不进入 train/smoke。

## 固定选择与未测项

保留 Qwen/Qwen3.8-27B revision `1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0`、Axolotl v0.20.0、NF4 QLoRA。14 个模型元数据文件已缓存；18 个权重分片仍缺 55,563,006,776 bytes，选定 GPU 镜像仍缺 8,512,708,057 compressed bytes。保留 max(20 GiB, 卷容量 10%) 磁盘预留，不为下载挤满 Mac。

GPU_RUNTIME_PENDING、PILOT_REVIEW_PENDING 保持独立。MAC_PREP_READY 不等于 ALL_NON_GPU_ASSETS_READY、LAB_READY 或 TRAIN_SMOKE_VERIFIED。正式能力评测继续遵循 [训练宪法](TRAINING_CONSTITUTION.md)、[最终裁定](research/convergence/2026-10-04-v2/DECISIONS.md) 与 [探针](research/convergence/2026-10-04-v2/PROBES.md)。

普通可逆准备自主推进；不租 GPU、不扩付费 API、不动生产、不自动发布模型。H18 停止非关键框架扩展，H22 冻结审核。最终经正常 PR 合入 main、回读 SHA，再生成绑定该 SHA 的外部交接 manifest。只结束本 run 创建的进程，保留数据、冻结版本和账本。
