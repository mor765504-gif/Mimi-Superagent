# 秘秘 Lark UI 总控入口

日期：2026-10-03。状态：U0–U4 CODE_VERIFIED（离线范围及缺口见交付记录）；三项集中评审问题已修复。功能 PR #143 待合并；U5 未验收，生产部署、重启、真实外发未授权。

## 1. 三步走与权威入口

设计审阅 → 将批准版合入 GitHub 前置指导 → 用户转交总控提示词启动施工。文件本身或草稿 PR 的存在不构成开工授权。

本轮只保留三份文档：[VISUAL_SPEC.md](VISUAL_SPEC.md) 是用户视觉/交互原稿；[IMPLEMENTATION.md](IMPLEMENTATION.md) 是施工设计、接口和 U0–U5 验收计划；本文件负责入口、授权与启动词。IMPLEMENTATION §3 明示原稿缺口及工程建议，不改原稿。

开工先遵守根 [AGENTS.md](../../../AGENTS.md)、[REPOSITORY.md](../../architecture/REPOSITORY.md)、[LEAN_CORE.md](../../architecture/LEAN_CORE.md)，检查现行 [NEXT.md](../../program/NEXT.md) 和[规划索引](../README.md)，再按包读取相关源码。旧聊天、历史计划和本轮未合并前稿不能替代完整版本。

## 2. 当前 GitHub 状态与基线

设计读取基线：`371972892012bec7d1dcc0dc20faaa674bfef935`。

本次恢复核对 main：`b27e6c842a99cbce99a9e9c1e8e70b4620277418`。main 已有 VISUAL_SPEC、初版 IMPLEMENTATION 和后来写入的旧 CONTROL。此前称“批准状态已经在 main 修正、交接已统一”的说法不准确；修订位于草稿 PR #141，分支 `docs/lark-ui-handoff-20261002`。

本次在同一个文档分支对齐上述 main，保留完整工程稿和待审阅状态，不强推、不重写历史、不另建重复 PR。用户已在当前总控会话明确批准并要求先合并本 docs-only PR；通过本 PR 更新批准状态及 NEXT，不直接写 main。原稿与本次上传文件一致，保持不变。

用户批准后，先合并 docs-only PR，再在最新 main 的隔离施工分支开始代码。若 main 又前进，只对账相关新增变化，不能 reset 到任何旧基线。仓库版本不代表生产版本。

实际启动基线：PR #141 已于 2026-10-02 合并为 `e868d927438e9861afc066d60c4a7e8bbfa7a4eb`，包含 #142 长期工程规则。施工分支为 `codex/secretary-lark-ui-20261002`，唯一产品 writer 为 Sol 6.1 High；总控负责范围、Git 集成和验收。U0–U4 施工中，尚未宣称 CODE_VERIFIED。

## 3. 分工与权限

本轮由用户指定的当前总控负责；worker 型号和数量沿用用户在施工环境的明确选择，本次 UI 方案不重新分配模型，也不把秘秘运行时 DS/Luna 当工程账号。共享代码区只有一个主要 writer；只读核对可以并行。缺少子代理工具时顺序执行，不新建调度平台或持续监工链。

默认一个聚焦工作区、一组可回退提交、一个功能 PR、一次集中最终检查。细则沿用 AGENTS，不在启动词重复整份工程纪律。

| 动作 | 边界 |
|---|---|
| 当前文档修订 | 用户已审阅批准，先合并 docs-only 指导；其后从最新 main 的隔离 secretary 工作区启动 U0–U4 |
| 正式文档合并与 U0–U4 | 用户审阅并转交启动指令后执行；合并时更新规划状态及 NEXT 的入口 |
| 真实测试卡 | 只用明确获准的独立测试群；无目标/权限时先交离线样例，不转发工作私聊 |
| 生产启用、部署、重启 | 核对对应有效授权；文档合并和测试群允许不能自动扩大为生产权限 |
| 凭据与私人数据 | 沿用现有安全配置；token、session、真实 chat id 和私人材料不入 Git |

