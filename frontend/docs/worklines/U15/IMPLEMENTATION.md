# U15 · 正式组织、岗位与权限详情 · 施工指导

> 当前是施工指导 Draft。功能代码尚未实现，真实应用和外部 live 尚未验收；本文件不是完成回执。

- 分支：`feat/ui26-u15-org_formal`；PR base：`main`。
- 本线任务卡：[task.json](task.json)。
- 功能承诺沿已审阅 UI26 设计；本文新增适配字段/接点均按 proposed 待施工实现。

## 1. 先读共用约束

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工顺序、最小差量、共享写入与跨仓协作。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：lab 薄适配、Hermes/Core/控制宿主的权威边界。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：fixture、真实应用、外部 live 与候选证据规则。
- [source-lock.json](../../../source-lock.json)：固定源码与特殊分支版本；与下列引用不符时报告具体差异。

## 2. 完整交付行为

- 保留正式组织图、列表、岗位详情、缩放与岗位跳转；数据由正式 registry 生成，页面本线维持只读。
- stable seat_id 是路由和日志身份；显示名重复或改名不改变岗位关联，岗位详情、上下级和调用入口一致。
- 准确显示 layer/parent/called_via、model、memory、permissions、spawn、budget、status；缺失信息按未知或未配置呈现。
- 正式 registry 新增、暂停、归档岗位后回读真实变化；不能把前端 SEATS 或 seats.example.yaml 充作运行组织。
- 区分长期 seat 与临时 instance；temps_only 的岗位按规范显示数量，临时执行者按 spawned_by 归属。

原任务卡验收：registry 中新增或停用的岗位回读后准确呈现；详情与实际 stable seat_id 一致；示例 YAML 不显示为真实组织。

## 3. 固定源与准确复用点

