# 私有来源恢复记录（2026-11-08）

本记录补充原迁移回执，不创建产品验收或运行账本。九个命名空间源码目录和非 Git 讨论资料已形成可审阅的 Git 候选；完整历史引用的目标仓发布仍受权限阻塞，旧源仓保留。

## 已核实的对象

- 原失败运行：[42321589319](https://github.com/mor765504-gif/assisthub/actions/runs/42321589319)。原缓存与恢复包分别在北京时间 2026-11-14 09:01:40 和 09:21:16 到期。
- 原候选 `c09f0a9a7f4d0c238aff740e272384240274dfc8` 已以普通分支创建保存。九个来源子树与导出回执逐一匹配。
- 最终来源候选 `270eba1d3004d7d17da004a5e7f5935b604cb47d` 将 Mimi PR15 的产品树补至 `b1ac3d615f1d3fe6d7bb2cb226b484ba5ca37f6c`；其独立审阅见 `migration-review-270eba1d.json`。后续提交只补本文档、回执、审计资料及一次性传输入口清理，不改变九个来源树或既有产品运行代码。
- Mimi [PR15](https://github.com/mor765504-gif/Mimi-Superagent/pull/15) 已合入原 `release/mimi-rc-20261105`，merge commit `1dd86db66894ecabcd518be1e5cb1aac8d9fc462`。原 head 的精确序列化 commit 字节保存在 `pr15-dcda9e11.git-commit`，重新计算 Git 对象 SHA 为 `dcda9e111727855f9c5eefec82c3089a03d8217c`。Mimi 原仓和开发分支继续保留。

## 恢复执行与权限边界

恢复运行：[42486157679](https://github.com/mor765504-gif/assisthub/actions/runs/42486157679)，操作分支 `ops/private-import-recovery-20261108`，执行提交 `07d28f1a7c5ee12eaf99ca6baae3da4a0fefdf2e`。

原三个 ZIP 的哈希校验、恢复 bundle 的 `git fsck`、九子树及 434 个本地归档引用均通过验证；十四个续存工件已上传，其 API 身份、大小和保留期回读通过。随后使用原始 SHA 和原目标名称进行普通原子推送，GitHub 返回 workflow 权限拒绝，固定分类为 `WORKFLOW_SCOPE_REQUIRED`、`AUTHORIZATION_DENIED`、`REMOTE_REJECTED`。

期望远端对象为原候选分支及 434 个归档 tag，共 435 个。读回只有先前已创建的候选分支匹配，434 个 tag 均未发布，PR15 附加 tag 步骤跳过。原始诊断见 `diagnostics-42486157679.json`，独立读回摘要见 `recovery-result-summary.json`。本次已证明的拒绝原因不能冒充原失败运行未输出的完整根因。

后续必须使用正常获授权、对目标私有仓具有内容及 workflow 写权限的凭据完成原引用推送。Actions 默认 `GITHUB_TOKEN` 的相同重跑不会补出该权限。本次没有修改保护规则、扩大访问权限、重写历史、强制推送或以另一种引用结构规避拒绝。不要将凭据写进 Git、Issue、PR 或聊天。

## 备份与可恢复性

九个来源包、四个恢复 bundle 分片和一个元数据包共十四个 artifact 已上传；API 返回的身份、大小、未过期状态和保留期均已核对，大小均低于下载接口的 512 MiB 上限。原源 ZIP 和恢复 bundle 在上传前已校验；本次没有重新下载十四个新外层 artifact 做逐字节核验。诊断中的 `backups_verified` 表示上述 API 元数据核验。API 返回的实际到期时间为 **2027-02-06T13:41:32Z，即北京时间 2027-02-06 21:41:32**。这只是备份续存，不等于目标仓的全部历史引用已发布。

`backup-artifacts.json` 保存 artifact ID、大小、摘要与实际到期时间；`backup-manifest.json` 保存源包与分片校验关系；`archive-ref-map.json` 保存 434 个原归档引用及精确对象 SHA。原完整 bundle SHA256 为 `65e537d53cb1fd6d0da4e429753924c0466a9e00ffffda91b0cfcb3e7b7d17f1`。

对象扫描覆盖全部恢复引用可达的 280,731 个对象，其中检查了 55,437 个不超过 1 KiB 的 blob 和 99,695 个 tree。未发现标准 LFS pointer，也没有超过 50 MiB 的 blob。82 条历史 gitlink 都是同一个 `attendance` 目标 `baafa8e24e14338d472d33d980d1d6dd2441a1f6`；该目标是原 main `f091f631...` 的祖先，见 `attendance-ancestry.json`。不能将这些记录描述为 82 个未保存子模块。

八个拟退役源在本次采集时可见的 191 个 heads/tags 与原导出映射一致，见 `source-ref-comparison.json`。这次比较不冻结源仓；真正退役前仍须重新检查漂移。

## 非 Git 资料和剩余范围

`mimi-non-git-audit-20261108.zip` 保存 187 个 PR、3 个普通 Issue、31 条会话评论，SHA256 为 `7377fd9e4777c94caaefd166938e99e7c1352eb2ef57e2b5771aa3d7ce127af5`。该原件不改写，范围见 `SUMMARY.md`。

`mimi-non-git-followup-20261108.zip` 补查八个拟退役源的全部 273 次 Actions 运行，SHA256 为 `a19eec308a6009df5e30b9a80c5ac16f43adc1439e5cc437e926e2c619991b44`。只找到八个未过期来源包，其 API 返回的大小和 SHA256 与 `backup-manifest.json` 记录的原源 ZIP 逐项一致，没有额外未保存工件。补录见 `ACTIONS-SUPPLEMENT.md`。没有声称完整归档了全部历史 job 日志。

五个拟退役源的 Wiki 内容仍未核实：`mimi-ui-integration-lab`、`freecast-ios`、`mimi-reports`、`school-research-materials`、`2026-11-07-06-24-49`。当前 GitHub 接口不支持 Wiki，浏览器未登录导致私有 Wiki 无法读取；不能把该访问结果当成空 Wiki。外部部署、webhook、checkout 和运行消费者也尚未全部核实，因此 `safe_to_delete_sources` 继续为 false。

## 验证范围与回退

九个来源树的 Git 对象身份、二进制备份摘要、既有运行目录不变和回执范围均经过独立审阅。PR462 的原候选临时合并对象 `e322f7bdf5` 已完成 required suites 和 Linux 的十项源码提取检查；其他自动产品作业的实际状态以各自 job 为准，不将排队算作通过。最后文档及入口清理按仓库当前规则进行差量审查，未把旧测试结果改称最终文档提交的实跑。

旧 `.github/workflows/private-transfer-once.yml` 已将原文保存为本目录的 `private-transfer-once.yml`，并从活动工作流目录移除。后续整合结果看 [PR462](https://github.com/mor765504-gif/assisthub/pull/462)。需要撤回目录导入时可对该整合合并作普通 revert；来源原仓、原分支、恢复备份均仍保留。命名空间目录导入不等于 backend/frontend 三方产品整合、正式发布或生产部署。
