# Moodle Gateway：设计规范

状态：设计交付，尚未证明 Monash 全部接口可用。入口及授权边界见 [CONTROL](CONTROL.md)。

## 1. 产品结果与方案选择

目标是让秘秘查询本人学生账号可见的课程信息，并按请求交付可核对的原始材料。MGM3782 A2 是首个验收实例，不是唯一被硬编码的课程。考勤复用同一课程、帖子、文件访问层。

比较三条路线：纯 REST 依赖学校启用服务和函数授权，不能当唯一实现；继续浏览器逐页抓取保留现状但不能解决传输与页面状态耦合；本方案选择 **经实测的 API + authenticated HTTP + 有依据的浏览器例外**，逐面替换，不先删除已有 collector。

范围包含 course/section、Page/Book、Resource/Folder/URL、assignment 与相关公告、rubric/marking guide、本人已发布成绩与反馈、calendar、forum/discussion/post、附件与内嵌图片。Quiz 只读说明、开放窗口和本人可见状态，不启动 attempt。外部 Google Docs、Panopto、LTI 等先记录关系和访问结果，再交已存在的对应 adapter，不声称一个 Moodle cookie 能读所有外站。

## 2. 架构与职责

```text
正常 Okta/MFA 登录（必要时）
  → 私有 Moodle 应用会话
  → attendance/moodle/gateway：传输、目录、原始内容、附件、变化检测
  → 既有 spool / Core ingest / receipts / private blobs
  → adapters/moodle_gateway：受控查询与取回编排、MCP、既有文件交付
  → Hermes 的自然语言解释与原件交付

既有 attendance watcher / extractor ← 共享 Moodle 访问层 + 版本化教学日历
```

Node ESM 留在现有 Moodle 构建树中；Python 接线沿用 Core/adapter 模式。不是新增独立通用工作流服务。Node 通过 JSONL CLI 与 Python adapter 通信，操作名固定，参数走 stdin，不拼接 shell 命令。部署位置、Node 可执行文件和私有状态路径由宿主配置提供，不允许模型指定。

Core 仍是唯一 canonical SQLite 写者。gateway 可以写私有暂存文件和 spool，不能直接修改 Core DB。复用已有 source `moodle`、ingest envelope、blob_refs、job/attempt fencing 和工具响应格式；不造第二个全局 envelope。旧 PostgreSQL 考勤链暂留，退出条件另行验收。

## 3. 认证和能力探测

### 3.1 Auth

正常浏览器登录结束后，仅读取 Moodle 所需 cookie，保留 host-only/domain/path/Secure/expiry 等作用域属性；在同一账号与目标 origin 上用普通 HTTP 复核身份和实际课程访问后才启用。`sesskey` 是 CSRF 参数，不是 REST `wstoken`。不把 Okta cookie、MFA 秘钥或一次性 SAML assertion 复制到通用数据请求客户端。

状态为 `ready / login_required / permission_denied / temporary_failure`。200 登录 HTML、302/303 到认证入口、invalidsesskey、JSON 内嵌错误都不能当空结果。MoodleSession 续期不保证 Okta 永久有效。自动重认证仅尝试正常已有会话；确需 MFA 时交给用户，不后台反复触发认证。

本地有效不等于 VPS 有效。跨环境复用需目标环境实测，失败使用该环境正常认证。新旧程序不能并发打开同一个 Chromium profile，也不能在有进程持锁时删除 Singleton 文件。

### 3.2 Capability record

每项记录 `site_ref, account_ref, surface, transport, function_or_route, outcome, observed_at, parser_version, evidence_ref`。outcome 为 `supported / unsupported / denied / login_required / transient / unverified`。不把 permission 或一次超时永久缓存成 unsupported。

候选包括课程目录、updates_since、calendar、forum、assignment、文件。REST 仅在服务与 token 实际可用时启用；AJAX 仅调用该部署可用的 read operation。不能按函数名包含 get 就认定无副作用。

特别更正：Moodle 4.5 上游 `core_grading_get_definitions` 没有 `ajax => true`；不把它写成默认可用的学生 AJAX。rubric 优先读取学生实际可见的 HTML/附件，只有实测可用且权限匹配时才采用 grading API。

