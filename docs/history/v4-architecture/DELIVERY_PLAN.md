> **Historical v4 reference.** This document records the 2026-09-16 architecture/work programme and is no longer the current construction authority. Use [../architecture/LEAN_CORE.md](../../architecture/LEAN_CORE.md) and [../program/NEXT.md](../../program/NEXT.md) for current work. The original AH-001…AH-112 requirement wording remains preserved in [`docs/architecture/CAPABILITY_COVERAGE.md`](../../architecture/CAPABILITY_COVERAGE.md).
>
# v4.0 施工工作包与并行依赖

> For agentic workers: 执行时使用已安装的 Superpowers 工作流；每lane独立worktree，TDD、独立review、whole-system review。

**Goal:** 以最薄可维护核心交付日程首个闭环、全量能力登记与系统地图（Lark状态卡）。
**Architecture:** 业务模块化单体，保留现有采集与Attendance专用进程；PG单写规范状态；read/command/action隔离。
**Tech Stack:** 现有Node/Python/PostgreSQL优先，模型绑定实际DeepSeek配置；公开组件版本先probe。
**Spec:** ARCHITECTURE_v4.0.md、SCHEDULE_SPEC.md、CONTRACTS.md、MIGRATION_RUNBOOK.md。

## 执行约束

这是跨子系统施工规格与可验收工作分解，不是声称已经核对最新仓库的逐行补丁计划。logical_write_scope是拟落点，B01映射到实际文件后，各lane生成自己的源感知实施计划。既有相同功能有新鲜证据则复用，不能照着本表重建。
生产切换、对外发送、新费用、权限扩大、破坏性操作保留批准门槛。例行dev实现与已批准范围内的局部可逆决定不逐项询问用户。正式发布可按单域/单闭环推进，不等全部保留需求都完成。

每个WP执行：写对应验收失败测试；保存失败输出；最小实现；重跑该测试及受影响回归；提交具体文件；独立规格与代码review；记录证据；更新ledger。环境、文件、model版本和未覆盖项都写报告；无实际运行不报PASS。

## 工作包索引

