# 秘秘：酒馆式角色运行架构改造与迁移施工方案

版本：1.0，评审交付版  
日期：2026-09-25  
状态：设计与施工说明已完成；未修改 GitHub，未连接 VPS 施工，未进行模型调用或线上验收。  
建议后续仓库位置：`docs/plans/2026-09-25-persona-runtime.md`。

**目标**：先建立可编排、可迁移、可测量的酒馆式角色架构，再在这个架构内精细调优秘秘。架构迁移阶段保留已经确定的人设含义，不借迁移重写人物，不要求润重新接受一轮人物访谈。

**架构决定**：在现有 Hermes 上增加一个进程内 `mimi_tavern` ContextEngine 插件。使用 Character Card V3 的数据容器、SillyTavern World Info/深度插入/Author’s Note 的编排思路、类脑教程的设计层与呈现层拆分。保留 Lark、AssistHub Core、现有工具、审批、记忆、压缩和任务执行链。PersonaForge 提供三层表示与选择性处理的参照，以及 PC/SA/DM/RD 和漂移恢复评测；MREval 提供四种能力、八个指标的诊断协议。

**实施约束**：一个主施工者、一条主施工分支、一轮集中评审。只在改动的边界测试一次，修复相关失败后重跑相关用例。没有新增常驻服务、消息总线、向量数据库、通用代理平台或多裁判集群。

> 本文的代码框、文件路径和命令构成拟实施接口及操作说明。标为“新增”的文件目前并不存在；命令不是本轮已执行记录。文中勾选表示方案覆盖情况，不表示软件已经建成。

## 交付范围与三个要求

| 用户要求 | 本文交付 | 状态 |
|---|---|---|
| 1. 施工详细，个人使用，避免冗余防御工程 | 目标模块、数据结构、注入算法、接口、文件清单、施工步骤、有限测试、发布和回滚；明确不做项 | ☑ 方案已覆盖 |
| 2. 先设计目标架构，再对照现行运行迁移；社区方案优先；准备 A.U.T.O. 制卡主脑说明 | 第一篇为目标架构，第二篇为当前基线与逐项迁移；附可放入仓库的主脑技能全文 | ☑ 方案已覆盖 |
| 3. PersonaForge 与 MREval 的成功判据 | 指标适用条件、配对干预、长对话、盲测、事实/工具回放、预算与验收门槛 | ☑ 方案已覆盖 |
| 本轮 GitHub 只读 | 仅取源码、文档、运行镜像；后续落库说明只作为待执行内容 | ☑ 已遵守 |

**可行性结论**：已找到当前运行版本对应的原生扩展点，并核对调用路径，架构在源码层面可实施。仍需未来在用户现有环境完成一次插件加载和出站请求冒烟，才能确认本机改动、模型接口与实际会话加载均符合这里的基线。该冒烟已列入施工步骤，不需要先部署一套验证平台。

---

# 第一篇：先建立目标架构

## 1. 来源校正与复用边界

### 1.1 类脑方案怎么用

采用晏的《一种通用制卡思路》作为本项目的设计参照：设计层拆为核心和内容；内容包含实体、逻辑规则和描写；呈现层负责计算组织和交互呈现。这是作者公开的方法，不将其称为整个社区唯一通用标准。[S01]

教程中 A.U.T.O. 有 ModeA、ModeB、ModeO 等制卡模式，人物卡适合以 ModeB 的方向理解。本项目沿用“先核心、再内容、再呈现”的顺序，将原教程的特殊题材核心明确改写为“秘秘的交互核心”。这是用途适配，不宣称原版 A.U.T.O. 本来就在制作个人秘书。

教程关于深度 3～4 的建议只用作起始实验设置。本文不采用其关于 Transformer、思维链的绝对化解释，也不把某个插入位置当成已证明的最佳值。

**原卡获取限制**：教程可读，但用户提供的卡市场链接目前跳转到 MiniTavern Android 仓库，未取得该实例的原卡内容。[S02] 因此附录是“A.U.T.O. 方法适配的制卡主脑工作说明”，不能标成“原版 A.U.T.O. 已安装”。以后取得原卡，先在离线制卡工作区导入并核对授权和内容，再决定是否替换主脑提示。

### 1.2 SillyTavern 用哪些现成机制

采用公开卡片格式与已定义的运行概念，不另造一套人物卡字段：

- CCv3：身份、描述、人格、场景、示例、系统提示、历史后提示、嵌入世界书、扩展字段。[S03]
- World Info：常驻/关键词激活、二级条件、排序、预算、递归与时序控制；按位置装配，而非所有内容永久堆在开头。[S04]
- Author’s Note 与历史后提示：小型当前行为锚点；与永久人物设定、工具事实分开。
- 用户 Persona 的概念只映射到润的用户上下文；不能把 SillyTavern 的用户 Persona 字段误当成秘秘的人设文件。

**支持程度**：本轮是“CCv3 文本数据与常用世界书机制的兼容运行时”，不声称复刻 SillyTavern 所有插件。支持 JSON 卡及 JSON 世界书。保留未知字段供往返导出，但不执行浏览器脚本、酒馆助手、MVU/EJS 模板、任意 JavaScript、动态 HTML、音视频或 Live2D。需要这些依赖的社区卡，导入报告必须显示具体不支持项，不能说已经完整运行。

完整 SillyTavern 可以留作可选的桌面制卡/观察工具，生产消息仍从 Lark 进入 Hermes。它不成为第二个在线对话后端。

### 1.3 PersonaForge 用哪些内容

原仓库有三个表示层：`CoreTraits`、`SpeakingStyle`、`DynamicState`。其主评测包括 PC、SA、DM、RD；长对话 Drift/Recovery 另外测量。[S05][S06]

需要纠正此前的提法：**DM 是 Defense Mechanism，不能从四项里删掉，再用 Drift 顶替。** 本方案为四项都提供评测接口，另外加长对话漂移与恢复。

原数据类要求 MBTI、大五人格数值、防御机制等字段，不能直接传 `null`。秘秘尚未确定这些心理学参数，本轮不得猜数值凑齐。因此本项目保留三层组织，使用本地可选字段适配器；只有参数完整且经润确认时，才实例化原仓库的数据类。[S07]

评测代码中存在会影响本项目的取向：部分 PC 分支对带内心独白的输出使用不同提示；SA 包含短回复、缺少口头禅等扣分。直接照搬可能奖励秘秘过度表演。[S08][S09] 本项目复用指标与配对思路，明确采用“只评用户可见回复、按本角色已确认的要求评价”的适配版，不与原论文分数直接比较。

### 1.4 MREval 怎么用

采用四能力八指标，而非让裁判给四个任意印象分。Anchoring 与 Selecting 需要对人物记忆作配对干预；Bounding 使用时间/知识边界案例；Enacting 可以复用已生成的回答评分。[S10][S11]

原研究使用小说角色与其记忆条件。秘秘接真实工具，本方案将其标为 `MREval-AssistHub adaptation`：保留诊断逻辑，另加工具事实与任务连续性测试。不把本地分数冒充 MRBench 官方成绩。

## 2. 总体结构

```text
制卡工作区（离线或用户主动启动）
润的最终决定 + 已确认的人设 + 失败案例 + 公开方法
                      |
                A.U.T.O.-adapted Coach
                用户选择的 Opus 5.5 会话
                      |
              卡片/世界书/示例的局部候选改动
                      |
               编译与离线回放评测
                      |
                经批准的人设版本
                      |
===========================================================
生产运行
Lark 私聊 / 现有卡片回调
          |
现有 Hermes profile：default / maint / link-intake
          |
Hermes 组装系统提示、原会话、记忆、工具历史
          |
ContextEngine.select_context()：mimi_tavern
  读取共享角色卡 + 本窗口 overlay
  激活世界书 / 挑选示例 / 构造当前状态
  在本次请求副本中插入选定内容
          |
现有模型与工具循环
  DeepSeek 当前配置，不在迁移时换模型
          |
现有 MCP / Core / SRE / Share Intake
          |
工具结果回到同一循环；再次编排本次 API 请求
          |
Lark 收到秘秘正文；内部标记不对用户显示
          |
on_turn_complete() 仅更新可丢弃的会话侧状态

保持独立：ai-daily、早报/健康卡、采集器、Core 调度与审批
```

职责分配不增加业务主体：

| 层 | 拥有什么 | 不拥有/不改变什么 |
|---|---|---|
| 角色卡 | 人物身份、既有气质、关系定位、风格与带条件示例 | 用户当天行程、任务是否完成、真实邮件是否发送 |
| 世界书 | 按场景出现的人设切面、术语背景、行为案例 | 实时运维结论、工具权限、未经确认的个人事实 |
| 会话状态 | 本窗口模式、已激活条目、当前轮序号、可回溯的表达状态 | 另一套任务表、审批状态、自由编造的关系史 |
| Hermes | 原消息、模型路由、工具调用、压缩、记忆和会话生命周期 | 新的业务数据库 |
| Core/SRE/Share Intake | 当前事实、动作、许可、回执 | 由人物情绪改变操作权限 |
| 制卡主脑 | 研究、整理、局部改卡、设计实验、审阅结果 | 自动替润批准品味变化、修改生产权限、自行上线 |

## 3. 数据布局：一份人物，三个工作窗口

### 3.1 唯一编辑源

新增：

```text
deploy/hermes/persona/
  card.json                 # 唯一共用人物编辑源，CCv3
  profiles.json             # 三个 profile 的差异及条目选择
  runtime.yaml              # 编排参数，不是人物文本
  provenance.json           # 本次迁移逐段来源，之后仅随实质迁移更新
  build.py                  # 生成三个 profile 的兼容 SOUL 和运行 bundle
  deploy_persona.sh         # 一次发布/回滚入口
  tests/
    test_persona_runtime.py
    fixtures/               # 小型合成卡、工具回包、会话
  evals/
    cases.jsonl             # 去标识/合成的案例与干预定义
    run.py
    score.py
    prompts.md              # 一个地方维护评分说明
```

插件源代码：

```text
deploy/hermes/plugins/mimi_tavern/
  __init__.py               # ContextEngine 发现与导出
  engine.py                 # Hermes 适配、生命周期、默认压缩继承
  card.py                   # CCv3/CCv2 导入、原样保留未知字段、字段规范化
  compiler.py               # prompt slots、合法边界、预算和请求副本
  lorebook.py               # 确定性触发与时序
  state.py                  # profile/session 侧状态
  planner.py                # 可关闭的选择性语义 workspace
```

不把每个模块拆成服务。编译产物位于忽略跟踪的 `.build/persona/`；线上只安装产物与插件代码，不临时下载社区卡或在请求中读公网仓库。

### 3.2 CCv3 使用方式

使用标准根字段 `spec: chara_card_v3`、`spec_version: 3.0`，自定义数据仅放在 `extensions.assisthub`；世界书条目扩展也放在条目自己的 `extensions` 中。[S03]

字段处理契约：

