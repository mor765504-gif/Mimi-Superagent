# Moodle Gateway Implementation Plan

> **For agentic workers:** 按包使用 superpowers:subagent-driven-development 或 superpowers:executing-plans；遵守本仓库独立写集与总控集成规则。本文是待执行计划，下面的命令和断言不是已执行结果。

**Goal:** 自然语言取得账号内课程原始资料；先交付 MGM3782 A2 完整资料包，并让考勤复用共享读取和教学日历。

**Architecture:** 既有 Node Moodle 树新增 HTTP/AJAX/REST adapter；Python MCP 编排复用 Core 单写者、spool、jobs、private blobs 和文件交付。逐面替换旧 browser collector，不先删旧功能。

**Tech Stack:** 现有 Node ESM / Playwright（只认证及例外）、Python / SQLite Core / 兼容 PostgreSQL。HTTP 用 Node fetch 和维护 cookie 属性的 jar；HTML 用 DOM parser，不能用单个正则解析嵌套 rubric。仅按实际 runtime 选定兼容的 cookie/HTML 小依赖并锁版本，不引入通用 agent 框架。

**Spec:** [DESIGN.md](DESIGN.md)。权限和基线见 [CONTROL.md](CONTROL.md)。

## Global Constraints

- 保留 #149 和旧 ID；Core 单写者；普通下载默认 100 MiB/文件、512 MiB/包，超限显式报告。
- `CALENDAR_AUTO_CORRECT=false`；未知日历不推周次；后台降频不妨碍显式历史读取。
- 无生产写入、部署、重启、真实外发授权；私有材料不入 Git；不修改运行时模型或人物记忆。
- 五个新工具与旧 `get_moodle_assignments` / `get_attendance` 并存。新工具使用现有响应 envelope；空、未知和不可用不得混用。
- 官方/第三方函数仅是候选；没有真实登录态不能通过 live gate。失败 fixture、环境错误和跳过必须分项报告。

## Review Focus

1. 同课程跨学期、A2 多部分或 cmid/instance ID 混淆：G2/G3 必须拒绝静默选错。
2. 原 URL 未变但 rubric/外部文件变了：G3/G5 必须更新证据，不受父页面 fingerprint 短路。
3. 200 登录页、跨域重定向、cookie 属性丢失：G1 必须正确分类且不泄露凭据。
4. 日历改变、无课日、来源冲突：GC/G5 不把未知当 holiday，不复活真正替换掉的原件。
5. 多页部分失败、Core 停机、旧 job 晚到：G2/G4/G5 不误报完整、不推进失败游标、不覆盖新结果。

## Build DAG 与 ownership

```text
G0 契约/现状确认
 ├─ G1 auth/transport ── G2 catalog/content ── G3 assignment/files
 ├─ GC calendar ──────────────────────────┐
 ├─ GD test/deploy isolation              │
 └─ G4 Core/MCP（先 fake，后真实接线）     │
G1 + G2 + GC ── G5 attendance/change ──────┤
G3 + G4 + G5 + GD ── G6 integrated acceptance
```

G2/G3 可在 G0 契约的 fake 上先写 parser 测试，不把 fake 结果当 Monash 已实测。共享 `contracts.mjs`、Core registry/schema/store/server、package-lock、compose/部署脚本和计划状态各有一个 owner；总控分配及交接，不同 worker 不共同改这些文件。

| 包 | 可写范围 | 默认 owner |
|---|---|---|
| G0 | 本目录；`attendance/moodle/gateway/contracts.mjs`、`fixtures/contracts/` | controller |
| G1 | `gateway/auth.mjs`、`transport.mjs`、`cli.mjs`、对应 tests；Moodle package/lock | transport |
| G2 | `gateway/catalog.mjs`、`content.mjs`、对应 tests/fixtures | content |
| G3 | `gateway/assignment.mjs`、`files.mjs`、对应 tests/fixtures | bundle |
| GC | `attendance/moodle/calendar.mjs`；helper/watch/capture 的日历接线；extractor 日历/回拨相关 tests | calendar |
| GD | `attendance/deploy/deploy.sh`、`test-isolated.sh`、部署脚本 tests | release |
| G4 | `adapters/moodle_gateway/`、`core/assisthub_core/tools/moodle_gateway.py`、`core/tests/test_moodle_gateway.py` | integration |
| G5 | `gateway/changes.mjs`；collector/watch/capture/lean_mapping 的 transport 接线和 tests | collector |
| G6 | 只读验收与一份交付记录；产品修复另分 Repair Wave | acceptance |

