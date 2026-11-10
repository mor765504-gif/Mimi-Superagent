# 两仓目标：全账户项目归并

用户决定：2026-11-07，实验仓为 `mor765504-gif/assisthub`，发布仓为 `mor765504-gif/Mimi-Superagent`。
范围更正：用户随后明确说的是原来 **11 个仓库**，不是分支，也不限于 Mimi 主产品。Research OS、Jeon、媒体项目、其他应用与资料仓均纳入。
状态（2026-11-08）：九个私有来源的完整树及非 Git 讨论备份已保全，由 [PR462](https://github.com/mor765504-gif/assisthub/pull/462) 集成至实验仓。434 个历史引用的发布被 Actions 令牌缺少 workflow 写权限阻塞；完整恢复包已验证并续存至北京时间 2027-02-06 21:41:32。PR15 已合入原 release 候选，最终树已回收至本仓。旧仓未删除，main 合并状态以 PR462 实际结果为准。
取代关系：本页撤销上一版「Research OS、Jeon 不在归并范围内」的限制；不改写既有验收、运行账本或部署事实。

## 1. 最终只保留两个目标仓库

| 仓库 | 职责 |
|---|---|
| `mor765504-gif/assisthub` | 唯一私有实验、研发、资料与产品集成仓。原独立项目保留模块边界，但不再各自作为新的开发仓。 |
| `mor765504-gif/Mimi-Superagent` | 发布仓，只接收从实验仓固定版本提取、验证与脱敏后的发布候选、交付文档和产物。 |

日常方向固定为 `assisthub → Mimi-Superagent`。目前留在发布仓的 PR15 等开发成果须一次性回收至实验仓，不建立长期双向同步。

一个实验仓并不等于一个运行进程，也不意味着全部研究、模型数据和私人资料都进入秘秘发布包。发布范围继续由已有导出与隐私规则控制，不把实验仓全量历史公开。

## 2. 全量对象与拟定归属

2026-11-07 本轮连接器清单显示 12 个个人账户仓库：原 11 个，加新出现的 `2026-11-07-06-24-49`。后者 main `79d52f41078da55935374e62fd7d72184f52a3af` 中存在 `scripts/publish-github.sh`，不是空仓。清单计数不是完成回执。

| 原仓 | 实验仓内归属或处理 |
|---|---|
| `assisthub` | 保留为目标实验仓；现有代码、历史、工作引用不丢弃。 |
| `Mimi-Superagent` | 保留发布仓。PR15 组合先保全到 `incoming/mimi-product/`，经三方对齐后进入唯一产品目录。 |
| `mimi-ui-integration-lab` | 独有前端差量与历史先保全到 `incoming/mimi-ui-original/`，之后对齐唯一 `frontend/`，不维护第二套活跃前端。 |
| `research-agent-v2` | `research/research-os/` |
| `Jeon-version1` | `research/jeon/` |
| `asli-video-pipeline-workspace` | `projects/asli-video-pipeline/` |
| `video_analyse` | 公开仓库，按用户最后指令排除，保持原状。 |
| `freecast-ios` | `projects/freecast-ios/` |
| `codex-chatgpt-web` | 公开仓库，按用户最后指令排除，保持原状。 |
| `mimi-reports` | `materials/mimi-reports/` |
| `school-research-materials` | `materials/school-research/` |
| `2026-11-07-06-24-49` | `projects/publishing-helper/`，保留独有脚本。 |

这些目录已在本次 Git 候选中逐一核对来源 tree SHA。各项目的许可证、独立入口和依赖原样保留；目录保存、产品运行接线和旧仓退役分别验收。

个人账户这份 11/12 仓清单不包括 `Mimi-personal-agent/*` 组织账户。旧组织镜像已经退出新的产品开发权威；不能把个人清单误称为全组织资产盘点。组织镜像的唯一成果和引用也要保留，不能顺带删除。

## 3. 产品版本与三方对齐

已知待回收对象：

- PR15 最终 head `dcda9e111727855f9c5eefec82c3089a03d8217c`，2026-11-08 合入原 `release/mimi-rc-20261105` 为 `1dd86db66894ecabcd518be1e5cb1aac8d9fc462`；继承 PR12 `a8c5bd8a860888e3fa082d3178f9c6f9c534716f`。原迁移包仅含 `71411e03`，本次补齐两个诊断文件并验证整个子树等于最终来源 `b1ac3d61`。
- PR14 `ad62b7f1301fa96474c160a7e58d2188785d7311`，独立 MGRS 设计差量。
- PR16 `64175a1f0b83f0f5788068f36f0ae4d3be44ce83`，独立诊断校正文档。
- RC4 `4cd7e0c2` 为已有安装包证据对象，不等于 PR15 的包验收。

先以固定来源保全，再使用 `sources.lock.json` 的原始导入点做三方比较：backend `90d1adc2e885c0a6f62f27a57f31347ccaca0320`，frontend `bb351475eec57a0c4b0c72c74ff41acf2cf87722`。比较实验仓后续改动与 PR15 相应子树，禁止整树覆盖。PR14/PR16 独立处理，不能凭 PR 编号认为已进入 PR15。

旧部署、私有人格、会话、运行状态不随源码搬动。没有现场证明，不更新任何部署成功结论。没有因为本轮归仓而重新判定已接受的 UI26、Persona 或原生任务证据失效。

## 4. 执行入口与已验证范围

### 2026-11-08 恢复进展

原运行 [42321589319](https://github.com/mor765504-gif/assisthub/actions/runs/42321589319) 校验九个来源后失败，没有发布分支或 434 个归档引用。恢复时在目标对象库发现完整候选 `c09f0a9a7f4d0c238aff740e272384240274dfc8`，已以普通创建分支操作保全；九个子树逐一与原回执匹配，八个拟退役来源的 main 与原快照一致。

本次候选将 PR15 最终树更新至 `incoming/mimi-product`，非 Git 备份包含 187 个 PR、3 个 Issue、31 条评论。全部 Release、Review 与 inline review comment 列表为空。八个拟退役源的 273 次 Actions 运行只列出八个来源包，其元数据摘要与续存清单记录的原源 ZIP 一致。完整历史扫描未发现标准 LFS pointer；唯一历史 attendance gitlink 的目标已确认是原 main 祖先。

恢复运行 [42486157679](https://github.com/mor765504-gif/assisthub/actions/runs/42486157679) 的 bundle 与九个子树通过内容校验，14 个新备份的 API 身份、大小与保留期回读通过，随后普通原子推送被明确拒绝，分类为 `WORKFLOW_SCOPE_REQUIRED`。434 个归档 tag 和 PR15 附加 tag 均未发布；未弱化鉴权或改写原始历史。五个拟退役源的 Wiki、历史运行日志和外部消费者仍需核实。详见 [迁移回执](tools/repository_consolidation/receipts/private-only-20261107.json)、[恢复记录](docs/history/private-import-20261108/RECOVERY.md) 和 [非 Git 补录](docs/history/private-import-20261108/ACTIONS-SUPPLEMENT.md)。

### 原工具交付记录（2026-11-07，保留历史范围）

[迁移程序及说明](tools/repository_consolidation/README.md)和[精确清单](tools/repository_consolidation/repositories.json)提供一次性的 Git 保全与合仓候选构建入口。

它使用已有 GitHub 登录，在全新私有目录克隆镜像，保全全部镜像可见引用，把每个源 tree 导入指定路径，并校验子树 SHA；构建一个候选分支和一个完整 Git bundle。可选推送只针对私有 assisthub 的候选与命名空间标签，不改 main，不删旧仓，不恢复第三个自动同步目标。

本轮用隔离本地 Git 仓验证了路径拒绝、碰撞、二进制、符号链接、可执行位、未合并分支保全、bundle 及原主分支不动。**这不是用户真实 12 仓的迁移验证。** 实际执行前置检查因当前环境没有 GitHub CLI/跨仓 Git 登录而停止，未克隆用户仓库、未推送合仓候选。

程序不自动完成 backend/frontend 三方合并，也不将所有实验项目接进秘秘运行时。`incoming/` 保全、产品整合、发布验收是不同动作。

## 5. 旧仓退役与真实数量目标

用户目标是私有范围最终只保留两个仓库；公开的 `codex-chatgpt-web` 与 `video_analyse` 按最后指令保留。仅把旧仓设为 archived 只能得到两个活跃仓库，不能让仓库总数变为二。不能用“活跃仓只剩两个”冒充最终数量目标完成。

旧仓删除前需要核验：所有分支和 tag 的独有提交可恢复；Git LFS 实体和子模块已保全；Issues、PR/Review/评论、Release 附件、Wiki 等非 Git 数据已保存；部署、Pages、Actions、webhook、外部引用和现有工作区已切换；源仓冻结后无遗漏的新变更。Git clone/bundle 本身不覆盖这些对象。

迁移程序因此始终保留 `safe_to_delete_sources: false`，没有批量删除或归档实现。当前连接器没有仓库归档/删除接口，不能通过写文件或改引用伪装这些操作。

## 6. 继承的实际记录与边界

上一轮已将两个仓库角色写入 main，实验仓提交 `5a53ae87`，发布仓提交 `c42e23a7`。旧 `.github/workflows/org-sync.yml` 原样保存到 `docs/history/repository-consolidation-20261107/org-sync.yml`，不再作为自动发布目标运行。此次范围更正不撤销该决定。

上一轮只读库存运行 `42310932110` 记录实验仓 253 分支、44 开放 PR，包含临时审计分支；这是历史快照，不是本轮分支数量复查。现有 CI 跨仓凭据读取发布仓和前端仓返回 404 的记录，也不等于聊天连接器不能单文件读取它们。

本轮未删除仓库或原开发分支，未改变可见性、复制运行凭据或部署服务。Mimi PR15 已按最终检查结果合入既有 release 候选，旧实验仓一次性传输工作流移至历史目录，后续恢复使用固定备份与诊断。完整迁移完成情况以实际回执为准，不以规则文件或工具文件已经提交为准。

产品状态仍读 `docs/program/NEXT.md`、具名候选验收记录和实际部署回执；本页只维护本次仓库归并范围与入口。

