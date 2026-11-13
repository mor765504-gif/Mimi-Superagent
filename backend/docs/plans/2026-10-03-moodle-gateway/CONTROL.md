# Moodle Gateway：总控入口

日期：2026-10-03。状态：DESIGN_READY，工程指导已准备；不表示代码完成、真实接口已验证或生产已部署。

## 任务与权限

用户要的是完整的学生侧 Moodle 数据入口：自然语言询问课程信息、取得作业全部原始要求、附件和 rubric；考勤是它的消费者，不是它的架构中心。首个端到端验收句：**“把 MGM3782 A2 的全部原始要求、附件和 rubric 给我。”**

本轮只发布工程指导。收到使用本入口的施工指令后，可进行仓库内实现、隔离测试和 PR 集成；不因此获得 VPS 部署、服务重启、生产数据库变更、登录凭据修改或真实外发授权。无可用登录态时，继续离线实现并精确标出 live gate，不能声称已接通 Monash。

必读顺序：[根 AGENTS](../../../AGENTS.md#ownership-implementation-and-integration) → `docs/architecture/LEAN_CORE.md` → 本文件 → [DESIGN](DESIGN.md) → [IMPLEMENTATION](IMPLEMENTATION.md) → [ACCEPTANCE](ACCEPTANCE.md)。最新队列仍是 `docs/program/NEXT.md`；本目录只规定这个项目，不建立第二个全局队列。

## 已核查基线与纠错

- 仓库基线：`37192fd4761597b9be4b676ff286cc159a8c8866`，PR #149 已合并。保留 `requeue_no_longer_past_week` 及其数据库回归。上线 release 的说法来自用户交接；本次未登录 VPS 核实。
- 现行采集源是 `attendance/moodle/`，不是 `vps/opt-assisthub/moodle/` 历史副本。后者不得作为改造基线。
- 当前 `attendance_helpers.mjs::currentTeachingWeek` 仍使用首周日期除以七；提取/查询侧使用 `teaching_weeks`。#149 只修被跳过资产的恢复，不等于已统一日历。
- #149 报告 VPS 63 项中 62 项通过，另一项因缺 fixture 出错。这是 TEST_HARNESS 缺口，不是完整 PASS；本工程需带齐 fixture 重跑相关 gate。
- `attendance/deploy/deploy.sh` 仍有旧主机/端口默认值；`release` 会切换 `current`，`db-test` 使用当前 release。隔离测试不能先跑 release，更不能跑 all。
- Attendance 门户提供的日期不等于教学周；空列表不能证明期中假；两个课程一致也不能自动改全校日历。默认只产生冲突报告和更正提案，保留已确认日历。
- 不把取不到码归因为缺 OCR。现有文本、图片、DOCX 和视觉提取链必须保留。今天的已报告根因与图像通道缺失无关。

## 固定决策

1. 采用渐进替换：在既有 Node 采集树中建立共享 HTTP/AJAX/可用 REST 访问层，沿用 Python Core/MCP 接线；不重写成 Tauri 或新平台。
2. Okta 是交互认证边界；HTTP 数据面只持有必要的 Moodle 应用会话。浏览器不承担稳态逐页采集。
3. 元数据可广泛索引，原文/附件按需取回并保留必要快照。不是每十五分钟镜像全部课程视频和所有历史内容。
4. 保留 Core 单写者、既有 spool/receipt、旧 assignment ID、考勤 PostgreSQL 兼容路径及 #149。新旧采集器不得同时产生重复业务效果。
5. G0 测绘中，第三方示例和 Moodle 上游源码只构成候选能力；Monash 实测失败必须按 auth、permission、unsupported、transient、parse 分开。
6. 第一个可用版本包含完整作业包与可审计覆盖清单。不能只交 deadline API、签到修复或只有摘要的聊天工具。
7. Attendance 门户独立可选接入，不是 Moodle Gateway 或日历修复的前置。默认不扩展 Ed、不新增 OCR、不加入提交作业/签到动作。

## 总控执行

本项目纳入[秘秘能力扩张工程](../2026-10-03-mimi-expansion/CONTROL.md)。按用户新决定，组合工程采用C0总控脑 → C1数据/校园分总控 → Sol High workers；一名事件驱动Luna High监工，RC阶段用临时Luna High并行验收。共享Core注册/迁移/配置写权归C0下I0，原G4负责专用工具与adapter。此段仅替换工程组织与共享owner，不改变本目录的Moodle技术契约、权限、G0–G6/GC/GD或A0–A9；也不改变产品运行时delegation。worker不合并、不越界。

G0 固定契约后，GC 日历、GD 部署测试隔离、G1 transport、G4 Core/MCP 可按依赖并行；G2/G3 通过 fake port 开发，必须在真实 transport 接线后跨边界验收。新发现只更新受影响契约，不把总控变成第二个逐文件施工者。

同一失败两轮没有新证据即 BLOCKED，仅停止受影响节点；验收仍记 FAIL 并写明未执行原因。测试失败先区分 PRODUCT_DEFECT / TEST_HARNESS / ENVIRONMENT / EXTERNAL_TRANSIENT / STALE_STATE，不靠改断言“变绿”。

## 交付分层

`DESIGN_READY → CODE_VERIFIED → LIVE_READ_VERIFIED → DELIVERY_VERIFIED → DEPLOYED`。

每层都要独立证据。交付报告只需：commit/PR、完成范围、真实测过的命令与结果、原始资料包覆盖清单、缺口、回滚。私有页面、课程文件、HAR、cookie、会话和临时故障结论均不写入 Git 或长期人物记忆。

进入施工时读取最新 main，比较它与上述基线的相关变化。禁止 reset 回本基线；共享文件有新工作时只协调相关路径。