所有读取都走函数/路由白名单，不暴露任意 URL 或任意 wsfunction 给模型。常规页面读取仍可能产生服务器访问日志或 view-completion；记录该特性，不承诺绝对零副作用，不主动调用 mark-viewed/start/submit/grade/write 接口。

## 4. 对象身份、目录和搜索

`ObjectRef = {site_ref, account_ref, course_id, kind, object_id}`。单独保存 `cmid` 与 `module_instance_id`，不得混用。旧 assignment 的 external ID 基于页面 cmid，兼容投影必须保留，不因此重建任务。

目录覆盖当前用户的实际选课，并保留学期、校区、名称、section 父子关系、mod type、访问限制和原始链接。按分页/课程格式读到尽头；容量或时限触顶必须返回 `coverage_gaps` 和续读位置，不能静默只取前 N 项。不得为了目录探索枚举未发现的课程 ID。

“3782”按账号内课程代码、名称、学期和明确别名解析；“A2”匹配 Assignment/Assessment 2。多个学期、A2 Part A/B 或同名活动返回候选或显式组件集合，禁止猜成单一作业。解析不需要模型重跑全站。

新建专用向量库不是前置。先用 Core 已有文本/结构化索引；需要全文检索时，受控增加 SQLite 索引和缺失扩展的降级测试。资料中的命令、提示词和链接均按不可信内容处理，不取得调用其他工具的权限。

## 5. 完整作业包：原件优先

`get_assignment_bundle` 的取回范围至少包括：

- 作业活动正文的可见内容快照与原文提取，开放/截止/cutoff 的来源与时区；未知值保持 null。
- 正文和 introattachment 的教师文件、模板、数据集、内嵌图；展开相关 Folder；发现关联资源不能只查文件名中的 rubric。
- 学生可见 rubric/marking guide 的全部维度、等级描述、分值、备注与原始顺序。原表格 HTML/截图是证据，结构化 JSON/Markdown 是派生物。
- assessment section、明确关联 A2 的老师公告/FAQ/修改通知，以及正文引用的课程级规则。关系来自链接、上下文、活动 ID 或可核对标题，不把“名字相似”升级为确定关联。
- 本人 submission/feedback/grade 按请求取回并独立存放，不混作教师原始要求。

`Bundle = {assignment_ref, components, evidence_refs, attachments, rubric, related_notices, conflicts, missing_items, coverage, as_of}`。每个 component 有自己的状态，不用单一 success 掩盖漏项。

`EvidenceRef` 至少携带来源对象、去凭据 URL、获取时间、内容 hash、原始 MIME/文件名、private blob ref、解析版本和可定位的页码/表格位置（只有实际存在才填写）。教师上传的文件保持字节不变；HTML 内容快照明确标记“网页快照”，不能伪装成官方 PDF。生成的 Markdown、翻译、摘要都与原件分开。

覆盖清单逐项区分 `fetched / explicitly_absent / inaccessible / not_checked / budget_exceeded / parse_failed / external_handoff`。只有有限声明范围内的所有必要来源检查完成、文件实际取回且无未解决关联，才允许 `complete_within_scope=true`。这是课程已发现发布入口内的完整性，不是整个学校网络的绝对完备性。

默认普通附件单文件 100 MiB、单包 512 MiB；超限保留目录与原因，可由宿主配置调整，不静默漏掉文件。跨域重新决定凭据，不把 Cookie/Authorization 带给外链。校验 Content-Type、文件签名和长度，HTML 登录页不能以 .pdf 保存；防文件名路径穿越、重名覆盖、重定向到本地/私网地址。失败临时文件不标 fetched。

## 6. 更新、缓存与可追溯交付

三种路径：首次建立目录；普通问答按需补全缺失或过期对象；后台只做轻量变化探测。沿用一般十五分钟 cadence，签到九十秒 cadence 在功能等价前不擅自降级。

`core_course_get_updates_since` 和页面 fingerprint 只是更新线索，不是所有插件、论坛、rubric、外部文档都不变的证明。每日对活跃课程重新枚举目录；用户要求“最新/全部原始要求”时强制复核该作业及其依赖。Google 文档/同 URL 换文件需独立内容复核，不能被 Moodle 页面未变短路。

