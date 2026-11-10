# Jeon 工程入口

## 当前任务覆盖：2026-10-10，5090 单卡 16 小时一次交接

最新用户目标：由一个 Codex 总控完成剩余施工、GitHub 整合、所选 RTX 5090 服务器部署、已有数据整理、真实秘秘实验孪生体、Qwen3.8-27B QLoRA/SFT、恢复、评估、回传及停费。当前入口为 [5090/16h 执行包](plans/rtx5090-16h-20261010/README.md) 和 [唯一总控指令](plans/rtx5090-16h-20261010/CONTROLLER.md)。

本入口覆盖下文历史 Mac-only、PRO6000/4小时建议、两边人工交接与仅20步机械结束安排。原有训练宪法、事实外置、数据证据、单卡互斥和生产隔离继续适用。正式训练/完整恢复/真实模型评测/完整秘秘孪生体尚有明确施工缺口；本包发布只证明设计与任务交接，不授予 GPU 或能力 PASS。后续实际运行承接用户总控指令的明确授权，最长累计计费57600秒，不因恢复重置，不自动增加费用或替换生产。

旧 PR15 的 native/pilot 收据代码按实际差异接续，PR11数据修复单独核对。不得复制旧证据冒充本轮验证，也不得让过时阶段限制触发反复许可请求。以下历史内容保留为来源与既有工作记录。

仓库 `mor765504-gif/Jeon-version1` 已存在，不重建。先读 README、TRAINING_CONSTITUTION.md、plans/DIRECTION_V2.md、plans/CONVERGENCE_V2.md、plans/IMPLEMENTATION_V2.md、CONTROL、MASTER_PROMPT。

用户最新决定优先。训练宪法的单模型、事实外置、证据准入、当前champion比较、生产隔离原则不变；最终收敛v2细化第一轮范围。历史七份设计和GPT v1不得改写为新结论。发现未消解冲突先定位具体条款，不凭旧聊天补造事实。

本轮只授权整理并发布GitHub。后续CPU实现按当前计划接续；付费GPU/API、私人生产数据、生产接线另需明确授权。不要把文档/CI通过叫作REPO_READY、LAB_READY或训练成功。

一个Jeon，不恢复mimi-air。Core拥有业务状态、权限、幂等和回执；Hermes组织上下文与工具；学院/Research OS继续负责已有材料。Lamark/MiMo等是研究对象，不能因看懂项目而搬其架构。

公共契约由I0维护；每工独立分支/写集，CPU可并行，GPU单owner分时。当前无真实训练器，不添加伪train.py冒充完成。先核源锁与最新上游差异，不reset、强推或覆盖独特资产。

训练材料不是文献报告。来源、actor、证据、指令权限、使用范围分别记录；目标由当时可得信息支撑。后续反馈不回填，运行时重试不冒充模型动作；错误历史不默认进loss。最终tokens/labels才是监督检查对象。

2048只保留为合成机械诊断模板，不是pilot窗口。先捕获Hermes实际请求，tokenizer普查prompt+target+特殊token，再做目标GPU测量。reasoning模式显式锁定产品路径，不默认off。单卡起步；packing/compile/fused loss等默认关闭，启用时做对应条件验证。

current_champion兼容名指带评测上下文的model_champion；system_incumbent另记实际系统组合，不是第二个模型产品。权重归因用固定宿主比较，宿主变更后候选与基准都在新宿主重评。不显著不能写成无收益。

短smoke失败可用新run从头重跑，但保存/重载必测；长pilot必须明确可接受重跑成本或验证resume。masked canary输出与否不证明mask正确；用labels和梯度归因。任何NOT_APPLICABLE只对冻结开关有效，不宣称风险永久消除。

提交前运行种子检查、verify_convergence和unittest；报告实际命令、范围、SHA、未执行项。密钥留仓库外，不复制生产HOME/数据库，不为测试修改生产配置。停止进程与停止平台计费分别确认。
