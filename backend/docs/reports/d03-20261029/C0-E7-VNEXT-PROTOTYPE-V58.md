# C0 E7 — vNext 调度全链原型 V58

2026-11-02，用户将本轮目标明确为 vNext 调度全链原型：先把规划的原型接起来跑通，不追加专门验收目标。原 run、T0、累计历史与预算、单一 C0、epoch/revision 和不设截止时间政策保持；业务架构、真实 provider、豆包 App、客户质量与生产工作本轮继续延期。

调度原型 [PR38](https://github.com/mor765504-gif/research-agent-v2/pull/38) 已正常合入，远端 main 已核对到 `93b4fa5ee168c342bde8c5b45b9d667dc74c3a95`，合并树与交付 head `8c9b947e633b741410395f46d9bbad1d5074c378` 一致。实际运行代码基线是 `3a179d17452422f08669943b26be5aaff9393d25`；之后只增加图与报告，没有改动已运行的四个核心模块。该仓库本次没有远端 check 记录，不称为 CI 已通过。

## 实际跑通的路径

| 阶段 | 本轮观测 |
| --- | --- |
| 清单、容量与写集 | 真实原 run 观察器接入；A 就绪，B 因依赖延后；派发仍经过原 Admission。 |
| 原路径派工 | 新 adapter 通过原 guarded helper/supervisor 启动真实 Terra 任务 A（893）。 |
| 驱动恢复 | 首个驱动返回 WAITING；同一 manifest 的后续驱动继续观察 A，PID、nonce、kernel identity 未变。 |
| 收取与补派 | 驱动自动收取 A 并派出依赖任务 B（894），中间没有 C0 模型手动收取或派工。 |
| 实际中断后继续 | 磁盘 ENOSPC 期间驱动停止，外层最终摘要写入失败；旧子进程退出码未保留，不声称它正常退出。清理本 run 一份已无占用的可重建临时运行环境后，同清单再次运行，从 B 已绑定的成功退出收取结果并返回 COMPLETE。 |
| 完成后重入 | 再次执行同清单仍返回 COMPLETE，两个 worker 记录字节未变，无重复启动。 |

A、B 均真实 EXITED 0 且 collected。11 项针对实际组合接口的本地检查通过；公开 inventory 示例命令的 4 项检查通过。这里证明的是有限任务原型主路径及已观察的恢复，不将其扩大成所有故障窗口、整机 SDK 清点、36 路实跑或业务/生产完成。

保守容量视图把配置的 standby 和一个相关服务占位也计入预约数；预约数不是实际活跃模型数。40 仍是原总占用上限，36 是责任线数量和目标，不填充无意义任务。未知旧记录不批量改标，不另建调度账本，旧 PR31 候选保持不变。

## 交付

- [36 条线总览与可编辑 SVG](https://github.com/mor765504-gif/research-agent-v2/blob/93b4fa5ee168c342bde8c5b45b9d667dc74c3a95/tools/vnext-prototype/architecture/ARCHITECTURE.md)：36 个唯一 ID、41 条模型关系，另有清晰分图和调度链。图的状态来自固定回执快照，不表示当前运行或部署。
- [运行指南](https://github.com/mor765504-gif/research-agent-v2/blob/93b4fa5ee168c342bde8c5b45b9d667dc74c3a95/tools/vnext-prototype/architecture/RUN_GUIDE.md)及[原型运行结果](https://github.com/mor765504-gif/research-agent-v2/blob/93b4fa5ee168c342bde8c5b45b9d667dc74c3a95/tools/vnext-prototype/RUN_RESULT.md)。
- 原 private checkpoint、worker/receipt、进程绑定和失败记录仍在原 run；未上传 raw logs、凭据、原会话或数据库。

本轮六阶段原型目标已跑通。财报后端446/UI37等既有合入结论保持；完整 D0.3 业务、客户和生产完成不在本报告结论内。回滚只需停用这一显式原型入口并回退本次新增源代码/文档；不删除原 run、任务记录或产物。