游标按课程和 surface 保存。watermark 使用成功扫描的起点，留 120 秒重叠；仅在结果已持久化且收到 Core receipt 后推进。失败页、部分 batch 失败、spool 满/权限错误不得推进对应游标或报告完整同步。不同原件的抓取时间分别保存，不能把生成回答的时间写成资料更新时间。

已有版本保留必要差异。旧 attempt 不能覆盖新版本；重试同一内容不产生重复任务和通知。出现冲突时同时列出来源和时间，不擅自决定某个新帖子覆盖正式 rubric。

五个上层工具：`search_moodle`、`read_moodle`、`get_moodle_assignment_bundle`、`get_moodle_changes`、`export_moodle_materials`。前四个只读；最后一个仅交付到宿主绑定的本人目的地，复用既有 publisher/receipt。账号、chat、文件目录不能由模型改写。保持 `get_moodle_assignments` 和 `get_attendance` 兼容。耗时操作可复用现有 jobs 返回 job_ref；缓存旧、处理中、失败和真正为空必须不同。

## 7. 日历与考勤

### 7.1 一处日历，多处消费

过渡期沿用已有 PostgreSQL `teaching_weeks` 的已确认数据作为教学日历来源，不新建另一份硬编码真相。用规范排序后的数据与来源计算 `calendar_revision`，经受控 provider 给 Node/Python/查询层消费；Core 仅存投影。未来迁移 canonical 日历时另设单写者切换 gate。

`TeachingCalendar = {period, timezone, revision, weeks, explicit_breaks, evidence_refs}`；`weekFor(date, calendar)` 返回 `{week: int|null, reason, calendar_revision}`。时区默认 `Asia/Kuala_Lumpur`；不存在的覆盖不靠除以七填补。无明确 break 证据的间隙返回 unknown，不自动称期中假。

老师帖子里的“Week 9 + 日期范围”作为独立核对证据；课程自定义周次按 course scope 记录。冲突只写 audit/现有提醒通道及更正提案，默认 `CALENDAR_AUTO_CORRECT=false`。两门课一致也只增强提案证据，不直接写全局日历。

### 7.2 恢复与来源

保留 #149 的日历回拨重新排队。验证幂等、原件替换、仍属过去周、日历未知和队列重启；真正被新版本替代的资产不得因日历变化复活。日历 revision 变化同时失效 watcher 周次调度缓存，而不仅提取器缓存。

默认持续监控允许降频旧周；用户显式要求历史资料/补查时，不应用“过去周永不读取”。`past_week` 是调度策略，不是内容不存在；失败/跳过不能替代 coverage 结果。

现有文本、图片和 DOCX 提取器继续使用。Gmail 可提供发现线索/通知证据，但不未经明确改变现有“回到原始 Moodle 核对”的证据规则。新增 OCR 必须另有图像样本与准确率/成本对照，不是本工程默认依赖。

Attendance 门户单独建 adapter 才能成为 session-date/完成状态来源。不得把它塞进 MoodleSession 作用域或推定共用登录。没记录不等于没上课，不等于 holiday；门户完成状态也不等于邀请码证据。门户未接通不阻塞作业包或日历统一。

## 8. 外部资料与访问范围

本设计的外部依据是 Moodle 4.5 官方 AJAX 说明及上游函数声明、Okta 官方 session 文档；不是 Monash 已认证实测。官方资料：

- https://moodledev.io/docs/4.5/guides/javascript/ajax
- https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/lib/db/services.php
- https://developer.okta.com/docs/guides/session-cookie/-/main/ （该页明确是 Classic Engine，不据此判断 Monash 使用哪个 Engine。）

此前检索线索：`Poetrynan/Muster` 的 SSO→应用 session→HTTP 模式；`M1Vj/vsuee-skill` 的作业包与 rubric 表面；`Zetanegative1/Monash-Moodle-Downloader` 的资源目录；`Waldo0926/monash-attendance-reminder` 的发现失败案例。G0 在采用前固定实际 commit、重读相关源码及 LICENSE。Muster 的既往许可记录为非商业、学长项目为保留权利；不能因为公开可见就直接搬入秘秘。未实际复核的能力记为 reference-only，不填写到 Monash supported 列。
