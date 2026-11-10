# Jeon Final Convergence v2 总控

## 当前任务覆盖：2026-10-10，5090 单卡 16 小时一次交接

最新用户目标：由一个 Codex 总控完成剩余施工、GitHub 整合、所选 RTX 5090 服务器部署、已有数据整理、真实秘秘实验孪生体、Qwen3.8-27B QLoRA/SFT、恢复、评估、回传及停费。当前入口为 [5090/16h 执行包](plans/rtx5090-16h-20261010/README.md) 和 [唯一总控指令](plans/rtx5090-16h-20261010/CONTROLLER.md)。

本入口覆盖下文历史 Mac-only、PRO6000/4小时建议、两边人工交接与仅20步机械结束安排。原有训练宪法、事实外置、数据证据、单卡互斥和生产隔离继续适用。正式训练/完整恢复/真实模型评测/完整秘秘孪生体尚有明确施工缺口；本包发布只证明设计与任务交接，不授予 GPU 或能力 PASS。后续实际运行承接用户总控指令的明确授权，最长累计计费57600秒，不因恢复重置，不自动增加费用或替换生产。

旧 PR15 的 native/pilot 收据代码按实际差异接续，PR11数据修复单独核对。不得复制旧证据冒充本轮验证，也不得让过时阶段限制触发反复许可请求。以下历史内容保留为来源与既有工作记录。

## 本轮优先入口：Mac24

本次用户要求在自己的MacBook准备开练前24小时，不用VPS。先读 [Mac24入口](plans/mac24/README.md)，再按 [GPT工程总控](plans/mac24/GPT_CONTROLLER.md) 与 [Gemini数据总控](plans/mac24/GEMINI_CONTROLLER.md) 分域执行。GPT/I0仍是唯一公共接口和合并owner，不是新增两套根控制器。F0运行时验证函数文件为src/jeon/contracts.py。新工作包与来源核验见该目录；历史VPS步骤不再执行。

本轮先形成可用机械包并持续扩大原始/候选库存；Mac CPU PASS与真实CUDA PASS分列。以下v2原则保留，本轮准备宿主、首轮96GB实验资源及后续5090/4060移交以Mac24明确安排为准。

接手现有 `mor765504-gif/Jeon-version1`，不是重建项目。先读AGENTS、TRAINING_CONSTITUTION.md、plans/DIRECTION_V2.md、plans/CONVERGENCE_V2.md、plans/IMPLEMENTATION_V2.md、CONTROL，以及最终DECISIONS/PROBES。先读取Git实际HEAD并compare后续改动，不以本聊天的旧SHA覆盖新提交。

目标：一个Jeon，在自有Core/Hermes/学院/Research OS中，把经过审核的工作与互动材料训练成可迁移能力。当前Qwen3.8-27B/5090/QLoRA-SFT选择不重开；外部项目只是参考。四信源不变，个人生产轨迹另定用途；事实/临时状态留外部，不训练用户数据库的替代品。

当前已有公共契约、真实 Hermes 录制、实际 tokenizer/labels、谱系编译冻结、CPU 微型训练/新进程重载和评测装置。已验收证据见 docs/mac24/*-acceptance.json；最新 GitHub 完整 CPU 回归在 653fbbb12b8001e4a193e81979f1af610f383ae4 上通过 406 项。同一 107 文件源码清单已通过无网 Linux 四命令演练和独立审查，实际 readiness 聚合器已返回 MAC_PREP_READY，依据 docs/mac24/MAC_PREP_READY.json 和外部实际收据；真实 27B/NF4/GPU 和 pilot 仍待实机。此轮 GitHub 发布不是 GPU 或生产授权。

窗口和reasoning不猜：取实际产品模式、历史thinking策略与最终prompt+target长度，固化内容哈希后才编样本。2048仅合成诊断。训练/服务对齐比较确切预测边界的prompt token；mask注解不应改变文本，目标结尾EOS不是prompt差异。无法证明前缀一致就记录未就绪，不能只说语义一样。

用8条不变量与PR-A至PR-E组织共享fixture。PR-F只在真实状态写入的重试/取消/审批出现时启用；即使不自动重试，响应丢失也要保留unknown。没有运行的probe不能标PASS，模型探针与文档验证分开。

PR-B短训检查参数集合/delta、制品身份、新进程重载和可控行为信号。masked token仍可通过上下文影响训练，因此“masked字符串没出现”不是证明；20step也不保证召回。PR-C只在相同权重/量化、同一目标下比较路径，不要求NF4与BF16逐值相同。大batch显存不够用短序列或显式加权参考，不为测累积而再租卡。

A-C固定宿主、量化、解码和模型外状态；B-D固定加入同一外部化指引。B额外上下文是干预本身，记录token/延迟，不强求四臂prompt相同。model_champion必须带评测上下文；system_incumbent是一个发布组合。同宿主比较权重；选择B宿主后在该宿主重评候选和基准。没有第二个模型产品。

每条目标保留作者、审核和事实支撑；不把后来结果倒灌过去。训练/B与fresh按谱系隔离，开发难例可由A失败发现，但发布验证要独立。冻结实用收益界、区间方法、缺失机制和选择规则。p值不显著不是无效结论，合格功效规划也不是等价检验。

先合成机械短训再pilot。D1人工审核与工程并行，不为了数量自动制造目标。无收益或证据不足可以交付报告。短smoke中断新run重启，长期resume是条件工程但保存/重载永远必需。

每工独立写集，I0维护公共接口；单GPU串行加载/训练/评测。无工具不虚构执行。控制机密钥不下发、不进Git；loopback模型服务、隔离Core、合成/回放外部业务，无隐式外呼或付费fallback。收尾报告实际命令/提交、输入版本、费用与停止回执、未测项和恢复办法。

## 2026-10-09 启动补充

继续读 [STARTUP](plans/STARTUP_2026-10-09.md) 与 [Hermes 普查](research/library/runtime/HERMES-2026-10-09/REPORT.md)。本轮优先把已有设计变成首个可验证短训闭环，不重开底座海选，也不等待 Hermes 全部能力验收。该文是历史启动输入；Mac24 已进入实际执行，当前状态以 CONTROL.md、DELIVERY.md 和绑定源码/实物的验收收据为准。

Hermes 验证候选固定到 v0.21.6 / 818c13be1dc4fd28987e1e881a9408224afd4535；训练首选 Axolotl v0.20.0 配方。配方不是已验收环境：去掉默认 packing 和 CutCrossEntropy 融合损失，沿用 Jeon smoke 数值；目标模块逐名解析并排除视觉/embedding，reasoning、历史 thinking、优化器、量化和依赖由真实解析后锁定。不要直接执行旧 model.json 的 non-thinking/8192 默认。

F0/T0 与 H1、L0、D1/E1 的独立准备并行，M0 消费真实请求；单卡依次完成 M1/T1、L1 和后续评测。纯训练器诊断可以保留为 MECHANICAL_ONLY 证据，但不能绕过原有 PR-A/B/C/D 就报 TRAIN_SMOKE_VERIFIED，更不能报能力提升。vLLM、完整 Computer Use、Kanban/Control Tower 和技能自动晋升不成为第一份 Adapter 的额外前置。

执行路由的 A/B/C/D 与模型评测 A/B/C/D 是不同命名空间，不混用。计划中的初始 NOT_RUN 是历史基线；续接必须先读实际 SHA、验收收据和工作区差异，不能重置已完成施工。只依据真实执行回执更新状态，保持未解决输入和环境失败可见。资料报告不直接编译成训练目标。