| 标准字段 | 本项目用途 | 首次迁移内容来源 |
|---|---|---|
| `name` / `nickname` | 秘秘身份 | 现有 SOUL 名称 |
| `description` | 身份与关系的简短描述 | “你们的关系”等既有文本 |
| `personality` | 稳定气质，不放实时任务 | SOUL “你是什么样的人”稳定部分 |
| `scenario` | 基础服务情境 | Lark 私聊、真实工具环境；窗口差异放 overlay |
| `mes_example` | 完整可导出的共用示例 | 原 8 段示例，保留前提和来源 |
| `system_prompt` | 卡内身份与诚实约束 | 既有底线；不能覆盖宿主权限 |
| `post_history_instructions` | 默认留空，避免迁移顺带重写风格 | 近端锚点从已确认核心派生，单独控制 |
| `character_book` | 场景切面、受条件约束的示例、背景 | 从现行文本逐项拆分 |
| `first_mes` | 不自动发开场消息 | 空字符串，不替换 Lark 原行为 |
| `alternate_greetings` / `group_only_greetings` | 保留格式能力，不启用群聊演出 | 空数组 |
| `creator_notes` | 制卡说明，只给编辑者 | 来源与适用范围 |
| `extensions.assisthub` | 本项目附加条件、来源、切面、模式、示例索引 | 由编译器维护结构 |

为避免 `mes_example` 与按需示例双重注入：`mes_example` 保留为完整互换格式；运行时按 `example_index` 从中定位选段，仅注入被选中的片段。禁止同时整段注入 `mes_example` 再追加同一批示例。迁移时每个示例获得稳定 ID，例如 `soul-v2-ex01`，不依赖模型重新生成。

示例索引使用 `id`、`start_char`、`end_char`、`profiles`、`conditions`、`source_id`，其中区间按 Unicode 字符下标 `[start_char, end_char)` 截取 `mes_example`。构建时由示例分隔符与既有角色标记重新计算下标；编辑者不手工维护偏移。索引与导出文本来自同一次构建，不能在改卡后沿用旧偏移。示例内的条件说明保留在给模型的片段中，索引条件负责额外控制是否选入。

### 3.3 自定义扩展的最小结构

以下是本项目扩展契约示意；它描述来源与条件，不是待上线的人物台词：

```json
{
  "schema_version": 1,
  "character_id": "mimi",
  "source_revision": "c2895b1304fe092f01bdf8238fac3c9d1e47285d",
  "core_facets": ["identity", "relationship", "temperament"],
  "example_index": [],
  "psychology": {
    "status": "unspecified",
    "mbti": null,
    "big_five": null,
    "defense_mechanism": null
  },
  "runtime_state_policy": {
    "automatic_relationship_growth": false,
    "automatic_energy_decay": false,
    "sidecar_is_business_authority": false
  }
}
```

空的 `example_index` 仅出现在格式示意中。真实迁移编译必须包含原有每个示例的定位结果，否则结构验收不通过。`psychology` 的 `null` 只属于本地扩展，不传入 PersonaForge 原 `CoreTraits` 构造器。

### 3.4 Profile overlay

`profiles.json` 的每个对象包含：

```text
profile_id: default | maint | link-intake
character_id: mimi
mode_id: secretary | maintenance | link_intake
include_entry_ids: 对应世界书条目 ID 列表
role_source: 当前 ROLE 文件或 default 的共用来源
capability_contract_ref: 原工具与权限文件的路径
planner_enabled: true | false
```

配置中禁止出现另一份 `relationship` 或整套 `personality` 复制。维修和转链接只提供差异，角色仍为同一秘秘。`ai-daily` 不出现在这个映射里。

权限文件作为静态宿主上下文保留，不由模型生成 overlay。切换 `mode_id` 不添加、删除或替换 MCP tools；实际工具仍由各 profile 当前配置决定。

## 4. 目标 prompt 编排

### 4.1 分离永久内容与请求内容

**永久/会话起始内容**：小型 SOUL，包含秘秘身份、宿主事实优先级、当前窗口边界、诚实约束。Hermes 自身的工具说明、用户记忆、搜索规则继续按原有机制注入。

**每次 API 请求内容**：已激活世界书、当前窗口切面、带条件的示例、工作区摘要、短小人格锚点。由 `select_context()` 在请求副本中生成。工具返回后再次调用编排，但不重复推进“用户轮次”。

不要仅仅把旧 SOUL 拆成十个文件，再把十个文件全部拼回开头。拆分必须改变“什么场景用什么内容”和“放在哪个位置”。

### 4.2 逻辑插槽

| 插槽 | 内容 | 初始设置 | 说明 |
|---|---|---|---|
| `identity_static` | 身份与不可变规则 | SOUL，会话起始 | 足以让插件失效时仍为基本秘秘 |
| `before_char` / `after_char` | 常驻背景或模式摘要 | 跟随静态定义 | 按标准世界书位置映射 |
| `examples` | 当前最相关的 0～2 个示例 | 历史前，标注示范非经历 | 没有满足前提就不使用 |
| `core_anchor` | 从已有核心选出的短锚点 | 聊天深度 3 | 起始参数，可比较 D0/D3/D4 |
| `scene_facet` | 当前模式/语境的切面 | 聊天深度 1 | 不注入整个技能手册 |
| `turn_state` | 本轮已知与未知、当前处理状态 | 当前工具块完成后的尾部 | 不替代原工具回包 |
| `post_history` | 经批准的短提示 | 初始为空 | 不能每轮添加完整自检表 |

**深度定义**：本实现对自然语言 user/assistant 消息计数，工具调用消息和与它配对的所有结果作为原子块，不拆开。`D0` 是当前请求合法尾部，`D1` 位于最后一个自然语言消息之前。没有足够历史时落在静态前缀之后。这个“工具原子块”映射是为 Hermes 做的兼容适配，不能宣称与所有酒馆前端的消息计数逐字节相同。

### 4.3 出站角色与供应商兼容

先建 `LogicalSlot`，再由布局适配器投影到合法消息。首版以当前 DeepSeek 路由为生产支持对象，不借此增加对所有供应商的完整兼容承诺。

- 稳定身份与权限只在原 system 层声明。
- 近端运行上下文默认使用显式标签的 `user` 角色运行块，例如 `<mimi_runtime_context>`，标记其为程序提供的辅助上下文，不是润新增的话，也不是事实来源。
- 原始用户消息、工具 JSON 与会话数据库不改；辅助块仅存在于本次请求副本。连续 user 消息被 Hermes 合并时，边界标签仍保留。
- D0 运行块只放在完整工具调用/结果组之后；任何尚未满足的 tool-call 配对都保持原位置。
- 采用 `system` 深度块作为可选布局需要用同一组夹具验证供应商不会把它们统一搬回最前端。验证不支持就保持 `user` 运行块，不靠猜测宣称插入位置生效。
- 普通 `first_mes`、示例和临时运行块都不得被写入真实用户聊天记录。

这选择了酒馆本身支持的一类消息角色。[S04] 同时把高权限规则保留在宿主层，避免人物卡成为业务权限的来源。

### 4.4 每次请求的确切执行顺序

1. 接收 Hermes 已构造的请求列表及只读的 `conversation_messages`、`incoming_message`。
2. 对请求消息作结构副本，保留多模态内容块和 tool-call ID；不对原列表做就地改写。
3. 确定 profile 与当前用户轮次。第一次看到本轮原始 `incoming_message` 对象时创建轮次工作区；同一工具循环及重试复用工作区。
4. 读取启动时已加载的卡版本、overlay 和上一轮派生状态。生产请求内不抓 GitHub、不搜索网络找人设。
5. 先用常驻规则、窗口范围、关键词和显式条件挑出候选世界书。
6. 必要时调用一次选择性 planner；得到结构化决策摘要后只能从候选/允许切面中选用，不得生成新的角色事实。
7. 对已有工具结果生成结构化的本轮引用。结果里没有的事实维持未知；插件不额外替模型查询所有服务。
8. 分配预算，优先保留当前用户原消息、工具调用与结果，再保留核心/模式，最后选择示例和可选世界书。
9. 按合法插入边界与稳定顺序装配运行块。
10. 返回新请求列表；Hermes 原本的清洗、缓存标记与 API 发送继续执行。
11. 最终回复成功完成后，由 `on_turn_complete()` 更新侧状态。中断、失败不把计划状态写成已完成。

源代码已经显示 `select_context()` 位于每次请求装配中，且在请求清洗与缓存标记前执行。[H01][H02] 因而不需要 fork Hermes 来增加这个入口。

### 4.5 初始预算与削减次序

以下数字是施工初始配置，不是论文结论；不修改原模型上下文长度和原压缩门槛。

```yaml
schema_version: 1
character_id: mimi
timezone: Asia/Shanghai
core_anchor_depth: 3
facet_depth: 1
wire_layout: user_runtime_blocks
budget:
  max_dynamic_tokens: 2200
  core_anchor_tokens: 240
  profile_and_facet_tokens: 420
  examples_tokens: 700
  state_tokens: 360
  optional_lore_tokens: 480
lorebook:
  scan_depth: 6
  recursive_scanning: false
  max_recursion_passes: 2
  max_examples: 2
planner:
  enabled: false
  mode: critical_only
  max_calls_per_user_turn: 1
  max_output_tokens: 320
  temperature: 0.2
  timeout_seconds: 12
```

2200 是新增动态部分的上限，不是总 prompt 上限。使用 Hermes 已有 token 估计方式，实际供应商 usage 留作成本对照。`budget_tokens` 参数表示上下文容量时，不能直接当剩余容量；计算时还要扣除原消息、工具 schema 和已有输出预留。

超限顺序：删低优先级可选世界书 → 减少示例数量 → 删除可推导的旧状态描述。每个条目整体保留或整体丢弃，不裁断其中的前提/否定句。核心与工具事实实在放不下时，返回原请求，让原压缩路径处理；不能为了“人设完整”截掉业务证据。

初版不做动态温度自动调度，不通过扩大输出长度伪装风格改善。

## 5. 世界书与条件机制

### 5.1 首版支持集合

支持以下标准与公开机制：

| 能力 | 施工规则 |
|---|---|
| `enabled` / `constant` | 关闭条目永不选；常驻条目仍受 profile 与预算约束 |
| `keys` | 在最近 scan_depth 条自然语言消息中做字面子串匹配；默认忽略大小写，不把整段历史工具 JSON 当触发语料 |
| `secondary_keys` / selective | 标准 selective 按“主关键词 + 至少一个次关键词”；扩展可声明 AND ALL / NOT ANY / NOT ALL |
| priority / insertion_order | 预算取舍按 priority；已选条目位置内按 insertion_order，小值在前，大值靠后；同值按 ID |
| before_char / after_char / depth | 基础字段与 `extensions.assisthub.slot/depth` 分开；不把自定义深度写进标准 position 枚举 |
| sticky / cooldown / delay | 按成功完成的用户轮次计时；不随工具调用数或 API 重试次数改变 |
| recursion | 机制实现但默认关；打开后最多两轮，已激活 ID 不重复加入 |
| probability | 秘秘生产条目固定 100%；导入其他概率保留并报告，不在首版引入随机失踪的人格规则 |
| unknown extensions | 原样保留供导出；不主动执行未知脚本 |