G4 所需 Core shared files 由 controller 独占；G5 修改 GC 已动过的 watcher/capture 前必须完成 ownership 交接。G6 的 compose/Dockerfile/Hermes 配置接线由 controller 完成，不由只读验收者改产品代码。

## G0：固定现状、接口与真实探测范围

先读最新 main 与 #149 差异，以及现行 `attendance/README.md`、collector/watch/capture/helpers、extractor 的 pipeline/query/calendar provider、deploy.sh、Core contracts/jobs/tools 和既有原件 publisher。列出真实部署入口与待核部分，不把 `vps/` 快照当现行源。

统一 gateway v1 JSON shape：`ObjectRef`、`EvidenceRef`、`TeachingCalendar`、`Bundle` 使用 DESIGN 的字段；添加 `GatewayResult={protocol_version,request_id,outcome,data,coverage_gaps,evidence,error}`，outcome 为 `ok/partial/empty/login_required/denied/unavailable`。这是 adapter 内部协议，不改 Core envelope。Python 对缺口映射成 `unknown`，不可用映射成 `unavailable`。

- [ ] 先写拒绝未知 protocol、缺 request_id、混用 cmid 与 instance ID 的契约测试；确认 RED。
- [ ] 用同一脱敏 JSON fixture 驱动 Node/Python 两端，校验字段与 null 语义后 GREEN；提交契约。
- [ ] 真实探测只跑已知页面/只读函数：身份、课程索引、一个作业、一个论坛、一个文件、rubric 和 updates。记录 outcome、来源与时间；没有登录态填 unverified，不改成 unsupported。
- [ ] 把能力清单放在本项目一份报告的表格里，不生成重复调研系统。核查第三方 LICENSE 和实际可调用路径，不复制受限代码。

交付：已定接口和 capability mapping。Monash live 缺口不阻止契约与离线工作，但阻止切换和 live 宣称。

## G1：会话与轻量传输

接口：`createTransport({authStateRef,baseUrl,policy})` 返回 `read(route,args)`、`ajax(calls)`、`rest(name,args)`；每项返回 GatewayResult。`bootstrap` 只产私有 authStateRef，stdout 不输出 cookie/token。CLI 从 stdin 收 `{protocol_version,request_id,operation,params}`，operation 白名单为 probe/catalog/read/bundle/changes；unknown operation 拒绝。

- [ ] `gateway/tests/transport.test.mjs` 先测 200 登录 HTML、batch 单项 denied、invalidsesskey、301/302/303/307/308、跨域 cookie、过期和账号错配。关键断言：`result.outcome === 'login_required'`，且错误响应不产生 `empty`。
- [ ] `node --test attendance/moodle/gateway/tests/transport.test.mjs` 确认 RED；再实现每个响应独立错误分类、凭据作用域、超时、有限重试和脱敏。
- [ ] 只对同一 origin 注入相符 cookie；最大重定向 5；普通请求 timeout 30 秒；429 尊重 Retry-After，网络/5xx 最多再试两次，权限/认证失败不循环重试。下载流另有明确大小和空闲超时。
- [ ] GREEN 后测试 bootstrap→退出 browser→普通 HTTP，真实会话仅在已授权环境执行；记录所用账号的匿名标识，不保存私密内容到 fixture。按逻辑组提交。

## G2：目录、原文与别名解析

接口：`listCatalog(transport,scope,cursor)`、`readObject(transport,ObjectRef)`、`resolveReference(catalog,query,scope)`；返回 GatewayResult，所有资源保留原始 ID 和来源。Page/Book/Folder/URL/forum reader 在 `content.mjs` 中按 type 分派。