缺少上游源码或权限只停依赖它的包，纯渲染/离线测试继续；不重复申请已经有效的授权。测试群内的选择样例使用模拟业务，不触发真实发信、下单或运维动作。

## 4. 总控启动提示词

以下文字供用户审阅本轮工程提案后转交 Opus。仅在文件中读到它，不代表用户已经发出指令。

```text
你负责 AssistHub / 秘秘 Lark UI 工程总控。我已审阅本轮工程方案，现在按它施工，不重新设计视觉。

先读 AGENTS.md、docs/architecture/REPOSITORY.md、docs/architecture/LEAN_CORE.md，以及 docs/plans/2026-10-02-lark-ui/ 下的 CONTROL.md、VISUAL_SPEC.md、IMPLEMENTATION.md，并核对 NEXT 的相关在途工作。

完整修订在文档 PR #141（docs/lark-ui-handoff-20261002）。尚未合并时先核对最新差异、合并 docs-only 指导并更新规划状态，再从最新 main 的隔离 secretary 工作区开工；不要直接使用 main 上旧稿，不 reset 或覆盖新工作。

按 U0→U4 完成结果卡、进度卡、普通回复、系统提示和按钮链路。沿用我在施工环境指定的 worker，共享代码只有一个主要 writer。复用 Hermes 现有接线，不改 Core、人物卡、运行时模型路由或业务权限，不增加通用消息/调度平台。

验收以仓库计划为准：关注项不折叠；“完成 · 4 步 · 1 步出错”显示警告；一轮最多进度卡加结果；重复点击、发送未知、重启恢复不重复处理。按包先写失败测试再实现，跑受影响回归和一条离线跨边界流程，验证 patcher 与 legacy 真正可回退，提交一个功能 PR。

云端交付到 CODE_VERIFIED，回报 commit/PR、真实测试、缺口和回滚。U5 交本地在独立测试群验收电脑/手机×浅色/深色及原稿八项；不发工作私聊。没有对应有效授权不部署、不重启、不真实外发。局部缺条件只停对应步骤，其余继续。
```

## 5. 收尾状态

CODE_VERIFIED、DEVICE_VERIFIED、USER_ACCEPTED、LIVE_VERIFIED 分开记录。真实客户端确认和用户点头不能由 API 成功、离线快照或模型打分代替。

最初 docs-only 指导只做文档检查；当前产品验收见[交付记录](../../evidence/2026-10-02-lark-ui-delivery.md)，不以文档检查代替产品测试。实现回退先切 legacy；不删除业务回执、不重新开放已消费按钮。完整实施要求在 IMPLEMENTATION，不另建重复交接账本。

## 6. 暂停与恢复检查点

2026-10-02 用户因剩余额度约 1% 要求先冻结，执行与测试已停止。产品 `defea128d058aa1f1b8998dc969d95ba3b96caab`，功能 [Draft PR #143](https://github.com/mor765504-gif/assisthub/pull/143)。76 项离线检查通过不能覆盖已发现的三个问题；状态为暂停 WIP，非 CODE_VERIFIED。恢复入口与容量、present_result 隐藏、空 cleanup 三项修复见[唯一交付记录](../../evidence/2026-10-02-lark-ui-delivery.md)。保留现有隔离工作区，不重新设计；无部署/重启/外发。

2026-10-03 用户明确要求继续；恢复原 Sol 6.1 High writer 和同一隔离分支。已核对并正常合入 main `4109ec2c7428c1f5a7bc21b786c51905893056c2`，新增学习窗口研究/导出与本轮 UI 无文件重叠；保留其现有行为。只修复已确认三项问题并复测受影响路径，不重新设计或重复全仓评审。

最终产品基线：`2a3ccbd8af8d00a31d1b2091f1d5a64f34b3c5dc`。三项问题已关闭，并补验空 cleanup 后、final 前迟到进度；总控独立受影响验收 61 项通过、零跳过，含真实源码副本安装后 E2E。保留前一产品基线的 76 项及完整 patcher 回退证据，未变部分不重复全审。U5 四种设备/主题组合及原稿八项全部留本地独立测试群。
