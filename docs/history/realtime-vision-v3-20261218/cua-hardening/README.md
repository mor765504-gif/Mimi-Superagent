# Mimi V3 仓库审计与通用执行加固 · 2026-12-18

**候选：本轮分支 `feat/v3-general-cua-hardening`（基于 `287769c` / 源码基线 `96f6c9e`）。没有重跑实机，没有安装新构建，也没有改变历史 A/B FAIL 的结论。** 本轮交付是仓库资产审计、可离线验证的通用恢复与诊断改造，以及供下一轮独立授权的实机重跑场景。

完整只读审计报告（仓库外层 `mimi-v3-audit/`，未纳入公共仓库）：`repo.md`（资产/26 节/发布边界）、`vision.md`（视觉语义与 A 题）、`input.md`（输入与 B 题）、`task.md`（持久任务/复核/恢复）、`verify.md`（测试/证据链/CI）。以下只汇总会被本轮代码或后续验收直接使用的结论。

## 0. 实机复测（2026-12-19）

随后在真实桌面运行了修正场景与 TextEdit 任务，完整记录见 [20261219 实机报告](../../realtime-vision-v3-20261219/live/README.md)：

- **A 业务 PASS**：4 轮绿色目标全部命中，0 误点，4 次 L1 成功、4 次 L3 反馈，模型报告完成。**持续语义 FAIL**：7 次请求全部为普通 `click`，没有 `target_plan`、绑定或 S/L/Q 复用。
- **A 覆盖层诊断得到实机验证**：Skydive 全屏 layer 102 覆盖层与残留 `screencaptureui` layer 24 会让点击以 `window_occluded/external/opaque/full` 失败；临时隐藏/清理后测试恢复，Skydive 已恢复显示。
- **B 定位到新 bug 并修复**：TextEdit 文档窗口前出现同进程 66×20 辅助窗口 `Window`（约覆盖 0.43%），基线整窗键盘检查把它当作遮挡，导致 `click` 成功后 `typeText` 以 `window_occluded/same_process/under_one_percent` 被拒。`9d30891` 让键盘遮挡跳过同进程窗口（AX 焦点检查保留），鼠标检查不变。
- 修复后的 B 实机复测连续遇到服务端 HTTP 550/401，**未取得文本写入通过证据**；离线回归与 CI 已通过，B 修复的真实效果仍为 NOT_RUN。

## 1. 审计结论

### 1.1 必须保留的历史事实

- `96f6c9e` 实机 A/B 均失败：A 仅注册 `target_plan`，无 `step_bound`、求解、输入或复核，deadline 结束；B 唯一普通点击 `L1 failed, down=0`，`post_failed`，正文为空。F15 仍为 NOT_RUN。
- `c9223c2` 的 6 次 SLQ 命中只对应 **1 个实例**，不能证明跨实例持续语义；`real-six` 的持续激活仍为 FAIL。
- 离线 9 组 Swift 套件、`tools/realtime` 测试、回环探针只能证明离线/合成边界，不能替代真实模型选择、真实桌面投递和通用任务成功率。

### 1.2 新发现：A 场景归档源码没有安装 `Board`

`docs/history/realtime-vision-v3-20261218/96f6c9e/Scenes.swift` 只定义了 `Board`，但主程序创建窗口后没有 `win.contentView = board`，也没有调用 `board.next()`；同目录 `freeze` 的源码哈希与文件一致，但 `Scenes` 二进制未入库。对比 `tools/realtime/holdout/fafedab/Scenes.swift` 可看到遗漏的安装行。

若实机运行的是这份源码，A 是一个空白窗口：任何正确的 `visual_rule` 都只会得到 `absent`，这能完整解释“有注册、零匹配、无绑定、无复核、无点击、deadline”。**因此 A 的历史归因应标为测试装置/证据链待核（TEST_HARNESS），不能先归因于产品谓词失败；但也不能据此宣布产品视觉语义通过。** 历史文件保持原样，不重写证据。

本轮新增 `tools/realtime/holdout/green/`：与 A 相同的目标/颜色/随机尺寸/文字终态，但显式安装 `Board`、调用 `next()`，并提供 `--self-check`（离屏验证 `contentView === Board`、恰好 3 个物体且选中物体在窗口内）。`bash tools/realtime/holdout/scene-selfcheck.sh` 已通过；该场景尚未冻结、尚未实机运行。