|ID|阶段 / Lane|交付|直接依赖|
|---|---|---|---|
|B01|B / baseline|真实仓库、部署与组件定位|无|
|B02|B / client|ChatGPT/Hermes/Google入口兼容探测|无|
|B03|B / data|当前数据库可访问性和导出盘点|无|
|B04|B / models|真实DeepSeek绑定与小样本能力探测|无|
|B05|B / testing|既有测试与回归语料基线|B01|
|B06|B / registry|112范围对账及RA退役登记|B01|
|D01|W0 / data|隔离PostgreSQL与最小权限角色|B03|
|D02|W0 / source|采集与用户命令持久缓冲|B01, B03|
|D03|W0 / backup|异地备份和干净恢复演练|D01|
|D04|W0 / data|源库恢复预演和逐项对账|D01, B05|
|D05|W0 / release|单写主正式切换|D02, D03, D04|
|D06|W0 / testing|现有四条链切库回归|D05|
|D07|W0 / backup|带新业务数据的回滚演练|D04|
|D08|W0 / data|数据库连接与Neon退役清单|D06, D07|
|K01|W1 / contracts|核心契约与唯一迁移命名|B01, B05, B06|
|K02|W1 / identity|主体、课程与渠道绑定|K01|
|K03|W1 / evidence|来源索引和最小证据快照|K01|
|K04|W1 / semantic|候选暂存与delta任务|K01, K03, B04|
|K05|W1 / promotion|权威字段与晋升事务|K02, K04|
|K06|W1 / work|最小Case/Task与依赖|K01, K02|
|K07|W1 / time|Event/Deadline强类型时间模型|K01, K02|
|K08|W1 / readmodel|当前状态与增量投影|K05, K06, K07|
|K09|W1 / privacy|资料分类、留存和删除契约|K01, K03|
|U01|W1 / client|命名工具描述与提示集|K01, B02|
|U02|W1 / serving|现有查询与日程API接入|U01, K08|
|U03|W2 / serving|受控自然语言命令入口|L01, L02, K06, K07|
|U04|W2 / client|真实ChatGPT调用召回验证|U02, B02|
|U05|W3 / serving|反馈纠正与历史导出|U03, K09|
|L01|W1 / policy|P0至P3服务端策略|K01|
|L02|W1 / action|审批与动作事务outbox|L01|
|L03|W2 / action|执行claim、回读及未知结果|L02|
|L04|W1 / models|模型预算与provider记录|B04, K01|
|L05|W1 / source|Read/Action能力注册|K01, B01|
|S01|W2 / planner|容量、锁定与个人策略|K06, K07|
|S02|W2 / planner|可解释排程基线与solver接口|S01|
|S03|W2 / planner|计划验收和revision提交|S02, L02|
|S04|W2 / invitation|待确认占位与过期|K07, L02|
|S05|W2 / progress|估时来源与实际进度|K06, S01|
|S06|W2 / time|周期、时区与特殊实例|K07|
|S07|W2 / planner|过载、受阻与最少扰动|S02, S05|
|S08|W2 / notifications|日程提醒与日报|L02, K08|
|S09|W2 / testing|日程端到端场景测试|S03, S04, S06, S07, C03, U03|
|S10|W2 / release|首个日程产品受控发布|S09, C05, C06, U04, D08, O03|
|C01|W2 / calendar|Google独立OAuth与专用日历|B02, L01|
|C02|W2 / calendar|Google幂等事件投影|C01, L03, K07|
|C03|W2 / calendar|回读、etag冲突与sync cursor|C02|
|C04|W2 / delivery|Google到Apple私有订阅|C03, S06|
|C05|W2 / delivery|Apple跨设备展示验收|C04|
|C06|W2 / testing|Calendar外部故障测试|C03|
|W01|W3 / work|承诺与参与状态|K05, K06|
|W02|W3 / work|等待结果与回复分类|K05, K06|
|W03|W3 / work|催办草稿与批准循环|W01, W02, L02, S08|
|W04|W3 / work|分级结案与Outcome|W02, K09|
|W05|W3 / planner|跨事务优先级与阻塞|W01, W02, S02|
|W06|W3 / readmodel|周报、历史及计划联动|W03, W04, W05, U02|
|H01|W1 / registry|三级能力注册与原112追踪|B06, K01|
|H02|W1 / ops|现有Ops接入与关键依赖聚合|H01, B01|
|H03|W1 / program|工程状态、发布与验收账本|H01|
|H04|W6 / status-card|Lark状态卡：功能/工程系统地图|H01, H02, B02|
|H05|W6 / hermes|限定运维MCP和证据包|L01, H02, H03|
|H06|W6 / hermes|有界Hermes诊断任务|H05, L04|
|H07|W6 / ops|受控runbook与恢复验证|H06, L03, O05|
|O01|W0 / ops|离机watchdog与告警通道|B01|
|O02|W1 / notifications|持久通知与故障归并|B01, L02|
|O03|W1 / security|凭据隔离、sandbox与共享host边界|B01, K09, L01|
|O04|W3 / privacy|保留、删除、导出与恢复墓碑|K09, D03|
|O05|W1 / testing|安全故障演练|H02, O01, O02, O03|
|O06|W1 / metrics|资源、新鲜度与费用仪表|L04, H02|
|X01|W4 / school|学校/行政整合包|W06, L05, K05|
|X02|W4 / mail|Gmail线程和邮件动作接入|L05, K03, W02|
|X03|W4 / documents|Drive文件和版本索引|L05, K03, K09|
|X04|W4 / research|Zotero稳定条目与附件适配|L05, K03|
|X05|W4 / research|Research OS Claim/Evidence记忆|X04, K05, K09|
|X06|W4 / applications|CFP/资助/导师与申请|W06, X03|
|X07|W4 / identity_travel|签证证件、行程和位置|W06, K09, L05|
|X08|W4 / medical|医疗与医保领域包|W06, K09, O03|
|X09|W4 / finance|账单、去重、多币种与预算|W06, K09, O03|
|X10|W4 / subscriptions|订阅、余额与共享费用|W06, L04|
|R01|W1 / program|开发轨迹、CLI和离线缓冲|H03, B01|
|R02|W3 / privacy|人类秘书交接与可撤销访问|U05, K09|
|R03|W5 / client|ChatGPT跨端读写加固|S10, W06, U05|
|R04|W6 / security|全系统权限与提示注入验收|O04, H07, R02|
|R05|W6 / release|核心联合发布与回滚审查|S10, O05, D08, H04|
|R06|W4 / release|领域包独立发布清单汇总|X01, X02, X03, X05, X06, X07, X08, X09, X10|
|R07|W6 / review|独立跨模块审查|R03, R04, R05|
|R08|W6 / ops|交付账本、周期复核与旧路径退役|R07|

## 单包执行契约

