# U26 · 生成式 UI 提示注入、目录导出与示例施工计划

> 状态：本文件是实质施工指导；本次 Draft PR 尚未实现功能、尚未功能验收。PR base 为 main。
> 执行者：按本计划逐步实施，遵循 docs/CONTROL.md 当前 headless vNext 施工通道；既有授权范围内自主完成。

**Goal：** 把同一 mimi-ui 目录、合法示例和渠道能力注入真实模型，生成能渲染并交互的回复。
**Architecture：** U13 的 catalog.js 是唯一手写权威，U26 负责确定性导出、精简模板与可信 Hermes prompt 拼装。解析、渲染、交互与纯文降级继续分别由 U13/U14 提供。
**Tech Stack：** 保留原生 HTML/CSS/JavaScript 与 mimi-ui；复用 Python Core/Hermes/工程控制，必要浏览器行为沿 Playwright。
**Spec：** 已审 UI26 总体设计、`docs/CONTROL.md` 与同目录 [task.json](task.json)；本线分支 `feat/ui26-u26-gu_injection`。

## 1. 共用施工约束

- 先读 [CONSTRUCTION](../../CONSTRUCTION.md)、[ARCHITECTURE](../../ARCHITECTURE.md)、[ACCEPTANCE](../../ACCEPTANCE.md) 和 [source-lock.json](../../../source-lock.json)。
- 固定源只读复用；路径、命令、方法凡标“拟新增/拟定”均属后续施工，不代表当前已存在或部署。
- 保留既有布局、样式、丸子和全部本线交互；正常路径完成真实接线，拒绝、失败、unknown/stale 如实展示。
- 沿用既有服务和权限；lab 只做浏览器适配与投影，不另建业务状态权威，不用静态示例或本地成功替代功能。
- 各线只写自身范围；共享变更交唯一 owner。fixture 允许同期开工，真实验收条件仅阻塞对应节点。
- 验证限本线及直接受影响路径并保留既有必需 CI；不新增测试数量、覆盖率、全仓审计或逐线用户批准门槛。

## 2. 完整用户行为与完成边界

- 导出组件、属性、必需字段、受限表达式、状态引用、按钮语义和外层 mimi-ui 块边界。
- 从同一 catalog 及已验证示例生成精简说明；2–3 个例子覆盖现有主要模式，不手写第二份组件目录。
- 注入保留秘秘既有人物与工具规则；UI 能力追加到可信 profile/system prompt/ephemeral_system_prompt 接点。
- channel、locale、支持版本/组件及 App 能力由可信宿主提供；工具返回和用户文本不能扩大权限或改目录。
- 支持 UI 的真实模型回合产出 U13 可处理的块，U14 交互把当前控件值送入正确下一轮。
- 不支持 UI 的渠道得到约定纯文与真实动作语义；页面预览不能冒充实际渠道接收。
- 不重写 parser/evaluator/renderer、不迁移 OpenUI、不新建自动修复服务或全面模型评测门槛。

## 3. 固定来源与符号

