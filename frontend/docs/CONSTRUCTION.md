# 施工规则

## 不保守化施工的具体含义

把已经确定的功能直接做通。优先参考和复用现有代码，保持既定接口、状态和交互；发现任务范围内真实缺口就补齐。不要为了“稳妥”新增架构迁移、通用框架、重复审计、预防性兜底或全仓认证；也不能为了省代码隐藏交互、改成只读、返回假成功、留下空实现或削弱验收。

工程就绪的判定是任务卡要求的渲染、操作、持久化和实际后端行为成立。已知范围内缺陷仍须修复。尚未接通的接口如实标识，不能以文档、mock 或函数名存在代替真正接线。

## 开工顺序

1. 读取本线卡片和固定源，只补查当前任务涉及的真实入口与最近差量。
2. 认领明确写集和契约；I0 提供原型导入与最小挂载边界，各线可先用同契约 fixture 开发适配和交互，不等待 11 项复用全部完成。
3. 先写或选择能暴露本线行为问题的最小检查，再实现实际代码。显示层小改动不强制写镜像实现的测试；状态、权限、持久化和外部效果验证相应失败路径。
4. 将真实 UI 调到真实应用适配入口。借用可控第三方 fixture 时保留被测应用，不能复制业务逻辑到测试替身再验替身。
5. 跑本线必要检查与受影响消费者检查，记录实际命令、候选、环境、结果。修复已证实问题后交付。

这些步骤是施工顺序，不要求人工逐步审批。已有授权内的可逆源码、测试和 PR 工作继续推进。

## 源与复用

- 固定源在 `source-lock.json`；本线 `task.json` 列出实际路径和符号。邻近实现被写为“不是 / 不提供”的条目只用于排除误配，不能当成已有完整能力。
- 现有 UI 是原生单文件原型。I0 只按领域挂载和 action dispatch 窄拆分，保留 DOM、主题、布局和原交互，不先迁移 React、OpenUI 或新设计系统。
- 明确 fixture 与真实模式。正常运行不能以样例结果掩盖失败；历史消息、操作回执、内容身份都沿用真实来源。
- Hermes 保留模型、会话、工具和 run 权威；Core 保留业务、版本和持久化权威；工程控制仍经过现有可信控制入口。
- 当上游已有对应 PR，只核对它与本线相关的实际 diff、head 和接受范围，复用有效变更，不重写整包或直接把“open”当已落地。
- open-intelligent-ui / OpenUI 用作源码参考。mimi-ui、OpenUI DSL 与第三方观察到的 DIL 不相同；无需为复用某一接线思路迁移整个运行时。

## 并发与共享改动

26 是逻辑施工宽度，不是硬造一个 26 人调度器。每个 ready 包可并行；按实际宿主容量、真实依赖和写集冲突排队，不人为限成 2/4/6 人阶段。

`start_requires` 是开工所需接口或 fixture，`integration_requires` 是合入真实候选所需生产者，`acceptance_requires` 是验证真实链路所需环境。它们必须分开。互相提及的工作线通常是联合验收交点，不自动构成有环的启动依赖。

现有 P5 库的普通 worker 上限与当前 headless 施工通道是不同事实。不要改 lane 名绕过容量检查，也不把重写 P5 变成本轮前置。

同一分支内依赖操作顺序执行；不同分支的准备和独立验证可并行。共享 registry、根配置、公共 middleware 和 Core 迁移注册由 I0 接入。各线在自己的目录维护 feature/action 注册资料，避免 26 人改同一 switch。

## 失败与收口

失败先分清产品、接口、环境或测试驱动。对同一根因连续两轮没有新证据，只停止该根因原样重试，其他 ready 任务继续。新假说保留原失败历史。

完整变更做一次集中复核；发现具体问题就修复，复核只看该问题及改动直接影响。无新的实质变更、失败或证据，不再启动更严一层审查。保留已有效的候选证据，不能把旧 SHA 的通过改写为新候选实测。

满足本线承诺行为、既有必要门禁且没有已证明阻塞就停止扩展并交付。不要为了凑文档、断言、PR 或审查数量扩大范围。

## 社区依据

以下 issue 是报告者的个案，不是故障发生率或模型能力结论。规则采用其可操作教训，不照搬标题评价。

- [Codex #36229 的任务膨胀报告](https://github.com/openai/codex/issues/36229#issuecomment-5243941750)：不要把有界任务扩为反复认证循环。
- [Claude Code #4266](https://github.com/anthropics/claude-code/issues/4266)：测试真实功能，不为测试另造一套庞大框架。
- [Claude Code #319](https://github.com/anthropics/claude-code/issues/319)：不能修改前提或弱化测试只求通过。
- [Anthropic prompt snippets](https://github.com/anthropics/claude-code/blob/main/plugins/claude-opus-4-5-migration/skills/claude-opus-4-5-migration/references/prompt-snippets.md)：采用防止无关抽象和范围扩张的具体约束。
- [Codex review-agent](https://github.com/openai/codex/blob/main/codex-rs/skills/src/assets/samples/review-agent/SKILL.md)：只报告能证明实际影响的可修问题。
- [Playwright best practices](https://playwright.dev/docs/best-practices)：验证用户可见行为，隔离测试数据，保留实际被测应用。