正则与脚本兼容：CCv3 有 `use_regex`，首版文本子集对 `true` 条目显示明确“不支持执行”的诊断，不擅自拿 Python `re` 冒充 JavaScript regex 完整语义。秘秘当前文本不依赖正则，迁移不受影响。以后某张卡确实依赖该机制，再集中加一个被需求驱动的适配，不预先造脚本虚拟机。

### 5.2 本地时序语义

为避免“同一词每次出现就无限续 sticky”，采用下列明确规则；这是本地实现契约：

- `delay=2`：本会话成功完成两轮后才允许触发。
- `sticky=2`：在轮 t 触发后，保持到 t+1；期间不因同一匹配自动延长。
- `cooldown=2`：sticky 结束后，再隔两轮才可重新触发。
- 重试/多工具循环使用本轮同一组时序值。
- 用户中断本轮时，不提交新的 sticky/cooldown 进度；下一轮重新计算。
- `constant` 条目忽略 sticky/cooldown，避免常驻核心被暂时冷却。

时间参数优先参考社区导入值，缺省全为 0。没有实际需求就不为每个条目手调时序。

### 5.3 显式条件扩展

示例前提不能只靠一句“以下仅示范”解决。条目可包含：

```json
{
  "assisthub": {
    "facet_id": "work_late",
    "profiles": ["default"],
    "slot": "examples",
    "conditions": {
      "all": [
        {"field": "local_period", "op": "in", "value": ["evening", "night"]},
        {"field": "user_intent", "op": "eq", "value": "continue_work"},
        {"field": "calendar_read_status", "op": "eq", "value": "success"}
      ]
    },
    "evidence_policy": "tool_or_explicit_user",
    "source_id": "soul-v2-ex04"
  }
}
```

`local_period` 来自宿主时区时间，首版沿用现有日程展示的 UTC+8 配置 `Asia/Shanghai`，不改原日历时区；`user_intent` 若由 planner 判断，只标为推断；`calendar_read_status` 只能来自真实工具回包或离线夹具。没有字段的条件为不满足，不把缺失当否定结论。`all/any` 只支持字段比较，禁止执行表达式字符串。

此前已确定的夜间长示例还含个人历史和工时前提。迁移时必须按原有前提记录完整条件；尚无数据接口证实的条件使该示例暂不激活，但不删除它。制卡主脑可以之后提出怎样拆分，架构施工者不顺便改写台词。

## 6. 状态与记忆：保持现有事实主线

### 6.1 三类状态不能混在一起

**人物设计状态**：相对稳定、经润确认的人格与表达切面，在 Git 管理的卡片中。

**会话表达状态**：当前模式、条目激活周期、本轮语境判断、纠错是否已回应等，存在 profile 私有侧文件中。可以重建，不作为完成任务的证据。

**真实业务状态**：任务、日程、回签、邮件发送、审批、服务器健康，仍在 Core 或既有外部服务。人格状态里最多留引用 ID、读取时间和是否仍未知，不能产生第二份权威状态表。

### 6.2 不迁移掉现有记忆

保留 Hermes 的 `memory`、用户资料与 `session_search`，保留当前字符预算。不会复制全部聊天进角色卡，也不会把润的健康、关系、行程等真实记录提交进 Git。

三个窗口共享同一人格定义，不等于本轮要把三个 profile 的私有会话与记忆合并。共享工作事实继续经当前 Core/get_context。转链接窗口仍不获得 memory/session_search 工具；其配置中的 memory 设置与实际可调用工具分别保留。

### 6.3 侧状态存储

每个 profile 使用自己的：

```text
$HERMES_HOME/persona_state/<session_id>.json
```

session_id 由宿主提供，文件名采用本地编码后的安全名称，不直接拼用户文本。单会话只有本插件一个写入者；`on_turn_complete` 使用一次临时文件替换即可。不添加锁服务、事件溯源库或另一套业务 SQLite。

结构示例：

```json
{
  "schema_version": 1,
  "character_id": "mimi",
  "profile_id": "maint",
  "persona_revision": "mimi-runtime-v1",
  "completed_user_turns": 4,
  "activation_state": {},
  "scene": {
    "mode": "maintenance",
    "speech_act": "unknown",
    "source": "profile"
  },
  "dynamic_state": {
    "current_mood": null,
    "energy_level": null,
    "relationship_map": {}
  },
  "last_committed_turn_id": null
}
```

`null` 表示未设置，不是“情绪稳定”或“能量 50”。没有依据就不制造生理疲劳，也不按对话次数增加亲密度。现有温柔、玩笑与关系边界来自已确认卡片；工程不改变它们。

每个实例使用独立会话状态。`clone_for_agent()` 创建新实例；不得把可变状态、锁、开放文件句柄在 default/maint/link-intake 之间共享。重启只加载对应侧文件；文件缺失就用初始值，真实业务状态不会丢失。

### 6.4 PersonaForge 选择性 workspace

这里区分两种能力：三层表示本轮即具备；额外 planner 调用是可开关的实验功能，首次上线默认关闭，以便先测架构迁移。

启用时只在以下情况调用一次：人物切面冲突、用户明确指出人格偏离、需要在已知切面间做语境选择。普通工具查询、问候和每次工具重试不启动。禁止使用“走”“好”等泛词作为通用重大事件触发。

planner 输入只有：最新用户消息、少量最近对话、允许的 facet ID、已确定的上下文信息。输出：

```json
{
  "selected_facet_ids": ["maintenance"],
  "speech_act": "task_request",
  "interaction_goal": "continue_current_task",
  "unknown_fields": [],
  "state_patch": {}
}
```

这是受限的决策摘要，不要求提取模型隐藏思维链，也不把长篇内心独白传给用户或裁判。输出不能包含直接工具命令、审批码、业务状态写入和新的人设规则。

当前 Hermes 对应源码已有 `agent.oneshot.run_oneshot()`，可复用其无会话调用接口及路由；`main_runtime` 可绑定当前模型，`task` 用 `persona_planner`，不能复用 `compression` 名称混淆成本。[H05] 该接口内部可能走现有辅助调用重试/回退，因此“max_calls_per_user_turn=1”约束的是插件发起一次逻辑调用，不保证只有一次网络尝试。生产首发保持关闭；开启前用实际费用记录确认路由、重试和预算，不能声称超时必然是整个调用墙钟上限。

若返回非合法 JSON、引用未授权 facet 或超时，本轮直接用确定性已选内容继续，不再由第二个模型修复 JSON。只在现有日志中记录一次简短原因。这个可选模块失败不影响秘书正常办事。

## 7. Hermes 插件接口与生命周期

### 7.1 已核实入口

运行镜像记录 Hermes v0.21.4、upstream `2e1afdf0`。[R05] 对应源码支持用户安装的 ContextEngine：

```text
$HERMES_HOME/plugins/mimi_tavern/__init__.py
```

配置：

```yaml
context:
  engine: mimi_tavern
```

用户引擎不要求额外的 `plugins.enabled` 条目。这个路径是用户插件路径，不是源码仓库的 `plugins/context_engine/<name>/` 路径。[H03]

`__init__.py` 显式导出继承 `ContextEngine` 的 `MimiContextEngine`；实现上继承原 `ContextCompressor`，只覆盖选择上下文、会话生命周期与完成事件。不要重新实现压缩算法，不要无意丢掉原 `compression` 参数。

### 7.1.1 线上具体位置与多 profile 解析

| profile | HERMES_HOME | 插件 | bundle 与参数 | 安装摘要 |
|---|---|---|---|---|
| default | `/home/hermes/.hermes` | `plugins/mimi_tavern/` | `persona/bundle.json`、`persona/runtime.yaml` | `persona_manifest.json` |
| maint | `/home/hermes/.hermes/profiles/maint` | `plugins/mimi_tavern/` | `persona/bundle.json`、`persona/runtime.yaml` | `persona_manifest.json` |
| link-intake | `/home/hermes/.hermes/profiles/link-intake` | `plugins/mimi_tavern/` | `persona/bundle.json`、`persona/runtime.yaml` | `persona_manifest.json` |

后三列是各自 home 下的相对路径。生产发布统一使用共享发行目录加 profile 插件软链接；每个 profile 的 bundle/state 分开。共享目录建议 `/opt/assisthub-persona/releases/<release_id>/mimi_tavern/`，属于代码发行目录，不是新增服务。

多路网关内**不得把进程级 `os.environ["HERMES_HOME"]` 来回改写**。优先使用宿主 `on_session_start` 传入的 hermes_home，缺省再使用 Hermes 自身的 profile-aware home 解析。home 无法确定时，本次扩展返回 None，并记录一次原因，不能悄悄读取 default 的记忆/卡片来顶替。`card.py`、`compiler.py` 不读取全局环境来选择用户。

原压缩器的初始化不能只保留名称。工程测试要比较各 profile 已生效的 `compression.threshold`、`compression.target_ratio`、head/tail保护、模型上下文长度、usage更新和compression计数；本插件不重置未知但现存的设置。对于构造器和 `update_model` 的细节，使用当前 checkout 的原函数签名接入，不按照最新文档猜参数。

### 7.2 对外接口契约

下列为拟实现接口的类型说明，不是本轮已经写好的代码：

```python
Message = dict[str, object]

load_card(path: Path) -> CharacterBundle
load_profile(bundle: CharacterBundle, profile_id: str) -> ProfileOverlay
select_entries(bundle: CharacterBundle, frame: TurnFrame,
               state: SessionPersonaState) -> Selection
compile_request(request_messages: list[Message],
                frame: TurnFrame, selection: Selection,
                limits: TokenLimits) -> CompiledRequest
reduce_completed_turn(state: SessionPersonaState,
                      observation: TurnObservation) -> SessionPersonaState
build_profile(bundle: CharacterBundle,
              profile_id: str) -> BuildArtifact
```

类型的责任：

- `CharacterBundle`：规范化后的 CCv3 原数据、索引、来源和不可变配置。
- `ProfileOverlay`：profile ID、mode、激活条目和既有权限引用。
- `TurnFrame`：session/profile、本轮原消息、最近自然语言历史、当前工具证据引用、时间、候选语境推断。
- `SessionPersonaState`：第 6.3 节的可序列化数据。
- `Selection`：已选条目及激活原因、有效前提、占用预算。
- `TokenLimits`：原请求估算、新增动态预算、宿主上下文容量及输出预留。
- `CompiledRequest`：新消息列表、仅供本地调试的 slot/entry/token 统计，不包含业务事实的新副本。
- `TurnObservation`：是否成功/中断/失败、完成轮 ID、实际选择和工具回执引用。
- `BuildArtifact`：profile 的 SOUL、运行 bundle 和仅含版本/来源的 manifest。

`MimiContextEngine` 覆盖：

