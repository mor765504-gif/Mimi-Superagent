> 2026-10-19 更正：本文为历史记录，状态标签停留在原日期。当前入口见 [docs/program/NEXT.md](../../program/NEXT.md) 和 [docs/plans/2026-10-18-vnext18/CONTROL.md](../2026-10-18-vnext18/CONTROL.md)。

# AssistHub Release Convergence：唯一总控入口

日期：2026-10-06。阶段：`AUDIT_PREPARED`。设计：D0.1候选。产品测试：`NOT_RUN`。

这次授权是把已讨论的完整设计与并行反证材料发布到主工作仓库，准备后续Flash验证。不是产品代码修改、D0.2批准、迁移、生产部署或启动8个模型的授权。

## 1. 目标与不变决定

先在 `mor765504-gif/assisthub` 收敛、集成和验证RC，再提取公开发行。不新建第二个产品施工仓。保留既定12来源Intake、留学生择校/课表/作业/考勤/续签需求；Search默认不依赖付费Search API，也没有隐性付费搜索回退。原始数据源与模型推理依赖分别处理。

本阶段减少不必要耦合，不添加产品能力、不删已存在能力、不把73个触点全部变成必须重写。Travel、Jeon、Research OS、SRE等只检查与此次范围相接的边界，不借反证扩展功能。直接import是需要解释的依赖，不自动等于bug；没有真实消费者需要的抽象可以被反证删除。

## 2. 两个基线必须分别固定

| 名称 | 固定值或取得规则 |
|---|---|
| SOURCE_BASELINE | `6b6ae24c939ddd9ce9df8c968c0fded6951ce188` |
| 主仓源码版本 | schema 18 / contract 1.0 / socket v1 / capability/v1 |
| DESIGN_COMMIT | 分发时从GitHub设计分支取得的完整commit SHA，记录一次后不随branch移动 |
| DESIGN_SHA256 | `ac46a075399c370c340b19b25a10d6791889bf88dc54186f6f71d1e6cc8b610b` |
| Research OS只读参考 | `mor765504-gif/research-agent-v2@918ad81f25c4e5548daf02700d7e44b7a2559c5f` |
| 设计入口 | `docs/plans/2026-10-06-release-convergence/CONTROL.md` |

audit分支从包含这些文档的同一DESIGN_COMMIT开始，HEAD因此不等于SOURCE_BASELINE是正常的。开始前验证两者差异只含本计划目录和`docs/plans/README.md`的导航更新。之后worker只能新增自己的findings。检测到产品代码差异或他人工作时报告并保留，不reset，不借当前main替换被测基线。

源代码基线、文档提交、验证工作提交是三个字段。只写“基于main”不够。同一批验证期间设计有修订时，由总控另记版本和受影响复验，不能让一半worker偷偷改读新设计。

## 3. 权威与阅读顺序

先读仓库AGENTS/REPOSITORY/现行架构，再读本CONTROL、[DESIGN](DESIGN.md)、[CONTRACTS](CONTRACTS.md)、[COUPLING-MATRIX](COUPLING-MATRIX.md)、[FLASH-VALIDATION](FLASH-VALIDATION.md)，最后分配[原总控](FLASH_CONTROL.md)和对应`flash/Fxx.md`。

现有架构与代码决定BASELINE的承诺；D0.1决定TARGET要接受的反证。D0.1未实现不自动构成BASELINE缺陷。本CONTROL只补GitHub协作边界，不升级候选设计为生产权威。CSV的“候选实施owner”和“待审阅”不代表已经派发产品施工或批准所有修改。

## 4. 预分配的并行包

| 包 | 工单 | GitHub分支 | 初始执行状态 |
|---|---|---|---|
| F01 | [契约与可信入口](flash/F01.md) | `audit/rc-f01-contracts` | NOT_RUN |
| F02 | [邮件与事项状态](flash/F02.md) | `audit/rc-f02-mail-state` | NOT_RUN |
| F03 | [日程、日历与早报](flash/F03.md) | `audit/rc-f03-scheduler` | NOT_RUN |
| F04 | [记忆与上下文](flash/F04.md) | `audit/rc-f04-memory` | NOT_RUN |
| F05 | [搜索与Research OS](flash/F05.md) | `audit/rc-f05-search` | NOT_RUN |
| F06 | [链接、媒体与交付](flash/F06.md) | `audit/rc-f06-intake` | NOT_RUN |
| F07 | [留学生与来源身份](flash/F07.md) | `audit/rc-f07-student` | NOT_RUN |
| F08 | [配置、发行与恢复](flash/F08.md) | `audit/rc-f08-release` | NOT_RUN |

各包6个场景。总控按执行机器容量调度，不要求8个同时满载。不得复用同一HOME、DB、socket、端口、缓存或OAuth状态。竞态实验只在专用合成环境共享指定资源。

## 5. 写集和回传

本阶段只有测试/fixture/报告写入许可。每包可提交范围为本目录下的`findings/Fxx/`，其中包含REPORT.md、findings.json、最小repro和脱敏合成日志。细则见[findings说明](findings/README.md)。普通运行数据、临时数据库和真实材料不进Git。

worker不修改产品文件、不修改共享设计/CSV/其他worker结果、不改schema或workflow、不改main或另一分支。产品运行HTTP默认fake；工程模型的运行与产品付费provider调用分开。真实账号、浏览器HOME、VPS、凭据和真实外发不在本轮范围。

由总控核查写集并推送本包分支；有结果后开PR，base为`docs/release-convergence`，不是main。共享设计分支只由总控集成。不要预造八份“通过报告”或空结果PR。GitHub的分支、commit、PR及文件是交接依据，本地worktree不成为第二权威。

## 6. 结果分类与退出条件

采用原FLASH_CONTROL的准确枚举：CONFIRMED_BASELINE_DEFECT、DESIGN_COUNTEREXAMPLE、REFUTED_RISK、NO_COUNTEREXAMPLE_IN_SCOPE、TARGET_UNIMPLEMENTED、BLOCKED_ENV、NOT_RUN。执行状态另记NOT_RUN/EXECUTED/BLOCKED。一次跨接口调用成功不能当作整个包通过。

每个实际缺陷有最小repro、真实命令/退出码/断言、阳性对照、受控交错、实际模型标识或unknown。缺组件不伪造实现；测试环境不可用不算产品失败。

第一轮完成意味着每个场景有证据或明确未测/阻塞状态，总控归并根因并列D0.2建议，不要求Flash顺手修复。高影响反例交独立验证者复跑，四组组合复验按DESIGN第15节执行。用户审阅D0.2和后续实施计划后才派发产品写集；当前不分配新的schema号。

撤回本次准备只涉及文档PR/分支；保留已产生的审计结果，不强推、不删除其他分支，也不操作任何生产服务。
