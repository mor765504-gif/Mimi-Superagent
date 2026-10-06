# Release convergence：GitHub 工作入口

从 [CONTROL.md](CONTROL.md) 开始。这里是 D0.1 耦合设计的 GitHub 发布版，阶段为设计反证准备，不是产品施工或发版。

主仓为 `mor765504-gif/assisthub`；设计分支 `docs/release-convergence`。产品源码基线固定为 `6b6ae24c939ddd9ce9df8c968c0fded6951ce188`。本地 worktree 仅用于执行，审阅、分配、提交和结果回传以 GitHub 为准。

五个阅读入口：

| 入口 | 用途 |
|---|---|
| [CONTROL.md](CONTROL.md) | 阶段、基线、权限、分支与结束条件 |
| [DESIGN.md](DESIGN.md) | 原 D0.1 全文，候选设计，不是实施授权 |
| [CONTRACTS.md](CONTRACTS.md) | C01至C10契约、owner和兼容边界索引 |
| [COUPLING-MATRIX.md](COUPLING-MATRIX.md) | 73模块、26耦合边、共享写集索引 |
| [FLASH-VALIDATION.md](FLASH-VALIDATION.md) | GitHub启动方式、8验证包、结果回传及组合复验 |

`FLASH_CONTROL.md`和`flash/F01.md`至`flash/F08.md`保留原交付内容。GitHub分支、输出路径和双基线规则由本版CONTROL与FLASH-VALIDATION补充。

CSV是仓库里的可比较源表；早前Excel仅为同源审阅快照，不作为另一份可独立修改的权威。GitHub版将重复的“来源URL”视图列集中到[sources.csv](sources.csv)，保留证据ID与所有实质字段，统一UTF-8/LF。原DESIGN与8工单、原总控文本不改。原离线包README和manifest不沿用“尚未推送”的状态；本版[manifest.json](manifest.json)记录本次发布范围。

所有48个产品反例场景初始仍为NOT_RUN；发布这些文件不等于运行验证、修好产品或批准D0.2。源文档中的“本轮读取”指D0.1设计时的查阅范围，不声称本次发布重新执行了其全部源码或外部资料核验。