### B01 真实仓库、部署与组件定位
阶段：B；Lane：baseline；依赖：无。
拟写入边界：`docs/architecture/REPO_MAP.md`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-B01`证据、commit与review。
原要求：AH-108, AH-109, AH-112。
验收：列出现有PR/commit、组件unit、连接引用和文件路径；无访问证据的字段为unknown；不输出密钥。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### B02 ChatGPT/Hermes/Google入口兼容探测
阶段：B；Lane：client；依赖：无。
拟写入边界：`docs/architecture/CLIENT_MATRIX.json`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-B02`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：web/Mac/iPhone、Actions/MCP读写分别登记；Hermes Web插件版本与Google订阅可用性明确；未测不报PASS。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### B03 当前数据库可访问性和导出盘点
阶段：B；Lane：data；依赖：无。
拟写入边界：`docs/architecture/DATA_BASELINE.json`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-B03`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：实际源版本、扩展、schema、队列水位、备份日期有证据；源不可读时写明恢复/导出阻塞，不复用旧counts。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### B04 真实DeepSeek绑定与小样本能力探测
阶段：B；Lane：models；依赖：无。
拟写入边界：`docs/architecture/MODEL_BINDINGS.json`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-B04`证据、commit与review。
原要求：AH-015。
验收：记录requested/response model、文本/JSON/tool/image能力及失败；不把用户V4.1称呼当API ID。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### B05 既有测试与回归语料基线
阶段：B；Lane：testing；依赖：B01。
拟写入边界：`tests/v4/baseline/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-B05`证据、commit与review。
原要求：AH-104, AH-112。
验收：分别记录已运行/未运行/失败测试；61测试报告不能代替重跑；使用去敏fixture。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### B06 112范围对账及RA退役登记
阶段：B；Lane：registry；依赖：B01。
拟写入边界：`docs/program/RECONCILIATION.json`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-B06`证据、commit与review。
原要求：AH-037。
验收：AH-001至112逐项映射现有交付；AH-037 retired决策单独登记；不误删科研；不追加重复backlog。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### D01 隔离PostgreSQL与最小权限角色
阶段：W0；Lane：data；依赖：B03。
拟写入边界：`deploy/postgres/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-D01`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：目标内部可连、互联网不可直连；业务角色不可DDL；源扩展兼容测试通过。
共享锁：migration-owner。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### D02 采集与用户命令持久缓冲
阶段：W0；Lane：source；依赖：B01, B03。
拟写入边界：`modules/ingest/spool/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-D02`证据、commit与review。
原要求：AH-002, AH-004, AH-046, AH-086, AH-098, AH-099。
验收：断DB后重启collector仍可恢复已接收数据；ack在持久化后；满容量告警，不静默丢弃。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### D03 异地备份和干净恢复演练
阶段：W0；Lane：backup；依赖：D01。
拟写入边界：`deploy/backup/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-D03`证据、commit与review。
原要求：AH-100, AH-101, AH-102。
验收：隔离环境从加密备份恢复；记录实际RPO/RTO；真实sender不在恢复演练启动。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### D04 源库恢复预演和逐项对账
阶段：W0；Lane：data；依赖：D01, B05。
拟写入边界：`tools/migration/rehearsal/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-D04`证据、commit与review。
原要求：AH-103。
验收：行数/主键/sequence/资产/回执/权限与快照一致；关键业务API测试真实Postgres通过。
共享锁：migration-owner。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### D05 单写主正式切换
阶段：W0；Lane：release；依赖：D02, D03, D04。
拟写入边界：`tools/migration/cutover/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-D05`证据、commit与review。
原要求：AH-103。
验收：所有旧writer fenced，最终快照后无旧写；缓冲幂等重放；新库接受首笔写记录。需要生产批准。
共享锁：migration-owner, production-cutover。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### D06 现有四条链切库回归
阶段：W0；Lane：testing；依赖：D05。
拟写入边界：`tests/v4/migration_live/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-D06`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：WA、Moodle、Attendance、Ops及API在新库有新证据；明确gap；不以进程active代替数据回读。
共享锁：production-cutover。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### D07 带新业务数据的回滚演练
阶段：W0；Lane：backup；依赖：D04。
拟写入边界：`tools/migration/rollback/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-D07`证据、commit与review。
原要求：AH-076, AH-100, AH-102, AH-105。
验收：新写入后回滚应用不丢记录；回DB先迁新数据和receipt，不能只改DSN。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### D08 数据库连接与Neon退役清单
阶段：W0；Lane：data；依赖：D06, D07。
拟写入边界：`modules/storage/connections/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-D08`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：全部writer/listener/ops/test角色使用登记连接；Neon仅只读保留；删除旧库不在本任务自动执行。
共享锁：production-cutover。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K01 核心契约与唯一迁移命名
阶段：W1；Lane：contracts；依赖：B01, B05, B06。
拟写入边界：`modules/contracts/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K01`证据、commit与review。
原要求：AH-103, AH-112。
验收：14概念、版本、错误、查询/命令/health形状冻结；实际迁移编号查registry后分配，无覆盖012/013。
共享锁：migration-owner。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K02 主体、课程与渠道绑定
阶段：W1；Lane：identity；依赖：K01。
拟写入边界：`modules/identity/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K02`证据、commit与review。
原要求：AH-005。
验收：同名/空群不能跨课映射；self与tutorial有有效期；歧义不自动晋升。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K03 来源索引和最小证据快照
阶段：W1；Lane：evidence；依赖：K01。
拟写入边界：`modules/evidence/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K03`证据、commit与review。
原要求：AH-086, AH-088。
验收：源ID/version/定位/必要摘录可查；附件大小限额与权限继承；版本不静默覆盖。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K04 候选暂存与delta任务
阶段：W1；Lane：semantic；依赖：K01, K03, B04。
拟写入边界：`modules/semantic/candidates/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K04`证据、commit与review。
原要求：AH-003, AH-012, AH-013, AH-016, AH-099。
验收：重复同源版本不反复调用模型；无模型时持久pending；schema有效不等于事实已正确。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K05 权威字段与晋升事务
阶段：W1；Lane：promotion；依赖：K02, K04。
拟写入边界：`modules/semantic/promotion/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K05`证据、commit与review。
原要求：AH-003, AH-005, AH-008, AH-011, AH-013, AH-014, AH-087, AH-088。
验收：official/internal/self-reported分开；旧候选不能覆盖用户新revision；晋升与outbox同事务。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K06 最小Case/Task与依赖
阶段：W1；Lane：work；依赖：K01, K02。
拟写入边界：`modules/work/core/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K06`证据、commit与review。
原要求：AH-007, AH-008。
验收：创建/接受/完成/重开有revision与依据；依赖环拒绝；未接受提议不计已承诺。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K07 Event/Deadline强类型时间模型
阶段：W1；Lane：time；依赖：K01, K02。
拟写入边界：`modules/schedule/temporal/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K07`证据、commit与review。
原要求：AH-027, AH-089。
验收：date-only不补23:59；固定和待确认分离；课程教学周从校历而非假设连续。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K08 当前状态与增量投影
阶段：W1；Lane：readmodel；依赖：K05, K06, K07。
拟写入边界：`modules/readmodel/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K08`证据、commit与review。
原要求：AH-011。
验收：可从业务修订重建；用户last_seen不随GET变化；来源缺失/排队/冲突在输出可见。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### K09 资料分类、留存和删除契约
阶段：W1；Lane：privacy；依赖：K01, K03。
拟写入边界：`modules/privacy/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-K09`证据、commit与review。
原要求：AH-034, AH-070, AH-072, AH-090, AH-095。
验收：授权先于检索；新留存策略先dry-run；删除清理缓存/索引并保留适用墓碑。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### U01 命名工具描述与提示集
阶段：W1；Lane：client；依赖：K01, B02。
拟写入边界：`interfaces/chatgpt/metadata/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-U01`证据、commit与review。
原要求：AH-001, AH-077。
验收：直接/隐含/负例语料带预期工具；描述中有作用域和非适用例；无随意SQL工具。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### U02 现有查询与日程API接入
阶段：W1；Lane：serving；依赖：U01, K08。
拟写入边界：`interfaces/api/reads/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-U02`证据、commit与review。
原要求：AH-001, AH-017, AH-077。
验收：attendance/health/brief/schedule读当前投影；既有接口契约保持；后台LLM=0。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### U03 受控自然语言命令入口
阶段：W2；Lane：serving；依赖：L01, L02, K06, K07。
拟写入边界：`interfaces/api/commands/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-U03`证据、commit与review。
原要求：AH-024, AH-078, AH-081。
验收：对象定位、expected_revision、权限与idempotency一致；请求payload不能自授role/approval。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### U04 真实ChatGPT调用召回验证
阶段：W2；Lane：client；依赖：U02, B02。
拟写入边界：`tests/v4/chatgpt_routing/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-U04`证据、commit与review。
原要求：AH-001。
验收：关键日程/签到/任务/健康查询真实触发；记录客户端/模型/元数据版本与误召回；未测移动端保留unknown。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### U05 反馈纠正与历史导出
阶段：W3；Lane：serving；依赖：U03, K09。
拟写入边界：`interfaces/api/feedback/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-U05`证据、commit与review。
原要求：AH-024, AH-033, AH-070, AH-071, AH-073, AH-076, AH-078。
验收：用户纠正有修订/重建；导出含权限与证据；不能依赖原生Memory保存动态状态。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### L01 P0至P3服务端策略
阶段：W1；Lane：policy；依赖：K01。
拟写入边界：`modules/policy/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-L01`证据、commit与review。
原要求：AH-014, AH-072, AH-075, AH-082, AH-083, AH-090, AH-091。
验收：P1只写owned专用资源；P3不受standing permission放行；未授权数据不会进入模型。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### L02 审批与动作事务outbox
阶段：W1；Lane：action；依赖：L01。
拟写入边界：`modules/actions/requests/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-L02`证据、commit与review。
原要求：AH-079, AH-080, AH-081, AH-082。
验收：审批绑定正文/目标/附件/版本/expiry；重复批准只有一个请求；撤销后尚未执行job不能继续。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### L03 执行claim、回读及未知结果
阶段：W2；Lane：action；依赖：L02。
拟写入边界：`modules/actions/executor/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-L03`证据、commit与review。
原要求：AH-022, AH-079, AH-084, AH-087, AH-099。
验收：lease token防旧worker提交；超时先回读；不在DB事务内等网络；unknown_effect不盲发。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### L04 模型预算与provider记录
阶段：W1；Lane：models；依赖：B04, K01。
拟写入边界：`modules/models/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-L04`证据、commit与review。
原要求：AH-012, AH-015, AH-016, AH-068, AH-098, AH-106, AH-107。
验收：限次/限时/限额由代码执行；实际usage记录；无可验证model不静默fallback。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### L05 Read/Action能力注册
阶段：W1；Lane：source；依赖：K01, B01。
拟写入边界：`modules/sources/capabilities/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-L05`证据、commit与review。
原要求：AH-002, AH-004, AH-085, AH-086。
验收：supported/authorized/verified分开；跨平台scope继承；不伪造未提供的银行/微信/医院接口。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S01 容量、锁定与个人策略
阶段：W2；Lane：planner；依赖：K06, K07。
拟写入边界：`modules/schedule/policy/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S01`证据、commit与review。
原要求：AH-020。
验收：6/24h/70%为可调初值；未知作息不认定全天可用；保护窗口与普通buffer区分。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S02 可解释排程基线与solver接口
阶段：W2；Lane：planner；依赖：S01。
拟写入边界：`modules/schedule/planner/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S02`证据、commit与review。
原要求：AH-020。
验收：固定/依赖/截止不变；任务排不下输出shortfall；solver超时不报完成；保留基线方案。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S03 计划验收和revision提交
阶段：W2；Lane：planner；依赖：S02, L02。
拟写入边界：`modules/schedule/plans/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S03`证据、commit与review。
原要求：AH-020。
验收：新固定事件并发时旧计划被拒；validator独立核约束；提交与Google outbox原子。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S04 待确认占位与过期
阶段：W2；Lane：invitation；依赖：K07, L02。
拟写入边界：`modules/schedule/holds/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S04`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：超期只释放本地占位不发接受拒绝；迟到回复与过期竞态只有一版生效。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S05 估时来源与实际进度
阶段：W2；Lane：progress；依赖：K06, S01。
拟写入边界：`modules/schedule/progress/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S05`证据、commit与review。
原要求：AH-008, AH-020。
验收：计划时长不等于实做；实际时间和完成证据分离；无历史不造均值；用户覆盖保留版本。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S06 周期、时区与特殊实例
阶段：W2；Lane：time；依赖：K07。
拟写入边界：`modules/schedule/recurrence/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S06`证据、commit与review。
原要求：AH-049, AH-089。
验收：DST/跨日/全天end、单次改期与整序列不同；日历教学周假期测试通过。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S07 过载、受阻与最少扰动
阶段：W2；Lane：planner；依赖：S02, S05。
拟写入边界：`modules/schedule/overload/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S07`证据、commit与review。
原要求：AH-019, AH-020。
验收：只有2h容纳不了4h时差额明确；不挪FIXED/pin/已开始块；业务过载不变成host故障。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S08 日程提醒与日报
阶段：W2；Lane：notifications；依赖：L02, K08。
拟写入边界：`modules/notifications/schedule/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S08`证据、commit与review。
原要求：AH-017, AH-021, AH-023, AH-027, AH-067。
验收：常规变更合并、静默窗口、紧急例外按policy；pending与投递unknown可见；不每个重排骚扰。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S09 日程端到端场景测试
阶段：W2；Lane：testing；依赖：S03, S04, S06, S07, C03, U03。
拟写入边界：`tests/v4/schedule_e2e/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S09`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：Deadline→Task→Plan→Google假/真API分层；错误日期/重复/撤销/固定不挪全验收。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### S10 首个日程产品受控发布
阶段：W2；Lane：release；依赖：S09, C05, C06, U04, D08, O03。
拟写入边界：`deploy/releases/schedule/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-S10`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：一条真实授权事件回读和一个用户查询通过；Apple可见性独立记；旧read API无回归。
共享锁：production-cutover。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### C01 Google独立OAuth与专用日历
阶段：W2；Lane：calendar；依赖：B02, L01。
拟写入边界：`modules/calendar/auth/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-C01`证据、commit与review。
原要求：AH-026, AH-092。
验收：实际scope和refresh能力可用；P1不写非owned事件；token不进日志/Git；过期告警。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### C02 Google幂等事件投影
阶段：W2；Lane：calendar；依赖：C01, L03, K07。
拟写入边界：`modules/calendar/projection/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-C02`证据、commit与review。
原要求：AH-026, AH-087。
验收：稳定ID重试不重复；P1无外部attendees；canonical/remote revision可核对。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### C03 回读、etag冲突与sync cursor
阶段：W2；Lane：calendar；依赖：C02。
拟写入边界：`modules/calendar/reconcile/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-C03`证据、commit与review。
原要求：AH-026, AH-084。
验收：412记录drift不盲覆盖；410仅重建镜像；分页最后成功才提交cursor。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### C04 Google到Apple私有订阅
阶段：W2；Lane：delivery；依赖：C03, S06。
拟写入边界：`modules/calendar/feed/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-C04`证据、commit与review。
原要求：AH-025。
验收：实际私有订阅可用或明确fallback；UID稳定；取消/修改正确；URL可撤销，避免账户+feed重复。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### C05 Apple跨设备展示验收
阶段：W2；Lane：delivery；依赖：C04。
拟写入边界：`tests/v4/apple_delivery/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-C05`证据、commit与review。
原要求：AH-025。
验收：服务端Google成功和Apple已显示分开；无设备证据为not_observed；不承诺秒级feed。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### C06 Calendar外部故障测试
阶段：W2；Lane：testing；依赖：C03。
拟写入边界：`tests/v4/calendar_failures/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-C06`证据、commit与review。
原要求：AH-084。
验收：提交后超时、auth失效、drift、撤销、quota不丢outbox；无无限重试。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### W01 承诺与参与状态
阶段：W3；Lane：work；依赖：K05, K06。
拟写入边界：`modules/work/commitments/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-W01`证据、commit与review。
原要求：AH-003, AH-009。
验收：提议不当承诺；他人确认不替用户接受；责任与受益者独立。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### W02 等待结果与回复分类
阶段：W3；Lane：work；依赖：K05, K06。
拟写入边界：`modules/work/waiting/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-W02`证据、commit与review。
原要求：AH-003, AH-006, AH-010。
验收：收到/处理中/补件/最终决定/无关回复分开；关闭满足的waiting后可开下一等待。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### W03 催办草稿与批准循环
阶段：W3；Lane：work；依赖：W01, W02, L02, S08。
拟写入边界：`modules/work/followup/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-W03`证据、commit与review。
原要求：AH-009, AH-010, AH-080。
验收：无外发grant只草稿；重复提醒去重；改正文后approval失效；预计回复日不是对方承诺。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### W04 分级结案与Outcome
阶段：W3；Lane：work；依赖：W02, K09。
拟写入边界：`modules/work/closure/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-W04`证据、commit与review。
原要求：AH-006, AH-007, AH-008。
验收：收件确认只关闭对应步骤；主观和高风险等待owner；重开和历史证据可追。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### W05 跨事务优先级与阻塞
阶段：W3；Lane：planner；依赖：W01, W02, S02。
拟写入边界：`modules/work/priorities/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-W05`证据、commit与review。
原要求：AH-019。
验收：READY/BLOCKED源于依赖，等待他人不乱塞执行块；阻塞解除只重排受影响计划。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### W06 周报、历史及计划联动
阶段：W3；Lane：readmodel；依赖：W03, W04, W05, U02。
拟写入边界：`modules/readmodel/reviews/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-W06`证据、commit与review。
原要求：AH-007, AH-011, AH-018。
验收：已完成Task释放未来块但保留历史；周报有真实完成证据；未确认执行不记成功。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### H01 三级能力注册与原112追踪
阶段：W1；Lane：registry；依赖：B06, K01。
拟写入边界：`modules/program/capabilities/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-H01`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：原编号完整；实现/部署/期望/健康独立；一组件多域无重复状态；退休条目不计active。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### H02 现有Ops接入与关键依赖聚合
阶段：W1；Lane：ops；依赖：H01, B01。
拟写入边界：`modules/ops/health/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-H02`证据、commit与review。
原要求：AH-085, AH-097。
验收：过期→unknown黄，未上线灰；criticality在边上；optional异常可见；维护不擦原failed。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### H03 工程状态、发布与验收账本
阶段：W1；Lane：program；依赖：H01。
拟写入边界：`modules/program/ledger/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-H03`证据、commit与review。
原要求：AH-043, AH-044。
验收：get_program_state不混用户Case；完成需test/release/evidence；新session可恢复next_ready。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### H04 Lark状态卡：功能/工程系统地图
阶段：W6；Lane：status-card；依赖：H01, H02, B02。
拟写入边界：`adapters/lark_status/`（卡片渲染与发送）；实际路径由B01的REPO_MAP冻结。不做Hermes Web Dashboard/Desktop插件（D19）。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-H04`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：状态卡系统地图优先、日程首位；默认功能视图，工程视图可展开或按需请求；检查时间与数据更新时间分开；显示unknown（灰）而非假绿；常规原地更新同一张卡，状态变差或恢复才推送新卡；手机端实收验证。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### H05 限定运维MCP和证据包
阶段：W6；Lane：hermes；依赖：L01, H02, H03。
拟写入边界：`interfaces/hermes_control/tools/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-H05`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：只读ops范围token不能读医疗财务正文；日志去密；无自由SQL/root工具。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### H06 有界Hermes诊断任务
阶段：W6；Lane：hermes；依赖：H05, L04。
拟写入边界：`modules/hermes/runner/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-H06`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：每job新Agent，禁动态Memory，限工具/子任务/token/time；无新证据不重复诊断。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### H07 受控runbook与恢复验证
阶段：W6；Lane：ops；依赖：H06, L03, O05。
拟写入边界：`modules/ops/runbooks/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-H07`证据、commit与review。
原要求：AH-111。
验收：同组件单writer，参数allowlist；审批后执行；独立probe验证恢复，模型不得自盖绿灯。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### O01 离机watchdog与告警通道
阶段：W0；Lane：ops；依赖：B01。
拟写入边界：`deploy/sentinel/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-O01`证据、commit与review。
原要求：AH-097。
验收：主VPS与DB失联仍有独立通知；恢复不重复发；涉及外部账号由owner安全配置。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### O02 持久通知与故障归并
阶段：W1；Lane：notifications；依赖：B01, L02。
拟写入边界：`modules/notifications/delivery/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-O02`证据、commit与review。
原要求：AH-021, AH-022, AH-023。
验收：delivery receipt持久；同根因降噪有依据；超时unknown不盲重发；token不在正文日志。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### O03 凭据隔离、sandbox与共享host边界
阶段：W1；Lane：security；依赖：B01, K09, L01。
拟写入边界：`deploy/security/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-O03`证据、commit与review。
原要求：AH-083, AH-092, AH-093, AH-094, AH-101, AH-108, AH-109。
验收：sandbox测试真实不可读secret；readonly普通权限不冒充隔离；朋友root场景不宣称保密。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### O04 保留、删除、导出与恢复墓碑
阶段：W3；Lane：privacy；依赖：K09, D03。
拟写入边界：`modules/privacy/lifecycle/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-O04`证据、commit与review。
原要求：AH-071, AH-076, AH-095, AH-096。
验收：dry-run先验；有效证据引用不误清；恢复副本重施删除清单；共享撤销后不可检索。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### O05 安全故障演练
阶段：W1；Lane：testing；依赖：H02, O01, O02, O03。
拟写入边界：`tests/v4/ops_drills/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-O05`证据、commit与review。
原要求：AH-098。
验收：控制故障触发incident→真实批准通道→恢复；不伪造用户提交或给真实群发测试消息。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### O06 资源、新鲜度与费用仪表
阶段：W1；Lane：metrics；依赖：L04, H02。
拟写入边界：`modules/ops/metrics/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-O06`证据、commit与review。
原要求：AH-016, AH-085, AH-097, AH-106, AH-108, AH-110。
验收：区分API延迟/DB延迟/源更新时间；估算和真实费用分开；模型不可用心跳继续。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X01 学校/行政整合包
阶段：W4；Lane：school；依赖：W06, L05, K05。
拟写入边界：`domains/school/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X01`证据、commit与review。
原要求：AH-002, AH-004, AH-005, AH-006。
验收：所有AH-004/005/006字段覆盖；课程/个人/群责任分开；Attendance规则保留。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X02 Gmail线程和邮件动作接入
阶段：W4；Lane：mail；依赖：L05, K03, W02。
拟写入边界：`domains/mail/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X02`证据、commit与review。
原要求：AH-028。
验收：独立授权、cursor、最小附件索引；已处理邮件不可重复建Task；send按P2。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X03 Drive文件和版本索引
阶段：W4；Lane：documents；依赖：L05, K03, K09。
拟写入边界：`domains/documents/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X03`证据、commit与review。
原要求：AH-029。
验收：文件原件留源；必要快照可追；权限撤销影响缓存和搜索；新增大图不无限bytea。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X04 Zotero稳定条目与附件适配
阶段：W4；Lane：research；依赖：L05, K03。
拟写入边界：`domains/research/zotero/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X04`证据、commit与review。
原要求：AH-030。
验收：item key/version稳定；collection/tag/note按批准写；本地桌面离线状态明确。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X05 Research OS Claim/Evidence记忆
阶段：W4；Lane：research；依赖：X04, K05, K09。
拟写入边界：`domains/research/knowledge/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X05`证据、commit与review。
原要求：AH-031, AH-032, AH-033, AH-034, AH-088。
验收：检索式/纳排/页码/原文/反证可追；AI proposal隔离；不能编造全文访问。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X06 CFP/资助/导师与申请
阶段：W4；Lane：applications；依赖：W06, X03。
拟写入边界：`domains/applications/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X06`证据、commit与review。
原要求：AH-035, AH-036, AH-038, AH-039, AH-040。
验收：保留AH-035/036/038/039/040；历史规则带年份；RA退休不误删导师情报；最终提交受P3。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X07 签证证件、行程和位置
阶段：W4；Lane：identity_travel；依赖：W06, K09, L05。
拟写入边界：`domains/identity_travel/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X07`证据、commit与review。
原要求：AH-040, AH-047, AH-048, AH-049, AH-050, AH-051, AH-052。
验收：规则/适用假设/个人事件分开；IP不定位本人；法律信息未核实时显示待核。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X08 医疗与医保领域包
阶段：W4；Lane：medical；依赖：W06, K09, O03。
拟写入边界：`domains/medical/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X08`证据、commit与review。
原要求：AH-053, AH-054, AH-055, AH-056, AH-057, AH-058。
验收：处方/计划/实际用药分层；剩余估计显示假设；无医嘱不自动改药；输出最小就诊包。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X09 账单、去重、多币种与预算
阶段：W4；Lane：finance；依赖：W06, K09, O03。
拟写入边界：`domains/finance/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X09`证据、commit与review。
原要求：AH-059, AH-060, AH-061, AH-062, AH-063, AH-064, AH-065, AH-069。
验收：银行/微信支付宝实际导出路径；Decimal/币种分离；还款转账退款不重复支出；账单coverage。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### X10 订阅、余额与共享费用
阶段：W4；Lane：subscriptions；依赖：W06, L04。
拟写入边界：`domains/subscriptions/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-X10`证据、commit与review。
原要求：AH-066, AH-067, AH-068, AH-069, AH-106, AH-110。
验收：真实到期重新算周期；分币种与费用类别；两人共享成本不共享账户；Neon留历史或退役。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### R01 开发轨迹、CLI和离线缓冲
阶段：W1；Lane：program；依赖：H03, B01。
拟写入边界：`modules/program/developer_events/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-R01`证据、commit与review。
原要求：AH-018, AH-041, AH-042, AH-043, AH-044, AH-045, AH-046, AH-111。
验收：commit/test/report/decision与项目关联；Mac离线缓冲恢复幂等；不读不存在的hook。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### R02 人类秘书交接与可撤销访问
阶段：W3；Lane：privacy；依赖：U05, K09。
拟写入边界：`modules/privacy/handoff/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-R02`证据、commit与review。
原要求：AH-073, AH-074, AH-075, AH-093, AH-096。
验收：项目授权与Private Core隔离；交接包含最小必要证据；native Memory不共享。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### R03 ChatGPT跨端读写加固
阶段：W5；Lane：client；依赖：S10, W06, U05。
拟写入边界：`tests/v4/clients/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-R03`证据、commit与review。
原要求：AH-001。
验收：web/Mac/iPhone逐端实测；能力限制明确；新session能查实时状态；read工具不暗写。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### R04 全系统权限与提示注入验收
阶段：W6；Lane：security；依赖：O04, H07, R02。
拟写入边界：`tests/v4/security/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-R04`证据、commit与review。
原要求：AH-083, AH-090, AH-091。
验收：跨域查询、缓存、子agent和恶意来源不得越权；伪造approval/source指令全部拒绝。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### R05 核心联合发布与回滚审查
阶段：W6；Lane：release；依赖：S10, O05, D08, H04。
拟写入边界：`docs/releases/v4_core/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-R05`证据、commit与review。
原要求：AH-104, AH-105, AH-111。
验收：发布只覆盖已验收核心；每项已上线声明有证据；回滚不丢新数据，不要求111项全实现才发布。
共享锁：production-cutover。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### R06 领域包独立发布清单汇总
阶段：W4；Lane：release；依赖：X01, X02, X03, X05, X06, X07, X08, X09, X10。
拟写入边界：`docs/releases/domain_manifests/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-R06`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：每域各有实际release/evidence/rollback；汇总等待所有域不阻塞已通过单域先发布。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### R07 独立跨模块审查
阶段：W6；Lane：review；依赖：R03, R04, R05。
拟写入边界：`docs/reviews/v4_whole_system/`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-R07`证据、commit与review。
原要求：AH-104, AH-112。
验收：独立review核契约/数据/权限/资源/依赖；缺失证据不得算已通过。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

### R08 交付账本、周期复核与旧路径退役
阶段：W6；Lane：ops；依赖：R07。
拟写入边界：`docs/program/PROGRAM_STATUS.md`；实际路径由B01的REPO_MAP冻结。
输入：直接依赖包的已审阅契约/证据；输出：该边界的实现、`AT-R08`证据、commit与review。
原要求：v4组合能力/跨域发布要求，见CAPABILITY_REGISTRY.composite_capabilities。
验收：状态可由ledger生成；旧README映射到v4；生产已停用与文档退役分开；持续验证召回/成本/恢复。
共享锁：该lane写范围；共享文件变更经Controller仲裁。
- [ ] 对应失败测试或只读盘点证据已保存。
- [ ] 实现及受影响回归实际运行。
- [ ] 独立review与证据完整。
- [ ] 状态更新为实际实现/验证/部署阶段，不一键全部完成。

## 就绪与发布规则

ready = 直接依赖已具备所需契约/证据且资源锁空闲。静态目录与fixture开发不等待生产切库，但live写入必须等D08。
B01/B02/B03/B04先并行；B05/B06在B01后。K01冻结后identity/evidence/policy/registry/query元数据/源能力可以分lane。S/C/U/H可对同一冻结契约并行，prod切换由唯一release owner执行。
依赖字段不表示每个工作包可无视现有生产门槛。WRITER锁、运行资源和当前scope同时决定最大并发。R06只是跨域汇总，不阻止单域按自己的验收门槛先发布。
