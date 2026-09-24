# 板块：签到 / Moodle

冻结基线 `freeze/2026-09-23` = `febb55b`。本板块分支 `area/attendance`，本地 worktree `.worktrees/attendance`。
负责路径：`attendance/`（`moodle/ extractor/ api/ migrations/ deploy/ docs/`）。组件细节见 `attendance/README.md`。

## 已实现功能

- **采集**：`assisthub-moodle` 容器里维持一个 Playwright 会话。每 15 分钟全量同步课程和作业；签到帖每 90±15 秒检查一次；抓取帖子原文、表格、链接和图片，Gmail 不作为事实来源。
- **识别**：`assisthub-attendance-extract` 每分钟跑一次。文本走解析器，不调模型；图片先过「读图闸门」，同图已读、上周及更早、本帖正文已给出我的签到码这三种情况直接跳过，不调模型（规则见 `attendance/README.md`）；图片用 DeepSeek 做两次独立识别，对上才采用，对不上再加一次裁决；链接里的 Google Doc 导出为 DOCX，按文档顺序把「Week N」标题和后面的图片对上。`validate.py` 做字符不确定性检查和周次与日期交叉校验，通过的才写入 `attendance_codes`。
- **状态语义**：`not_published` / `candidate_found` / `resource_unreadable` / `extraction_ambiguous` / `group_unknown` / `code_verified`。读不到的资源不等于没有签到码；识别有歧义时不会当作你的签到码显示；分组对不上时列出全部候选，不去猜。
- **查询**：`get_my_attendance_codes(week)` 是确定性查询，0 次模型调用。它经旧 API `/v1/attendance` 对外提供；Core 的 `get_attendance` 和早报里的签到也走这条路径。
- **进 Core**：`moodle/lean_spool.mjs` 写入 spool，再由 drain 送进 Core（见 ingest 板块）。Core 用已验证的签到码生成课程并推断课表（见 core 板块）。

## 运行状态（来源：`docs/SERVER_STATE.md`，2026-09-22/23 记录，本次未重新观测）

- `assisthub-moodle`（docker）healthy，spool 开启，内存上限 1 GiB，2026-09-22 被 OOM 杀过一次。
- `assisthub-attendance-extract.timer` active，2026-09-24 23:21 +08 起 release 为 `/opt/assisthub/attendance/releases/db89dac66751b0a1`（读图闸门 + 读不到的文档改为 30 分钟重试；回滚用 `bcc1ad20425412e7` / `f9e7f5c4934198a6`），同时写本地 PostgreSQL。
- MGW3681 的签到码 Google Doc 自 2026-09-23 11:50 起被 Google 以违反服务条款封禁（登录后显示违反条款，匿名访问要求登录），属于文档层面，与账号无关；第九周起 MGW3681 显示 resource_unreadable，需老师换发布方式。

## 与独立仓库的关系（本次核对）

`mor765504-gif/assisthub-attendance` 的三个分支（`main` baafa8e、`feat/attendance-realtime` af34bcd、`lean/spool` c3e2c6b）都已按原提交完整收进 monorepo 历史，生产 release c3e2c6b 也在其中。那边的 PR #1（realtime Phase A）仍是 OPEN，其代码已在 monorepo 里；是否关闭需另行批准。本地 `~/Documents/Codex/assisthub-attendance{,-rt,-spool}` 三个目录都是干净的，已全部推送。

## 工作记录

独立仓库时期：realtime Phase A（watcher、唤醒提示、每分钟识别）、lean/spool（写入 Core spool，文件权限 0640）。进入 monorepo：#8（带历史导入），改为按子目录部署。相关运维修复：#4（没有一次抓取成功时 watcher 判为失败）。

## 未完成 / 下一轮入口

- 签到码仍以旧 PostgreSQL 和旧 API 为事实来源；迁到 Core 或退役旧路径，按 NEXT 第 7 流的条件进行。
- Moodle 容器内存偏紧（发生过 OOM）。
- 学期或班级变化时要更新 `student_class_map`，并把新学期的教学周写入种子数据。

## 验证

`node --test moodle/`、`cd extractor && python3 -m unittest discover -s tests`（离线测试，数据库测试会跳过）、`deploy/deploy.sh db-test`（在 VPS 的一次性 schema 里跑）。本次整理只改文档，未跑测试。