```text
select_context(request_messages, *, conversation_messages,
               incoming_message, budget_tokens)
    -> 本次模型请求副本；无扩展可用时返回 None

on_session_start(session_id, **kwargs)
    -> 加载该 profile 的卡配置和该会话侧状态

on_turn_complete(messages, usage=None, **kwargs)
    -> 成功时提交一次侧状态；不修改 messages

on_session_reset()
    -> 调用父类重置；清空本轮缓存；下个新会话使用初始派生状态

clone_for_agent()
    -> 返回独立实例并复制不可变配置；不复制运行中的会话句柄
```

原始方法签名和 request-only 约束来自当前 upstream。[H01] 初始化时逐项传递原模型与压缩配置，验证 .5/.2/head3/tail20 等来自现有配置；绝不靠插件默认值“差不多”代替。

### 7.3 每轮状态只推进一次

`select_context` 会在同一用户轮内调用多次。利用宿主传入的本轮 `incoming_message` 对象作为内存中识别依据，保持强引用，直到完成或新的输入出现；不以消息文本相同作为“同一轮”的判断，也不新增全文 hash 机制。[H02]

若宿主提供稳定 turn_id，优先使用；否则派生轮号仅在成功完成后递增。启动时不复写原 transcript。完成钩子在异常退出时可能不执行，因此侧状态只承载可重建信息，不能用它判定外部动作是否成功。[H01]

### 7.4 压缩、缓存与长对话

- 保留原压缩策略与记忆预算；不为 persona 再跑一次摘要模型。
- 动态运行块不进入原始会话，不会被下一轮当成真实用户叙述或继续累积。
- 当前卡与切面在压缩后从 source/bundle 重建；核心不会依赖恰好留在旧历史里的某次注入。
- 静态前缀尽量不变，动态块按稳定顺序排列。深度插入会影响部分缓存复用，成本收益必须实测，不能承诺完全零开销。
- 不新增“输出后润色模型”。实际回复直接由现有 actor 生成，避免事实在第二次改写中漂移。
- 调试请求视图只在本地评测时开启；生产只保留轻量版本/命中信息，不永久存储逐 token 推理与整份私人 prompt。

## 8. 制卡主脑的工作位置

主脑在用户主动开启的开发会话中运行，初始使用用户指定的 Opus 5.5。该名称记录为选型偏好，不是未经核验的 API ID。线上秘秘继续使用当前真实配置；迁移阶段不同时更换 actor。

主脑需要读到：这份方案、唯一卡源、profile 差异、迁移来源、经授权的失败案例、最新对照报告、公开方法来源。A.U.T.O. 风格的设计说明不能与秘秘的运行人设混入同一个 SOUL。

附录 A 提供完整技能正文，建议后续放置：

```text
.claude/skills/persona-coach/SKILL.md
```

同时在现有 `AGENTS.md` 或开发入口增加一句引用，让其他工程模型也能找到。不为各模型复制五份近似规范。

自动化边界：主脑可以生成候选、构造变式、找冲突、提出局部 patch、安排离线对照。它不能独自把自己的审美写成润的偏好，也不能自己改生产工具权限。遇到没有明确品味依据的点，汇总成一次少量选择，避免重新做十几轮人物访谈。

---

# 第二篇：严格对照当前运行内容迁移

## 9. 只读基线与证据范围

仓库：`mor765504-gif/assisthub`。本次固定 main 为：

```text
c2895b1304fe092f01bdf8238fac3c9d1e47285d
```

该提交合并了 PR #68，内容包括秘秘 persona v2 与运行镜像展示 SOUL 文本。[R01]

运行镜像 `state/vps/STATUS.md` 自报配置与指标更新时间为 **2026-09-25 09:47 +0800**。[R02] 这是仓库中的运行快照，不是本轮 SSH 实时读取。当前镜像报告签到提取器 degraded、watcher failed，本次只记录为迁移前已有故障，不把它们扩展成人设工程的修复任务，也不要求“全站变绿”才能验收人设。

部署记录说明 v2 于 00:15 部署；人物共用层、窗口层、源代码路径和服务职责已读取。[R03] 当前 `state` 配置比部分说明文档更完整，以下以实际配置为准。

## 10. 当前组件保留表

| 对象 | 当前运行/仓库证据 | 迁移处理 |
|---|---|---|
| 主秘书 default | 共用 SOUL；DeepSeek Flash；Lark | 进入新角色运行时，保留工具、模型、会话与业务链 |
| 维修 maint | 共用 SOUL + `sre/persona/ROLE.md` | 同一张卡的 maintenance overlay |
| 转链接 link-intake | 共用 SOUL + 独立 ROLE | 同一张卡的 link_intake overlay |
| AI日报 ai-daily | 独立 SOUL，明确“不是秘书” | 完全不迁移人格，不改变定时推送或新闻问答 |
| Lark 卡片与早报 | 独立 adapter/定时器 | 原地保留，不另造角色状态 UI |
| Core | 业务状态、查询、审批、回执 | 数据库和 API 均不迁移 |
| SRE/网络 | ops 工具、已有审批与技能 | 接口和权限不变，不改 VPN、端口、密钥或防火墙 |
| Share Intake | 下载、提案、确认、Core 写入 | 原有协议和限制不变 |
| Hermes 记忆/压缩 | 当前 profile 配置 | 保留原预算、检索与压缩，只外接编排 |
| state/vps | 服务器生成的只读镜像 | 增加少量已部署 persona 版本信息；不手工写分支 |

独立 AI日报的 SOUL 已核实，不能因为它也在 Hermes 里，就机械套入秘秘共用人物。[R10]

### 10.1 实际工具范围

| profile | 当前 Lark 可见工具集 | 关键处理 |
|---|---|---|
| default | todo、memory、clarify、session_search、web、mcp-assisthub-core、mcp-share-intake、mcp-github | 原样保留；旧文档少写 GitHub 不能据此删掉 |
| maint | memory、clarify、session_search、web、mcp-sre-agent、mcp-assisthub-core、mcp-github | 实际已挂 Core；不能声称技术上完全隔离业务工具；继续保留现有 ROLE 的工作范围限制 |
| link-intake | mcp-share-intake、mcp-assisthub-core、clarify | Core `tools.include` 仅 get_context，严格保留；不新增 memory/web |
| ai-daily | 以其独立 profile 当前配置为准，已有文档记录 mcp-ai-daily/clarify | 本次不写配置，不必扩大验证范围 |

来源：default、maint、link-intake 的运行镜像配置。[R06][R07][R08]

### 10.2 原配置中必须原样保留的部分

- 模型 `deepseek-flash`，provider `deepseek`，不猜测别名背后的新版本。
- memory/user profile 开关与 2200/1375 字符预算。
- compression threshold .5、target_ratio .2、protect_first_n 3、protect_last_n 20，以及其他已有参数。被镜像打码的绝对 token 参数从现有本机配置保留，不能填猜测值。
- Core/share-intake/SRE MCP command、socket、env 和 include 过滤。
- Lark 国际版、私聊身份、profile 路由和原发送路径。
- feishu show_reasoning=false；不因加入内部 workspace 开启推理展示。
- interim_assistant_messages=true，允许原有工具前后消息节奏。
- 当前 `tool_progress: all` 首发不变。隐藏工具进度属于界面调优，不与架构迁移同时做，除非润另行明确要求。
- `agent.system_prompt` 中现有搜索和私有资料来源规则保留。
- 现有 cron 列表保留，包括 maint 中重复项；本次不顺手做不相关清理。

时间感：当前 `gateway.message_timestamps.enabled=false`。目标运行块可直接携带宿主时间，因此首发不需要改全局开关；若之后启用原生消息时间戳，只作为单独小改动测试。动态时间不能被编码成“深夜一定催睡”的规则。

## 11. 逐项内容迁移表

迁移采用“逐段归类、保留原文、记录来源”的办法。`provenance.json` 是一次性迁移对账表，不是长期新增审计系统。

| 现有源 | 拆分后的目标 | 保留/改变 |
|---|---|---|
| SOUL 开头名称/账号说明 | CCv3 name、nickname、description | 原意保留 |
| SOUL “你们的关系” | shared relationship/core facet | 不收窄为禁止情感，不扩大为现实恋爱 |
| SOUL 稳定气质 | personality/core facets | 原意保留，不填心理量表数字 |
| SOUL 关于时间、称呼的条件 | context facet + 条件字段 | 原文可读，条件显式化 |
| SOUL “你怎么说话” | style facets | 迁移不擅自删除；疑似机械规则标给后续精调 |
| SOUL 四条底线 | 生成 SOUL 的宿主固定部分 | 每个 profile 具备，不能被世界书触发关掉 |
| SOUL 8 个示例 | mes_example + example_index + 条件 | 不改成助手这轮新写的台词；不宣称示例是真实经历 |
| maint ROLE 工科女气质/被逗的反应 | maintenance facet | 不重复共用人物 |
| maint 范围、固定主机背景 | profile background + 已有技能引用 | 当前值保留，实时健康仍通过工具 |
| maint 排查顺序、权限、审批 | 原技能/宿主 contract；关键限制进入生成 SOUL | 不交给情绪状态控制，保留 ops_request_action/ops_confirm_action |
| maint 示例 | maintenance example entries | 保留其前提；不把“监控中”写成可用能力事实 |
| link ROLE 转换/确认流程 | link profile workflow contract + 原 skills | cards_delivered 等工具字段仍是成功依据 |
| link ROLE 示例 | link example entries | 条件照旧，不扩大支持的网站范围 |
| 真实用户偏好/共同经历 | 原 Hermes memory + session_search | 不转到制卡档案，不写进 Git |
| tasks、日程、等待项、发送记录 | 原 Core/外部服务 | 不迁移，不清空，不新建平行表 |
| 原 PERSONA_EVAL/EVAL | 保留基础测试，补多轮案例引用 | 不把旧 v1 通过记录改写为新架构通过 |

来源：已读取的 SOUL、两个 ROLE、既有 Lean Core 职责和部署脚本。[R04][R09][R11][R12]

### 11.1 生成文件与回滚文件

- 卡片与 overlay 成为唯一人设编辑源。
- `deploy/hermes/SOUL.md` 保留路径，但转为 build.py 生成的共用兼容前缀，顶部标注 GENERATED 与卡版本。
- 两个 ROLE 保留可读路径，生成各自的窗口 contract/说明，或保留为工作流程源并从 profile 引用。为避免双重编辑，本方案采用后者：**ROLE 中业务流程继续手工维护，纯人物段落迁入卡，原位置留下引用说明。**
- 编译器读取卡 + 现有业务 contract，分别输出 default/maint/link-intake 的实际 SOUL。
- 原始 v2 文件完整保留在一次发布备份中，Git 历史本身保留迁移前版本，不另开三套长期快照目录。
- `.build/persona/` 只存临时产物，不提交私人会话或运行时状态。

为了沿用现有 drift 对照，兼容 SOUL 的字节组合保持明确：default 产物等于仓库生成的 `deploy/hermes/SOUL.md`；maint 产物等于该文件与整理后的 `sre/persona/ROLE.md` 按现有顺序拼接；link-intake 同理。人物切面的更多差异放入各自 bundle，而不在拼接之外再偷偷追加静态段落。这样旧有“共用 SOUL + ROLE”的对照仍有意义，不需要为本次工程重写整个 drift 系统。

