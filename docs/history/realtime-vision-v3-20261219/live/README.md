# Mimi V3 实机复测 · 2026-12-19 01:04–01:18

本轮第一次在实际桌面运行改造后的 `Mimi Dev.app`（`08979d9`，随后安装 `9d30891`）。**结果不是“全部通过”**：A 题业务命中 4/4，但持续语义未自主激活；B 题定位到新的键盘遮挡 bug 并修复，但最终复测被服务端 HTTP 550/401 阻断。

## 条件

- 机器：Apple Silicon，macOS 27.2；当前桌面有其他应用窗口（ChatGPT、DeepSeek Harness、Gemini、网易云音乐、System Settings、Skydive 等），桌面处于活跃使用状态。
- 发现两个高于目标窗口的覆盖层：`Skydive` 全屏 layer 102 窗口，以及残留的 `screencaptureui` layer 24 全屏窗口。为让 A 题可点击，临时隐藏 Skydive（测试后已恢复显示）并终止残留的 `screencaptureui` 进程。它们被新诊断正确记录为 `window_occluded`、`external`、`opaque`、`full`、`layer=other`。
- A 场景使用本轮修正后的 `tools/realtime/holdout/green/Scenes.swift`（显式安装 Board，`ready` 日志确认 `board=green tiles=3`）；未重写历史 `96f6c9e` 证据。
- 模型：`deepseek-flash`，请求 `reasoning.effort=none`，返回值未报告 model mismatch；实际权重仍不能由别名证明。

## A. 绿色干扰物持续点击

### 第一次（覆盖层仍在，`08979d9`）

`mimi-live-audit.json`：2 次请求，均为普通 `click`；第一次 `stale`；第二次 `authorized/validated/post` 后 `receipt L1 failed, down=0`，`input_failure=window_occluded`、`occluder=external`、`occlusion_alpha=opaque`、`occlusion_area=full`、`occlusion_layer=other`，`reason=post_failed`。场景无 mouseDown。

这验证了新增诊断能指出“被外部覆盖层阻挡”，但仍无法从隐私白名单判断具体遮挡程序；通过独立窗口列表才确认是 Skydive layer 102 与 screencaptureui layer 24。

### 第二次（覆盖层清除后，`08979d9`）

- 场景记录：`turn 0 hit true`、`turn 1 hit true`、`turn 2 hit true`、`turn 3 hit true`；4 轮全中，无错误点击。见 [scenes.log](scenes.log)。
- 审计：7 次语义请求，全部 HTTP 200；**全部普通 click，0 次 `target_plan`/`semantic_registered`/`step_bound`**；4 次成功 L1、4 次 L3 反馈、0 次错误按下；第 2 和第 6 次 click 为 `stale`（未发出输入），随后重新观察并成功；第 7 次 `done`，`completion_source=model`，`reason=done`。
- 业务：**PASS**（4 次命中、0 误点、模型报告完成）。
- 持续语义：**FAIL**（模型未自主选择计划，仍逐次点击；未驱动 S/L/Q 或跨实例复用）。
- 结果文件：[green-2.json](green-2.json)。

## B. TextEdit 写入 `Birch 681`

### 诊断运行（`08979d9`）

新建空白 TextEdit 文档后运行。第 1 次 `click` 成功投递；同轮 `typeText` 回执 `L1 failed, not_sent, down=0`，`input_failure=window_occluded`、`keyboard_failure=window_occluded`、`occluder=same_process`、`occlusion_layer=normal`、`occlusion_alpha=opaque`、`occlusion_area=under_one_percent`、`editor_overlap=unknown`。见 [textedit-3.json](textedit-3.json)。

窗口顺序监控发现 TextEdit 在文档窗口（`32205`，603×505）之前产生一个同进程辅助窗口：

```text
TextEdit id=32279 layer=0 alpha=1.0 bounds=(382,127,66,20) name=Window
TextEdit id=32205 layer=0 alpha=1.0 bounds=(376,121,603,505) name=Untitled
```

它覆盖目标约 0.43% 面积，与回执的 `under_one_percent` 一致。基线 `keyboardWindowFailure` 对单窗口按整窗检查，未豁免同进程窗口；这个辅助窗口不接收键盘焦点，却阻断了 `typeText`。这就是本轮实机发现的 B 类键盘失败原因（至少在当前环境；历史 B 是否同一辅助窗口仍需旧日志/重跑确认）。见 [occluder-evidence.txt](occluder-evidence.txt)。

### 修复与复测边界（`9d30891`）

- 修复：`keyboardWindowFailure` 跳过同进程窗口；键盘仍先验证 AX 焦点窗口几何与焦点元素，若另一同进程窗口实际取得焦点会先失败；鼠标范围检查不变，仍把同进程窗口作为可能拦截点击的对象。
- 离线回归：`FrameTests` 覆盖“同进程 1×1 角窗不阻断键盘”“外部不透明角窗仍阻断”“鼠标同进程窗口仍阻断”；Runtime/Pipeline 套件通过。
- 修复后的 B 实机复测**未成功**：先后遇到服务端 HTTP 550（`textedit-4.json`）和 HTTP 401（`textedit-5.json`），`provider_failed`，无动作执行，无法验证 `typeText` 是否已恢复。期间测试空白文档出现过非预期内容 `ni`（`modified=true`），来源未确认，已清空并关闭且未保存；不将其归因于产品。
- 结论：B 的键盘遮挡 bug 已定位并修复，离线证据成立；**修复后的真实写入仍未验收（NOT_RUN）**。

## 本轮结论

| 项目 | 结果 |
|---|---|
| A 业务完成 | 实机 PASS（4/4 命中、0 误点、模型 done） |
| A 持续语义自主激活 | 实机 FAIL（7 次请求全部普通 click） |
| A 诊断有效性 | 实机证明可区分外部覆盖层 `window_occluded` |
| B 键盘遮挡定位 | 实机证明同进程 TextEdit 辅助窗口导致误拦，已修 |
| B 修复后文本写入 | NOT_RUN（provider HTTP 550/401 阻断） |
| 通用跨应用/并行/性能 | 未验证 |

测试后已关闭 Scenes、清空并关闭测试 TextEdit 文档、退出 Mimi Dev，并恢复显示 Skydive。安装到 `/Applications/Mimi Dev.app` 的版本仍为 `9d30891`。