- [ ] `gateway/tests/catalog.test.mjs` 构造两页目录、折叠 section、嵌套 folder、同码不同学期、A2 Part A/B、同域子目录、失败第二页；断言缺页时 `outcome==='partial'` 且不能标 complete。
- [ ] RED 后实现分页、结构关系与 parser。禁止“前三个论坛/前十个链接”静默截断；预算触顶返回剩余范围。A2 多义返回 candidates。
- [ ] `gateway/tests/content.test.mjs` 测 Page/Book 多章、帖子附件、未知 module、相对链接与外链 handoff；html/text/evidence 分开，保留原文表格结构。
- [ ] 两组 GREEN；拿 G1 接线跑跨边界测试后提交。真实课程抽样必须与相同时间的浏览器可见目录核对，不根据链接数量推定完整。

## G3：完整 Assignment Bundle 与原件

接口：`buildAssignmentBundle(transport,catalog,assignmentRef,{freshness,includePersonal})`、`fetchAsset(transport,assetRef,limits)`。前者返回 DESIGN 的 Bundle，后者只写宿主私有 staging 并返回证据引用；模型不能传任意本地路径。

- [ ] `gateway/tests/assignment.test.mjs` 先造 synthetic A2：正文、两份附件、一个完整四级 rubric、另一个 section 中的说明、老师修改通知、一个拒绝访问的外链；断言原文保留、两个附件 hash 相符、rubric 不截断、missing_items 非空且 complete=false。
- [ ] RED 后实现原文/附件/rubric/关联通知的有界遍历。rubric 用 DOM 结构，不把 No submission 等等级说明误当提交状态；附件 rubric 与 HTML rubric 均保留。
- [ ] `gateway/tests/files.test.mjs` 测 HTML 伪 PDF、同名文件、路径穿越、大小超限、同 URL 内容替换、部分下载失败和外链带 token；不得输出 auth URL 或错误“官方原件”。
- [ ] GREEN 后生成私有 manifest + originals + derived 的包，检查 manifest 对得上真实字节。不生成虚构作业文件名作验收证据；提交。

## GC：统一日历与可恢复调度

接口：`loadTeachingCalendar(period)` 经现有只读数据访问取得规范日历；`weekFor(date,calendar)` 在 Node/Python 以同一 fixture 定义。`calendar_revision` 随日历数据变化，缓存键必须包含它。provider 对接文件经 G0 定位后由本包独占，不新建硬编码日历表。

- [ ] Node `attendance/moodle/calendar.test.mjs` 与 Python `attendance/extractor/tests/test_calendar_consistency.py` 共用 synthetic JSON：2026-09-20 week8，9/21至27 明确 break 时 week=null，9/28 和 10/03 week9，10/05 week10；缺失覆盖也返回 null 但 reason=unknown，不叫 holiday。
- [ ] RED 后替换 helper/watch/capture 的除以七逻辑。提取/查询和 collector 使用同一 revision；冲突产生提案，不写全局日历。
- [ ] 保留并运行 #149 的 `test_past_week_skip_is_requeued_when_the_calendar_moves_back`；新增二次运行不重复、仍过去不恢复、真正新版本 superseded 不复活、历史按需读取不受 past_week gate 阻止。
- [ ] Node/Python GREEN；数据库测试按 GD 隔离入口执行。不更改线上日历、不写秘秘长期记忆。提交独立可回滚修复。

## GD：测试隔离和部署防误操作

`attendance/deploy/deploy.sh` 的旧默认 host/port 改为显式宿主配置；缺失时在任何 SSH 前失败，不能简单换成另一台硬编码 IP。`release` 保持明确生产动作，不供测试复用。新增 `test-isolated.sh`，只对指定 test checkout 和唯一临时 schema 工作。

- [ ] `attendance/deploy/tests/test_isolation.py` 用 fake ssh：缺 host/port 时调用数为 0；隔离测试命令不含生产 current 切换/服务重启/生产 migration；缺 fixture 时在连接数据库前失败。
- [ ] RED 后实现预检、git archive 打包（不打入 macOS `._*`）、fixtures 清单校验、唯一 schema/search_path、失败清理和运行前后 current 对比。归档必须包含 `moodle/fixtures/hash_fixture.json`。
- [ ] GREEN 后，在经授权的测试数据库执行完整受影响 suite。临时 schema 使用生产 DB 也属于有写入的测试，未经授权不执行；本地临时 Postgres 优先。不能通过跳过关键 DB 测试关闭 gate。