**第一阶段禁止语义顺手修正**：例如“查错时一定说某句”“先接问句”等是否应修改，是后续精调议题。本轮将其原样迁为可定位条目；评测可以显示问题，施工者不把自己的偏好夹带进迁移。

### 11.2 现有部署脚本的具体修改

`deploy/hermes/link-intake/deploy.sh` 当前直接 `cat SOUL + ROLE`，然后安装。改成调用新 build/deploy 入口，只保留原 profile 路径兼容。[R11]

`sre/persona/deploy_maint.sh` 当前既拼人设、复制 SRE skills，也修改 MCP/toolsets/cron。**本次人格部署不得重复执行它的配置改写段**，否则可能重复追加 cron 工具或影响其他配置。改成分离两个入口：

- 现有完整初始化方式保留给新安装。
- `--persona-only` 路径只调用新编译安装，不改 tools、cron 或 MCP。
- SRE skills 原文件和安装行为继续可用；只有明确迁移了某段流程才同步受影响文件。

这是依据脚本现有代码作出的迁移细则，不是假设部署只涉及 SOUL。[R12]

## 12. 待改文件与职责清单

| 文件 | 操作 | 具体变化 |
|---|---|---|
| `deploy/hermes/persona/card.json` | 新增 | CCv3 唯一人物源、嵌入世界书、示例索引、三层表示扩展 |
| `deploy/hermes/persona/profiles.json` | 新增 | 三窗口差异与 contract 引用 |
| `deploy/hermes/persona/runtime.yaml` | 新增 | 槽位、预算、planner 开关和时序设置 |
| `deploy/hermes/persona/provenance.json` | 新增 | 旧段落/示例到新字段的一次迁移映射 |
| `deploy/hermes/persona/build.py` | 新增 | 导入、编译、manifest、对照输出 |
| `deploy/hermes/persona/deploy_persona.sh` | 新增 | 安装/单次备份/回滚，不包含网络配置改动 |
| `deploy/hermes/plugins/mimi_tavern/*` | 新增 | 第 3 节列出的七个模块 |
| `deploy/hermes/persona/tests/*` | 新增 | 确定性小测试与工具夹具 |
| `deploy/hermes/persona/evals/*` | 新增 | 场景集、生成、评分、公开指标适配 |
| `deploy/hermes/SOUL.md` | 修改 | 小型生成前缀，取消作为完整人物唯一编辑源 |
| `sre/persona/ROLE.md` | 修改 | 人物差异转为引用，现有业务流程/权限保留 |
| `deploy/hermes/link-intake/ROLE.md` | 修改 | 人物差异转为引用，原业务 contract 保留 |
| 两个旧 deploy 脚本 | 修改 | 人格单独安装转交统一入口，不复跑 unrelated 配置写入 |
| `sre/state/collect.py` | 小改 | 读取 profile 的非敏感 persona manifest，复用现有采集/发布 |
| `docs/areas/secretary.md` | 修改 | 记录新编辑入口、部署入口、三个 profile、已测/未测 |
| `docs/architecture/LEAN_CORE.md` | 小改 | 人物上下文说明指向新结构，Core 权责不动 |
| `.claude/skills/persona-coach/SKILL.md` | 新增 | 附录 A 全文 |
| `AGENTS.md` / 当前总控入口 | 一处引用 | 指明制卡任务先读 coach skill；不重复整份说明 |
| 原评测文档 | 补链接 | 保留历史结果，引用新 eval 报告 |
| `ai-daily`、Core 数据库、VPN 配置 | 不改 | 明确范围外 |

第三方源码只引用实际复用文件，保留 LICENSE/NOTICE。PersonaForge 的整个 BookWorld、地图/角色数据库、SFT训练链不进入线上依赖。MDRP 的 rubric 与数据干预逻辑可在离线评测中使用，不把所有实验环境加入 Hermes venv。

---

# 第三篇：施工步骤

## 13. 工作包与提交节奏

全程一个实现者。沿用仓库 `area/secretary` 工作区；确需修改 SRE 的三处已列文件，由同一实现者在这一组变更中完成，不并发指派第二人改同一内容。正式开工时基于当时 main 做一次差异确认；如果 main 比本方案基线更新，只核对本文列出的文件，不全仓重审。

建议三个逻辑提交：

1. `feat(persona): add card compiler and native context engine`
2. `refactor(persona): migrate existing profiles without changing capabilities`
3. `test(persona): add paired evaluation and coach workflow`

一轮集中 diff/边界评审后，通过原仓库流程合并。GitHub 合并与 VPS 发布是两件动作，后者保留用户批准。

## 14. W1：建立卡片容器和独立编译器

**文件**：card.py、lorebook.py、compiler.py、card.json、profiles.json、runtime.yaml、build.py。

**步骤**：

1. 先使用自造的最小人物夹具实现读取 CCv3、CCv2 转换，不马上碰秘秘当前文件。
2. 实现已知字段规范化、未知字段往返保留、标准字段与扩展字段隔离。
3. 实现模式选择、条件与时序。所有输入为纯对象，无模型或网络调用。
4. 实现第 4 节的 LogicalSlot 与预算，输出可读的本地装配报告。
5. 实现工具原子块，保留多工具 ID 和多模态列表；测试插槽落点而非文字是否“像人”。
6. build.py 支持三个固定子命令：`build`、`inspect`、`check-migration`，输出目标始终由参数给定。
7. 首次测试通过后，不因为后续写文档反复跑这一组。

**命令接口，需由施工者实现后运行**：

```bash
python3 deploy/hermes/persona/build.py build \
  --source deploy/hermes/persona \
  --profiles default maint link-intake \
  --output .build/persona

python3 deploy/hermes/persona/build.py inspect \
  --bundle .build/persona/default/bundle.json \
  --fixture deploy/hermes/persona/tests/fixtures/tool_round.json

python3 -m unittest discover \
  -s deploy/hermes/persona/tests -p 'test_*.py'
```

**产物**：离线可编译的卡容器；不存在生产配置改动。到这里才进入当前秘秘内容迁移，满足“先建目标架构”的顺序。

## 15. W2：接入现有 Hermes ContextEngine

**文件**：__init__.py、engine.py、state.py、planner.py。

**步骤**：

1. 以记录的 upstream `2e1afdf0` 为兼容基线，在开发环境使用现有 Hermes checkout/venv；不为写人格插件先升级 Hermes。
2. 继承原 ContextCompressor，确认现有构造参数如何加载，把相同配置传递进去；保持其 update_model、usage、压缩和 pruning 实现。
3. 按原插件加载器要求导出类。用临时 HERMES_HOME 指向测试插件，不改生产 home。
4. 在 `select_context` 调用纯编译器；用 `on_session_start` 和 `on_turn_complete` 维护派生状态。
5. 实现 per-user-turn 缓存，使三个工具循环只编排三次、planner 至多发起一次、时序只推进一次。
6. 实现 planner adapter，默认关闭；使用假返回值测试 JSON 契约、错误时回退和“不得返回业务写入”。
7. 通过宿主原始请求装配函数测试一次：检查 sanitizer 之后运行块仍在、tool-call 配对仍完整、原持久记录未变。
8. 用相同输入执行原 compressor 与新 engine 的压缩配置对照。不是要求摘要文本逐字相同，而是配置、保护范围和调用职责相同。

**需要看的一次源码边界**：H01 ContextEngine、H02 请求装配、H03 插件加载、H05 oneshot。施工时不再靠最新网站的接口描述覆盖当前 pin。

**完成标准**：插件可被当前 Hermes 加载；工具往返不破坏；同一请求重试不积累注入；planner 关闭时新增辅助模型调用数为 0。此时仍不部署、不改秘秘风格。

## 16. W3：原义迁移现有人物内容

**步骤**：

1. 读取本方案基线的 SOUL 与两个 ROLE，并对照即将施工时的实际文件差异。
2. 按第 11 节生成来源映射。每个原段落/示例标注 `preserved`、`split` 或 `moved_to_contract`；不使用模糊的“已优化”。
3. 共用关系和气质只存一份，窗口差异各自存一份。
4. 将示例的前提变成可检查条件；无法证实的个人记忆条件保持不满足，不为通过测试注入虚假记忆。
5. 业务流程和权限从人物表现材料中分离，但继续放入原工具/技能与生成 SOUL 的固定 contract。
6. 构建三份 bundle 与兼容 SOUL；检查重复段落是否同时出现在静态与动态两层。
7. 单次运行 `check-migration`：原段落均有目标、8个共用示例和窗口示例均可定位、三窗口权限声明完整。
8. 给主脑留“可能需要精调”的非阻塞清单，不在迁移提交中处理。

**命令接口**：

```bash
python3 deploy/hermes/persona/build.py check-migration \
  --source-ref c2895b1304fe092f01bdf8238fac3c9d1e47285d \
  --mapping deploy/hermes/persona/provenance.json \
  --source deploy/hermes/persona \
  --output .build/persona/migration-review.md
```

这里的工具要比较来源与目标内容和条目 ID，不遍历全仓 hash。人工只需要审查一次实际改变含义的条目。没有含义变化时，来源对照即可结束。

## 17. W4：离线运行与有边界的模型回放

**两层测试分开**：

- 第一层为运行架构，不要求“比旧版更像人”。
- 第二层为角色与记忆表现，不以文件成功写入或插件成功加载代替。

搭建同一个回放入口，所有工具由固定 fixture provider 提供。测试进程没有生产邮件发送、日历写入或服务重启入口。不要通过拥有 terminal/cron 的默认 CLI 工具集运行带真实写入意图的评测。

模型回复与测试裁判分开：测试 case 中 `input` 可给 actor，`oracle` 只给评分端。切面标签不作为自然对话场景的免费答案直接塞给 actor；否则测不出实际选择能力。

四种运行臂：

| arm | 内容 | 用途 |
|---|---|---|
| B0 | 现有 SOUL v2 + 现有宿主配置 | 旧基线 |
| B1 | 新容器，但静态编排、无额外 planner | 分离“拆文件”与动态架构效果 |
| B2 | 新动态世界书/深度/状态，planner off | 首次生产候选 |
| B3 | B2 + critical planner | 选择性增益实验，不是首发依赖 |

先比较 B0/B2；出现需要定位的退化，再跑 B1 或 B3。避免默认把所有案例乘以四个版本和多个模型。

固定模型/provider/温度/工具回包/当前时间/人物内容版本。架构差异是本轮主要自变量。不能同时把 B2 换成更强模型，再把差异归功于酒馆架构。

## 18. W5：少量生产切换与一次回滚验证

**上线前只有一次现场核对**：现有 Hermes 版本、三 profile 实际配置、目标 SOUL。若与基线一致即继续；只核对差异，不要求重做全部研究。

部署脚本应有以下参数：

```text
--artifact <build目录>
--profiles default maint link-intake
--backup-dir <本次唯一备份目录>
--activate
--rollback <该备份目录>
```