| 来源 | 固定 SHA 源文件 | 读取符号与实际用途 |
|---|---|---|
| UI | [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `GU_CAT / GU_EX / GU_FN / guParse / guCheck / guEval；现有16标签` |
| UI说明 | [docs/ui/workshop-panel.md](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.md) | `原型及真实后端注入待接边界` |
| Hermes | [gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server.py) | `APIServerAdapter._create_agent / _run_agent(ephemeral_system_prompt)` |
| Hermes | [gateway/platforms/api_server.py](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/gateway/platforms/api_server.py) | `_prepare_session_chat；system_message/instructions → run_kwargs.ephemeral_system_prompt` |

## 4. 允许写集与共享唯一所有者

- `server/features/gu_injection/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- `tests/features/gu_injection/`：本线独占，模块入口按 I0 冻结的注册契约接入。
- 本线指导与契约差量仅维护 `docs/worklines/U26/`；C0 的 control/ui26 运行账本不能由本线手改。
- 独占 `prompts/genui/`、`tools/export-genui-catalog.mjs`、`tests/fixtures/genui-injection/`。
- 本线无需另建 web renderer 目录；如需本线契约，只写拟新增 `server/features/gu_injection/contracts.py`（拟新增，位于已批准写集内）。
- U13 独占 `web/shared/genui/catalog.js`、块协议与 parser/renderer；U14 独占 `contracts/genui/actions.json`。
- U01 独占会话发送/SSE；I0 独占公共 server/app.py、认证、依赖锁和宿主注册。
- 若可信注入接点仍缺 wiring，同线 companion PR 只补 `deploy/hermes/` 下独占 UI 能力组装模块；人物源和共享宿主注册由原 owner/I0 接线。

## 5. 消费与产出契约

- 消费：U13 canonical catalog/版本和 `contracts/genui/blocks.json`，U14 actions 语义；导出直接读取 catalog.js。
- 现有16标签为 Card、Row、Stat、Text、Slider、Choice、Checklist、Item、Table、Tr、Bars、Bar、If、Actions、Button、App。
- 拟新增 `CapabilityContext={channel,locale,protocol_version,catalog_version,components,supports_app}`；值由可信宿主生成。
- 拟新增 `build_capability_prompt(context,catalog_export,examples) -> str`；返回能力附加块，不能覆盖原 persona/tool 规则。
- 拟生成 `prompts/genui/catalog.generated.md`；如需 catalog.json 也只能生成，禁止手改并形成第二份权威。
- 拟维护 `prompts/genui/capability.md` 模板及2–3个合法示例；例子必须经过 U13 parser/checker 与 U14 语义验证。
- 输出说明包含 turn 进入普通会话、copy 仅复制、Slider/Choice/Checklist 本地改 S、App 隔离及纯文动作。
- 原生 session chat 的 instructions/system_message 接口已有；具体 mimi-ui 能力组装器与注入 wiring 属拟新增。
- 保留 U01 原生 session/message/run 身份；不另开 SSE、不混用 /v1/runs 事件结构或修改既定块语言。

## 6. 三段依赖，分别判断

| 条件 | 具体输入与解除方式 |
|---|---|
| `start_requires` | U13 catalog/块协议和 U14 action 语义冻结，使用现有16标签及 prompt 捕获 fixture；三线可并行。 |
| `integration_requires` | U13 catalog.js/renderer、U14 action/fallback、U01 消息发送、I0/U07 可信 channel/profile 与 Hermes 接点。 |
| `acceptance_requires` | 真实模型通道、可观测的能力版本注入和同候选 U13/U14；完成一次生成→控件→下一轮组合。 |

## 7. 五个可执行步骤

### 1. 锁定唯一目录与生成规则

- [ ] 直接消费 U13 catalog.js 的正式导出及版本，定义精简说明模板、排序和行尾规则。
- [ ] 目录字段不足时向 U13 提出元数据差量，不复制成 U26 自有手写目录。

### 2. 实现确定性导出与少量示例

- [ ] 在 export-genui-catalog.mjs（拟新增）生成 catalog.generated.md，2–3个例子只用现有受支持标签/表达式。
- [ ] 用 U13/U14 的真实校验入口验证示例；只解释已有约束，不另写解析器。

### 3. 接可信 prompt 拼装

- [ ] 在 server/features/gu_injection/ 中实现拟新增 build_capability_prompt，合并宿主 channel/locale/能力版本。
- [ ] 通过现有 instructions/ephemeral_system_prompt 接点追加；保留人格/工具规则，浏览器与工具数据不掌握能力开关。

### 4. 验证渠道和动作一致

- [ ] 捕获真实发送入口最终 prompt，核对支持 UI 与纯文渠道的差异、版本和 App 能力声明。
- [ ] 例子覆盖状态插值与 turn/copy；无 UI 渠道使用 U14 确定的文本语义，不重新发明降级。

### 5. 完成一次真实生成交互

- [ ] 同一候选运行真实模型回复→U13 渲染→控件修改→U14 Button.turn→U01 下一轮。
- [ ] 记录声明目录版本、实际合法块和当前值回传；真实失败只补相关例子/差量，不扩展成全模型评测。

## 8. 必要用户行为验证

| 场景 | 应观察结果 |
|---|---|
| 确定性目录 | 同版本 catalog 连续导出字节一致；生成物变更能追到 U13 元数据差量。 |
| 例子合法 | 2–3个例子通过真实 parser/checker，字段、状态引用与 U14 动作一致。 |
| 可信注入 | 捕获模型入口 prompt，包含宿主声明的版本/能力且保留原 persona/tool 规则。 |
| 数据不扩权 | 工具结果或用户文本宣称支持新标签/App，不改变宿主能力与目录。 |
| 真实生成交互 | 实际模型产出合法块；改控件后 turn 带当前值进入原会话，copy 不发消息。 |
| 纯文渠道 | 不支持 UI 的真实约定入口接到可读文本与动作含义；仅本地预览须标 fixture。 |

## 9. 执行命令与证据口径

- 拟新增 `tests/features/gu_injection/test_contract.py`：通过真实导出脚本与 adapter/服务入口证明目录导出、prompt 组装/注入、能力来源及信任边界。
- 拟新增 `tests/features/gu_injection/journey.spec.mjs`：驱动实际原型 action/renderer；只验证上表需要浏览器证明的用户路径。
- 后续拟执行 `python -m unittest discover -s tests/features/gu_injection -p 'test_*.py'`；使用真实导出脚本、prompt 捕获入口和冻结 fixture。
- 后续拟执行 `npx playwright test tests/features/gu_injection/journey.spec.mjs`；依赖 I0 已接好的应用、Playwright 入口与隔离测试数据。
- 上述测试文件/命令尚未创建或运行；若 I0 既有测试入口名称不同，采用其真实入口并在回执记录确切命令，不新建第二套框架。
- fixture、真实隔离宿主、外部 live 分别标明。截图、日志文案、源码字符串匹配不能替代动作后的权威回读。
- 证据保留 candidate commit、Core/Hermes 来源、环境、观测时间、命令、实际结果和必要对象引用；私密数据不进 Git。

## 10. 交付收口与当前具体条件

- 功能实现后提交有意义的本线变更组；需要后端差量时关联同线 companion PR，26 是工作线数量而非最终 PR 数上限。
- 回执沿用 status/stage/expected/actual/evidence/suspected_class/reproducibility/downstream_impact；必需但未执行的验收不能报 PASS。
- 一次范围复核集中处理真实问题；修复只重验受影响差量，无新增证据不反复全仓审查。
- 本线承诺接通、必要验证有结果且已证实的相关阻塞解决即交付；不以扩展平台或新增治理工作推迟收口。
- 代码回退用本线有意义提交的 revert；持久数据保留兼容，外部已发生效果只按真实取消/补偿处理。
- 具体接线说明：Hermes 已有通用 prompt 接点，但专用 mimi-ui 组装器未实现。真实模型/渠道可达性是验收条件，不能以 GU_EX 预写回复当模型生成证据。
- 本轮只核对指导、任务卡、固定源和所有权；未启动产品、未写业务状态、未执行功能验收，也未证明任何 live 宿主已就绪。
- 现有信息足够完成并部署施工指导；未实测的服务可达性和共享接线在 task.json 按真实依赖登记，不凭假设把整线标 BLOCKED。
