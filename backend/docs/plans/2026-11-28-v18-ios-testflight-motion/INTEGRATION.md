# INTEGRATION · 滚动集成、独立验收与恢复

预置静态指导 / NOT_RUN。总入口 [START](START.md)，席位/依赖与公共接口见 [WORK_PACKAGES](WORK_PACKAGES.md)，原 [MASTER_CONTROL](MASTER_CONTROL.md) 与 [V18_ACCEPTANCE](V18_ACCEPTANCE.md) 为实际范围/验收权威。复用根 AGENTS、原 run ledger、真实 host dispatcher/lease 与现有 release policy；本文件不创建第二控制器、状态库、部署机制或授权。

## 1. 滚动集成

- T0=C0=秘秘拥有唯一实际工程决策权；接管前旧授权 owner 仅负责 bootstrap，接管成功后退出主控。公共接口协调可交给单文件 owner，但不得出现第二规划 Agent。
- 固定真实基线并清点在途工作树；依赖满足、写集独立的叶子立即派工。每个席使用已有隔离 worktree/attempt 与真实权限，写入仅限获批范围；只读/验收席不得写产品源码。禁止整树复制、强推、覆盖其他席位变更或未经授权修改主分支。
- 工作者提交最小可回滚变更、测试命令及原始结果、候选 SHA、契约变更、所用依赖/版本/许可、未测场景和复现入口。只提交真实成果，不用总结性 PASS 取代回执。T0 必须实际读取并消费结果、检查 diff 与范围、确认 producer/consumer 和失败语义，再合入统一 integration 分支；共享注册表、公共 schema、release/payload 由唯一 owner 修改。
- W04/W20/W24 等重包按独立叶子滚动拆分并复用空闲席；T01–T04 提前验收已稳定叶子。若固定候选内容被后续改动影响，重跑受影响断言及下游真实场景；保留原验收 SHA 与有效继承理由。不能把单测、fixture、真实调用、真机、正式发行合成一个成功状态。
- 首轮优先验证 S01 主控、S02/S03 WPE Guest、S05 权限与 S07 iOS 最小真实路径。其他独立产品叶子并行。只有新 Browser 真路径、隔离、恢复、目标站点兼容与新包依赖闭合通过后才替换旧生产引擎；保留历史可回滚版本，不默认运行两套引擎/图形服务。TestFlight 可以先做实际可用范围的内测，不需等待全部视觉优化或72h soak，但未就绪功能必须诚实呈现，且既有适用门禁不得被取消。

## 2. 真实交付顺序

| Gate | 进入条件 | 必须留下的证据 |
|---|---|---|
| I0 固定基线 | 实际 repo/ref/账本/授权/预算/claims 已查；两份指导 #479/#480 合流，当前实际源码冲突处理 | 当前实际 SHA、在途任务/owner 与冻结工作范围；不是新账本 |
| I1 统一主控 | W01 真实 Codex 订阅 smoke；W02 原 owner/epoch 实际移交；T01 核对 | 同一秘秘发计划、直接派工、父消费、用户回执；无第二主控。其他独立叶子不必等 I1 |
| I2 执行环境 | WPE/Lima/GUI/Vault/图形对应合同及最小路径实际成立 | Guest 真实 frame/input/readback、身份/撤权/UNKNOWN/文件验证；故障恢复及对照证据；未验边界保留 |
| I3 产品内测 | 实际移动 host、真实登录、普通聊天与任务状态；对应 IOS/RR/MO 可用范围门禁 | 洁净签名 build、ASC 上传/处理/内部组/本人安装读回，文案/隐私/授权真实；版本号与源码固定。未实现 T0 不宣称手机自维护完成 |
| I4 固定候选 | R18/B18/V18/P18 与适用原 T0/H/IOS/MO/RR/P11/P17/P19 独立验收；72h/24h 观察按实际样本 | 原始 FAIL/NOT_RUN/UNVERIFIED 及修复后回执，候选 SHA、依赖许可/SBOM/版本；Linux/Mac 洁净安装和跨端真实场景 |
| I5 双仓交付 | 固定源与实际产品配对合同通过；授权 Git/发布范围核实 | AssistHub integration 候选、Mimi-Superagent 配对来源锁/差异、本地 CI、远端 checks/PR 真实回读及洁净提取安装；不上传私有档案/凭据。main 合并、正式发行及部署分别依据实际授权与门禁执行 |

I3 不依赖全部 I2/I4；例如首次内测可以只包含已通过的移动端与基础聊天功能，不自动宣称完整 RC。正式阶段各 gate 只有真实必需断言通过或原规则明确批准例外才可接受，阻塞不伪装为完成。I5 的候选配对可在正式验收前按原协议交付审查；不得以 push、Draft PR、CI 脚本存在或本地 mock 绿冒充完整 RC。CI 账户/额度问题保留真实远端状态，不绕过保护；本地 CI 结果另记。

## 3. 失败分类、回滚与持续施工

- 按根 AGENTS 的 PRODUCT_DEFECT/ENVIRONMENT/TEST_HARNESS/EXTERNAL_TRANSIENT/STALE_STATE/ACCEPTED_EXCEPTION 分类并验证。FAIL 仅在真实执行断言不成立时使用；不可达/缺授权/缺外部环境记 NOT_RUN 或 UNVERIFIED，保留后续真实恢复条件。同因两轮无新证据只阻塞该 lane；继续其他就绪工作。用户只在实际需要新授权、交互验证或无法自动处理的阻塞时介入。
- 崩溃/重启恢复同一 run、owner/epoch、原预算与任务进度，从实际权威账本重建。若已发动作效果不明，先读回/协调，不能清状态或重试生成重复任务/付款/发送。停止后确证原进程实际退出再释放资源；旧 owner 迟到事件不覆盖新 attempt。GUI 交接保留原 session/owner/generation；撤权阻止新效果，已发生的业务效果不因 Git revert 自动逆转。
- 升级/发布前保存可恢复的一致性备份（原 SQLite 与引用 blobs/凭证引用按原权威，不复制运行中裸数据库）；验证 schema/version 兼容、持久 Guest/profile/任务、移动端会话及旧客户端适用范围。若数据迁移不可逆，先确认实际审批及完整恢复路径。更新失败回到最后验证的版本并协调未决效果，保留日志与 KB、原任务及授权，不恢复失效凭据。
- 回滚使用已有发布机制与可审计 revert，不破坏 Git 历史；停用新触发、协调 in-flight/UNKNOWN、按实际 owner succession 规则处理主控恢复。不能启动另一位 C0 来临时接管而未移交 epoch。对新 Browser 回滚旧可验证发行版本，不在运行时偷偷跨引擎/宿主重试。
- 持续维护完成每个故障后把适用性、触发/根因、真实修复 SHA、RED/GREEN、独立回执与永久回归关联到 KB；真实执行状态仍由原账本负责。没有任务时不让 GPT 空转刷 token。用户手机可正常查看真实进展、提出下一目标、停止或接收交付；无常在线宿主时如实等待。最终状态更新只在实际 NEXT/原账本，不创建新的动态总账。

全部门禁以 [V18_ACCEPTANCE](V18_ACCEPTANCE.md) 为准；这里是执行顺序和验收证据关系，不重复定义评分或降低断言。