## G4：Core 持久化、自然语言工具和交付

新增 `adapters/moodle_gateway/{__init__.py,node_client.py,service.py,mcp_server.py,tests/}`；Core 新文件 `tools/moodle_gateway.py`。controller 独占修改 `contracts.py`、`store.py`、`server.py`、`tools/registry.py`、工具 allowlist 和实际 schema；迁移编号按最新 main 分配，不预占“17”。

`node_client.call(operation,params)` 调 G0 JSONL 协议；五个工具的参数用 scope/query/object_ref/bundle_ref/freshness，不允许 raw Cookie、host、chat_id、绝对文件目录。读取目录与缓存走 Core，远程 I/O 在事务外完成，必要时使用已有 jobs。

- [ ] `adapters/moodle_gateway/tests/test_gateway.py` 用 fake node/publisher 测五工具、跨账号拒绝、未知 bundle、未授权目的地、私有文件路由、部分结果不报完整、缓存不冒充当前。
- [ ] `core/tests/test_moodle_gateway.py` 先测同 snapshot 二次 ingest 不重复、旧 attempt 晚到不能覆盖、Core 停机后 spool 重放、原始附件 blob hash 与 receipt readback、旧 assignment ID 和既有任务不变。
- [ ] RED 后以共享 source envelope 存 metadata/证据与 rebuildable 索引。不要给 adapter 打开 core.db；blob 路径只能经现有受控接口。
- [ ] GREEN 后真实 Node→spool→Core→MCP→本地原件包交叉测试。Hermes 只解释和选工具，不默认把课程导入“只读用户喂书”的独立学习记忆。
- [ ] 文件交付复用现有 publisher，核对 host-bound identity/chat 和下载字节；真实 Lark 外发另等授权。提交。

## G5：旧功能迁移与更新正确性

新增 `gateway/changes.mjs`，接口 `detectChanges(transport,scope,checkpoint)`；collector 和 attendance watcher 复用 G1/G2。GC 完成后交接 watcher/capture 写权。

- [ ] `gateway/tests/changes.test.mjs` 测无变化零 page navigation、batch 部分失败、spool EACCES、漏页、游标重叠、同 URL 新文件、父课程未变但外部文档更新；失败 scope checkpoint 必须不变。
- [ ] `attendance/moodle/gateway/tests/compatibility.test.mjs` 测旧 assignment ID、90 秒 watcher 策略、帖子和资产版本逻辑、calendar revision invalidation、#149 保持；unknown calendar 不得永久跳过。
- [ ] RED 后接入轻量 change detection、每日目录复核、强制刷新请求、独立附件复核；content hash 排除抓取时间等非内容字段。保留旧 collector feature flag 为可回滚路径。
- [ ] GREEN 后新旧路径 shadow 对比只允许一条写生产业务状态；shadow 用独立 spool/临时 schema，禁止双写造成通知/任务重复。提交。

## G6：集成、发布候选与本地接管

controller 接入 Docker 构建与部署归档的 gateway 全目录，以及 Hermes MCP 配置样例；不自动重启现行容器。先确认现有 `deploy.sh` 的逐文件复制不会漏新目录，私有 auth mount 权限与 source copy 同步规则正确。

- [ ] 固定 RC commit；按 [ACCEPTANCE](ACCEPTANCE.md) 跑可独立节点。修复包只使受影响节点失效，保留证据实际基线。
- [ ] 首个 live read 用 MGM3782 A2；缺登录或无授权只阻塞 live 节点，代码照常集成到 CODE_VERIFIED。
- [ ] 把浏览器基准和 HTTP 路径在相同对象集、缓存条件下各测至少三次；列请求数、导航数、wall time、RSS、失败/缺项。不能用“分配内存上限”冒充实测消耗。
- [ ] 交付一个简短报告；给部署候选、回滚开关、需要的具体授权。没有现场部署证据不填 DEPLOYED，未拿到文件不填 bundle complete。