| 固定源文件 | 现存符号/入口 | 版本边界 |
|---|---|---|
| [research-agent-v2/docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `orgHTML / orgChart / orgList / formalEdges / seatDetail / graphHTML / graphMount`；动作 `orgmode / orgview / oseat / org-bg / oseat-go / og-zoom` | UI 固定源；演示行为须替换真实接线 |
| [research-agent-v2/docs/ui/org/seats-registry.md](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/docs/ui/org/seats-registry.md) | `seats schema / 组织页怎么从它生成` | main（已核验固定源） |
| [research-agent-v2/docs/ui/org/seats.example.yaml](https://github.com/mor765504-gif/research-agent-v2/blob/4a92006e515147d994491a19c196cc3ad76f47e6/docs/ui/org/seats.example.yaml) | `seats / rules` | main（已核验固定源） |

- seats-registry.md 规定正式文件位于 ~/.control-plane/ 下，但没有证明当前宿主已有某个文件名或运行 HTTP 服务。
- 示例 YAML 是格式参考，个别记录缺字段也不能借此默认真实 active；必填错误应有定位诊断。
- permissions 是被展示的注册规则，实际派发仍需 U01/宿主权限校验；前端展示不能成为授权来源。

## 4. 写集、唯一所有者与 companion PR

本线在 lab 的独占写路径：

- `web/features/org_formal/`
- `server/features/org_formal/`
- `tests/features/org_formal/`
- `contracts/seats.json`

- U15 唯一维护 contracts/seats.json；U01、U02、U16 只读并消费稳定 seat_id 与 registry 版本。
- I0/U07 提供可信宿主读取身份和公共注册；本线不写用户浏览器指定的任意文件路径。
- 若宿主缺正式 registry 读入口，在 assisthub 对应宿主目录增加同线只读 companion 接点，具体文件路径实施时核实。
- 正式组织或群成员写回由 U16 同线领域接口处理并与 U02 配合；U15 不添加另一个写 registry 的页面。

共享文件变更给对应 owner 提供具体 patch/接口需求，由唯一 owner 接线；不通过复制实现绕开所有权。

## 5. 消费与产出契约

| 方向 | 最小内容 | 来源/规则 |
|---|---|---|
| 消费 | registry 版本/更新时间、来源路径标识和读取状态 | 源文件地址由可信宿主配置，实际名称尚待核验。 |
| 产出 | contracts/seats.json：id/name/layer/parent/status | 保留现有 seats schema；seat_id 对应原 id，不换成显示名。 |
| 产出 | called_via/entry/model/memory/permissions/spawn/budget | optional 缺失不伪造默认可用，原字段含义不另造。 |
| 产出 | active/paused/archived 与可派发判断所需事实 | 注册状态与 runtime 可用性分离，U01 再做真实派发许可。 |
| 消费 | 临时 instance 的 run_id/spawned_by/seat | U16/U17 的运行观察只用于数量与关联，不写入正式 seats 列表。 |
| 拟新增 | 可信 registry 只读投影（proposed） | 冻结 source/version/as_of/diagnostics 包装；尚无已存在的浏览器 seats 路由。 |

这里的 proposed 是待实现的窄接点，不是已存在 HTTP API；编码时记录实际符号、字段与注册位置，不编造可调用路由。

## 6. 可执行施工步骤

1. **冻结 seats 契约。** 按现有 schema 明确 required/optional、id 与 called_via 映射、来源版本和不可读结果；向 U01/U02/U16 发布同一 fixture。

2. **核实并接可信读取。** 在测试宿主确认正式文件路径和读取身份；缺接点在 assisthub 补只读入口，不把示例复制成生产 registry。

3. **提取组织视图。** 复用 orgChart/orgList/formalEdges/seatDetail 与缩放，替换 SEATS 读取，保持已批准结构和详情。

4. **接变化与下游身份。** 刷新按 registry 版本更新新增/paused/archived；岗位跳转只传 stable seat_id，显示名修改不换身份。

5. **验证真实读回。** 在隔离正式格式文件上新增/停用/改名并回读；随后用已授权宿主 registry 证明真实来源和版本。

## 7. 必要验证与环境边界

| 层次 | 执行内容与可以证明的事实 |
|---|---|
| Fixture | 明确标注的示例/合成 registry 验证图形、必填诊断、同名岗位、缺 optional 与临时数量，不冒充真实组织。 |
| 真实应用测试环境 | 实际只读 adapter 读取隔离 registry 文件，真实应用刷新后确认新增/停用/改名及详情稳定映射。 |
| 外部/目标宿主 live | 读取正式宿主 registry 并展示来源/版本；若该文件或可信读身份未提供，真实组织验收阻塞但 fixture 开发可继续。 |

至少证明下列行为，复用已有正确测试；不机械增加条数、覆盖率或全仓回归：

- 两个同名岗位、单个改名和 parent/called_via 变化仍按 stable seat_id 正确路由与连线。
- 新增、paused、archived 的岗位刷新后准确出现；权限/模型缺失不得默认成允许或可用。
- 示例/fixture 模式有明确来源标签，真实模式文件不可读时不回退到样例 SEATS。
- 临时 instance 不变成正式岗位；详情与 U01/U02 消费的 ID、registry 版本一致。

测试数据、端口、临时目录/数据库按本线隔离；只跑本线和直接受影响路径及仓库既有必需 CI。

**命令状态：待施工实现。** 本 Draft 不提供虚构的启动或测试命令；I0 可运行壳就绪后，将实际命令、工作目录、环境变量名称和退出结果补入本线回执。
真实环境缺项记具体 ENVIRONMENT/BLOCKED；fixture 通过不能替代真实应用或外部 live 通过。

## 8. 开工、集成、验收条件

| 条件 | 本线真实依赖 |
|---|---|
| start_requires | 现有 schema、共享 seats fixture、独立写集满足即可开工，不等待真实宿主文件部署。 |
| integration_requires | 可信读路径、I0/U07 身份配置和 U01/U02/U16 的同版 seats 契约消费就绪。 |
| acceptance_requires | 正式文件存在且可读、来源版本可核验；真实新增/停用回读使用隔离测试配置，不擅改生产组织。 |

跨线引用是接口/组合验收交点，不以另一条前端尚未 ACCEPTED 构造启动环；可用同版 fixture 先行施工。

## 9. 交付与停止条件

- 本线承诺行为完整保留；不隐藏原按钮、不改弱断言，也不引入无需求依据的平台/框架。
- 应用代码、契约、必要行为测试、真实后端 companion PR 与公共接线需求形成一个可核对变更组。
- 证据标明候选 head、环境层次、对象 ID、预期/实际、命令和输出引用；未执行项与具体阻塞单列。
- 交出 contracts/seats.json、正式/fixture 来源区分、宿主读取配置说明和下游 stable ID 样例。
- 完成功能与直接边界复核后只修真实缺陷并补验受影响路径；不另加多轮审查或每线全仓测试。
- C0 更新唯一账本；单份指南或 Draft PR 发布不等于 CODE_INTEGRATED、RC_ACCEPTED 或生产部署。

**本次文档状态：** 仅依据已核验固定源编制施工包；尚未运行产品测试、尚未取得本线 live 证据。
