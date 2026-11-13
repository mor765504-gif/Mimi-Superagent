# 指南原文归档 · 2026-11-11

**NO CURRENT INSTRUCTIONS / 无现行指令效力。** 此目录仅保存收敛前逐字原文、历史证据与来源，不是新的 master guide。归档内命令、固定型号、默认禁止部署及 run 限制只能按原日期和原授权理解。

现行工程入口：[根 AGENTS](../../../AGENTS.md)；产品入口：[根 README](../../../README.md)；当前事实：[NEXT](../../program/NEXT.md)。原 D0.3 合同和账本仍保留在原位置，本归档不启动、取消或重置旧 run。

## 来源与完整性

采集基线 HEAD：`3ad762278e002662c77991df3c0da4df1316bda8`；采集对象是本工作树替换前的文件字节，不能据 HEAD 推断其他并行 worker 的未提交内容。四个被替代入口在引用迁移后实际删除。NEXT 的两处链接由 root 应用 `.local/guidance-next-links.json` 后再提交。原文六份 SHA-256 保持。

| 原路径 | 本目录中的逐字副本 | SHA-256 |
|---|---|---|
| `AGENTS.md` | [原文](original/AGENTS.md) | `f8232a3aee9aaa78bb59b55976cd63a295bcbe44daadeb467d3d0f4578387705` |
| `README.md` | [原文](original/README.md) | `8bdb6e30c204ebc9511e3896f9885ffa015c08989ac10f2a72e4dc2a51eec0cf` |
| `REPOSITORY-MODEL.md` | [原文](original/REPOSITORY-MODEL.md) | `b70fdd74a169ff9abdf9b7e05c9a76c397442f0edc077738078d0b424db370d2` |
| `docs/architecture/REPOSITORY.md` | [原文](original/docs/architecture/REPOSITORY.md) | `7e4786f3284cdd396cfb09c6c752b11cef725a51a9714194a9fa9418de6a81e1` |
| `docs/architecture/PRO_FIRST_ENGINEERING.md` | [原文](original/docs/architecture/PRO_FIRST_ENGINEERING.md) | `61b8ffc13d504e28b07e955ba562202e22563bd8ee175e705d82ddcf354b650d` |
| `docs/areas/README.md` | [原文](original/docs/areas/README.md) | `b36e33eadab8393801a0bac644a30c9d23f4f725fc895b165da057fafede58f0` |

## 提取与处置

- AGENTS、REPOSITORY：保留唯一 owner、隔离写集、接口与双 DAG、独立验收、回执和失败分类、定向复验、权限/秘密保护、恢复与源副本约束，集中写入根 AGENTS。
- PRO_FIRST_ENGINEERING：保留动态参数选择、请求/观测分离、确定性程序、单一控制权、冷交接与原期限预算；原 24h profile、旧阈值及原 34 项等 run 合同仍仅适用于其原 run，不转为新工程默认前置。
- REPOSITORY-MODEL：两仓职责和源晋级规则进入 AGENTS/README；2026-11-07/08 的 SHA、备份、权限缺口及退役条件逐字留档，不重标为本轮验证。其原相对链接按原路径或上述固定提交解析，副本不做链接重写。
- README：替换过时的“仍主要是后端、PR15 尚未回收”入口，使用开发根后端 + frontend 与发布配对布局说明；动态交付事实由 NEXT owner 维护。
- docs/areas/README：2026-09-23 冻结基线、分支清单、schema7 和当时上线结论完整保留于副本，原入口实际删除，冻结内容按原日期保留。

回滚由 root 从逐字副本恢复原路径，并回退本包的引用修改。归档摘要验证保存的原文字节。

## 原相对路径解析

六份 `original/` 副本逐字保存，包含原始相对链接。阅读时以表格中的原路径所在目录为解析基准。需要浏览原链接时使用下列固定 Git 页面，GitHub 会按原目录解析相对路径。复制到归档后的物理位置只用于字节保全。

- [AGENTS.md · 收敛前固定 Git 页面](https://github.com/mor765504-gif/assisthub/blob/3ad762278e002662c77991df3c0da4df1316bda8/AGENTS.md)
- [README.md · 收敛前固定 Git 页面](https://github.com/mor765504-gif/assisthub/blob/3ad762278e002662c77991df3c0da4df1316bda8/README.md)
- [REPOSITORY-MODEL.md · 收敛前固定 Git 页面](https://github.com/mor765504-gif/assisthub/blob/3ad762278e002662c77991df3c0da4df1316bda8/REPOSITORY-MODEL.md)
- [docs/architecture/REPOSITORY.md · 收敛前固定 Git 页面](https://github.com/mor765504-gif/assisthub/blob/3ad762278e002662c77991df3c0da4df1316bda8/docs/architecture/REPOSITORY.md)
- [docs/architecture/PRO_FIRST_ENGINEERING.md · 收敛前固定 Git 页面](https://github.com/mor765504-gif/assisthub/blob/3ad762278e002662c77991df3c0da4df1316bda8/docs/architecture/PRO_FIRST_ENGINEERING.md)
- [docs/areas/README.md · 收敛前固定 Git 页面](https://github.com/mor765504-gif/assisthub/blob/3ad762278e002662c77991df3c0da4df1316bda8/docs/areas/README.md)

Product area originals and retained maintenance constraints are in the [release area archive](nested/README.md). The complete nested archive remains at its [fixed canonical source](https://github.com/mor765504-gif/assisthub/blob/c291b6be25c9e2dadf644ea587efd2a514695669/docs/history/guidance-20261111/nested/README.md).