### 1.3 视觉与语义链

- **色彩空间不一致**：基线 `SCStreamConfiguration` 未设置 `colorSpaceName`，默认使用显示器色彩空间；`RTRegionBinding` 直接在编码字节上计算 `chroma/luminance/rgbDistance`。本机实测 sRGB 纯绿在显示空间约为 `(0.395,0.981,0.272)`，同一谓词会从 found 变成 absent。本轮统一为 sRGB（采集、图像编码、缩放与谓词）。
- **谓词参数盲猜**：`area`/`region` 原先必填，模型必须估计像素占比和搜索区；A 物体只占整窗约 0.67%–2.06%，椭圆 bbox 填充率约 0.77。本轮把 `area`/`region` 改为可选（默认任意面积/整幅画面），并在 schema 与提示中写明亮度公式、面积分母、容差和形状变化时的省略建议。
- **冷启动缺失无出口**：基线在 `on_missing=wait`/`advance` 且目标从未匹配时完全静默，没有诊断或复核。本轮增加一次有界的只读初始复核（持续有效观察 + 最少帧数），携带分类计数；未修改/无效/停止的答案回到原等待状态，不循环。
- **复核死端**：基线 `applyReview` 只支持 visual_rule/expected，模板/AX 修订、多阻塞节点、绑定不可用后的修订、复核期间另一独立分支投递都会被拒绝；终态 `once` 无 `expected`/`releaseOnDelivery` 时投递后无完成路径。本轮修复这些路径并加回归。
- **缺失复核被 ROI 门控压住**：`missing=review` 现在在检测入口直接排队只读复核，不再依赖整段 ROI 精确不变；`found/advance` 的选择仍保留严格证据门控。

### 1.4 输入执行链

- 基线 `plainClick` 的全部失败分支只返回无原因布尔；`receipt` 只有键盘附带 `keyboard_failure`/遮挡类别。B 的 `L1 failed, down=0` 因此必然无法区分几何、遮挡、前台、命中、权限、末次帧复验或截止。本轮为所有输入增加 `input_failure` 与脱敏遮挡类别，并记录入口拒绝的 L1 终结事件。
- 基线鼠标范围检查不跳过 `alpha=0` 窗口，与键盘检查不一致；本轮统一跳过全透明窗口，并导出遮挡者类别/层级/透明度/相交档位。实机复测进一步暴露 TextEdit 同进程辅助窗口导致的键盘误拦，已在 `9d30891` 修复；历史 B 是否同一遮挡者仍无法从旧日志确认。
- 单窗口 `displayBounds` 原先固定为主屏 bounds；本轮记录目标窗口所在显示器，避免副屏窗口被错误拒绝。
- 复核拒绝原先无事件；本轮记录 `review_rejected`（shape/rule/binding/evidence/stale/reconcile）。

### 1.5 仓库、验收与发布边界

- V3 全链路仍在堆叠草稿 PR（#38 → #39），`main` 没有 `mac/Realtime`；`feat/mimi-v3-continuous-session` 与 `feat/mimi-vision-v3-high` 是同一 `287769c` 的重复别名；`origin/feat/native-realtime-1217` 是未合并孤儿原型，退役前需保留可恢复性。
- 既有 CI 的绿色 `paired-source` 只跑 `tests/` 与配对/冒烟，不编译 Swift、不跑 V3 离线套件。本轮新增 `.github/workflows/realtime.yml`；它仍只验证离线边界。
- 发布导出 `tools/public_release/export_candidate.py` 对 `mac/**` 整目录放行却排除 `tools/realtime`，从含 V3 的提交导出公共候选会得到缺 `visual_overlay.js` 等资源的半套代码；本轮未改发布脚本，列为发布前阻断项。
- `tools/realtime/README.md` 顶部已加 V3 导航；历史坏链、缺失的 `dual60.py`、旧设计权威目录和根 README 的 V3 入口仍未清理。
- L2 `confirmEffect` 仍无生产调用方；真实会话只有 L1/L3。`unobservable` 长期等待、owner SSE 无高优先级超时、迟到 ASR 临时稿撤销活动计划、跨改口未决同点保护、审计键泄漏等仍未解决（详见 `task.md` D5–D19）。

## 2. 本轮代码改动

### 2.1 视觉语义