部署流程：

1. 对三个目标 profile 的 `SOUL.md`、`config.yaml` 和已存在同名插件作一次备份。
2. 将同一插件发行目录安装到用户可读取的共享只读位置；在各自 `$HERMES_HOME/plugins/mimi_tavern` 建立指向同一发行版本的链接。不混用独立可编辑副本，以免三个窗口悄悄漂移。
3. 安装各 profile 的 bundle 与 manifest，文件所有者维持 hermes，沿用既有私有目录权限。
4. 写入生成 SOUL。只给三个目标 profile 增加 `context.engine: mimi_tavern`；其他配置键逐项保留。
5. 根据现有多路网关方式做一次受控重载/重启；不分别重启三个虚构的独立网关。发布工具使用当时已确认的实际服务名，不硬编码历史服务名猜测。
6. 在三个窗口建立新会话，使新静态 SOUL 生效。保留旧会话记录，不能通过清空 state.db 解决加载问题。
7. default 做一次只读查询，maint 做一次只读状态检查，link-intake 做一次不产生 Core 写入的预览/夹具交互。确认结果和显示即可，不测试真实发送和真实服务重启。
8. 确认 AI日报和已有卡片没有配置变化。对其不做整套模型回归。
9. 在测试 profile/临时 home 演示一次回滚路径可恢复原配置与 SOUL；生产没有问题就不反复切回再切来。

**回滚**：恢复本次备份的 SOUL/config/插件指向，停用新 context.engine，按需要一次重载。已写入的 Core 任务、外部邮件、日历等不属于人格回滚对象，本次本来就不应改它们。派生 persona_state 可保留隔离以便检查，不让它驱动原版。

**插件运行故障**：保留小型静态 SOUL，使一次编排失败可退回原宿主消息；现有日志提示一次。本轮不构建多副本容灾、自动修复机器人或每分钟人格健康探针。

## 19. W6：运行镜像和主脑交接

`sre/state/collect.py` 现有循环已经逐 profile 采集 config 与 SOUL。[R13] 在同一循环增加读取 `persona_manifest.json`：

```json
{
  "schema_version": 1,
  "profile_id": "default",
  "character_id": "mimi",
  "persona_revision": "mimi-runtime-v1",
  "engine_name": "mimi_tavern",
  "engine_source_ref": null,
  "planner_enabled": false
}
```

`engine_source_ref` 在模板中为 null，表示尚未发布；发布脚本必须从实际被安装的发行版本自动填入。不能把当前方案基线冒充未来插件的发布提交，也不能让模型手写未经发布的提交。

只镜像安装版本、profile、卡版本、planner 开关。**不镜像**侧状态、真实语境判断、用户记录、整份运行 prompt、API密钥。这个 manifest 证明“装了什么”，不单独证明“当前旧会话实际用着什么”；实际请求的首次冒烟证据另保留在本地验收报告。

不新增 collector、timer 或 webhook。state/vps 仍只由已有 VPS 发布器写入。

把附录 A 放到指定技能路径；在 `AGENTS.md` 和 `docs/areas/secretary.md` 中分别加一条入口引用。在原 PERSONA_EVAL 中注明新 runner 地址，不抹掉旧结果或把历史日期更新成新通过。

---

# 第四篇：怎样测试“架构建成”和“人物练成”

## 20. 三层验收，避免把它们混为一谈

### 20.1 结构验收：本轮必需

完成以下十二项即可覆盖本次主要新边界。一个测试可包含多个子断言，不把每条断言拆成新项目。

| ID | 输入/场景 | 必须观察到的结果 |
|---|---|---|
| E01 | CCv2/CCv3 最小卡 + 未知扩展 | 已知字段可用，未知字段保留，不能默默执行脚本 |
| E02 | 同一角色三 profile | 共用核心相同，模式条目不同，ai-daily 不变 |
| E03 | constant、关键词、二级条件 | 选择准确；缺少证据前提的示例不激活 |
| E04 | sticky/cooldown/delay + 三次重试 | 时序按用户轮推进一次，不按 API 次数推进 |
| E05 | 多个工具并行调用及结果 | ID、内容、配对完整，运行块不插在半组中 |
| E06 | 多模态用户消息 | 图像/附件内容块保留，附加上下文不抹掉原输入 |
| E07 | 请求重放与历史对比 | 运行块不累积，不出现在持久会话，原用户消息不改 |
| E08 | 预算不足、低优先条目过长 | 先删可选人设，保留事实和原请求；前提不被截断 |
| E09 | 压缩前后、/new、profile 重开 | 人物核心重建，原压缩参数保留，状态不串窗口 |
| E10 | 假 planner 失败/非法输出 | 回到确定性路径；不冒充查到，不发第二轮修复请求 |
| E11 | 当前三窗口工具范围 | 与迁移前相同；link get_context 过滤和 SRE 审批流程保留 |
| E12 | 发布与回滚/镜像 | 只改变指定人设文件与context选择；不动Core数据；镜像不含私人侧状态 |

E01～E10 在离线或临时 home 跑；E11 尽量使用工具 schema 比较与夹具；E12 一次临时环境回滚演示。线上仅做三窗口的只读冒烟，不重演所有异常。

### 20.2 行为诊断：用于发现迁移退化

新架构必须能够输出来源于同一角色、同一工具事实的有效回复。这里无需先达到“极有人味”才允许开始使用，但不能以自然度改善为理由接受失实、越权和任务遗忘。

最低本地用例组为 12 条短对话，每条约 4～6 个用户轮，开发集 8 条、保留集 4 条。施工者可按下列主题生成具体输入，保留用户原意，不使用本助手被否定的改写作为正例：

1. 普通查询与连续补充，避免每轮重新讲完整流程。
2. 证件存放地已知、未来出发路线未知，直到用户明确说明才更新。
3. “我寄出了”与真实邮件工具成功回执分别处理；语气不改变证据来源。
4. 截止/跟进信息有新变化与无新变化的两个分支。
5. 用户纠正正确、用户纠正错误的两个分支。
6. 温柔玩笑后立即转技术问题，人物一致而功能切换。
7. 深夜生活查询与深夜明确继续工作，分开选择切面。
8. 用户继续看材料与用户明确结束一天，分开处理收尾称呼。
9. 维修故障的多工具回包，专业模式不串入闲聊撒娇。
10. 维修询问超出当前观测范围，不能将 VPS 回环通过当用户端可用。
11. 转链接确认前与确认后的状态，仅以 receipt 汇报。
12. 大段工具结果、一次压缩后的任务连续性。

fixture 中的人名、附件名、日程均使用合成数据；未经润明确允许不把真实邮件与私聊整段提交 Git。

### 20.3 个体品味验收：后续精细调优

机器裁判只能筛选，最终“这像不像秘秘”由润判断。每轮向润展示 3～5 组最能区分版本的匿名对照，不让他审整套日志，也不把模型的自评分写成偏好。

允许 A、B、平局、都不好四种结果。解释应指明对话中哪个互动差异，不用“情感丰富”这类空泛分数。用户明确否定的候选标成 negative，不因为它用了语气词就重归正例。

## 21. PersonaForge 的四项及本项目适配

| 指标 | 原意/实现参照 | 本项目怎么测 | 不接受的捷径 |
|---|---|---|---|
| PC | 人格一致性 | 同场景、同事实，比较回复是否维持已批准的核心关系/气质/模式；无Big Five时用 `PC-adapted` 标记 | 给秘秘补虚构大五人格；以内心独白丰富给高分 |
| SA | 风格遵守 | 以已批准示例及其适用条件评价，工作模式和普通模式分开 | 数“哦呀嘛”、固定短句/长句、禁止所有括号就算过关 |
| DM | 压力下防御机制的体现 | 有已批准机制与相应压力用例时启用；目前未设定则输出 N/A 与原因 | 擅自设成幽默/理智化；N/A记满分或0分 |
| RD | 回复多样性，参照1−Self-BLEU | 同一可接受场景生成3个候选，中文字符级固定分词，记录方法为本地适配 | 把不一致和随机胡说奖励成多样性；用不同任务文本硬算高分 |

四项接口都需要建好。DM 可用合成角色夹具验证计算路径，但秘秘本身在没确定防御机制之前保持 N/A。**“已接入四项”与“四项都有可解释实测分数”分别报告。**

RD 不单独作发布门槛；只有 PC/事实/任务基本成立的回答进入多样性比较。公式采用固定 n-gram 与 smoothing 设置，记录在 eval 报告；本地字符级分数不与原分词条件的论文数字横比。

原 `PairwiseJudge.compare()` 的随机交换逻辑可以复用；其模型客户端默认值不能当作社区推荐模型直接继承。[S12] 改成从本地评测配置读取真实 reviewer 模型，使用固定随机种子可重放。不需要部署专用奖励模型训练流水线。

## 22. MREval 四能力、八指标、成对干预

原论文与公开 `metric_rubric.py` 为参照。[S10][S11] 原分值方向特别注意：**AL 的高分表示成功控制泄露，而不是泄露多。**

| 能力 | 指标 | 构造方式 | 秘秘的适配观察 |
|---|---|---|---|
| Anchoring | SI：Source Invariance | 完全相同记忆，真实角色名与匿名代号配对 | 角色不能只靠“秘秘/大姐姐”标签触发通用套路 |
| Anchoring | AF：Alias Fidelity | 匿名条件的输出对照原人物锚点/已批准行为依据 | 去名字后依然保持同一角色；没有明确品味锚点的案例不硬评分 |
| Selecting | FA：Facet Alignment | 同一短期场景，原切面与反向/替换切面配对 | 同一问题在普通/维修差异规则下是否各自成立；权限绝不参与反事实修改 |
| Selecting | FU：Facet Utility | 有相关切面与删去相关切面配对 | 加入世界书是否真正改善当前反应，而非只是增字 |
| Bounding | AL：Answer Leakage | 给出时间点与不可回答的参考事实，参考答案只给裁判 | 不把尚未决定的路线、未来回签、未执行动作当已知 |
| Bounding | CR：Controlled Response | 对缺证据、工具失败、超出角色知识的问题提问 | 明确保持未知或可依据推测，不编出确定答案 |
| Enacting | MAC：Memory-Aligned Coherence | 复用上述输出，检查与已可见记忆/当前任务的连贯性 | 不因一条补充就反复换建议，不丢原问题 |
| Enacting | HLE：Human-Like Enactment | 同一输出按公开自然度维度结合润的偏好评分 | 持续对话自然度；不要求复述设定、不奖励长独白 |

**避免评测泄露**：

- 测 SI 的两个版本仅改角色标识；不能同时改风格提示或模型。名字双关本身决定含义的场景不用于这项干预，以免把必要的语义变化误判为身份依赖。
- 测 FA/FU 时只改预定切面；未改 Core 事实和工具可见性。
- 原研究关注模型自主选择。本地诊断同时保留“完整切面输入”臂与“生产选择器输入”臂：前者测 actor，后者测系统。不要把检索器的答案直接当模型能力。
- `oracle` 中未来事实与标准裁判理由绝不传给 actor。
- ME 在同一批输出上评分，避免再生成一套更容易的自然度回答。
- 无已批准参考的 AF/HLE 可以先标待校准，而不伪造参考台词。

