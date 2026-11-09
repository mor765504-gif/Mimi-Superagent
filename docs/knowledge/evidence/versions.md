---
title: "版本与验证记录"
reviewed_at: "2026-11-10"
document_role: evidence
publication: internal-review
---

# 版本与验证记录

[知识导航](../README.md) · [能力矩阵](capability-matrix.md) · [来源索引](sources.md)

本页固定本次知识体系使用的版本，核验日期为 **2026-11-10，北京时间**。本次直接读取 GitHub 分支、PR 元数据、固定源码及已有 Actions 日志；没有重新运行产品测试，没有检查当前用户机器或生产服务。以下“日志核验”指实际阅读既有日志，“历史运行记录”指有明确版本的既有验收文档。

## 1. 先保留已经完成的介绍材料

公开 `mor765504-gif/MGRS` 的最新固定提交为 `d51d7933269c56f94957337b4e02aea3611caaa8`，提交时间为 2026-11-09 11:28:19（北京时间）。它已经包含七篇编号导读、Mimi 总览、完整 MGRS 规范、研究说明、决定记录和原稿归档。当前 GitHub 元数据没有启用 Pages；现有传播入口是仓库中的 Markdown，不由此判断仓外是否存在其他页面。[提交](https://github.com/mor765504-gif/MGRS/commit/d51d7933269c56f94957337b4e02aea3611caaa8)

本次完整读取并核对相关内容后，采用增量扩展。新知识页位于私有产品仓的 `docs/knowledge/`；公开材料的路径、内容和归档保持原样。对应关系见[已有工作映射](../maintenance/existing-work-map.md)。

## 2. 代码与文档的固定位置

| 对象 | 本次状态 | 固定版本简称 | 含义 |
| --- | --- | --- | --- |
| MGRS 公开文档 main | 已公开的说明与规范候选 | `d51d7933` | 文档状态，不是产品符合性认证 |
| Mimi-Superagent main | 私有主分支 | `98a9891f` | 与发布候选不同，不能代替候选源码 |
| [PR #12](https://github.com/mor765504-gif/Mimi-Superagent/pull/12) | Open、Draft、未合并 main | `1dd86db6` | 当前 release 候选 head |
| [PR #15](https://github.com/mor765504-gif/Mimi-Superagent/pull/15) | 已合入 release 候选 | head `dcda9e11`；merge `1dd86db6` | 2026-11-08 21:27:11（北京时间）合并 |
| [PR #17](https://github.com/mor765504-gif/Mimi-Superagent/pull/17) | Open、非 Draft、未合并 | `2ef4555d` | 基于上述候选的上下文、Skill、依赖输入与 Persona 接线 |
| [PR #14](https://github.com/mor765504-gif/Mimi-Superagent/pull/14) | Open、Draft、未合并 | `ad62b7f1` | 两份原始技术 Markdown，未因此新增运行时能力 |
| [assisthub PR #462](https://github.com/mor765504-gif/assisthub/pull/462) | 已合入实验仓 main | merge `e077d064` | 保存产品快照及归档资料，不等于生产发布 |

完整固定 SHA 同时保存在 [baseline.json](baseline.json)，供后续更新时准确对比。

### main 与 PR 的 base 字段不能混用

本次直接读取 `branches/main` 得到 `98a9891f5f13b29a059440ec1187698775dd95d2`。PR #12 元数据中的 base SHA 为 `dd9ae5c0720f8db78ac953ac99a770295de844d6`，它也是比较中显示的共同祖先，不能写成当前 main。

实际比较显示 main 与 release 已分叉，release 相对 main ahead 115、behind 2；main 独有两个仓库角色文档提交。因此本次文档分支以 release 的固定 head 为基线，只添加知识页和最小 README 导航，不顺带合并产品或仓库结构变更。[固定比较](https://github.com/mor765504-gif/Mimi-Superagent/compare/98a9891f5f13b29a059440ec1187698775dd95d2...1dd86db66894ecabcd518be1e5cb1aac8d9fc462)

### assisthub 中保存的是什么

实际树核对确认，`assisthub@e077d064` 的 `incoming/mimi-product` 子树为 `b1ac3d615f1d3fe6d7bb2cb226b484ba5ca37f6c`，与 PR #15 head 和 release 合并提交的产品树一致。该证据支持“对应源码快照已经保存”。根运行目录与 PR #462 base 保持相同树身份，不能把快照保存写成产品三方对账、部署或全部仓库整理已经完成。[实验仓快照](https://github.com/mor765504-gif/assisthub/tree/e077d0644d9f2799acceea949af7212e897ad87c/incoming/mimi-product)

## 3. PR #17 的日志支持什么

PR #17 的 head 为 `2ef4555d3e28c4c5de454eb3ace7b71c02bec880`，base 为 release 的 `1dd86db66894ecabcd518be1e5cb1aac8d9fc462`。CI 日志中实际 checkout 的是临时合并对象 `99a1929ba06ffa88faa4acd13d9aca66ed4d2502`，日志明确显示两者的合并关系。这个对象用于测试，不表示目标分支已经合并。

| 工作流 | 本次从既有日志核实的结果 | 证据适用范围 |
| --- | --- | --- |
| [Context，Python 3.12](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544415/job/129384191784) | 256 passed，85 subtests passed，无 skip/deselect 摘要 | 指定 18 个测试文件，固定 Hermes 接口、Core、P6、Persona 等受控场景 |
| [Execution，Ubuntu 3.11](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544156/job/129384188376) | 111 passed，5 skipped，4 subtests passed | 指定执行网关及依赖输入范围 |
| [Execution，Ubuntu 3.13](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544156/job/129384188517) | 同上 | 同一矩阵范围 |
| [Execution，macOS 3.13](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544156/job/129384187813) | 同上 | 同一矩阵范围，不等于实体 Mac App 验收 |
| [Paired 最终成功 job](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544365/job/129385951442) | 来源、基础构建/测试、财务配套、MCP 必跑阶段及 HTTP fixture 成功 | HTTP 明确为 `EXTERNAL_PROTOCOL_FIXTURES`，`production_verified=false` |

不同测试组存在交叉，不将数字相加成全产品验收总数。Execution 保留的五项跳过与完整原生环境 fixture 未配置有关；真实供应商账户、真实模型任务质量和实体设备验收仍有独立要求。[实施记录](https://github.com/mor765504-gif/Mimi-Superagent/blob/2ef4555d3e28c4c5de454eb3ace7b71c02bec880/docs/plans/2026-11-10-context-governance-wiring.md)

Paired 在同一 SHA 的[首次 job](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42683544365/job/129384192401)曾在 meetings 子进程失败，之后重跑通过。安全摘要不足以确定原异常根因。保持“最终通过，首次失败原因未定”的记录，不能把一次重跑改写成已定位并修复缺陷。

## 4. PR #15 的合并依据

统一执行网关的最终 head `dcda9e11` 在合并前通过对应执行矩阵和配套检查。其执行矩阵各环境记录 **102 passed、5 skipped、4 subtests passed**；日志测试对象是临时 merge `94b26406104fe4f0ab811e096ee6551d2a96fb2f`，之后实际合并提交为 `1dd86db6`。[执行矩阵](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42416426070) · [Paired 检查](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/42416426062/job/128536427230)

这项证据支持对应任务执行端口、路由、授权和回执的受控回归。CLI 结果 codec 存在不证明每家供应商的真实账号与安装环境均已验收，POSIX 子进程控制也不等于 OS 沙箱。

## 5. 已有真实运行记录继续保留，但保持原版本

[INTEGRATION-PLAN](https://github.com/mor765504-gif/Mimi-Superagent/blob/1dd86db66894ecabcd518be1e5cb1aac8d9fc462/docs/guide/INTEGRATION-PLAN.md)保留了以下历史范围：

- `6b3306c7` 的受限真实对话、搜索/提取、文件读取任务和手动批准/拒绝记录。
- RC2 `15dea3d6` 的真实 DeepSeek 文件读取回复及相关回读；特定子任务 exact-summary 仍保留未验证状态。
- RC3 `06f3bf4cec61f090cf7039920bf349ea8336f9cc` 的实际界面、新文档中英回答与两个带引文的 PDF 读取记录。
- 物理 Mac、最终导出包、部分来源按钮、完整功能覆盖及其他未闭合范围，仍按原表保留。

本次阅读的是这些具名历史记录，未重新访问当时的机器、私人会话或原始生产数据。不能把旧版本的局部真实成功自动继承为 PR #17 全部功能已用真实模型验收；同样不应因新范围尚未验收而抹去已有成果。

## 6. 本轮文档交付的验证范围

本轮只验证知识页面的完整性、相对链接、来源路径、固定版本一致性、状态表述和交付文件。核验结果在[变更记录](../maintenance/CHANGELOG.md)中汇总。文档检查通过不会改变任何产品功能的成熟度。

后续如果 PR 合并、运行范围扩展或研究转入实验，应更新本页与相应能力行，同时保留旧版本和失败记录。更新规则见[编辑指南](../maintenance/editing-guide.md)。