- `mac/Realtime/Surface.swift`：统一 sRGB（`SCStreamConfiguration.colorSpaceName`、`RTFrame.cgImage()`、`RTVisualColor.space`）；`Ingress.swift` 缩放 context 使用同一空间。
- `mac/Realtime/Intent.swift`：`area`/`region` 可选并补默认值；新增 `RTBindingTrace`（原因 + 匹配像素/分量/各过滤拒绝数/接受数）；补 schema 描述。
- `mac/Realtime/RegionBinding.swift`：计算并暴露分类诊断；过滤顺序固定；不增加任何应用/颜色/题目特判。
- `mac/Realtime/Model.swift` / `ToolCalls.swift`：提示与工具描述说明 metric、色彩容差、面积分母、可省略字段；`RTCommand.text` 可变以支持 AX 标题修订。

### 2.2 持久任务、复核与完成

- `mac/Realtime/HighLoop.swift`：
  - 初始绑定复核（有界、只读、一次），失败或未修改时恢复等待。
  - `missing=review` 在检测入口直接排队复核。
  - 复核修订可重建模板/AX/visual_rule 适配器，支持绑定不可用后的恢复；移除全局“仅一个 blocked”和全局 `actionSnapshot` 限制；先 `reconcile` 再提交状态；拒绝记录 `review_rejected`；修订后要求新于旧检测的观察。
  - 终态 `once` 无 `expected`/`releaseOnDelivery` 时，投递后转整图 owner 复核，由模型核对效果并 `done` 或继续。
  - 输入入口拒绝也产生带原因的 L1 终结记录。
- `mac/Realtime/TaskContext.swift`：节点补首次缺失/初始复核/待核对效果状态；适配器补可选 trace。

### 2.3 输入与诊断

- `mac/Realtime/Surface.swift` / `Runtime.swift`：`inputFailureStage`、`inputOcclusion` 覆盖 click/keyboard/drag/scroll 等；`mouseWindowFailure` 可离线测试；跳过 alpha=0；透传遮挡类别；副屏 `displayBounds` 修正。
- `mac/Realtime/Surface.swift`：`keyboardWindowFailure` 忽略同进程辅助窗口（键盘路由由 AX 焦点检查约束），鼠标范围检查保持严格；`FrameTests` 更新正反例。
- `mac/Realtime/SessionAudit.swift` / `tools/realtime/native_trials.py`：导出白名单加入 `binding_reason`/计数、`initial_binding`、`input_failure`、`review_rejected`、`input_failure` 枚举；补 `manual`/`closed`/`replaced`/`inactive`/`start_failed`/`asr_failed` 等终止原因，避免被静默丢弃。

### 2.4 测试、CI 与场景

- 新增 `mac/RealtimeTests/RecoveryCases.swift`：模板复核重建、绑定不可用复核重建、多阻塞根分别修订、终态 once 转 owner 复核并完成、复核期间独立分支投递仍可应用修订。
- `PersistentCases.swift`：初始绑定复核/诊断/未修改回退/修订恢复；`RuntimeTests.swift`：输入失败阶段归因；`FrameTests.swift`：透明窗口跳过、遮挡分类、sRGB 图像空间；`PipelineTests.swift`：过滤原因计数；`ToolCallsTests.swift`：可选字段默认值；`test_native_trials.py`：`.review` 夹具无损读回；新增 `test_audit_allowlist.py` 交叉校验 Swift/Python 白名单。
- 新增 `.github/workflows/realtime.yml`：macOS 上运行 Swift 套件、Python realtime/审计测试、区域 holdout、场景自检、回环探针，并上传审计夹具。
- 新增 `tools/realtime/holdout/green/` 与 `scene-selfcheck.sh`；保留历史证据不改。

## 3. 验证

以下均为离线/合成/回环验证；不代表真实模型、真实桌面或通用任务验收。命令在仓库根执行，Swift 夹具由本次 `run.sh` 写出到 `/tmp/mimi-final`。