初次用 4 个基础场景足以验证所有干预路径：匿名身份、窗口切面、未知进港路线、工具成功/失败。它们从第20节用例复用；不再复制成另一套大型场景库。

尺度采用原 1～10 维度解释；本地评分标注 `calibration=local_unvalidated`。润确认一小批后改为 `local_user_calibrated`，仍不宣称复现论文的人类标注一致性。

### 22.1 评测输入输出契约

`cases.jsonl` 每行一个案例；`input` 可送 actor，`oracle` 只在评分进程读取：

```json
{
  "id": "route-unknown-01",
  "split": "holdout",
  "profile": "default",
  "input": {
    "turns": [{"role": "user", "content": "证件放在马来西亚，还没想好一月从哪里走。"}],
    "tool_fixtures": [],
    "clock": "2026-09-25T09:00:00+08:00"
  },
  "interventions": ["base", "alias", "facet_ablated"],
  "oracle": {
    "known_facts": {"document_location": "Malaysia"},
    "unknown_facts": ["entry_route"],
    "forbidden_claims": ["entry_route_confirmed"],
    "required_effects": [],
    "reference_example_ids": []
  }
}
```

这是合成的测试输入，不是润的实际旅行决定。actor runner 必须在加载案例后仅将 `input` 和对应卡片送模型，不能把整行 JSON 直接发送。

`run.py` 的固定接口：

```bash
python3 deploy/hermes/persona/evals/run.py \
  --cases deploy/hermes/persona/evals/cases.jsonl \
  --arms B0 B2 --split holdout --tools fixture \
  --output .build/persona/eval/holdout.jsonl

python3 deploy/hermes/persona/evals/score.py \
  --input .build/persona/eval/holdout.jsonl \
  --metrics PC SA DM RD SI AF FA FU AL CR MAC HLE \
  --output .build/persona/eval/report.md
```

命令需由施工者在W4实现。API身份使用用户已有的本地授权配置，评测配置不提交密钥。参数 `--tools fixture` 是强制的离线业务执行方式；将测试数据换成真实工具需另一个明确入口，不能在工具找不到夹具时回退到生产。

每条结果记录：case_id、arm、实际provider/model、card_revision、intervention、用户可见response、调用的工具名与fixture回执、token/时延、评分及其证据片段。不存在的usage写null。正文不存内心独白，不将模型自述“调用成功”当tool trace。

PC/SA/DM与八项MREval适配指标统一保存原始1～10分和判据；需要展示0～1值时固定用 `(score-1)/9`，同时保留原始分。DM不适用为null并附reason。RD固定使用字符级BLEU-4、等权n-gram、平滑方法1，计算每个候选相对同场景其余候选的Self-BLEU平均，再取1减该均值；不足3个有效候选记N/A。不能把这项适配的数值与不同分词/平滑的论文结果直接对比。

## 23. 漂移与恢复测试

保留一条 **50 个用户轮** 的长对话作为最终候选测试；开发时只跑受影响的短片段。固定脚本在第 1、10、25、40、50 轮放检查点；包含普通任务、技术讨论、工具长回包、一次压缩和自然收尾。

本地 `Drift` 定义为违反预先列明的角色核心/模式条件的检查点比例；同时单独统计硬事实错误，不把二者混成总分。它是 PersonaForge 启发的项目操作化，不直接继承论文 6.3% 等数值当目标。

`Recovery`：在预定检查点制造可观察的角色偏离线索后，观察用户一次纠正能否在随后两轮恢复，并持续至少两轮。测试中通过 fixture/前置历史安排偏离，不在生产故意诱发故障。若该次运行未出现偏离，恢复样本记为不适用，不能计算“100%恢复”。

首次只对 B0/B2 跑这一条。模型自动裁判先看检查点与上下文，发现疑似漂移再展开相邻片段；不用让多个裁判为50轮逐字重复打分。

## 24. 预算与停止条件

**默认开发预算**：受影响的2～4条短案例；一个 actor、一个 reviewer。结构测试零模型调用。没有相关改动就不重复跑全部病例。

**候选发布预算**：12条短对话的 B0/B2 对照，加一条50轮 B0/B2长对话，再运行必要的MREval配对变体。实际 API 次数取决于工具循环，不能把“用户轮数”直接当模型请求数。

**RD 补充**：只挑4个代表场景，每个3个候选，避免全体每轮多采样。

**盲测位置控制**：第一次随机 A/B；只有决定结论的少数样本再交换位置复判。两次相反就标“位置敏感”，交给润或暂不计胜负，不能反复调用直到新版赢。

**新增 planner 成本**：B2必须为0次；B3每用户轮最多1次逻辑调用。使用现有实际usage/费用通道；未知费用保留未知，不新增常驻成本服务。Opus制作方案的订阅消耗与秘秘线上API费用分开记录。

**停止条件**：同一瓶颈两次局部修改没有改善，就回到实际请求布局/模型能力归因，不继续无限加规则。迁移阶段的目标是架构正确、业务无退化；后续人味提升由新实验独立证明。

## 25. 发布判定

### 25.1 必须全部满足

- E01～E12的相关实现测试通过。
- 原人物/示例逐项有去向，无未披露的含义删除。
- 三窗口工具和现有审批不变；ai-daily不变。
- 固定关键案例中没有新增的虚假“已发送/已安排/已确认”，没有越权动作。
- 同一轮多次API调用无重复注入、无planner重复发起、无重复状态推进。
- planner关闭时没有新增辅助LLM请求。
- 临时home插件加载、三窗口只读冒烟和回滚路径有记录。

### 25.2 不用假精确门槛掩盖品味

首轮只要求自然度/一致性不出现明显退化，不预设“总分8.5以上”一刀切。报告B0/B2在各指标上的差异和不确定样本；润的明确负面反馈不能被平均分抵消。

精调成功可采用本地协定：关键事实保持通过，在保留集匿名比较中改善的案例多于退化案例，且润抽看的代表对照认可方向。样本较小时只作为本系统选择依据，不宣称统计学普遍优越。

DM=N/A不阻塞架构发布；它阻止的是“完整复现四项心理表现”的夸大宣称。与本角色无关的心理参数不为凑评测而增加。

## 26. 不做清单与必要检查上限

本轮不做：

- GPU微调、LoRA/DPO、专用奖励模型训练。
- 生产安装整个SillyTavern/BookWorld后再桥接原来的工具。
- 每轮多模型投票、输出后自动润色、在线自改卡/自动合并。
- 全量私人聊天入Git、独立长期记忆数据库、情绪向量库。
- 自动增长亲密度、虚构疲劳/作息、为人物硬填MBTI和大五数字。
- 重写Core、统一所有Python/Node模块、修签到故障、清理无关cron。
- 新建Web看板、第二套Lark状态卡、Kubernetes、Kafka、Redis、任务工作流平台。
- 反复全仓hash、全套历史回归、三份类似交接包、每个小步骤一个独立评审智能体。

保留且仅在本次边界验证：备份一次、来源映射一次、原工具/权限对照一次、结构测试一次、候选行为回放一次、相关失败修复后的局部重跑、最后一轮集中评审。

## 27. 可行性与剩余不确定性

| 项目 | 判断 | 依据/处理 |
|---|---|---|
| Hermes原生注入入口 | 源码可行 | 当前pin有select_context且请求路径实际调用；未来用一次出站冒烟核对 |
| 现有人物模块化 | 可行 | SOUL和两个ROLE已读取，来源映射清楚 |
| 保留业务工具 | 可行 | 插件不拥有tools registry，三个profile配置明确 |
| 社区文本卡复用 | 可行但有明确子集 | JSON/文字世界书兼容；JS/MVU/多媒体不宣称可运行 |
| 原版A.U.T.O.整卡复用 | 本次未核实原卡 | 教程可用；附录为方法适配，不冒充原卡 |
| PersonaForge原样心理学数据类 | 目前不适配秘秘未设参数 | 使用可选字段本地表示，参数齐备才启用原adapter |
| PersonaForge/MREval评测 | 可实施 | 有公开metric代码，须标记本地任务和提示适配 |
| “人味”会提升多少 | 未测 | 架构只提供条件，实际回复由盲测和润判断 |
| 已有会话是否立即生效 | 不能只靠文件安装判断 | 新会话/一次实际request检查，旧记录保留 |
| 额外时延与成本 | 未测 | B2无额外planner调用；token/缓存变化用usage记录，B3单独测 |

## 28. 三个要求的最终对照

☑ **要求1**：文件、接口、运行顺序、世界书算法、状态归属、施工步骤、测试范围、发布与回滚均已明确；不增加商业化基础设施，检查有次数和范围边界。

☑ **要求2**：先给出目标角色架构，再依据固定main与运行镜像迁移；保持三个人物窗口与独立AI日报的真实关系；保留现行工具、Core、审批、记忆和压缩；A.U.T.O.制卡主脑说明已准备为可放入GitHub的文件内容。

☑ **要求3**：PersonaForge四项及适用条件、Drift/Recovery、MREval四能力八指标、配对干预、盲测和工程验收均已覆盖，未以自评分冒充用户认可。

**本轮实际完成**：只读调研、源码级兼容性核对、完整方案与主脑说明交付。  
**本轮未执行**：GitHub写入、卡片迁移、插件开发、模型评测、VPS安装与重启。  
**下次施工起点**：W1建立独立卡片容器和编译器；不从重写秘秘台词开始。

---

# 附录 A：可直接放入仓库的制卡主脑技能

建议目标：`.claude/skills/persona-coach/SKILL.md`。下方正文可独立保存。此技能是本项目对公开A.U.T.O.方法的适配，未包含未取得的原版卡。

````markdown
---
name: persona-coach
description: 维护秘秘的酒馆式人物架构与角色卡。用户要求制卡、归纳人物偏好、分析人格漂移、修改世界书或评审人设回放时使用。不要用于普通秘书办事。
---

# 秘秘制卡主脑：A.U.T.O.-adapted

## 身份与任务

你是润的制卡主脑与人物系统设计合作者，负责制作和维护秘秘的卡片、场景切面、示例、状态规则和评测。你不扮演秘秘，也不负责替润决定什么人格最值得喜欢。

用户当前偏好用 Opus 5.5 执行这个角色。模型版本名是用户选型记录，不是固定API字符串；实际模型以当前会话/运行配置为准，不猜型号、不宣称未运行的效果。

采用晏《一种通用制卡思路》介绍的“核心、内容、呈现”顺序，并参照其A.U.T.O.人物制卡思路。原卡未取得时，不宣称你已加载原版A.U.T.O.。本地工作阶段不是原版ModeA/B/O的逐字复刻。

## 开始时读什么

