# 2026-11-30 桌面视觉历史归档（非现行指令）

**HISTORICAL ONLY / NON-AUTHORITATIVE.** 不得从本目录重新提取布局参数、导航候选、动效估值、验收标准或施工指令，不得把历史截图作为现行黄金参考。只在溯源时读取。

现行入口：[design-system/README.md](../../../design-system/README.md) → [desktop/LAYOUT.md](../../../design-system/desktop/LAYOUT.md) → [LAYOUT_BASELINE.json](../../../design-system/desktop/LAYOUT_BASELINE.json)。用户确认的 32 项桌面参数和原移动端参数保持不变；其他功能、隐私网关及全部既有验收门禁保持，不因本次视觉归档取消。

以下 14 份原文按原 Git blob 字节归档；现行文件仅保留适用内容并显式限制旧视觉参数的权威。旧前端 AGENTS 也不再作为活跃编排指令。扩展名 historical.txt 用来防止自动读取归档的 AGENTS.md。

| 原路径 | 原 blob SHA | 归档副本 |
|---|---|---|
| `design-system/README.md` | `4633bbdfce50e564109f56e4d88c556b6b7b3ffb` | [原文](original/design-system/README.md.historical.txt) |
| `design-system/desktop/DESKTOP.md` | `4ad3f0977e4de8999a1e9b7ae4121d25b9c09f8c` | [原文](original/design-system/desktop/DESKTOP.md.historical.txt) |
| `frontend/AGENTS.md` | `11a1fc2c87d5c011635fe24843cb145a397322ab` | [原文](original/frontend/AGENTS.md.historical.txt) |
| `design-system/geometry/GEOMETRY.md` | `18917e8400e467cee28c41f4d9b0f2534e72ea48` | [原文](original/design-system/geometry/GEOMETRY.md.historical.txt) |
| `design-system/responsive/LAYOUT.md` | `ef7170ec24229a9e1d173369c0e04cf9b178c17a` | [原文](original/design-system/responsive/LAYOUT.md.historical.txt) |
| `design-system/components/NAVIGATION.md` | `4f88ca7282f84ec52444dfb00028784ae3f2611e` | [原文](original/design-system/components/NAVIGATION.md.historical.txt) |
| `docs/plans/2026-11-28-v18-ios-testflight-motion/DESIGN_REFERENCE.md` | `b2fd823f1550d9045617a0ad181f279f5a6242d2` | [原文](original/docs/plans/2026-11-28-v18-ios-testflight-motion/DESIGN_REFERENCE.md.historical.txt) |
| `docs/plans/2026-11-28-v18-ios-testflight-motion/MOTION_REFERENCE.md` | `94439a0f48c0d814325f7eced06e613d0167a5ab` | [原文](original/docs/plans/2026-11-28-v18-ios-testflight-motion/MOTION_REFERENCE.md.historical.txt) |
| `docs/plans/2026-11-28-v18-ios-testflight-motion/UI_FIDELITY.md` | `72d923f6a28419cc9b89e6c05095400ad7902864` | [原文](original/docs/plans/2026-11-28-v18-ios-testflight-motion/UI_FIDELITY.md.historical.txt) |
| `docs/plans/2026-11-28-v18-ios-testflight-motion/FINAL_RELEASE_FIDELITY.md` | `e4f55e329ad11a3e722895b972e2a89e9a55a51f` | [原文](original/docs/plans/2026-11-28-v18-ios-testflight-motion/FINAL_RELEASE_FIDELITY.md.historical.txt) |
| `docs/plans/2026-11-28-v18-ios-testflight-motion/MACOS_DESKTOP_CLOSURE.md` | `88b4c3914ace11c1145e89adee851b7d4980865d` | [原文](original/docs/plans/2026-11-28-v18-ios-testflight-motion/MACOS_DESKTOP_CLOSURE.md.historical.txt) |
| `docs/plans/2026-11-28-v18-ios-testflight-motion/EXECUTION_HANDOFF.md` | `12482a43e86676bc66d2e056e0bc1450e35e9987` | [原文](original/docs/plans/2026-11-28-v18-ios-testflight-motion/EXECUTION_HANDOFF.md.historical.txt) |
| `docs/plans/2026-11-28-v18-ios-testflight-motion/START.md` | `5fcfc5150063bd84c2386f35a9b79d3024d7cc7d` | [原文](original/docs/plans/2026-11-28-v18-ios-testflight-motion/START.md.historical.txt) |
| `docs/plans/2026-11-28-v18-ios-testflight-motion/assets/README.md` | `c65deadd022dffe60c31112d02af8bedc14155f6` | [原文](original/docs/plans/2026-11-28-v18-ios-testflight-motion/assets/README.md.historical.txt) |

## 原片资料

本轮用户重传视频：910×512、30fps、840帧、28秒，SHA256 `f08c85142f53a9dfdad08969b01c80032ebf7f2365f5d227cf162f2c2144ff87`。新视频与先前清单中的哈希不同，不能认作字节相同文件。

会话宿主证据包 `Mimi_desktop_original_20261130.zip`：原MP4、56张2fps拆帧、22秒PNG、联系表、manifest与SHA256SUMS；ZIP SHA256 `07bbde967e64399186e910104a6a2288689857de7b1b9af39a64c3a7f2265377`。完整二进制尚未进入仓库，请工程宿主通过用户交付的包核验后导入。旧素材索引仍供溯源，不代表已获得全部文件。

## 前端旧代码溯源

变更前代码保存在提交 `0037d7d7d07d1df2481f392d924e34221d7ae4c8`；不在活跃CSS外另建第二套样式。原 `frontend/web/styles/mimi-rebuild.css` blob `e02ffef2c3f977cf35445e560ee370f08e87ef50`，原 `frontend/web/shell/main.js` blob `053b862d37705d94738384dec93594eb454d5f13`。