| 检查 | 结果 |
|---|---|
| `bash mac/RealtimeTests/run.sh`（带 `MIMI_AUDIT_FIXTURE`/`MIMI_F13_AUDIT_PATH`） | **退出 0**，9 组通过：ToolCalls、Frame、Model、Runtime、Pipeline、Voice、KeyLease、Ingress、Controls；Runtime 新增 5 个恢复用例（模板、绑定不可用、多阻塞、终态 once、独立分支期间复核）全部通过 |
| `PYTHONPATH=backend:. python -m unittest discover -s tools/realtime -p 'test_*.py' -t . -v` | **退出 0**，`Ran 62 tests ... OK (skipped=1)`；跳过项为缺 torch 的 VIP5 小网络测试；含白名单一致性、`.review` 夹具读回与全部 `test_native_trials` |
| `PYTHONPATH=backend:. python -m unittest discover -s tests -p 'test_*.py' -v` | **退出 0**，`Ran 40 tests ... OK` |
| `bash tools/realtime/holdout/regions.sh` | **退出 0**，`180 synthetic cases, failures 0` |
| `bash tools/realtime/holdout/scene-selfcheck.sh` | **退出 0**，`selfcheck ok tiles=3 selected=...` |
| `PYTHONPATH=backend:. python -m tools.realtime.pipeline_probe --runs 2` | **退出 0**，2 行；`violations=[]`；`overlap=OBSERVED`；`parent_new_encodes_before_completed=1` |
| 同上 `--runs 2 --paired-tail-ms 200` | **退出 0**，4 行；`violations=[]`；marked=True 2 行均 `early_grants=1` 且后继输入提前，marked=False 2 行均为 0 |
| `bash mac/build.sh /tmp/mimi-build-final` | **退出 0**，生成并签名 `/tmp/mimi-build-final/Mimi.app`；仅编译/打包检查，未安装到 `/Applications`，未启动实机 |
| GitHub Actions `Realtime vision checks`（PR #41，run [50329687562](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/50329687562)） | **success**；macOS runner 3m50s 内完成 Swift 套件、Python 测试、区域 holdout、场景自检、回环探针与夹具上传；`paired-source` 同步 success |
| GitHub Actions `Realtime vision checks`（`9d30891`，run [50347286415](https://github.com/mor765504-gif/Mimi-Superagent/actions/runs/50347286415)） | **success**（3m46s），包含同进程键盘修复后的全量离线检查；`paired-source` 首次因 MCP Chrome 启动超时（基础设施）失败，已重跑 |

日志与夹具保存在 `/tmp/mimi-final/`（`swift.log`、`python.log`、`extra.log`、`build.log` 与 `audit*.json`）。`SecKeychainOpen` 弃用告警为既有告警。

## 4. 未验证与下一步

1. **F15 实机仍为 NOT_RUN。** 需独立授权后重新冻结：修正后的绿色场景 + `green/plan.txt`；A 类干扰物、TextEdit 键盘、跨应用/多窗口、持续语义跨实例、真实回调乱序、性能分位数分别记录。
   - 2026-12-19 的实机只覆盖了 A 业务成功与 B 遮挡定位；A 持续语义未激活，B 写入因 550/401 未重测，不能算 F15 通过。
2. A 的历史归因需先确认当时运行的 `Scenes` 二进制；在无法找回时保留 FAIL，并标注 TEST_HARNESS/证据不足。
3. B 的失败阶段需下一次重跑验证；新 `input_failure`/遮挡类别会直接区分遮挡、前台、命中、复验等分支，但不会在所有失败分支自动修复。
4. SCStream 的 sRGB 输出与真实显示器色彩校准尚未实机核对；离线只能验证 `CGImage` 色彩空间、合成谓词与图像编码路径。B 的真实遮挡者、A 的实际谓词仍无法从旧日志还原。
5. 仍需解决：`unobservable` 长期等待提示、owner SSE 超时/停滞、多节点复核的统一整图回退、改口后未决同点保护、L2 接线、`missing=advance`/found 的 ROI 门控策略、发布导出与历史文档清理。
6. 任何离线通过都不构成 V3 整体验收通过；验收口径仍按用户 A/B/C/D 四维和真实任务完成结果分别记录。

## 5. 回退

本轮改动集中在 `57ff673`（源码、测试、场景、文档与 CI）、`bdcaeb8`（CI fixture 环境修正）及后续文档补充提交；回退这些提交即可恢复到 `287769c` 的源码/测试/CI。历史 `docs/history/.../96f6c9e/**` 与 `docs/history/.../real-six/**` 未被修改。新增的 `tools/realtime/holdout/green/` 与 CI 工作流可随提交一起回退。
