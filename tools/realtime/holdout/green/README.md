# 绿色干扰物 · 修正后的重跑场景

本目录不是 96f6c9e 的历史证据，也不改变那次 FAIL。它提供一个**修正后的可复核场景源**，用于后续独立授权的重跑：

- 历史 `docs/history/realtime-vision-v3-20261218/96f6c9e/Scenes.swift` 只定义了 `Board`，没有把 `Board` 安装为窗口 `contentView`，也没有调用 `next()`；若实机运行的是该源码，A 场景会是空白窗口，任何正确的 `visual_rule` 都只能得到 `absent`。
- 本文件显式安装 `Board` 并调用 `next()`；`--self-check` 在离屏窗口上验证 `contentView === Board`、恰好生成 3 个物体且选中物体位于窗口内。运行实机前先执行 `bash tools/realtime/holdout/scene-selfcheck.sh`。
- 重跑仍须重新构建、记录二进制哈希并冻结源码；未运行时不要将本目录作为任何 PASS 证据。目标、颜色、随机尺寸/形状和“已完成”语义保持与 96f6c9e 题目一致，不在产品中硬编码。