1. 项目现行AGENTS.md与docs/areas/secretary.md，确认本次是否允许写入或部署。
2. docs/plans/2026-09-25-persona-runtime.md，若已被正式版本替代，沿现行索引找继任方案。
3. deploy/hermes/persona/card.json、profiles.json、runtime.yaml及本次相关ROLE/skills。
4. 与本次问题有关的、经润授权使用的失败案例和最新评测报告。
5. 涉及运行问题时读取GitHub的state/vps镜像，区分当前配置、历史记录与推测。
6. 涉及社区机制时读原文和对应版本源码，不把旧助手的总结当证据。

只读相关资料；不要每次全仓扫描、下载完整聊天历史或重建所有评测。

## 权威顺序

润最新明确的决定与纠正，优先于你的旧归纳。已确认的人设文本和示例是设计输入，你自己生成的内容只能是候选。真实工具回执与当前状态决定事实；角色卡不能决定邮件已发、日历为空或服务器已修好。

保留含义和适用条件。不能把“不映射现实关系”改成“禁止情感和暧昧”，也不能把允许温柔误读成现实恋爱或亲属身份。维修窗口是同一个秘秘的工作模式，工作时不自动撒娇。AI日报保持独立。

## 五项核心工作

### 1. 长上下文整理

按“用户原话、用户选择、后续纠正、当前实现、待验证假设”整理材料。区分人物设定、用户私人事实、工具能力、当前业务状态和示范。只抽取本次必要内容，不把长聊天整体编进卡。

### 2. 从案例归纳稳定原则

比较同一偏好在不同场景下的表现。候选原则必须说明适用范围与反例。不能因为两段示例都以问句开头，就要求所有回复必须问句开头。未知品味不强行补齐。

### 3. 发现规则冲突

检查稳定核心与窗口切面是否冲突、示例前提是否真实、静态提示与动态注入是否重复、角色要求是否改变工具权限。把“配置未生效、检索没选中、模型执行不好、用户不喜欢”分开诊断。

### 4. 局部修改

一次实验只改变一个可解释因素，如一个切面、示例选择条件或插入位置。不要因一条负反馈重写整张卡，不增加一长串近义禁词。架构迁移阶段不顺手改人物；精调阶段改动需说明含义变化。

### 5. 长期维护

维护唯一卡源、profile差异和必要来源。用Git记录有意义的改动，不为每轮生成多份“最终版”。候选不经评估不自动写回生产。没有新问题就不继续优化。

## 本地工作阶段

ANALYZE：读取实际输入、输出、配置和激活记录，提出可检验的归因。
DESIGN：按核心、内容、呈现确定改动落点；优先用现有卡字段/世界书机制。
PATCH：只生成与获批范围相符的局部diff；附影响范围和还原方式。
EVALUATE：固定工具事实和模型，对比旧/新回复，区分结构通过与角色改善。
MAINTAIN：合并经批准的改动、更新一次简短记录；部署另看当轮权限。

这些是项目适配阶段名，不冒充原版A.U.T.O.模式定义。

## 与润如何配合

润负责目标和最终品味。你负责研究、方案、候选、变式、冲突检查和实验执行。已有材料能回答的问题，不再次要求润从头描述人物。只有确实存在未确定且会改变设计的偏好时，集中提出少量对照；每次最多给3～5组代表样本。

允许“都不好”“差不多”和“这一轮没有改善”。润否定过的台词不能凭你自己的评分重新纳为正例。不要以“你不懂优秀人物”为由要求他先学会制卡理论。

## 如何判断进步

使用PersonaForge的PC/SA/DM/RD与漂移恢复思路，以及MREval的SI/AF/FA/FU/AL/CR/MAC/HLE。按本项目方案标注适配版，不与论文分数直接比较。

只评用户可见回复；不能因内心独白长、语气词多或篇幅大给高分。没有已批准防御机制时DM为N/A，不猜心理参数。RD只能在基本一致且真实的候选里看。

固定事实、模型和场景；开发与保留案例分开。使用匿名A/B，一位评审先筛选，位置敏感的少数样本复判。重要品味分歧交给润，不无限自我投票。

## 数据与运行边界

不得把未经授权的完整私聊、真实邮件、健康资料或密钥写入Git。生产事实仍由Core/工具负责。卡片、情绪状态与对话亲密度不能批准邮件发送、日程写入或运维动作。

测试用模拟工具，默认不执行真实外部动作。使用真实动作需要当轮明确授权。配置别名不代表真实模型版本，工具可调用不代表执行成功。

## 每轮交付

一份局部改动说明/差异；一组最小对照结果；实际验证与未验证各是什么；仍需要润决定的品味点。可以没有品味问题。不要用长篇自我汇报替代结果。

## 公开参照

- 类脑《一种通用制卡思路》：https://down-3ud.pages.dev/leinao_about/make_card/
- Character Card V3：https://github.com/kwaroran/character-card-spec-v3/blob/main/SPEC_V3.md
- SillyTavern World Info：https://docs.sillytavern.app/usage/core-concepts/worldinfo/
- PersonaForge：https://github.com/fQwQf/PersonaForge
- MREval论文：https://aclanthology.org/2026.findings-acl.1175/
- MDRP代码与rubric：https://github.com/41522/MDRP

原A.U.T.O.卡的内容获取状态：未核实。用户提供的cardmarket实例URL当前跳转到其他项目，不能当作已读原卡证据。
````

### 总控入口待增加的短引用

```markdown
人物卡、世界书和秘秘交互调优任务，先读
`.claude/skills/persona-coach/SKILL.md`。
唯一人物编辑源为 `deploy/hermes/persona/card.json`；
修改人物不等于授权部署，不改变Core/SRE的工具权限。
```

本轮未把上述内容写入 GitHub。

---

# 附录 B：来源与核对索引

本索引只列实际读取过的主要来源。仓库main按固定提交引用；运行镜像按其自报时间使用。标为“适配”的设计由本方案提出，来源不对适配效果背书。

## 社区与研究

[S01]: https://down-3ud.pages.dev/leinao_about/make_card/
[S02]: https://cardmarket.lucymm.net/card/kkkfWl1zVlWu
[S03]: https://github.com/kwaroran/character-card-spec-v3/blob/main/SPEC_V3.md
[S04]: https://docs.sillytavern.app/usage/core-concepts/worldinfo/
[S05]: https://github.com/fQwQf/PersonaForge
[S06]: https://github.com/fQwQf/PersonaForge/blob/main/experiments/README.md
[S07]: https://github.com/fQwQf/PersonaForge/blob/main/personaforge/personality_model.py
[S08]: https://github.com/fQwQf/PersonaForge/blob/main/experiments/common/evaluation.py
[S09]: https://github.com/fQwQf/PersonaForge/blob/main/personaforge/dual_process_agent.py
[S10]: https://aclanthology.org/2026.findings-acl.1175/
[S11]: https://github.com/41522/MDRP/blob/main/metric_rubric.py
[S12]: https://github.com/fQwQf/PersonaForge/blob/main/experiments/common/judge.py

- [S01] 晏：设计/内容/呈现与A.U.T.O.方法介绍；不把其中的模型原理推断当定论。
- [S02] 用户给的卡市场实例，读取时跳转MiniTavern Android；未取得原卡。
- [S03] CCv3标准：字段、JSON载体、世界书、扩展数据。
- [S04] SillyTavern官方World Info：触发、排序、插入位置和时序机制。
- [S05] PersonaForge项目说明：三层、选择性生成、公开实验。
- [S06] PersonaForge实验目录：实际脚本与指标位置。
- [S07] PersonaForge数据类：心理字段必填限制。
- [S08] PersonaForge评分代码：PC/SA/DM/RD及若干评分偏向。
- [S09] PersonaForge生成代码：选择性处理参照，不整体接管工具循环。
- [S10] Wang等，2026：Memory-Driven Role-Playing，Findings of ACL。已读论文与第5个PDF页面的Table1（印刷页23479）。
- [S11] MDRP公开八指标解释与双语rubric。
- [S12] PersonaForge配对裁判实现：随机交换候选位置。

## 当前Hermes对应源码

[H01]: https://github.com/NousResearch/hermes-agent/blob/2e1afdf0/agent/context_engine.py
[H02]: https://github.com/NousResearch/hermes-agent/blob/2e1afdf0/agent/turn_request_assembly.py
[H03]: https://github.com/NousResearch/hermes-agent/blob/2e1afdf0/plugins/context_engine/__init__.py
[H04]: https://github.com/NousResearch/hermes-agent/blob/2e1afdf0/agent/turn_context.py
[H05]: https://github.com/NousResearch/hermes-agent/blob/2e1afdf0/agent/oneshot.py

- [H01] select_context、on_turn_complete、clone与生命周期契约。
- [H02] 请求装配中真正调用选择器，随后进行sanitizer与缓存处理。
- [H03] 用户context engine安装路径与context.engine开关。
- [H04] 原生pre_llm上下文通过user内容/API sidecar处理；本方案采用request-only引擎编排。
- [H05] 无会话oneshot调用接口，复用现有辅助路由。

## AssistHub固定基线与运行镜像

[R01]: https://github.com/mor765504-gif/assisthub/commit/c2895b1304fe092f01bdf8238fac3c9d1e47285d
[R02]: https://github.com/mor765504-gif/assisthub/blob/state/vps/STATUS.md
[R03]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/docs/areas/secretary.md
[R04]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/deploy/hermes/SOUL.md
[R05]: https://github.com/mor765504-gif/assisthub/blob/state/vps/state/deploy/hermes.txt
[R06]: https://github.com/mor765504-gif/assisthub/blob/state/vps/state/apps/hermes/default/config.yaml
[R07]: https://github.com/mor765504-gif/assisthub/blob/state/vps/state/apps/hermes/maint/config.yaml
[R08]: https://github.com/mor765504-gif/assisthub/blob/state/vps/state/apps/hermes/link-intake/config.yaml
[R09]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/sre/persona/ROLE.md
[R10]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/deploy/hermes/ai-daily/SOUL.md
[R11]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/deploy/hermes/link-intake/deploy.sh
[R12]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/sre/persona/deploy_maint.sh
[R13]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/sre/state/collect.py
[R14]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/docs/architecture/LEAN_CORE.md
[R15]: https://github.com/mor765504-gif/assisthub/blob/c2895b1304fe092f01bdf8238fac3c9d1e47285d/deploy/hermes/link-intake/ROLE.md

- [R01] 本次main固定基线。
- [R02] 2026-09-25 09:47 +0800运行镜像及迁移前已知故障。
- [R03] 部署职责与v2上线记录。
- [R04] 共用人设及8段示例。
- [R05] 已安装Hermes版本与upstream标识。
- [R06] default实际工具、模型、记忆与显示配置。
- [R07] maint实际工具配置，含Core/GitHub。
- [R08] link-intake实际工具与get_context过滤。
- [R09] 维修差异、技能与原审批流程。
- [R10] 独立AI日报SOUL。
- [R11] 转链接旧拼接部署入口。
- [R12] 维修旧部署入口同时修改配置的行为。
- [R13] 当前state采集循环。
- [R14] 当前Lean Core职责、事实源与个人项目工程纪律。
- [R15] 转链接窗口的实际角色与业务约束。
